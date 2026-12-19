"""免打扰状态机（A 详设 §2.8，PA-2 唯一判断入口）。

三态（DA-2）：暂停1小时 / 到今天结束 / 直到我恢复。
状态持久化 settings 表（key=proactive_dnd），重启不丢（DA-9）；
解析失败按"手动暂停"兜底（安全优先，保住"直到我恢复"语义）。
通知渠道与 ProactiveLoop 一律只调 is_dnd()，禁止各自判断。
"""
import json
import logging
import sqlite3
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

KEY = "proactive_dnd"


def _parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s))
    except ValueError:
        return None


class DndManager:
    def __init__(self, config, writer, reader):
        self.cfg = config
        self.writer = writer
        self.reader = reader

    # ---- 状态读写 ----
    def _read(self) -> dict:
        row = self.reader.query_one("SELECT value FROM settings WHERE key=?", (KEY,))
        if not row:
            return {"mode": "off"}
        try:
            data = json.loads(row["value"])
        except (ValueError, TypeError):
            data = None
        # 坏数据按"手动暂停"兜底（DA-9：宁可不弹，不可打扰）
        return data if isinstance(data, dict) and data.get("mode") else {"mode": "manual"}

    def _write(self, state: dict):
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (KEY, json.dumps(state, ensure_ascii=False)))
        self.writer.execute(_do)

    # ---- 状态迁移（托盘/设置面板入口） ----
    def set(self, mode: str, now: datetime | None = None) -> dict:
        """mode: off（恢复主动）/ 1h（暂停1小时）/ today（到今天结束）/ manual（直到我恢复）。

        now 可注入（测试用固定时钟；默认真实本地时间）。
        """
        now = now or datetime.now()
        fmt = "%Y-%m-%d %H:%M:%S"
        if mode == "1h":
            state = {"mode": "temp", "until": (now + timedelta(hours=1)).strftime(fmt)}
        elif mode == "today":
            end = now.replace(hour=23, minute=59, second=59, microsecond=0)
            state = {"mode": "temp", "until": end.strftime(fmt)}
        elif mode == "manual":
            state = {"mode": "manual"}
        else:
            state = {"mode": "off"}
        self._write(state)
        return state

    # ---- 唯一判断入口（PA-2） ----
    def is_dnd(self, now: datetime | None = None) -> dict:
        """返回 {active, allows_high, reason}。

        allows_high：到期待办是否仍可穿透（proactive.todo_exempt_dnd，可关）。
        """
        now = now or datetime.now()
        state = self._read()
        allows_high = bool(self.cfg.get("proactive.todo_exempt_dnd", True))
        mode = state.get("mode")
        if mode == "manual":
            return {"active": True, "allows_high": allows_high, "reason": "manual"}
        if mode == "temp":
            until = _parse_dt(state.get("until"))
            if until and now < until:
                return {"active": True, "allows_high": allows_high, "reason": "temp"}
            self._write({"mode": "off"})  # 到点自动失效
        return {"active": False, "allows_high": True, "reason": "off"}

    def payload(self) -> dict:
        """给前端/托盘回显的只读快照。"""
        state = self._read()
        d = self.is_dnd()
        return {"mode": state.get("mode", "off"), "until": state.get("until"),
                "active": d["active"]}
