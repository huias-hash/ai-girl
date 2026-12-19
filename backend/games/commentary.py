"""她的话：游戏解说/吐槽/结算台词（需求 6.1 / G 详设 §2.4）。

- 台词内容一律由聊天模型依据人设生成（只传事实，不硬拼台词）。
- 模型失败/超时 → 回退台词池抽一条，保证她不静默（G 详设"说话路径"兜底）。
- trash_talk_level 只影响 Prompt 措辞指令，不是模型参数（需求 6.1）。
"""
import asyncio
import json
import logging
import random

import httpx

from core.llm_json import parse_json_block as _parse_json_block
from models.base import ProviderHTTPError

logger = logging.getLogger(__name__)

# （入账说明）游戏 LLM 调用的 token 记账已统一走 models.base 监听者
# （composition._llm_usage_accounting，2026-09-10 体检定案），本模块不再自带 recorder。

# 提示词快照落盘（2026-09-25 模型请求面板·对局复盘）：游戏用途的每次调用
# 收进 llm_prompt_log，"她当时看到了什么"事后可回查；单条 content 超 8000 字
# 截断防病态行。失败/解析炸的调用也落；任何写库异常只告警，绝不影响对局。
_PROMPT_MSG_CAP = 8000


async def _log_prompt(purpose: str, model, messages: list, *, reply: str = "",
                error: BaseException | None = None, ctx: dict | None = None) -> None:
    try:
        from models.base import _sanitize_for_view
        from app import composition as C
        safe = _sanitize_for_view(list(messages or []))
        input_chars = 0
        for m in safe:
            if isinstance(m, dict) and isinstance(m.get("content"), str):
                input_chars += len(m["content"])
                if len(m["content"]) > _PROMPT_MSG_CAP:
                    m["content"] = m["content"][:_PROMPT_MSG_CAP] + "…[截断]"
        await C.store.insert_prompt_log_async(
            purpose=purpose, model=getattr(model, "model_name", "") or "",
            ok=error is None, error=(str(error)[:200] if error is not None else None),
            reply_chars=len(reply or ""), input_chars=input_chars,
            messages_json=json.dumps(safe, ensure_ascii=False),
            session_id=(ctx or {}).get("session_id"),
            round_id=(ctx or {}).get("round_id"))
    except Exception:  # noqa: BLE001
        logger.warning("llm_prompt_log write failed", exc_info=True)

# 模型失败时的台词池兜底（按事件分组）
FALLBACK_LINES = {
    "start": ["来咯，这把我们玩点大的？", "洗牌洗好了，可别输哭了哦~", "坐好啊，开始了。"],
    "deal": ["牌发好了，看你运气。", "嗯…你这牌有点意思。"],
    "hit": ["还要？胆子不小。", "行，胆大。", "再拿一张？行吧。"],
    "stand": ["不拿了？行，那我来了。", "就此收手？聪明。", "好，到我了。"],
    "double": ["双倍？！有点东西。", "豁出去了啊，我喜欢。"],
    "player_bust": ["哎呀，爆了。", "这可不能怪我，牌是你自己要的。"],
    "dealer_turn": ["看我的。", "到我出手了。"],
    "dealer_hit": ["再一张…", "我的回合，看好了。", "嗯…再来一张。", "别急，马上就好。"],
    "settle_win_user": ["行吧，这局算你赢。", "哼，运气好罢了。", "拿去拿去~"],
    "settle_lose_user": ["嘿嘿，钱拿来~", "就这？再来啊。", "谢谢老板。"],
    "settle_push": ["平局，本金还你。", "打平了，没意思。"],
    "settle_blackjack_user": ["黑杰克？！行啊你。", "哇，这都被你摸到了。"],
    "dealer_blackjack": ["黑杰克~ 别哭。", "抱歉啦，天生好牌。"],
    "abandon": ["啊？不玩了？那把押金还你。", "行吧，退你钱，下次玩到底哦。"],
    # 卡牌战斗（G2）：用户行动的反应池
    "play": ["哦？这牌有点意思。", "就这？", "看到了看到了。", "你会的就这招吗？"],
    "skill": ["开始赌了？我喜欢。", "哟，来真的。", "技能都掏出来了啊。"],
    "discard": ["弃了换新？随你。", "旧的不去新的不来~"],
    "wheel": ["命运轮盘转起来了——", "听天由命吧！"],
    "desperate": ["背水一战？！有胆量。", "哦？要拼了是吗。"],
    # ---- 消除战斗（G4）----
    "bet": ["消除战斗是吧，看谁先手狠。", "棋盘我可不帮你哦。", "来吧，让我看看你怎么连。"],
    "swap": ["换得好啊。", "哼，看你能不能连起来。", "这一手不错嘛。", "哦？连锁了。"],
    "ult": ["能量满了？来吧，让我看看。", "大招都掏出来了？！"],
    "rage": ["……我认真了哦。", "你把我惹毛了！", "这下可别怪我手下无情。"],
    "event": ["变数来了——", "随机事件！棋盘要出事了。"],
    "shuffle": ["洗牌咯，命运重新洗一遍。"],
    # ---- 赛后闲聊（2026-09-10 游戏批）：对局结束一分钟后她在主窗口的复盘 ----
    "after_settle": ["话说刚才那把……算了，下把你可没这运气。",
                     "还在想刚才那局，啧。",
                     "刚才打得还行嘛，我就随便夸夸。"],
    # ---- 她请自己（彩头赢了去小卖部消费）----
    "treat": ["赢来的钱花得就是开心~ 这是我应得的。",
              "拿你的金币给自己买了点好的，谢啦。",
              "小赚一笔，必须犒劳一下自己嘛。"],
    # ---- 弹珠台对决（G5）----
    "pachinko:peg": ["钉子摆好了，有本事绕过去啊。",
                     "看好了，这排钉子专治花里胡哨。",
                     "摆好了~ 让我看看你怎么落。"],
    "pachinko:chain": ["连锁？！你什么时候藏的这手！", "喂，串一起了算你狠……"],
    "pachinko:counter": ["超我这么多？！你、你作弊了吧！", "这把算你狠……",
                         "反杀了是吧？我记住了。"],
    "pachinko:settle": ["五把打完，愿赌服输~", "这就是弹珠台的残酷，懂？",
                        "下回再来，我不信赢不了你。"],
    # ---- 钓鱼对决（G6 §5.2）----
    "fishing:cast": ["我抛竿啦——今天的手感不错哦。", "这片水域我预定了，别跟我抢。",
                     "第一竿就给你上强度，看好了。"],
    "fishing:tease": ["空竿？噗——你的鱼饵是装饰品吗。", "啧啧，鱼都替你着急。",
                      "没事，鱼又不跑……啊，它真跑了。"],
    "fishing:big": ["哇——好大一条！湖里什么时候藏了这种怪物！",
                    "这体型！你、你是认真的吗！"],
    "fishing:wish_user": ["你居然把心愿鱼钓走了？！那是我的……哼，算你厉害。",
                          "心愿鱼都向着你？！我不服，再来！"],
    "fishing:wish_her": ["看！心愿鱼归我啦~ 这就是实力，学着点。",
                         "心愿鱼到手，今天运气都站在我这边哦。"],
    "fishing:settle": ["钓场见真章，愿赌服输~", "湖边风吹得刚刚好，再来一局？"],
    # ---- 骰子对决（G7 §4.3）----
    "dice:roll": ["红骰亮了，这回合的行动力就摆在台面上，自己掂量。",
                  "看到点数差了？够不够压住我，就看你怎么摆。",
                  "行动点有限哦，白骰怎么分，可得想清楚。",
                  "这手行动力不算赖吧？来，接着摆你的。"],
    "dice:ready": ["都摆好了？那翻开吧，我可不会手下留情。",
                   "就绪了哦——暗牌对暗牌，这一把赌的是判断。",
                   "行，我这边摆完了，亮出来对一对。",
                   "准备好了吗？翻开之前，可不许反悔了。"],
    "dice:reveal": ["翻开了！这回合的净差你自己看清楚。",
                    "一翻一瞪眼，攻防控术对完，中线往哪边跑一目了然。",
                    "这波对冲够狠，几步路直接拉开了。",
                    "看清了？我的摆法不是随便放的。"],
    "dice:flip": ["哟，拨骰都用上了？这颗改得够大胆。",
                  "重投还是翻转，这一手挺敢赌啊。",
                  "拨骰整局就三颗，省着点用哦。",
                  "变数来了——这颗白骰被拨过，翻出来再算。"],
    "dice:edge": ["中线都快压到一头了？别急，还有得翻。",
                  "离端点就剩两步，这把谁先扛不住可不好说。",
                  "被推到家门口了……我不会让你再进一步的。",
                  "端点在望，谁先慌谁就输。"],
    "dice:settle": ["一局打完，愿赌服输，下把再来。",
                    "中线见真章，这把的账就算清了。",
                    "骰子落定，输赢都在这一回合了。",
                    "还想再来一局？我随时奉陪。"],
}

_TRASH_TALK = {
    # 嘴臭等级只是"上限参考"（用户定案 2026-08-30：人设永远最高优先）
    "mild": "输赢情绪照常表达，但浓度克制、点到为止。",
    "moderate": "允许带点小得意和小吐槽的竞争感，浓度以不违背你的人设为限。",
    "savage": "垃圾话可以浓度高些（赢了使劲嘚瑟、输了放狠话），分寸还在人设里，骂人不算本事。",
}
_PERSONA_FIRST = (
    "【最高优先级】按你的人设说话和行动：嘴臭等级只是上限参考，不是非完成不可的任务。"
    "设定温柔体贴，赢了就温柔地替他高兴，输了也用你的方式表达不服或大方；"
    "人设本身带刺时才放开了损。人设是根，吐槽只是枝叶，别为了俏皮话把根换了。"
)


def _persona_block(persona: dict) -> str:
    """全量角色卡（2026-09-10 用户定案：游戏里只发"性格+说话方式"两个字段
    曾导致 OOC——现在与聊天角色段同字段全发：年龄/性格/说话方式/关系/背景/
    喜欢/讨厌/对话示例。缺字段的旧卡自动跳过对应行。"""
    def _join(v) -> str:
        if isinstance(v, (list, tuple)):
            return "、".join(str(x).strip() for x in v if str(x).strip())
        return str(v or "").strip()

    lines = [f"我叫{persona.get('name', '可栗')}。"]
    if _join(persona.get("age")):
        lines.append(f"年龄：{_join(persona.get('age'))}")
    if _join(persona.get("personality")):
        lines.append(f"我这个人：{_join(persona.get('personality'))}")
    style = _join(persona.get("speaking_style") or persona.get("speak_style"))
    if style:
        lines.append(f"平时说话：{style}")
    if _join(persona.get("relationship")):
        lines.append(f"我和他的关系：{_join(persona.get('relationship'))}")
    if _join(persona.get("background")):
        lines.append(f"我的来历：{_join(persona.get('background'))}")
    if _join(persona.get("likes")):
        lines.append(f"我喜欢：{_join(persona.get('likes'))}")
    if _join(persona.get("dislikes")):
        lines.append(f"我讨厌：{_join(persona.get('dislikes'))}")
    examples = _join(persona.get("examples"))
    if examples:
        lines.append("对话示例（学这种说话的感觉，不要照抄内容，也不要提起示例）：\n" + examples)
    return "\n".join(lines)


def event_of(kind: str) -> str:
    """把游戏事件映射到台词池 key。"""
    return kind


async def get_comment(model_getter, persona: dict, state_text: str,
                      event: str, extra: str = "",
                      trash_talk: str = "moderate", timeout: float = 12.0,
                      scene: str = "正在和用户玩21点（你是庄家）",
                      fact: str = "", recent: str = "",
                      mood: str = "", rivalry: str = "",
                      ctx: dict | None = None) -> str:
    """按事件生成一句她的话。任何失败 → 台词池兜底，绝不阻塞游戏。

    model_getter: () -> BaseChatModel|None，取当前聊天模型（可为 None → 兜底）。
    event 必须是台词事件名（_EVENT_DESC / FALLBACK_LINES 的键，引擎 effects 产出）：
    未知名会被原样塞进「刚刚发生：…」prompt 且失败兜底落 deal 池——决策协议返回的
    自由文本 comment 绝不从这条路走，它经 GameService._spawn_say 直推上屏
    （B2 2026-10-04，零二次 LLM）。
    fact: 刚刚发生的事实细节（反幻觉：述评以此为准确，用户反馈 2026-08-30）。
    mood/rivalry: 情绪→打风块 / 战绩块（2026-09-10 游戏批，变化块放尾部保缓存）。
    ctx: {session_id, round_id} 提示词落盘的对局链路（可空：赛后收尾等无对局调用）。
    """
    model = None
    try:
        model = model_getter()
    except Exception:  # noqa: BLE001
        model = None
    if model is None:
        return _fallback(event)

    name = persona.get("name", "可栗")
    persona_prompt = (
        f"{_persona_block(persona)}\n【场景】{scene}\n"
        f"{_PERSONA_FIRST}"
        f"{_TRASH_TALK.get(trash_talk, _TRASH_TALK['moderate'])}"
    )
    user_prompt = ""
    if state_text:
        user_prompt += f"当前局面：{state_text}\n"
    if recent:
        user_prompt += (f"这局到目前为止的对话（顺着接话就行）：\n{recent}\n")
    user_prompt += f"刚刚发生：{_EVENT_DESC.get(event, event)}\n"
    if event in _SETTLE_STANCE:
        user_prompt += f"胜负已定，台词照这个立场说：{_SETTLE_STANCE[event]}\n"
    if fact:
        user_prompt += f"刚刚发生的事实细节（述评以此为准确，不要虚构别的事件）：{fact}\n"
    if rivalry:
        user_prompt += rivalry + "\n"
    if mood:
        user_prompt += mood + "\n"
    if extra:
        user_prompt += (
            "背景材料（可以自然接住里面的具体内容——这局你们聊过的话、你们最近聊的事、"
            "她还记着的事——像真人一样有来有回）：\n"
            f"{extra}\n"
        )
    user_prompt += (
        "用她的口吻说话：口语、长短随性，通常一句，最多两句。"
        "动作标注、旁白、括号、'AI'和'模型'这些词都不出现。"
        "说不说也由你：刚说过、场面平淡，没话想说就回 NO_TALK，凑话反而假。"
    )
    msgs = [
        {"role": "system", "content": persona_prompt},
        {"role": "user", "content": user_prompt},
    ]
    try:
        raw = await asyncio.wait_for(
            model.complete(msgs, purpose="游戏台词"), timeout)
        await _log_prompt("游戏台词", model, msgs, reply=raw or "", ctx=ctx)
        text = (raw or "").strip()
        if text:
            if text.upper().strip("！!。 ") == "NO_TALK":
                return ""   # 她选择沉默：合法输出，调用方跳过
            return text[:200]
    except Exception as e:  # noqa: BLE001
        await _log_prompt("游戏台词", model, msgs, error=e, ctx=ctx)
        logger.warning("Game comment fallback (%s): %s", event, e)
    return _fallback(event)


_EVENT_DESC = {
    "start": "刚开局，用户下好了注，牌已发出",
    "deal": "刚把牌发给双方",
    "hit": "用户选择要牌",
    "stand": "用户选择停牌",
    "double": "用户选择双倍下注",
    "player_bust": "用户要牌爆掉了（超过21点）",
    "dealer_turn": "轮到庄家（你）要牌",
    "dealer_hit": "你（庄家）刚抽了一张牌，还没到结算",
    "settle_win_user": "结算：用户赢了",
    "settle_lose_user": "结算：用户输了",
    "settle_push": "结算：平局，退还押注",
    "settle_blackjack_user": "结算：用户拿到黑杰克，1.5倍赔付",
    "dealer_blackjack": "结算：你的起手是黑杰克，用户直接输",
    "abandon": "用户中途放弃了对局（押注已退还）",
    "play": "用户刚打出一张牌",
    "skill": "用户刚使用了一个技能",
    "discard": "用户弃了一张牌换新的",
    "wheel": "命运轮盘刚转出了公共事件",
    "desperate": "用户发动了绝境技「背水一战」",
    # ---- 消除战斗（G4）----
    "bet": "消除战斗开局，用户下好了彩头",
    "swap": "用户刚完成了一次交换消除",
    "ult": "用户兑现了攒满的能量（道具或星陨）",
    "rage": "她被用户的攻势激怒，进入狂暴状态（伤害提升）",
    "event": "随机事件触发了（环境效果/道具掉落/棋盘洗牌）",
    "shuffle": "棋盘被随机事件重新洗牌",
    "enemy": "她刚执行了自己的回合行动",
    "after_settle": "对局已经结束一两分钟了，你在主聊天窗口想起这局，想主动说两句",
    "treat": "你刚赢了这局的押注彩头，正拿零花钱给自己买点小东西犒劳自己",
    # ---- 弹珠台对决（G5）----
    "pachinko:peg": "你刚把挑好的障碍钉摆上了板面（每把开局）",
    "pachinko:chain": "用户的机关触发连锁引爆（本把连锁系数≥1.4）",
    "pachinko:counter": "用户单把得分超过目标线 50%，被反杀了",
    "pachinko:settle": "五把打完，弹珠台对决结算",
    # ---- 钓鱼对决（G6 §5.2）----
    "fishing:cast": "你刚选好钓区抛竿（每回合开始）",
    "fishing:tease": "用户这竿空了（抢跳/忍错假咬/错失真咬窗）",
    "fishing:big": "有人的大物（体型档 L/XL）入护了",
    "fishing:wish_user": "用户把你点名的心愿鱼钓走了（他这条分数翻倍）",
    "fishing:wish_her": "你自己把心愿鱼钓了上来（你这条分数翻倍）",
    "fishing:settle": "五回合打完，钓鱼对决结算",
    # ---- 骰子对决（G7 §4.3）----
    "dice:roll": "本回合双方红骰刚亮出（行动力公开，白骰仍暗摆）",
    "dice:ready": "双方都已就绪，即将同时翻开白骰",
    "dice:reveal": "双方白骰翻开、本回合结算刚完成（攻/防/术对冲后推线）",
    "dice:flip": "有人在暗摆阶段用了拨骰（重投或翻转一颗自己的白骰）",
    "dice:edge": "中线标记逼近某一方端点（距端点 ≤2 格，再推就输）",
    "dice:settle": "骰子对决终局结算",
}

# B3（2026-09-09 实测修复）：结算类台词的立场硬约束——模型此前拿到"用户赢了"
# 的事实仍会编出胜负错位的嘲讽（用户赢了她却说"赢了吧？撑不到最后"）。
_SETTLE_STANCE = {
    "settle_win_user": "本局用户赢了，是既定结果。你的台词只能是败者/被赢一方的反应："
                       "不服、嘴硬、撒娇耍赖、放狠话约下一把都行，说出口的话得和结果对得上，不能表现出"
                       "暗示你赢了或用户输了的话。",
    "settle_lose_user": "本局用户输了，是既定结果。你的台词是赢家姿态：得意、调侃、"
                        "收钱都要有，但不能否认用户输了这一局。",
    "settle_push": "本局平局，是既定结果。台词围绕'没分胜负/白忙一场'展开。",
    "settle_blackjack_user": "用户拿到黑杰克直接赢下，是既定结果。台词是面对黑杰克的反应。",
    "dealer_blackjack": "你的起手就是黑杰克、用户直接输，是既定结果。台词是赢家姿态。",
}


def _fallback(event: str) -> str:
    pool = FALLBACK_LINES.get(event) or FALLBACK_LINES["deal"]
    return random.choice(pool)


# ============================================================
# 她的决策（G2 §4/§6）：由"她"判断，程序只校验合法性。
# 格式出错修复阶梯（用户定案，2026-08-30）：
#   L0 宽松解析 → L1 修复 agent（可开关） → L2 重发（次数可配） → L3 返回 None
#   （service 据此走引擎规则兜底并标 fallback）。任何一级都绝不阻塞游戏。
#   批2（2026-10-01）补传输型分支：首调即超时/网络错 → 跳过 L1 直接 L2
#   原样重发 → 仍败 L3；HTTP 状态错不算传输型，保持 raise 路径。
# ============================================================
_DECISION_TIMEOUT = 12.0     # 决策/重发单次超时
_REPAIR_TIMEOUT = 8.0        # 修复 agent 超时
_NO_TALK_MARK = "NO_TALK"

_REPAIR_SYSTEM = (
    "你是 JSON 修复器。用户给你一段本应输出为单个 JSON 对象的文本（可能是模型原始回复）。"
    "把它修复/整理成符合给定格式的 JSON 对象，只输出 JSON 本身："
    "不要解释、不要代码块围栏、不要编造文本里没有依据的新选择。"
)
_RESEND_NOTE = ("（系统提示：你上一次的回复无法解析。请严格只输出指定格式的 JSON，"
                "不要任何其他文字。）")


def _get_model(model_getter):
    try:
        return model_getter()
    except Exception:  # noqa: BLE001
        return None


def _persona_prompt(persona: dict, scene: str) -> str:
    return f"{_persona_block(persona)}\n【场景】{scene}\n{_PERSONA_FIRST}"


def _comment_of(data: dict) -> str | None:
    text = str(data.get("comment", "") or "").strip()
    if not text or text.upper().strip("！!。 ") == _NO_TALK_MARK:
        return None
    return text[:120]


def _parse_binary(raw: str):
    """21点：{"action":"hit|stand","comment":"…"} → (decision, comment) | None。"""
    data = _parse_json_block(raw)
    if data is None:
        return None
    action = str(data.get("action", "")).strip().lower()
    if action not in ("hit", "stand"):
        return None
    return {"action": action}, _comment_of(data)


def _parse_cardbattle(raw: str):
    """卡战：{"action":"play_card|discard_draw|end_turn","card":int|null,
    "extra_cards":[int...],"skill":null|roulette|allin|desperate|reroll,
    "fuse":int|null,"comment":"…"}。
    格式层宽容（数字字符串接受），规则层（下标范围/能量/次数）由引擎校验。"""
    data = _parse_json_block(raw)
    if data is None:
        return None
    action = str(data.get("action", "")).strip().lower()
    if action not in ("play_card", "discard_draw", "end_turn"):
        return None

    def _to_int(v):
        if isinstance(v, bool):
            return None
        if isinstance(v, str) and v.strip().lstrip("-").isdigit():
            v = int(v.strip())
        return v if isinstance(v, int) else None

    card = data.get("card")
    if action in ("play_card", "discard_draw"):
        card = _to_int(card)
        if card is None:
            return None
    else:
        card = None
    fuse = _to_int(data.get("fuse"))
    extras = data.get("extra_cards")
    if extras in (None, ""):
        extras = []
    elif isinstance(extras, list):
        clean = []
        for e in extras:
            if isinstance(e, bool):
                return None
            if isinstance(e, str) and e.strip().lstrip("-").isdigit():
                e = int(e.strip())
            if not isinstance(e, int):
                return None
            clean.append(e)
        extras = clean
    else:
        return None
    skill = data.get("skill")
    if skill is not None:
        skill = str(skill).strip().lower() or None
        if skill not in ("roulette", "allin", "desperate", "reroll"):
            return None
    comment = str(data.get("comment", "") or "").strip()
    if comment.upper().strip("！!。 ") == _NO_TALK_MARK:
        comment = ""
    return ({"action": action, "card": card, "extra_cards": extras,
             "skill": skill, "fuse": fuse},
            (comment[:120] or None))


_DECIDERS = {
    "binary": _parse_binary,
    "cardbattle": _parse_cardbattle,
}


def _recent_block(recent: str) -> str:
    """本局对话近况块（2026-09-10 用户定案：最近 5 条，决策/台词都接上下文）。"""
    if not (recent or "").strip():
        return ""
    return f"这局到目前为止的对话（顺着参考，别让它替你拿主意）：\n{recent}\n"


def _ctx_block(mood: str, rivalry: str) -> str:
    """战绩/情绪块（2026-09-10 游戏批）：决策提示词尾部的变化块，保前缀缓存。"""
    out = ""
    if rivalry:
        out += rivalry + "\n"
    if mood:
        out += mood + "\n"
    return out


def _binary_prompts(persona: dict, state_text: str, trash_talk: str, recent: str = "",
                    mood: str = "", rivalry: str = ""):
    persona_prompt = (
        _persona_prompt(persona, "正在当庄家和用户玩21点")
        + _TRASH_TALK.get(trash_talk, _TRASH_TALK["moderate"])
    )
    user_prompt = (
        f"当前公开牌面：{state_text}\n"
        + _recent_block(recent)
        + _ctx_block(mood, rivalry)
        + "轮到你决定：要牌（hit）还是停牌（stand）。按你的性格来——可以稳，"
        "也可以赌一把，但只有这两个选择，且必须做出选择。\n"
        "可以顺口说一句短吐槽（也可以留空不说话）。\n"
        '只回复一个 JSON：{"action":"hit","comment":"…"} 或 {"action":"stand","comment":""}'
    )
    return persona_prompt, user_prompt


# L1 修复 agent 的目标格式提示（B1，2026-10-04）：以 _parse_binary 实际接受集为准
# （action ∈ hit/stand，comment 可空/NO_TALK）——旧三元把 binary 也塞 _CARD_FORMAT，
# 修复 agent 被引导按卡战六字段修 21点决策，修复大概率无效直接掉 L3 规则兜底。
_BINARY_FORMAT = (
    '只给一个 JSON：\n'
    '{"action":"hit","comment":"…"} 或 {"action":"stand","comment":"…"}\n'
    "action 只有 hit（要牌）或 stand（停牌）两个取值，必须二选一。\n"
    "comment 是顺口说的短吐槽，可留空或填 NO_TALK 表示沉默。"
)


_CARD_FORMAT = (
    '只给一个 JSON：\n'
    '{"action":"play_card","card":<要打出的手牌下标>,"extra_cards":[<还想再出的下标>...],'
    '"skill":null,"fuse":null,"comment":"…"}\n'
    '或 {"action":"discard_draw","card":<要弃掉的手牌下标>,"extra_cards":[],"skill":null,'
    '"fuse":null,"comment":"…"}\n'
    '或 {"action":"end_turn","card":null,"extra_cards":[],"skill":null,"fuse":null,"comment":"…"}\n'
    "card 是局面里列出的手牌下标（从 0 开始）。extra_cards 是想在本回合连着再出的牌，"
    "一次说清（第 2 张起每张额外 +1 能量，程序自动计费；能量不够的程序会替你截断，"
    "所以放心按你想要的打）。不想连出就填 []。\n"
    "fuse 是融合：手里同名卡 ≥2 张时，填该组任一成员的下标，程序会把这一组全部熔成"
    " 1 张「·精」固定值强牌（0 费、不占出牌名额）；融合后想立刻打出，就把主行动 card "
    "也填成该组的下标。不融合就填 null。\n"
    "skill 可选 \"roulette\"、\"allin\"、\"desperate\"（HP≤10 才可用）或 \"reroll\""
    "（仅当本回合刚转出命运事件），先于出牌生效，本局各限一次。\n"
    "comment 是出牌时顺口说的短吐槽，可留空或填 NO_TALK 表示沉默。"
)


def _cardbattle_prompts(persona: dict, state_text: str, trash_talk: str, recent: str = "",
                        mood: str = "", rivalry: str = ""):
    persona_prompt = (
        _persona_prompt(persona, "正在和用户玩卡牌战斗对决（对手就是用户本人）")
        + _TRASH_TALK.get(trash_talk, _TRASH_TALK["moderate"])
    )
    user_prompt = (
        f"当前局面（公开信息 + 你自己的手牌，你看不到用户的手牌）：\n{state_text}\n"
        + _recent_block(recent)
        + _ctx_block(mood, rivalry)
        + "轮到你行动。主行动三选一：出一张牌 / 弃 1 抽 1 / 结束回合；"
        "可选融合与技能。按你的性格决定打法——可以稳（护盾/治疗/轻击），"
        "也可以赌（轮盘、孤注一掷、重击融合），攒够同名牌融成·精版能一锤定音，"
        "快输的时候尤其看你的性子。\n" + _CARD_FORMAT
    )
    return persona_prompt, user_prompt


_PROMPT_BUILDERS = {
    "binary": _binary_prompts,
    "cardbattle": _cardbattle_prompts,
}


def _repair_messages(raw: str, schema_hint: str) -> list:
    return [
        {"role": "system", "content": _REPAIR_SYSTEM + "目标格式：\n" + schema_hint},
        {"role": "user", "content": (raw or "")[:2000]},
    ]


def _is_transport_error(e: BaseException) -> bool:
    """传输型异常判定（批2）：超时/断连/网络不可达——首调压根没拿到可解析的
    输出，L1 修复无对象可修，只有原样重发（L2）才有意义。
    HTTP 状态错不算传输型（ProviderHTTPError / httpx.HTTPStatusError=服务端
    明确应答，重发同一请求大概率原样再错），保持既有 raise 路径走 L3。"""
    if isinstance(e, (ProviderHTTPError, httpx.HTTPStatusError)):
        return False
    return isinstance(e, (TimeoutError, asyncio.TimeoutError,
                          ConnectionError, OSError, httpx.TransportError))


async def _decide_with_repair(model, messages: list, parse, *, repair_enabled: bool,
                              retry: int, schema_hint: str, ctx: dict | None = None):
    """修复阶梯主体（G2 §6.1）。返回 (decision, comment) 或 (None, None)。

    每级独立超时；任何异常都按"该级失败"处理，向上只可能落到 L3。
    传输型异常分支（批2）：首调即超时/网络错 → 跳过 L1 修复（网络错没有
    可修的坏输出）→ 直接 L2 原样重发（不带"无法解析"提示语，retry 次默认 1）
    → 仍败 L3 兜底，整个阶梯不向上抛。解析失败路径（L0→L1→L2→L3）不变。"""
    transport_failure = False
    try:
        raw = await asyncio.wait_for(
            model.complete(messages, purpose="游戏决策"), _DECISION_TIMEOUT)
    except Exception as e:  # noqa: BLE001
        await _log_prompt("游戏决策", model, messages, error=e, ctx=ctx)
        if not _is_transport_error(e):
            raise
        transport_failure = True
        logger.warning("Decision transport error (%s): skip repair, go resend", e)
    if not transport_failure:
        await _log_prompt("游戏决策", model, messages, reply=raw or "", ctx=ctx)
        parsed = parse(raw)
        if parsed is not None:
            return parsed
        if repair_enabled:
            try:
                repair_msgs = _repair_messages(raw, schema_hint)
                raw2 = await asyncio.wait_for(
                    model.complete(repair_msgs, purpose="游戏决策修复"), _REPAIR_TIMEOUT)
                await _log_prompt("游戏决策修复", model, repair_msgs, reply=raw2 or "", ctx=ctx)
                parsed = parse(raw2)
                if parsed is not None:
                    logger.info("Decision recovered by repair agent")
                    return parsed
            except Exception as e:  # noqa: BLE001
                await _log_prompt("游戏决策修复", model, _repair_messages(raw, schema_hint),
                            error=e, ctx=ctx)
                logger.warning("Decision repair agent failed: %s", e)
    for i in range(max(0, int(retry))):
        if transport_failure:
            resent = messages  # 传输失败没有"上一次回复"，原样重发（提示语不适用）
        else:
            resent = messages[:-1] + [{"role": "user",
                                       "content": messages[-1]["content"] + "\n" + _RESEND_NOTE}]
        try:
            raw3 = await asyncio.wait_for(
                model.complete(resent, purpose="游戏决策重发"), _DECISION_TIMEOUT)
            await _log_prompt("游戏决策重发", model, resent, reply=raw3 or "", ctx=ctx)
        except Exception as e:  # noqa: BLE001
            await _log_prompt("游戏决策重发", model, resent, error=e, ctx=ctx)
            logger.warning("Decision resend #%d failed: %s", i + 1, e)
            continue
        parsed = parse(raw3)
        if parsed is not None:
            logger.info("Decision recovered by resend #%d", i + 1)
            return parsed
    return None, None


# L1 修复 agent 的目标格式提示（B1）：以 _match3_parse 实际接受集为准
# （swap+pick 编号制 / ult 兑换）——旧三元把 match3 也塞 _CARD_FORMAT，同上。
_MATCH3_FORMAT = (
    '只给一个 JSON：\n'
    '{"action":"swap","pick":<候选编号>,"comment":"一句话（可空，NO_TALK 表示沉默）"}\n'
    '或（若候选里有兑换）{"action":"ult","comment":"…"}\n'
    "pick 是局面里列出的候选行动编号，程序会照编号替你落子。\n"
    "comment 是顺口说的短吐槽，可留空或填 NO_TALK 表示沉默。"
)


def _match3_prompts(persona: dict, state_text: str, trash_talk: str, recent: str = "",
                    mood: str = "", rivalry: str = ""):
    """消除战斗决策 prompt v2（双棋盘候选编号制）。persona 前缀复用卡战模板
    （字节级一致 → 缓存友好）。局面文本是引擎压缩好的状态卡+候选清单，
    绝无 64 格矩阵；候选数值由引擎算好，她只挑编号。"""
    persona_prompt, _ = _cardbattle_prompts(persona, state_text, trash_talk)
    nl = chr(10)
    user_prompt = (
        "当前局面（消除战斗双棋盘对弈，你消你的棋盘打用户，用户消他的棋盘打你。"
        "候选行动的数值都已算好）：" + nl
        + f"{state_text}" + nl
        + _recent_block(recent)
        + _ctx_block(mood, rivalry)
        + "结合用户上一手行动和当前局势，按你的性格挑一个——可以稳，可以狠，"
        "也可以点破你的战术针对性。只给一个 JSON：" + nl
        + '{"action":"swap","pick":<候选编号>,"comment":"一句话（可空，NO_TALK 表示沉默）"}' + nl
        + '或（若候选里有兑换）{"action":"ult","comment":"…"}'
    )
    return persona_prompt, user_prompt


def _match3_parse(raw):
    """解析她的决策 JSON v2（候选编号制）→ (decision, comment)；
    失败返回 None 走修复阶梯。规则合法性（编号范围/是否兑换）由引擎校验。"""
    import json as _json
    import re as _re
    if not raw:
        return None
    m = _re.search(r"\{.*\}", str(raw), _re.S)
    if not m:
        return None
    try:
        d = _json.loads(m.group(0))
    except (ValueError, TypeError):
        return None
    if not isinstance(d, dict):
        return None
    act = str(d.get("action") or "").strip().lower()
    if act == "ult":
        return {"action": "ult"}, _comment_of(d)
    if act == "swap":
        pick = d.get("pick")
        if isinstance(pick, bool):
            return None
        if isinstance(pick, str) and pick.strip().lstrip("-").isdigit():
            pick = int(pick.strip())
        if not isinstance(pick, int):
            return None
        return {"action": "swap", "pick": pick}, _comment_of(d)
    return None


_DECIDERS["match3"] = _match3_parse
_PROMPT_BUILDERS["match3"] = _match3_prompts


# ---- 弹珠台对决（G5 §5.1）：{"pick":1|2|3,"say":"…"}，结构照 _match3 同款 ----
_PACHINKO_FORMAT = (
    '只给一个 JSON：\n'
    '{"pick":<1|2|3>,"say":"一句话嘲讽（可空，NO_TALK 表示沉默）"}\n'
    "pick 是局面里列出的候选编号（1~3），程序会把你挑的那套障碍钉摆上板面。\n"
    "say 是摆钉时顺口放的狠话，可留空。"
)


def _pachinko_prompts(persona: dict, state_text: str, trash_talk: str, recent: str = "",
                      mood: str = "", rivalry: str = ""):
    """弹珠台摆钉决策 prompt（候选编号制）。persona 前缀复用卡战模板
    （字节级一致 → 缓存友好）；局面文本=体系标签+比分+候选一句话语义，
    绝无坐标与概率（G5 §5.1 信息公平）。"""
    persona_prompt, _ = _cardbattle_prompts(persona, state_text, trash_talk)
    nl = chr(10)
    user_prompt = (
        "当前局面（弹珠台对决：用户摆机关、你每把从三套候选里挑一套障碍钉针对他，"
        "五把积分定胜负）：" + nl
        + f"{state_text}" + nl
        + _recent_block(recent)
        + _ctx_block(mood, rivalry)
        + "结合比分和你对用户体系的判断，按你的性格挑一套——可以封路、可以搅乱、"
        "也可以下毒吞珠，点名针对你讨厌的打法。只给一个 JSON：" + nl
        + '{"pick":<候选编号>,"say":"一句话嘲讽（可空，NO_TALK 表示沉默）"}'
    )
    return persona_prompt, user_prompt


def _pachinko_parse(raw):
    """解析她的摆钉决策 JSON → (decision, comment)；失败返回 None 走修复阶梯。
    规则合法性（编号范围）由引擎校验。say/comment 都接受。"""
    import json as _json
    import re as _re
    if not raw:
        return None
    m = _re.search(r"\{.*\}", str(raw), _re.S)
    if not m:
        return None
    try:
        d = _json.loads(m.group(0))
    except (ValueError, TypeError):
        return None
    if not isinstance(d, dict):
        return None
    pick = d.get("pick")
    if isinstance(pick, bool):
        return None
    if isinstance(pick, str) and pick.strip().lstrip("-").isdigit():
        pick = int(pick.strip())
    if not isinstance(pick, int):
        return None
    say = _comment_of(d)
    if say is None:
        s = str(d.get("say", "") or "").strip()
        if s and s.upper().strip("！!。 ") != _NO_TALK_MARK:
            say = s[:120]
    return {"pick": pick, "say": say}, say


_DECIDERS["pachinko"] = _pachinko_parse
_PROMPT_BUILDERS["pachinko"] = _pachinko_prompts


# ---- 钓鱼对决（G6 §5.1）：{"zone":"shallow|reed|deep","say":"…"}，照 _pachinko 同款 ----
_FISHING_FORMAT = (
    '只给一个 JSON：\n'
    '{"zone":"shallow|reed|deep","say":"一句话放话（可空，NO_TALK 表示沉默）"}\n'
    "zone 是你本回合的钓区：shallow=静水湾（咬快/鱼小/稳）、reed=芦苇荡"
    "（中庸/偶见大物）、deep=深水潭（咬慢/大物稀有/挣扎猛）。\n"
    "say 是抛竿时顺口放的狠话，可留空。"
)


def _fishing_prompts(persona: dict, state_text: str, trash_talk: str, recent: str = "",
                     mood: str = "", rivalry: str = ""):
    """钓鱼选区决策 prompt（局面文本=引擎 state_text：三区一句话+比分+心愿鱼，
    永无剧本与鱼种——G6 §5.1 信息公平）。persona 前缀复用卡战模板
    （字节级一致 → 缓存友好，pachinko 同款取舍）。"""
    persona_prompt, _ = _cardbattle_prompts(persona, state_text, trash_talk)
    nl = chr(10)
    user_prompt = (
        "当前局面（钓鱼对决：每回合你和用户各抛一竿，渔获总分定胜负，"
        "本回合你先选钓区）：" + nl
        + f"{state_text}" + nl
        + _recent_block(recent)
        + _ctx_block(mood, rivalry)
        + "按你的性格选钓区——稳就静水湾，想赌大物就去深水潭，芦苇荡居中。"
        "只给一个 JSON：" + nl
        + '{"zone":"shallow|reed|deep","say":"一句话放话（可空，NO_TALK 表示沉默）"}'
    )
    return persona_prompt, user_prompt


def _fishing_parse(raw):
    """解析她的钓区决策 JSON → (decision, comment)；失败返回 None 走修复阶梯。
    区名大小写/空白宽容；三区枚举在解析层即校验（照卡战 skill 先例），
    引擎 is_dealer_decision_legal 仍独立兜底。say/comment 都接受。"""
    data = _parse_json_block(raw)
    if data is None:
        return None
    zone = str(data.get("zone", "") or "").strip().lower()
    if zone not in ("shallow", "reed", "deep"):
        return None
    say = _comment_of(data)
    if say is None:
        s = str(data.get("say", "") or "").strip()
        if s and s.upper().strip("！!。 ") != _NO_TALK_MARK:
            say = s[:120]
    return {"zone": zone, "say": say}, say


_DECIDERS["fishing"] = _fishing_parse
_PROMPT_BUILDERS["fishing"] = _fishing_prompts


# ---- 骰子对决（G7 §4.1）：{"pick":1|2|3,"say":"…"}，结构照 _pachinko 同款 ----
_DICE_FORMAT = (
    '只给一个 JSON：\n'
    '{"pick":<1|2|3>,"say":"一句话放话（可空，NO_TALK 表示沉默）"}\n'
    "pick 是局面里列出的候选编号（1~3），程序会把你挑的那套摆法落进攻/防/术槽。\n"
    "say 是暗摆时顺口放的狠话，可留空。"
)


def _dice_prompts(persona: dict, state_text: str, trash_talk: str, recent: str = "",
                  mood: str = "", rivalry: str = ""):
    """骰子对决暗摆决策 prompt（候选编号制）。persona 前缀复用卡战模板
    （字节级一致 → 缓存友好）；局面文本=引擎 state_text：公开红骰/中线/回合倍率
    /候选一句话语义/剩余拨骰，绝无用户暗摆点数与槽位（G7 §4.1 信息公平）。"""
    persona_prompt, _ = _cardbattle_prompts(persona, state_text, trash_talk)
    nl = chr(10)
    user_prompt = (
        "当前局面（骰子对决：红骰明牌比行动力，白骰暗摆进攻/防/术三槽，"
        "中线拔河到端点即输；候选摆法列在下面）：" + nl
        + f"{state_text}" + nl
        + _recent_block(recent)
        + _ctx_block(mood, rivalry)
        + "结合中线位置、回合倍率和你剩余的拨骰，按你的性格挑一套——全力压上、"
        "稳一手，或赌一把。只给一个 JSON：" + nl
        + '{"pick":<候选编号>,"say":"一句话放话（可空，NO_TALK 表示沉默）"}'
    )
    return persona_prompt, user_prompt


def _dice_parse(raw):
    """解析她的暗摆决策 JSON → (decision, comment)；失败返回 None 走修复阶梯。
    pick 仅接受 int 1~3（bool 排除），数字字符串容错，choice 变体键兼容；
    say/comment 都接受。范围外取值解析层即判非法（照钓鱼 zone 枚举先例），
    引擎 is_dealer_decision_legal 仍独立兜底。"""
    import json as _json
    import re as _re
    if not raw:
        return None
    m = _re.search(r"\{.*\}", str(raw), _re.S)
    if not m:
        return None
    try:
        d = _json.loads(m.group(0))
    except (ValueError, TypeError):
        return None
    if not isinstance(d, dict):
        return None
    pick = d.get("pick")
    if pick is None:
        pick = d.get("choice")   # 变体键容错（L0 宽松解析）
    if isinstance(pick, bool):
        return None
    if isinstance(pick, str) and pick.strip().lstrip("-").isdigit():
        pick = int(pick.strip())
    if not isinstance(pick, int) or pick not in (1, 2, 3):
        return None
    say = _comment_of(d)
    if say is None:
        s = str(d.get("say", "") or "").strip()
        if s and s.upper().strip("！!。 ") != _NO_TALK_MARK:
            say = s[:120]
    return {"pick": pick, "say": say}, say


_DECIDERS["dice"] = _dice_parse
_PROMPT_BUILDERS["dice"] = _dice_prompts


# L1 修复 agent 的目标格式提示按 kind 分发（B1，2026-10-04）：旧三元只特判
# pachinko/fishing，binary/match3 全落 _CARD_FORMAT——修复 agent 被引导按卡战
# 六字段修 21点/消除决策，_parse_binary 只认 action∈hit/stand，修复大概率无效
# 直接掉 L3 规则兜底（她被程序代打）。键集必须与 _DECIDERS 一致，新增桌须同步
# 登记（test_games 键集总断言先红）。
_SCHEMA_HINTS = {
    "binary": _BINARY_FORMAT,
    "cardbattle": _CARD_FORMAT,
    "match3": _MATCH3_FORMAT,
    "pachinko": _PACHINKO_FORMAT,
    "fishing": _FISHING_FORMAT,
    "dice": _DICE_FORMAT,
}


async def game_decide(kind: str, model_getter, persona: dict, state_text: str,
                      trash_talk: str = "moderate", repair_enabled: bool = True,
                      retry: int = 1, recent: str = "",
                      mood: str = "", rivalry: str = "",
                      ctx: dict | None = None):
    """她的游戏决策统一入口。返回 (decision|None, comment|None)。

    kind: "binary"（21点 hit/stand）| "cardbattle"（G2 §4.1）| "match3"（G4 候选编号制）
    | "pachinko"（G5 §5.1 摆钉）| "fishing"（G6 §5.1 钓区）| "dice"（G7 §4.1 暗摆）
    ——与 _DECIDERS 键一致，未登记的 kind 同样返回 (None, None)。
    修复阶梯 L1 的目标格式提示按 kind 取自 _SCHEMA_HINTS（五种 kind 各按其
    决策 JSON 实际形状，B1 前二元/三元的错配已废）。
    recent: 本局最近对话（2026-09-10 定案：最近 5 条，接上下文防 OOC/失忆）。
    mood/rivalry: 情绪→打风块 / 战绩块（2026-09-10 游戏批）。
    ctx: {session_id, round_id} 提示词落盘的对局链路（service 传入）。
    解析失败/超时/模型缺席 → (None, None)，调用方走规则兜底，绝不卡局。
    """
    parse = _DECIDERS.get(kind)
    build = _PROMPT_BUILDERS.get(kind)
    if parse is None or build is None:
        return None, None
    model = _get_model(model_getter)
    if model is None:
        return None, None
    persona_prompt, user_prompt = build(persona, state_text, trash_talk, recent,
                                        mood, rivalry)
    messages = [
        {"role": "system", "content": persona_prompt},
        {"role": "user", "content": user_prompt},
    ]
    try:
        return await _decide_with_repair(
            model, messages, parse,
            repair_enabled=repair_enabled, retry=retry,
            schema_hint=_SCHEMA_HINTS[kind],
            ctx=ctx)
    except Exception as e:  # noqa: BLE001
        logger.warning("Game AI decision fallback (%s): %s", kind, e)
        return None, None
