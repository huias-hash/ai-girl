"""21点纯规则引擎（需求 6.5 / G 详设 §2.1-2.3）。

设计基线（G 详设 D0）：
- 无限副牌堆：每张独立随机，规避深洗牌概率漂移；规则判定只读 evaluate(hand)。
- Ace 软/硬计分：能取 11 不爆则取（soft），否则全按 1。
- 庄家策略：hard≥17 停；soft-17 默认继续要牌（可配 dealer_soft17_hits）。
- 无 split；double 仅首两张。

本模块零 IO，全部为纯函数/独立对象，便于单元测试覆盖特殊分支。
"""
import random
import secrets

SUITS = ["♠", "♥", "♣", "♦"]
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]

# 动作枚举（validate_action 的唯一权威来源）
ACTIONS_HIT = "hit"
ACTIONS_STAND = "stand"
ACTIONS_DOUBLE = "double"


def draw_card() -> str:
    """无限副：直接随机一张，形如 'A♠'。用 secrets 保证线程安全与熵。"""
    return f"{secrets.choice(RANKS)}{secrets.choice(SUITS)}"


def card_value(card: str) -> int:
    rank = card[:-1]
    if rank == "A":
        return 11  # 先按 11 计，evaluate 里统一降级
    if rank in ("J", "Q", "K", "10"):
        return 10
    return int(rank)


def evaluate(hand: list) -> dict:
    """返回 {'total': 点数, 'soft': 是否软牌}。每次现算不缓存，杜绝脏状态。"""
    total = sum(card_value(c) for c in hand)
    aces = sum(1 for c in hand if c.startswith("A"))
    soft = False
    while total > 21 and aces > 0:
        total -= 10  # 一张 A 从 11 降为 1
        aces -= 1
    if aces > 0:  # 仍有 A 按 11 计 → 软牌
        soft = True
    return {"total": total, "soft": soft}


def is_blackjack(hand: list) -> bool:
    """首两张 21（A + 10/J/Q/K）。"""
    return len(hand) == 2 and evaluate(hand)["total"] == 21


def can_double(hand: list, double_used: bool) -> bool:
    return len(hand) == 2 and not double_used


def dealer_should_hit(hand: list, soft17_hits: bool = True) -> bool:
    """庄家策略：hard≥17 停；soft-17 由配置决定（默认打）。"""
    ev = evaluate(hand)
    if ev["total"] < 17:
        return True
    if ev["total"] == 17 and ev["soft"] and soft17_hits:
        return True
    return False


def hand_text(hand: list, hide_second: bool = False) -> str:
    """给 AI/前端看的文字牌面。庄家首回合可遮第二张。"""
    if hide_second and len(hand) >= 2:
        shown = [hand[0], "🂠"]
    else:
        shown = hand
    ev = evaluate(hand)
    return f"{' '.join(shown)}（{ev['total']}点{'软' if ev['soft'] else ''}）"


def card_payload(card: str) -> dict:
    """结构化牌面（G 详设 §2.10 渲染快照契约）：{'rank','suit'}。

    前端渲染唯一依据是结构化对象，不是拼好的文字串（06 6.3 可视化硬要求）。
    """
    return {"rank": card[:-1], "suit": card[-1]}


def hand_payload(hand: list, hide_second: bool = False) -> list:
    """手牌 → 渲染快照。hide_second 时第二张以 {'hidden': True} 表示，
    绝不携带真实点数花色（信息公平：暗牌数据物理不出后端，有单测断言）。"""
    out = [card_payload(c) for c in hand]
    if hide_second and len(out) >= 2:
        out[1] = {"hidden": True}
    return out


def compare(player_ev: dict, dealer_ev: dict) -> str:
    """双方均未爆时比点。返回 win|lose|push（不含 blackjack/爆牌特判）。"""
    if player_ev["total"] > dealer_ev["total"]:
        return "win"
    if player_ev["total"] < dealer_ev["total"]:
        return "lose"
    return "push"


def validate_action(state: str, action: str, hand: list, double_used: bool) -> str:
    """单一权威的合法性校验。返回 None=合法，否则为拒绝原因码。

    state ∈ betting|player_turn|dealer_turn|settled（与 game_sessions.status 对应）
    """
    if state != "player_turn":
        return "invalid_state"
    if action == ACTIONS_HIT or action == ACTIONS_STAND:
        return None
    if action == ACTIONS_DOUBLE:
        if not can_double(hand, double_used):
            return "double_unavailable"
        return None
    return "unknown_action"


def shuffle_refer() -> list:
    """reseed 模式占位：无限副模式下不使用（MVP 默认 infinite）。"""
    deck = [f"{r}{s}" for r in RANKS for s in SUITS]
    random.shuffle(deck)
    return deck
