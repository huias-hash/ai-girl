"""P3 双向同步内核单测（2026-12-09）。

零出网、零 LLM：两个隔离明文库（.trash/sync_a、.trash/sync_b），不碰用户真实
DATA_DIR 与 8765 端口。运行：
    python tests/test_sync.py

覆盖：
  ① messages 两端并集且不用数据库 id 跨端标识（同内容不同 id 不翻倍）
  ② 指纹幂等：同一份包推两次，第二次零新增
  ③ economy 整行新者胜；transactions 指纹并集，但余额不被流水回算
  ④ relationship 字段级合并：closeness/days_together 取 max，today_gain/其余新者胜，
     stage 由合并后 closeness 复用现有阈值函数重算
  ⑤ emotion_state 单行新者胜
  ⑥ 软删除 is_deleted=1 新者胜（表情同名行）
  ⑦ 时钟差 >5 分钟置 needs_confirm
  ⑧ 同时窗口（<2s）按 device_id 字典序大者胜，双侧对称不翻转
  ⑨ 配对鉴权：未配置 503 / 缺密钥 401 / 错密钥 403 / 正密钥放行
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema  # noqa: E402
from store import Store, PORTABLE_FORMAT, PORTABLE_SCHEMA  # noqa: E402
from sync import server, client, merge, auth  # noqa: E402
from relationship import stage_of  # noqa: E402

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


TRASH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     ".trash")
os.makedirs(TRASH, exist_ok=True)

DEV_A = "device-a"
DEV_B = "device-b"
LEVELS = [10, 30, 60]


def _fresh(prefix="sync"):
    """隔离明文库（每用例独立临时目录，避免 Windows 文件锁互删）。"""
    dir_ = tempfile.mkdtemp(prefix=f"{prefix}_", dir=TRASH)
    dbp = os.path.join(dir_, "database.db")
    writer = DatabaseWriter(dbp)
    reader = Reader(dbp)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    return Store(writer, reader, lambda: 1), writer, reader


def _close(writer, reader):
    try:
        reader.close()
    except Exception:
        pass
    try:
        writer.shutdown()
    except Exception:
        pass


def _seed_message(writer, role, content, timestamp, is_deleted=0):
    def _do(c):
        c.execute(
            "INSERT INTO messages (session_id, role, content, content_type, "
            "timestamp, is_deleted) VALUES (1, ?, ?, 'text', ?, ?)",
            (role, content, timestamp, is_deleted))
    writer.execute(_do)


def _seed_economy(writer, balance, updated_at, her_purse=200):
    def _do(c):
        c.execute("DELETE FROM economy WHERE id=1")
        c.execute(
            "INSERT INTO economy (id, currency_name, balance, total_earned, "
            "total_spent, her_purse, updated_at) VALUES (1, '金币', ?, 0, 0, ?, ?)",
            (balance, her_purse, updated_at))
    writer.execute(_do)


def _seed_tx(writer, ttype, amount, balance_after, source_event_id, created_at):
    def _do(c):
        c.execute(
            "INSERT INTO transactions (type, amount, balance_after, description, "
            "source_event_id, game_session_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ttype, amount, balance_after, "测试流水", source_event_id, None, created_at))
    writer.execute(_do)


def _seed_relationship(writer, closeness, today_gain, days, trust, last_active,
                      first_met, updated_at, stage="friend"):
    def _do(c):
        c.execute(
            "INSERT INTO relationship (persona_id, closeness, trust, first_met_at, "
            "last_active_date, today_gain, days_together, stage, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(persona_id) DO UPDATE SET "
            "closeness=?, trust=?, first_met_at=?, last_active_date=?, today_gain=?, "
            "days_together=?, stage=?, updated_at=?",
            ("xiaoying", closeness, trust, first_met, last_active, today_gain, days,
             stage, updated_at, closeness, trust, first_met, last_active, today_gain,
             days, stage, updated_at))
    writer.execute(_do)


def _seed_emotion(writer, happiness, updated_at):
    def _do(c):
        c.execute(
            "INSERT INTO emotion_state (persona_id, happiness, affection, loneliness, "
            "curiosity, playfulness, updated_at) VALUES (?, ?, 0.45, 0.3, 0.5, 0.5, ?) "
            "ON CONFLICT(persona_id) DO UPDATE SET happiness=?, updated_at=?",
            ("xiaoying", happiness, updated_at, happiness, updated_at))
    writer.execute(_do)


def _seed_sticker(writer, name, is_deleted, file_hash, created_at):
    def _do(c):
        c.execute(
            "INSERT INTO stickers (name, file, description, source, emoji, is_deleted, "
            "file_hash, created_at) VALUES (?, '', '', 'user_upload', '', ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET is_deleted=?, file_hash=?",
            (name, is_deleted, file_hash, created_at, is_deleted, file_hash))
    writer.execute(_do)


# ----------------------------------------------------------------------
# ① messages 并集 + id 不撞
# ----------------------------------------------------------------------
def test_messages_union_no_id_collision():
    print("[① messages 并集]")
    sa, wa, ra = _fresh("sync_a")
    sb, wb, rb = _fresh("sync_b")

    # A 先塞一条占位，把自增 id 顶到 2；两端共享消息的本地 id 必然不同
    _seed_message(wa, "system", "A 占位", "2026-12-09 07:59:00")
    _seed_message(wa, "user", "两端都在的消息", "2026-12-09 08:00:00")
    _seed_message(wa, "assistant", "只有 A 的消息", "2026-12-09 08:01:00")
    _seed_message(wb, "user", "两端都在的消息", "2026-12-09 08:00:00")
    _seed_message(wb, "assistant", "只有 B 的消息", "2026-12-09 08:02:00")

    shared_a = ra.query_one("SELECT id FROM messages WHERE content='两端都在的消息'")
    shared_b = rb.query_one("SELECT id FROM messages WHERE content='两端都在的消息'")
    check("两端共享消息各自自增 id 不同（必然撞车，不能当跨端标识）",
          shared_a["id"] != shared_b["id"], f"{shared_a['id']} vs {shared_b['id']}")

    bundle_b = server.build_pull(sb, DEV_B)
    server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)

    rows = ra.query("SELECT content, id FROM messages ORDER BY id")
    contents = [r["content"] for r in rows]
    check("并集后四条（占位 1 + 共享 1 + 各端独有 1）", len(rows) == 4, str(contents))
    check("共享消息未翻倍", contents.count("两端都在的消息") == 1)
    check("独有消息双向补齐",
          "只有 A 的消息" in contents and "只有 B 的消息" in contents)
    shared_after = ra.query_one("SELECT id FROM messages WHERE content='两端都在的消息'")
    check("落库沿用本地 id，没有拷贝对端自增 id",
          shared_after["id"] == shared_a["id"],
          f"{shared_after['id']} vs {shared_b['id']}")
    return sa, sb, bundle_b


# ----------------------------------------------------------------------
# ② 指纹幂等：推第二次零新增
# ----------------------------------------------------------------------
def test_idempotent_push():
    print("[② 指纹幂等]")
    sa, wa, ra = _fresh("sync_idem_a")
    sb, wb, rb = _fresh("sync_idem_b")
    _seed_message(wb, "user", "幂等消息", "2026-12-09 08:00:00")
    _seed_tx(wb, "earn", 10, 100, 3001, "2026-12-09 08:00:00")
    bundle_b = server.build_pull(sb, DEV_B)

    first = server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)
    baseline = {t: ra_count(sa, t) for t in
               ("messages", "transactions", "stickers", "audio_clips", "summaries")}
    second = server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)
    after = {t: ra_count(sa, t) for t in baseline}
    check("首次推送有实际写入", first["inserted"] > 0, str(first))
    check("第二次推送无新增", second["inserted"] == 0, str(second))
    check("第二次推送全部判重", second["duplicated"] > 0, str(second))
    check("重复推送后各段条数不变", baseline == after, f"{baseline} vs {after}")


def ra_count(store, table):
    return store.reader.query_one(f"SELECT COUNT(*) c FROM {table}")["c"]


# ----------------------------------------------------------------------
# ③ economy 新者胜 + transactions 并集且不回算余额
# ----------------------------------------------------------------------
def test_economy_and_transactions():
    print("[③ economy / transactions]")
    sa, wa, ra = _fresh("sync_a")
    sb, wb, rb = _fresh("sync_b")

    _seed_economy(wa, balance=1000, updated_at="2026-12-09 08:00:00")
    _seed_tx(wa, "earn", 100, 1000, 1001, "2026-12-09 08:00:00")
    _seed_economy(wb, balance=500, updated_at="2026-12-09 10:00:00")
    _seed_tx(wb, "spend", 500, 500, 2002, "2026-12-09 10:00:00")

    bundle_b = server.build_pull(sb, DEV_B)
    server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)

    econ = ra.query_one("SELECT * FROM economy WHERE id=1")
    check("economy 整行取新者胜（B 10:00 覆盖 A 08:00）",
          econ["balance"] == 500, str(econ["balance"]))
    txs = ra.query("SELECT balance_after, source_event_id FROM transactions ORDER BY id")
    check("transactions 指纹并集（两端流水都在）", len(txs) == 2, str(txs))
    check("余额不被流水回算（保持权威余额 500，非末条 balance_after 推导）",
          econ["balance"] == 500 and {t["balance_after"] for t in txs} == {1000, 500})

    # 反向：更旧的一端不能覆盖更新的一端
    bundle_a = server.build_pull(sa, DEV_A)
    server.apply_push(sb, bundle_a, DEV_A, levels=LEVELS, local_device_id=DEV_B)
    econ_b = rb.query_one("SELECT * FROM economy WHERE id=1")
    check("旧包回推不覆盖新余额（B 仍 500）", econ_b["balance"] == 500,
          str(econ_b["balance"]))


# ----------------------------------------------------------------------
# ④ relationship 字段级合并
# ----------------------------------------------------------------------
def test_relationship_merge():
    print("[④ relationship 字段级合并]")
    sa, wa, ra = _fresh("sync_a")
    sb, wb, rb = _fresh("sync_b")

    # A：closeness 40 / days 3 / today_gain 2.0 / 08:00；B：70 / 5 / 1.0 / 10:00
    # B 的 stage 故意填错值 'stranger'，验证 stage 不是照搬而是重算
    _seed_relationship(wa, closeness=40, today_gain=2.0, days=3, trust=0.3,
                      last_active="2026-12-08", first_met="2026-11-01",
                      updated_at="2026-12-09 08:00:00", stage="friend")
    _seed_relationship(wb, closeness=70, today_gain=1.0, days=5, trust=0.5,
                      last_active="2026-12-09", first_met="2026-10-01",
                      updated_at="2026-12-09 10:00:00", stage="stranger")

    bundle_b = server.build_pull(sb, DEV_B)
    server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)

    rel = ra.query_one("SELECT * FROM relationship WHERE persona_id='xiaoying'")
    check("closeness 取 max（40/70 → 70）", rel["closeness"] == 70, str(rel["closeness"]))
    check("days_together 取 max（3/5 → 5）", rel["days_together"] == 5,
          str(rel["days_together"]))
    check("today_gain 取新者胜（B 10:00 → 1.0）",
          abs(float(rel["today_gain"]) - 1.0) < 1e-6, str(rel["today_gain"]))
    check("trust 新者胜（B 0.5）", float(rel["trust"]) == 0.5, str(rel["trust"]))
    check("last_active_date 新者胜（B 2026-12-09）",
          rel["last_active_date"] == "2026-12-09", str(rel["last_active_date"]))
    check("first_met_at 取更早（2026-10-01）",
          rel["first_met_at"] == "2026-10-01", str(rel["first_met_at"]))
    expected_stage = stage_of(70, LEVELS)
    check("stage 由合并后 closeness 重算（70 → close），不照搬任一端",
          rel["stage"] == expected_stage == "close",
          f"{rel['stage']} vs {expected_stage}")


# ----------------------------------------------------------------------
# ⑤ emotion_state 新者胜
# ----------------------------------------------------------------------
def test_emotion_newer_wins():
    print("[⑤ emotion_state 新者胜]")
    sa, wa, ra = _fresh("sync_a")
    sb, wb, rb = _fresh("sync_b")
    _seed_emotion(wa, 0.9, "2026-12-09 08:00:00")
    _seed_emotion(wb, 0.2, "2026-12-09 10:00:00")

    bundle_b = server.build_pull(sb, DEV_B)
    server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)
    emo = ra.query_one("SELECT * FROM emotion_state WHERE persona_id='xiaoying'")
    check("情绪五维单行取新者胜（happiness 0.2）",
          abs(float(emo["happiness"]) - 0.2) < 1e-6, str(emo["happiness"]))


# ----------------------------------------------------------------------
# ⑥ 软删除新者胜
# ----------------------------------------------------------------------
def test_soft_delete_newer_wins():
    print("[⑥ 软删除新者胜]")
    sa, wa, ra = _fresh("sync_a")
    sb, wb, rb = _fresh("sync_b")
    _seed_sticker(wa, "猫猫", 0, "hash-a", "2026-12-09 08:00:00")
    _seed_sticker(wb, "猫猫", 1, "hash-a", "2026-12-09 10:00:00")

    bundle_b = server.build_pull(sb, DEV_B)
    server.apply_push(sa, bundle_b, DEV_B, levels=LEVELS, local_device_id=DEV_A)
    st = ra.query_one("SELECT is_deleted FROM stickers WHERE name='猫猫'")
    check("远端新的软删除标记覆盖本地活行", st["is_deleted"] == 1, str(st["is_deleted"]))

    # 反向：本地更新的活行不能被旧删除标记复活/覆盖
    sa2, wa2, ra2 = _fresh("sync_a")
    sb2, wb2, rb2 = _fresh("sync_b")
    _seed_sticker(wa2, "狗狗", 0, "hash-b", "2026-12-09 10:00:00")
    _seed_sticker(wb2, "狗狗", 1, "hash-b", "2026-12-09 08:00:00")
    bundle_b2 = server.build_pull(sb2, DEV_B)
    server.apply_push(sa2, bundle_b2, DEV_B, levels=LEVELS, local_device_id=DEV_A)
    st2 = ra2.query_one("SELECT is_deleted FROM stickers WHERE name='狗狗'")
    check("旧删除标记不能覆盖本地新活行", st2["is_deleted"] == 0, str(st2["is_deleted"]))


# ----------------------------------------------------------------------
# ⑦ 时钟差判定
# ----------------------------------------------------------------------
def test_clock_drift():
    print("[⑦ 时钟差判定]")
    now = datetime.utcnow()
    far = (now - timedelta(minutes=6)).isoformat(timespec="seconds")
    close = (now - timedelta(seconds=30)).isoformat(timespec="seconds")
    drift_far = client.clock_drift(now.isoformat(timespec="seconds"), far)
    drift_close = client.clock_drift(now.isoformat(timespec="seconds"), close)
    drift_bad = client.clock_drift("not-a-time", "2026-12-09 10:00:00")
    check("差 6 分钟 → needs_confirm", drift_far["needs_confirm"] is True, str(drift_far))
    check("差 30 秒 → 不告警", drift_close["needs_confirm"] is False, str(drift_close))
    check("时间解析失败 → 不告警", drift_bad["needs_confirm"] is False, str(drift_bad))


# ----------------------------------------------------------------------
# ⑧ tie-break：同时窗口 device_id 大者胜，双侧对称
# ----------------------------------------------------------------------
def test_tie_break_device_id():
    print("[⑧ tie-break]")
    ts = "2026-12-09 10:00:00"
    rec_a = {"updated_at": ts, "balance": 1}
    rec_b = {"updated_at": ts, "balance": 2}
    # 远端设备 id 更大 → 远端胜
    win = merge.merge_single_row(rec_a, rec_b, "device-a", "device-b")
    check("同时且 b 字典序更大 → b 胜", win["balance"] == 2, str(win))
    # 对称构造：b 换到本地一侧，仍是 b 胜（确定性，不来回翻转）
    win2 = merge.merge_single_row(rec_b, rec_a, "device-b", "device-a")
    check("对称构造：b 在本地一侧仍胜", win2["balance"] == 2, str(win2))
    # 差 3 秒（超出 2 秒窗口）→ 走时间新者胜，不看 device
    older = {"updated_at": "2026-12-09 09:59:57", "balance": 1}
    newer = {"updated_at": "2026-12-09 10:00:00", "balance": 2}
    win3 = merge.merge_single_row(older, newer, "device-b", "device-a")
    check("超窗口按时间新者胜", win3["balance"] == 2, str(win3))


# ----------------------------------------------------------------------
# ⑨ 配对鉴权
# ----------------------------------------------------------------------
def test_auth():
    print("[⑨ 配对鉴权]")
    os.environ["AIGIRL_SYNC_KEY"] = "pair-secret-xyz"
    ok, status, _ = auth.verify(auth.configured_key(), "pair-secret-xyz")
    check("正确密钥放行", ok and status == 200, f"{ok}/{status}")
    ok, status, _ = auth.verify(auth.configured_key(), "wrong")
    check("错密钥 → 403", not ok and status == 403, str(status))
    ok, status, _ = auth.verify(auth.configured_key(), "")
    check("缺密钥 → 401", not ok and status == 401, str(status))

    del os.environ["AIGIRL_SYNC_KEY"]
    ok, status, _ = auth.verify(auth.configured_key(), "pair-secret-xyz")
    check("服务端未配置配对 → 503", not ok and status == 503, str(status))
    os.environ.pop("AIGIRL_SYNC_KEY", None)


# ----------------------------------------------------------------------
# 附加：manifest 结构 + settings 敏感/水位键排除
# ----------------------------------------------------------------------
def test_manifest_and_settings_filter():
    print("[附加] manifest 结构 / settings 排除")
    sa, wa, ra = _fresh("sync_a")

    def _set(c):
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                  ("proactive_dnd", '{"mode":"manual"}'))
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                  ("memory.extract.watermark", '{"last_id":9}'))
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                  ("migration.stickers_imported", "1"))
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?)",
                  ("ui.font_scale", "1.15"))
    wa.execute(_set)

    manifest = server.build_manifest(sa, DEV_A)
    check("manifest 带 format/schema/device_id/server_time",
          manifest["format"] == PORTABLE_FORMAT
          and manifest["schema"] == PORTABLE_SCHEMA
          and manifest["device_id"] == DEV_A
          and bool(manifest["server_time"]))
    check("manifest 各段指纹清单齐备",
          set(manifest["sections"].keys()) ==
          set(sa.export_portable()["sections"].keys()))

    bundle = sa.export_portable()
    keys = [s["key"] for s in bundle["sections"]["settings"]]
    check("settings 只留非敏感非水位键（ui.font_scale）",
          keys == ["ui.font_scale"], str(keys))
    check("排除免打扰/水位/迁移旗标",
          not {"proactive_dnd", "memory.extract.watermark",
               "migration.stickers_imported"} & set(keys), str(keys))


def main():
    test_messages_union_no_id_collision()
    test_idempotent_push()
    test_economy_and_transactions()
    test_relationship_merge()
    test_emotion_newer_wins()
    test_soft_delete_newer_wins()
    test_clock_drift()
    test_tie_break_device_id()
    test_auth()
    test_manifest_and_settings_filter()

    print(f"===== test_sync: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
