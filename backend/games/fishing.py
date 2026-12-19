"""钓鱼对决引擎（G6 详设 §3/§4/§6，2026-10-01 定稿）。纯同步零 IO 状态机。

- 五回合 1v1：cast 按种子剧本掷等待/假咬/真咬/鱼种/重量（掷骰顺序=契约），客户端按
  bite_schedule 就地演出；strike{t_ms} 按真咬窗（真咬后 3s，±200ms 容差）裁决；中钩进遛鱼（客户端
  张力小游戏，v1 信任上报，详设 §13），reel{result,duration_ms} 过体型档时长界才计入护。
  引擎零计时器零线程，实时交互全在客户端，动作到达才按剧本裁决（计划 §1.2 架构定案）。
- 她的钓竿由钓技参数模拟（false_strike/strike_hit/reel_land，零放水零 LLM，P78：不注
  入引擎级情绪参数）；剧本奖励信息段（鱼种/重量/揭晓前体型档）与 seed 不出
  state_payload，咬口时刻表（真咬带 real 标记）公开——防偷看目标=「钓上来才知道是什么鱼」。
- 全局唯一 random.Random(seed)（place_bet 掷出），消费顺序固定：心愿鱼 →（每回合 cast）
  玩家剧本 → 她的剧本 → 她的钓技掷骰；逐次消费经 _u/_w/_p 记账 _consumed，快照只存
  seed+consumed，恢复时按次数快进重放（规避 G9 P16 的 setstate JSON 往返坑）。
- 效果清单只用 base.py 词表，settle 恒带 tx_type="game_fishing_settle"（G9 P18）；
  动作路径零 LLM。快照契约见 G6 详设 §6.4（三处同步）。
- 手感参数通道（G6 §2.3，2026-10-04 接通）：出厂常量收敛为参数表 FISHING_PARAMS，
  引擎实例持深拷贝（self._pp），setup(params) 按白名单整键覆盖（未传=现值，
  形状/类型不合整键拒收）；service.start 开局注入 config game.fishing.* 全节
  （config 优先，客户端同名键被压制）。改手感=改 config 重启后端生效；
  壳端演出节奏另走 fishing.gd FEEL 字典（§10）。
"""
import copy
import random

from .base import BaseGame, GameError, register_game

# ======================================================================
# 手感与数值参数（G6 详设 §2.3 出厂默认全表；与 backend/config.py 的
# game.fishing.* 段逐键同值，test_fishing.py 锁两处逐位相等）。
# 运行期入口=config：service.start 开局注入 game.fishing.* 全节，
# FishingGame.setup 按白名单整键覆盖实例参数表（未传=本表现值）。
# 本表只作出厂默认与单测锚——改手感=改 config 并回写详设 §2.3，
# 重启后端生效，再跑 §2.4 校准断言。
# ======================================================================
ROUNDS = 5
STRIKE_WINDOW_MS = 3000         # 提竿窗 W（真咬后命中窗全宽；10-16 定案=3s 充足反应，≥600 触屏硬底线）
STRIKE_TOLERANCE_MS = 200       # 窗两端容差（命中域 T−200 ~ T+3200；<假咬最小间隔 500 保抢跳仍空竿）
BITE_FLOOR_MS = 800             # 抛竿后最早咬口时刻
FAKE_GAP_MS = 500               # 相邻咬口最小间隔
ZONES = {
    "shallow": {"wait_min_ms": 2000, "wait_max_ms": 5000,
                "fake_bites": [[0, 0.30], [1, 0.40], [2, 0.30]],
                "species": [["crucian", 0.28], ["bleak", 0.24], ["red_carp", 0.24],
                            ["bluegill", 0.14], ["koi_gold", 0.10]]},
    "reed":     {"wait_min_ms": 4000, "wait_max_ms": 8000,
                 "fake_bites": [[0, 0.15], [1, 0.35], [2, 0.30], [3, 0.20]],
                 "species": [["perch", 0.30], ["bream", 0.26], ["crab", 0.20],
                             ["moonfish", 0.18], ["arowana", 0.06]]},
    "deep":     {"wait_min_ms": 7000, "wait_max_ms": 12000,
                 "fake_bites": [[0, 0.10], [1, 0.25], [2, 0.30], [3, 0.35]],
                 "species": [["catfish", 0.28], ["sturgeon", 0.24], ["lantern", 0.16],
                             ["ghost_koi", 0.16], ["lake_lord", 0.10], ["abyss_eel", 0.06]]},
}
ZONE_NAMES = {"shallow": "静水湾", "reed": "芦苇荡", "deep": "深水潭"}
ZONE_HINTS = {"shallow": "咬快/鱼小/稳", "reed": "中庸/偶见大物",
              "deep": "咬慢/大物稀有/挣扎猛"}
REEL = {
    "tension_rise_per_s": 0.55,     # 客户端张力演出参数（服务端只做时长界校验）
    "tension_fall_per_s": 0.85,
    "snap_hold_s": 1.30,
    "slack_hold_s": 1.60,
    "progress_zone": [0.35, 0.85],
    # 逐档收线速率：≈20/30/45/90s 基准拉扯（10-16 用户定案「几十秒到几分」；客户端 FEEL 逐位镜像）
    "progress_per_s": {"S": 0.050, "M": 0.033, "L": 0.022, "XL": 0.011},
    "partial_factor": 0.4,
    # 时长界：下界防瞬钓 / 上界防磨蹭误杀（10-16 放宽到 2~5min 级）
    "duration_bounds_ms": {"S": [3000, 120000], "M": [4000, 180000],
                           "L": [5000, 240000], "XL": [6000, 300000]},
}
STRUGGLE = {   # 公开常量随快照下发（客户端逐拍演出零漂移，§3.4）
    "S":  {"pull_every_s": 2.4, "pull_gain": 0.30, "pull_hold_s": 0.5},
    "M":  {"pull_every_s": 1.8, "pull_gain": 0.40, "pull_hold_s": 0.7},
    "L":  {"pull_every_s": 1.3, "pull_gain": 0.52, "pull_hold_s": 0.9},
    "XL": {"pull_every_s": 0.9, "pull_gain": 0.65, "pull_hold_s": 1.1},
}
VALUE = {
    "rarity_mult": {"common": 1.0, "uncommon": 1.2, "rare": 1.5,
                    "epic": 2.0, "legendary": 3.0},
    "weight_mult_min": 0.8,
    "weight_mult_max": 1.5,
    "wish_mult": 2.0,
}
HER = {
    "fallback_zone_weights": {"shallow": 0.30, "reed": 0.45, "deep": 0.25},
    "strike_hit": 0.82,
    "false_strike": 0.05,
    "reel_land": {"S": 0.90, "M": 0.80, "L": 0.64, "XL": 0.44},
}
SPECIES = {
    "crucian":   {"name": "银鳞鲫", "tier": "S", "rarity": "common",
                  "w_min": 0.3, "w_max": 0.8, "base": 36,
                  "flavor": "湖边最老实的一员，午饭时间到"},
    "bleak":     {"name": "白条", "tier": "S", "rarity": "common",
                  "w_min": 0.1, "w_max": 0.3, "base": 24,
                  "flavor": "快得像个银色逗号"},
    "red_carp":  {"name": "红鲤", "tier": "M", "rarity": "uncommon",
                  "w_min": 1.0, "w_max": 2.5, "base": 56,
                  "flavor": "传说里它记得每张喂过它的脸"},
    "bluegill":  {"name": "蓝鳃太阳", "tier": "S", "rarity": "rare",
                  "w_min": 0.2, "w_max": 0.5, "base": 72,
                  "flavor": "一耳朵的蓝，倔得很"},
    "koi_gold":  {"name": "金鳍锦鲤", "tier": "M", "rarity": "epic",
                  "w_min": 1.5, "w_max": 3.5, "base": 115,
                  "flavor": "庭园的活宝石，怎么跑来野湖了"},
    "perch":     {"name": "黑背鲈", "tier": "M", "rarity": "common",
                  "w_min": 0.8, "w_max": 2.0, "base": 34,
                  "flavor": "芦苇丛的伏击者，晚餐是 posed 的假饵"},
    "bream":     {"name": "大鳍鳊", "tier": "M", "rarity": "common",
                  "w_min": 0.6, "w_max": 1.6, "base": 26,
                  "flavor": "扁得很有主见"},
    "crab":      {"name": "湖蟹", "tier": "M", "rarity": "rare",
                  "w_min": 0.3, "w_max": 0.8, "base": 50,
                  "flavor": "它夹住鱼钩的样子像在谈判"},
    "moonfish":  {"name": "银月鱼", "tier": "L", "rarity": "epic",
                  "w_min": 2.5, "w_max": 5.0, "base": 90,
                  "flavor": "月圆之夜才浮上来的银盘"},
    "arowana":   {"name": "翡翠龙鱼", "tier": "L", "rarity": "legendary",
                  "w_min": 3.0, "w_max": 6.0, "base": 120,
                  "flavor": "一条龙困在芦苇荡，摆尾都是倔强"},
    "catfish":   {"name": "巨鲶", "tier": "L", "rarity": "uncommon",
                  "w_min": 4.0, "w_max": 9.0, "base": 36,
                  "flavor": "湖底的胡子老头，什么都不在乎"},
    "sturgeon":  {"name": "长湖鲟", "tier": "L", "rarity": "rare",
                  "w_min": 6.0, "w_max": 14.0, "base": 54,
                  "flavor": "比这座湖更老的住户"},
    "lantern":   {"name": "提灯鮟鱇", "tier": "M", "rarity": "rare",
                  "w_min": 1.0, "w_max": 3.0, "base": 44,
                  "flavor": "深处自带路灯的小家伙"},
    "ghost_koi": {"name": "幽冥锦鲤", "tier": "L", "rarity": "epic",
                  "w_min": 5.0, "w_max": 10.0, "base": 66,
                  "flavor": "有人说它是锦鲤的影子在游泳"},
    "lake_lord": {"name": "湖主黑鱼", "tier": "XL", "rarity": "epic",
                  "w_min": 10.0, "w_max": 20.0, "base": 108,
                  "flavor": "湖面的涟漪都归它管"},
    "abyss_eel": {"name": "深渊鳗", "tier": "XL", "rarity": "legendary",
                  "w_min": 8.0, "w_max": 18.0, "base": 144,
                  "flavor": "湖底的支配者被你拽出了水面！"},
}
# config 同形视图（test_fishing 锁与 config.DEFAULT_CONFIG["game"]["fishing"] 逐位相等；
# 引擎 __init__ 深拷贝本表为实例参数、setup 按白名单整键覆盖——本表是出厂默认单源）
FISHING_PARAMS = {
    "rounds": ROUNDS,
    "zones": ZONES,
    "bite": {"first_bite_floor_ms": BITE_FLOOR_MS, "fake_min_gap_ms": FAKE_GAP_MS},
    "strike_window_ms": STRIKE_WINDOW_MS,
    "strike_tolerance_ms": STRIKE_TOLERANCE_MS,
    "reel": REEL,
    "struggle": STRUGGLE,
    "value": VALUE,
    "her": HER,
    "species": SPECIES,
}
# 心愿鱼加权表：每鱼种只属一区，跨区权重和=所在区权重（§3.6；固定顺序保证确定性）
_WISH_TABLE = [(sid, w) for z in ZONES.values() for sid, w in z["species"]]


def _param_shape_ok(base, value) -> bool:
    """setup 覆盖值的形状对齐校验（模块级纯函数）：逐层 dict 键集须与出厂
    默认相等、同型才过（bool≠int；标量/列表放行不逐元素查）。
    config 手抖（缺键/错名/错型）→ 整键拒收保持现值，不带病进对局。"""
    if type(value) is not type(base):
        return False
    if isinstance(base, dict):
        return (set(value) == set(base)
                and all(_param_shape_ok(b, value[k]) for k, b in base.items()))
    return True
# 台词优先级（每动作至多一条 comment，service 单条消费）
_COMMENT_PRIORITY = ("fishing:wish_user", "fishing:wish_her", "fishing:big",
                     "fishing:tease")


# ======================================================================
# 纯函数（无状态，供引擎与单测共用）
# ======================================================================
def weight_mult(species_id: str, weight_kg: float, value: dict = None,
                species: dict = None) -> float:
    """重量系数 = 0.8 + 0.7×(w−w_min)/(w_max−w_min)，钳在 [0.8, 1.5]（§3.5）。
    value/species 缺省=出厂表；引擎跑实例参数时由 _fish_entry 传入。"""
    sp = (SPECIES if species is None else species)[species_id]
    v = VALUE if value is None else value
    lo, hi = sp["w_min"], sp["w_max"]
    frac = 0.0 if hi <= lo else (weight_kg - lo) / (hi - lo)
    vm = v["weight_mult_min"] + (v["weight_mult_max"] - v["weight_mult_min"]) * frac
    return max(v["weight_mult_min"], min(v["weight_mult_max"], vm))


def fish_score(species_id: str, weight_kg: float, wish: bool = False,
               value: dict = None, species: dict = None) -> int:
    """单尾分 = round(base × 稀有系数 × 重量系数)；心愿鱼再 ×wish_mult（§3.5）。
    value/species 缺省=出厂表；引擎跑实例参数时由 _fish_entry 传入。"""
    sp = (SPECIES if species is None else species)[species_id]
    v = VALUE if value is None else value
    sc = sp["base"] * v["rarity_mult"][sp["rarity"]] * weight_mult(
        species_id, weight_kg, v, species)
    sc = int(round(sc))
    if wish:
        sc = int(round(sc * v["wish_mult"]))
    return sc


# ======================================================================
# 引擎主体
# ======================================================================
@register_game
class FishingGame(BaseGame):
    game_type = "fishing"
    display_name = "钓鱼对决"
    ai_decision_kind = "fishing"   # commentary.game_decide 分发键（G6 §5.1）

    def __init__(self):
        self._pp = copy.deepcopy(FISHING_PARAMS)   # 实例参数表（setup 可整键覆盖）
        self._apply_params()                       # 摊平成引用（单点同步）
        self._phase = "betting"     # betting|rod|performing|reeling|settled|abandoned
        self._bet = 0
        self._bet_min, self._bet_max = 10, 1000
        self._seed = None
        self._rng = None            # 全局唯一剧本流（place_bet 建立）
        self._consumed = 0          # 流的 random() 消费计数（恢复快进用）
        self._round = 1
        self._my_total = 0
        self._her_total = 0
        self._history = []          # [{round, my, her}]
        self._wish_id = None        # 心愿鱼 species_id（place_bet 后恒有）
        self._zone = None           # 用户本回合钓区（保留至下次 cast 前）
        self._her_zone = None       # 她本回合钓区（回合闭合清空，待重选）
        self._my_script = None      # 本回合剧本（私有段，不出 payload）
        self._her_script = None     # 她的剧本+钓技掷骰（闭合前私有）
        self._last_round = None     # 回合闭合后至下次 cast 前的揭晓演出数据
        self._user_big = False      # 局事实（settle drift_events 依据，§5.3）
        self._user_wish = False
        self._her_wish = False
        self._outcome = None
        self._summary = ""
        self._seq = 0
        self._fallback_used = False

    # ------------------------------------------------------------------
    # RNG 流（每次消费记账 _consumed；顺序即契约，§6.3）
    # ------------------------------------------------------------------
    def _u(self, a: float, b: float) -> float:
        self._consumed += 1
        return self._rng.uniform(a, b)

    def _w(self, pairs: list) -> object:
        self._consumed += 1
        return self._rng.choices([p[0] for p in pairs],
                                 weights=[p[1] for p in pairs])[0]

    def _p(self, prob: float) -> bool:
        self._consumed += 1
        return self._rng.random() < prob

    # ------------------------------------------------------------------
    # BaseGame 属性（G6 §6.2：performing/reeling 一律 player_turn；
    # rod 相她未决选区 → dealer_turn，service _dealer_loop 接手）
    # ------------------------------------------------------------------
    @property
    def phase(self) -> str:
        if self._phase in ("betting", "settled", "abandoned"):
            return self._phase
        if self._phase == "rod" and self._her_zone is None:
            return "dealer_turn"
        return "player_turn"

    @property
    def is_active(self) -> bool:
        return self._phase not in ("settled", "abandoned")

    @property
    def db_bet(self) -> int:
        return self._bet

    def _apply_params(self) -> None:
        """参数表摊平成实例引用（__init__ 与 setup 覆盖后的单点同步；
        _wish_table 从实例钓区派生——zones 被覆盖时心愿鱼加权随引擎所见）。"""
        p = self._pp
        self._rounds = p["rounds"]
        self._zones = p["zones"]
        self._strike_window_ms = p["strike_window_ms"]
        self._strike_tol_ms = p["strike_tolerance_ms"]
        self._bite_floor_ms = p["bite"]["first_bite_floor_ms"]
        self._fake_gap_ms = p["bite"]["fake_min_gap_ms"]
        self._reel = p["reel"]
        self._struggle = p["struggle"]
        self._value = p["value"]
        self._her = p["her"]
        self._species = p["species"]
        self._wish_table = [(sid, w) for z in self._zones.values()
                            for sid, w in z["species"]]

    def setup(self, params: dict) -> None:
        """开局选项（service.start 透传）。P78 口径：只收种子与手感参数表键，
        不收任何情绪参数（陌生键一律无视，不进实例）。手感键未传=现值
        （出厂表）；传入即整键覆盖，形状/类型与出厂默认不合的键整键拒收
        （config 手抖不带病进对局）。service.start 注入 config
        game.fishing.* 全节——改手感=改 config 重启后端生效（G6 §2.3）。"""
        if not isinstance(params, dict):
            return
        if params.get("seed") is not None:
            self._seed = int(params["seed"]) % (10 ** 12)
        for k in FISHING_PARAMS:
            if k in params and _param_shape_ok(FISHING_PARAMS[k], params[k]):
                self._pp[k] = copy.deepcopy(params[k])
        self._apply_params()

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
        self._rng = random.Random(self._seed)
        self._consumed = 0
        self._wish_id = self._w(self._wish_table)   # 消费顺序 0：心愿鱼（§6.3）
        wish = self._species[self._wish_id]
        self._phase = "rod"                          # 她未选区 → dealer_turn
        return [
            self._round_fx("user", "bet", params={"bet": amount}),
            {"kind": "tx", "type": "game_bet", "amount": -amount,
             "description": "钓鱼对决下注"},
            {"kind": "system",
             "text": f"🐟 钓鱼对决开局：五回合总分定胜负，押注 {amount} 金币。"
                     f"她点名心愿鱼【{wish['name']}】——谁钓到谁翻倍！"},
        ]

    def abandon(self) -> list:
        if not self.is_active:
            raise GameError("invalid_state", "这一局已经结束了")
        self._phase = "abandoned"
        effects = [self._round_fx("user", "abandon")]
        if self._bet:
            effects.append({
                "kind": "refund", "amount": self._bet,
                "summary": f"钓鱼对决中途放弃，退还押注 {self._bet}",
                "event_payload": {"game": self.game_type, "refund": self._bet},
                "system": f"🎣 对局已放弃，退还押注 {self._bet} 金币",
            })
        effects.append({"kind": "comment", "event": "abandon"})
        return effects

    # ------------------------------------------------------------------
    # 玩家动作（G6 §6.2 词表：cast/strike/reel，全走 game_action 零新消息）
    # ------------------------------------------------------------------
    def act(self, action: str, balance: int, params: dict | None = None) -> list:
        if self._phase in ("settled", "abandoned"):
            raise GameError("invalid_state", "这一局已经结束了")
        if self._phase == "betting":
            raise GameError("invalid_state", "先下注再开始")
        params = params or {}
        if action == "cast":
            return self._do_cast(params)
        if action == "strike":
            return self._do_strike(params)
        if action == "reel":
            return self._do_reel(params)
        raise GameError("unknown_action", f"未知动作 {action}")

    def _do_cast(self, params: dict) -> list:
        if self._phase != "rod":
            raise GameError("invalid_state", "这一竿已经抛出去了")
        if self._her_zone is None:
            raise GameError("invalid_state", "她还在选钓区，稍等一下")
        zone = params.get("zone")
        if zone not in self._zones:
            raise GameError("invalid_zone", "钓区要是 shallow / reed / deep")
        self._zone = zone
        self._last_round = None
        # 消费顺序（§6.3 契约）：玩家剧本 → 她的剧本 → 她的钓技掷骰
        self._my_script = self._roll_script(zone)
        self._her_script = self._roll_script(self._her_zone)
        self._roll_her_skill(self._her_script)
        self._phase = "performing"
        effects = [
            self._round_fx("user", "cast", params={"zone": zone}),
            {"kind": "system",
             "text": f"🎣 第 {self._round}/{self._rounds} 回合：你把钩抛向{ZONE_NAMES[zone]}"
                     f"，她守着{ZONE_NAMES[self._her_zone]}……等鱼上钩"},
        ]
        return effects

    def _do_strike(self, params: dict) -> list:
        if self._phase != "performing":
            raise GameError("invalid_state", "现在没有等咬的钩")
        t_ms = _coerce_int(params.get("t_ms"))
        if t_ms is None:
            raise GameError("invalid_strike", "t_ms 要是整数毫秒")
        s = self._my_script
        lo = s["T_ms"] - self._strike_tol_ms
        hi = s["T_ms"] + self._strike_window_ms + self._strike_tol_ms
        if lo <= t_ms <= hi:                        # §3.3 命中条件
            self._phase = "reeling"
            tier = s["tier"]
            return [
                self._round_fx("user", "strike",
                               params={"t_ms": t_ms}, result={"hit": True}),
                {"kind": "system",
                 "text": f"🎣 中钩！手感{'很沉' if tier in ('L', 'XL') else '不错'}……"
                         f"（体型档 {tier}）快收线！"},
            ]
        # 窗外（含假咬抢跳、过期未补发的迟手）= 空竿，回合闭合
        fx = [self._round_fx("user", "strike",
                             params={"t_ms": t_ms}, result={"hit": False})]
        return fx + self._close_round("empty")

    def _do_reel(self, params: dict) -> list:
        if self._phase != "reeling":
            raise GameError("invalid_state", "现在没有上钩的鱼")
        result = params.get("result")
        if result not in ("landed", "lost"):
            raise GameError("invalid_reel", "result 要是 landed / lost")
        dur = _coerce_int(params.get("duration_ms"))
        if dur is None or dur < 0:
            raise GameError("invalid_reel", "duration_ms 要是非负整数毫秒")
        s = self._my_script
        tier = s["tier"]
        lo, hi = self._reel["duration_bounds_ms"][tier]
        counted = result
        forced_lost = False
        if result == "landed" and not (lo <= dur <= hi):
            counted = "lost"                        # §3.4/§13：超界一律按 lost 记账
            forced_lost = True
        fx = [self._round_fx("user", "reel", params={"result": result,
                                                     "duration_ms": dur},
                             result={"counted": counted, "tier": tier,
                                     **({"forced_lost": True} if forced_lost else {})})]
        return fx + self._close_round(counted)

    # ------------------------------------------------------------------
    # 剧本掷骰（§3.2 固定顺序：等待 → 真咬 → 假咬次数 → 假咬时刻 → 鱼种 → 重量；
    # 体型档=鱼种目录 tier 派生不另掷。掷骰顺序是契约，改=破坏 recover 重放）
    # ------------------------------------------------------------------
    def _roll_script(self, zone: str) -> dict:
        z = self._zones[zone]
        wait = self._u(z["wait_min_ms"], z["wait_max_ms"])
        t_real = int(round(wait))
        k = int(self._w(z["fake_bites"]))
        fakes = []
        for i in range(k):
            lo = self._bite_floor_ms if i == 0 else fakes[-1] + self._fake_gap_ms
            hi = t_real - self._fake_gap_ms - (k - i - 1) * self._fake_gap_ms
            fakes.append(int(round(self._u(lo, hi))))
        sid = self._w(z["species"])
        sp = self._species[sid]
        weight = round(self._u(sp["w_min"], sp["w_max"]), 2)
        return {"zone": zone, "T_ms": t_real, "fakes": fakes, "species_id": sid,
                "weight_kg": weight, "tier": sp["tier"]}

    def _roll_her_skill(self, script: dict) -> None:
        """她的钓技掷骰（§6.3 顺序：false_strike 逐假咬 → strike_hit →
        reel_land[tier]；结果不影响掷骰次数，保证流位置只由回合数决定）。"""
        flinched = any(self._p(self._her["false_strike"]) for _ in script["fakes"])
        hooked = self._p(self._her["strike_hit"])
        landed = self._p(self._her["reel_land"][script["tier"]])
        script["skill"] = {"flinched": flinched, "hooked": hooked, "landed": landed}

    # ------------------------------------------------------------------
    # 回合闭合（§6.2）：写 last_round、累计总分；第 5 回合直接 settle
    # ------------------------------------------------------------------
    def _close_round(self, my_result: str) -> list:
        r = self._round
        my = self._fish_entry(self._my_script, my_result)
        sk = self._her_script["skill"]
        her_result = ("empty" if (sk["flinched"] or not sk["hooked"])
                      else ("landed" if sk["landed"] else "lost"))
        her = self._fish_entry(self._her_script, her_result)
        self._my_total += my["score"]
        self._her_total += her["score"]
        self._last_round = {"no": r, "my": my, "her": her}
        self._history.append({"round": r, "my": my["score"], "her": her["score"]})
        if my["wish"]:
            self._user_wish = True
        if her["wish"]:
            self._her_wish = True
        if my["result"] == "landed" and self._my_script["tier"] in ("L", "XL"):
            self._user_big = True
        self._her_zone = None                     # 下一回合她重选（dealer_turn）
        effects = [
            self._round_fx("her", "rod_result", params={"zone": self._her_script["zone"]},
                           result={"result": her["result"], "score": her["score"]}),
            {"kind": "system", "text": self._round_line(my, her)},
        ]
        comment = self._round_comment(my, her,
                                      self._my_script["tier"],
                                      self._her_script["tier"])
        if comment:
            effects.append({"kind": "comment", "event": comment})
        if r >= self._rounds:
            effects += self._settle_effects()
            return effects
        self._round += 1
        self._phase = "rod"
        return effects

    def _fish_entry(self, script: dict, result: str) -> dict:
        """last_round 侧条目：入护（landed）才揭晓鱼种/重量（§6.4 信息公平）。"""
        if result != "landed":
            return {"result": result, "species_id": None, "weight_kg": None,
                    "score": 0, "wish": False}
        sid = script["species_id"]
        wish = sid == self._wish_id
        return {"result": "landed", "species_id": sid,
                "weight_kg": script["weight_kg"],
                "score": fish_score(sid, script["weight_kg"], wish,
                                    self._value, self._species), "wish": wish}

    def _round_line(self, my: dict, her: dict) -> str:
        def side(e: dict) -> str:
            if e["result"] == "landed":
                name = self._species[e["species_id"]]["name"]
                tag = "（心愿鱼 ×2！）" if e["wish"] else ""
                return f"钓到【{name}】{e['weight_kg']}kg {e['score']} 分{tag}"
            if e["result"] == "lost":
                return "脱钩跑掉了……"
            return "空竿"

        return (f"🎣 第 {self._last_round['no']} 回合：你{side(my)}；"
                f"她{side(her)}。比分 {self._my_total} : {self._her_total}")

    def _round_comment(self, my: dict, her: dict, my_tier: str,
                       her_tier: str) -> str | None:
        """台词事件（§5.2，每动作至多一条，按优先级取一）。"""
        cands = set()
        if my["wish"] and my["result"] == "landed":
            cands.add("fishing:wish_user")
        if her["wish"] and her["result"] == "landed":
            cands.add("fishing:wish_her")
        if ((my["result"] == "landed" and my_tier in ("L", "XL"))
                or (her["result"] == "landed" and her_tier in ("L", "XL"))):
            cands.add("fishing:big")
        if my["result"] == "empty":
            cands.add("fishing:tease")
        for ev in _COMMENT_PRIORITY:
            if ev in cands:
                return ev
        return None

    # ------------------------------------------------------------------
    # 结算（G6 §3.1：win→2×bet / push→退 / lose→0；settle 幂等守卫在 service）
    # ------------------------------------------------------------------
    def _settle_effects(self) -> list:
        if self._phase == "settled":
            return []
        oc = ("win" if self._my_total > self._her_total
              else "lose" if self._my_total < self._her_total else "push")
        payout = 2 * self._bet if oc == "win" else self._bet if oc == "push" else 0
        delta = payout - self._bet
        txt = {"win": "你赢了", "lose": "你输了", "push": "平局，押注退还"}[oc]
        self._summary = (f"钓鱼对决 · 五回合 {self._my_total}:{self._her_total}"
                         f" · {txt}，押注{self._bet}，净变动{delta:+d}")
        self._phase = "settled"
        self._outcome = oc
        facts = set()
        if self._user_big:
            facts.add("fishing_big_catch")
        if self._user_wish:
            facts.add("fishing_wish_user")
        if self._her_wish:
            facts.add("fishing_wish_her")
        drift = sorted(facts)                     # 去重升序（§5.3/§11-10）
        return [
            self._round_fx("system", "settle", result={
                "outcome": oc, "payout": payout,
                "my_total": self._my_total, "her_total": self._her_total}),
            {"kind": "settle", "outcome": oc, "payout": payout,
             "summary": self._summary,
             "tx_type": "game_fishing_settle",
             "event_payload": {"game": self.game_type, "outcome": oc,
                               "bet": self._bet, "payout": payout, "delta": delta,
                               "my_total": self._my_total,
                               "her_total": self._her_total,
                               "drift_events": drift,
                               "history": copy.deepcopy(self._history)},
             "system": f"🎣 钓鱼对决 · {txt}：{delta:+d} 金币"
                       f"（{self._my_total} 对 {self._her_total}）",
             "memory": {"content": self._summary, "importance": 2.5},
             "comment": {"event": "fishing:settle"},
             "finish": None},
        ]

    # ------------------------------------------------------------------
    # 她的决策协议（G6 §5.1：zone + say；超时/非法 → 性格权重兜底）
    # ------------------------------------------------------------------
    def dealer_should_act(self) -> bool:
        return self._phase == "rod" and self._her_zone is None

    def is_dealer_decision_legal(self, decision: dict) -> bool:
        return (isinstance(decision, dict)
                and decision.get("zone") in self._zones)

    def apply_dealer_decision(self, decision: dict) -> list:
        if self._phase != "rod" or self._her_zone is not None:
            raise GameError("invalid_state", "现在不是她选钓区的时机")
        if not self.is_dealer_decision_legal(decision):
            raise GameError("invalid_decision", "她的选区决策不合法")
        self._her_zone = decision["zone"]
        self._fallback_used = self._fallback_used or bool(decision.get("fallback"))
        return [
            self._round_fx("her", "pick_zone",
                           params={"zone": self._her_zone,
                                   "fallback": bool(decision.get("fallback"))}),
            {"kind": "system",
             "text": f"她把鱼钩甩向了{ZONE_NAMES[self._her_zone]}"},
            {"kind": "comment", "event": "fishing:cast"},
        ]

    def dealer_fallback_decision(self) -> dict:
        """兜底选区：只读性格权重表（不读情绪，P78）；派生种子出决策，
        不动主剧本流——恢复后重放一致（pachinko 同款）。"""
        rng = random.Random(f"{self._seed}:fbz:{self._round}")
        zones = list(self._her["fallback_zone_weights"].keys())
        weights = [self._her["fallback_zone_weights"][z] for z in zones]
        return {"zone": rng.choices(zones, weights=weights)[0], "fallback": True}

    # ------------------------------------------------------------------
    # 状态对外（G6 §6.4 契约 + 外壳增列；私有段：剧本奖励信息/seed/她的渔获）
    # ------------------------------------------------------------------
    def state_payload(self, balance: int) -> dict:
        wish = None
        if self._wish_id:
            w = self._species[self._wish_id]
            wish = {"species_id": self._wish_id, "name": w["name"],
                    "rarity": w["rarity"], "tier": w["tier"]}
        schedule = None
        if self._phase == "performing" and self._my_script:
            s = self._my_script
            schedule = sorted([{"t_ms": t, "real": False} for t in s["fakes"]]
                              + [{"t_ms": s["T_ms"], "real": True}],
                              key=lambda b: b["t_ms"])
        size_tier = self._my_script["tier"] if (self._phase == "reeling"
                                                and self._my_script) else None
        outcome = None
        if self._phase == "settled":
            outcome = "draw" if self._outcome == "push" else self._outcome
        return {
            "game": self.game_type, "game_type": self.game_type,
            "display_name": self.display_name, "active": self.is_active,
            "phase": self._phase, "round_no": self._round,
            "bet": self._bet, "bet_min": self._bet_min, "bet_max": self._bet_max,
            "balance": balance,
            "my_total": self._my_total, "her_total": self._her_total,
            "history": [dict(h) for h in self._history],
            "wish": wish,
            "zone": self._zone, "her_zone": self._her_zone,
            "bite_schedule": schedule,
            "strike_window_ms": self._strike_window_ms,
            "strike_tolerance_ms": self._strike_tol_ms,
            "size_tier": size_tier,
            "struggle_table": {k: dict(v) for k, v in self._struggle.items()},
            "species_catalog": {sid: {"name": d["name"], "tier": d["tier"],
                                      "rarity": d["rarity"], "flavor": d["flavor"]}
                                for sid, d in self._species.items()},
            "last_round": copy.deepcopy(self._last_round),
            "outcome": outcome,
            "fallback_used": bool(self._fallback_used),
        }

    def state_text(self) -> str:
        """给她的公开局面（G6 §5.1）：三区一句话+比分+心愿鱼，
        永不见剧本/鱼种/时刻——信息公平（单测永久断言）。"""
        if self._phase == "betting":
            return "（钓鱼对决等待用户下注中，你是庄家，开局后每回合先选钓区再各自抛一竿）"
        if not self.is_active:
            return ""
        wish = self._species[self._wish_id]["name"] if self._wish_id else "（未定）"
        lines = [
            "=== 钓鱼对决 · 公开局面（以下是事实，说话不要虚构）===",
            f"第 {self._round}/{self._rounds} 回合 · 押注 {self._bet} · "
            f"比分 用户 {self._my_total} : 你 {self._her_total}"
            f"（五回合总分定胜负）",
            f"心愿鱼：【{wish}】——谁钓到这条，谁的这条鱼分数翻倍",
            "今日鱼情：" + "；".join(f"{ZONE_NAMES[z]}（{ZONE_HINTS[z]}）"
                                     for z in self._zones),
        ]
        if self.dealer_should_act():
            lines.append("现在请你选本回合的钓区。只输出一个 JSON："
                         '{"zone":"shallow|reed|deep","say":"一句话放话'
                         '（可空，NO_TALK 表示沉默）"}')
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 快照（G6 §6.4：seed+consumed+已掷剧本+累计状态；无 rng 状态）
    # ------------------------------------------------------------------
    def to_snapshot(self) -> dict:
        return {
            "v": 1, "phase": self._phase, "bet": self._bet, "seed": self._seed,
            "consumed": self._consumed, "round": self._round,
            "my_total": self._my_total, "her_total": self._her_total,
            "history": copy.deepcopy(self._history),
            "wish_id": self._wish_id,
            "zone": self._zone, "her_zone": self._her_zone,
            "my_script": copy.deepcopy(self._my_script),
            "her_script": copy.deepcopy(self._her_script),
            "last_round": copy.deepcopy(self._last_round),
            "user_big": self._user_big, "user_wish": self._user_wish,
            "her_wish": self._her_wish,
            "outcome": self._outcome, "summary": self._summary,
            "fallback_used": self._fallback_used,
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "FishingGame":
        if snap.get("v") != 1:
            raise GameError("invalid_state", "旧版钓鱼对决对局已失效，请开新局")
        g = cls()
        g._phase = snap["phase"]
        g._bet = snap["bet"]
        g._seed = snap["seed"]
        g._consumed = snap["consumed"]
        g._round = snap["round"]
        g._my_total = snap["my_total"]
        g._her_total = snap["her_total"]
        g._history = copy.deepcopy(snap["history"])
        g._wish_id = snap["wish_id"]
        g._zone = snap["zone"]
        g._her_zone = snap["her_zone"]
        g._my_script = copy.deepcopy(snap["my_script"])
        g._her_script = copy.deepcopy(snap["her_script"])
        g._last_round = copy.deepcopy(snap["last_round"])
        g._user_big = snap["user_big"]
        g._user_wish = snap["user_wish"]
        g._her_wish = snap["her_wish"]
        g._outcome = snap["outcome"]
        g._summary = snap["summary"]
        g._fallback_used = snap["fallback_used"]
        g._bet_min = snap["bet_min"]
        g._bet_max = snap["bet_max"]
        if g._seed is not None:
            g._rng = random.Random(g._seed)
            for _ in range(g._consumed):        # 快进重放：流位置逐位复原（§6.3）
                g._rng.random()
        return g

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _round_fx(self, actor: str, action: str, params: dict = None,
                  result: dict = None) -> dict:
        self._seq += 1
        return {"kind": "round", "seq": self._seq, "actor": actor,
                "action": action, "params": params, "result": result}


def _coerce_int(v):
    """宽松整数化（bool 拒绝、整值 float 接受）；不可解析返回 None。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float):
        if not v.is_integer():
            return None
        v = int(v)
    return v
