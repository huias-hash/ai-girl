"""WS 处理器 · TTS 状态 / 试音 / 设置 / 她侧语音消息（契约 §3 + 补丁 1-4 + T-E）。

get_tts_status → tts_status（明细全量下发，前端不从 get_settings 读）；
tts_preview → tts_audio / tts_skip（preview=true，不落 messages；可指定强制引擎）；
tts_set 白名单逐键写 config 并持久化，回 tts_status；
tts_make_voice {message_id} → 手动把她的文字回复转成语音消息 → tts_voice_ready /
tts_voice_failed{reason}。处理器内不内联跑重活：合成由 TTSManager 后台任务完成，
回执经 _push_ws 广播（断线重连收得到）。
"""
import logging
import time

from app import composition as C
from app import tasks
from app.ws import ws_message, _send, _safe_send, _push_ws

logger = logging.getLogger(__name__)

_ENGINES = ("auto", "local", "fallback", "off")
_PREVIEW_ENGINES = ("local", "fallback")
# tts_set 白名单：只认这些键，不认识的一律忽略（不整段覆盖，避免清空未传字段）
_LOCAL_KEYS = ("base_url", "fallback_base_url", "voice", "fallback_voice",
               "response_format", "emo_vector", "auto_start",
               "idle_shutdown_s", "start_timeout_s")
# 数值钳制区间：空闲关闭秒数 60~3600；启动轮询上限 20~180
_LOCAL_NUM_RANGES = {
    "idle_shutdown_s": (60, 3600),
    "start_timeout_s": (20, 180),
}


def _clamp(value: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, value))


# 同一消息的语音消息合成在途登记（2026-12-13 修「一键两任务」）：
# 真机点一次「转成语音」发出两条 tts_make_voice（前端重复触发 / 多端同点），
# 后端各起一个任务 → 在途 2/2、落两条 0:00 空气泡。这里按 message_id 去重，
# 已有任务在跑就只回一帧 progress，不再起第二个任务（多端也共享这份登记）。
_VOICE_INFLIGHT: set = set()


async def _voice_job_tracked(message_id: int) -> None:
    try:
        await C.tts_voice_job(message_id)
    finally:
        _VOICE_INFLIGHT.discard(message_id)


@ws_message("get_tts_status")
async def h_get_tts_status(ws, _payload):
    await _safe_send(ws, _send("tts_status", await C.tts.status()))


@ws_message("tts_preview")
async def h_tts_preview(ws, payload):
    text = (payload.get("text") or "").strip()
    if not text:
        text = C.config.get("tts.preview_text", "") or ""
    force_engine = payload.get("engine") or None
    if force_engine not in _PREVIEW_ENGINES:
        force_engine = None
    result = await C.tts.preview(text, engine=force_engine)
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
        # disabled / empty 不推角标（契约 §3.4 / §3.3）
        if reason not in ("disabled", "empty"):
            await _push_ws("tts_skip", {
                "message_id": None, "reason": reason, "preview": True})


@ws_message("tts_make_voice")
async def h_tts_make_voice(ws, payload):
    try:
        message_id = int(payload.get("message_id"))
    except (TypeError, ValueError):
        await _safe_send(ws, _send("tts_voice_failed",
                                   {"message_id": None, "reason": "error"}))
        return
    # 语音消息独立闸：关着显式回 disabled（不静默成功/静默失败）
    if not bool(C.config.get("tts.voice_message_enabled", True)):
        await _safe_send(ws, _send("tts_voice_failed",
                                   {"message_id": message_id, "reason": "disabled"}))
        return
    # 同一消息已在合成：不重复起任务，只回一帧 progress（前端据此继续显示「生成中」）
    if message_id in _VOICE_INFLIGHT:
        await _safe_send(ws, _send("tts_voice_progress",
                                   {"message_id": message_id, "phase": "synthesizing"}))
        return
    # 绝不内联 await：后台任务合成，完成/失败均经 _push_ws 广播
    _VOICE_INFLIGHT.add(message_id)
    tasks.spawn(_voice_job_tracked(message_id), "tts_voice_message")


@ws_message("tts_set")
async def h_tts_set(ws, payload):
    updates: dict = {}
    if "enabled" in payload:
        updates["enabled"] = bool(payload["enabled"])
    if "voice_message_enabled" in payload:
        updates["voice_message_enabled"] = bool(payload["voice_message_enabled"])
    if "volume" in payload:
        try:
            updates["volume"] = _clamp(float(payload["volume"]), 0.0, 1.0)
        except (TypeError, ValueError):
            pass
    if "engine" in payload and payload["engine"] in _ENGINES:
        updates["engine"] = payload["engine"]
    if "speed_factor" in payload:
        try:
            updates["speed_factor"] = _clamp(float(payload["speed_factor"]), 0.5, 2.0)
        except (TypeError, ValueError):
            pass

    l_in = payload.get("local")
    if isinstance(l_in, dict):
        l_updates = {k: l_in[k] for k in _LOCAL_KEYS if k in l_in}
        if "auto_start" in l_updates:
            l_updates["auto_start"] = bool(l_updates["auto_start"])
        for num_key, (lo, hi) in _LOCAL_NUM_RANGES.items():
            if num_key in l_updates:
                try:
                    l_updates[num_key] = int(_clamp(float(l_updates[num_key]), lo, hi))
                except (TypeError, ValueError):
                    l_updates.pop(num_key, None)
        if l_updates:
            updates["local"] = l_updates

    if updates:
        C.config.update({"tts": updates})
        C.config.save()
    await _safe_send(ws, _send("tts_status", await C.tts.status()))


@ws_message("tts_local_engine")
async def h_tts_local_engine(ws, payload):
    """本地引擎按需启停手动控制：`release` 只释放本程序自起的壳；`start` 触发
    ensure_ready(force=True)（auto_start 关也能手动拉起）。

    两动作都先回一条 s2c `tts_local_engine_result{action,ok,state,reason,elapsed_ms}`，
    再回 tts_status，并广播当前 tts_local_state 快照。
    """
    engine = getattr(C.tts, "local_engine", None)
    action = (payload or {}).get("action")
    result: dict = {}
    if engine is not None:
        started = time.monotonic()
        if action == "release":
            ok = await engine.release()
            result = {
                "action": "release",
                "ok": ok,
                "state": "stopped",
                "reason": None if ok else "not_owned",
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            }
        elif action == "start":
            ready = await engine.ensure_ready(force=True)
            result = {
                "action": "start",
                "ok": bool(ready.get("ok")),
                "state": ready.get("state"),
                "reason": ready.get("reason"),
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            }
    if result:
        await _safe_send(ws, _send("tts_local_engine_result", result))
    await _safe_send(ws, _send("tts_status", await C.tts.status()))
    if engine is not None:
        await _push_ws("tts_local_state", engine.state_payload())
