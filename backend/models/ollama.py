"""Ollama provider（本地，/api/chat 流式，OpenAI 风格 messages）。

- 标准 /api/chat 协议：messages 数组（system/user/assistant）。
- 多模态预留：消息 content 为 dict 且含 images 时，映射到 Ollama 的 images 字段。
- 本地服务不走系统代理（trust_env=False），避免 Clash 等代理劫持 localhost 导致 502。
"""
import json
import logging

import httpx

from .base import BaseChatModel
from .http_client import get_client

logger = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:11434/api/chat"


class OllamaModel(BaseChatModel):
    name = "ollama"

    def __init__(self, config: dict):
        super().__init__(config)
        self.url = config.get("url") or DEFAULT_URL
        self.params = config.get("params", {})

    async def _chat_stream(self, messages, on_reasoning=None):
        body = {"model": self.model_name, "messages": _to_ollama_messages(messages),
                "stream": True, **self.params}
        try:
            # trust_env=False：本地服务绝不走系统代理（避免 Clash 等劫持 localhost 致 502）。
            # 2.4 共享连接池：不再每请求新建客户端，超时按请求传（原 300 语义不变）
            client = get_client(local=True)
            async with client.stream("POST", self.url, json=body, timeout=300) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("done"):
                        break
                    content = obj.get("message", {}).get("content", "")
                    if content:
                        yield content
        except httpx.HTTPError as e:
            logger.error("Ollama stream error: %s", e)
            raise


def _to_ollama_messages(messages):
    out = []
    for m in messages:
        item = {"role": m["role"], "content": _text_of(m["content"])}
        images = _images_of(m["content"])
        if images:
            item["images"] = images  # base64（无 data: 前缀），Ollama 多模态格式
        out.append(item)
    return out


def _text_of(content):
    if isinstance(content, str):
        return content
    parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
    return "\n".join(parts)


def _images_of(content):
    if isinstance(content, str):
        return None
    imgs = []
    for p in content:
        if isinstance(p, dict) and p.get("type") == "image_url":
            url = p.get("image_url", {}).get("url", "")
            if url.startswith("data:"):
                imgs.append(url.split(",", 1)[1])
            elif url:
                imgs.append(url)
    return imgs or None


def register():
    from .factory import chat_registry
    chat_registry.register("ollama")(OllamaModel)
