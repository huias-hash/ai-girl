"""本地数据库加密单测（2026-10-18 本地加密批）。

覆盖：db.key 生成/DPAPI 包装/回读、SQLCipher 打开与错误密钥拒绝、
明文库迁移、加密热备份、旧明文热备份迁移。零出网零 LLM。
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from security import db_crypto  # noqa: E402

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


def _plain_rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def main():
    tmp = tempfile.mkdtemp(prefix="aigirl_dbcrypto_")
    data = os.path.join(tmp, "data")
    backups = os.path.join(data, "backups")
    os.makedirs(data)
    try:
        print("[db_crypto]")
        key = db_crypto.load_or_create_key(data)
        check("db.key 生成长度 32", len(key) == 32, str(len(key)))
        check("db.key / db.key.bak 同时落盘",
              os.path.isfile(os.path.join(data, "db.key"))
              and os.path.isfile(os.path.join(data, "db.key.bak")))
        doc = json.load(open(os.path.join(data, "db.key"), encoding="utf-8"))
        check("db.key 落盘是包装密文（不含原始 hex）",
              doc.get("cipher") in ("dpapi", "plain")
              and key.hex() not in open(os.path.join(data, "db.key"), encoding="utf-8").read())
        check("db.key 再次读取一致", db_crypto.load_or_create_key(data) == key)

        db = os.path.join(data, "database.db")
        conn = db_crypto.connect(db, key)
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
        conn.execute("INSERT INTO t(body) VALUES (?)", ("hello-秘密",))
        conn.commit()
        conn.close()
        check("加密库文件头不是 SQLite 明文头",
              not db_crypto.is_plaintext(db)
              and open(db, "rb").read(16) != b"SQLite format 3\x00")
        try:
            _plain_rows(db, "SELECT COUNT(*) FROM t")
            check("普通 sqlite3 打不开加密库", False)
        except sqlite3.DatabaseError:
            check("普通 sqlite3 打不开加密库", True)
        conn = db_crypto.connect(db, key)
        check("同密钥回读正文", conn.execute("SELECT body FROM t").fetchone()[0] == "hello-秘密")
        conn.close()
        try:
            db_crypto.connect(db, os.urandom(32))
            check("错误密钥被拒绝", False)
        except db_crypto.DBKeyError:
            check("错误密钥被拒绝", True)

        # 明文库迁移
        plain = os.path.join(data, "plain.db")
        p = sqlite3.connect(plain)
        p.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
        p.execute("INSERT INTO t(body) VALUES ('from-plain')")
        p.commit()
        p.close()
        status = db_crypto.migrate_plaintext_if_needed(plain, key, backups)
        check("明文库迁移状态 migrated", status == "migrated", status)
        conn = db_crypto.connect(plain, key)
        check("迁移后正文保留", conn.execute("SELECT body FROM t").fetchone()[0] == "from-plain")
        conn.close()
        check("迁移后明文头消失", not db_crypto.is_plaintext(plain))
        pre = [n for n in os.listdir(backups) if n.startswith("database_pre_encrypt_")]
        check("迁移前生成 pre-encrypt 备份", len(pre) == 1, str(pre))
        if pre:
            pc = db_crypto.connect(os.path.join(backups, pre[0]), key)
            check("pre-encrypt 备份可读且已加密",
                  pc.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1)
            pc.close()
            check("pre-encrypt 备份不是明文",
                  not db_crypto.is_plaintext(os.path.join(backups, pre[0])))

        # 加密热备份
        hot = os.path.join(backups, "database_hot.db")
        db_crypto.backup_database(plain, hot, key)
        hc = db_crypto.connect(hot, key)
        check("热备份可读", hc.execute("SELECT body FROM t").fetchone()[0] == "from-plain")
        hc.close()
        check("热备份是密文", not db_crypto.is_plaintext(hot))

        # 旧明文热备份迁移
        old = os.path.join(backups, "database_old.db")
        o = sqlite3.connect(old)
        o.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
        o.execute("INSERT INTO t(body) VALUES ('old')")
        o.commit()
        o.close()
        moved = db_crypto.migrate_backup_dir(backups, key)
        check("旧明文热备份迁移计数 1", moved == 1, str(moved))
        check("旧热备份已加密", not db_crypto.is_plaintext(old))
        oc = db_crypto.connect(old, key)
        check("旧热备份迁移后正文保留", oc.execute("SELECT body FROM t").fetchone()[0] == "old")
        oc.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n===== db_crypto: {PASS} passed, {FAIL} failed =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
