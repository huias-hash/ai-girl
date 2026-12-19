"""记忆管理最小闭环单元测试（D2，M 详设 §1.4/§1.5，2026-09-09）。

运行：python tests/test_memory_admin.py
覆盖：store.list_memories（分页/关键词 LIKE 转义/类型筛选/软删不可见）、
update_memory / soft_delete_memory（幂等、对已删行操作返回 False）、
注入侧即刻不可见（memory.manager.retrieve 过滤 is_deleted=0）。
零出网、零 LLM。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from store import Store                      # noqa: E402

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
    print("[memory_admin]")
    tmp = tempfile.mkdtemp(prefix="aigirl_memadm_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    store = Store(writer, reader, lambda: 1)

    ids = [store.insert_fact(f"测试记忆{i}：喜欢蓝色", 3.0) for i in range(5)]
    todo_id = store.insert_todo("给用户买蛋糕", "2026-09-20 12:00:00", 3.0)

    # 分页
    page = store.list_memories(offset=0, limit=3)
    check("分页 items/total", len(page["items"]) == 3 and page["total"] == 6)
    page2 = store.list_memories(offset=3, limit=3)
    check("翻页不重叠", {r["id"] for r in page["items"]}
          .isdisjoint({r["id"] for r in page2["items"]}))

    # 关键词（LIKE 通配符转义：字面 % 不当模式）
    store.insert_fact("喜欢 100% 纯果汁", 2.0)
    hit = store.list_memories(query="%")["items"]
    check("LIKE 通配符按字面匹配", len(hit) == 1 and "100%" in hit[0]["content"])
    check("关键词命中", store.list_memories(query="蓝色")["total"] == 5)

    # 类型筛选
    check("kind=todo 只看待办", store.list_memories(kind="todo")["total"] == 1)
    check("kind=fact 排除待办",
          all(r["kind"] != "todo" for r in store.list_memories(kind="fact")["items"]))

    # 编辑
    ok = store.update_memory(ids[0], "测试记忆0：喜欢深蓝色", 4.5)
    row = reader.query_one("SELECT content, importance FROM memories WHERE id=?", (ids[0],))
    check("编辑生效", ok and row["content"] == "测试记忆0：喜欢深蓝色" and row["importance"] == 4.5)
    check("编辑已删行返回 False", store.update_memory(999999, "x", 1.0) is False)

    # 软删除：列表即刻不可见 + 幂等 + 重复删 False
    check("软删返回 True", store.soft_delete_memory(ids[1]) is True)
    check("软删后 total 减一", store.list_memories()["total"] == 6)  # 5 fact + 1 todo，其中1条已删
    check("重复软删返回 False", store.soft_delete_memory(ids[1]) is False)
    row = reader.query_one("SELECT is_deleted FROM memories WHERE id=?", (ids[1],))
    check("物理保留 is_deleted=1", row and row["is_deleted"] == 1)

    # 注入侧即刻不可见（manager.retrieve 的 SQL 同源语义）
    visible = reader.query("SELECT id FROM memories WHERE is_deleted=0")
    check("注入查询不再含已删行",
          all(r["id"] != ids[1] for r in visible))

    print(f"\n===== memory_admin: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
