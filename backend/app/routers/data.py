"""WS 处理器 · 数据与诊断：事件/导出/日志/缓存/搜索确认回执（自 main.py 迁入）。

职责（09 需求、S 详设 §2.6）：聊天导出 Markdown、日志截尾读取（0.11 防全量
读入卡事件循环）、搜索缓存清理、every 档搜索确认的 Future 回执与源测试。
约束：events/reader/session_id/search_manager/DATA_DIR 一律经 C 访问；
_SEARCH_CONFIRMS 为 chat_pipeline 内可变注册表，按例外规则按名导入共享。
"""
import asyncio
import json
from datetime import datetime
import os

from app import composition as C
from app import tasks
from app.chat_pipeline import _SEARCH_CONFIRMS
from app.ws import ws_message, _send, _safe_send
import security.db_crypto as db_crypto
from store import PORTABLE_FORMAT, PORTABLE_SCHEMA


@ws_message("get_events")
async def h_get_events(ws, payload):
    await ws.send_json(_send("events", C.events.recent(None, payload.get("limit", 50))))


# ---- 数据导出 / 日志 / 缓存（09 需求） ----
_EXPORT_FORMATS = ("md", "json", "txt", "html")


def _render_export(rows, fmt: str) -> str:
    """导出渲染（CPU+IO，跑在线程池）：md（默认）/json/txt/html。"""
    import html as _html
    import json as _json
    who = {"user": "我", "assistant": "她", "system": "系统"}
    title = f"和她的聊天记录（导出于 {datetime.now().strftime('%Y-%m-%d %H:%M')}）"
    items = [{"role": r["role"], "who": who.get(r["role"], r["role"]),
              "time": str(r["timestamp"])[:16],
              "content": r["content"] or "",
              "images": (r["asset_ids"] or "").split("|") if r["asset_ids"] else []}
             for r in rows]
    if fmt == "json":
        return _json.dumps({"title": title, "messages": items},
                           ensure_ascii=False, indent=2)
    if fmt == "txt":
        lines = [title, ""]
        lines += [f"{m['who']} ({m['time']})：{m['content']}" for m in items]
        return "\n".join(lines)
    if fmt == "html":
        parts = [f"<!doctype html><html><head><meta charset='utf-8'>"
                 f"<title>{_html.escape(title)}</title>"
                 f"<style>body{{font-family:system-ui;max-width:760px;margin:2rem auto;"
                 f"line-height:1.6}} .t{{color:#888;font-size:.85em}}</style></head>"
                 f"<body><h2>{_html.escape(title)}</h2>"]
        for m in items:
            parts.append(f"<p><b>{_html.escape(m['who'])}</b> "
                         f"<span class='t'>{_html.escape(m['time'])}</span><br>"
                         f"{_html.escape(m['content']).replace(chr(10), '<br>')}</p>")
        parts.append("</body></html>")
        return "\n".join(parts)
    # md（原格式）
    lines = [f"# {title}", ""]
    lines += [f"**{m['who']}** ({m['time']}): {m['content']}" for m in items]
    return "\n\n".join(lines)


@ws_message("export_chat")
async def h_export_chat(ws, payload):
    """主聊天导出（09 需求 + 2026-09-10 缺口补齐）：md（默认）/json/txt/html
    → data/exports/chat_<ts>.<ext>。查询+渲染+写盘整体走线程池——
    长历史全量读入与编码不再卡事件循环（2026-09-10 体检 P2）。"""
    from datetime import datetime as _dt
    fmt = str(payload.get("format") or "md").lower()
    if fmt not in _EXPORT_FORMATS:
        fmt = "md"
    export_dir = os.path.join(C.DATA_DIR, "exports")
    # %f 微秒级：同秒连导两份不再互相覆盖（%f 是 datetime 专属，time.strftime 会炸）
    path = os.path.join(export_dir, f"chat_{_dt.now().strftime('%Y%m%d_%H%M%S_%f')}.{fmt}")

    def _do() -> int:
        os.makedirs(export_dir, exist_ok=True)
        rows = C.reader.query(
            "SELECT role, content, timestamp, asset_ids FROM messages "
            "WHERE session_id=? AND is_deleted=0 AND game_session_id IS NULL ORDER BY id",
            (C.session_id,))
        text = _render_export(rows, fmt)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return len(rows)

    count = await asyncio.to_thread(_do)
    await ws.send_json(_send("chat_exported", {"ok": True, "path": path,
                                               "format": fmt, "count": count}))


# ---- 可移植导出/导入（P0-3 B 方案，2026-12-06）：换机重建库兜底 ----
# 明文 JSON 带走记忆/日记/世界书/说说；密文库与 db.key 不跨机搬（DPAPI 是设计
# 边界），API Key 在新机重填。导入只写当前库：指纹去重不翻倍，单条失败进 skipped。
@ws_message("export_portable")
async def h_export_portable(ws, payload):
    """导出全部可读内容为单个 JSON（落 data/exports/，同时回带 json 供浏览器下载）。"""
    def _do():
        data = C.store.export_portable()
        export_dir = os.path.join(C.DATA_DIR, "exports")
        os.makedirs(export_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = os.path.join(export_dir, f"portable_{stamp}.json")
        text = json.dumps(data, ensure_ascii=False, indent=2)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path, text, data["counts"]

    path, text, counts = await asyncio.to_thread(_do)
    await ws.send_json(_send("portable_exported", {
        "ok": True, "path": path, "counts": counts, "json": text}))


@ws_message("import_portable")
async def h_import_portable(ws, payload):
    """把导出的 JSON 导回当前库（换机后在新库重建内容）。"""
    raw = str(payload.get("json_text") or "")
    if not raw.strip():
        await ws.send_json({"type": "error", "payload": {
            "code": "portable_import_empty",
            "message": "导入内容为空，请先选择此前导出的 JSON 文件"}})
        return
    try:
        data = json.loads(raw)
    except ValueError as e:
        await ws.send_json({"type": "error", "payload": {
            "code": "portable_import_bad_json", "message": f"JSON 解析失败：{e}"}})
        return
    if not isinstance(data, dict) or data.get("format") != PORTABLE_FORMAT \
            or data.get("schema") != PORTABLE_SCHEMA:
        await ws.send_json({"type": "error", "payload": {
            "code": "portable_import_unknown",
            "message": "不是本应用导出的可移植文件（格式或版本不匹配）"}})
        return
    try:
        stats = await asyncio.to_thread(C.store.import_portable, data)
    except Exception as e:  # noqa: BLE001  装配层异常（库不可写等）整体可见
        await ws.send_json({"type": "error", "payload": {
            "code": "portable_import_failed", "message": str(e)}})
        return
    await ws.send_json(_send("portable_imported", {
        "ok": True, **stats,
        "message": f"导入完成：新增 {stats['inserted']} 条，重复跳过 "
                   f"{stats['duplicated']} 条，失败 {stats['skipped']} 条"}))


@ws_message("get_logs")
async def h_get_logs(ws, payload):
    try:
        limit = max(20, min(int(payload.get("lines", 200)), 1000))
        path = C.LOG_PATH  # 主日志被杀软/旧进程锁住时，composition 会切到 fallback
        # 只读尾部 256KB（0.11）：日志已轮转仍要防单文件巨大时全量读入卡事件循环
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 256 * 1024))
            blob = f.read().decode("utf-8", errors="replace")
        lines = blob.splitlines()
        if size > 256 * 1024 and lines:
            lines = lines[1:]  # 截断点的首行大概率残缺，丢弃
        await ws.send_json(_send("logs", {"lines": "\n".join(lines[-limit:]) + "\n"}))
    except OSError as e:
        await ws.send_json({"type": "error", "payload": {"code": "logs_unavailable",
                                                         "message": str(e)}})


@ws_message("clear_caches")
async def h_clear_caches(ws, payload):
    C.search_manager.search_cache.clear()
    C.search_manager.web_cache.clear()
    await ws.send_json(_send("caches_cleared", {"ok": True}))


@ws_message("search_confirm_ack")
async def h_search_confirm_ack(ws, payload):
    fut = _SEARCH_CONFIRMS.get(str(payload.get("token", "")))
    if fut and not fut.done():
        fut.set_result(bool(payload.get("ok")))


@ws_message("search_test_source")
async def h_search_test_source(ws, payload):
    tasks.spawn(_search_test_source(ws, str(payload.get("name", ""))), "search_test_source")


async def _search_test_source(ws, name):
    ok, message = await C.search_manager.ping_source(name)
    await _safe_send(ws, {"type": "search_source_tested",
                          "payload": {"name": name, "ok": ok, "message": message}})


# ---- 一键打包 / 还原（09-11）：整个"她"的迁移与回滚 ----
# 打包 = DB 快照（writer 线程内 backup API，含 WAL 已提交内容）+ config + images + personas
# → exports/backup_*.zip；还原 = 二次确认 + 还原前自动快照 + DB 灌回 + 资产覆盖，
# 完成后需重启应用完全生效。config 里的 API Key 是 DPAPI 机器绑定密文，跨机还原
# 后解不开会被 config 层清空并告警（重填一次即可），属预期行为。

_BACKUP_NAME = "backup_[0-9_]+\.zip"


def _pack_backup(tag: str = "backup") -> str:
    """当前全量状态打包到 exports/，返回文件名（CPU+IO，跑线程池）。"""
    from datetime import datetime as _dt
    import zipfile
    name = f"{tag}_{_dt.now().strftime('%Y%m%d_%H%M%S_%f')}.zip"
    path = os.path.join(C.DATA_DIR, "exports", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_db = path + ".db.tmp"
    tmp_zip = path + ".tmp"
    # 上次崩溃可能留下半成品；旧 tmp_db 若还是别的密钥，直接打开会报密钥不匹配。
    for stale in (tmp_db, tmp_zip):
        if os.path.exists(stale):
            try:
                os.remove(stale)
            except OSError:
                pass

    def _snapshot(conn):
        # SQLCipher backup API：源库已解密读出、目标库按同一密钥重新加密；
        # tmp_db 本身也是密文，zip 里不会出现明文数据库。
        dst = db_crypto.connect(tmp_db, C.DB_KEY)
        try:
            conn.backup(dst)   # 连同 WAL 已提交内容一起快照
        finally:
            dst.close()

    C.writer.execute(_snapshot)
    try:
        import zipfile
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "database.db")
            # db.key 必须随包：否则换机/重装后数据库永远打不开（DPAPI 只在本机本用户可解）。
            for rel in ("config.json", "config.json.prev", "db.key", "db.key.bak"):
                fp = os.path.join(C.DATA_DIR, rel)
                if os.path.isfile(fp):
                    zf.write(fp, rel)
            for folder in ("images", "personas"):
                fdir = os.path.join(C.DATA_DIR, folder)
                if os.path.isdir(fdir):
                    for root, _dirs, files in os.walk(fdir):
                        for f in files:
                            fp = os.path.join(root, f)
                            zf.write(fp, os.path.relpath(fp, C.DATA_DIR))
        os.replace(tmp_zip, path)  # 原子发布：中途崩溃不留半包 zip
    finally:
        if os.path.isfile(tmp_db):
            os.remove(tmp_db)
        if os.path.isfile(tmp_zip):
            os.remove(tmp_zip)
    return name


@ws_message("export_backup")
async def h_export_backup(ws, payload):
    name = await asyncio.to_thread(_pack_backup)
    await ws.send_json(_send("backup_done", {"ok": True, "name": name}))


@ws_message("list_backups")
async def h_list_backups(ws, payload):
    import re
    bdir = os.path.join(C.DATA_DIR, "exports")
    items = []
    if os.path.isdir(bdir):
        for f in os.listdir(bdir):
            if re.fullmatch(_BACKUP_NAME, f):
                fp = os.path.join(bdir, f)
                items.append({"name": f, "size": os.path.getsize(fp),
                              "mtime": int(os.path.getmtime(fp))})
    items.sort(key=lambda x: -x["mtime"])
    await ws.send_json(_send("backups", {"items": items}))


@ws_message("restore_backup")
async def h_restore_backup(ws, payload):
    import re
    name = str(payload.get("name") or "")
    if payload.get("confirm") is not True:
        await ws.send_json(_send("backup_restored",
                                 {"ok": False, "message": "缺少二次确认"}))
        return
    if not re.fullmatch(_BACKUP_NAME, name):   # 固定名格式，杜绝路径注入
        await ws.send_json(_send("backup_restored",
                                 {"ok": False, "message": "备份名不合法"}))
        return
    path = os.path.join(C.DATA_DIR, "exports", name)
    if not os.path.isfile(path):
        await ws.send_json(_send("backup_restored",
                                 {"ok": False, "message": "备份包不存在"}))
        return
    pre = await asyncio.to_thread(_restore_backup_file, path)
    await ws.send_json(_send("backup_restored", {
        "ok": True, "message": f"还原完成（还原前状态已存为 {pre}），重启应用后完全生效"}))


def _apply_backup_zip(path: str) -> None:
    """单次灌回（无 pre 快照，供 _restore_backup_file 复用做失败回滚）。"""
    import shutil
    import sqlite3
    import tempfile as _tf
    import zipfile
    tmp = _tf.mkdtemp(prefix="aigirl_restore_")
    try:
        with zipfile.ZipFile(path) as zf:
            base = os.path.normpath(tmp)
            for m in zf.infolist():
                name = m.filename
                if not name:
                    continue
                chk = name.rstrip("/\\")
                if not chk or chk in (".", "./"):
                    continue
                # 逐成员拒绝：绝对路径（含盘符）/ .. / 包外逃逸（ZipSlip）
                if os.path.isabs(chk) or chk.startswith(("/", "\\")):
                    raise ValueError(f"非法备份成员: {name}")
                if len(chk) >= 2 and chk[1] == ":":
                    raise ValueError(f"非法备份成员: {name}")
                if ".." in chk.replace("\\", "/").split("/"):
                    raise ValueError(f"非法备份成员: {name}")
                dest = os.path.normpath(os.path.join(base, chk))
                if os.path.commonpath([base, dest]) != base:
                    raise ValueError(f"非法备份成员: {name}")
            zf.extractall(tmp)
        db = os.path.join(tmp, "database.db")
        if os.path.isfile(db):
            def _restore_db(conn):
                # 旧版备份包里的 database.db 是明文；先转成当前密钥的密文库，
                # 再走 SQLCipher backup API 灌回活库（明文源不能直接 backup 到密文目标）。
                src_path = db
                enc_tmp = None
                if C.DB_KEY is not None and db_crypto.is_plaintext(db):
                    enc_tmp = db + ".enc.tmp"
                    db_crypto.encrypt_plain_file(db, enc_tmp, C.DB_KEY)
                    src_path = enc_tmp
                try:
                    if C.DB_KEY is None:
                        import sqlite3
                        src = sqlite3.connect(src_path)
                    else:
                        # 备份包可能带自己的 db.key（重装/数据目录丢失后从备份恢复）：
                        # 先试当前密钥，再试包内旧密钥；能解开就用它读备份，
                        # 再经 backup API 按当前活库密钥重加密写回。
                        keys = [C.DB_KEY]
                        backup_key_file = os.path.join(tmp, "db.key")
                        if os.path.isfile(backup_key_file):
                            try:
                                cand = db_crypto.read_key_file(backup_key_file)
                                if cand and cand != C.DB_KEY:
                                    # 先试包内旧密钥：跨密钥备份是常见路径，
                                    # 先试当前密钥会让 SQLCipher 打一条无谓的 HMAC 错误日志。
                                    keys = [cand, C.DB_KEY]
                            except Exception:  # noqa: BLE001  跨机 DPAPI 解不开是预期
                                pass
                        src = None
                        last_err = None
                        for k in keys:
                            try:
                                src = db_crypto.connect(src_path, k)
                                break
                            except db_crypto.DBKeyError as e:
                                last_err = e
                        if src is None:
                            raise RuntimeError(
                                "备份包的数据库密钥与当前 db.key 不匹配，且包内 db.key "
                                "也无法在本机解密：该备份可能来自另一台电脑/另一个 "
                                "Windows 用户；DPAPI 密钥不可跨机，无法直接还原。"
                            ) from last_err
                    try:
                        src.backup(conn)   # 备份内容灌回活库（writer 线程串行）
                    finally:
                        src.close()
                finally:
                    if enc_tmp and os.path.exists(enc_tmp):
                        try:
                            os.remove(enc_tmp)
                        except OSError:
                            pass
            C.writer.execute(_restore_db)
        # 只有当前密钥文件缺失时才从包里补：不覆盖现有 db.key（避免还原旧包把新密钥顶掉）。
        for rel in ("db.key", "db.key.bak"):
            key_src = os.path.join(tmp, rel)
            key_dst = os.path.join(C.DATA_DIR, rel)
            if os.path.isfile(key_src) and not os.path.isfile(key_dst):
                shutil.copy2(key_src, key_dst)
        for rel in ("config.json", "config.json.prev"):
            fp = os.path.join(tmp, rel)
            if os.path.isfile(fp):
                shutil.copy2(fp, os.path.join(C.DATA_DIR, rel))
        for folder in ("images", "personas"):
            src_dir = os.path.join(tmp, folder)
            if os.path.isdir(src_dir):
                dst_dir = os.path.join(C.DATA_DIR, folder)
                for root, _dirs, files in os.walk(src_dir):
                    relp = os.path.relpath(root, src_dir)
                    tdir = dst_dir if relp == "." else os.path.join(dst_dir, relp)
                    os.makedirs(tdir, exist_ok=True)
                    for f in files:
                        shutil.copy2(os.path.join(root, f), os.path.join(tdir, f))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _restore_backup_file(path: str) -> str:
    """从备份包还原（CPU+IO，跑线程池）。返回还原前自动快照的文件名。"""
    # 0) 还原前自动打一份当前状态快照（可反悔）
    pre = _pack_backup("backup")
    pre_path = os.path.join(C.DATA_DIR, "exports", pre)
    try:
        _apply_backup_zip(path)
    except Exception:
        # 半还原回滚：失败即从 pre 回灌（DB+资产），再原样抛错
        try:
            _apply_backup_zip(pre_path)
        except Exception:
            pass
        raise
    return pre


# ---- 清空数据 / 恢复出厂（09 需求 9.4 P1 挂账，N23） ----
# 口径（09-12 用户清空定案 / 修复批 N23）：清掉"聊了什么、她记得什么"的业务数据
# 与各类日志/流水，**保留角色卡与模型设置**——二者本就不在库里（角色卡=
# data/personas/ 文件、模型设置=config.json），天然不碰；images/exports/backups
# 等文件资产一律不动（清空前的自动快照已把现场全量收进 zip，可反悔）。
# 逐表核对（db.py 全 25 表）：
#   清 22 表 = messages/memories/events/summaries/diary/impressions/transactions/
#     game_sessions/game_rounds（对局从表）/notification_history/annotations
#     （消息收藏标注关联）/todos/moments/proactive_log/search_log/call_log/
#     llm_prompt_log/token_stats/stickers（settings 迁移旗标同清→重启重导内置库）/
#     settings（内部水位/迁移旗标/免打扰档等运行状态——无模型密钥类配置，那些在
#     config.json；恢复出厂语义下清零，快照可还原）/emotion_state/relationship
#     （单行，管理器缺行自动重建出厂默认，emotion.py:117、relationship.py:83）；
#   留 3 表/类 = sessions（会话容器=活跃指针，无内容数据，出厂态本就一行"默认会话"；
#     清了会断 C.session_id 消费方）、worldbook_entries（用户编写的设定知识，
#     与角色卡/预设同属配置侧而非"聊了什么的历史"，单条删除入口 N20 已有）、
#     economy 不删行（_balance_conn 缺行会抛 no_wallet，economy.py:297）——
#     同事务重置回出厂单行（INSERT 默认值=金币 1000/她的零花钱 200）。
_WIPE_TABLES = (
    "messages", "memories", "events", "summaries", "diary", "impressions",
    "transactions", "game_sessions", "game_rounds", "notification_history",
    "annotations", "todos", "moments", "proactive_log", "search_log",
    "call_log", "llm_prompt_log", "token_stats", "stickers", "settings",
    "emotion_state", "relationship",
)


def _wipe_tables() -> int:
    """单事务清空业务表 + 钱包回出厂行（写队列内原子提交；CPU+IO，跑线程池）。

    返回清空行数合计。中途任何一步失败整体回滚（writer.execute 的 with conn:
    事务语义），库保持原状——自动快照已在调用方先行落盘。"""

    def _do(conn):
        total = 0
        for t in _WIPE_TABLES:
            cur = conn.execute(f"DELETE FROM {t}")
            total += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        # 钱包单行重置（DDL 默认值=出厂：金币 1000 / 她的零花钱 200），不删行
        conn.execute("DELETE FROM economy WHERE id=1")
        conn.execute("INSERT INTO economy (id) VALUES (1)")
        return total

    return C.writer.execute(_do)


@ws_message("wipe_data")
async def h_wipe_data(ws, payload):
    """清空数据/恢复出厂（09 需求 9.4 [清空数据]，O 详设 §1.7）。

    守卫顺序（评审重点）：① confirm 硬校验（与 restore_backup 同款，必须显式
    true，双确认在前端完成）→ ② 先自动快照（复用 _pack_backup；快照失败即中止
    清空，库一个字节不动）→ ③ 单事务清业务表。角色卡（personas 文件）与模型
    设置（config.json）不经此路径，绝无波及。"""
    if payload.get("confirm") is not True:
        await ws.send_json(_send("data_wiped",
                                 {"ok": False, "message": "缺少二次确认"}))
        return
    try:
        snap = await asyncio.to_thread(_pack_backup, "backup")  # ② 快照成功才继续
    except Exception as e:  # noqa: BLE001  磁盘满/被占等：中止清空，保留原状
        await ws.send_json(_send("data_wiped", {
            "ok": False,
            "message": f"清空前的自动快照失败，已中止清空（数据原样保留）：{e}"}))
        return
    try:
        rows = await asyncio.to_thread(_wipe_tables)   # ③ 单事务清库
    except Exception as e:  # noqa: BLE001  事务已回滚，快照仍在，可从备份恢复
        await ws.send_json(_send("data_wiped", {
            "ok": False, "snapshot": snap,
            "message": f"清空执行失败，已整体回滚（快照 {snap} 可恢复）：{e}"}))
        return
    await ws.send_json(_send("data_wiped", {
        "ok": True, "snapshot": snap, "rows": rows,
        "message": f"已清空并回到出厂状态（角色卡与模型设置保留）。"
                   f"清空前快照：exports/{snap}，重启应用后完全生效"}))
