"""骰子对决引擎（G7 详设，2026-12-09 用户拍板）。纯同步零 IO 状态机。

- 三层悬念：红骰明牌（行动点 1~6）/ 白骰 ×5 暗摆（攻·防·术三槽）/ 同时翻开。
- 中线拔河 21 格（-10~+10，初始 0=正中）：每回合同时翻开算净差，净差推标记，
  标记被推到某方端点即终局（该方输赢见「§3.4 口径裁定」），不回绕。
- 拨骰 ×3 整局不恢复（重投必接受 / 翻转=7-原值）；术槽用后下回合红骰 -1（最低 1）。
- 确定性：全部随机出自 random.Random(派生种子)——roll 用 f"{seed}:roll:{round}"，
  她的摆法 f"{seed}:her:{round}"，玩家重投 f"{seed}:reroll:{round}:{n}"；
  seed 进快照，快照不存 rng 状态（规避 G9 P16 setstate JSON 往返坑）。
- 效果清单只用 base.py 词表（round/tx/settle/refund/system/memory/comment），
  settle 恒带 tx_type（G9 P18）；动作路径零 LLM（她的暗摆走 _dealer_loop 后台任务）。

§3.4 口径裁定（文档自相矛盾处，按 §14 自决并记录）：
  原文同时写了「net>0（你占优）→ 标记向你那一端移动」与「标记被推到己方端点 = 输」，
  两条互斥（占优却推进到己方端点告负）。本实现取拔河语义：**占优方把标记拉向自己那一端，
  标记到己方端点即己方赢**——net>0 → rope 增大（+ 为你的端），rope=+10 → 你赢；
  net<0 → rope 减小，rope=-10 → 她赢。两处口径已回写详设 §3.4 与 §5.4。

状态机：betting → rolling(她在暗摆) → placing(你暗摆) → reveal(翻开展示) → rolling…→ settled
  phase 属性：rolling→"dealer_turn"；placing/reveal→"player_turn"（service.action 硬检查点）。
  展示窗口：ready 后停在 reveal（last_result 可看），客户端播完翻开演出发 act="cont"
  进下一回合（照弹珠台 dropping→draft 的展示窗先例；零新 WS 消息类型）。
"""
import copy
import random

from .base import BaseGame, GameError, register_game

# ======================================================================
# 规则常量（G7 §3；改动须同步详设/渲染器/单测三处）
# ======================================================================
WHITE_N = 5                 # 每人白骰颗数
RED_FACES = 6               # 六面骰
ROPE_SPAN = 10              # 中线可动范围 ±10（共 21 格，初始 0=正中）
ART_MAX = 1                 # 术槽最多 1 颗
NUDGES = 3                  # 拨骰整局 3 颗，不恢复
ROUND_CAP = 30              # 回合上限，仍未分出胜负 → 平局（防死循环）
SLOTS = ("atk", "def", "art")

MULT_T1, MULT_T2 = 6, 8     # 1~6 回合 ×1；7~8 ×2；9+ ×3（不设上限）

_TX_BY_OUTCOME = {"win": "game_win", "push": "game_push", "lose": "game_lose"}

# 她的打风 → 候选权重（情绪只改权重不改合法摆法；键词由 service._mood_key 收敛）
_MOOD_WEIGHTS = {
    "normal": {"all_in": 1.0, "steady": 1.0, "gamble": 1.0},
    "savage": {"all_in": 1.45, "gamble": 1.25, "steady": 0.55},
    "gentle": {"steady": 1.35, "gamble": 0.85, "all_in": 0.65},
}

# 候选三套（预算恒等 = 她的行动点；语义不出点数/槽位细节）
_CAND_TYPES = ("all_in", "steady", "gamble")


def mult_of(round_no: int) -> int:
    """回合倍率（G7 §3.5）：1~6 ×1，7~8 ×2，9+ ×3，不设上限。"""
    if round_no <= MULT_T1:
        return 1
    if round_no <= MULT_T2:
        return 2
    return 3


def cells_of(net: int, round_no: int) -> int:
    """推线格数 = ⌈|net|/2⌉ × 倍率（G7 §3.3）；net==0 不动。"""
    if net == 0:
        return 0
    return ((abs(net) + 1) // 2) * mult_of(round_no)


def resolve(my_dice, my_slots, her_dice, her_slots) -> dict:
    """同时翻开的结算（G7 §3.3）：纯函数，单测直接对账。"""
    def total(dice, idxs):
        return sum(dice[i] for i in idxs)

    my_atk = total(my_dice, my_slots["atk"])
    my_def = total(my_dice, my_slots["def"])
    my_art = total(my_dice, my_slots["art"])
    her_atk = total(her_dice, her_slots["atk"])
    her_def = total(her_dice, her_slots["def"])
    her_art = total(her_dice, her_slots["art"])

    atk_clash = min(my_atk, her_atk)                # 攻对撞抵消
    my_atk_left = my_atk - atk_clash
    her_atk_left = her_atk - atk_clash

    push_to_her = max(0, my_atk_left - her_def)      # 我的攻撞她的防
    push_to_me = max(0, her_atk_left - my_def)       # 她的攻撞我的防

    art_clash = min(my_art, her_art)                # 术对术抵消
    push_to_her += my_art - art_clash               # 术余量无视防
    push_to_me += her_art - art_clash

    net = push_to_her - push_to_me                  # 双向推力净差（拔河语义）
    return {
        "my_atk": my_atk, "her_atk": her_atk,
        "my_def": my_def, "her_def": her_def,
        "my_art": my_art, "her_art": her_art,
        "atk_clash": atk_clash, "art_clash": art_clash,
        "push_to_her": push_to_her, "push_to_me": push_to_me, "net": net,
    }


@register_game
class DiceGame(BaseGame):
    game_type = "dice"
    display_name = "骰子对决"
    ai_decision_kind = "dice"     # commentary.game_decide 分发键（G7 §4.1）

    def __init__(self):
        self._phase = "betting"   # betting|rolling|placing|reveal|settled|abandoned
        self._bet = 0
        self._bet_min, self._bet_max = 10, 1000
        self._seed = None
        self._round = 1
        self._rope = 0            # + 为你的端（net>0 增大），±10 端点即终局
        # 红骰（明牌）
        self._red_mine = 0
        self._red_hers = 0
        # 白骰（暗摆前的点数）
        self._my_dice = [0] * WHITE_N
        self._her_dice = [0] * WHITE_N
        # 槽位（下标数组）
        self._my_slots = {k: [] for k in SLOTS}
        self._her_slots = None
        self._my_placed = False
        # 拨骰
        self._my_nudges = NUDGES
        self._her_nudges = NUDGES
        self._her_nudges_pub = NUDGES   # 她「公开可见」的剩余数（翻开前不透露本回合用量）
        self._my_nudged_round = False
        self._her_nudged_round = False
        self._reroll_n = 0              # 全局重投序号（派生种子 {n}）
        # 术副作用（本回合是否用了术 → 下回合红骰 -1）
        self._my_art_last = False
        self._her_art_last = False
        # 她的候选与决策
        self._cands = None
        self._picked_no = None
        # 展示 / 终局
        self._last_result = None
        self._outcome = None
        self._summary = ""
        self._seq = 0
        self._last_event = "start"
        self._fallback_used = False
        self._rivalry_hint = ""
        self._her_mood = "normal"

    # ------------------------------------------------------------------
    # BaseGame 属性
    # ------------------------------------------------------------------
    @property
    def phase(self) -> str:
        if self._phase in ("betting", "settled", "abandoned"):
            return self._phase
        if self._phase == "rolling":
            return "dealer_turn"
        return "player_turn"      # placing / reveal

    @property
    def is_active(self) -> bool:
        return self._phase not in ("settled", "abandoned")

    @property
    def db_bet(self) -> int:
        return self._bet

    def setup(self, params: dict) -> None:
        """开局选项（种子/翻旧账提示/她的打风；service.start / bet 路径透传）。"""
        if not isinstance(params, dict):
            return
        if params.get("seed") is not None:
            self._seed = int(params["seed"]) % (10 ** 12)
        if params.get("rivalry_hint"):
            self._rivalry_hint = str(params["rivalry_hint"])[:120]
        if params.get("her_mood"):
            self._her_mood = str(params["her_mood"])[:20]

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def new_round(self, bet_min: int, bet_max: int) -> list:
        self._bet_min, self._bet_max = bet_min, bet_max
        return []

    def place_bet(self, amount: int, balance: int) -> list:
        if self._phase != "betting" or self._bet:
            raise GameError("invalid_state", "现在不是下注的时机")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise GameError("invalid_bet", f"下注金额无效（{self._bet_min}~{self._bet_max}）")
        if isinstance(amount, float):
            if not amount.is_integer():
                raise GameError("invalid_bet", "下注金额要是整数")
            amount = int(amount)
        if not (self._bet_min <= amount <= self._bet_max):
            raise GameError("invalid_bet", f"下注要在 {self._bet_min}~{self._bet_max} 金币之间")
        if amount > balance:
            raise GameError("insufficient_balance", f"余额不够啦（当前 {balance}）")
        self._bet = amount
        if self._seed is None:
            self._seed = random.randrange(10 ** 9)
        self._roll_round()
        self._phase = "rolling"
        self._last_event = "bet"
        effects = [
            self._round_fx("user", "bet", params={"bet": amount}),
            {"kind": "tx", "type": "game_bet", "amount": -amount,
             "description": "骰子对决下注"},
            {"kind": "system",
             "text": f"🎲 骰子对决开局：中线拔河先到端点者胜，押注 {amount} 金币。"
                     f"第 1 回合红骰：你 {self._red_mine} / 她 {self._red_hers}。"},
        ]
        self._maybe_roll_comment(effects)
        return effects

    def abandon(self) -> list:
        if not self.is_active:
            raise GameError("invalid_state", "这一局已经结束了")
        self._phase = "abandoned"
        self._last_event = "abandon"
        self._cands = None
        effects = [self._round_fx("user", "abandon")]
        if self._bet:
            effects.append({
                "kind": "refund", "amount": self._bet,
                "summary": f"骰子对决中途放弃，退还押注 {self._bet}",
                "event_payload": {"game": self.game_type, "refund": self._bet},
                "system": f"🎲 对局已放弃，退还押注 {self._bet} 金币",
            })
        effects.append({"kind": "comment", "event": "abandon"})
        return effects

    # ------------------------------------------------------------------
    # 玩家动作（G7 §5.2 词表：place / nudge / ready；+cont 展示窗续行）
    # ------------------------------------------------------------------
    def act(self, action: str, balance: int, params: dict | None = None) -> list:
        if self._phase in ("settled", "abandoned"):
            raise GameError("invalid_state", "这一局已经结束了")
        if self._phase == "betting":
            raise GameError("invalid_state", "先下注再开始")
        if self._phase == "rolling":
            raise GameError("invalid_state", "她还在暗摆，稍等一下")
        if action == "place":
            return self._do_place(params or {})
        if action == "nudge":
            return self._do_nudge(params or {})
        if action == "ready":
            return self._do_ready()
        if action == "cont":
            return self._do_cont()
        raise GameError("unknown_action", f"未知动作 {action}")

    def _do_place(self, params: dict) -> list:
        if self._phase != "placing":
            raise GameError("invalid_state", "现在不能摆骰")
        budget = min(self._red_mine, WHITE_N)
        slots = {k: [] for k in SLOTS}
        used = []
        for key in SLOTS:
            raw = params.get(key, [])
            if raw is None:
                raw = []
            if not isinstance(raw, (list, tuple)):
                raise GameError("invalid_place", f"{key} 槽要传下标数组")
            idxs = []
            for i in raw:
                if isinstance(i, bool) or not isinstance(i, int):
                    raise GameError("invalid_place", "骰子下标必须是整数")
                if not 0 <= i < WHITE_N:
                    raise GameError("invalid_place", f"骰子下标越界（0~{WHITE_N - 1}）")
                if i in used or i in idxs:
                    raise GameError("invalid_place", "同一颗骰子不能摆两次")
                idxs.append(i)
            if key == "art" and len(idxs) > ART_MAX:
                raise GameError("invalid_place", "术槽最多放 1 颗")
            slots[key] = idxs
            used.extend(idxs)
        if len(used) > budget:
            raise GameError("invalid_place",
                            f"这回合行动点只有 {self._red_mine}，最多摆 {budget} 颗")
        self._my_slots = slots
        self._my_placed = True
        self._last_event = "place"
        a, d, r = len(slots["atk"]), len(slots["def"]), len(slots["art"])
        return [
            self._round_fx("user", "place", params={"atk": slots["atk"],
                                                    "def": slots["def"],
                                                    "art": slots["art"]}),
            {"kind": "system",
             "text": f"🎲 你摆好了 {a + d + r} 颗（攻 {a} / 防 {d} / 术 {r}），"
                     f"行动点 {self._red_mine}"},
        ]

    def _do_nudge(self, params: dict) -> list:
        if self._phase != "placing":
            raise GameError("invalid_state", "只能在暗摆阶段拨骰")
        if self._my_nudges <= 0:
            raise GameError("no_nudge", "拨骰已经用完了（整局 3 颗不恢复）")
        kind = params.get("kind")
        if kind not in ("reroll", "flip"):
            raise GameError("invalid_nudge", "拨骰要么重投要么翻转")
        idx = params.get("idx")
        if isinstance(idx, bool) or not isinstance(idx, int):
            raise GameError("invalid_nudge", "要指定一颗白骰（下标 0~4）")
        if not 0 <= idx < WHITE_N:
            raise GameError("invalid_nudge", f"骰子下标越界（0~{WHITE_N - 1}）")
        old = self._my_dice[idx]
        if kind == "reroll":
            self._reroll_n += 1
            rng = random.Random(f"{self._seed}:reroll:{self._round}:{self._reroll_n}")
            new = rng.randint(1, RED_FACES)     # 结果必须接受
        else:
            new = RED_FACES + 1 - old           # 7 - 原值
        self._my_dice[idx] = new
        self._my_nudges -= 1
        self._my_nudged_round = True
        self._last_event = "nudge"
        label = "重投" if kind == "reroll" else "翻转"
        return [
            self._round_fx("user", "nudge",
                           params={"kind": kind, "idx": idx},
                           result={"old": old, "new": new, "nudges_left": self._my_nudges}),
            {"kind": "system",
             "text": f"🎯 {label}了第 {idx + 1} 颗白骰：{old} → {new}"
                     f"（拨骰剩 {self._my_nudges} 颗）"},
            {"kind": "comment", "event": "dice:flip"},
        ]

    def _do_ready(self) -> list:
        if self._phase != "placing":
            raise GameError("invalid_state", "现在还没到就绪的时候")
        # 她暗摆若因异常未落（正常流程 _dealer_loop 已落），按兜底补
        if self._her_slots is None:
            self._apply_candidate(self.dealer_fallback_decision()["pick"], fallback=True)
        res = self._compute_reveal()
        self._last_result = res
        self._her_nudges_pub = self._her_nudges      # 翻开后她的用量才公开
        self._phase = "reveal"
        self._last_event = "ready"
        # 术副作用：本回合用了术 → 下回合红骰 -1（最低 1）
        self._my_art_last = bool(self._my_slots["art"])
        self._her_art_last = bool(self._her_slots["art"])
        effects = [
            self._round_fx("user", "ready", result=dict(res)),
            {"kind": "system",
             "text": f"🎲 第 {self._round} 回合翻开：净差 {res['net']:+d}，"
                     f"中线 {res['rope_before']:+d} → {res['rope_after']:+d}"
                     f"（{res['cells']} 格，×{res['mult']}）"},
        ]
        outcome = self._outcome_of()
        if outcome:
            effects += self._settle_effects()
            return effects
        if res["net"] > 0 and res["rope_after"] >= ROPE_SPAN - 2:
            effects.append({"kind": "comment", "event": "dice:edge"})
        elif res["net"] < 0 and res["rope_after"] <= -ROPE_SPAN + 2:
            effects.append({"kind": "comment", "event": "dice:edge"})
        elif self._my_nudged_round or self._her_nudged_round:
            effects.append({"kind": "comment", "event": "dice:flip"})
        else:
            effects.append({"kind": "comment", "event": "dice:reveal"})
        return effects

    def _do_cont(self) -> list:
        """翻开演出看完 → 进下一回合（展示窗续行；零新 WS 消息类型）。"""
        if self._phase == "settled":
            raise GameError("invalid_state", "这一局已经结束了")
        if self._phase != "reveal":
            raise GameError("invalid_state", "现在不是开下一回合的时机")
        self._round += 1
        self._roll_round()
        self._phase = "rolling"
        self._last_event = "cont"
        effects = [
            self._round_fx("user", "cont"),
            {"kind": "system",
             "text": f"🎲 第 {self._round} 回合：红骰 你 {self._red_mine} / 她 {self._red_hers}"
                     f"（×{mult_of(self._round)}）"},
        ]
        self._maybe_roll_comment(effects)
        return effects

    # ------------------------------------------------------------------
    # 掷骰 / 候选
    # ------------------------------------------------------------------
    def _roll_round(self) -> None:
        rng = random.Random(f"{self._seed}:roll:{self._round}")
        # 术副作用（G7 §3.2）：上回合用了术 → 本回合红骰 -1（最低 1）
        penalty_m = 1 if self._my_art_last else 0
        penalty_h = 1 if self._her_art_last else 0
        self._my_art_last = False
        self._her_art_last = False
        self._red_mine = max(1, rng.randint(1, RED_FACES) - penalty_m)
        self._red_hers = max(1, rng.randint(1, RED_FACES) - penalty_h)
        self._my_dice = [rng.randint(1, RED_FACES) for _ in range(WHITE_N)]
        self._her_dice = [rng.randint(1, RED_FACES) for _ in range(WHITE_N)]
        self._my_slots = {k: [] for k in SLOTS}
        self._her_slots = None
        self._my_placed = False
        self._my_nudged_round = False
        self._her_nudged_round = False
        self._last_result = None
        self._picked_no = None
        self._gen_candidates()

    def _gen_candidates(self) -> None:
        """她的三套候选（G7 §4.2）：预算恒等（各套恰好消耗 min(红骰,5) 颗）。"""
        rng = random.Random(f"{self._seed}:her:{self._round}")
        dice = list(self._her_dice)
        budget = min(self._red_hers, WHITE_N)
        # 按点数从高到低排（同分用种子扰动，确定性）
        order = sorted(range(WHITE_N), key=lambda i: (-dice[i], rng.random()))
        cands = []

        # 1 全力压上：行动点全堆攻槽
        cands.append({
            "no": 1, "type": "all_in",
            "sem": "全力压上",
            "desc": f"行动点 {budget} 颗全堆攻槽，剩下的骰子没处放——赌你防不住",
            "slots": {"atk": order[:budget], "def": [], "art": []},
            "dice": dice, "nudged": False,
        })
        # 2 稳一手：点数最高的进防，余量进攻
        cands.append({
            "no": 2, "type": "steady",
            "sem": "稳一手",
            "desc": "点数最高的进防槽，余量压攻——先站住脚再说",
            "slots": {"atk": order[1:budget], "def": order[:1], "art": []},
            "dice": dice, "nudged": False,
        })
        # 3 赌一把：有拨骰 → 翻转最低点白骰再全压；无拨骰 → 一颗进术 + 余量攻
        if self._her_nudges > 0:
            low = min(range(WHITE_N), key=lambda i: (dice[i], i))
            flipped = list(dice)
            flipped[low] = RED_FACES + 1 - flipped[low]
            order_f = sorted(range(WHITE_N), key=lambda i: (-flipped[i], rng.random()))
            cands.append({
                "no": 3, "type": "gamble",
                "sem": "赌一把",
                "desc": "用掉一颗拨骰，把最低点的白骰翻成大的，再全压攻槽——赌这一手",
                "slots": {"atk": order_f[:budget], "def": [], "art": []},
                "dice": flipped, "nudged": True,
            })
        else:
            cands.append({
                "no": 3, "type": "gamble",
                "sem": "赌一把",
                "desc": "一颗进术槽破你的防，余量压攻——拨骰用完了只能这么赌",
                "slots": {"atk": order[1:budget], "def": [], "art": order[:1]},
                "dice": dice, "nudged": False,
            })
        self._cands = cands

    # ------------------------------------------------------------------
    # 她的决策协议（G7 §4.1：pick 1..3 + say）
    # ------------------------------------------------------------------
    def dealer_should_act(self) -> bool:
        return self._phase == "rolling" and self._cands is not None

    def is_dealer_decision_legal(self, decision: dict) -> bool:
        if not isinstance(decision, dict):
            return False
        pick = decision.get("pick")
        if isinstance(pick, bool) or not isinstance(pick, int):
            return False
        if not 1 <= pick <= 3:
            return False
        if self._cands and pick > len(self._cands):
            return False
        return True

    def apply_dealer_decision(self, decision: dict) -> list:
        if self._phase != "rolling" or not self._cands:
            raise GameError("invalid_state", "现在不是她暗摆的时机")
        if not self.is_dealer_decision_legal(decision):
            raise GameError("invalid_decision", "她的暗摆决策不合法")
        pick = decision["pick"]
        self._apply_candidate(pick, fallback=bool(decision.get("fallback")))
        self._phase = "placing"
        self._last_event = "her_place"
        cand = self._cands[pick - 1]
        return [
            self._round_fx("her", "her_place",
                           params={"pick": pick, "sem": cand["sem"]}),
            {"kind": "system", "text": "🎲 她暗摆完毕，就绪。"},
            {"kind": "comment", "event": "dice:ready"},
        ]

    def _apply_candidate(self, pick: int, fallback: bool = False) -> None:
        cand = self._cands[pick - 1]
        self._her_dice = list(cand["dice"])
        self._her_slots = copy.deepcopy(cand["slots"])
        self._picked_no = pick
        self._fallback_used = bool(fallback)
        if cand["nudged"]:
            self._her_nudges -= 1
            self._her_nudged_round = True

    def dealer_fallback_decision(self) -> dict:
        """兜底暗摆：情绪打风只改权重不改合法摆法；派生种子保证恢复后重放一致。"""
        if not self._cands:
            return {"pick": 1, "fallback": True}
        w = _MOOD_WEIGHTS.get(self._her_mood) or _MOOD_WEIGHTS["normal"]
        rng = random.Random(f"{self._seed}:fb:{self._round}")
        weights = [max(0.05, w.get(c["type"], 1.0)) for c in self._cands]
        pick = rng.choices(range(1, len(self._cands) + 1), weights=weights)[0]
        return {"pick": pick, "fallback": True}

    # ------------------------------------------------------------------
    # 结算
    # ------------------------------------------------------------------
    def _compute_reveal(self) -> dict:
        res = resolve(self._my_dice, self._my_slots, self._her_dice,
                      self._her_slots or {k: [] for k in SLOTS})
        mult = mult_of(self._round)
        cells = cells_of(res["net"], self._round)
        before = self._rope
        step = cells if res["net"] > 0 else -cells
        after = max(-ROPE_SPAN, min(ROPE_SPAN, before + step))
        self._rope = after
        res.update({
            "cells": cells, "mult": mult,
            "rope_before": before, "rope_after": after,
            "round": self._round,
            # 渲染器翻开演出用（公开信息，仅 reveal/settled 出现）
            "my_dice": list(self._my_dice), "her_dice": list(self._her_dice),
            "my_slots": {k: list(v) for k, v in self._my_slots.items()},
            "her_slots": {k: list(v) for k, v in (self._her_slots or {}).items()},
            "my_nudged": self._my_nudged_round,
            "her_nudged": self._her_nudged_round,
        })
        return res

    def _outcome_of(self) -> str | None:
        if self._rope >= ROPE_SPAN:
            return "win"
        if self._rope <= -ROPE_SPAN:
            return "lose"
        if self._round >= ROUND_CAP:
            return "push"       # 回合上限仍未分胜负 → 平局退款（G7 §3.7）
        return None

    def _settle_effects(self) -> list:
        if self._phase == "settled":
            return []
        oc = self._outcome_of() or "push"
        payout = 2 * self._bet if oc == "win" else self._bet if oc == "push" else 0
        delta = payout - self._bet
        txt = {"win": "你赢了", "lose": "你输了", "push": "平局，押注退还"}[oc]
        self._summary = (f"骰子对决 · {self._round} 回合 · 中线 {self._rope:+d}"
                         f"（±{ROPE_SPAN} 端点为胜）· {txt}，押注{self._bet}，"
                         f"净变动{delta:+d}")
        self._phase = "settled"
        self._outcome = oc
        self._last_event = "settle"
        self._cands = None
        return [
            self._round_fx("system", "settle",
                           result={"outcome": oc, "payout": payout,
                                   "rounds": self._round, "rope": self._rope}),
            {"kind": "settle", "outcome": oc, "payout": payout,
             "summary": self._summary,
             "tx_type": _TX_BY_OUTCOME[oc],
             "event_payload": {"game": self.game_type, "outcome": oc,
                               "bet": self._bet, "payout": payout, "delta": delta,
                               "rounds": self._round, "rope": self._rope},
             "system": f"🎮 骰子对决 · {txt}：{delta:+d} 金币（{self._round} 回合，"
                       f"中线 {self._rope:+d}）",
             "memory": {"content": self._summary, "importance": 2.5},
             "comment": {"event": "dice:settle"},
             "finish": None},
        ]

    # ------------------------------------------------------------------
    # 状态对外（G7 §5.4 契约 + 外壳增列）
    # ------------------------------------------------------------------
    def state_payload(self, balance: int) -> dict:
        revealed = self._phase in ("reveal", "settled")
        if revealed and self._her_slots is not None:
            hers = {
                "atk": list(self._her_slots["atk"]),
                "def": list(self._her_slots["def"]),
                "art": list(self._her_slots["art"]),
                "dice": list(self._her_dice),
                "nudges_left": self._her_nudges,
                "nudged": bool(self._her_nudged_round),
            }
        else:
            # 信息公平红线：她在暗摆时 her 的骰点/槽位物理不出后端（全 null）
            hers = {"atk": None, "def": None, "art": None, "dice": None,
                    "nudges_left": self._her_nudges_pub, "nudged": False}
        cand = None
        if revealed and self._cands:
            cand = [{"no": c["no"], "sem": c["sem"], "desc": c["desc"]}
                    for c in self._cands]
            if self._picked_no:
                cand = [cand[self._picked_no - 1]]
        outcome = None
        if self._phase == "settled":
            outcome = "draw" if self._outcome == "push" else self._outcome
        return {
            "game": self.game_type, "game_type": self.game_type,
            "display_name": self.display_name, "active": self.is_active,
            "phase": self._phase, "round_no": self._round,
            "bet": self._bet, "bet_min": self._bet_min, "bet_max": self._bet_max,
            "balance": balance,
            "rope": self._rope, "rope_span": ROPE_SPAN,
            "mult": mult_of(self._round),
            "red": {"mine": self._red_mine, "hers": self._red_hers},
            "mine": {"dice": list(self._my_dice),
                     "atk": list(self._my_slots["atk"]),
                     "def": list(self._my_slots["def"]),
                     "art": list(self._my_slots["art"]),
                     "nudges_left": self._my_nudges,
                     "placed": bool(self._my_placed)},
            "hers": hers,
            "last_result": copy.deepcopy(self._last_result) if revealed else None,
            "cand": cand,
            "outcome": outcome,
            "fallback_used": bool(self._fallback_used),
        }

    def state_text(self) -> str:
        """给她看的公开局面（G7 §4.1）：**永不含用户白骰点数与槽位**。"""
        if self._phase == "betting":
            return ("（骰子对决等待用户下注中，你是庄家。开局后每回合双方各掷 1 红 5 白，"
                    "红骰明牌，白骰暗摆进攻/防/术三槽，同时翻开推中线）")
        if not self.is_active:
            return ""
        lines = [
            "=== 骰子对决 · 公开局面（以下是事实，说话不要虚构）===",
            f"第 {self._round} 回合（倍率 ×{mult_of(self._round)}）· 押注 {self._bet}",
            f"红骰（明牌）：你 {self._red_hers} 行动点，用户 {self._red_mine} 行动点",
            f"中线标记：{self._rope:+d}（+{ROPE_SPAN} 是你的端点、-{ROPE_SPAN} 是用户的端点，"
            f"任一端点被推到即该方获胜）",
            f"拨骰剩余：你 {self._her_nudges} 颗，用户 {self._my_nudges} 颗",
        ]
        if self._last_result:
            r = self._last_result
            lines.append(f"上回合翻开：攻 {r['my_atk']}:{r['her_atk']}，防 {r['my_def']}:"
                         f"{r['her_def']}，术 {r['my_art']}:{r['her_art']}，净差 {r['net']:+d}")
        if self._phase == "rolling" and self._cands:
            lines.append("现在请你从三套候选里挑一套本回合的暗摆"
                         "（按你的性格挑；用户看不见你的摆法）：")
            for c in self._cands:
                lines.append(f"{c['no']}. {c['desc']}")
            lines.append('只输出一个 JSON：{"pick":<1|2|3>,"say":"一句话嘲讽（可空，'
                         'NO_TALK 表示沉默）"}')
            if self._rivalry_hint:
                lines.append(f"（翻旧账参考：{self._rivalry_hint}）")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 快照（G7 §5.4：全量状态，无 rng state）
    # ------------------------------------------------------------------
    def to_snapshot(self) -> dict:
        return {
            "v": 1, "phase": self._phase, "bet": self._bet, "seed": self._seed,
            "round": self._round, "rope": self._rope,
            "red_mine": self._red_mine, "red_hers": self._red_hers,
            "my_dice": list(self._my_dice), "her_dice": list(self._her_dice),
            "my_slots": {k: list(v) for k, v in self._my_slots.items()},
            "her_slots": ({k: list(v) for k, v in self._her_slots.items()}
                          if self._her_slots else None),
            "my_placed": self._my_placed,
            "my_nudges": self._my_nudges, "her_nudges": self._her_nudges,
            "her_nudges_pub": self._her_nudges_pub,
            "my_nudged_round": self._my_nudged_round,
            "her_nudged_round": self._her_nudged_round,
            "reroll_n": self._reroll_n,
            "my_art_last": self._my_art_last, "her_art_last": self._her_art_last,
            "cands": copy.deepcopy(self._cands), "picked_no": self._picked_no,
            "last_result": copy.deepcopy(self._last_result),
            "outcome": self._outcome, "summary": self._summary,
            "seq": self._seq, "last_event": self._last_event,
            "fallback_used": self._fallback_used,
            "rivalry_hint": self._rivalry_hint, "her_mood": self._her_mood,
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "DiceGame":
        if snap.get("v") != 1:
            raise GameError("invalid_state", "旧版骰子对决对局已失效，请开新局")
        g = cls()
        g._phase = snap["phase"]
        g._bet = snap["bet"]
        g._seed = snap["seed"]
        g._round = snap["round"]
        g._rope = snap["rope"]
        g._red_mine = snap["red_mine"]
        g._red_hers = snap["red_hers"]
        g._my_dice = list(snap["my_dice"])
        g._her_dice = list(snap["her_dice"])
        g._my_slots = {k: list((snap.get("my_slots") or {}).get(k) or []) for k in SLOTS}
        hs = snap.get("her_slots")
        g._her_slots = ({k: list(hs.get(k) or []) for k in SLOTS} if hs else None)
        g._my_placed = bool(snap.get("my_placed"))
        g._my_nudges = snap["my_nudges"]
        g._her_nudges = snap["her_nudges"]
        g._her_nudges_pub = snap.get("her_nudges_pub", snap["her_nudges"])
        g._my_nudged_round = bool(snap.get("my_nudged_round"))
        g._her_nudged_round = bool(snap.get("her_nudged_round"))
        g._reroll_n = int(snap.get("reroll_n") or 0)
        g._my_art_last = bool(snap.get("my_art_last"))
        g._her_art_last = bool(snap.get("her_art_last"))
        g._cands = copy.deepcopy(snap.get("cands"))
        g._picked_no = snap.get("picked_no")
        g._last_result = copy.deepcopy(snap.get("last_result"))
        g._outcome = snap.get("outcome")
        g._summary = snap.get("summary") or ""
        g._seq = snap.get("seq") or 0
        g._last_event = snap.get("last_event") or "start"
        g._fallback_used = bool(snap.get("fallback_used"))
        g._rivalry_hint = snap.get("rivalry_hint") or ""
        g._her_mood = snap.get("her_mood") or "normal"
        g._bet_min = snap["bet_min"]
        g._bet_max = snap["bet_max"]
        return g

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _maybe_roll_comment(self, effects: list) -> None:
        """红骰行动力差距 ≥3 才放话（G7 §4.3 dice:roll），否则沉默不占 LLM。"""
        if abs(self._red_mine - self._red_hers) >= 3:
            effects.append({"kind": "comment", "event": "dice:roll"})

    def _round_fx(self, actor: str, action: str, params: dict = None,
                  result: dict = None) -> dict:
        self._seq += 1
        return {"kind": "round", "seq": self._seq, "actor": actor,
                "action": action, "params": params, "result": result}
