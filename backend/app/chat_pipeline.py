"""聊天主流程：handle_chat 全流程 + 搜索分流后台任务 + 图片/历史工具（自 main.py 迁入）。

职责（需求 01/07、S 详设 §2.1）：落库用户消息 → 搜索/网页阅读分流 → 历史/记忆/
世界书编排 → 流式回复 → token 统计 → 记忆提取（后台任务，0.8 禁止内联 await LLM）。
批3（2026-10-01）：主模型流式调用加连接期重试——首个 chunk 产出前的可重试失败
（ProviderHTTPError 429/5xx、网络传输异常）按 failover.retry 退避原样重发
（总尝试=1+models.chat.retry_attempts），半截流绝不重发；记忆精选 curator
改非阻塞（memory/manager 内部处理，本文件无感知）。
批A（2026-10-01）：段末判定顺风车给本轮 chat_user/chat_assistant 两条 events 行
打情绪标签（五枚举，emotion.normalize_emotion 归一，非枚举/缺失/判空/失败/超时
一律不打标保持 NULL）；事件 id 取自写入路径 emit_async 返回值。
批C（2026-10-01）：工具环接入她自己的工具包三件（search_events 新口径/
invite_game/delegate）——每条用户消息开始时 begin_turn() 重置每回合工具限额
（delegate 每回合限 1 次）；单工具 wait_for 上限改读 agent_tools.tool_timeout
（默认 15s，delegate=agent.delegate.timeout_s）；整环 deadline 兜底随
agent.timeout_s 默认 20→45（delegate 预算，纯上限）。
N6（2026-10-06）：搜索分流轮补事件与情绪打标——规则触发搜索后直接 return
跳过 _post_reply_memory，结果气泡此前落库无 chat_assistant 事件、本轮
chat_user 行永不打标；修复=结果气泡落库处补 emit chat_assistant（actor=
'assistant'，与主链同口径）+ 段末判定抽 _judge_prompt/_run_round_judge
主链与搜索轮共用（judge 注入枚举行/normalize 归一/垃圾不打标/失败仅
warning 绝不影响回复）。
N7（2026-10-06）：停止生成——handle_chat 经 spawn_chat_generation 进
可取消后台任务（WS 分发循环 await 串行，生成内联占线时 chat_stop 排
队永不到达，停止无从谈起）；登记表 _ACTIVE_CHAT_TASKS 按 scope 分键
（主聊天/牌桌各取消各的，搜索/游戏等后台任务不在表内绝不波及）；取消
路径推 chat_done{aborted:true} 解锁前端，半截文本不落库由前端流式缓冲
保留。
约束：chat_model 会被 init_models() 重新赋值，必须经 C.chat_model 访问；
推送工具（_safe_send/_push_ws）与 token 统计按例外规则按名导入。
"""
import asyncio
import base64
import binascii
import contextlib
import inspect
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone

import httpx
from search.manager import decide_trigger, NeedConfirm

from app import composition as C
from app.ws import _safe_send, _push_ws
from app import tasks
from emotion import normalize_emotion, parse_emotion_deltas
from core.llm_json import parse_json_block
from models.base import ProviderHTTPError, BudgetExceeded
from stickers import parse_collect_marker
from tts.textclean import parse_voice_marker, parse_voice_marker_spec, plain_text_for_tts
from tts import voice_message as voice_message_mod
from tts.manager import VOICE_HINT

logger = logging.getLogger(__name__)

# 批D（2026-12-12）语音行上下文过滤：她的语音消息现在是「源文字行 + 追加 voice 行」，
# 两行正文重复 → 喂模型/判定的历史只保留文字行。
#  - 新追加语音行：content_type='voice' 且 voice_of_message_id 非空 → 排除；
#  - 老的「就地翻转」语音行（voice_of_message_id 为 NULL）→ 保留（就是原来那条回复）；
#  - 用户自己发的语音（role=user，voice_of_message_id NULL）→ 保留。
HISTORY_VOICE_FILTER = (
    "(content_type IS NULL OR content_type != 'voice' OR voice_of_message_id IS NULL)")


def _activity_hint(reader) -> str:
    """「此刻的生活」（活人感批次 2026-09-12）：最近的说说做事实锚点，没有就不提；
    其余生活细节授权她自己顺口带出（边界：前后对得上、别当成大事）。"""
    lines = []
    try:
        row = reader.query_one(
            "SELECT content, created_at FROM moments ORDER BY id DESC LIMIT 1")
    except Exception:  # noqa: BLE001
        row = None
    if row and str(row["content"] or "").strip():
        when = "前几天"
        try:
            created = datetime.strptime(str(row["created_at"]), "%Y-%m-%d %H:%M:%S")
            created = created.replace(tzinfo=timezone.utc)
            hrs = (datetime.now(timezone.utc) - created).total_seconds() / 3600
            when = "刚才" if hrs < 2 else "今天早些时候" if hrs < 24 else "前几天"
        except (ValueError, TypeError):
            pass
        lines.append(f"你{when}发过一条说说：「{str(row['content'])[:42]}」")
    lines.append("不陪他说话的时候你过着自己的小日子（追番、打两把游戏、"
                 "刷帖子、琢磨好吃的这类），这会儿在干嘛顺口一提就好——前后对得上，说得像日常，不像汇报。")
    return "[你此刻的生活（自己知道就好，顺口提不提随你）]\n" + "\n".join(lines)


def _prechunk_retryable(e: BaseException) -> bool:
    """连接期可重试判定（批3）：首个 chunk 产出前的失败里，值得原样重发的两类——
    ProviderHTTPError 且 429（限流）或 5xx（服务端临时故障）；传输型异常
    （超时/断连/网络不可达，口径同 games/commentary._is_transport_error）。
    其余 4xx（鉴权/参数错，重发大概率原样再错）与半截流后的异常一律不重试。"""
    if isinstance(e, ProviderHTTPError):
        return e.status == 429 or e.status >= 500
    return isinstance(e, (TimeoutError, asyncio.TimeoutError,
                          ConnectionError, OSError, httpx.TransportError))


async def _consume_with_retry(make_stream, on_chunk, attempts: int, delays: list):
    """消费一条流式响应 + 连接期重试（批3）。

    「首个 chunk 产出前」失败且属 _prechunk_retryable → 按 delays 指数退避后
    原样重发（make_stream 造全新流，总尝试=attempts，默认 1+models.chat.
    retry_attempts=3；delays 沿 core/failover 的 retry 表语义取 [0.5,1,…]）。
    首个 chunk 已产出后的失败绝不重发半截流，异常原样上抛走既有
    error+chat_done 路径；重试耗尽同样上抛最后一次异常。
    make_stream：零参工厂，每次调用返回全新异步迭代器；on_chunk：块回调
    （返回值可 await 则 await）。成功正常返回。
    """
    for attempt in range(max(1, attempts)):
        seen_chunk = False
        try:
            async for chunk in make_stream():
                seen_chunk = True
                res = on_chunk(chunk)
                if inspect.isawaitable(res):
                    await res
            return
        except Exception as e:  # noqa: BLE001
            if seen_chunk or attempt >= attempts - 1 or not _prechunk_retryable(e):
                raise
            delay = float(delays[min(attempt, len(delays) - 1)]) if delays else 0.0
            logger.warning("连接期失败，%.1fs 后重试（第 %d/%d 次）: %s",
                           delay, attempt + 1, attempts - 1, e)
            await asyncio.sleep(delay)


async def handle_chat(ws, message: str, images: list | None = None,
                      resend_message_id: int | None = None, scope: str | None = None,
                      *, voice_message_id: int | None = None,
                      voice_reply: bool = False):
    if not C.chat_model:
        await ws.send_json({"type": "error", "payload": {
            "code": "model_unavailable", "message": "模型未配置，请在设置配置 API Key"}})
        return

    # 批C：每回合工具限额重置（delegate 每回合限 1 次，见 agent_tools.begin_turn）
    C.agent_tools.begin_turn()

    # scope=game：牌桌上的发言。双方消息都挂 game_session_id，只在游戏窗口渲染
    game_db_id = C.game._db_id if (scope == "game" and C.game._db_id) else None
    # 批A：本轮 chat_user 事件行 id（段末判定回填情绪标签用）。
    # 重新发送轮不新写 chat_user 事件（复用旧消息），保持 None=该行不打标。
    ev_user_id: int | None = None

    if voice_message_id is not None:
        # 语音识别完成后的主链接入（契约 §5）：复用已落盘的语音消息行，不新插行、
        # 不发 chat_ack（气泡与行已在 voice_input 写过）。转写文本禁止过
        # _user_stored_content（不解析 [表情:名字]，设计 §10 C4）。
        if isinstance(voice_message_id, bool):
            await ws.send_json({"type": "error", "payload": {
                "code": "voice_invalid", "message": "找不到语音消息"}})
            return
        try:
            voice_message_id = int(voice_message_id)
        except (TypeError, ValueError):
            voice_message_id = None
        orig = C.store.get_message(voice_message_id) if voice_message_id else None
        if not orig or orig["role"] != "user" or orig["session_id"] != C.session_id:
            await ws.send_json({"type": "error", "payload": {
                "code": "voice_invalid", "message": "找不到语音消息"}})
            return
        user_msg = message
        image_urls = []
        msg_id = orig["id"]
        # 补发 chat_user 事件（payload 带 voice=True）供情绪打标/记忆链
        ev_user_id = await C.events.emit_async(
            "chat_user", {"message": user_msg, "message_id": msg_id,
                          "images": [], "scope": scope, "voice": True},
            importance=2, session_id=C.session_id,
            source_table="messages", source_ids=[msg_id])
    elif resend_message_id is not None:
        # 重新发送：复用已落盘的消息（文本+图片），重新生成回复，不新增重复消息
        if isinstance(resend_message_id, bool):
            await ws.send_json({"type": "error", "payload": {
                "code": "invalid_resend", "message": "找不到可重发的原消息"}})
            return
        try:
            resend_message_id = int(resend_message_id)
        except (TypeError, ValueError):
            resend_message_id = None
        orig = C.store.get_message(resend_message_id) if resend_message_id else None
        if not orig or orig["role"] != "user" or orig["session_id"] != C.session_id:
            await ws.send_json({"type": "error", "payload": {
                "code": "invalid_resend", "message": "找不到可重发的原消息"}})
            return
        # 重发抖库正文里的行内表情占位符还原成 [表情:名字]（她/模型认协议标记，不认路径）
        user_msg = _deinline_stickers(orig["content"])
        image_urls = json.loads(orig["asset_ids"]) if orig["asset_ids"] else []
        msg_id = orig["id"]
    else:
        user_msg = message.strip()
        if not user_msg and not images:
            return
        # 0. 图片落盘（base64 data URL → data/images/），消息里记文件引用
        image_urls = await _save_images_async(images) if images else []

        # 1. 写用户消息 + 事件（图片以相对路径引用，供前端回显）
        #    2026-10-15：正文里的行内表情标记 [表情:名字] 先解析成 [[stk:<file>]] 占位符
        #    再落库（前端渲染成跟文字混排的小表情，不再只能当图片附件堆头部）
        msg_id = await C.store.insert_message_async(
            "user", _user_stored_content(user_msg, bool(game_db_id)),
            asset_ids=image_urls or None, game_session_id=game_db_id)
        # 回执消息 id：前端即时登记气泡（右键菜单/重新发送/收藏都按 id 操作）
        await _safe_send(ws, {"type": "chat_ack", "payload": {
            "user_message_id": msg_id, "scope": "game" if game_db_id else None}})
        # 批A：接住事件行 id，供段末判定回填情绪标签（emit 失败时为 None→不打标）
        ev_user_id = await C.events.emit_async(
            "chat_user", {"message": user_msg, "message_id": msg_id,
                          "images": image_urls, "scope": scope},
            importance=2, session_id=C.session_id,
            source_table="messages", source_ids=[msg_id])

    # 1.5 搜索/网页阅读分流（程序管确定性 / AI 管理解判断，2026-10-15 定案）：
    #     URL → 阅读直通（0 AI）；触发词只做本地预筛 → 先推状态条，再由杂务模型
    #     **带上文**判定"要不要搜 / 搜什么词"（query 从上文补全，修掉"搜索吧"→"吧"）。
    #     判定失败/超时/输出垃圾一律不搜 → 该消息照常走主链（主模型可自主调 web_search）。
    if game_db_id is None:
        trigger = decide_trigger(user_msg, C.config.data)
        if trigger and trigger["kind"] == "candidate":
            trigger = await _resolve_search_trigger(user_msg, msg_id)
        if trigger:
            # N6：本轮 chat_user 事件行 id 随行传入——分流 return 后主链段末判定
            # 不再执行，搜索轮的打标/增量改由 _run_search_flow 顺风车补齐
            tasks.spawn(_run_search_flow(trigger, user_msg, ev_user_id), "search_flow")
            await ws.send_json({"type": "chat_done", "payload": {
                "full_text": "", "message_id": None, "scope": None,
                "tokens": {"input": 0, "output": 0, "total": 0}}})
            return

    # 2. 历史（各看各的：主聊天=纯聊天消息；牌桌聊天=本局对话——双向隔离，
    #    2026-09-10 修正：此前一刀切排除 game_session_id，牌桌上她反而看不到本局对话。
    #    带图历史在文本前标注，不重复传图，控成本）
    #    2026-12-12 批D：她的语音消息改成「文字行 + 追加 voice 行」，两行正文重复，
    #    上下文只喂文字行——排除 voice_of_message_id 非空的新语音行；老的「就地翻转」
    #    语音行（voice_of_message_id 为 NULL）与用户自己发的语音仍留在上下文里。
    if game_db_id:
        history = C.reader.query(
            "SELECT id, role, content, asset_ids, thought, content_type, "
            "voice_of_message_id FROM messages "
            "WHERE session_id=? AND is_deleted=0 AND game_session_id=? "
            f"AND {HISTORY_VOICE_FILTER} "
            "AND id != ? ORDER BY id DESC LIMIT ?",
            (C.session_id, game_db_id, msg_id, C.config.get("system.history_limit", 20)))[::-1]
    else:
        history = C.reader.query(
            "SELECT id, role, content, asset_ids, thought, content_type, "
            "voice_of_message_id FROM messages "
            "WHERE session_id=? AND is_deleted=0 AND game_session_id IS NULL "
            f"AND {HISTORY_VOICE_FILTER} "
            "AND id != ? ORDER BY id DESC LIMIT ?",
            (C.session_id, msg_id, C.config.get("system.history_limit", 20)))[::-1]
    history = [_history_item(h) for h in history]

    # 3. 记忆编排：粗筛→组装（失败回退规则检索）；含"过往的日子"摘要。
    #    curator 精选已非阻塞（批3）：manager 内部用上一轮精选缓存或规则兜底，
    #    本轮精选后台跑（记忆迟到一轮）；memory.curator.blocking=True 恢复内联。
    #    收藏对话也交 curator 判断要不要给（2026-09-09 定案），失败兜底最近2条
    bm_rows = _bookmark_candidates()
    try:
        memories_injection, past, bookmarks_ctx = await C.memory.build_context(
            user_msg or "（发来一张图片）", bookmark_candidates=bm_rows)
    except Exception as e:  # noqa: BLE001
        logger.warning("build_context failed, rule fallback: %s", e)
        try:
            memories_injection = await asyncio.to_thread(
                C.memory.build_injection, user_msg or "（发来一张图片）")
        except Exception as e2:  # noqa: BLE001  回退再炸也不许断聊天主链
            logger.warning("build_injection fallback failed: %s", e2)
            memories_injection = ""
        past = ""
        bookmarks_ctx = _format_bookmarks(bm_rows[:2])
    # 月/日总结拆两块注入（段序 4/5：月总结稳定靠上、日总结贴近对话）
    try:
        monthly = C.diary_manager.recap_monthly_for_inject()
    except Exception:  # noqa: BLE001
        monthly = ""
    try:
        daily = C.diary_manager.recap_daily_for_inject()
    except Exception:  # noqa: BLE001
        daily = ""
    diary_hint = None
    try:
        diary_hint = C.diary_manager.diary_chat_context(user_msg or "")
    except Exception:  # noqa: BLE001
        diary_hint = None
    # 游戏语境只存在于牌桌（scope=game）：牌面+本局对战记录；主聊天里游戏只以事件/记忆形式出现
    game_ctx = C.game.battle_state_text() if game_db_id else ""
    # ≤max_steps 步 / 截止时间，超限强制纯文本收尾；不支持 function calling
    # 的模型整环自动停用（0.8 铁律：工具全为本地快调用，零内联 LLM）。
    # agent.* 三键批2 已落 DEFAULT_CONFIG，此处 get() 兜底与其逐一相同（批3 核实）
    # 2026-12-17：提前到提示词组装前算——表情查询制/工具清单都按它决定文案。
    use_tools = (bool(C.config.get("agent.enabled", True))
                 and getattr(C.chat_model, "supports_tools", False))
    tools_def = C.agent_tools.tool_defs(bool(C.config.get("search.enabled")))
    # 表情提示（I2 §2.3；2026-12-17 用户定案改查询制：工具模式只给用法+数量，
    # 让她调 search_stickers 现查；不支持工具调用的模型退回全量清单兜底）
    try:
        sticker_hint = C.stickers.prompt_hint(with_list=not use_tools)
    except Exception:  # noqa: BLE001
        sticker_hint = ""
    # 语音消息提示：仅语音消息闸开着才拼进提示词（关着不污染）；游戏回合不传
    voice_hint = VOICE_HINT if (not game_db_id and C.tts is not None
                                and bool(C.config.get("tts.voice_message_enabled", True))) else ""
    # 「你能用的工具」清单（2026-12-17 用户定案：像 code 工具那样在系统规则里说清
    # 她有什么工具——表情/语音/游戏/回忆/世界书/委派/联网；与 tools_def 同源）
    tools_hint = ""
    if use_tools:
        try:
            tools_hint = C.agent_tools.prompt_hint(
                [t["function"]["name"] for t in tools_def],
                voice_enabled=bool(voice_hint))
        except Exception:  # noqa: BLE001
            tools_hint = ""
    # D4 情绪提示：当前五维状态（语气自然调整，规格 3.7 第4条）
    try:
        emotion_hint = C.emotion.prompt_hint()
    except Exception:  # noqa: BLE001
        emotion_hint = ""
    # 她对用户的私下印象（09-11 用户提案：评价层，她私有，用户不可见）
    try:
        impression_hint = C.impressions.injection()
    except Exception:  # noqa: BLE001
        impression_hint = ""
    # 她此刻的生活（活人感批次）：牌桌有 game_ctx，不重复注入
    activity_hint = ""
    if not game_db_id:
        try:
            activity_hint = _activity_hint(C.reader)
        except Exception:  # noqa: BLE001
            activity_hint = ""
    # 2026-12-17 识图提示（用户提案）：带图先按哈希三重漏斗判「这图是不是已经在表情
    # 库里」——命中就告诉模型这图就是表情库里的【xx】（附总次数 use_count / 最近 7 天
    # 次数，走轮内提示不进稳定头，不破坏前缀缓存）；命中时不再下发收藏指令（从源头
    # 免重复收藏），没命中才照旧附 _COLLECT_INSTRUCTION。
    image_sticker_hint = ""
    first_image_sticker = None
    if image_urls and not game_db_id:
        try:
            _hits = await asyncio.gather(*[
                asyncio.to_thread(C.stickers.match_image, u) for u in image_urls[:4]])
        except Exception:  # noqa: BLE001  判图失败当没命中，不炸主链
            _hits = []
        first_image_sticker = _hits[0] if _hits else None
        image_sticker_hint = _image_sticker_hint(_hits, len(image_urls))
    # D3a 她主动收藏（I2 二期）：带图消息附段末判定指令（多模态模型看得见图才可能触发）
    collect_hint = ""
    if (image_urls and not game_db_id and first_image_sticker is None
            and bool(C.config.get("stickers.auto_collect", True))):
        collect_hint = _COLLECT_INSTRUCTION
    turn_hint = "\n\n".join(
        x for x in (game_ctx, diary_hint, image_sticker_hint, collect_hint) if x)

    # 称呼（2026-09-10 定案）：还没记住用户想要的称呼时，第一次聊天她会问一句；
    # 用户的回答由段末判定提取（见 _post_reply_memory），存进角色卡并留变更记录
    persona_now = C.persona.get()
    user_nickname = (persona_now.get("user_nickname") or "").strip()
    ask_nickname = (not user_nickname and not persona_now.get("nickname_asked")
                    and not game_db_id and bool((user_msg or "").strip()))
    if ask_nickname:
        turn_hint = ((turn_hint + "\n\n") if turn_hint else "") + \
            "【第一次聊天】你们还不认识，还不知道怎么称呼对方。这轮自然打个招呼，" \
            "顺口问一句：希望我怎么称呼你？问过一次就行，往后记着。"

    # 世界书匹配（W 详设：扫描本轮输入 + 最近几条历史；触发才占 token）
    lore_text, lore_trace = "", []
    try:
        # 批A2（2026-12-12）：只扫「本轮 + 她最近一条回复」，不再扫最近 5 条
        # （旧关键词会一直触发；口径见 _worldbook_scan）
        scan = _worldbook_scan(user_msg, history)
        lore_text, lore_trace = C.worldbook.match(scan)
    except Exception:  # noqa: BLE001
        logger.exception("Worldbook match failed")

    # D2 游戏话题直通（混合机制）：主聊天命中游戏关键词且库里有牌桌记录 → 程序自动查
    if not game_db_id:
        kw = C.agent_tools.hit_game_keyword(user_msg or "")
        if kw:
            try:
                _hits = await asyncio.wait_for(
                    C.agent_tools.search_game_logs(C.reader, kw, limit=3, game=C.game), 3.0)
            except Exception:  # noqa: BLE001
                _hits = []
            if _hits:
                _lines = [f"- {(h['role'] == 'user' and '用户') or '她'}："
                          f"{(h['content'] or '')[:60]}" for h in _hits]
                turn_hint = ((turn_hint + "\n\n") if turn_hint else "") + \
                    "（你们以前玩游戏的牌桌记录，想起什么顺着说）：\n" + "\n".join(_lines)

    # 4. 组装 + 受限工具环（2026-09-09 定案：谈具体再调用，事实工具化反幻觉）
    user_content = await _user_content(user_msg, image_urls)
    messages = C.prompt_builder.build(
        user_content, history, memories_injection,
        stickers_hint=sticker_hint, monthly=monthly, daily=daily,
        bookmarks=bookmarks_ctx, past=past, emotion_hint=emotion_hint,
        impression_hint=impression_hint, activity_hint=activity_hint,
        worldbook=lore_text, turn_hint=turn_hint, voice_hint=voice_hint,
        tools_hint=tools_hint)
    full_text = ""
    chat_scope = "game" if game_db_id else None
    max_steps = max(0, int(C.config.get("agent.max_steps", 3)))
    # 批C：默认 20→45（delegate 杂务委派需要预算；纯上限，无工具回合实际延迟不变）
    deadline = time.monotonic() + float(C.config.get("agent.timeout_s", 45))
    convo = messages
    # 连接期重试参数（批3）：总尝试 = 1 + models.chat.retry_attempts（默认 2）；
    # 退避延迟沿 core/failover 的 retry 表语义（首重试 0.5s、二次 1s）
    chat_retry_attempts = 1 + max(0, int(C.config.get("models.chat.retry_attempts", 2)))
    _retry_delays = [float(d) for d in (C.config.failover_config.get("retry") or ())] \
        or [0.5, 1.0, 2.0]

    thought_text = ""
    async def _push_to_client(payload):
        # 客户端中途断开：流照常收完并落库（重连后历史可见），只放弃推送。
        # 此前直接 send，异常穿透整条管线，生成完的回复一条不剩。
        # 名字避开模块级 _safe_send（app.ws 版签名不同，遮蔽会炸 chat_ack）
        try:
            await ws.send_json(payload)
        except Exception:  # noqa: BLE001
            logger.info("client gone, skip ws push (%s)", payload.get("type"))

    async def _budget_refusal(bex: BudgetExceeded):
        """P0-1：预算超限不在聊天主链弹红色报错——转成她的口语化回复落库并送达。

        （需求 00 §0.8：系统异常应转化为角色的情绪反应，不破坏沉浸感。）"""
        reply_text = ("唔……今天说得有点多啦，脑子转不动了，先歇一会儿好不好？"
                      "等我缓过来再陪你聊。")
        logger.info("Budget exceeded on chat chain (%s/%s), oral fallback reply",
                    bex.role, bex.purpose)
        await _push_to_client({"type": "chat_chunk",
                               "payload": {"text": reply_text, "done": True, "scope": chat_scope}})
        model_name = getattr(C.chat_model, "model_name", "") if C.chat_model else ""
        ai_id = await C.store.insert_message_async(
            "assistant", reply_text, model=model_name,
            prompt_tokens=0, completion_tokens=0, game_session_id=game_db_id)
        await C.events.emit_async(
            "chat_assistant", {"message": reply_text, "message_id": ai_id},
            importance=2, session_id=C.session_id,
            source_table="messages", source_ids=[ai_id], actor="assistant")
        await _push_to_client({"type": "chat_done", "payload": {
            "full_text": reply_text, "message_id": ai_id, "scope": chat_scope,
            "tokens": {"input": 0, "output": 0, "total": 0}}})

    empty_retries = 1  # 空补全自愈重发额度（整轮共享一次，2026-12-07 真机回归）
    for step in range(max_steps + 1):
        allow_tools = use_tools and step < max_steps and time.monotonic() <= deadline
        tool_calls_acc: list = []
        _text_before = len(full_text)
        gate = _ThoughtGate(enabled=bool(C.config.get("thought.enabled", True)))  # 「想/说」同源协议：想法缓冲不上屏，话语照常流式

        async def _emit_chunk(chunk):
            nonlocal full_text
            shown = gate.feed(chunk)
            if shown:
                full_text += shown
                await _push_to_client({"type": "chat_chunk",
                                       "payload": {"text": shown, "done": False, "scope": chat_scope}})

        def _make_stream():
            tool_calls_acc.clear()  # 重发前清掉可能的半截工具调用（连接期失败不带任何 chunk）
            return (C.chat_model.chat_stream(convo, tools=tools_def,
                                             tool_calls_acc=tool_calls_acc)
                    if allow_tools else C.chat_model.chat_stream(convo))

        try:
            # 连接期重试（批3）：首 chunk 前的 429/5xx/网络错退避原样重发；
            # 半截流（首 chunk 后）异常原样上抛走下方既有失败路径，绝不重发
            await _consume_with_retry(_make_stream, _emit_chunk,
                                      chat_retry_attempts, _retry_delays)
            tail = gate.flush()
            if tail:
                full_text += tail
                await _push_to_client({"type": "chat_chunk",
                                       "payload": {"text": tail, "done": False, "scope": chat_scope}})
            # 想法是随最近20条历史每轮重复注入的，硬上限防失控膨胀（协议要求≤60字，
            # 这里只是防御性兜底；话语 full_text 不设限，交付内容全在【说】）
            thought_text = (gate.thought or thought_text)[:200]
        except BudgetExceeded as bex:
            # P0-1：预算超限 → 她的口语回复，不弹红色报错（早于通用异常分支）
            await _budget_refusal(bex)
            return
        except Exception as e:  # noqa: BLE001
            logger.error("Stream failed: %s", e)
            try:
                await ws.send_json({"type": "error", "payload": {
                    "code": "model_call_failed", "message": f"模型调用失败: {e}"}})
            except Exception:  # noqa: BLE001
                logger.info("client gone, skip error push")
            # P1-5 失败补 chat_done 解锁：前端靠 error+chat_done 双通道解锁输入，
            # 只发 error 时重连/丢包会让输入框永久锁死；此处不落库，仅解锁。
            try:
                await _push_to_client({"type": "chat_done", "payload": {
                    "full_text": full_text, "message_id": None, "scope": chat_scope,
                    "error": "model_call_failed",
                    "tokens": {"input": 0, "output": 0, "total": 0}}})
            except Exception:  # noqa: BLE001
                logger.info("client gone, skip fail chat_done")
            return
        # 空补全自愈（2026-12-07 真机回归）：中转站偶发 200 但既无正文也无工具调用，
        # 直接判死会白扔一轮、弹「模型没给正文」；先原样重发一次，多数情况就正常了。
        if (len(full_text) == _text_before and not tool_calls_acc
                and step < max_steps and empty_retries > 0):
            empty_retries -= 1
            logger.warning(
                "empty completion (model=%s, msgs=%d, chars=%d), resend once",
                getattr(C.chat_model, "model_name", "?"), len(convo),
                sum(len(str(m.get("content") or "")) for m in convo))
            continue
        if not tool_calls_acc or not allow_tools:
            break
        # 执行工具 → 结果回灌，下一轮续流（超限/超时后不再执行，纯文本收尾）
        convo = convo + [{"role": "assistant", "content": full_text or None,
                          "tool_calls": tool_calls_acc}]
        for tc in tool_calls_acc:
            try:
                # 批C：单工具等待上限改读工具自带 timeout（默认 15s；
                # delegate=agent.delegate.timeout_s），并注入邀约/委派所需链路
                tool_name = tc["function"]["name"]
                result = await asyncio.wait_for(
                    C.agent_tools.execute_tool(tool_name,
                                               tc["function"]["arguments"],
                                               reader=C.reader,
                                               search_manager=C.search_manager,
                                               game=C.game,
                                               store=C.store,
                                               push_ws=_push_ws,
                                               config=C.config,
                                               memory_model_getter=C.memory_model_getter,
                                               worldbook=C.worldbook,
                                               tts_manager=C.tts,
                                               stickers=C.stickers),
                    C.agent_tools.tool_timeout(tool_name, C.config))
            except Exception as exc:  # noqa: BLE001
                result = json.dumps({"error": str(exc)}, ensure_ascii=False)
            convo.append({"role": "tool", "tool_call_id": tc.get("id") or "",
                          "content": result})

    # P1-2 工具超时空泡防护：tool_calls 被丢弃（超时/步数耗尽/兼容模型无正文）
    # 后 full_text 为空时，禁止落空 content 行 + 空 chat_done（DB 垃圾 + 前端空泡）。
    # 必须纯文本收尾一轮（不再带工具、不再受 deadline 约束），仍空则报错返回。
    if not (full_text or "").strip():
        logger.warning("tool loop empty (steps=%s), pure-text fallback once", max_steps)
        try:
            _fb_gate = _ThoughtGate(enabled=bool(C.config.get("thought.enabled", True)))

            async def _fb_chunk(chunk):
                nonlocal full_text
                shown = _fb_gate.feed(chunk)
                if shown:
                    full_text += shown
                    await _push_to_client({"type": "chat_chunk",
                                           "payload": {"text": shown, "done": False,
                                                       "scope": chat_scope}})

            # 兜底流同样吃连接期重试（批3，同主循环口径）
            await _consume_with_retry(lambda: C.chat_model.chat_stream(convo), _fb_chunk,
                                      chat_retry_attempts, _retry_delays)
            _fb_tail = _fb_gate.flush()
            if _fb_tail:
                full_text += _fb_tail
                await _push_to_client({"type": "chat_chunk",
                                       "payload": {"text": _fb_tail, "done": False,
                                                   "scope": chat_scope}})
            thought_text = (_fb_gate.thought or thought_text)[:200]
        except BudgetExceeded as bex:
            # P0-1：兜底流同样走口语回复，不弹红色报错
            await _budget_refusal(bex)
            return
        except Exception as e:  # noqa: BLE001
            logger.error("Pure-text fallback failed: %s", e)
            try:
                await ws.send_json({"type": "error", "payload": {
                    "code": "model_call_failed", "message": f"模型调用失败: {e}"}})
            except Exception:  # noqa: BLE001
                logger.info("client gone, skip fallback error push")
            # 与主失败路径同形 chat_done{error} 解锁：只发 error 时重连/丢包
            # 会让前端输入框永久锁死；此处同样不落库，仅解锁。
            try:
                await _push_to_client({"type": "chat_done", "payload": {
                    "full_text": full_text, "message_id": None, "scope": chat_scope,
                    "error": "model_call_failed",
                    "tokens": {"input": 0, "output": 0, "total": 0}}})
            except Exception:  # noqa: BLE001
                logger.info("client gone, skip fallback fail chat_done")
            return
        if not (full_text or "").strip():
            try:
                await ws.send_json({"type": "error", "payload": {
                    "code": "model_empty_response",
                    "message": "模型这次返回了空正文（工具步数耗尽或中转站空补全），再发一次试试吧"}})
            except Exception:  # noqa: BLE001
                logger.info("client gone, skip empty error push")
            try:
                await _push_to_client({"type": "chat_done", "payload": {
                    "full_text": full_text, "message_id": None, "scope": chat_scope,
                    "error": "model_empty_response",
                    "tokens": {"input": 0, "output": 0, "total": 0}}})
            except Exception:  # noqa: BLE001
                logger.info("client gone, skip empty fail chat_done")
            return

    # token 入账已统一走基类监听者（composition._llm_usage_accounting）：
    # 有官方 usage 用官方数，无则本地估算（data URL 已摘除）；这里只算
    # 消息行上挂的展示用估算值。
    # 2026-10-17 小项：str(convo)+摘要剥离+计数是同步重活（长会话含水时更大），
    # 经 to_thread 挪出事件循环——此处紧邻落库/推送，循环上其它协程（游戏状态/
    # ping/续流）不该为一次展示估算排队。取数与旧行为同刻（表情标记剥离前）。
    def _estimate_display_tokens():
        return (C.token_counter.count(C.token_counter.strip_data_urls(str(convo))),
                C.token_counter.count(full_text))

    input_tokens, output_tokens = await asyncio.to_thread(_estimate_display_tokens)
    # 真实 usage 的入账在基类监听者完成（含缓存命中）；此处不再重复记账

    # 5. 写 AI 回复 + 事件
    # 她的表情标记解析（I2 §2.3）：[表情:名字] 剥离为图片附件，落库前完成
    full_text, sticker_paths, sticker_used = C.stickers.parse_markers(full_text)
    # 她侧语音标记（T-E / W-B）：落库前剥掉 [语音] / [语音:{...}]；气泡/历史/
    # chat_done payload 都不得残留。marker_spec 为标记携带的参数（无参数=None），
    # 与工具链路走同一个 voice_message 校验器与同一条合成链。
    want_voice = False
    marker_spec: dict | None = None
    if not game_db_id:
        # 先判「有没有标记」（纯 [语音] 无参数也要触发），再解析参数载体
        _voiced_text, want_voice = parse_voice_marker(full_text)
        full_text, marker_spec = parse_voice_marker_spec(full_text)
    # D3a 她主动收藏：[收藏:名字] 剥离并把本轮用户首图收进表情库
    collected_sticker = None
    if image_urls and not game_db_id and bool(C.config.get("stickers.auto_collect", True)):
        full_text, collect_name = parse_collect_marker(full_text)
        if collect_name and first_image_sticker is not None:
            # 2026-12-17：这张图本来就在表情库里（前文识图提示已告诉过模型），模型仍写了
            # [收藏] → 标记已剥掉，不再收一遍、也不弹「收进表情库」回执（免得像重复收藏）。
            logger.info("collect marker ignored: image already in library as %s",
                        first_image_sticker.get("name"))
        elif collect_name:
            try:
                sid = C.stickers.collect_named(image_urls[0], collect_name,
                                               description="她主动收藏（聊天中自发）")
                # 同图去重命中时实际名与她起的名不同，回显实际名（她认得库里那个）
                collected_sticker = C.stickers.name_of(sid) or collect_name
            except Exception as e:  # noqa: BLE001  收藏失败不影响回复
                logger.warning("auto collect sticker failed: %s", e)
    ai_id = await C.store.insert_message_async("assistant", full_text, model=C.chat_model.model_name,
                                               prompt_tokens=input_tokens, completion_tokens=output_tokens,
                                               asset_ids=sticker_paths or None,
                                               game_session_id=game_db_id,
                                               thought=thought_text or None)
    await C.stickers.mark_used_async(sticker_used)
    ev_ai_id = await C.events.emit_async(
        "chat_assistant", {"message": full_text, "message_id": ai_id},
        importance=2, session_id=C.session_id,
        source_table="messages", source_ids=[ai_id],
        actor="assistant")

    # W-B/W-C：工具环登记的本轮待发语音 spec；[语音] 标记路径走同一校验器。
    # 校验失败/清洗后为空 → staged_spec=None，本轮退纯文字，绝不出空语音泡。
    staged_spec = voice_message_mod.take_spec(ai_id)
    if staged_spec is None and want_voice and C.tts is not None:
        _vres = voice_message_mod.validate(
            marker_spec or {}, config=C.config, full_text=full_text,
            allow_voice=C.tts.allow_her_voice)
        if _vres.get("ok"):
            staged_spec = _vres["spec"]
        else:
            logger.debug("标记语音校验未过: %s", _vres.get("error"))
    if staged_spec is not None and staged_spec.get("text") is None:
        staged_spec["text"] = plain_text_for_tts(full_text) or None
    if staged_spec is not None and not staged_spec.get("text"):
        staged_spec = None

    # 6. 记忆提取 + 事件摘要（后台任务，不阻塞 chat_done——0.8：此前内联 await，
    #    llm 模式下模型挂起会把前端输入框永久锁死；提取侧另有 8s 超时兜底）
    async def _post_reply_memory(ev_user_id: int | None, ev_ai_id: int | None):
        try:
            await C.memory.extract(user_msg, full_text, C.session_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("Memory extract failed: %s", e)
        # M-C：自然语言纠错旁路（被动识别，不做工具；失败静默，不影响回复/提取）
        try:
            await C.memory.detect_correction(user_msg, full_text)
        except Exception as e:  # noqa: BLE001
            logger.warning("Memory correction detect failed: %s", e)
        # D4 情感段末判定（03 §3.7：变化由便宜模型判断，不硬编码）：失败记 warning 不影响回复。
        # 称呼提取搭同一班顺风车：没记住称呼时顺带看用户这句有没有明确给出
        want_nickname = ask_nickname or (not user_nickname
                                         and bool(C.persona.get().get("nickname_asked")))
        # 总闸/judge 两道都开才落情绪增量。此前 `enabled and judge or want_nickname`
        # 的优先级短路：总闸关闭但走称呼提取时 apply 照跑（2026-09-10 体检 P1）。
        judge_on = bool(C.config.get("emotion.enabled", True)) \
            and bool(C.config.get("emotion.judge", True))
        if judge_on or want_nickname:
            try:
                # N6：judge 调用/五维增量/打标下沉 _run_round_judge（与搜索轮共用
                # 一版 prompt 与口径）；本链只留主链专属顺风车乘客（分级/印象/称呼）
                raw = await _run_round_judge(
                    user_msg, full_text, ev_user_id, ev_ai_id,
                    nick_rule=("\n另外：如果用户这句话明确说了希望被怎么称呼"
                               "（例如「叫我小X」「喊我老板」），额外输出键 \"nickname\""
                               "（字符串，只取称呼本身，长度≤12）；"
                               "用户没明确说就不要输出这个键，也不要猜。")
                    if want_nickname else "",
                    apply_deltas=judge_on)
                if raw:
                    # 事件分级 + 印象（09-11 批）：都搭 judge 顺风车，零额外调用
                    extras = _parse_judge_extras(raw)
                    if extras.get("grade") == 3:
                        tasks.spawn(C.events.emit_async(
                            "chat_highlight",
                            {"message": full_text[:200],
                             "mood": extras.get("mood") or "neutral",
                             "topic": extras.get("topic") or ""},
                            importance=3, session_id=C.session_id,
                            source_table="messages", source_ids=[ai_id],
                            actor="assistant"), "chat_highlight")
                    if extras.get("impression"):
                        tasks.spawn(asyncio.to_thread(
                            C.impressions.apply_judge, extras["impression"], [ai_id]),
                            "impression_judge")
                    if want_nickname:
                        nick = _extract_nickname(raw)
                        if nick and nick != user_nickname:
                            card = C.persona.get()
                            hist = card.get("nickname_history") or []
                            from datetime import datetime as _dt
                            if user_nickname:
                                hist.append({"name": user_nickname,
                                             "until": _dt.now().strftime("%Y-%m-%d %H:%M")})
                            hist.append({"name": nick,
                                         "set_at": _dt.now().strftime("%Y-%m-%d %H:%M")})
                            C.persona.update({"user_nickname": nick,
                                              "nickname_asked": True,
                                              "nickname_history": hist[-20:]})
                            # 用户定案（09-11）：不推硬确认消息——下轮角色卡带新称呼，
                            # 她在对话里自然用不用就是反馈（P56）
            except Exception as e:  # noqa: BLE001
                logger.warning("段末_post_reply_memory失败(不影响回复): %s", e)
        tasks.spawn(_safe_summarize(), "summarize")

    tasks.spawn(_post_reply_memory(ev_user_id, ev_ai_id), "post_reply_memory")
    if not game_db_id:
        # 说说·事件判定流（2026-09-10）：她根据最近事件决定发不发说说
        # （配额/间隔在 MomentsManager 内本地把关；后台任务不阻塞）
        try:
            tasks.spawn(C.moments.maybe_judge_and_post(), "moment_judge")
        except Exception as e:  # noqa: BLE001
            logger.debug("moment judge spawn skipped: %s", e)
        # 牌桌对话滚动摘要（"在聊天界面"触发点：token 阈值本地判定，够数才出网）
        tasks.spawn(C.game.maybe_summarize_game_chat(), "game_chat_summary")

    # 7. 完成（附带回复消息 id 与世界书命中 trace，前端展示"知识来源"）
    if ask_nickname:
        # 问过这一句了：置位防重复问（称呼本身由段末判定从用户回答里提取）
        try:
            C.persona.update({"nickname_asked": True})
        except Exception:  # noqa: BLE001
            pass
    await _push_to_client({"type": "chat_done", "payload": {
        "full_text": full_text,
        "message_id": ai_id,
        "asset_ids": sticker_paths or [],  # I2：表情图实时上屏（此前只在重载历史时可见）
        "collected_sticker": collected_sticker,  # D3a：她本轮主动收藏的名字（可空）
        "thought": thought_text or None,  # 批2：思维链折叠展示（H 批"彻底不显示"改判：默认收起可展开）
        "scope": chat_scope,
        "lore_trace": lore_trace,
        "tokens": {"input": input_tokens, "output": output_tokens,
                   "total": input_tokens + output_tokens}}})

    # 语音消息优先于朗读；两条出口各挂各的闸，命中语音该回合不朗读（同一音频不两个出口）。
    # 绝不内联 await，失败只回 tts_voice_failed/tts_skip，气泡照常出字。牌桌台词不走 TTS（二期）。
    if not game_db_id and C.tts is not None:
        voice_gate = bool(C.config.get("tts.voice_message_enabled", True))
        read_gate = bool(C.config.get("tts.enabled", False))
        if staged_spec is not None:
            # 工具/标记链路已过校验与频率闸；这里再独立复核语音闸，spec 随后台链透传
            if voice_gate:
                tasks.spawn(C.tts_voice_job(ai_id, staged_spec), "tts_voice_message")
            elif read_gate:
                tasks.spawn(C.tts_turn_job(ai_id, full_text), "tts_synthesize")
        else:
            # voice_reply=用户显式要语音，不走频率闸；[语音] 标记=她主动，走 allow_her_voice 闸
            voice_allowed = voice_gate and (
                bool(voice_reply) or (want_voice and C.tts.allow_her_voice()))
            if voice_allowed:
                tasks.spawn(C.tts_voice_job(ai_id), "tts_voice_message")
            elif read_gate:
                tasks.spawn(C.tts_turn_job(ai_id, full_text), "tts_synthesize")


# ============================================================
# N7（2026-10-06）：停止生成——聊天主链后台任务壳 + 取消登记表
# ============================================================
# 键 = scope（None→"main" 主聊天 / "game" 牌桌聊天），值 = 在跑的生成任务。
# 只登记本文件的聊天主链任务；搜索分流/记忆提取/游戏等后台任务各走各的
# tasks.spawn，不在表内——chat_stop 取消永远摸不到它们。
_ACTIVE_CHAT_TASKS: dict[str, asyncio.Task] = {}


def _chat_scope_key(scope: str | None) -> str:
    return scope or "main"


async def _chat_generation_task(ws, message: str, images: list | None,
                                resend_message_id: int | None, scope: str | None,
                                voice_message_id: int | None = None,
                                voice_reply: bool = False):
    """handle_chat 的后台任务壳（N7）：三种出口与原分发循环同形。

    - CancelledError（chat_stop → Task.cancel 在任意 await 点打断）：推
      chat_done{aborted:true} 解锁前端后半截文本由前端流式缓冲保留（后端
      不落库），随后原样上抛保持任务取消语义（tasks._on_done 静默清理）；
    - 其他异常：分发循环挪进后台后接不住异常了，此处补上它原来的职责
      error{internal} + chat_done{error} 双推（P1-5 双通道解锁口径）；
    - 正常收尾：零额外动作。"""
    try:
        await handle_chat(ws, message, images,
                          resend_message_id=resend_message_id, scope=scope,
                          voice_message_id=voice_message_id, voice_reply=voice_reply)
    except asyncio.CancelledError:
        logger.info("chat generation stopped by user (scope=%s)", scope)
        try:
            await _safe_send(ws, {"type": "chat_done", "payload": {
                "full_text": "", "message_id": None, "scope": scope,
                "aborted": True,
                "tokens": {"input": 0, "output": 0, "total": 0}}})
        except Exception:  # noqa: BLE001
            logger.info("client gone, skip aborted chat_done")
        raise
    except Exception as e:  # noqa: BLE001
        logger.exception("chat generation task failed (scope=%s)", scope)
        try:
            await _safe_send(ws, {"type": "error", "payload": {
                "code": "internal", "message": str(e)}})
        except Exception:  # noqa: BLE001
            logger.info("client gone, skip internal error push")
        try:
            await _safe_send(ws, {"type": "chat_done", "payload": {
                "full_text": "", "message_id": None, "scope": scope,
                "error": "internal",
                "tokens": {"input": 0, "output": 0, "total": 0}}})
        except Exception:  # noqa: BLE001
            logger.info("client gone, skip fail chat_done")


def spawn_chat_generation(ws, message: str, images: list | None,
                          resend_message_id: int | None = None,
                          scope: str | None = None, *,
                          voice_message_id: int | None = None,
                          voice_reply: bool = False) -> asyncio.Task:
    """本轮聊天生成 → 持强引用后台任务（tasks.spawn，防 GC）+ 登记取消表。

    同 scope 旧任务不在此处取消（旧任务收尾自会推自己的 chat_done，提前
    取消会把 aborted 包打进新一轮生成中态误解锁前端）；表项只留最新，
    done 回调幂等清理（不误删已覆盖的新任务）。"""
    task = tasks.spawn(
        _chat_generation_task(ws, message, images, resend_message_id, scope,
                              voice_message_id=voice_message_id,
                              voice_reply=voice_reply),
        f"chat_generation_{_chat_scope_key(scope)}")
    _ACTIVE_CHAT_TASKS[_chat_scope_key(scope)] = task

    def _cleanup(t: asyncio.Task):
        if _ACTIVE_CHAT_TASKS.get(_chat_scope_key(scope)) is t:
            _ACTIVE_CHAT_TASKS.pop(_chat_scope_key(scope), None)

    task.add_done_callback(_cleanup)
    return task


def cancel_active_chat(scope: str | None = None) -> bool:
    """chat_stop 入口：取消该 scope 在跑的生成任务；返回是否真有任务被取消。

    False = 表里没有在跑的任务（正常收尾已在路上/空点）——调用方据此
    兜底推空 aborted 包保证前端解锁。"""
    task = _ACTIVE_CHAT_TASKS.get(_chat_scope_key(scope))
    if task is None or task.done():
        return False
    task.cancel()
    return True


# 2026-12-17 识图提示（用户提案）：带图消息先按哈希三轮漏斗判「图是不是已在表情库」，
# 命中的图告诉模型「这图就是表情库里的【xx】」并附总次数/最近 7 天次数（数据来自
# StickerLibrary.match_image）。命中首图时不再下发 _COLLECT_INSTRUCTION，从源头免重复收藏。
def _image_sticker_hint(hits: list, n_img: int) -> str:
    """match_image 命中列表 → 轮内提示文本（无命中返回空串）。"""
    lines = []
    for i, m in enumerate(hits or [], 1):
        if not m:
            continue
        which = f"第{i}张图" if n_img > 1 else "这张图"
        stat = (f"你一共用过 {m['use_count']} 次，最近 7 天用过 {m['recent_count']} 次"
                if m.get("use_count") else "你还没用过")
        lines.append(f"{which}就是你表情库里的【{m['name']}】（{stat}）")
    if not lines:
        return ""
    return ("（" + "；".join(lines) + "。它已经是你的表情了，"
            "不用再收藏；想甩这张图，直接写 [表情:名字] 就行。）")


# D3a 段末判定指令（仅带图消息注入；多模态模型看得见图才可能触发，纯文本模型自然忽略）
_COLLECT_INSTRUCTION = (
    "（用户刚发来了图片。你觉得值得收进表情库、以后当表情用，"
    "就在回复最末尾另起一行写 [收藏:你想给它起的名字]；最多一条，不想收就略过。"
    "这事你知就好，不必跟他解释。）"
)


def _bookmark_candidates(limit: int = 8) -> list[dict]:
    """收藏候选（2026-09-09 定案：收藏由 curator 判断要不要给）：精选池只带 id/role/content。"""
    if not C.config.get("memory.bookmark_inject", True):
        return []
    try:
        rows = C.store.list_bookmarks(source="all", limit=limit)  # 用户和她收藏的都进候选
    except Exception as e:  # noqa: BLE001
        logger.warning("bookmarks candidates failed: %s", e)
        return []
    return [{"id": r["message_id"], "role": r["role"],
             "content": (r["content"] or "")[:80],
             "by": r["bookmarked_by"] or "user"}
            for r in rows if (r["content"] or "").strip()]


def _format_bookmarks(rows: list[dict]) -> str:
    """curator 不可用时的兜底：直接给最近几条收藏（用户/她收藏的都算，标注来源）。"""
    lines = []
    for r in rows:
        if not (r.get("content") or "").strip():
            continue
        who = "她觉得重要" if r.get("by") == "ai" else "用户觉得珍贵"
        lines.append(f"- [{who}] {(r.get('role') == 'user' and '用户') or '她'}：{r['content']}")
    if not lines:
        return ""
    return ("这些是你们各自收藏过的对话（标注了谁觉得重要，可自然地记得，"
            "顺着记得就好）：\n" + "\n".join(lines))


async def _safe_summarize():
    """事件总结器触发：异常只记日志，绝不影响聊天。"""
    try:
        await C.summarizer.maybe_summarize()
    except Exception as e:  # noqa: BLE001
        logger.warning("Summarizer error: %s", e)


def _recent_context_for_judge(msg_id: int | None, limit: int = 8) -> list[str]:
    """搜索意图判定用的近期对话行（主聊天域，轻量：只取 role+content，不带图/记忆）。"""
    try:
        rows = C.reader.query(
            "SELECT role, content FROM messages WHERE session_id=? AND is_deleted=0 "
            "AND game_session_id IS NULL "
            # 批D：她的新语音行与源文字行正文重复，判定只需文字行（老翻转行/用户语音保留）
            f"AND {HISTORY_VOICE_FILTER} "
            "AND id != ? ORDER BY id DESC LIMIT ?",
            (C.session_id, msg_id or -1, max(1, int(limit))))[::-1]
    except Exception as e:  # noqa: BLE001  缺上文也能判，绝不断主链
        logger.warning("Search judge history query failed: %s", e)
        return []
    out = []
    for row in rows:
        text = re.sub(r"\s+", " ", str(row["content"] or "")).strip()
        if text:
            out.append(("她：" if row["role"] == "assistant" else "我：") + text[:120])
    return out


async def _resolve_search_trigger(user_msg: str, msg_id: int | None) -> dict | None:
    """触发词命中后的搜索意图判定（主链内 + 带上文，2026-10-15 用户定案）。

    先推状态条让她的"思考"可见，再由杂务模型判定要不要搜、搜什么词（query 允许从上文
    补全，"我说搜索吧"要查的东西在上文里）。判为不搜 / 判定失败 / 超时 → 返回 None，
    消息照常走聊天主链（无空泡）。总闸关时跳过判定、直通搜索流：照旧由她口语说明
    "先不连网"（S5），且不白花一次杂务模型调用。
    """
    if not bool(C.config.get("search.enabled", False)):
        return {"kind": "search", "query": (user_msg or "").strip()}
    trigger = None
    try:
        await _push_ws("search_status", {"text": "我想想你要我查什么哦…", "done": False})
        trigger = await C.search_manager.judge_intent(
            user_msg, _recent_context_for_judge(
                msg_id, int(C.config.get("search.intent_history", 8))))
    except Exception as e:  # noqa: BLE001  判定炸了也绝不打断本轮
        logger.warning("Search intent judge failed, treat as no-search: %s", e)
        trigger = None
    finally:
        if not trigger:
            # 不搜：撤掉状态条，本轮交回主链正常聊天（被打断时静默收场即可）
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await _push_ws("search_status", {"text": "", "done": True})
    return trigger


async def _run_search_flow(trigger: dict, user_msg: str = "",
                           ev_user_id: int | None = None):
    """搜索/网页阅读后台任务（绝不阻塞 WS）：状态条 → 执行 → 结果气泡。

    任何结果（含失败）都以她的聊天气泡送达（S 详设 S4 无静默）；
    every 档确认走 WS 问询（S 详设 §2.6 档 B）。
    N6（2026-10-06）：结果气泡补 emit chat_assistant（actor='assistant'）+
    段末判定顺风车打标——此前分流直接 return 跳过 _post_reply_memory，
    搜索轮既无事件行、本轮 chat_user 也永不打标（批A 静默失效）。
    """
    try:
        hint = ("我看一眼 🔍" if trigger["kind"] == "read"
                else f"我去查一下「{trigger['query'][:20]}」…")
        await _push_ws("search_status", {"text": hint, "done": False})
        try:
            result = await C.search_manager.execute(trigger)
        except NeedConfirm as e:
            ok = await _ask_search_confirm(e.description)
            if not ok:
                result = {"status": "blocked", "kind": trigger.get("kind"),
                          "content": "好，那我先不搜了～想让我查的话，再发一次想查的内容就行。"}
            else:
                trigger["_confirmed"] = True
                result = await C.search_manager.execute(trigger)
    except Exception:  # noqa: BLE001
        logger.exception("Search flow failed")
        result = {"status": "all_failed", "kind": trigger.get("kind"),
                  "content": "呜，这次没查出来……要不要再试一次？"}
    finally:
        await _push_ws("search_status", {"text": "", "done": True})
    msg_id = await C.store.insert_message_async("assistant", result["content"])
    # N6：结果气泡（含 blocked/all_failed 文案）也是她的一条聊天消息，
    # 事件行照主链口径落库——成功/失败统一走这里，S4 无静默=无事件盲区
    ev_ai_id = await C.events.emit_async(
        "chat_assistant", {"message": result["content"], "message_id": msg_id},
        importance=2, session_id=C.session_id,
        source_table="messages", source_ids=[msg_id],
        actor="assistant")
    await _push_ws("search_done", {"message_id": msg_id, "content": result["content"],
                                   "kind": result["kind"], "status": result["status"]})
    # 搜索结果轮照常进记忆/摘要（2026-09-10 体检 P2：此前只落库不提取，
    # 用户让她查的剧情性信息她转头就忘）
    if user_msg:

        async def _post_search_memory():
            try:
                await C.memory.extract(user_msg, result["content"], C.session_id)
            except Exception as e:  # noqa: BLE001
                logger.warning("Search memory extract failed: %s", e)
            # N6：段末判定顺风车（与主链同一 _run_round_judge，同口径）——
            # 本轮 chat_user/chat_assistant 两行事件打标 + 五维情绪增量；
            # 失败仅 warning，绝不影响已送达的搜索结果气泡
            await _run_round_judge(user_msg, result["content"],
                                   ev_user_id, ev_ai_id)
            try:
                await C.summarizer.maybe_summarize()
            except Exception as e:  # noqa: BLE001
                logger.debug("Search summarize skipped: %s", e)

        tasks.spawn(_post_search_memory(), "post_search_memory")


# every 档确认：token → Future（前端按钮回填）
_SEARCH_CONFIRMS: dict[str, asyncio.Future] = {}


async def _ask_search_confirm(description: str, timeout: float = 120.0) -> bool:
    token = uuid.uuid4().hex[:12]
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _SEARCH_CONFIRMS[token] = fut
    try:
        await _push_ws("search_confirm", {"token": token, "description": description})
        return bool(await asyncio.wait_for(fut, timeout))
    except asyncio.TimeoutError:
        return False
    finally:
        _SEARCH_CONFIRMS.pop(token, None)


_EXT_BY_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}


async def _save_images_async(data_urls: list[str]) -> list[str]:
    """base64 data URL → data/images/<name>；返回 /images/<name> 相对路径列表。

    解码+写盘走线程池：5MB 级图片同步跑会卡事件循环（2026-09-10 体检 P2）。"""

    def _do() -> list[str]:
        saved = []
        for du in data_urls[:4]:  # 单条消息最多 4 张
            try:
                head, b64 = du.split(",", 1)
                mime = head[head.find(":") + 1:head.find(";")]
                ext = _EXT_BY_MIME.get(mime, ".png")
                raw = base64.b64decode(b64, validate=True)
            except (ValueError, binascii.Error, IndexError):
                logger.warning("Skip invalid image payload")
                continue
            name = f"img_{uuid.uuid4().hex[:12]}{ext}"
            with open(os.path.join(C.IMAGES_DIR, name), "wb") as f:
                f.write(raw)
            saved.append(f"/images/{name}")
        return saved

    return await asyncio.to_thread(_do)


def _extract_nickname(raw: str) -> str:
    """段末判定 JSON 里的 nickname 键（用户明确给出才提取，≤12 字，垃圾输入空串）。"""
    try:
        data = parse_json_block(raw or "")
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("nickname") or "").strip()[:12]


def _judge_prompt(user_text: str, reply_text: str, nick_rule: str = "") -> list[dict]:
    """段末判定 prompt（D4 增量 + 批5 乘客键 + 批A 枚举行；N6 抽出主链/搜索轮共用）。

    emotion 枚举行（开心/伤心/生气/平静/激动）是事件打标词表的唯一注入点；
    nick_rule 仅主链称呼提取语境传入。措辞与 2026-10-01 批A 主链版逐字一致。"""
    return [
        {"role": "system", "content":
            "你是情绪状态判断器。根据最后一轮对话，判断这次交流让她的五维"
            "情绪（happiness开心/affection亲近/loneliness想你/curiosity好奇/"
            "playfulness爱玩）各自如何变化。只输出 JSON，键为五维名，"
            "值为 -0.3~0.3 的增量（没变化的维度不要输出）。"
            f"例：{{\"happiness\": 0.2, \"loneliness\": -0.1}}{nick_rule}"
            "\n另外再输出三个键（都没有就省略，不要硬编）："
            "\"grade\"（这轮的重要度：1普通闲聊/2有信息量/3大事件——吵架、"
            "和好、承诺、生病、重要约定、纪念日这类）；"
            "\"mood\"（这轮整体情绪色彩：happy/warm/tense/angry/sad/neutral）；"
            "\"impression\"（对象 {\"stance\":\"pos|neg|neutral\","
            "\"content\":\"一句话\"}，这轮让她对用户形成或加深的一个私下看法，"
            "没有新看法就省略）。"
            "\n最后再输出一个键 \"emotion\"：这轮对话给事件贴的情绪标签，"
            "只能取这五个词之一：开心/伤心/生气/平静/激动；"
            "确实无法判断就省略此键，禁止输出别的词。"},
        {"role": "user", "content":
            f"用户说：{(user_text or '')[:200]}\n她回：{reply_text[:300]}"},
    ]


async def _run_round_judge(user_text: str, reply_text: str,
                           ev_user_id: int | None, ev_ai_id: int | None,
                           nick_rule: str = "",
                           apply_deltas: bool | None = None) -> str:
    """段末判定核心（N6 抽出）：主链 _post_reply_memory 与搜索轮 _post_search_memory
    共用的 judge 顺风车——便宜模型一次调用，同时完成五维增量与本轮两行 events
    （chat_user/chat_assistant）的情绪标签回填。

    - 闸门：apply_deltas 缺省读 emotion.enabled+emotion.judge（两道都开才算增量）；
      主链称呼提取语境（nick_rule 非空）即使总闸关闭也照跑——此时跳过增量、
      打标照旧（2026-09-10 体检 P1 语义）；两皆空 → 零调用零打标。
    - 同口径护栏（批A）：prompt 注入枚举行 → normalize_emotion 归一 → 垃圾/
      非枚举/缺失不打标；事件 id 为 None（emit 失败/重发轮）跳过该行；
      打标失败只 warning。本函数任何失败返回 ""，绝不影响回复。
    - 返回 judge 原始输出（主链从中继续取 grade/impression/nickname 顺风车乘客；
      搜索轮不用返回值）。"""
    if apply_deltas is None:
        apply_deltas = bool(C.config.get("emotion.enabled", True)) \
            and bool(C.config.get("emotion.judge", True))
    if not (apply_deltas or nick_rule):
        return ""
    try:
        model = C.memory_model_getter()
        if model is None:
            return ""
        # 超时可配（2026-10-16 默认 8→20s）：第三方中转延迟抖动期 >8s 的判决
        # 整天失败（静默降级），纯后台任务放宽窗口；失败仍静默不影响回复
        timeout = float(C.config.get("emotion.judge_timeout_s", 20.0))
        raw = await asyncio.wait_for(
            model.complete(_judge_prompt(user_text, reply_text, nick_rule),
                           purpose="情绪判定"), timeout)
        if apply_deltas:
            deltas = parse_emotion_deltas(
                raw, max_delta=float(C.config.get("emotion.max_delta", 0.3)))
            if deltas:
                # P1：后台任务内同样禁止同步 writer.execute 堵 loop
                await asyncio.to_thread(C.emotion.apply, deltas, reason="chat")
        # 批A 事件情绪标签：同一份 raw 顺风车归一，写回本轮两行 events
        # （打标失败/非枚举/缺失只影响标签=保持 NULL，绝不影响回复）
        await _tag_round_emotion(raw, ev_user_id, ev_ai_id)
        return raw
    except Exception as e:  # noqa: BLE001
        logger.warning("段末判定失败(不影响回复): %s", e)
        return ""


def _parse_judge_extras(raw: str) -> dict:
    """段末判定的分级/色彩/印象/情绪标签附加键（09-11 批；标签批A 2026-10-01）：
    全部可选，垃圾输入静默丢弃。

    grade=1~3（3=大事件，落 chat_highlight）；mood ∈ 六色词表；
    impression={stance, content}（她私下的印象点，进 impressions 表）；
    emotion ∈ 五枚举（emotion.normalize_emotion 归一，非枚举/缺失=无此键）。"""
    try:
        data = parse_json_block(raw or "")
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict = {}
    grade = data.get("grade")
    if isinstance(grade, int) and 1 <= grade <= 3:
        out["grade"] = grade
    mood = str(data.get("mood") or "").strip().lower()
    if mood in {"happy", "warm", "tense", "angry", "sad", "neutral"}:
        out["mood"] = mood
    topic = str(data.get("topic") or "").strip()[:16]
    if topic:
        out["topic"] = topic
    imp = data.get("impression")
    if isinstance(imp, dict):
        content = str(imp.get("content") or "").strip()
        stance = str(imp.get("stance") or "neutral").strip().lower()
        if content and stance in {"pos", "neg", "neutral"}:
            out["impression"] = {"stance": stance, "content": content[:120]}
    emo = normalize_emotion(data.get("emotion"))
    if emo:
        out["emotion"] = emo
    return out


async def _tag_round_emotion(raw: str, ev_user_id: int | None,
                             ev_ai_id: int | None) -> str:
    """judge 输出 → 本轮两行 events（chat_user/chat_assistant）回填情绪标签（批A）。

    宽容口径：raw 垃圾/无 emotion 键/非五枚举 → 返回空串，两行保持 NULL；
    事件 id 为 None（emit 失败/重新发送轮无 chat_user 行）→ 跳过该行；
    打标失败只记 warning，绝不影响回复（外层 _post_reply_memory 同口径）。"""
    label = _parse_judge_extras(raw).get("emotion") or ""
    if not label:
        return ""
    for eid in (ev_user_id, ev_ai_id):
        if not eid:
            continue
        try:
            await asyncio.to_thread(C.store.update_event_emotion, eid, label)
        except Exception as e:  # noqa: BLE001
            logger.warning("事件情绪标签回填失败 id=%s: %s", eid, e)
    return label


def _image_parts(image_urls: list[str]) -> list[dict]:
    """「读文件→base64 data URL」整体（同步重活）：逐张 exists+读盘+b64encode。
    仅经 asyncio.to_thread 在线程池调（B2：挪出事件循环），不许在循环线程直调。"""
    parts = []
    for p in image_urls:
        data_url = _image_data_url(p)
        if data_url:
            parts.append({"type": "image_url", "image_url": {"url": data_url}})
    return parts


async def _user_content(text: str, image_urls: list[str]):
    """本轮用户消息：无图 → 纯文本；有图 → OpenAI 图文混合数组（vision 模型可读）。

    图片必须以 base64 data URL 内嵌传输：远端 API 无法访问本机的
    http://127.0.0.1 地址（此前误传本机链接导致 400 Bad Request）。
    读盘+base64（最多 4 张大图）是同步重活（B2）：整体 to_thread 挪出
    事件循环，返回值与调用语义不变。
    """
    if not image_urls:
        return text
    content = [{"type": "text", "text": text or "（用户发来一张图片，请看看）"}]
    content.extend(await asyncio.to_thread(_image_parts, image_urls))
    return content


_MIME_BY_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".gif": "image/gif"}


def _image_data_url(rel_path: str) -> str | None:
    """/images/<name> → data:<mime>;base64,...；文件缺失返回 None 并跳过。"""
    path = os.path.join(C.IMAGES_DIR, os.path.basename(rel_path))
    if not os.path.exists(path):
        logger.warning("Image file missing, skip: %s", path)
        return None
    mime = _MIME_BY_EXT.get(os.path.splitext(path)[1].lower(), "image/png")
    with open(path, "rb") as f:
        return f"data:{mime};base64,{base64.b64encode(f.read()).decode()}"


_THINK_MARK = "【想】"
_SAY_MARK = "【说】"


class _ThoughtGate:
    """「想/说」同源协议裁切器（2026-09-10 用户定案）：模型一轮输出
    【想】内心 + 【说】话语两行；想法缓冲不上屏（思维链不显示定案不破），
    话语照常打字机流式；流结束仍无【说】视为未守格式，缓冲全量放行兜底。"""

    def __init__(self, enabled: bool = True):
        # enabled=False（设置里关「内心想法」）：提示词已不要求【想】/【说】格式，
        # 输出即纯正文，裁切器直通，避免把正文当想法缓冲憋流（短回复攒到流结束一次性上屏）。
        self.enabled = enabled
        self.buf = ""
        self.thought = ""
        self._in_thought = True

    def feed(self, chunk: str) -> str:
        """吃一个 chunk，返回应上屏的文本（可能为空）。"""
        if not self.enabled or not self._in_thought:
            return chunk
        self.buf += chunk
        idx = self.buf.find(_SAY_MARK)
        if idx >= 0:
            self.thought = self.buf[:idx].replace(_THINK_MARK, "").strip()
            shown = self.buf[idx + len(_SAY_MARK):]
            self._in_thought = False
            self.buf = ""
            return shown
        if len(self.buf) > 200:  # 模型没守格式：全量放行，不能吞消息
            self._in_thought = False
            out, self.buf = self.buf, ""
            return out
        return ""

    def flush(self) -> str:
        """流结束兜底：剩余缓冲按未守格式放行。"""
        if self._in_thought and self.buf:
            self._in_thought = False
            out, self.buf = self.buf, ""
            return out
        return ""


# 行内表情占位符（她的输出协议解析产物 / 用户正文解析产物，同一格式）
_STK_INLINE_RE = re.compile(r"\[\[stk:/images/stickers/([^\]]+?)\.\w+\]\]")


def _deinline_stickers(text: str) -> str:
    """行内表情占位符 → 协议标记 [表情:名字]（模型视野/重发正文用）。

    占位符里是磁盘路径，进她的上下文或重发链只会是噪声；她认的、也是读得懂的
    是 [表情:名字]（表情清单按名字+解释注入）。`_history_item` 与 resend 共用。
    """
    return _STK_INLINE_RE.sub(r"[表情:\1]", text or "")


def _user_stored_content(text: str, game: bool = False) -> str:
    """用户正文落库前的行内表情解析（2026-10-15 用户定案）。

    用户点表情面板 → 前端把 [表情:名字] 插到光标处（像正常聊天软件那样表情能
    混在文字中间）→ 这里解析成行内占位符 [[stk:<file>]] 落库，前端渲染成跟文字
    混排的小表情（与她的输出协议同款，单一事实来源在 stickers 模块）。

    解析失败绝不拦消息（退回原文）；牌桌上不解析——游戏窗是 Godot 壳，不认占位符。
    """
    if not text or game:
        return text
    try:
        return C.stickers.parse_user_markers(text)
    except Exception as e:  # noqa: BLE001
        logger.warning("Stickers: user marker parse failed, keep raw text: %s", e)
        return text


def _history_item(row: dict) -> dict:
    """历史消息给模型：带图消息只标注事实，不重复传图。"""
    content = row["content"]
    # 行内表情占位符还原成协议标记（避免路径噪声进模型上下文）
    content = _deinline_stickers(content)
    if row.get("asset_ids"):
        try:
            n = len(json.loads(row["asset_ids"]))
        except (ValueError, TypeError):
            n = 1
        prefix = f"[发过{n}张图片] " if n else ""
        content = prefix + content
    item = {"role": row["role"], "content": content}
    if row.get("thought"):
        item["thought"] = row["thought"]
    # 批A2（2026-12-12）：世界书扫描要看「这条是不是语音行、是不是批D 追加的转写行」，
    # 所以把落库形态带出来（prompt_builder 只读 role/content/thought，多余键无害）
    item["content_type"] = row.get("content_type") or "text"
    item["voice_of_message_id"] = row.get("voice_of_message_id")
    return item


def _worldbook_scan(user_msg: str, history: list[dict]) -> str:
    """世界书只扫「本轮用户消息 + 她最近一条可当文本的回复」（2026-12-12 批A2 用户定案）。

    旧口径扫 `history[-5:]`：一个关键词能在后面 5 轮里反复触发旧条目，越聊越跑偏。
    新口径只看最新一对：
    - 本轮用户文本；图片-only（`user_msg` 空）时用最近一条用户文本兜底；
    - 她最近一条 assistant：**跳过**批D 新追加的语音行（`voice_of_message_id` 非空，
      正文是源文字行的转写，重复且不含新词）；老的「就地翻转」语音行
      （`voice_of_message_id` 为 NULL，正文就是她那轮的原话）照旧可作兜底。
    """
    parts: list[str] = []
    text = (user_msg or "").strip()
    if text:
        parts.append(text)
    else:
        for h in reversed(history or []):
            if h.get("role") == "user" and (h.get("content") or "").strip():
                parts.append(h["content"].strip())
                break
    for h in reversed(history or []):
        if h.get("role") != "assistant":
            continue
        if (h.get("content_type") or "text") == "voice" and h.get("voice_of_message_id"):
            continue
        content = (h.get("content") or "").strip()
        if content:
            parts.append(content)
            break
    return "\n".join(parts)
