"""事件总线：模块间通过事件解耦，事件写库并派发监听器。

职责（见需求 03 事件总线）：
- emit()：记录事件到 events 表（可异步），并同步调用已注册消费者。
- subscribe()/unsubscribe()：模块注册"对某类事件的处理"。
- actor 过滤：避免 AI 自触发循环（主动生成的内部动作不打上 user 触发源头等）。
"""
import json
import logging
import sqlite3
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_EVENT_TYPES = {
    "chat_user",        # 用户说了话
    "chat_assistant",   # 她回复了
    "memory_extracted", # 提取出记忆
    "memory_retrieved", # 命中记忆
    "todo_due",         # 待办到期
    "system",           # 系统事件
}


class EventBus:
    def __init__(self, writer, reader):
        self._writer = writer          # DatabaseWriter
        self._reader = reader          # Reader
        self._subs: dict[str, list[Callable]] = {}

    def subscribe(self, event_type: str, handler: Callable):
        if event_type not in _EVENT_TYPES:
            # 允许任意扩展类型，不阻塞
            _EVENT_TYPES.add(event_type)
        self._subs.setdefault(event_type, []).append(handler)

    def emit(self, event_type: str, payload: Optional[dict] = None,
             importance: float = 2, session_id: Optional[int] = None,
             source_table: Optional[str] = None, source_ids=None,
             actor: str = "user"):
        """记录事件（异步写库）并同步派发监听。

        actor 标记触发源（A 详设 PA-1）：'user'=外部触发（默认），
        'assistant'=她自己主动产生——主动循环的快照读取会过滤它，防自触发。
        """
        payload = payload or {}
        event_id = None
        try:
            record = {
                "session_id": session_id,
                "type": event_type,
                "importance": importance,
                "payload": json.dumps(payload, ensure_ascii=False),
                "source_table": source_table,
                "source_ids": json.dumps(source_ids) if source_ids else None,
                "actor": actor,
            }
            # 异步写库：放到写队列，不阻塞主流程
            def _write(conn: sqlite3.Connection):
                cur = conn.execute(
                    """INSERT INTO events (session_id, type, importance, payload, source_table, source_ids, actor)
                       VALUES (:session_id, :type, :importance, :payload, :source_table, :source_ids, :actor)""",
                    record,
                )
                return cur.lastrowid
            event_id = self._writer.execute(_write)
            record["id"] = event_id
        except Exception as e:  # noqa: BLE001
            logger.warning("EventBus persist failed: %s", e)

        # 同步派发监听器
        for handler in self._subs.get(event_type, []):
            try:
                handler(record)
            except Exception as e:  # noqa: BLE001
                logger.exception("Event handler %s failed: %s", event_type, e)
        return event_id

    async def emit_async(self, event_type: str, payload: Optional[dict] = None,
                         importance: float = 2, session_id: Optional[int] = None,
                         source_table: Optional[str] = None, source_ids=None,
                         actor: str = "user") -> Optional[int]:
        """emit 的异步版（重构方案 2.3 渐进迁移）：写队列以 await 等待，
        事件循环不再被 join 阻塞；派发语义与 emit 完全一致。仅限 async 上下文。
        """
        payload = payload or {}
        record = {
            "session_id": session_id,
            "type": event_type,
            "importance": importance,
            "payload": json.dumps(payload, ensure_ascii=False),
            "source_table": source_table,
            "source_ids": json.dumps(source_ids) if source_ids else None,
            "actor": actor,
        }

        def _write(conn: sqlite3.Connection):
            cur = conn.execute(
                """INSERT INTO events (session_id, type, importance, payload, source_table, source_ids, actor)
                   VALUES (:session_id, :type, :importance, :payload, :source_table, :source_ids, :actor)""",
                record,
            )
            return cur.lastrowid

        try:
            record["id"] = await self._writer.execute_async(_write)
        except Exception as e:  # noqa: BLE001
            logger.warning("EventBus persist failed: %s", e)

        for handler in self._subs.get(event_type, []):
            try:
                handler(record)
            except Exception as e:  # noqa: BLE001
                logger.exception("Event handler %s failed: %s", event_type, e)
        return record.get("id")

    def recent(self, event_type: Optional[str] = None, limit: int = 50) -> list:
        if event_type:
            return self._reader.query(
                "SELECT * FROM events WHERE type=? ORDER BY id DESC LIMIT ?",
                (event_type, limit),
            )
        return self._reader.query(
            "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
        )