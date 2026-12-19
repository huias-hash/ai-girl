"""亲密度单元测试（硬约束 8 / D 详设 §2.8 / D1 仪式感 2026-09-09）。

运行：python tests/test_relationship.py
覆盖：累计公式（日常/封顶/每日首互动加成）、晋级 stage_up 事件 + on_stage_up
回调（含 prev_stage 与 payload 扩展 next_at/progress）、access_allowed 分级。
零出网、零 LLM。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus          # noqa: E402
import db as schema                          # noqa: E402
from persona import PersonaManager           # noqa: E402
from relationship import RelationshipManager, level_of  # noqa: E402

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


def make_env(tmpdir):
    cfg = Config(os.path.join(tmpdir, "config.json"))
    writer = DatabaseWriter(os.path.join(tmpdir, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmpdir, "database.db"))
    events = EventBus(writer, reader)
    persona = PersonaManager(os.path.join(tmpdir, "personas"))
    return RelationshipManager(cfg, writer, reader, events, persona), writer, reader


def main():
    print("[relationship]")
    rel, writer, reader = make_env(tempfile.mkdtemp(prefix="aigirl_rel_"))

    # 首次累计：建行 + 每日首互动加成 + days_together=1
    rel._gain(0.2)
    p = rel.payload()
    check("首次累计含日加成", abs(p["closeness"] - 1.2) < 1e-6, str(p))  # 0.2 + bonus 1.0
    check("days_together 计 1 天", p["days_together"] == 1)
    check("L1 初档 next_at=10", p["level"] == 1 and p["next_at"] == 10
          and abs(p["progress"] - 0.12) < 0.01)

    # 每日封顶（默认 6.0）：灌到封顶后不再涨
    for _ in range(20):
        rel._gain(1.0)
    p = rel.payload()
    check("单日封顶生效", p["closeness"] == 6.0, str(p))  # 1.2 + 4.8 = 6.0

    # 晋级：推过 10 → 回调 + events 落库；跨日（改 last_active_date）拿新额度
    seen = []
    rel.on_stage_up = lambda payload: seen.append(payload)

    def _new_day():
        writer.execute(lambda c: c.execute(
            "UPDATE relationship SET last_active_date='2000-01-01'"))

    _new_day()
    rel._gain(5.0)   # 6.0 + 1.0(bonus) + 5.0 → 12.0 → acquaintance
    p = rel.payload()
    check("晋级 acquaintance", p["stage"] == "acquaintance" and p["level"] == 2)
    check("晋级回调触发一次", len(seen) == 1)
    if seen:
        s = seen[0]
        check("回调带 prev_stage", s.get("prev_stage") == "stranger")
        check("回调 payload 含进度", s.get("level") == 2 and s.get("next_at") == 30)
    ev = reader.query("SELECT * FROM events WHERE type='stage_up'")
    check("stage_up 事件落库", len(ev) == 1 and ev[0]["actor"] == "assistant")

    # 不晋级不再回调
    rel._gain(0.2)
    check("未晋级不回调", len(seen) == 1)

    # 回调异常不影响入账
    def _boom(payload):
        raise RuntimeError("boom")
    rel.on_stage_up = _boom
    writer.execute(lambda c: c.execute("UPDATE relationship SET closeness=25"))
    _new_day()
    rel._gain(5.0)  # 25 + 1.0(bonus) + 5.0 = 31 → friend（单日额度恰好 6 不被截）
    check("回调炸不影响入账", rel.payload()["stage"] == "friend")
    rel.on_stage_up = None

    # payload 满级口径
    writer.execute(lambda c: c.execute("UPDATE relationship SET closeness=88.8"))
    p = rel.payload()
    check("满级 progress=1 无 next_at", p["next_at"] is None and p["progress"] == 1.0
          and p["level"] == 4)

    # level_of 边界（>=10 即 L2）
    check("level_of 边界", level_of(9.99, [10, 30, 60]) == 1
          and level_of(10, [10, 30, 60]) == 2 and level_of(60, [10, 30, 60]) == 4)

    # access_allowed 分级（diary=L4 / monthly=L3 / daily=L2）
    rel2, _, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rel2_"))
    rel2._gain(1.0)  # L1
    check("L1 日记不可读", not rel2.access_allowed("diary"))
    writer2 = rel2.writer
    writer2.execute(lambda c: c.execute("UPDATE relationship SET closeness=35"))
    check("L3 周总结可读/日记仍锁", rel2.access_allowed("monthly")
          and not rel2.access_allowed("diary"))

    # 阈值双源回归：_stage_of 与 level() 同源自 config levels
    rel3, _, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rel3_"))
    rel3.cfg.update({"relationship": {"levels": [0, 5, 10]}})
    check("levels=[0,5,10] 6→L3/friend 同变",
          rel3._stage_of(6) == "friend" and level_of(6, [0, 5, 10]) == 3,
          f"stage={rel3._stage_of(6)} level={level_of(6, [0, 5, 10])}")
    check("levels=[0,5,10] 0→L2/acquaintance 同变",
          rel3._stage_of(0) == "acquaintance" and level_of(0, [0, 5, 10]) == 2)
    check("levels=[0,5,10] 11→L4/close 同变",
          rel3._stage_of(11) == "close" and level_of(11, [0, 5, 10]) == 4)
    check("levels=[0,5,10] -1→L1/stranger 同变",
          rel3._stage_of(-1) == "stranger" and level_of(-1, [0, 5, 10]) == 1)
    # 默认阈值映射不变
    check("默认阈值 35→L3/friend",
          rel._stage_of(35) == "friend" and level_of(35, [10, 30, 60]) == 3)

    print(f"\n===== relationship: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
