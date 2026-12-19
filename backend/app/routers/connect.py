"""WS · PC 地址探测（契约 §4）：``connect_test`` → ``connect_result``。

- 上行 ``{"type":"connect_test","host":"192.168.1.5"}``；host 留空走候选发现链；
- 下行 ``{"type":"connect_result","host","ok","searxng_ok","tts_ok","elapsed_ms","detail"}``；
- 显式测试不回写 ``pc_host``；发现链命中写 ``last_ok_host``（持久化由 connect 模块管）。
"""
import logging
import time

from app import composition as C
from app.ws import ws_message, _send, _safe_send
import connect as connect_mod

logger = logging.getLogger(__name__)


@ws_message("connect_test")
async def h_connect_test(ws, payload):
    payload = payload or {}
    raw_host = str(payload.get("host") or "").strip()
    cfg = C.config.get("connect", {}) or {}
    timeout = float(cfg.get("probe_timeout_s", 1.5) or 1.5)
    searxng_port = int(cfg.get("searxng_port", 8888) or 8888)
    tts_port = int(cfg.get("tts_port", 9880) or 9880)
    started = time.monotonic()

    if raw_host:
        # 显式指定：只探该 host，不回写任何记忆字段
        result = await connect_mod.probe_host(
            raw_host, searxng_port=searxng_port, tts_port=tts_port,
            timeout=timeout, use_cache=False)
        host = connect_mod.clean_host(raw_host)
        source = "手填"
    else:
        resolved, source = await connect_mod.resolve_pc_host(C.config, persist=False)
        host = resolved or ""
        if resolved:
            result = await connect_mod.probe_host(
                resolved, searxng_port=searxng_port, tts_port=tts_port,
                timeout=timeout, use_cache=False)
        else:
            result = {"ok": False, "searxng_ok": False, "tts_ok": False}

    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    await _safe_send(ws, _send("connect_result", {
        "host": host,
        "ok": bool(result["ok"]),
        "searxng_ok": bool(result["searxng_ok"]),
        "tts_ok": bool(result["tts_ok"]),
        "elapsed_ms": elapsed_ms,
        "detail": source,
        "source": source,
    }))
