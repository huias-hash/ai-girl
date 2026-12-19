"""AI 决策层（A 详设 §2.3）：便宜模型判断要不要主动、说什么。

- 程序只校验字段与枚举合法，措辞由 LLM 一次性给出（约束 3：只传事实）。
- 非法 JSON / 超时 → 重试 1 次 → 仍失败返回 None（调用方记 ai_fail 静默跳过，PA-6）。
- confidence < 阈值且非 high 的拦截在 loop 层做（决策层不持有频控状态）。
"""
import asyncio

from core.llm_json import parse_json_block as _parse_json_block
from games.rivalry import INVITE_GAMES  # 邀约桌单源派生（A4，勿在此写死枚举）
import logging

logger = logging.getLogger(__name__)

_TIMEOUT = 20.0

# 枚举保持与 A 详设 §2.3 一致（memory_echo 09-11 增：旧事重提）；share 候选源已实现
# （loop.share_fn，第十一刀主动分享），invite_game 于 09-10 游戏批落地
ACTIONS = {"greet", "comfort", "todo_remind", "share", "thinking_about",
           "invite_game", "ambient", "memory_echo"}

_RESEND_NOTE = ("（上一次的回复没解析出来。这轮只给指定格式的 JSON，"
                "别的都省了。）")

_SCHEMA_HINT = (
    '{"should_act": true/false, '
    '"action": "greet|comfort|todo_remind|thinking_about|ambient|invite_game|memory_echo", '
    '"game": "' + "|".join(INVITE_GAMES) + '", '
    '"content": "她要发给用户的那句话", "reason": "一句话的事实依据", "confidence": 0.0到1.0}'
)
# invite_game 专用：game 字段给出她这局想玩的桌（其他动作可省略）。
# 校验集同单源派生（A4 修复：旧写死三桌，决策模型看不见弹珠/钓鱼——照候选填
# 这类合法桌会在 parse 归空、被当幻觉处理，只能靠 loop 层候选回填救）
_GAMES = frozenset(INVITE_GAMES)


def parse_decision(raw: str) -> dict | None:
    """校验字段与枚举；should_act=false 时 action 可缺省。"""
    data = _parse_json_block(raw)
    if data is None:
        return None
    should = data.get("should_act")
    if isinstance(should, str):
        should = should.strip().lower() == "true"
    if not isinstance(should, bool):
        return None
    action = str(data.get("action") or "").strip().lower()
    if should and action not in ACTIONS:
        return None
    try:
        confidence = float(data.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))
    content = str(data.get("content") or "").strip()[:200]
    reason = str(data.get("reason") or "").strip()[:200]
    # invite_game：她点的桌非法时回退候选里带的桌（parse 层兜底，不废整条决策）
    game = str(data.get("game") or "").strip().lower()
    if game not in _GAMES:
        game = ""  # loop 层会用候选的 game 补上
    return {"should_act": should, "action": action, "content": content,
            "reason": reason, "confidence": confidence, "game": game}


def _build_messages(persona: dict, snapshot: dict, candidates: list[dict]) -> list[dict]:
    name = persona.get("name", "可栗")
    style = persona.get("speaking_style", "") or ""
    system = (
        f"我叫{name}。{(persona.get('personality') or '')}"
        f"{('平时说话：' + style) if style else ''}"
        f"现在你在判断：要不要主动给用户发一条消息。程序已经筛出几个候选时机，"
        f"由你结合事实决定——也可以不动，多数时候这才是正确答案，凑话说反而假。"
        f"动作标注、旁白、'AI'和'模型'这些词都不出现。"
    )
    now_local = snapshot.get("now_local")
    facts = [f"现在时间：{now_local.strftime('%Y-%m-%d %H:%M') if now_local else '未知'}"]
    last_user = snapshot.get("last_user_at")
    facts.append("用户最近一次说话："
                 + (last_user.strftime("%H:%M") if last_user else "今天还没说过话"))
    if snapshot.get("last_proactive_at"):
        facts.append(f"你上一次主动是 {snapshot['last_proactive_at'].strftime('%H:%M')}"
                     f"（主题：{snapshot.get('last_proactive_action') or '未知'}）")
    if snapshot.get("events_recent"):
        lines = [f"- {e['created_at'][:16]} {e['type']} {e['brief']}".rstrip()
                 for e in snapshot["events_recent"]]
        facts.append("最近发生的事（素材，不是话题清单）：\n" + "\n".join(lines))
    if snapshot.get("last_user_text"):
        facts.append(f"用户最近说的：{snapshot['last_user_text'][:60]}")

    cand_lines = []
    for c in candidates:
        cand_lines.append(f"- {c['action']}（{c['urgency']}）"
                          + (f"[想玩的桌：{c['game']}]" if c.get("game") else "")
                          + f":{c['hint']}")
    avoid = snapshot.get("recent_actions") or []
    if avoid:
        cand_lines.append("避免重复主题（最近主动过的）："
                          + "；".join(f"{a['action']}:{(a['content'] or '')[:30]}" for a in avoid))

    user_prompt = (
        "\n".join(facts) + "\n\n候选：\n" + "\n".join(cand_lines)
        + "\n\n只给一个 JSON：\n" + _SCHEMA_HINT
    )
    return [{"role": "system", "content": system},
            {"role": "user", "content": user_prompt}]


async def decide(model_getter, persona: dict, snapshot: dict,
                 candidates: list[dict]) -> dict | None:
    """一次决策：返回 {should_act, action, content, reason, confidence} 或 None（失败静默）。"""
    model = None
    try:
        model = model_getter()
    except Exception:  # noqa: BLE001
        model = None
    if model is None or not candidates:
        return None
    messages = _build_messages(persona, snapshot, candidates)
    for attempt in (1, 2):  # 失败重试 1 次（PA-6）
        try:
            raw = await asyncio.wait_for(model.complete(messages, purpose="主动决策"), _TIMEOUT)
            parsed = parse_decision(raw)
            if parsed is not None:
                return parsed
            logger.warning("Proactive decision unparseable (attempt %d): %r",
                           attempt, (raw or "")[:120])
        except Exception as e:  # noqa: BLE001
            logger.warning("Proactive decision attempt %d failed: %s", attempt, e)
        messages = messages[:-1] + [{"role": "user",
                                     "content": messages[-1]["content"] + "\n" + _RESEND_NOTE}]
    return None


async def todo_text(model_getter, persona: dict, content: str, due_at) -> str:
    """待办提醒的一句话措辞：LLM 生成，任何失败 → 事实模板兜底（她不会漏提醒）。"""
    fallback = f"该提醒你啦：{content}（到时间了）"
    model = None
    try:
        model = model_getter()
    except Exception:  # noqa: BLE001
        model = None
    if model is None:
        return fallback
    name = persona.get("name", "可栗")
    style = persona.get("speaking_style", "") or ""
    prompt = [
        {"role": "system",
         "content": f"我叫{name}。{(persona.get('personality') or '')}"
                    f"{('平时说话：' + style) if style else ''}"
                    "用你的口吻把这件事提醒给用户，一两句话，自然一点，像顺口提的。"
                    "动作标注和'AI'都不出现，只给这句话。"},
        {"role": "user", "content": f"待办事项：{content}\n到期时间：{due_at}"},
    ]
    try:
        text = (await asyncio.wait_for(model.complete(prompt, purpose="主动文案"), 15.0) or "").strip()
        return text[:200] or fallback
    except Exception as e:  # noqa: BLE001
        logger.warning("Todo remind text fallback (%s): %s", content[:30], e)
        return fallback
