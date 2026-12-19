"""WS 处理器 · 主动行为：免打扰/状态查询/「看看她在干嘛」/轻回应（自 main.py 迁入）。

职责（04 章 / A 详设、硬约束 7）：免打扰状态机读写；proactive_reflect 后台
生成她的第一人称反思（绝不内联等待 LLM）；proactive_reaction 主动消息快捷
按钮的情绪修正（纯规则，批4 A5；增量自批5 走 emotion.drift.reactions.*）；
_proactive_status 供设置面板展示。
约束：dnd/proactive 单例与 reader/config/store 一律经 C 访问。
"""
import asyncio
from datetime import datetime, timedelta
import logging

from app import composition as C
from app import tasks
from app.ws import ws_message, _send, _safe_send, _push_ws

logger = logging.getLogger(__name__)


# ---- 主动行为（04/A 详设）：免打扰 + 「看看她在干嘛」+ 状态查询 ----
@ws_message("proactive_dnd")
async def h_proactive_dnd(ws, payload):
    C.dnd.set(str(payload.get("mode", "off")))
    await ws.send_json(_send("proactive_dnd_state", C.dnd.payload()))


@ws_message("get_proactive_dnd")
async def h_get_proactive_dnd(ws, payload):
    await ws.send_json(_send("proactive_dnd_state", C.dnd.payload()))


@ws_message("get_proactive_status")
async def h_get_proactive_status(ws, payload):
    await ws.send_json(_send("proactive_status", _proactive_status()))


@ws_message("proactive_reflect")
async def h_proactive_reflect(ws, payload):
    # 「看看她在干嘛」（硬约束 7）：后台生成，绝不内联等待 LLM
    tasks.spawn(_proactive_reflect(ws), "proactive_reflect")


@ws_message("proactive_reaction")
async def h_proactive_reaction(ws, payload):
    """主动消息轻回应（批4 A5）：气泡下快捷按钮的情绪小幅修正，纯规则零 LLM。

    回应正文不在这里——前端另发一条普通 `chat` 消息走正常聊天管线（她的回复
    由 LLM 正常生成）；批5 情绪参数化后按 kind 走 emotion.apply_event("reactions",
    kind=kind)，增量在 config emotion.drift.reactions.*（键缺失=静默忽略）。"""
    kind = str(payload.get("kind") or "")
    if C.emotion is None:
        return
    try:
        # P1：async 内禁止同步 writer.execute 堵 loop（同 shop 情绪联动手法）
        await asyncio.to_thread(C.emotion.apply_event, "reactions", kind=kind)
    except Exception as e:  # noqa: BLE001
        logger.warning("proactive_reaction emotion apply failed: %s", e)


async def _proactive_reflect(ws):
    """便宜模型第一人称反思最近事件 → 普通聊天消息进聊天区（只读、无副作用记忆）。"""
    try:
        text = await C.proactive.reflect()
    except Exception as e:  # noqa: BLE001
        logger.warning("Reflect task failed: %s", e)
        text = None
    if not text:
        await _safe_send(ws, {"type": "chat_system",
                              "payload": {"text": "（她在发呆，没想出要说什么）"}})
        return
    msg_id = await C.store.insert_message_async("assistant", text)
    await _push_ws("proactive_message", {"message_id": msg_id, "content": text,
                                         "action": "reflect", "urgency": "low"})


# ---- proactive_log 中文化映射（N21「她为什么没说话」消费 UI）----
# status 枚举见 db.py 表注释；reason 细分见 proactive/loop.py 各 _log 调用点
# （no_candidates/decided_not/low_confidence/empty_content/share_no_result +
#   AI 自由文本理由）。未知值原样透出不炸：未来新增状态前端仍可见。
_STATUS_LABELS = {
    "sent": "主动发来消息",
    "skip": "想过但没说话",
    "dnd_skipped": "免打扰中，没打扰你",
    "game_deferred": "你在玩游戏，她没打扰",
    "cooldown": "还在冷却间隔，没打扰",
    "night_capped": "深夜降频，没打扰你",
    "recent_chat": "刚聊过，先不打扰",
    "ai_fail": "想说点什么，但没想好",
    "dedup_blocked": "同类话刚说过，没重复",
    "send_failed": "想说了，但没送出去",
}
_REASON_LABELS = {
    "no_candidates": "没有想说的由头",
    "decided_not": "想想还是算了",
    "low_confidence": "不太有把握，先不说",
    "empty_content": "没想出合适的话",
    "share_no_result": "想分享点什么，没找到合适的",
}
RECENT_LOG_LIMIT = 10  # 「她最近的动态」条数上限（设置面板一屏可见即可）


def _log_text(status: str, reason: str | None) -> str:
    """一条 proactive_log 的中文化描述：reason 细分优先，AI 自由文本理由原样透出。"""
    base = _STATUS_LABELS.get(status, status or "未知")
    if reason:
        detail = _REASON_LABELS.get(reason, reason)
        if detail != base:
            return f"{base}：{detail}"
    return base


def _local_hm(ts, utc_offset: timedelta) -> str:
    """UTC 时间戳 → 本地「MM-DD HH:MM」；解析失败原样返回（防御，不炸面板）。"""
    try:
        return (datetime.strptime(str(ts), "%Y-%m-%d %H:%M:%S")
                + utc_offset).strftime("%m-%d %H:%M")
    except ValueError:
        return str(ts or "")


def _proactive_status(reader=None, config=None, dnd=None) -> dict:
    """设置面板展示：开关/周期/免打扰/上次主动/今日主动条数 + 她最近的动态。

    参数可注入（单测隔离 composition 单例）；缺省走 C.*。"""
    reader = reader if reader is not None else C.reader
    config = config if config is not None else C.config
    dnd = dnd if dnd is not None else C.dnd
    row = reader.query_one(
        "SELECT created_at FROM proactive_log WHERE status='sent' ORDER BY id DESC LIMIT 1")
    # "今天"按本地日口径（铁律 6 双时钟；与 token_stats 口径一致）：
    # created_at 为 UTC，先换算本地零点对应的 UTC 时刻再比较
    now_local = datetime.now()
    utc_offset = now_local - datetime.utcnow()
    local_midnight_utc = (now_local.replace(hour=0, minute=0, second=0, microsecond=0)
                          - utc_offset)
    today = reader.query_one(
        "SELECT COUNT(*) c FROM proactive_log WHERE status='sent' AND created_at>=?",
        (local_midnight_utc.strftime("%Y-%m-%d %H:%M:%S"),))
    # 「她为什么没说话」：每周期全量日志的中文化消费（原实现只回 last_sent_at/
    # sent_today 统计，真实库日志用户完全不可见）。created_at 转本地时间在此统一
    # 做掉，前端零换算直显。
    log_rows = reader.query(
        "SELECT status, reason, created_at FROM proactive_log ORDER BY id DESC LIMIT ?",
        (RECENT_LOG_LIMIT,))
    recent_log = [{"time": _local_hm(r["created_at"], utc_offset),
                   "text": _log_text(r["status"], r["reason"])}
                  for r in log_rows]
    return {"enabled": bool(config.get("proactive.enabled", True)),
            "interval_min": config.get("proactive.interval_min", 15),
            "dnd": dnd.payload(),
            "last_sent_at": row["created_at"] if row else None,
            "sent_today": today["c"] if today else 0,
            "recent_log": recent_log}
