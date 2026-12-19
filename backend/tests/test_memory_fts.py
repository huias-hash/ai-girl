"""M-A FTS5 混合检索单测（2026-12-06）。

零出网、零 LLM、临时目录。覆盖：
① 建表 + 回填后老数据可被 MATCH 命中 ② 2 字词命中（北京/猫/上班/喜欢/上海）
③ INSERT/UPDATE/软删 触发器同步正确 ④ enabled=False 与 FTS 不可用都走全表扫，
   结果集序列与降级路径完全一致 ⑤ 含 - " AND 等特殊字符的 query 不抛异常
⑥ decay_stale 批量 UPDATE 后 FTS 仍一致 ⑦ 无"content 非空但 search_text 空"的活跃行
⑧ 备份还原后 FTS 虚拟表仍能命中（db_crypto.backup_database 整库复制）。
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from store import Store                      # noqa: E402
from models.embedding import KeywordEmbedding  # noqa: E402
from memory.manager import MemoryManager     # noqa: E402
from memory.fts_text import index_text       # noqa: E402
from games.service import GameService        # noqa: E402
from security import db_crypto                # noqa: E402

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


def _match(reader, token: str) -> list[int]:
    rows = reader.query(
        "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ?", (token,))
    return [r["rowid"] for r in rows]


def main():
    print("[memory_fts]")
    tmp = tempfile.mkdtemp(prefix="aigirl_fts_")
    db_path = os.path.join(tmp, "database.db")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(db_path)
    store = Store(writer, reader, lambda: 1)
    embed = KeywordEmbedding({})
    memm = MemoryManager(cfg, writer, reader, None, embed, store=store)

    # 一批事实记忆（走 store.insert_fact，自动填 search_text）
    ids = {}
    ids["beijing"] = store.insert_fact("用户在北京上班", 3.0)
    ids["cat"] = store.insert_fact("用户喜欢猫", 3.0)
    ids["shanghai"] = store.insert_fact("用户在上海上学", 3.0)
    ids["dog"] = store.insert_fact("用户讨厌狗", 3.0)
    ids["outsourcing"] = store.insert_fact("用户做测试外包工作", 3.0)
    store.insert_todo("提醒用户买猫粮", "2026-12-20 12:00:00", 3.0)

    # ① 建表 + 触发器写入后可被 MATCH 命中（jieba 词典内词；外包未入词典会被切单字）
    hit_long = _match(reader, '"测试"')
    check("长词 MATCH 命中测试外包记忆", ids["outsourcing"] in hit_long, str(hit_long))

    # ② 2 字词命中（实测 trigram 路径对 2 字中文恒 0 命中；本套件验 unicode61+jieba 路径）
    check("2 字词「北京」命中", ids["beijing"] in _match(reader, '"北京"'))
    check("2 字词「猫」命中", ids["cat"] in _match(reader, '"猫"'))
    check("2 字词「上班」命中", ids["beijing"] in _match(reader, '"上班"'))
    check("2 字词「喜欢」命中", ids["cat"] in _match(reader, '"喜欢"'))
    check("2 字词「上海」命中", ids["shanghai"] in _match(reader, '"上海"'))

    # ③ 触发器同步：INSERT 新行进索引；UPDATE 内容后旧词消失/新词进索引；软删后检索不可见
    new_id = store.insert_fact("用户养了一只金毛犬", 3.0)
    check("INSERT 触发器：新行进 FTS", new_id in _match(reader, '"金毛"'))
    store.update_memory(new_id, "用户养了一只布偶猫", 3.0)
    check("UPDATE 触发器：旧词「金毛」撤下", new_id not in _match(reader, '"金毛"'))
    check("UPDATE 触发器：新词「布偶」进索引", new_id in _match(reader, '"布偶"'))
    store.soft_delete_memory(ids["dog"])
    after_del = [m["id"] for m in memm.retrieve("讨厌狗")]
    check("软删行不再被检索返回", ids["dog"] not in after_del, str(after_del))

    # ④ 降级等价：enabled=False 与 FTS 不可用都走全表扫，id 序列逐位一致
    cfg.data["memory"]["fts"]["enabled"] = False
    ids_disabled = [m["id"] for m in memm.retrieve("北京上班")]
    memm._fts_available = False  # 模拟 FTS5 编译裁剪
    ids_unavail = [m["id"] for m in memm.retrieve("北京上班")]
    check("关闭开关与 FTS 不可用降级序列一致", ids_disabled == ids_unavail,
          f"{ids_disabled} vs {ids_unavail}")
    memm._fts_available = None
    cfg.data["memory"]["fts"]["enabled"] = True

    # ⑤ 特殊字符 query 不抛异常（- * " AND/OR/NEAR 由 _fts_match_query 逐词转义包裹）
    raised = None
    try:
        memm.retrieve('北京-"AND 猫 * NEAR 上班')
    except Exception as e:  # noqa: BLE001
        raised = e
    check("特殊字符 query 不炸检索链", raised is None, repr(raised))

    # ⑥ decay_stale 批量 UPDATE 后 FTS 仍一致（AU 触发器值守卫：decay 不重写索引）
    writer.execute(lambda c: c.execute(
        "UPDATE memories SET updated_at=datetime('now','-30 days') WHERE id=?",
        (ids["beijing"],)))
    memm.decay_stale()
    check("批量衰减后 FTS 仍命中北京", ids["beijing"] in _match(reader, '"北京"'))

    # ⑦ 自愈：造一行 search_text 为空的老行 → backfill_search_text 补算后无空索引行
    def _legacy_insert(c):
        cur = c.execute(
            "INSERT INTO memories (session_id, content, importance, decay, keywords) "
            "VALUES (?, '用户喜欢爬山', 3.0, 1.0, '')", (1,))
        return cur.lastrowid
    legacy_id = writer.execute(_legacy_insert)
    healed = memm.backfill_search_text()
    check("自愈补算老行", healed >= 1, str(healed))
    empty = reader.query(
        "SELECT COUNT(*) n FROM memories WHERE is_deleted=0 "
        "AND content IS NOT NULL AND TRIM(content) != '' "
        "AND (search_text IS NULL OR search_text='')")
    check("无 content 非空而 search_text 空的活跃行", empty[0]["n"] == 0, str(empty))
    check("补算后老行可被 MATCH", legacy_id in _match(reader, '"爬山"'))

    # 修1：game_chain 摘要行原位更新必须同步重算 search_text（AU 触发器守卫下，
    # 不重算则该行 FTS 永久停留在旧摘要；走真实 GameService._upsert_chain_memory 路径）
    svc = GameService(cfg, writer, reader, None, lambda: None, economy=None, store=store)

    def _legacy_chain(c):
        cur = c.execute(
            "INSERT INTO memories (session_id, kind, content, importance, decay, search_text) "
            "VALUES (?, 'game_chain', '刚才和用户玩了一局上海', 3.0, 1.0, ?)",
            (1, index_text("刚才和用户玩了一局上海", "")))
        return cur.lastrowid
    chain_id = writer.execute(_legacy_chain)
    writer.execute(lambda c: c.execute(
        "INSERT INTO events (session_id, type, importance, payload) "
        "VALUES (?, 'game_end', 2, ?)",
        (1, json.dumps({"outcome": "win", "game": "北京",
                        "delta": 10, "bet": 10}, ensure_ascii=False))))
    asyncio.run(svc._upsert_chain_memory(3.0))
    check("game_chain 更新后新词「北京」FTS 命中", chain_id in _match(reader, '"北京"'))
    check("game_chain 更新后旧词「上海」FTS 撤下", chain_id not in _match(reader, '"上海"'))

    # ⑧ 整库备份（db_crypto.backup_database，含 FTS shadow tables）→ 还原后 MATCH 仍命中
    bdir = os.path.join(tmp, "backups")
    os.makedirs(bdir, exist_ok=True)
    dst = os.path.join(bdir, "database_fts_test.db")
    db_crypto.backup_database(db_path, dst, None)
    bc = sqlite3.connect(dst)
    bc_hit = bc.execute(
        "SELECT COUNT(*) c FROM memories_fts WHERE memories_fts MATCH ?",
        ('"北京"',)).fetchone()[0]
    bc.close()
    check("备份还原后 FTS 虚拟表仍能命中", bc_hit >= 1, str(bc_hit))

    print(f"\n===== memory_fts: {PASS} passed, {FAIL} failed =====")
    return FAIL


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
