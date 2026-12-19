"""21点引擎（需求 6.5 / G 详设 §2.1-2.3）：纯规则状态机，零 IO。

设计基线（D0）：无限副牌堆；庄家 hard-17 停、soft-17 默认打（可配）；
黑杰克 1.5 倍；双倍仅首两张；平局/互爆退注；放弃=退款。

引擎只产出效果清单（见 base.py 词表），落库/推送/台词由 service 统一处理——
本模块可在无数据库、无网络的情况下独立单测（tests/test_games.py）。
"""
from .base import BaseGame, GameError, register_game
from . import rules
import copy

# 结算：outcome → 文案（系统消息用）
_OUTCOME_TEXT = {
    "player_blackjack": "黑杰克！1.5 倍赔付",
    "win": "你赢了",
    "dealer_bust": "庄家爆牌，你赢了",
    "push": "平局，押注退还",
    "player_bust": "你爆牌了",
    "dealer_blackjack": "庄家黑杰克",
    "lose": "你输了",
}

# 结算流水类型
_TX_BY_OUTCOME = {
    "player_blackjack": "game_blackjack",
    "win": "game_win",
    "dealer_bust": "game_win",
    "push": "game_push",
}

# 终局 → 她的台词事件名（commentary.py 的 key）
_SETTLE_COMMENT = {
    "player_bust": "player_bust",
    "dealer_bust": "settle_win_user",
    "win": "settle_win_user",
    "push": "settle_push",
    "player_blackjack": "settle_blackjack_user",
    "dealer_blackjack": "dealer_blackjack",
    "lose": "settle_lose_user",
}


@register_game
class BlackjackGame(BaseGame):
    game_type = "blackjack"
    display_name = "21点"

    def __init__(self, soft17_hits: bool = True):
        self._soft17_hits = soft17_hits
        self._phase = "betting"
        self._bet = 0
        self._player: list = []
        self._dealer: list = []
        self._double_used = False
        self._outcome = None
        self._round_seq = 0
        self._last_event = "start"  # 渲染快照增量动画依据（G 详设 §2.10）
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
        self._player = []
        self._dealer = []
        self._double_used = False
        self._outcome = None
        self._last_event = "start"
        self._bet_min, self._bet_max = bet_min, bet_max
        return []

    def place_bet(self, amount: int, balance: int) -> list[dict]:
        if self._phase != "betting" or self._bet:
            raise GameError("invalid_state", "现在不是下注的时机")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise GameError("invalid_bet", f"下注金额无效（{self._bet_min}~{self._bet_max}）")
        if isinstance(amount, float):
            if amount != amount or amount in (float("inf"), float("-inf")) or not amount.is_integer():
                raise GameError("invalid_bet", "下注金额要是整数")
            amount = int(amount)
        try:
            amount = int(amount)
        except (TypeError, ValueError, OverflowError):
            raise GameError("invalid_bet", f"下注金额无效（{self._bet_min}~{self._bet_max}）")
        if not (self._bet_min <= amount <= self._bet_max):
            raise GameError("invalid_bet", f"下注要在 {self._bet_min}~{self._bet_max} 金币之间")
        if amount > balance:
            raise GameError("insufficient_balance", f"余额不够啦（当前 {balance}，最多押 {balance}）")

        self._bet = amount
        self._player = [rules.draw_card(), rules.draw_card()]
        self._dealer = [rules.draw_card(), rules.draw_card()]
        self._phase = "player_turn"
        self._last_event = "deal"
        effects = [
            self._round_fx("user", "deal", result={"player": self._player, "dealer": self._dealer}),
            {"kind": "tx", "type": "game_bet", "amount": -amount, "description": "21点下注"},
            {"kind": "system", "text": f"🎮 21点开局，押注 {amount} 金币"},
        ]
        p_bj = rules.is_blackjack(self._player)
        d_bj = rules.is_blackjack(self._dealer)
        if p_bj or d_bj:
            outcome = ("push" if p_bj and d_bj
                       else "player_blackjack" if p_bj else "dealer_blackjack")
            effects += self._settle_effects(outcome)
        else:
            effects.append({"kind": "comment", "event": "start"})
        return effects

    def act(self, action: str, balance: int, params: dict | None = None) -> list[dict]:
        """params 为 G2 §4 泛化新增（卡战用），21点 忽略。"""
        if self._phase != "player_turn":
            raise GameError("invalid_state", "现在不是可以这么做的时机")
        err = rules.validate_action("player_turn", action, self._player, self._double_used)
        if err == "double_unavailable":
            raise GameError("double_unavailable", "只有首两张才能双倍")
        if err:
            raise GameError(err, "当前不能进行这个操作")

        if action == rules.ACTIONS_HIT:
            self._player.append(rules.draw_card())
            self._last_event = "hit"
            effects = [self._round_fx("user", "hit", result={"hand": self._player})]
            if rules.evaluate(self._player)["total"] > 21:
                effects += self._settle_effects("player_bust")
            else:
                effects.append({"kind": "comment", "event": "hit"})
            return effects

        if action == rules.ACTIONS_DOUBLE:
            extra = self._bet
            if extra > balance:
                raise GameError("insufficient_balance", "余额不够双倍啦")
            self._double_used = True
            self._bet = extra * 2
            self._player.append(rules.draw_card())
            self._last_event = "double"
            effects = [
                self._round_fx("user", "double", params={"bet": self._bet},
                               result={"hand": self._player}),
                {"kind": "tx", "type": "game_bet", "amount": -extra,
                 "description": "21点双倍下注"},
                {"kind": "system", "text": f"🎮 双倍！押注升到 {self._bet} 金币"},
            ]
            if rules.evaluate(self._player)["total"] > 21:
                effects += self._settle_effects("player_bust")
            else:
                self._phase = "dealer_turn"  # 双倍后只拿一张，直接进庄家回合
                # B3 台词接线（G 详设 §2.4 触发点表：玩家 hit/stand/double 每动作
                # 1 次）：双倍吐槽；爆牌路径让位结算台词（service._process 取
                # effects 里最后一条台词源，每动作至多说一句，天然节流）
                effects.append({"kind": "comment", "event": "double"})
            return effects

        # stand：转入庄家回合。要不要牌由"她"决定（AI 策略，公开牌面+性格；
        # 超时/非法 → 规则兜底），由 service 的庄家循环驱动，本方法不擅自结算。
        self._phase = "dealer_turn"
        self._last_event = "stand"
        # B3 台词接线（§2.4 同上）：停牌吐槽。她的回合若当场结算（比点/庄爆），
        # service 的 loop_comment or comment 既有优先级让结算语占话筒
        return [self._round_fx("user", "stand"),
                {"kind": "comment", "event": "stand"}]

    def rule_says_hit(self) -> bool:
        """基本策略兜底：AI 决策超时/非法/缺席时，庄家按规则要/停。"""
        if self._phase != "dealer_turn":
            return False
        return rules.dealer_should_hit(self._dealer, self._soft17_hits)

    def dealer_stand(self) -> list[dict]:
        """庄家选择停牌（她的决定或规则兜底）：立即比点结算。"""
        if self._phase != "dealer_turn":
            return []
        self._last_event = "dealer_stand"
        effects = [self._round_fx("dealer", "dealer_stand")]
        p_ev = rules.evaluate(self._player)
        d_ev = rules.evaluate(self._dealer)
        return effects + self._settle_effects(rules.compare(p_ev, d_ev))

    def dealer_should_act(self) -> bool:
        return self._phase == "dealer_turn"

    def dealer_draw(self) -> list[dict]:
        """庄家要一张牌（她的决定）。抽完只做爆牌结算——要不要继续由她决定
        （庄家循环每张都重新问一次），规则引擎只做兜底，不替她拿主意。"""
        if self._phase != "dealer_turn":
            return []
        self._dealer.append(rules.draw_card())
        self._last_event = "dealer_hit"
        effects = [self._round_fx("dealer", "dealer_draw", result={"hand": self._dealer})]
        if rules.evaluate(self._dealer)["total"] > 21:
            effects += self._settle_effects("dealer_bust")
        return effects

    def abandon(self) -> list[dict]:
        if not self.is_active:
            raise GameError("invalid_state", "这一局已经结束了")
        self._phase = "abandoned"
        self._last_event = "refund"
        effects = [self._round_fx("user", "abandon")]
        if self._bet:
            effects.append({
                "kind": "refund", "amount": self._bet,
                "summary": "21点中途放弃，退还押注",
                "event_payload": {"game": self.game_type, "refund": self._bet},
                "system": f"🎮 对局已放弃，退还押注 {self._bet} 金币",
            })
        effects.append({"kind": "comment", "event": "abandon"})
        return effects

    # ------------------------------------------------------------------
    # 结算效果（终态守卫在 economy.settle 的事务里，引擎只产意图）
    # ------------------------------------------------------------------
    def _payout_of(self, outcome: str) -> int:
        if outcome == "player_blackjack":
            return self._bet + round(self._bet * 1.5)
        if outcome in ("win", "dealer_bust"):
            return self._bet * 2
        if outcome == "push":
            return self._bet
        return 0  # lose / player_bust / dealer_blackjack

    def _settle_effects(self, outcome: str) -> list[dict]:
        self._phase = "settled"
        self._outcome = outcome
        self._last_event = "settle"
        payout = self._payout_of(outcome)
        delta = payout - self._bet
        summary = (f"她 vs 你 · {self.display_name} · {_OUTCOME_TEXT[outcome]}，"
                   f"押注{self._bet}，净变动{delta:+d}")
        return [
            self._round_fx("system", "settle",
                           result={"outcome": outcome, "payout": payout}),
            {"kind": "settle", "outcome": outcome, "payout": payout,
             "summary": summary,
             "event_payload": {"game": self.game_type, "outcome": outcome,
                               "bet": self._bet, "payout": payout, "delta": delta},
             "tx_type": _TX_BY_OUTCOME.get(outcome, "game_lose"),
             "system": f"🎮 {_OUTCOME_TEXT[outcome]}："
                       f"{'+' if delta > 0 else ''}{delta if delta != 0 else 0} 金币",
             # 记忆只收"结果级"事件（需求 6.9）：每手牌局不入记忆
             "memory": {"content": summary, "importance": 2.5},
             "comment": {"event": _SETTLE_COMMENT[outcome]},
        }]

    # ------------------------------------------------------------------
    # 状态对外
    # ------------------------------------------------------------------
    def state_payload(self, balance: int) -> dict:
        """渲染快照契约 v1（G 详设 §2.10，字段冻结）。

        信息公平：暗牌未揭示时 dealer_hand 里它只是 {'hidden': True}，
        真实点数花色物理不出后端（T25 断言）。
        """
        p_ev = rules.evaluate(self._player)
        hide = self._phase == "player_turn" and len(self._dealer) >= 2
        dealer_visible = self._dealer[:1] if hide else self._dealer
        d_ev = rules.evaluate(dealer_visible) if dealer_visible else {"total": 0, "soft": False}
        payload = {
            "active": self.is_active,
            "game_type": self.game_type,
            "phase": self._phase,
            "bet": self._bet,
            "balance": balance,
            "bet_min": self._bet_min,
            "bet_max": self._bet_max,
            "player_hand": rules.hand_payload(self._player),
            "dealer_hand": rules.hand_payload(self._dealer, hide_second=hide),
            "dealer_visible_total": d_ev["total"] if dealer_visible else None,
            "player_total": p_ev["total"],
            "player_soft": p_ev["soft"],
            "double_used": self._double_used,
            "can_double": (rules.can_double(self._player, self._double_used)
                           and self._phase == "player_turn" and balance >= self._bet),
            "result": self._outcome if self._phase == "settled" else None,
            "result_info": None,
            "round_seq": self._round_seq,
            "last_event": self._last_event,
        }
        if self._phase == "settled":
            payout = self._payout_of(self._outcome)
            payload["result_info"] = {"payout": payout, "delta": payout - self._bet,
                                      "balance": balance}
        return payload

    def state_text(self, viewer: str = "table") -> str:
        """给 AI 看的文字牌面 = **公开信息**（玩家视角的牌桌），零提示词约束：

        她拿到的就是桌面上所有人都看得到的东西——亮牌前她自己的暗牌根本
        不在其中，物理上无料可剧透，不需要"别剧透/别主动提"之类的指令。
        庄家回合开始牌全亮（本来就公开）。无对局返回空串。
        """
        if self._phase == "betting":
            return f"（{self.display_name}对局等待用户下注中，你是庄家）"
        if not self.is_active:
            return ""
        hide = self._phase == "player_turn"
        dealer_txt = rules.hand_text(self._dealer, hide_second=hide)
        return (f"{self.display_name}对局进行中（你是庄家，押注{self._bet}）。"
                f"用户的手牌：{rules.hand_text(self._player)}；"
                f"你的牌：{dealer_txt}。当前阶段：{self._phase}")

    # ------------------------------------------------------------------
    # 快照（崩溃恢复）
    # ------------------------------------------------------------------
    def to_snapshot(self) -> dict:
        # 深拷贝：_player/_dealer 是原地 append 的 list，浅拷贝会与引擎共享
        # 引用，快照即被后续 hit 污染，回滚失效。
        return {
            "phase": self._phase, "bet": self._bet,
            "player": copy.deepcopy(self._player), "dealer": copy.deepcopy(self._dealer),
            "double_used": self._double_used, "outcome": self._outcome,
            "round_seq": self._round_seq, "last_event": self._last_event,
            "soft17_hits": self._soft17_hits,
            "bet_min": self._bet_min, "bet_max": self._bet_max,
        }

    @classmethod
    def from_snapshot(cls, snap: dict) -> "BlackjackGame":
        g = cls(soft17_hits=snap.get("soft17_hits", True))
        g._phase = snap["phase"]
        g._bet = snap["bet"]
        g._player = copy.deepcopy(snap["player"])
        g._dealer = copy.deepcopy(snap["dealer"])
        g._double_used = snap["double_used"]
        g._outcome = snap.get("outcome")
        g._round_seq = snap.get("round_seq", 0)
        g._last_event = snap.get("last_event", "start")
        g._bet_min = snap.get("bet_min", 10)
        g._bet_max = snap.get("bet_max", 1000)
        return g

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _round_fx(self, actor: str, action: str, params: dict = None,
                  result: dict = None) -> dict:
        """审计效果，带自增序号（UNIQUE(game_session_id, seq) 防双写）。"""
        self._round_seq += 1
        return {"kind": "round", "seq": self._round_seq, "actor": actor,
                "action": action,
                "params": params, "result": result}
