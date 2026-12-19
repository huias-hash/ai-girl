"""WS 处理器 · 语音输入（ASR）与音频库（契约 §3，2026-12-07）。

职责：voice_input 四闸校验 + 落盘落库 + 后台识别；retry_audio 幂等重跑；
音频库 list/collect/favorite/delete/send_audio；voice_status 额度上报。
约束（铁律 1/2/3）：ASR 一律 tasks.spawn 后台，处理器内不内联 await；识别失败
绝不丢音频与消息行；时长/字节/魔数服务端再校验，不信前端。audio_clips 的 SQL
只在 audio.py，messages 的 SQL 只在 store.py。
"""
import asyncio
import base64
import binascii
import hashlib
import logging

from app import composition as C
from app.ws import ws_message, _send, _safe_send, _push_ws
from app import tasks
from asr import get_engine, ASRError
from audio import wav_info, is_wav
from app.chat_pipeline import spawn_chat_generation

logger = logging.getLogger(__name__)

PLACEHOLDER_PENDING = "［语音识别中…］"
PLACEHOLDER_FAILED = "［语音识别失败］"


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _abs_url(rel_file: str) -> str:
    """相对 /audio/<name> → 绝对地址（铁律 7：禁止 file:// 相对路径）。"""
    return f"{C.BASE_URL}{rel_file}" if rel_file else ""


async def _error(ws, code: str, message: str) -> None:
    await ws.send_json({"type": "error", "payload": {"code": code, "message": message}})


# ------------------------------------------------------------------
# 后台识别（tasks.spawn，禁止内联 await ASR）
# ------------------------------------------------------------------
async def _run_asr(ws, message_id: int, clip_id: int, rel_file: str,
                   duration_ms: int) -> None:
    """后台跑 ASR：成功回填转写 + 推 voice_done + 触发聊天主链；失败保留音频与
    消息行，正文置失败占位，推 voice_failed。

    回执走 `_push_ws` 广播而非绑死发起时的 ws：识别最长可能拖到 ~90s，期间用户
    断线重连（后端重启/窗口重开）仍能从任一活跃连接收到结果（D2）。
    """
    file_path = C.audio.abs_path(rel_file)
    try:
        engine = get_engine(C.config)
        result = await engine.transcribe(file_path)
        text = (result.get("text") or "").strip()
        dur = result.get("duration_ms") or duration_ms
        # 闸：ASR 回传时长超上限 → 拒绝，不写 transcript（设计 §9.1 #3）
        max_ms = int(C.config.get("voice.max_input_s", 60) or 60) * 1000
        if dur > max_ms:
            raise ASRError("too_long", retryable=False, detail="ASR 返回时长超限")
        # 空转写（静音/噪声）不送模型：按失败走，不触发聊天主链（D1 防御）
        if not text:
            await C.store.update_message_text_async(message_id, PLACEHOLDER_FAILED)
            await _push_ws("voice_failed", {
                "message_id": message_id, "reason": "unknown", "audio_id": clip_id})
            return
        await C.store.update_message_text_async(message_id, text, content_type="voice")
        # 同步重活挪线程池（D3）：与 messages 更新走 async 通道的口径一致
        await asyncio.to_thread(C.audio.update_transcript, clip_id, text)
        await _push_ws("voice_done", {
            "message_id": message_id, "text": text, "duration_ms": dur,
            "audio_url": _abs_url(rel_file),
            "seconds": round((result.get("seconds") or dur / 1000.0), 3),
            "model": result.get("model", ""),
            "tier": result.get("tier", "free"),
            "realname_required": bool(result.get("realname_required", False))})
        # 触发聊天主链：转写文本当普通用户消息；行已在 voice_input 写过，不重插、
        # 不发 chat_ack（契约 §5）。
        spawn_chat_generation(ws, text, [], voice_message_id=message_id)
    except ASRError as e:
        logger.warning("ASR 失败 msg=%s reason=%s: %s", message_id, e.reason, e)
        await C.store.update_message_text_async(message_id, PLACEHOLDER_FAILED)
        await _push_ws("voice_failed", {
            "message_id": message_id, "reason": e.reason, "audio_id": clip_id,
            "realname_required": bool(getattr(e, "realname_required", False)),
            "detail": str(e)})
    except Exception as e:  # noqa: BLE001  兜底：任何未预期异常都不丢音频/消息行
        logger.exception("ASR 后台任务异常 msg=%s", message_id)
        await C.store.update_message_text_async(message_id, PLACEHOLDER_FAILED)
        await _push_ws("voice_failed", {
            "message_id": message_id, "reason": "unknown", "audio_id": clip_id,
            "realname_required": False, "detail": str(e)})


# ------------------------------------------------------------------
# 语音输入
# ------------------------------------------------------------------
@ws_message("voice_input")
async def h_voice_input(ws, payload):
    # 闸 0：总开关
    if not C.config.get("voice.enabled", False):
        await _error(ws, "voice_disabled", "语音输入未开启")
        return

    data_url = str(payload.get("data_url") or "")
    try:
        duration_ms_in = int(payload.get("duration_ms") or 0)
    except (TypeError, ValueError):
        duration_ms_in = 0

    # 闸 1：base64 可解（解不开不落盘不落库）
    try:
        _head, b64 = data_url.split(",", 1)
        raw = base64.b64decode(b64, validate=True)
    except (ValueError, binascii.Error, IndexError, AttributeError):
        await _error(ws, "voice_invalid", "音频数据无效")
        return

    # 闸 2：字节硬限
    max_bytes = int(C.config.get("voice.max_bytes", 2_500_000) or 0)
    if max_bytes and len(raw) > max_bytes:
        await _error(ws, "voice_too_large", "音频文件过大")
        return

    # 闸 3：RIFF/WAVE 魔数
    if not is_wav(raw):
        await _error(ws, "voice_invalid", "仅支持 WAV 音频")
        return

    # 闸 4：时长（前端上报与字节反推任一超限即拒）
    info = wav_info(raw)
    max_s = int(C.config.get("voice.max_input_s", 60) or 60)
    max_ms = max_s * 1000
    byte_ms = info["duration_ms"] if info else 0
    if duration_ms_in > max_ms or byte_ms > max_ms:
        await _error(ws, "voice_too_long", "语音时长超出上限")
        return

    # 当日秒数额度（daily_max_seconds=0 不限）
    daily_max = int(C.config.get("voice.daily_max_seconds", 1800) or 0)
    if daily_max > 0 and await asyncio.to_thread(C.audio.daily_used_ms) >= daily_max * 1000:
        await _error(ws, "voice_quota", "今日语音额度已用完")
        return

    duration_ms = duration_ms_in or byte_ms

    # 落盘走线程池（5MB 级同步写盘会卡事件循环，同 _save_images_async 范式）
    rel_file = await asyncio.to_thread(C.audio.write_user_file, raw)
    file_hash = hashlib.sha256(raw).hexdigest()
    clip_id = await asyncio.to_thread(
        C.audio.add_clip, rel_file=rel_file, source="user", transcript="",
        duration_ms=duration_ms, file_hash=file_hash)
    msg_id = await C.store.insert_message_async(
        "user", PLACEHOLDER_PENDING, content_type="voice", audio_id=clip_id)
    await asyncio.to_thread(C.audio.bind_message, clip_id, msg_id)

    await _safe_send(ws, _send("voice_accepted", {
        "message_id": msg_id, "audio_id": clip_id, "duration_ms": duration_ms}))
    tasks.spawn(_run_asr(ws, msg_id, clip_id, rel_file, duration_ms),
                "asr_recognize")


@ws_message("retry_audio")
async def h_retry_audio(ws, payload):
    message_id = _int(payload.get("message_id"))
    if not message_id:
        await _error(ws, "voice_invalid", "缺少消息 id")
        return
    clip = await asyncio.to_thread(C.audio.get_by_message_id, message_id)
    if clip is None:
        await _error(ws, "audio_not_found", "找不到该语音")
        return
    if (clip["transcript"] or "").strip():
        # 幂等：已识别成功，直接回 voice_done
        await _safe_send(ws, _send("voice_done", {
            "message_id": message_id, "text": clip["transcript"],
            "duration_ms": clip["duration_ms"], "audio_url": _abs_url(clip["file"])}))
        return
    tasks.spawn(_run_asr(ws, message_id, clip["id"], clip["file"],
                         clip["duration_ms"]), "asr_retry")


@ws_message("get_voice_status")
async def h_get_voice_status(ws, _payload):
    enabled = bool(C.config.get("voice.enabled", False))
    max_s = int(C.config.get("voice.max_input_s", 60) or 60)
    max_bytes = int(C.config.get("voice.max_bytes", 2_500_000) or 0)
    daily_max = int(C.config.get("voice.daily_max_seconds", 1800) or 0)
    used_seconds = await asyncio.to_thread(C.audio.daily_used_ms) // 1000
    # daily_max_seconds=0 不限；remaining_seconds 用 -1 表示不限
    remaining = -1 if daily_max <= 0 else max(0, daily_max - used_seconds)
    await _safe_send(ws, _send("voice_status", {
        "enabled": enabled, "max_input_s": max_s, "max_bytes": max_bytes,
        "daily_max_seconds": daily_max, "used_seconds": used_seconds,
        "remaining_seconds": remaining}))


# ------------------------------------------------------------------
# 音频库面板
# ------------------------------------------------------------------
@ws_message("list_audio")
async def h_list_audio(ws, payload):
    try:
        limit = int(payload.get("limit") or 100)
    except (TypeError, ValueError):
        limit = 100
    items = []
    rows = await asyncio.to_thread(C.audio.list_items, limit)
    for r in rows:
        items.append({
            "id": r["id"], "name": r["name"], "url": _abs_url(r["file"]),
            "transcript": r["transcript"], "duration_ms": r["duration_ms"],
            "source": r["source"], "is_favorite": bool(r["is_favorite"]),
            "use_count": r["use_count"], "message_id": r["message_id"],
            "created_at": r["created_at"],
        })
    await _safe_send(ws, _send("audio_list", {"items": items}))


@ws_message("collect_audio")
async def h_collect_audio(ws, payload):
    message_id = _int(payload.get("message_id"))
    msg = await asyncio.to_thread(C.store.get_message, message_id) if message_id else None
    if not msg or not msg.get("audio_id"):
        await _error(ws, "audio_not_found", "该消息没有可收藏的音频")
        return
    clip = await asyncio.to_thread(C.audio.get, msg["audio_id"])
    if clip is None:
        await _error(ws, "audio_not_found", "音频不存在或已删除")
        return
    result = await asyncio.to_thread(
        C.audio.collect_clip, clip["id"], transcript=clip["transcript"],
        name=str(payload.get("name") or ""))
    if result is None:
        await _error(ws, "audio_not_found", "音频不存在或已删除")
        return
    await _safe_send(ws, _send("audio_collected", {
        "ok": True, "id": result["id"], "name": result.get("name"),
        "duplicate": result.get("duplicate", False)}))


@ws_message("favorite_audio")
async def h_favorite_audio(ws, payload):
    clip_id = _int(payload.get("id"))
    favorite = bool(payload.get("favorite"))
    res = await asyncio.to_thread(C.audio.set_favorite, clip_id, favorite)
    if res is None:
        await _error(ws, "audio_not_found", "音频不存在或已删除")
        return
    await _safe_send(ws, _send("audio_favorited", {
        "ok": True, "id": clip_id, "is_favorite": bool(res["is_favorite"])}))


@ws_message("delete_audio")
async def h_delete_audio(ws, payload):
    clip_id = _int(payload.get("id"))
    ok = await asyncio.to_thread(C.audio.soft_delete, clip_id)
    await _safe_send(ws, _send("audio_deleted", {"ok": ok, "id": payload.get("id")}))


@ws_message("send_audio")
async def h_send_audio(ws, payload):
    """从音频库拉取再发送：不重跑 ASR（transcript 已在库里）。"""
    clip_id = _int(payload.get("id"))
    clip = await asyncio.to_thread(C.audio.get, clip_id)
    if clip is None:
        await _error(ws, "audio_not_found", "音频不存在或已删除")
        return
    text = (clip["transcript"] or "").strip()
    if not text:
        # 空转写（识别失败/空音频）不插消息行、不送模型（D1 防御）
        await _error(ws, "audio_failed", "这条语音没有可发送的文字")
        return
    await C.audio.mark_used_async(clip["id"])
    msg_id = await C.store.insert_message_async(
        "user", text, content_type="voice", audio_id=clip["id"])
    await _safe_send(ws, _send("voice_done", {
        "message_id": msg_id, "text": text, "duration_ms": clip["duration_ms"],
        "audio_url": _abs_url(clip["file"])}))
    # 补充回执（voice_done 是主气泡通道；audio_sent 仅作 ack）
    await _safe_send(ws, _send("audio_sent", {
        "ok": True, "id": clip["id"], "message_id": msg_id}))
    spawn_chat_generation(ws, text, [], voice_message_id=msg_id)
