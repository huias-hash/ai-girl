"""schema 落库与保留期清理单测（优化批5；批A 2026-10-01 补 events.emotion）。

①索引：apply_schema 幂等建 idx_transactions_game（transactions.game_session_id——
  games/service.py 崩溃恢复对账与按局查流水走此列）；②_prune_expired 幂等：
  六张运行期表过期行首轮清光、次轮删 0 行；③events.emotion 列：新库 SCHEMA 直建、
  老库 apply_schema 幂等补列、历史行保持 NULL 不回填。
零出网：索引用临时内存库直调 db.apply_schema；清理用隔离 DATA_DIR 的 composition。
"""
import os
import sqlite3
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_schema_")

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
    # ------------------------------------------------------------------
    # 1) 索引：apply_schema 后 transactions 带 idx_transactions_game（幂等库直建）
    # ------------------------------------------------------------------
    print("[schema_index]")
    import db as schema

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    schema.apply_schema(conn)
    names = {r["name"] for r in conn.execute("PRAGMA index_list('transactions')")}
    check("apply_schema 建出 idx_transactions_game",
          "idx_transactions_game" in names, f"实际索引: {sorted(names)}")
    cols = [r["name"] for r in conn.execute("PRAGMA index_info('idx_transactions_game')")]
    check("索引列 = game_session_id", cols == ["game_session_id"], f"实际列: {cols}")
    # 幂等：同一连接重复 apply_schema 不炸不重复
    try:
        schema.apply_schema(conn)
        check("apply_schema 重复执行幂等", True)
    except Exception as e:  # noqa: BLE001
        check("apply_schema 重复执行幂等", False, repr(e))
    conn.close()

    # ------------------------------------------------------------------
    # 1b) events.emotion 列（批A 2026-10-01）：新库 SCHEMA 直建 + 老库幂等补列
    # ------------------------------------------------------------------
    print("[events_emotion_column]")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    schema.apply_schema(conn)
    ecols = {r["name"] for r in conn.execute("PRAGMA table_info('events')")}
    check("新库 events 带 emotion 列", "emotion" in ecols, f"实际列: {sorted(ecols)}")
    conn.close()
    # 老库（emotion 列加入前的历史 DDL，带 actor）→ apply_schema 幂等补列，
    # 历史行不回填（保持 NULL=未打标）
    old = sqlite3.connect(":memory:")
    old.row_factory = sqlite3.Row
    old.execute(
        "CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, "
        "type TEXT NOT NULL, importance INTEGER DEFAULT 2, payload TEXT, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, source_table TEXT, "
        "source_ids TEXT, processed INTEGER DEFAULT 0, actor TEXT DEFAULT 'user')")
    old.execute("INSERT INTO events (type) VALUES ('chat_user')")
    schema.apply_schema(old)
    ocols = {r["name"] for r in old.execute("PRAGMA table_info('events')")}
    check("老库迁移补出 emotion 列", "emotion" in ocols, f"实际列: {sorted(ocols)}")
    check("历史行不回填：emotion 保持 NULL",
          old.execute("SELECT emotion FROM events").fetchone()["emotion"] is None)
    try:
        schema.apply_schema(old)
        check("emotion 迁移重复执行幂等", True)
    except Exception as e:  # noqa: BLE001
        check("emotion 迁移重复执行幂等", False, repr(e))
    old.close()

    # ------------------------------------------------------------------
    # 2) retention：_prune_expired 幂等（过期行首轮清光、次轮删 0）
    # ------------------------------------------------------------------
    print("[retention_prune]")
    import app.composition as C  # noqa: E402  （隔离 DATA_DIR，writer 指向临时库）

    tables = ("events", "proactive_log", "search_log", "notification_history",
              "call_log", "llm_prompt_log")
    expired_at = "2000-01-01 00:00:00"  # 早于默认保留期 180 天
    fresh_at = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    def _inject(c, at, key):
        c.execute("INSERT INTO events (type, created_at) VALUES ('schema_test', ?)", (at,))
        c.execute("INSERT INTO proactive_log (status, created_at) VALUES ('skip', ?)", (at,))
        c.execute("INSERT INTO search_log (kind, status, created_at) VALUES ('web', 'ok', ?)", (at,))
        c.execute("INSERT INTO notification_history (notif_key, status, created_at) VALUES (?, 'sent', ?)",
                  (key, at))
        c.execute("INSERT INTO call_log (purpose, model, created_at) VALUES ('测试', 'fake', ?)", (at,))
        c.execute("INSERT INTO llm_prompt_log (purpose, messages, created_at) VALUES ('测试', '[]', ?)", (at,))

    C.writer.execute(lambda c: _inject(c, expired_at, "nk_old"))
    C.writer.execute(lambda c: _inject(c, fresh_at, "nk_new"))

    def _counts(c):
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}

    C._prune_expired()  # 第一轮：过期行清光
    after_first = C.writer.execute(_counts)
    check("首轮：六表各剩 1 行（新行保留）",
          all(v == 1 for v in after_first.values()), str(after_first))
    gone = C.writer.execute(lambda c: c.execute(
        "SELECT COUNT(*) FROM events WHERE created_at < '2020-01-01'").fetchone()[0])
    check("首轮：过期行已清光", gone == 0, f"残留 {gone}")

    before_second = C.writer.execute(_counts)
    C._prune_expired()  # 第二轮：应删 0 行
    after_second = C.writer.execute(_counts)
    check("次轮：删 0 行（计数不变）", before_second == after_second,
          f"{before_second} -> {after_second}")

    print(f"===== schema_and_retention: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
