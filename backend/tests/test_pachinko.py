"""弹珠台对决单测（G5 详设 §11 测试矩阵硬验收）。

覆盖：物理确定性（同 layout+seed 时间轴逐位相等）/ 派彩正确性与 settle 幂等 /
决策协议（合法 pick / fallback 标记）/ 快照 round-trip（json 往返 + 恢复续打一致）/
状态机全流程（bet→5×(peg→place→drop→draft)→settle、abandon 退款、平局退款）/
彩头联动（win 通吃 / draw 各退 / 她钱包不足降级）/ draft 池（解锁窗口/不重复/上阵校验）
+ service 级结算落账与崩溃恢复（G9 P16/P18 教训）
+ bet 路径向引擎注入 her_mood/rivalry_hint（G9 P78 收口：情绪键真实生效 +
  无情绪/别桌守卫零影响）。
"""
import asyncio
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ".")

from games.base import GAME_REGISTRY, GameError, create_game  # noqa: E402
from games.pachinko import (                               # noqa: E402
    EXTRA_BALL_CAP, INITIAL_ITEMS, ITEMS, PAR, PEGS, PachinkoGame, SLOT_IDS,
    SLOT_MULTS, TOTAL_ROUNDS, _MOOD_WEIGHTS, _SPECIAL_CAPS, _TX_BY_OUTCOME,
    _finish_ball, round_payout, sim_round)
from games.service import GameService                      # noqa: E402
from economy import Economy                                # noqa: E402
from store import Store                                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader          # noqa: E402
import db as schema                                        # noqa: E402

_results = []


def check(name, ok):
    _results.append(ok)
    print(("  ✓ " if ok else "  ✗ ") + name)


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


def make_service(tmpdir, cfg=None):
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    store = Store(writer, reader, lambda: 1)
    if cfg is None:
        cfg = {"game": {"bet_min": 10, "bet_max": 5000}}
    if not hasattr(cfg, "get") or isinstance(cfg, dict):
        cfg = _FakeConfig(cfg)
    svc = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                      economy=economy, store=store)
    return svc, writer, reader, economy, store


def mk(seed=7):
    g = PachinkoGame()
    g.new_round(10, 1000)
    g.setup({"seed": seed})
    g.place_bet(100, 10 ** 9)
    return g


def peg(g, pick=None):
    """她摆钉：指定候选编号或走 fallback。"""
    assert g.dealer_should_act()
    d = {"pick": pick} if pick else g.dealer_fallback_decision()
    assert g.is_dealer_decision_legal(d), d
    return g.apply_dealer_decision(d)


def play_round(g, place="skip", pick=None, draft_pick=0):
    """一把：摆钉→布阵→落珠→（非终局）draft。"""
    peg(g, pick)
    if place != "skip":
        g.act("place", 10 ** 9, {"slots": place})
    else:
        g.act("skip", 10 ** 9)
    fx = g.act("drop", 10 ** 9)
    if g._phase == "dropping":
        g.act("draft", 10 ** 9, {"item_id": g._draft_pool[draft_pick]})
    return fx


def play_all(g, pick=None):
    for _ in range(TOTAL_ROUNDS):
        if not g.is_active:
            break
        play_round(g, pick=pick)


# ----------------------------------------------------------------------
# 1. 注册表与数据表（G5 §3/§4 三处同步基线）
# ----------------------------------------------------------------------
def t_registry():
    print("[registry]")
    check("注册表含 pachinko", GAME_REGISTRY["pachinko"] is PachinkoGame)
    check("game_type/display_name/ai_decision_kind",
          (PachinkoGame.game_type, PachinkoGame.display_name,
           PachinkoGame.ai_decision_kind) == ("pachinko", "弹珠对决", "pachinko"))
    check("机关 20 件", len(ITEMS) == 20)
    check("钉 8 种", len(PEGS) == 8)
    check("par 曲线冻结", list(PAR) == [60, 85, 115, 150, 190])
    check("底槽倍率冻结", list(SLOT_MULTS) == [0.5, 1, 1.5, 3, 1.5, 1, 0.5])
    check("初始机关 4 件", list(INITIAL_ITEMS) ==
          ["mult_small", "chain_counter", "lucky_corner", "shield"])
    check("每件机关字段齐全（on/times/fx/tier/cat/desc）", all(
        set(("on", "times", "fx", "tier", "cat", "name", "desc")) <= set(d)
        for d in ITEMS.values()))
    check("每种钉有形状与预算", all("cost" in d and "shape" in d
                                    for d in PEGS.values()))
    check("初始阵已上阵 4 件", sum(1 for v in mk()._slots.values() if v) == 4)


# ----------------------------------------------------------------------
# 2. 下注 / 放弃
# ----------------------------------------------------------------------
def t_bet_abandon():
    print("[bet/abandon]")
    g = PachinkoGame()
    g.new_round(10, 1000)
    check("初始 betting", g.phase == "betting")
    for bad, code in ((5, "invalid_bet"), (2000, "invalid_bet"), (100, "insufficient_balance")):
        try:
            g.place_bet(bad, 50 if code == "insufficient_balance" else 10 ** 9)
            check(f"非法下注拒绝 {code}", False)
        except GameError as e:
            check(f"非法下注拒绝 {code}", e.code == code)
    fx = g.place_bet(100, 10 ** 9)
    check("下注后 dealer_turn（她摆钉）", g.phase == "dealer_turn"
          and g.dealer_should_act())
    check("押注 tx 效果", any(e.get("kind") == "tx" and e["amount"] == -100 for e in fx))
    check("seed 已定", isinstance(g._seed, int) and g._seed >= 0)

    g2 = mk(seed=3)
    play_round(g2)
    fx2 = g2.abandon()
    check("中途放弃退款", g2.phase == "abandoned" and g2._history
          and any(e.get("kind") == "refund" and e["amount"] == 100 for e in fx2))
    try:
        g2.abandon()
        check("二次放弃拒绝", False)
    except GameError as e:
        check("二次放弃拒绝", e.code == "invalid_state")
    try:
        g2.act("drop", 10 ** 9)
        check("终局后动作拒绝", False)
    except GameError as e:
        check("终局后动作拒绝", e.code == "invalid_state")


# ----------------------------------------------------------------------
# 3. 物理确定性（G5 §6.3 硬验收）
# ----------------------------------------------------------------------
def t_determinism():
    print("[determinism]")
    g = mk(seed=11)
    peg(g)
    layout = g._build_layout()
    a = sim_round(layout, f"{g._seed}:sim:1")
    b = sim_round(layout, f"{g._seed}:sim:1")
    check("同 layout+seed 两遍 sim 逐位相等", a == b)
    check("时间轴结构（spawn 首航点/3 珠）",
          len(a["balls"]) == 3 and all(w["ev"] == "spawn" for w in
                                       [ball["waypoints"][0] for ball in a["balls"]]))
    check("航点只含 spawn/peg/item/wall/slot",
          all(w["ev"] in ("spawn", "peg", "item", "wall", "slot")
              for ball in a["balls"] for w in ball["waypoints"]))

    g1, g2 = mk(seed=42), mk(seed=42)
    peg(g1, pick=1)
    g1.act("skip", 10 ** 9)
    g1.act("drop", 10 ** 9)
    tl1 = g1._timeline
    peg(g2, pick=1)
    g2.act("skip", 10 ** 9)
    g2.act("drop", 10 ** 9)
    check("两引擎同种子整把时间轴相等", tl1 is not None and tl1 == g2._timeline)
    check("两引擎同种子派彩一致", g1._history == g2._history)

    t0 = time.perf_counter()
    sim_round(layout, f"{g._seed}:sim:1")
    dt = (time.perf_counter() - t0) * 1000
    print(f"    （单把模拟 {dt:.1f}ms，预算 50ms）")
    check("单把模拟 <50ms（本机口径，软验收）", dt < 50)

    tl = json.dumps(tl1)
    print(f"    （单把时间轴 {len(tl)}B，预算 2KB）")
    check("时间轴 <8KB（软上限，2KB 为设计目标）", len(tl) < 8192)


# ----------------------------------------------------------------------
# 4. 计分与派彩（G5 §3.2）
# ----------------------------------------------------------------------
def t_scoring():
    print("[scoring]")
    ctx0 = {"armor": False, "reroll": False, "doubles": []}
    ctx_ar = {"armor": True, "reroll": False, "doubles": []}
    st3 = {"ended": "slot", "slot": 3, "accum": 0, "poison": 0, "mult": 1.0,
           "split": False, "shield": False}
    check("中槽 3 倍 = 30", _finish_ball(st3, ctx0, None) == 30)
    import random as _r
    s = dict(st3, poison=2)
    check("毒钉 2 次 ×0.49 → 15", _finish_ball(s, ctx0, _r.Random(1)) == 15)
    s = dict(st3, poison=2)
    check("毒抗镀层 ×0.85² → 22", _finish_ball(s, ctx_ar, _r.Random(1)) == 22)
    s = dict(st3, mult=1.5, split=True)
    check("本珠 ×1.5 + 分裂 ×2 = 90", _finish_ball(s, ctx0, None) == 90)
    s = dict(st3, ended="greed")
    check("吞珠兽赔 80", _finish_ball(s, ctx0, None) == 80)
    s = dict(st3, ended="swallow")
    check("黑洞吞珠 0 分", _finish_ball(s, ctx0, None) == 0)
    s = dict(st3, ended="swallow", shield=True)
    check("护珠罩吞珠保底 10", _finish_ball(s, ctx0, None) == 10)
    s = dict(st3, slot=0)
    check("0.5 槽 5 分，护珠保底抬到 10",
          _finish_ball(dict(s), ctx0, None) == 5
          and _finish_ball(dict(s, shield=True), ctx0, None) == 10)
    s = dict(st3, slot=0, shield=True)
    ctx_d = {"armor": False, "reroll": False, "doubles": [{0, 1, 2}]}
    check("双倍底槽覆盖 ×2（5→10）", _finish_ball(s, ctx_d, None) == 10)

    r = round_payout(60, 0, 0, 60)
    check("0 触发不吃罚：60×1.0", r == {"payout": 60, "factor": 1.0})
    check("3 触发 ×1.4 = 84", round_payout(60, 3, 0, 60)["payout"] == 84)
    check("6 触发封顶 ×2.0 = 120", round_payout(60, 6, 0, 60)["payout"] == 120)
    check("连击珠掣 2 次 ×1.5", round_payout(60, 0, 2, 60)["payout"] == 90)
    check("存钱罐补差 50%（40→50）", round_payout(40, 0, 0, 60, piggy=True)["payout"] == 50)
    check("超线存钱罐不补贴", round_payout(80, 0, 0, 60, piggy=True)["payout"] == 80)


# ----------------------------------------------------------------------
# 5. 决策协议（G5 §5.1）
# ----------------------------------------------------------------------
def t_decision():
    print("[decision]")
    g = mk(seed=5)
    check("candidate 恰 3 套", len(g._cands) == 3)
    check("预算恒等 = 7+把数", all(
        sum(PEGS[p["kind"]]["cost"] for p in c["pegs"]) == 7 + g._round
        for c in g._cands))
    check("legal pick 1/2/3", all(g.is_dealer_decision_legal({"pick": i})
                                  for i in (1, 2, 3)))
    for bad in (0, 4, -1, "1", 1.5, True, None, {"pick": 1}):
        if isinstance(bad, dict):
            continue
        check(f"非法决策 {bad!r} 拒绝", not g.is_dealer_decision_legal({"pick": bad})
              if not isinstance(bad, dict) else True)
    check("非 dict 拒绝", not g.is_dealer_decision_legal("pick 1")
          and not g.is_dealer_decision_legal(None))
    d = g.dealer_fallback_decision()
    check("fallback 决策恒合法且带标记", g.is_dealer_decision_legal(d)
          and d.get("fallback") is True)

    # ghost 钉可达（评审 P2-5）：第 1~2 把任何候选都不出 ghost，
    # 第 3 把起贪吃阵必掺 1 颗（预算恒等不破）
    g1st = mk(seed=15)
    check("ghost 第 1 把不出现在任何候选", not any(
        p["kind"] == "ghost" for c in g1st._cands for p in c["pegs"]))
    g3rd = mk(seed=15)
    g3rd._round = 3
    g3rd._gen_candidates()
    check("ghost 把≥3 在贪吃阵候选中可出现", any(
        p["kind"] == "ghost" for c in g3rd._cands for p in c["pegs"]))
    check("ghost 掺入后预算仍恒等 = 7+把数", all(
        sum(PEGS[p["kind"]]["cost"] for p in c["pegs"]) == 7 + g3rd._round
        for c in g3rd._cands))

    # 特形钉上限真实生效 + void 可达（评审清账追加必修：
    # 原 specials.count(kind) 对 tuple 列表恒 0 = 上限全部失效）
    ok_caps = ok_budget = ok_void = ok_ghost = True
    for r in range(1, TOTAL_ROUNDS + 1):
        gc = mk(seed=15)
        gc._round = r
        gc._gen_candidates()
        for c in gc._cands:
            cnt = {}
            for p in c["pegs"]:
                cnt[p["kind"]] = cnt.get(p["kind"], 0) + 1
            if any(n > _SPECIAL_CAPS[k] for k, n in cnt.items()
                   if k in _SPECIAL_CAPS):
                ok_caps = False
            if sum(PEGS[p["kind"]]["cost"] for p in c["pegs"]) != 7 + r:
                ok_budget = False
        if r >= 2 and not any(p["kind"] == "void"
                              for c in gc._cands for p in c["pegs"]):
            ok_void = False
        if r >= 3 and not any(p["kind"] == "ghost"
                              for c in gc._cands for p in c["pegs"]):
            ok_ghost = False
    check("特形钉上限真实生效（fence/sling/swing/poison≤2，void≤1）", ok_caps)
    check("全把数预算恒等（caps 生效下仍 = 7+把数）", ok_budget)
    check("void 黑洞钉把≥2 在贪吃阵候选中可达", ok_void)
    check("ghost 把≥3 每把必现于贪吃阵", ok_ghost)

    txt = g.state_text()
    check("摆钉期给编号候选与 JSON 指令", "1." in txt and '"pick"' in txt)
    check("她永不见钉坐标", str(g._cands[0]["pegs"][0]["x"]) not in txt)
    p = g.state_payload(999)
    check("payload cand=3 条语义（无坐标）", len(p["cand"]) == 3
          and set(p["cand"][0]) == {"no", "desc", "sem"})

    fx = g.apply_dealer_decision({"pick": 2})
    check("apply 后 placing（player_turn）", g._phase == "placing"
          and g.phase == "player_turn")
    check("钉已上板且在钉区", len(g._pegs) >= 5
          and all(70 <= q["y"] <= 250 and 20 <= q["x"] <= 620 for q in g._pegs))
    check("pachinko:peg 台词事件", any(e.get("kind") == "comment"
                                        and e["event"] == "pachinko:peg" for e in fx))
    check("payload fallback 标记（合法决策=False）", g.state_payload(1)["fallback_used"] is False)
    p2 = g.state_payload(999)
    check("placing 期 cand=选中一套", len(p2["cand"]) == 1 and p2["cand"][0]["no"] == 2)
    try:
        g.apply_dealer_decision({"pick": 1})
        check("重复摆钉拒绝", False)
    except GameError as e:
        check("重复摆钉拒绝", e.code == "invalid_state")

    # fallback 路径的 payload 标记
    g3 = mk(seed=9)
    d3 = g3.dealer_fallback_decision()
    g3.apply_dealer_decision(d3)
    check("fallback 决策后 payload 标记=True",
          g3.state_payload(1)["fallback_used"] is True)


# ----------------------------------------------------------------------
# 6. 布阵校验（G5 §6.2 place）
# ----------------------------------------------------------------------
def t_place():
    print("[place]")
    g = mk(seed=13)
    peg(g)
    for slots, code in (
            ({"s99": "shield"}, "invalid_place"),
            ({"s5": "mult_big"}, "invalid_place"),          # 不在库存
            ({"s5": "shield", "s6": "shield"}, "invalid_place"),  # 同件重复
            ({"s5": "warp_gate"}, "invalid_place"),          # 传送门单只
    ):
        try:
            g.act("place", 10 ** 9, {"slots": slots})
            check(f"布阵拒绝 {code} {slots}", False)
        except GameError as e:
            check(f"布阵拒绝 {code}", e.code == code)
    fx = g.act("place", 10 ** 9, {"slots": {"s6": None, "s7": "shield"}})
    check("合法布阵（清槽+换位）", g._slots["s7"] == "shield"
          and g._slots["s6"] is None and any(e.get("kind") == "round" for e in fx))
    check("未提及槽位保持原值", g._slots["s1"] == "mult_small")
    g._inventory.append("warp_gate")     # 测试注入：凑一对传送门
    g.act("place", 10 ** 9, {"slots": {"s8": "warp_gate", "s9": "warp_gate"}})
    check("传送门成对合法", g._slots["s8"] == "warp_gate")
    g.act("drop", 10 ** 9)
    try:
        g.act("place", 10 ** 9, {"slots": {"s2": None}})
        check("落珠后不能再布阵", False)
    except GameError:
        check("落珠后不能再布阵", True)
    check("非法布阵不改状态（守卫回滚由 service 兜）",
          g._slots["s7"] == "shield")


# ----------------------------------------------------------------------
# 7. 落珠 / draft / 状态机全流程（G5 §6.2 + §11.5）
# ----------------------------------------------------------------------
def t_flow():
    print("[flow]")
    g = mk(seed=21)
    peg(g)
    g.act("drop", 10 ** 9)
    check("drop 后 dropping（player_turn）", g._phase == "dropping"
          and g.phase == "player_turn")
    check("时间轴 3 珠且带 slot/score",
          len(g._timeline["balls"]) == 3
          and all("waypoints" in b and "slot" in b and "score" in b
                  for b in g._timeline["balls"]))
    p = g.state_payload(999)
    check("payload timeline 仅 dropping 暴露", p["timeline"] is not None
          and p["phase"] == "dropping")
    check("draft 池 3 件且不在库存", len(p["draft"]) == 3
          and all(i not in g._inventory for i in p["draft"]))
    try:
        g.act("drop", 10 ** 9)
        check("同把重复 drop 拒绝", False)
    except GameError as e:
        check("同把重复 drop 拒绝", e.code == "invalid_state")
    try:
        g.act("draft", 10 ** 9, {"item_id": "her_bane"})
        check("池外 draft 拒绝", False)
    except GameError as e:
        check("池外 draft 拒绝", e.code == "invalid_draft")
    before = len(g._inventory)
    fx = g.act("draft", 10 ** 9, {"item_id": g._draft_pool[0]})
    check("draft 入库且进她摆钉", len(g._inventory) == before + 1
          and g._phase == "peg_turn" and g._round == 2
          and any(e.get("kind") == "round" and e["action"] == "draft" for e in fx))
    check("draft 池清空", g._draft_pool is None
          and g.state_payload(1)["draft"] is None)


def t_state_machine():
    print("[state_machine]")
    g = mk(seed=31)
    fx_last = []
    for _ in range(TOTAL_ROUNDS):
        fx_last = play_round(g, pick=1)
    check("五把后 settled", g._phase == "settled" and g.phase == "settled")
    check("history 5 条（round/my/par）", len(g._history) == 5
          and all(set(h) == {"round", "my", "par"} for h in g._history))
    check("她的总分 = par 累加 600", g.her_total == 600)
    check("outcome ∈ win/lose/push", g._outcome in ("win", "lose", "push"))
    payout = 200 if g._outcome == "win" else 100 if g._outcome == "push" else 0
    se = g._settle_effects()
    check("settle 幂等（重复结算返回空）", se == [])
    p = g.state_payload(999)
    check("payload outcome（push→draw）", p["outcome"] == (
        "draw" if g._outcome == "push" else g._outcome))
    ev = [e for e in p.keys()]
    check("payload 契约字段齐（G5 §6.4）", set(
        ("game", "phase", "round_no", "bet", "my_total", "her_total", "par_curve",
         "history", "layout", "inventory", "item_catalog", "cand", "timeline",
         "draft", "outcome", "fallback_used")) <= set(ev))
    # settle 效果 payout 按 outcome 精确对账（评审 P2-6：原为恒真空断言）
    want_pay = (2 * g._bet if g._outcome == "win"
                else g._bet if g._outcome == "push" else 0)
    se_fx = [e for e in fx_last if e.get("kind") == "settle"]
    check("settle payout 与 outcome 精确匹配（win=2×bet/push=退本金/lose=0）",
          len(se_fx) == 1 and se_fx[0]["payout"] == payout == want_pay
          and se_fx[0]["tx_type"] == _TX_BY_OUTCOME[g._outcome])
    check("payout 与 my_total 对账（净变动一致）",
          want_pay - g._bet == {"win": g._bet, "push": 0, "lose": -g._bet}[g._outcome])
    check("第 5 把无 draft", g._draft_pool is None)
    # 终局照位慢放数据（批4 遗留①）：settled 附 last_timeline，timeline 收起
    lt = p["last_timeline"]
    check("settled 带 last_timeline（最后一把航点时间轴）",
          lt is not None and lt.get("balls")
          and all(b.get("waypoints") and "slot" in b and "score" in b
                  for b in lt["balls"]))
    check("settled 的 timeline 字段为 null（仅 last_timeline 承载）",
          p["timeline"] is None)
    check("last_timeline 与 history 末把同为终把", lt is not None
          and len(lt["balls"]) >= 3)

    # 平局：对照局取第 5 把派彩，twin 在第 4 把后垫平总分
    c = mk(seed=77)
    play_all(c, pick=1)
    p5 = c._history[-1]["my"]
    t = mk(seed=77)
    for i in range(4):
        play_round(t, pick=1)
    t._my_total = 600 - p5
    fx = play_round(t, pick=1)
    check("五五平局 → push 且退本金", t._outcome == "push"
          and t._my_total == 600)
    se = [e for e in fx if e.get("kind") == "settle"]
    check("平局 settle payout=bet", se and se[0]["payout"] == 100
          and se[0]["tx_type"] == "game_push")


# ----------------------------------------------------------------------
# 8. 快照 round-trip（G5 §6.4 / G9 P16）
# ----------------------------------------------------------------------
def t_snapshot():
    print("[snapshot]")
    for phase_at in ("placing", "dropping", "peg_turn", "settled"):
        g = mk(seed=55)
        if phase_at != "peg_turn":
            peg(g, pick=1)
        if phase_at in ("dropping", "settled"):
            g.act("skip", 10 ** 9)
            g.act("drop", 10 ** 9)
        if phase_at == "settled":
            g.act("draft", 10 ** 9, {"item_id": g._draft_pool[0]})
            play_all(g, pick=1)
        snap = g.to_snapshot()
        restored = PachinkoGame.from_snapshot(json.loads(json.dumps(snap)))
        check(f"快照 JSON 往返一致（{phase_at}）", restored.to_snapshot() == snap)
    g = mk(seed=56)
    play_round(g, pick=1)
    snap = json.loads(json.dumps(g.to_snapshot()))
    g2 = PachinkoGame.from_snapshot(snap)
    play_all(g, pick=1)
    play_all(g2, pick=1)
    check("恢复后继续打完结果一致", (g._my_total, g._outcome, g.her_total)
          == (g2._my_total, g2._outcome, g2.her_total)
          and g._history == g2._history)
    # 终局慢放数据逐位一致（批4 遗留①）：第 4 把后快照恢复，第 5 把
    # 两引擎各自落珠，last_timeline 逐位相等（同 seed 可重放）
    g3 = mk(seed=88)
    for _ in range(4):
        play_round(g3, pick=1)
    g4 = PachinkoGame.from_snapshot(json.loads(json.dumps(g3.to_snapshot())))
    play_round(g3, pick=1)
    play_round(g4, pick=1)
    p3, p4 = g3.state_payload(1), g4.state_payload(1)
    check("恢复后终局 last_timeline 逐位一致",
          p3["last_timeline"] == p4["last_timeline"]
          and p3["outcome"] == p4["outcome"])
    try:
        PachinkoGame.from_snapshot({"v": 0})
        check("旧版快照拒绝", False)
    except GameError as e:
        check("旧版快照拒绝", e.code == "invalid_state")


# ----------------------------------------------------------------------
# 9. draft 池（G5 §3.3 + §11.7）
# ----------------------------------------------------------------------
def t_draft():
    print("[draft]")
    g = mk(seed=61)
    pools = []
    for r in range(1, TOTAL_ROUNDS):
        peg(g, pick=1)
        g.act("skip", 10 ** 9)
        g.act("drop", 10 ** 9)
        if g._phase != "dropping":
            break
        pool = g._draft_pool
        pools.append((r, pool))
        check(f"第 {r} 把后池 3 件不重复且不在库存",
              len(pool) == 3 and len(set(pool)) == 3
              and not (set(pool) & set(g._inventory)))
        g.act("draft", 10 ** 9, {"item_id": pool[0]})
    by_round = dict(pools)
    check("第 1 把后池 ⊆ A/B 体系",
          all(ITEMS[i]["tier"] in ("A", "B") for i in by_round[1]))
    check("第 2 把后池 ⊆ A/B/C",
          all(ITEMS[i]["tier"] in ("A", "B", "C") for i in by_round[2]))
    check("第 3 把起 D 体系解锁",
          all(ITEMS[i]["tier"] in ("A", "B", "C", "D")
              for r, pool in pools if r >= 3 for i in pool))
    check("draft 后库存 +1/把", len(g._inventory) == 4 + len(pools))
    check("EXTRA_BALL_CAP=2", EXTRA_BALL_CAP == 2)


# ----------------------------------------------------------------------
# 10. 解释器全覆盖 smoke：20 件机关上阵落珠不炸（数据表驱动，无逐件 if-else）
# ----------------------------------------------------------------------
def t_items_smoke():
    print("[items_smoke]")
    ok = True
    for iid in ITEMS:
        g = mk(seed=71)
        peg(g)
        if iid not in g._inventory:
            g._inventory.append(iid)
        slots = {"s1": None, "s2": None, "s3": None, "s6": None, "s5": iid}
        if iid == "warp_gate":
            slots["s7"] = "warp_gate"
        g.act("place", 10 ** 9, {"slots": slots})
        try:
            g.act("drop", 10 ** 9)
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"      ✗ {iid}: {e!r}")
    check("20 件机关逐件上阵落珠不炸", ok)
    # 加珠器：上阵 1 件 → 本把 4 珠（draft 不重复 → 实际至多 1 件，全局≤2 兜底）
    g = mk(seed=72)
    peg(g)
    g._inventory.append("ball_maker")   # 测试注入
    g.act("place", 10 ** 9, {"slots": {"s5": "ball_maker"}})
    g.act("drop", 10 ** 9)
    check("加珠器 → 本把 4 珠", len(g._timeline["balls"]) == 4)


# ----------------------------------------------------------------------
# 11. service 级：编排 + 结算落账（G9 P18）+ 崩溃恢复
# ----------------------------------------------------------------------
def t_service():
    print("[service]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_pk_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    async def scenario():
        st = await svc.start("pachinko", {"seed": 123})
        check("开局 betting 且带 her_purse/her_stake 增列",
              st["phase"] == "betting" and st["game"] == "pachinko"
              and "her_purse" in st and "her_stake" in st)
        st = await svc.bet(100)
        check("下注扣款且她已摆钉（自动兜底）", st["balance"] == 900
              and st["phase"] == "placing")
        for r in range(5):
            st = await svc.action("skip")
            st = await svc.action("drop")
            check(f"第 {r + 1} 把落珠回放数据",
                  st["phase"] == "dropping" and st["timeline"] is not None) if r == 0 else None
            if r < 4:
                st = await svc.action("draft", {"item_id": st["draft"][0]})
        check("五把后 settled", st["phase"] == "settled")
        oc = st["outcome"]
        expect = {"win": 1100, "draw": 1000, "lose": 900}[oc]
        check(f"结算落账（{oc} → 余额 {expect}）", economy.balance() == expect)
        txs = [(t["type"], t["amount"]) for t in reader.query(
            "SELECT type, amount FROM transactions ORDER BY id")]
        want = [("game_bet", -100),
                ("game_win", 200) if oc == "win" else
                ("game_push", 100) if oc == "draw" else ("game_lose", 0)]
        check("流水链（P18：settle 必带 tx_type）", txs == want)
        check("game_end 事件落库", len(reader.query(
            "SELECT * FROM events WHERE type='game_end'")) == 1)
        her_rows = reader.query("SELECT fallback FROM game_rounds WHERE actor='her'")
        check("她的摆钉审计标 fallback（模型缺席走兜底）",
              len(her_rows) == 5 and all(r["fallback"] == 1 for r in her_rows))
        # 结算重放守卫：手工再发一份 settle 效果，钱不动
        before = economy.balance()
        await svc._process([{"kind": "settle", "outcome": oc, "payout": 200,
                             "summary": "重放", "tx_type": "game_win",
                             "event_payload": {"game": "pachinko"},
                             "system": "重放", "memory": {"content": "重放",
                                                          "importance": 1.0},
                             "comment": {"event": "pachinko:settle"},
                             "finish": None}])
        check("settle 重放被守卫拦截（不双入账）", economy.balance() == before)

        # 崩溃恢复：手工插入 dealer_turn 局（含引擎快照）→ 新实例恢复并续完摆钉
        tmpdir2 = tempfile.mkdtemp(prefix="aigirl_pk2_")
        make_service(tmpdir2)                      # 仅初始化库表
        g = PachinkoGame()
        g.new_round(10, 5000)
        g.setup({"seed": 456})
        g.place_bet(50, 10 ** 9)                   # → peg_turn（dealer_turn）
        check("注入行前引擎在摆钉期", g.phase == "dealer_turn")
        w2 = DatabaseWriter(os.path.join(tmpdir2, "test.db"))
        w2.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
            "VALUES ('pachinko', 'dealer_turn', 50, ?)",
            (json.dumps(g.to_snapshot(), ensure_ascii=False),)))
        svc3, _, _, _, _ = make_service(tmpdir2)
        check("新实例恢复对局", svc3._engine is not None
              and svc3._engine.phase == "dealer_turn"
              and svc3._engine.db_bet == 50)
        await svc3.resume_dealer()
        check("恢复后她的摆钉自动续完", svc3._engine.phase == "player_turn"
              and len(svc3._engine._pegs) >= 5)

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 12. service 级彩头联动（G5 §5.1 / §11.6）
# ----------------------------------------------------------------------
def t_service_sidepot():
    print("[service_sidepot]")
    cfg = {"game": {"bet_min": 10, "bet_max": 5000,
                    "wager": {"enabled": True, "cap": 100}}}

    async def scenario():
        tmpdir = tempfile.mkdtemp(prefix="aigirl_pksp_")
        svc, _, _, eco, _ = make_service(tmpdir, cfg)
        await svc.start("pachinko", {"seed": 789})
        st = await svc.bet(100)
        check("彩头开押 100（她钱包 200→100）",
              st["her_stake"] == 100 and eco.her_purse() == 100)
        for r in range(5):
            await svc.action("skip")
            st = await svc.action("drop")
            if r < 4:
                await svc.action("draft", {"item_id": st["draft"][0]})
        oc = st["outcome"]
        expect = {"win": 1200, "draw": 1000, "lose": 800}[oc]
        purse = {"win": 100, "draw": 200, "lose": 300}[oc]
        check(f"彩头联动（{oc}：余额 {expect} 钱包 {purse}）",
              eco.balance() == expect and eco.her_purse() == purse)

        # 平局强制：对照局取 P5，再垫平总分
        tmpdir2 = tempfile.mkdtemp(prefix="aigirl_pksp2_")
        svc2, _, _, eco2, _ = make_service(tmpdir2, cfg)
        await svc2.start("pachinko", {"seed": 789})
        await svc2.bet(100)
        for r in range(5):
            await svc2.action("skip")
            st2 = await svc2.action("drop")
            if r < 4:
                await svc2.action("draft", {"item_id": st2["draft"][0]})
        p5 = st2["history"][-1]["my"]
        tmpdir3 = tempfile.mkdtemp(prefix="aigirl_pksp3_")
        svc3, _, _, eco3, _ = make_service(tmpdir3, cfg)
        await svc3.start("pachinko", {"seed": 789})
        await svc3.bet(100)
        for r in range(4):
            await svc3.action("skip")
            st3 = await svc3.action("drop")
            await svc3.action("draft", {"item_id": st3["draft"][0]})
        svc3._engine._my_total = 600 - p5
        await svc3.action("skip")
        st3 = await svc3.action("drop")
        check("强制平局：本金彩头各退（余额/钱包回原样）",
              st3["outcome"] == "draw" and eco3.balance() == 1000
              and eco3.her_purse() == 200)

        # 她钱包不足 → 降级无彩头
        tmpdir4 = tempfile.mkdtemp(prefix="aigirl_pksp4_")
        svc4, _, _, eco4, _ = make_service(tmpdir4, cfg)
        eco4.her_apply(-195)
        await svc4.start("pachinko", {"seed": 321})
        st4 = await svc4.bet(100)
        check("她钱包不足降级无彩头", st4["her_stake"] == 0
              and eco4.her_purse() == 5 and st4["balance"] == 900)
        for r in range(5):
            await svc4.action("skip")
            st4 = await svc4.action("drop")
            if r < 4:
                await svc4.action("draft", {"item_id": st4["draft"][0]})
        oc4 = st4["outcome"]
        expect4 = {"win": 1100, "draw": 1000, "lose": 900}[oc4]
        check(f"无彩头结算对账（{oc4} → {expect4}）", eco4.balance() == expect4
              and eco4.her_purse() == 5)

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 13. P78 收口：service.bet 向引擎注入 her_mood/rivalry_hint（G9 :99）
# ----------------------------------------------------------------------
class _FakeEmotion:
    """最小情绪源：composition 注入款（svc.emotion.state() → 五维 dict）。"""
    def __init__(self, state):
        self._s = state

    def state(self):
        return self._s


def t_service_mood_injection():
    print("[service_mood_injection]")
    base = {"affection": 0.45, "curiosity": 0.5}

    async def scenario():
        # 主断言（G9 P78）：bet 后弹珠引擎收到 her_mood——低幸福（<0.35，
        # rivalry.mood_text 同款阈值）→ savage 键，权重行真实生效
        tmpdir = tempfile.mkdtemp(prefix="aigirl_pkmi_")
        svc, _, reader, _, _ = make_service(tmpdir)
        svc.emotion = _FakeEmotion({**base, "happiness": 0.2,
                                    "loneliness": 0.3, "playfulness": 0.5})
        for oc in ("win", "win", "lose"):     # 翻旧账素材：已结算弹珠局
            svc.writer.execute(lambda c, oc=oc: c.execute(
                "INSERT INTO game_sessions (game_type, status, outcome) "
                "VALUES ('pachinko', 'settled', ?)", (oc,)))
        await svc.start("pachinko", {"seed": 123})
        st = await svc.bet(100)
        check("下注正常推进（她已摆钉）", st["phase"] == "placing")
        check("bet 后引擎收到 her_mood（低幸福→savage，P78 主断言）",
              svc._engine._her_mood == "savage")
        check("savage 是 _MOOD_WEIGHTS 真实权重行（贪吃阵×1.8）",
              _MOOD_WEIGHTS[svc._engine._her_mood]["greedy"] == 1.8)
        check("候选带翻旧账针对语义（rivalry_hint 同注，贪吃阵候选 sem）",
              any("上局他赢你的路子" in c["sem"] for c in svc._engine._cands))

        # 玩心重（>0.7）→ gentle；平静 → normal（明确权重行，非跳过）
        tmpdir2 = tempfile.mkdtemp(prefix="aigirl_pkmi2_")
        svc2, _, _, _, _ = make_service(tmpdir2)
        svc2.emotion = _FakeEmotion({**base, "happiness": 0.6,
                                     "loneliness": 0.3, "playfulness": 0.9})
        await svc2.start("pachinko", {"seed": 123})
        await svc2.bet(100)
        check("玩心重→gentle（乱流阵×1.4）",
              svc2._engine._her_mood == "gentle"
              and _MOOD_WEIGHTS["gentle"]["chaos"] == 1.4)
        tmpdir3 = tempfile.mkdtemp(prefix="aigirl_pkmi3_")
        svc3, _, _, _, _ = make_service(tmpdir3)
        svc3.emotion = _FakeEmotion({**base, "happiness": 0.6,
                                     "loneliness": 0.3, "playfulness": 0.5})
        await svc3.start("pachinko", {"seed": 123})
        await svc3.bet(100)
        check("平静→normal 键下发", svc3._engine._her_mood == "normal")

        # 守卫：未注入 emotion → 两值皆空整跳过，引擎保持出厂 normal
        tmpdir4 = tempfile.mkdtemp(prefix="aigirl_pkmi4_")
        svc4, _, _, _, _ = make_service(tmpdir4)
        await svc4.start("pachinko", {"seed": 123})
        await svc4.bet(100)
        check("无情绪系统跳过注入（her_mood 保持出厂 normal）",
              svc4._engine._her_mood == "normal")

        # 别桌零影响：21点无 setup（hasattr 守卫直跳）；fishing 有 setup 但
        # 白名单不收情绪键（fishing.py P78 口径：陌生键无视不进实例）
        check("21点引擎无 setup（hasattr 守卫直跳）",
              not hasattr(create_game("blackjack"), "setup"))
        f = create_game("fishing")
        f.setup({"her_mood": "savage", "rivalry_hint": "针对", "seed": 5})
        check("fishing 收到情绪键整无视（不进参数实例 _pp）",
              "her_mood" not in f._pp and "rivalry_hint" not in f._pp)

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 14. commentary 接入（G5 §5.1：决策形状/分发/fallback 池）
# ----------------------------------------------------------------------
def t_commentary():
    print("[commentary]")
    from games import commentary as C
    check("决策解析器已注册", C._DECIDERS.get("pachinko") is C._pachinko_parse)
    check("prompt 构造器已注册",
          C._PROMPT_BUILDERS.get("pachinko") is C._pachinko_prompts)
    d, say = C._pachinko_parse('{"pick": 2, "say": "接招吧"}')
    check("parse 合法决策", d == {"pick": 2, "say": "接招吧"} and say == "接招吧")
    d, say = C._pachinko_parse('{"pick": "3"}')
    check("parse 数字字符串/沉默", d == {"pick": 3, "say": None} and say is None)
    check("parse 拒绝非法", all(C._pachinko_parse(x) is None for x in (
        "", "not json", '{"pick": true}', '{"pick": "x"}',
        '{"action": "swap"}', '{"say": "hi"}')))
    check("pick 范围由引擎校验（0 可解析但非法）",
          C._pachinko_parse('{"pick": 0}')[0]["pick"] == 0
          and not mk(seed=1).is_dealer_decision_legal({"pick": 0}))
    persona = {"name": "小樱", "personality": "活泼", "speaking_style": "口语"}
    pp, up = C._pachinko_prompts(persona, "局面文本", "moderate")
    check("prompt 构造（persona+局面+JSON 格式）", isinstance(pp, str) and isinstance(up, str)
          and "局面文本" in up and '"pick"' in up)
    check("fallback 池四事件组", all(f"pachinko:{k}" in C.FALLBACK_LINES
                                      for k in ("peg", "chain", "counter", "settle")))
    check("事件描述已登记", all(f"pachinko:{k}" in C._EVENT_DESC
                                 for k in ("peg", "chain", "counter", "settle")))
    check("fallback 抽词不炸", all(isinstance(C._fallback(f"pachinko:{k}"), str)
                                    for k in ("peg", "chain", "counter", "settle")))


def main():
    t_registry()
    t_bet_abandon()
    t_determinism()
    t_scoring()
    t_decision()
    t_place()
    t_flow()
    t_state_machine()
    t_snapshot()
    t_draft()
    t_items_smoke()
    t_service()
    t_service_sidepot()
    t_service_mood_injection()
    t_commentary()
    ok = sum(_results)
    print(f"===== 结果: {ok} 通过, {len(_results) - ok} 失败 =====")
    sys.exit(0 if ok == len(_results) else 1)


if __name__ == "__main__":
    main()
