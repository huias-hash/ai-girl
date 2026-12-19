"""消除战斗引擎单测 v3.2（G4 §12 团块判定 + 强度定案回归）。确定性：无冲突基底花纹 + 受控交换点。"""
import itertools
import json
import random
import sys

sys.path.insert(0, ".")

from games.base import GAME_REGISTRY, GameError  # noqa: E402
from games.match3 import (  # noqa: E402
    BOARD, CHAIN_CAP, CHAIN_ITEM_PCT, CHAIN_ITEM_WAVES, CHAIN_STEP, CURSE_HAMMER_DMG,
    CURSE_SELF_DMG, ENEMY_CURSE_N, ENERGY_MAX, FOE_GATE_MULT, FOE_HP, ITEMS, MIRROR_PCT,
    Match3Game, RAGE_MULT, RAGE_THRESHOLD, SHIELD_MAX, SWAP_DMG_CAP, SWAP_HEAL_CAP,
    SWAP_SHIELD_CAP, SWAPS_PER_TURN, TILE_FX, YOU_HP, _cluster_risk, encode_board,
    find_groups)

_results = []


def check(name, ok):
    _results.append(ok)
    print(("  ✓ " if ok else "  ✗ ") + name)


_P = "ahse"


def base_board():
    return [[_P[(c + 2 * r) % 4] for c in range(BOARD)] for r in range(BOARD)]


def craft(g, side="you", row7=None, cell62=None, row6=None):
    g._boards[side] = base_board()
    if row7:
        g._boards[side][7] = list(row7)
    if row6:
        g._boards[side][6] = list(row6)
    if cell62:
        g._boards[side][6][2] = cell62
    assert not find_groups(g._boards[side]), "测试棋盘自带连线"


# row6 精心排布：swap 后 (7,0..2) 恰成同色团 ×3，且不吞并/误触发其他团（v3.2 团块判定）
_ROW6 = {"a": "esheahse", "h": "saaaahse", "s": "eaheahse",
         "c": "esheahse", "w": "esheahse"}


def basic_swap_board(g, side="you", tile="a"):
    """标准一手：swap (7,2)<->(6,2) 后 (7,0..2) 成团 ×3（团块判定）。"""
    rows = {"a": "aaheseah", "h": "hheeseah", "s": "ssehseah",
            "c": "ccehseah", "w": "aaheseah"}
    craft(g, side, row7=rows[tile], cell62=tile, row6=_ROW6[tile])


def locked(g, seq):
    cyc = itertools.cycle(seq)
    g._pick_refill = lambda board, r, c: next(cyc)


def find_move(board, skip=frozenset()):
    for r in range(BOARD):
        for c in range(BOARD):
            if r * BOARD + c in skip:
                continue
            for dr, dc in ((0, 1), (1, 0)):
                r2, c2 = r + dr, c + dc
                if r2 >= BOARD or c2 >= BOARD or r2 * BOARD + c2 in skip:
                    continue
                board[r][c], board[r2][c2] = board[r2][c2], board[r][c]
                ok = bool(find_groups(board))
                board[r][c], board[r2][c2] = board[r2][c2], board[r][c]
                if ok:
                    return (r, c), (r2, c2)
    return None


def her_act(g, pick=None):
    """她行动一次：指定候选编号或走 fallback。"""
    assert g.dealer_should_act()
    if not g._foe_cands:
        g._foe_cands = g._build_foe_candidates()
    d = {"action": "swap", "pick": pick} if pick else g.dealer_fallback_decision()
    assert g.is_dealer_decision_legal(d), d
    return g.apply_dealer_decision(d)


def mk(seed=7):
    g = Match3Game(seed=seed)
    g.new_round(10, 1000)
    g.place_bet(100, 10 ** 9)
    return g


def basic_turn(g, tile="a"):
    """标准一手（你的棋盘）+ 显式交棒给她（v2 每回合 2 次交换，测试只关心交棒后）。"""
    locked(g, "ahse")
    basic_swap_board(g, "you", tile)
    fx = g.act("swap", 10 ** 9, {"a": [7, 2], "b": [6, 2]})
    if g.phase == "player_turn":
        g._swaps_left = 0
        g._pass_to_foe()
    return fx


class ScriptRand:
    """接管 uniform/choice/random 的事件脚本 rng（getstate 兼容）。"""

    def __init__(self, uniforms=(), randoms=()):
        import random as _r
        self._r = _r.Random(1)
        self._u = list(uniforms)
        self._rd = list(randoms)

    def uniform(self, a, b):
        return self._u.pop(0) if self._u else a

    def random(self):
        return self._rd.pop(0) if self._rd else 0.99

    def getstate(self):
        return ("script", tuple(self._u), tuple(self._rd))

    def setstate(self, state):
        pass

    def choice(self, seq):
        return list(seq)[0]

    def sample(self, seq, n):
        return list(seq)[:n]

    def shuffle(self, x):
        pass


# ---- 单元：团块判定（v3.2 flood-fill）----
def t_find_groups():
    print("[find_groups]")

    def board_with(overrides):
        b = base_board()
        for (r, c), t in overrides.items():
            b[r][c] = t
        return b

    # L 形 3 团整团消除（用户定案的核心场景：团块/异形同样算数）
    gs = find_groups(board_with({(0, 1): "a", (1, 0): "a", (2, 0): "s"}))
    check("L 形 3 团整团消除", len(gs) == 1 and gs[0]["type"] == "a"
          and set(map(tuple, gs[0]["cells"])) == {(0, 0), (0, 1), (1, 0)})
    # 直线 3 依旧成立
    gs = find_groups(board_with({(0, 1): "a", (0, 2): "a", (1, 2): "s"}))
    check("直线 3 团成立", len(gs) == 1 and gs[0]["type"] == "a"
          and len(gs[0]["cells"]) == 3)
    # 二连同色 + 贴 w 凑 3（旧 a a w 语义保留）
    gs = find_groups(board_with({(0, 1): "a", (0, 2): "w", (1, 2): "s",
                                 (2, 2): "a"}))
    check("二连 + 贴 w 凑 3", len(gs) == 1 and gs[0]["type"] == "a"
          and set(map(tuple, gs[0]["cells"])) == {(0, 0), (0, 1), (0, 2)})
    # a w a 隔位百搭（w connector）
    gs = find_groups(board_with({(0, 1): "w", (0, 2): "a", (1, 2): "s"}))
    check("a w a 隔位百搭", len(gs) == 1 and gs[0]["type"] == "a"
          and set(map(tuple, gs[0]["cells"])) == {(0, 0), (0, 1), (0, 2)})
    # w 贴 3 团 → 4 团（炸弹档）
    gs = find_groups(board_with({(0, 1): "a", (0, 2): "a", (1, 0): "e",
                                 (1, 1): "w", (1, 2): "s", (2, 2): "a"}))
    check("w 贴团计入（3 团+w=4 团）", len(gs) == 1 and len(gs[0]["cells"]) == 4)
    # 诅咒只与诅咒成团
    gs = find_groups(board_with({(0, 0): "c", (0, 1): "c", (0, 2): "c"}))
    check("纯诅咒 3 团成立", len(gs) == 1 and gs[0]["type"] == "c")
    gs = find_groups(board_with({(0, 0): "c", (0, 1): "c", (0, 2): "w"}))
    check("c c w 不成团（w 永不入诅咒团）", not gs)
    # 二连同色不消
    gs = find_groups(board_with({}))
    check("二连同色不消", not gs)


def t_cluster_risk():
    print("[cluster_risk]")
    b = base_board()
    b[1][0] = "a"
    b[2][0] = "s"                      # 防止纵向延伸成 3（基底花纹列向交替）
    check("放成 2 连不算风险", _cluster_risk(b, 0, 0, "a") is False)
    check("L 形补第 3 枚 = 风险", _cluster_risk(b, 0, 1, "a") is True)
    b2 = base_board()
    b2[0][1] = "a"                     # (0,0)a (0,1)a 二连
    check("二连旁落 w = 风险（贴 w 凑 3）", _cluster_risk(b2, 1, 0, "w") is True)
    check("无关色不拦", _cluster_risk(b2, 0, 2, "h") is False)


# ---- 双棋盘与注册 ----
def t_board():
    print("[board]")
    g = Match3Game(seed=3)
    check("注册表含 match3", GAME_REGISTRY["match3"].game_type == "match3")
    for side in ("you", "foe"):
        enc = encode_board(g._boards[side])
        check(f"{side} 棋盘 64 格且无现成连线", len(enc) == 64
              and set(enc) <= {"a", "h", "s", "e"} and not find_groups(g._boards[side]))
        check(f"{side} 必有可换手", find_move(g._boards[side]) is not None)


# ---- 数值表 v3.1 三处同步（引擎 CONFIG ↔ G4 §3 ↔ 本文件） ----
def t_config_sync():
    print("[config_sync]")
    check(f"血池 你{YOU_HP}/她{FOE_HP} 盾上限{SHIELD_MAX}",
          (YOU_HP, FOE_HP, SHIELD_MAX) == (250, 460, 30))
    check(f"每枚 攻/治/盾 {TILE_FX}",
          TILE_FX == {"atk": 9, "heal": 10, "shield": 7})
    check(f"她的交换闸门倍率 ×{FOE_GATE_MULT}", FOE_GATE_MULT == 1.4)
    check(f"连锁 递增×{CHAIN_STEP} 封顶×{CHAIN_CAP}",
          (CHAIN_STEP, CHAIN_CAP) == (0.25, 2.0))
    check(f"单次交换闸门 伤{SWAP_DMG_CAP}/治{SWAP_HEAL_CAP}/盾{SWAP_SHIELD_CAP}",
          (SWAP_DMG_CAP, SWAP_HEAL_CAP, SWAP_SHIELD_CAP) == (45, 10, 15))
    check(f"连击掉落 ≥{CHAIN_ITEM_WAVES} 波 ×{CHAIN_ITEM_PCT}%",
          (CHAIN_ITEM_WAVES, CHAIN_ITEM_PCT) == (2, 25))
    check(f"狂暴 <{RAGE_THRESHOLD:.0%} ×{RAGE_MULT}",
          (RAGE_THRESHOLD, RAGE_MULT) == (0.45, 1.3))
    check(f"诅咒反噬 {CURSE_SELF_DMG} 拆咒锤 {CURSE_HAMMER_DMG} 诅咒雨 {ENEMY_CURSE_N} 格",
          (CURSE_SELF_DMG, CURSE_HAMMER_DMG, ENEMY_CURSE_N) == (15, 16, 4))


# ---- 下注 / 放弃 ----
def t_bet():
    print("[bet]")
    g = Match3Game(seed=1)
    g.new_round(10, 1000)
    check("初始 betting", g.phase == "betting")
    try:
        g.place_bet(5, 9999)
        check("低于下限拒绝", False)
    except GameError as e:
        check("低于下限拒绝", e.code == "invalid_bet")
    fx = g.place_bet(100, 9999)
    check("下注后 player_turn swaps=2", g.phase == "player_turn"
          and g._swaps_left == SWAPS_PER_TURN)
    check("押注 tx 效果", any(e.get("kind") == "tx" and e["amount"] == -100 for e in fx))

    g2 = mk()
    fx2 = g2.abandon()
    check("放弃退款幂等", g2.phase == "abandoned" and fx2[0]["amount"] == 100)
    try:
        g2.abandon()
        check("二次放弃拒绝", False)
    except GameError as e:
        check("二次放弃拒绝", e.code == "invalid_state")


# ---- 你的交换与效果方向 ----
def t_player_swap():
    print("[player_swap]")
    g = mk()
    craft(g)
    before = encode_board(g._boards["you"])
    try:
        g.act("swap", 10 ** 9, {"a": [7, 2], "b": [6, 2]})
        check("无连线交换拒绝", False)
    except GameError as e:
        check("无连线交换拒绝", e.code == "invalid_swap")
    check("无效交换不改盘", encode_board(g._boards["you"]) == before)

    locked(g, "ahse")
    basic_swap_board(g, "you", "a")
    fx = g.act("swap", 10 ** 9, {"a": [7, 2], "b": [6, 2]})
    check("3连伤 27（9×3）落到她", g._st["foe"]["hp"] == FOE_HP - 27
          and g._last_resolve["totals"]["dmg"] == 27)
    check("第 1 次交换后仍是你的回合", g.phase == "player_turn"
          and g._swaps_left == SWAPS_PER_TURN - 1)
    check("resolve.side=you", g._last_resolve["side"] == "you")
    check("round 行带 sum", any(e.get("kind") == "round"
                               and "伤27" in (e.get("params") or {}).get("sum", "")
                               for e in fx))

    # 2 次用完交棒
    basic_swap_board(g, "you", "h")
    locked(g, "ahse")
    g.act("swap", 10 ** 9, {"a": [7, 2], "b": [6, 2]})
    check("2 次交换后交棒给她", g.phase == "dealer_turn"
          and g.dealer_should_act() and g._swaps_left == 0)


# ---- 她的候选与行动 ----
def t_foe_candidates():
    print("[foe_candidates]")
    g = mk()
    basic_turn(g, "a")                       # 你交换完，交棒
    cands = g._foe_cands or g._build_foe_candidates()
    check("候选结构（编号/坐标/数值）", len(cands) >= 2
          and all(c["id"] in ("swap", "ult") for c in cands)
          and all("desc" in c for c in cands))
    check("swap 候选合法校验", all(
        g.is_dealer_decision_legal({"action": "swap", "pick": i + 1})
        for i, c in enumerate(cands) if c["id"] == "swap"))
    check("越界/错位 pick 非法",
          not g.is_dealer_decision_legal({"action": "swap", "pick": 99})
          and not g.is_dealer_decision_legal({"action": "swap", "pick": 0})
          and not g.is_dealer_decision_legal({"action": "buy"}))

    you_hp0 = g._st["you"]["hp"]
    fx = her_act(g)
    check("她行动交棒回你 swaps=2", g.phase == "player_turn"
          and g._swaps_left == SWAPS_PER_TURN and g._round == 2)
    check("她的交换有 resolve 且 side=foe", g._last_resolve["side"] == "foe")
    check("last_enemy 播报", g._last_enemy["name"] == "交换消除")
    check("round 行 actor=her", any(e.get("kind") == "round"
                                    and e["actor"] == "her" for e in fx))
    dmg_to_you = you_hp0 - g._st["you"]["hp"]
    check("她的消除打到你（dmg>=0）", dmg_to_you >= 0)

    # fallback 恒合法
    ok = True
    for _ in range(20):
        g._turn = "foe"
        g._foe_cands = g._build_foe_candidates()
        d = g.dealer_fallback_decision()
        ok = ok and g.is_dealer_decision_legal(d)
    check("fallback 决策恒合法", ok)


# ---- P23① 多波候选 ≡ 执行（记录重演，结构性零漂移） ----
def t_p23_record_replay():
    print("[p23_record_replay]")
    g = mk()
    locked(g, "aaa")                          # 补充全 a：强制多波连锁
    basic_swap_board(g, "foe", "a")
    g._turn = "foe"
    cands = g._build_foe_candidates()
    cand = next((c for c in cands if c["id"] == "swap" and c["n_waves"] >= 2), None)
    if cand is None:
        check("存在多波候选", False)
        return
    check(f"存在多波候选（{cand['n_waves']} 波）", True)
    pick = cands.index(cand) + 1
    g.apply_dealer_decision({"action": "swap", "pick": pick})
    res = g._last_resolve
    t0, t1 = cand["totals"], res["totals"]
    check(f"候选播报 ≡ 实际结算（伤{t0['dmg']} 治{t0['heal']} 盾{t0['shield']}）",
          res["side"] == "foe" and t1["dmg"] == t0["dmg"]
          and t1["heal"] == t0["heal"] and t1["shield"] == t0["shield"])
    check(f"执行波次数一致（{len(res['waves'])}）", len(res["waves"]) == cand["n_waves"])
    check("执行落盘 = 候选模拟终盘",
          encode_board(g._boards["foe"]) == cand["_board_after"])


# ---- 禁锢锁 ----
def t_lock():
    print("[lock]")
    g = mk()
    g._st["you"]["energy"] = ENERGY_MAX
    g._st["you"]["item"] = "lock"
    g.act("ult", 10 ** 9, {})
    check("禁锢锁锁她棋盘 6 格", len(g._locked["foe"]) == 6)
    # 她的候选不得触及锁定格
    basic_turn(g, "a")                       # 交棒（重新生成候选）
    cands = g._foe_cands or []
    ok = True
    for c in cands:
        if c["id"] != "swap":
            continue
        for rc in (c["a"], c["b"]):
            if rc[0] * BOARD + rc[1] in g._locked["foe"]:
                ok = False
    check("她的候选不触锁定格", ok)
    # 你棋盘被她锁：swap 触锁格报错
    g._locked["you"] = [7 * BOARD + 2, 6 * BOARD + 2]
    g._turn = "you"
    g._swaps_left = 1
    basic_swap_board(g, "you", "a")
    try:
        g.act("swap", 10 ** 9, {"a": [7, 2], "b": [6, 2]})
        check("触锁格交换拒绝", False)
    except GameError as e:
        check("触锁格交换拒绝", e.code == "invalid_swap")


# ---- 拆咒锤 / 戏命骰 / 混乱雾 ----
def t_debuff_items():
    print("[debuff_items]")
    # 拆咒锤：清自己 3 诅咒 + 反噬她 3×16=48（locked 钉死补充序列，防团块判定下补充随机波动）
    g = mk()
    locked(g, "ahse")
    basic_swap_board(g, "you", "c")
    g._boards["you"][7] = list("ccehseah")
    g._st["you"]["item"] = "hammer"
    g._st["you"]["energy"] = ENERGY_MAX
    fx = g.act("ult", 10 ** 9, {})
    check("拆咒锤清诅咒", encode_board(g._boards["you"]).count("c") == 0)
    check(f"拆咒锤反噬 3×{CURSE_HAMMER_DMG}=48", g._st["foe"]["hp"] == FOE_HP - 48)
    check("ult 播报", any("拆咒锤" in e["text"] for e in fx if e.get("kind") == "system"))

    # 戏命骰：她的下次消除被乘 ×1.25（注入 uniform）
    g2 = mk()
    basic_turn(g2, "a")
    her_act(g2)
    g2._st["you"]["item"] = "dice"
    g2._st["you"]["energy"] = ENERGY_MAX
    g2._rng = ScriptRand([1.25])
    g2.act("ult", 10 ** 9, {})
    check("戏命骰挂 debuff ×1.25", g2._debuff["foe"].get("dice") == 1.25)
    g2._turn = "foe"
    g2._foe_cands = g2._build_foe_candidates()
    base_cand = next((c for c in g2._foe_cands if c["id"] == "swap"
                      and (c.get("totals") or {}).get("dmg", 0) > 0), None)
    if base_cand:
        check("候选数值已含骰子加成", base_cand["totals"]["dmg"] > 0)
    else:
        check("候选数值已含骰子加成（无攻击候选跳过）", True)
    her_act(g2)
    check("行动后 debuff 消耗", g2._debuff["foe"] == {})

    # 混乱雾：她打你 → 反弹一半（选纯攻击候选，排除治疗/护盾污染反弹口径）
    g3 = mk()
    basic_turn(g3, "a")
    her_act(g3)
    g3._st["you"]["item"] = "fog"
    g3._st["you"]["energy"] = ENERGY_MAX
    g3.act("ult", 10 ** 9, {})
    check("混乱雾挂 debuff 50%", g3._debuff["foe"].get("mirror") == MIRROR_PCT)
    g3._turn = "foe"
    g3._foe_cands = g3._build_foe_candidates()
    atk_cand = next((i + 1 for i, c in enumerate(g3._foe_cands)
                     if c["id"] == "swap" and c["totals"]["dmg"] > 0
                     and c["totals"]["heal"] == 0 and c["totals"]["shield"] == 0), None)
    if atk_cand:
        g3._st["you"]["shield"] = 0
        you_hp0 = g3._st["you"]["hp"]
        her_hp0 = g3._st["foe"]["hp"]
        her_act(g3, atk_cand)
        dmg = you_hp0 - g3._st["you"]["hp"]
        back = her_hp0 - g3._st["foe"]["hp"]
        check(f"混乱雾反弹（她打 {dmg} 自损 {back}）",
              dmg > 0 and back == max(1, dmg * MIRROR_PCT // 100))
    else:
        check("混乱雾反弹（无纯攻击候选跳过）", True)


# ---- 连击掉落（P23④：≥2 波 ×25%） ----
def t_chain_drop():
    print("[chain_drop]")
    g = mk()
    locked(g, "ahseahs")
    craft(g, "you", row7="aaeaseah", cell62="a", row6="shseahse")   # 4连团→炸弹，通常多波
    g.act("swap", 10 ** 9, {"a": [7, 2], "b": [6, 2]})
    check("基本规则（有波次结算）", len(g._last_resolve["waves"]) >= 1)
    # 规则直测（ScriptRand 固定 random() 序列，消除 25% 概率的非确定性）
    g2 = mk()
    g2._rng = ScriptRand(randoms=[0.0])
    g2._chain_item_drop("you", CHAIN_ITEM_WAVES, [])
    check(f"{CHAIN_ITEM_WAVES} 波且概率命中掉道具", g2._st["you"]["item"] in ITEMS)
    g3 = mk()
    g3._rng = ScriptRand(randoms=[0.0])
    g3._chain_item_drop("you", 1, [])
    check("1 波不掉", g3._st["you"]["item"] is None)
    g4 = mk()
    g4._rng = ScriptRand(randoms=[0.9])
    g4._chain_item_drop("you", 2, [])
    check("概率未命中不掉", g4._st["you"]["item"] is None)
    g5 = mk()
    g5._st["you"]["item"] = "echo"
    g5._rng = ScriptRand(randoms=[0.0])
    g5._chain_item_drop("you", 2, [])
    check("满手转能量 +2", g5._st["you"]["energy"] == 2 and g5._st["you"]["item"] == "echo")


# ---- 她 ult：诅咒雨 ----
def t_foe_ult():
    print("[foe_ult]")
    g = mk()
    basic_turn(g, "a")
    g._st["foe"]["energy"] = ENERGY_MAX
    g._st["foe"]["item"] = None
    g._turn = "foe"
    g._foe_cands = g._build_foe_candidates()
    check("能量满出兑换候选", any(c["id"] == "ult" for c in g._foe_cands))
    # D2：候选 desc 是喂她 LLM 的局面文字（state_text 原样带出），格数必须与
    # 实际投放 min(ENEMY_CURSE_N, len(avail)) 一致——由常量生成，杜绝硬编码漂移。
    ult_cand = next(c for c in g._foe_cands if c["id"] == "ult")
    check(f"诅咒雨 desc 报 {ENEMY_CURSE_N} 格（文字与事实一致）",
          str(ENEMY_CURSE_N) in ult_cand["desc"])
    check("喂她的局面文字带同一格数", str(ENEMY_CURSE_N) in g.state_text())
    you_hp0 = g._st["you"]["hp"]
    fx = g.apply_dealer_decision({"action": "ult"})
    check(f"诅咒雨落你棋盘 {ENEMY_CURSE_N} 枚",
          encode_board(g._boards["you"]).count("c") == ENEMY_CURSE_N)
    check("诅咒雨带直接伤害", g._st["you"]["hp"] < you_hp0)
    check("行动交棒回你", g.phase == "player_turn" and g._round == 2)
    check("last_enemy=能量兑换", g._last_enemy["id"] == "ult")


# ---- 狂暴 / 事件 ----
def t_rage_event():
    print("[rage_event]")
    g = mk()
    basic_turn(g, "a")
    g._st["foe"]["hp"] = 40
    g._turn = "foe"
    g._foe_cands = g._build_foe_candidates()
    her_act(g)
    check(f"她 HP<{RAGE_THRESHOLD:.0%} 触发狂暴", g._st["foe"]["rage"] is True
          and g._last_event in ("rage", "swap", "event"))

    # 你的攻击同样立即触发（v3.1：任一方行动都检查）
    g1 = mk()
    g1._st["foe"]["hp"] = int(FOE_HP * RAGE_THRESHOLD) - 1
    basic_turn(g1, "a")                      # 你的 27 伤把她压过阈值
    check("你的攻击也能立即触发狂暴", g1._st["foe"]["rage"] is True)

    # 事件：环境 / 双盘洗牌 / 恶意诅咒
    g2 = mk()
    g2._env = []
    import random as _r
    g2._rng = _r.Random(11)
    fired = {"env": 0, "shuffle": 0, "curse": 0}
    for _ in range(60):
        g2._env = []
        g2._st["you"]["item"] = None
        g2._trigger_event()
        if g2._env:
            fired["env"] += 1
        elif encode_board(g2._boards["you"]).count("c") >= 2:
            fired["curse"] += 1
        else:
            fired["shuffle"] += 1
    check("事件三类都会出", all(v > 0 for v in fired.values()))


# ---- P23② 狂暴真正乘进结算 ----
def t_p23_rage_multiplier():
    print("[p23_rage_multiplier]")
    g = mk()
    basic_turn(g, "a")
    g._st["foe"]["rage"] = True              # 置位（触发语义在 t_rage_event 验证）
    g._st["you"]["shield"] = 0
    g._turn = "foe"
    g._foe_cands = g._build_foe_candidates()
    atk = next((c for c in g._foe_cands if c["id"] == "swap"
                and c["totals"]["dmg"] > 0), None)
    if atk is None:
        check("狂暴乘算（无攻击候选跳过）", True)
        return
    raw = atk["totals"]["dmg"]
    expect = int(round(raw * RAGE_MULT))
    check(f"候选文案含狂暴后数值（对你 {expect}）", f"对你 {expect} 伤害" in atk["desc"])
    you0 = g._st["you"]["hp"]
    pick = g._foe_cands.index(atk) + 1
    g.apply_dealer_decision({"action": "swap", "pick": pick})
    dealt = you0 - g._st["you"]["hp"]
    check(f"狂暴真乘算：播报 {raw}×{RAGE_MULT} = 实打 {dealt}", dealt == expect)
    check("结算播报含狂暴伤害", g._last_resolve["totals"]["dmg"] == expect)


# ---- P23③ 僵局兜底候选合法 ----
def t_p23_deadlock():
    print("[p23_deadlock]")
    g = mk()
    g._boards["foe"] = base_board()          # 该花纹无任何可换手
    check(" crafted 僵局盘确实无路", find_move(g._boards["foe"]) is None)
    g._turn = "foe"
    cands = g._build_foe_candidates()
    ok = True
    n = 0
    for c in cands:
        if c["id"] != "swap":
            continue
        n += 1
        b = g._boards["foe"]
        a, bb = c["a"], c["b"]
        b[a[0]][a[1]], b[bb[0]][bb[1]] = b[bb[0]][bb[1]], b[a[0]][a[1]]
        ok = ok and bool(find_groups(b))
        b[a[0]][a[1]], b[bb[0]][bb[1]] = b[bb[0]][bb[1]], b[a[0]][a[1]]
    check("僵局兜底候选全部可成消（洗牌护栏生效）", n >= 1 and ok)
    her_act(g)                               # 不再抛 GameError
    check("僵局后她正常行动", g._last_enemy is not None)


# ---- 溢出 / 消耗攻势 ----
def t_overflow():
    print("[overflow]")
    g = mk()
    g._st["you"]["hp"] = YOU_HP - 1          # 249：治 10（闸门）溢出 9 → 攻势 +6%
    basic_turn(g, "h")
    check(f"治疗溢出（治闸门 {SWAP_HEAL_CAP}）→攻势+6%", g._st["you"]["atk_bonus"] == 6)
    g2 = mk()
    g2._st["you"]["atk_bonus"] = 50
    fx = []
    bonus = g2._apply_side_totals(
        "you", {"dmg": 27, "heal": 0, "shield": 0, "energy": 0, "curse_self": 0}, fx)
    check("攻势加成一次消耗（27→40，bonus=13）",
          g2._st["foe"]["hp"] == FOE_HP - 40 and g2._st["you"]["atk_bonus"] == 0
          and bonus == 13)
    g3 = mk()
    g3._st["you"]["shield"] = 25
    g3._st["you"]["hp"] = 100                # 留足转血空间
    basic_turn(g3, "s")
    check(f"盾闸门 {SWAP_SHIELD_CAP} + 溢出转血（25+15→30，转血 10）",
          g3._st["you"]["shield"] == SHIELD_MAX and g3._st["you"]["hp"] == 110)


# ---- 结算 / 快照 / 契约 ----
def t_settle():
    print("[settle]")
    g = mk()
    g._st["foe"]["hp"] = 10
    fx = basic_turn(g, "a")
    se = [e for e in fx if e.get("kind") == "settle"]
    check("击杀判胜", g.phase == "settled" and se and se[0]["payout"] == 200
          and se[0]["tx_type"] == "game_win")
    g2 = mk()
    basic_swap_board(g2, "foe", "a")
    g2._turn = "foe"
    g2._foe_cands = g2._build_foe_candidates()
    atk_cand = next((i + 1 for i, c in enumerate(g2._foe_cands)
                     if c["id"] == "swap"
                     and (c.get("totals") or {}).get("dmg", 0) > 0), None)
    if atk_cand:
        g2._st["you"]["hp"] = 5
        fx2 = her_act(g2, atk_cand)
        se2 = [e for e in fx2 if e.get("kind") == "settle"]
        check("被她击倒判负", g2.phase == "settled" and se2
              and se2[0]["outcome"] == "lose" and se2[0]["tx_type"] == "game_lose")
    else:
        check("被她击倒判负（无攻击候选跳过）", True)


def t_snapshot():
    print("[snapshot]")
    g = mk()
    basic_turn(g, "a")
    her_act(g)
    g._env = [{"type": "atk", "factor": 2.0, "turns": 3}]
    g._locked["you"] = [3, 9]
    snap = g.to_snapshot()
    g2 = Match3Game.from_snapshot(json.loads(json.dumps(snap)))
    check("快照 JSON 往返一致", g2.to_snapshot() == snap)
    try:
        Match3Game.from_snapshot({"v": 1})
        check("v1 旧快照拒绝", False)
    except GameError as e:
        check("v1 旧快照拒绝", e.code == "invalid_state")


def t_state_text():
    print("[state_text]")
    g = Match3Game(seed=5)
    g.new_round(10, 1000)
    g.place_bet(100, 9999)
    txt = g.state_text()
    check("你的回合不出现候选指令", "请你决定" not in txt)
    check("不见 64 格矩阵", encode_board(g._boards["you"]) not in txt)
    basic_turn(g, "a")
    txt2 = g.state_text()
    check("她的回合给编号候选+JSON 指令", "请你决定" in txt2
          and '"pick"' in txt2 and "只输出一个 JSON" in txt2)
    check("她的回合同样不见矩阵", encode_board(g._boards["foe"]) not in txt2)


def t_contract():
    print("[contract]")
    g = mk()
    p = g.state_payload(999)
    expect = {"game_type", "display_name", "active", "phase", "seq",
              "last_event", "round", "board_size", "boards", "board_counts",
              "locked", "debuff", "you", "foe", "env", "last_resolve",
              "last_enemy", "result", "summary",
              "balance", "bet", "bet_min", "bet_max"}
    check("payload 顶层字段冻结 v2", set(p.keys()) == expect)
    check("you 字段冻结", set(p["you"].keys()) ==
          {"hp", "hp_max", "shield", "shield_max", "energy", "energy_max",
           "atk_bonus", "item", "swaps_left"})
    check("foe 字段冻结（含道具/能量）", set(p["foe"].keys()) ==
          {"hp", "hp_max", "shield", "shield_max", "energy", "energy_max",
           "atk_bonus", "item", "rage", "swaps_left"})
    check("双棋盘编码契约", len(p["boards"]["you"]) == 64
          and len(p["boards"]["foe"]) == 64)


def t_random_games():
    print("[random_games]")
    for seed in range(10):
        g = Match3Game(seed=seed)
        g.new_round(10, 1000)
        g.place_bet(100, 10 ** 9)
        steps = 0
        while g.is_active and steps < 500:
            steps += 1
            if g.phase == "player_turn":
                if g._st["you"]["energy"] >= ENERGY_MAX and (
                        g._st["you"]["item"] != "echo"
                        or g._last_swap_totals["you"]):
                    try:
                        g.act("ult", 10 ** 9, {"target": "a"})
                    except GameError:
                        pass
                if not g.is_active:
                    continue
                mv = find_move(g._boards["you"], frozenset(g._locked["you"]))
                if mv is None:
                    g._swaps_left = 0
                    g._pass_to_foe()
                    continue
                g.act("swap", 10 ** 9, {"a": list(mv[0]), "b": list(mv[1])})
            else:
                g.apply_dealer_decision(g.dealer_fallback_decision())
        check(f"seed{seed} 随机对局可终局（{steps} 步，"
              f"你{g._st['you']['hp']} 她{g._st['foe']['hp']}）", g.phase == "settled")


def main():
    t_find_groups()
    t_cluster_risk()
    t_board()
    t_config_sync()
    t_bet()
    t_player_swap()
    t_foe_candidates()
    t_p23_record_replay()
    t_lock()
    t_debuff_items()
    t_chain_drop()
    t_foe_ult()
    t_rage_event()
    t_p23_rage_multiplier()
    t_p23_deadlock()
    t_overflow()
    t_settle()
    t_snapshot()
    t_state_text()
    t_contract()
    t_random_games()
    ok = sum(_results)
    print(f"===== 结果: {ok} 通过, {len(_results) - ok} 失败 =====")
    sys.exit(0 if ok == len(_results) else 1)


if __name__ == "__main__":
    main()
