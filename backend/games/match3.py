"""消除战斗引擎 v2（G4 详设 §2 双棋盘版，2026-09-07 用户定案）。纯同步零 IO 状态机。

v3.2（2026-09-07 用户定案）：消除判定从「直线」改「正交连通团块」（flood-fill）——
同色宝石 L 形/团块连 ≥3 即整团消除，不再是横竖直线 ≥3；万能 w 贴团/隔位百搭、
诅咒 c 只与 c 成团；特殊档按团块大小（4=炸弹、5+=同色全消）。配套把她的效果
倍率（FOE_FX_MULT）作为强度杠杆调到「势均力敌」（G4 §12 v3.2 验证记录）。

- **双棋盘对弈**：一人一块 8×8，各消各的，消除效果互打——
  你消你棋盘的攻/治/盾/能，效果落在她身上/你身上；她同理（她的攻击打你）。
- 她的行动 = 消她自己的棋盘：引擎从她棋盘算出候选交换（带精确数值），
  她按性格挑编号（LLM 决策权在"挑"，信息压缩在"候选"，永不见 64 格矩阵）。
- 道具 8 种双方通用（自用 4 + 对敌 4）：对敌道具直接作用于对方棋盘/对方消除，
  禁锢锁锁对方格子、戏命骰乱对方效果、混乱雾反弹对方伤害、拆咒锤清自己诅咒反噬投毒者。
- 道具获取走**连击**：单次交换连锁 ≥2 波 → 随机道具（空手时；满手转能量）。
- 全信息公开，无暗牌。棋盘序列化 64 字符行优先串（a/h/s/e/w/c），JSON 安全。
"""
import copy
import random

from .base import BaseGame, GameError, register_game

BOARD = 8
CH = {"atk": "a", "heal": "h", "shield": "s", "energy": "e", "wild": "w", "curse": "c"}
TILE = {v: k for k, v in CH.items()}

# ---- 数值表 v3.2（G4 §3；改动须同步详设/渲染器文案/单测三处）。
# 2026-09-07 400 局蒙特卡洛定案（脚本已迁 archive/patches/_patch_match3_balance.py）。
# 物理：4 种图案密度下，防自消补充使棋盘长期处于"一清就连锁"的临界态，
# 单次交换最优候选仍会冲高——闸门与血池按闸门口径标定，道具常量同步保持占比。
# 目标 中位 5~12 回合、<3 闪电战 0%、>20 回合 0%；两档玩家策略分布见 G4 §12。 ----
YOU_HP, FOE_HP = 250, 460
SHIELD_MAX = 30
ENERGY_MAX = 6
SWAPS_PER_TURN = 2          # 你每回合交换次数（她每回合 1 次行动，G4 v2 节奏定案）
TILE_FX = {"atk": 9, "heal": 10, "shield": 7}
FOE_GATE_MULT = 1.4         # 她的交换闸门倍率（v3.2 强度杠杆）：团块判定下连锁普遍
                            # 打满闸门，乘原始值会被封顶吃掉，必须乘在闸门上
                            # （伤45/治10/盾15 → ×1.4；候选与结算同源，mock 同步）
REFILL_CH = ("a", "h", "s", "e", "w")
REFILL_WEIGHTS = (30, 22, 22, 20, 2)
GROUP4_MULT, GROUP5_MULT = 1.6, 2.4
CHAIN_STEP, CHAIN_CAP = 0.25, 2.0
SWAP_DMG_CAP, SWAP_HEAL_CAP, SWAP_SHIELD_CAP = 45, 10, 15   # 单次交换闸门（大招不受限）
CHAIN_ITEM_PCT = 25         # 达标波次的掉落概率%（与 ≥2 波阈值共同控制 整局 2~4 个）
CURSE_SELF_DMG = 15
HEAL_OVER_STEP, HEAL_OVER_PCT, ATK_BONUS_CAP = 8, 6, 60
RAGE_THRESHOLD, RAGE_MULT = 0.45, 1.3
EVENT_EVERY, ENV_TURNS = 4, 3
RECOLOR_N, CLEAR8_N, STARFALL_N, ECHO_PCT = 6, 8, 4, 50
CHAIN_ITEM_WAVES = 2        # 单次交换连锁 ≥2 波 → 掉道具（v3.1：≥3 波实测名存实亡）
CHAIN_ITEM_ENERGY = 2       # 满手时转化为能量
CURSE_HAMMER_DMG = 16       # 拆咒锤每枚诅咒反噬投毒者
ENEMY_CURSE_N = 4           # 她的诅咒雨投放格数
RAIN_DMG = 30               # 诅咒雨直接伤害（她的无道具保底大招，对冲你 2 交换/回合的行动经济）
MIRROR_PCT = 50             # 混乱雾反弹比例
ITEMS = {"recolor": "换色石", "clear8": "局部清屏", "echo": "回响", "extra": "再动",
         "lock": "禁锢锁", "hammer": "拆咒锤", "dice": "戏命骰", "fog": "混乱雾"}
SELF_ITEMS = ("recolor", "clear8", "echo", "extra")
LOCK_N = 6                  # 禁锢锁格数
ULT_TARGETS = ("a", "h", "s", "e")
_CN = {"atk": "攻", "heal": "治", "shield": "盾", "energy": "能", "wild": "万能",
       "curse": "诅咒"}


def encode_board(board) -> str:
    return "".join("".join(row) for row in board)


def decode_board(s: str) -> list:
    return [list(s[i * BOARD:(i + 1) * BOARD]) for i in range(BOARD)]


_CLUSTER_DIRS = ((0, 1), (0, -1), (1, 0), (-1, 0))
_CLUSTER_COLORS = ("a", "h", "s", "e")


def find_groups(board) -> list:
    """正交连通同色团块 ≥3 整团消除（v3.2 团块判定，flood-fill；G4 §2）。
    - 团块 = 上下左右连通的同色 a/h/s/e，L 形/异形同样算数；团块大小定特殊档
      （4 = 3×3 炸弹、5+ = 该色全消）
    - 万能 w：正交贴住合格团块即计入（3 团+w=4 团→炸弹）；w 的同色邻格 ≥2 时
      与这些邻格自成团（"a w a" 隔位百搭；"a a w" 二连贴 w 由贴团规则覆盖）
    - 诅咒 c 只与 c 成团（互不相认语义保留，w 永不加入诅咒团）"""
    groups = []
    wilds = [(r, c) for r in range(BOARD) for c in range(BOARD) if board[r][c] == "w"]
    seen = [[False] * BOARD for _ in range(BOARD)]
    for sr in range(BOARD):
        for sc in range(BOARD):
            if seen[sr][sc]:
                continue
            t = board[sr][sc]
            seen[sr][sc] = True
            if t not in _CLUSTER_COLORS and t != "c":
                continue                       # w 不自成一团（connector 规则另算）
            stack, cells = [(sr, sc)], []
            while stack:
                cr, cc = stack.pop()
                cells.append((cr, cc))
                for dr, dc in _CLUSTER_DIRS:
                    nr, nc = cr + dr, cc + dc
                    if (0 <= nr < BOARD and 0 <= nc < BOARD and not seen[nr][nc]
                            and board[nr][nc] == t):
                        seen[nr][nc] = True
                        stack.append((nr, nc))
            if t == "c":
                if len(cells) >= 3:
                    groups.append({"type": "c", "cells": sorted(cells)})
                continue
            touch = sorted({(wr, wc) for (wr, wc) in wilds for (cr, cc) in cells
                            if abs(wr - cr) + abs(wc - cc) == 1})
            if len(cells) + len(touch) >= 3:   # ≥3 自立；二连同色+贴 w 凑 3
                groups.append({"type": t, "cells": sorted(cells + touch)})
    # 万能 connector：w 的同色邻格 ≥2 → 与邻格成团（跨格百搭）
    for wr, wc in wilds:
        by_color = {}
        for dr, dc in _CLUSTER_DIRS:
            nr, nc = wr + dr, wc + dc
            if 0 <= nr < BOARD and 0 <= nc < BOARD and board[nr][nc] in _CLUSTER_COLORS:
                by_color.setdefault(board[nr][nc], []).append((nr, nc))
        for t2, cells2 in by_color.items():
            if len(cells2) >= 2:
                groups.append({"type": t2, "cells": sorted([(wr, wc)] + cells2)})
    return groups


def _comp_size(board, r, c, skip=None) -> int:
    """(r,c) 所在同色连通块大小（可跳过一格，供 w 落点检查用）。"""
    t = board[r][c]
    seen = {(r, c)}
    stack = [(r, c)]
    n = 0
    while stack:
        cr, cc = stack.pop()
        n += 1
        for dr, dc in _CLUSTER_DIRS:
            nr, nc = cr + dr, cc + dc
            if (0 <= nr < BOARD and 0 <= nc < BOARD and (nr, nc) not in seen
                    and (nr, nc) != skip and board[nr][nc] == t):
                seen.add((nr, nc))
                stack.append((nr, nc))
    return n


def _cluster_risk(board, r, c, t) -> bool:
    """在 (r,c) 放 t 是否立即成消——团块判定下生成/补充的统一防自消检查
    （直线三连只是特例，L 形/二连贴 w/万能 connector 一并拦住；None 视为空）。
    与 find_groups 的成团途径一一对应，保证"检查通过 ⇒ 盘面无团"。"""
    if t == "w":
        by_color = {}
        for dr, dc in _CLUSTER_DIRS:
            nr, nc = r + dr, c + dc
            if 0 <= nr < BOARD and 0 <= nc < BOARD and board[nr][nc] in _CLUSTER_COLORS:
                by_color.setdefault(board[nr][nc], []).append((nr, nc))
        for t2, cells2 in by_color.items():
            if len(cells2) >= 2:
                return True                    # connector：w 的同色邻 ≥2
            if _comp_size(board, cells2[0][0], cells2[0][1], skip=(r, c)) >= 2:
                return True                    # 二连贴 w（rule：二连同色+贴 w 凑 3）
        return False
    seen = {(r, c)}
    stack = [(r, c)]
    comp = []
    while stack:
        cr, cc = stack.pop()
        comp.append((cr, cc))
        for dr, dc in _CLUSTER_DIRS:
            nr, nc = cr + dr, cc + dc
            if (0 <= nr < BOARD and 0 <= nc < BOARD and (nr, nc) not in seen
                    and board[nr][nc] == t):
                seen.add((nr, nc))
                stack.append((nr, nc))
    if len(comp) >= 3:
        return True
    for wr, wc in [(rr, cc) for rr in range(BOARD) for cc in range(BOARD)
                   if board[rr][cc] == "w"]:
        near = [(cr, cc) for (cr, cc) in comp if abs(wr - cr) + abs(wc - cc) == 1]
        if not near:
            continue
        if len(comp) == 2:
            return True                        # 二连 + 该 w → 凑 3
        for dr, dc in _CLUSTER_DIRS:           # 单格 + w 另有同色邻 → connector
            nr, nc = wr + dr, wc + dc
            if (0 <= nr < BOARD and 0 <= nc < BOARD and (nr, nc) != (r, c)
                    and board[nr][nc] == t):
                return True
    return False


@register_game
class Match3Game(BaseGame):
    game_type = "match3"
    display_name = "消除战斗"
    ai_decision_kind = "match3"

    def __init__(self, seed=None):
        self._rng = random.Random(seed)
        self._phase = "betting"
        self._bet = 0
        self._bet_min = self._bet_max = 0
        self._seq = 0
        self._last_event = "start"
        self._round = 1
        self._turn = "you"
        self._swaps_left = SWAPS_PER_TURN
        self._boards = {"you": [[CH["atk"]] * BOARD for _ in range(BOARD)],
                        "foe": [[CH["atk"]] * BOARD for _ in range(BOARD)]}
        self._locked = {"you": [], "foe": []}       # 各棋盘被锁格（对方禁锢锁）
        self._debuff = {"you": {}, "foe": {}}        # 挂在下次消除上：dice/mirror
        self._st = {"you": {"hp": YOU_HP, "shield": 0, "energy": 0,
                            "atk_bonus": 0, "item": None},
                    "foe": {"hp": FOE_HP, "shield": 0, "energy": 0,
                            "atk_bonus": 0, "item": None, "rage": False}}
        self._env = []
        self._last_resolve = None
        self._last_enemy = None
        self._last_swap_totals = {"you": None, "foe": None}   # 各自 echo 复制对象
        self._foe_cands = None                      # 她的候选（交棒时算好缓存）
        self._outcome = None
        self._summary = ""
        for side in ("you", "foe"):
            self._gen_board(side)

    # ------------------------------------------------------------------
    # 棋盘
    # ------------------------------------------------------------------
    def _pick_refill(self, board, r, c) -> str:
        """补充块：权重随机 + 团块防自消（v3.2：放置后与已就位邻格构成 ≥3 团
        即弃——直线三连只是特例，L 形/二连贴 w 同样会补充瞬间自消，检查收口在
        `_cluster_risk`，与 find_groups 成团途径一一对应）。
        高密度局可能否掉全部 4 种图案 → 30 次后取违例兜底，绝不死循环。"""
        pick = None
        for attempt in range(30):
            t = self._rng.choices(REFILL_CH, weights=REFILL_WEIGHTS)[0]
            if t == "w" and any(t2 == "w" for row in board for t2 in row):
                continue   # 每盘至多 1 枚万能（补充途中可能尚有空洞，不能全盘编码）
            if not _cluster_risk(board, r, c, t):
                return t
            if pick is None:
                pick = (t, 1)
        return pick[0] if pick else "a"

    def _remove_and_refill(self, side: str, cells) -> None:
        board = self._boards[side]
        cs = set(cells)
        missing_by_col = []
        # 1) 先压实全部列的幸存者（重力落底）——两段式的关键：压实完成后
        #    所有幸存者都在最终位置。旧单列流水（压一列补一列）在直线判定下
        #    无害，团块判定下补充检查会读到右列"未压实的 stale 格"，补格
        #    自造团块 → 连锁顶到 20 波封顶（400 局实测随机档玩家胜率 99.8%）。
        for c in range(BOARD):
            col = [board[r][c] for r in range(BOARD) if (r, c) not in cs]
            missing = BOARD - len(col)
            missing_by_col.append(missing)
            for r in range(BOARD):
                board[r][c] = col[r - missing] if r >= missing else None
        # 2) 自左而右、自上而下补新格：检查经 (r,c) 的同色连通——左/上=已填
        #    新格、下=幸存者、右=未填（None），后续补格落位时会再查自己，
        #    归纳保证填完的盘面无团（`_cluster_risk` 与 find_groups 成团途径
        #    一一对应，v3.2 团块判定）。
        for c in range(BOARD):
            for r in range(missing_by_col[c]):
                board[r][c] = self._pick_refill(board, r, c)

    def _is_locked(self, side: str, r: int, c: int) -> bool:
        return r * BOARD + c in self._locked[side]

    def _gen_board(self, side: str) -> None:
        while True:
            b = [[None] * BOARD for _ in range(BOARD)]
            for r in range(BOARD):
                for c in range(BOARD):
                    while True:
                        t = self._rng.choices(("a", "h", "s", "e"),
                                              weights=(30, 22, 22, 20))[0]
                        if _cluster_risk(b, r, c, t):
                            continue
                        b[r][c] = t
                        break
            self._boards[side] = b
            if self._has_move(side):
                return

    def _has_move(self, side: str) -> bool:
        board = self._boards[side]
        for r in range(BOARD):
            for c in range(BOARD):
                if self._is_locked(side, r, c):
                    continue
                for dr, dc in ((0, 1), (1, 0)):
                    r2, c2 = r + dr, c + dc
                    if r2 >= BOARD or c2 >= BOARD or self._is_locked(side, r2, c2):
                        continue
                    board[r][c], board[r2][c2] = board[r2][c2], board[r][c]
                    ok = bool(find_groups(board))
                    board[r][c], board[r2][c2] = board[r2][c2], board[r][c]
                    if ok:
                        return True
        return False

    def _shuffle_board(self, side: str) -> bool:
        board = self._boards[side]
        tiles = [t for row in board for t in row]
        for _ in range(50):
            self._rng.shuffle(tiles)
            self._boards[side] = [tiles[i * BOARD:(i + 1) * BOARD] for i in range(BOARD)]
            if not find_groups(self._boards[side]) and self._has_move(side):
                return True
        return False

    def _ensure_moveable(self, side: str, effects: list) -> None:
        if self._phase != "playing" or self._has_move(side):
            return
        if self._shuffle_board(side):
            effects.append(self._sys(
                f"🌀 {'你' if side == 'you' else '她'}的棋盘无路可走，自动洗牌"))

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    @property
    def phase(self) -> str:
        if self._phase in ("betting", "settled", "abandoned"):
            return self._phase
        return "player_turn" if self._turn == "you" else "dealer_turn"

    @property
    def is_active(self) -> bool:
        return self._phase in ("betting", "playing")

    @property
    def db_bet(self) -> int:
        return self._bet

    def new_round(self, bet_min: int, bet_max: int) -> list:
        self._bet_min, self._bet_max = bet_min, bet_max
        return []

    def place_bet(self, amount: int, balance: int) -> list:
        if self._phase != "betting" or self._bet:
            raise GameError("invalid_state", "现在不是下注的时机")
        if not (self._bet_min <= amount <= self._bet_max):
            raise GameError("invalid_bet", f"下注要在 {self._bet_min}~{self._bet_max} 金币之间")
        if amount > balance:
            raise GameError("insufficient_balance", f"余额不够啦（当前 {balance}）")
        self._bet = amount
        self._phase = "playing"
        self._turn = "you"
        self._swaps_left = SWAPS_PER_TURN
        self._bump("bet")
        return [{"kind": "tx", "type": "game_bet", "amount": -amount,
                 "description": f"消除战斗下注 -{amount}"},
                {"kind": "system",
                 "text": f"⚔️ 消除战斗开局：双棋盘对弈，每回合 {SWAPS_PER_TURN} 次交换，"
                         f"连击 {CHAIN_ITEM_WAVES} 波掉道具，先斩杀对方者胜"},
                {"kind": "comment", "event": "bet"}]

    def abandon(self) -> list:
        if self._phase == "settled":
            raise GameError("invalid_state", "这局已经结束了")
        if self._phase == "abandoned":
            raise GameError("invalid_state", "已经放弃过了")
        self._phase = "abandoned"
        self._bump("abandon")
        # P2：betting 期 bet==0 不走 refund（对照 blackjack.py:212-218 /
        # cardbattle.py:235：无押注时只发 system+comment，_persist 照常标 abandoned）
        fx = []
        if self._bet:
            fx.append({"kind": "refund", "summary": f"消除战斗对局放弃，押注 {self._bet} 已退还",
                       "amount": self._bet,
                       "event_payload": {"game": self.game_type, "refund": self._bet}})
            fx += [{"kind": "system", "text": "对局已放弃，押注已退还"},
                   {"kind": "comment", "event": "abandon"}]
        else:
            # bet==0 无押注可退：不产 refund，文案不得提"退还"。
            fx += [{"kind": "system", "text": "对局已放弃"},
                   {"kind": "comment", "event": "abandon"}]
        return fx

    def _bump(self, event: str) -> None:
        self._seq += 1
        self._last_event = event

    def _fx(self, actor: str, action: str, params=None) -> dict:
        return {"kind": "round", "actor": actor, "action": action,
                "seq": self._seq, "params": params}

    def _sys(self, text: str) -> dict:
        return {"kind": "system", "text": text}

    # ------------------------------------------------------------------
    # 玩家动作
    # ------------------------------------------------------------------
    def act(self, action: str, balance: int, params: dict | None = None) -> list:
        params = params or {}
        if self._phase != "playing":
            raise GameError("invalid_state", "对局不在进行中")
        if self._turn != "you":
            raise GameError("invalid_state", "还没轮到你")
        if action == "swap":
            return self._do_swap("you", params)
        if action == "ult":
            return self._do_ult("you", params)
        raise GameError("unknown_action", f"未知动作 {action}")

    def _validate_swap(self, side: str, params: dict) -> tuple:
        try:
            ra, ca = int(params["a"][0]), int(params["a"][1])
            rb, cb = int(params["b"][0]), int(params["b"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            raise GameError("invalid_swap", "交换坐标格式不对")
        if not all(0 <= v < BOARD for v in (ra, ca, rb, cb)):
            raise GameError("invalid_swap", "坐标超出棋盘")
        if abs(ra - rb) + abs(ca - cb) != 1:
            raise GameError("invalid_swap", "只能交换相邻的两枚图案")
        if self._is_locked(side, ra, ca) or self._is_locked(side, rb, cb):
            raise GameError("invalid_swap", "这两枚被禁锢锁锁住了")
        board = self._boards[side]
        board[ra][ca], board[rb][cb] = board[rb][cb], board[ra][ca]
        if not find_groups(board):
            board[ra][ca], board[rb][cb] = board[rb][cb], board[ra][ca]
            raise GameError("invalid_swap", "这两枚交换消不掉，换一对试试")
        return (ra, ca), (rb, cb)

    def _do_swap(self, side: str, params: dict, record: dict | None = None) -> list:
        """record 非空（她的候选执行）：直接重演候选评估时的完整波次记录，
        不再重新模拟——候选数值 ≡ 实际结算数值（P23①，结构性零漂移）。"""
        if side == "you" and self._swaps_left <= 0:
            raise GameError("invalid_state", "本回合交换次数已用完")
        a, b = self._validate_swap(side, params)
        self._bump("swap")
        effects = [self._fx("user" if side == "you" else "her", "swap",
                            params={"a": list(a), "b": list(b)})]
        effects.append({"kind": "comment", "event": "swap" if side == "you" else "foe_swap"})
        if record is not None:
            # 跳到评估时的终态：棋盘落为模拟终盘，RNG 快进到评估消耗点之后
            self._rng.setstate(record["_rng_after"])
            self._boards[side] = decode_board(record["_board_after"])
            waves = record["_waves"]
            totals = dict(record["totals"])
        else:
            waves, totals = self._run_cascades(side)
        bonus = self._apply_side_totals(side, totals, effects)
        self._last_resolve = {"id": self._seq, "side": side,
                              "swap": {"a": list(a), "b": list(b)}, "ult": None,
                              "waves": waves, "totals": dict(totals, bonus_gain=bonus)}
        self._last_swap_totals[side] = dict(totals)
        effects[0]["params"]["waves"] = len(waves)
        effects[0]["params"]["sum"] = self._sum_text(totals, bonus)
        if self._phase == "playing":
            self._chain_item_drop(side, len(waves), effects)
            self._ensure_moveable(side, effects)
            if side == "you":
                effects += self._after_player_swap()
        return effects

    def _after_player_swap(self) -> list:
        if self._phase != "playing":
            return []
        self._swaps_left -= 1
        if self._swaps_left > 0:
            return [self._sys(f"⏱ 本回合还能交换 {self._swaps_left} 次")]
        self._pass_to_foe()
        return []

    def _pass_to_foe(self) -> None:
        self._turn = "foe"
        self._foe_cands = self._build_foe_candidates()

    # ------------------------------------------------------------------
    # 连锁结算（side 棋盘）
    # ------------------------------------------------------------------
    def _sweep(self, side: str, cells, cell_type: dict, mult: float,
               cell_mult: dict) -> dict:
        fx = {"atk": 0, "heal": 0, "shield": 0, "energy": 0, "curse": 0}
        board = self._boards[side]
        deb = self._debuff[side]
        dice = deb.get("dice")
        for r, c in cells:
            t = board[r][c]
            if t == "c":
                fx["curse"] += 1
                continue
            eff = cell_type.get((r, c)) if t == "w" else TILE[t]
            if eff == "energy":
                fx["energy"] += 1
                continue
            if eff not in TILE_FX:
                eff = "atk"
            v = float(TILE_FX[eff])
            if self._env and self._env[0]["type"] == eff:
                v *= float(self._env[0]["factor"])
            v *= float((cell_mult or {}).get((r, c), 1.0))
            if dice is not None:
                v *= float(dice)
            fx[eff] += int(round(v * mult))
        self._remove_and_refill(side, set(cells))
        return {"cleared": [list(x) for x in sorted(cells)],
                "board_after": encode_board(board),
                "fx": fx, "mult": round(mult, 2)}

    def _run_cascades(self, side: str) -> tuple:
        waves, totals = [], {"dmg": 0, "heal": 0, "shield": 0, "energy": 0, "curse_self": 0}
        wave_no = 0
        while True:
            groups = find_groups(self._boards[side])
            if not groups:
                break
            wave_no += 1
            if wave_no > 20:
                break
            mult = min(1 + CHAIN_STEP * (wave_no - 1), CHAIN_CAP)
            cell_type, cell_mult, bombs, sweeps = {}, {}, [], []
            for g in groups:
                gm = (GROUP4_MULT if len(g["cells"]) == 4
                      else GROUP5_MULT if len(g["cells"]) >= 5 else 1.0)
                for cell in g["cells"]:
                    cell_type.setdefault(cell, g["type"])
                    cell_mult.setdefault(cell, gm)
                if len(g["cells"]) == 4:
                    bombs.append((*g["cells"][2], g["type"], gm))
                elif len(g["cells"]) >= 5:
                    sweeps.append((g["type"], gm))
            for r, c, gt, gm in bombs:
                for dr in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        if 0 <= r + dr < BOARD and 0 <= c + dc < BOARD:
                            cell_type.setdefault((r + dr, c + dc), gt)
                            cell_mult.setdefault((r + dr, c + dc), gm)
            for st, gm in sweeps:
                for r in range(BOARD):
                    for c in range(BOARD):
                        if self._boards[side][r][c] == st:
                            cell_type.setdefault((r, c), st)
                            cell_mult.setdefault((r, c), gm)
            wave = self._sweep(side, sorted(cell_type), cell_type, mult, cell_mult)
            waves.append(wave)
            totals["dmg"] += wave["fx"]["atk"]
            totals["heal"] += wave["fx"]["heal"]
            totals["shield"] += wave["fx"]["shield"]
            totals["energy"] += wave["fx"]["energy"]
            totals["curse_self"] += wave["fx"]["curse"] * CURSE_SELF_DMG
        # 单次交换闸门（v3.1）：连锁仍是严格增益（稳定打满闸门 + 治/盾/能照常累积），
        # 但 4 图案密度下的雪崩极值不再一击终局。大招路径（_seed_clear 等）不受限。
        # v3.2：她的闸门单独放大（FOE_GATE_MULT）——团块判定下连锁普遍打满闸门，
        # 乘原始值会被封顶吃掉；对冲你 2 交换/回合的行动经济（势均力敌定案）。
        gate = FOE_GATE_MULT if side == "foe" else 1.0
        totals["dmg"] = min(totals["dmg"], int(SWAP_DMG_CAP * gate))
        totals["heal"] = min(totals["heal"], int(SWAP_HEAL_CAP * gate))
        totals["shield"] = min(totals["shield"], int(SWAP_SHIELD_CAP * gate))
        return waves, totals

    @staticmethod
    def _sum_text(totals: dict, bonus: int) -> str:
        parts = []
        for k, label in (("dmg", "伤"), ("heal", "治"), ("shield", "盾")):
            if totals[k]:
                parts.append(f"{label}{totals[k]}")
        if totals["energy"]:
            parts.append(f"能+{totals['energy']}")
        if totals["curse_self"]:
            parts.append(f"诅咒反噬{totals['curse_self']}")
        if bonus:
            parts.append(f"攻势+{bonus}")
        return "，".join(parts) if parts else "无效果"

    # ------------------------------------------------------------------
    # 数值落地（side 是消除发起方；效果按方向落）
    # ------------------------------------------------------------------
    def _project_dmg(self, side: str, raw: int) -> int:
        """发起方一次消除的落地伤害（狂暴 ×1.3 + 攻势加成）。
        候选文案与 `_apply_side_totals` 共用本函数，保证播报 ≡ 结算（P23②）。"""
        me = self._st[side]
        dmg = raw
        if dmg > 0:
            if side == "foe" and me["rage"]:
                dmg = int(round(dmg * RAGE_MULT))
            if me["atk_bonus"] > 0:
                dmg += dmg * me["atk_bonus"] // 100
        return dmg

    def _apply_side_totals(self, side: str, totals: dict, effects: list) -> int:
        me, op = self._st[side], self._st["foe" if side == "you" else "you"]
        me_max = YOU_HP if side == "you" else FOE_HP
        if totals["curse_self"]:
            use = min(me["shield"], totals["curse_self"])
            me["shield"] -= use
            me["hp"] -= totals["curse_self"] - use
            effects.append(self._sys(f"☠️ {'你' if side == 'you' else '她'}的诅咒反噬："
                                     f"受到 {totals['curse_self']} 点伤害"))
        if self._phase != "playing":
            return 0
        bonus = 0
        dmg = totals["dmg"]
        if dmg > 0:
            had_bonus = me["atk_bonus"] > 0
            dmg = self._project_dmg(side, dmg)   # 先乘算（内部读 atk_bonus）
            if had_bonus:
                base = (int(round(totals["dmg"] * RAGE_MULT))
                        if (side == "foe" and me["rage"]) else totals["dmg"])
                bonus = dmg - base
                me["atk_bonus"] = 0              # 一次消耗
            # 混乱雾：反弹伤害的一部分给发起者
            mirror = int(self._debuff[side].get("mirror") or 0)
            if dmg > 0:
                use = min(op["shield"], dmg)
                op["shield"] -= use
                op["hp"] -= dmg - use
                effects.append(self._sys(f"⚔️ {'你' if side == 'you' else '她'}造成 {dmg} 伤害"
                                         f"（盾抵 {use}）"))
            if mirror and dmg > 0:
                back = max(1, dmg * mirror // 100)
                m_use = min(me["shield"], back)
                me["shield"] -= m_use
                me["hp"] -= back - m_use
                effects.append(self._sys(f"🌫 混乱雾：{back} 伤害反弹到"
                                         f"{'你' if side == 'you' else '她'}自己身上"))
            totals["dmg"] = dmg
        if totals["heal"] > 0:
            before = me["hp"]
            me["hp"] = min(me_max, before + totals["heal"])
            over = totals["heal"] - (me["hp"] - before)
            if over >= HEAL_OVER_STEP:
                gain = over // HEAL_OVER_STEP * HEAL_OVER_PCT
                me["atk_bonus"] = min(ATK_BONUS_CAP, me["atk_bonus"] + gain)
                effects.append(self._sys(f"💗 {'你' if side == 'you' else '她'}治疗溢出 {over}"
                                         f"：转化为攻势 +{gain}%"))
        if totals["shield"] > 0:
            before = me["shield"]
            me["shield"] = min(SHIELD_MAX, before + totals["shield"])
            over = totals["shield"] - (me["shield"] - before)
            if over > 0:
                me["hp"] = min(me_max, me["hp"] + over)
                effects.append(self._sys(f"🛡 {'你' if side == 'you' else '她'}盾溢出 {over}"
                                         "：转化为生命恢复"))
        if totals["energy"] > 0:
            me["energy"] = min(ENERGY_MAX, me["energy"] + totals["energy"])
        self._debuff[side] = {}     # debuff 消耗于本次消除
        foe_st = self._st["foe"]
        if (self._phase == "playing" and not foe_st["rage"]
                and 0 < foe_st["hp"] < FOE_HP * RAGE_THRESHOLD):
            # 任一方行动把她打进 30% 都立即触发（v3.1：旧版只在她自己行动后检查，晚一拍）
            foe_st["rage"] = True
            self._bump("rage")
            effects.append(self._sys("🔥 她被激怒进入狂暴状态，消除效果提升！"))
            effects.append({"kind": "comment", "event": "rage"})
        if op["hp"] <= 0:
            self._settle("win" if side == "you" else "lose", effects)
        elif me["hp"] <= 0:
            self._settle("lose" if side == "you" else "win", effects)
        return bonus

    def _chain_item_drop(self, side: str, waves: int, effects: list) -> None:
        """连击掉落：单次交换连锁 ≥2 波且 25% 概率 → 随机道具（空手时；满手转能量）。
        v3.1：旧 ≥3 波在防三连补充下 400 局仅 4 次达标，系统名存实亡（P23④）；
        纯 ≥2 波又掉满 20+/局，故叠加概率闸，目标整局双方合计 2~4 个。"""
        if waves < CHAIN_ITEM_WAVES or self._rng.random() >= CHAIN_ITEM_PCT / 100:
            return
        st = self._st[side]
        label = "你" if side == "you" else "她"
        if st["item"] is None:
            st["item"] = self._rng.choice(list(ITEMS))
            effects.append(self._sys(f"🎁 {label}的 {waves} 波连击！获得道具"
                                     f"【{ITEMS[st['item']]}】"))
        else:
            st["energy"] = min(ENERGY_MAX, st["energy"] + CHAIN_ITEM_ENERGY)
            effects.append(self._sys(f"🎁 {label}的 {waves} 波连击！道具已满手，"
                                     f"转化为能量 +{CHAIN_ITEM_ENERGY}"))

    # ------------------------------------------------------------------
    # 能量兑现（双方通用；不占交换次数）
    # ------------------------------------------------------------------
    def _do_ult(self, side: str, params: dict) -> list:
        st = self._st[side]
        if st["energy"] < ENERGY_MAX:
            raise GameError("energy_not_ready", "能量还没攒满（6 点），再消除几个能量图案")
        item = st["item"]
        if item == "recolor":
            target = str(params.get("target") or "a")
            if target not in ULT_TARGETS:
                raise GameError("invalid_item", "换色石只能指定 攻/治/盾/能 四种图案")
        if item == "echo" and not self._last_swap_totals[side]:
            raise GameError("invalid_state", "还没有可复制的交换")
        st["energy"] = 0
        st["item"] = None
        self._bump("ult")
        label = "你" if side == "you" else "她"
        op = "foe" if side == "you" else "you"
        effects = [self._fx("user" if side == "you" else "her", "ult",
                            params={"item": item})]
        effects.append({"kind": "comment", "event": "ult" if side == "you" else "foe_ult"})
        totals = {"dmg": 0, "heal": 0, "shield": 0, "energy": 0, "curse_self": 0}
        waves = []
        if item == "recolor":
            board = self._boards[side]
            cells = [(r, c) for r in range(BOARD) for c in range(BOARD)
                     if board[r][c] != target]
            for r, c in self._rng.sample(cells, min(RECOLOR_N, len(cells))):
                board[r][c] = target
            effects.append(self._sys(f"💎 {label}的换色石发动：随机 6 枚图案变了颜色！"))
        elif item == "clear8":
            cells = [(r, c) for r in range(BOARD) for c in range(BOARD)
                     if not self._is_locked(side, r, c)]
            waves, totals = self._seed_clear(side, self._rng.sample(
                cells, min(CLEAR8_N, len(cells))))
            effects.append(self._sys(f"💥 {label}的局部清屏发动：随机 8 格被清除！"))
        elif item == "echo":
            last = self._last_swap_totals[side]
            totals = {k: (last[k] or 0) * ECHO_PCT // 100 for k in last}
            effects.append(self._sys(f"🔁 {label}的回响发动：上一次交换的效果再现一半！"))
        elif item == "extra":
            if side == "you":
                self._swaps_left += 1
            effects.append(self._sys(f"⏱ {label}的再动发动：本回合额外 +1 次交换！"))
        elif item == "lock":
            op_board = self._boards[op]
            avail = [r * BOARD + c for r in range(BOARD) for c in range(BOARD)
                     if not self._is_locked(op, r, c)]
            self._locked[op] = sorted(self._rng.sample(
                avail, min(LOCK_N, len(avail))))
            effects.append(self._sys(f"🔒 {label}的禁锢锁发动：对方棋盘 {LOCK_N} 格被锁住，"
                                     "下回合动不了！"))
        elif item == "hammer":
            board = self._boards[side]
            curses = [(r, c) for r in range(BOARD) for c in range(BOARD)
                      if board[r][c] == "c"]
            n = len(curses)
            if n:
                board_cells = set(curses)
                for c_ in curses:
                    board[c_[0]][c_[1]] = None
                self._remove_and_refill(side, board_cells)
                totals["dmg"] = n * CURSE_HAMMER_DMG
            else:
                w2, t2 = self._seed_clear(side, self._rng.sample(
                    [(r, c) for r in range(BOARD) for c in range(BOARD)], STARFALL_N))
                waves = w2
                totals = t2
            effects.append(self._sys(f"🔨 {label}的拆咒锤发动："
                                     + (f"{n} 枚诅咒被净化，反噬对方 {totals['dmg']} 伤害！"
                                        if n else "场上无诅咒，转为星陨清除 6 格！")))
        elif item == "dice":
            self._debuff[op]["dice"] = round(self._rng.uniform(0.5, 1.5), 2)
            effects.append(self._sys(f"🎲 {label}的戏命骰发动：对方下次消除效果随机浮动！"))
        elif item == "fog":
            self._debuff[op]["mirror"] = MIRROR_PCT
            effects.append(self._sys(f"🌫 {label}的混乱雾发动：对方下次造成的伤害"
                                     f" {MIRROR_PCT}% 反弹自身！"))
        else:  # 无道具保底：你=星陨；她=诅咒雨（往用户棋盘下毒，G4 v2 定案）
            if side == "foe":
                op_board = self._boards[op]
                avail = [(r, c) for r in range(BOARD) for c in range(BOARD)
                         if op_board[r][c] != "c"]
                curses = [list(x) for x in self._rng.sample(
                    avail, min(ENEMY_CURSE_N, len(avail)))]
                for r, c in curses:
                    op_board[r][c] = "c"
                totals["dmg"] += RAIN_DMG      # v3.1：附带直接伤害，保底大招不再空转
                effects.append(self._sys(f"🌧 {label}的诅咒雨发动：你的棋盘 "
                                         f"{len(curses)} 格被诅咒侵蚀，"
                                         f"还被泼了 {RAIN_DMG} 点冷水！"))
            else:
                cells = [(r, c) for r in range(BOARD) for c in range(BOARD)
                         if not self._is_locked(side, r, c)]
                waves, totals = self._seed_clear(side, self._rng.sample(
                    cells, min(STARFALL_N, len(cells))))
                effects.append(self._sys(f"🌟 {label}的星陨发动：随机 6 格被清除！"))
        if waves or find_groups(self._boards[side]):
            more, add = self._run_cascades(side)
            waves += more
            for k in totals:
                totals[k] += add[k]
        bonus = self._apply_side_totals(side, totals, effects)
        self._last_resolve = {"id": self._seq, "side": side, "swap": None,
                              "ult": item, "waves": waves,
                              "totals": dict(totals, bonus_gain=bonus)}
        effects[0]["params"]["sum"] = self._sum_text(totals, bonus)
        if self._phase == "playing":
            self._ensure_moveable(side, effects)
        return effects

    def _seed_clear(self, side: str, cells) -> tuple:
        board = self._boards[side]
        cell_type = {}
        wave = self._sweep(side, sorted(set(cells)), cell_type, 1.0, {})
        totals = {"dmg": wave["fx"]["atk"], "heal": wave["fx"]["heal"],
                  "shield": wave["fx"]["shield"], "energy": wave["fx"]["energy"],
                  "curse_self": wave["fx"]["curse"] * CURSE_SELF_DMG}
        return [wave], totals

    # ------------------------------------------------------------------
    # 她的决策协议（v2：候选交换编号制）
    # ------------------------------------------------------------------
    def dealer_should_act(self) -> bool:
        return self._phase == "playing" and self._turn == "foe"

    def _eval_swap(self, side: str, a, b) -> dict | None:
        """完整连锁模拟一次交换（试算后回滚棋盘与 rng）。
        返回完整波次记录（waves/board_after/totals/rng 终态）：执行时重演记录而非
        重新模拟，保证多波候选的播报 ≡ 实际结算（P23①；旧 _rng_after 重放方案对
        ≥2 波候选无效——执行重跑消费的是新随机序列）。"""
        board = self._boards[side]
        saved = [row[:] for row in board]          # 交换前的盘（回滚基准）
        board[a[0]][a[1]], board[b[0]][b[1]] = board[b[0]][b[1]], board[a[0]][a[1]]
        if not find_groups(board):
            self._boards[side] = saved
            return None
        rng_before = self._rng.getstate()
        waves, totals = self._run_cascades(side)
        record = {"a": list(a), "b": list(b),
                  "totals": totals, "n_waves": len(waves), "_waves": waves,
                  "_board_after": encode_board(board), "_rng_after": self._rng.getstate()}
        self._boards[side] = saved
        self._rng.setstate(rng_before)
        return record

    def _legal_swaps(self, side: str) -> list:
        """当前合法交换清单（相邻 + 未锁定 + 能成消），含锁定排除。"""
        out = []
        for r in range(BOARD):
            for c in range(BOARD):
                if self._is_locked(side, r, c):
                    continue
                for dr, dc in ((0, 1), (1, 0)):
                    r2, c2 = r + dr, c + dc
                    if r2 >= BOARD or c2 >= BOARD or self._is_locked(side, r2, c2):
                        continue
                    board = self._boards[side]
                    board[r][c], board[r2][c2] = board[r2][c2], board[r][c]
                    ok = bool(find_groups(board))
                    board[r][c], board[r2][c2] = board[r2][c2], board[r][c]
                    if ok:
                        out.append(([r, c], [r2, c2]))
        return out

    def _build_foe_candidates(self) -> list:
        """她的候选：能量满带 ult；交换候选按 攻/治/盾 各取最优 + 1 个随机。"""
        st = self._st["foe"]
        cands = []
        if st["energy"] >= ENERGY_MAX:
            if st["item"]:
                cands.append({"id": "ult", "name": f"兑换 · {ITEMS[st['item']]}",
                              "desc": f"使用道具【{ITEMS[st['item']]}】（不消耗行动机会之外的资源）"})
            else:
                cands.append({"id": "ult", "name": "诅咒雨",
                              "desc": f"往用户的棋盘随机 {ENEMY_CURSE_N} 格落下诅咒"
                                      "（用户消除时会自伤）"})
        scored = []
        for r in range(BOARD):
            for c in range(BOARD):
                if self._is_locked("foe", r, c):
                    continue
                for dr, dc in ((0, 1), (1, 0)):
                    r2, c2 = r + dr, c + dc
                    if r2 >= BOARD or c2 >= BOARD or self._is_locked("foe", r2, c2):
                        continue
                    res = self._eval_swap("foe", (r, c), (r2, c2))
                    if res:
                        scored.append(res)
        if not scored and not self._has_move("foe"):
            # 僵局护栏（P23③）：死局先洗牌再评估，绝发不出非法候选
            self._shuffle_board("foe")
            for sw in self._legal_swaps("foe"):
                res = self._eval_swap("foe", tuple(sw[0]), tuple(sw[1]))
                if res:
                    scored.append(res)
        op = self._st["you"]

        def hp_after(dmg):
            return op["hp"] - (dmg - min(op["shield"], dmg))

        def desc_of(res):
            t = res["totals"]
            parts = []
            if t["dmg"]:
                dmg = self._project_dmg("foe", t["dmg"])
                after = hp_after(dmg)
                tail = "，可能直接击倒用户" if after <= 0 else ""
                parts.append(f"对你 {dmg} 伤害（盾后 HP {op['hp']}→{after}{tail}）")
            if t["heal"]:
                parts.append(f"自己回 {t['heal']}")
            if t["shield"]:
                parts.append(f"自己盾 +{t['shield']}")
            if t["energy"]:
                parts.append(f"能量 +{t['energy']}")
            if t["curse_self"]:
                parts.append(f"诅咒反噬 {t['curse_self']}")
            return f"{res['n_waves']} 波连锁：" + ("，".join(parts) or "无效果")

        if scored:
            def key_of(res, kind):
                v = res["totals"][kind]
                return v if v > 0 else -1
            seen = set()
            for kind in ("dmg", "heal", "shield"):
                best = max(scored, key=lambda r: key_of(r, kind), default=None)
                if best and best["totals"][kind] > 0 and id(best) not in seen:
                    seen.add(id(best))
                    cands.append({**best, "id": "swap",
                                  "name": "交换消除", "desc": desc_of(best)})
            rest = [x for x in scored if id(x) not in seen]
            if rest:
                pick = self._rng.choice(rest)
                if id(pick) not in seen:
                    cands.append({**pick, "id": "swap",
                                  "name": "交换消除", "desc": desc_of(pick)})
        if not any(c["id"] == "swap" for c in cands):
            # 兜底候选从合法交换里随机挑（锁定已排除；P23③）。
            legal = self._legal_swaps("foe")
            if legal:
                a, b = self._rng.choice(legal)
                res = self._eval_swap("foe", tuple(a), tuple(b)) or {
                    "a": a, "b": b, "totals": {"dmg": 0, "heal": 0, "shield": 0,
                                               "energy": 0, "curse_self": 0},
                    "n_waves": 0, "_waves": [], "_board_after":
                    encode_board(self._boards["foe"]), "_rng_after": self._rng.getstate()}
                cands.append({**res, "id": "swap", "name": "交换消除",
                              "desc": "（棋盘僵住，随手一动）"})
            else:
                cands.append({"id": "swap", "a": [0, 0], "b": [0, 1],
                              "name": "交换消除", "desc": "（棋盘僵住，随便动一下）"})
        self._foe_cands = cands
        return cands

    def _pick_key(self, cand) -> tuple:
        return (cand["id"], tuple(cand.get("a") or []), tuple(cand.get("b") or []))

    def _ensure_foe_cands(self) -> list:
        """候选缓存兜底：崩溃恢复后 _foe_cands 为 None 时按当前局面重建。"""
        if self._foe_cands is None:
            self._foe_cands = self._build_foe_candidates()
        return self._foe_cands

    def is_dealer_decision_legal(self, decision: dict) -> bool:
        if not isinstance(decision, dict):
            return False
        cands = self._ensure_foe_cands()
        act = str(decision.get("action") or "")
        if act == "ult":
            return any(c["id"] == "ult" for c in cands)
        if act == "swap":
            pick = decision.get("pick")
            if not isinstance(pick, int) or not (1 <= pick <= len(cands)):
                return False
            return cands[pick - 1]["id"] == "swap"
        return False

    def apply_dealer_decision(self, decision: dict) -> list:
        if self._phase != "playing" or self._turn != "foe":
            raise GameError("invalid_state", "现在不是她的回合")
        cands = self._ensure_foe_cands()
        act = str(decision.get("action") or "")
        if not self.is_dealer_decision_legal(decision):
            raise GameError("invalid_state", "非法决策")
        if act == "ult":
            self._foe_cands = None
            effects = self._do_ult("foe", {})
            self._last_enemy = {"id": "ult", "name": "能量兑换",
                                "desc": (self._last_resolve or {}).get("totals", {}).get("dmg")
                                and f"兑换造成 {self._last_resolve['totals']['dmg']} 伤害"
                                or "兑换了能量大招", "curses": []}
        else:
            cand = cands[decision["pick"] - 1]
            self._foe_cands = None
            # 重演候选评估时的完整波次记录（P23①）：候选数值 ≡ 实际结算数值
            effects = self._do_swap("foe", {"a": cand["a"], "b": cand["b"]},
                                    record=cand if cand.get("_board_after") else None)
            self._last_enemy = {"id": "swap", "name": "交换消除",
                                "desc": (effects[0].get("params") or {}).get("sum", ""),
                                "curses": []}
        effects.append(self._sys(f"🎯 她的行动：【{self._last_enemy['name']}】"
                                 f"{self._last_enemy['desc']}"))
        if self._phase != "playing":
            return effects
        # 她的回合收尾：解锁到期、回合推进、事件
        self._turn = "you"
        self._swaps_left = SWAPS_PER_TURN
        self._locked = {"you": [], "foe": []}
        self._round += 1
        for env in self._env:
            env["turns"] -= 1
        self._env = [e for e in self._env if e["turns"] > 0]
        if (self._round - 1) % EVENT_EVERY == 0:
            effects += self._trigger_event()
        self._ensure_moveable("you", effects)
        self._ensure_moveable("foe", effects)
        return effects

    def dealer_fallback_decision(self) -> dict:
        cands = self._foe_cands or []
        st = self._st["foe"]
        op = self._st["you"]
        # 性格化兜底：能量满优先兑换；你残血必扑杀；否则攻击施压为主、
        # 只在自己残血且你血量健康时才偏防守（v3.1：旧版"残血偏治疗"会把
        # 局面拖成互相回血的磨血泥潭）
        if any(c["id"] == "ult" for c in cands) and self._rng.random() < 0.7:
            return {"action": "ult"}
        swap_ids = [i + 1 for i, c in enumerate(cands) if c["id"] == "swap"]
        if not swap_ids:
            return {"action": "ult"} if any(c["id"] == "ult" for c in cands) \
                else {"action": "swap", "pick": 1}
        if op["hp"] <= YOU_HP * 0.35:
            return {"action": "swap", "pick": swap_ids[0]}    # 扑杀：攻击最优
        if st["hp"] <= FOE_HP * 0.4 and self._rng.random() < 0.25:
            return {"action": "swap", "pick": swap_ids[-1]}   # 残血且你尚健康：少数防守
        return {"action": "swap",
                "pick": swap_ids[0] if self._rng.random() < 0.85
                else self._rng.choice(swap_ids)}

    # ------------------------------------------------------------------
    # 随机事件（v2：环境 / 双盘洗牌 / 恶意诅咒）
    # ------------------------------------------------------------------
    def _trigger_event(self) -> list:
        self._bump("event")
        effects = []
        roll = self._rng.random()
        if roll < 0.45:
            t = self._rng.choice(("atk", "heal", "shield", "energy"))
            factor = 2.0 if self._rng.random() < 0.5 else 0.5
            self._env = [{"type": t, "factor": factor, "turns": ENV_TURNS}]
            effects.append(self._sys(f"🌐 随机事件：{_CN[t]}效果 ×{factor:g}，"
                                     f"持续 {ENV_TURNS} 回合"))
        elif roll < 0.75:
            for side in ("you", "foe"):
                self._shuffle_board(side)
            effects.append(self._sys("🌀 随机事件：两块棋盘都被重新洗牌！"))
        else:
            avail = [(r, c) for r in range(BOARD) for c in range(BOARD)
                     if self._boards["you"][r][c] != "c"]
            for r, c in self._rng.sample(avail, min(2, len(avail))):
                self._boards["you"][r][c] = "c"
            effects.append(self._sys("🌑 随机事件：你的棋盘 2 格被诅咒侵蚀！"))
        effects.append({"kind": "comment", "event": "event"})
        return effects

    # ------------------------------------------------------------------
    # 结算
    # ------------------------------------------------------------------
    def _settle(self, outcome: str, effects: list) -> list:
        self._phase = "settled"
        payout = self._bet * 2 if outcome == "win" else 0
        delta = payout - self._bet
        text = "你赢了" if outcome == "win" else "你输了"
        self._outcome = outcome
        self._summary = f"消除战斗 · {text}，押注{self._bet}，净变动{delta:+d}"
        self._bump("settle")
        effects += [
            {"kind": "settle", "outcome": outcome, "payout": payout,
             "summary": self._summary,
             "tx_type": "game_win" if outcome == "win" else "game_lose",
             "event_payload": {"game": self.game_type, "outcome": outcome,
                               "bet": self._bet, "payout": payout, "delta": delta,
                               "rounds": self._round},
             "system": f"🎮 消除战斗 · {text}：{delta:+d} 金币",
             "memory": {"content": self._summary, "importance": 2.5},
             "comment": {"event": "settle_win_user" if outcome == "win"
                         else "settle_lose_user"},
             "finish": None}]
        return effects

    # ------------------------------------------------------------------
    # 对外状态
    # ------------------------------------------------------------------
    def state_payload(self, balance: int) -> dict:
        def counts(side):
            c = {k: 0 for k in CH}
            for row in self._boards[side]:
                for t in row:
                    c[t] = c.get(t, 0) + 1
            return {v: c.get(k, 0) for k, v in CH.items()}

        you = dict(self._st["you"], hp_max=YOU_HP, shield_max=SHIELD_MAX,
                   energy_max=ENERGY_MAX, swaps_left=self._swaps_left)
        foe = dict(self._st["foe"], hp_max=FOE_HP, shield_max=SHIELD_MAX,
                   energy_max=ENERGY_MAX, swaps_left=1)
        return {
            "game_type": self.game_type, "display_name": self.display_name,
            "active": self.is_active,
            "phase": self.phase, "seq": self._seq, "last_event": self._last_event,
            "round": self._round, "board_size": BOARD,
            "boards": {"you": encode_board(self._boards["you"]),
                       "foe": encode_board(self._boards["foe"])},
            "board_counts": {"you": counts("you"), "foe": counts("foe")},
            "locked": {"you": list(self._locked["you"]), "foe": list(self._locked["foe"])},
            "debuff": {"you": dict(self._debuff["you"]), "foe": dict(self._debuff["foe"])},
            "you": you, "foe": foe, "env": list(self._env),
            "last_resolve": self._last_resolve, "last_enemy": self._last_enemy,
            "result": self._outcome if self._phase == "settled" else None,
            "summary": self._summary,
            "balance": balance, "bet": self._bet,
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    def state_text(self) -> str:
        if self._phase == "betting":
            return "（消除战斗等待用户下注中）"
        if not self.is_active:
            return ""
        y, f = self._st["you"], self._st["foe"]

        def count_str(side, label):
            c = {}
            for row in self._boards[side]:
                for t in row:
                    c[t] = c.get(t, 0) + 1
            lock = f"（禁锢 {len(self._locked[side])} 格）" if self._locked[side] else ""
            return (f"【{label}棋盘】攻{c.get('a', 0)} 治{c.get('h', 0)} "
                    f"盾{c.get('s', 0)} 能{c.get('e', 0)} "
                    f"万能{c.get('w', 0)} 诅咒{c.get('c', 0)}{lock}")

        env = ""
        if self._env:
            e = self._env[0]
            env = f"；环境：{_CN[e['type']]}×{e['factor']:g}（还剩 {e['turns']} 回合）"
        lines = [
            "=== 消除战斗 · 公开局面（以下是事实，说话不要虚构）===",
            f"第 {self._round} 回合，{'轮到你行动（交换你的棋盘）' if self._turn == 'foe' else '用户正在交换（用户的棋盘，不是你的棋盘）'}",
            f"【你】HP {f['hp']}/{FOE_HP} 盾 {f['shield']}/{SHIELD_MAX} 能量 {f['energy']}/{ENERGY_MAX}"
            f" 道具 {ITEMS.get(f['item']) or '无'}" + ("（狂暴中！）" if f["rage"] else ""),
            f"【用户】HP {y['hp']}/{YOU_HP} 盾 {y['shield']}/{SHIELD_MAX} 能量 {y['energy']}/{ENERGY_MAX}"
            f" 道具 {ITEMS.get(y['item']) or '无'} 攻势 +{y['atk_bonus']}%",
            count_str("foe", "你的"), count_str("you", "用户的"), env,
        ]
        if self._turn == "foe":
            lines.append("现在请你决定本回合行动（数值都已算好，按你的性格挑一个，"
                         "结合用户上一手和当前局势给出有针对性的选择）：")
            for i, c in enumerate(self._ensure_foe_cands()):
                if c["id"] == "ult":
                    lines.append(f"{i + 1}. 兑换（{c['desc']}）→ 回 {{\"action\":\"ult\"}}")
                else:
                    lines.append(f"{i + 1}. 交换 {c['a']}↔{c['b']}：{c['desc']}"
                                 f" → 回 {{\"action\":\"swap\",\"pick\":{i + 1}}}")
            lines.append('只输出一个 JSON：{"action":"swap","pick":<编号>,"comment":"一句话（可空）"}'
                         ' 或 {"action":"ult","comment":"…"}')
        elif self._last_enemy:
            lines.append(f"（她上一手：【{self._last_enemy['name']}】{self._last_enemy['desc']}）")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 快照
    # ------------------------------------------------------------------
    def to_snapshot(self) -> dict:
        # 深拷贝：_locked/_debuff/_st/_env/last_* 均为嵌套 list/dict，
        # 原地变更（换血/锁格/道具）会污染快照；boards 已编码为不可变串。
        return {
            "v": 2, "phase": self._phase, "bet": self._bet, "seq": self._seq,
            "last_event": self._last_event, "round": self._round,
            "turn": self._turn, "swaps_left": self._swaps_left,
            "boards": {k: encode_board(v) for k, v in self._boards.items()},
            "locked": copy.deepcopy(self._locked), "debuff": copy.deepcopy(self._debuff),
            "st": copy.deepcopy(self._st),
            "env": copy.deepcopy(self._env),
            "last_resolve": copy.deepcopy(self._last_resolve),
            "last_enemy": copy.deepcopy(self._last_enemy),
            "last_swap_totals": copy.deepcopy(self._last_swap_totals),
            "outcome": self._outcome, "summary": self._summary,
            "rng": copy.deepcopy(list(self._rng.getstate())),
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "Match3Game":
        if snap.get("v") != 2:
            raise GameError("invalid_state", "旧版消除战斗对局已失效，请开新局")
        g = cls()
        g._phase = snap["phase"]
        g._bet = snap["bet"]
        g._seq = snap["seq"]
        g._last_event = snap["last_event"]
        g._round = snap["round"]
        g._turn = snap["turn"]
        g._swaps_left = snap["swaps_left"]
        g._boards = {k: decode_board(v) for k, v in snap["boards"].items()}
        g._locked = copy.deepcopy({k: list(v) for k, v in snap["locked"].items()})
        g._debuff = copy.deepcopy(snap["debuff"])
        g._st = copy.deepcopy(snap["st"])
        g._env = copy.deepcopy(snap["env"])
        g._last_resolve = copy.deepcopy(snap["last_resolve"])
        g._last_enemy = copy.deepcopy(snap["last_enemy"])
        g._last_swap_totals = copy.deepcopy(snap["last_swap_totals"])
        g._outcome = snap["outcome"]
        g._summary = snap["summary"]
        try:
            ver, st_, gauss = snap["rng"]   # JSON 往返后内层变 list，C 层要求 tuple
            g._rng.setstate((int(ver), tuple(int(x) for x in st_), gauss))
        except (ValueError, TypeError):
            pass
        g._bet_min = snap["bet_min"]
        g._bet_max = snap["bet_max"]
        return g
