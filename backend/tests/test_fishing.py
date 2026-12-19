"""钓鱼对决单测（G6 详设 §11 测试矩阵 1~10 硬验收；service 级用例批3 补）。

覆盖：种子确定性重放与中途快照恢复续打一致 / 快照 JSON 往返（betting/rod/
performing/reeling/settled 逐一）/ 剧本隐私（species 绑定/weight/揭晓前体型档/
seed 不出 payload、bite_schedule 真咬带 real 标记、state_text 永不含剧本）/
提竿窗 ±200ms 边界与自动补发值 / 遛鱼时长界校验超界按 lost 留痕 / 稀有度分布
蒙特卡洛（每区 ≥20000，|Δ|≤0.01）/ 她的胜率校准蒙特卡洛（≥500 局落 40~60%，
基准玩家模型=§2.4 定死常量）/ 结算 payout 对账与幂等 + tx_type=
"game_fishing_settle" / 决策协议与 fallback（不读情绪 P78）/ drift_events
按局事实去重升序 / config game.fishing.* 与引擎常量逐位相等（详设 §2.3 逐键）/
手感参数通道（config → service.start 注入 → setup 白名单整键覆盖 → 引擎实例
参数：未传=现值、改窗即窗宽变化端到端、坏形状拒收、客户端伪造键被压制）/
R2 配置迁移（历史出厂链洗值、用户自调值不动，G9 P93）。
"""
import inspect
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ".")

import config as config_module                                     # noqa: E402
from games.base import GAME_REGISTRY, GameError                    # noqa: E402
from games.fishing import (                                        # noqa: E402
    FISHING_PARAMS, FishingGame, ROUNDS, REEL, SPECIES, STRIKE_TOLERANCE_MS,
    STRIKE_WINDOW_MS, VALUE, ZONES, _WISH_TABLE, fish_score, weight_mult)
from games import fishing as fishing_module                        # noqa: E402

_results = []
HUGE = 10 ** 9
ZONES3 = ("shallow", "reed", "deep")
# §2.4 基准玩家模型（值由详设定死；改它=先改详设 §2.4）
BASE_ZONE_DIST = {"shallow": 0.30, "reed": 0.45, "deep": 0.25}
BASE_FALSE_STRIKE = 0.05
BASE_STRIKE_HIT = 0.82
BASE_REEL_LAND = {"S": 0.88, "M": 0.78, "L": 0.66, "XL": 0.50}
# §4.1 体型档构成（分布蒙特卡洛校准目标）
TIER_COMPOSITION = {"shallow": {"S": 0.66, "M": 0.34},
                    "reed": {"M": 0.76, "L": 0.24},
                    "deep": {"M": 0.16, "L": 0.68, "XL": 0.16}}
# §4.1 入护期望分（=1.15×Σ 权重×base×稀有系数，均匀重量的重量系数期望恰 1.15）
EV_BY_ZONE = {"shallow": 80.60, "reed": 98.85, "deep": 127.35}
DRIFT_KEYS = {"fishing_big_catch", "fishing_wish_user", "fishing_wish_her"}


def check(name, ok):
    _results.append(ok)
    print(("  ✓ " if ok else "  ✗ ") + name)


def mk(seed=7, bet=100):
    g = FishingGame()
    g.new_round(10, 1000)
    g.setup({"seed": seed})
    g.place_bet(bet, HUGE)
    return g


def her_pick(g):
    """她选区：走引擎兜底（派生种子，确定性）。"""
    assert g.dealer_should_act()
    d = g.dealer_fallback_decision()
    assert g.is_dealer_decision_legal(d), d
    return g.apply_dealer_decision(d)


def real_T(g):
    p = g.state_payload(1)
    return next(b["t_ms"] for b in p["bite_schedule"] if b["real"])


def hook(g, t_ms=None):
    """提竿进 reeling（默认真咬后 +40ms，窗内）。"""
    t = t_ms if t_ms is not None else real_T(g) - 40
    return g.act("strike", HUGE, {"t_ms": t})


def land(g, lost=False, duration=None):
    """遛鱼收尾：默认按当前体型档界中值时长入护。"""
    tier = g.state_payload(1)["size_tier"]
    lo, hi = REEL["duration_bounds_ms"][tier]
    dur = duration if duration is not None else (lo + hi) // 2
    return g.act("reel", HUGE, {"result": "lost" if lost else "landed",
                                "duration_ms": dur})


def play_round(g, zone, strike_off=-40, lost=False):
    """一整回合：她选区→抛竿→窗内提竿→入护/脱钩（空竿路径返回 None）。"""
    her_pick(g)
    g.act("cast", HUGE, {"zone": zone})
    hook(g, real_T(g) + strike_off)
    if g._phase == "reeling":
        return land(g, lost=lost)
    return None


def play_all(g, zones):
    for z in zones:
        if not g.is_active:
            break
        play_round(g, z)


def hooked(seed, zone="shallow"):
    """开局并打到中钩（reeling）。"""
    g = mk(seed=seed)
    her_pick(g)
    g.act("cast", HUGE, {"zone": zone})
    hook(g)
    assert g._phase == "reeling"
    return g


def _expect_error(name, fn, code):
    try:
        fn()
        check(name, False)
    except GameError as e:
        check(name, e.code == code)
    except Exception as e:  # noqa: BLE001
        check(f"{name}（误抛 {e!r}）", False)


# ----------------------------------------------------------------------
# 1. 注册表 / 数据表 / 计分公式（G6 §3.5/§4 数值口径）
# ----------------------------------------------------------------------
def t_registry():
    print("[registry]")
    check("注册表含 fishing", GAME_REGISTRY["fishing"] is FishingGame)
    check("game_type/display_name/ai_decision_kind",
          (FishingGame.game_type, FishingGame.display_name,
           FishingGame.ai_decision_kind) == ("fishing", "钓鱼对决", "fishing"))
    check("鱼种 16 种、三钓区", len(SPECIES) == 16 and set(ZONES) == set(ZONES3))
    check("每鱼种恰属一区且心愿鱼加权表全覆盖",
          sorted(sid for z in ZONES.values() for sid, _ in z["species"])
          == sorted(SPECIES)
          and sorted(sid for sid, _ in _WISH_TABLE) == sorted(SPECIES))
    check("每鱼种七字段齐且 w_min<w_max、base>0", all(
        set(d) == {"name", "tier", "rarity", "w_min", "w_max", "base", "flavor"}
        and d["w_min"] < d["w_max"] and d["base"] > 0
        for d in SPECIES.values()))
    check("三区鱼种权重合计=1", all(
        abs(sum(w for _, w in z["species"]) - 1.0) < 1e-9
        for z in ZONES.values()))
    check("假咬分布权重合计=1", all(
        abs(sum(p for _, p in z["fake_bites"]) - 1.0) < 1e-9
        for z in ZONES.values()))
    check("提竿窗=3000（10-16 定案充足反应，≥600 触屏硬底线）且容差=200",
          STRIKE_WINDOW_MS == 3000 and STRIKE_TOLERANCE_MS == 200)
    check("时长界四档齐且下界<上界",
          set(REEL["duration_bounds_ms"]) == {"S", "M", "L", "XL"}
          and all(lo < hi for lo, hi in REEL["duration_bounds_ms"].values()))
    check("稀有度系数五档", set(VALUE["rarity_mult"]) ==
          {"common", "uncommon", "rare", "epic", "legendary"})
    check("重量系数下沿=0.8", abs(weight_mult("crucian", 0.3) - 0.8) < 1e-9)
    check("重量系数上沿=1.5", abs(weight_mult("crucian", 0.8) - 1.5) < 1e-9)
    check("鲫最小重 36×0.8=29 分", fish_score("crucian", 0.3) == 29)
    check("鲫最大重 36×1.5=54 分", fish_score("crucian", 0.8) == 54)
    check("鲫中位重 36×1.15=41 分", fish_score("crucian", 0.55) == 41)
    check("心愿鱼 ×2 = 82 分", fish_score("crucian", 0.55, True) == 82)
    ok_ev = True
    for zone, want in EV_BY_ZONE.items():
        ev = sum(w * SPECIES[sid]["base"]
                 * VALUE["rarity_mult"][SPECIES[sid]["rarity"]]
                 for sid, w in ZONES[zone]["species"]) * 1.15
        if abs(ev - want) > 0.01:
            ok_ev = False
            print(f"      ✗ EV[{zone}]={ev:.2f} ≠ {want}")
    check("三区入护期望分 = §4.1 表（80.60/98.85/127.35 ±0.01）", ok_ev)


def t_config_lock():
    print("[config_lock]")
    cfg_fish = config_module.DEFAULT_CONFIG["game"]["fishing"]
    check("config game.fishing.* 与引擎常量逐位相等（JSON 规范化后）",
          json.loads(json.dumps(cfg_fish)) == json.loads(json.dumps(FISHING_PARAMS)))
    # 详设 §2.3 参数表逐条键齐全（展开 key path 口径，含 §4.2 鱼种目录）
    paths = (["rounds"]
             + [f"zones.{z}.{k}" for z in ZONES3
                for k in ("wait_min_ms", "wait_max_ms", "fake_bites", "species")]
             + ["bite.first_bite_floor_ms", "bite.fake_min_gap_ms",
                "strike_window_ms", "strike_tolerance_ms",
                "reel.tension_rise_per_s", "reel.tension_fall_per_s",
                "reel.snap_hold_s", "reel.slack_hold_s", "reel.progress_zone",
                "reel.progress_per_s", "reel.partial_factor",
                "reel.duration_bounds_ms",
                "struggle.S", "struggle.M", "struggle.L", "struggle.XL",
                "value.rarity_mult", "value.weight_mult_min",
                "value.weight_mult_max", "value.wish_mult",
                "her.fallback_zone_weights", "her.strike_hit",
                "her.false_strike", "her.reel_land"]
             + [f"species.{sid}.{f}" for sid in SPECIES
                for f in ("name", "tier", "rarity", "w_min", "w_max", "base",
                          "flavor")])

    def get(node, path):
        for k in path.split("."):
            if not isinstance(node, dict) or k not in node:
                return None
            node = node[k]
        return node
    missing = [p for p in paths if get(cfg_fish, p) is None]
    check(f"详设 §2.3 键逐条齐全（{len(paths)} 条展开路径）", not missing)
    if missing:
        print("      ✗ 缺键:", missing[:8])
    check("她的选区兜底权重合计=1",
          abs(sum(FISHING_PARAMS["her"]["fallback_zone_weights"].values()) - 1.0)
          < 1e-9)
    # 2026-10-04 参数通道接通后的锁（G6 §2.3 口径：config=运行期唯一入口）
    check("config 节顶层键集 == 引擎参数表键集（逐字对齐）",
          set(cfg_fish) == set(FISHING_PARAMS))
    check("引擎参数表与模块手感常量同源（出厂单源，非复制值）",
          FISHING_PARAMS["strike_window_ms"] is STRIKE_WINDOW_MS
          and FISHING_PARAMS["strike_tolerance_ms"] is STRIKE_TOLERANCE_MS
          and FISHING_PARAMS["zones"] is ZONES
          and FISHING_PARAMS["reel"] is REEL
          and FISHING_PARAMS["her"] is fishing_module.HER
          and FISHING_PARAMS["species"] is SPECIES)
    check("出厂参数贯通引擎（未传=现值：实例默认窗=config 窗）",
          FishingGame()._strike_window_ms == cfg_fish["strike_window_ms"])


# ----------------------------------------------------------------------
# 1c. 配置迁移（R2）：老配置物化会钉死历史出厂值（R1 窗宽就因此对用户
#     从未生效，G9 P93）——恰为历史出厂链时洗成当前出厂，自调值不动
# ----------------------------------------------------------------------
def t_config_migrate_feel():
    print("[config_migrate_feel]")
    import tempfile

    def load_with(fish: dict):
        path = os.path.join(tempfile.mkdtemp(prefix="aigirl_fish_cfg_"),
                            "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"game": {"fishing": fish}}, f)
        return config_module.Config(path).data["game"]["fishing"]

    legacy = load_with({
        "strike_window_ms": 750, "strike_tolerance_ms": 80,
        "reel": {"snap_hold_s": 0.90, "slack_hold_s": 1.20,
                 "progress_per_s": 0.22,
                 "duration_bounds_ms": {"S": [2000, 10000], "M": [2500, 12000],
                                        "L": [3000, 15000], "XL": [4000, 20000]}}})
    check("迁移：原始出厂链窗 750/容差 80 → 当前出厂",
          legacy["strike_window_ms"] == STRIKE_WINDOW_MS
          and legacy["strike_tolerance_ms"] == STRIKE_TOLERANCE_MS)
    check("迁移：持闸 0.90/1.20 → 当前出厂",
          legacy["reel"]["snap_hold_s"] == REEL["snap_hold_s"]
          and legacy["reel"]["slack_hold_s"] == REEL["slack_hold_s"])
    check("迁移：原始时长界 → 当前出厂",
          legacy["reel"]["duration_bounds_ms"] == REEL["duration_bounds_ms"])
    check("迁移：标量速率 0.22 → 逐档表",
          legacy["reel"]["progress_per_s"] == REEL["progress_per_s"])
    r1 = load_with({
        "strike_window_ms": 1100,
        "reel": {"duration_bounds_ms": {"S": [2000, 20000], "M": [2500, 24000],
                                        "L": [3000, 30000], "XL": [4000, 40000]}}})
    check("迁移：R1 历史链窗 1100 与时长界 → 当前出厂",
          r1["strike_window_ms"] == STRIKE_WINDOW_MS
          and r1["reel"]["duration_bounds_ms"] == REEL["duration_bounds_ms"])
    custom = load_with({
        "strike_window_ms": 1500, "strike_tolerance_ms": 120,
        "reel": {"snap_hold_s": 2.5, "slack_hold_s": 3.0, "progress_per_s": 0.1,
                 "duration_bounds_ms": {"S": [1000, 5000], "M": [1000, 5000],
                                        "L": [1000, 5000], "XL": [1000, 5000]}}})
    check("迁移：用户自调窗/容差/持闸不被吞",
          custom["strike_window_ms"] == 1500
          and custom["strike_tolerance_ms"] == 120
          and custom["reel"]["snap_hold_s"] == 2.5
          and custom["reel"]["slack_hold_s"] == 3.0)
    check("迁移：自调标量速率按同速展开（旧语义=全档同速率）",
          custom["reel"]["progress_per_s"] == {t: 0.1 for t in REEL["progress_per_s"]})
    check("迁移：自调时长界不动",
          custom["reel"]["duration_bounds_ms"]["S"] == [1000, 5000])


# ----------------------------------------------------------------------
# 1b. 手感参数通道（G6 §2.3 口径：config → service.start 注入 → setup
#     白名单整键覆盖 → 引擎实例参数；未传=现值行为零变化）
# ----------------------------------------------------------------------
def t_params_override():
    print("[params_override]")
    # 引擎级：未传=出厂默认，且实例表与模块表深拷贝隔离（覆盖不污染后续对局）
    g0 = FishingGame()
    g0.new_round(10, 1000)
    check("未传参数 → 实例参数表=出厂默认且与模块表不共享引用",
          g0._pp == FISHING_PARAMS
          and g0._pp["zones"] is not FISHING_PARAMS["zones"]
          and g0._strike_window_ms == STRIKE_WINDOW_MS
          and g0._wish_table == _WISH_TABLE)
    # 引擎级：setup 白名单覆盖；陌生键/坏形状/错型整键拒收
    g0.setup({"seed": 5, "strike_window_ms": 3600, "her_mood": "savage",
              "bite": {"first_bite_floor_ms": 800},          # 缺键 → 整键拒收
              "rounds": True})                               # 错型（bool≠int）→ 拒收
    check("setup 覆盖白名单键（strike_window_ms=3600）",
          g0._strike_window_ms == 3600)
    check("setup 无视陌生键（her_mood 不进实例，P78 回归）",
          "her_mood" not in g0._pp and "her_mood" not in vars(g0))
    check("setup 拒收形状/类型不合的键（bite 缺键、rounds 错型 → 保持现值）",
          g0._pp["bite"] == FISHING_PARAMS["bite"] and g0._rounds == ROUNDS)
    g4 = FishingGame()
    g4.setup({"seed": 10 ** 12 + 7})
    check("setup seed 逻辑不变（%1e12 收敛）", g4._seed == 7)

    # 引擎级端到端：改窗后裁决窗口真的变宽（config 改值 → 引擎行为随之变化）
    g1 = FishingGame()
    g1.new_round(10, 1000)
    g1.setup({"seed": 29, "strike_window_ms": 3600})
    g1.place_bet(100, HUGE)
    her_pick(g1)
    g1.act("cast", HUGE, {"zone": "shallow"})
    t_real = real_T(g1)
    g1.act("strike", HUGE, {"t_ms": t_real + 3600 + 200})  # 新命中域上沿 T+3800
    check("覆盖 strike_window_ms=3600 → T+3800 窗内中钩（出厂域 T+3200 已外）",
          g1._phase == "reeling")
    check("payload 提竿窗两键随覆盖值下发（快照契约键集不变）",
          g1.state_payload(1)["strike_window_ms"] == 3600
          and g1.state_payload(1)["strike_tolerance_ms"] == 200)
    # 同 seed 出厂参数对照：同一时刻提竿=空竿（行为真随参数变，不是恒中）
    g2 = mk(seed=29)
    her_pick(g2)
    g2.act("cast", HUGE, {"zone": "shallow"})
    check("同 seed 出厂参数下同刻提竿=空竿（对照）",
          real_T(g2) == t_real and g2._phase != "reeling")
    # 同 seed 同覆盖值：命中逐位一致（覆盖不扰动剧本流消费序列）
    g3 = FishingGame()
    g3.new_round(10, 1000)
    g3.setup({"seed": 29, "strike_window_ms": 3600})
    g3.place_bet(100, HUGE)
    her_pick(g3)
    g3.act("cast", HUGE, {"zone": "shallow"})
    g3.act("strike", HUGE, {"t_ms": t_real + 3600 + 200})
    check("同 seed 同覆盖 → 中钩逐位可复现（参数不进 RNG 流）",
          g3._phase == "reeling" and g3._my_script == g1._my_script)

    # service 级：config game.fishing.* 全节注入 + 客户端同名键被压制
    import asyncio
    import tempfile
    fish_cfg = json.loads(json.dumps(FISHING_PARAMS))
    fish_cfg["strike_window_ms"] = 1500
    fish_cfg["her"]["strike_hit"] = 0.5
    svc, _, _, _, _ = make_service(
        tempfile.mkdtemp(prefix="aigirl_fsp_"),
        {"game": {"bet_min": 10, "bet_max": 5000, "fishing": fish_cfg}})
    st = asyncio.run(svc.start("fishing", {"seed": 9, "strike_window_ms": 999}))
    check("service.start 注入 config 全节 → 引擎参数=cfg 节",
          svc._engine._strike_window_ms == 1500
          and svc._engine._her["strike_hit"] == 0.5
          and svc._engine._pp["rounds"] == ROUNDS)
    check("客户端伪造手感键被 config 压制（seed 属开局选项照收）",
          svc._engine._strike_window_ms == 1500 and svc._engine._seed == 9)
    check("开局 payload 下发=注入后的窗宽", st["strike_window_ms"] == 1500)
    # config 无 fishing 节：客户端参数照旧透传，引擎未传键=出厂现值
    svc2, _, _, _, _ = make_service(tempfile.mkdtemp(prefix="aigirl_fsp2_"))
    asyncio.run(svc2.start("fishing", {"seed": 11, "strike_window_ms": 900}))
    check("config 缺节 → 客户端 params 照传、引擎参数=覆盖值（非 fishing 节路径不注入）",
          svc2._engine._strike_window_ms == 900 and svc2._engine._seed == 11)
    svc3, _, _, _, _ = make_service(tempfile.mkdtemp(prefix="aigirl_fsp3_"))
    asyncio.run(svc3.start("blackjack", {"seed": 13}))
    check("非 fishing 桌不受手感节影响（blackjack 正常开局 betting）",
          svc3._engine is not None and svc3._engine.phase == "betting")


# ----------------------------------------------------------------------
# 2. 下注 / 放弃（G6 §6.2 place_bet/abandon）
# ----------------------------------------------------------------------
def t_bet_abandon():
    print("[bet/abandon]")
    g = FishingGame()
    g.new_round(10, 1000)
    check("初始 betting 且无心愿鱼", g.phase == "betting"
          and g.state_payload(1)["wish"] is None)
    for bad, code, bal in ((5, "invalid_bet", HUGE), (2000, "invalid_bet", HUGE),
                           (100, "insufficient_balance", 50),
                           ("x", "invalid_bet", HUGE), (True, "invalid_bet", HUGE),
                           (10.5, "invalid_bet", HUGE)):
        _expect_error(f"非法下注拒绝 {code} {bad!r}",
                      lambda b=bad, bal=bal: g.place_bet(b, bal), code)
    fx = g.place_bet(100, HUGE)
    check("下注后 rod 相=dealer_turn（她先选区）", g.phase == "dealer_turn"
          and g.dealer_should_act())
    check("押注 tx 效果", any(e.get("kind") == "tx" and e["type"] == "game_bet"
                              and e["amount"] == -100 for e in fx))
    check("seed 已定", isinstance(g._seed, int) and g._seed >= 0)
    p = g.state_payload(999)
    check("心愿鱼公开段（species_id/name/rarity/tier）",
          set(p["wish"]) == {"species_id", "name", "rarity", "tier"}
          and p["wish"]["species_id"] in SPECIES)
    check("开局 system 点名心愿鱼", any(e.get("kind") == "system"
                                        and "心愿鱼" in e["text"] for e in fx))
    _expect_error("重复下注拒绝", lambda: g.place_bet(100, HUGE), "invalid_state")
    _expect_error("betting 相动作拒绝",
                  lambda: (lambda gg: (gg.new_round(10, 1000),
                                       gg.act("cast", HUGE,
                                              {"zone": "shallow"})))(
                      FishingGame()),
                  "invalid_state")

    g2 = mk(seed=3)
    play_round(g2, "shallow")
    fx2 = g2.abandon()
    check("中途放弃退款", g2.phase == "abandoned" and g2._history
          and any(e.get("kind") == "refund" and e["amount"] == 100 for e in fx2))
    _expect_error("二次放弃拒绝", g2.abandon, "invalid_state")
    _expect_error("终局后动作拒绝",
                  lambda: g2.act("cast", HUGE, {"zone": "shallow"}),
                  "invalid_state")


# ----------------------------------------------------------------------
# 3. 提竿窗裁决（G6 §3.3：命中域 T−200 ~ T+3200；假咬/窗外=空竿；时序守卫）
# ----------------------------------------------------------------------
def t_strike_window():
    print("[strike_window]")
    g = mk(seed=11)
    her_pick(g)
    g.act("cast", HUGE, {"zone": "shallow"})
    _expect_error("performing 中重复 cast 拒绝",
                  lambda: g.act("cast", HUGE, {"zone": "reed"}), "invalid_state")
    _expect_error("performing 中 reel 拒绝",
                  lambda: g.act("reel", HUGE, {"result": "landed",
                                               "duration_ms": 5000}),
                  "invalid_state")
    _expect_error("strike 缺 t_ms 拒绝",
                  lambda: g.act("strike", HUGE, {}), "invalid_strike")
    _expect_error("strike 非整数 t_ms 拒绝",
                  lambda: g.act("strike", HUGE, {"t_ms": 1.5}), "invalid_strike")
    _expect_error("未知动作拒绝", lambda: g.act("yank", HUGE), "unknown_action")
    g.abandon()

    # 边界四连（浅水区 T∈[2000,5000]；每回合一个边界点）
    g = mk(seed=29)
    results = []
    for i in range(4):
        her_pick(g)
        g.act("cast", HUGE, {"zone": "shallow"})
        p = g.state_payload(1)
        t_real = next(b["t_ms"] for b in p["bite_schedule"] if b["real"])
        w, tol = p["strike_window_ms"], p["strike_tolerance_ms"]
        t_strike = {0: t_real - tol - 1,           # T−201：窗前抢跳
                    1: t_real - tol,               # T−200：命中域下沿
                    2: t_real + w + tol,           # T+3200：命中域上沿
                    3: t_real + w + tol + 1,       # T+3201：客户端自动补发值
                    }[i]
        g.act("strike", HUGE, {"t_ms": t_strike})
        results.append("hooked" if g._phase == "reeling" else "empty")
        if g._phase == "reeling":
            land(g)
    check(f"提竿窗边界 T−201空/T−200中/T+3200中/T+3201空 → {results}",
          results == ["empty", "hooked", "hooked", "empty"])
    check("命中域=窗±容差（出厂 W=3000/tol=200 → T−200~T+3200）",
          (STRIKE_WINDOW_MS, STRIKE_TOLERANCE_MS) == (3000, 200))

    # 假咬时刻提竿=空竿（同一裁决的自然结果，§3.3）
    faked = None
    for seed in range(100, 140):
        gg = mk(seed=seed)
        her_pick(gg)
        gg.act("cast", HUGE, {"zone": "deep"})     # 深水假咬最多
        pp = gg.state_payload(1)
        fakes = [b["t_ms"] for b in pp["bite_schedule"] if not b["real"]]
        if fakes:
            gg.act("strike", HUGE, {"t_ms": fakes[0]})
            faked = (gg._phase == "rod"
                     and gg._last_round["my"]["result"] == "empty")
            break
    check("假咬时刻提竿 → 空竿且回合闭合", faked is True)
    _expect_error("非 performing 提竿拒绝",
                  lambda: g.act("strike", HUGE, {"t_ms": 100}), "invalid_state")


# ----------------------------------------------------------------------
# 4. 遛鱼时长界 / 心愿鱼 ×2（G6 §3.4/§3.5/§13 v1 信任边界）
# ----------------------------------------------------------------------
def t_reel():
    print("[reel]")
    g = mk(seed=41)
    # r1：0ms 瞬钓（档界外）报 landed → 按 lost 记账且 round 留痕
    her_pick(g)
    g.act("cast", HUGE, {"zone": "shallow"})
    hook(g)
    fx = g.act("reel", HUGE, {"result": "landed", "duration_ms": 0})
    rf = next(e for e in fx if e.get("kind") == "round" and e["action"] == "reel")
    check("超界瞬钓按 lost 记账", g._last_round["my"]["result"] == "lost"
          and rf["result"]["counted"] == "lost"
          and rf["result"]["forced_lost"] is True)
    check("round 审计留痕（params 带原始上报）",
          rf["params"] == {"result": "landed", "duration_ms": 0})
    # r2：档界下沿（含）→ landed
    her_pick(g)
    g.act("cast", HUGE, {"zone": "shallow"})
    hook(g)
    lo, hi = REEL["duration_bounds_ms"][g.state_payload(1)["size_tier"]]
    g.act("reel", HUGE, {"result": "landed", "duration_ms": lo})
    check(f"档界下沿 {lo}ms（含）→ landed",
          g._last_round["my"]["result"] == "landed")
    # r3：档界上沿（含）→ landed
    her_pick(g)
    g.act("cast", HUGE, {"zone": "shallow"})
    hook(g)
    lo, hi = REEL["duration_bounds_ms"][g.state_payload(1)["size_tier"]]
    g.act("reel", HUGE, {"result": "landed", "duration_ms": hi})
    check(f"档界上沿 {hi}ms（含）→ landed",
          g._last_round["my"]["result"] == "landed")
    # r4：如实报 lost → lost
    her_pick(g)
    g.act("cast", HUGE, {"zone": "shallow"})
    hook(g)
    g.act("reel", HUGE, {"result": "lost", "duration_ms": 5000})
    check("报 lost → lost 且 0 分", g._last_round["my"]["result"] == "lost"
          and g._last_round["my"]["score"] == 0)
    # r5：心愿鱼 ×2（白盒把已掷剧本对齐心愿鱼——pachinko 白盒惯例）
    her_pick(g)
    g.act("cast", HUGE, {"zone": "shallow"})
    hook(g)
    wid = g._wish_id
    wsp = SPECIES[wid]
    g._my_script["species_id"] = wid
    g._my_script["tier"] = wsp["tier"]
    g._my_script["weight_kg"] = round((wsp["w_min"] + wsp["w_max"]) / 2, 2)
    wlo, whi = REEL["duration_bounds_ms"][wsp["tier"]]
    fx = g.act("reel", HUGE, {"result": "landed", "duration_ms": (wlo + whi) // 2})
    lr = g._last_round["my"]
    single = fish_score(wid, lr["weight_kg"], False)
    check("心愿鱼入护标记 wish=True", lr["wish"] is True
          and lr["species_id"] == wid)
    check(f"心愿鱼分数 ×2（{lr['score']} = 2×{single}）",
          lr["score"] == 2 * single)
    check("钓中心愿鱼 → fishing:wish_user 台词事件",
          any(e.get("kind") == "comment" and e["event"] == "fishing:wish_user"
              for e in fx))
    check("第 5 回合闭合直接 settled", g._phase == "settled")
    _expect_error("非 reeling 收线拒绝",
                  lambda: mk(seed=1).act("reel", HUGE,
                                         {"result": "landed", "duration_ms": 1}),
                  "invalid_state")
    _expect_error("reel 非法 result 拒绝",
                  lambda: hooked(2).act("reel", HUGE, {"result": "fly",
                                                       "duration_ms": 1}),
                  "invalid_reel")
    _expect_error("reel 负时长拒绝",
                  lambda: hooked(3).act("reel", HUGE, {"result": "landed",
                                                       "duration_ms": -1}),
                  "invalid_reel")
    _expect_error("cast 非法钓区拒绝",
                  lambda: (lambda gg: (her_pick(gg), gg.act("cast", HUGE,
                                                            {"zone": "ocean"})))(
                      mk(seed=4)),
                  "invalid_zone")


# ----------------------------------------------------------------------
# 5. 稀有度/体型档分布蒙特卡洛（G6 §11-6：每区 ≥20000，|Δ|≤0.01）
# ----------------------------------------------------------------------
def t_distribution():
    print("[distribution]")
    n = 30000
    g = mk(seed=909)
    g._rng = random.Random(20261001)     # 固定种子：结果逐位可复现
    for zone in ZONES3:
        sp_count, tier_count = {}, {}
        for _ in range(n):
            s = g._roll_script(zone)
            sp_count[s["species_id"]] = sp_count.get(s["species_id"], 0) + 1
            tier_count[s["tier"]] = tier_count.get(s["tier"], 0) + 1
        ok_sp = all(abs(sp_count.get(sid, 0) / n - w) <= 0.01
                    for sid, w in ZONES[zone]["species"])
        ok_tier = all(abs(tier_count.get(t, 0) / n - w) <= 0.01
                      for t, w in TIER_COMPOSITION[zone].items())
        check(f"{zone} 鱼种经验分布 = §4.2 权重（{n} 次，|Δ|≤0.01）", ok_sp)
        check(f"{zone} 体型档构成 = §4.1（{n} 次，|Δ|≤0.01）", ok_tier)
        if not ok_sp:
            for sid, w in ZONES[zone]["species"]:
                print(f"      · {sid}: {sp_count.get(sid, 0) / n:.4f} vs {w}")


# ----------------------------------------------------------------------
# 6. 她的胜率校准蒙特卡洛（G6 §11-7/§2.4：≥500 局落 40~60%，零放水）
# ----------------------------------------------------------------------
def _baseline_round(g, rng, zone):
    """§2.4 基准玩家模型走真实公开动作（忍假咬失手/命中率/遛鱼带）。"""
    her_pick(g)
    g.act("cast", HUGE, {"zone": zone})
    p = g.state_payload(1)
    sched = p["bite_schedule"]
    fakes = [b["t_ms"] for b in sched if not b["real"]]
    t_real = next(b["t_ms"] for b in sched if b["real"])
    flinched = any(rng.random() < BASE_FALSE_STRIKE for _ in fakes)
    if flinched:
        g.act("strike", HUGE, {"t_ms": fakes[0]})
    elif rng.random() < BASE_STRIKE_HIT:
        g.act("strike", HUGE, {"t_ms": t_real + 10})
    else:
        g.act("strike", HUGE, {"t_ms": t_real + p["strike_window_ms"]
                               + p["strike_tolerance_ms"] + 1})
    if g._phase == "reeling":
        tier = g.state_payload(1)["size_tier"]
        lo, hi = REEL["duration_bounds_ms"][tier]
        g.act("reel", HUGE,
              {"result": "landed" if rng.random() < BASE_REEL_LAND[tier]
               else "lost", "duration_ms": (lo + hi) // 2})


def t_her_winrate():
    print("[her_winrate]")
    zone_ids = list(BASE_ZONE_DIST)
    zone_w = [BASE_ZONE_DIST[z] for z in zone_ids]
    rng = random.Random(20261001)
    n = 600
    her_wins = decisive = not_settled = 0
    for i in range(n):
        g = mk(seed=500000 + i)
        for _ in range(ROUNDS):
            _baseline_round(g, rng, rng.choices(zone_ids, weights=zone_w)[0])
        if g._phase != "settled":
            not_settled += 1
            continue
        if g._outcome == "push":
            continue
        decisive += 1
        her_wins += 1 if g._outcome == "lose" else 0
    rate = her_wins / decisive
    print(f"    （{n} 局，决胜 {decisive}，她胜率 {rate:.1%}，带 [40%, 60%]）")
    check(f"她的胜率落 40~60% 带（实测 {rate:.3f}）", 0.40 <= rate <= 0.60)
    check("决胜局样本充足（≥550）", decisive >= 550)
    check("全部对局正常走到 settled", not_settled == 0)


# ----------------------------------------------------------------------
# 7. 状态机全流程 / 结算效果与幂等（G6 §3.1/§6.2/§11-8）
# ----------------------------------------------------------------------
def t_state_machine():
    print("[state_machine]")
    zones = ("shallow", "reed", "deep", "shallow", "reed")
    g = mk(seed=61)
    check("rod 相她未决 = dealer_turn", g.phase == "dealer_turn")
    fx_last = []
    for i, z in enumerate(zones):
        her_pick(g)
        check(f"r{i + 1} 她已选区 = player_turn", g.phase == "player_turn")
        g.act("cast", HUGE, {"zone": z})
        check(f"r{i + 1} cast → performing",
              g.state_payload(1)["phase"] == "performing")
        hook(g)
        if g._phase == "reeling":
            fx_last = land(g)
    check("五回合后 settled", g._phase == "settled" and g.phase == "settled")
    check("history 5 条（round/my/her）", len(g._history) == 5
          and all(set(h) == {"round", "my", "her"} for h in g._history))
    check("总分 = history 累加", (g._my_total, g._her_total)
          == (sum(h["my"] for h in g._history),
              sum(h["her"] for h in g._history)))
    check("outcome ∈ win/lose/push", g._outcome in ("win", "lose", "push"))
    check("settle 幂等（重复结算返回空）", g._settle_effects() == [])
    p = g.state_payload(999)
    check("payload outcome（push→draw 映射）", p["outcome"] == (
        "draw" if g._outcome == "push" else g._outcome))
    se_fx = next(e for e in fx_last if e.get("kind") == "settle")
    oc = g._outcome
    want_pay = 2 * g._bet if oc == "win" else g._bet if oc == "push" else 0
    check("settle payout 与 outcome 精确匹配（win=2×bet/push=退本金/lose=0）",
          se_fx["payout"] == want_pay
          and se_fx["tx_type"] == "game_fishing_settle")
    check("净变动对账（payout − bet ∈ {+bet, 0, −bet}）",
          want_pay - g._bet == {"win": g._bet, "push": 0, "lose": -g._bet}[oc])
    check("settle 效果全字段（summary/memory/finish/comment/system）",
          se_fx["summary"] and se_fx["memory"]["content"] == se_fx["summary"]
          and se_fx["finish"] is None
          and se_fx["comment"]["event"] == "fishing:settle"
          and isinstance(se_fx["system"], str))
    check("settle event_payload 携 drift_events 与整局回合摘要",
          isinstance(se_fx["event_payload"].get("drift_events"), list)
          and len(se_fx["event_payload"]["history"]) == 5)
    _expect_error("settled 后 cast 拒绝",
                  lambda: g.act("cast", HUGE, {"zone": "shallow"}),
                  "invalid_state")

    # 强制平局：第 4 回合后白盒垫总分（pachinko 同款），第 5 回合故意空竿
    c = mk(seed=67)
    for z in zones[:4]:
        play_round(c, z)
    her_pick(c)
    c.act("cast", HUGE, {"zone": "shallow"})
    sk = c._her_script["skill"]
    her_r5 = 0
    if not sk["flinched"] and sk["hooked"] and sk["landed"]:
        hs = c._her_script
        her_r5 = fish_score(hs["species_id"], hs["weight_kg"],
                            hs["species_id"] == c._wish_id)
    c._my_total = c._her_total + her_r5      # 空竿 0 分后恰好追平
    fx = hook(c, t_ms=0)                     # 远窗外 → 空竿
    se = [e for e in fx if e.get("kind") == "settle"]
    check("强制平局 → push 退本金（payload=draw）",
          c._outcome == "push" and se and se[0]["payout"] == 100
          and c.state_payload(1)["outcome"] == "draw")


# ----------------------------------------------------------------------
# 8. 决策协议（G6 §5.1/§11-9：合法 zone / fallback / 不读情绪 P78）
# ----------------------------------------------------------------------
def t_decision():
    print("[decision]")
    g = mk(seed=71)
    check("合法 zone 三区全过", all(g.is_dealer_decision_legal({"zone": z})
                                    for z in ZONES3))
    bads = (None, "shallow", 1, {}, {"zone": "ocean"}, {"zone": None},
            {"zone": 1}, {"pick": 1})
    check("非法决策全拒绝（非 dict/缺 zone/区外/形错）",
          all(not g.is_dealer_decision_legal(b) for b in bads))
    d = g.dealer_fallback_decision()
    check("fallback 决策恒合法且带标记", g.is_dealer_decision_legal(d)
          and d.get("fallback") is True and d["zone"] in ZONES3)
    fx = g.apply_dealer_decision(d)
    check("apply 后 her_zone 公开且 player_turn",
          g._her_zone == d["zone"] and g.phase == "player_turn"
          and not g.dealer_should_act())
    check("选区 comment=fishing:cast", any(e.get("kind") == "comment"
                                           and e["event"] == "fishing:cast"
                                           for e in fx))
    check("payload fallback 标记=True", g.state_payload(1)["fallback_used"] is True)
    _expect_error("重复选区拒绝", lambda: g.apply_dealer_decision(d),
                  "invalid_state")

    g2 = mk(seed=73)
    g2.apply_dealer_decision({"zone": "reed"})
    check("LLM 合法决策 fallback 标记=False",
          g2.state_payload(1)["fallback_used"] is False)
    check("her_zone 已公开于 payload", g2.state_payload(1)["her_zone"] == "reed")

    # fallback 只读性格权重（P78 回归）：零入参、无情绪属性、同种子同决策
    check("fallback 零入参（无情绪注入点）",
          len(inspect.signature(
              FishingGame.dealer_fallback_decision).parameters) == 1)
    check("引擎/模块无情绪权重（对照 pachinko _MOOD_WEIGHTS）",
          not hasattr(fishing_module, "_MOOD_WEIGHTS")
          and not any("mood" in k for k in vars(mk(seed=1))))
    g3a, g3b = mk(seed=75), mk(seed=75)
    check("同种子 fallback 决策逐位一致（与外部状态无关）",
          all(g3a.dealer_fallback_decision() == g3b.dealer_fallback_decision()
              for _ in range(5)))
    g3a.setup({"her_mood": "savage"})        # 引擎只收种子，情绪键被无视
    check("setup 忽略情绪键（P78）", g3a._seed == 75
          and "her_mood" not in vars(g3a))

    # state_text（给她看）：三区一句话+比分+心愿鱼，永不含剧本（信息公平）
    g4 = mk(seed=77)
    txt = g4.state_text()
    check("state_text 含比分/心愿鱼/三区一句话/选区 JSON 指令",
          "比分" in txt and SPECIES[g4._wish_id]["name"] in txt
          and all(zn in txt for zn in ("静水湾", "芦苇荡", "深水潭"))
          and '"zone"' in txt)
    her_pick(g4)
    g4.act("cast", HUGE, {"zone": "shallow"})
    s = g4._my_script
    txt2 = g4.state_text()
    leak = []
    if (s["species_id"] != g4._wish_id
            and SPECIES[s["species_id"]]["name"] in txt2):
        leak.append("species")
    if str(s["weight_kg"]) in txt2 or str(s["T_ms"]) in txt2:
        leak.append("numbers")
    check("state_text 不含本回合剧本（鱼种/重量/真咬时刻）", not leak)
    check("state_text 在 performing 无选区 JSON 指令", '"zone"' not in txt2)
    check("betting 相 state_text 为等待语", "等待用户下注" in
          FishingGame().state_text())


# ----------------------------------------------------------------------
# 9. 剧本隐私（G6 §6.4/§11-3：奖励信息段不出快照，真咬标记公开）
# ----------------------------------------------------------------------
def _walk(obj):
    """深遍历：(key, value) 全收集。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def t_privacy():
    print("[privacy]")
    g = mk(seed=987654321)
    her_pick(g)
    g.act("cast", HUGE, {"zone": "deep"})
    p = g.state_payload(1)
    raw = json.dumps(p, ensure_ascii=False)
    check("seed 不在 payload（键与值都不在）",
          "seed" not in raw and "987654321" not in raw)
    check("performing 期 last_round=None（鱼种/重量零泄出）",
          p["last_round"] is None)
    check("全树无 weight_kg 键", all(k != "weight_kg" for k, _ in _walk(p)))
    s = g._my_script
    hs = g._her_script
    sid_vals = {v for k, v in _walk(p) if k == "species_id"}
    check("本回合剧本鱼种未绑定进 payload（双方，心愿鱼除外）",
          sid_vals <= {g._wish_id}
          and (s["species_id"] in sid_vals) == (s["species_id"] == g._wish_id)
          and (hs["species_id"] in sid_vals) == (hs["species_id"] == g._wish_id))
    check("揭晓前 size_tier=None", p["size_tier"] is None)
    sched = p["bite_schedule"]
    reals = [b for b in sched if b["real"]]
    check("bite_schedule 真咬恰一条且=剧本 T、假咬带 real=False、升序",
          len(reals) == 1 and reals[0]["t_ms"] == s["T_ms"]
          and len(sched) == len(s["fakes"]) + 1
          and [b["t_ms"] for b in sched] == sorted(b["t_ms"] for b in sched)
          and all(b["t_ms"] < s["T_ms"] for b in sched if not b["real"]))
    check("species_catalog 公开全量且不含 base/权重（只 name/tier/rarity/flavor）",
          set(p["species_catalog"]) == set(SPECIES)
          and all(set(v) == {"name", "tier", "rarity", "flavor"}
                  for v in p["species_catalog"].values()))
    check("struggle_table 四档随快照下发",
          set(p["struggle_table"]) == {"S", "M", "L", "XL"})
    check("快照恒带提竿窗两键", p["strike_window_ms"] == 3000
          and p["strike_tolerance_ms"] == 200)
    # 中钩进 reeling：体型档公开（遛鱼期唯一公开的剧本段）
    hook(g)
    p2 = g.state_payload(1)
    check("reeling 期 size_tier 公开=剧本档、bite_schedule 收起",
          p2["size_tier"] == s["tier"] and p2["bite_schedule"] is None)
    check("reeling 期 last_round 仍 None（未揭晓）", p2["last_round"] is None)
    land(g)
    p3 = g.state_payload(1)
    check("回合闭合才随 last_round 揭晓鱼种/重量",
          p3["last_round"]["my"]["species_id"] == s["species_id"]
          and p3["last_round"]["my"]["weight_kg"] == s["weight_kg"]
          and p3["size_tier"] is None)
    check("seed 进 to_snapshot（recover 用）",
          g.to_snapshot()["seed"] == 987654321)


# ----------------------------------------------------------------------
# 10. 快照 round-trip 与恢复续打（G6 §6.4/§11-1/2，G9 P16 教训）
# ----------------------------------------------------------------------
def t_snapshot():
    print("[snapshot]")

    def build(phase_at):
        g = mk(seed=83)
        if phase_at != "rod":
            her_pick(g)
            g.act("cast", HUGE, {"zone": "reed"})
        if phase_at in ("reeling", "settled"):
            hook(g)
        if phase_at == "settled":
            land(g)
            for z in ("shallow", "deep", "shallow", "reed"):
                play_round(g, z)
        return g

    for phase_at in ("betting", "rod", "performing", "reeling", "settled"):
        g = FishingGame() if phase_at == "betting" else build(phase_at)
        if phase_at == "betting":
            g.new_round(10, 1000)
        snap = g.to_snapshot()
        restored = FishingGame.from_snapshot(json.loads(json.dumps(snap)))
        check(f"快照 JSON 往返一致（{phase_at}）", restored.to_snapshot() == snap)
    # 中途恢复续打：r2 遛鱼中恢复 → 两边打完逐位一致（seed+consumed 快进重放）
    g = mk(seed=85)
    play_round(g, "shallow")
    her_pick(g)
    g.act("cast", HUGE, {"zone": "deep"})
    hook(g)
    snap = json.loads(json.dumps(g.to_snapshot()))
    g2 = FishingGame.from_snapshot(snap)
    land(g)
    land(g2)
    play_all(g, ("shallow", "reed", "deep", "shallow"))
    play_all(g2, ("shallow", "reed", "deep", "shallow"))
    check("r2 遛鱼中恢复 → 终局快照逐位一致",
          g.to_snapshot() == g2.to_snapshot())
    check("终局结果一致（总分/outcome/history/consumed）",
          (g._my_total, g._her_total, g._outcome, g._history, g._consumed)
          == (g2._my_total, g2._her_total, g2._outcome, g2._history,
              g2._consumed))
    # 恢复后继续的下一 cast 剧本逐位一致（流位置复原的硬证据）
    g3 = mk(seed=87)
    play_round(g3, "shallow")
    g4 = FishingGame.from_snapshot(json.loads(json.dumps(g3.to_snapshot())))
    her_pick(g3)
    g3.act("cast", HUGE, {"zone": "deep"})
    her_pick(g4)
    g4.act("cast", HUGE, {"zone": "deep"})
    check("恢复后下一竿剧本逐位一致（consumed 快进正确）",
          g3._my_script == g4._my_script
          and g3._her_script == g4._her_script)
    try:
        FishingGame.from_snapshot({"v": 0})
        check("旧版快照拒绝", False)
    except GameError as e:
        check("旧版快照拒绝", e.code == "invalid_state")


# ----------------------------------------------------------------------
# 11. drift_events 情绪钩子（G6 §5.3/§11-10：按局事实、去重升序、键名合法）
# ----------------------------------------------------------------------
def t_drift():
    print("[drift]")
    key_re = re.compile(r"^[a-z_]{3,32}$")
    zones = ("shallow", "reed", "deep", "shallow", "reed")

    def rig_and_finish(seed, rig_round, rig_sid):
        """在 rig_round 白盒把剧本对齐指定鱼种后入护，打完全局返回
        (引擎, 第五回合批里的 settle 效果)。"""
        g = mk(seed=seed)
        fx_last = []
        for i, z in enumerate(zones, 1):
            her_pick(g)
            g.act("cast", HUGE, {"zone": z})
            hook(g)
            if g._phase == "reeling":
                if i == rig_round:
                    sp = SPECIES[rig_sid]
                    g._my_script["species_id"] = rig_sid
                    g._my_script["tier"] = sp["tier"]
                    g._my_script["weight_kg"] = round(
                        (sp["w_min"] + sp["w_max"]) / 2, 2)
                    lo, hi = REEL["duration_bounds_ms"][sp["tier"]]
                    fx_last = g.act("reel", HUGE,
                                    {"result": "landed",
                                     "duration_ms": (lo + hi) // 2})
                else:
                    fx_last = land(g)
        return g, next(e for e in fx_last if e.get("kind") == "settle")

    def expected(g):
        s = set()
        if g._user_big:
            s.add("fishing_big_catch")
        if g._user_wish:
            s.add("fishing_wish_user")
        if g._her_wish:
            s.add("fishing_wish_her")
        return sorted(s)

    wish_id = mk(seed=101)._wish_id
    g2, se2 = rig_and_finish(101, 2, wish_id)
    check("用户钓中心愿鱼 → drift 含 fishing_wish_user",
          "fishing_wish_user" in se2["event_payload"]["drift_events"]
          and g2._user_wish is True)
    g3, se3 = rig_and_finish(103, 3, "lake_lord")
    check("用户钓上 XL 大物 → drift 含 fishing_big_catch",
          "fishing_big_catch" in se3["event_payload"]["drift_events"]
          and g3._user_big is True)
    all_ok = True
    for se in (se2, se3):
        dv = se["event_payload"]["drift_events"]
        if (dv != sorted(set(dv)) or not all(key_re.match(k) for k in dv)
                or not set(dv) <= DRIFT_KEYS):
            all_ok = False
    check("drift_events 键名合法/去重/升序/⊆已知三键", all_ok)
    check("drift 与局事实精确一致（按引擎事实旗标重算）",
          all(se["event_payload"]["drift_events"] == expected(gg)
              for gg, se in ((g2, se2), (g3, se3))))


# ----------------------------------------------------------------------
# 12. commentary 决策对注册（G6 §5.1，批3：_DECIDERS/_PROMPT_BUILDERS/fallback 池）
# ----------------------------------------------------------------------
def t_commentary():
    print("[commentary]")
    from games import commentary as C
    from games.rivalry import GAME_NAMES
    check("决策解析器已注册", C._DECIDERS.get("fishing") is C._fishing_parse)
    check("prompt 构造器已注册",
          C._PROMPT_BUILDERS.get("fishing") is C._fishing_prompts)
    d, say = C._fishing_parse('{"zone": "reed", "say": "看我的大物"}')
    check("parse 合法决策", d == {"zone": "reed", "say": "看我的大物"}
          and say == "看我的大物")
    d, say = C._fishing_parse('{"zone": "  DEEP ", "comment": ""}')
    check("parse 区名大小写/空白宽容+沉默", d == {"zone": "deep", "say": None}
          and say is None)
    check("parse 拒绝非法", all(C._fishing_parse(x) is None for x in (
        "", "not json", '{"zone": "ocean"}', '{"zone": null}', '{"say": "hi"}',
        '{"zone": 1}', '{"pick": 2}')))
    check("zone 范围引擎独立兜底（parse 过但引擎可拒）",
          not mk(seed=1).is_dealer_decision_legal({"zone": "ocean"}))
    persona = {"name": "小樱", "personality": "活泼", "speaking_style": "口语"}
    pp, up = C._fishing_prompts(persona, "局面文本", "moderate")
    check("prompt 构造（persona+局面+JSON 格式）", isinstance(pp, str)
          and isinstance(up, str) and "局面文本" in up and '"zone"' in up)
    events = ("cast", "tease", "big", "wish_user", "wish_her", "settle")
    check("fallback 池六事件组", all(f"fishing:{k}" in C.FALLBACK_LINES
                                     for k in events))
    check("事件描述已登记", all(f"fishing:{k}" in C._EVENT_DESC for k in events))
    check("fallback 抽词不炸", all(isinstance(C._fallback(f"fishing:{k}"), str)
                                   for k in events))
    check("rivalry GAME_NAMES 已登记", GAME_NAMES.get("fishing") == "钓鱼对决")


# ----------------------------------------------------------------------
# 13. service 级：接线全链（G6 详设 §11 service 级 + §7 交接协议，批3）
# ----------------------------------------------------------------------
def _service_mocks():
    class _FakePersona:
        def get(self):
            return {"name": "小樱", "personality": "活泼", "speaking_style": "口语"}

    class _FakeConfig:
        def __init__(self, data=None):
            self.data = data or {}

        def get(self, key, default=None):
            node = self.data
            for k in key.split("."):
                if not isinstance(node, dict) or k not in node:
                    return default
                node = node[k]
            return node
    return _FakePersona, _FakeConfig


_FakePersona, _FakeConfig = _service_mocks()
_SVC_CFG = {"game": {"bet_min": 10, "bet_max": 5000,
                     "wager": {"enabled": True, "cap": 100}}}


def make_service(tmpdir, cfg=None):
    from core.db_writer import DatabaseWriter, Reader
    from economy import Economy
    from games.service import GameService
    import db as schema
    from store import Store
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    store = Store(writer, reader, lambda: 1)
    if not hasattr(cfg, "get") or isinstance(cfg, dict):
        cfg = _FakeConfig(cfg or {"game": {"bet_min": 10, "bet_max": 5000}})
    svc = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                      economy=economy, store=store)
    return svc, writer, reader, economy, store


def _insert_session(tmpdir, snap, status="player_turn", bet=80):
    """手工注入一条进行中对局行（崩溃恢复场景用）。"""
    from core.db_writer import DatabaseWriter
    import db as schema
    w = DatabaseWriter(os.path.join(tmpdir, "test.db"))
    w.execute(schema.apply_schema)
    w.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    w.execute(lambda c: c.execute(
        "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
        "VALUES ('fishing', ?, ?, ?)",
        (status, bet, json.dumps(snap, ensure_ascii=False))))


def t_service():
    print("[service]")
    import asyncio
    import tempfile
    svc, _, reader, economy, _ = make_service(tempfile.mkdtemp(prefix="aigirl_fs_"),
                                              _SVC_CFG)

    async def scenario():
        st = await svc.start("fishing", {"seed": 123})
        check("开局 betting 且带外壳注入键",
              st["phase"] == "betting" and st["game"] == "fishing"
              and all(k in st for k in ("session_id", "avatars", "her_purse",
                                        "her_stake", "bet_min", "bet_max")))
        st = await svc.bet(100)
        check("下注扣款+彩头开押+她 fallback 选区完成（payload=rod 内部相/她已选区）",
              st["balance"] == 800 and st["phase"] == "rod"
              and st["her_zone"] in ZONES3
              and svc._engine.phase == "player_turn"
              and st["her_stake"] == 100 and economy.her_purse() == 100)
        check("心愿鱼已公开", st["wish"] is not None
              and st["wish"]["species_id"] in SPECIES)
        zones = ("shallow", "reed", "deep", "shallow", "reed")
        for r in range(5):
            st = await svc.action("cast", {"zone": zones[r]})
            if r == 0:
                check("cast 回 performing+bite_schedule",
                      st["phase"] == "performing"
                      and bool(st["bite_schedule"]))
            t_real = next(b["t_ms"] for b in st["bite_schedule"] if b["real"])
            st = await svc.action("strike", {"t_ms": t_real})
            if st["phase"] == "reeling":
                lo, hi = REEL["duration_bounds_ms"][st["size_tier"]]
                st = await svc.action("reel", {"result": "landed",
                                               "duration_ms": (lo + hi) // 2})
        check("五回合后 settled 且 outcome 合法", st["phase"] == "settled"
              and st["outcome"] in ("win", "lose", "draw"))
        oc = st["outcome"]
        expect = {"win": 1200, "draw": 1000, "lose": 800}[oc]
        purse = {"win": 100, "draw": 200, "lose": 300}[oc]   # 赢家通吃=她已付的彩头不退
        check(f"结算+彩头对账（{oc} → 余额 {expect} / 她钱包 {purse}）",
              economy.balance() == expect and economy.her_purse() == purse)
        txs = [(t["type"], t["amount"]) for t in reader.query(
            "SELECT type, amount FROM transactions ORDER BY id")]
        want = [("game_bet", -100), ("game_sidepot", -100)]
        if oc == "win":
            want += [("game_fishing_settle", 200), ("game_sidepot", 200)]
        elif oc == "draw":
            want += [("game_fishing_settle", 100), ("game_sidepot", 100)]
        else:
            want += [("game_fishing_settle", 0)]
        check("流水链（tx_type=game_fishing_settle + 彩头行序正确）", txs == want)
        check("game_end 事件落库", len(reader.query(
            "SELECT * FROM events WHERE type='game_end'")) == 1)
        rows = reader.query(
            "SELECT action, fallback FROM game_rounds WHERE actor='her'")
        pz = [r for r in rows if r["action"] == "pick_zone"]
        check("她的选区审计 5 条全标 fallback（模型缺席走兜底）",
              len(pz) == 5 and all(r["fallback"] == 1 for r in pz))
        # 结算重放守卫：手工再发一份 settle 效果，钱不动
        before = economy.balance()
        await svc._process([{
            "kind": "settle",
            "outcome": {"win": "win", "draw": "push", "lose": "lose"}[oc],
            "payout": 200, "summary": "重放", "tx_type": "game_fishing_settle",
            "event_payload": {"game": "fishing"}, "system": "重放",
            "memory": {"content": "重放", "importance": 1.0},
            "comment": {"event": "fishing:settle"}, "finish": None}])
        check("settle 重放被守卫拦截（不双入账）", economy.balance() == before)

        # 崩溃恢复 A：dealer_turn 相（下注后她未选区）→ 新实例恢复并自动续完选区
        tmpdir2 = tempfile.mkdtemp(prefix="aigirl_fs2_")
        g = FishingGame()
        g.new_round(10, 5000)
        g.setup({"seed": 456})
        g.place_bet(50, HUGE)
        check("注入行前引擎在 dealer_turn", g.phase == "dealer_turn")
        _insert_session(tmpdir2, g.to_snapshot(), status="dealer_turn", bet=50)
        svc3, _, _, _, _ = make_service(tmpdir2)
        check("新实例恢复对局", svc3._engine is not None
              and svc3._engine.phase == "dealer_turn" and svc3._engine.db_bet == 50)
        await svc3.resume_dealer()
        check("恢复后她的选区自动续完",
              svc3._engine.phase == "player_turn"
              and svc3._engine._her_zone in ZONES3)

        # 崩溃恢复 B：performing 相（咬口演出中）→ 快照恢复后经 service 续打
        tmpdir3 = tempfile.mkdtemp(prefix="aigirl_fs3_")
        g2 = FishingGame()
        g2.new_round(10, 5000)
        g2.setup({"seed": 789})
        g2.place_bet(80, HUGE)
        d = g2.dealer_fallback_decision()
        g2.apply_dealer_decision(d)
        g2.act("cast", HUGE, {"zone": "reed"})
        _insert_session(tmpdir3, g2.to_snapshot(), status="player_turn", bet=80)
        svc4, _, _, _, _ = make_service(tmpdir3)
        check("performing 快照恢复（player_turn）", svc4._engine is not None
              and svc4._engine.phase == "player_turn")
        st4 = await svc4.action("strike", {"t_ms": real_T(svc4._engine)})
        check("恢复后续打：strike 中钩进 reeling", st4["phase"] == "reeling"
              and st4["size_tier"] in ("S", "M", "L", "XL"))
        lo, hi = REEL["duration_bounds_ms"][st4["size_tier"]]
        st4 = await svc4.action("reel", {"result": "landed",
                                         "duration_ms": (lo + hi) // 2})
        check("恢复后续打：reel 揭晓并推进（第 2 回合她已自动选区）",
              st4["phase"] == "rod" and st4["round_no"] == 2
              and st4["her_zone"] in ZONES3
              and svc4._engine.phase == "player_turn")

    asyncio.run(scenario())


def t_service_abandon():
    print("[service_abandon]")
    import asyncio
    import tempfile
    from games.base import GameError
    svc, _, reader, economy, _ = make_service(
        tempfile.mkdtemp(prefix="aigirl_fsa_"), _SVC_CFG)

    async def scenario():
        await svc.start("fishing", {"seed": 321})
        await svc.bet(100)
        st = await svc.abandon()
        check("放弃双方各退（余额/她钱包全回原样 / 壳 payload 无对局）",
              st["active"] is False and economy.balance() == 1000
              and economy.her_purse() == 200)
        txs = [t["type"] for t in reader.query(
            "SELECT type FROM transactions ORDER BY id")]
        check("放弃流水链（bet/sidepot/refund/sidepot 退）",
              txs == ["game_bet", "game_sidepot", "game_refund", "game_sidepot"])
        try:
            await svc.abandon()
            check("二次放弃拒绝", False)
        except GameError:
            check("二次放弃拒绝", True)

    asyncio.run(scenario())


def t_aftercare_drift():
    print("[aftercare_drift]")
    import asyncio
    from games.aftercare import Aftercare

    class _FakeEmotion:
        def __init__(self):
            self.calls = []

        def apply_event(self, key, **ctx):
            self.calls.append(key)

    cfg = _FakeConfig({"game": {"afterchat": {"enabled": False}}})

    def mk_aftercare(emo):
        ac = Aftercare(cfg, None, None, None, lambda: None, _FakePersona(), None)
        ac.emotion = emo
        return ac
    emo = _FakeEmotion()
    asyncio.run(mk_aftercare(emo).on_settle(
        {"summary": "局", "event_payload":
         {"drift_events": ["fishing_big_catch", "fishing_wish_user"]}}, "fishing"))
    check("drift_events 逐键转发 apply_event（afterchat 关也转发）",
          emo.calls == ["fishing_big_catch", "fishing_wish_user"])
    emo2 = _FakeEmotion()
    asyncio.run(mk_aftercare(emo2).on_settle(
        {"summary": "局", "event_payload": {"drift_events": ["fishing_wish_her"]}},
        "fishing"))
    check("emotion 注入即转发 wish_her", emo2.calls == ["fishing_wish_her"])
    emo3 = _FakeEmotion()
    ac3 = Aftercare(cfg, None, None, None, lambda: None, _FakePersona(), None)
    ac3.emotion = None
    asyncio.run(ac3.on_settle(
        {"summary": "局", "event_payload": {"drift_events": ["fishing_wish_her"]}},
        "fishing"))
    check("emotion 未注入跳过不炸", emo3.calls == [])
    emo4 = _FakeEmotion()
    asyncio.run(mk_aftercare(emo4).on_settle({"summary": "旧桌局"}, "pachinko"))
    check("无 drift_events 的旧桌 settle 零转发", emo4.calls == [])
    check("drift 三键已落 config（apply_event 读取处口径）",
          all(isinstance(config_module.DEFAULT_CONFIG["emotion"]["drift"].get(k), dict)
              for k in ("fishing_big_catch", "fishing_wish_user",
                        "fishing_wish_her")))
    check("invite_games 已含 fishing",
          "fishing" in config_module.DEFAULT_CONFIG["proactive"]["invite_games"])


def main():
    t_registry()
    t_config_lock()
    t_config_migrate_feel()
    t_params_override()
    t_bet_abandon()
    t_strike_window()
    t_reel()
    t_distribution()
    t_her_winrate()
    t_state_machine()
    t_decision()
    t_privacy()
    t_snapshot()
    t_drift()
    t_commentary()
    t_service()
    t_service_abandon()
    t_aftercare_drift()
    ok = sum(_results)
    print(f"===== 结果: {ok} 通过, {len(_results) - ok} 失败 =====")
    sys.exit(0 if ok == len(_results) else 1)


if __name__ == "__main__":
    main()
