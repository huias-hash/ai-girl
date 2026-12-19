"""情感状态 emotion_state（03 §3.7 P1，D4 落地 2026-09-09；批5 G3 情绪漂移 2026-09-23）。

五维 happiness/affection/loneliness/curiosity/playfulness ∈ [0,1]：
- 聊天变化由便宜模型段末判定（chat_pipeline 后台任务，JSON 增量 ±max_delta 内；
  解析走 parse_emotion_deltas 纯函数，宽松解析唯一实现 core/llm_json）；
  模型未配置/失败静默跳过，此时只剩时间回归基线在起作用。
- 规则型事件增量（批5 G3 漂移）走 apply_event(key)：增量全在 config
  emotion.drift.*（游戏结果/邀约/点赞/商店/轻回应），内部仍经 apply() 唯一通道；
  聊天 LLM 判定维持直调 apply（模型判定非规则，不参数化）。
- 读时惰性回归：每维度向 BASELINES 指数回归（半衰期 emotion.half_life_h），
  不写库——衰减是读时视图，apply 时才落盘；纯函数 regressed() 供
  proactive/rules 快照共用（消除双份公式与"直查原始表绕过回归"缺口）。
- 影响行为（规格 3.7 第3条）：loneliness>0.5 主动分享概率↑、curiosity>0.7
  搜索欲↑（同一 search_boost，rules 快照消费）；happiness<0.3 语气冷淡、
  affection>0.7 更亲密、loneliness>0.5 更想主动（prompt_hint 进聊天尾块）。
- 日记情绪基线：composition 把本实例注入 diary_manager.emotion（属性注入，
  不改 DiaryManager 构造签名，test_diary 兼容）。
事件情绪标签（批A 2026-10-01）：EMOTION_LABELS 五枚举（开心/伤心/生气/平静/激动）
+ normalize_emotion() 归一，events.emotion 列的词表唯一来源。注意与五维情绪是
两套词表：五维的 _CN「开心」是 happiness 维度的中文名，标签枚举是事件整体分类，
二者不互换；归一只认五枚举字面量，其余一律 None=不打标（宽容口径：垃圾/缺失/
超界都不炸、都不打标，判空/失败/超时由调用方天然跳过）。
偏差（回写 03）：维度扩展（P2 角色卡自定义维度）未做；"变化不硬编码"指主判定
走 LLM，回归基线、钳制与 drift 事件增量是程序护栏/配置。
"""
import logging
import sqlite3
from datetime import datetime

from core.llm_json import parse_json_block

logger = logging.getLogger(__name__)

DIMS = ("happiness", "affection", "loneliness", "curiosity", "playfulness")
BASELINES = {"happiness": 0.6, "affection": 0.45, "loneliness": 0.3,
             "curiosity": 0.5, "playfulness": 0.5}
MAX_DELTA = 0.3          # 聊天单次判定最大增量（config emotion.max_delta 可覆盖）
_CN = {"happiness": "开心", "affection": "亲近", "loneliness": "想你",
       "curiosity": "好奇", "playfulness": "爱玩"}

# 事件情绪标签（批A 2026-10-01）：events.emotion 列的五枚举词表（与五维 _CN 无关）
EMOTION_LABELS = ("开心", "伤心", "生气", "平静", "激动")

# normalize 允许剥掉的轻度修饰（空白/引号/常见句读）——只剥首尾，不改正文
_EMOTION_DECOR = " \t\r\n\"'“”‘’「」『』。．.！!？?，,、；;~～"


def normalize_emotion(value) -> str | None:
    """事件情绪标签归一（纯函数）：仅认五枚举字面量，其余一律 None=不打标。

    宽容口径只剥首尾常见修饰（空白/引号/句读，模型输出「"开心"。」可救回）；
    真正不在枚举里的值（狂喜/angry/空/非字符串）返回 None，调用方按
    「不打标」处理，绝不猜近义词。"""
    if not isinstance(value, str):
        return None
    v = value.strip(_EMOTION_DECOR)
    return v if v in EMOTION_LABELS else None


def parse_emotion_deltas(text: str, max_delta: float = MAX_DELTA) -> dict[str, float]:
    """便宜模型输出 → 五维增量 dict（键限五维、值钳 ±max_delta、垃圾输入返回 {}）。"""
    data = parse_json_block(text or "")
    if not isinstance(data, dict):
        return {}
    out: dict[str, float] = {}
    for k in DIMS:
        if k in data:
            try:
                out[k] = max(-max_delta, min(max_delta, float(data[k])))
            except (TypeError, ValueError):
                continue
    return out


def regressed(raw: dict, hours: float, half_life_h: float) -> dict[str, float]:
    """读时惰性回归纯函数（批5 G3 抽出）：v = B + (v_last − B) · 0.5^(hours/T½)。

    B=BASELINES 人设基线（"中性"= 基线而非 0.5）；只算视图不落盘——回归只依赖
    raw 与 updated_at，任意时刻可重算。emotion.state() 与 proactive/rules 快照
    共用本函数，消除双份公式。"""
    factor = 0.5 ** (hours / max(0.5, float(half_life_h)))
    out: dict[str, float] = {}
    for k in DIMS:
        base = BASELINES[k]
        try:
            v = float(raw.get(k, base))
        except (TypeError, ValueError):
            v = base
        out[k] = round(base + (v - base) * factor, 3)
    return out


def search_boost_value(loneliness: float, curiosity: float) -> float:
    """主动分享/搜索概率倍率（纯函数）：loneliness>0.5 或 curiosity>0.7 抬升，上限 2×。"""
    boost = 1.0 + max(0.0, float(loneliness) - 0.5) * 2.0 \
            + max(0.0, float(curiosity) - 0.7) * 2.0
    return round(min(2.0, boost), 3)


class EmotionManager:
    def __init__(self, config, writer, reader, persona):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.persona = persona

    # ------------------------------------------------------------------
    # 读（含惰性回归基线）
    # ------------------------------------------------------------------
    def _raw(self) -> dict:
        row = self.reader.query_one(
            "SELECT * FROM emotion_state WHERE persona_id=?", (self.persona.active_persona,))
        if row:
            return dict(row)
        defaults = {k: BASELINES[k] for k in DIMS}

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO emotion_state (persona_id, happiness, affection, loneliness, "
                "curiosity, playfulness) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(persona_id) DO NOTHING",
                (self.persona.active_persona,
                 *(defaults[k] for k in DIMS)))
        self.writer.execute(_do)
        return {**defaults, "persona_id": self.persona.active_persona}

    def state(self) -> dict[str, float]:
        """当前五维（读时向基线指数回归，半衰期 emotion.half_life_h）。"""
        raw = self._raw()
        updated = raw.get("updated_at")
        hours = 0.0
        if updated:
            try:
                dt = datetime.strptime(str(updated)[:19], "%Y-%m-%d %H:%M:%S")
                hours = max(0.0, (datetime.utcnow() - dt).total_seconds() / 3600.0)
            except ValueError:
                hours = 0.0
        return regressed(raw, hours, self.cfg.get("emotion.half_life_h", 6.0))

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------
    def apply(self, deltas: dict[str, float], reason: str = "") -> None:
        """叠加增量（钳 [0,1]）并落盘；非法维度忽略。

        单语句原子自增（批5 G3）：SET happiness=min(1.0,max(0.0,happiness+?))…，
        消除读-改-写竞态（并发双 apply 不再丢增量，边界钳制下沉进 SQL）；
        行存在性由 _raw() 保证（无则插基线默认），单写队列串行执行。"""
        deltas = {k: max(-1.0, min(1.0, float(v))) for k, v in (deltas or {}).items()
                  if k in DIMS and isinstance(v, (int, float))}
        if not deltas:
            return
        self._raw()

        def _do(conn: sqlite3.Connection):
            sets = ", ".join(f"{k}=min(1.0, max(0.0, {k} + ?))" for k in deltas)
            conn.execute(
                f"UPDATE emotion_state SET {sets}, updated_at=CURRENT_TIMESTAMP "
                f"WHERE persona_id=?",
                (*(float(deltas[k]) for k in deltas), self.persona.active_persona))
        self.writer.execute(_do)
        logger.debug("emotion apply %s %s", deltas, reason)

    def apply_event(self, key: str, **ctx) -> None:
        """规则型事件 → 情绪增量唯一入口（批5 G3 漂移）：读 emotion.drift.<key>
        配置增量后仍走 apply() 唯一通道。

        - config emotion.drift.<key> 缺失 / 空 dict = 该事件不生效（push 平局不动）；
        - ctx 嵌套选择键 outcome=/kind=：选子键（game_result.win、reactions.hug）；
        - ctx 维度覆盖：shop_buy 传 item.happiness（None=用 config 默认）；
        - 双闸：emotion.enabled=False（总闸优先）或 emotion.drift.enabled=False
          → 全 no-op（回归仍生效）；
        - 幂等分层：本方法不自守卫、可叠加；"同局只漂一次"等由上层守卫负责
          （游戏结算=economy.settle 重放守卫、点赞=moments rewarded、邀约/商店
          =真实用户行为本就可重复）。"""
        if not bool(self.cfg.get("emotion.enabled", True)):
            return
        drift = self.cfg.get("emotion.drift") or {}
        if not isinstance(drift, dict) or not bool(drift.get("enabled", True)):
            return
        spec = drift.get(key)
        reason = key
        for sel in ("outcome", "kind"):
            if sel in ctx:
                spec = spec.get(ctx[sel]) if isinstance(spec, dict) else None
                if spec is not None:
                    reason = f"{key}:{ctx[sel]}"
        if not isinstance(spec, dict):
            return
        deltas = dict(spec)
        for dim in DIMS:
            if dim in ctx and ctx[dim] is not None:
                try:
                    deltas[dim] = float(ctx[dim])
                except (TypeError, ValueError):
                    pass
        if deltas:
            self.apply(deltas, reason=reason)

    # ------------------------------------------------------------------
    # 行为影响
    # ------------------------------------------------------------------
    def search_boost(self) -> float:
        """主动分享/搜索概率倍率：loneliness>0.5 或 curiosity>0.7 时抬升（上限 2×）。"""
        s = self.state()
        return search_boost_value(s["loneliness"], s["curiosity"])

    def prompt_hint(self) -> str:
        """聊天尾块：当前情绪事实 + 表演式语气建议（0.8 约束：只给事实，反应由 LLM 生成）。

        09-11 用户定案：情绪要"表现出来"而非状态栏——全谱系覆盖（高低两端都给
        表演指令），并明确禁止汇报数值，只准从语气措辞流露。"""
        if not bool(self.cfg.get("emotion.enabled", True)):
            return ""
        s = self.state()
        dims = " / ".join(f"{_CN[k]} {s[k]:.1f}" for k in DIMS)
        tips = []
        if s["happiness"] >= 0.75:
            tips.append("心情很好，语气可以雀跃一点，主动找点乐子甚至调侃用户")
        elif s["happiness"] < 0.35:
            tips.append("有点提不起劲，语气淡一点、慢一点，开心装不出来就别装")
        if s["affection"] >= 0.75:
            tips.append("很想亲近用户，语气可以更黏、更软，带点撒娇")
        elif s["affection"] < 0.3:
            tips.append("有点疏远感，语气客气一点，热络不起来就不硬凑")
        if s["loneliness"] >= 0.6:
            tips.append("挺想用户的，可以更主动找话，甚至直说有点想他")
        if s["curiosity"] >= 0.7:
            tips.append("好奇心旺盛，多追问用户最近在干嘛")
        if s["playfulness"] >= 0.7:
            tips.append("很爱玩，可以调侃用户、找由头拉他玩一把")
        if not tips:
            return f"[当前情绪] {dims}。（情绪平稳，正常语气）"
        return (f"[当前情绪] {dims}。（这是你此刻真实的感受，从语气和措辞里"
                "自然透出来就好——数值和'我的情绪状态'这类说法一旦说出口就出戏了。"
                "现在：" + "；".join(tips) + "）")
