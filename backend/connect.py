"""PC 地址发现与记忆（契约 §4）。

手机端（Chaquopy / MuMu 宿主）回连 PC 上的 SearXNG（8880）与本机 TTS（9880）：

- 候选顺序：手填 ``connect.pc_host`` → 上次成功 ``connect.last_ok_host`` →
  ``connect.candidates``（默认 ``10.0.2.2`` MuMu 宿主别名）；
- 每个候选探测 ``probe_timeout_s``（默认 1.5s），searxng/tts 端口任一通即算可达；
- 命中写 ``last_ok_host`` 并缓存 ``cache_s``（默认 60s）；探测失败不阻塞搜索，
  调用方直接走在线 HTML 源；
- 派生 URL：searxng ``http://<host>:8888``、tts ``http://<host>:9880/v1``；
  仅当 ``search.providers.searxng.url`` 为空或 ``manage_local=False`` 时采用派生值。

本模块零出网依赖：探测走 ``asyncio.open_connection``（TCP），单测可注入/复位缓存。
"""
import asyncio
import logging
import time
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# 解析结果缓存：候选签名 -> (monotonic, {"host":..., "source":...})
_RESOLVE_CACHE: dict[str, tuple[float, dict]] = {}
# 单候选探测缓存：host -> (monotonic, probe result)
_PROBE_CACHE: dict[str, tuple[float, dict]] = {}


def _config_data(config) -> dict:
    if config is None:
        return {}
    if hasattr(config, "data") and isinstance(config.data, dict):
        return config.data
    return config if isinstance(config, dict) else {}


def _connect_cfg(config) -> dict:
    return (_config_data(config).get("connect") or {}) if isinstance(_config_data(config), dict) else {}


def _search_provider_cfg(config) -> dict:
    data = _config_data(config)
    search = data.get("search") or {}
    return (search.get("providers") or {}).get("searxng") or {}


def clean_host(raw: str) -> str:
    """规整用户填的地址：去 scheme/路径，只留 host[:port]。"""
    raw = str(raw or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        raw = urlparse(raw).netloc or raw
    return raw.split("/")[0].strip()


def reset_cache() -> None:
    """清空解析/探测缓存（单测隔离用）。"""
    _RESOLVE_CACHE.clear()
    _PROBE_CACHE.clear()


async def _port_open(host: str, port: int, timeout: float) -> bool:
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001  关闭异常不影响探测结论
            pass
        return True
    except Exception:  # noqa: BLE001  拒连/超时/不可达都算不通
        return False


async def probe_host(host: str, *, searxng_port: int, tts_port: int,
                     timeout: float, use_cache: bool = True) -> dict:
    """探测单个候选：返回 ``{ok, searxng_ok, tts_ok}``。TCP 任一通即 ok。"""
    host = clean_host(host)
    if not host:
        return {"ok": False, "searxng_ok": False, "tts_ok": False}
    now = time.monotonic()
    if use_cache:
        cached = _PROBE_CACHE.get(host)
        if cached and now - cached[0] < max(1.0, timeout):
            return cached[1]
    searxng_ok = await _port_open(host, searxng_port, timeout)
    tts_ok = await _port_open(host, tts_port, timeout)
    result = {"ok": searxng_ok or tts_ok, "searxng_ok": searxng_ok, "tts_ok": tts_ok}
    _PROBE_CACHE[host] = (now, result)
    return result


def _candidates(config) -> list[tuple[str, str]]:
    cfg = _connect_cfg(config)
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(source: str, raw: str) -> None:
        host = clean_host(raw)
        if host and host not in seen:
            seen.add(host)
            out.append((source, host))

    add("手填", cfg.get("pc_host"))
    add("上次", cfg.get("last_ok_host"))
    for h in (cfg.get("candidates") or ["10.0.2.2"]):
        add("候选", h)
    return out


def _persist_last_ok(config, host: str) -> None:
    """命中写 ``connect.last_ok_host``（Config 对象落盘；纯 dict 只更新内存）。"""
    data = _config_data(config)
    if not isinstance(data, dict):
        return
    data.setdefault("connect", {})["last_ok_host"] = host
    save = getattr(config, "save", None)
    if callable(save):
        try:
            save()
        except Exception as e:  # noqa: BLE001  落盘失败不阻断发现流程
            logger.warning("写 last_ok_host 落盘失败: %s", e)


async def resolve_pc_host(config, *, force_probe: bool = False,
                         persist: bool = True) -> tuple[str | None, str]:
    """按候选顺序探测，返回 ``(host|None, source)``。

    source ∈ 手填 / 上次 / 候选 / none。60s 缓存内直接返回上次结论；命中才写
    ``last_ok_host``。全不通返回 ``(None, "none")``，不抛异常。
    """
    cfg = _connect_cfg(config)
    timeout = float(cfg.get("probe_timeout_s", 1.5) or 1.5)
    cache_s = float(cfg.get("cache_s", 60) or 60)
    searxng_port = int(cfg.get("searxng_port", 8888) or 8888)
    tts_port = int(cfg.get("tts_port", 9880) or 9880)
    cands = _candidates(config)
    sig = "|".join(h for _, h in cands)
    now = time.monotonic()

    if not force_probe:
        hit = _RESOLVE_CACHE.get(sig)
        if hit is not None and now - hit[0] < cache_s:
            return hit[1]["host"], hit[1]["source"]

    for source, host in cands:
        res = await probe_host(host, searxng_port=searxng_port, tts_port=tts_port,
                               timeout=timeout)
        if res["ok"]:
            if persist:
                _persist_last_ok(config, host)
            _RESOLVE_CACHE[sig] = (now, {"host": host, "source": source})
            return host, source

    _RESOLVE_CACHE[sig] = (now, {"host": None, "source": "none"})
    return None, "none"


def derive_urls(host: str, cfg: dict) -> dict:
    """按端口派生 searxng / tts 基址。"""
    searxng_port = int(cfg.get("searxng_port", 8888) or 8888)
    tts_port = int(cfg.get("tts_port", 9880) or 9880)
    return {
        "searxng_url": f"http://{host}:{searxng_port}",
        "tts_url": f"http://{host}:{tts_port}/v1",
    }


async def resolve_searxng_url(config) -> str:
    """searxng 基址：显式 url 优先；url 为空或 ``manage_local=False`` 时用派生值。"""
    conf = _search_provider_cfg(config)
    url = str(conf.get("url") or "").strip()
    manage_local = conf.get("manage_local", True)
    if url and manage_local is not False:
        return url
    host, _source = await resolve_pc_host(config)
    if not host:
        return ""
    return derive_urls(host, _connect_cfg(config))["searxng_url"]


async def resolve_tts_url(config) -> str:
    """本机 TTS 基址：派生 ``http://<host>:9880/v1``（手机连 PC 引擎用）。"""
    host, _source = await resolve_pc_host(config)
    if not host:
        return ""
    return derive_urls(host, _connect_cfg(config))["tts_url"]
