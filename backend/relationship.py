"""亲密度（硬约束 8 / D 详设 §2.8 / M 详设 §1.6/§2.5）。

唯一阈值配置 L1=0 / L2=10 / L3=30 / L4=60（config.relationship.levels），
一份配置两处引用：注入侧（prompt recap 过滤）+ 查看侧（diary 面板/聊天回顾），
共用同一 access_allowed()，禁用密码方案。

累计公式（第十刀定案，详设未定义，已回写偏差表）：
- 每条用户消息 +per_chat_user(0.2)，她每条回复 +per_chat_assistant(0.1)
- 每日首次互动 +daily_first_bonus(1.0)，单日累计封顶 daily_cap(6.0)（防灌水）
- 每局游戏结束 +0.5（game_end 事件经水位线补算——economy 落事件不走 EventBus）
- 阶段 stranger(<10)→acquaintance(10)→friend(30)→close(60)，晋级写 events(stage_up)

EventBus 的第一个真实消费者（此前 subscribe 零调用方）。
"""
import logging
import sqlite3
from datetime import datetime

logger = logging.getLogger(__name__)

_STAGE_NAMES = {0: "stranger", 10: "acquaintance", 30: "friend", 60: "close"}
_STAGE_ORDER = ["stranger", "acquaintance", "friend", "close"]
_ACCESS = {"diary": 4, "weekly": 3, "monthly": 3, "daily": 2}  # category → 最低等级
_DEFAULT_LEVELS = [10, 30, 60]


def level_of(closeness: float, levels) -> int:
    """closeness → L1~L4（边界：>=10 即 L2，D-04 边界用例）。"""
    level = 1
    for threshold in levels:
        if closeness >= threshold:
            level += 1
    return level


def stage_of(closeness: float, levels=None) -> str:
    """closeness → 阶段名（纯函数，阈值唯一来源 config.relationship.levels）。

    抽成模块级纯函数：除管理器 _stage_of 外，同步合并层也复用同一套阈值/映射，
    禁止在同步层另写一套魔法数。levels 缺省回落内置默认 [10,30,60]。
    """
    lv = level_of(float(closeness or 0), levels or _DEFAULT_LEVELS)
    return _STAGE_ORDER[min(max(lv, 1), len(_STAGE_ORDER)) - 1]


class RelationshipManager:
    def __init__(self, config, writer, reader, events, persona):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.events = events
        self.persona = persona
        # D1 仪式感：晋级实时通知的出口（composition 接线推 WS；无则只落事件）
        self.on_stage_up = None
        # EventBus 第一个消费者：聊天两侧埋点已存在（main.handle_chat）
        events.subscribe("chat_user", self._on_chat_user)
        events.subscribe("chat_assistant", self._on_chat_assistant)

    # ------------------------------------------------------------------
    # 事件消费（同步派发，写库走单写队列，轻量）
    # ------------------------------------------------------------------
    def _on_chat_user(self, record):
        self._gain(float(self.cfg.get("relationship.per_chat_user", 0.2)))

    def _on_chat_assistant(self, record):
        self._gain(float(self.cfg.get("relationship.per_chat_assistant", 0.1)))

    def process_game_events(self):
        """game_end 事件走 economy 裸 SQL 不经 EventBus → 水位线补算（每周期调）。"""
        row = self.reader.query_one(
            "SELECT value FROM settings WHERE key='relationship.last_game_event'")
        last_id = int(row["value"]) if row else 0
        rows = self.reader.query(
            "SELECT id FROM events WHERE type='game_end' AND id>? ORDER BY id", (last_id,))
        for r in rows:
            self._gain(0.5)
        if rows:
            def _do(conn: sqlite3.Connection):
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('relationship.last_game_event', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(rows[-1]["id"]),))
            self.writer.execute(_do)

    # ------------------------------------------------------------------
    # 累计
    # ------------------------------------------------------------------
    def _row(self) -> dict:
        persona_id = self.persona.active_persona
        row = self.reader.query_one(
            "SELECT * FROM relationship WHERE persona_id=?", (persona_id,))
        if row:
            return row

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO relationship (persona_id, first_met_at) VALUES (?, ?) "
                "ON CONFLICT(persona_id) DO NOTHING",
                (persona_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        self.writer.execute(_do)
        return self.reader.query_one(
            "SELECT * FROM relationship WHERE persona_id=?", (persona_id,))

    def _gain(self, amount: float):
        if amount <= 0:
            return
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        daily_bonus = float(self.cfg.get("relationship.daily_first_bonus", 1.0))
        cap = float(self.cfg.get("relationship.daily_cap", 6.0))
        out: dict = {}

        def _do(conn: sqlite3.Connection):
            # 读-算-写同事务（重构方案 2.5 / 体检 P1-7）：此前读走 reader、算在 Python、
            # 写再回队列，事务外任何并发触发都会算错封顶与晋级
            nonlocal out
            amt = float(amount)  # 内函数要重算，闭包变量先落本地（避免 UnboundLocalError）
            row = conn.execute(
                "SELECT * FROM relationship WHERE persona_id=?",
                (self.persona.active_persona,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO relationship (persona_id, first_met_at) VALUES (?, ?) "
                    "ON CONFLICT(persona_id) DO NOTHING",
                    (self.persona.active_persona, now.strftime("%Y-%m-%d %H:%M:%S")))
                row = conn.execute(
                    "SELECT * FROM relationship WHERE persona_id=?",
                    (self.persona.active_persona,)).fetchone()
            closeness = row["closeness"] or 0.0
            today_gain = row["today_gain"] or 0.0
            days = row["days_together"] or 0
            if row["last_active_date"] != today:
                days += 1
                amt += daily_bonus
                today_gain = 0.0
            if today_gain >= cap:
                return
            amt = min(amt, cap - today_gain)
            closeness += amt
            today_gain += amt
            new_stage = self._stage_of(closeness)
            out = {"stage_up": new_stage if new_stage != row["stage"] else None,
                   "prev_stage": row["stage"],
                   "closeness": round(closeness, 2),
                   "days": days}
            conn.execute(
                "UPDATE relationship SET closeness=?, today_gain=?, days_together=?, "
                "last_active_date=?, stage=?, updated_at=CURRENT_TIMESTAMP WHERE persona_id=?",
                (round(closeness, 2), round(today_gain, 2), days, today, new_stage,
                 self.persona.active_persona))
        self.writer.execute(_do)
        if out.get("stage_up"):
            self.events.emit("stage_up",
                             {"stage": out["stage_up"], "closeness": out["closeness"]},
                             importance=3, actor="assistant")
            if self.on_stage_up:
                try:
                    self.on_stage_up({**self.payload(), "prev_stage": out["prev_stage"]})
                except Exception as e:  # noqa: BLE001  通知失败不影响入账
                    logger.warning("stage_up notify failed: %s", e)

    def _stage_of(self, closeness: float) -> str:
        """closeness → 阶段名，阈值唯一来源是 config relationship.levels。

        委托模块级 stage_of：注入侧/查看侧/同步合并三处共用同一阈值与映射。
        """
        return stage_of(closeness, self.cfg.get("relationship.levels",
                                                _DEFAULT_LEVELS))

    # ------------------------------------------------------------------
    # 查询 / 权限（唯一判定函数，注入侧与查看侧共用）
    # ------------------------------------------------------------------
    def closeness(self) -> float:
        return self._row()["closeness"] or 0.0

    def level(self) -> int:
        return level_of(self.closeness(), self.cfg.get("relationship.levels", [10, 30, 60]))

    def access_allowed(self, category: str) -> bool:
        """D 详设 §2.8：diary=L4、weekly/monthly=L3、daily=L2、其余默认放行。"""
        need = _ACCESS.get(category, 1)
        return self.level() >= need

    def payload(self) -> dict:
        """设置面板展示（以"熟悉度"呈现，不暴露阈值术语，M 详设 §1.6）。
        D1 仪式感：附 next_at/progress 供前端进度条（阈值唯一来源仍是本模块/config）。"""
        row = self._row()
        closeness = round(row["closeness"] or 0, 1)
        levels = self.cfg.get("relationship.levels", [10, 30, 60])
        level = level_of(closeness, levels)
        next_at = next((t for t in levels if closeness < t), None)
        prev_t = max([t for t in levels if closeness >= t] or [0])
        progress = (round(min(1.0, (closeness - prev_t) / (next_at - prev_t)), 3)
                    if next_at else 1.0)
        return {"closeness": closeness, "level": level, "stage": row["stage"],
                "days_together": row["days_together"] or 0,
                "next_at": next_at, "progress": progress}
