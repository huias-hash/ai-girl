"""M-C 自然语言反馈纠错单测（2026-12-06）。零出网、临时目录。

覆盖文档 §4.4 五条：
① 明确纠正句 → 触发 ② 单纯新信息 → 不触发 ③ 模型炸/超时 → 静默无副作用
④ 纠正后旧记忆被取代且新事实入库 ⑤ 不影响聊天主链（后台任务内异常不上抛）。
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from store import Store                      # noqa: E402
from models.embedding import KeywordEmbedding  # noqa: E402
from memory.manager import MemoryManager     # noqa: E402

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


class _Model:
    def __init__(self, reply: str = "", raise_exc: Exception | None = None,
                 sleep: float = 0.0):
        self.reply = reply
        self.raise_exc = raise_exc
        self.sleep = sleep
        self.calls = 0

    async def complete(self, prompt, purpose: str = ""):
        self.calls += 1
        if self.raise_exc:
            raise self.raise_exc
        if self.sleep:
            await asyncio.sleep(self.sleep)
        return self.reply


def _build(judge: _Model | None):
    tmp = tempfile.mkdtemp(prefix="aigirl_corr_")
    db_path = os.path.join(tmp, "database.db")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(db_path)
    store = Store(writer, reader, lambda: 1)
    embed = KeywordEmbedding({})
    holder = {"judge": judge}
    mem = MemoryManager(cfg, writer, reader, None, embed, store=store,
                        curator_model_getter=lambda: holder["judge"])
    return cfg, writer, reader, store, mem, holder


def _count(reader) -> int:
    return reader.query_one("SELECT COUNT(*) c FROM memories WHERE is_deleted=0")["c"]


def main():
    print("[memory_correction]")

    # ①④ 明确纠正句 → 触发：新事实入库，旧记忆被取代，写 memory_corrected 事件
    cfg, writer, reader, store, mem, holder = _build(None)
    old_id = store.insert_fact("用户在上海上班", 3.0)
    before = _count(reader)
    holder["judge"] = _Model(json.dumps({
        "correction": True, "target_hint": "工作地点",
        "new_fact": "用户已经搬回北京上班"}))
    raised = None
    try:
        asyncio.run(mem.detect_correction("我早就搬回北京了", "好的，记下来了"))
    except Exception as e:  # noqa: BLE001
        raised = e
    check("⑤ 纠错旁路不上抛异常", raised is None, repr(raised))
    check("① 纠正触发后新增一条事实", _count(reader) == before + 1,
          f"{before} → {_count(reader)}")
    new_row = reader.query_one(
        "SELECT id, content, superseded_by FROM memories WHERE is_deleted=0 "
        "AND id != ? ORDER BY id DESC LIMIT 1", (old_id,))
    check("④ 新事实入库", new_row is not None and "北京" in new_row["content"],
          str(dict(new_row) if new_row else None))
    check("④ 旧记忆被新事实取代",
          store.get_memory(old_id)["superseded_by"] == new_row["id"])
    events = reader.query("SELECT payload FROM events WHERE type='memory_corrected'")
    check("① 写 memory_corrected 事件", len(events) >= 1, str(len(events)))

    # ② 单纯新信息 → 不触发：不入库、不写事件
    cfg2, _, reader2, store2, mem2, holder2 = _build(None)
    holder2["judge"] = _Model(json.dumps(
        {"correction": False, "target_hint": "", "new_fact": ""}))
    before2 = _count(reader2)
    asyncio.run(mem2.detect_correction("我周末想去看画展", "听起来不错"))
    check("② 新信息不新增记忆", _count(reader2) == before2)
    check("② 新信息不写纠错事件",
          reader2.query_one("SELECT COUNT(*) c FROM events WHERE type='memory_corrected'")["c"] == 0)

    # ③ 模型炸 / 超时 → 静默无副作用
    cfg3, _, reader3, store3, mem3, holder3 = _build(None)
    before3 = _count(reader3)
    holder3["judge"] = _Model(raise_exc=RuntimeError("model down"))
    raised3 = None
    try:
        asyncio.run(mem3.detect_correction("不是这样的", "嗯？"))
    except Exception as e:  # noqa: BLE001
        raised3 = e
    check("③ 模型炸不上抛", raised3 is None, repr(raised3))
    check("③ 模型炸无新增", _count(reader3) == before3)
    holder3["judge"] = _Model(sleep=5.0)
    cfg3.data["memory"]["correction"]["timeout_s"] = 0.05
    asyncio.run(mem3.detect_correction("我改主意了", "好"))
    check("③ 超时无新增", _count(reader3) == before3)
    check("③ 无纠错事件残留",
          reader3.query_one("SELECT COUNT(*) c FROM events WHERE type='memory_corrected'")["c"] == 0)

    # enabled=False：不调模型、无副作用
    cfg_off, _, reader_off, _, mem_off, holder_off = _build(None)
    judge_off = _Model(json.dumps({"correction": True, "new_fact": "x"}))
    holder_off["judge"] = judge_off
    cfg_off.data["memory"]["correction"]["enabled"] = False
    asyncio.run(mem_off.detect_correction("我早就不喜欢了", "哦"))
    check("enabled=False 不调模型", judge_off.calls == 0)
    check("enabled=False 无纠错事件",
          reader_off.query_one(
              "SELECT COUNT(*) c FROM events WHERE type='memory_corrected'")["c"] == 0)

    print(f"\n===== memory_correction: {PASS} passed, {FAIL} failed =====")
    return FAIL


if __name__ == "__main__":
    sys.exit(1 if main() else 0)

