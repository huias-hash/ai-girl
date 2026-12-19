"""M-E candidates() 重复扫描优化等价性单测（2026-12-06）。

改造前：candidates() 内部再调一次 retrieve()，候选扫描/打分/向量编码跑两遍。
改造后：retrieve 与 candidates 共用 `_scored_rows` 同一批打分结果，只切不同上限。
本套件断言同 query 下：
- retrieve 返回 id 序列 == 全量打分列表前 top_k 位；
- candidates(limit) 返回 id 序列 == 全量打分列表前 limit 位；
- 两道结果 rank 序一致（candidates 前 len(retrieve) 位 == retrieve 序列）；
- 对外签名/返回结构不变（dict 含 id/content/importance/decay）。
"""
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


def main():
    print("[memory_shared_scan]")
    tmp = tempfile.mkdtemp(prefix="aigirl_shared_")
    db_path = os.path.join(tmp, "database.db")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(db_path)
    store = Store(writer, reader, lambda: 1)
    embed = KeywordEmbedding({})
    mem = MemoryManager(cfg, writer, reader, None, embed, store=store)

    facts = [
        "用户喜欢猫",
        "用户在北京上班",
        "用户讨厌狗",
        "用户周末爬山",
        "用户喜欢摄影",
        "用户在上海上学",
        "用户爱吃火锅",
        "用户会弹吉他",
        "用户常看科幻小说",
        "用户养了一只布偶",
    ]
    for i, f in enumerate(facts):
        store.insert_fact(f, importance=2.0 + (i % 3))

    query = "用户喜欢的动物和爱好"
    scored = mem._scored_rows(query)
    check("全量打分列表非空", len(scored) >= 5, str(len(scored)))

    top_k = int(cfg.get("memory.retrieve.top_k", 5))
    ret = mem.retrieve(query)
    ret_ids = [r["id"] for r in ret]
    check("retrieve 序列 == 打分列表前 top_k",
          ret_ids == [r["id"] for r in scored[:top_k]],
          f"{ret_ids} vs {[r['id'] for r in scored[:top_k]]}")

    limit = 12
    cands = mem.candidates(query, limit=limit)
    cand_ids = [r["id"] for r in cands]
    check("candidates 序列 == 打分列表前 limit",
          cand_ids == [r["id"] for r in scored[:limit]],
          f"{cand_ids} vs {[r['id'] for r in scored[:limit]]}")
    check("candidates 不超过 limit", len(cand_ids) <= limit)

    # 两道 rank 序一致：candidates 前 len(retrieve) 位必须与 retrieve 逐位相同
    check("两道结果 rank 序一致",
          cand_ids[:len(ret_ids)] == ret_ids,
          f"{cand_ids[:len(ret_ids)]} vs {ret_ids}")

    # 返回结构不变：dict 必备字段仍在
    need = {"id", "content", "importance", "decay"}
    check("返回结构字段完整", all(need <= set(r) for r in ret + cands))

    # 与旧实现公式等价：旧 candidates = retrieve(top_k=max(limit,top_k))[:limit]
    # 共享打分后两者应给出同一序列
    old_style = mem.retrieve(query, top_k=max(limit, top_k))
    check("旧公式 candidates 序列与新实现一致",
          [r["id"] for r in old_style[:limit]] == cand_ids)

    print(f"\n===== memory_shared_scan: {PASS} passed, {FAIL} failed =====")
    return FAIL


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
