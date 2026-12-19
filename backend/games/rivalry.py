"""胜负史（翻旧账）与情绪→打法文本（2026-09-10 用户定案"游戏想法"批）。

- 战绩不建新表：game_sessions.outcome（status='settled'）就是事实源，现查现算，
  零迁移零双写。文本供三处注入：她的决策 prompt、结算台词背景、赛后闲聊。
- 情绪块把 emotion_state 五维翻译成"打法倾向"指令（只影响风格，禁止放水/作弊——
  用户"势均力敌"定案：她不能故意输）。
- 本模块纯读 + 纯函数，零 IO 写、零 LLM。
"""

# 结算 outcome → 用户胜负归类（与 service._CHAIN_* 同口径，抽来这里公用）
WIN_OUTCOMES = {"win", "player_blackjack", "dealer_bust"}
LOSE_OUTCOMES = {"lose", "player_bust", "dealer_blackjack"}

GAME_NAMES = {"blackjack": "21点", "cardbattle": "卡牌战斗", "match3": "消除战斗",
              "pachinko": "弹珠对决", "fishing": "钓鱼对决", "dice": "骰子对决"}

_ALLOWED_GAMES = tuple(GAME_NAMES)

# ---- 邀约链单源（A4 游戏修复批 2026-10-04）----
# 她能约的桌 = GAME_NAMES 键序。config.proactive.invite_games 默认值（保持不动）、
# proactive.decider 的 _GAMES 校验集与 _SCHEMA_HINT 的 game 枚举、agent_tools 的
# invite_game 工具枚举三处照此派生，防四处各说各话（旧 decider 写死三桌——决策
# 模型看不见弹珠/钓鱼，照候选填合法桌被 parse 归空当幻觉；旧工具枚举写别名词
# match2048——注册键其实是 "2048"，照描述传参必被 GAME_REGISTRY 守卫拒绝）。
# GAME_REGISTRY 里的 "2048" 不进邀约链（单人消闲桌，她不约）；「五桌键名=注册键
# 逐字一致」由 tests/test_agent.py（GAME_REGISTRY 实况）、tests/test_proactive.py 守卫。
INVITE_GAMES: tuple = tuple(GAME_NAMES)


def invite_games_enum() -> str:
    """桌种枚举行："blackjack(21点)/cardbattle(卡牌战斗)/..."（GAME_NAMES 序）。

    给 invite_game 工具描述用：键名=注册键逐字可传，括号中文名帮模型对上桌。"""
    return "/".join(f"{key}({name})" for key, name in GAME_NAMES.items())


def classify_outcome(outcome: str) -> str:
    """'win'|'lose'|'push'|'unknown'（未知 outcome 视为未知，不计入胜负）。"""
    if outcome in WIN_OUTCOMES:
        return "win"
    if outcome in LOSE_OUTCOMES:
        return "lose"
    if outcome == "push":
        return "push"
    return "unknown"


def normalize_game(game) -> str:
    g = str(game or "").strip().lower()
    return g if g in _ALLOWED_GAMES else ""


def history_text(reader, game_type: str) -> str:
    """该桌战绩块（给她的提示词）：总局数/双方胜负/最近走势/当前连胜方与上头提示。

    无任何已结算对局返回空串（第一次玩不硬编战绩）。"""
    rows = reader.query(
        "SELECT outcome FROM game_sessions WHERE game_type=? AND status='settled' "
        "ORDER BY id DESC LIMIT 50", (game_type,))
    if not rows:
        return ""
    wins = losses = pushes = 0
    recent: list[str] = []
    for r in rows:
        c = classify_outcome(r["outcome"])
        if c == "win":
            wins += 1
        elif c == "lose":
            losses += 1
        elif c == "push":
            pushes += 1
        if c != "unknown":
            recent.append(c)
    if not recent:
        return ""
    total = wins + losses + pushes
    cn = {"win": "胜", "lose": "负", "push": "平"}
    parts = [f"【你们玩{GAME_NAMES.get(game_type, game_type)}的战绩】共 {total} 局："
             f"用户 {wins} 胜 / 你 {losses} 胜"
             + (f" / 平 {pushes}" if pushes else "") + "。"]
    if len(recent) >= 2:
        parts.append("最近几局（新的在前）：" + "".join(cn[c] for c in recent[:8]) + "。")
    streak_kind, streak_len = _streak(recent)
    if streak_len >= 2:
        if streak_kind == "win":
            # recent 以用户视角计：用户连胜 = 她在连败
            parts.append(f"你现在被用户连赢 {streak_len} 局——你有点上头、很不服，"
                         "这局明显更想赢回来（按你的性格表达，不许耍赖改结果）。")
        else:
            parts.append(f"你已经连赢用户 {streak_len} 局——占着上风，"
                         "语气难免得意，但也知道运气随时会转头。")
    return "\n".join(parts)


def _streak(recent: list[str]) -> tuple[str, int]:
    """从最新往回数连续同结果：（kind, 长度）；空表返回 ("", 0)。"""
    if not recent:
        return "", 0
    first = recent[0]
    n = 1
    while n < len(recent) and recent[n] == first:
        n += 1
    return first, n


def mood_text(emotion: dict | None) -> str:
    """情绪块（给她的决策/台词提示词）：五维 → 打风倾向。无情绪系统返回空串。

    铁律：只影响风格与冲动度，绝不允许放水、故意输或作弊（用户"势均力敌"定案）。"""
    if not emotion:
        return ""
    cn = {"happiness": "开心", "affection": "亲近", "loneliness": "想你",
          "curiosity": "好奇", "playfulness": "爱玩"}
    dims = " / ".join(f"{cn[k]} {float(emotion.get(k, 0)):.1f}" for k in cn)
    tips: list[str] = []
    happiness = float(emotion.get("happiness", 0.6))
    playfulness = float(emotion.get("playfulness", 0.5))
    loneliness = float(emotion.get("loneliness", 0.3))
    if happiness < 0.35:
        tips.append("心情不佳，牌桌上没耐心，更容易上头、冒险")
    if playfulness > 0.7:
        tips.append("玩心很重，爱做大胆花哨的操作")
    if loneliness > 0.5:
        tips.append("有点想你，想快点赢到你的注意力，打法偏激进")
    if float(emotion.get("affection", 0.45)) > 0.7:
        tips.append("心情很松弛，牌风自信从容")
    guide = ("（".join(tips) and "现在：" + "；".join(tips) + "。") or ""
    return (f"【她现在的状态】{dims}。{guide}"
            "打法会跟着心情走，但不许放水、不许故意输、不许作弊。")
