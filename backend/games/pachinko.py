"""弹珠台对决引擎（G5 详设 §3-§6，2026-09-25 定案）。纯同步零 IO 状态机。

- 你摆机关（12 槽）、她摆障碍钉（三套候选预算恒等=7+把数），同板三珠×五把积分对决：
  单珠分=底槽 10×倍率+途中机关−毒钉扣减；把派彩=Σ珠分×连锁系数；她的总分=par 累加。
- 机关 20 件 / 钉 8 种全部数据表驱动（§4.1 on/times/fx 原语），一个解释器消费字段，
  禁止逐件 if-else；她的候选=语义模板+种子扰动，位置/概率永不出引擎只出语义（§5.1）。
- 物理 sim_round：dt=1/240 定步长、圆/线段碰撞（位置修正+冲量）、swing 角度按 t 解析
  不进物理栈、时间轴只记事件航点（spawn/peg/item/wall/slot）；随机数全部出自
  random.Random(派生种子 f"{seed}:tag:{round}")——seed 进快照，恢复后同局可重放，
  且快照无需保存 rng 状态（规避 G9 P16 的 setstate JSON 往返坑）。
- 效果清单只用 base.py 词表（round/tx/settle/refund/system/memory/comment），
  settle 恒带 tx_type（G9 P18）；动作路径零 LLM。快照契约见 G5 §6.4（三处同步）。
"""
import copy
import math
import random

from .base import BaseGame, GameError, register_game

# ======================================================================
# 几何与物理常量（G5 §3.1；改动须同步详设/渲染器/单测三处）
# ======================================================================
BOARD_W0, BOARD_W1 = 20.0, 620.0      # 左右墙
BOARD_H = 560.0
BALL_R = 10.0
GRAV = 1800.0                         # px/s²
REST = 0.55                           # 弹性
DAMP = 0.999                          # 空气阻尼/步
DT = 1.0 / 240.0                      # 定步长
T_CAP = 12.0                          # 单珠模拟上限（兜底强判落槽）
SPEED_CAP = 1600.0
LAUNCH_XS = (180.0, 320.0, 460.0)     # 发射位（种子选）
LAUNCH_Y = -12.0
LAUNCH_V = 120.0                      # 初始横速 ±(0~120)
SLOT_SPAN = (BOARD_W1 - BOARD_W0) / 7.0
SEP_Y = 522.0                         # 底槽分隔桩行
SEP_R = 7.0
LAND_Y = 540.0                        # 珠心过此线判进槽
SLOT_MULTS = (0.5, 1.0, 1.5, 3.0, 1.5, 1.0, 0.5)
BASE_SCORE = 10
SLOT_X = (140.0, 260.0, 380.0, 500.0)  # 机关槽 4 列×3 行
SLOT_Y = (300.0, 360.0, 420.0)
SLOT_IDS = tuple(f"s{i}" for i in range(1, 13))
ITEM_R = 16.0
PEG_R = 9.0
PEG_ZONE_Y = (70.0, 250.0)            # 她的钉区
# 慢速场：触发瞬间速度×0.6，1.5s 内重力×0.45（自决：§4.1 slow 的具体化）
SLOW_T = 1.5
SLOW_V = 0.6
SLOW_G = 0.45
MAGNET_ZONE_Y = 470.0                 # 磁石在接近底槽时起作用
MAGNET_PULL = 700.0
CONTACT_CD = 0.08                     # 同一物体效果触发冷却（防持续接触连发）
WP_CD = 0.20                          # 同一物体航点记录冷却（时间轴预算：设计目标 2KB
                                      # 未达，实测 ~4.6KB，评审 P2-3 口径按 8KB 软上限验收）
PEG_TANG = 0.90                       # 她的钉切向摩擦（钉档吸能；墙/机关/桩不吸）
REST_NUDGE_V = 30.0                   # 滞留判定速度阈值
REST_NUDGE_T = 0.5                    # 滞留该时长后拨动（防珠卡钉顶）

# ======================================================================
# 计分常量（G5 §3.2）
# ======================================================================
PAR = (60, 85, 115, 150, 190)         # 她的目标线（Σ=600）
TOTAL_ROUNDS = 5
CHAIN_STEP = 0.2                      # 连锁系数 min(1+0.2×(链-1), 2)
CHAIN_CAP = 2.0
COUNTER_STEP = 0.25                   # 连击珠掣 mult_round+0.25 每次
POISON_HIT = 0.30                     # 毒钉本珠 −30%
POISON_ARMOR_HIT = 0.15               # 毒抗镀层：减半
POISON_CAP = 2                        # ≤2 次/珠
GREED_PAY = 80                        # 吞珠兽赔 8×基础分
SHIELD_FLOOR = 10                     # 护珠保底 ×1 基础分
SPLIT_CAP = 2                         # 珠分裂全局 ≤2 次/把
EXTRA_BALL_CAP = 2                    # 加珠全局 ≤2/把
INITIAL_ITEMS = ("mult_small", "chain_counter", "lucky_corner", "shield")


# ======================================================================
# 机关数据表（G5 §4.2，20 件；行为=on/times/fx 字段组合，解释器见 sim_round）
# times 词表：per_ball=每珠一次 | round_1=每把一次 | None=不限
# （详设措辞映射：hit/per_ball→per_ball；round 1次、round≤1、once→round_1；
#   chain_counter 的 hit/per_round 实现为每把逐次累计（每命中 +0.25 不设次数闸），详设 §4.2 已按实现回写）
# ======================================================================
ITEMS = {
    "mult_small":   {"name": "小倍率钉", "tier": "A", "cat": "mult", "on": "hit",
                     "times": "per_ball", "fx": {"mult_ball": 1.5},
                     "desc": "被珠碰：本珠倍率×1.5（每珠一次）"},
    "mult_big":     {"name": "大倍率钉", "tier": "A", "cat": "mult", "on": "hit",
                     "times": "round_1", "fx": {"mult_ball": 3.0},
                     "desc": "被珠碰：本珠倍率×3（每把一次）"},
    "chain_counter": {"name": "连击珠掣", "tier": "A", "cat": "mult", "on": "hit",
                      "times": None, "fx": {"mult_round": 0.25},
                      "desc": "被珠碰：本把派彩 +25%（连击逐次累计）"},
    "spike_array":  {"name": "尖刺阵", "tier": "A", "cat": "gain", "on": "hit",
                     "times": "per_ball", "fx": {"score": 1},
                     "desc": "被珠碰：本珠 +1 分（每珠一次）"},
    "double_slot":  {"name": "双倍底槽", "tier": "A", "cat": "mult", "on": "settle",
                     "times": None, "fx": {"double_slot": True},
                     "desc": "把结算：所在列相邻的底槽倍率×2"},
    "lucky_corner": {"name": "幸运角", "tier": "B", "cat": "gain", "on": "adjacent",
                     "times": None, "fx": {"score": 5},
                     "desc": "相邻机关触发时：本珠 +5 分"},
    "splitter":     {"name": "分裂器", "tier": "B", "cat": "gain", "on": "hit",
                     "times": "round_1", "fx": {"split": True},
                     "desc": "被珠碰：本珠计分×2（每把一次，全局≤2 次）"},
    "ball_maker":   {"name": "加珠器", "tier": "B", "cat": "gain", "on": "settle",
                     "times": None, "fx": {"extra_ball": True},
                     "desc": "把结算：下一把加珠（全局≤2，多件叠算）"},
    "shield":       {"name": "护珠罩", "tier": "B", "cat": "counter", "on": "hit",
                     "times": "round_1", "fx": {"shield": True},
                     "desc": "被珠碰：本珠保底 10 分（每把一次）"},
    "boomerang":    {"name": "回力板", "tier": "B", "cat": "counter", "on": "hit",
                     "times": None, "fx": {"deflect": "reverse30"},
                     "desc": "被珠碰：30% 反向弹出"},
    "piggy_bank":   {"name": "存钱罐", "tier": "B", "cat": "gain", "on": "settle",
                     "times": None, "fx": {"par_subsidy": 0.5},
                     "desc": "把结算：本把低于目标线时补差 50%"},
    "warp_gate":    {"name": "传送门", "tier": "C", "cat": "counter", "on": "hit",
                     "times": "round_1", "fx": {"warp": True},
                     "desc": "被珠碰：传送至成对的另一扇上方（须成对摆放）"},
    "slow_field":   {"name": "缓速场", "tier": "C", "cat": "counter", "on": "hit",
                     "times": None, "fx": {"slow": True},
                     "desc": "被珠碰：珠减速 1.5 秒"},
    "magnet":       {"name": "磁石", "tier": "C", "cat": "counter", "on": "passive",
                     "times": None, "fx": {"attract": True},
                     "desc": "被动：临近底槽的珠偏向本列槽口"},
    "reroller":     {"name": "重掷骰", "tier": "C", "cat": "mult", "on": "settle",
                     "times": None, "fx": {"reroll": True},
                     "desc": "把结算：每珠底槽倍率重抽一次取高"},
    "deflector":    {"name": "偏转镜", "tier": "C", "cat": "counter", "on": "hit",
                     "times": None, "fx": {"deflect": "mirror"},
                     "desc": "被珠碰：横速镜像反转"},
    "poison_armor": {"name": "毒抗镀层", "tier": "D", "cat": "counter", "on": "passive",
                     "times": None, "fx": {"peg_armor": True},
                     "desc": "被动：毒钉扣减减半（−15%/次）"},
    "greed_hole":   {"name": "吞珠兽", "tier": "D", "cat": "counter", "on": "hit",
                     "times": "round_1", "fx": {"absorb_pay": 8},
                     "desc": "被珠碰：吞珠，赔 8×基础分=80（每把一次）"},
    "gambler_hole": {"name": "赌徒洞", "tier": "D", "cat": "mult", "on": "hit",
                     "times": "round_1", "fx": {"gamble": 10},
                     "desc": "被珠碰：50% 本珠×10 / 50% 吞珠（每把一次）"},
    "her_bane":     {"name": "她的克星", "tier": "D", "cat": "gain", "on": "passive",
                     "times": None, "fx": {"peg_bonus": 3},
                     "desc": "被动：她的钉每被撞一次 +3 分"},
}

# ======================================================================
# 她的钉数据表（G5 §4.3，8 种；预算点数制，候选预算恒等=7+把数）
# ======================================================================
PEGS = {
    "peg":       {"name": "静止柱", "cost": 1, "shape": "circle", "r": PEG_R},
    "deflector": {"name": "斜面钉", "cost": 1, "shape": "circle", "r": PEG_R,
                  "snap45": True},
    "sling":     {"name": "弹弓钉", "cost": 2, "shape": "circle", "r": PEG_R,
                  "sling": 2.5},
    "swing":     {"name": "摆动钉", "cost": 2, "shape": "swing", "r": 4.0,
                  "len": 44.0, "amp": 20.0, "period": 2.0},
    "fence":     {"name": "栅栏", "cost": 2, "shape": "segment", "r": 4.0, "len": 60.0},
    "ghost":     {"name": "幽灵钉", "cost": 2, "shape": "circle", "r": PEG_R,
                  "ghost_from": 3},
    "poison":    {"name": "毒钉", "cost": 3, "shape": "circle", "r": PEG_R,
                  "poison": True},
    "void":      {"name": "黑洞钉", "cost": 3, "shape": "circle", "r": PEG_R,
                  "void_pct": 0.08},
}


# ======================================================================
# 几何小工具
# ======================================================================
def _slot_of(x: float) -> int:
    """珠心 x → 底槽序号 0..6（0.5 倍在最左，3 倍在正中 idx3）。"""
    return max(0, min(6, int((x - BOARD_W0) // SLOT_SPAN)))


def _slot_center(i: int) -> float:
    return BOARD_W0 + SLOT_SPAN * (i + 0.5)


def _nearest_slot_idx(x: float) -> int:
    return max(0, min(6, min((i for i in range(7)),
                             key=lambda i: abs(_slot_center(i) - x))))


def _double_cover(x: float) -> set:
    """双倍底槽覆盖：所在列最近的底槽及其左右邻（自决口径）。"""
    n = _nearest_slot_idx(x)
    return {i for i in (n - 1, n, n + 1) if 0 <= i <= 6}


# ======================================================================
# 确定性物理模拟器（G5 §6.3，纯函数）
# ======================================================================
def _collide_circle(x, y, vx, vy, cx, cy, big_r, tang=1.0):
    """圆-圆：位置修正+法向冲量（弹性 REST）；tang<0.9 时切向摩擦
    （钉档吸能，珠少横飞——仅她的钉用，墙/机关/分隔桩全弹）。无接触返回 None。"""
    dx, dy = x - cx, y - cy
    d2 = dx * dx + dy * dy
    if d2 >= big_r * big_r:
        return None
    d = math.sqrt(d2)
    if d < 1e-9:
        nx, ny = 0.0, -1.0
    else:
        nx, ny = dx / d, dy / d
    x = cx + nx * big_r
    y = cy + ny * big_r
    vn = vx * nx + vy * ny
    if vn < 0:
        vx -= (1 + REST) * vn * nx
        vy -= (1 + REST) * vn * ny
    if tang != 1.0:
        tx, ty = -ny, nx
        vt = vx * tx + vy * ty
        vx -= vt * (1 - tang) * tx
        vy -= vt * (1 - tang) * ty
    return x, y, vx, vy


def _closest_on_seg(px, py, x1, y1, x2, y2):
    ex, ey = x2 - x1, y2 - y1
    l2 = ex * ex + ey * ey
    if l2 < 1e-9:
        return x1, y1
    tt = max(0.0, min(1.0, ((px - x1) * ex + (py - y1) * ey) / l2))
    return x1 + ex * tt, y1 + ey * tt


def _collide_seg(x, y, vx, vy, x1, y1, x2, y2, big_r, tang=1.0):
    """圆-线段（胶囊）：最近点当圆心处理。"""
    cx, cy = _closest_on_seg(x, y, x1, y1, x2, y2)
    return _collide_circle(x, y, vx, vy, cx, cy, big_r, tang)


def _snap45(st):
    """斜面钉：碰后速度定为向下 45° 斜向（保持速率）。"""
    sp = math.hypot(st["vx"], st["vy"])
    if sp < 1e-9:
        return
    sgn = 1.0 if st["vx"] >= 0 else -1.0
    k = 0.7071067811865476
    st["vx"] = sgn * sp * k
    st["vy"] = sp * k


def _build_bodies(layout, round_no):
    """layout → 物理体清单（ghost 未到显形把数不进物理栈）。"""
    circles, segments, swings = [], [], []
    for pg in layout.get("pegs") or []:
        kind = str(pg.get("kind") or "peg")
        d = PEGS.get(kind) or PEGS["peg"]
        if d.get("ghost_from") and round_no < d["ghost_from"]:
            continue
        body = {"tag": ("peg", str(pg.get("id") or "")), "kind": kind,
                "x": float(pg["x"]), "y": float(pg["y"]), "tang": PEG_TANG}
        if d["shape"] == "segment":
            half = d.get("len", 60.0) / 2
            segments.append({**body, "x1": body["x"] - half, "y1": body["y"],
                             "x2": body["x"] + half, "y2": body["y"], "r": d["r"]})
        elif d["shape"] == "swing":
            swings.append({**body, "half": d.get("len", 44.0) / 2, "r": d["r"],
                           "amp": math.radians(d.get("amp", 20.0)),
                           "period": d.get("period", 2.0)})
        else:
            circles.append({**body, "r": d.get("r", PEG_R)})
    for sp in range(1, 7):     # 底槽分隔桩（中性体）
        circles.append({"tag": ("sep", sp), "kind": "sep",
                        "x": BOARD_W0 + SLOT_SPAN * sp, "y": SEP_Y, "r": SEP_R})
    for it in layout.get("items") or []:
        circles.append({"tag": ("item", it["slot_id"]), "kind": "item",
                        "x": float(it["x"]), "y": float(it["y"]), "r": ITEM_R,
                        "item": it})
    segments.append({"tag": ("wall", "L"), "kind": "wall",
                     "x1": BOARD_W0, "y1": -40.0, "x2": BOARD_W0, "y2": BOARD_H,
                     "r": 4.0})
    segments.append({"tag": ("wall", "R"), "kind": "wall",
                     "x1": BOARD_W1, "y1": -40.0, "x2": BOARD_W1, "y2": BOARD_H,
                     "r": 4.0})
    return circles, segments, swings


def _build_round_ctx(items):
    """回合级上下文：passive/settle 类机关的标志位与成对传送门。"""
    ctx = {"triggers": 0, "counter": 0, "splits": 0, "round_used": {},
           "warp_used": set(), "armor": False, "peg_bonus": 0, "magnets": [],
           "reroll": False, "doubles": [], "warp_pair": {}}
    warps = sorted((it for it in items if (it["def"].get("fx") or {}).get("warp")),
                   key=lambda i: i["slot_id"])
    for a, b in zip(warps[0::2], warps[1::2]):
        ctx["warp_pair"][a["slot_id"]] = (b["x"], b["y"] - 34.0, b["slot_id"])
        ctx["warp_pair"][b["slot_id"]] = (a["x"], a["y"] - 34.0, a["slot_id"])
    for it in items:
        d, fx = it["def"], it["def"].get("fx") or {}
        if d.get("on") == "passive":
            if fx.get("peg_armor"):
                ctx["armor"] = True
            if fx.get("peg_bonus"):
                ctx["peg_bonus"] = max(ctx["peg_bonus"], int(fx["peg_bonus"]))
            if fx.get("attract"):
                ctx["magnets"].append((it["x"], _slot_center(_nearest_slot_idx(it["x"]))))
        elif d.get("on") == "settle":
            if fx.get("reroll"):
                ctx["reroll"] = True
            if fx.get("double_slot"):
                ctx["doubles"].append(_double_cover(it["x"]))
    return ctx


def _fire_fx(fx, st, ctx, rng, sid):
    """§4.1 fx 原语解释器（命中类键）。返回是否有效果生效。"""
    fired = False
    for k, v in (fx or {}).items():
        if k == "score":
            st["accum"] += int(v)
            fired = True
        elif k == "mult_ball":
            st["mult"] *= float(v)
            fired = True
        elif k == "mult_round":
            ctx["counter"] += 1
            fired = True
        elif k == "split":
            if ctx["splits"] < SPLIT_CAP:
                st["split"] = True
                ctx["splits"] += 1
                fired = True
        elif k == "shield":
            st["shield"] = True
            fired = True
        elif k == "slow":
            st["slow_until"] = st["t"] + SLOW_T
            st["vx"] *= SLOW_V
            st["vy"] *= SLOW_V
            fired = True
        elif k == "warp":
            pair = ctx["warp_pair"].get(sid)
            if pair and sid not in ctx["warp_used"]:
                ctx["warp_used"].add(sid)
                st["teleport"] = pair
                fired = True
        elif k == "deflect":
            if v == "mirror" or (v == "reverse30" and rng.random() < 0.30):
                st["vx"] = -st["vx"]
                fired = True
        elif k == "gamble":
            if rng.random() < 0.5:
                st["mult"] *= float(v)
            else:
                st["ended"] = "swallow"
            fired = True
        elif k == "absorb_pay":
            st["ended"] = "greed"
            fired = True
        # settle/passive 键（double_slot/reroll/extra_ball/par_subsidy/attract/
        # peg_armor/peg_bonus）不在此触发：分别在落槽计分与 _build_round_ctx 消费。
    return fired


def _fire_adjacent(it, st, ctx, rng):
    """adjacent 原语：正交相邻机关（on=adjacent）在邻居被碰时连带触发
    （自决：邻居的 times 闸门只限它自己的效果，不拦相邻反应；接触冷却已防连发）。"""
    for nb in it.get("neighbors") or []:
        if nb["def"].get("on") != "adjacent":
            continue
        if _fire_fx(nb["def"].get("fx"), st, ctx, rng, nb["slot_id"]):
            ctx["triggers"] += 1


def _on_body_hit(st, body, ctx, rng, wps, round_no):
    """碰撞事件：航点记录（WP_CD 闸）与效果触发（CONTACT_CD 闸）分离。"""
    tag = body["tag"]
    t = st["t"]
    kind = body.get("kind", "peg")
    if t - st["wpcool"].get(tag, -1e9) >= WP_CD:
        st["wpcool"][tag] = t
        ev = "item" if kind == "item" else "wall" if kind == "wall" else "peg"
        wps.append({"t": round(t, 3), "x": round(st["x"], 1), "y": round(st["y"], 1),
                    "ev": ev, "ref": str(tag[1])})
    if t - st["cool"].get(tag, -1e9) < CONTACT_CD:
        return
    st["cool"][tag] = t
    if kind == "item":
        it = body["item"]
        d = it["def"]
        if d.get("on") != "hit":
            return
        sid = it["slot_id"]
        # 连锁链数：每次机关接触都算一环（times 闸门只限效果不限链；
        # 自决口径：否则链系数常年 <1.3，对不上 par 曲线的五五开预期）
        ctx["triggers"] += 1
        times = d.get("times")
        if times == "per_ball":
            if sid in st["ball_used"]:
                return
            st["ball_used"].add(sid)
        elif times == "round_1":
            if ctx["round_used"].get(sid):
                return
            ctx["round_used"][sid] = True
        if _fire_fx(d.get("fx"), st, ctx, rng, sid):
            _fire_adjacent(it, st, ctx, rng)
        return
    if kind == "sep":
        return
    # 她的钉
    if ctx["peg_bonus"]:
        st["accum"] += ctx["peg_bonus"]
    d = PEGS.get(kind) or {}
    if d.get("sling"):
        st["vx"] = -st["vx"] * d["sling"]
    if d.get("snap45"):
        _snap45(st)
    if d.get("poison") and st["poison"] < POISON_CAP:
        st["poison"] += 1
    if d.get("void_pct") and st["ended"] is None and rng.random() < d["void_pct"]:
        st["ended"] = "swallow"


def _finish_ball(st, ctx, rng):
    """单珠计分（G5 §3.2）：底槽 10×倍率(+重掷取高/×2) + 途中机关 − 毒钉，
    再 × 本珠倍率（×分裂），护珠保底，吞珠按类结算。"""
    if st["ended"] == "greed":
        return GREED_PAY
    if st["ended"] == "swallow":
        return SHIELD_FLOOR if st["shield"] else 0
    slot = st["slot"]
    mult = SLOT_MULTS[slot]
    if ctx["reroll"]:
        mult = max(mult, rng.choice(SLOT_MULTS))
    for cov in ctx["doubles"]:
        if slot in cov:
            mult *= 2
    raw = BASE_SCORE * mult + st["accum"]
    pen = POISON_ARMOR_HIT if ctx["armor"] else POISON_HIT
    raw *= (1.0 - pen) ** st["poison"]
    raw *= st["mult"]
    if st["split"]:
        raw *= 2
    if st["shield"]:
        raw = max(raw, SHIELD_FLOOR)
    return max(0, int(round(raw)))


def sim_round(layout: dict, seed) -> dict:
    """确定性模拟一把（G5 §6.3 纯函数）：同 layout+seed 两遍结果逐位相等。

    layout：{"round_no", "n_balls", "pegs":[{id,x,y,kind}], "items":[
        {slot_id,x,y,item_id,def,neighbors}]}
    返回：{"balls":[{waypoints,slot,score}], "triggers", "counter"}——
    时间轴只记事件航点（spawn/peg/item/wall/slot），点间由客户端按 g 抛物线插值。
    """
    rng = random.Random(seed)
    round_no = int(layout.get("round_no", 1))
    n_balls = int(layout.get("n_balls", 3))
    items = layout.get("items") or []
    circles, segments, swings = _build_bodies(layout, round_no)
    ctx = _build_round_ctx(items)
    balls = []
    for _bi in range(n_balls):
        lx = rng.choice(LAUNCH_XS)
        st = {"x": lx, "y": LAUNCH_Y, "vx": rng.uniform(-LAUNCH_V, LAUNCH_V),
              "vy": 0.0, "t": 0.0, "accum": 0, "mult": 1.0, "poison": 0,
              "shield": False, "split": False, "slow_until": -1.0, "ended": None,
              "slot": None, "ball_used": set(), "cool": {}, "wpcool": {},
              "rest": 0.0, "teleport": None}
        wps = [{"t": 0.0, "x": round(lx, 1), "y": round(LAUNCH_Y, 1),
                "ev": "spawn", "ref": f"launch{LAUNCH_XS.index(lx)}"}]
        while st["t"] < T_CAP and st["ended"] is None:
            slow = st["t"] < st["slow_until"]
            st["vy"] += GRAV * (SLOW_G if slow else 1.0) * DT
            st["vx"] *= DAMP
            st["vy"] *= DAMP
            if st["y"] > MAGNET_ZONE_Y:
                for mx, mtarget in ctx["magnets"]:
                    pull = max(-MAGNET_PULL, min(MAGNET_PULL, (mtarget - st["x"]) * 4.0))
                    st["vx"] += pull * DT
            st["x"] += st["vx"] * DT
            st["y"] += st["vy"] * DT
            st["t"] += DT
            for c in circles:
                big = c["r"] + BALL_R
                if abs(st["x"] - c["x"]) > big + 8 or abs(st["y"] - c["y"]) > big + 8:
                    continue
                res = _collide_circle(st["x"], st["y"], st["vx"], st["vy"],
                                      c["x"], c["y"], big, c.get("tang", 1.0))
                if res is None:
                    continue
                st["x"], st["y"], st["vx"], st["vy"] = res
                _on_body_hit(st, c, ctx, rng, wps, round_no)
                if st["ended"] is not None:
                    break
            if st["ended"] is None:
                for sg in segments:
                    big = sg["r"] + BALL_R
                    res = _collide_seg(st["x"], st["y"], st["vx"], st["vy"],
                                       sg["x1"], sg["y1"], sg["x2"], sg["y2"], big,
                                       sg.get("tang", 1.0))
                    if res is None:
                        continue
                    st["x"], st["y"], st["vx"], st["vy"] = res
                    _on_body_hit(st, sg, ctx, rng, wps, round_no)
                    if st["ended"] is not None:
                        break
            if st["ended"] is None:
                for sw in swings:
                    big = sw["r"] + BALL_R
                    ang = sw["amp"] * math.sin(2 * math.pi * st["t"] / sw["period"])
                    ex, ey = math.cos(ang) * sw["half"], math.sin(ang) * sw["half"]
                    res = _collide_seg(st["x"], st["y"], st["vx"], st["vy"],
                                       sw["x"] - ex, sw["y"] - ey,
                                       sw["x"] + ex, sw["y"] + ey, big,
                                       sw.get("tang", 1.0))
                    if res is None:
                        continue
                    st["x"], st["y"], st["vx"], st["vy"] = res
                    _on_body_hit(st, sw, ctx, rng, wps, round_no)
                    if st["ended"] is not None:
                        break
            sp = math.hypot(st["vx"], st["vy"])
            if sp > SPEED_CAP:
                k = SPEED_CAP / sp
                st["vx"] *= k
                st["vy"] *= k
            if st["ended"] is None:
                if sp < REST_NUDGE_V:
                    st["rest"] += DT
                    if st["rest"] > REST_NUDGE_T:   # 防珠停钉顶：拨动
                        st["vx"] += 60.0 if rng.random() < 0.5 else -60.0
                        st["vy"] = -120.0
                        st["rest"] = 0.0
                else:
                    st["rest"] = 0.0
            tp = st["teleport"]
            if tp is not None:
                st["teleport"] = None
                st["x"], st["y"], exit_sid = tp
                wps.append({"t": round(st["t"], 3), "x": round(st["x"], 1),
                            "y": round(st["y"], 1), "ev": "item", "ref": exit_sid})
            if st["ended"] is None and st["y"] >= LAND_Y:
                st["ended"] = "slot"
                st["slot"] = _slot_of(st["x"])
            if st["y"] < -80.0:      # 逃逸兜底（正常不可达）
                st["ended"] = "slot"
                st["slot"] = _slot_of(st["x"])
        if st["ended"] is None:       # 超时兜底：按 x 判槽
            st["ended"] = "slot"
            st["slot"] = _slot_of(st["x"])
        if st["ended"] == "slot":
            wps.append({"t": round(st["t"], 3), "x": round(st["x"], 1),
                        "y": round(st["y"], 1), "ev": "slot", "ref": str(st["slot"])})
        balls.append({"waypoints": wps, "slot": st["slot"],
                      "score": _finish_ball(st, ctx, rng)})
    return {"balls": balls, "triggers": ctx["triggers"], "counter": ctx["counter"]}


def round_payout(ball_total: int, triggers: int, counter_hits: int,
                 par_n: int, piggy: bool = False) -> dict:
    """把派彩（G5 §3.2）：Σ珠分 × min(1+0.2×(链-1),2) × (1+0.25×连击珠掣)；
    存钱罐：低于目标线补差 50%（自决：触发链数下限 1，0 触发不吃罚也不吃加成）。"""
    chain = max(1, triggers)
    factor = min(1 + CHAIN_STEP * (chain - 1), CHAIN_CAP)
    mult_round = 1 + COUNTER_STEP * counter_hits
    pay = int(round(ball_total * factor * mult_round))
    if piggy and pay < par_n:
        pay += int(round((par_n - pay) * 0.5))
    return {"payout": pay, "factor": round(factor, 2)}


# ======================================================================
# 她的候选生成（G5 §4.3：预算恒等=7+把数，三语义模板+种子扰动）
# ======================================================================
_CAND_TYPES = ("lane", "chaos", "greedy")
_CAND_TEXT = {
    "lane": {"sem": "封路阵：横墙堵住中路下坠路线，压他的底槽分",
             "desc": "封路阵：栅栏横在半空，封住高倍槽上方的路线"},
    "chaos": {"sem": "乱流阵：弹弓配摆锤，把他的珠子打得乱飞",
              "desc": "乱流阵：弹弓+摆动钉搅乱落点"},
    "greedy": {"sem": "贪吃阵：毒钉黑洞伺候，见分就扣、见珠就吞",
               "desc": "贪吃阵：黑洞毒钉伺候，吞珠扣分"},
}
_CAT_LABEL = {"mult": "倍率系", "gain": "加分系", "counter": "反制系"}
_SPECIAL_PREFS = {"lane": ("fence",), "chaos": ("sling", "swing"),
                  "greedy": ("void", "poison")}
_SPECIAL_CAPS = {"fence": 2, "sling": 2, "swing": 2, "poison": 2, "void": 1}


def _tmpl_points(t: str) -> list:
    """候选位置模板（特形钉取池首，散钉补位）。散钉段=错排点阵
    （行距 50、列距 64、奇偶行错半格）——随机散点/密横排都会留直 lanes，
    珠一路不碰直落底槽（饥荒局：整把零机关触发）；点阵逼珠穿针。"""
    lattice = [(x + (32 if row % 2 else 0), 90.0 + row * 50.0)
               for row in range(4) for x in range(56, 601, 64)]
    if t == "lane":
        wall = [(x, 240.0) for x in range(150, 451, 60)]   # 封路口：低行横墙
        return wall + lattice[:-9]        # 底行点阵让位给横墙
    if t == "chaos":
        return [(320.0, 240.0), (244.0, 90.0), (396.0, 140.0)] + lattice
    cluster = [(320.0, 240.0), (282.0, 190.0), (358.0, 190.0), (320.0, 140.0)]
    return cluster + lattice


def _gen_peg_layout(t: str, budget: int, rng, round_no: int = 1) -> list:
    """预算恰好花完：特形钉按语义优先加（余量保 3 颗散钉），散钉补齐。
    特形钉上限（_SPECIAL_CAPS）真实生效——原 specials.count(kind) 对 tuple
    列表恒 0、上限全部失效（评审清账追加裁决必修），现按 kind 真实计数；
    贪吃阵随之改为黑洞先行、毒钉补位（void cap=1 自 r1 起可达，poison
    r2 起 1 颗、r5 起 2 颗）。ghost 幽灵钉从其 ghost_from 把数起掺入贪吃阵
    （评审 P2-5）——占 2 点散钉预算换 1 颗 ghost，预算恒等不破。"""
    pool = _tmpl_points(t)
    specials, spent, pi = [], 0, 0
    for kind in _SPECIAL_PREFS[t]:
        cost = PEGS[kind]["cost"]
        while (sum(1 for k, _ in specials if k == kind) < _SPECIAL_CAPS[kind]
               and spent + cost <= budget - 3):
            specials.append((kind, pool[pi]))
            pi += 1
            spent += cost
    cheap_n = budget - spent
    kinds = [(k, p) for k, p in specials]
    ghost_gate = PEGS["ghost"].get("ghost_from")
    if t == "greedy" and ghost_gate and round_no >= ghost_gate and cheap_n >= 2:
        kinds.append(("ghost", pool[pi]))
        pi = (pi + 1) % len(pool)
        cheap_n -= 2
    for _ in range(cheap_n):
        # 散钉以静止柱为主、掺三成斜面钉（对冲连击珠掣的逐次累计）
        kinds.append(("deflector" if rng.random() < 0.3 else "peg", pool[pi]))
        pi += 1
        pi %= len(pool)
    placed = []
    for kind, (px, py) in kinds:
        x, y = px, py
        for _try in range(50):
            x = min(606.0, max(34.0, px + rng.uniform(-14, 14)))
            y = min(246.0, max(74.0, py + rng.uniform(-14, 14)))
            if all((x - q["x"]) ** 2 + (y - q["y"]) ** 2 >= 576 for q in placed):
                break
        placed.append({"id": f"p{len(placed) + 1}", "x": round(x, 1),
                       "y": round(y, 1), "r": PEGS[kind].get("r", PEG_R),
                       "kind": kind})
    return placed


def _cand_text(t: str, dominant: str, hint: str) -> tuple:
    sem, desc = _CAND_TEXT[t]["sem"], _CAND_TEXT[t]["desc"]
    if t == "greedy":
        if dominant:
            sem += f"；他堆了{_CAT_LABEL[dominant]}，这套正好克制"
        if hint:
            sem += f"；上局他赢你的路子（{hint}），这局冲这个去"
    return sem, desc


# ======================================================================
# 引擎主体
# ======================================================================
_MOOD_WEIGHTS = {
    "normal": {"lane": 1.0, "chaos": 1.0, "greedy": 1.0},
    "savage": {"lane": 1.0, "chaos": 0.8, "greedy": 1.8},
    "gentle": {"lane": 1.0, "chaos": 1.4, "greedy": 0.7},
    "petty":  {"lane": 1.6, "chaos": 0.9, "greedy": 1.0},
}
_TX_BY_OUTCOME = {"win": "game_win", "push": "game_push", "lose": "game_lose"}


@register_game
class PachinkoGame(BaseGame):
    game_type = "pachinko"
    display_name = "弹珠对决"
    ai_decision_kind = "pachinko"   # commentary.game_decide 分发键（G5 §5.1）

    def __init__(self):
        self._phase = "betting"     # betting|peg_turn|placing|dropping|settled|abandoned
        self._bet = 0
        self._bet_min, self._bet_max = 10, 1000
        self._seed = None
        self._round = 1
        self._inventory = list(INITIAL_ITEMS)
        self._slots = {sid: None for sid in SLOT_IDS}
        # 初始阵（skip 的第一把兜底）：mult_small 与 lucky_corner 正交相邻，
        # 让 adjacent 原语开局就生效（s2 与 s6 相邻）。
        for sid, iid in zip(("s1", "s2", "s3", "s6"), INITIAL_ITEMS):
            self._slots[sid] = iid
        self._my_total = 0
        self._history = []          # [{round, my, par}]
        self._cands = None          # 全量候选（含钉布局，只进快照不进 payload）
        self._picked_no = None
        self._pegs = []             # 本把已上板的她的钉
        self._draft_pool = None
        self._timeline = None
        self._outcome = None
        self._summary = ""
        self._seq = 0
        self._last_event = "start"
        self._fallback_used = False
        self._rivalry_hint = ""     # 翻旧账针对语义（外部注入，拿不到就跳过）
        self._her_mood = "normal"

    # ------------------------------------------------------------------
    # BaseGame 属性（G5 §6.2：placing/dropping 一律 player_turn）
    # ------------------------------------------------------------------
    @property
    def phase(self) -> str:
        if self._phase in ("betting", "settled", "abandoned"):
            return self._phase
        if self._phase == "peg_turn":
            return "dealer_turn"
        return "player_turn"        # placing / dropping

    @property
    def is_active(self) -> bool:
        return self._phase not in ("settled", "abandoned")

    @property
    def db_bet(self) -> int:
        return self._bet

    @property
    def her_total(self) -> int:
        return sum(PAR[:len(self._history)])

    def setup(self, params: dict) -> None:
        """开局选项（可注入种子/翻旧账针对提示/她的打风；service.start 透传）。"""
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
        self._gen_candidates()
        self._phase = "peg_turn"
        self._last_event = "bet"
        return [
            self._round_fx("user", "bet", params={"bet": amount}),
            {"kind": "tx", "type": "game_bet", "amount": -amount,
             "description": "弹珠对决下注"},
            {"kind": "system", "text": f"🎲 弹珠对决开局：五把积分制，押注 {amount} 金币，"
                                       "她正盯着三套候选准备摆钉……"},
        ]

    def abandon(self) -> list:
        if not self.is_active:
            raise GameError("invalid_state", "这一局已经结束了")
        self._phase = "abandoned"
        self._last_event = "abandon"
        effects = [self._round_fx("user", "abandon")]
        if self._bet:
            effects.append({
                "kind": "refund", "amount": self._bet,
                "summary": f"弹珠对决中途放弃，退还押注 {self._bet}",
                "event_payload": {"game": self.game_type, "refund": self._bet},
                "system": f"🎲 对局已放弃，退还押注 {self._bet} 金币",
            })
        effects.append({"kind": "comment", "event": "abandon"})
        return effects

    # ------------------------------------------------------------------
    # 玩家动作（G5 §6.2 词表：place/skip/drop/draft）
    # ------------------------------------------------------------------
    def act(self, action: str, balance: int, params: dict | None = None) -> list:
        if self._phase in ("settled", "abandoned"):
            raise GameError("invalid_state", "这一局已经结束了")
        if self._phase == "betting":
            raise GameError("invalid_state", "先下注再开始")
        if self._phase == "peg_turn":
            raise GameError("invalid_state", "她还在摆钉，稍等一下")
        if action == "place":
            return self._do_place(params or {})
        if action == "skip":
            return self._do_skip()
        if action == "drop":
            return self._do_drop()
        if action == "draft":
            return self._do_draft(params or {})
        raise GameError("unknown_action", f"未知动作 {action}")

    def _do_place(self, params: dict) -> list:
        if self._phase != "placing":
            raise GameError("invalid_state", "现在不能布阵")
        slots = params.get("slots")
        if not isinstance(slots, dict):
            raise GameError("invalid_place", "布阵参数不对（要 slots 字典）")
        merged = dict(self._slots)
        for sid, iid in slots.items():
            if sid not in self._slots:
                raise GameError("invalid_place", f"未知槽位 {sid}")
            if iid is not None and iid not in self._inventory:
                raise GameError("invalid_place", "机关不在库存里")
            merged[sid] = iid
        used = [i for i in merged.values() if i]
        for iid in set(used):
            if iid != "warp_gate" and used.count(iid) > 1:
                raise GameError("invalid_place", "同一件机关只能摆一个槽位")
        if used.count("warp_gate") not in (0, 2):
            raise GameError("invalid_place", "传送门要成对摆（0 或 2 个）")
        self._slots = merged
        self._last_event = "place"
        return [self._round_fx("user", "place", params={
            "slots": {k: v for k, v in slots.items()}})]

    def _do_skip(self) -> list:
        if self._phase != "placing":
            raise GameError("invalid_state", "现在不能跳过布阵")
        self._last_event = "skip"    # 沿用当前布局（第一把=初始阵）
        return [self._round_fx("user", "skip")]

    def _build_layout(self) -> dict:
        items, by_slot = [], {}
        for idx, sid in enumerate(SLOT_IDS):
            iid = self._slots.get(sid)
            if not iid:
                continue
            row, col = divmod(idx, 4)
            it = {"slot_id": sid, "x": SLOT_X[col], "y": SLOT_Y[row],
                  "item_id": iid, "def": ITEMS[iid], "neighbors": []}
            items.append(it)
            by_slot[sid] = it
        for it in items:          # 正交相邻（adjacent 原语的触发范围）
            row, col = divmod(SLOT_IDS.index(it["slot_id"]), 4)
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                r2, c2 = row + dr, col + dc
                if 0 <= r2 < 3 and 0 <= c2 < 4:
                    nb = by_slot.get(SLOT_IDS[r2 * 4 + c2])
                    if nb:
                        it["neighbors"].append(nb)
        # 加珠器（§4.1 extra_ball 全局≤2/把，自决：本把上阵即本把生效）
        n_balls = 3 + min(EXTRA_BALL_CAP,
                          sum(1 for it in items
                              if it["def"]["fx"].get("extra_ball")))
        return {"round_no": self._round, "n_balls": n_balls,
                "pegs": self._pegs, "items": items}

    def _do_drop(self) -> list:
        if self._phase != "placing":
            raise GameError("invalid_state", "本把已经落过珠了")
        layout = self._build_layout()
        sim = sim_round(layout, f"{self._seed}:sim:{self._round}")
        ball_total = sum(b["score"] for b in sim["balls"])
        # 存钱罐判定走 fx 表键（数据表+解释器红线，评审 P2-1：禁止按件 id 写死）
        piggy = any("par_subsidy" in (ITEMS[iid].get("fx") or {})
                    for iid in self._slots.values() if iid)
        res = round_payout(ball_total, sim["triggers"], sim["counter"],
                           PAR[self._round - 1], piggy)
        payout = res["payout"]
        self._my_total += payout
        self._history.append({"round": self._round, "my": payout,
                              "par": PAR[self._round - 1]})
        self._timeline = {"balls": [{"waypoints": b["waypoints"], "slot": b["slot"],
                                     "score": b["score"]} for b in sim["balls"]]}
        self._last_event = "drop"
        effects = [
            self._round_fx("user", "drop", result={
                "payout": payout, "factor": res["factor"],
                "triggers": sim["triggers"], "timeline": self._timeline}),
            {"kind": "system", "text": f"🎯 第 {self._round} 把落珠：本把 {payout} 分"
                                       f"（连锁×{res['factor']:g}），你总分 {self._my_total}"
                                       f" 对目标线 {self.her_total}"},
        ]
        if sim["triggers"] >= 3:
            effects.append({"kind": "comment", "event": "pachinko:chain"})
        if payout > PAR[self._round - 1] * 1.5:
            effects.append({"kind": "comment", "event": "pachinko:counter"})
        if self._round >= TOTAL_ROUNDS:
            effects += self._settle_effects()
            return effects
        self._draft_pool = self._gen_draft_pool()
        if self._draft_pool:
            self._phase = "dropping"    # 回放/三选一窗口（§6.4 payload 口径）
        else:
            self._advance_round()       # 池空兜底：直接进下一把
        return effects

    def _do_draft(self, params: dict) -> list:
        if self._phase != "dropping" or not self._draft_pool:
            raise GameError("invalid_state", "现在没有可挑选的机关")
        item = params.get("item_id")
        if item not in self._draft_pool:
            raise GameError("invalid_draft", "这个机关不在三选一里")
        self._inventory.append(item)
        self._last_event = "draft"
        effects = [
            self._round_fx("user", "draft", params={"item": item}),
            {"kind": "system", "text": f"🎁 三选一入手【{ITEMS[item]['name']}】"
                                       "（下一把她先摆钉）"},
        ]
        self._advance_round()
        return effects

    def _advance_round(self) -> None:
        self._round += 1
        self._draft_pool = None
        self._picked_no = None
        self._timeline = None
        self._gen_candidates()
        self._phase = "peg_turn"

    # ------------------------------------------------------------------
    # 她的决策协议（G5 §5.1：pick 1..3 + say）
    # ------------------------------------------------------------------
    def dealer_should_act(self) -> bool:
        return self._phase == "peg_turn" and self._cands is not None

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
        if self._phase != "peg_turn" or not self._cands:
            raise GameError("invalid_state", "现在不是她摆钉的时机")
        if not self.is_dealer_decision_legal(decision):
            raise GameError("invalid_decision", "她的摆钉决策不合法")
        cand = self._cands[decision["pick"] - 1]
        self._pegs = copy.deepcopy(cand["pegs"])
        self._picked_no = decision["pick"]
        self._fallback_used = bool(decision.get("fallback"))
        self._phase = "placing"
        self._last_event = "peg_place"
        return [
            self._round_fx("her", "peg_place",
                           params={"pick": decision["pick"], "sem": cand["desc"]}),
            {"kind": "system",
             "text": f"🎯 她摆好了障碍钉（第 {decision['pick']} 套：{cand['desc']}）"},
            {"kind": "comment", "event": "pachinko:peg"},
        ]

    def dealer_fallback_decision(self) -> dict:
        """兜底摆钉：情绪打风只改权重不改预算（自决：权重与比分无关，
        用派生种子出决策——恢复后重放一致）。"""
        if not self._cands:
            return {"pick": 1, "fallback": True}
        w = _MOOD_WEIGHTS.get(self._her_mood) or _MOOD_WEIGHTS["normal"]
        rng = random.Random(f"{self._seed}:fb:{self._round}")
        weights = [max(0.05, w.get(c["type"], 1.0)) for c in self._cands]
        pick = rng.choices(range(1, len(self._cands) + 1), weights=weights)[0]
        return {"pick": pick, "fallback": True}

    # ------------------------------------------------------------------
    # 候选 / 池
    # ------------------------------------------------------------------
    def _gen_candidates(self) -> None:
        rng = random.Random(f"{self._seed}:cand:{self._round}")
        types = list(_CAND_TYPES)
        rng.shuffle(types)
        dominant = self._dominant_cat()
        self._cands = []
        for i, t in enumerate(types, 1):
            budget = 7 + self._round
            sem, desc = _cand_text(t, dominant, self._rivalry_hint)
            self._cands.append({"no": i, "type": t, "sem": sem, "desc": desc,
                                "pegs": _gen_peg_layout(t, budget, rng,
                                                        self._round)})

    def _dominant_cat(self) -> str:
        counts = {}
        for iid in self._slots.values():
            if iid:
                c = ITEMS[iid]["cat"]
                counts[c] = counts.get(c, 0) + 1
        if not counts:
            return ""
        return max(counts, key=lambda k: counts[k])

    def _gen_draft_pool(self) -> list:
        """三选一（G5 §3.3）：不重复、体系解锁 n≥1 A/B、n≥2 +C、n≥3 +D。"""
        owned = set(self._inventory)
        allowed = ({"A", "B"} if self._round < 2
                   else {"A", "B", "C"} if self._round < 3
                   else {"A", "B", "C", "D"})
        avail = sorted(iid for iid, d in ITEMS.items()
                       if iid not in owned and d["tier"] in allowed)
        rng = random.Random(f"{self._seed}:draft:{self._round}")
        return rng.sample(avail, min(3, len(avail)))

    # ------------------------------------------------------------------
    # 结算（G5 §3.2：win→2×bet / push→退 / lose→0；settle 幂等守卫在 economy）
    # ------------------------------------------------------------------
    def _settle_effects(self) -> list:
        if self._phase == "settled":
            return []
        her = self.her_total
        oc = ("win" if self._my_total > her
              else "lose" if self._my_total < her else "push")
        payout = 2 * self._bet if oc == "win" else self._bet if oc == "push" else 0
        delta = payout - self._bet
        txt = {"win": "你赢了", "lose": "你输了", "push": "平局，押注退还"}[oc]
        self._summary = (f"弹珠对决 · 五把 {self._my_total}:{her}（目标线 {sum(PAR)}）"
                         f"· {txt}，押注{self._bet}，净变动{delta:+d}")
        self._phase = "settled"
        self._outcome = oc
        self._last_event = "settle"
        self._cands = None
        return [
            self._round_fx("system", "settle", result={
                "outcome": oc, "payout": payout,
                "my_total": self._my_total, "her_total": her}),
            {"kind": "settle", "outcome": oc, "payout": payout,
             "summary": self._summary,
             "tx_type": _TX_BY_OUTCOME[oc],
             "event_payload": {"game": self.game_type, "outcome": oc,
                               "bet": self._bet, "payout": payout, "delta": delta,
                               "my_total": self._my_total, "her_total": her,
                               "rounds": TOTAL_ROUNDS},
             "system": f"🎮 弹珠对决 · {txt}：{delta:+d} 金币"
                       f"（{self._my_total} 对 {her}）",
             "memory": {"content": self._summary, "importance": 2.5},
             "comment": {"event": "pachinko:settle"},
             "finish": None},
        ]

    # ------------------------------------------------------------------
    # 状态对外（G5 §6.4 契约 + bet_min/bet_max/display_name 等外壳增列）
    # ------------------------------------------------------------------
    def state_payload(self, balance: int) -> dict:
        cand = None
        if self._phase == "peg_turn" and self._cands:
            cand = [{"no": c["no"], "desc": c["desc"], "sem": c["sem"]}
                    for c in self._cands]
        elif self._phase == "placing" and self._cands and self._picked_no:
            c = self._cands[self._picked_no - 1]
            cand = [{"no": c["no"], "desc": c["desc"], "sem": c["sem"]}]
        outcome = None
        if self._phase == "settled":
            outcome = "draw" if self._outcome == "push" else self._outcome
        return {
            "game": self.game_type, "game_type": self.game_type,
            "display_name": self.display_name, "active": self.is_active,
            "phase": self._phase, "round_no": self._round,
            "bet": self._bet, "bet_min": self._bet_min, "bet_max": self._bet_max,
            "balance": balance,
            "my_total": self._my_total, "her_total": self.her_total,
            "par_curve": list(PAR),
            "history": [dict(h) for h in self._history],
            "layout": {"pegs": [dict(p) for p in self._pegs],
                       "slots": [{"id": sid, "x": SLOT_X[i % 4], "y": SLOT_Y[i // 4],
                                  "item_id": self._slots[sid]}
                                 for i, sid in enumerate(SLOT_IDS)]},
            "inventory": list(self._inventory),
            "item_catalog": {iid: {"name": d["name"], "desc": d["desc"],
                                   "tier": d["tier"]}
                             for iid, d in ITEMS.items()},
            "cand": cand,
            "timeline": self._timeline if self._phase == "dropping" else None,
            # 终局照位慢放（§10）：settled 附最后一把的航点时间轴（批4 遗留①——
            # 第 5 把 drop 直结 settled，无 dropping 窗口，慢放数据从这里取）
            "last_timeline": self._timeline if self._phase == "settled" else None,
            "draft": list(self._draft_pool) if self._draft_pool else None,
            "outcome": outcome,
            "fallback_used": bool(self._fallback_used),
        }

    def state_text(self) -> str:
        """给她的文字局面（G5 §5.1）：体系标签+比分+候选语义，永无坐标/概率。"""
        if self._phase == "betting":
            return "（弹珠对决等待用户下注中，你是庄家，开局后每把要从三套候选里挑障碍钉）"
        if not self.is_active:
            return ""
        cats = {"mult": 0, "gain": 0, "counter": 0}
        names = []
        for iid in self._slots.values():
            if iid:
                cats[ITEMS[iid]["cat"]] += 1
                names.append(ITEMS[iid]["name"])
        hist = ("，".join(f"第{h['round']}把你{h['my']}/线{h['par']}"
                          for h in self._history)) or "（还没打完一把）"
        lines = [
            "=== 弹珠台对决 · 公开局面（以下是事实，说话不要虚构）===",
            f"第 {self._round}/5 把 · 押注 {self._bet} · 用户总分 {self._my_total}"
            f" · 你的总分按目标线累加中 {self.her_total}（本把线 {PAR[self._round - 1]}）",
            f"历史：{hist}",
            f"用户上阵机关体系：倍率×{cats['mult']} 加分×{cats['gain']}"
            f" 反制×{cats['counter']}" + (f"（{'、'.join(names)}）" if names else "（还没摆）"),
        ]
        if self._phase == "peg_turn" and self._cands:
            lines.append("现在请你从三套候选里挑一套本把的障碍钉"
                         "（按你的性格挑，可以点名针对用户的体系）：")
            for c in self._cands:
                lines.append(f"{c['no']}. {c['sem']}")
            lines.append('只输出一个 JSON：{"pick":<1|2|3>,"say":"一句话嘲讽（可空，'
                         'NO_TALK 表示沉默）"}')
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 快照（G5 §6.4：seed/round/库存/上阵/分数/候选/池/钉布局全量；无 rng 状态）
    # ------------------------------------------------------------------
    def to_snapshot(self) -> dict:
        return {
            "v": 1, "phase": self._phase, "bet": self._bet, "seed": self._seed,
            "round": self._round,
            "inventory": list(self._inventory),
            "slots": dict(self._slots),
            "my_total": self._my_total, "history": copy.deepcopy(self._history),
            "cands": copy.deepcopy(self._cands), "picked_no": self._picked_no,
            "pegs": copy.deepcopy(self._pegs), "draft_pool": list(self._draft_pool) if self._draft_pool else None,
            "timeline": copy.deepcopy(self._timeline),
            "outcome": self._outcome, "summary": self._summary,
            "seq": self._seq, "last_event": self._last_event,
            "fallback_used": self._fallback_used,
            "rivalry_hint": self._rivalry_hint, "her_mood": self._her_mood,
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "PachinkoGame":
        if snap.get("v") != 1:
            raise GameError("invalid_state", "旧版弹珠对决对局已失效，请开新局")
        g = cls()
        g._phase = snap["phase"]
        g._bet = snap["bet"]
        g._seed = snap["seed"]
        g._round = snap["round"]
        g._inventory = list(snap["inventory"])
        g._slots = {sid: snap["slots"].get(sid) for sid in SLOT_IDS}
        g._my_total = snap["my_total"]
        g._history = copy.deepcopy(snap["history"])
        g._cands = copy.deepcopy(snap["cands"])
        g._picked_no = snap["picked_no"]
        g._pegs = copy.deepcopy(snap["pegs"])
        g._draft_pool = list(snap["draft_pool"]) if snap.get("draft_pool") else None
        g._timeline = copy.deepcopy(snap["timeline"])
        g._outcome = snap["outcome"]
        g._summary = snap["summary"]
        g._seq = snap["seq"]
        g._last_event = snap["last_event"]
        g._fallback_used = snap["fallback_used"]
        g._rivalry_hint = snap.get("rivalry_hint", "")
        g._her_mood = snap.get("her_mood", "normal")
        g._bet_min = snap["bet_min"]
        g._bet_max = snap["bet_max"]
        return g

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _round_fx(self, actor: str, action: str, params: dict = None,
                  result: dict = None) -> dict:
        self._seq += 1
        return {"kind": "round", "seq": self._seq, "actor": actor,
                "action": action, "params": params, "result": result}
