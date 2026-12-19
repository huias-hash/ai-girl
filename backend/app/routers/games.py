"""WS 处理器 · 游戏：game_* 全套 + 台词推送/结算上下文助手（自 main.py 迁入）。

职责（需求 06/G0）：对局动作转发 GameService；_game_push_state/_game_push_comment/
_game_push_say 是 GameService 后台任务用的推送回调（绝不阻塞游戏动作路径）。
约束：装配单例一律经 C 访问；主动推送（系统消息/状态/台词）一律经 ws_bus.broadcast
广播到所有活跃连接（主窗+游戏壳按 type 自行路由）；
末尾 game.bind_senders 完成推送回调绑定。
"""
import asyncio
import json
import logging
import random

import agent_tools
from games import commentary, rivalry

from app import composition as C
from app import ws as ws_bus
from app.ws import ws_message, _send, _push_ws

logger = logging.getLogger(__name__)


# ---- 游戏推送：状态变化 + 她的台词 ----
async def _game_push_state():
    """对局状态变化 → 前端牌桌刷新；捎带游戏产生的系统消息（实时进聊天流）。

    广播到所有活跃连接（主窗+游戏壳）：主窗把 chat_system 实时进聊天流，
    游戏壳按 type 收 game_state 刷牌桌；单一"当前连接"假设已废（09-30 广播化）。
    """
    for text in C.game.drain_system_msgs():
        await ws_bus.broadcast({"type": "chat_system", "payload": {"text": text}})
    await ws_bus.broadcast({"type": "game_state", "payload": C.game.state_payload()})


# 结算类台词事件：生成时额外携带"本局对话 + 主程序会话的事件/记忆"作背景
_SETTLE_COMMENT_EVENTS = {
    "player_bust", "settle_win_user", "settle_lose_user",
    "settle_push", "settle_blackjack_user", "dealer_blackjack",
}

# 行动类台词事件：附带本回合审计行的事实细节（反幻觉，用户反馈 2026-08-30）
_FACT_COMMENT_EVENTS = {"play", "skill", "discard", "desperate", "wheel", "hit",
                        "double", "swap", "ult"}


def _round_fact(round_id: int) -> str:
    """从 game_rounds 审计行还原刚发生的事实（"用户打出【轻击】"级别），
    给台词 prompt 当准绳——她手里的牌不再被说成对方打出的牌。"""
    row = C.reader.query_one(
        "SELECT actor, action, params FROM game_rounds WHERE id=?", (round_id,))
    if not row:
        return ""
    actor = {"user": "用户", "her": "她", "dealer": "她", "system": "命运"}.get(
        row["actor"], row["actor"])
    action = row["action"]
    params = {}
    try:
        params = json.loads(row["params"]) if row["params"] else {}
    except (TypeError, ValueError):
        params = {}
    detail = None
    from games.cardbattle import CARD_DEFS, SKILL_DEFS, WHEEL_EVENTS
    if action == "swap":
        # 消除战斗：引擎在 params 里带好了压缩摘要（G4 §7，绝不还原 64 格棋盘）
        waves = params.get("waves")
        detail = f"完成交换消除（{waves} 波）：{params.get('sum', '')}"
    elif action == "ult":
        item = params.get("item")
        detail = (f"兑现能量大招{'【' + str(item) + '】' if item else '（星陨）'}："
                  f"{params.get('sum', '')}")
    elif action in ("play_card", "discard_draw") and params.get("card"):
        dfn = CARD_DEFS.get(params["card"])
        detail = f"打出【{dfn['name']}】" if dfn else f"打出一张牌"
        if action == "discard_draw":
            detail = f"弃掉了【{dfn['name']}】换一张新牌"
        if params.get("cost"):
            detail += f"（耗能 {params['cost']}）"
    elif action == "skill":
        sid = params.get("skill")
        dfn = SKILL_DEFS.get(sid) or ({"name": "背水一战"} if sid == "desperate" else None)
        detail = f"发动技能【{dfn['name']}】" if dfn else "发动了一个技能"
    elif action == "wheel":
        ev = WHEEL_EVENTS.get(params.get("event"))
        detail = f"命运轮盘转出【{ev['name']}】" if ev else "命运轮盘转出了事件"
    elif action == "desperate":
        detail = "发动绝境技【背水一战】"
    elif action == "desperate_tick":
        detail = "绝境反噬自伤 2 HP"
    if not detail:
        return ""
    return f"{actor}{detail}"


async def _game_settle_context(db_id: int) -> str:
    """对局结束的背景材料：本局牌桌对话 + 主窗口最近聊天 + 规则检索的记忆。

    全部是本地即时查询（零 LLM）——台词本体已在后台任务里，材料不能再拖它。
    """
    rows = C.reader.query(
        "SELECT role, content FROM messages WHERE game_session_id=? AND is_deleted=0 "
        "ORDER BY id LIMIT 40", (db_id,))
    who = {"user": "你", "assistant": "她", "system": ""}
    lines = []
    for r in rows:
        w = who.get(r["role"])
        lines.append(r["content"] if not w else f"{w}：{r['content']}")
    parts = []
    if lines:
        parts.append("【这局牌桌上的对话】\n" + "\n".join(lines))
    recent = C.reader.query(
        "SELECT role, content FROM messages WHERE session_id=? AND game_session_id IS NULL "
        "AND is_deleted=0 ORDER BY id DESC LIMIT 6", (C.session_id,))[::-1]
    if recent:
        parts.append("【你们最近在窗口里聊的】\n" + "\n".join(
            ("" if r["role"] != "assistant" else "她：") + r["content"] for r in recent))
    try:
        # 真向量 provider 的 retrieve 是阻塞 HTTP，必须丢线程池（同 chat_pipeline 口径），
        # 否则每次结算卡住事件循环数秒，聊天/其他对局全部顿住
        injection = await asyncio.to_thread(C.memory.build_injection, "这局游戏结束了")
    except Exception as e:  # noqa: BLE001
        logger.warning("game settle memory injection failed: %s", e)
        injection = ""
    if injection:
        parts.append("【她还记着的事】\n" + str(injection)[:500])
    return "\n\n".join(p for p in parts if p.strip())


# 放弃局台词的桌种线索（A6 游戏修复批 2026-10-04）：h_game_abandon 在清盘前捕获
# 请求里的 game 字段，_game_push_comment 在 engine 不在场时消费。service.abandon
# 先置 _engine=None 再 spawn 台词（games/service.py abandon），台词任务晚于请求
# 到达——请求字段是 router 内不查库的唯一线索；取不到则场景串落中性兜底。
_abandon_game_hint: str = ""


def _comment_scene(engine, game_hint: str = "") -> str:
    """台词场景串：engine 在场按桌种给话术锚点；engine 不在场绝不猜桌。

    旧三目把 engine is None 当 21点 同义词，而 abandon 恒先清引擎再 spawn 台词
    （games/service.py abandon）——卡战/钓鱼放弃局的台词 prompt 场景恒是
    「正在和用户玩21点（你是庄家）」，蹦做庄话术。改：engine 不在场（放弃/
    崩溃恢复清盘后）按 abandon 请求 game 字段映射中文名（rivalry.GAME_NAMES
    单源），取不到落中性「正在和用户玩游戏」。
    """
    if engine is None:
        name = rivalry.GAME_NAMES.get(rivalry.normalize_game(game_hint), "")
        return f"正在和用户玩{name}" if name else "正在和用户玩游戏"
    if engine.game_type == "blackjack":
        return "正在和用户玩21点（你是庄家）"
    return f"正在和用户玩{getattr(engine, 'display_name', '游戏')}对决"


async def _game_push_comment(event: str, db_id: int | None, round_id: int | None):
    """她的话：GameService 的后台任务里调用（绝不阻塞游戏动作路径）。

    模型生成，失败回退台词池；返回空（她选择不说话）则整句跳过。
    入库挂【创建时刻】的 game_session_id/round_id，迟到台词不会挂错局。
    WS 断开期间照常生成并落库（记录抽屉可回看），只是不推实时气泡。
    fact = 本回合审计行的动作细节（反幻觉：述评以刚发生的事实为准，G2 反馈）。
    """
    global _abandon_game_hint
    extra = ""
    if event in _SETTLE_COMMENT_EVENTS and db_id:
        try:
            extra = await _game_settle_context(db_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("settle context build failed: %s", e)
    fact = ""
    if round_id and event in _FACT_COMMENT_EVENTS:
        try:
            fact = _round_fact(round_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("round fact build failed: %s", e)
    engine = getattr(C.game, "_engine", None)
    scene = _comment_scene(engine, _abandon_game_hint)
    if engine is None:
        # 消费一次：线索只服务 engine 不在场的台词（放弃/恢复清盘），用完即清
        _abandon_game_hint = ""
    text = await commentary.get_comment(
        C.game.model_getter, C.persona.get(), C.game.battle_state_text(), event,
        extra=extra, scene=scene, fact=fact, recent=C.game.recent_chat_text(),
        mood=C.game._mood_text(), rivalry=C.game._rivalry_text(),
        trash_talk=str(C.config.get("game.trash_talk_level", "moderate")),
        ctx={"session_id": db_id, "round_id": round_id})
    if not text:
        return
    await C.store.insert_message_async("assistant", text, game_session_id=db_id,
                                       game_round_id=round_id)
    await ws_bus.broadcast({"type": "game_comment",
                            "payload": {"text": text, "event": event}})


async def _game_push_say(text: str | None, db_id: int | None, round_id: int | None):
    """她的决策随口话直推（B2 2026-10-04）：GameService._dealer_loop 的后台任务调用。

    决策协议的 comment 是自由文本台词（G 详设 §2.4「决策+随口一句一次调用」/
    G2 §6.1「comment 是自由文本，不走阶梯」），原文即台词——不经事件名查询
    （不进 get_comment，该路径零二次 LLM），直接落库（挂创建时刻的
    game_session_id/round_id，迟到台词不挂错局）+ 广播 game_comment。
    payload 必填键 text/event 照 protocol.js 登记契约带上（event=None=无引擎事件）；
    source="decide" 为可选新增字段——壳端只读 text（blackjack.gd _on_comment 等），
    check() 只校验必填键，旧前端零改动兼容。text 空=她沉默，整句跳过。
    """
    text = (text or "").strip()
    if not text:
        return
    await C.store.insert_message_async("assistant", text, game_session_id=db_id,
                                       game_round_id=round_id)
    await ws_bus.broadcast({"type": "game_comment",
                            "payload": {"text": text, "event": None,
                                        "source": "decide"}})


# ---- 游戏（规则在 games/ 引擎，调度在 GameService） ----
@ws_message("game_start")
async def h_game_start(ws, payload):
    snap = await C.game.start(
        payload.get("game_type") or "blackjack", payload.get("params") or None)
    await ws.send_json(_send("game_state", snap))
    # 开新局隐含"已离开上一局视图"：牌桌对话攒够阈值则后台压成事件（fire-and-forget）
    from app import tasks
    tasks.spawn(C.game.maybe_summarize_game_chat(), "game_chat_summary_start")


@ws_message("game_exit")
async def h_game_exit(ws, payload):
    """退出游戏视图（不结束对局）：牌桌对话攒够阈值 token 则后台压成事件。"""
    from app import tasks
    tasks.spawn(C.game.maybe_summarize_game_chat(), "game_chat_summary_exit")


@ws_message("game_setup")
async def h_game_setup(ws, payload):
    await ws.send_json(_send("game_state", await C.game.setup(payload or {})))


@ws_message("game_bet")
async def h_game_bet(ws, payload):
    await C.game.bet(payload.get("amount"))


@ws_message("game_action")
async def h_game_action(ws, payload):
    await C.game.action(payload.get("action", ""), payload.get("params") or {})


@ws_message("get_game_state")
async def h_get_game_state(ws, payload):
    await ws.send_json(_send("game_state", C.game.state_payload()))


@ws_message("game_abandon")
async def h_game_abandon(ws, payload):
    """放弃对局（退款≠认输）：先捕获请求 game 字段给放弃台词当场景线索（A6，
    _comment_scene——service.abandon 会先清引擎再 spawn 台词），再转发 abandon。"""
    global _abandon_game_hint
    _abandon_game_hint = rivalry.normalize_game(payload.get("game"))
    await ws.send_json(_send("game_state", await C.game.abandon()))


@ws_message("game_messages")
async def h_game_messages(ws, payload):
    """本局对话记录（G0 §2.6）：按 game_session_id 查 messages，倒序分页。

    与主聊天互不可见：只查挂了该 game_session_id 的行（06 6.7 会话隔离）。
    """
    gid = payload.get("game_session_id")
    before_id = payload.get("before_id")
    try:
        limit = max(1, min(int(payload.get("limit", 20) or 20), 50))
    except (TypeError, ValueError):
        limit = 20
    if not gid:
        await ws.send_json(_send("game_messages", {"messages": [], "has_more": False}))
        return
    rows = C.reader.query(
        "SELECT id, role, content, timestamp FROM messages "
        "WHERE game_session_id=? AND is_deleted=0 AND (? IS NULL OR id < ?) "
        "ORDER BY id DESC LIMIT ?",
        (gid, before_id, before_id, limit + 1))
    has_more = len(rows) > limit
    sender = {"user": "me", "assistant": "her", "system": "system"}
    msgs = [{"id": r["id"], "sender": sender.get(r["role"], r["role"]),
             "content": r["content"], "created_at": r["timestamp"]}
            for r in rows[:limit]]
    await ws.send_json(_send("game_messages",
                             {"messages": msgs, "has_more": has_more}))


# ---- 她主动邀约的用户回应（2026-09-10 游戏批）----
# 零 LLM：点按钮的人就在聊天窗口，固定兜底池即时回（口吻中性微傲娇，
# 人设化措辞由聊天层承担）；接受 → 情绪联动 + open_game 广播（Electron 开游戏窗）。
_INVITE_ACCEPT_POOL = [
    "耶，你答应了！坐好坐好，我这就去拿牌——",
    "嘿嘿，就等你这句话了。开局吧，输了别哭哦。",
    "好啊好啊！今天可说好了，我要赢回来的。",
]
_INVITE_DECLINE_POOL = [
    "哼，好吧。下次再约你，你可别嫌我烦。",
    "哦……那下次一定啊，说好了。",
    "切，怕了是吧？那就先记在这局账上。",
]


def _pool_line(pool: list[str]) -> str:
    return random.choice(pool)


@ws_message("invite_accept")
async def h_invite_accept(ws, payload):
    """接受她的邀约：情绪联动（开心↑想你↓爱玩↑）+ 回一句 + 开对应游戏窗。"""
    game = rivalry.normalize_game(payload.get("game")) or "blackjack"
    # 批C：她工具发起的邀约已获回应 → 清 pending，允许下一轮邀约
    agent_tools.clear_invite_pending()
    # P1：async 内禁止同步 writer.execute 堵 loop，情绪后台落库（单事务不变）
    try:
        from app import tasks as _tasks

        async def _emotion():
            try:
                await asyncio.to_thread(C.emotion.apply_event, "invite_accept")
            except Exception as e:  # noqa: BLE001
                logger.warning("invite_accept emotion failed: %s", e)

        _tasks.spawn(_emotion(), "invite_accept_emotion")
    except Exception as e:  # noqa: BLE001
        logger.warning("invite_accept emotion spawn failed: %s", e)
    text = _pool_line(_INVITE_ACCEPT_POOL)
    mid = await C.store.insert_message_async("assistant", text)
    await _push_ws("proactive_message", {"message_id": mid, "content": text,
                                         "action": "invite_accept", "urgency": "low"})
    await _push_ws("open_game", {"game": game})


@ws_message("invite_decline")
async def h_invite_decline(ws, payload):
    """婉拒她的邀约：轻微失落（想你微涨），回一句不粘人的话，不开窗。"""
    # 批C：她工具发起的邀约已获回应（婉拒也算）→ 清 pending，允许下一轮邀约
    agent_tools.clear_invite_pending()
    # P1：同上，情绪后台落库
    try:
        from app import tasks as _tasks

        async def _emotion():
            try:
                await asyncio.to_thread(C.emotion.apply_event, "invite_decline")
            except Exception as e:  # noqa: BLE001
                logger.warning("invite_decline emotion failed: %s", e)

        _tasks.spawn(_emotion(), "invite_decline_emotion")
    except Exception as e:  # noqa: BLE001
        logger.warning("invite_decline emotion spawn failed: %s", e)
    text = _pool_line(_INVITE_DECLINE_POOL)
    mid = await C.store.insert_message_async("assistant", text)
    await _push_ws("proactive_message", {"message_id": mid, "content": text,
                                         "action": "invite_decline", "urgency": "low"})


C.game.bind_senders(_game_push_state, _game_push_comment, _game_push_say)
