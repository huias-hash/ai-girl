"""Google Gemini provider（generativelanguage streamGenerateContent，SSE 流式）。

协议差异（2026-09-10 新增）：
- 认证走 x-goog-api-key 头；端点内嵌模型名：
  /v1beta/models/{model}:streamGenerateContent?alt=sse（url 可整体覆盖）。
- messages → contents 映射：user→user、assistant→model；system 拼进
  systemInstruction；content 为图文数组时取 text 部分（vision 未接入）。
- 流式：candidates[0].content.parts[].text 聚合 yield；usageMetadata
  （promptTokenCount/candidatesTokenCount/cachedContentTokenCount）→ last_usage
  （协议无 cache_miss 对应字段，恒 0）。
- 不支持 tool 协议：supports_tools=False；生成参数进 body["generationConfig"]。
"""
import json
import logging

import httpx

from .base import BaseChatModel, ProviderHTTPError
from .http_client import get_client, is_local_url

logger = logging.getLogger(__name__)

_URL_TEMPLATE = ("https://generativelanguage.googleapis.com/v1beta/models"
                 "/{model}:streamGenerateContent?alt=sse")


class GeminiModel(BaseChatModel):
    name = "gemini"
    supports_tools = False  # 不实现 tool 协议（agent 环开关依据）

    def __init__(self, config: dict):
        super().__init__(config)
        self.api_key = config.get("api_key", "")
        self.url = config.get("url") or _URL_TEMPLATE.format(model=self.model_name)
        self.params = config.get("params", {})

    def _to_contents(self, messages: list[dict]):
        """messages → (systemInstruction 文本, contents 数组)。
        role 映射：user→user、assistant→model；system 摘出拼接（Gemini 协议
        不收 system 角色消息）；连续同角色合并（Gemini 要求 user/model 严格
        交替——破限预确认对、她的消息打头的滚动窗口、主动消息等 assistant 行
        相邻落库都会造成相邻同角色，直传 400，同 claude.py 约定）。"""
        system_parts: list[str] = []
        contents: list[dict] = []
        for m in messages:
            content = m.get("content")
            if isinstance(content, list):
                content = "\n".join(p.get("text", "") for p in content
                                    if isinstance(p, dict) and p.get("type") == "text")
            role = m.get("role")
            if role == "system":
                system_parts.append(content or "")
                continue
            gemini_role = "model" if role == "assistant" else "user"
            if contents and contents[-1]["role"] == gemini_role:
                prev = contents[-1]["parts"][0]["text"]
                contents[-1]["parts"][0]["text"] = \
                    f"{prev}\n{content}" if (prev and content) else (prev or content or "")
            else:
                contents.append({"role": gemini_role, "parts": [{"text": content or ""}]})
        return "\n".join(s for s in system_parts if s), contents

    async def _chat_stream(self, messages, on_reasoning=None,
                           tools=None, tool_calls_acc=None):
        if not self.api_key:
            raise RuntimeError("API Key missing")
        system, contents = self._to_contents(messages)
        body: dict = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if self.params:
            body["generationConfig"] = dict(self.params)
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        try:
            # 本地端点不走系统代理；在线端点走所属槽位的 API 池（默认直连，同 deepseek 约定）
            client = get_client(local=is_local_url(self.url),
                                slot=getattr(self, "_proxy_slot", "chat"))
            async with client.stream("POST", self.url, json=body, headers=headers,
                                     timeout=120) as resp:
                # 4xx 的诊断信息在 body 里，必须在流上下文内读（出上下文即关闭）
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode("utf-8", "replace")
                    logger.error("gemini streamGenerateContent HTTP %s: %s",
                                 resp.status_code, detail[:400])
                    raise ProviderHTTPError(
                        resp.status_code, f"HTTP {resp.status_code}: {detail[:400]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("usageMetadata"):
                        self._take_usage(obj["usageMetadata"])
                    candidates = obj.get("candidates") or []
                    if not candidates:
                        continue
                    parts = ((candidates[0].get("content") or {}).get("parts")) or []
                    for p in parts:
                        text = p.get("text")
                        if text:
                            yield text
        except httpx.HTTPError as e:
            # 非 4xx 的传输层错误（超时/断连）；4xx 已在上面带错误体抛出
            logger.error("Gemini stream error: %s", e)
            raise

    def _take_usage(self, u: dict) -> None:
        """usageMetadata → 当前调用上下文 usage；末帧为累计总数，整帧覆盖。
        cachedContentTokenCount 有则记缓存命中；cache_miss 协议无对应字段，恒 0。"""
        self._set_usage({
            "prompt": u.get("promptTokenCount", 0) or 0,
            "completion": u.get("candidatesTokenCount", 0) or 0,
            "cache_hit": u.get("cachedContentTokenCount", 0) or 0,
            "cache_miss": 0,
        })


def register():
    from .factory import chat_registry
    chat_registry.register("gemini")(GeminiModel)
