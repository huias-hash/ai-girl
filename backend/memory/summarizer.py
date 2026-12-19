"""事件总结器：把"几天前几万 token 之前"的对话压缩成事件摘要（用户拍板的摘要层）。

触发（后台异步，绝不阻塞回复）：
- 未摘要消息累计 ≥ 阈值（memory.summary.threshold，默认 40 条）
- 或每日首次聊天时把昨天的余量结掉（memory.summary.daily=true）

产出：events 表一条 `event_summary` 事件——
- session_id 联动会话
- source_ids=[起始消息id, 结束消息id] 联动消息区间
- payload.summary = 几句话的总结（供提示词"过往的日子"段注入）
水位线存 settings 表（key=summary.watermark），重启不丢、不重复总结。
"""
import asyncio
import json
import logging
import sqlite3
from datetime import date

from core.llm_json import parse_json_block

logger = logging.getLogger(__name__)

WATERMARK_KEY = "summary.watermark"  # 值 JSON: {"last_id": int, "date": "YYYY-MM-DD"}
TRANSCRIPT_CAP = 80                  # 每条消息截断长度
SUMMARY_TIMEOUT = 25.0

_MOODS = {"happy", "warm", "tense", "angry", "sad", "mixed", "neutral"}
_MOOD_CN = {"happy": "开心", "warm": "温馨", "tense": "紧绷", "angry": "生气",
            "sad": "低落", "mixed": "五味杂陈", "neutral": "平淡"}


def _parse_summary(raw: str) -> tuple[str, str, list[str], int, int]:
    """LLM 输出 → (summary, mood, topics, happy, angry)。

    新契约是 JSON（summary/mood/topics/happy/angry）；老模型吐纯文本时整段当
    摘要兜底（mood=neutral），保证总结链永不断。"""
    from core.llm_json import parse_json_block as _pjson
    raw = (raw or "").strip()
    try:
        data = _pjson(raw)
    except Exception:  # noqa: BLE001
        data = None
    if isinstance(data, dict) and str(data.get("summary") or "").strip():
        def _int(v):
            try:
                return max(0, int(v))
            except (TypeError, ValueError):
                return 0
        mood = str(data.get("mood") or "neutral").strip().lower()
        if mood not in _MOODS:
            mood = "neutral"
        topics = [str(t).strip()[:12] for t in (data.get("topics") or [])
                  if str(t).strip()][:3]
        return (str(data["summary"]).strip()[:500], mood, topics,
                _int(data.get("happy")), _int(data.get("angry")))
    return raw[:500], "neutral", [], 0, 0


class EventSummarizer:
    def __init__(self, config, writer, reader, model_getter):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.model_getter = model_getter

    # ---- 水位线 ----
    def _watermark(self) -> dict:
        row = self.reader.query_one("SELECT value FROM settings WHERE key=?", (WATERMARK_KEY,))
        if not row:
            return {"last_id": 0, "date": ""}
        try:
            return json.loads(row["value"])
        except (ValueError, TypeError):
            return {"last_id": 0, "date": ""}

    def _set_watermark(self, last_id: int):
        value = json.dumps({"last_id": last_id, "date": date.today().isoformat()},
                           ensure_ascii=False)

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (WATERMARK_KEY, value))
        self.writer.execute(_do)

    def pending(self) -> tuple[int, int]:
        """(未摘要消息数, 最大消息id)。牌桌对话不进摘要（2026-09-09 定案：游戏只以事件存在）。"""
        wm = self._watermark()["last_id"]
        row = self.reader.query_one(
            "SELECT COUNT(*) c, COALESCE(MAX(id),0) m FROM messages "
            "WHERE is_deleted=0 AND game_session_id IS NULL "
            "AND id>? AND role IN ('user','assistant')", (wm,))
        return row["c"], row["m"]

    # ---- 触发 ----
    async def maybe_summarize(self):
        """每次交谈后调用：达到阈值或跨天则总结一次（每次至多一段，不贪多）。"""
        threshold = int(self.cfg.get("memory.summary.threshold", 40))
        daily = bool(self.cfg.get("memory.summary.daily", True))
        count, max_id = self.pending()
        wm = self._watermark()
        crossed_day = daily and wm.get("date") != date.today().isoformat() and count > 0
        if count < threshold and not (crossed_day and count >= 5):
            return
        await self.summarize_pending()

    async def summarize_pending(self):
        """把水位线之后的全部消息压成一条 event_summary 事件。"""
        model = self.model_getter() if self.model_getter else None
        if model is None:
            logger.info("Summarizer skipped: no model")
            return
        wm = self._watermark()["last_id"]
        rows = self.reader.query(
            "SELECT id, role, content FROM messages "
            "WHERE is_deleted=0 AND game_session_id IS NULL "
            "AND id>? AND role IN ('user','assistant') "
            "ORDER BY id ASC", (wm,))
        if not rows:
            return
        # 取"最旧"的一窗（修复体检 P2 杂项：原取最后 120 条却把水位推到最后，
        # 中间消息永失摘要；现在从最旧起每周期消化一窗，其余下个周期继续）
        window = rows[:120]
        transcript = "\n".join(
            f"{'用户' if r['role'] == 'user' else '她'}：{r['content'][:TRANSCRIPT_CAP]}"
            for r in window)
        prompt = [
            {"role": "system",
             "content": "你是对话总结器。把这段对话压缩成 2~4 句的客观摘要（第三人称，"
                        "写发生了什么、聊了什么话题、有什么值得日后想起的事）。"
                        "只输出 JSON 对象：{\"summary\":\"摘要\","
                        "\"mood\":\"happy|warm|tense|angry|sad|mixed|neutral\","
                        "\"topics\":[\"主题标签，最多3个，如 约定/游戏/心事\"],"
                        "\"happy\":这段里开心事件的个数,\"angry\":不愉快事件的个数}。"},
            {"role": "user", "content": transcript},
        ]
        try:
            raw = await asyncio.wait_for(
                model.complete(prompt, purpose="事件摘要"), SUMMARY_TIMEOUT)
        except Exception as e:  # noqa: BLE001
            logger.warning("Summarize failed (keep watermark): %s", e)
            return
        # 空输出不推水位：多见于杂务模型对纯文本提示返回空 content
        # （如 vision-exp 类快照）——留着水位下轮重试，但必须喊出来
        summary, mood, topics, happy, angry = _parse_summary(raw)
        if not summary:
            logger.warning("Summarize returned EMPTY output (model=%s), keep watermark",
                           getattr(model, "model_name", "?"))
            return
        start_id, end_id = window[0]["id"], window[-1]["id"]
        await self.store_insert_event(summary, start_id, end_id, len(window),
                                mood=mood, topics=topics, happy=happy, angry=angry)
        self._set_watermark(end_id)
        logger.info("Event summary written: messages %d~%d (%d 条, 积压 %d 条, mood=%s)",
                    start_id, end_id, len(window), len(rows) - len(window), mood)

    async def store_insert_event(self, summary: str, start_id: int, end_id: int, count: int,
                           mood: str = "neutral", topics: list[str] | None = None,
                           happy: int = 0, angry: int = 0):
        """events 落点：session_id 联动会话，source_ids 联动消息区间；
        mood/topics/happy/angry 供"快乐多还是生气多"式聚合查询（09-11）。"""
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO events (session_id, type, importance, payload, "
                "source_table, source_ids) "
                "VALUES ((SELECT id FROM sessions WHERE is_active=1), "
                "'event_summary', 2, ?, 'messages', ?)",
                (json.dumps({"summary": summary, "start_id": start_id,
                             "end_id": end_id, "count": count,
                             "mood": mood, "topics": topics or [],
                             "happy": happy, "angry": angry},
                            ensure_ascii=False),
                 json.dumps([start_id, end_id])))
            return cur.lastrowid
        await self.writer.execute_async(_do)
