"""统一本地服务控制面 WS 处理器（契约 §2/§4）：searxng / tts 两套服务同字段同交互。

上行：
```
{"type": "local_service", "service": "searxng"|"tts",
 "action": "status"|"start"|"stop"|"test"|"open_log"|"open_dir"|"validate",
 "payload": { ... }}
```
下行：
```
{"type": "local_service_result", "service": ..., "action": ...,
 "ok": bool, "state": ..., "detail": ..., "data": { ... }}
```

- `start`/`stop` 同步等待到 running 或超时后回包；
- `test`：searxng 走监督者 ensure_ready 后真查一次「重庆 天气」，回 top3 +
  elapsed_ms；tts 复用既有试音逻辑（不重写）；
- 状态迁移广播由监督者回调完成（`searxng_local_state` / `tts_local_state`），
  本处理器内不内联推状态。
"""
import logging
import os
import time
import urllib.parse

from app import composition as C
from app.ws import ws_message, _safe_send, _push_ws

logger = logging.getLogger(__name__)

_TEST_QUERY = "重庆 天气"
_ACTIONS = ("status", "start", "stop", "test", "open_log", "open_dir", "validate")


def _result(service: str, action: str, ok: bool, state: str = "",
            detail: str = "", data: dict | None = None) -> dict:
    return {
        "type": "local_service_result",
        "service": service,
        "action": action,
        "ok": bool(ok),
        "state": state or "",
        "detail": detail or "",
        "data": data or {},
    }


def _open_path(path: str) -> tuple[bool, str]:
    """系统默认程序打开路径（Windows os.startfile）；路径不存在回明确 detail。"""
    if not path or not os.path.exists(path):
        return False, f"路径不存在：{path or '空'}"
    try:
        os.startfile(path)  # type: ignore[attr-defined]  # Windows 专有
        return True, ""
    except OSError as e:  # noqa: BLE001
        return False, f"打开失败：{e}"


# ----------------------------------------------------------------------
# searxng
# ----------------------------------------------------------------------
async def _handle_searxng(ws, action: str, body: dict) -> None:
    sup = getattr(C.search_manager, "searxng_supervisor", None)
    if sup is None:
        await _safe_send(ws, _result("searxng", action, False,
                                     detail="searxng 监督者未装配"))
        return

    if action == "status":
        await _safe_send(ws, _result("searxng", action, True,
                                      state=sup.state, data=sup.state_payload()))
        return

    if action == "start":
        res = await sup.ensure_ready(force=True)
        await _safe_send(ws, _result(
            "searxng", action, bool(res.get("ok")),
            state=res.get("state", ""),
            detail="" if res.get("ok") else str(res.get("reason") or "启动失败"),
            data=sup.state_payload()))
        return

    if action == "stop":
        released = await sup.release()
        await _safe_send(ws, _result(
            "searxng", action, bool(released), state=sup.state,
            detail="" if released else "非本程序自起的实例，未释放",
            data=sup.state_payload()))
        return

    if action == "test":
        res = await sup.ensure_ready()
        if not res.get("ok"):
            await _safe_send(ws, _result(
                "searxng", action, False, state=sup.state,
                detail=f"实例未就绪：{res.get('reason')}"))
            return
        try:
            from search import providers as _providers
            provider = _providers.PROVIDERS["searxng"]
            t0 = time.monotonic()
            items = await provider.search(
                C.config.data, _TEST_QUERY, num=3,
                timeout=float(C.config.get("search.timeout", 10.0)))
            elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
            await _safe_send(ws, _result(
                "searxng", action, True, state=sup.state,
                data={"results": items[:3], "elapsed_ms": elapsed_ms,
                      "query": _TEST_QUERY}))
        except Exception as e:  # noqa: BLE001
            logger.warning("searxng test 查询失败: %s", e)
            await _safe_send(ws, _result(
                "searxng", action, False, state=sup.state, detail=str(e)[:160]))
        return

    if action == "open_log":
        log_path = os.path.join(C.DATA_DIR, "logs", "searxng.log")
        ok, detail = _open_path(log_path)
        await _safe_send(ws, _result("searxng", action, ok, detail=detail,
                                      data={"path": log_path}))
        return

    if action == "open_dir":
        dir_path = sup.state_payload()["dir"]
        ok, detail = _open_path(dir_path)
        await _safe_send(ws, _result("searxng", action, ok, detail=detail,
                                      data={"path": dir_path}))
        return

    if action == "validate":
        ok, detail = sup.validate(body)
        await _safe_send(ws, _result("searxng", action, ok, detail=detail))
        return

    await _safe_send(ws, _result("searxng", action, False, detail=f"未知动作：{action}"))


# ----------------------------------------------------------------------
# tts（复用既有监督者 / 试音逻辑，不重写）
# ----------------------------------------------------------------------
async def _handle_tts(ws, action: str, body: dict) -> None:
    engine = getattr(C.tts, "local_engine", None)

    if action == "status":
        await _safe_send(ws, _result("tts", action, True,
                                     data=await C.tts.status()))
        return

    if action == "start":
        if engine is None:
            await _safe_send(ws, _result("tts", action, False, detail="TTS 监督者未装配"))
            return
        res = await engine.ensure_ready(force=True)
        await _safe_send(ws, _result(
            "tts", action, bool(res.get("ok")), state=res.get("state", ""),
            detail="" if res.get("ok") else str(res.get("reason") or "启动失败")))
        return

    if action == "stop":
        if engine is None:
            await _safe_send(ws, _result("tts", action, False, detail="TTS 监督者未装配"))
            return
        released = await engine.release()
        await _safe_send(ws, _result(
            "tts", action, bool(released), state=engine.state,
            detail="" if released else "非本程序自起的壳，未释放"))
        return

    if action == "test":
        text = (body.get("text") or C.config.get("tts.preview_text", "") or "").strip()
        result = await C.tts.preview(text, engine=None)
        if result.get("ok"):
            await _push_ws("tts_audio", {
                "message_id": None,
                "url": result["abs_url"],
                "engine": result["engine"],
                "text_hash": result["text_hash"],
                "duration_ms": result["duration_ms"],
                "preview": True,
            })
        else:
            reason = result.get("reason", "error")
            if reason not in ("disabled", "empty"):
                await _push_ws("tts_skip", {
                    "message_id": None, "reason": reason, "preview": True})
        await _safe_send(ws, _result(
            "tts", action, bool(result.get("ok")),
            detail="" if result.get("ok") else str(result.get("reason", "试音失败")),
            data={"engine": result.get("engine")}))
        return

    if action == "open_log":
        log_path = os.path.join(C.DATA_DIR, "logs", "tts_shell.log")
        ok, detail = _open_path(log_path)
        await _safe_send(ws, _result("tts", action, ok, detail=detail,
                                      data={"path": log_path}))
        return

    if action == "open_dir":
        dir_path = str(C.config.get("tts.local.shell_dir", "") or "")
        ok, detail = _open_path(dir_path)
        await _safe_send(ws, _result("tts", action, ok, detail=detail,
                                      data={"path": dir_path}))
        return

    if action == "validate":
        ok, detail = _validate_tts(body)
        await _safe_send(ws, _result("tts", action, ok, detail=detail))
        return

    await _safe_send(ws, _result("tts", action, False, detail=f"未知动作：{action}"))


def _validate_tts(body: dict) -> tuple[bool, str]:
    """TTS 本地配置校验：目录可写、Python 存在、base_url 端口未占用。"""
    l_cfg = C.config.get("tts.local", {}) or {}
    dir_path = str(body.get("shell_dir") or l_cfg.get("shell_dir") or "").strip()
    py_path = str(body.get("shell_python") or l_cfg.get("shell_python") or "").strip()
    if not dir_path or not os.path.isdir(dir_path):
        return False, f"目录不存在：{dir_path or '未配置'}"
    if not os.access(dir_path, os.W_OK):
        return False, f"目录不可写：{dir_path}"
    if not py_path or not os.path.isfile(py_path):
        return False, f"Python 可执行文件不存在：{py_path or '未配置'}"
    # 端口从 base_url 解析（契约 §4：tts 端口只读展示）
    port = None
    try:
        parsed = urllib.parse.urlparse(str(l_cfg.get("base_url") or ""))
        port = int(parsed.port) if parsed.port else None
    except (TypeError, ValueError):
        port = None
    if port is not None and not (1024 <= port <= 65535):
        return False, "端口必须在 1024~65535 之间"
    if port is not None and _port_in_use(port):
        return False, "端口被占用，请换端口"
    return True, "配置可用"


def _port_in_use(port: int) -> bool:
    """复用监督者的端口占用探测（避免重复实现 socket 连接逻辑）。"""
    from search.searxng_engine import SearxngLocalSupervisor
    return SearxngLocalSupervisor._port_in_use(port)


@ws_message("local_service")
async def h_local_service(ws, payload: dict) -> None:
    service = (payload or {}).get("service")
    action = (payload or {}).get("action")
    body = (payload or {}).get("payload") or {}
    if action not in _ACTIONS:
        await _safe_send(ws, _result(service or "", action or "", False,
                                     detail=f"未知动作：{action}"))
        return
    try:
        if service == "searxng":
            await _handle_searxng(ws, action, body)
        elif service == "tts":
            await _handle_tts(ws, action, body)
        else:
            await _safe_send(ws, _result(service or "", action, False,
                                         detail=f"未知服务：{service}"))
    except Exception as e:  # noqa: BLE001
        logger.exception("local_service dispatch %s/%s", service, action)
        await _safe_send(ws, _result(service or "", action, False, detail=str(e)[:160]))
