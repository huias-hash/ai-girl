"""统一数据访问层（仓储）：消息 / 记忆 / 收藏的 SQL 只写在这里。

模块化约束：业务模块（games/、memory/、main 装配层）不直接拼 INSERT/UPDATE
语句，一律调用本模块；表结构变化只改 db.py + store.py 两处。

- 写操作走 DatabaseWriter 单写队列；读走 Reader。
- session_id 由装配层注入一次（应用启动时已知活跃会话），调用方不必到处传。
"""
import hashlib
import json
import logging
import os
import sqlite3
from datetime import datetime
from typing import Optional

from emotion import normalize_emotion
from memory.fts_text import index_text

logger = logging.getLogger(__name__)

# P0-3 B 方案（2026-12-06）：可移植明文 JSON 导出/导入。只搬人能读懂的内容，
# 不搬密文库、db.key、config 里的 API Key。
# P3（2026-12-09）：schema 1 → 2。新增同步段 messages/summaries/relationship/
# emotion_state/economy/transactions/stickers/audio_clips/settings；旧 v1 消费者
# 忽略未知段即可，导入侧对缺失段天然兜底，故仅升小版本号。
PORTABLE_FORMAT = "aigirl-portable-export"
PORTABLE_SCHEMA = 2

# 导出侧防御性剥离：任何落在这些键名上的值都不进 JSON（本项目业务表本就不带
# 这些列，属双保险；匹配不区分大小写）。
_SENSITIVE_KEYS = {
    "api_key", "apikey", "secret_key", "access_token", "refresh_token",
    "password", "passwd", "token", "secret", "db_key", "authorization",
}

# settings 表不同步的键类：运行态水位/计数器/迁移旗标/本机免打扰档（各端自持，
# 跨端搬过来会顶掉本地进度或重复触发）。按键名小写子串匹配。
_SETTING_SKIP_SUBSTR = (
    "watermark", "last_batch", "last_sediment", "last_game_event",
    "last_diary", "overall_at_count", "dnd", "migration.", "fts_rebuilt",
)


def _strip_sensitive(item: dict) -> dict:
    """剥掉敏感键（按键名小写精确匹配；世界书关键词键名是 keys，不在此列）。"""
    return {k: v for k, v in item.items() if k.lower() not in _SENSITIVE_KEYS}


def _setting_syncable(key: str) -> bool:
    """settings 段是否允许跨端同步。

    排除：① 密钥/令牌类键名（子串匹配，覆盖 api_key/secret/token/password…）；
    ② 运行态水位/计数/迁移旗标/免打扰档（_SETTING_SKIP_SUBSTR）；
    ③ 值是本机绝对路径（X:\\…）的——路径各端不同，搬过来即失效。
    用户偏好类键（未来加入）默认放行。
    """
    kl = str(key).lower()
    if kl in _SENSITIVE_KEYS:
        return False
    if any(s in kl for s in ("api_key", "apikey", "secret", "token",
                             "password", "passwd", "db_key", "authorization")):
        return False
    if any(s in kl for s in _SETTING_SKIP_SUBSTR):
        return False
    return True


def _setting_value_syncable(value) -> bool:
    v = str(value or "")
    if len(v) >= 3 and v[1] == ":" and v[2] in ("\\", "/"):  # Windows 盘符路径
        return False
    return True


def _fingerprint(section: str, payload: dict) -> str:
    """稳定指纹：同一段内容在新旧库哈希一致，用于重复导入去重。"""
    canon = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(f"{section}|{canon}".encode("utf-8")).hexdigest()


def _memory_fp_payload(item: dict) -> dict:
    return {"kind": item.get("kind"), "content": item.get("content"),
            "keywords": item.get("keywords") or "", "due_at": item.get("due_at")}


def _wb_fp_payload(item: dict) -> dict:
    return {"name": item.get("name"), "content": item.get("content"),
            "keys": item.get("keys") or [], "match_mode": item.get("match_mode")}


def _message_fp_payload(item: dict) -> dict:
    return {"role": item.get("role"), "content": item.get("content"),
            "content_type": item.get("content_type"), "thought": item.get("thought"),
            "timestamp": item.get("timestamp")}


def _summary_fp_payload(item: dict) -> dict:
    return {"persona_id": item.get("persona_id"), "type": item.get("type"),
            "summary_date": item.get("summary_date")}


def _canon_id(value) -> Optional[str]:
    """跨端/落库口径归一：数值 id 落库后可能读回 TEXT，指纹统一按字符串比较。

    None / 空串 → None；数值 → 整数串；其余 → 原串。避免 int 263 与 str "263"
    算出两个指纹造成重复计 inserted。
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(int(value))
    return str(value).strip()


def _tx_fp_payload(item: dict) -> dict:
    return {"type": item.get("type"), "amount": _as_int(item.get("amount"), 0),
            "balance_after": _as_int(item.get("balance_after"), 0),
            "description": item.get("description") or "",
            "source_event_id": _canon_id(item.get("source_event_id")),
            "game_session_id": _canon_id(item.get("game_session_id")),
            "created_at": item.get("created_at")}


def _sticker_fp_payload(item: dict) -> dict:
    return {"name": item.get("name"), "file_hash": item.get("file_hash")}


def _audio_fp_payload(item: dict) -> dict:
    # 区分实例：file basename + 时长 + file_hash；name 常为空，不能作为区分字段。
    file = item.get("file") or ""
    base = os.path.basename(file) if file else ""
    return {"file_hash": item.get("file_hash"), "file": base,
            "duration_ms": _as_int(item.get("duration_ms"), 0),
            "source": item.get("source"), "name": item.get("name") or ""}


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


class Store:
    def __init__(self, writer, reader, session_id_provider):
        self.writer = writer
        self.reader = reader
        # session_id_provider: () -> int，避免模块加载顺序问题
        self._sid = session_id_provider

    @property
    def session_id(self) -> int:
        return self._sid()

    # ------------------------------------------------------------------
    # 消息
    # ------------------------------------------------------------------
    def _insert_message_fn(self, role: str, content: str, *, model: str = None,
                           prompt_tokens: int = 0, completion_tokens: int = 0,
                           asset_ids: Optional[list] = None,
                           game_session_id: Optional[int] = None,
                           game_round_id: Optional[int] = None,
                           thought: Optional[str] = None,
                           content_type: str = "text",
                           audio_id: Optional[int] = None,
                           voice_of_message_id: Optional[int] = None):
        """insert_message 的写闭包（同步/异步两个入口共用，逻辑单源）。"""
        asset_json = json.dumps(asset_ids, ensure_ascii=False) if asset_ids else None

        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO messages (session_id, role, content, content_type, audio_id, "
                "model, prompt_tokens, completion_tokens, asset_ids, game_session_id, "
                "game_round_id, thought, voice_of_message_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self.session_id, role, content, content_type or "text", audio_id,
                 model, prompt_tokens,
                 completion_tokens, asset_json, game_session_id, game_round_id,
                 thought or "",
                 int(voice_of_message_id) if voice_of_message_id is not None else None))
            return cur.lastrowid
        return _do

    def insert_message(self, role: str, content: str, *, model: str = None,
                       prompt_tokens: int = 0, completion_tokens: int = 0,
                       asset_ids: Optional[list] = None,
                       game_session_id: Optional[int] = None,
                       game_round_id: Optional[int] = None,
                       thought: Optional[str] = None,
                       content_type: str = "text",
                       audio_id: Optional[int] = None,
                       voice_of_message_id: Optional[int] = None) -> int:
        return self.writer.execute(self._insert_message_fn(
            role, content, model=model, prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens, asset_ids=asset_ids,
            game_session_id=game_session_id, game_round_id=game_round_id,
            thought=thought, content_type=content_type, audio_id=audio_id,
            voice_of_message_id=voice_of_message_id))

    async def insert_message_async(self, role: str, content: str, *, model: str = None,
                                   prompt_tokens: int = 0, completion_tokens: int = 0,
                                   asset_ids: Optional[list] = None,
                                   game_session_id: Optional[int] = None,
                                   game_round_id: Optional[int] = None,
                                   thought: Optional[str] = None,
                                   content_type: str = "text",
                                   audio_id: Optional[int] = None,
                                   voice_of_message_id: Optional[int] = None) -> int:
        """聊天热路径专用（重构方案 2.3）：等价 insert_message，但 await 单写队列，
        写拥堵时不再阻塞事件循环。仅限 async 上下文调用。"""
        return await self.writer.execute_async(self._insert_message_fn(
            role, content, model=model, prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens, asset_ids=asset_ids,
            game_session_id=game_session_id, game_round_id=game_round_id,
            thought=thought, content_type=content_type, audio_id=audio_id,
            voice_of_message_id=voice_of_message_id))

    def insert_event(self, event_type: str, payload: dict, *, importance: int = 2,
                     source_table: Optional[str] = None,
                     source_ids: Optional[list] = None,
                     actor: str = "user") -> int:
        """事件总线之外的直接事件落点（游戏开局/对局总结等），供检索与联动。

        actor：触发源标记（'user' 默认 / 'assistant' 她自己主动，防自触发过滤用）。
        """

        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO events (session_id, type, importance, payload, source_table, source_ids, actor) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.session_id, event_type, importance,
                 json.dumps(payload, ensure_ascii=False),
                 source_table,
                 json.dumps(source_ids, ensure_ascii=False) if source_ids else None,
                 actor))
            return cur.lastrowid
        return self.writer.execute(_do)

    async def insert_event_async(self, event_type: str, payload: dict, *,
                                 importance: int = 2,
                                 source_table: Optional[str] = None,
                                 source_ids: Optional[list] = None,
                                 actor: str = "user") -> int:
        """insert_event 的异步版：口径一致，写拥堵不卡事件循环（async 链专用）。"""
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO events (session_id, type, importance, payload, source_table, source_ids, actor) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.session_id, event_type, importance,
                 json.dumps(payload, ensure_ascii=False),
                 source_table,
                 json.dumps(source_ids, ensure_ascii=False) if source_ids else None,
                 actor))
            return cur.lastrowid
        return await self.writer.execute_async(_do)

    def update_event_emotion(self, event_id: int, emotion: str) -> bool:
        """回填事件情绪标签（批A 2026-10-01：段末判定/游戏结算打标）。

        只 UPDATE 已存在的事件行（id 来自写入路径 emit/insert_event 的返回值），
        行不存在/已删返回 False；不校验枚举——词表归一是 emotion.normalize_emotion
        的职责，调用方传入的应已是归一后的五枚举之一。"""
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE events SET emotion=? WHERE id=?", (emotion, int(event_id)))
            return cur.rowcount > 0
        return bool(self.writer.execute(_do))

    def search_events(self, type: str = "", emotion: str = "", days: int = 0,
                      q: str = "", limit: int = 10) -> list:
        """事件组合过滤检索（批A 2026-10-01）：供 search_events 工具/数据管理复用。

        - type 精确匹配；emotion 经 normalize_emotion 归一后精确匹配，
          归一失败（非五枚举）直接返回 []——宁空勿错；
        - days>0 只看最近 N 天（created_at 是 UTC 原生列，参数化 modifier 免注入）；
        - q 对 payload LIKE（events 无独立 content 列，消息正文在 payload JSON 的
          message 键内，LIKE 即覆盖）；LIKE 通配符照 list_memories 先例转义；
        - limit 上限 10（工具供料小窗口，防全量拖库），新→旧排序。"""
        where, params = [], []
        if type:
            where.append("type=?")
            params.append(str(type))
        if emotion:
            emo = normalize_emotion(emotion)
            if not emo:
                return []
            where.append("emotion=?")
            params.append(emo)
        try:
            days = int(days or 0)
        except (TypeError, ValueError):
            days = 0
        if days > 0:
            where.append("created_at >= datetime('now', ?)")
            params.append(f"-{days} days")
        if q:
            q_like = (str(q).replace("\\", "\\\\")
                      .replace("%", "\\%").replace("_", "\\_"))
            where.append("payload LIKE ? ESCAPE '\\'")
            params.append(f"%{q_like}%")
        try:
            limit = max(1, min(int(limit or 10), 10))
        except (TypeError, ValueError):
            limit = 10
        sql = "SELECT * FROM events"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return self.reader.query(sql, tuple(params))

    def insert_system_message(self, content: str, *, game_session_id: Optional[int] = None,
                              game_round_id: Optional[int] = None) -> int:
        return self.insert_message("system", content, game_session_id=game_session_id,
                                   game_round_id=game_round_id)

    async def insert_system_message_async(self, content: str, *,
                                          game_session_id: Optional[int] = None,
                                          game_round_id: Optional[int] = None) -> int:
        """insert_system_message 的异步版：口径一致，async 链专用。"""
        return await self.insert_message_async(
            "system", content, game_session_id=game_session_id,
            game_round_id=game_round_id)

    def _prompt_log_op(self, *, purpose: str, model: str, ok: bool,
                       error: Optional[str], reply_chars: int, input_chars: int,
                       messages_json: str, session_id: Optional[int],
                       round_id: Optional[int]):
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO llm_prompt_log (purpose, model, ok, error, reply_chars, "
                "input_chars, messages, session_id, round_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (purpose, model, 1 if ok else 0, error, reply_chars, input_chars,
                 messages_json, session_id, round_id))
            return cur.lastrowid
        return _do

    def insert_prompt_log(self, *, purpose: str, model: str, ok: bool,
                          error: Optional[str], reply_chars: int, input_chars: int,
                          messages_json: str, session_id: Optional[int] = None,
                          round_id: Optional[int] = None) -> int:
        """游戏用途提示词快照落盘（llm_prompt_log，2026-09-25 模型请求面板·对局复盘）。"""
        return self.writer.execute(self._prompt_log_op(
            purpose=purpose, model=model, ok=ok, error=error, reply_chars=reply_chars,
            input_chars=input_chars, messages_json=messages_json,
            session_id=session_id, round_id=round_id))

    async def insert_prompt_log_async(self, *, purpose: str, model: str, ok: bool,
                                      error: Optional[str], reply_chars: int,
                                      input_chars: int, messages_json: str,
                                      session_id: Optional[int] = None,
                                      round_id: Optional[int] = None) -> int:
        """insert_prompt_log 的异步版：口径一致，async 链专用。"""
        return await self.writer.execute_async(self._prompt_log_op(
            purpose=purpose, model=model, ok=ok, error=error, reply_chars=reply_chars,
            input_chars=input_chars, messages_json=messages_json,
            session_id=session_id, round_id=round_id))

    def query_prompt_log(self, limit: int = 50) -> list:
        """最近的游戏提示词快照（新→旧），映射成面板条目形状（messages 反序列化，
        created_at 转本地显示串——双时钟约定：库内 UTC，展示本地）。"""
        rows = self.reader.query(
            "SELECT id, datetime(created_at, 'localtime') AS time, purpose, model, ok, "
            "error, reply_chars, input_chars, session_id, round_id, messages "
            "FROM llm_prompt_log ORDER BY id DESC LIMIT ?", (int(limit),))
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["messages"] = json.loads(d.get("messages") or "[]")
            except (TypeError, ValueError):
                d["messages"] = []
            d["ok"] = bool(d.get("ok"))
            out.append(d)
        return out

    def get_message(self, message_id: int) -> Optional[dict]:
        """取单条消息（重新发送等场景按 id 复用已落盘内容与图片）。"""
        return self.reader.query_one(
            "SELECT id, session_id, role, content, content_type, audio_id, "
            "voice_of_message_id, timestamp, asset_ids "
            "FROM messages WHERE id=? AND is_deleted=0", (message_id,))

    def _update_text_op(self, message_id: int, content: str,
                        content_type: Optional[str] = None):
        def _do(conn: sqlite3.Connection):
            if content_type is None:
                cur = conn.execute(
                    "UPDATE messages SET content=? WHERE id=?",
                    (content, int(message_id)))
            else:
                cur = conn.execute(
                    "UPDATE messages SET content=?, content_type=? WHERE id=?",
                    (content, content_type, int(message_id)))
            return cur.rowcount > 0
        return _do

    def update_message_text(self, message_id: int, content: str,
                            content_type: Optional[str] = None) -> bool:
        """回填消息正文（语音识别成功/失败占位文本；messages SQL 唯一收口在本模块）。"""
        return bool(self.writer.execute(
            self._update_text_op(message_id, content, content_type)))

    async def update_message_text_async(self, message_id: int, content: str,
                                        content_type: Optional[str] = None) -> bool:
        """update_message_text 的异步版：识别后台任务链专用，写拥堵不卡事件循环。"""
        return bool(await self.writer.execute_async(
            self._update_text_op(message_id, content, content_type)))

    def _update_audio_id_op(self, message_id: int, audio_id: Optional[int]):
        def _do(conn: sqlite3.Connection):
            conn.execute("UPDATE messages SET audio_id=? WHERE id=?",
                         (audio_id, int(message_id)))
            return True
        return _do

    def update_message_audio_id(self, message_id: int,
                                audio_id: Optional[int]) -> bool:
        """回填消息行的音频库 id（TTS 转正产物；messages SQL 唯一收口在本模块）。"""
        return bool(self.writer.execute(
            self._update_audio_id_op(message_id, audio_id)))

    async def update_message_audio_id_async(self, message_id: int,
                                            audio_id: Optional[int]) -> bool:
        """update_message_audio_id 的异步版：TTS 后台任务专用，写拥堵不卡事件循环。"""
        return bool(await self.writer.execute_async(
            self._update_audio_id_op(message_id, audio_id)))

    def _update_voice_op(self, message_id: int, audio_id: int):
        def _do(conn: sqlite3.Connection):
            # 只改 content_type 与 audio_id；content 一个字都不动（原文供上下文/搜索/转写）
            conn.execute(
                "UPDATE messages SET content_type='voice', audio_id=? WHERE id=?",
                (int(audio_id), int(message_id)))
            return True
        return _do

    def update_message_voice(self, message_id: int, audio_id: int) -> bool:
        """就地升级成语音消息：content_type='voice' + audio_id 指向 audio_clips(source='her')。

        messages SQL 唯一收口在本模块；不新增消息行、不改 content。
        """
        return bool(self.writer.execute(self._update_voice_op(message_id, audio_id)))

    async def update_message_voice_async(self, message_id: int, audio_id: int) -> bool:
        """update_message_voice 的异步版：语音消息后台任务专用，写拥堵不卡事件循环。"""
        return bool(await self.writer.execute_async(
            self._update_voice_op(message_id, audio_id)))

    def _bookmark_op(self, message_id: int, bookmarked: bool, by: str):
        def _do(conn: sqlite3.Connection):
            if bookmarked:
                conn.execute(
                    "INSERT OR IGNORE INTO annotations (message_id, kind, value) "
                    "VALUES (?, 'bookmark', ?)", (message_id, by))
            else:
                conn.execute(
                    "DELETE FROM annotations WHERE message_id=? AND kind='bookmark' AND value=?",
                    (message_id, by))
            conn.execute(
                "UPDATE messages SET "
                "is_bookmarked=EXISTS(SELECT 1 FROM annotations a "
                "    WHERE a.message_id=messages.id AND a.kind='bookmark'), "
                "bookmarked_by=(SELECT CASE WHEN SUM(a.value='ai')>0 THEN 'ai' "
                "    WHEN SUM(a.value='user')>0 THEN 'user' END "
                "    FROM annotations a WHERE a.message_id=messages.id AND a.kind='bookmark') "
                "WHERE id=?", (message_id,))
            row = conn.execute(
                "SELECT is_bookmarked, bookmarked_by FROM messages WHERE id=?",
                (message_id,)).fetchone()
            return dict(row) if row else None
        return _do

    def set_bookmark(self, message_id: int, bookmarked: bool, by: str = "user") -> Optional[dict]:
        """收藏/取消收藏（annotations 唯一事实来源 + messages 冗余标记）。

        只操作 by 指定一侧（user 取消不碰 ai 的收藏），幂等。messages 的
        is_bookmarked/bookmarked_by 是 annotations 的派生冗余：每次操作后按剩余
        收藏行整体重算（双侧都收藏时 ai 侧优先），杜绝"一侧取消把整条消息标记
        清零而另一侧收藏仍在"的漂移。需求 1.4 / C 详设 §2.2。
        """
        if by not in ("user", "ai"):
            by = "user"
        return self.writer.execute(self._bookmark_op(message_id, bookmarked, by))

    async def set_bookmark_async(self, message_id: int, bookmarked: bool,
                                 by: str = "user") -> Optional[dict]:
        """set_bookmark 异步版：写拥堵时不卡事件循环（2026-09-10 体检 P1-4）。"""
        if by not in ("user", "ai"):
            by = "user"
        return await self.writer.execute_async(
            self._bookmark_op(message_id, bookmarked, by))

    def _note_op(self, message_id: int, note: str):
        def _do(conn: sqlite3.Connection):
            conn.execute("DELETE FROM annotations WHERE message_id=? AND kind='note'",
                         (message_id,))
            conn.execute("UPDATE messages SET annotation=? WHERE id=?",
                         (note or None, message_id))
            if note:
                conn.execute(
                    "INSERT INTO annotations (message_id, kind, value) VALUES (?, 'note', ?)",
                    (message_id, note))
            return True
        return _do

    def set_note(self, message_id: int, note: str) -> bool:
        """设置/清除标注（annotations kind='note' 唯一事实来源 + messages.annotation 冗余）。

        2026-09-10 体检 P1：此前这段 SQL 裸拼在 routers/content.py，违反
        "业务 SQL 只进 store.py" 铁律，迁入收口。"""
        return bool(self.writer.execute(self._note_op(message_id, note)))

    async def set_note_async(self, message_id: int, note: str) -> bool:
        """set_note 异步版（同上，路由热路径用）。"""
        return bool(await self.writer.execute_async(self._note_op(message_id, note)))

    def list_bookmarks(self, query: str = "", source: str = "all", limit: int = 100) -> list:
        """收藏列表：来源筛选（all/user/ai）+ 关键词（需求 1.5 独立视图）。"""
        sql = ("SELECT a.value AS bookmarked_by, m.id AS message_id, m.role, m.content, "
               "m.timestamp, m.asset_ids FROM annotations a "
               "JOIN messages m ON m.id = a.message_id "
               "WHERE a.kind='bookmark' AND m.is_deleted=0")
        params: list = []
        if source in ("user", "ai"):
            sql += " AND a.value=?"
            params.append(source)
        if query:
            sql += " AND m.content LIKE ?"
            params.append(f"%{query}%")
        sql += " ORDER BY m.id DESC LIMIT ?"
        params.append(limit)
        return self.reader.query(sql, tuple(params))

    # ------------------------------------------------------------------
    # 记忆（结果级事实；带 embedding 的常规提取仍走 memory/manager.py）
    # ------------------------------------------------------------------
    def _fact_op(self, content: str, importance: float, embedding_json: Optional[str],
                 intimate: int, keywords: str):
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO memories (session_id, content, importance, decay, embedding, "
                "intimate, keywords, search_text) VALUES (?, ?, ?, 1.0, ?, ?, ?, ?)",
                (self.session_id, content, importance, embedding_json, int(intimate),
                 keywords or "", index_text(content, keywords)))
            return cur.lastrowid
        return _do

    def insert_fact(self, content: str, importance: float, embedding_json: Optional[str] = None,
                    intimate: int = 0, keywords: str = "") -> int:
        return self.writer.execute(self._fact_op(
            content, importance, embedding_json, intimate, keywords))

    async def insert_fact_async(self, content: str, importance: float,
                                embedding_json: Optional[str] = None,
                                intimate: int = 0, keywords: str = "") -> int:
        """insert_fact 的异步版：口径一致，async 游戏链专用（写拥堵不卡事件循环）。"""
        return await self.writer.execute_async(self._fact_op(
            content, importance, embedding_json, intimate, keywords))

    def list_memories(self, query: str = "", kind: str = "",
                      offset: int = 0, limit: int = 20,
                      status: str = "active") -> dict:
        """管理面板分页/搜索/筛选（D2 最小闭环，M 详设 §1.4/§1.5）。返回 {items, total}。

        status（M-B）：active=未被取代（默认）；superseded=已被取代；all=两者都列。"""
        where = ["is_deleted=0"]
        params: list = []
        if query:
            q_like = (query.replace("\\", "\\\\")
                      .replace("%", "\\%").replace("_", "\\_"))
            where.append("content LIKE ? ESCAPE '\\'")
            params.append(f"%{q_like}%")
        if kind in ("fact", "todo"):
            where.append("kind=?")
            params.append(kind)
        if status == "active":
            where.append("superseded_by IS NULL")
        elif status == "superseded":
            where.append("superseded_by IS NOT NULL")
        w = " AND ".join(where)
        total = self.reader.query_one(
            f"SELECT COUNT(*) c FROM memories WHERE {w}", tuple(params))["c"]
        items = self.reader.query(
            f"SELECT id, kind, content, importance, decay, hit_count, due_at, "
            f"superseded_by, created_at, updated_at FROM memories WHERE {w} "
            f"ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            tuple(params) + (limit, offset))
        return {"items": items, "total": total}

    def mark_superseded(self, new_id: int, old_ids: list[int],
                        reason: str = "") -> int:
        """M-B：手动/纠错取代关系写入。守卫 superseded_by IS NULL 防重复取代；
        返回实际被标记的旧记忆条数。"""
        def _do(conn: sqlite3.Connection):
            n = 0
            for old_id in old_ids:
                cur = conn.execute(
                    "UPDATE memories SET superseded_by=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND superseded_by IS NULL AND is_deleted=0",
                    (new_id, old_id))
                if cur.rowcount > 0:
                    n += 1
                    conn.execute(
                        "INSERT INTO events (session_id, type, importance, payload) "
                        "VALUES ((SELECT id FROM sessions WHERE is_active=1), "
                        "'memory_superseded', 2, ?)",
                        (json.dumps({"old_id": old_id, "new_id": new_id,
                                     "reason": reason}, ensure_ascii=False),))
            return n
        return int(self.writer.execute(_do))

    def get_memory(self, memory_id: int) -> Optional[dict]:
        row = self.reader.query_one(
            "SELECT id, content, kind, is_deleted, superseded_by FROM memories WHERE id=?",
            (memory_id,))
        return dict(row) if row else None

    def update_memory(self, memory_id: int, content: str, importance: float) -> bool:
        def _do(conn: sqlite3.Connection):
            old = conn.execute(
                "SELECT keywords FROM memories WHERE id=? AND is_deleted=0",
                (memory_id,)).fetchone()
            kw = old["keywords"] if old else ""
            cur = conn.execute(
                "UPDATE memories SET content=?, importance=?, keywords=?, search_text=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=? AND is_deleted=0",
                (content, importance, kw, index_text(content, kw), memory_id))
            return cur.rowcount > 0
        return bool(self.writer.execute(_do))

    def soft_delete_memory(self, memory_id: int) -> bool:
        """软删除（铁律 15）：注入侧本就只取 is_deleted=0，删除即刻对她失效。"""
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE memories SET is_deleted=1, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND is_deleted=0", (memory_id,))
            return cur.rowcount > 0
        return bool(self.writer.execute(_do))

    def insert_todo(self, content: str, due_at: str, importance: float = 3.0,
                    embedding_json: Optional[str] = None) -> int:
        """待办型记忆（kind='todo' + due_at）：主动循环的提醒数据源（A 详设 §2.2）。

        不建独立 todos 表——04 详设定案：待办就是一条记忆，提醒状态用
        processed_for_proactive 标记。
        """
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO memories (session_id, content, kind, importance, decay, "
                "embedding, due_at, search_text) VALUES (?, ?, 'todo', ?, 1.0, ?, ?, ?)",
                (self.session_id, content, importance, embedding_json, due_at,
                 index_text(content, "")))
            return cur.lastrowid
        return self.writer.execute(_do)

    # ------------------------------------------------------------------
    # 可移植导出/导入（P0-3 B 方案，2026-12-06）：明文内容 JSON，换机后重建库。
    # 只搬内容，不搬密文库 / db.key / API Key；指纹去重，单条失败进 skipped 不崩批。
    # ------------------------------------------------------------------
    def export_portable(self) -> dict:
        """导出四类内容为可移植 dict（纯内容，不含向量/运行态计数/敏感键）。"""
        memories = []
        for r in self.reader.query(
            "SELECT kind, content, importance, intimate, keywords, due_at, "
            "created_at, updated_at FROM memories WHERE is_deleted=0 ORDER BY id"):
            item = _strip_sensitive({
                "kind": r["kind"] or "fact",
                "content": r["content"],
                "importance": r["importance"],
                "intimate": r["intimate"],
                "keywords": r["keywords"] or "",
                "due_at": r["due_at"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
            item["fingerprint"] = _fingerprint("memory", _memory_fp_payload(item))
            memories.append(item)

        diary = []
        for r in self.reader.query(
            "SELECT diary_date, is_supplement, rationale, body_first_person, "
            "user_edited, version, emotion_snapshot, generated_by, status, "
            "created_at, updated_at FROM diary WHERE is_deleted=0 ORDER BY diary_date"):
            item = _strip_sensitive({
                "diary_date": r["diary_date"],
                "is_supplement": r["is_supplement"],
                "rationale": r["rationale"],
                "body_first_person": r["body_first_person"],
                "user_edited": r["user_edited"],
                "version": r["version"],
                "emotion_snapshot": r["emotion_snapshot"],
                "generated_by": r["generated_by"],
                "status": r["status"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            })
            item["fingerprint"] = _fingerprint(
                "diary", {"diary_date": item["diary_date"]})
            diary.append(item)

        worldbook = []
        for r in self.reader.query(
            "SELECT name, content, keys_json, match_mode, regex_source, constant, "
            "selective, enabled, priority, probability, cooldown_sec, scan_depth, "
            "case_sensitive, exclude_recursion, source, created_at "
            "FROM worldbook_entries WHERE is_deleted=0 ORDER BY id"):
            try:
                keys = json.loads(r["keys_json"] or "[]")
            except (TypeError, ValueError):
                keys = []
            item = _strip_sensitive({
                "name": r["name"],
                "content": r["content"] or "",
                "keys": keys,
                "match_mode": r["match_mode"],
                "regex_source": r["regex_source"],
                "constant": r["constant"],
                "selective": r["selective"],
                "enabled": r["enabled"],
                "priority": r["priority"],
                "probability": r["probability"],
                "cooldown_sec": r["cooldown_sec"],
                "scan_depth": r["scan_depth"],
                "case_sensitive": r["case_sensitive"],
                "exclude_recursion": r["exclude_recursion"],
                "source": r["source"],
                "created_at": r["created_at"],
            })
            item["fingerprint"] = _fingerprint("worldbook", _wb_fp_payload(item))
            worldbook.append(item)

        moments = []
        for r in self.reader.query(
            "SELECT content, source, created_at FROM moments ORDER BY id"):
            item = _strip_sensitive({
                "content": r["content"],
                "source": r["source"],
                "created_at": r["created_at"],
            })
            item["fingerprint"] = _fingerprint(
                "moment", {"content": item["content"], "created_at": item["created_at"]})
            moments.append(item)

        # ---- P3 同步段（2026-12-09）：内容指纹去重，不用数据库 id 跨端标识 ----
        messages = []
        for r in self.reader.query(
            "SELECT role, content, content_type, thought, asset_ids, timestamp, "
            "is_deleted FROM messages ORDER BY id"):
            item = _strip_sensitive({
                "role": r["role"], "content": r["content"],
                "content_type": r["content_type"] or "text",
                "thought": r["thought"] or "", "asset_ids": r["asset_ids"],
                "timestamp": r["timestamp"], "is_deleted": r["is_deleted"] or 0,
            })
            item["fingerprint"] = _fingerprint("message", _message_fp_payload(item))
            messages.append(item)

        summaries = []
        for r in self.reader.query(
            "SELECT persona_id, type, summary_date, is_supplement, model, content, "
            "source_event_ids, created_at, updated_at, is_deleted "
            "FROM summaries ORDER BY id"):
            item = _strip_sensitive({
                "persona_id": r["persona_id"], "type": r["type"],
                "summary_date": r["summary_date"],
                "is_supplement": r["is_supplement"], "model": r["model"],
                "content": r["content"], "source_event_ids": r["source_event_ids"],
                "created_at": r["created_at"], "updated_at": r["updated_at"],
                "is_deleted": r["is_deleted"] or 0,
            })
            item["fingerprint"] = _fingerprint("summary", _summary_fp_payload(item))
            summaries.append(item)

        relationship = []
        for r in self.reader.query(
            "SELECT persona_id, closeness, trust, first_met_at, last_active_date, "
            "today_gain, days_together, stage, updated_at FROM relationship"):
            item = _strip_sensitive(dict(r))
            item["fingerprint"] = _fingerprint("relationship", {
                "persona_id": item.get("persona_id")})
            relationship.append(item)

        emotion_state = []
        for r in self.reader.query(
            "SELECT persona_id, happiness, affection, loneliness, curiosity, "
            "playfulness, updated_at FROM emotion_state"):
            item = _strip_sensitive(dict(r))
            item["fingerprint"] = _fingerprint("emotion", {
                "persona_id": item.get("persona_id")})
            emotion_state.append(item)

        economy = []
        for r in self.reader.query(
            "SELECT id, currency_name, balance, total_earned, total_spent, her_purse, "
            "updated_at FROM economy"):
            item = _strip_sensitive(dict(r))
            item["fingerprint"] = _fingerprint("economy", {"id": item.get("id")})
            economy.append(item)

        transactions = []
        for r in self.reader.query(
            "SELECT type, amount, balance_after, description, source_event_id, "
            "game_session_id, created_at FROM transactions ORDER BY id"):
            item = _strip_sensitive(dict(r))
            item["fingerprint"] = _fingerprint("transaction", _tx_fp_payload(item))
            transactions.append(item)

        stickers = []
        for r in self.reader.query(
            "SELECT name, file, description, source, emoji, file_hash, dhash, phash, "
            "is_deleted, created_at FROM stickers ORDER BY id"):
            item = _strip_sensitive(dict(r))
            item["fingerprint"] = _fingerprint("sticker", _sticker_fp_payload(item))
            stickers.append(item)

        audio_clips = []
        for r in self.reader.query(
            "SELECT name, file, transcript, source, engine, duration_ms, file_hash, "
            "is_favorite, is_deleted, created_at FROM audio_clips ORDER BY id"):
            item = _strip_sensitive(dict(r))
            item["fingerprint"] = _fingerprint("audio", _audio_fp_payload(item))
            audio_clips.append(item)

        settings = []
        for r in self.reader.query("SELECT key, value FROM settings"):
            key, value = r["key"], r["value"]
            if not _setting_syncable(key) or not _setting_value_syncable(value):
                continue
            settings.append({"key": key, "value": value,
                              "fingerprint": _fingerprint("setting", {"key": key})})

        sections = {
            "memories": memories, "diary": diary, "worldbook": worldbook,
            "moments": moments, "messages": messages, "summaries": summaries,
            "relationship": relationship, "emotion_state": emotion_state,
            "economy": economy, "transactions": transactions,
            "stickers": stickers, "audio_clips": audio_clips, "settings": settings,
        }
        return {
            "format": PORTABLE_FORMAT,
            "schema": PORTABLE_SCHEMA,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "counts": {k: len(v) for k, v in sections.items()},
            "sections": sections,
        }

    def _existing_portable_fingerprints(self) -> dict:
        """目标库已有内容的指纹集合，导入前去重比对用。"""
        out = {"memory": set(), "diary": set(), "worldbook": set(), "moment": set(),
               "message": set(), "summary": set(), "transaction": set(),
               "transaction_events": set(),
               "sticker": set(), "audio": set(), "setting": set()}
        for r in self.reader.query(
            "SELECT kind, content, keywords, due_at FROM memories WHERE is_deleted=0"):
            out["memory"].add(_fingerprint("memory", {
                "kind": r["kind"], "content": r["content"],
                "keywords": r["keywords"] or "", "due_at": r["due_at"]}))
        for r in self.reader.query("SELECT diary_date FROM diary WHERE is_deleted=0"):
            out["diary"].add(_fingerprint("diary", {"diary_date": r["diary_date"]}))
        for r in self.reader.query(
            "SELECT name, content, keys_json, match_mode FROM worldbook_entries "
            "WHERE is_deleted=0"):
            try:
                keys = json.loads(r["keys_json"] or "[]")
            except (TypeError, ValueError):
                keys = []
            out["worldbook"].add(_fingerprint("worldbook", {
                "name": r["name"], "content": r["content"],
                "keys": keys, "match_mode": r["match_mode"]}))
        for r in self.reader.query("SELECT content, created_at FROM moments"):
            out["moment"].add(_fingerprint("moment", {
                "content": r["content"], "created_at": r["created_at"]}))
        for r in self.reader.query(
            "SELECT role, content, content_type, thought, timestamp, asset_ids "
            "FROM messages"):
            out["message"].add(_fingerprint("message", _message_fp_payload({
                "role": r["role"], "content": r["content"],
                "content_type": r["content_type"], "thought": r["thought"],
                "timestamp": r["timestamp"]})))
        for r in self.reader.query(
            "SELECT persona_id, type, summary_date FROM summaries"):
            out["summary"].add(_fingerprint("summary", _summary_fp_payload(dict(r))))
        for r in self.reader.query(
            "SELECT type, amount, balance_after, description, source_event_id, "
            "game_session_id, created_at FROM transactions"):
            out["transaction"].add(_fingerprint("transaction", _tx_fp_payload(dict(r))))
            ev = _canon_id(r["source_event_id"])
            if ev:
                out["transaction_events"].add(ev)
        for r in self.reader.query(
            "SELECT name, file_hash FROM stickers"):
            out["sticker"].add(_fingerprint("sticker", _sticker_fp_payload(dict(r))))
        for r in self.reader.query(
            "SELECT file, transcript, source, engine, duration_ms, file_hash, name "
            "FROM audio_clips"):
            out["audio"].add(_fingerprint("audio", _audio_fp_payload(dict(r))))
        for r in self.reader.query("SELECT key FROM settings"):
            if _setting_syncable(r["key"]):
                out["setting"].add(_fingerprint("setting", {"key": r["key"]}))
        return out

    def import_portable(self, payload: dict) -> dict:
        """把可移植 JSON 导回当前库（换机后重建用）。

        返回 {"inserted", "duplicated", "skipped", "by_section", "skipped_items"}。
        - 去重：稳定指纹比对目标库已有行，重复导入不翻倍；
        - 单条失败：try/except 隔离进 skipped_items，不整批回滚；
        - 写入走单写队列，单事务内逐条落库。
        """
        sections = payload.get("sections") or {}
        stats = {"inserted": 0, "duplicated": 0, "skipped": 0,
                 "by_section": {"memories": 0, "diary": 0, "worldbook": 0,
                                "moments": 0, "messages": 0, "summaries": 0,
                                "transactions": 0, "stickers": 0,
                                "audio_clips": 0, "settings": 0},
                 "skipped_items": []}
        existing = self._existing_portable_fingerprints()

        def _do(conn: sqlite3.Connection):
            sess = conn.execute(
                "SELECT id, active_persona_id FROM sessions WHERE is_active=1"
            ).fetchone()
            session_id = sess[0] if sess else None
            persona_id = sess[1] if sess else None

            # 记忆
            for raw in sections.get("memories") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("memory", _memory_fp_payload(item)))
                    if fp in existing["memory"]:
                        stats["duplicated"] += 1
                        continue
                    content = (item.get("content") or "").strip()
                    if not content:
                        raise ValueError("记忆内容为空")
                    kind = str(item.get("kind") or "fact")
                    keywords = item.get("keywords") or ""
                    due_at = item.get("due_at") or None
                    conn.execute(
                        "INSERT INTO memories (session_id, content, kind, importance, "
                        "intimate, keywords, due_at, search_text, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (session_id, content, kind,
                         _as_float(item.get("importance"), 2.0),
                         1 if item.get("intimate") else 0, keywords, due_at,
                         index_text(content, keywords),
                         item.get("created_at"), item.get("updated_at")))
                    existing["memory"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["memories"] += 1
                except Exception as e:  # noqa: BLE001  单条隔离，不崩批
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "memories", "error": str(e)})

            # 日记
            for raw in sections.get("diary") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("diary", {"diary_date": item.get("diary_date")}))
                    if fp in existing["diary"]:
                        stats["duplicated"] += 1
                        continue
                    date = (item.get("diary_date") or "").strip()
                    body = item.get("body_first_person") or ""
                    if not date:
                        raise ValueError("日记日期为空")
                    cur = conn.execute(
                        "INSERT INTO diary (persona_id, diary_date, is_supplement, "
                        "rationale, body_first_person, user_edited, version, "
                        "emotion_snapshot, generated_by, status, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(persona_id, diary_date) DO NOTHING",
                        (persona_id, date, int(item.get("is_supplement") or 0),
                         item.get("rationale"), body, int(item.get("user_edited") or 0),
                         int(item.get("version") or 1), item.get("emotion_snapshot"),
                         item.get("generated_by"), item.get("status") or "done",
                         item.get("created_at"), item.get("updated_at")))
                    if cur.rowcount == 0:
                        stats["duplicated"] += 1
                        continue
                    existing["diary"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["diary"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "diary", "error": str(e)})

            # 世界书
            for raw in sections.get("worldbook") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("worldbook", _wb_fp_payload(item)))
                    if fp in existing["worldbook"]:
                        stats["duplicated"] += 1
                        continue
                    name = (item.get("name") or "").strip()
                    content = (item.get("content") or "").strip()
                    if not name or not content:
                        raise ValueError("世界书条目名称或内容为空")
                    keys = item.get("keys") or []
                    if not isinstance(keys, list):
                        keys = []
                    keys = [str(k).strip() for k in keys if str(k).strip()]
                    mode = item.get("match_mode") or "any"
                    if mode not in ("any", "all", "regex"):
                        mode = "any"
                    regex_source = (item.get("regex_source") or "").strip() or None
                    enabled = item.get("enabled")
                    conn.execute(
                        "INSERT INTO worldbook_entries (persona_id, name, content, "
                        "keys_json, match_mode, regex_source, constant, selective, "
                        "enabled, priority, probability, cooldown_sec, scan_depth, "
                        "case_sensitive, exclude_recursion, source, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (persona_id, name, content,
                         json.dumps(keys, ensure_ascii=False), mode, regex_source,
                         int(item.get("constant") or 0), int(item.get("selective") or 0),
                         int(enabled if enabled is not None else 1),
                         int(item.get("priority") or 0),
                         _as_float(item.get("probability"), 1.0),
                         int(item.get("cooldown_sec") or 0),
                         int(item.get("scan_depth") or 5),
                         int(item.get("case_sensitive") or 0),
                         int(item.get("exclude_recursion") or 0),
                         item.get("source") or "global",
                         item.get("created_at"), item.get("updated_at")))
                    existing["worldbook"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["worldbook"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "worldbook", "error": str(e)})

            # 消息（追加型：指纹并集；不用两端自增 id 做标识）
            for raw in sections.get("messages") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("message", _message_fp_payload(item)))
                    if fp in existing["message"]:
                        stats["duplicated"] += 1
                        continue
                    role = str(item.get("role") or "").strip()
                    content = item.get("content") or ""
                    if not role or not content:
                        raise ValueError("消息角色或内容为空")
                    conn.execute(
                        "INSERT INTO messages (session_id, role, content, content_type, "
                        "thought, asset_ids, timestamp, is_deleted) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (session_id, role, content,
                         item.get("content_type") or "text", item.get("thought") or "",
                         item.get("asset_ids"), item.get("timestamp"),
                         int(item.get("is_deleted") or 0)))
                    existing["message"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["messages"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "messages", "error": str(e)})

            # 总结（可编辑型重建：按自然键 ON CONFLICT DO NOTHING，保留目标库行）
            for raw in sections.get("summaries") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("summary", _summary_fp_payload(item)))
                    if fp in existing["summary"]:
                        stats["duplicated"] += 1
                        continue
                    ptype = str(item.get("type") or "").strip()
                    sdate = str(item.get("summary_date") or "").strip()
                    if not ptype or not sdate:
                        raise ValueError("总结类型或日期为空")
                    cur = conn.execute(
                        "INSERT INTO summaries (persona_id, type, summary_date, "
                        "is_supplement, model, content, source_event_ids, created_at, "
                        "updated_at, is_deleted) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(persona_id, type, summary_date) DO NOTHING",
                        (item.get("persona_id") or persona_id, ptype, sdate,
                         int(item.get("is_supplement") or 0), item.get("model"),
                         item.get("content"), item.get("source_event_ids"),
                         item.get("created_at"), item.get("updated_at"),
                         int(item.get("is_deleted") or 0)))
                    if cur.rowcount == 0:
                        stats["duplicated"] += 1
                        continue
                    existing["summary"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["summaries"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "summaries", "error": str(e)})

            # 流水（append-only 事实记录；只作历史展示，绝不回算 economy.balance）
            for raw in sections.get("transactions") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("transaction", _tx_fp_payload(item)))
                    ev = _canon_id(item.get("source_event_id"))
                    # 幂等键 = 内容指纹 / source_event_id：同事件已有本地行即判重，
                    # 不以指纹差异重复插入（事件号唯一索引兜底，本地行保留不覆盖）。
                    if fp in existing["transaction"] or (ev and ev in existing["transaction_events"]):
                        stats["duplicated"] += 1
                        continue
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO transactions (type, amount, balance_after, "
                        "description, source_event_id, game_session_id, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (item.get("type"), int(item.get("amount") or 0),
                         int(item.get("balance_after") or 0), item.get("description"),
                         item.get("source_event_id"), item.get("game_session_id"),
                         item.get("created_at")))
                    if cur.rowcount == 0:
                        stats["duplicated"] += 1
                        continue
                    existing["transaction"].add(fp)
                    if ev:
                        existing["transaction_events"].add(ev)
                    stats["inserted"] += 1
                    stats["by_section"]["transactions"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "transactions",
                                                   "error": str(e)})

            # 表情（name UNIQUE；指纹并集）
            for raw in sections.get("stickers") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("sticker", _sticker_fp_payload(item)))
                    if fp in existing["sticker"]:
                        stats["duplicated"] += 1
                        continue
                    name = str(item.get("name") or "").strip()
                    if not name:
                        raise ValueError("表情名称为空")
                    conn.execute(
                        "INSERT OR IGNORE INTO stickers (name, file, description, source, "
                        "emoji, file_hash, dhash, phash, is_deleted, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (name, item.get("file") or "", item.get("description") or "",
                         item.get("source") or "user_upload", item.get("emoji") or "",
                         item.get("file_hash") or "", item.get("dhash") or "",
                         item.get("phash") or "", int(item.get("is_deleted") or 0),
                         item.get("created_at")))
                    existing["sticker"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["stickers"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "stickers", "error": str(e)})

            # 音频片段（指纹并集）
            for raw in sections.get("audio_clips") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("audio", _audio_fp_payload(item)))
                    if fp in existing["audio"]:
                        stats["duplicated"] += 1
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO audio_clips (name, file, transcript, source, "
                        "engine, duration_ms, file_hash, is_favorite, is_deleted, "
                        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (item.get("name") or "", item.get("file") or "",
                         item.get("transcript") or "", item.get("source") or "user",
                         item.get("engine") or "", int(item.get("duration_ms") or 0),
                         item.get("file_hash") or "", int(item.get("is_favorite") or 0),
                         int(item.get("is_deleted") or 0), item.get("created_at")))
                    existing["audio"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["audio_clips"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "audio_clips",
                                                   "error": str(e)})

            # 设置（仅非敏感键；重建时本地已有键不覆盖）
            for raw in sections.get("settings") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    key = str(item.get("key") or "")
                    if not key or not _setting_syncable(key) \
                            or not _setting_value_syncable(item.get("value")):
                        raise ValueError("设置键被排除或为空")
                    fp = _fingerprint("setting", {"key": key})
                    if fp in existing["setting"]:
                        stats["duplicated"] += 1
                        continue
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO NOTHING",
                        (key, str(item.get("value") or "")))
                    existing["setting"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["settings"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "settings",
                                                   "error": str(e)})

            # 说说
            for raw in sections.get("moments") or []:
                try:
                    item = _strip_sensitive(dict(raw or {}))
                    fp = (item.get("fingerprint")
                          or _fingerprint("moment", {
                              "content": item.get("content"),
                              "created_at": item.get("created_at")}))
                    if fp in existing["moment"]:
                        stats["duplicated"] += 1
                        continue
                    content = (item.get("content") or "").strip()
                    if not content:
                        raise ValueError("说说内容为空")
                    conn.execute(
                        "INSERT INTO moments (content, source, created_at) "
                        "VALUES (?, ?, ?)",
                        (content, item.get("source") or "share",
                         item.get("created_at")))
                    existing["moment"].add(fp)
                    stats["inserted"] += 1
                    stats["by_section"]["moments"] += 1
                except Exception as e:  # noqa: BLE001
                    stats["skipped"] += 1
                    stats["skipped_items"].append({"section": "moments", "error": str(e)})

        self.writer.execute(_do)
        return stats

    # ------------------------------------------------------------------
    # 同步单行段落库（P3，2026-12-09）：合并结果由 sync/merge.py 算好，这里只负责
    # 持久化。调用方必须先经合并策略，禁止把任一端整行直接盖过来。
    # ------------------------------------------------------------------
    def upsert_economy(self, row: dict) -> None:
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO economy (id, currency_name, balance, total_earned, "
                "total_spent, her_purse, updated_at) VALUES (1, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET currency_name=excluded.currency_name, "
                "balance=excluded.balance, total_earned=excluded.total_earned, "
                "total_spent=excluded.total_spent, her_purse=excluded.her_purse, "
                "updated_at=excluded.updated_at",
                (row.get("currency_name") or "金币", int(row.get("balance") or 0),
                 int(row.get("total_earned") or 0), int(row.get("total_spent") or 0),
                 int(row.get("her_purse") or 0), row.get("updated_at")))
        self.writer.execute(_do)

    def upsert_emotion_state(self, row: dict) -> None:
        persona = row.get("persona_id")
        if not persona:
            return

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO emotion_state (persona_id, happiness, affection, loneliness, "
                "curiosity, playfulness, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(persona_id) DO UPDATE SET happiness=excluded.happiness, "
                "affection=excluded.affection, loneliness=excluded.loneliness, "
                "curiosity=excluded.curiosity, playfulness=excluded.playfulness, "
                "updated_at=excluded.updated_at",
                (persona, row.get("happiness"), row.get("affection"),
                 row.get("loneliness"), row.get("curiosity"), row.get("playfulness"),
                 row.get("updated_at")))
        self.writer.execute(_do)

    def set_sticker_deleted(self, name: str, is_deleted: int, created_at=None) -> None:
        """同步软删除传播（P3）：按 name 把本地行的 is_deleted 置为合并胜出方的值。"""
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "UPDATE stickers SET is_deleted=? WHERE name=?",
                (int(is_deleted or 0), name))
        self.writer.execute(_do)

    def upsert_relationship(self, row: dict) -> None:
        persona = row.get("persona_id")
        if not persona:
            return

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO relationship (persona_id, closeness, trust, first_met_at, "
                "last_active_date, today_gain, days_together, stage, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(persona_id) DO UPDATE SET closeness=excluded.closeness, "
                "trust=excluded.trust, first_met_at=excluded.first_met_at, "
                "last_active_date=excluded.last_active_date, "
                "today_gain=excluded.today_gain, days_together=excluded.days_together, "
                "stage=excluded.stage, updated_at=excluded.updated_at",
                (persona, row.get("closeness"), row.get("trust"),
                 row.get("first_met_at"), row.get("last_active_date"),
                 row.get("today_gain"), int(row.get("days_together") or 0),
                 row.get("stage"), row.get("updated_at")))
        self.writer.execute(_do)
