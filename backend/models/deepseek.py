"""DeepSeek / OpenAI 兼容 provider（chat/completions，流式）。

同一实现按注册名派生三个 provider：deepseek / openai（任意兼容端点）/ glm（智谱），
仅默认端点不同，url 可覆盖。缓存命中 usage 双格式都吃：
- DeepSeek：usage.prompt_cache_hit_tokens / prompt_cache_miss_tokens
- OpenAI / GLM（智谱）：usage.prompt_tokens_details.cached_tokens
- 深度思考模型（deepseek-reasoner / v4-pro / v4-flash 等）的 delta.reasoning_content
  通过 on_reasoning 回调上抛，正文照常 yield；不污染正文。
- 多模态预留：messages 中 content 为 OpenAI 图文混合数组时原样透传
  （需 vision 模型如 deepseek-v4-flash-vision-exp）。
- 本地自建端点（localhost/127.0.0.1）不走系统代理；在线 API 默认直连（国内端点
  绕开系统代理的 Clash MITM 自签名证书，2026-10-01），各卡 network.*_via_proxy
  可切回沿用系统代理，见 models/http_client.py。
"""
import json
import logging

import httpx

from .base import BaseChatModel, ProviderHTTPError
from .http_client import get_client, is_local_url

logger = logging.getLogger(__name__)

# max_tokens 硬上限（与 presets.MAX_TOKENS_MAX 对齐；models 层不 import presets，
# 免得 provider 与配置预设互相牵连）。超过它基本一定是用户把"不限"当 999999 填了——
# 2026-12-12 实测：同一请求 4096/8192 全 200，999999 被 commandcode 直接 400。
MAX_TOKENS_LIMIT = 32768


def _int_or_none(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _body_error_text(status: int, detail: str, body: dict, dropped_max_tokens: bool = False) -> str:
    """4xx 的可读文案：400 时补一句人话定位（前端横幅直接显示这段）。

    2026-12-12：服务方对参数问题只回 "The provider rejected this request."，
    用户完全看不出是 max_tokens=999999 干的。
    """
    text = f"HTTP {status}: {detail[:400]}"
    if status == 400:
        mt = _int_or_none(body.get("max_tokens")) if isinstance(body, dict) else None
        if mt is not None:
            text += (f"｜提示：请求参数被服务方拒绝，常见原因是最大输出(max_tokens)设置过大"
                     f"（当前 {mt}），建议改回 8192 或留空（自动）。")
        elif dropped_max_tokens:
            text += ("｜提示：最大输出设置过大（当前已超模型上限 32768），已自动去掉该字段重试"
                     "仍被服务方拒绝；请把最大输出改回 8192 或留空（自动），"
                     "并检查其它参数（temperature/top_p/penalty）或模型名。")
    return text


def _norm_usage(u: dict) -> dict:
    """两代 usage 形状归一：DeepSeek 专用字段优先，OpenAI/GLM 的
    prompt_tokens_details.cached_tokens 兜底。"""
    ptd = u.get("prompt_tokens_details") or {}
    return {
        "prompt": u.get("prompt_tokens", 0) or 0,
        "completion": u.get("completion_tokens", 0) or 0,
        "cache_hit": u.get("prompt_cache_hit_tokens") or ptd.get("cached_tokens") or 0,
        "cache_miss": u.get("prompt_cache_miss_tokens") or 0,
    }


class DeepSeekModel(BaseChatModel):
    name = "deepseek"
    DEFAULT_URL = "https://api.deepseek.com/v1/chat/completions"
    supports_tools = True  # deepseek-chat 原生 function calling（agent 环开关依据）

    def __init__(self, config: dict):
        super().__init__(config)
        self.api_key = config.get("api_key", "")
        self.url = config.get("url") or self.DEFAULT_URL
        self.params = config.get("params", {})

    async def _chat_stream(self, messages, on_reasoning=None,
                           tools=None, tool_calls_acc=None):
        if not self.api_key:
            raise RuntimeError("API Key missing")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model_name,
            "messages": messages,
            "stream": True,
            # 流末尾附一个 usage 块（缓存命中统计的数据源头）；兼容端点均支持
            "stream_options": {"include_usage": True},
            **self.params,
        }
        if tools:
            body["tools"] = tools
        tool_acc: list[dict] = []
        send_body = body
        # P1：兼容端点不认识 stream_options 时直接 4xx，去参重试一次。
        # 不限错误子串——旧版仅 detail 含 "stream_options" 才重试，无字段名的 400
        #（如 one-api 类网关的通用 "Invalid request"）会直接抛，聊天链路锁死。
        _stream_options_retried = False
        # 2026-12-12：max_tokens 明显超限（> MAX_TOKENS_LIMIT）导致的 400，同样去掉该字段
        # 重试一次——服务方往往只回一句 "The provider rejected this request."，无从判断
        # 是哪个字段；实测这类 400 去掉 max_tokens 后即 200（服务端用自己的默认）。
        _max_tokens_retried = False
        try:
            while True:
                # 本地端点不走系统代理；在线端点走所属槽位的 API 池
                # （默认直连，各卡 network.*_via_proxy 可切回，见 models/http_client.py）。
                # 2.4 共享连接池：不再每请求新建客户端（每轮聊天省一次 TLS 握手），超时按请求传
                client = get_client(local=is_local_url(self.url),
                                    slot=getattr(self, "_proxy_slot", "chat"))
                try:
                    async with client.stream("POST", self.url, json=send_body, headers=headers,
                                             timeout=120) as resp:
                        # 4xx 的诊断信息在 body 里，必须在流上下文内读（出上下文即关闭）
                        if resp.status_code >= 400:
                            detail = (await resp.aread()).decode("utf-8", "replace")
                            logger.error("chat completions HTTP %s: %s", resp.status_code, detail[:400])
                            if (resp.status_code == 400 and "stream_options" in send_body
                                    and not _stream_options_retried):
                                # 去掉 stream_options 重试一次；代价是该次没有官方
                                # usage 块，入账走本地估算兜底（P57）。失败（第二次
                                # 仍 4xx）则抛给上层，管线补 chat_done 解锁。
                                _stream_options_retried = True
                                send_body = {k: v for k, v in send_body.items()
                                             if k != "stream_options"}
                                continue
                            mt = _int_or_none(send_body.get("max_tokens"))
                            oversized = mt is not None and mt > MAX_TOKENS_LIMIT
                            named = "max_tokens" in detail.lower()
                            if resp.status_code == 400 and not _max_tokens_retried \
                                    and (oversized or named):
                                # 去 max_tokens 重试一次（自动=不下发，用服务端默认）
                                _max_tokens_retried = True
                                send_body = {k: v for k, v in send_body.items()
                                             if k != "max_tokens"}
                                logger.warning(
                                    "chat completions 400 (max_tokens=%s, oversized=%s) → "
                                    "retry once without max_tokens", mt, oversized)
                                continue
                            raise ProviderHTTPError(
                                resp.status_code,
                                _body_error_text(resp.status_code, detail, send_body,
                                                 dropped_max_tokens=_max_tokens_retried))
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                break
                            try:
                                obj = json.loads(data)
                            except json.JSONDecodeError:
                                continue
                            # usage 块的 choices 为空，必须在 choices 判断之前吃掉
                            if obj.get("usage"):
                                self._set_usage(_norm_usage(obj["usage"]))
                            choices = obj.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta", {}) or {}
                            reasoning = delta.get("reasoning_content")
                            if reasoning and on_reasoning:
                                on_reasoning(reasoning)
                            token = delta.get("content")
                            if token:
                                yield token
                            if delta.get("tool_calls"):
                                _accumulate_tool_call(tool_acc, delta)
                    return
                except httpx.HTTPError as e:
                    # 非 4xx 的传输层错误（超时/断连）；4xx 已在上面带错误体抛出
                    logger.error("DeepSeek stream error: %s", e)
                    raise
        finally:
            if tool_calls_acc is not None:
                tool_calls_acc.extend(
                    t for t in tool_acc if t["function"]["name"])


def _accumulate_tool_call(acc: list[dict], delta: dict) -> None:
    """流式 delta.tool_calls 增量并进 acc：name/arguments 分片拼接（OpenAI 流式协议）。"""
    for tc in delta.get("tool_calls") or []:
        try:
            idx = int(tc.get("index", 0))
        except (TypeError, ValueError):
            idx = 0
        while len(acc) <= idx:
            acc.append({"id": "", "type": "function",
                        "function": {"name": "", "arguments": ""}})
        slot = acc[idx]
        if tc.get("id"):
            slot["id"] = tc["id"]
        fn = tc.get("function") or {}
        if fn.get("name"):
            slot["function"]["name"] += fn["name"]
        if fn.get("arguments"):
            slot["function"]["arguments"] += fn["arguments"]


class OpenAICompatModel(DeepSeekModel):
    name = "openai"
    DEFAULT_URL = "https://api.openai.com/v1/chat/completions"


class GlmModel(OpenAICompatModel):
    name = "glm"
    DEFAULT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"


def register():
    from .factory import chat_registry
    chat_registry.register("deepseek")(DeepSeekModel)
    chat_registry.register("openai")(OpenAICompatModel)
    chat_registry.register("glm")(GlmModel)
