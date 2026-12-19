"""M-B 记忆取代链单测（2026-12-06）。零出网、临时目录。

覆盖设计文档 §2.8 ①~⑦：
① 同主语同属性不同值 → 建立取代 ② 无关记忆 → 不建立 ③ LLM 炸/超时 → 新记忆照常、
无取代关系、无异常上抛 ④ 被取代行 superseded_by 非空且 is_deleted=0 ⑤ 检索不再返回
被取代行 ⑥ kind='self' 不进判定 ⑦ 幂等：同一条旧记忆不被两条新记忆重复取代
（AND superseded_by IS NULL 守卫）。另含 M-C 复用的取代关系落库/事件写入。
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


class _Judge:
    """脚本化杂务模型：回固定 JSON；可配置抛错/挂起。"""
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


def _build(tmp: str, judge: _Judge | None):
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


def main():
    print("[memory_supersede]")
    tmp = tempfile.mkdtemp(prefix="aigirl_sup_")

    # ① 同主语 + 同属性 + 值不同 → 建立取代
    cfg, writer, reader, store, mem, holder = _build(tmp, None)
    old_id = store.insert_fact("用户在北京上班", 3.0)
    new_id = store.insert_fact("用户在上海上班", 3.0)
    holder["judge"] = _Judge(json.dumps(
        {"superseded": [old_id], "reason": "工作地点变更"}))
    old_ids = asyncio.run(mem._resolve_supersede("用户在上海上班"))
    check("① 判定返回旧记忆 id", old_ids == [old_id], str(old_ids))
    mem._apply_supersede(new_id, old_ids)
    row = store.get_memory(old_id)
    check("④ 被取代行 superseded_by 非空", row["superseded_by"] == new_id, str(row))
    check("④ 被取代行仍未软删", row["is_deleted"] == 0)
    events = reader.query(
        "SELECT payload FROM events WHERE type='memory_superseded'")
    payloads = [json.loads(e["payload"]) for e in events]
    check("④ 写 memory_superseded 事件",
          any(p["old_id"] == old_id and p["new_id"] == new_id for p in payloads))

    # ⑤ 检索不再返回被取代行；新事实仍在
    ret = [m["id"] for m in mem.retrieve("上班")]
    check("⑤ 检索排除被取代旧行", old_id not in ret, str(ret))
    check("⑤ 新事实仍可检索", new_id in ret, str(ret))

    # ② 无关记忆 → 不建立
    cfg2, _, _, store2, mem2, holder2 = _build(tmp, None)
    other_id = store2.insert_fact("用户喜欢猫", 3.0)
    another_id = store2.insert_fact("用户讨厌狗", 3.0)
    holder2["judge"] = _Judge(json.dumps({"superseded": [], "reason": "对象不同"}))
    ids2 = asyncio.run(mem2._resolve_supersede("用户讨厌狗"))
    check("② 无关记忆判定为空", ids2 == [], str(ids2))
    check("② 未写取代关系", store2.get_memory(other_id)["superseded_by"] is None)

    # ③ LLM 炸 → 返回 []、不上抛；超时同样静默
    cfg3, _, _, store3, mem3, holder3 = _build(tmp, None)
    fact3 = store3.insert_fact("用户喜欢爬山", 3.0)
    holder3["judge"] = _Judge(raise_exc=RuntimeError("model down"))
    ids3 = asyncio.run(mem3._resolve_supersede("用户喜欢徒步"))
    check("③ 模型炸返回 []", ids3 == [], str(ids3))
    holder3["judge"] = _Judge(sleep=5.0)
    cfg3.data["memory"]["supersede"]["timeout_s"] = 0.05
    ids3b = asyncio.run(mem3._resolve_supersede("用户喜欢徒步"))
    check("③ 超时返回 []", ids3b == [], str(ids3b))
    check("③ 新事实照常落库且未被取代",
          store3.get_memory(fact3)["superseded_by"] is None)

    # ⑥ kind='self' 不进判定候选池
    cfg6, _, _, store6, mem6, holder6 = _build(tmp, None)
    self_id = mem6._insert_self("我今天有点累")
    fact6 = store6.insert_fact("用户喜欢摄影", 3.0)
    holder6["judge"] = _Judge(json.dumps({"superseded": [self_id, fact6]}))
    ids6 = asyncio.run(mem6._resolve_supersede("用户喜欢摄影"))
    check("⑥ self 行不进取代候选", self_id not in ids6, str(ids6))
    check("⑥ 普通事实可被判定", fact6 in ids6, str(ids6))

    # ⑦ 幂等守卫：同一条旧记忆不被两条新记忆重复取代
    cfg7, _, _, store7, mem7, holder7 = _build(tmp, None)
    old7 = store7.insert_fact("用户在上海上学", 3.0)
    new7a = store7.insert_fact("用户在成都上学", 3.0)
    new7b = store7.insert_fact("用户在重庆上学", 3.0)
    applied1 = store7.mark_superseded(new7a, [old7], "第一次取代")
    applied2 = store7.mark_superseded(new7b, [old7], "第二次取代")
    row7 = store7.get_memory(old7)
    check("⑦ 第一次标记成功", applied1 == 1)
    check("⑦ 第二次被守卫挡下", applied2 == 0)
    check("⑦ 取代关系保持指向第一条新记忆", row7["superseded_by"] == new7a,
          str(row7))

    # enabled=False：只加列不判定，不调模型
    cfg_off, _, _, store_off, mem_off, holder_off = _build(tmp, None)
    judge_off = _Judge(json.dumps({"superseded": [1]}))
    holder_off["judge"] = judge_off
    cfg_off.data["memory"]["supersede"]["enabled"] = False
    ids_off = asyncio.run(mem_off._resolve_supersede("用户改了习惯"))
    check("enabled=False 返回 []", ids_off == [])
    check("enabled=False 不调模型", judge_off.calls == 0)

    print(f"\n===== memory_supersede: {PASS} passed, {FAIL} failed =====")
    return FAIL


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
