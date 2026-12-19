"""送达层（A 详设 §2.5~2.7 简化版）。

渠道两个：
- push：`proactive_push` WS 消息 → Electron 主进程弹系统通知
  （是否真弹由主进程判断：主窗聚焦时只进气泡不弹系统通知）；
- chat：主动消息写 messages 落聊天流 + `proactive_message` 推渲染。

去重（PA-8）：notif_key = f"{action}:{event_id}"，notification_history
event_id/notif_key 双 UNIQUE——同一条主动绝不弹两次。
桌宠/迷你面板渠道留桩（下一刀）。
"""
import logging
import sqlite3

logger = logging.getLogger(__name__)


class Sender:
    def __init__(self, store, writer, reader, push_fn, title_fn=None):
        self.store = store
        self.writer = writer
        self.reader = reader
        self._push = push_fn                  # async (type_, payload) -> None
        self._title_fn = title_fn or (lambda: "可栗")

    def _reserve(self, event_id, notif_key: str) -> bool:
        """幂等登记：notif_key 已存在 → False（重复通知拦截）。

        event_id/notif_key 双 UNIQUE：同 eid 换 action 会撞 event_id 唯一键
        （ON CONFLICT(notif_key) 兜不住）→ 吞 IntegrityError 视为重复，绝不抛。
        """
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO notification_history (event_id, notif_key, channel_used, status) "
                "VALUES (?, ?, '', 'pending') "
                "ON CONFLICT DO NOTHING",
                (event_id, notif_key))
            return cur.rowcount > 0
        try:
            return bool(self.writer.execute(_do))
        except sqlite3.IntegrityError:
            return False

    def _mark(self, notif_key: str, channel_used: str, status: str = "sent"):
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "UPDATE notification_history SET channel_used=?, status=? WHERE notif_key=?",
                (channel_used, status, notif_key))
        try:
            self.writer.execute(_do)
        except Exception:  # noqa: BLE001
            logger.warning("notification_history mark failed: %s", notif_key)

    async def deliver(self, decision: dict, event_id: int, urgency: str) -> dict:
        """送达一条主动消息。返回 {"channels": [...]} 或 {"dedup": True}。"""
        action = decision.get("action") or "ambient"
        content = decision.get("content") or ""
        notif_key = f"{action}:{event_id}"
        if not self._reserve(event_id, notif_key):
            return {"dedup": True}

        channels = []
        title = self._title_fn()
        if urgency == "high":
            title = f"{title}·提醒"
        # P4：先落消息行，proactive_push 带上 message_id，端侧通知点击可回跳该条；
        # 无正文（罕见）时 message_id=None，不影响既有 push/chat 双通道与去重。
        msg_id = None
        if content:
            msg_id = await self.store.insert_message_async("assistant", content)
        try:
            await self._push("proactive_push", {
                "notif_key": notif_key, "event_id": event_id,
                "title": title, "body": content, "urgency": urgency,
                "action": action, "message_id": msg_id})
        except Exception:
            # 补偿：推送通道失败（WS 断连等）回滚刚落的消息行，不留幽灵消息
            # （保持旧"推送先抛、未落消息"的失败语义；回滚本身失败也不掩盖原异常）。
            if msg_id is not None:
                try:
                    await self.writer.execute_async(
                        lambda conn, _mid=msg_id: conn.execute(
                            "DELETE FROM messages WHERE id=?", (_mid,)))
                except Exception:
                    pass
            raise
        channels.append("push")

        if content:
            await self._push("proactive_message", {
                "message_id": msg_id, "content": content,
                "action": action, "urgency": urgency, "event_id": event_id,
                # 邀约专用：她这局想玩的桌（前端据此渲染"来一局"按钮，2026-09-10）
                **({"game": decision["game"]} if decision.get("game") else {})})
            channels.append("chat")

        self._mark(notif_key, "+".join(channels) or "none", "sent")
        return {"channels": channels}
