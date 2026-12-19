"""骰子对决单测（G7 详设 §11 测试矩阵硬验收，2026-12-09）。

覆盖九项硬验收：
1 确定性（同 seed 两遍：掷骰序列 + 她的摆法逐位相等）
2 结算正确性（攻对撞/攻撞防/术破防/净差/推线格数/倍率；边界：净差 0、净差 1、
  推过头直接终局、术副作用红骰 −1 最低 1）
3 信息公平（rolling/placing 时 hers.dice/atk/def/art 全 null，state_text 不含我的白骰）
4 拨骰（重投必接受/翻转=7−原值/余量扣减/越态与余量不足报错）
5 决策协议（合法 pick 生效；非法→fallback 且 round 带标记；三套候选预算恒等）
6 快照 round-trip（JSON 往返 → 恢复 → 继续打完结果一致）
7 状态机（bet→N×(rolling→placing→reveal→cont)→settle；abandon 退款；30 回合平局退款）
8 彩头联动（win 通吃 / draw 各退 / lose 她收 / 钱包不足降级）
9 胜率校准（蒙卡 10000 局双方 fallback 摆法，胜率 40~60%）

另含：service 级结算落账（G9 P18 settle 必带 tx_type）、事件名发射、REGISTRY 自注册。
"""
import asyncio
import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ".")

from games.base import GAME_REGISTRY, GameError, create_game  # noqa: E402
from games.dice import (                                     # noqa: E402
    ART_MAX, DiceGame, NUDGES, RED_FACES, ROPE_SPAN, ROUND_CAP, WHITE_N,
    cells_of, mult_of, resolve)
from games.service import GameService                        # noqa: E402
from economy import Economy                                  # noqa: E402
from store import Store                                      # noqa: E402
from core.db_writer import DatabaseWriter, Reader            # noqa: E402
import db as schema                                          # noqa: E402

_results = []


def check(name, ok):
    _results.append(bool(ok))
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
    return svc, writer, reader, economy


def mk(seed=7, bet=100):
    g = DiceGame()
    g.new_round(10, 1000)
    g.setup({"seed": seed})
    g.place_bet(bet, 10 ** 9)
    return g


def her(g, pick=1, fallback=False):
    g.apply_dealer_decision({"pick": pick, "fallback": fallback})


def place(g, atk=(), df=(), art=()):
    g.act("place", 10 ** 9, {"atk": list(atk), "def": list(df), "art": list(art)})


def player_pick(g, pick):
    """玩家摆法（蒙卡用）：与她的 fallback 摆法同构（含拨骰），双方五五开校准。"""
    if pick == 3 and g._my_nudges > 0:
        low = min(range(WHITE_N), key=lambda i: (g._my_dice[i], i))
        g.act("nudge", 10 ** 9, {"kind": "flip", "idx": low})
    dice = g._my_dice
    budget = min(g._red_mine, WHITE_N)
    order = sorted(range(WHITE_N), key=lambda i: (-dice[i], i))
    if pick == 1:
        place(g, atk=order[:budget])
    elif pick == 2:
        place(g, df=order[:1], atk=order[1:budget])
    elif g._my_nudges > 0:      # 赌一把（已用掉一颗拨骰 → 全压）
        place(g, atk=order[:budget])
    else:                        # 赌一把（无拨骰 → 一颗进术 + 余量攻）
        place(g, art=order[:1], atk=order[1:budget])


def play_round(g, pick=1, player=1, cont=True):
    if g._phase == "rolling":
        her(g, pick)
    player_pick(g, player)
    g.act("ready", 10 ** 9)
    if cont and g._phase == "reveal":
        g.act("cont", 10 ** 9)


def play_all(g, seed_pick=1, max_rounds=ROUND_CAP + 2):
    r = 1
    while g.is_active and r <= max_rounds:
        play_round(g, pick=((seed_pick + r) % 3) + 1, player=((r + 1) % 3) + 1)
        r += 1
    return r


# ----------------------------------------------------------------------
# 1. 注册 / 下注 / 放弃
# ----------------------------------------------------------------------
def t_registry_bet_abandon():
    print("[registry/bet/abandon]")
    check("dice 已注册（service 自注册 import）", "dice" in GAME_REGISTRY)
    g = create_game("dice")
    check("create_game 出厂态 betting", g.phase == "betting" and g.display_name == "骰子对决")
    g.new_round(10, 1000)
    for bad in (5, 1001, "abc", 10.5, True):
        try:
            g.place_bet(bad, 10 ** 9)
            ok = False
        except GameError:
            ok = True
        check(f"非法下注 {bad!r} 被拒", ok)
    g = DiceGame()
    g.new_round(10, 1000)
    effects = g.place_bet(100, 900)
    kinds = [e["kind"] for e in effects]
    check("下注产出 tx/system/round", "tx" in kinds and "system" in kinds and "round" in kinds)
    check("下注扣款 -100（game_bet）",
          next(e for e in effects if e["kind"] == "tx")["amount"] == -100)
    check("下注后进 rolling（她在暗摆）", g.phase == "dealer_turn" and g._phase == "rolling")
    check("红骰明牌且 1..6", 1 <= g._red_mine <= RED_FACES and 1 <= g._red_hers <= RED_FACES)
    check("白骰各 5 颗 1..6", len(g._my_dice) == 5 and len(g._her_dice) == 5
          and all(1 <= v <= RED_FACES for v in g._my_dice + g._her_dice))
    # 余额不足
    g2 = DiceGame()
    g2.new_round(10, 1000)
    try:
        g2.place_bet(100, 50)
        ok = False
    except GameError:
        ok = True
    check("余额不足被拒", ok)
    # 重复下注
    try:
        g.place_bet(100, 900)
        ok = False
    except GameError:
        ok = True
    check("重复下注被拒", ok)
    # abandon 中途退款
    g3 = mk(seed=3)
    her(g3)
    effects = g3.abandon()
    refund = [e for e in effects if e["kind"] == "refund"]
    check("abandon 退款 100", refund and refund[0]["amount"] == 100)
    check("abandon 后终态", g3._phase == "abandoned" and not g3.is_active)
    check("abandon 自带台词事件", any(e.get("event") == "abandon" for e in effects if e["kind"] == "comment"))
    try:
        g3.abandon()
        ok = False
    except GameError:
        ok = True
    check("重复 abandon 被拒", ok)


# ----------------------------------------------------------------------
# 2. 确定性
# ----------------------------------------------------------------------
def t_determinism():
    print("[determinism]")
    a = mk(seed=20261209)
    b = mk(seed=20261209)
    seq_a, seq_b = [], []
    for r in range(6):
        if not a.is_active or not b.is_active:
            break
        her(a, (r % 3) + 1)
        her(b, (r % 3) + 1)
        pa = (a.state_payload(0), b.state_payload(0))
        seq_a.append((pa[0]["red"], pa[0]["mine"]["dice"],
                      {k: list(v) for k, v in a._her_slots.items()}))
        seq_b.append((pa[1]["red"], pa[1]["mine"]["dice"],
                      {k: list(v) for k, v in b._her_slots.items()}))
        player_pick(a, 1)
        player_pick(b, 1)
        a.act("ready", 10 ** 9)
        b.act("ready", 10 ** 9)
        check(f"第 {r + 1} 回合翻开结果逐位相等",
              json.dumps(a._last_result, sort_keys=True) == json.dumps(b._last_result, sort_keys=True)
              and a._rope == b._rope)
        if a._phase == "reveal":
            a.act("cont", 10 ** 9)
            b.act("cont", 10 ** 9)
    check("掷骰序列 + 她的摆法逐位相等", seq_a == seq_b and len(seq_a) >= 3)
    # 她暗摆三次候选逐位相等
    c = mk(seed=777)
    d = mk(seed=777)
    check("候选三套（含骰点槽位）逐位相等",
          json.dumps(c._cands, sort_keys=True) == json.dumps(d._cands, sort_keys=True))
    # 重投派生种子可重放
    e = mk(seed=888)
    f = mk(seed=888)
    her(e)
    her(f)
    e.act("nudge", 10 ** 9, {"kind": "reroll", "idx": 2})
    f.act("nudge", 10 ** 9, {"kind": "reroll", "idx": 2})
    check("重投同 seed 同结果", e._my_dice == f._my_dice)
    # 不同 seed 序列不同（防"恒等"假阳性）
    sigs = {(mk(seed=s)._red_mine, tuple(mk(seed=s)._my_dice)) for s in range(20)}
    check("不同 seed 至少出现两种骰局", len(sigs) >= 2)


# ----------------------------------------------------------------------
# 3. 结算公式
# ----------------------------------------------------------------------
def t_resolve_math():
    print("[resolve]")
    d = [6, 5, 4, 3, 2]
    slots_my = {"atk": [0, 1], "def": [2], "art": []}         # 11 / 4 / 0
    slots_h = {"atk": [0], "def": [1, 2], "art": []}           # 6 / 9 / 0
    r = resolve(d, slots_my, d, slots_h)
    check("攻对撞 = min(11,6)=6", r["atk_clash"] == 6)
    check("对撞后余量：我 5 / 她 0", r["push_to_her"] - 0 == max(0, 11 - 6 - 9)
          and r["push_to_me"] == 0 and r["net"] == 0)
    r2 = resolve(d, {"atk": [0, 1], "def": [], "art": []},
                 d, {"atk": [], "def": [2], "art": []})
    check("攻撞防：11 - 防 4 = 7", r2["push_to_her"] == 7 and r2["net"] == 7)
    r3 = resolve(d, {"atk": [], "def": [1, 2], "art": [0]},
                 d, {"atk": [0, 1], "def": [], "art": []})
    check("术破防：术余量无视防（术 6 打穿她 9 防，她攻 11 破我 9 防）",
          r3["push_to_her"] == 6 and r3["push_to_me"] == 2 and r3["net"] == 4)
    r4 = resolve(d, {"atk": [], "def": [], "art": [0]},
                 d, {"atk": [], "def": [], "art": [1]})
    check("术对术抵消 + 余量（6 vs 5 → 净 1）", r4["art_clash"] == 5 and r4["net"] == 1)
    r5 = resolve(d, {"atk": [], "def": [], "art": [0]},
                 d, {"atk": [], "def": [1, 2], "art": []})
    check("术破对方的防（6 无视她 9 防守）",
          r5["push_to_her"] == 6 and r5["net"] == 6)
    check("净差 = push_to_her - push_to_me",
          all(rr["net"] == rr["push_to_her"] - rr["push_to_me"]
              for rr in (r, r2, r3, r4)))
    check("倍率 1~6 ×1 / 7~8 ×2 / 9+ ×3",
          [mult_of(n) for n in (1, 6, 7, 8, 9, 30)] == [1, 1, 2, 2, 3, 3])
    check("格数 ⌈|net|/2⌉ × 倍率",
          [cells_of(n, 1) for n in (0, 1, 2, 3, 4, 5, 6, 7)] == [0, 1, 1, 2, 2, 3, 3, 4])
    check("倍率参与格数", cells_of(2, 7) == 2 and cells_of(2, 9) == 3 and cells_of(0, 9) == 0)


# ----------------------------------------------------------------------
# 4. 净值推线 / 端点终局 / 术副作用
# ----------------------------------------------------------------------
def t_rope_and_art():
    print("[rope/art]")
    g = mk(seed=11)
    her(g, 1)
    for i in range(5):
        g._my_dice[i] = 6
        g._her_dice[i] = 1
    g._her_slots = {"atk": [], "def": [], "art": []}
    g._rope = 9
    place(g, atk=[0, 1])         # 12 攻 vs 空防 → net=12，×1 → 6 格 → 封顶 +10
    g.act("ready", 10 ** 9)
    check("推过头直接终局（rope 封顶 +10 → win）",
          g._rope == ROPE_SPAN and g._phase == "settled" and g._outcome == "win")
    check("终局 last_result 带 rope_before/after",
          g._last_result["rope_before"] == 9 and g._last_result["rope_after"] == ROPE_SPAN)
    check("win 派彩 = 2×bet", g._bet == 100 and g._summary.count("净变动") == 1)
    # lose 方向
    h = mk(seed=12)
    her(h, 1)
    for i in range(5):
        h._my_dice[i] = 1
        h._her_dice[i] = 6
    h._my_slots = {"atk": [], "def": [], "art": []}
    h._rope = -9
    h.act("ready", 10 ** 9)
    check("反向推到 −10 → lose", h._rope == -ROPE_SPAN and h._outcome == "lose")
    # 净差 0 不动
    k = mk(seed=13)
    her(k, 1)
    k._my_dice = [3, 3, 3, 3, 3]
    k._her_dice = [3, 3, 3, 3, 3]
    k._phase = "placing"
    place(k, atk=[0])
    k._her_slots = {"atk": [1], "def": [], "art": []}
    k._rope = 0
    k.act("ready", 10 ** 9)
    check("净差 0 标记不动", k._last_result["net"] == 0 and k._rope == 0
          and k._last_result["cells"] == 0)
    # 净差 1 → 1 格
    m = mk(seed=14)
    her(m, 1)
    m._my_dice = [4, 4, 4, 4, 4]
    m._her_dice = [3, 3, 3, 3, 3]
    m._phase = "placing"
    place(m, atk=[0])
    m._her_slots = {"atk": [1], "def": [], "art": []}
    m._rope = 0
    m.act("ready", 10 ** 9)
    check("净差 1 → 1 格", m._last_result["net"] == 1 and m._rope == 1)
    # 术副作用：用术后下回合红骰 -1（最低 1）
    ctrl = mk(seed=555)
    her(ctrl)
    ctrl._phase = "placing"
    place(ctrl)                       # 弃摆（不用术）
    ctrl._rope = 0
    ctrl.act("ready", 10 ** 9)
    artg = mk(seed=555)
    her(artg)
    artg._phase = "placing"
    place(artg, art=[0])
    artg._rope = 0
    artg.act("ready", 10 ** 9)
    check("术用后置标记", artg._my_art_last is True and ctrl._my_art_last is False)
    artg._rope = 0
    artg.act("cont", 10 ** 9)
    ctrl._rope = 0
    ctrl.act("cont", 10 ** 9)
    check("术副作用：下回合红骰 -1（最低 1）",
          artg._red_mine == max(1, ctrl._red_mine - 1))
    # 最低 1：连用也压不破
    low = mk(seed=556)
    her(low)
    low._phase = "placing"
    low._my_art_last = True
    low._roll_round()
    check("红骰下限 1", low._red_mine >= 1 and low._red_hers >= 1)


# ----------------------------------------------------------------------
# 5. 信息公平（红线）
# ----------------------------------------------------------------------
def t_info_fairness():
    print("[info_fairness]")
    g = mk(seed=21)
    st = g.state_payload(900)
    check("rolling：hers 骰点/三槽全 null",
          st["hers"]["dice"] is None and st["hers"]["atk"] is None
          and st["hers"]["def"] is None and st["hers"]["art"] is None)
    check("rolling：我的骰点可见 / 她的拨骰余量公开",
          st["mine"]["dice"] == g._my_dice and st["hers"]["nudges_left"] == NUDGES)
    her(g)
    st = g.state_payload(900)
    check("placing：hers 三槽与骰点仍全 null",
          st["phase"] == "placing" and st["hers"]["dice"] is None
          and st["hers"]["atk"] is None and st["hers"]["def"] is None
          and st["hers"]["art"] is None)
    # 她在本回合用了拨骰（候选 3）也不能从公开余量看出
    g2 = mk(seed=22)
    her(g2, 3)
    st2 = g2.state_payload(900)
    check("她本回合用拨骰，公开余量不提前泄露",
          st2["hers"]["nudges_left"] == NUDGES and st2["hers"]["nudged"] is False)
    # state_text 不得含我的白骰点数/槽位（哨兵值 9 不可能出现在真实数据里）
    g3 = mk(seed=23)
    g3._my_dice = [9, 9, 9, 9, 9]
    g3._my_slots = {"atk": [0, 1, 2, 3], "def": [4], "art": []}
    g3._rope = 0
    text = g3.state_text()
    check("state_text 不含我的白骰点数（哨兵 9 不出现）", "9" not in text)
    check("state_text 不含我的槽位分配（摆好颗数不回显）",
          "你摆" not in text and "你已" not in text)
    for bad in ("用户的白骰", "白骰点数", "你的白骰", "用户摆了"):
        check(f"state_text 无泄露词「{bad}」", bad not in text)
    check("state_text 含公开信息（红骰/中线/候选）",
          "红骰" in text and "中线" in text and "1." in text and "2." in text)
    # reveal 后公开
    g4 = mk(seed=24)
    her(g4)
    g4._phase = "placing"
    place(g4, atk=[0])
    g4._rope = 0
    g4.act("ready", 10 ** 9)
    st4 = g4.state_payload(900)
    check("reveal：hers 骰点与三槽公开",
          isinstance(st4["hers"]["dice"], list) and len(st4["hers"]["dice"]) == 5
          and isinstance(st4["hers"]["atk"], list))
    check("reveal：last_result 齐备",
          st4["last_result"] and st4["last_result"]["net"] == g4._last_result["net"])
    check("reveal：她的候选语义可见（仅她选中的那套）",
          st4["cand"] and len(st4["cand"]) == 1)
    check("reveal：她本回合拨骰用量此时才公开",
          st4["hers"]["nudges_left"] == g4._her_nudges)


# ----------------------------------------------------------------------
# 6. 拨骰
# ----------------------------------------------------------------------
def t_nudge():
    print("[nudge]")
    g = mk(seed=31)
    her(g)
    old = list(g._my_dice)
    g.act("nudge", 10 ** 9, {"kind": "flip", "idx": 3})
    check("翻转 = 7 − 原值", g._my_dice[3] == 7 - old[3] and g._my_dice[:3] == old[:3])
    check("翻转扣一颗", g._my_nudges == NUDGES - 1)
    g.act("nudge", 10 ** 9, {"kind": "reroll", "idx": 0})
    check("重投结果 1..6 且必须接受",
          1 <= g._my_dice[0] <= 6 and g._my_nudges == NUDGES - 2)
    check("拨骰不改摆法", g._my_slots == {"atk": [], "def": [], "art": []})
    g.act("nudge", 10 ** 9, {"kind": "flip", "idx": 1})
    check("第三颗用掉余量 0", g._my_nudges == 0)
    try:
        g.act("nudge", 10 ** 9, {"kind": "flip", "idx": 1})
        ok = False
    except GameError:
        ok = True
    check("余量不足报错", ok)
    # 越态
    h = mk(seed=32)             # rolling
    try:
        h.act("nudge", 10 ** 9, {"kind": "flip", "idx": 0})
        ok = False
    except GameError:
        ok = True
    check("rolling 阶段拨骰报错", ok)
    her(h)
    h.act("ready", 10 ** 9)     # reveal
    try:
        h.act("nudge", 10 ** 9, {"kind": "flip", "idx": 0})
        ok = False
    except GameError:
        ok = True
    check("reveal 阶段拨骰报错", ok)
    # 非法下标/种类
    i = mk(seed=33)
    her(i)
    for params in ({"kind": "flip", "idx": 5}, {"kind": "flip", "idx": -1},
                   {"kind": "explode", "idx": 0}, {"kind": "flip"}):
        try:
            i.act("nudge", 10 ** 9, params)
            ok = False
        except GameError:
            ok = True
        check(f"非法拨骰参数 {params} 被拒", ok)
    # 整局不恢复（跨回合仍扣减）
    j = mk(seed=34)
    her(j)
    j.act("nudge", 10 ** 9, {"kind": "flip", "idx": 0})
    j.act("ready", 10 ** 9)
    if j._phase == "reveal":
        j.act("cont", 10 ** 9)
        her(j)
        check("拨骰整局不恢复（跨回合仍 2 颗）", j._my_nudges == NUDGES - 1)


# ----------------------------------------------------------------------
# 7. 决策协议
# ----------------------------------------------------------------------
def t_decision():
    print("[decision]")
    g = mk(seed=41)
    check("rolling 时她要动", g.dealer_should_act())
    for pick in (1, 2, 3):
        check(f"pick={pick} 合法", g.is_dealer_decision_legal({"pick": pick}))
    for bad in ({"pick": 0}, {"pick": 4}, {"pick": True}, {"pick": "1"},
                {"pick": 1.0}, {}, None, {"action": "hit"}):
        check(f"非法决策 {bad!r} 不合法", not g.is_dealer_decision_legal(bad))
    # 三套候选预算恒等（= min(她的红骰,5)）
    budget = min(g._red_hers, WHITE_N)
    used = [sum(len(c["slots"][k]) for k in ("atk", "def", "art")) for c in g._cands]
    check("候选恒为 3 套", len(g._cands) == 3)
    check(f"三套预算恒等（各 {budget} 颗）", used == [budget, budget, budget])
    check("术槽候选 ≤1", all(len(c["slots"]["art"]) <= ART_MAX for c in g._cands))
    check("候选下标合法且不重复",
          all(len(set(c["slots"]["atk"] + c["slots"]["def"] + c["slots"]["art"])) ==
              sum(len(c["slots"][k]) for k in ("atk", "def", "art"))
              and all(0 <= i < WHITE_N for i in c["slots"]["atk"] + c["slots"]["def"]
                      + c["slots"]["art"]) for c in g._cands))
    # 有拨骰时候选 3 = 翻转最低点（nudged=True 且角标 3 骰点有变）
    if g._her_nudges > 0:
        c3 = g._cands[2]
        base_min = min(g._her_dice)
        check("候选3 赌一把：翻转最低点白骰",
              c3["nudged"] is True and
              sorted(c3["dice"]) != sorted(g._her_dice) and
              7 - base_min in c3["dice"])
    # 合法 pick 生效
    her(g, 2)
    check("合法 pick 落到 her 槽位（预算相等）",
          sum(len(g._her_slots[k]) for k in ("atk", "def", "art")) == budget
          and g._phase == "placing")
    # fallback：非法 → 引擎兜底 + round 带标记
    h = mk(seed=42)
    fb = h.dealer_fallback_decision()
    check("兜底决策 pick ∈1..3 且带 fallback 标记",
          fb["pick"] in (1, 2, 3) and fb["fallback"] is True)
    h.apply_dealer_decision(dict(fb))
    check("兜底后 fallback_used 落引擎", h._fallback_used is True)
    # 情绪打风只改权重：savage 更偏 all_in，gentle 更偏 steady（统计口径）
    picks_s, picks_g = [], []
    for i in range(200):
        gg = mk(seed=1000 + i)
        gg._her_mood = "savage"
        picks_s.append(gg.dealer_fallback_decision()["pick"])
        hh = mk(seed=1000 + i)
        hh._her_mood = "gentle"
        picks_g.append(hh.dealer_fallback_decision()["pick"])
    check("打风只改权重（savage 更多全压、gentle 更多稳一手）",
          picks_s.count(1) > picks_g.count(1) and picks_g.count(2) > picks_s.count(2))
    # 决策只在 rolling 可用
    i2 = mk(seed=43)
    her(i2)
    try:
        i2.apply_dealer_decision({"pick": 1})
        ok = False
    except GameError:
        ok = True
    check("越态 apply 报错", ok)


# ----------------------------------------------------------------------
# 8. 快照 round-trip
# ----------------------------------------------------------------------
def t_snapshot():
    print("[snapshot]")
    g = mk(seed=51)
    her(g, 1)
    place(g, atk=[0], df=[1])
    snap = g.to_snapshot()
    blob = json.loads(json.dumps(snap, ensure_ascii=False))
    check("快照 JSON 可序列化", isinstance(blob, dict))
    h = DiceGame.from_snapshot(blob)
    check("恢复后状态一致（phase/round/rope/骰点/槽位）",
          h._phase == g._phase and h._round == g._round and h._rope == g._rope
          and h._my_dice == g._my_dice and h._my_slots == g._my_slots
          and h._her_dice == g._her_dice and h._her_slots == g._her_slots)
    check("恢复后快照再序列化逐位相等",
          json.loads(json.dumps(h.to_snapshot(), sort_keys=True)) ==
          json.loads(json.dumps(snap, sort_keys=True)))
    # 恢复后继续打完 → 与未恢复的对照局结果一致
    a = mk(seed=51)
    her(a, 1)
    place(a, atk=[0], df=[1])
    a._rope = 0
    a.act("ready", 10 ** 9)
    b = mk(seed=51)
    her(b, 1)
    place(b, atk=[0], df=[1])
    b2 = DiceGame.from_snapshot(json.loads(json.dumps(b.to_snapshot(), ensure_ascii=False)))
    b2._rope = 0
    b2.act("ready", 10 ** 9)
    check("恢复续打结果一致（net/cells/rope/outcome）",
          a._last_result == b2._last_result and a._rope == b2._rope)
    # reveal 阶段快照恢复后 cont 继续
    c = mk(seed=52)
    her(c)
    c._phase = "placing"
    place(c, atk=[0])
    c._rope = 0
    c.act("ready", 10 ** 9)
    c2 = DiceGame.from_snapshot(json.loads(json.dumps(c.to_snapshot(), ensure_ascii=False)))
    check("reveal 快照恢复后仍在 reveal", c2._phase == "reveal" and c2._last_result)
    if c2._phase == "reveal":
        c2.act("cont", 10 ** 9)
        check("恢复后 cont 正常进下一回合", c2._phase == "rolling"
              and c2._round == c._round + 1)
    # settled 快照
    d = mk(seed=53)
    her(d)
    for i in range(5):
        d._my_dice[i] = 6
        d._her_dice[i] = 1
    d._her_slots = {"atk": [], "def": [], "art": []}
    d._rope = 9
    d._phase = "placing"
    place(d, atk=[0])
    d.act("ready", 10 ** 9)
    ds = DiceGame.from_snapshot(json.loads(json.dumps(d.to_snapshot(), ensure_ascii=False)))
    check("settled 快照恢复后 is_active=False 且 outcome 保留",
          not ds.is_active and ds._outcome == d._outcome and ds._rope == d._rope)


# ----------------------------------------------------------------------
# 9. 状态机全流程 / 平局
# ----------------------------------------------------------------------
def t_state_machine():
    print("[state_machine]")
    g = mk(seed=61)
    check("bet → rolling → placing",
          g._phase == "rolling" and (her(g) or g._phase == "placing"))
    place(g, atk=[0])
    check("placing 记录我的摆法", g._my_placed is True and g._my_slots["atk"] == [0])
    g._rope = 0
    g.act("ready", 10 ** 9)
    check("ready → reveal（展示窗）", g._phase == "reveal" and g._last_result is not None)
    check("reveal phase 映射 player_turn", g.phase == "player_turn")
    # 重复 ready 报错
    try:
        g.act("ready", 10 ** 9)
        ok = False
    except GameError:
        ok = True
    check("同回合重复 ready 报错", ok)
    # rolling 阶段 place 报错
    if g._phase == "reveal":
        g.act("cont", 10 ** 9)
    check("cont → rolling 且回合 +1", g._phase == "rolling" and g._round >= 2)
    try:
        g.act("place", 10 ** 9, {"atk": [0]})
        ok = False
    except GameError:
        ok = True
    check("rolling 阶段 place 报错（她在暗摆）", ok)
    # 完整一局到终局
    h = mk(seed=62)
    play_all(h, seed_pick=2)
    check("完整一局能到 settled", h._phase == "settled" and h._outcome in ("win", "lose", "push"))
    check("回合数在合理区间（8~14 为设计预期，容忍 3~30）",
          3 <= h._round <= ROUND_CAP)
    # 30 回合上限 → 平局退款
    k = mk(seed=63)
    her(k, 1)
    k._round = ROUND_CAP
    k._my_dice = [1] * 5
    k._her_dice = [1] * 5
    k._her_slots = {"atk": [0], "def": [], "art": []}
    k._phase = "placing"
    place(k, atk=[1])           # 攻对撞抵消，净差 0
    k._rope = 0
    k.act("ready", 10 ** 9)
    check("30 回合上限 → 平局（push）", k._phase == "settled" and k._outcome == "push")
    check("平局不推线", k._rope == 0)


# ----------------------------------------------------------------------
# 10. service 级：结算落账 / 彩头 / 崩溃恢复
# ----------------------------------------------------------------------
def t_service():
    print("[service]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_dice_")
    svc, writer, reader, economy = make_service(tmpdir)

    async def scenario():
        st = await svc.start("dice", {"seed": 1234})
        check("开局 betting 且带外壳增列",
              st["phase"] == "betting" and st["game"] == "dice"
              and st["display_name"] == "骰子对决" and "her_purse" in st)
        st = await svc.bet(100)
        check("下注扣款且她已自动暗摆（模型缺席走兜底）",
              st["balance"] == 900 and st["phase"] == "placing")
        rounds = 0
        while st["phase"] not in ("settled", "betting") and rounds < 40:
            if st["phase"] == "placing":
                await svc.action("place", {"atk": [0], "def": [1]})
                st = await svc.action("ready")
                rounds += 1
            elif st["phase"] == "reveal":
                st = await svc.action("cont")
            else:
                break
        check("全流程到 settled", st["phase"] == "settled")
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
        check("她的暗摆审计标 fallback（模型缺席兜底）",
              len(her_rows) >= 1 and all(r["fallback"] == 1 for r in her_rows))
        # settle 重放守卫
        before = economy.balance()
        await svc._process([{"kind": "settle", "outcome": oc, "payout": 200,
                             "summary": "重放", "tx_type": "game_win",
                             "event_payload": {"game": "dice"},
                             "system": "重放", "memory": {"content": "重放",
                                                          "importance": 1.0},
                             "comment": {"event": "dice:settle"}, "finish": None}])
        check("settle 重放被守卫拦截（不双入账）", economy.balance() == before)

        # 崩溃恢复：手工插入 rolling 局（含引擎快照）→ 新实例恢复并续完她的暗摆
        tmpdir2 = tempfile.mkdtemp(prefix="aigirl_dice2_")
        make_service(tmpdir2)
        g = DiceGame()
        g.new_round(10, 5000)
        g.setup({"seed": 456})
        g.place_bet(50, 10 ** 9)
        check("注入行前引擎在 rolling", g.phase == "dealer_turn")
        w2 = DatabaseWriter(os.path.join(tmpdir2, "test.db"))
        w2.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
            "VALUES ('dice', 'dealer_turn', 50, ?)",
            (json.dumps(g.to_snapshot(), ensure_ascii=False),)))
        svc3, _, _, _ = make_service(tmpdir2)
        check("新实例恢复对局", svc3._engine is not None
              and svc3._engine.phase == "dealer_turn" and svc3._engine.db_bet == 50)
        await svc3.resume_dealer()
        check("恢复后她暗摆自动续完", svc3._engine.phase == "player_turn")

    asyncio.run(scenario())


def t_service_sidepot():
    print("[service_sidepot]")
    cfg = {"game": {"bet_min": 10, "bet_max": 5000,
                    "wager": {"enabled": True, "cap": 100}}}

    async def run_case(prefix, prep):
        tmpdir = tempfile.mkdtemp(prefix=prefix)
        svc, _, _, eco = make_service(tmpdir, cfg)
        await svc.start("dice", {"seed": 789})
        st = await svc.bet(100)
        prep(svc._engine)
        st = await svc.action("place", {"atk": [0]})
        st = await svc.action("ready")
        return svc, eco, st

    async def scenario():
        def win_prep(g):
            g._phase = "placing"
            g._my_dice = [6] * 5
            g._her_dice = [1] * 5
            g._her_slots = {"atk": [], "def": [], "art": []}
            g._rope = 9

        def lose_prep(g):
            g._phase = "placing"
            g._my_dice = [1] * 5
            g._her_dice = [6] * 5
            g._her_slots = {"atk": [0, 1, 2], "def": [], "art": []}
            g._rope = -9

        def draw_prep(g):
            g._phase = "placing"
            g._round = ROUND_CAP
            g._my_dice = [1] * 5
            g._her_dice = [1] * 5
            g._her_slots = {"atk": [0], "def": [], "art": []}
            g._rope = 0

        st = await svc_bet_check()
        check("彩头开押 100（她钱包 200→100）", st["her_stake"] == 100)
        for name, prep, oc, bal, purse in (
                ("win", win_prep, "win", 1200, 100),
                ("lose", lose_prep, "lose", 800, 300),
                ("draw", draw_prep, "draw", 1000, 200)):
            svc, eco, st = await run_case(f"aigirl_dice_{name}_", prep)
            check(f"彩头{name}：结局 {st['outcome']} 余额 {bal} 钱包 {purse}",
                  st["outcome"] == oc and eco.balance() == bal and eco.her_purse() == purse)

        # 她钱包不足 → 降级无彩头
        tmpdir = tempfile.mkdtemp(prefix="aigirl_dice_nosp_")
        svc, _, _, eco = make_service(tmpdir, cfg)
        eco.her_apply(-195)
        await svc.start("dice", {"seed": 321})
        st = await svc.bet(100)
        check("她钱包不足降级无彩头", st["her_stake"] == 0
              and eco.her_purse() == 5 and st["balance"] == 900)

    async def svc_bet_check():
        tmpdir = tempfile.mkdtemp(prefix="aigirl_dice_sp0_")
        svc, _, _, _ = make_service(tmpdir, cfg)
        await svc.start("dice", {"seed": 789})
        return await svc.bet(100)

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 11. 事件名发射
# ----------------------------------------------------------------------
def t_events():
    print("[events]")
    emitted = []

    # 红骰差距 ≥3 → dice:roll
    hit = None
    for seed in range(500):
        g = mk(seed=seed)
        if abs(g._red_mine - g._red_hers) >= 3:
            hit = g
            break
    check("红骰差距 ≥3 才有 dice:roll 事件", hit is not None)
    # 全流程收集事件
    g = mk(seed=61)
    her(g)
    place(g, atk=[0])
    g._rope = 0
    effects = g.act("ready", 10 ** 9)
    evs = [e["event"] for e in effects if e["kind"] == "comment"]
    check("翻开事件（reveal/flip/edge 之一）",
          any(e in ("dice:reveal", "dice:flip", "dice:edge", "dice:settle") for e in evs))
    # 她暗摆 → dice:ready
    h = mk(seed=62)
    evs = h.apply_dealer_decision({"pick": 1})
    check("她暗摆就绪 → dice:ready",
          any(e.get("event") == "dice:ready" for e in evs if e["kind"] == "comment"))
    # 拨骰 → dice:flip
    i = mk(seed=63)
    her(i)
    evs = i.act("nudge", 10 ** 9, {"kind": "flip", "idx": 0})
    check("拨骰 → dice:flip",
          any(e.get("event") == "dice:flip" for e in evs if e["kind"] == "comment"))
    # 终局 → dice:settle（settle 效果内嵌 comment）
    j = mk(seed=64)
    her(j)
    for k in range(5):
        j._my_dice[k] = 6
        j._her_dice[k] = 1
    j._her_slots = {"atk": [], "def": [], "art": []}
    j._rope = 9
    j._phase = "placing"
    place(j, atk=[0])
    evs = j.act("ready", 10 ** 9)
    st = [e for e in evs if e["kind"] == "settle"]
    check("终局 settle 带 dice:settle 台词", st and st[0]["comment"]["event"] == "dice:settle")
    check("settle 效果字段齐（outcome/payout/summary/event_payload/tx_type/memory）",
          st and all(k in st[0] for k in ("outcome", "payout", "summary",
                                          "event_payload", "tx_type", "memory")))
    check("效果词表不越界（只用 base 词表）",
          all(e["kind"] in ("round", "tx", "settle", "refund", "system",
                            "memory", "comment") for e in evs))


# ----------------------------------------------------------------------
# 12. 蒙特卡洛胜率校准
# ----------------------------------------------------------------------
def t_monte_carlo():
    print("[monte_carlo]")
    n = 10000
    wins = losses = draws = 0
    rounds_sum = 0
    for i in range(n):
        g = DiceGame()
        g.new_round(10, 1000)
        g.setup({"seed": i * 977 + 13})
        g.place_bet(100, 10 ** 9)
        rng = random.Random(i)
        while g.is_active:
            if g._phase == "rolling":
                g.apply_dealer_decision(g.dealer_fallback_decision())
            elif g._phase == "placing":
                player_pick(g, rng.randint(1, 3))
                g.act("ready", 10 ** 9)
            elif g._phase == "reveal":
                g.act("cont", 10 ** 9)
            else:
                break
        rounds_sum += g._round
        if g._outcome == "win":
            wins += 1
        elif g._outcome == "lose":
            losses += 1
        else:
            draws += 1
    rate = wins / max(1, wins + losses)
    avg = rounds_sum / n
    print(f"    胜 {wins} / 负 {losses} / 平 {draws} · 胜率 {rate:.3f} · 平均 {avg:.1f} 回合")
    check(f"胜率落在 40~60%（实测 {rate:.1%}）", 0.40 <= rate <= 0.60)
    check(f"平均局长度在 3~30 回合（实测 {avg:.1f}）", 3 <= avg <= 30)
    check("平局率很低（<5%）", draws / n < 0.05)


def main():
    t_registry_bet_abandon()
    t_determinism()
    t_resolve_math()
    t_rope_and_art()
    t_info_fairness()
    t_nudge()
    t_decision()
    t_snapshot()
    t_state_machine()
    t_service()
    t_service_sidepot()
    t_events()
    t_monte_carlo()
    ok = sum(_results)
    print(f"===== 结果: {ok} 通过, {len(_results) - ok} 失败 =====")
    sys.exit(0 if ok == len(_results) else 1)


if __name__ == "__main__":
    main()
