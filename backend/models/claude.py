"""Anthropic Claude provider（/v1/messages，SSE 流式）。

协议差异（相对 OpenAI 兼容系，2026-09-10 新增）：
- 认证走 x-api-key + anthropic-version 头（非 Bearer）。
- system 提示词单独放 body["system"]（messages 里 role=system 的内容拼接）。
- 流式事件：content_block_delta 的 delta.text 为正文；message_start /
  message_delta 携带 usage（input_tokens/output_tokens，缓存字段
  cache_read_input_tokens / cache_creation_input_tokens）→ last_usage。
- 不支持 tool 协议：supports_tools=False，agent 工具环据此自动降级。
- 在线端点走所属槽位的 API 池（默认直连，各卡 network.*_via_proxy 可切回），共享连接池（http_client.get_client）。
"""
import json
import logging

import httpx

from .base import BaseChatModel, ProviderHTTPError
from .http_client import get_client, is_local_url

logger = logging.getLogger(__name__)

# /v1/messages 必填 max_tokens；默认对齐本项目旧出厂参数，params.max_tokens 可覆盖
DEFAULT_MAX_TOKENS = 2048


class ClaudeModel(BaseChatModel):
    name = "claude"
    DEFAULT_URL = "https://api.anthropic.com/v1/messages"
    supports_tools = False  # 不实现 tool 协议（agent 环开关依据）

    def __init__(self, config: dict):
        super().__init__(config)
        self.api_key = config.get("api_key", "")
        self.url = config.get("url") or self.DEFAULT_URL
        self.params = config.get("params", {})

    def _split_messages(self, messages: list[dict]):
        """role=system 摘出拼接（Anthropic 不收 system 角色消息），其余直传；
        连续同角色合并（Anthropic 要求 user/assistant 严格交替——破限预确认对、
        她的消息打头的滚动窗口都会造成相邻同角色，直传会 400）；
        content 为图文数组时取 text 部分（vision 未接入，图片块忽略）。"""
        system_parts: list[str] = []
        rest: list[dict] = []
        for m in messages:
            content = m.get("content")
            if isinstance(content, list):
                content = "\n".join(p.get("text", "") for p in content
                                    if isinstance(p, dict) and p.get("type") == "text")
            if m.get("role") == "system":
                system_parts.append(content or "")
            elif rest and rest[-1]["role"] == m.get("role"):
                prev = rest[-1]["content"]
                rest[-1]["content"] = f"{prev}\n{content}" if (prev and content) else (prev or content)
            else:
                rest.append({"role": m.get("role"), "content": content})
        return "\n".join(s for s in system_parts if s), rest

    async def _chat_stream(self, messages, on_reasoning=None,
                           tools=None, tool_calls_acc=None):
        if not self.api_key:
            raise RuntimeError("API Key missing")
        system, rest = self._split_messages(messages)
        body = {
            "model": self.model_name,
            "messages": rest,
            "max_tokens": DEFAULT_MAX_TOKENS,  # 必填项，放 params 前以便覆盖
            "stream": True,
            **self.params,
        }
        if system:
            body["system"] = system
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        try:
            # 本地端点不走系统代理；在线端点走所属槽位的 API 池（同 deepseek 约定）
            client = get_client(local=is_local_url(self.url),
                                slot=getattr(self, "_proxy_slot", "chat"))
            async with client.stream("POST", self.url, json=body, headers=headers,
                                     timeout=120) as resp:
                # 4xx 的诊断信息在 body 里，必须在流上下文内读（出上下文即关闭）
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode("utf-8", "replace")
                    logger.error("claude messages HTTP %s: %s", resp.status_code, detail[:400])
                    raise ProviderHTTPError(
                        resp.status_code, f"HTTP {resp.status_code}: {detail[:400]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue  # event: 行与空行跳过；事件类型以 data.type 为准
                    data = line[5:].strip()
                    if not data:
                        continue
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    etype = obj.get("type")
                    if etype == "content_block_delta":
                        text = (obj.get("delta") or {}).get("text")
                        if text:
                            yield text
                    elif etype == "message_start":
                        self._take_start_usage((obj.get("message") or {}).get("usage") or {})
                    elif etype == "message_delta":
                        self._take_delta_usage(obj.get("usage") or {})
        except httpx.HTTPError as e:
            # 非 4xx 的传输层错误（超时/断连）；4xx 已在上面带错误体抛出
            logger.error("Claude stream error: %s", e)
            raise

    def _take_start_usage(self, u: dict) -> None:
        """message_start：输入侧用量 + 缓存命中/未命中（字段有则填无则 0）。"""
        self._set_usage({
            "prompt": u.get("input_tokens", 0) or 0,
            "completion": u.get("output_tokens", 0) or 0,
            "cache_hit": u.get("cache_read_input_tokens", 0) or 0,
            "cache_miss": u.get("cache_creation_input_tokens", 0) or 0,
        })

    def _take_delta_usage(self, u: dict) -> None:
        """message_delta：收尾 output_tokens（异常流缺 message_start 时兜底成完整体）。"""
        cur = self._get_usage()
        if cur is None:
            cur = {"prompt": 0, "completion": 0, "cache_hit": 0, "cache_miss": 0}
            self._set_usage(cur)
        if u.get("output_tokens"):
            cur["completion"] = u["output_tokens"]


def register():
    from .factory import chat_registry
    chat_registry.register("claude")(ClaudeModel)
