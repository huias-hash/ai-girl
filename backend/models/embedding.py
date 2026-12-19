"""嵌入 provider：关键词兜底 + Ollama 本地 / OpenAI 兼容 API（2026-09-09 定案双路）。

- KeywordEmbedding：零依赖兜底（字符袋重叠系数），永远可用；
- OllamaEmbedding / ApiEmbedding：真向量（bge-m3 等），检索走余弦；
  配置在 models.embedding（provider/model/url/api_key），保存即 init_models() 重建。
- 同步 httpx 客户端（BaseEmbeddingModel.encode 为同步接口）；本地端点不走系统代理。
- 真向量 LRU 缓存（批2 兑现本文件旧 docstring 承诺）：键=provider+模型名+端点
  +输入文本，上限 256 条，threading.Lock 护并发（encode 是同步接口，检索路径
  可能多线程并发调用）。向量对同文本是纯函数，不设 TTL。
"""
import re
import threading
from collections import OrderedDict

import httpx

from .base import BaseEmbeddingModel
from .http_client import api_trust_env

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff笑咪]")

_EMBED_CACHE_CAP = 256
_EMBED_CACHE: "OrderedDict[tuple, list[float]]" = OrderedDict()
_EMBED_LOCK = threading.Lock()

_SYNC_CLIENTS: dict[tuple, httpx.Client] = {}


def _sync_client(local: bool = False, slot: str = "embedding") -> httpx.Client:
    """缓存同步客户端（本地直连；在线默认直连、各卡 network.*_via_proxy 可切回，
    与聊天层 API 池同口径，见 models/http_client.py）。"""
    key = ("local",) if local else ("online",)
    cli = _SYNC_CLIENTS.get(key)
    if cli is None:
        cli = httpx.Client(trust_env=(False if local else api_trust_env(slot)), timeout=30)
        _SYNC_CLIENTS[key] = cli
    return cli


def reset_sync_clients() -> None:
    """丢弃在线同步客户端（设置页切嵌入卡代理开关后即时生效；本地端点不受影响）。"""
    cli = _SYNC_CLIENTS.pop(("online",), None)
    if cli is not None:
        try:
            cli.close()
        except Exception:  # noqa: BLE001
            pass


class KeywordEmbedding(BaseEmbeddingModel):
    name = "keyword"

    def _tokens(self, text: str) -> list[str]:
        # 中文按相邻二元组 + 单字，英文按词
        toks: list[str] = []
        for m in _TOKEN_RE.finditer(text or ""):
            t = m.group(0)
            if re.fullmatch(r"[\u4e00-\u9fff]+", t):
                if len(t) == 1:
                    toks.append(t)
                else:
                    for i in range(len(t) - 1):
                        toks.append(t[i:i + 2])
            else:
                if len(t) >= 2:
                    toks.append(t)
        return toks

    def encode(self, text: str) -> list[float]:
        # 用多热向量表达：len>=tokens 集合，命中位置为1。sim 用重叠系数即可。
        return [1.0] * len(self._tokens(text))

    def similarity(self, a: str, b: str) -> float:
        sa = set(self._tokens(a))
        sb = set(self._tokens(b))
        if not sa or not sb:
            return 0.0
        inter = len(sa & sb)
        return inter / min(len(sa), len(sb))


class _HttpEmbedding(BaseEmbeddingModel):
    """真向量基类：同步 HTTP 取嵌入 + 进程内 LRU 缓存（上限 _EMBED_CACHE_CAP，
    键=provider+模型名+端点+输入文本；命中免同轮重复请求）。"""

    _LOCAL = False  # 子类覆盖：Ollama 本地 True（不走系统代理），Api 在线 False

    def __init__(self, config: dict):
        super().__init__(config)
        self.api_key = config.get("api_key", "")

    def encode(self, text: str) -> list[float]:
        if not self.url:
            raise RuntimeError("embedding api url 未配置")
        body = (text or "")[:2000]  # 截断口径与旧实现一致：缓存键=实际发出的文本
        key = (self.name, self.model_name, self.url, body)
        with _EMBED_LOCK:
            hit = _EMBED_CACHE.get(key)
            if hit is not None:
                _EMBED_CACHE.move_to_end(key)
                return hit
        vec = self._post(self.url, {"model": self.model_name, "input": body},
                         local=self._LOCAL)
        with _EMBED_LOCK:
            _EMBED_CACHE[key] = vec
            _EMBED_CACHE.move_to_end(key)
            while len(_EMBED_CACHE) > _EMBED_CACHE_CAP:
                _EMBED_CACHE.popitem(last=False)
        return vec

    def _post(self, url: str, payload: dict, local: bool) -> list[float]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        resp = _sync_client(local).post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            # 4xx 的诊断信息在 body 里（模型名错/端点错，SiliconFlow 等会写明）
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        obj = resp.json()
        if "embeddings" in obj:            # ollama /api/embed
            return [float(x) for x in obj["embeddings"][0]]
        if "embedding" in obj:             # ollama 旧版 /api/embeddings
            return [float(x) for x in obj["embedding"]]
        if "data" in obj:                  # OpenAI 兼容 /v1/embeddings
            return [float(x) for x in obj["data"][0]["embedding"]]
        raise ValueError("unrecognized embedding response")

    def similarity(self, a: str, b: str) -> float:
        va, vb = self.encode(a), self.encode(b)
        if not va or not vb:
            return 0.0
        norm_a = sum(x * x for x in va) ** 0.5 or 1.0
        norm_b = sum(x * x for x in vb) ** 0.5 or 1.0
        dot = sum(x * y for x, y in zip(va, vb))
        return max(0.0, min(1.0, dot / (norm_a * norm_b)))


class OllamaEmbedding(_HttpEmbedding):
    name = "ollama"
    _LOCAL = True

    def __init__(self, config: dict):
        super().__init__(config)
        self.url = config.get("url") or "http://127.0.0.1:11434/api/embed"


class ApiEmbedding(_HttpEmbedding):
    """OpenAI 兼容 /v1/embeddings（SiliconFlow / 智谱等）。url 配到 /v1 即可，
    这里自动补全 /embeddings 端点。"""
    name = "api"

    def __init__(self, config: dict):
        super().__init__(config)
        url = (config.get("url") or "").strip().rstrip("/")
        last = url.rsplit("/", 1)[-1]
        if url and last != "embeddings" and (last.startswith("v") and last[1:].isdigit()):
            url += "/embeddings"  # 填到版本段（/v1）才自动补端点；/rerank 等自定义端点保持原样
        self.url = url


def register():
    from .factory import embedding_registry
    embedding_registry.register("keyword")(KeywordEmbedding)
    embedding_registry.register("ollama")(OllamaEmbedding)
    embedding_registry.register("api")(ApiEmbedding)