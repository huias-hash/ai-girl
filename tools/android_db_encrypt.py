#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""明文库 → SQLCipher 加密库迁移（安卓机内后端 / 离线演练通用）。

硬约束（项目 2026-10-18 加密批口径）：
- **先备份、再加密、校验失败自动回滚到明文库**；
- 备份 zip 必须与 `db.key` 同包（丢 key = 数据不可恢复）；
- 迁移前后逐表计数必须相等；messages 另抽 3 条正文 hash 比对，
  证明不是“能打开但内容错位”。

流程：
  1. 只读打开源库；逐表 COUNT + 抽样行 hash；messages 抽 3 条正文 hash；
  2. `sqlcipher_export`（ATTACH 加密库）写到临时密文库；
  3. 用 `security.db_crypto.connect` 打开临时库，逐表 COUNT + 抽样 hash 对账；
  4. 备份：zip 原明文库 + `db.key`（+ `db.key.bak`）→ `<data>/backups/`；
  5. 清旧 -wal/-shm，原子替换；
  6. 替换后再读密文库复核；任一步失败 → 从备份回滚明文库，退出码非 0。

用法：
    python tools/android_db_encrypt.py --data-dir <数据目录>
    # 环境变量 DATA_DIR 可代替 --data-dir。
    # 隔离演练务必指到临时目录，勿碰用户真实库（8765 后端在跑的那份）。

退出码：0 成功 / 已是密文库；1 校验失败或回滚；2 参数/环境错误。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from security import db_crypto  # noqa: E402

logger = logging.getLogger("android_db_encrypt")

DB_FILENAME = "database.db"
BACKUP_SUBDIR = "backups"
# 对账必须覆盖的业务表（验收口径）；其余用户表一并计数，缺表不报错（老库可能没有）。
REQUIRED_TABLES = ("messages", "memories", "moments", "transactions", "audio_clips")
# 内部 / FTS 表不参与业务对账。
SKIP_PREFIXES = ("sqlite_",)
SKIP_SUFFIXES = ("_fts", "_fts_data", "_fts_idx", "_fts_content", "_fts_segments",
                 "_fts_segdir", "_fts_docsize", "_fts_config")

# 抽样：每表取最早 / 最晚各最多 3 行做行级 hash；messages 另抽 3 条正文。
SAMPLE_EACH_SIDE = 3
MESSAGE_BODY_SAMPLES = 3


def _normalize(value) -> str:
    """跨驱动稳定序列化：stdlib sqlite3.Row 与 sqlcipher3 Row 的 repr 不同，
    不能直接 repr(row)；统一取标量文本，NULL/bytes 显式归一。"""
    if value is None:
        return "<NULL>"
    if isinstance(value, bytes):
        return "B:" + value.hex()
    return str(value)


def _row_fingerprint(conn: sqlite3.Connection, table: str) -> dict:
    """逐表计数 + 抽样行 hash（不dump 全库文本，控制大库开销）。"""
    count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    rows = []
    for side, order in (("head", "ASC"), ("tail", "DESC")):
        cur = conn.execute(
            f'SELECT rowid, * FROM "{table}" ORDER BY rowid {order} '
            f"LIMIT {SAMPLE_EACH_SIDE}")
        for row in cur.fetchall():
            rows.append("|".join(_normalize(x) for x in tuple(row)))
    digest = hashlib.sha256("\n".join(rows).encode("utf-8", "replace")).hexdigest()
    return {"count": count, "row_hash": digest}


def _message_body_hashes(conn: sqlite3.Connection) -> list[dict]:
    """messages 抽前 3 条正文，返回 [(id, sha256(content))]，表不存在返回 []。"""
    try:
        cur = conn.execute(
            "SELECT id, content FROM messages ORDER BY id ASC LIMIT ?",
            (MESSAGE_BODY_SAMPLES,))
    except sqlite3.OperationalError:
        return []
    out = []
    for mid, content in cur.fetchall():
        out.append({"id": mid,
                    "body_sha256": hashlib.sha256(
                        (content or "").encode("utf-8", "replace")).hexdigest()})
    return out


def list_user_tables(conn: sqlite3.Connection) -> list[str]:
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    out = []
    for n in names:
        if n.startswith(SKIP_PREFIXES):
            continue
        if any(n.endswith(s) for s in SKIP_SUFFIXES):
            continue
        out.append(n)
    return out


def snapshot(conn: sqlite3.Connection) -> dict:
    """只读快照：{表: {count, row_hash}} + messages 正文 hash 列表。"""
    snap: dict[str, dict] = {}
    for table in list_user_tables(conn):
        try:
            snap[table] = _row_fingerprint(conn, table)
        except sqlite3.DatabaseError as e:  # noqa: BLE001
            logger.warning("跳过无法读取的表 %s: %s", table, e)
    snap["__messages_body__"] = _message_body_hashes(conn)
    return snap


def _open_plain(path: str) -> sqlite3.Connection:
    # 只读 URI：绝不通过本连接写源库。
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def compare_snapshots(before: dict, after: dict) -> list[str]:
    """返回差异描述列表；空列表 = 一致。"""
    diffs: list[str] = []
    tables = sorted((set(before) | set(after)) - {"__messages_body__"})
    for table in tables:
        if table == "__messages_body__":
            continue
        b, a = before.get(table), after.get(table)
        if b is None:
            diffs.append(f"表 {table} 迁移后丢失")
            continue
        if a is None:
            diffs.append(f"表 {table} 迁移后不存在")
            continue
        if b["count"] != a["count"]:
            diffs.append(f"表 {table} 计数不一致: {b['count']} → {a['count']}")
        elif b["row_hash"] != a["row_hash"]:
            diffs.append(f"表 {table} 抽样行 hash 不一致")
    b_body, a_body = before.get("__messages_body__", []), after.get("__messages_body__", [])
    if b_body != a_body:
        diffs.append(f"messages 正文 hash 不一致: {b_body} → {a_body}")
    return diffs


def make_backup_zip(data_dir: Path, plain_db: Path, stamp: str) -> Path:
    """备份包：原明文库 + db.key（+ db.key.bak）同包。返回 zip 路径。"""
    backup_dir = data_dir / BACKUP_SUBDIR
    backup_dir.mkdir(parents=True, exist_ok=True)
    zip_path = backup_dir / f"db_encrypt_pre_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(plain_db, arcname=DB_FILENAME)
        for rel in (db_crypto.KEY_FILENAME, db_crypto.KEY_BAK_FILENAME):
            kf = data_dir / rel
            if kf.is_file():
                zf.write(kf, arcname=rel)
    return zip_path


def restore_plain_from_zip(zip_path: Path, data_dir: Path) -> None:
    """回滚：从备份包把明文库（与 key 副本）解回数据目录。"""
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(data_dir)


def _remove_wal_shm(db_path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        side = Path(str(db_path) + suffix)
        if side.exists():
            side.unlink()


def migrate(data_dir: Path, *, dry_run: bool = False) -> int:
    db_path = data_dir / DB_FILENAME
    if not db_path.is_file():
        logger.error("数据库不存在: %s", db_path)
        return 2

    # 已是密文库：幂等退出，不重复迁移。
    if not db_crypto.is_plaintext(str(db_path)):
        print(f"[encrypt] {db_path} 已是密文库，无需迁移。")
        return 0

    key = db_crypto.load_or_create_key(str(data_dir))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp_enc = Path(str(db_path) + ".enc.tmp")

    # 1) 源库只读快照
    src = _open_plain(str(db_path))
    try:
        before = snapshot(src)
    finally:
        src.close()

    # 必需表覆盖核对（老库缺表只告警，不阻断）。
    for req in REQUIRED_TABLES:
        if req not in before:
            logger.warning("源库缺对账表 %s（老库/裁剪库可忽略）", req)

    # 2) 先打备份包（含 db.key），再动加密。
    zip_path = make_backup_zip(data_dir, db_path, stamp)
    print(f"[encrypt] 备份包: {zip_path}")

    try:
        # 3) 明文 → 临时密文库（sqlcipher_export）。
        if tmp_enc.exists():
            tmp_enc.unlink()
        db_crypto.encrypt_plain_file(str(db_path), str(tmp_enc), key)

        # 4) 临时密文库对账（用解密后的 key 打开）。
        enc = db_crypto.connect(str(tmp_enc), key, readonly=True)
        try:
            after = snapshot(enc)
        finally:
            enc.close()
        diffs = compare_snapshots(before, after)
        if diffs:
            raise RuntimeError("临时密文库对账失败: " + "; ".join(diffs))

        if dry_run:
            print("[encrypt] --dry-run：未替换源库（仅完成加密与对账）。")
            tmp_enc.unlink(missing_ok=True)
            return 0

        # 5) 原子替换：清旧 WAL/SHM，替换主库。
        _remove_wal_shm(db_path)
        os.replace(tmp_enc, str(db_path))

        # 6) 替换后复核；失败则从备份回滚明文库。
        final = db_crypto.connect(str(db_path), key, readonly=True)
        try:
            after_final = snapshot(final)
        finally:
            final.close()
        diffs_final = compare_snapshots(before, after_final)
        if diffs_final:
            raise RuntimeError("替换后复核失败: " + "; ".join(diffs_final))
    except Exception as e:  # noqa: BLE001
        logger.error("迁移失败，回滚到明文库: %s", e)
        # 清理半成品临时文件；从备份包还原明文库。
        if tmp_enc.exists():
            tmp_enc.unlink(missing_ok=True)
        _remove_wal_shm(db_path)
        try:
            restore_plain_from_zip(zip_path, data_dir)
            print(f"[encrypt] 已从备份回滚: {zip_path}（明文库恢复可用）")
        except Exception as re:  # noqa: BLE001
            logger.error("回滚本身失败，请人工从备份包恢复: %s", re)
        return 1

    # 对账表打印（before == after）。
    print("[encrypt] 迁移完成，逐表对账：")
    for table, info in sorted(after.items()):
        if table == "__messages_body__":
            continue
        b = before.get(table, {})
        mark = "OK" if b.get("count") == info["count"] else "DIFF"
        print(f"  {mark:4} {table:24} 行数 {info['count']}")
    if before.get("__messages_body__"):
        print("  messages 正文抽样 hash：")
        for m in before["__messages_body__"]:
            print(f"    id={m['id']} sha256={m['body_sha256'][:16]}…")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description="明文 database.db → SQLCipher 加密库")
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", ""),
                    help="数据目录（含 database.db / db.key）；缺省读 DATA_DIR 环境变量")
    ap.add_argument("--dry-run", action="store_true",
                    help="只加密+对账，不替换源库")
    args = ap.parse_args()

    data_dir = Path(args.data_dir).resolve() if args.data_dir else None
    if not data_dir:
        print("错误：需 --data-dir 或 DATA_DIR 环境变量（隔离演练用临时目录）。", file=sys.stderr)
        return 2
    if not data_dir.is_dir():
        print(f"错误：数据目录不存在: {data_dir}", file=sys.stderr)
        return 2
    return migrate(data_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
