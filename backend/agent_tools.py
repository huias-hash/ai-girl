"""Agent 工具注册表（2026-09-09 定案：受限工具环，事实工具化反幻觉）。

- 查询类工具全部是本地快调用（查库/联网搜索），严禁内联 await LLM（0.8 铁律）；
- 定义为 OpenAI function-calling 格式，由 chat_pipeline 受限循环消费；
- 模型不支持 function calling（如部分 ollama 模型）时整环自动停用，主链不受影响。

批C（2026-10-01）她自己的工具包：
- search_events：换批A store.search_events 口径（type/emotion 五枚举/days/q
  组合过滤，业务 SQL 只进 store.py），返回紧凑行（摘录≤100字）；
- invite_game：复用既有邀约链路（落库她的邀约消息 + proactive_message 气泡），
  用户点「来一局」→ 既有 invite_accept → open_game 开窗直达该桌；工具立即返回
  「已发出邀约」不等回应。防刷：同一时刻仅一个 pending（invite_pending_s 过期
  自动放行，与前端按钮 10 分钟过期一致）+ invite_cooldown_s 冷却；
- delegate：杂务委派路由杂务模型（memory_model_getter，未配小模型回落主模型），
  purpose="杂务委派" 入账；每回合限 1 次（begin_turn 重置，chat_pipeline 接线），
  agent.delegate.timeout_s 为单次 complete 等待上限，输出截 800 字。
- add_worldbook_entry：她自助记世界书（用户说"记住…"时落一条知识：关键词触发
  或常驻二选一，source='assistant' 标记）；每回合限 1 条 + 同名更新/同内容复用
  防刷屏，用户可在世界书面版看到✎她记的并删除。
"""
import asyncio
import json
import logging
import random
import time
from datetime import datetime

from games.rivalry import invite_games_enum  # 邀约桌枚举单源（A4，勿在此写死）
from tts import voice_message as voice_mod  # 语音消息工具（W-B）

logger = logging.getLogger(__name__)

# 游戏话题关键词（直通查表用；集中一处，后续可配置化）。
# 顺序敏感：hit_game_keyword 按序返回首个命中，「钓鱼对决/弹珠对决」等完整桌名
# 须排在泛词「对局」之前，否则「来玩弹珠对决」被「对局」截胡、查库词变泛
# （A3 游戏修复批补钓鱼/弹珠两桌词，五桌与 rivalry.GAME_NAMES 对齐；
# N30 补「渔获」——游戏文案实际用字 fishing.py/commentary.py/game_rules.gd
# 三处皆是「渔获」，A3 照任务书加的「鱼获」库内零出现，保留仅作容错）。
GAME_KEYWORDS = ("21点", "二十一点", "blackjack", "牌局", "打牌", "发牌",
                 "钓鱼对决", "钓一局", "钓鱼", "弹珠对决", "弹珠",
                 "心愿鱼", "渔获", "鱼获", "上钩",
                 "骰子对决", "骰子", "掷骰", "暗摆",
                 "对局", "来一局", "开局", "消消", "消除战斗", "卡牌", "卡战", "赌")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_game_logs",
            "description": "查询你们以前玩游戏的牌桌对话原文和对局记录。聊到以前的游戏、"
                           "想引用当时说过的话或查战绩时用；日常闲聊用不上。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string",
                                "description": "关键词，如 '21点' 或当时说过的词"},
                    "limit": {"type": "integer", "description": "返回条数，默认5，最多10"},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_moments",
            "description": "查询她发过的说说（空间动态）原文，包括很久以前的。聊到她发过的"
                           "动态、想引用她说过的战报/分享时用；话题不搭边就用不上。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string",
                                "description": "关键词，如 '火锅' 或 '特此记录'"},
                    "limit": {"type": "integer", "description": "返回条数，默认5，最多10"},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_events",
            "description": "查你们之间发生过的「事件」流水：每次聊天发言、游戏对局、邀约、"
                           "说说、阶段总结都记成了事件。想回忆「最近发生过什么」「上次玩"
                           "钓鱼是什么时候」「那阵子开心多还是不愉快多」时用；"
                           "日常闲聊用不上。",
            "parameters": {
                "type": "object",
                "properties": {
                    "type": {"type": "string",
                             "description": "事件类型精确过滤（常见：chat_user 用户发言/"
                                            "chat_assistant 她的发言/chat_highlight 大事件/"
                                            "event_summary 阶段·对局摘要/game_end 对局结束/"
                                            "news 主动分享/stage_up 亲密度升级）；不填=不限"},
                    "emotion": {"type": "string",
                                "description": "情绪标签过滤，只能取这五个词之一：开心/伤心/"
                                               "生气/平静/激动；不填=不限"},
                    "days": {"type": "integer",
                             "description": "只看最近 N 天（整数）；不填=不限时间"},
                    "q": {"type": "string",
                          "description": "关键词，对事件内容模糊匹配，如 '升职' 或 '翻盘'"},
                    "limit": {"type": "integer", "description": "返回条数，默认5，最多10"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invite_game",
            "description": "邀请用户玩一局游戏：会在聊天里发出邀约气泡（带「来一局/改天吧」"
                           "按钮），用户点了接受才会自动开游戏窗——你只会收到「已发出邀约」"
                           "的回执，他答应之前不算数。想一起玩、活跃气氛时用；"
                           "已有邀约没回应、或刚邀约过，就先等等。",
            "parameters": {
                "type": "object",
                "properties": {
                    # 枚举单源 rivalry.GAME_NAMES 派生（A4 修复：旧写死桌名清单
                    # 与 GAME_REGISTRY 守卫不同源——模型照描述传参反被守卫拒绝）
                    "game": {"type": "string",
                             "description": f"桌种，只能取：{invite_games_enum()}"},
                },
                "required": ["game"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate",
            "description": "把一件幕后文字杂务委派给你的私人助理：结果只返回给你本人，"
                           "用户看不到，由你决定怎么用、要不要转述。适合整理要点、列清单、"
                           "起草内容、核对思路这类准备工作；每回合只能委派一次。",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string",
                             "description": "要办的事，一句话说清楚，如「把刚才聊的搬家"
                                            "注意事项整理成要点」"},
                },
                "required": ["task"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "联网搜索有时效性或需要外部信息的问题。闲聊、情绪、日常对话用不上。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_worldbook_entry",
            "description": "把用户让你记住的知识记进世界书（知识库）：用户说「记住…」"
                            "「以后就叫…」「别忘了…」时调用，记完后用一句话告诉用户你记下了"
                            "（条目名+触发方式），方便他去世界书面版检查或删除。"
                            "触发方式二选一：用户给了特定叫法/外号/词（如「煮米就是猪咪」）"
                            "→ 把那个词放 keys 做关键词条目，下次他发这个词知识自动注入；"
                            "没有明确关键词、但每轮都该知道的事 → constant=true 做常驻条目"
                            "（常驻每轮都占注入预算，有关键词就优先走关键词）。"
                            "闲聊、情绪、一次性小事不必记；每回合记一条。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string",
                             "description": "条目名，展示用，30字内，如「煮米」"},
                    "content": {"type": "string",
                                 "description": "知识正文，命中后原样注入给你的，200字内"
                                                "写完整主谓宾，如「煮米就是猪咪，是用户给猪咪起的外号」"},
                    "keys": {"type": "array",
                             "description": "关键词（关键词条目用，最多5个）；常驻条目可不填",
                             "items": {"type": "string"}},
                    "constant": {"type": "boolean",
                                  "description": "true=每轮都注入的常驻条目；默认false走关键词"},
                },
                "required": ["name", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "voice_options",
            "description": "查看当前可用的语音消息音色和情绪选项。想发语音又拿不准用什么"
                           "音色/情绪时先看一眼；日常闲聊用不着。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_voice_message",
            "description": "发一条语音消息代替打字：后台合成，用户点击才播放（文字仍作为"
                           "转写保留）。语气短、口语、亲昵时发最合适；数字、英文、代码、"
                           "链接、列表和长段落打字更清楚。拿不准音色/情绪先调 voice_options。",
            "parameters": {
                "type": "object",
                "properties": {
                    "voice": {"type": "string",
                              "description": "音色 id，缺省 voice_03"},
                    "emotion": {"type": "string",
                                "description": "情绪 id，缺省 gentle_calm"},
                    "intensity": {"type": "number",
                                  "description": "情绪强度 0.2~1.0，缺省 0.6"},
                    "speed": {"type": "number",
                              "description": "语速 0.7~1.3，缺省 1.0"},
                    "text": {"type": "string",
                             "description": "要念的文本；省略则用本条回复全文"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_stickers",
            "description": "查你的表情库，找出合适的表情包名字（2026-12-17 查询制：表情"
                           "库很大，不常驻在提示词里）。想甩表情包时先用它查：按想表达的"
                           "情绪、动作或画面搜（如「得意」「委屈」「打招呼」），不填 query "
                           "就按最常用的列出来。拿到名字后在回复里写 [表情:名字] 就能发"
                           "（一次最多 3 张）；没查到就换个词再试，或者干脆不发。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string",
                              "description": "想找什么样的表情（情绪/动作/画面词，如"
                                             "「开心」「无语」「装可怜」）；留空=看最常用的"},
                    "limit": {"type": "integer",
                              "description": "返回条数，默认8，最多15"},
                },
            },
        },
    },
]


def tool_defs(include_search: bool) -> list[dict]:
    """当前可用的工具定义（search 总闸关闭时不给 web_search）。"""
    return [t for t in TOOLS
            if include_search or t["function"]["name"] != "web_search"]


def prompt_hint(available, *, voice_enabled: bool = True) -> str:
    """系统提示词里的「你能用的工具」段（2026-12-17 用户定案：像 code 工具那样
    把能力清单明确告诉模型，再让她按需发起 function calling）。

    与 TOOLS 同源、由当前可用工具 name 集合驱动——模型不支持工具或 agent 关闭时
    聊天主链传空集即得空串，不会出现「提示词说有工具、实际调不到」的错位。
    voice_enabled=False（语音消息闸关/牌桌回合）时不提语音两件。
    """
    names = set(available or ())
    lines: list[str] = []
    if "search_stickers" in names:
        lines.append(
            "- search_stickers：查你的表情包。库里很多张不一一列出——想甩图时按情绪/"
            "画面/意思搜（如「开心」「无语」「装可怜」，不填词看最常用的），挑中名字后"
            "在回复里写 [表情:名字]，一次最多 3 张。")
    if voice_enabled and ({"voice_options", "send_voice_message"} & names):
        lines.append(
            "- send_voice_message / voice_options：发一条语音消息代替打字；拿不准音色或"
            "情绪就先调 voice_options。语气短、口语、亲昵时最合适，长段子和数字英文还是打字。")
    if "invite_game" in names:
        lines.append(
            "- invite_game：想一起玩游戏时邀他来一局（同一时间只等一个邀约回应，别连发）。")
    if "search_game_logs" in names:
        lines.append(
            "- search_game_logs：聊到以前的牌局、想引用牌桌原话或查战绩时查一查。")
    if {"search_events", "search_moments"} & names:
        lines.append(
            "- search_events / search_moments：想回忆最近发生过什么、以前聊过的事、"
            "你发过的说说时查；日常闲聊不用查。")
    if "add_worldbook_entry" in names:
        lines.append(
            "- add_worldbook_entry：他说「记住…」「以后就叫…」这类要你记下的事时，"
            "记进世界书（每回合一条）。")
    if "delegate" in names:
        lines.append(
            "- delegate：整理要点、列清单、起草东西这类幕后杂活交给你的助理办"
            "（每回合一次，结果只给你自己看）。")
    if "web_search" in names:
        lines.append(
            "- web_search：新闻、价格、天气、刚发生的事这类会变的信息，先搜过再开口。")
    if not lines:
        return ""
    return ("你能用的工具（需要时直接发起对应工具调用；别在正文里写「调用工具」这种"
            "话，也别编造工具没返回的结果）：\n" + "\n".join(lines))


def hit_game_keyword(text: str) -> str | None:
    """游戏话题直通（混合机制）：命中返回关键词，否则 None。"""
    t = text or ""
    for kw in GAME_KEYWORDS:
        if kw in t:
            return kw
    return None


# ---- 批C：工具环单工具等待上限（chat_pipeline 的 wait_for 读这里）----
DEFAULT_TOOL_TIMEOUT_S = 15.0

# N5（2026-10-06）：every 档 web_search 的确认预算——弹窗等待上限 120s
# （chat_pipeline._ask_search_confirm 默认超时）+ 单次搜索 12s + 余量 8s。
WEB_SEARCH_CONFIRM_BUDGET_S = 140.0


def tool_timeout(name: str, config=None) -> float:
    """单工具等待上限：默认 15s；delegate 内含一次 complete，走
    agent.delegate.timeout_s（默认 25）；web_search 在 every 确认档要等人点
    弹窗，走确认预算（WEB_SEARCH_CONFIRM_BUDGET_S；once 档不弹窗维持 15s）。
    坏配置/缺注入回落默认值。"""
    if name == "web_search" and config is not None:
        try:
            if str(config.get("search.confirm_mode", "once")) == "every":
                return WEB_SEARCH_CONFIRM_BUDGET_S
        except (TypeError, ValueError):
            pass
    if name == "delegate" and config is not None:
        try:
            return max(1.0, float(config.get("agent.delegate.timeout_s", 25)))
        except (TypeError, ValueError):
            pass
    return DEFAULT_TOOL_TIMEOUT_S


# ---- 批C：delegate 每回合额度（chat_pipeline 每条用户消息 begin_turn 重置）----
# 世界书自助 skewed 同口径：她每回合最多记 1 条（防刷屏，剩下的下回合再记）。
_turn_state = {"delegate_used": 0, "worldbook_used": 0}


def begin_turn():
    """新回合开始：重置每回合工具限额（delegate / add_worldbook_entry 各限 1 次）。
    chat_pipeline.handle_chat 开头接线；测试可直调模拟新回合。"""
    _turn_state["delegate_used"] = 0
    _turn_state["worldbook_used"] = 0
    voice_mod.reset()


_DELEGATE_SYSTEM = (
    "你是私人助理，正在替雇主处理一件不需要出现在聊天里的幕后文字杂务。"
    "直接给出结果：要点式、信息密度高，总长不超过300字；"
    "不要打招呼、不要客套、不要解释你的工作过程。"
)

# 时段级时间（勿分钟级）：(小时上限, 称谓)，0~5 凌晨 / 5~8 清晨 / 8~11 上午 /
# 11~13 中午 / 13~17 下午 / 17~19 傍晚 / 19~24 晚上
_TIME_SLOTS = ((5, "凌晨"), (8, "清晨"), (11, "上午"), (13, "中午"),
               (17, "下午"), (19, "傍晚"), (24, "晚上"))


def _time_slot() -> str:
    """当前时间的时段级表述（幕后时间戳不需要精确到分）。"""
    now = datetime.now()
    label = "凌晨"
    for end_h, name in _TIME_SLOTS:
        if now.hour < end_h:
            label = name
            break
    return f"{now.strftime('%Y-%m-%d')} {label}"


async def delegate(model_getter, task: str, config=None) -> dict:
    """杂务委派（批C）：路由杂务模型（memory_model_getter——未配小模型回落
    主模型的回落逻辑在 getter 内），固定幕后助理 system + 任务 + 时段级时间；
    purpose="杂务委派" 经 complete 基类监听者入账。每回合限 1 次（第一次调用
    即占额度，无论成败）；agent.delegate.enabled=False 拒绝；输出截 800 字。"""
    enabled = True
    timeout = 25.0
    if config is not None:
        enabled = bool(config.get("agent.delegate.enabled", True))
        try:
            timeout = max(1.0, float(config.get("agent.delegate.timeout_s", 25)))
        except (TypeError, ValueError):
            timeout = 25.0
    if not enabled:
        return {"error": "杂务委派未开启（agent.delegate.enabled=false）"}
    if _turn_state["delegate_used"] >= 1:
        return {"error": "本回合委派额度已用"}
    model = model_getter() if model_getter else None
    if model is None:
        return {"error": "当前没有可用模型，办不了这件杂务"}
    _turn_state["delegate_used"] += 1
    prompt = [
        {"role": "system", "content": _DELEGATE_SYSTEM},
        {"role": "user",
         "content": f"任务：{str(task or '').strip()[:500]}\n当前时间：{_time_slot()}"},
    ]
    output = await asyncio.wait_for(
        model.complete(prompt, purpose="杂务委派"), timeout)
    return {"result": str(output or "")[:800]}


# ---- 她自助记世界书（W 详设 §2.8）：本地快调用，零 LLM ----
_WB_NAME_MAX = 30
_WB_CONTENT_MAX = 200
_WB_KEYS_MAX = 5
_WB_KEY_MAX = 20


def add_worldbook_entry(worldbook, name: str, content: str,
                        keys=None, constant: bool = False) -> dict:
    """用户说"记住…"时她落一条世界书知识（关键词触发或常驻二选一）。

    source='assistant' 标记（面板标✎她记的，用户可删）；同名（未删除）→ 更新
    原条目、同内容 → 复用旧条目，都不另起新行；每回合限 1 条（无论成败占额度）。
    超长截断（名30/文200/键5×20）；worldbook 未注入（单测直调场景）报 error。
    """
    if worldbook is None:
        return {"error": "世界书未注入，记不了"}
    if _turn_state["worldbook_used"] >= 1:
        return {"error": "本回合已记过一条，剩下的下回合再记"}
    name = (name or "").strip()[:_WB_NAME_MAX]
    content = (content or "").strip()[:_WB_CONTENT_MAX]
    keys = [(k or "").strip()[:_WB_KEY_MAX] for k in (keys or [])]
    keys = [k for k in keys if k][:_WB_KEYS_MAX]
    constant = bool(constant)
    if not name or not content:
        return {"error": "名称和内容都不能为空"}
    if not constant and not keys:
        return {"error": "关键词条目至少给一个关键词；每轮都用的才用常驻"}
    try:
        rows = worldbook.reader.query(
            "SELECT id, name, content FROM worldbook_entries WHERE is_deleted=0")
    except Exception as e:  # noqa: BLE001
        return {"error": f"查库失败：{e}"}
    trigger = "常驻" if constant else "关键词：" + "、".join(keys)
    for r in rows:
        if (r["name"] or "") == name:
            try:
                worldbook.save({"id": r["id"], "name": name, "content": content,
                                "keys": keys, "constant": constant,
                                "source": "assistant"})
            except Exception as e:  # noqa: BLE001  WorldBookError 校验失败
                return {"error": str(e)[:120]}
            _turn_state["worldbook_used"] += 1
            return {"status": "已更新", "id": r["id"], "name": name,
                    "trigger": trigger}
    for r in rows:
        if (r["content"] or "") == content:
            _turn_state["worldbook_used"] += 1
            return {"status": "已记过", "id": r["id"], "name": r["name"],
                    "trigger": "复用旧条目"}
    try:
        entry_id = worldbook.save({"name": name, "content": content,
                                   "keys": keys, "constant": constant,
                                   "source": "assistant"})
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:120]}
    _turn_state["worldbook_used"] += 1
    return {"status": "已记下", "id": entry_id, "name": name,
            "trigger": trigger}


# ---- 批C：invite_game 防刷状态（进程内即可；monotonic 不受改系统时间影响）----
_invite_state = {"pending_since": 0.0, "last_sent": 0.0}


def clear_invite_pending():
    """用户回应（接受/婉拒）后清 pending——games.py invite_accept/decline 接线调用；
    不回应时 pending 由 invite_pending_s 过期自动放行（与前端按钮 10 分钟过期一致）。"""
    _invite_state["pending_since"] = 0.0


_INVITE_LINE_POOL = [
    "有没有空？来一局{name}嘛！",
    "闲着也是闲着，来一局{name}？输的人请奶茶哦。",
    "手痒了……陪我打一局{name}好不好嘛？",
]


async def invite_game(store, push_ws, game: str, config=None) -> dict:
    """她发起游戏邀约（批C）：复用既有邀约链路——落库一条她的邀约消息 +
    proactive_message(action=invite_game, game) 广播，前端照既有逻辑渲染
    「来一局/改天吧」按钮；用户点接受 → 既有 invite_accept → open_game 开窗。
    本函数立即返回「已发出邀约」，不等回应（回应走既有 WS 处理器）。

    game 参数枚举 = GAME_REGISTRY 注册桌；防刷：同一时刻仅一个 pending 邀约
    （invite_pending_s 内未回应拒绝再邀）+ invite_cooldown_s 冷却。"""
    from games.base import GAME_REGISTRY

    def _cfg_num(key, default):
        try:
            return max(0.0, float(config.get(key, default))) if config is not None \
                else float(default)
        except (TypeError, ValueError):
            return float(default)

    cooldown = _cfg_num("agent.invite_cooldown_s", 60)
    pending_ttl = _cfg_num("agent.invite_pending_s", 600)

    key = str(game or "").strip().lower()
    if key not in GAME_REGISTRY:
        return {"error": f"未知桌种 {key or '(空)'}，只能取："
                         f"{', '.join(sorted(GAME_REGISTRY))}"}
    now = time.monotonic()
    if _invite_state["pending_since"] and now - _invite_state["pending_since"] < pending_ttl:
        return {"error": "已经有一份邀约还没回应，别急着再约，等他点了按钮再说"}
    if _invite_state["last_sent"] and now - _invite_state["last_sent"] < cooldown:
        remain = int(cooldown - (now - _invite_state["last_sent"]))
        return {"error": f"刚邀请过，先歇一会儿（冷却还剩约 {remain} 秒）"}

    from games.rivalry import GAME_NAMES
    name = GAME_NAMES.get(key, key)
    text = random.choice(_INVITE_LINE_POOL).format(name=name)
    msg_id = await store.insert_message_async("assistant", text)
    await push_ws("proactive_message", {"message_id": msg_id, "content": text,
                                        "action": "invite_game", "urgency": "low",
                                        "game": key})
    _invite_state["pending_since"] = now
    _invite_state["last_sent"] = now
    return {"status": "已发出邀约", "game": key,
            "note": "等用户点「来一局」才会开窗；在他回应前不要重复邀约"}


def _event_hit_row(r) -> dict:
    """events 行 → 工具紧凑行（时间/type/emotion/importance/payload 摘录≤100字）。
    摘录优先 payload 的 message/summary 键（聊天与摘要事件正文所在），否则整个
    payload JSON 截断（其余事件类型的兜底）。"""
    try:
        payload = json.loads(r["payload"]) if r["payload"] else {}
    except (ValueError, TypeError):
        payload = {}
    excerpt = str(payload.get("message") or payload.get("summary") or "")
    if not excerpt:
        try:
            excerpt = json.dumps(payload, ensure_ascii=False)
        except (TypeError, ValueError):
            excerpt = ""
    return {"time": r["created_at"], "type": r["type"],
            "emotion": r["emotion"] or "", "importance": r["importance"],
            "excerpt": excerpt[:100]}


def search_events(store, type: str = "", emotion: str = "", days: int = 0,
                  q: str = "", limit: int = 5) -> list[dict]:
    """事件流水查询（批C 换批A 口径）：组合过滤直接走 store.search_events
    （业务 SQL 只进 store.py；emotion 归一失败宁空勿错在 store 层已保证），
    行压缩为工具紧凑行。limit 上限 10 由 store 层强制。"""
    rows = store.search_events(type=str(type or ""), emotion=str(emotion or ""),
                               days=days, q=str(q or ""), limit=limit)
    return [_event_hit_row(r) for r in rows]


async def search_game_logs(reader, keyword: str, limit: int = 5, game=None) -> list[dict]:
    """牌桌原文查询：挂 game_session_id 的消息（主聊天历史不含它们）+ 最近对局记录
    + 当前进行中对局的实时状态（主聊天零常驻，谈到游戏才随结果给出，防她凭空编牌面）。"""
    limit = max(1, min(int(limit or 5), 10))
    kw = (keyword or "").strip()
    if not kw:
        return []
    rows = reader.query(
        "SELECT role, content, timestamp FROM messages "
        "WHERE game_session_id IS NOT NULL AND is_deleted=0 AND content LIKE ? "
        "ORDER BY id DESC LIMIT ?", (f"%{kw}%", limit))
    hits = [{"role": r["role"], "content": r["content"], "time": r["timestamp"]}
            for r in rows]
    try:
        evs = reader.query(
            "SELECT payload, created_at FROM events "
            "WHERE type='game_end' ORDER BY id DESC LIMIT 3")
        for ev in evs:
            try:
                summary = json.loads(ev["payload"]).get("summary")
            except (ValueError, TypeError):
                summary = None
            if summary:
                hits.append({"role": "system", "content": f"对局记录：{summary}",
                             "time": ev["created_at"]})
    except Exception:  # noqa: BLE001  对局记录查不到就只给对话
        pass
    if game is not None:
        try:
            state = game.state_text()
            if state:
                hits.append({"role": "system", "content": f"当前对局（进行中）：{state}",
                             "time": ""})
        except Exception:  # noqa: BLE001
            pass
    return hits


async def execute_tool(name: str, arguments: str, *, reader, search_manager,
                       game=None, store=None, push_ws=None, config=None,
                       memory_model_getter=None, worldbook=None,
                       tts_manager=None, stickers=None) -> str:
    """工具执行入口：任何失败都转成错误 JSON（模型可见），绝不打断聊天主链。

    批C 新增注入：store（search_events 走批A 查询 / invite_game 落库邀约）、
    push_ws（invite_game 推 proactive_message）、config（invite 防刷与 delegate
    配置）、memory_model_getter（delegate 杂务模型路由）、worldbook
    （add_worldbook_entry 她自助记知识）。
    W-B 注入 tts_manager（send_voice_message 频率闸复用 allow_her_voice）。"""
    try:
        args = json.loads(arguments or "{}")
    except ValueError:
        return json.dumps({"error": "arguments 不是合法 JSON"}, ensure_ascii=False)
    try:
        if name == "search_game_logs":
            hits = await search_game_logs(reader, str(args.get("keyword") or ""),
                                          int(args.get("limit") or 5), game=game)
            return json.dumps({"hits": hits}, ensure_ascii=False)
        if name == "search_events":
            if store is None:
                return json.dumps({"error": "store 未注入，查不了事件"},
                                  ensure_ascii=False)
            hits = search_events(store,
                                 type=str(args.get("type") or ""),
                                 emotion=str(args.get("emotion") or ""),
                                 days=int(args.get("days") or 0),
                                 q=str(args.get("q") or ""),
                                 limit=int(args.get("limit") or 5))
            return json.dumps({"hits": hits}, ensure_ascii=False)
        if name == "search_stickers":
            if stickers is None:
                return json.dumps({"error": "表情库未注入，查不了表情"},
                                  ensure_ascii=False)
            try:
                lim = int(args.get("limit") or 8)
            except (TypeError, ValueError):
                lim = 8
            hits = stickers.search(str(args.get("query") or ""), limit=lim)
            out = {"total": stickers.count_visible(), "hits": hits}
            if not hits:
                out["note"] = "没找到匹配的表情，换个词再查，或者干脆不发"
            return json.dumps(out, ensure_ascii=False)
        if name == "search_moments":
            from moments import MomentsManager
            hits = MomentsManager.search(reader, str(args.get("keyword") or ""),
                                         int(args.get("limit") or 5))
            return json.dumps({"hits": hits}, ensure_ascii=False)
        if name == "invite_game":
            if store is None or push_ws is None:
                return json.dumps({"error": "邀约链路未注入，发不了邀约"},
                                  ensure_ascii=False)
            out = await invite_game(store, push_ws, str(args.get("game") or ""),
                                    config=config)
            return json.dumps(out, ensure_ascii=False)
        if name == "delegate":
            out = await delegate(memory_model_getter, str(args.get("task") or ""),
                                 config=config)
            return json.dumps(out, ensure_ascii=False)
        if name == "add_worldbook_entry":
            out = add_worldbook_entry(
                worldbook, str(args.get("name") or ""),
                str(args.get("content") or ""),
                [str(k) for k in (args.get("keys") or [])],
                bool(args.get("constant", False)))
            return json.dumps(out, ensure_ascii=False)
        if name == "web_search":
            from search.manager import NeedConfirm
            trigger = {"kind": "search", "query": str(args.get("query") or "")}
            try:
                result = await asyncio.wait_for(
                    search_manager.execute(trigger), 12.0)
            except NeedConfirm as e:
                # N5（2026-10-06）every 档：工具路径不再直接拒绝，改走既有确认链——
                # 与 _run_search_flow 分流路径完全同款（chat_pipeline._ask_search_confirm：
                # push search_confirm + 登记 Future + await 回答）；同意 → 带 _confirmed
                # 重跑；拒绝/超时/确认链不可用才落旧拒绝文案兜底。
                # 惰性导入防循环依赖（app.composition 顶层 import 本模块）。
                try:
                    from app.chat_pipeline import _ask_search_confirm
                except Exception:  # noqa: BLE001
                    _ask_search_confirm = None
                if _ask_search_confirm is not None \
                        and await _ask_search_confirm(e.description):
                    trigger["_confirmed"] = True
                    result = await asyncio.wait_for(
                        search_manager.execute(trigger), 12.0)
                else:
                    return json.dumps({"error": "联网搜索需要用户先在设置里确认授权，"
                                                "请直接告诉用户暂时没法帮你搜"},
                                      ensure_ascii=False)
            return json.dumps({"status": result.get("status"),
                               "content": str(result.get("content") or "")[:1500]},
                              ensure_ascii=False)
        if name == "voice_options":
            return json.dumps(voice_mod.voice_options(config=config),
                              ensure_ascii=False)
        if name == "send_voice_message":
            res = voice_mod.validate(
                args, config=config,
                allow_voice=(tts_manager.allow_her_voice if tts_manager else None))
            if res.get("ok"):
                voice_mod.stage(res["spec"])
                return json.dumps({"ok": True, "queued": True},
                                  ensure_ascii=False)
            return json.dumps(res, ensure_ascii=False)
        return json.dumps({"error": f"未知工具 {name}"}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        logger.warning("tool %s failed: %s", name, e)
        return json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False)
