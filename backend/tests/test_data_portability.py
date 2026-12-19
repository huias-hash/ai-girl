"""可移植导出/导入单测（P0-3 B 方案，2026-12-06）：换机重建库兜底。

覆盖：
① 导出 JSON 结构完整（记忆/日记/世界书/说说四段齐全，counts 对齐）；
② 导出不含 api_key/password/token/secret/db_key 等敏感键（递归扫描）；
③ 全新空库导入后条数一致、内容保真；
④ 重复导入去重（不翻倍）；
⑤ 单条脏数据被跳过且不整批失败。

路由层信封守卫（空内容 / 坏 JSON / 格式版本不匹配拒绝）在 routers/data.py 内，
依赖 app.composition 装配；本批 composition 处于并行批次半成品状态，路由级
用例待其收口后复跑（见 main() 末注）。

零出网、零 LLM：临时目录 + 临时明文库（key=None），不碰用户真实 data 目录。
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_port_")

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


from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema  # noqa: E402
from store import Store, PORTABLE_FORMAT, PORTABLE_SCHEMA  # noqa: E402

_SENSITIVE = {
    "api_key", "apikey", "secret_key", "access_token", "refresh_token",
    "password", "passwd", "token", "secret", "db_key", "authorization",
}


def _scan_sensitive(obj, path=""):
    """递归收集命中敏感键名的路径（键名小写精确匹配）。"""
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE:
                hits.append(f"{path}/{k}")
            hits += _scan_sensitive(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits += _scan_sensitive(v, f"{path}[{i}]")
    return hits


def _make_store(tmp):
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    return Store(writer, reader, lambda: 1), writer, reader


def _counts(reader):
    return {
        "memories": reader.query_one("SELECT COUNT(*) c FROM memories WHERE is_deleted=0")["c"],
        "diary": reader.query_one("SELECT COUNT(*) c FROM diary WHERE is_deleted=0")["c"],
        "worldbook": reader.query_one("SELECT COUNT(*) c FROM worldbook_entries WHERE is_deleted=0")["c"],
        "moments": reader.query_one("SELECT COUNT(*) c FROM moments")["c"],
    }


def _seed(writer):
    def _do(c):
        c.execute("INSERT INTO diary (persona_id, diary_date, body_first_person, user_edited, status) "
                  "VALUES (?, ?, ?, ?, ?)", ("xiaoying", "2026-12-05", "今天聊了很久游戏。", 0, "done"))
        c.execute("INSERT INTO diary (persona_id, diary_date, body_first_person, user_edited, status) "
                  "VALUES (?, ?, ?, ?, ?)", ("xiaoying", "2026-12-06", "她主动分享了猫猫图。", 1, "done"))
        c.execute("INSERT INTO worldbook_entries (persona_id, name, content, keys_json, match_mode, source) "
                  "VALUES (?, ?, ?, ?, ?, ?)",
                  ("xiaoying", "猫", "她喜欢猫。", '["猫", "猫咪"]', "any", "global"))
        c.execute("INSERT INTO worldbook_entries (persona_id, name, content, keys_json, match_mode, constant, source) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)",
                  ("xiaoying", "常驻设定", "家里有一只乌龟。", "[]", "any", 1, "global"))
        c.execute("INSERT INTO moments (content, source) VALUES (?, ?)", ("今日战绩 2 胜 1 负", "game"))
        c.execute("INSERT INTO moments (content, source) VALUES (?, ?)", ("深夜刷到猫猫图", "share"))
    writer.execute(_do)


def main():
    print("[data_portability]")

    # ---- 源库播种：2 记忆 + 2 日记 + 2 世界书 + 2 说说 ----
    tmp_a = tempfile.mkdtemp(prefix="aigirl_port_a_")
    store_a, writer_a, reader_a = _make_store(tmp_a)
    store_a.insert_fact("她喜欢喝热可可", 3.0)
    store_a.insert_todo("提醒她周末散步", "2026-12-07 10:00:00", 3.0)
    _seed(writer_a)
    counts_a = _counts(reader_a)
    check("源库播种 2/2/2/2", counts_a == {"memories": 2, "diary": 2,
                                            "worldbook": 2, "moments": 2}, str(counts_a))

    # ---- ① 导出结构完整 ----
    data = store_a.export_portable()
    check("格式标记与 schema 版本",
          data.get("format") == PORTABLE_FORMAT and data.get("schema") == PORTABLE_SCHEMA,
          f"{data.get('format')} / {data.get('schema')}")
    sections = data.get("sections") or {}
    # P3 起段集合扩展为同步全段；原重建四段必须仍在
    check("原重建四段齐全",
          {"memories", "diary", "worldbook", "moments"} <= set(sections.keys()),
          str(list(sections.keys())))
    check("counts 与各段条数一致",
          data.get("counts") == {k: len(sections[k]) for k in sections},
          f"{data.get('counts')}")
    check("原四段条数与源库一致",
          {k: data["counts"][k] for k in counts_a} == counts_a,
          f"{data.get('counts')} vs {counts_a}")
    check("导出带导出时间戳", bool(data.get("exported_at")))

    # ---- ② 不含敏感键 / 不含向量与运行态计数列 ----
    hits = _scan_sensitive(data)
    check("递归扫描无敏感键", not hits, str(hits[:5]))
    mem_item = sections["memories"][0]
    leaked = set(mem_item.keys()) & {"embedding", "session_id", "hit_count", "decay",
                                      "source_event_id", "processed_for_proactive", "persona_id"}
    check("记忆条目不含向量/会话/计数等内部列", not leaked, str(leaked))

    # ---- ③ 全新空库导入：条数一致 + 内容保真 ----
    tmp_b = tempfile.mkdtemp(prefix="aigirl_port_b_")
    store_b, _writer_b, reader_b = _make_store(tmp_b)
    stats = store_b.import_portable(data)
    check("空库导入：新增 8 条", stats["inserted"] == 8, str(stats))
    check("空库导入：无重复、无失败", stats["duplicated"] == 0 and stats["skipped"] == 0, str(stats))
    counts_b = _counts(reader_b)
    check("导入后四类条数与源库一致", counts_b == counts_a, f"{counts_b} vs {counts_a}")

    mem = reader_b.query_one("SELECT content FROM memories WHERE content='她喜欢喝热可可'")
    check("记忆内容保真", mem is not None)
    # 修2：导入行随导入写入 search_text，不重启/不跑自愈即可被 FTS 直接 MATCH
    fts_hit = reader_b.query_one(
        "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ? LIMIT 1",
        ('"喜欢"',))
    check("导入后不重启即可被 FTS 命中", fts_hit is not None, str(fts_hit))
    todo = reader_b.query_one("SELECT content, due_at FROM memories WHERE kind='todo'")
    check("待办内容与截止时间保真", todo is not None and todo["due_at"] == "2026-12-07 10:00:00",
          str(todo))
    wb = reader_b.query_one("SELECT name, keys_json FROM worldbook_entries WHERE name='猫'")
    check("世界书关键词保真", wb is not None and json.loads(wb["keys_json"]) == ["猫", "猫咪"], str(wb))
    diary = reader_b.query_one("SELECT body_first_person FROM diary WHERE diary_date='2026-12-06'")
    check("日记正文保真", diary is not None and "猫猫图" in diary["body_first_person"])

    # ---- ④ 重复导入去重：不翻倍 ----
    stats2 = store_b.import_portable(data)
    check("重复导入：8 条全部判重", stats2["duplicated"] == 8 and stats2["inserted"] == 0,
          str(stats2))
    check("重复导入后条数不翻倍", _counts(reader_b) == counts_b, str(_counts(reader_b)))

    # ---- ⑤ 单条脏数据跳过，不整批崩 ----
    tmp_c = tempfile.mkdtemp(prefix="aigirl_port_c_")
    store_c, _writer_c, reader_c = _make_store(tmp_c)
    dirty = {
        "format": PORTABLE_FORMAT, "schema": PORTABLE_SCHEMA,
        "counts": {},
        "sections": {
            "memories": [{"content": "有效记忆"}, {"content": ""}],
            "diary": [{"diary_date": "2026-12-07", "body_first_person": "有效日记"},
                      {"body_first_person": "缺日期的日记"}],
            "worldbook": [{"name": "有效条目", "content": "有效内容"},
                          {"name": "", "content": "无名条目"}],
            "moments": [{"content": "有效说说"}, {"content": ""}],
        },
    }
    stats_c = store_c.import_portable(dirty)
    check("脏数据：4 条新增、4 条跳过",
          stats_c["inserted"] == 4 and stats_c["skipped"] == 4, str(stats_c))
    check("脏数据：无重复计数", stats_c["duplicated"] == 0, str(stats_c))
    counts_c = _counts(reader_c)
    check("脏数据后有效行落库", counts_c == {"memories": 1, "diary": 1,
                                            "worldbook": 1, "moments": 1}, str(counts_c))
    check("跳过原因按段归类", {s["section"] for s in stats_c["skipped_items"]} ==
          {"memories", "diary", "worldbook", "moments"}, str(stats_c["skipped_items"]))

    # 注：路由层信封守卫（空内容 / 坏 JSON / 格式版本不匹配拒绝、导出回执落盘）
    # 在 app/routers/data.py 的 h_import_portable / h_export_portable 内；其 import
    # 链依赖 app.composition。本批运行时 composition 被并行批次改到半成品
    # （BudgetGuard 前向引用 NameError），故路由级用例不在此进程内拉起，待该批次
    # 收口后随 backup 套件一并复跑。

    print(f"===== data_portability: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
