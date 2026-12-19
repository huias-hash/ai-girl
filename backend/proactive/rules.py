"""周期输入快照 + 规则预候选层（A 详设 §2.2/§2.3）。

快照与候选全部 0 AI、纯本地读。规则只产出"候选"，说不说、说什么由
AI 决策层判断——程序管确定性，AI 只管判断创造（约束 3：只传事实）。

时钟约定（与全库一致）：messages/events/proactive_log 的时间戳是 UTC
（SQLite CURRENT_TIMESTAMP），界面上由前端转本地显示；而"现在几点"
（深夜窗口/问候时段/待办 due_at）是用户体感的本地时间。
因此快照带双时钟：now_utc 对 DB 比较，now_local 对窗口与待办。
待办 due_at 由用户口语解析，按本地时间存。

自触发规避（PA-1）：快照读事件一律 actor != 'assistant'，
她自己的输出永不进触发输入。
"""
import json
import logging
import random
import re
from datetime import datetime, timedelta

from emotion import regressed, search_boost_value

logger = logging.getLogger(__name__)

TODO_GRACE_MIN = 15          # 到期后的提醒窗口（due ~ due+15min，DA-1）
_WORRY_PATTERNS = ["%烦%", "%难过%", "%压力%", "%累%", "%生病%", "%感冒%",
                   "%吵架%", "%失眠%", "%加班%", "%不舒服%"]

# 待办到期时间解析："提醒我明天9点开会" / "3点半" / "21:00" / "明天下午3点"
_TIME_RE = re.compile(r"(明天|后天|今天)?\s*(上午|中午|下午|晚上|夜间)?\s*"
                      r"(\d{1,2})\s*[点时:：]\s*(?:(\d{1,2})\s*分?)?(半)?")


def parse_due(text: str, now: datetime | None = None) -> datetime:
    """从用户话里解析待办到期时间；解析不出 → 2 小时后（宁早勿漏）。

    小时刻（<8 点）没写"上午/晚上"且时刻已过 → 按下午推（+12h），
    "下午3点半"是最常见的口语读法；仍已过 → 顺延明天。
    上午 12 点 → 0 点（午夜）；下午/晚上/中午 <12 → +12h。
    """
    now = now or datetime.now()
    m = _TIME_RE.search(text or "")
    if m:
        day_tag = m.group(1)
        meridiem = m.group(2)
        hour = int(m.group(3))
        minute = int(m.group(4)) if m.group(4) else (30 if m.group(5) else 0)
        if meridiem in ("下午", "晚上"):
            if 1 <= hour < 12:
                hour += 12
        elif meridiem == "中午":
            if 1 <= hour <= 10:
                hour += 12  # 中午1~10点 → 13~22点；11/12点保持
        elif meridiem in ("上午", "夜间"):
            if hour == 12:
                hour = 0  # 上午12点/夜间12点 → 午夜0点
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if day_tag == "明天":
                due += timedelta(days=1)
            elif day_tag == "后天":
                due += timedelta(days=2)
            elif due <= now:
                if meridiem is None and hour < 8:
                    due += timedelta(hours=12)  # "3点半"@10:00 → 15:30（无 meridiem 才推）
                if due <= now:
                    due += timedelta(days=1)
            return due
    return now + timedelta(hours=2)


def _parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s))
    except ValueError:
        return None


def build_snapshot(reader, session_id, cfg, now_utc: datetime | None = None,
                   now_local: datetime | None = None, game_busy: bool = False) -> dict:
    """每周期读一次的输入快照（全走只读连接，不写）。"""
    now_utc = now_utc or datetime.utcnow()
    now_local = now_local or datetime.now()
    since = (now_utc - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")

    todos = reader.query(
        "SELECT id, content, due_at FROM memories "
        "WHERE kind='todo' AND is_deleted=0 AND processed_for_proactive=0 "
        "AND due_at IS NOT NULL ORDER BY due_at LIMIT 10")
    todos_due = [{"id": t["id"], "content": t["content"], "due_at": t["due_at"]}
                 for t in todos if (_parse_dt(t["due_at"]) or now_local) <= now_local]

    last_user = reader.query_one(
        "SELECT id, content, timestamp FROM messages "
        "WHERE session_id=? AND role='user' AND is_deleted=0 ORDER BY id DESC LIMIT 1",
        (session_id,))
    last_proactive = reader.query_one(
        "SELECT action, content, created_at FROM proactive_log "
        "WHERE status='sent' ORDER BY id DESC LIMIT 1")
    recent_actions = [
        {"action": r["action"], "content": r["content"]}
        for r in reader.query(
            "SELECT action, content FROM proactive_log "
            "WHERE status='sent' ORDER BY id DESC LIMIT 3")]
    greeted_today = reader.query_one(
        "SELECT id FROM proactive_log WHERE action='greet' AND status='sent' "
        "AND created_at >= ? LIMIT 1", (since,)) is not None

    # PA-1：她自己的输出（actor='assistant'）永远不进触发输入
    events_recent = []
    for r in reader.query(
            "SELECT type, payload, created_at FROM events "
            "WHERE actor IS NULL OR actor != 'assistant' ORDER BY id DESC LIMIT 6"):
        try:
            payload = json.loads(r["payload"]) if r["payload"] else {}
        except (ValueError, TypeError):
            payload = {}
        brief = payload.get("message") or payload.get("summary") or ""
        events_recent.append({"type": r["type"], "brief": str(brief)[:80],
                              "created_at": r["created_at"]})

    worry = reader.query_one(
        "SELECT content FROM memories WHERE is_deleted=0 AND kind='fact' AND ("
        + " OR ".join("content LIKE ?" for _ in _WORRY_PATTERNS)
        + ") ORDER BY updated_at DESC LIMIT 1", tuple(_WORRY_PATTERNS))

    # D4 情感对主动行为的注入：loneliness/curiosity 抬升主动分享概率
    # （批5 G3 修补：经 emotion.regressed() 回归视图 + search_boost_value 同源
    # 公式——此前直查原始表绕过回归，旧值会永久生效）
    emotion_row = reader.query_one(
        "SELECT happiness, affection, loneliness, curiosity, playfulness, updated_at "
        "FROM emotion_state WHERE persona_id=?",
        (cfg.get("character.active_persona", "xiaoying"),))
    emotion = {"search_boost": 1.0}
    if emotion_row:
        hours = 0.0
        dt = _parse_dt(emotion_row["updated_at"])
        if dt is not None:
            hours = max(0.0, (now_utc - dt).total_seconds() / 3600.0)
        reg = regressed(dict(emotion_row), hours,
                        float(cfg.get("emotion.half_life_h", 6.0)))
        emotion["search_boost"] = search_boost_value(reg["loneliness"], reg["curiosity"])
        # 邀约游戏的情绪素材（2026-09-10 游戏批）：爱玩/想你让她更想开一局
        emotion["playfulness"] = reg["playfulness"]
        emotion["loneliness"] = reg["loneliness"]

    # 最近对局（邀约素材：翻旧账/复仇局，2026-09-10 游戏批）
    game_recent = []
    for r in reader.query(
            "SELECT game_type, outcome, ended_at FROM game_sessions "
            "WHERE status='settled' AND outcome IS NOT NULL ORDER BY id DESC LIMIT 3"):
        game_recent.append({"game": r["game_type"], "outcome": r["outcome"],
                            "ended_at": r["ended_at"]})

    # 想起你（09-11 批）：重要但最久没被触及的旧记忆，作"旧事重提"素材
    old_memories = [
        {"content": r["content"], "updated_at": r["updated_at"]}
        for r in reader.query(
            "SELECT content, updated_at FROM memories "
            "WHERE is_deleted=0 AND kind='fact' AND importance>=3 "
            "ORDER BY updated_at ASC LIMIT 5")]

    return {
        "now_utc": now_utc,
        "now_local": now_local,
        "todos_due": todos_due,
        "last_user_at": _parse_dt(last_user["timestamp"]) if last_user else None,
        "last_user_text": (last_user or {}).get("content") or "",
        "last_proactive_at": _parse_dt(last_proactive["created_at"]) if last_proactive else None,
        "last_proactive_action": (last_proactive or {}).get("action"),
        "recent_actions": recent_actions,
        "greeted_today": greeted_today,
        "events_recent": events_recent,
        "worry_memory": worry["content"] if worry else None,
        "game_busy": game_busy,
        "emotion": emotion,
        "game_recent": game_recent,
        "old_memories": old_memories,
    }


def _in_window(now: datetime, window) -> bool:
    """时段窗口（支持跨午夜，如 23:00~07:00）。window: [start, end] 'HH:MM' 或 [h1, h2] 小时。"""
    try:
        if all(isinstance(x, int) for x in window):
            start_h, end_h = window
            start, end = start_h * 60, end_h * 60
            cur = now.hour * 60 + now.minute
        else:
            sh, sm = map(int, str(window[0]).split(":"))
            eh, em = map(int, str(window[1]).split(":"))
            start, end = sh * 60 + sm, eh * 60 + em
            cur = now.hour * 60 + now.minute
    except (ValueError, TypeError, AttributeError):
        return False
    if start <= end:
        return start <= cur < end
    return cur >= start or cur < end  # 跨午夜


def in_night(now: datetime, cfg) -> bool:
    """深夜窗口（DA-5：只放行 high 且低频）。"""
    return _in_window(now, cfg.get("proactive.night_window", ["23:00", "07:00"]))


def precandidates(snapshot: dict, cfg, now_utc: datetime | None = None,
                  now_local: datetime | None = None) -> list[dict]:
    """规则预候选层（0 AI）：产出 [{action, urgency, hint}]。

    裁剪说明（已回写详设）：emotion_state 未建，关心规则暂以
    "24h 内存在烦恼类记忆"替代；搜索素材（share）由 loop.share_fn 供给。
    invite_game（她主动约一局，2026-09-10 游戏批落地）：概率×情绪倍率候选，
    概率随爱玩/想你抬升；素材带最近战绩（翻旧账/复仇局）。
    """
    now_utc = now_utc or snapshot.get("now_utc") or datetime.utcnow()
    now_local = now_local or snapshot.get("now_local") or datetime.now()
    actions = cfg.get("proactive.actions", {}) or {}
    out = []

    if actions.get("greet", True) and not snapshot.get("greeted_today") \
            and _in_window(now_local, cfg.get("proactive.greet_window", [6, 10])):
        out.append({"action": "greet", "urgency": "low",
                    "hint": "早上时间段，今天还没打过招呼"})

    away_hours = float(cfg.get("proactive.away_hours_thinking", 12))
    last_user = snapshot.get("last_user_at")
    if actions.get("thinking_about", True) and last_user \
            and (now_utc - last_user).total_seconds() >= away_hours * 3600:
        hours = (now_utc - last_user).total_seconds() / 3600
        out.append({"action": "thinking_about", "urgency": "medium",
                    "hint": f"距你上一次说话已经约 {hours:.0f} 小时"})

    if actions.get("comfort", True) and snapshot.get("worry_memory"):
        out.append({"action": "comfort", "urgency": "medium",
                    "hint": f"她记着一件让你烦心的事：{snapshot['worry_memory'][:60]}"})
    elif actions.get("comfort", True):
        # 情绪外显（09-11 批）：她自己低落时也会主动来求安慰，而不是闷着——
        # 概率门槛压低（默认 0.4），避免"每天都丧"的观感
        emo = snapshot.get("emotion") or {}
        if float(emo.get("happiness", 0.6)) < 0.35 \
                and random.random() < float(cfg.get("proactive.low_mood_reachout_probability", 0.4)):
            out.append({"action": "comfort", "urgency": "medium",
                        "hint": "她今天心情有点低落，想找用户说说话、讨个安慰"})

    # 想起你（09-11 批）：重要旧事随机重提——"突然想起你说过…"，比随机闲聊更有人味
    if actions.get("memory_echo", True) and snapshot.get("old_memories") \
            and random.random() < float(cfg.get("proactive.memory_echo_probability", 0.06)):
        mem = random.choice(snapshot["old_memories"])
        out.append({"action": "memory_echo", "urgency": "low",
                    "hint": f"突然想起一件事：{mem['content'][:60]}，想跟用户聊聊这个"})

    if actions.get("ambient", True) and snapshot.get("last_user_at") \
            and random.random() < float(cfg.get("proactive.ambient_probability", 0.1)):
        out.append({"action": "ambient", "urgency": "low",
                    "hint": "随便聊聊、说点生活感的小事"})

    # 主动搜索分享（S 详设 §2.1.5）：总闸开 + auto 开 + once 授权 + 概率
    # （D4：概率乘快照里的情绪倍率——loneliness/curiosity 高时她更想找话题分享）
    if cfg.get("search.enabled") and cfg.get("search.auto") \
            and str(cfg.get("search.confirm_mode", "once")) != "every" \
            and random.random() < float(cfg.get("search.proactive_probability", 0.15)) \
            * float((snapshot.get("emotion") or {}).get("search_boost", 1.0)):
        domains = cfg.get("search.interests") or []
        domain = random.choice(domains) if domains else "有意思的新鲜事"
        out.append({"action": "share", "urgency": "low",
                    "hint": f"想搜点「{domain}」的新鲜事分享给用户"})

    # 她主动约一局（06 §6.1 P2 / 2026-09-10 游戏批）：概率 × 爱玩/想你倍率；
    # 桌种按配置轮盘挑，素材带最近战绩（刚输给你 → 更想约复仇局）
    if actions.get("invite_game", True) and not snapshot.get("game_busy"):
        emo = snapshot.get("emotion") or {}
        playfulness = float(emo.get("playfulness", 0.5))
        loneliness = float(emo.get("loneliness", 0.3))
        boost = 1.0 + max(0.0, playfulness - 0.6) * 1.5 + max(0.0, loneliness - 0.5) * 1.5
        if random.random() < float(cfg.get("proactive.invite_probability", 0.08)) * boost:
            from games.rivalry import GAME_NAMES, WIN_OUTCOMES
            pool = list(cfg.get("proactive.invite_games") or list(GAME_NAMES))
            game = random.choice(pool) if pool else "blackjack"
            name = GAME_NAMES.get(game, game)
            # 素材必须同桌：game_recent 是跨桌最近一局，拿别桌战绩说
            # "想约{name}翻盘"是喂给决策模型的假事实
            last = next((g for g in (snapshot.get("game_recent") or [])
                         if g.get("game") == game), None)
            if last and last.get("outcome") in WIN_OUTCOMES:
                hint = (f"最近一局{name}输给了用户（{str(last.get('ended_at') or '')[:16]}），"
                        f"有点不服，想约一局{name}翻盘")
            elif last:
                hint = f"刚赢了用户一局{name}，兴致正高，想趁热再约一局{name}"
            else:
                hint = f"有点闲（爱玩/想你偏高），想约用户来一局{name}"
            out.append({"action": "invite_game", "urgency": "low",
                        "hint": hint, "game": game})

    return out
