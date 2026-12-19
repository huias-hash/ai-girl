"""经济系统单测：settle/refund 幂等与重放守卫（纯临时库，零出网）。

运行：python tests/test_economy.py
覆盖（对照 economy.py 与 G 详设 §2.6 幂等设计）：
- settle 正常入账：余额变动 + transactions 落一条带 source_event_id +
  finish_session_sql 同事务把 game_sessions.status 置终态
- settle 重放：同一局第二次 settle 返回 None、余额不变、不新增流水/事件
  （guard_sql 主防线——事件 id 每次都是新的，唯一约束拦不住新事件重放）
- refund 幂等：refund 后再 refund / 后到 settle 均被拦、余额只退一次
- settle 与 refund 互斥：已 settled 的局 refund 被 guard 拦（返回 None、钱不动）
- finish_session_sql 与入账同事务：finish_sql 引用不存在的表触发异常 →
  余额/流水/事件整体回滚，且写通道仍可用
- grant_daily 每日救济（N29）：双方各自入账（用户余额+流水、她的钱包不进
  用户流水）、同日幂等只发一次（source_event_id 唯一索引）、次日可再发、
  单/双侧 0=关 不动账不留痕
"""
import asyncio
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from economy import Economy                        # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                                # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


# 与 games/service.py 的 settle/refund 调用点同一格式：终态守卫主防线
_GUARD = ("SELECT id FROM game_sessions WHERE id=? AND "
          "status IN ('settled','abandoned')")


def make_economy(tmpdir):
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    return economy, writer, reader


def insert_session(writer, status="player_turn", bet=100):
    return writer.execute(lambda c: c.execute(
        "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
        "VALUES ('blackjack', ?, ?, '{}')", (status, bet)).lastrowid)


def tx_count(reader):
    return len(reader.query("SELECT id FROM transactions"))


def ev_count(reader):
    return len(reader.query("SELECT id FROM events"))


def test_settle_and_replay():
    print("[settle]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_eco_")
    economy, writer, reader = make_economy(tmpdir)

    # ---- 正常入账 ----
    sid = insert_session(writer, bet=100)
    result = economy.settle(
        event_type="game_end", event_payload={"result": "win"},
        summary="test win", amount=150, tx_type="game_win",
        game_session_id=sid, guard_sql=(_GUARD, (sid,)),
        finish_session_sql=("UPDATE game_sessions SET status='settled', outcome='win', "
                            "ended_at=CURRENT_TIMESTAMP WHERE id=?", (sid,)))
    check("settle 返回入账结果", result is not None and result["balance"] == 1150,
          str(result))
    check("settle 余额 +150", economy.balance() == 1150, economy.balance())
    tx = reader.query_one("SELECT * FROM transactions WHERE game_session_id=?", (sid,))
    check("流水落一条带 source_event_id",
          tx is not None and tx["source_event_id"] is not None
          and tx["amount"] == 150 and tx["type"] == "game_win", str(tx))
    check("流水 source_event_id 指向本次事件",
          tx["source_event_id"] == result["event_id"])
    ev = reader.query_one("SELECT type, payload FROM events WHERE id=?",
                          (tx["source_event_id"],))
    check("事件落库 game_end", ev is not None and ev["type"] == "game_end"
          and "win" in ev["payload"])
    row = reader.query_one("SELECT status, outcome FROM game_sessions WHERE id=?", (sid,))
    check("finish_session_sql 置终态", row["status"] == "settled"
          and row["outcome"] == "win", str(row))
    eco_row = reader.query_one("SELECT balance, total_earned FROM economy WHERE id=1")
    check("钱包 total_earned 同步累计", eco_row["total_earned"] == 150, str(eco_row))

    # ---- 重放：同局第二次 settle（携带新事件）被 guard_sql 主防线拦截 ----
    bal = economy.balance()
    n_tx, n_ev = tx_count(reader), ev_count(reader)
    again = economy.settle(
        event_type="game_end", event_payload={"result": "win", "replay": True},
        summary="replayed settle", amount=150, tx_type="game_win",
        game_session_id=sid, guard_sql=(_GUARD, (sid,)),
        finish_session_sql=("UPDATE game_sessions SET status='settled', outcome='win', "
                            "ended_at=CURRENT_TIMESTAMP WHERE id=?", (sid,)))
    check("重放 settle 返回 None", again is None, str(again))
    check("重放后余额不变", economy.balance() == bal, economy.balance())
    check("重放不新增流水/事件",
          tx_count(reader) == n_tx and ev_count(reader) == n_ev)

    # ---- settle 与 refund 互斥：已 settled 的局 refund 被 guard 拦 ----
    r4 = economy.refund(summary="late refund", amount=100, game_session_id=sid,
                        event_payload={"reason": "late"},
                        guard_sql=(_GUARD, (sid,)),
                        finish_session_sql=(
                            "UPDATE game_sessions SET status='abandoned', "
                            "ended_at=CURRENT_TIMESTAMP WHERE id=?", (sid,)))
    check("已 settled 的局 refund 被拦", r4 is None and economy.balance() == bal)
    row = reader.query_one("SELECT status FROM game_sessions WHERE id=?", (sid,))
    check("被拦后终态不被改写", row["status"] == "settled", row["status"])

    # ---- finish_session_sql 与入账同事务：失败整体回滚 ----
    sid5 = insert_session(writer, bet=70)
    bal5, n_tx5, n_ev5 = economy.balance(), tx_count(reader), ev_count(reader)
    raised = False
    try:
        economy.settle(
            event_type="game_end", event_payload={"result": "win"},
            summary="doomed settle", amount=70, tx_type="game_win",
            game_session_id=sid5, guard_sql=(_GUARD, (sid5,)),
            finish_session_sql=("UPDATE no_such_table SET x=1", ()))
    except sqlite3.OperationalError:
        raised = True
    check("finish_sql 失败抛异常", raised)
    check("整体回滚：余额不动", economy.balance() == bal5, economy.balance())
    check("整体回滚：无新流水", tx_count(reader) == n_tx5)
    check("整体回滚：无新事件", ev_count(reader) == n_ev5)
    probe = economy.apply(0, "probe", "回滚后写通道探针")
    check("回滚后写通道仍可用", probe == bal5
          and economy.balance() == bal5)


def test_refund_idempotent():
    print("[refund]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_eco_")
    economy, writer, reader = make_economy(tmpdir)

    sid = insert_session(writer, status="player_turn", bet=40)
    r1 = economy.refund(summary="abandon refund", amount=40, game_session_id=sid,
                        event_payload={"reason": "user_abandon"},
                        guard_sql=(_GUARD, (sid,)),
                        finish_session_sql=(
                            "UPDATE game_sessions SET status='abandoned', "
                            "ended_at=CURRENT_TIMESTAMP WHERE id=?", (sid,)))
    check("refund 首次成功入账", r1 is not None and r1["balance"] == 1040, str(r1))
    refunds = reader.query("SELECT * FROM transactions WHERE type='game_refund'")
    check("退款流水一条且带 source_event_id",
          len(refunds) == 1 and refunds[0]["source_event_id"] is not None
          and refunds[0]["game_session_id"] == sid)
    row = reader.query_one("SELECT status FROM game_sessions WHERE id=?", (sid,))
    check("refund 同事务置 abandoned", row["status"] == "abandoned", row["status"])

    # 二次 refund：guard 拦截（终态与退款同事务，防双退款窗）
    bal, n_tx = economy.balance(), tx_count(reader)
    r2 = economy.refund(summary="double refund", amount=40, game_session_id=sid,
                        event_payload={"reason": "again"}, guard_sql=(_GUARD, (sid,)))
    check("二次 refund 被拦", r2 is None and economy.balance() == bal, str(r2))
    check("退款只入账一次", tx_count(reader) == n_tx
          and len(reader.query("SELECT * FROM transactions WHERE type='game_refund'")) == 1)

    # refund 之后补一个 settle：同样被 guard 拦（abandoned 也是终态）
    r3 = economy.settle(
        event_type="game_end", event_payload={"result": "win"},
        summary="settle after refund", amount=200, tx_type="game_win",
        game_session_id=sid, guard_sql=(_GUARD, (sid,)),
        finish_session_sql=("UPDATE game_sessions SET status='settled' WHERE id=?",
                            (sid,)))
    check("refund 后 settle 被拦", r3 is None and economy.balance() == bal, str(r3))
    check("终态保持 abandoned",
          reader.query_one("SELECT status FROM game_sessions WHERE id=?", (sid,))
          ["status"] == "abandoned")


def test_daily_allowance():
    print("[daily]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_eco_")
    economy, writer, reader = make_economy(tmpdir)

    # ---- 首次发放：双方各自入账 ----
    bal, purse = economy.balance(), economy.her_purse()
    r = economy.grant_daily(20, 10, day="20261006")
    check("首次发放返回双方新值", r is not None and r["balance"] == bal + 20
          and r["her_purse"] == purse + 10, str(r))
    check("用户余额 +20", economy.balance() == bal + 20, economy.balance())
    check("她的钱包 +10（各自入账）", economy.her_purse() == purse + 10,
          economy.her_purse())
    tx = reader.query_one(
        "SELECT * FROM transactions WHERE source_event_id='economy_daily_20261006'")
    check("流水一条 tx_type=economy_daily +生活化备注",
          tx is not None and tx["type"] == "economy_daily" and tx["amount"] == 20
          and tx["description"] == "今天的零花钱", str(dict(tx) if tx else None))
    check("她侧不进用户流水（非记账级，同日仅一条）", tx_count(reader) == 1)
    eco_row = reader.query_one("SELECT total_earned FROM economy WHERE id=1")
    check("total_earned 同步累计救济", eco_row["total_earned"] == 20, str(eco_row))

    # ---- 同日重放：幂等只发一次（bind_daily 每周期重跑同款场景）----
    r2 = economy.grant_daily(20, 10, day="20261006")
    check("同日重放返回 None", r2 is None, str(r2))
    check("同日余额/钱包不动", economy.balance() == bal + 20
          and economy.her_purse() == purse + 10)
    check("同日不新增流水", tx_count(reader) == 1, tx_count(reader))

    # ---- 次日：新键正常再发 ----
    r3 = economy.grant_daily(20, 10, day="20261007")
    check("次日再发到账", r3 is not None and economy.balance() == bal + 40
          and economy.her_purse() == purse + 20, str(r3))
    check("次日流水共两条", len(reader.query(
        "SELECT id FROM transactions WHERE type='economy_daily'")) == 2)

    # ---- 0=关：双侧 0 不动账不留痕 ----
    n_tx = tx_count(reader)
    r4 = economy.grant_daily(0, 0, day="20261008")
    check("双侧 0 返回 None（0=关）", r4 is None, str(r4))
    check("0=关 不动账", economy.balance() == bal + 40
          and economy.her_purse() == purse + 20)
    check("0=关 不留标记行", tx_count(reader) == n_tx, tx_count(reader))

    # ---- 单侧 0：另一侧照发（标记行仍落，幂等键有家）----
    r5 = economy.grant_daily(0, 10, day="20261008")
    check("用户 0 时她侧照发", r5 is not None
          and economy.her_purse() == purse + 30
          and economy.balance() == bal + 40, str(r5))
    check("单侧 0 流水金额为 0",
          reader.query_one(
              "SELECT amount FROM transactions WHERE source_event_id="
              "'economy_daily_20261008'")["amount"] == 0)

    # ---- 负数拒绝（防配置手滑成负数反向抽水）----
    r6 = economy.grant_daily(-5, 10, day="20261009")
    check("负数金额拒绝", r6 is None and economy.balance() == bal + 40
          and economy.her_purse() == purse + 30, str(r6))


def test_async_read_consistency():
    """§8.1-2（交底 §3.3）：balance()/her_purse() 与 *_async() 数值口径完全一致。

    async 版是 asyncio.to_thread(同步版) 包装，同一 SQL、同一 reader；
    必须同时读同步与异步版本比对，不能只断言 async 有返回值。
    """
    print("[async 读一致性]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_eco_async_")
    economy, writer, reader = make_economy(tmpdir)

    async def scenario():
        # 初始值：同步/异步同值
        check("balance() == balance_async()（初始）",
              economy.balance() == await economy.balance_async(),
              f"{economy.balance()} vs {await economy.balance_async()}")
        check("her_purse() == her_purse_async()（初始）",
              economy.her_purse() == await economy.her_purse_async(),
              f"{economy.her_purse()} vs {await economy.her_purse_async()}")

        # 改动后再比对：to_thread 走线程池读，数值仍必须与同步版一致
        economy.apply(50, "probe", "一致性探针")
        economy.her_apply(15, "一致性探针")
        bal_sync, bal_async = economy.balance(), await economy.balance_async()
        purse_sync, purse_async = economy.her_purse(), await economy.her_purse_async()
        check("balance() == balance_async()（改动后）", bal_sync == bal_async,
              f"{bal_sync} vs {bal_async}")
        check("her_purse() == her_purse_async()（改动后）",
              purse_sync == purse_async, f"{purse_sync} vs {purse_async}")

    asyncio.run(scenario())


if __name__ == "__main__":
    test_settle_and_replay()
    test_refund_idempotent()
    test_daily_allowance()
    test_async_read_consistency()
    print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
    sys.exit(1 if FAIL else 0)
