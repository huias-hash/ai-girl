"""经济系统（需求 6.8）：单行钱包 + 流水账本。

模块化约束：任何需要金币进出的功能（当前：21点；规划：金币出口/解锁）都调
用本模块，禁止各自拼 economy/transactions SQL。

幂等设计（G 详设 §2.6）：
- settle()：事件 + 流水在同一个写事务内落地，transactions.source_event_id
  唯一约束保证同一事件只入账一次（崩溃重放不重复扣/发款）。
- spend()/spend_async()：可带 order_id（P66 商店购买幂等，2026-10-06）——
  单号落 transactions.source_event_id 复用同一唯一约束，同号重放返回原结果
  不二次扣款；不传则与 apply 同为无幂等键的旧语义（兼容）。
- grant_daily()：每日小额救济（N29，2026-10-06）——键
  'economy_daily_YYYYMMDD' 落 transactions.source_event_id 复用同一唯一
  约束，同日重放（proactive 每周期都跑每日回调）只发一次。
- apply()：普通即时流水（如下注），无事件幂等键。
"""
import asyncio
import json
import logging
import sqlite3
from typing import Optional

logger = logging.getLogger(__name__)

INITIAL_BALANCE = 1000

# 每日小额救济（N29，2026-10-06）：流水 type 与备注措辞（生活化，非系统腔）
DAILY_TX_TYPE = "economy_daily"
DAILY_NOTE = "今天的零花钱"


class EconomyError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Economy:
    def __init__(self, writer, reader, initial_balance: int = INITIAL_BALANCE):
        self.writer = writer
        self.reader = reader
        self.initial_balance = initial_balance

    def ensure(self):
        """建表后调用一次：确保单行钱包存在。"""
        self.writer.execute(lambda c: self._ensure_conn(c))

    def _ensure_conn(self, conn: sqlite3.Connection) -> dict:
        row = conn.execute("SELECT * FROM economy WHERE id=1").fetchone()
        if row:
            return dict(row)
        conn.execute("INSERT INTO economy (id, balance) VALUES (1, ?)",
                     (self.initial_balance,))
        return dict(conn.execute("SELECT * FROM economy WHERE id=1").fetchone())

    def balance(self) -> int:
        row = self.reader.query_one("SELECT balance FROM economy WHERE id=1")
        return int(row["balance"]) if row else 0

    # ------------------------------------------------------------------
    # 她的零花钱（2026-09-10 游戏批）：economy 行 her_purse 列，非记账级——
    # 只进结算事件 payload 与系统消息叙事，不进用户流水表。彩头闭环专用。
    # ------------------------------------------------------------------
    def her_purse(self) -> int:
        row = self.reader.query_one("SELECT her_purse FROM economy WHERE id=1")
        return int(row["her_purse"]) if row and row["her_purse"] is not None else 0

    async def balance_async(self) -> int:
        """balance() 的异步版：读走线程池，不在事件循环线程同步阻塞 Reader 锁。

        数值口径与 balance() 完全一致（同一 SQL、同一 reader）。
        """
        return await asyncio.to_thread(self.balance)

    async def her_purse_async(self) -> int:
        """her_purse() 的异步版：读走线程池，不在事件循环线程同步阻塞 Reader 锁。

        数值口径与 her_purse() 完全一致（同一 SQL、同一 reader）。
        """
        return await asyncio.to_thread(self.her_purse)

    def _sidepot_op(self, user_amount: int, her_amount: int, *, description: str,
                    game_session_id: int, her_stake: int):
        def _do(conn: sqlite3.Connection):
            # 彩头守卫：对局行已终局（天牌直结等）就不再开押——单写队列里
            # 同事务先查后写，与扣款原子；开押后无人派彩=双边扣款蒸发。
            # 行不存在（旧调用方/裸经济测试）不拦，维持原语义
            row = conn.execute(
                "SELECT status FROM game_sessions WHERE id=?",
                (game_session_id,)).fetchone()
            if row is not None and row["status"] in ("settled", "abandoned"):
                return None
            bal = self._balance_conn(conn)
            if bal < user_amount:
                return None
            cur = conn.execute(
                "UPDATE economy SET balance=balance-?, total_spent=total_spent+?, "
                "her_purse=her_purse-?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=1 AND her_purse>=?",
                (user_amount, user_amount, her_amount, her_amount))
            if cur.rowcount == 0:
                return None
            new_bal = conn.execute(
                "SELECT balance FROM economy WHERE id=1").fetchone()["balance"]
            conn.execute(
                "INSERT INTO transactions (type, amount, balance_after, description, "
                "game_session_id) VALUES (?, ?, ?, ?, ?)",
                ("game_sidepot", -user_amount, new_bal, description, game_session_id))
            conn.execute(
                "UPDATE game_sessions SET her_stake=? WHERE id=?",
                (her_stake, game_session_id))
            return True
        return _do

    def sidepot_open(self, user_amount: int, her_amount: int, *, description: str,
                     game_session_id: int, her_stake: int) -> bool:
        """开局押彩头（一个写事务）：用户扣 S 入流水 + 她钱包扣 S + 对局行记 S。

        她钱包不足 / 用户余额不足 → 整体不动账返回 False（单 UPDATE 守卫）。
        her_stake 同事务写进 game_sessions（崩溃恢复/放弃退款的事实源）。"""
        user_amount, her_amount, her_stake = int(user_amount), int(her_amount), int(her_stake)
        if user_amount <= 0 or her_amount <= 0 or user_amount != her_stake:
            return False
        return bool(self.writer.execute(
            self._sidepot_op(user_amount, her_amount, description=description,
                             game_session_id=game_session_id, her_stake=her_stake)))

    async def sidepot_open_async(self, user_amount: int, her_amount: int, *,
                                 description: str, game_session_id: int,
                                 her_stake: int) -> bool:
        """sidepot_open 的异步版：口径一致，写拥堵不卡事件循环。"""
        user_amount, her_amount, her_stake = int(user_amount), int(her_amount), int(her_stake)
        if user_amount <= 0 or her_amount <= 0 or user_amount != her_stake:
            return False
        return bool(await self.writer.execute_async(
            self._sidepot_op(user_amount, her_amount, description=description,
                             game_session_id=game_session_id, her_stake=her_stake)))

    def _her_apply_op(self, delta: int):
        def _do(conn: sqlite3.Connection):
            if delta < 0:
                cur = conn.execute(
                    "UPDATE economy SET her_purse=her_purse+?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=1 AND her_purse>=?",
                    (delta, -delta))
            else:
                cur = conn.execute(
                    "UPDATE economy SET her_purse=her_purse+?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=1", (delta,))
            if cur.rowcount == 0:
                return None
            return int(conn.execute(
                "SELECT her_purse FROM economy WHERE id=1").fetchone()["her_purse"])
        return _do

    def her_apply(self, delta: int, description: str = "") -> Optional[int]:
        """她的钱包即时增减（原子守卫，钳 ≥0）；返回变动后钱包（不足为 None）。
        description 仅日志语义：她的钱包不进用户流水表，叙事走系统消息/事件。"""
        delta = int(delta)
        if delta == 0:
            return self.her_purse()
        return self.writer.execute(self._her_apply_op(delta))

    async def her_apply_async(self, delta: int, description: str = "") -> Optional[int]:
        """her_apply 的异步版：口径一致，写拥堵不卡事件循环。"""
        delta = int(delta)
        if delta == 0:
            return self.her_purse()
        return await self.writer.execute_async(self._her_apply_op(delta))

    # ------------------------------------------------------------------
    # 每日小额救济（N29，2026-10-06）：她零花钱唯一来源=赢彩头，输光后彩头
    # stake<=0 静默永久关闭；用户余额见底后商店/游戏双双不可达。每日锚点给
    # 双方各发一笔小额零花钱兜底（金额与开关在 config economy.*，0=关）。
    # ------------------------------------------------------------------
    @staticmethod
    def daily_source_event_id(day: str) -> str:
        """某天的救济幂等键：'economy_daily_YYYYMMDD'（composition 传本地日期）。"""
        return f"economy_daily_{day}"

    def grant_daily(self, user_amount: int, her_amount: int, *, day: str) -> Optional[dict]:
        """每日救济发放（一个写事务）：用户余额 +user_amount 落流水 +
        她钱包 +her_amount（非记账级，不进用户流水表）。

        幂等：source_event_id='economy_daily_YYYYMMDD' 命中部分唯一索引
        （db.py idx_transactions_source_event，结算/spend order_id 同款）——
        同日重放返回 None 不动账；单侧 0=该侧跳过，双侧 ≤0 直接返回 None
        （0=关，连标记行也不留）；负数拒绝。返回 {"balance","her_purse"}。
        """
        user_amount, her_amount = int(user_amount), int(her_amount)
        if user_amount < 0 or her_amount < 0 or (user_amount <= 0 and her_amount <= 0):
            return None
        event_id = self.daily_source_event_id(day)
        note = DAILY_NOTE if user_amount > 0 else ""

        def _do(conn: sqlite3.Connection):
            # 幂等守卫（主防线，参照 _spend_op order_id 先例）：同日已发 → 不动账
            prev = conn.execute(
                "SELECT balance_after FROM transactions WHERE source_event_id=?",
                (event_id,)).fetchone()
            if prev is not None:
                return None
            row = conn.execute(
                "SELECT balance, her_purse FROM economy WHERE id=1").fetchone()
            if row is None:
                return None  # 钱包未初始化（ensure 未跑）：不发放
            new_bal = int(row["balance"]) + user_amount
            new_purse = int(row["her_purse"] or 0) + her_amount
            try:
                # 标记行=幂等键的家（user_amount=0 时金额 0、备注空，仅占键）
                conn.execute(
                    "INSERT INTO transactions (type, amount, balance_after, "
                    "description, source_event_id) VALUES (?, ?, ?, ?, ?)",
                    (DAILY_TX_TYPE, user_amount, new_bal, note, event_id))
            except sqlite3.IntegrityError:
                raise _AlreadySettled()
            conn.execute(
                "UPDATE economy SET balance=?, her_purse=?, "
                "total_earned=total_earned+?, updated_at=CURRENT_TIMESTAMP WHERE id=1",
                (new_bal, new_purse, max(0, user_amount)))
            return {"balance": new_bal, "her_purse": new_purse}
        try:
            return self.writer.execute(_do)
        except _AlreadySettled:
            logger.info("Daily allowance skipped (unique day) day=%s", day)
            return None

    def _apply_op(self, amount: int, tx_type: str, description: str,
                  game_session_id: Optional[int]):
        def _do(conn: sqlite3.Connection):
            bal = self._balance_conn(conn)
            new_bal = bal + amount
            conn.execute(
                "UPDATE economy SET balance=?, total_spent=total_spent+?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1",
                (new_bal, max(0, -amount)))
            conn.execute(
                "INSERT INTO transactions (type, amount, balance_after, description, "
                "game_session_id) VALUES (?, ?, ?, ?, ?)",
                (tx_type, amount, new_bal, description, game_session_id))
            return new_bal
        return _do

    def apply(self, amount: int, tx_type: str, description: str,
              game_session_id: Optional[int] = None) -> int:
        """即时流水（可正可负），返回变动后余额。调用方自行做业务校验。"""
        return self.writer.execute(self._apply_op(amount, tx_type, description,
                                                   game_session_id))

    async def apply_async(self, amount: int, tx_type: str, description: str,
                          game_session_id: Optional[int] = None) -> int:
        """apply 的异步版：写拥堵时挂起等 Future，不在事件循环线程同步阻塞；
        业务口径与 apply 完全一致。"""
        return await self.writer.execute_async(
            self._apply_op(amount, tx_type, description, game_session_id))

    def spend(self, amount: int, *, summary: str, tx_type: str = "shop",
              order_id: Optional[str] = None) -> Optional[int]:
        """商店消费（D5 金币出口，06 §6.6）：原子扣款，余额不足返回 None 不动账。

        单条 UPDATE 带 balance>=amount 条件——单写队列下天然无竞态；
        流水与扣款同事务。返回变动后余额。

        order_id（P66 购买幂等，2026-10-06）：客户端购买单号（如 shop 面板生成的
        client_order_id）。传入即启用幂等：同号重放返回首次结果不二次扣款——
        单写队列同事务先查 transactions.source_event_id 守卫（终态守卫，参照
        settle），复用其部分唯一索引（db.py idx_transactions_source_event）作
        最后防线；不传保持旧语义（不查不写幂等键，全部旧调用兼容）。"""
        op = self._spend_op(amount, summary=summary, tx_type=tx_type,
                            order_id=order_id)
        if op is None:
            return None
        try:
            return self.writer.execute(op)
        except _AlreadySettled:
            logger.info("Spend skipped (unique order) order_id=%s", order_id)
            return None

    async def spend_async(self, amount: int, *, summary: str,
                          tx_type: str = "shop",
                          order_id: Optional[str] = None) -> Optional[int]:
        """spend 的异步版：写拥堵时不卡事件循环（2026-09-10 体检 P1-4）。

        order_id 幂等语义与 spend 相同（P66，同号重放返回原结果不二次扣款）。"""
        op = self._spend_op(amount, summary=summary, tx_type=tx_type,
                            order_id=order_id)
        if op is None:
            return None
        try:
            return await self.writer.execute_async(op)
        except _AlreadySettled:
            logger.info("Spend skipped (unique order) order_id=%s", order_id)
            return None

    def _spend_op(self, amount: int, *, summary: str, tx_type: str,
                  order_id: Optional[str] = None):
        amount = int(amount)
        if amount <= 0:
            return None

        def _do(conn: sqlite3.Connection):
            if order_id:
                # 终态守卫（参照 settle）：同单号已落账 → 返回原结果不二次扣款，
                # 重放请求返回值与首次一致；守卫在余额检查前，扣到不足后重放
                # 也不会误报"金币不够"
                prev = conn.execute(
                    "SELECT balance_after FROM transactions WHERE source_event_id=?",
                    (order_id,)).fetchone()
                if prev is not None:
                    return int(prev["balance_after"])
            cur = conn.execute(
                "UPDATE economy SET balance=balance-?, total_spent=total_spent+?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1 AND balance>=?",
                (amount, amount, amount))
            if cur.rowcount == 0:
                return None
            new_bal = conn.execute(
                "SELECT balance FROM economy WHERE id=1").fetchone()["balance"]
            try:
                if order_id:
                    # 单号落 source_event_id，复用其部分唯一索引兜底（真触发即
                    # 不可达路径的防线）；与 settle 同款：异常整体回滚
                    conn.execute(
                        "INSERT INTO transactions (type, amount, balance_after, "
                        "description, source_event_id) VALUES (?, ?, ?, ?, ?)",
                        (tx_type, -amount, new_bal, summary, order_id))
                else:
                    conn.execute(
                        "INSERT INTO transactions (type, amount, balance_after, "
                        "description) VALUES (?, ?, ?, ?)",
                        (tx_type, -amount, new_bal, summary))
            except sqlite3.IntegrityError:
                raise _AlreadySettled()
            return int(new_bal)
        return _do

    def _settle_op(self, *, event_type: str, event_payload: dict, summary: str,
                   amount: int, tx_type: str, game_session_id: int,
                   finish_session_sql: Optional[tuple],
                   guard_sql: Optional[tuple],
                   extra_tx: Optional[list[tuple]], her_delta: int):
        payload_json = json.dumps(event_payload, ensure_ascii=False)

        def _do(conn: sqlite3.Connection):
            if guard_sql and conn.execute(*guard_sql).fetchone():
                return None  # 已终态：拒绝二次结算/退款
            bal = self._balance_conn(conn)
            extra_sum = sum(int(a) for _, a, _ in (extra_tx or []))
            new_bal = bal + amount
            cur = conn.execute(
                "INSERT INTO events (type, importance, payload) VALUES (?, 3, ?)",
                (event_type, payload_json))
            event_id = cur.lastrowid
            try:
                conn.execute(
                    "INSERT INTO transactions (type, amount, balance_after, description, "
                    "source_event_id, game_session_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (tx_type, amount, new_bal, summary, event_id, game_session_id))
            except sqlite3.IntegrityError:
                # source_event_id 唯一约束兜底：该事件已入账，整体回滚
                raise _AlreadySettled()
            running = new_bal
            for tx_t, tx_a, tx_d in (extra_tx or []):
                running += int(tx_a)
                # source_event_id 留空：唯一索引只允许一事件一主流水行；
                # 附加行的幂等由"主行唯一 + 同事务整体回滚"承担（守卫拦截时全灭）
                conn.execute(
                    "INSERT INTO transactions (type, amount, balance_after, description, "
                    "game_session_id) VALUES (?, ?, ?, ?, ?)",
                    (tx_t, int(tx_a), running, tx_d, game_session_id))
            conn.execute(
                "UPDATE economy SET balance=?, her_purse=her_purse+?, "
                "total_earned=total_earned+?, updated_at=CURRENT_TIMESTAMP WHERE id=1",
                (running, int(her_delta), max(0, amount + extra_sum)))
            if finish_session_sql:
                conn.execute(*finish_session_sql)
            return {"event_id": event_id, "balance": running}
        return _do

    def settle(self, *, event_type: str, event_payload: dict, summary: str,
               amount: int, tx_type: str, game_session_id: int,
               finish_session_sql: Optional[tuple] = None,
               guard_sql: Optional[tuple] = None,
               extra_tx: Optional[list[tuple]] = None,
               her_delta: int = 0) -> Optional[dict]:
        """结果级入账（幂等核心）：一个写事务内完成 守卫→事件→流水→余额→终态。

        - guard_sql: 可选 (sql, params)；查询命中任何行 → 视为"已终态"，返回 None
          不入账。这是重放守卫的**主防线**（事件 id 每次都是新的，唯一约束拦不住
          携带新事件的重复调用，只能兜底同 id 重放）。
        - finish_session_sql: 可选 (sql, params)，把业务侧终态（如 game_sessions）
          与入账放进同一事务，杜绝"钱动了状态没动"的中间态。
        - extra_tx: 附加用户流水 [(tx_type, amount, description)]（彩头派彩等），
          与主结算同事务同守卫——绝不允许出现"本金结算了、彩头没派"的中间态。
        - her_delta: 她钱包同事务增减（彩头赢家通吃/退还）。
        - 同一 event 重复调用（崩溃重放）→ 守卫/唯一约束拦截，返回 None。
        """
        op = self._settle_op(
            event_type=event_type, event_payload=event_payload, summary=summary,
            amount=amount, tx_type=tx_type, game_session_id=game_session_id,
            finish_session_sql=finish_session_sql, guard_sql=guard_sql,
            extra_tx=extra_tx, her_delta=her_delta)
        try:
            return self.writer.execute(op)
        except _AlreadySettled:
            logger.info("Settle skipped (unique event) session=%s", game_session_id)
            return None

    async def settle_async(self, *, event_type: str, event_payload: dict, summary: str,
                           amount: int, tx_type: str, game_session_id: int,
                           finish_session_sql: Optional[tuple] = None,
                           guard_sql: Optional[tuple] = None,
                           extra_tx: Optional[list[tuple]] = None,
                           her_delta: int = 0) -> Optional[dict]:
        """settle 的异步版：业务口径与 settle 完全一致，写拥堵不卡事件循环。"""
        op = self._settle_op(
            event_type=event_type, event_payload=event_payload, summary=summary,
            amount=amount, tx_type=tx_type, game_session_id=game_session_id,
            finish_session_sql=finish_session_sql, guard_sql=guard_sql,
            extra_tx=extra_tx, her_delta=her_delta)
        try:
            return await self.writer.execute_async(op)
        except _AlreadySettled:
            logger.info("Settle skipped (unique event) session=%s", game_session_id)
            return None

    def refund(self, *, summary: str, amount: int, game_session_id: int,
               event_payload: dict, guard_sql: Optional[tuple] = None,
               finish_session_sql: Optional[tuple] = None,
               extra_tx: Optional[list[tuple]] = None,
               her_delta: int = 0) -> Optional[dict]:
        """放弃=退款：与 settle 同一套幂等机制；终态可与退款同事务（防双退款窗）。"""
        return self.settle(event_type="game_abandon", event_payload=event_payload,
                           summary=summary, amount=amount, tx_type="game_refund",
                           game_session_id=game_session_id, guard_sql=guard_sql,
                           finish_session_sql=finish_session_sql,
                           extra_tx=extra_tx, her_delta=her_delta)

    async def refund_async(self, *, summary: str, amount: int, game_session_id: int,
                           event_payload: dict, guard_sql: Optional[tuple] = None,
                           finish_session_sql: Optional[tuple] = None,
                           extra_tx: Optional[list[tuple]] = None,
                           her_delta: int = 0) -> Optional[dict]:
        """refund 的异步版：口径与 refund 一致，走 settle_async。"""
        return await self.settle_async(
            event_type="game_abandon", event_payload=event_payload,
            summary=summary, amount=amount, tx_type="game_refund",
            game_session_id=game_session_id, guard_sql=guard_sql,
            finish_session_sql=finish_session_sql,
            extra_tx=extra_tx, her_delta=her_delta)

    @staticmethod
    def _balance_conn(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT balance FROM economy WHERE id=1").fetchone()
        if row is None:
            raise EconomyError("no_wallet", "钱包未初始化")
        return int(row["balance"])


class _AlreadySettled(Exception):
    """内部信号：唯一约束命中 → 整体回滚并由 settle() 转为 None。"""
