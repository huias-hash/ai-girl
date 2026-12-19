"""卡牌战斗引擎（G2 详设）：纯规则状态机，零 IO。

数值与快照契约冻结于 需求/详细/G2卡牌战斗_详细设计.md §2/§5（v1，2026-08-30）。
- RNG 全部走 self._rng（random.Random，构造可注入 seed）——单测确定性覆盖各分支。
- 程序负责规则与随机数；AI 只在"她的回合"出决策 dict（§4 协议），
  程序校验合法性，非法 → fallback 启发式并标 fallback。
- 信息公平：她的手牌/牌堆顺序物理不出后端，快照只有 hand_count。
"""
import copy
import random

from .base import BaseGame, GameError, register_game

MAX_HP = 30
MAX_ENERGY = 4
RAMP_TURN = 9            # 终局加速触发回合（用户定案 2026-08-30：后期提速）
RAMP_CAP = 6             # 加速后能量上限（+2 且双方回满）
MAX_HAND = 7
START_HAND = 4
WHEEL_EVERY = 3          # 命运轮节奏：每 3 个回合必转一次
MAX_EXTRA_CARDS = 3      # 她单次决策最多连出的额外牌数
DESPERATE_THRESHOLD = 10

# 卡池（G2 §2.3，v1.3 用户定案 2026-09-11：删偷看、轻击 +1 供融合，总数仍 20）
CARD_DEFS = {
    "light":   {"name": "轻击", "cost": 0, "count": 7, "desc": "造成 3~4 伤害"},
    "heavy":   {"name": "重击", "cost": 2, "count": 4, "desc": "造成 6~8 伤害"},
    "shield":  {"name": "护盾", "cost": 1, "count": 3, "desc": "获得 6 护盾量（先扣护盾后扣血）"},
    "heal":    {"name": "治疗", "cost": 1, "count": 3, "desc": "回复 5~7 HP"},
    "disrupt": {"name": "干扰", "cost": 1, "count": 3, "desc": "随机弃掉她 1 张手牌"},
}
ATTACK_KINDS = ("light", "heavy")

# 融合（G2 v1.3 用户定案 2026-09-11）：手中同名（未精版）≥2 张 → 全部卷入熔成
# 1 张「·精」固定值版；0 费、不占出牌名额、不结束回合。产物数值 = 各张上限合计
# + 递增加成（第 2 张起每张 +2）；精版之间不可再融；灵场不阻止融合，
# 产物按原 kind 受禁牌约束。
FUSION_UNIT = {"light": 4, "heavy": 8, "shield": 6, "heal": 7}   # 各张上限基准
FUSION_STEP = 2                                                  # 第 2 张起每张加成
SHIELD_POOL = 6            # 原版护盾牌的护盾量（v1.3：完全格挡 → 护盾量池）


def fused_potency(kind: str, n: int) -> int:
    """·精产物数值：上限合计 + (n-1)×2（disrupt 不适用，弃牌数 = n）。"""
    return FUSION_UNIT[kind] * n + (n - 1) * FUSION_STEP
# 技能面板（G2 §2.4/§2.5）：每局限 1 次，另收能量；desperate 由 HP 阈值解锁；
# reroll 仅当本回合刚转出命运事件时可用
SKILL_DEFS = {
    "roulette": {"name": "轮盘", "cost": 1, "desc": "20% 下一击×2 / 50% 无事 / 30% 自伤5"},
    "allin":    {"name": "孤注一掷", "cost": 2, "desc": "40% 对她 14 / 60% 自伤 6"},
    "reroll":   {"name": "命运重骰", "cost": 1, "desc": "重转本回合的命运轮，替换事件"},
}
HERO_SKILLS = ("roulette", "allin", "desperate", "reroll")

# 命运轮 v1.2（用户定案 2026-08-30）：事件分即时/灵场两类。
# 灵场（aura）效果持续到下一次转盘（正好 3 回合），新转盘替换旧灵场。
WHEEL_EVENTS = {
    # 即时：结算一次立即生效
    "tax":    {"type": "instant", "name": "庄家收税", "desc": "双方各失 3 HP（双死=平局）"},
    "coin":   {"type": "instant", "name": "命运硬币", "desc": "随机一方回复 5 HP"},
    "surge":  {"type": "instant", "name": "能量涌动", "desc": "本回合方 +2 能量"},
    "shield": {"type": "instant", "name": "圣光庇护", "desc": "本回合方获得护盾"},
    "draw":   {"type": "instant", "name": "命运抽牌", "desc": "双方各抽 1 张"},
    # 灵场：持续到下次转盘
    "frenzy":     {"type": "aura", "name": "狂热之风", "desc": "双方攻击伤害 +2"},
    "weaken":     {"type": "aura", "name": "虚弱迷雾", "desc": "双方攻击伤害 -2（至少剩 1）"},
    "ban_shield": {"type": "aura", "name": "诅咒之地", "desc": "无法使用护盾牌"},
    "ban_heal":   {"type": "aura", "name": "枯竭之地", "desc": "无法使用治疗牌"},
    "ban_attack": {"type": "aura", "name": "停战协定", "desc": "无法使用攻击牌（轻击/重击）"},
    "chaos":      {"type": "aura", "name": "混乱漩涡", "desc": "打出任何牌都对对方额外造成 2~5 伤害"},
    "life_link":  {"type": "aura", "name": "生命链接", "desc": "攻击不再伤害，改为治疗对方等量 HP"},
}
_BAN_KINDS = {"ban_shield": "shield", "ban_heal": "heal"}      # 灵场 → 被禁卡 kind
_BAN_ATTACK = "ban_attack"

_OUTCOME_TEXT = {"win": "你赢了", "push": "同归于尽，平局", "lose": "你倒下了"}
_TX_BY_OUTCOME = {"win": "game_win", "push": "game_push", "lose": "game_lose"}
_SETTLE_COMMENT = {"win": "settle_win_user", "push": "settle_push", "lose": "settle_lose_user"}

_MAIN_ACTIONS = ("play_card", "discard_draw", "end_turn")


def _new_side() -> dict:
    return {"hp": MAX_HP, "energy": 0, "shield": 0, "double_mark": False,
            "desperate": False, "desperate_used": False,
            "skills_used": {"roulette": False, "allin": False, "reroll": False},
            "played": 0,
            "deck": [], "hand": [], "discard": []}


@register_game
class CardBattleGame(BaseGame):
    game_type = "cardbattle"
    display_name = "卡牌战斗"
    ai_decision_kind = "cardbattle"   # commentary.game_decide 分发键（G2 §6）

    def __init__(self, rng: random.Random | None = None):
        self._rng = rng or random.Random()
        self._phase = "betting"
        self._bet = 0
        self._you = _new_side()
        self._her = _new_side()
        self._turn = "you"
        self._turn_count = 0      # 回合计数（命运轮节奏/终局加速用）
        self._ramped = False      # 终局加速是否已触发
        self._fortune = None     # 最近一次命运轮事件（含 fresh 标记）
        self._aura = None        # 灵场 {kind,name,desc}：持续到下次转盘
        self._announce = None    # 舞台大横幅 {kind,text,side}（渲染醒目提示）
        self._recent = []        # 用户最近行动短标签（读牌嘴臭素材）
        self._outcome = None
        self._seq = 0
        self._card_seq = 0
        self._last_event = "start"
        self._bet_min = 10
        self._bet_max = 1000

    # ------------------------------------------------------------------
    # BaseGame 属性
    # ------------------------------------------------------------------
    @property
    def phase(self) -> str:
        return self._phase

    @property
    def is_active(self) -> bool:
        return self._phase not in ("settled", "abandoned")

    @property
    def db_bet(self) -> int:
        return self._bet

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def new_round(self, bet_min: int, bet_max: int) -> list[dict]:
        self._phase = "betting"
        self._bet = 0
        self._you = _new_side()
        self._her = _new_side()
        self._turn = "you"
        self._turn_count = 0
        self._ramped = False
        self._fortune = None
        self._aura = None
        self._announce = None
        self._recent = []
        self._outcome = None
        self._seq = 0
        self._last_event = "start"
        self._bet_min, self._bet_max = bet_min, bet_max
        return []

    def place_bet(self, amount: int, balance: int) -> list[dict]:
        if self._phase != "betting" or self._bet:
            raise GameError("invalid_state", "现在不是下注的时机")
        amount = self._validate_amount(amount)
        if not (self._bet_min <= amount <= self._bet_max):
            raise GameError("invalid_bet", f"下注要在 {self._bet_min}~{self._bet_max} 金币之间")
        if amount > balance:
            raise GameError("insufficient_balance", f"余额不够啦（当前 {balance}，最多押 {balance}）")

        self._bet = amount
        self._you["deck"] = self._build_deck()
        self._her["deck"] = self._build_deck()
        self._draw(self._you, START_HAND)
        self._draw(self._her, START_HAND)
        effects = [
            self._round_fx("user", "deal", result={"bet": amount}),
            {"kind": "tx", "type": "game_bet", "amount": -amount, "description": "卡牌战斗下注"},
            {"kind": "system", "text": f"🃏 卡牌战斗开局，押注 {amount} 金币"},
        ]
        # 你先手：回合开始流程（能量/命运轮/抽牌）此刻即发生
        effects += self._begin_turn("you")
        if self._phase != "settled":
            self._phase = "player_turn"
        self._last_event = "deal"
        if self._phase == "player_turn":
            effects.append({"kind": "comment", "event": "start"})
            # B3 台词接线（G2 §3 事件表）：发牌节点。deal 置于 start 之后——
            # service._process 顺序消费取最后一条台词源，同一动作只说一句
            # （牌刚发完，说「牌发好了」），天然节流
            effects.append({"kind": "comment", "event": "deal"})
        return effects

    def act(self, action: str, balance: int, params: dict | None = None) -> list[dict]:
        if self._phase != "player_turn":
            raise GameError("invalid_state", "现在不是可以这么做的时机")
        params = params if isinstance(params, dict) else {}
        if action in ("skill", "desperate"):
            sid = "desperate" if action == "desperate" else str(params.get("id", ""))
            return self._use_skill("you", sid)

        if action == "fuse":
            card = self._hand_card(self._you, params.get("index"))
            self._track_recent("融合")
            self._last_event = "fuse"
            _, fused = self._do_fuse("you", card)
            return fused

        if action == "play_card":
            card = self._hand_card(self._you, params.get("index"))
            self._check_banned(card["kind"])
            cost = self._escalated_cost(self._you, card["kind"])
            self._pay(self._you, cost)
            self._you["hand"].remove(card)
            self._you["discard"].append(card)
            self._you["played"] += 1
            effects = [self._round_fx("user", "play_card",
                                      params={"card": card["kind"], "cost": cost})]
            self._track_recent(CARD_DEFS[card["kind"]]["name"])
            self._last_event = "play_card"
            effects += self._apply_card("you", card)
            effects += self._chaos_tick("you")
            # B3 台词接线（G2 §3）：出牌吐槽。本动作直接终结对局（击杀/混乱
            # 收尾）时结算台词已占位，不再叠加动作吐槽
            if self._phase != "settled":
                effects.append({"kind": "comment", "event": "play"})
            # 多牌回合（用户定案 2026-08-30）：出牌不交棒，递增能量可连出；
            # 回合只能用「弃1抽1 / 结束回合」结束
            return effects
        if action == "discard_draw":
            card = self._hand_card(self._you, params.get("index"))
            self._you["hand"].remove(card)
            self._you["discard"].append(card)
            self._draw(self._you, 1)
            self._track_recent("弃1抽1")
            # B3 台词接线（G2 §3）：弃牌换新吐槽。置于 _pass_turn 之前——交棒
            # 瞬间若转出命运轮（每 3 回合）或绝境反噬结算，后入列的台词源在
            # service._process 取末条语义下天然压过本条
            effects = [self._round_fx("user", "discard_draw", params={"card": card["kind"]}),
                       {"kind": "comment", "event": "discard"}]
            self._last_event = "discard_draw"
            if self._phase != "settled":
                effects += self._pass_turn("you")
            return effects
        if action == "end_turn":
            effects = [self._round_fx("user", "end_turn")]
            effects += self._pass_turn("you")
            return effects
        raise GameError("unknown_action", "未知操作")

    def abandon(self) -> list[dict]:
        if not self.is_active:
            raise GameError("invalid_state", "这一局已经结束了")
        self._phase = "abandoned"
        self._last_event = "refund"
        effects = [self._round_fx("user", "abandon")]
        if self._bet:
            effects.append({
                "kind": "refund", "amount": self._bet,
                "summary": "卡牌战斗中途放弃，退还押注",
                "event_payload": {"game": self.game_type, "refund": self._bet},
                "system": f"🃏 对局已放弃，退还押注 {self._bet} 金币",
            })
        effects.append({"kind": "comment", "event": "abandon"})
        return effects

    # ------------------------------------------------------------------
    # 融合（G2 v1.3）
    # ------------------------------------------------------------------
    def _fused_label(self, kind: str, n: int) -> tuple[str, str]:
        """·精卡的（名称, 数值描述）。"""
        name = f"{CARD_DEFS[kind]['name']}·精"
        if kind in ("light", "heavy"):
            return name, f"造成 {fused_potency(kind, n)} 伤害"
        if kind == "shield":
            return name, f"护盾量 {fused_potency(kind, n)}"
        if kind == "heal":
            return name, f"回复 {fused_potency(kind, n)} HP"
        return name, f"随机弃掉她 {n} 张手牌"

    def _fuse_group(self, side: dict, kind: str) -> list[dict]:
        return [c for c in side["hand"] if c["kind"] == kind and not c.get("tier")]

    def _do_fuse(self, key: str, rep_card: dict) -> tuple[dict, list[dict]]:
        """融合执行：手中同名（未精版）≥2 张全部卷入 → 1 张·精固定值版。
        0 费、不占出牌名额、不结束回合；返回 (精版卡, 效果列表)。"""
        side = self._sides()[key]
        kind = rep_card["kind"]
        if rep_card.get("tier"):
            raise GameError("invalid_fuse", "精版是融合的终点，不能再融")
        group = self._fuse_group(side, kind)
        if len(group) < 2:
            raise GameError("invalid_fuse", "同名卡至少要 2 张才能融合")
        for c in group:
            side["hand"].remove(c)
        n = len(group)
        self._card_seq += 1
        fused = {"id": self._card_seq, "kind": kind, "tier": n}
        side["hand"].append(fused)
        name, value = self._fused_label(kind, n)
        self._announce = {"kind": "fusion", "side": key,
                          "text": f"融合！{name}（{value}）"}
        effects = [
            self._round_fx(key, "fusion", params={"card": kind, "tier": n},
                           result={"name": name, "value": value}),
            {"kind": "system",
             "text": f"⚗ {self._label(key)}将 {CARD_DEFS[kind]['name']}×{n} 融合成"
                     f"「{name}」——{value}！"},
        ]
        return fused, effects

    # ------------------------------------------------------------------
    # 她的决策协议（G2 §4）
    # ------------------------------------------------------------------
    def dealer_should_act(self) -> bool:
        return self._phase == "dealer_turn"

    def is_dealer_decision_legal(self, decision: dict) -> bool:
        """形状 + 规则双重校验（G2 §4.1）：卡在手/能量够（技能+主行动+连出按
        递增费用合并计费）/技能未用/绝境已解锁/融合组成立。任一不满足 →
        整个决策非法。"""
        if not isinstance(decision, dict):
            return False
        action = decision.get("action")
        if action not in _MAIN_ACTIONS:
            return False
        # 融合（v1.3）：fuse=同名牌组任一成员下标，先于技能/主行动执行；
        # 主行动下标按决策时刻手牌解析（融合后原卡消失则由精版顶替）
        fuse = decision.get("fuse")
        if fuse is not None:
            if isinstance(fuse, bool) or not isinstance(fuse, int) \
                    or not (0 <= fuse < len(self._her["hand"])):
                return False
            fcard = self._her["hand"][fuse]
            if fcard.get("tier") or len(self._fuse_group(self._her, fcard["kind"])) < 2:
                return False
        skill = decision.get("skill")
        skill_cost = 0
        if skill is not None:
            if skill not in HERO_SKILLS:
                return False
            if skill == "desperate":
                if self._her["desperate_used"] or self._her["hp"] > DESPERATE_THRESHOLD:
                    return False
            elif skill == "reroll":
                if self._her["skills_used"].get("reroll") or not self._fortune_fresh():
                    return False
            else:
                if self._her["skills_used"].get(skill):
                    return False
            skill_cost = SKILL_DEFS[skill]["cost"]
        card = decision.get("card")
        extras = decision.get("extra_cards") or []
        if action in ("play_card", "discard_draw"):
            if isinstance(card, bool) or not isinstance(card, int) \
                    or not (0 <= card < len(self._her["hand"])):
                return False
        if action != "play_card" and extras:
            return False   # 只有出牌主行动支持连出
        # 连出合法性：主牌 + extras 下标互不重复且按递增费用累计可付；灵场禁牌视为非法
        seq = []
        if action == "play_card":
            if not self._kind_allowed(self._her["hand"][card]["kind"]):
                return False
            seq.append(card)
        if isinstance(extras, list):
            for e in extras:
                if isinstance(e, bool) or not isinstance(e, int) \
                        or not (0 <= e < len(self._her["hand"])) or e in seq:
                    return False
                if not self._kind_allowed(self._her["hand"][e]["kind"]):
                    return False
                seq.append(e)
                if len(seq) > 1 + MAX_EXTRA_CARDS:
                    return False
        else:
            return False if extras else True
        total = skill_cost
        for k, idx in enumerate(seq):
            kind = self._her["hand"][idx]["kind"]
            total += CARD_DEFS[kind]["cost"] + self._her["played"] + k
        return self._her["energy"] >= total

    def apply_dealer_decision(self, decision: dict) -> list[dict]:
        """执行她的决策（service 已保证合法性；防御性再校验，非法部分静默跳过）。
        无论主行动是什么，她的回合在本次执行内结束（一次决策=一整个回合）。
        执行顺序：融合（v1.3，先于技能/出牌）→ 技能 → 主行动。"""
        if self._phase != "dealer_turn" or not self.is_dealer_decision_legal(decision):
            return []
        effects = []
        # 所有下标先按决策时刻手牌解析成卡对象（融合会移位手牌），再按
        # 融合 → 技能 → 主行动 的顺序执行；被融合卷走的牌由本组精版顶替
        fuse_card = None
        fuse_idx = decision.get("fuse")
        if fuse_idx is not None and isinstance(fuse_idx, int) \
                and 0 <= fuse_idx < len(self._her["hand"]):
            fuse_card = self._her["hand"][fuse_idx]
        action = decision["action"]
        order = [decision["card"]] + list(decision.get("extra_cards") or []) \
            if action == "play_card" else []
        seq_cards = [self._her["hand"][i] for i in order if i < len(self._her["hand"])]
        fused = None
        if fuse_card is not None:
            try:
                fused, fx = self._do_fuse("her", fuse_card)
                effects += fx
            except GameError:
                pass   # 防御：合法性已预检，理论不可达
        if decision.get("skill"):
            try:
                effects += self._use_skill("her", decision["skill"])
            except GameError:
                pass   # 防御：理论不可达（合法性已预检）
        if action == "play_card":
            # 被融合卷走的组员：同 kind 未精版 → 由刚融出的精版顶替出牌
            for card in seq_cards:
                if self._phase == "settled":
                    break
                target = card if card in self._her["hand"] else None
                if target is None and fused is not None \
                        and fused["kind"] == card["kind"] and fused in self._her["hand"] \
                        and not card.get("tier"):
                    target = fused
                if target is None:
                    break   # 防御：卡既不在手也无精版可顶替
                card = target
                if not self._kind_allowed(card["kind"]):
                    break   # 防御：灵场禁牌（合法性已预检，理论不可达）
                try:
                    self._pay(self._her, self._escalated_cost(self._her, card["kind"]))
                except GameError:
                    break   # 防御：理论不可达
                self._her["hand"].remove(card)
                self._her["discard"].append(card)
                self._her["played"] += 1
                effects.append(self._round_fx("her", "play_card",
                                              params={"card": card["kind"],
                                                      "tier": int(card.get("tier") or 0)}))
                self._last_event = "play_card"
                effects += self._apply_card("her", card)
                effects += self._chaos_tick("her")
            if not order:
                self._last_event = "turn_start"
        elif action == "discard_draw":
            card = self._her["hand"][decision["card"]]
            self._her["hand"].remove(card)
            self._her["discard"].append(card)
            self._draw(self._her, 1)
            effects.append(self._round_fx("her", "discard_draw", params={"card": card["kind"]}))
            self._last_event = "discard_draw"
        else:
            effects.append(self._round_fx("her", "end_turn"))
            self._last_event = "turn_start"
        if self._phase != "settled":
            effects += self._pass_turn("her")
        return effects

    def dealer_fallback_decision(self) -> dict:
        """程序兜底（G2 §4.2）：斩杀融合（同名 ≥2 可破护盾+HP 就融）→
        能打死就打死 → 保守输出 → 残血治疗 → 结束回合。
        多牌版本：主攻击后能量还够就连击（递增费用），不使用技能（保守），不弃牌；
        灵场禁牌直接跳过。攻击按精版威力降序出。"""
        her, you = self._her, self._you

        def _ok(kind: str) -> bool:
            return self._kind_allowed(kind)

        def _power(c: dict) -> int:
            if c["kind"] not in ATTACK_KINDS:
                return 0
            t = int(c.get("tier") or 0)
            return fused_potency(c["kind"], t) if t >= 2 else FUSION_UNIT[c["kind"]]

        # 斩杀融合：精版威力（含翻倍标记）≥ 对方 HP+护盾量 → 融合并打出
        for kind in ATTACK_KINDS:
            group = self._fuse_group(her, kind)
            if len(group) >= 2 and _ok(kind):
                power = fused_potency(kind, len(group)) * (2 if her["double_mark"] else 1)
                if power >= you["hp"] + int(you["shield"]):
                    idx = her["hand"].index(group[0])
                    return {"action": "play_card", "card": idx, "extra_cards": [],
                            "skill": None, "fuse": idx}
        attacks = [(i, c) for i, c in enumerate(her["hand"])
                   if c["kind"] in ATTACK_KINDS and _ok(c["kind"])]
        order, budget = [], her["energy"]
        for i, c in sorted(attacks,
                           key=lambda t: (-_power(t[1]), -CARD_DEFS[t[1]["kind"]]["cost"])):
            if len(order) > MAX_EXTRA_CARDS:
                break
            cost = CARD_DEFS[c["kind"]]["cost"] + her["played"] + len(order)
            if cost <= budget:
                order.append(i)
                budget -= cost
        if order:
            return {"action": "play_card", "card": order[0],
                    "extra_cards": order[1:], "skill": None}
        heals = [i for i, c in enumerate(her["hand"])
                 if c["kind"] == "heal" and _ok("heal")
                 and her["energy"] >= CARD_DEFS["heal"]["cost"] + her["played"]
                 and her["hp"] <= 12]
        if heals:
            return {"action": "play_card", "card": heals[0], "extra_cards": [], "skill": None}
        return {"action": "end_turn", "card": None, "extra_cards": [], "skill": None}

    # ------------------------------------------------------------------
    # 回合与结算
    # ------------------------------------------------------------------
    def _pass_turn(self, key: str) -> list[dict]:
        other = "her" if key == "you" else "you"
        if self._fortune:
            self._fortune["fresh"] = False   # 命运事件只在当次回合可重骰
        effects = self._begin_turn(other)
        if self._phase != "settled":
            self._phase = "dealer_turn" if other == "her" else "player_turn"
            self._last_event = "turn_start"
        return effects

    def _begin_turn(self, key: str) -> list[dict]:
        """回合开始：能量 → 终局加速（一次性）→ 绝境反噬 → 命运轮（每 3 回合）
        → 抽牌；重置本回合出牌计数。"""
        effects = []
        self._turn = key
        self._turn_count += 1
        side = self._sides()[key]
        # 终局加速后回能 +2（用户反馈 2026-09-05：+1 太慢）
        side["energy"] = min(self._energy_cap(), side["energy"] + (2 if self._ramped else 1))
        side["played"] = 0
        if self._turn_count == RAMP_TURN and not self._ramped:
            self._ramped = True
            for s in self._sides().values():
                s["energy"] = RAMP_CAP
            self._announce = {"kind": "skill", "side": key, "text": "终局加速！能量上限+2"}
            effects.append({"kind": "system",
                            "text": f"⚡ 终局加速！能量上限升至 {RAMP_CAP}，双方能量回满！"})
            effects.append(self._round_fx("system", "ramp",
                                          result={"cap": RAMP_CAP}))
        if side["desperate"] and side["hp"] > 0:
            side["hp"] = max(0, side["hp"] - 2)
            effects.append({"kind": "system",
                            "text": f"☠ 绝境反噬：{self._label(key)} 自伤 2 HP（剩 {side['hp']}）"})
            effects.append(self._round_fx("system", "desperate_tick",
                                          result={"side": key, "hp": side["hp"]}))
            if side["hp"] <= 0:
                effects += self._settle_effects("lose" if key == "you" else "win")
                return effects
        if self._turn_count % WHEEL_EVERY == 0:
            effects += self._spin_wheel(key)
            if self._phase == "settled":
                return effects
        # 回合开始抽牌提速（用户反馈 2026-09-05：1 张/回合手牌干涸；
        # 终局加速后 3 张进一步提速；牌堆空自动洗回弃牌堆见 _draw）
        self._draw(side, 3 if self._ramped else 2)
        effects.append(self._round_fx("system", "turn_start",
                                      params={"side": key}, result={"energy": side["energy"]}))
        return effects

    def _spin_wheel(self, owner: str) -> list[dict]:
        keys = list(WHEEL_EVENTS)
        ev = keys[int(self._rng.random() * len(keys))]
        dfn = WHEEL_EVENTS[ev]
        side, opp = self._sides()[owner], self._sides()["her" if owner == "you" else "you"]
        who = f"本回合方（{self._label(owner)}）"
        if dfn["type"] == "instant":
            self._aura = None   # 即时事件：清空旧灵场
        text = ""
        if ev == "tax":
            opp["hp"] = max(0, opp["hp"] - 3)
            side["hp"] = max(0, side["hp"] - 3)
            text = f"双方各失 3 HP（你 {self._you['hp']}，她 {self._her['hp']}）"
        elif ev == "coin":
            lucky = owner if self._rng.random() < 0.5 else ("her" if owner == "you" else "you")
            target = self._sides()[lucky]
            target["hp"] = min(MAX_HP, target["hp"] + 5)
            text = f"{self._label(lucky)}回复 5 HP"
        elif ev == "surge":
            side["energy"] = min(self._energy_cap(), side["energy"] + 2)
            text = f"{who}能量升至 {side['energy']}"
        elif ev == "shield":
            side["shield"] = int(side["shield"]) + SHIELD_POOL
            text = f"{who}获得 {SHIELD_POOL} 护盾量（当前 {side['shield']}）"
        elif ev == "draw":
            got_you, got_her = self._draw(self._you, 1), self._draw(self._her, 1)
            text = "双方各抽 1 张牌"
        elif dfn["type"] == "aura":
            # 灵场：替换旧灵场，持续到下次转盘（3 回合）
            self._aura = {"kind": ev, "name": dfn["name"], "desc": dfn["desc"]}
            text = dfn["desc"]
        self._fortune = {"event": ev, "name": dfn["name"],
                         "desc": dfn["desc"], "fresh": True, "type": dfn["type"]}
        if dfn["type"] == "aura":
            self._announce = {"kind": "wheel", "side": owner,
                              "text": f"{dfn['name']}·{dfn['desc']}"}
        else:
            self._announce = {"kind": "wheel", "side": owner,
                              "text": f"命运轮盘 · {dfn['name']}"}
        effects = [
            {"kind": "system", "text": f"🎡 命运轮盘·{dfn['name']}：{text}"},
            self._round_fx("system", "wheel", params={"event": ev, "side": owner},
                           result=dict(self._fortune)),
            {"kind": "comment", "event": "wheel"},
        ]
        if ev == "tax":
            if self._you["hp"] <= 0 and self._her["hp"] <= 0:
                effects += self._settle_effects("push")
            elif self._her["hp"] <= 0:
                effects += self._settle_effects("win")
            elif self._you["hp"] <= 0:
                effects += self._settle_effects("lose")
        return effects

    # ------------------------------------------------------------------
    # 卡牌与技能
    # ------------------------------------------------------------------
    def _apply_card(self, key: str, card: dict) -> list[dict]:
        other = "her" if key == "you" else "you"
        side, opp = self._sides()[key], self._sides()[other]
        kind = card["kind"]
        tier = int(card.get("tier") or 0)
        name = (f"{CARD_DEFS[kind]['name']}·精" if tier >= 2
                else CARD_DEFS[kind]["name"])
        if kind in ("light", "heavy"):
            roll = fused_potency(kind, tier) if tier >= 2 else (
                self._rint(3, 4) if kind == "light" else self._rint(6, 8))
            hp_dmg, absorbed, healed = self._attack(side, opp, roll)
            if healed:
                self._announce = {"kind": "heal", "side": key,
                                  "text": f"生命链接：治疗{self._label(other)} {hp_dmg}"}
                return [{"kind": "system",
                         "text": f"💚 生命链接：{self._label(key)}的{name}治疗了{self._label(other)} "
                                 f"{hp_dmg} HP（剩 {opp['hp']}）"}]
            if absorbed and hp_dmg <= 0:
                self._announce = {"kind": "block", "side": key,
                                  "text": f"{name}被护盾吸收！"}
                return [{"kind": "system",
                         "text": f"🛡 {self._label(key)}的{name}被护盾吸收了"
                                 f"（护盾余 {opp['shield']}）"}]
            extra = f"，穿透护盾 {absorbed}" if absorbed else ""
            self._announce = {"kind": "attack", "side": key,
                              "text": f"{self._label(key)}的{name} · {hp_dmg} 伤害"}
            return [{"kind": "system",
                     "text": f"⚔ {self._label(key)}打出{name}，{extra}"
                             f"对{self._label(other)}造成 {hp_dmg} 伤害（剩 {opp['hp']}）"}
                    ] + self._check_death()
        if kind == "shield":
            gain = fused_potency("shield", tier) if tier >= 2 else SHIELD_POOL
            side["shield"] = int(side["shield"]) + gain
            self._announce = {"kind": "shield", "side": key,
                              "text": f"护盾量 +{gain}（当前 {side['shield']}）"}
            return [{"kind": "system",
                     "text": f"🛡 {self._label(key)}获得 {gain} 护盾量（当前 {side['shield']}）"}]
        if kind == "heal":
            amount = fused_potency("heal", tier) if tier >= 2 else self._rint(5, 7)
            side["hp"] = min(MAX_HP, side["hp"] + amount)
            self._announce = {"kind": "heal", "side": key, "text": f"治疗 +{amount}"}
            return [{"kind": "system",
                     "text": f"💚 {self._label(key)}回复 {amount} HP（{side['hp']}/{MAX_HP}）"}]
        # disrupt：弃牌数 = 精版层级（原版 1 张）
        n = tier if tier >= 2 else 1
        self._announce = {"kind": "disrupt", "side": key, "text": f"干扰弃牌 ×{n}"}
        victims = self._sample(opp["hand"], n)
        for v in victims:
            opp["hand"].remove(v)
            opp["discard"].append(v)
        if victims:
            return [{"kind": "system",
                     "text": f"✂ {self._label(key)}干扰成功，弃掉了对方 {len(victims)} 张手牌"}]
        return [{"kind": "system", "text": f"✂ {self._label(key)}发动干扰，但对方没有手牌"}]

    def _attack(self, attacker: dict, defender: dict, roll: int) -> tuple[int, int, bool]:
        """攻击结算（G2 v1.3 护盾量制）：先乘翻倍，再叠灵场修正（狂热+2 / 虚弱-2，
        至少 1）；护盾池先吸收、溢出穿透进 HP；生命链接下不造成伤害，改为治疗
        对方等量 HP。返回 (进入 HP 的伤害, 护盾吸收量, 是否为治疗)。"""
        dmg = roll * (2 if attacker["double_mark"] else 1)
        attacker["double_mark"] = False
        if self._aura and self._aura["kind"] == "frenzy":
            dmg += 2
        if self._aura and self._aura["kind"] == "weaken":
            dmg -= 2
        dmg = max(1, dmg)
        if self._aura and self._aura["kind"] == "life_link":
            healed = min(dmg, MAX_HP - defender["hp"])
            defender["hp"] = defender["hp"] + healed
            return healed, 0, True
        absorbed = min(int(defender["shield"]), dmg)
        defender["shield"] = int(defender["shield"]) - absorbed
        hp_dmg = dmg - absorbed
        if hp_dmg > 0:
            defender["hp"] = max(0, defender["hp"] - hp_dmg)
        return hp_dmg, absorbed, False

    def _use_skill(self, key: str, sid: str) -> list[dict]:
        side = self._sides()[key]
        if sid == "desperate":
            if side["desperate_used"]:
                raise GameError("skill_unavailable", "绝境技已经用过了")
            if side["hp"] > DESPERATE_THRESHOLD:
                raise GameError("skill_unavailable", "HP 高于 10，绝境技还未解锁")
            side["desperate_used"] = True
            side["desperate"] = True
            side["double_mark"] = True   # 不可叠加规则：已有标记则浪费
            self._announce = {"kind": "desperate", "side": key,
                              "text": "背水一战！下一击×2"}
            if key == "you":
                self._track_recent("绝境")
            return [{"kind": "system",
                     "text": f"🔥 {self._label(key)}发动绝境技「背水一战」：下一击×2，但每个自己的回合开始自伤 2！"},
                    self._round_fx(key, "desperate"),
                    {"kind": "comment", "event": "desperate"}]
        if sid == "reroll":
            if side["skills_used"].get("reroll"):
                raise GameError("skill_unavailable", "命运重骰本局已经用过了")
            if not self._fortune_fresh():
                raise GameError("skill_unavailable", "现在没有命运事件可重骰")
            side["skills_used"]["reroll"] = True
            cost = SKILL_DEFS["reroll"]["cost"]
            if side["energy"] < cost:
                raise GameError("card_unaffordable", f"能量不够（需要 {cost}）")
            side["energy"] -= cost
            effects = [self._round_fx(key, "skill", params={"skill": sid}),
                       {"kind": "system",
                        "text": f"🎲 {self._label(key)}发动命运重骰，轮盘重新转动…"}]
            effects += self._spin_wheel(key)
            return effects
        if sid not in SKILL_DEFS:
            raise GameError("skill_unavailable", "未知技能")
        if side["skills_used"].get(sid):
            raise GameError("skill_unavailable", "这个技能本局已经用过了")
        cost = SKILL_DEFS[sid]["cost"]
        if side["energy"] < cost:
            raise GameError("card_unaffordable", f"能量不够（需要 {cost}）")
        side["energy"] -= cost
        side["skills_used"][sid] = True
        effects = [self._round_fx(key, "skill", params={"skill": sid})]
        other = "her" if key == "you" else "you"
        if sid == "roulette":
            r = self._rng.random()
            if r < 0.2:
                side["double_mark"] = True
                self._announce = {"kind": "skill", "side": key, "text": "轮盘大赢！下一击×2"}
                effects.append({"kind": "system",
                                "text": f"🎲 轮盘大赢！{self._label(key)}的下一击伤害×2"})
            elif r < 0.7:
                self._announce = {"kind": "skill", "side": key, "text": "轮盘…什么都没发生"}
                effects.append({"kind": "system", "text": "🎲 轮盘转了转…什么都没发生"})
            else:
                side["hp"] = max(0, side["hp"] - 5)
                self._announce = {"kind": "skill", "side": key, "text": "轮盘爆了！自伤 5"}
                effects.append({"kind": "system",
                                "text": f"🎲 轮盘爆了！{self._label(key)}自伤 5 HP（剩 {side['hp']}）"})
                effects += self._check_death()
        else:  # allin
            r = self._rng.random()
            if r < 0.4:
                hp_dmg, absorbed, healed = self._attack(side, self._sides()[other], 14)
                if healed:
                    self._announce = {"kind": "skill", "side": key,
                                      "text": f"生命链接：治疗{self._label(other)} {hp_dmg}"}
                    effects.append({"kind": "system",
                                    "text": f"💚 生命链接：孤注一掷治疗了{self._label(other)} {hp_dmg} HP"})
                elif absorbed >= 14:
                    self._announce = {"kind": "skill", "side": key, "text": "孤注一掷被护盾吸收！"}
                    effects.append({"kind": "system",
                                    "text": f"🎲 孤注一掷被护盾吸收！（{self._label(key)}白亏 2 能量）"})
                else:
                    extra = f"（护盾吸收 {absorbed}）" if absorbed else ""
                    self._announce = {"kind": "skill", "side": key,
                                      "text": "孤注一掷！14 伤害"}
                    effects.append({"kind": "system",
                                    "text": f"🎲 孤注一掷命中！{self._label(other)}受到 14 伤害{extra}"
                                            f"（剩 {self._sides()[other]['hp']}）"})
                    effects += self._check_death()
            else:
                side["hp"] = max(0, side["hp"] - 6)
                self._announce = {"kind": "skill", "side": key, "text": "孤注一掷失手…自伤 6"}
                effects.append({"kind": "system",
                                "text": f"🎲 孤注一掷失手！{self._label(key)}自伤 6 HP（剩 {side['hp']}）"})
                effects += self._check_death()
        if key == "you" and self._phase != "settled":
            self._track_recent(SKILL_DEFS[sid]["name"])
            # B3 台词接线（G2 §3）：用户技能吐槽。前置分支早退的绝境有自己的
            # desperate 事件、命运重骰由转出的 wheel 事件占话筒，此处只接
            # 轮盘/孤注一掷；自伤致死已结算（settled）时让位结算台词
            effects.append({"kind": "comment", "event": "skill"})
        return effects

    def _check_death(self) -> list[dict]:
        if self._you["hp"] <= 0 and self._her["hp"] <= 0:
            return self._settle_effects("push")
        if self._you["hp"] <= 0:
            return self._settle_effects("lose")
        if self._her["hp"] <= 0:
            return self._settle_effects("win")
        return []

    # ------------------------------------------------------------------
    # 结算效果（终态守卫在 economy.settle 的事务里，引擎只产意图）
    # ------------------------------------------------------------------
    def _settle_effects(self, outcome: str) -> list[dict]:
        self._phase = "settled"
        self._outcome = outcome
        self._last_event = "settle"
        payout = self._bet * 2 if outcome == "win" else (self._bet if outcome == "push" else 0)
        delta = payout - self._bet
        summary = (f"她 vs 你 · {self.display_name} · {_OUTCOME_TEXT[outcome]}，"
                   f"押注{self._bet}，净变动{delta:+d}")
        return [
            self._round_fx("system", "settle", result={"outcome": outcome, "payout": payout}),
            {"kind": "settle", "outcome": outcome, "payout": payout,
             "summary": summary,
             "event_payload": {"game": self.game_type, "outcome": outcome,
                               "bet": self._bet, "payout": payout, "delta": delta},
             "tx_type": _TX_BY_OUTCOME[outcome],
             "system": f"🃏 {_OUTCOME_TEXT[outcome]}：{delta:+d} 金币".replace("+0", "0"),
             "memory": {"content": summary, "importance": 2.5},
             "comment": {"event": _SETTLE_COMMENT[outcome]},
         }]

    # ------------------------------------------------------------------
    # 状态对外
    # ------------------------------------------------------------------
    def state_payload(self, balance: int) -> dict:
        """渲染快照契约 v1（G2 §5，字段冻结）。信息公平：her.hand 物理不出后端。"""
        you, her = self._you, self._her
        cap = self._energy_cap()
        payload = {
            "active": self.is_active,
            "game_type": self.game_type,
            "phase": self._phase,
            "bet": self._bet,
            "balance": balance,
            "bet_min": self._bet_min,
            "bet_max": self._bet_max,
            "you": {
                "hp": you["hp"], "max_hp": MAX_HP,
                "energy": you["energy"], "max_energy": cap,
                "shield": you["shield"], "double_mark": you["double_mark"],
                "desperate": you["desperate"],
                "desperate_ready": (not you["desperate_used"]
                                    and you["hp"] <= DESPERATE_THRESHOLD),
                "skills": dict(you["skills_used"]),
                "hand": [self._hand_payload(c) for c in you["hand"]],
                "deck": len(you["deck"]), "discard": len(you["discard"]),
                "recent": list(self._recent),
                "played": you["played"],
            },
            "her": {
                "hp": her["hp"], "max_hp": MAX_HP,
                "energy": her["energy"], "max_energy": cap,
                "shield": her["shield"], "double_mark": her["double_mark"],
                "desperate": her["desperate"],
                "skills": dict(her["skills_used"]),
                "hand_count": len(her["hand"]),
                "deck": len(her["deck"]), "discard": len(her["discard"]),
                "played": her["played"],
            },
            "fortune": dict(self._fortune) if self._fortune else None,
            "aura": dict(self._aura) if self._aura else None,
            "wheel_in": WHEEL_EVERY - (self._turn_count % WHEEL_EVERY),
            "announce": dict(self._announce) if self._announce else None,
            "result": self._outcome if self._phase == "settled" else None,
            "result_info": None,
            "seq": self._seq,
            "last_event": self._last_event,
        }
        if self._phase == "settled":
            payout = self._bet * 2 if self._outcome == "win" else \
                (self._bet if self._outcome == "push" else 0)
            payload["result_info"] = {"payout": payout, "delta": payout - self._bet,
                                      "balance": balance}
        return payload

    def state_text(self, viewer: str = "her") -> str:
        """给她看的文字局面。反幻觉（用户反馈 2026-08-30）：全部用无歧义的
        第三人称标签——「用户（你的对手）」与「你」，她手上的牌明确标注
        "还没打出去"，避免她把自己手里的牌说成对方打出的牌。
        公平红线：用户的手牌内容永不出现。"""
        if self._phase == "betting":
            return "（卡牌战斗对局等待用户下注中）"
        if not self.is_active:
            return ""
        you, her = self._you, self._her

        def _flags(s: dict) -> str:
            f = []
            if int(s["shield"]) > 0:
                f.append(f"护盾量{s['shield']}")
            if s["double_mark"]:
                f.append("下一击×2")
            if s["desperate"]:
                f.append("绝境中")
            return "，".join(f) if f else "无"

        # 手牌按「名称(费用)×张数」归并，精版单列
        counts: dict[str, int] = {}
        specials: list[str] = []
        for c in her["hand"]:
            tier = int(c.get("tier") or 0)
            dfn = CARD_DEFS[c["kind"]]
            if tier >= 2:
                nm, val = self._fused_label(c["kind"], tier)
                specials.append(f"{nm}(费用{dfn['cost']}，{val})")
            else:
                counts[c["kind"]] = counts.get(c["kind"], 0) + 1
        parts = [f"{CARD_DEFS[k]['name']}({CARD_DEFS[k]['cost']}费)×{n}" if n > 1
                 else f"{CARD_DEFS[k]['name']}({CARD_DEFS[k]['cost']}费)"
                 for k, n in counts.items()]
        hand_txt = "、".join(parts + specials) or "（空）"
        lines = [
            "=== 卡牌战斗 · 公开局面（以下是事实，说话时不要虚构未发生的事）===",
            f"【用户（你的对手）】HP {you['hp']}/{MAX_HP}，能量 {you['energy']}/{self._energy_cap()}，"
            f"本回合已出 {you['played']} 张，状态：{_flags(you)}",
            f"【你】HP {her['hp']}/{MAX_HP}，能量 {her['energy']}/{self._energy_cap()}，"
            f"本回合已出 {her['played']} 张，状态：{_flags(her)}",
            f"【你手上还没打出去的牌（只有你能看）】{hand_txt}",
        ]
        if self._aura:
            lines.append(f"【命运灵场（持续到下次转盘）】{self._aura['name']}——{self._aura['desc']}")
        if self._recent:
            lines.append("【用户近期行动记录】" + " → ".join(self._recent))
        if self._fortune:
            fresh = "（本回合刚转出，可被「命运重骰」替换）" if self._fortune.get("fresh") else ""
            lines.append(f"【命运轮盘】每 {WHEEL_EVERY} 个回合转一次；"
                         f"最近事件：{self._fortune['name']}——{self._fortune['desc']}{fresh}")
        else:
            lines.append(f"【命运轮盘】每 {WHEEL_EVERY} 个回合转一次，"
                         f"还有 {WHEEL_EVERY - (self._turn_count % WHEEL_EVERY)} 个回合转动。")
        if self._phase == "dealer_turn":
            lines.append(
                "【融合规则】同名卡 ≥2 张时，可在决策里加 \"fuse\":<该组任一成员下标> "
                "把它们全部熔成 1 张「·精」固定值版（0 费、不占出牌、不结束回合）："
                "轻击·精 2张=10/3张=16 伤害，重击·精 2张=18/3张=28，护盾·精=护盾量 14/22，"
                "治疗·精=回 16/25，干扰·精=弃 2/3 张。想融合后立刻打出，就把主行动 card "
                "填成该组任一成员的下标，程序会替你打出精版。")
            lines.append(
                "现在轮到你整回合行动：可以先融合、用技能，再出一张牌（想连出就在 extra_cards "
                "里一次说清，第 2 张起每张额外 +1 能量），不出牌就选 end_turn 结束回合。"
                "必须做出选择。")
        else:
            lines.append("用户正在行动。")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 快照（崩溃恢复）
    # ------------------------------------------------------------------
    def to_snapshot(self) -> dict:
        # 深拷贝：_you/_her 内含 hand/deck/discard 等嵌套 list/dict，
        # _fortune/_aura/_announce/_recent 同理，原地变更会污染快照。
        return {
            "phase": self._phase, "bet": self._bet,
            "you": copy.deepcopy(self._you), "her": copy.deepcopy(self._her),
            "turn": self._turn, "turn_count": self._turn_count,
            "ramped": self._ramped,
            "fortune": copy.deepcopy(self._fortune),
            "aura": copy.deepcopy(self._aura), "announce": copy.deepcopy(self._announce),
            "recent": copy.deepcopy(self._recent), "outcome": self._outcome,
            "seq": self._seq, "card_seq": self._card_seq,
            "last_event": self._last_event,
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "CardBattleGame":
        g = cls()
        g._phase = snap["phase"]
        g._bet = snap["bet"]
        g._you = copy.deepcopy(snap["you"])
        g._her = copy.deepcopy(snap["her"])
        g._turn = snap.get("turn", "you")
        g._turn_count = snap.get("turn_count", 0)
        g._ramped = snap.get("ramped", False)
        g._fortune = copy.deepcopy(snap.get("fortune"))
        g._aura = copy.deepcopy(snap.get("aura"))
        g._announce = copy.deepcopy(snap.get("announce"))
        g._recent = copy.deepcopy(snap.get("recent", []))
        g._outcome = snap.get("outcome")
        g._seq = snap.get("seq", 0)
        g._card_seq = snap.get("card_seq", 0)
        g._last_event = snap.get("last_event", "start")
        g._bet_min = snap.get("bet_min", 10)
        g._bet_max = snap.get("bet_max", 1000)
        return g

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _sides(self) -> dict:
        return {"you": self._you, "her": self._her}

    def _label(self, key: str) -> str:
        return "你" if key == "you" else "她"

    def _build_deck(self) -> list:
        deck = []
        for kind, dfn in CARD_DEFS.items():
            for _ in range(dfn["count"]):
                self._card_seq += 1
                deck.append({"id": self._card_seq, "kind": kind})
        self._rng.shuffle(deck)
        return deck

    def _draw(self, side: dict, n: int) -> None:
        for _ in range(n):
            if len(side["hand"]) >= MAX_HAND:
                return
            if not side["deck"]:
                if not side["discard"]:
                    return
                side["deck"] = side["discard"]
                side["discard"] = []
                self._rng.shuffle(side["deck"])
            side["hand"].append(side["deck"].pop())

    def _sample(self, cards: list, n: int) -> list:
        pool = list(cards)
        self._rng.shuffle(pool)
        return pool[:n]

    def _rint(self, lo: int, hi: int) -> int:
        return lo + int(self._rng.random() * (hi - lo + 1))

    def _hand_card(self, side: dict, index) -> dict:
        if isinstance(index, bool) or not isinstance(index, int) \
                or not (0 <= index < len(side["hand"])):
            raise GameError("invalid_card", "没有这张牌")
        return side["hand"][index]

    def _escalated_cost(self, side: dict, kind: str) -> int:
        """多牌递增费用（用户定案）：本回合第 k 张牌 = 印刷费用 + (k-1)。"""
        return CARD_DEFS[kind]["cost"] + side["played"]

    def _energy_cap(self) -> int:
        return RAMP_CAP if self._ramped else MAX_ENERGY

    def _check_banned(self, kind: str) -> None:
        """灵场禁牌（用户定案 v1.2）：诅咒之地禁盾、枯竭之地禁疗、停战协定禁攻。"""
        if not self._kind_allowed(kind):
            aura = self._aura["name"] if self._aura else "命运灵场"
            raise GameError("card_banned", f"命运灵场【{aura}】：这张牌暂时无法使用")

    def _kind_allowed(self, kind: str) -> bool:
        if not self._aura:
            return True
        if self._aura["kind"] in _BAN_KINDS:
            return kind != _BAN_KINDS[self._aura["kind"]]
        if self._aura["kind"] == _BAN_ATTACK:
            return kind not in ATTACK_KINDS
        return True

    def _chaos_tick(self, key: str) -> list[dict]:
        """混乱漩涡灵场：打出任何牌都对对方额外造成 2~5 伤害。"""
        if not (self._aura and self._aura["kind"] == "chaos") or self._phase == "settled":
            return []
        other = "her" if key == "you" else "you"
        opp = self._sides()[other]
        dmg = self._rint(2, 5)
        opp["hp"] = max(0, opp["hp"] - dmg)
        return [{"kind": "system",
                 "text": f"🌀 混乱漩涡：{self._label(other)}额外受到 {dmg} 伤害（剩 {opp['hp']}）"}
                ] + self._check_death()

    def _fortune_fresh(self) -> bool:
        return bool(self._fortune and self._fortune.get("fresh"))

    def _pay(self, side: dict, cost: int) -> None:
        if side["energy"] < cost:
            extra = f"（含连击加价 {side['played']}⚡）" if side["played"] else ""
            raise GameError("card_unaffordable", f"能量不够（需要 {cost}{extra}）")
        side["energy"] -= cost

    def _track_recent(self, label: str) -> None:
        self._recent.append(label)
        if len(self._recent) > 6:
            self._recent = self._recent[-6:]

    def _hand_payload(self, card: dict) -> dict:
        kind = card["kind"]
        dfn = CARD_DEFS[kind]
        tier = int(card.get("tier") or 0)
        if tier >= 2:
            name, value = self._fused_label(kind, tier)
            return {"id": card["id"], "kind": kind, "cost": dfn["cost"],
                    "tier": tier, "name": name, "desc": value}
        return {"id": card["id"], "kind": kind, "cost": dfn["cost"],
                "tier": 0, "name": dfn["name"], "desc": dfn["desc"]}

    def _validate_amount(self, amount):
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise GameError("invalid_bet", f"下注金额无效（{self._bet_min}~{self._bet_max}）")
        if isinstance(amount, float):
            if amount != amount or amount in (float("inf"), float("-inf")) or not amount.is_integer():
                raise GameError("invalid_bet", "下注金额要是整数")
        try:
            return int(amount)
        except (TypeError, ValueError, OverflowError):
            raise GameError("invalid_bet", f"下注金额无效（{self._bet_min}~{self._bet_max}）")

    def _round_fx(self, actor: str, action: str, params: dict = None,
                  result: dict = None) -> dict:
        self._seq += 1
        return {"kind": "round", "seq": self._seq, "actor": actor, "action": action,
                "params": params, "result": result}
