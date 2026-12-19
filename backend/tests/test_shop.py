"""金币商店单元测试（06 §6.6 金币出口 / D5，2026-09-09）。

运行：python tests/test_shop.py
覆盖：economy.spend（正常扣款+流水/余额不足不动账/非正数拒绝/连续扣到不足）、
购买幂等（P66，2026-10-06：同 order_id 重放只扣一次且返回一致/余额清零后重放
不误报/换单号正常扣款/async 路径同语义/无 order_id 旧调用兼容）、
商店配置条目完整性（id/price/reaction_pool）、兜底话术池非空。
零出网、零 LLM。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from economy import Economy                  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


def main():
    print("[shop]")
    tmp = tempfile.mkdtemp(prefix="aigirl_shop_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    eco = Economy(writer, reader, initial_balance=100)
    eco.ensure()

    # 配置条目完整性（商店条目是 config 驱动的，坏配置要在测试期暴露）
    items = cfg.get("shop.items") or []
    check("商店条目非空", len(items) >= 2)
    check("条目字段齐全", all(
        i.get("id") and isinstance(i.get("price"), int) and i["price"] > 0
        and i.get("name") and i.get("reaction_pool") for i in items))
    check("条目 id 无重复", len({i["id"] for i in items}) == len(items))

    # spend：正常扣款 + 流水
    bal = eco.spend(30, summary="商店消费：送她一朵花")
    check("扣款返回新余额", bal == 70)
    tx = reader.query_one(
        "SELECT * FROM transactions WHERE type='shop' ORDER BY id DESC LIMIT 1")
    check("流水记录（-30/余额70）", tx and tx["amount"] == -30
          and tx["balance_after"] == 70 and "送她一朵花" in tx["description"])

    # 余额不足：返回 None 且完全不动账（无流水、余额不变）
    bal = eco.spend(999, summary="买不起的东西")
    check("不足返回 None", bal is None)
    check("不足不动余额", eco.balance() == 70)
    n = reader.query_one("SELECT COUNT(*) c FROM transactions WHERE type='shop'")["c"]
    check("不足不写流水", n == 1)

    # 恰好花光 + 连续消费
    bal = eco.spend(70, summary="商店消费：约她打游戏")
    check("花光到 0", bal == 0)
    check("0 余额再买拒", eco.spend(1, summary="x") is None)

    # 非正数拒绝
    check("0/负数拒绝", eco.spend(0, summary="x") is None
          and eco.spend(-5, summary="x") is None)

    # P66 购买幂等（2026-10-06）：同 order_id 重放只扣一次且返回一致；
    # 无 order_id 的旧调用不写幂等键、行为不变（兼容不启用）
    writer.execute(lambda c: c.execute(
        "UPDATE economy SET balance=100, total_spent=0 WHERE id=1"))
    bal1 = eco.spend(30, summary="商店消费：幂等测试", order_id="buy-idem-001")
    check("带单号扣款返回新余额", bal1 == 70)
    bal2 = eco.spend(30, summary="商店消费：幂等测试", order_id="buy-idem-001")
    check("同单号重放返回一致", bal1 is not None and bal1 == bal2)
    check("同单号只扣一次", eco.balance() == 70)
    n = reader.query_one(
        "SELECT COUNT(*) c FROM transactions WHERE source_event_id='buy-idem-001'")["c"]
    check("同单号流水唯一", n == 1)
    # 扣到不足后重放：守卫在余额检查之前，仍返回原结果不误报"金币不够"
    writer.execute(lambda c: c.execute("UPDATE economy SET balance=0 WHERE id=1"))
    check("余额清零后重放仍返回原结果",
          eco.spend(30, summary="商店消费：幂等测试", order_id="buy-idem-001") == 70)
    # 不同单号正常扣款；async 路径（shop.py 实调 spend_async）幂等语义相同
    writer.execute(lambda c: c.execute("UPDATE economy SET balance=100 WHERE id=1"))
    check("换新单号正常扣款", eco.spend(10, summary="商店消费：无单号旧路径") == 90)
    import asyncio
    a1 = asyncio.run(eco.spend_async(30, summary="商店消费：异步路径",
                                     order_id="buy-idem-002"))
    a2 = asyncio.run(eco.spend_async(30, summary="商店消费：异步路径",
                                     order_id="buy-idem-002"))
    check("async 同单号只扣一次且返回一致",
          a1 == 60 and a2 == 60 and eco.balance() == 60)
    n = reader.query_one(
        "SELECT COUNT(*) c FROM transactions WHERE type='shop' "
        "AND source_event_id IS NOT NULL")["c"]
    check("幂等键恰两单（无单号流水不落键）", n == 2)
    n = reader.query_one(
        "SELECT COUNT(*) c FROM transactions WHERE type='shop' "
        "AND source_event_id IS NULL")["c"]
    check("无单号旧调用 source_event_id 留空", n >= 1)

    # 兜底话术池非空且可取样
    import random
    pool = items[0].get("reaction_pool") or []
    check("兜底池取样可用", isinstance(random.choice(pool), str))

    print(f"\n===== shop: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
