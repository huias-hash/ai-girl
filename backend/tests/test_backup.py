"""一键打包/还原单测（09-11）：DB 快照进 zip、还原灌回活库、资产覆盖、还原前自动快照。

零出网零模型：直接调 _pack_backup / _restore_backup_file（handler 只是 WS 薄壳）。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_bak_")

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


import app.composition as C  # noqa: E402  （writer/reader/DATA_DIR/config 全从这里来）
import db as schema  # noqa: E402
from app.routers.data import _pack_backup, _restore_backup_file  # noqa: E402


def main():
    print("[backup_pack_restore]")
    data_dir = C.DATA_DIR
    os.makedirs(os.path.join(data_dir, "images"), exist_ok=True)
    os.makedirs(os.path.join(data_dir, "personas"), exist_ok=True)
    with open(os.path.join(data_dir, "images", "f.txt"), "w", encoding="utf-8") as f:
        f.write("旧内容")
    with open(os.path.join(data_dir, "personas", "p.json"), "w", encoding="utf-8") as f:
        f.write('{"ver": 1}')

    # 1) 打包：库里的标记行 + 资产都应进包
    C.writer.execute(lambda c: c.execute(
        "INSERT INTO messages (session_id, role, content) VALUES "
        "((SELECT id FROM sessions WHERE is_active=1), 'user', '备份标记行-别丢')"))
    name = _pack_backup()
    path = os.path.join(data_dir, "exports", name)
    check("打包产出 zip 落在 exports/", os.path.isfile(path), path)
    import zipfile
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
    check("包内含 DB/config/personas/db.key 资产",
          "database.db" in names and "personas/p.json" in names
          and "images/f.txt" in names and "db.key" in names, str(names))

    # 2) 破坏现场：删标记行、改资产
    C.writer.execute(lambda c: c.execute(
        "DELETE FROM messages WHERE content='备份标记行-别丢'"))
    with open(os.path.join(data_dir, "images", "f.txt"), "w", encoding="utf-8") as f:
        f.write("被改掉的内容")
    with open(os.path.join(data_dir, "personas", "p.json"), "w", encoding="utf-8") as f:
        f.write('{"ver": 999}')
    gone = C.reader.query_one(
        "SELECT id FROM messages WHERE content='备份标记行-别丢'") is None
    check("现场已破坏（标记行不在）", gone)

    # 3) 还原：标记行回库、资产回滚、且自动留了一份"还原前快照"
    pre = _restore_backup_file(path)
    back = C.reader.query_one(
        "SELECT content FROM messages WHERE content='备份标记行-别丢'")
    check("还原：标记行灌回活库", back is not None)
    with open(os.path.join(data_dir, "images", "f.txt"), encoding="utf-8") as f:
        check("还原：图片资产回滚", f.read() == "旧内容")
    with open(os.path.join(data_dir, "personas", "p.json"), encoding="utf-8") as f:
        check("还原：人设资产回滚", f.read() == '{"ver": 1}')
    check("还原：自动生成还原前快照", pre.startswith("backup_")
          and os.path.isfile(os.path.join(data_dir, "exports", pre)), pre)
    check("打包原子发布无残留 .tmp",
          not any(f.endswith(".tmp") for f in os.listdir(os.path.join(data_dir, "exports"))))

    # 4) ZipSlip：恶意成员拒绝，不写包外文件
    import zipfile as _zf
    _evil_zip = os.path.join(data_dir, "exports", "backup_00000000_000000_000000.zip")
    with _zf.ZipFile(_evil_zip, "w") as _z:
        _z.writestr("../../evil_slip.txt", "evil")
        _z.writestr("/abs_slip.txt", "evil")
    _evil_out1 = os.path.normpath(os.path.join(data_dir, "exports", "..", "evil_slip.txt"))
    _evil_out2 = os.path.join(data_dir, "evil_slip.txt")
    _rejected = False
    try:
        _restore_backup_file(_evil_zip)
    except Exception:
        _rejected = True
    check("ZipSlip 恶意成员被拒", _rejected)
    check("ZipSlip 未写包外文件",
          not os.path.exists(_evil_out1) and not os.path.exists(_evil_out2)
          and not os.path.exists(os.path.join(data_dir, "exports", "evil_slip.txt")))
    if os.path.isfile(_evil_zip):
        os.remove(_evil_zip)

    # 5) 中途失败回滚：DB 已灌回后资产失败 → 从 pre 回灌
    name2 = _pack_backup()
    path2 = os.path.join(data_dir, "exports", name2)
    C.writer.execute(lambda c: c.execute(
        "DELETE FROM messages WHERE content='备份标记行-别丢'"))
    C.writer.execute(lambda c: c.execute(
        "INSERT INTO messages (session_id, role, content) VALUES "
        "((SELECT id FROM sessions WHERE is_active=1), 'user', '新现场-应保留')"))
    import shutil as _sh
    _orig_copy2 = _sh.copy2

    def _fail_copy2(*a, **k):
        raise RuntimeError("注入中途失败")

    _sh.copy2 = _fail_copy2
    _failed = False
    try:
        _restore_backup_file(path2)
    except Exception as e:
        _failed = "注入中途失败" in str(e)
    finally:
        _sh.copy2 = _orig_copy2
    check("中途失败抛错", _failed)
    _still = C.reader.query_one(
        "SELECT content FROM messages WHERE content='新现场-应保留'") is not None
    check("中途失败 DB 从 pre 回灌", _still)

    # ---- 6) 清空数据/恢复出厂（N23）：守卫顺序与保留口径 ----
    import asyncio
    from app.routers import data as data_mod
    from app.routers.data import _WIPE_TABLES, h_wipe_data

    class _StubWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, obj):
            self.sent.append(obj)

    async def _call(payload):
        ws = _StubWS()
        await h_wipe_data(ws, payload)
        return ws.sent[-1]

    check("清空表清单覆盖 22 张业务表", len(_WIPE_TABLES) == 22, str(len(_WIPE_TABLES)))
    check("清空表清单不含 sessions/worldbook_entries/economy",
          not {"sessions", "worldbook_entries", "economy"} & set(_WIPE_TABLES))

    # 现场播种：每张要清的表各插一行 + 钱包改成非出厂值 + 保留侧（世界书/文件）
    def _seed(conn):
        conn.execute("INSERT INTO messages (session_id, role, content) "
                     "VALUES ((SELECT id FROM sessions WHERE is_active=1), 'user', '清空测试行')")
        for sql in (
            "INSERT INTO memories (content) VALUES ('清空测试记忆')",
            "INSERT INTO events (type) VALUES ('wipe_test')",
            "INSERT INTO summaries (persona_id, type, summary_date) VALUES ('x', 'day', '2026-10-06')",
            "INSERT INTO diary (persona_id, diary_date) VALUES ('x', '2026-10-06')",
            "INSERT INTO impressions (content) VALUES ('清空测试印象')",
            "INSERT INTO transactions (type, amount, balance_after) VALUES ('test', 1, 1)",
            "INSERT INTO game_sessions (game_type) VALUES ('blackjack')",
            "INSERT INTO game_rounds (game_session_id, round_seq, action) VALUES (1, 1, 'hit')",
            "INSERT INTO notification_history (event_id, notif_key) VALUES (999, 'k999')",
            "INSERT INTO annotations (message_id, kind, value) VALUES (1, 'bookmark', 'v')",
            "INSERT INTO todos (content) VALUES ('清空测试待办')",
            "INSERT INTO moments (content) VALUES ('清空测试说说')",
            "INSERT INTO proactive_log (status) VALUES ('sent')",
            "INSERT INTO search_log (kind, status) VALUES ('web', 'ok')",
            "INSERT INTO call_log (purpose, model) VALUES ('test', 'm')",
            "INSERT INTO llm_prompt_log (purpose, messages) VALUES ('test', '[]')",
            "INSERT INTO token_stats (date, model) VALUES ('2026-10-06', 'm')",
            "INSERT INTO stickers (name, file) VALUES ('清空测试表情', '/x.png')",
            "INSERT INTO settings (key, value) VALUES ('wipe_test_marker', '1')",
            "INSERT INTO emotion_state (persona_id) VALUES ('x')",
            "INSERT INTO relationship (persona_id) VALUES ('x')",
            "UPDATE economy SET balance=777, her_purse=55 WHERE id=1",
            "INSERT INTO worldbook_entries (persona_id, name) VALUES ('x', '保留的世界书条目')",
        ):
            conn.execute(sql)

    C.writer.execute(_seed)
    _cfg = os.path.join(C.DATA_DIR, "config.json")
    _cfg_before = open(_cfg, "rb").read() if os.path.isfile(_cfg) else None
    _persona_before = open(os.path.join(C.DATA_DIR, "personas", "p.json"),
                           encoding="utf-8").read()
    _img_before = open(os.path.join(C.DATA_DIR, "images", "f.txt"),
                       encoding="utf-8").read()
    _sessions_before = C.reader.query_one("SELECT COUNT(*) c FROM sessions")["c"]

    # 6a) 后端硬守卫：无 confirm=True 直接拒，一个字节不动
    r = asyncio.run(_call({}))
    check("无 confirm 后端拒绝", r["type"] == "data_wiped" and r["payload"]["ok"] is False
          and "确认" in r["payload"]["message"], str(r))
    _alive = C.reader.query_one(
        "SELECT id FROM messages WHERE content='清空测试行'") is not None
    check("拒绝后数据原样", _alive)

    # 6b) 守卫顺序：快照失败 → 中止清空，库不动
    _orig_pack = data_mod._pack_backup

    def _boom(tag="backup"):
        raise RuntimeError("注入快照失败")

    data_mod._pack_backup = _boom
    r = asyncio.run(_call({"confirm": True}))
    data_mod._pack_backup = _orig_pack
    check("快照失败中止清空（ok=False）",
          r["payload"]["ok"] is False and "中止" in r["payload"]["message"], str(r))
    check("快照失败库未动",
          C.reader.query_one("SELECT id FROM messages WHERE content='清空测试行'")
          is not None)

    # 6c) 清空执行失败 → 整体回滚路径（handler 层），快照仍在可恢复
    _orig_wipe = data_mod._wipe_tables

    def _boom_wipe():
        raise RuntimeError("注入清空失败")

    data_mod._wipe_tables = _boom_wipe
    r = asyncio.run(_call({"confirm": True}))
    data_mod._wipe_tables = _orig_wipe
    check("清空失败回报并附快照名",
          r["payload"]["ok"] is False and r["payload"].get("snapshot", "").startswith("backup_"),
          str(r))
    check("清空失败库未动",
          C.reader.query_one("SELECT id FROM messages WHERE content='清空测试行'")
          is not None)

    # 6d) 正路：confirm=True → 先自动快照，再清 22 表；保留侧全须无恙
    r = asyncio.run(_call({"confirm": True}))
    check("清空成功 ok=True 附快照名",
          r["payload"]["ok"] is True and r["payload"]["snapshot"].startswith("backup_"),
          str(r))
    snap_name = r["payload"]["snapshot"]

    def _count(t):
        return C.reader.query_one(f"SELECT COUNT(*) c FROM {t}")["c"]

    _wiped_all = all(_count(t) == 0 for t in _WIPE_TABLES)
    check("22 张业务表全部清空", _wiped_all,
          str({t: _count(t) for t in _WIPE_TABLES if _count(t)}))
    _eco = C.reader.query_one("SELECT * FROM economy WHERE id=1")
    check("钱包回出厂行（金币1000/零花钱200，不缺行）",
          _eco and _eco["balance"] == 1000 and _eco["her_purse"] == 200
          and _eco["currency_name"] == "金币", str(dict(_eco) if _eco else None))
    check("世界书保留（配置侧）", _count("worldbook_entries") == 1)
    check("会话容器保留（行数不变）", _count("sessions") == _sessions_before)
    check("角色卡文件未动",
          open(os.path.join(C.DATA_DIR, "personas", "p.json"),
               encoding="utf-8").read() == _persona_before)
    check("图片资产未动",
          open(os.path.join(C.DATA_DIR, "images", "f.txt"),
               encoding="utf-8").read() == _img_before)
    _cfg_after = open(_cfg, "rb").read() if os.path.isfile(_cfg) else None
    check("模型设置 config.json 未动", _cfg_after == _cfg_before)

    import zipfile
    _snap_path = os.path.join(C.DATA_DIR, "exports", snap_name)
    with zipfile.ZipFile(_snap_path) as zf:
        _names = zf.namelist()
    check("清空前自动快照落盘且含全量现场",
          os.path.isfile(_snap_path) and "database.db" in _names
          and "personas/p.json" in _names and "images/f.txt" in _names, str(_names))

    # 7) 旧版备份包兼容：包里的 database.db 是明文（加密上线前生成的包）
    import sqlite3 as _sq
    _plain_db = os.path.join(C.DATA_DIR, "exports", "old_plain.db")
    _p = _sq.connect(_plain_db)
    schema.apply_schema(_p)
    _p.execute("INSERT INTO sessions (id, is_active) VALUES (1, 1)")
    _p.execute("INSERT INTO messages (session_id, role, content) "
               "VALUES (1, 'user', '旧明文备份行')")
    _p.commit()
    _p.close()
    _old_zip = os.path.join(C.DATA_DIR, "exports", "backup_99999999_999999_000000.zip")
    with zipfile.ZipFile(_old_zip, "w") as _zf:
        _zf.write(_plain_db, "database.db")
    os.remove(_plain_db)
    _restore_backup_file(_old_zip)
    check("旧明文备份包可还原并重新加密",
          C.reader.query_one("SELECT id FROM messages WHERE content='旧明文备份行'")
          is not None)

    # 8) 备份包自带另一把 db.key（重装/数据目录丢失后从备份恢复）：同机 DPAPI 可解，
    #    用旧密钥读包、再按当前活库密钥重加密灌回。
    import tempfile as _tf
    from security import db_crypto as _dc
    _other = _tf.mkdtemp(prefix="aigirl_bak_otherkey_")
    _key2 = _dc.load_or_create_key(_other)
    _odb = os.path.join(_other, "database.db")
    _oc = _dc.connect(_odb, _key2)
    schema.apply_schema(_oc)
    _oc.execute("INSERT INTO sessions (id, is_active) VALUES (1, 1)")
    _oc.execute("INSERT INTO messages (session_id, role, content) "
                "VALUES (1, 'user', '另一把密钥的备份行')")
    _oc.commit()
    _oc.close()
    _other_zip = os.path.join(C.DATA_DIR, "exports", "backup_88888888_888888_000000.zip")
    with zipfile.ZipFile(_other_zip, "w") as _zf:
        _zf.write(_odb, "database.db")
        _zf.write(os.path.join(_other, "db.key"), "db.key")
    _restore_backup_file(_other_zip)
    check("备份包自带旧 db.key 时可跨密钥还原（按当前密钥重加密）",
          C.reader.query_one("SELECT id FROM messages WHERE content='另一把密钥的备份行'")
          is not None)

    # ---- 9) P0-2 加密热备份：库 + db.key 成对、轮换 7 份、失败写 events、每日锚点幂等 ----
    bdir = os.path.join(C.DATA_DIR, "backups")
    for f in os.listdir(bdir):
        if f.startswith("database_") or f.startswith("db.key_") \
                or f.startswith("db.key.bak_"):
            os.remove(os.path.join(bdir, f))

    # 9a) 备份产物是「库文件 + db.key/db.key.bak」同 stamp 成对
    C._backup_database()
    dbs = sorted(f for f in os.listdir(bdir)
                 if f.startswith("database_") and not f.startswith("database_pre_encrypt_"))
    check("热备份产物含 1 份库文件", len(dbs) == 1, str(dbs))
    stamp = dbs[0][len("database_"):-len(".db")]
    check("db.key 副本与库同 stamp 成对",
          os.path.isfile(os.path.join(bdir, f"db.key_{stamp}")))
    check("db.key.bak 副本与库同 stamp 成对",
          os.path.isfile(os.path.join(bdir, f"db.key.bak_{stamp}")))

    # 9b) 轮换保留 7 份：预置 10 份旧库 + 成对 key，跑一次后只留 7 份成对
    for i in range(10):
        old_stamp = f"2026112{i:02d}_120000"
        open(os.path.join(bdir, f"database_{old_stamp}.db"), "wb").close()
        open(os.path.join(bdir, f"db.key_{old_stamp}"), "wb").close()
        open(os.path.join(bdir, f"db.key.bak_{old_stamp}"), "wb").close()
    C._backup_database(keep=7)
    dbs = [f for f in os.listdir(bdir)
           if f.startswith("database_") and not f.startswith("database_pre_encrypt_")]
    keys = [f for f in os.listdir(bdir) if f.startswith("db.key_")]
    baks = [f for f in os.listdir(bdir) if f.startswith("db.key.bak_")]
    check("轮换后库保留 7 份", len(dbs) == 7, str(len(dbs)))
    check("轮换后 key 副本成对保留（7 把 key + 7 把 bak）",
          len(keys) == 7 and len(baks) == 7, f"key={len(keys)} bak={len(baks)}")

    # pre_encrypt 安全网豁免轮换
    open(os.path.join(bdir, "database_pre_encrypt_x.db"), "wb").close()
    C._backup_database(keep=7)
    check("database_pre_encrypt_* 豁免轮换",
          os.path.isfile(os.path.join(bdir, "database_pre_encrypt_x.db")))

    # 9c) 备份失败写一条 events(type=backup_failed)，proactive 可感知
    _orig_backup = C.db_crypto.backup_database

    def _boom(*a, **k):
        raise RuntimeError("注入备份失败")

    C.db_crypto.backup_database = _boom
    try:
        C._backup_database()
    finally:
        C.db_crypto.backup_database = _orig_backup
    ev = C.reader.query_one(
        "SELECT type FROM events WHERE type='backup_failed' ORDER BY id DESC LIMIT 1")
    check("备份失败写 events(backup_failed)", ev is not None)

    # 9d) 周期锚点已注册，重复绑定幂等（不重复挂）
    check("备份每日锚点已注册到 proactive", C._backup_daily in C.proactive._daily_fns)
    C.proactive.bind_daily(C._backup_daily)
    check("重复绑定不重复挂（幂等）",
          C.proactive._daily_fns.count(C._backup_daily) == 1)

    print(f"===== backup_pack_restore: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
