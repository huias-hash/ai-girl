"""WS 处理器 · 内容数据：记忆/消息/日记/亲密度/头像/世界书/标注/表情包/收藏（自 main.py 迁入）。

职责（需求 1.4/1.5、02·2.4、05/D 详设、I 详设子集、硬约束 4）：各内容域的
查询与写入处理器，数据访问走 store/reader/writer，不绕过数据层。
约束：装配单例与路径常量（IMAGES_DIR/STICKERS_DIR）一律经 C 访问；
_EXT_BY_MIME 为只读常量表，按例外规则自 chat_pipeline 按名导入。
"""
import asyncio
import base64
import os
import re
import uuid

from worldbook import WorldBookError

from app import composition as C
from app.chat_pipeline import _EXT_BY_MIME
from app.ws import ws_message, _send, _safe_send


@ws_message("get_memories")
async def h_get_memories(ws, payload):
    # D2 记忆管理最小闭环（M 详设 §1.4/§1.5）：分页 + 关键词 + 类型筛选
    data = C.store.list_memories(
        query=str(payload.get("query") or "").strip(),
        kind=str(payload.get("kind") or ""),
        offset=max(0, int(payload.get("offset") or 0)),
        limit=min(100, max(1, int(payload.get("limit") or 20))),
        status=str(payload.get("status") or "active"))
    await ws.send_json(_send("memories", data))


@ws_message("save_memory")
async def h_save_memory(ws, payload):
    """编辑/手动添加（M §1.4 纠错核心体验）。mid=0 即新增，落当前会话。"""
    mid = int(payload.get("id") or 0)
    content = str(payload.get("content") or "").strip()[:500]
    try:
        importance = min(5.0, max(1.0, float(payload.get("importance") or 3.0)))
    except (TypeError, ValueError):
        importance = 3.0
    if not content:
        await ws.send_json({"type": "error", "payload": {
            "code": "invalid_params", "message": "记忆内容不能为空"}})
        return
    if mid:
        ok = C.store.update_memory(mid, content, importance)
        C.events.emit("memory_edited", {"id": mid}, importance=2)
    else:
        mid = C.store.insert_fact(content, importance)
        ok = bool(mid)
        C.events.emit("memory_added", {"id": mid}, importance=2)
    await ws.send_json(_send("memory_saved", {"ok": bool(ok), "id": mid}))


@ws_message("delete_memory")
async def h_delete_memory(ws, payload):
    """软删除（铁律 15）：注入即刻失效 + 事件可溯源（M §1.4 T-09）。"""
    mid = int(payload.get("id") or 0)
    ok = C.store.soft_delete_memory(mid)
    if ok:
        C.events.emit("memory_deleted", {"id": mid}, importance=2)
    await ws.send_json(_send("memory_deleted", {"ok": bool(ok), "id": mid}))


@ws_message("apply_supersede")
async def h_apply_supersede(ws, payload):
    """M-B 手动取代：新记忆 id + 旧记忆 id 列表 → 建立取代关系（旧行 superseded_by 指向新行）。

    校验：新行存在且未删；旧行存在、未删、未被取代（守卫在 store 层 SQL 再兜一次）。
    LLM 判错兜底由面板侧发起纠正流（M-C）；本通道只落用户确认后的关系。"""
    new_id = int(payload.get("new_id") or 0)
    raw_old = payload.get("old_ids") or []
    reason = str(payload.get("reason") or "")[:200]
    if not new_id or not isinstance(raw_old, list) or not raw_old:
        await ws.send_json({"type": "error", "payload": {
            "code": "invalid_params", "message": "新旧记忆不能为空"}})
        return
    new_row = C.store.get_memory(new_id)
    if not new_row or new_row["is_deleted"]:
        await ws.send_json({"type": "error", "payload": {
            "code": "not_found", "message": "新记忆不存在或已删除"}})
        return
    old_ids: list[int] = []
    for x in raw_old:
        try:
            oid = int(x)
        except (TypeError, ValueError):
            continue
        if oid != new_id:
            old_ids.append(oid)
    applied = C.store.mark_superseded(new_id, old_ids, reason=reason)
    C.events.emit("memory_superseded", {"new_id": new_id,
                                        "old_ids": old_ids}, importance=2)
    await ws.send_json(_send("memory_superseded",
                             {"ok": applied > 0, "new_id": new_id, "applied": applied}))


@ws_message("search_messages")
async def h_search_messages(ws, payload):
    q = str(payload.get("query") or "").strip()
    if not q:
        await ws.send_json(_send("search_results", {"query": q, "results": [],
                                                    "total": 0}))
        return
    # LIKE 通配符转义，用户输入的 %/_ 不再当作模式
    q_like = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = C.reader.query(
        "SELECT id, role, content, content_type, audio_id, timestamp, asset_ids, "
        "is_bookmarked, bookmarked_by "
        "FROM messages WHERE is_deleted=0 AND game_session_id IS NULL AND content LIKE ? "
        "ESCAPE '\\' ORDER BY id DESC LIMIT 50",
        (f"%{q_like}%",))
    await ws.send_json(_send("search_results", {"query": q,
                                                "results": await asyncio.to_thread(_attach_audio_urls, rows),
                                                "total": len(rows)}))


@ws_message("load_messages")
async def h_load_messages(ws, payload):
    before_id = payload.get("before_id")
    around_id = payload.get("around_id")
    # voice_of_message_id（批D）：她的语音消息是追加行，指向源文字行；前端据此知道
    # 「这条语音属于哪条文字」，也用于避免重复追加
    cols = ("id, role, content, content_type, audio_id, voice_of_message_id, timestamp, "
            "asset_ids, is_bookmarked, bookmarked_by, annotation, game_session_id, thought")
    # 2026-12-12「回复失败」持久化：最后一条主聊天消息若是 user，说明这一轮没落到回复
    #（400/网络断/后端重启/空回复/用户手删了她的回复都算），给这条挂 pending_reply，
    # 前端据此恢复气泡下的「回复失败 · 点击重试」——刷新/切会话/重启后仍能重试。
    pending_id = _pending_reply_id()
    if around_id:
        # 收藏/搜索跳转：定位点前 20 条 + 后 10 条（需求 1.5 加载上下文窗口）
        older = C.reader.query(
            f"SELECT {cols} FROM messages WHERE session_id=? AND is_deleted=0 "
            "AND id<=? ORDER BY id DESC LIMIT 20", (C.session_id, around_id))[::-1]
        newer = C.reader.query(
            f"SELECT {cols} FROM messages WHERE session_id=? AND is_deleted=0 "
            "AND id>? ORDER BY id ASC LIMIT 10", (C.session_id, around_id))
        rows = await asyncio.to_thread(_attach_audio_urls, _with_thought(older + newer))
        _mark_pending_reply(rows, pending_id)
        has_more = bool(rows) and C.reader.query_one(
            "SELECT id FROM messages WHERE session_id=? AND is_deleted=0 AND id<? "
            "ORDER BY id ASC LIMIT 1", (C.session_id, rows[0]["id"])) is not None
        await ws.send_json(_send("messages", {"messages": rows, "has_more": has_more,
                                              "target_id": around_id}))
    else:
        rows = C.reader.query(
            f"SELECT {cols} FROM messages "
            "WHERE session_id=? AND is_deleted=0 AND (? IS NULL OR id < ?) "
            "ORDER BY id DESC LIMIT 50",
            (C.session_id, before_id, before_id))[::-1]
        rows = await asyncio.to_thread(_attach_audio_urls, _with_thought(rows))
        _mark_pending_reply(rows, pending_id)
        await ws.send_json(_send("messages", {"messages": rows,
                                              "has_more": len(rows) == 50}))


def _pending_reply_id() -> int | None:
    """最后一条主聊天消息是 user → 返回它的 id（= 这轮待回复），否则 None。

    口径（2026-12-12 用户定案，"拿不准就先按最后一条是 user 渲染"）：
    - 只看主聊天（game_session_id IS NULL），游戏轮次由游戏窗自己管；
    - 她主动发起的消息（问候/反思/搜索/邀约）落库是 assistant 行，所以
      "最后一条是 user" 基本等价于"这一轮没有落到回复"；
    - 用户手动删掉她的回复也命中，此时给重试入口是对的；
    - 若将来有"她故意不回"的场景，在这里加规则排除（唯一判定点）。
    """
    row = C.reader.query_one(
        "SELECT id, role FROM messages WHERE session_id=? AND is_deleted=0 "
        "AND game_session_id IS NULL ORDER BY id DESC LIMIT 1", (C.session_id,))
    return row["id"] if row and row.get("role") == "user" else None


def _mark_pending_reply(rows: list[dict], pending_id: int | None) -> None:
    """给命中 pending_id 的行打 pending_reply=True（其余行不下发该字段，省带宽）。"""
    if pending_id is None:
        return
    for r in rows:
        if r.get("id") == pending_id:
            r["pending_reply"] = True


def _attach_audio_urls(rows: list[dict]) -> list[dict]:
    """批量按 audio_id 补绝对音频地址与时长（一条 IN 查询；无音频则 audio_url=null、
    duration_ms=null）。历史/搜索行统一经此补四个音频字段。"""
    ids = {r["audio_id"] for r in rows if r.get("audio_id")}
    if not ids:
        for r in rows:
            r["audio_url"] = None
            r["duration_ms"] = None
        return rows
    placeholders = ",".join("?" for _ in ids)
    clips = C.reader.query(
        f"SELECT id, file, duration_ms FROM audio_clips WHERE id IN ({placeholders})",
        tuple(ids))
    by_id = {c["id"]: c for c in clips}
    for r in rows:
        aid = r.get("audio_id")
        clip = by_id.get(aid) if aid else None
        r["audio_url"] = f"{C.BASE_URL}{clip['file']}" if clip else None
        r["duration_ms"] = clip["duration_ms"] if clip else None
    return rows


def _with_thought(rows: list[dict]) -> list[dict]:
    """批2 思维链折叠：仅主聊天的 assistant 且 thought 非空的消息带该字段，其余剥掉
    （协议最小暴露：user/空值/游戏消息不下发 thought。load_messages 的 SELECT 不排
    game_session_id 是有意设计——前端 isGameMessage 过滤 + 跳转定位到游戏行是例外渲染，
    故游戏行的 thought 在此处剥离，隔离从"前端兜住"贯彻到"后端不发"）。"""
    for r in rows:
        if not (r.get("role") == "assistant" and not r.get("game_session_id")
                and (r.get("thought") or "").strip()):
            r.pop("thought", None)
    return rows


# ---- 日记与总结（05/D 详设）：面板 CRUD（L4 可见，权限在 access_allowed） ----
@ws_message("get_diary_list")
async def h_get_diary_list(ws, payload):
    if not C.relationship.access_allowed("diary"):
        await ws.send_json(_send("diary_list", {"allowed": False,
                                                "level": C.relationship.level()}))
        return
    await ws.send_json(_send("diary_list", {
        "allowed": True, "items": C.diary_manager.list_diary(payload.get("limit", 60)),
        "relationship": C.relationship.payload()}))


@ws_message("get_diary_detail")
async def h_get_diary_detail(ws, payload):
    if not C.relationship.access_allowed("diary"):
        await ws.send_json(_send("diary_detail", {"allowed": False}))
        return
    row = C.diary_manager.get_diary(int(payload.get("id", 0)))
    await ws.send_json(_send("diary_detail", {"allowed": True, "item": row}))


@ws_message("update_diary")
async def h_update_diary(ws, payload):
    ok = C.diary_manager.update_diary(int(payload.get("id", 0)), str(payload.get("body", "")))
    await ws.send_json(_send("diary_saved", {"ok": ok}))


@ws_message("delete_diary")
async def h_delete_diary(ws, payload):
    ok = C.diary_manager.delete_diary(int(payload.get("id", 0)))
    await ws.send_json(_send("diary_deleted_ack", {"ok": ok}))


@ws_message("gen_diary_now")
async def h_gen_diary_now(ws, payload):
    """手动补写今天与昨天缺失的日记/日总结（N4 面板按钮）。补齐最多 4 次
    LLM complete（最长数分钟），照 run_memory_extract 惯例后台任务跑完经
    _safe_send 回发 diary_now_done；幂等在 manager 侧（gen_diary_now）。"""
    from app import tasks
    if not C.relationship.access_allowed("diary"):
        await ws.send_json(_send("diary_now_done", {
            "ok": False, "written": [], "missing": [],
            "message": "她还没到让你碰日记的熟悉度"}))
        return

    async def _run():
        try:
            result = await C.diary_manager.gen_diary_now()
            await _safe_send(ws, _send("diary_now_done", {"ok": True, **result}))
        except Exception as e:  # noqa: BLE001
            await _safe_send(ws, _send("diary_now_done", {
                "ok": False, "written": [], "missing": [], "message": str(e)}))
    tasks.spawn(_run(), "diary_now")


def _render_diary_export(diaries: list[dict], dailies: list[dict],
                         monthlies: list[dict]) -> str:
    """日记导出渲染（纯函数，CPU 工作，供线程池调用）：全量日记按日期标题
    成节 + 日/月总结分节（N22，D 详设台账 P7）。"""
    from datetime import datetime as _dt
    title = f"她的日记（导出于 {_dt.now().strftime('%Y-%m-%d %H:%M')}）"
    lines = [f"# {title}", ""]
    lines.append(f"## 日记（{len(diaries)} 篇）")
    lines.append("")
    for r in diaries:
        badge = "（补写）" if r["is_supplement"] else ""
        edited = "（已编辑）" if r["user_edited"] else ""
        lines.append(f"### {r['diary_date']}{badge}{edited}")
        lines.append("")
        lines.append(r["body_first_person"] or "")
        lines.append("")
    if dailies:
        lines.append(f"## 日总结（{len(dailies)} 篇）")
        lines.append("")
        for r in dailies:
            lines.append(f"### {r['summary_date']}")
            lines.append("")
            lines.append(r["content"] or "")
            lines.append("")
    if monthlies:
        lines.append(f"## 月总结（{len(monthlies)} 篇）")
        lines.append("")
        for r in monthlies:
            lines.append(f"### {str(r['summary_date'])[:7]}")  # month_start → YYYY-MM
            lines.append("")
            lines.append(r["content"] or "")
            lines.append("")
    return "\n".join(lines)


@ws_message("export_diary")
async def h_export_diary(ws, payload):
    """日记导出 Markdown（D 详设台账 P7 挂账清账，N22）：全量日记（含日期
    标题）+ 日/月总结拼一份 Markdown → data/exports/diary_<ts>.md。
    权限对齐 get_diary_list（access_allowed("diary")）；查询+渲染+写盘整体
    走线程池，写盘与返回路径复用 export_chat（data.py）先例。"""
    from datetime import datetime as _dt
    if not C.relationship.access_allowed("diary"):
        await ws.send_json(_send("diary_exported", {
            "ok": False, "message": "她还没到让你看日记的熟悉度"}))
        return
    export_dir = os.path.join(C.DATA_DIR, "exports")
    path = os.path.join(export_dir, f"diary_{_dt.now().strftime('%Y%m%d_%H%M%S_%f')}.md")

    def _do() -> int:
        os.makedirs(export_dir, exist_ok=True)
        persona = C.relationship.persona.active_persona
        diaries = C.reader.query(
            "SELECT diary_date, is_supplement, user_edited, body_first_person "
            "FROM diary WHERE persona_id=? AND is_deleted=0 ORDER BY diary_date",
            (persona,))
        dailies = C.reader.query(
            "SELECT summary_date, content FROM summaries "
            "WHERE persona_id=? AND type='daily' AND is_deleted=0 ORDER BY summary_date",
            (persona,))
        monthlies = C.reader.query(
            "SELECT summary_date, content FROM summaries "
            "WHERE persona_id=? AND type='monthly' AND is_deleted=0 ORDER BY summary_date",
            (persona,))
        text = _render_diary_export(diaries, dailies, monthlies)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return len(diaries)

    count = await asyncio.to_thread(_do)
    await ws.send_json(_send("diary_exported", {"ok": True, "path": path, "count": count}))


# ---- 亲密度（设置面板展示）与头像（硬约束 4：assets 自定义头像入口） ----
@ws_message("get_relationship")
async def h_get_relationship(ws, payload):
    await ws.send_json(_send("relationship", C.relationship.payload()))


@ws_message("set_avatar")
async def h_set_avatar(ws, payload):
    """kind: me → config.character.user_avatar；her → persona.avatar（约束 4）。"""
    kind = payload.get("kind")
    data_url = str(payload.get("data_url", ""))
    try:
        # 入口先校验 kind（0.9）：此前先写文件后校验，kind 可拼出目录穿越路径
        if kind not in ("me", "her"):
            raise ValueError("unknown kind")
        head, b64 = data_url.split(",", 1)
        ext = _EXT_BY_MIME.get(head[head.find(":") + 1:head.find(";")], ".png")
        # 解码+写盘走线程池：5MB 级 base64 同步跑会卡事件循环（2026-09-10 体检 P2）
        raw = await asyncio.to_thread(base64.b64decode, b64, validate=True)
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError("图片超过 5MB")
        name = f"avatar_{kind}{ext}"
        path = os.path.join(C.IMAGES_DIR, name)

        def _write():
            with open(path, "wb") as f:
                f.write(raw)
        await asyncio.to_thread(_write)
        # 存 /images/ 相对路径（可移植，file:// 页面也能经 BASE_URL 解析）；media 层负责映射回物理路径
        stored = f"/images/{name}"
        if kind == "me":
            C.config.update({"character": {"user_avatar": stored}})
            C.config.save()
        elif kind == "her":
            C.persona.update({"avatar": stored})
        await ws.send_json(_send("avatar_saved", {"ok": True, "kind": kind}))
        # 广播 persona → 聊天窗消息头像/窗口标题即时刷新（main 转发到所有窗口）
        await ws.send_json(_send("persona", C.persona.get()))
    except Exception as e:  # noqa: BLE001
        await ws.send_json({"type": "error", "payload": {"code": "avatar_failed",
                                                         "message": str(e)}})


@ws_message("clear_avatar")
async def h_clear_avatar(ws, payload):
    if payload.get("kind") == "me":
        C.config.update({"character": {"user_avatar": ""}})
        C.config.save()
    elif payload.get("kind") == "her":
        C.persona.update({"avatar": None})
    await ws.send_json(_send("avatar_saved", {"ok": True, "kind": payload.get("kind")}))


# ---- 世界书（02·2.4 / W 详设） ----
@ws_message("get_worldbook")
async def h_get_worldbook(ws, payload):
    await ws.send_json(_send("worldbook", {"items": C.worldbook.list_entries()}))


@ws_message("save_worldbook_entry")
async def h_save_worldbook_entry(ws, payload):
    try:
        entry_id = C.worldbook.save(payload or {})
        await ws.send_json(_send("worldbook_saved", {"ok": True, "id": entry_id}))
    except WorldBookError as e:
        await ws.send_json({"type": "error", "payload": {"code": "worldbook_invalid",
                                                         "message": str(e)}})


@ws_message("delete_worldbook_entry")
async def h_delete_worldbook_entry(ws, payload):
    ok = C.worldbook.delete(int(payload.get("id", 0)))
    await ws.send_json(_send("worldbook_deleted", {"ok": ok}))


@ws_message("import_worldbook")
async def h_import_worldbook(ws, payload):
    try:
        stats = C.worldbook.import_st(str(payload.get("json_text", "")))
        await ws.send_json(_send("worldbook_imported", {"ok": True, **stats}))
    except WorldBookError as e:
        await ws.send_json({"type": "error", "payload": {"code": "worldbook_import_failed",
                                                         "message": str(e)}})


@ws_message("export_worldbook")
async def h_export_worldbook(ws, payload):
    await ws.send_json(_send("worldbook_export", {"json": C.worldbook.export()}))


# ---- 消息标注（01 需求，annotations kind='note'） ----
@ws_message("set_note")
async def h_set_note(ws, payload):
    message_id = int(payload.get("message_id", 0))
    note = (payload.get("note") or "").strip()[:200]
    ok = await C.store.set_note_async(message_id, note)
    await ws.send_json(_send("note_saved", {"ok": ok, "message_id": message_id,
                                            "note": note}))


# ---- 表情包（I 详设子集：用户自有表情包，点击即作为图片消息发送） ----
@ws_message("list_stickers")
async def h_list_stickers(ws, payload):
    # I2 详设：改走表情库表（含 description/软删过滤），不再扫目录
    items = C.stickers.list_items()
    for it in items:
        it["url"] = it["file"]
    await ws.send_json(_send("stickers", {"items": items}))


@ws_message("upload_sticker")
async def h_upload_sticker(ws, payload):
    """data_url → data/images/stickers/，名字做文件名（重名覆盖）。"""
    try:
        name = re.sub(r'[\\/:*?"<>|\s]', "_", str(payload.get("name") or ""))[:24] \
            or f"sticker_{uuid.uuid4().hex[:6]}"
        head, b64 = str(payload.get("data_url", "")).split(",", 1)
        ext = _EXT_BY_MIME.get(head[head.find(":") + 1:head.find(";")], ".png")
        raw = base64.b64decode(b64, validate=True)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("表情包图片请小于 2MB")
        # 三重漏斗去重（2026-10-14）：sha → dHash → 灰区 pHash，命中直接复用旧行
        import hashlib
        digest = hashlib.sha256(raw).hexdigest()
        from stickers import visual_hashes_of_bytes as _vhb
        _dh, _ph = _vhb(raw)
        match = C.stickers.find_match(digest, _dh, _ph)
        if match is not None:
            await ws.send_json(_send("sticker_uploaded", {"ok": True, "name": match["name"],
                                                           "duplicate": True,
                                                           "layer": match["layer"]}))
            return
        with open(os.path.join(C.STICKERS_DIR, name + ext), "wb") as f:
            f.write(raw)
        # I2：落表情库表（描述可后续编辑）
        C.stickers.add_file(name, f"/images/stickers/{name}{ext}",
                            str(payload.get("description") or "")[:120], "user_upload",
                            file_hash=digest)
        await ws.send_json(_send("sticker_uploaded", {"ok": True, "name": name}))
    except Exception as e:  # noqa: BLE001
        await ws.send_json({"type": "error", "payload": {"code": "sticker_failed",
                                                         "message": str(e)}})


@ws_message("collect_sticker")
async def h_collect_sticker(ws, payload):
    """聊天图片 → 表情库（I2 §2.2 user_sent；2026-10-12 同图去重：同字节图
    只留一行活记录，命中返回已存在行的 id + duplicate 标记 + 实际名）。"""
    try:
        rel = str(payload.get("path") or "")
        if not rel.startswith("/images/"):
            raise ValueError("只能收藏本地聊天图片")
        file_hash = C.stickers.hash_of_image(rel)
        from stickers import visual_hashes_of_file as _vhf
        _dh, _ph = _vhf(os.path.join(C.IMAGES_DIR, os.path.basename(rel)))
        match = C.stickers.find_match(file_hash, _dh, _ph)
        sid = C.stickers.collect_from_images(rel, str(payload.get("description") or "")[:120])
        actual = C.stickers.name_of(sid)
        dup_hit = match is not None and match["id"] == sid
        await ws.send_json(_send("sticker_collected", {
            "ok": True, "id": sid, "name": actual,
            "duplicate": dup_hit,
            "layer": (match["layer"] if dup_hit else "new"),
            "distance": (match["distance"] if dup_hit else 0)}))
    except Exception as e:  # noqa: BLE001
        await ws.send_json({"type": "error", "payload": {"code": "sticker_failed",
                                                         "message": str(e)}})


@ws_message("delete_sticker")
async def h_delete_sticker(ws, payload):
    # 软删除（铁律 15）：物理保留，双端默认不可见
    ok = C.stickers.soft_delete(int(payload.get("id", 0)))
    await ws.send_json(_send("sticker_deleted", {"ok": ok, "id": payload.get("id")}))


# ---- 收藏（store 统一数据访问，需求 1.4/1.5） ----
@ws_message("toggle_bookmark")
async def h_toggle_bookmark(ws, payload):
    message_id = int(payload.get("message_id") or 0)
    if message_id <= 0:
        await ws.send_json({"type": "error", "payload": {
            "code": "invalid_params", "message": "message_id 无效"}})
        return
    info = await C.store.set_bookmark_async(message_id, bool(payload.get("bookmarked")))
    await ws.send_json(_send("bookmark_changed",
                             {"message_id": payload.get("message_id"), **(info or {})}))


@ws_message("get_bookmarks")
async def h_get_bookmarks(ws, payload):
    items = C.store.list_bookmarks(payload.get("query", ""), payload.get("source", "all"))
    await ws.send_json(_send("bookmarks", {"items": items,
                                           "query": payload.get("query", ""),
                                           "source": payload.get("source", "all")}))


@ws_message("run_memory_extract")
async def h_run_memory_extract(ws, payload):
    """手动触发批量记忆深抽（设置-记忆面板按钮，2026-09-10 定案）。"""
    from app import tasks

    async def _run():
        try:
            added = await C.memory.batch_extract()
            await _safe_send(ws, {"type": "memory_extracted",
                                  "payload": {"ok": True, "added": added}})
        except Exception as e:  # noqa: BLE001
            await _safe_send(ws, {"type": "memory_extracted",
                                  "payload": {"ok": False, "added": 0, "message": str(e)}})
    tasks.spawn(_run(), "memory_extract")
