"""21点 + 卡牌战斗单元测试：纯引擎（零 IO）+ GameService 编排（临时库）。

运行：python tests/test_games.py
覆盖：21点（点数/软硬/黑杰克/庄家策略/动作合法性/下注校验/结算幂等/放弃退款/崩溃恢复）
     + 卡战（G2 详设 §10 测试矩阵 C1~C14：能量/攻击公式/技能 RNG/命运轮/
       决策协议/修复阶梯（含批2 传输型异常分支：跳 L1 直走 L2 原样重发）/
       快照契约/信息公平/幂等结算）
     + 批A（2026-10-01）：结算事件情绪标签三态映射（赢开心/输伤心/平与放弃平静）。
     + A6（2026-10-04）：放弃局台词场景串去 21点 偏置（engine 不在场按 abandon
       请求 game 字段映射中文名，取不到落中性兜底，绝不蹦做庄话术）。
     + B2（2026-10-04）：决策随口话直推上屏（comment 是自由文本，经 _spawn_say
       直推通道原文落库+game_comment 广播，不经事件名查询零二次 LLM；
       引擎 effects 台词事件链 settle 等保持走 _spawn_comment/get_comment 原样）。
     + B3（2026-10-04）：台词触发点接线——21点 stand/double、卡战 deal/play/
       skill/discard 六事件进引擎 effects（死词表复活），service._process 消费
       +_spawn_comment 推送链打通；每动作至多一句（结算/交棒边界命运轮天然压过）。
"""
import asyncio
import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from games import rules                       # noqa: E402
from games.base import GameError, create_game  # noqa: E402
from games.blackjack import BlackjackGame     # noqa: E402
from games.service import GameService, _settle_emotion  # noqa: E402
from economy import Economy                   # noqa: E402
from store import Store                       # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                           # noqa: E402
import config as config_module                # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class _FakePersona:
    def get(self):
        return {"name": "小樱", "personality": "活泼", "speaking_style": "口语"}


# ----------------------------------------------------------------------
# 1. 纯规则（点数/策略/校验）
# ----------------------------------------------------------------------
def test_rules():
    print("[rules]")
    check("A+K = 21 软(黑杰克)",
          rules.evaluate(["A♠", "K♥"]) == {"total": 21, "soft": True}
          and rules.is_blackjack(["A♠", "K♥"]))
    check("A降级 A+6+10=17 硬", rules.evaluate(["A♠", "6♥", "10♦"]) == {"total": 17, "soft": False})
    check("双A+9 = 21 软", rules.evaluate(["A♠", "A♥", "9♦"]) == {"total": 21, "soft": True})
    check("四A = 14 软（一张A按11计不爆）", rules.evaluate(["A♠", "A♥", "A♦", "A♣"]) == {"total": 14, "soft": True})
    check("10+9+5=24 爆", rules.evaluate(["10♠", "9♥", "5♦"])["total"] == 24)
    check("庄家 hard16 要牌", rules.dealer_should_hit(["10♠", "6♥"]))
    check("庄家 hard17 停", not rules.dealer_should_hit(["10♠", "7♥"]))
    check("庄家 soft17 默认要牌", rules.dealer_should_hit(["A♠", "6♥"], soft17_hits=True))
    check("庄家 soft17 可配停", not rules.dealer_should_hit(["A♠", "6♥"], soft17_hits=False))
    check("player_turn 允许 hit", rules.validate_action("player_turn", "hit", ["A♠"], False) is None)
    check("betting 阶段拒绝 hit", rules.validate_action("betting", "hit", [], False) == "invalid_state")
    check("settled 拒绝一切", rules.validate_action("settled", "stand", ["A♠"], False) == "invalid_state")
    check("首两张可双倍", rules.validate_action("player_turn", "double", ["A♠", "K♥"], False) is None)
    check("三张拒双倍", rules.validate_action("player_turn", "double", ["A♠", "K♥", "2♦"], False) == "double_unavailable")
    check("未知动作拒绝", rules.validate_action("player_turn", "split", ["A♠"], False) == "unknown_action")
    check("比点 win/push/lose",
          rules.compare({"total": 20}, {"total": 19}) == "win"
          and rules.compare({"total": 18}, {"total": 18}) == "push"
          and rules.compare({"total": 18}, {"total": 20}) == "lose")
    check("无限副发牌多样性", len({rules.draw_card() for _ in range(500)}) > 30)


# ----------------------------------------------------------------------
# 2. 纯引擎（零 IO，确定性手牌）
# ----------------------------------------------------------------------
def _patch_cards(deck):
    it = iter(deck)
    rules.draw_card = lambda: next(it)


def _restore_cards():
    rules.draw_card = _orig_draw


_orig_draw = rules.draw_card


def test_engine():
    print("[engine]")
    g = BlackjackGame()
    g.new_round(10, 1000)
    check("新局=下注阶段", g.phase == "betting" and g.is_active)

    _patch_cards(["A♠", "K♥", "10♦", "9♥"])  # 玩家 BJ；庄 19
    try:
        fx = g.place_bet(100, balance=1000)
    finally:
        _restore_cards()
    kinds = [e["kind"] for e in fx]
    check("下注产出 tx/round/system 效果", {"tx", "round", "system"} <= set(kinds))
    check("起手黑杰克直接结算", g.phase == "settled" and g.state_payload(900)["result"] == "player_blackjack")
    check("结算 last_event=settle", g.state_payload(900)["last_event"] == "settle")
    settle_fx = next(e for e in fx if e["kind"] == "settle")
    check("黑杰克赔付 2.5 倍", settle_fx["payout"] == 250)
    check("结算台词事件=黑杰克", settle_fx["comment"]["event"] == "settle_blackjack_user")
    check("黑杰克 tx_type 合法", settle_fx["tx_type"] == "game_blackjack"
          and settle_fx["tx_type"] in ("game_win", "game_lose", "game_push", "game_blackjack"))

    # 玩家爆
    g2 = BlackjackGame()
    g2.new_round(10, 1000)
    _patch_cards(["10♠", "9♥", "10♦", "9♥", "5♣"])
    try:
        g2.place_bet(50, 1000)
        fx = g2.act("hit", 950)
    finally:
        _restore_cards()
    check("爆牌即时结算输", g2.phase == "settled" and g2.state_payload(950)["result"] == "player_bust")
    check("输局 payout=0", next(e for e in fx if e["kind"] == "settle")["payout"] == 0)
    check("输局 tx_type 合法", next(e for e in fx if e["kind"] == "settle")["tx_type"] == "game_lose")

    # stand → 庄家回合 → 强制庄爆
    g3 = BlackjackGame()
    g3.new_round(10, 1000)
    _patch_cards(["10♠", "K♥", "10♦", "6♥", "K♣"])
    try:
        g3.place_bet(50, 1000)
        fx = g3.act("stand", 950)
        check("stand 转入庄家回合", g3.phase == "dealer_turn" and g3.dealer_should_act())
        fx2 = g3.dealer_draw()  # 庄 16 → 26 爆
    finally:
        _restore_cards()
    check("庄爆结算玩家赢", g3.phase == "settled" and g3.state_payload(950)["result"] == "dealer_bust")
    check("赢局回水 2 倍", next(e for e in fx2 if e["kind"] == "settle")["payout"] == 100)
    check("赢局 tx_type 合法", next(e for e in fx2 if e["kind"] == "settle")["tx_type"] == "game_win")
    check("庄家抽牌有审计效果", any(e["kind"] == "round" and e["actor"] == "dealer" for e in fx2))

    # 停牌 → 庄家回合；要不要牌由"她"决定：dealer_stand 立即比点（她的决定）
    g10 = BlackjackGame()
    g10.new_round(10, 1000)
    _patch_cards(["9♠", "9♥", "10♦", "K♣"])   # 玩家 18；庄家 20
    try:
        g10.place_bet(50, 1000)
        g10.act("stand", 1000)
    finally:
        _restore_cards()
    check("停牌进入庄家回合（不擅自结算）", g10.phase == "dealer_turn")
    check("规则兜底判定：20点停牌", g10.rule_says_hit() is False)
    fx10 = g10.dealer_stand()
    st10 = g10.state_payload(1000)
    check("她选停牌 → 立即比点结算", g10.phase == "settled"
          and st10["result"] == "lose" and st10["last_event"] == "settle")
    check("庄家没有多抽牌", len(g10._dealer) == 2)
    check("结算效果随 dealer_stand 一并产出", any(e["kind"] == "settle" for e in fx10))
    check("比点输局 tx_type 合法",
          next(e for e in fx10 if e["kind"] == "settle")["tx_type"] == "game_lose")

    # 停牌平局（push）：庄家 18 玩家 18 → 退还
    g11 = BlackjackGame()
    g11.new_round(10, 1000)
    _patch_cards(["9♠", "9♥", "10♦", "8♣"])   # 玩家 18；庄家 18
    try:
        g11.place_bet(50, 1000)
        g11.act("stand", 1000)
        fx11 = g11.dealer_stand()
    finally:
        _restore_cards()
    st11 = g11.state_payload(1000)
    check("停牌平局退还押注", g11.phase == "settled" and st11["result"] == "push"
          and st11["result_info"]["delta"] == 0 and len(g11._dealer) == 2)
    check("平局 tx_type 合法",
          next(e for e in fx11 if e["kind"] == "settle")["tx_type"] == "game_push")

    # 非法动作
    g4 = BlackjackGame()
    g4.new_round(10, 1000)
    try:
        g4.act("hit", 1000)
        check("下注阶段动作被拒", False)
    except GameError as e:
        check("下注阶段动作被拒", e.code == "invalid_state")
    try:
        g4.place_bet(5, 1000)
        check("低于下限被拒", False)
    except GameError as e:
        check("低于下限被拒", e.code == "invalid_bet")
    try:
        g4.place_bet(2000, 1000)
        check("超上限被拒优先", False)
    except GameError as e:
        check("超上限被拒优先", e.code == "invalid_bet")
    try:
        g4.place_bet(1000, 500)
        check("余额不足被拒", False)
    except GameError as e:
        check("余额不足被拒", e.code == "insufficient_balance")

    # 双倍 + 快照往返
    g5 = BlackjackGame()
    g5.new_round(10, 1000)
    _patch_cards(["10♠", "6♥", "10♦", "9♥", "A♣"])
    try:
        g5.place_bet(100, 1000)
        g5.act("double", 900)  # 10+6+A=17 → 进庄家回合
    finally:
        _restore_cards()
    check("双倍后进入庄家回合", g5.phase == "dealer_turn")
    check("双倍后押注翻倍", g5.db_bet == 200)
    snap = g5.to_snapshot()
    g6 = BlackjackGame.from_snapshot(json.loads(json.dumps(snap)))
    check("快照往返恢复状态", g6.phase == g5.phase and g6.db_bet == 200
          and g6.state_payload(700) == g5.state_payload(700))
    check("快照 JSON 往返一致", g6.to_snapshot() == snap)

    # 放弃=退款
    g7 = BlackjackGame()
    g7.new_round(10, 1000)
    _patch_cards(["3♠", "5♥", "10♦", "9♥"])
    try:
        g7.place_bet(40, 1000)
    finally:
        _restore_cards()
    fx = g7.abandon()
    check("放弃进入终态", g7.phase == "abandoned" and not g7.is_active)
    refund = next(e for e in fx if e["kind"] == "refund")
    check("放弃产出退款效果", refund["amount"] == 40)
    try:
        g7.abandon()
        check("重复放弃被拒", False)
    except GameError:
        check("重复放弃被拒", True)

    # 信息公平：庄家视角不泄漏暗牌（A1）
    g8 = BlackjackGame()
    g8.new_round(10, 1000)
    _patch_cards(["A♠", "5♥", "10♦", "K♣"])  # 玩家 A+5；庄 10(明)+K(暗)
    try:
        g8.place_bet(50, 1000)
    finally:
        _restore_cards()
    txt = g8.state_text()
    check("庄家视角不泄漏暗牌", "K♣" not in txt and "10♦" in txt, f"txt={txt}")
    # 渲染快照契约 v1（G 详设 §2.10）：结构化牌面 + 暗牌数据物理不出后端（T25）
    pay = g8.state_payload(950)
    check("快照牌面为结构化对象", set(pay["player_hand"][0].keys()) == {"rank", "suit"})
    check("暗牌在快照中只有 hidden 标记", pay["dealer_hand"][1] == {"hidden": True}
          and pay["dealer_visible_total"] == 10 and pay["last_event"] == "deal")
    g8._phase = "dealer_turn"
    check("亮牌后暗牌数据可见", "K♣" in g8.state_text())
    pay2 = g8.state_payload(950)
    check("亮牌后快照携带完整牌面", pay2["dealer_hand"][1] == {"rank": "K", "suit": "♣"}
          and pay2["dealer_visible_total"] == 20)

    # 下注校验加固（QA B8）
    g9 = BlackjackGame()
    g9.new_round(10, 1000)
    for bad, name in [(True, "bool下注拒绝"), (100.5, "非整数浮点拒绝"),
                      (float("inf"), "inf拒绝"), ("abc", "字符串拒绝")]:
        try:
            g9.place_bet(bad, 1000)
            check(name, False)
        except GameError as e:
            check(name, e.code == "invalid_bet")
    g9.place_bet(50.0, 1000)
    # 整数值浮点必须接受；但发牌随机，任一方天布莱克杰克会立即自动结算（正确行为）
    check("整数浮点可下注", g9.phase in ("player_turn", "settled"))

    check("注册表能创建 21 点", isinstance(create_game("blackjack"), BlackjackGame))


# ----------------------------------------------------------------------
# 3. GameService 编排（临时库：钱/审计/恢复/幂等）
# ----------------------------------------------------------------------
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


def rows(reader, sql, params=()):
    return reader.query(sql, params)


def make_service(tmpdir):
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    store = Store(writer, reader, lambda: 1)
    cfg = _FakeConfig({"game": {"bet_min": 10, "bet_max": 5000}})
    svc = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                      economy=economy, store=store)
    return svc, writer, reader, economy, store


def test_service():
    print("[service]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_svc_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    async def scenario():
        # 开局 + 下注
        st = await svc.start()
        check("开局进入下注阶段", st["phase"] == "betting" and st["balance"] == 1000)
        try:
            await svc.start()
            check("单例Gate拒绝双开", False)
        except GameError as e:
            check("单例Gate拒绝双开", e.code == "game_conflict")

        _patch_cards(["10♠", "9♥", "10♦", "9♥", "5♣"])  # 玩家19；hit 5 → 24 爆
        try:
            st = await svc.bet(100)
            check("下注扣款 900", st["balance"] == 900)
            check("发牌 2+2（暗牌只有 hidden 标记）",
                  len(st["player_hand"]) == 2 and len(st["dealer_hand"]) == 2
                  and st["dealer_hand"][1] == {"hidden": True})
            st = await svc.action("hit")
        finally:
            _restore_cards()
        check("爆牌即时结算输", st["phase"] == "settled" and st["result"] == "player_bust")
        check("爆牌净变动 -100（相对下注前）", st["result_info"]["delta"] == -100 and st["balance"] == 900)
        txs = reader.query("SELECT type, amount FROM transactions ORDER BY id")
        check("流水链（下注+0元输局）", [(t["type"], t["amount"]) for t in txs] ==
              [("game_bet", -100), ("game_lose", 0)])
        check("game_end 事件落库",
              len(rows(reader, "SELECT * FROM events WHERE type='game_end'")) == 1)
        check("game_start 事件落库（一场游戏=事件时间线）",
              len(rows(reader, "SELECT * FROM events WHERE type='game_start'")) >= 1)
        ev = rows(reader, "SELECT payload FROM events WHERE type='game_end' ORDER BY id DESC LIMIT 1")[0]
        digest = json.loads(ev["payload"]).get("rounds")
        check("game_end 携带整局总结", isinstance(digest, list) and len(digest) >= 2)
        mems = rows(reader, "SELECT content FROM memories WHERE content LIKE '%21点%'")
        check("记忆只收结果级一条（聚合文案）", len(mems) == 1 and "玩了一局" in mems[0]["content"] and "金币" in mems[0]["content"])
        sysmsgs = reader.query("SELECT content FROM messages WHERE role='system'")
        check("系统消息入库 2 条", len(sysmsgs) == 2)
        check("待推送系统消息与入库同步", len(svc.drain_system_msgs()) == 2)
        rounds = reader.query("SELECT actor, action FROM game_rounds ORDER BY id")
        check("回合审计完整", [(r["actor"], r["action"]) for r in rounds] ==
              [("user", "deal"), ("user", "hit"), ("system", "settle")])

        # 结算幂等：重放同一局的结算效果不重复入账
        before = economy.balance()
        engine = svc._engine
        replay = engine._settle_effects("player_bust")
        await svc._process(replay)
        check("重放结算被守卫拦截，钱不动", economy.balance() == before
              and len(reader.query("SELECT * FROM transactions")) == 2
              and len(reader.query("SELECT * FROM events WHERE type='game_end'")) == 1)

        # 赢局：庄家爆
        svc.close_if_idle()
        await svc.start()
        _patch_cards(["10♠", "K♥", "10♦", "6♥", "K♣"])
        try:
            await svc.bet(50)
            st = await svc.action("stand")
        finally:
            _restore_cards()
        check("庄爆→玩家赢 +50", st["result"] == "dealer_bust"
              and st["result_info"]["delta"] == 50 and st["balance"] == 950)

        # 放弃=退款
        svc.close_if_idle()
        await svc.start()
        _patch_cards(["3♠", "5♥", "10♦", "9♥"])
        try:
            await svc.bet(40)
        finally:
            _restore_cards()
        st = await svc.abandon()
        check("放弃退还押注", st["active"] is False and st["balance"] == 950)
        refunds = reader.query("SELECT * FROM transactions WHERE type='game_refund'")
        check("退款流水带 source_event_id",
              len(refunds) == 1 and refunds[0]["source_event_id"] is not None)
        try:
            await svc.abandon()
            check("对局清理后放弃被拒", False)
        except GameError:
            check("对局清理后放弃被拒", True)

        # 批A：结算事件情绪标签（确定性映射零 LLM；memory_model_getter=None
        # 跳过润色直写，model_getter=None 本就传的 None）——直调 _write_settle_event
        for oc, _want in (("dealer_bust", "开心"), ("player_bust", "伤心"),
                          ("push", "平静"), ("abandoned", "平静")):
            await svc._write_settle_event({"summary": f"打标测试局 {oc}", "outcome": oc})
        emos = [r["emotion"] for r in rows(reader, (
            "SELECT emotion FROM events WHERE type='event_summary' "
            "ORDER BY id DESC LIMIT 4"))][::-1]
        check("settle 事件三态映射：赢开心/输伤心/平与放弃平静",
              emos == ["开心", "伤心", "平静", "平静"], str(emos))
        check("settle 映射纯函数（别名结局与未知兜底）",
              _settle_emotion("player_blackjack") == "开心"
              and _settle_emotion("dealer_blackjack") == "伤心"
              and _settle_emotion("dealer_bust") == "开心"
              and _settle_emotion("") == "平静"
              and _settle_emotion("whatever") == "平静")

        # 崩溃恢复：手工插入 playing 局（含引擎快照）→ 新实例恢复
        snap = json.dumps({"phase": "player_turn", "bet": 60,
                           "player": ["A♠", "5♥"], "dealer": ["10♦"],
                           "double_used": False, "outcome": None,
                           "round_seq": 1, "soft17_hits": True,
                           "bet_min": 10, "bet_max": 5000})
        writer.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
            "VALUES ('blackjack', 'player_turn', 60, ?)", (snap,)))
        svc2, _, reader2, economy2, _ = make_service(tmpdir)
        check("重启恢复未完成对局", svc2._engine is not None and svc2._engine.phase == "player_turn")
        st = svc2.state_payload()
        check("恢复后牌面一致", [(c["rank"], c["suit"]) for c in st["player_hand"]] == [("A", "♠"), ("5", "♥")]
              and st["bet"] == 60)
        await svc2.abandon()
        check("恢复局可放弃退款", svc2.state_payload()["balance"] == 1010)

        # dealer_turn 崩溃恢复 → 自动续完庄家回合（QA B5）
        snap2 = json.dumps({"phase": "dealer_turn", "bet": 20,
                            "player": ["10♠", "K♥"], "dealer": ["10♦", "6♥"],
                            "double_used": False, "outcome": None,
                            "round_seq": 2, "soft17_hits": True,
                            "bet_min": 10, "bet_max": 5000})
        writer.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
            "VALUES ('blackjack', 'dealer_turn', 20, ?)", (snap2,)))
        svc3, _, _, economy3, _ = make_service(tmpdir)
        check("dealer_turn恢复标记", svc3.needs_dealer_resume)
        bal_before = economy3.balance()
        await svc3.resume_dealer()
        st = svc3.state_payload()
        check("续局已结算", st["phase"] == "settled" and st["result"] is not None)
        check("续局入账一致", st["balance"] == bal_before + st["result_info"]["payout"])

    asyncio.run(scenario())

    import sqlite3
    conn = sqlite3.connect(os.path.join(tmpdir, "test.db"))
    check("DB integrity_check ok", conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    dup = conn.execute(
        "SELECT COUNT(*) c FROM (SELECT source_event_id FROM transactions "
        "WHERE source_event_id IS NOT NULL GROUP BY source_event_id HAVING COUNT(*)>1)"
    ).fetchone()[0]
    check("无重复 source_event_id", dup == 0)
    conn.close()


def test_guard_rollback():
    """P0-1：_process 中段抛后引擎==pre 且钱包归零。

    _guarded_advance 必须重绑 from_snapshot 新实例（旧代码直接调用丢弃
    返回值，回滚空操作）并补偿钱包后补 _persist。"""
    print("[guard rollback]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_guard_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    async def scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])
        try:
            await svc.start()
            await svc.bet(100)
        finally:
            _restore_cards()
        pre = svc._engine.to_snapshot()
        bal_before = economy.balance()
        orig_apply = economy.apply
        orig_apply_async = economy.apply_async
        calls = {"n": 0}

        def flaky(amount, *a, **k):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("mid-process boom")
            return orig_apply(amount, *a, **k)

        async def flaky_async(amount, *a, **k):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("mid-process boom")
            return await orig_apply_async(amount, *a, **k)

        economy.apply = flaky
        economy.apply_async = flaky_async

        async def _boom():
            # 先模拟"引擎内存已推进"，再让 _process 中段抛
            svc._engine._round_seq += 1
            fx = [{"kind": "tx", "type": "game_bet", "amount": -30,
                   "description": "guard探针1"},
                  {"kind": "tx", "type": "game_bet", "amount": -20,
                   "description": "guard探针2"}]
            return await svc._process(fx)

        try:
            await svc._guarded_advance(_boom)
            check("中段失败应抛出", False)
        except RuntimeError:
            check("中段失败应抛出", True)
        finally:
            economy.apply = orig_apply
            economy.apply_async = orig_apply_async
        check("回滚后引擎==pre", svc._engine.to_snapshot() == pre)
        check("回滚后钱包归零（补偿）", economy.balance() == bal_before)
        row = reader.query_one("SELECT snapshot FROM game_sessions WHERE id=?",
                               (svc._db_id,))
        check("回滚后_persist落库pre快照", json.loads(row["snapshot"]) == pre)

    asyncio.run(scenario())


def test_sidepot_read_consistency():
    """§8.1-3（交底 §4.1.1）：_open_sidepot 的 purse_now/bal_now 各读一次存局部变量，
    来自同一时点；stake = min(...) 不超过两者任一；f-string 复用开押前 purse_now，
    不复读扣款后的值。"""
    print("[sidepot 开押一致性]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_sidepot_")
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    store = Store(writer, reader, lambda: 1)
    # 本金下注阶段先关彩头，避免 bet() 内部顺带开押污染断言；断言前再打开
    cfg = _FakeConfig({"game": {"bet_min": 10, "bet_max": 5000,
                                "wager": {"enabled": False, "cap": 100}}})
    svc = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                      economy=economy, store=store)

    async def scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥", "5♣"])
        try:
            await svc.start()
            await svc.bet(50)
        finally:
            _restore_cards()

        # 记录 _open_sidepot 内部两次异步读（钱包/余额）的返回值
        reads = {"purse": [], "bal": []}
        orig_purse_async = economy.her_purse_async
        orig_bal_async = economy.balance_async

        async def rec_purse():
            v = await orig_purse_async()
            reads["purse"].append(v)
            return v

        async def rec_bal():
            v = await orig_bal_async()
            reads["bal"].append(v)
            return v

        economy.her_purse_async = rec_purse
        economy.balance_async = rec_bal
        purse_before, bal_before = economy.her_purse(), economy.balance()

        cfg.data["game"]["wager"]["enabled"] = True
        await svc._open_sidepot(50)

        check("开押前钱包/余额各被读一次",
              len(reads["purse"]) == 1 and len(reads["bal"]) == 1, str(reads))
        purse_now, bal_now = reads["purse"][0], reads["bal"][0]
        check("purse_now = 进入时钱包（同一时点）",
              purse_now == purse_before, f"{purse_now} vs {purse_before}")
        check("bal_now = 进入时余额（同一时点）",
              bal_now == bal_before, f"{bal_now} vs {bal_before}")
        stake = svc._her_stake
        check("彩头 stake 已落库（>0）", stake > 0, str(stake))
        check("stake 不超过她的钱包", stake <= purse_now,
              f"stake={stake} purse_now={purse_now}")
        check("stake 不超过用户余额", stake <= bal_now,
              f"stake={stake} bal_now={bal_now}")
        check("开押后钱包 = purse_now - stake",
              economy.her_purse() == purse_now - stake, economy.her_purse())
        check("开押后余额 = bal_now - stake",
              economy.balance() == bal_now - stake, economy.balance())
        side_tx = reader.query_one(
            "SELECT amount FROM transactions WHERE type='game_sidepot' "
            "ORDER BY id DESC LIMIT 1")
        check("彩头流水扣款额 = -stake",
              side_tx is not None and side_tx["amount"] == -stake, str(side_tx))
        # §4.1.1：系统消息复用开押前 purse_now，不得复读扣款后值
        msgs = svc.drain_system_msgs()
        hit = [m for m in msgs if "彩头开押" in m]
        check("开押消息复用开押前钱包值",
              bool(hit) and f"还剩 {purse_now}" in hit[0]
              and f"还剩 {purse_now - stake}" not in hit[0], str(hit))

        # 第二局口径：钱包是紧约束时，stake 被钱包钳住（仍不超任一）
        economy.her_apply(-(purse_now - stake - 20), "钱包收紧探针")
        reads2 = {"purse": [], "bal": []}

        async def rec_purse2():
            v = await orig_purse_async()
            reads2["purse"].append(v)
            return v

        async def rec_bal2():
            v = await orig_bal_async()
            reads2["bal"].append(v)
            return v

        economy.her_purse_async = rec_purse2
        economy.balance_async = rec_bal2
        purse2_before, bal2_before = economy.her_purse(), economy.balance()
        await svc._open_sidepot(50)
        stake2 = svc._her_stake
        check("钱包收紧后 stake 被钱包钳住",
              stake2 == purse2_before and stake2 <= bal2_before,
              f"stake2={stake2} purse={purse2_before} bal={bal2_before}")
        check("收紧局后钱包不为负", economy.her_purse() >= 0,
              economy.her_purse())

    asyncio.run(scenario())


def test_guard_compensate_amount():
    """§8.1-4（交底 §4.1.2）：_guarded_advance 失败后余额回到 balance_before，
    且 guard_compensate 补偿流水金额 = -delta（delta=回滚后余额-动作前余额）。"""
    print("[guard 回滚补偿金额]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_gcomp_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    async def scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])
        try:
            await svc.start()
            await svc.bet(100)
        finally:
            _restore_cards()

        bal_before = economy.balance()
        # 记录守卫内两次 balance_async：动作前 / 回滚后（补偿前）
        bal_reads = []
        orig_bal_async = economy.balance_async

        async def rec_bal():
            v = await orig_bal_async()
            bal_reads.append(v)
            return v

        economy.balance_async = rec_bal

        orig_apply = economy.apply
        orig_apply_async = economy.apply_async
        calls = {"n": 0}

        def flaky(amount, *a, **k):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("mid-process boom")
            return orig_apply(amount, *a, **k)

        async def flaky_async(amount, *a, **k):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("mid-process boom")
            return await orig_apply_async(amount, *a, **k)

        economy.apply = flaky
        economy.apply_async = flaky_async

        async def _boom():
            svc._engine._round_seq += 1
            fx = [{"kind": "tx", "type": "game_bet", "amount": -30,
                   "description": "补偿探针1"},
                  {"kind": "tx", "type": "game_bet", "amount": -20,
                   "description": "补偿探针2"}]
            return await svc._process(fx)

        try:
            await svc._guarded_advance(_boom)
            check("中断应抛出", False)
        except RuntimeError:
            check("中断应抛出", True)
        finally:
            economy.apply = orig_apply
            economy.apply_async = orig_apply_async
            economy.balance_async = orig_bal_async

        check("回滚后余额回到 balance_before", economy.balance() == bal_before,
              economy.balance())
        check("守卫内读了前/后两次余额", len(bal_reads) == 2, str(bal_reads))
        delta = bal_reads[1] - bal_reads[0]
        comp = reader.query_one(
            "SELECT amount FROM transactions WHERE type='guard_compensate' "
            "ORDER BY id DESC LIMIT 1")
        check("落一条 guard_compensate 流水", comp is not None, str(comp))
        check("补偿流水金额 = -delta",
              comp is not None and comp["amount"] == -delta,
              f"delta={delta} comp={dict(comp) if comp else None}")

    asyncio.run(scenario())


def test_abandon_during_dealer_think():
    """P1-15 并发：长考（慢 LLM）中 abandon 秒回 + 不双退。

    缩锁后 LLM 等待不持锁，abandon 可优先执行；庄家循环见 phase 变即停，
    丢弃在途决策（旧代码整段持锁，abandon 被顶住整个 LLM 超时）。"""
    print("[abandon during think]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_abq_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    class _SlowModel:
        async def complete(self, messages, purpose=""):
            await asyncio.sleep(2)
            return "胡话，不是JSON"

    async def scenario():
        import time as _t
        _patch_cards(["10♠", "9♥", "10♦", "6♥", "K♣"])
        try:
            await svc.start()
            await svc.bet(100)
        finally:
            _restore_cards()
        # 单次慢调用即 fallback，不进修复阶梯二次等待
        svc.cfg.data.setdefault("game", {})["decision_repair_agent"] = False
        svc.model_getter = lambda: _SlowModel()
        t_act = asyncio.create_task(svc.action("stand"))
        await asyncio.sleep(0.5)  # 确保已进 dealer_loop 的锁外 LLM 等待
        t0 = _t.monotonic()
        st_ab = await svc.abandon()
        dt = _t.monotonic() - t0
        check("长考中abandon秒回(<1.5s)", dt < 1.5, f"{dt:.2f}s")
        check("abandon后退款到账", st_ab["balance"] == 1000)
        res = await t_act  # 庄家循环见 abandoned 即停，不抛不双退
        check("在途action不双退（余额仍1000）", economy.balance() == 1000)
        txs = reader.query("SELECT type, amount FROM transactions ORDER BY id")
        check("流水仅下注+退款",
              [(t["type"], t["amount"]) for t in txs] ==
              [("game_bet", -100), ("game_refund", 100)])
        db_id = svc._db_id
        check("终局行abandoned",
              reader.query_one("SELECT status FROM game_sessions WHERE id=?",
                               (db_id,))["status"] == "abandoned")
        check("action返回已清盘", res.get("active") is False)
        svc.model_getter = lambda: None

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 3b. B2 游戏修复批：决策随口话直推上屏（2026-10-04）
# ----------------------------------------------------------------------
_C_MISSING = object()   # 哨兵：router.C 桩装配上本不存在的属性（保存/恢复用）


async def _drain_spawned_tasks():
    """flush app.tasks.spawn 的在册任务（仅当前 loop）。

    B2 场景在 settle 后立刻收尾，结算附带的 _write_settle_event（fire-and-forget）
    若还挂着，asyncio.run 关 loop 后 db-writer 线程回填 future 会报
    "Event loop is closed" 噪音——收尾前等它落完。跨 loop 残留与已完成任务跳过。"""
    from app import tasks as _app_tasks
    loop = asyncio.get_running_loop()
    pending = [t for t in list(_app_tasks._TASKS)
               if t.get_loop() is loop and not t.done()]
    await asyncio.gather(*pending, return_exceptions=True)


def test_decide_comment_direct_push():
    """B2：决策协议的 comment 是自由文本台词，原文直推上屏，零二次 LLM。

    旧路径：_dealer_loop 把 comment 传 _spawn_comment 当台词事件名 →
    _game_push_comment 拿它调 get_comment → 查 _EVENT_DESC 查不到就把文本当
    「刚刚发生的事件描述」再调一次 LLM，失败 _fallback 必落 deal 池——
    随口话从未上屏 + 庄家回合双倍 LLM。G 详设 §2.4「决策+随口一句一次调用」/
    G2 §6.1「comment 是自由文本，不走阶梯」。改：_dealer_loop 经 _spawn_say
    直推（router._game_push_say 原文落库 + game_comment 广播 source="decide"）；
    引擎 effects 台词事件链（settle 等）保持走 _spawn_comment/get_comment 原样。"""
    print("[decide comment direct push]")
    SAY = "就这牌还敢跟我叫板？"

    # --- 服务层：_spawn_say 直推语义（原文原样、挂对局回合、沉默零推送、通道分流）---
    tmpdir = tempfile.mkdtemp(prefix="aigirl_say_")
    svc, writer, reader, economy, store = make_service(tmpdir)
    model = _MockModel([f'废话 {{"action":"stand","comment":"{SAY}"}} 废话'])
    svc.model_getter = lambda: model
    pushed = {"says": [], "events": []}

    async def push_state():
        return None

    async def push_comment(event, db_id, round_id):
        pushed["events"].append(event)

    async def push_say(text, db_id, round_id):
        pushed["says"].append((text, db_id, round_id))

    svc.bind_senders(push_state, push_comment, push_say)

    async def service_scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])   # 玩家 19；庄 19
        try:
            await svc.start("blackjack")
            await svc.bet(50)
            await svc.action("stand")   # 她的回合：决策 stand+随口话 → 比点平局
        finally:
            _restore_cards()
        check("决策恰好一次 LLM 调用（决策+随口一句一次调用，G §2.4）",
              model.calls == 1, str(model.calls))
        await asyncio.gather(*list(svc._comment_tasks))   # flush 全部台词后台任务
        await _drain_spawned_tasks()   # flush settle 附带的 _write_settle_event 等
        check("台词任务全部落地后 LLM 调用次数不增（随口话直推零二次调用）",
              model.calls == 1, str(model.calls))
        check("随口话原文经 push_say 直推（不经事件名查询）",
              bool(pushed["says"]) and pushed["says"][0][0] == SAY, str(pushed))
        check("直推挂创建时刻的对局与回合", pushed["says"][0][1] == svc._db_id
              and pushed["says"][0][2] is not None, str(pushed))
        check("引擎 effects 台词事件链原样（发牌 start+结算 settle_push）",
              pushed["events"] == ["start", "settle_push"], str(pushed["events"]))
        check("随口话文本绝不混入事件名通道", SAY not in pushed["events"],
              str(pushed["events"]))

    asyncio.run(service_scenario())

    # 沉默（comment 空）：零直推，结算事件链不受影响
    svc2, _, _, _, _ = make_service(tmpdir)
    m2 = _MockModel(['{"action":"stand","comment":""}'])
    svc2.model_getter = lambda: m2
    pushed2 = {"says": [], "events": []}

    async def push_comment2(event, db_id, round_id):
        pushed2["events"].append(event)

    async def push_say2(text, db_id, round_id):
        pushed2["says"].append((text, db_id, round_id))

    svc2.bind_senders(push_state, push_comment2, push_say2)

    async def silence_scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])
        try:
            await svc2.start("blackjack")
            await svc2.bet(50)
            await svc2.action("stand")
        finally:
            _restore_cards()
        await asyncio.gather(*list(svc2._comment_tasks))
        await _drain_spawned_tasks()

    asyncio.run(silence_scenario())
    check("她沉默（comment 空）零直推", pushed2["says"] == [], str(pushed2))
    check("沉默局结算事件链原样（发牌 start+结算 settle_push）",
          pushed2["events"] == ["start", "settle_push"], str(pushed2["events"]))

    # 旧两参 bind_senders 装配兼容：say 通道缺席 → 静默跳过（不炸、绝不回落事件名通道）
    svc3, _, _, _, _ = make_service(tmpdir)
    m3 = _MockModel(['{"action":"stand","comment":"哼"}'])
    svc3.model_getter = lambda: m3
    events3 = []

    async def push_comment3(event, db_id, round_id):
        events3.append(event)

    svc3.bind_senders(push_state, push_comment3)   # 旧两参签名

    async def compat_scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])
        try:
            await svc3.start("blackjack")
            await svc3.bet(50)
            await svc3.action("stand")
        finally:
            _restore_cards()
        await asyncio.gather(*list(svc3._comment_tasks))
        await _drain_spawned_tasks()

    asyncio.run(compat_scenario())
    check("旧两参装配兼容（say 通道未绑定=None 静默跳过，事件链不丢）",
          getattr(svc3, "_push_say_fn", "absent") is None
          and events3 == ["start", "settle_push"],
          f"say_fn={getattr(svc3, '_push_say_fn', 'absent')} events={events3}")

    # --- 路由端到端：_game_push_say 落库+game_comment 广播（source=decide），
    #     台词生成器只被引擎事件链触发、绝不被随口话文本触发（LLM 次数不增）---
    router = _load_games_router()
    tmpdir2 = tempfile.mkdtemp(prefix="aigirl_say_e2e_")
    svc, writer, reader, economy, store = make_service(tmpdir2)
    model = _MockModel([f'{{"action":"stand","comment":"{SAY}"}}'])
    svc.model_getter = lambda: model

    saved = {name: getattr(router.C, name, _C_MISSING) for name in
             ("game", "config", "persona", "store", "reader", "session_id")}
    saved_commentary = router.commentary
    saved_broadcast = router.ws_bus.broadcast
    gen_events = []
    broadcasts = []

    class _SayProbe:
        """get_comment 桩：按序录 event（每个调用=一次台词 LLM），恒沉默。"""

        @staticmethod
        async def get_comment(model_getter, persona, state_text, event, **kwargs):
            gen_events.append(event)
            return ""

    async def _capture_broadcast(msg):
        broadcasts.append(msg)

    router.C.game = svc
    router.C.config = _FakeConfig({})
    router.C.persona = _FakePersona()
    router.C.store = store
    router.C.reader = reader
    router.C.session_id = 1
    router.commentary = _SayProbe()
    router.ws_bus.broadcast = _capture_broadcast

    async def push_state_r():
        await router._game_push_state()

    async def push_comment_r(event, db_id, round_id):
        await router._game_push_comment(event, db_id, round_id)

    async def push_say_r(text, db_id, round_id):
        await router._game_push_say(text, db_id, round_id)

    svc.bind_senders(push_state_r, push_comment_r, push_say_r)

    async def e2e_scenario():
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])
        try:
            await svc.start("blackjack")
            await svc.bet(50)
            await svc.action("stand")
        finally:
            _restore_cards()
        await asyncio.gather(*list(svc._comment_tasks))
        await _drain_spawned_tasks()

    try:
        asyncio.run(e2e_scenario())
        gc = [b for b in broadcasts if b.get("type") == "game_comment"]
        check("随口话原文上屏（game_comment 恰一条且 text=原文）",
              len(gc) == 1 and gc[0]["payload"].get("text") == SAY, str(gc))
        check("payload 登记键齐全（text/event）+ 可选 source=decide",
              bool(gc) and "event" in gc[0]["payload"]
              and gc[0]["payload"]["event"] is None
              and gc[0]["payload"].get("source") == "decide", str(gc))
        check("台词生成只被引擎事件链触发两次（start+settle，事件名非文本）",
              gen_events == ["start", "settle_push"], str(gen_events))
        check("该路径 LLM 调用次数不增（随口话零二次生成）",
              SAY not in gen_events and model.calls == 1,
              f"events={gen_events} calls={model.calls}")
        msgs = reader.query(
            "SELECT role, content, game_session_id, game_round_id FROM messages "
            "WHERE role='assistant' ORDER BY id")
        check("随口话原文落库挂对局回合",
              len(msgs) == 1 and msgs[0]["content"] == SAY
              and msgs[0]["game_session_id"] == svc._db_id
              and msgs[0]["game_round_id"] is not None, str(msgs))
    finally:
        # 桩装配单例复位（router 模块进程级缓存，别把真服务/台词桩/广播钩漏给后续用）
        router.commentary = saved_commentary
        router.ws_bus.broadcast = saved_broadcast
        for name, val in saved.items():
            if val is _C_MISSING:
                if hasattr(router.C, name):
                    delattr(router.C, name)
            else:
                setattr(router.C, name, val)


# ----------------------------------------------------------------------
# 4. 卡牌战斗（G2 详设 §10 测试矩阵）
# ----------------------------------------------------------------------
from games.cardbattle import (  # noqa: E402
    CardBattleGame, CARD_DEFS, SKILL_DEFS, MAX_HP, MAX_ENERGY, MAX_HAND,
    RAMP_CAP, SHIELD_POOL, FUSION_UNIT, fused_potency)


class _ScriptRng:
    """脚本化 rng：random() 按脚本出队（耗尽后固定 0.99=不触发命运轮/取高值）；
    shuffle 反转列表 → 牌堆 pop() 顺序 = 卡池构造顺序（轻击最先）。"""

    def __init__(self, script=None):
        self.script = list(script or [])
        self.i = 0

    def random(self):
        if self.i < len(self.script):
            v = self.script[self.i]
            self.i += 1
            return v
        return 0.99

    def shuffle(self, x):
        x.reverse()


def _cb_game(script=None):
    g = CardBattleGame(rng=_ScriptRng(script))
    g.new_round(10, 1000)
    return g


def _cb_open(script=None, bet=50):
    """开局：轻击×5 手牌、能量 1、她 4 张轻击能量 0、无命运轮。"""
    g = _cb_game(script)
    g.place_bet(bet, 1000)
    return g


def _mk_card(kind, cid=900):
    return {"id": cid, "kind": kind}


def test_dialogue_trigger_wiring():
    """B3：文档承诺的台词触发点接线（2026-10-04）。

    G 详设 §2.4 触发点表承诺「玩家 hit/stand/double 每动作 1 次」，G2 §3 台词
    事件表承诺 deal/play/skill/discard，但引擎此前只产 start/hit/abandon/settle/
    wheel/desperate——stand/double/deal/play/skill/discard 是 FALLBACK_LINES/
    _EVENT_DESC 里的死词表（app/routers/games.py 的 _FACT_COMMENT_EVENTS 早就
    为 play/skill/discard/double 备好事实注入，引擎却从不产出，纯等待接线）。
    接线后六事件在对应动作后出现在 effects，且能被 service._process 消费、
    经 _spawn_comment 推送。

    天然节流（既有 service 语义，本批不改）：每动作至多说一句——
    · _process 顺序消费 effects，台词事件取最后一条（结算压过动作吐槽）；
    · action() 的 loop_comment or comment：stand/double 进庄家回合后她的回合
      当场结算时结算语优先；discard 交棒瞬间转出命运轮时轮盘语优先。
    她自己行动的嘴臭不走台词池（G2 §3：嵌在决策 JSON comment，B2 直推通道）。
    """
    print("[dialogue trigger wiring]")

    def _ev(fx):
        return [e["event"] for e in fx if e["kind"] == "comment"]

    # --- 21点：stand / double（hit 为既有行为，回归锁）---
    g = BlackjackGame()
    g.new_round(10, 1000)
    _patch_cards(["9♠", "9♥", "10♦", "6♥"])   # 玩家 18；庄 16
    try:
        g.place_bet(50, 1000)
        fx_stand = g.act("stand", 1000)
    finally:
        _restore_cards()
    check("21点 stand 产 stand 台词事件（动作唯一一条）",
          _ev(fx_stand) == ["stand"], str(_ev(fx_stand)))
    check("stand 仍转庄家回合不擅自结算", g.phase == "dealer_turn")

    g = BlackjackGame()
    g.new_round(10, 1000)
    _patch_cards(["10♠", "6♥", "10♦", "9♥", "A♣"])   # 玩家 10+6+A=17 不爆
    try:
        g.place_bet(100, 1000)
        fx_dbl = g.act("double", 900)
    finally:
        _restore_cards()
    check("21点 double（未爆）产 double 台词事件",
          _ev(fx_dbl) == ["double"] and g.phase == "dealer_turn", str(_ev(fx_dbl)))

    g = BlackjackGame()
    g.new_round(10, 1000)
    _patch_cards(["10♠", "6♥", "10♦", "9♥", "K♣"])   # 玩家 26 爆
    try:
        g.place_bet(100, 1000)
        fx_bust = g.act("double", 900)
    finally:
        _restore_cards()
    check("double 爆牌不叠动作吐槽（结算台词占位）",
          _ev(fx_bust) == [] and g.phase == "settled"
          and next(e for e in fx_bust if e["kind"] == "settle")["comment"]["event"]
          == "player_bust", str(_ev(fx_bust)))

    g = BlackjackGame()
    g.new_round(10, 1000)
    _patch_cards(["9♠", "9♥", "10♦", "9♥", "2♣"])   # 玩家 18+2=20 不爆
    try:
        g.place_bet(50, 1000)
        fx_hit = g.act("hit", 950)
    finally:
        _restore_cards()
    check("hit 台词事件回归（既有行为不回归）", _ev(fx_hit) == ["hit"], str(_ev(fx_hit)))

    # --- 卡战：deal / play / skill / discard（desperate/wheel 回归锁）---
    g = _cb_game()
    fx_bet = g.place_bet(50, 1000)
    check("卡战开局产 start+deal（deal 在后，service 取末条上屏）",
          _ev(fx_bet) == ["start", "deal"], str(_ev(fx_bet)))

    g = _cb_open()
    g._you["hand"] = [_mk_card("light", 1)]
    fx_play = g.act("play_card", 1000, {"index": 0})
    check("卡战出牌产 play 台词事件（不交棒不结算）",
          _ev(fx_play) == ["play"] and g.phase == "player_turn", str(_ev(fx_play)))

    g = _cb_open()
    g._her["hp"] = 3
    g._you["hand"] = [_mk_card("light", 1)]
    fx_kill = g.act("play_card", 1000, {"index": 0})
    check("出牌击杀不叠 play（结算台词占位）",
          _ev(fx_kill) == [] and g.phase == "settled"
          and next(e for e in fx_kill if e["kind"] == "settle")["comment"]["event"]
          == "settle_win_user", str(_ev(fx_kill)))

    g = _cb_open(script=[0.1])   # 轮盘 20% 命中分支
    g._you["energy"] = 4
    fx_skill = g.act("skill", 1000, {"id": "roulette"})
    check("用户轮盘产 skill 台词事件",
          _ev(fx_skill) == ["skill"] and g._you["double_mark"] is True,
          str(_ev(fx_skill)))

    g = _cb_open(script=[0.9])   # 孤注一掷 60% 自伤 6
    g._you["energy"] = 4
    g._you["hp"] = 4
    fx_dead = g.act("skill", 1000, {"id": "allin"})
    check("技能自伤致死不叠 skill（结算台词占位）",
          _ev(fx_dead) == [] and g.phase == "settled"
          and next(e for e in fx_dead if e["kind"] == "settle")["comment"]["event"]
          == "settle_lose_user", str(_ev(fx_dead)))

    g = _cb_open(script=[0.5])   # 重骰转出第 7 号事件 weaken（灵场，无结算副作用）
    g._fortune = {"event": "tax", "name": "庄家收税", "desc": "双方各失 3 HP",
                  "fresh": True, "type": "instant"}
    g._you["energy"] = 4
    fx_reroll = g.act("skill", 1000, {"id": "reroll"})
    check("命运重骰走 wheel 台词不叠 skill", _ev(fx_reroll) == ["wheel"],
          str(_ev(fx_reroll)))

    g = _cb_open()
    g._you["hp"] = 8
    fx_desp = g.act("desperate", 1000)
    check("绝境技台词事件回归（desperate 不被 skill 顶替）",
          _ev(fx_desp) == ["desperate"], str(_ev(fx_desp)))

    g = _cb_open()
    g._you["hand"] = [_mk_card("light", 1)]
    fx_disc = g.act("discard_draw", 1000, {"index": 0})
    check("弃1抽1 产 discard 台词事件（交棒进她的回合）",
          _ev(fx_disc) == ["discard"] and g.phase == "dealer_turn", str(_ev(fx_disc)))

    # --- service 消费推送：卡战全流程 deal→play→skill→discard 逐动作上屏 ---
    tmpdir = tempfile.mkdtemp(prefix="aigirl_b3_")
    svc, _, _, _, _ = make_service(tmpdir)
    pushed = {"events": []}

    async def push_state():
        return None

    async def push_comment(event, db_id, round_id):
        pushed["events"].append(event)

    svc.bind_senders(push_state, push_comment)   # 旧两参装配（say 通道缺席）

    async def cb_scenario():
        await svc.start("cardbattle")
        await svc.bet(50)
        engine = svc._engine
        # 固定手牌（服务层真实 rng，换确定牌序便于断言；两张供出牌+两次弃牌）
        engine._you["hand"] = [_mk_card("light", 901), _mk_card("light", 902)]
        await svc.action("play_card", {"index": 0})
        engine._you["energy"] = 4
        await svc.action("skill", {"id": "roulette"})   # 任一分支都不终结对局
        # 她一侧去攻击化（手牌换盾、牌堆/弃牌清空不再摸牌）：兜底只会 end_turn，
        # 杜绝真实 rng 下斩杀融合/连击提前结算的flake；第 3 回合边界命运轮照转
        engine._her["hand"] = [_mk_card("shield", 903) for _ in engine._her["hand"]]
        engine._her["deck"].clear()
        engine._her["discard"].clear()
        await svc.action("discard_draw", {"index": 0})  # 她回应前转出命运轮压过本条
        await svc.action("discard_draw", {"index": 0})  # 无轮边界：discard 上屏
        await asyncio.gather(*list(svc._comment_tasks))  # 在途台词任务落地后再取快照
        pushed["seq"] = list(pushed["events"])   # 断言快照（收尾 abandon 台词不计入）
        await svc.abandon()   # 清场：后续 make_service(tmpdir) 恢复不捡起活跃局
        await asyncio.gather(*list(svc._comment_tasks))

    asyncio.run(cb_scenario())
    check("卡战全流程台词链：deal→play→skill 逐动作上屏；首个 discard 被第 3 "
          "回合边界的命运轮压过（天然节流），再次 discard 上屏",
          pushed["seq"] == ["deal", "play", "skill", "wheel", "discard"],
          str(pushed["seq"]))

    # --- service 消费推送：21点 stand/double。进庄家回合的动作在她的回合当场
    #     结算时由既有 loop_comment or comment 优先级让结算语占话筒（天然节流），
    #     事件本身的消费+推送能力另行直验 ---
    pushed_bj = {"events": []}

    async def push_comment_bj(event, db_id, round_id):
        pushed_bj["events"].append(event)

    svc2, _, _, _, _ = make_service(tmpdir)
    svc2.bind_senders(push_state, push_comment_bj)

    async def bj_stand_scenario():
        _patch_cards(["9♠", "9♥", "10♦", "6♥", "K♣"])   # 玩家 18；庄 16→兜底抽K爆
        try:
            await svc2.start("blackjack")
            await svc2.bet(50)
            await svc2.action("stand")
        finally:
            _restore_cards()

    asyncio.run(bj_stand_scenario())
    check("21点 stand 全流程：发牌 start 照常，她当场结算语占话筒（既有优先级）",
          pushed_bj["events"] == ["start", "settle_win_user"], str(pushed_bj["events"]))

    svc3, _, _, _, _ = make_service(tmpdir)
    svc3.bind_senders(push_state, push_comment_bj)

    async def bj_double_scenario():
        _patch_cards(["10♠", "6♥", "10♦", "9♥", "2♣"])  # 玩家 18；庄 19 停牌比点
        try:
            await svc3.start("blackjack")
            await svc3.bet(100)
            await svc3.action("double")
        finally:
            _restore_cards()

    asyncio.run(bj_double_scenario())
    check("21点 double 全流程：同上结算语占话筒",
          pushed_bj["events"][-2:] == ["start", "settle_lose_user"],
          str(pushed_bj["events"]))

    async def consume_chain():
        for ev in ("stand", "double"):
            got = await svc2._process([{"kind": "comment", "event": ev}])
            check(f"{ev} 经 service._process 消费返回事件名", got == ev, repr(got))
            svc2._spawn_comment(got)   # 真实推送链（事件名 → 台词任务）
        await asyncio.gather(*list(svc2._comment_tasks))

    asyncio.run(consume_chain())
    check("stand/double 可被 service 推送（事件链能力直验）",
          pushed_bj["events"][-2:] == ["stand", "double"], str(pushed_bj["events"]))


def test_cardbattle_engine():
    print("[cardbattle engine]")
    g = _cb_open()
    st = g.state_payload(950)
    # C1 卡组构成与守恒
    check("卡池总数 20", sum(d["count"] for d in CARD_DEFS.values()) == 20)
    check("卡量守恒（双方各 20）",
          all(len(s["deck"]) + len(s["hand"]) + len(s["discard"]) == 20
              for s in (g._you, g._her)))
    check("起手 4+回合抽 2=6，能量 1",
          len(st["you"]["hand"]) == 6 and st["you"]["energy"] == 1
          and st["phase"] == "player_turn")
    # C2 能量：费用不足拒绝；跨回合积累、上限 4
    g._you["hand"] = [_mk_card("heavy", 901)]
    try:
        g.act("play_card", 950, {"index": 0})
        check("能量不足出重击被拒", False)
    except GameError as e:
        check("能量不足出重击被拒", e.code == "card_unaffordable")
    for _ in range(6):
        if g.phase == "player_turn":
            g.act("end_turn", 950)
        else:
            g.apply_dealer_decision({"action": "end_turn", "card": None, "skill": None})
    check("能量积累封顶 4", g.state_payload(950)["you"]["energy"] == MAX_ENERGY)
    # C3 攻击公式（v1.3 护盾量制）：先乘翻倍，再叠灵场修正；护盾池先吸收后穿透
    g2 = _cb_game()
    g2._you["double_mark"] = True
    g2._aura = {"kind": "frenzy", "name": "狂热之风", "desc": "双方攻击伤害 +2"}
    amount, absorbed, healed = g2._attack(g2._you, g2._her, 5)
    check("翻倍×灵场狂热 = roll*2+2", amount == 12 and absorbed == 0 and not healed)
    check("翻倍标记已消耗", g2._you["double_mark"] is False)
    g2._her["shield"] = SHIELD_POOL
    amount, absorbed, healed = g2._attack(g2._you, g2._her, 5)
    check("护盾量吸收 6、溢出穿透 1", absorbed == 6 and amount == 1
          and g2._her["shield"] == 0
          and g2._her["hp"] == MAX_HP - 13)   # 首击 12 + 本击 7-6=1（翻倍标记已耗）
    g2._aura = {"kind": "weaken", "name": "虚弱迷雾", "desc": "双方攻击伤害 -2"}
    amount, absorbed, healed = g2._attack(g2._you, g2._her, 3)   # 3-2=1（下限 1）
    check("虚弱下限 1", amount == 1 and not healed)
    g2._aura = {"kind": "life_link", "name": "生命链接", "desc": "攻击改为治疗对方"}
    g2._her["hp"] = 10
    amount, absorbed, healed = g2._attack(g2._you, g2._her, 6)
    check("生命链接：攻击治疗对方", healed and amount == 6 and g2._her["hp"] == 16)
    # C4 治疗：数值区间与上限
    g3 = _cb_game()
    g3._you["hp"] = 28
    fx = g3._apply_card("you", _mk_card("heal"))   # r=0.99 → 回 7 → 封顶 30
    check("治疗封顶上限", g3._you["hp"] == MAX_HP)
    g3b = _cb_game([0.0])   # 先消耗一个 random（_apply_card 无消耗）→ roll=5
    g3b._you["hp"] = 20
    g3b._apply_card("you", _mk_card("heal"))
    check("治疗下限 5", g3b._you["hp"] == 25)
    # C5 融合（v1.3）：同名 ≥2 全部卷入 → ·精固定值版；0 费不占出牌不交棒
    g4 = _cb_open()
    g4._you["hand"] = [_mk_card("light", 1), _mk_card("light", 2), _mk_card("heavy", 3)]
    g4.act("fuse", 950, {"index": 0})
    hand = g4.state_payload(950)["you"]["hand"]
    fi = next(i for i, c in enumerate(hand) if c.get("tier"))
    check("融合：2 轻击 → 轻击·精(10)，精版追加到手牌",
          len(hand) == 2 and hand[fi]["tier"] == 2 and hand[fi]["name"] == "轻击·精"
          and hand[fi]["cost"] == 0 and "10" in hand[fi]["desc"]
          and set(hand[fi].keys()) == {"id", "kind", "cost", "tier", "name", "desc"})
    check("融合不占出牌不交棒", g4.state_payload(950)["you"]["played"] == 0
          and g4.phase == "player_turn")
    check("融合 announce（kind=fusion）",
          g4.state_payload(950)["announce"]["kind"] == "fusion")
    try:
        g4.act("fuse", 950, {"index": fi})   # 精版不能再融
        check("精版不能再融", False)
    except GameError as e:
        check("精版不能再融", e.code == "invalid_fuse")
    g4.act("play_card", 950, {"index": fi})
    check("轻击·精固定伤害 10", g4._her["hp"] == MAX_HP - 10)
    g4b = _cb_open()
    g4b._you["hand"] = [_mk_card("light", 1), _mk_card("heavy", 2)]
    try:
        g4b.act("fuse", 950, {"index": 0})
        check("单张不能融合", False)
    except GameError as e:
        check("单张不能融合", e.code == "invalid_fuse")
    g4c = _cb_open()
    g4c._you["hand"] = [_mk_card("light", 1), _mk_card("light", 2), _mk_card("light", 3)]
    g4c.act("fuse", 950, {"index": 1})
    check("3 张融合 → tier=3", [c.get("tier") for c in g4c._you["hand"]] == [3])
    g4c.act("play_card", 950, {"index": 0})
    check("轻击·精(3) 固定伤害 16", g4c._her["hp"] == MAX_HP - 16)
    g4d = _cb_open()
    g4d._you["hand"] = [_mk_card("shield", 1), _mk_card("shield", 2)]
    g4d.act("fuse", 950, {"index": 0})
    g4d.act("play_card", 950, {"index": 0})
    check("护盾·精(2) = 护盾量 14", g4d._you["shield"] == fused_potency("shield", 2))
    # C6 干扰：随机弃她 1 张
    g5 = _cb_game()
    g5._her["hand"] = [_mk_card("heavy", 1), _mk_card("heal", 2)]
    g5._apply_card("you", _mk_card("disrupt"))
    check("干扰弃她 1 张进她弃牌堆", len(g5._her["hand"]) == 1 and len(g5._her["discard"]) == 1)
    # C7 技能 RNG 分支 + 限用 1 次 + 费用
    g6 = _cb_game([0.1])          # 轮盘 20% 命中
    g6._you["energy"] = 4
    g6._use_skill("you", "roulette")
    check("轮盘 20% → 下一击×2", g6._you["double_mark"] is True
          and g6._you["energy"] == 3 and g6._you["skills_used"]["roulette"] is True)
    try:
        g6._use_skill("you", "roulette")
        check("技能限用 1 次", False)
    except GameError as e:
        check("技能限用 1 次", e.code == "skill_unavailable")
    g7 = _cb_game([0.5])          # 轮盘 50% 无事
    g7._you["energy"] = 4
    g7._use_skill("you", "roulette")
    check("轮盘 50% 无事发生", g7._you["double_mark"] is False and g7._you["hp"] == MAX_HP)
    g8 = _cb_game([0.9])          # 轮盘 30% 自伤 5
    g8._you["energy"] = 4
    g8._use_skill("you", "roulette")
    check("轮盘 30% 自伤 5", g8._you["hp"] == MAX_HP - 5)
    g9 = _cb_game([0.1])          # 孤注一掷 40% 命中 14
    g9._you["energy"] = 4
    g9._use_skill("you", "allin")
    check("孤注一掷 40% → 14 伤", g9._her["hp"] == MAX_HP - 14 and g9._you["energy"] == 2)
    g10 = _cb_game([0.9])         # 孤注一掷 60% 自伤 6（无视护盾）
    g10._you["energy"] = 4
    g10._you["shield"] = SHIELD_POOL
    g10._use_skill("you", "allin")
    check("孤注一掷失手自伤 6（护盾不挡自伤）", g10._you["hp"] == MAX_HP - 6
          and g10._you["shield"] == SHIELD_POOL and g10._you["energy"] == 2)
    g10b = _cb_game([0.1])        # 孤注一掷 vs 护盾量：吸收 6 穿透 8
    g10b._you["energy"] = 4
    g10b._her["shield"] = SHIELD_POOL
    g10b._use_skill("you", "allin")
    check("孤注一掷被护盾吸收 6 穿透 8", g10b._her["hp"] == MAX_HP - 8
          and g10b._her["shield"] == 0)
    # 绝境技
    g11 = _cb_open()
    try:
        g11.act("skill", 950, {"id": "desperate"})
        check("HP>10 绝境未解锁", False)
    except GameError as e:
        check("HP>10 绝境未解锁", e.code == "skill_unavailable")
    g11._you["hp"] = 8
    g11.act("skill", 950, {"id": "desperate"})
    check("绝境解锁：标记+翻倍", g11._you["desperate"] is True
          and g11._you["double_mark"] is True
          and g11.state_payload(950)["you"]["desperate_ready"] is False)
    # C8 绝境回合反噬可致死
    g12 = _cb_game([0.99])
    g12._you["desperate"] = True
    g12._you["hp"] = 1
    fx12 = g12._begin_turn("you")
    check("绝境反噬致死 → 结算 lose", g12.phase == "settled"
          and g12.state_payload(0)["result"] == "lose")
    check("反噬结算 tx_type 合法",
          next(e for e in fx12 if e.get("kind") == "settle")["tx_type"] == "game_lose")
    # C9 命运轮 6 事件 + 收税双死 push
    g13 = _cb_game([0.46])        # int(0.46*12)=5 → frenzy 灵场
    g13._turn_count = 2
    g13._begin_turn("her")
    check("命运轮-狂热灵场（每 3 回合必转）", g13._aura is not None
          and g13._aura["kind"] == "frenzy"
          and g13.state_payload(0)["fortune"]["fresh"] is True
          and g13.state_payload(0)["aura"]["kind"] == "frenzy")
    g14 = _cb_game([0.05])        # 直调 _spin_wheel：int(0.05*12)=0 → tax
    g14._you["hp"] = 3
    g14._her["hp"] = 3
    fx14 = g14._spin_wheel("you")
    check("收税双死 = 平局", g14.phase == "settled" and g14.state_payload(0)["result"] == "push")
    check("收税结算 tx_type 合法",
          next(e for e in fx14 if e.get("kind") == "settle")["tx_type"] == "game_push")
    for _oc, _exp in (("win", "game_win"), ("push", "game_push"), ("lose", "game_lose")):
        _gtx = _cb_open()
        _se = next(e for e in _gtx._settle_effects(_oc) if e.get("kind") == "settle")
        check(f"卡战结算 {_oc} tx_type 合法", _se["tx_type"] == _exp)
    g15 = _cb_game([0.3])         # int(0.3*12)=3 → shield
    g15._spin_wheel("her")
    check("命运轮-圣光庇护（+6 护盾量）", g15._her["shield"] == SHIELD_POOL)
    g16 = _cb_game([0.1, 0.3])    # int(0.1*12)=1 → coin，第二抽 0.3<0.5 → 你回 5
    g16._you["hp"] = 10
    g16._spin_wheel("you")
    check("命运轮-硬币回 5", g16._you["hp"] == 15)
    g16b = _cb_game([0.1, 0.9])   # coin 随机到她
    g16b._her["hp"] = 10
    g16b._spin_wheel("you")
    check("硬币随机方向", g16b._her["hp"] == 15 and g16b._you["hp"] == MAX_HP)
    # C10 决策协议：合法执行 / 非法拒绝 / fallback 启发式
    g17 = _cb_open()
    g17.act("end_turn", 950)      # 正常交棒：她的回合开始（能量+1）已发生
    her_energy = g17._her["energy"]
    fx = g17.apply_dealer_decision({"action": "play_card", "card": 0, "skill": None,
                                    "comment": "接招！"})
    check("她的合法决策执行并回到你的回合", g17.phase == "player_turn"
          and len(g17._her["hand"]) >= 4)
    check("她的轻击扣了你的血", g17._you["hp"] == MAX_HP - 4)   # 溢出脚本 rint(3,4)=4
    check("她的回合开始能量+1", g17._her["energy"] == her_energy)
    check("非法决策（下标越界）被拒",
          g17.is_dealer_decision_legal({"action": "play_card", "card": 99}) is False)
    check("非法决策（未知技能）被拒",
          g17.is_dealer_decision_legal({"action": "end_turn", "skill": "cheat"}) is False)
    check("决策缺卡片字段被拒",
          g17.is_dealer_decision_legal({"action": "play_card"}) is False)
    g18 = _cb_open()
    g18._her["hand"] = [_mk_card("heavy", 1), _mk_card("heal", 2)]
    g18._her["energy"] = 4
    d = g18.dealer_fallback_decision()
    check("兜底：能攻击就打最大的", d["action"] == "play_card" and d["card"] == 0
          and d["skill"] is None)
    g18b = _cb_open()
    g18b._her["hand"] = [_mk_card("heal", 1)]
    g18b._her["energy"] = 1
    g18b._her["hp"] = 10
    check("兜底：残血治疗", g18b.dealer_fallback_decision()["action"] == "play_card")
    g18c = _cb_open()
    g18c._her["hand"] = [_mk_card("shield", 1)]
    g18c._her["energy"] = 0
    check("兜底：没得打就结束回合", g18c.dealer_fallback_decision()["action"] == "end_turn")
    # 合并计费：技能+主行动能量一起校验
    g19 = _cb_open()
    g19._her["hand"] = [_mk_card("light", 1)]
    g19._her["energy"] = 1
    check("合并计费（轮盘1+轻击0=1 可行）",
          g19.is_dealer_decision_legal({"action": "play_card", "card": 0,
                                        "skill": "roulette"}) is True)
    check("合并计费（孤注掷2+轻击0>1 不可行）",
          g19.is_dealer_decision_legal({"action": "play_card", "card": 0,
                                        "skill": "allin"}) is False)
    check("注册表能创建卡战", isinstance(create_game("cardbattle"), CardBattleGame))


def test_cardbattle_contract():
    print("[cardbattle contract]")
    # C12 快照契约：字段表 + 信息公平（T25 模式）
    g = _cb_open()
    pay = g.state_payload(950)
    her_keys = set(pay["her"].keys())
    check("她侧快照无手牌内容字段（信息公平）",
          "hand" not in her_keys and "hand_count" in her_keys
          and her_keys == {"hp", "max_hp", "energy", "max_energy", "shield", "double_mark",
                           "desperate", "skills", "hand_count", "deck",
                           "discard", "played"})
    check("快照顶层字段齐全（v1.2 增量）",
          {"active", "game_type", "phase", "bet", "balance", "bet_min", "bet_max",
           "you", "her", "fortune", "aura", "result", "result_info", "seq",
           "last_event", "wheel_in", "announce"} <= set(pay.keys()))
    check("你侧手牌为结构化对象（v1.3 增 tier）",
          set(pay["you"]["hand"][0].keys()) == {"id", "kind", "cost", "tier",
                                                "name", "desc"})
    check("无命运轮时 fortune 为 null", pay["fortune"] is None)
    # 她的视角文字：有她的手牌，没有你的手牌内容
    txt = g.state_text()
    check("她的文字局面含她的手牌与公开信息（反幻觉标签）",
          "还没打出去的牌" in txt and "轻击" in txt and "用户（你的对手）" in txt)
    # C13 快照往返
    g.act("play_card", 950, {"index": 0})
    g.apply_dealer_decision({"action": "play_card", "card": 0, "skill": None})
    snap = g.to_snapshot()
    g2 = CardBattleGame.from_snapshot(json.loads(json.dumps(snap)))
    check("快照往返状态一致（含牌序与手牌）",
          g2.state_payload(900) == g.state_payload(900)
          and g2._you["hand"] == g._you["hand"] and g2._her["deck"] == g._her["deck"])
    check("快照 JSON 往返一致", g2.to_snapshot() == snap)
    check("重启恢复标记（dealer_turn 才续）",
          CardBattleGame.from_snapshot({**snap, "phase": "dealer_turn"}).dealer_should_act())


class _MockModel:
    """脚本化决策模型：按次序返回回复，记录调用次数。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    async def complete(self, messages, purpose=""):
        self.calls += 1
        await asyncio.sleep(0)
        return self.replies.pop(0) if self.replies else "不是 JSON"


def _persona():
    return {"name": "小樱", "personality": "活泼", "speaking_style": "口语"}


def test_decision_repair_ladder():
    print("[cardbattle repair ladder]")
    from games import commentary
    # C11-L0：宽松解析
    m = _MockModel(['废话 {"action":"hit","comment":"哼"} 废话'])
    d, c = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面"))
    check("L0 宽松解析命中", d == {"action": "hit"} and c == "哼" and m.calls == 1)
    # C11-L1：修复 agent 救回
    m = _MockModel(['我要出牌（这是坏格式）', '{"action":"hit","comment":""}'])
    d, _ = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    check("L1 修复 agent 救回坏格式", d == {"action": "hit"} and m.calls == 2)
    # C11-L1 关闭 → L2 重发救回（重试 1 次 = 初次 + 1 次重发，共 2 调）
    m = _MockModel(['坏', '{"action":"stand"}'])
    d, _ = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面",
                                              repair_enabled=False, retry=1))
    check("L2 重发救回（重试 1 次）", d == {"action": "stand"} and m.calls == 2)
    # C11-L3：全失败 → None（引擎兜底），重试 0 时只调 2 次
    m = _MockModel(['坏', '坏'])
    d, c = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    check("全失败返回 None（走程序兜底）", d is None and c is None and m.calls == 2)
    # 卡战决策解析：动作枚举/字符串数字/技能枚举/注释提取
    m = _MockModel(['{"action":"play_card","card":"2","skill":"roulette","comment":"梭哈！"}'])
    d, c = asyncio.run(commentary.game_decide("cardbattle", lambda: m, _persona(), "局面"))
    check("卡战决策解析（字符串数字/技能/extra_cards/fuse）",
          d == {"action": "play_card", "card": 2, "extra_cards": [],
                "skill": "roulette", "fuse": None} and c == "梭哈！")
    m = _MockModel(['{"action":"play_card","card":"0","fuse":"1","skill":null}'])
    d, _ = asyncio.run(commentary.game_decide("cardbattle", lambda: m, _persona(), "局面"))
    check("fuse 字符串数字解析", d == {"action": "play_card", "card": 0,
                                      "extra_cards": [], "skill": None, "fuse": 1})
    m = _MockModel(['{"action":"play_card","card":0,"skill":"炸弹"}'])
    d, _ = asyncio.run(commentary.game_decide("cardbattle", lambda: m, _persona(), "局面"))
    check("未知技能整体解析失败", d is None)
    m = _MockModel(['{"action":"end_turn","card":null,"skill":null,"comment":"NO_TALK"}'])
    d, c = asyncio.run(commentary.game_decide("cardbattle", lambda: m, _persona(), "局面"))
    check("NO_TALK = 沉默（comment None）", d is not None and c is None)
    # 形状非法但 JSON 合法：仍交给引擎规则校验兜底（这里只验解析层放行形状）
    d, _ = commentary._parse_cardbattle('{"action":"end_turn","card":null}')
    check("end_turn 无需 card 字段", d is not None)


def test_decision_transport_error_ladder():
    """批2：首调传输型异常（超时/网络）不再整梯上抛——跳过 L1 修复（网络错
    没有可修的坏输出）直接 L2 原样重发（retry 次），仍败 L3 兜底 (None, None)；
    HTTP 状态错（ProviderHTTPError）不算传输型，保持既有 raise 路径不重发；
    解析失败路径（L0→L1→L2→L3）回归不变。"""
    print("[decision transport ladder]")
    from games import commentary
    from models.base import ProviderHTTPError

    class _TransportMock:
        """前 raise_n 次 complete 抛 TimeoutError（传输型），之后按脚本回；
        记录调用次数与每次收到的 messages（断言重发=原样，不带解析提示语）。"""

        def __init__(self, raise_n, replies=()):
            self.raise_n = raise_n
            self.replies = list(replies)
            self.calls = 0
            self.seen_msgs = []

        async def complete(self, messages, purpose=""):
            self.calls += 1
            self.seen_msgs.append([dict(m) for m in messages])
            if self.calls <= self.raise_n:
                raise TimeoutError("模拟网络超时")
            return self.replies.pop(0) if self.replies else "不是 JSON"

    # 首调超时 → 跳过 L1 → L2 原样重发救回（retry=1：初次+1 重发=2 调）
    m = _TransportMock(1, ['{"action":"hit","comment":"好"}'])
    d, c = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面"))
    check("首调超时 → L2 重发救回", d == {"action": "hit"} and c == "好" and m.calls == 2)
    check("传输型重发=原样 messages（无'无法解析'提示语）",
          m.seen_msgs[1] == m.seen_msgs[0], str(m.seen_msgs[1]))

    # 重发仍超时 → L3 兜底 (None,None)，不再向上抛（旧代码首调即 raise 整梯跳过）
    m = _TransportMock(99)
    d, c = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面"))
    check("重发仍超时 → L3 兜底 (None,None)", d is None and c is None and m.calls == 2)

    # HTTP 状态错不算传输型：首调即 raise → game_decide 兜底，不进 L2 重发
    class _HTTPMock:
        def __init__(self):
            self.calls = 0

        async def complete(self, messages, purpose=""):
            self.calls += 1
            raise ProviderHTTPError(401, "HTTP 401: bad key")

    m = _HTTPMock()
    d, c = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面"))
    check("HTTP 401 非传输型 → 不重发（保持既有路径）",
          d is None and c is None and m.calls == 1)

    # 解析失败路径不变（回归）：坏格式仍走 L0→L1→L2→L3（retry=1 共 3 调）
    m = _MockModel(['坏', '坏'])
    d, c = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=1))
    check("解析失败路径不变（L1+L2 共 3 调后兜底）",
          d is None and c is None and m.calls == 3)


def test_schema_hint_by_kind():
    """B1（2026-10-04）：L1 修复 agent 的 schema_hint 按 kind 分发。
    旧三元只特判 pachinko/fishing，binary/match3 全落 _CARD_FORMAT——修复 agent
    被引导按卡战六字段修 21点/消除决策，而 _parse_binary 只认 action∈hit/stand，
    修复大概率无效直接掉 L3 规则兜底（她被程序代打）。
    端到端断言：坏格式首调触发 L1，抓修复 agent 的 system 消息（=
    _REPAIR_SYSTEM + 目标格式），三种形状各自拿到对应格式提示、且修复输出被
    对应 parse 接受（决策非 None）；pachinko/fishing 既有特判回归锁；
    _SCHEMA_HINTS 键集与 _DECIDERS 一致（新增桌忘登记格式先红此断言）。"""
    print("[schema hint by kind]")
    from games import commentary

    class _SpyModel:
        """脚本化决策模型：记录每次 complete 收到的 messages（seen[0]=决策首调、
        seen[1]=L1 修复调），按次序回。"""

        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = 0
            self.seen = []

        async def complete(self, messages, purpose=""):
            self.calls += 1
            self.seen.append([dict(m) for m in messages])
            await asyncio.sleep(0)
            return self.replies.pop(0) if self.replies else "不是 JSON"

    def _repair_system(m):
        return m.seen[1][0]["content"]

    # binary（21点）：修复提示=两选一形状（含 hit/stand 样例，无卡战/编号/钓区字段）
    m = _SpyModel(['我要牌（坏格式）', '{"action":"hit","comment":"哼"}'])
    d, _ = asyncio.run(commentary.game_decide("binary", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    s = _repair_system(m)
    check("binary 修复提示=21点两选一形状（修复输出被 _parse_binary 接受）",
          d == {"action": "hit"} and m.calls == 2
          and '"action":"hit"' in s and '"action":"stand"' in s
          and "extra_cards" not in s and '"pick"' not in s and '"zone"' not in s, s)

    # match3（消除战斗）：修复提示=候选编号制形状（swap+pick / ult）
    m = _SpyModel(['坏', '{"action":"swap","pick":2,"comment":"看我的"}'])
    d, _ = asyncio.run(commentary.game_decide("match3", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    s = _repair_system(m)
    check("match3 修复提示=候选编号形状（修复输出被 _match3_parse 接受）",
          d == {"action": "swap", "pick": 2} and m.calls == 2
          and '"pick"' in s and '"action":"ult"' in s
          and "extra_cards" not in s and '"zone"' not in s
          and '"action":"hit"' not in s, s)

    # cardbattle（卡战）：修复提示=卡战六字段（回归锁：旧默认形态不丢）
    m = _SpyModel(['坏', '{"action":"play_card","card":0,"comment":""}'])
    d, _ = asyncio.run(commentary.game_decide("cardbattle", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    s = _repair_system(m)
    check("cardbattle 修复提示=卡战六字段（回归锁）",
          d is not None and m.calls == 2
          and "extra_cards" in s and "fuse" in s and "roulette" in s
          and '"action":"stand"' not in s and '"zone"' not in s, s)

    # pachinko（弹珠台）：既有特判回归锁（摆钉形状）
    m = _SpyModel(['坏', '{"pick":1,"say":"哼"}'])
    d, _ = asyncio.run(commentary.game_decide("pachinko", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    s = _repair_system(m)
    check("pachinko 修复提示=摆钉形状（回归锁）",
          d == {"pick": 1, "say": "哼"} and m.calls == 2
          and '"pick"' in s and "1~3" in s
          and "extra_cards" not in s and '"zone"' not in s, s)

    # fishing（钓鱼）：既有特判回归锁（钓区形状）
    m = _SpyModel(['坏', '{"zone":"deep","say":"上钩吧"}'])
    d, _ = asyncio.run(commentary.game_decide("fishing", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    s = _repair_system(m)
    check("fishing 修复提示=钓区形状（回归锁）",
          d == {"zone": "deep", "say": "上钩吧"} and m.calls == 2
          and '"zone"' in s and "shallow" in s and "deep" in s
          and "extra_cards" not in s, s)

    # 单源总断言：_SCHEMA_HINTS 覆盖 _DECIDERS 全部键且逐一映射到格式常量本体
    check("_SCHEMA_HINTS 键集与 _DECIDERS 一致且映射正确",
          set(commentary._SCHEMA_HINTS) == set(commentary._DECIDERS)
          and commentary._SCHEMA_HINTS["binary"] is commentary._BINARY_FORMAT
          and commentary._SCHEMA_HINTS["cardbattle"] is commentary._CARD_FORMAT
          and commentary._SCHEMA_HINTS["match3"] is commentary._MATCH3_FORMAT
          and commentary._SCHEMA_HINTS["pachinko"] is commentary._PACHINKO_FORMAT
          and commentary._SCHEMA_HINTS["fishing"] is commentary._FISHING_FORMAT
          and commentary._SCHEMA_HINTS["dice"] is commentary._DICE_FORMAT)


def test_dice_decision_parse():
    """G7 批2：骰子对决决策解析（G7 §4.1）。
    形状 {"pick":1|2|3,"say":...}；L0 宽松解析（数字字符串/choice 变体键），
    缺字段/范围外/布尔/非整数 → None 走修复阶梯与引擎兜底；say 缺失/NO_TALK → 沉默。"""
    print("[dice decision parse]")
    from games import commentary

    # 合法 pick 1/2/3
    for n in (1, 2, 3):
        d, c = commentary._dice_parse(f'{{"pick":{n},"say":"放话{n}"}}')
        check(f"合法 pick {n}", d == {"pick": n, "say": f"放话{n}"} and c == f"放话{n}", str(d))
    # pick 字符串数字容错
    d, c = commentary._dice_parse('{"pick":"2","say":"哼"}')
    check("pick 字符串数字容错", d == {"pick": 2, "say": "哼"} and c == "哼", str(d))
    # 变体键 choice 容错
    d, _ = commentary._dice_parse('{"choice":3,"say":""}')
    check("choice 变体键兼容", d == {"pick": 3, "say": None}, str(d))
    # say 缺失 → 决策在、comment None
    d, c = commentary._dice_parse('{"pick":1}')
    check("say 缺失：决策生效、沉默", d == {"pick": 1, "say": None} and c is None, str(d))
    # NO_TALK = 沉默
    d, c = commentary._dice_parse('{"pick":1,"say":"NO_TALK"}')
    check("say=NO_TALK → comment None", d is not None and c is None, str(d))
    # comment 键也接受（pachinko 同款双通道）
    d, c = commentary._dice_parse('{"pick":2,"comment":"顺带一句"}')
    check("comment 键回退兼容", d == {"pick": 2, "say": "顺带一句"} and c == "顺带一句", str(d))
    # 非法：缺 pick 字段
    check("缺 pick 字段 → 非法", commentary._dice_parse('{"say":"哼"}') is None)
    # 非法值：范围外 / 布尔 / 浮点 / 非数字串
    for bad in ('{"pick":0,"say":""}', '{"pick":4,"say":""}', '{"pick":"5","say":""}',
                '{"pick":true,"say":""}', '{"pick":1.5,"say":""}', '{"pick":"abc","say":""}'):
        check(f"非法取值 → 非法: {bad}", commentary._dice_parse(bad) is None)
    # 非法：非 JSON / JSON 数组
    check("非 JSON 文本 → 非法", commentary._dice_parse("我要全力压上") is None)
    check("JSON 数组 → 非法", commentary._dice_parse('[1,2,3]') is None)

    # 端到端：桩模型合法决策一次命中；坏格式走阶梯后兜底 (None,None)
    m = _MockModel(['{"pick":3,"say":"赌一把"}'])
    d, c = asyncio.run(commentary.game_decide("dice", lambda: m, _persona(), "局面"))
    check("dice game_decide 桩模型命中",
          d == {"pick": 3, "say": "赌一把"} and c == "赌一把" and m.calls == 1)
    m = _MockModel(['坏', '坏'])
    d, c = asyncio.run(commentary.game_decide("dice", lambda: m, _persona(), "局面",
                                              repair_enabled=True, retry=0))
    check("dice 全失败 → (None,None) 引擎兜底", d is None and c is None and m.calls == 2)


def test_dice_comment_pools_and_fairness():
    """G7 批2：6 个台词事件池非空、事件名在 FALLBACK_LINES/_EVENT_DESC 双登记；
    信息公平：决策 prompt 模板不含用户白骰点数与槽位（公开信息只来自引擎
    state_text 注入，commentary 模板自身不泄露暗摆，G7 §4.1/§11-3）。"""
    print("[dice comment pools & fairness]")
    from games import commentary

    events = ["dice:roll", "dice:ready", "dice:reveal", "dice:flip",
              "dice:edge", "dice:settle"]
    for ev in events:
        check(f"{ev} 兜底池非空", len(commentary.FALLBACK_LINES.get(ev, [])) >= 3)
        check(f"{ev} 事件描述已登记", ev in commentary._EVENT_DESC)
        check(f"{ev} 兜底可抽一条", bool(commentary._fallback(ev)))

    # 注册表一致性：dice 三套登记齐全，schema hint 映射格式常量本体
    check("dice 已登记决策解析器", "dice" in commentary._DECIDERS)
    check("dice 已登记 prompt 构建器", "dice" in commentary._PROMPT_BUILDERS)
    check("dice schema_hint 指向 _DICE_FORMAT",
          commentary._SCHEMA_HINTS.get("dice") is commentary._DICE_FORMAT)

    # 信息公平：用引擎口径的公开局面（红骰/中线/回合倍率/候选语义/剩余拨骰，
    # 无用户暗摆点数与槽位）走一遍 prompt 拼装，模板与透出文本都不得含暗摆泄露。
    public_state = (
        "=== 骰子对决 · 公开局面 ===\n"
        "第 3/30 回合 · 倍率×1 · 中线标记 +2（距你端 8 格 / 距她端 12 格）\n"
        "红骰：你 4 · 她 3 · 双方剩余拨骰各 2\n"
        "1. 全力压上：行动点全堆攻槽\n"
        "2. 稳一手：防槽优先，余量进攻\n"
        "3. 赌一把：翻最低点白骰后全堆攻"
    )
    sys_prompt, user_prompt = commentary._dice_prompts(_persona(), public_state, "moderate")
    full = sys_prompt + "\n" + user_prompt
    leaked = ["用户的白骰", "用户白骰", "你的白骰", "用户槽位", "白骰点数明细",
              "你摆进哪颗", "暗牌点数"]
    for token in leaked:
        check(f"prompt 不含泄露词「{token}」", token not in full, full)
    # 公开信息确实透进 prompt（state_text 未被模板吞掉）
    check("公开红骰/中线/候选透进 prompt",
          "红骰" in user_prompt and "中线" in user_prompt and "全力压上" in user_prompt,
          user_prompt)


def test_cardbattle_service():
    print("[cardbattle service]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_cb_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    async def scenario():
        st = await svc.start("cardbattle")
        check("卡战开局进入下注阶段", st["phase"] == "betting" and st["game_type"] == "cardbattle")
        try:
            await svc.start("cardbattle")
            check("单例 Gate 跨游戏生效", False)
        except GameError as e:
            check("单例 Gate 跨游戏生效", e.code == "game_conflict")

        st = await svc.bet(100)
        check("下注扣款", st["balance"] == 900 and st["phase"] == "player_turn")
        # 固定双方手牌（服务层用真实随机 rng，这里换成确定牌序便于断言）
        engine = svc._engine
        engine._you["hand"] = [_mk_card("light", 901), _mk_card("light", 902)]
        engine._her["hand"] = [_mk_card("light", 903), _mk_card("heavy", 904),
                               _mk_card("heal", 905)]
        # 模型缺席 → 出牌后结束回合，她的回合走程序兜底并标 fallback
        await svc.action("play_card", {"index": 0})
        check("多牌：出牌不交棒（仍在你的回合）",
              svc.state_payload()["phase"] == "player_turn")
        st = await svc.action("end_turn")
        check("她的回合自动执行（模型缺席→兜底）", st["phase"] == "player_turn")
        her_rounds = rows(reader, "SELECT * FROM game_rounds WHERE actor='her'")
        check("她的兜底出牌有审计", len(her_rounds) >= 1)
        check("兜底动作标 fallback", all(r["fallback"] == 1 for r in her_rounds))

        # 清掉第 3 回合命运轮的随机灵场（击杀场景需要确定性）
        engine._aura = None

        # 用户技能：绝境（先压 HP 再解锁）
        engine._you["hp"] = 8
        st = await svc.action("skill", {"id": "desperate"})
        check("用户绝境技能生效", engine._you["desperate"] is True
              and engine._you["double_mark"] is True)

        # 击倒她结算：押注 100 → payout 200 → 余额 900+200=1100
        engine._her["hp"] = 3
        engine._you["energy"] = 4
        engine._you["hand"] = [{"id": 998, "kind": "heavy"}]
        st = await svc.action("play_card", {"index": 0})
        check("重击击倒 → settle win", st["phase"] == "settled" and st["result"] == "win")
        check("结算入账一致", st["result_info"]["payout"] == 200 and st["balance"] == 1100)
        check("game_end 事件落库",
              len(rows(reader, "SELECT * FROM events WHERE type='game_end'")) == 1)
        mems = rows(reader, "SELECT content FROM memories WHERE content LIKE '%卡牌战斗%'")
        check("记忆只收结果级一条（聚合文案）", len(mems) == 1 and "玩了一局" in mems[0]["content"] and "金币" in mems[0]["content"])
        txs = rows(reader, "SELECT type, amount FROM transactions ORDER BY id")
        check("流水链（下注-100 + 赢局 +200）",
              [(t["type"], t["amount"]) for t in txs] ==
              [("game_bet", -100), ("game_win", 200)])

        # 结算幂等：重放被守卫拦截
        before = economy.balance()
        replay = engine._settle_effects("win")
        await svc._process(replay)
        check("重放结算被守卫拦截", economy.balance() == before
              and len(rows(reader, "SELECT * FROM events WHERE type='game_end'")) == 1)

        # 放弃 = 退款（余额 1100 - 押 40 + 退 40 = 1100）
        svc.close_if_idle()
        await svc.start("cardbattle")
        await svc.bet(40)
        st = await svc.abandon()
        check("放弃退还押注", st["balance"] == 1100)
        refunds = rows(reader, "SELECT * FROM transactions WHERE type='game_refund'")
        check("退款流水带 source_event_id", len(refunds) == 1
              and refunds[0]["source_event_id"] is not None)

        # 修复阶梯接线：模型总说胡话 → 兜底执行且不卡局
        svc.close_if_idle()
        svc.model_getter = lambda: _MockModel(["喵"] * 6)
        await svc.start("cardbattle")
        await svc.bet(20)
        st = await svc.action("end_turn")
        check("胡话模型 → 兜底不卡局", st["phase"] == "player_turn")
        svc.model_getter = lambda: None

        # 崩溃恢复：卡战 player_turn 快照
        engine = svc._engine
        snap = json.dumps(engine.to_snapshot())
        writer.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet, snapshot) "
            "VALUES ('cardbattle', 'player_turn', ?, ?)", (engine.db_bet, snap)))
        svc2, _, reader2, economy2, _ = make_service(tmpdir)
        check("重启恢复卡战对局", svc2._engine is not None
              and svc2._engine.game_type == "cardbattle"
              and svc2._engine.phase == "player_turn")
        st2 = svc2.state_payload()
        check("恢复后手牌一致", st2["you"]["hand"] == engine.state_payload(0)["you"]["hand"])
        await svc2.abandon()

    asyncio.run(scenario())

    import sqlite3
    conn = sqlite3.connect(os.path.join(tmpdir, "test.db"))
    check("卡战 DB integrity ok", conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    conn.close()



def test_cardbattle_v12():
    """v1.2（2026-08-30 二轮反馈）：命运灵场 12 事件 / 禁牌 / 混乱 / 生命链接 / 终局加速。"""
    print("[cardbattle v1.2]")
    # W1 禁牌：诅咒之地禁盾 / 枯竭之地禁疗 / 停战协定禁攻
    g = _cb_open()
    g._you["hand"] = [_mk_card("shield", 951), _mk_card("heal", 952), _mk_card("light", 953)]
    g._you["energy"] = 4
    g._aura = {"kind": "ban_shield", "name": "诅咒之地", "desc": "无法使用护盾牌"}
    try:
        g.act("play_card", 950, {"index": 0})
        check("诅咒之地禁盾被拒", False)
    except GameError as e:
        check("诅咒之地禁盾被拒", e.code == "card_banned")
    g._aura = {"kind": "ban_heal", "name": "枯竭之地", "desc": "无法使用治疗牌"}
    try:
        g.act("play_card", 950, {"index": 1})
        check("枯竭之地禁疗被拒", False)
    except GameError as e:
        check("枯竭之地禁疗被拒", e.code == "card_banned")
    g._aura = {"kind": "ban_attack", "name": "停战协定", "desc": "无法使用攻击牌"}
    try:
        g.act("play_card", 950, {"index": 2})
        check("停战协定禁攻被拒", False)
    except GameError as e:
        check("停战协定禁攻被拒", e.code == "card_banned")
    check("禁牌不耗能量不进弃牌堆", g._you["energy"] == 4 and len(g._you["hand"]) == 3)
    g._aura = {"kind": "ban_shield", "name": "诅咒之地", "desc": "无法使用护盾牌"}
    g._her["hand"] = [_mk_card("shield", 961)]
    g._her["energy"] = 4
    check("她的禁牌决策整体非法", g.is_dealer_decision_legal(
        {"action": "play_card", "card": 0, "extra_cards": []}) is False)
    # W2 混乱漩涡：任何牌额外 2~5 伤害
    g2 = _cb_open([0.0])   # chaos tick roll = 2（rint(2,5) 取下限）
    g2._you["hand"] = [_mk_card("shield", 971)]
    g2._you["energy"] = 4
    g2._aura = {"kind": "chaos", "name": "混乱漩涡", "desc": "任何牌额外 2~5 伤害"}
    g2._her["hp"] = 20
    g2.act("play_card", 950, {"index": 0})
    check("混乱漩涡：护盾牌也带 2~5 伤害", g2._her["hp"] == 18
          and g2._you["shield"] == SHIELD_POOL)
    # W3 终局加速：第 9 回合触发，上限 6 且双方回满
    g3 = _cb_game([0.99])
    g3._turn_count = 8
    g3._you["energy"] = 1
    g3._her["energy"] = 2
    g3._begin_turn("you")     # 第 9 回合
    check("终局加速触发", g3._ramped is True
          and g3._you["energy"] == RAMP_CAP and g3._her["energy"] == RAMP_CAP
          and g3.state_payload(0)["you"]["max_energy"] == RAMP_CAP)
    check("加速只触发一次", g3._begin_turn("her") is not None
          and g3._turn_count == 10 and g3._her["energy"] == RAMP_CAP)
    # 能量涌动受动态上限约束
    g3._you["energy"] = RAMP_CAP
    g3._spin_wheel.__doc__  # noqa: B018
    g3b = _cb_game([0.2, 0.5])   # surge：int(0.2*12)=2
    g3b._ramped = True
    g3b._you["energy"] = RAMP_CAP
    g3b._spin_wheel("you")
    check("涌动不超动态上限", g3b._you["energy"] == RAMP_CAP)
    # W4 生命链接下孤注一掷也治疗
    g4 = _cb_open([0.1])
    g4._you["energy"] = 4
    g4._her["hp"] = 12
    g4._aura = {"kind": "life_link", "name": "生命链接", "desc": "攻击治疗对方"}
    g4._use_skill("you", "allin")
    check("生命链接：孤注一掷治疗她 14", g4._her["hp"] == 26 and g4._you["hp"] == MAX_HP)
    # W5 灵场替换：新转盘替换旧灵场；即时事件清空灵场
    g5 = _cb_game([0.5])         # int(0.5*12)=6 → weaken 灵场
    g5._aura = {"kind": "chaos", "name": "混乱漩涡", "desc": "x"}
    g5._spin_wheel("you")
    check("新灵场替换旧灵场", g5._aura["kind"] == "weaken")
    g5b = _cb_game([0.05])       # tax 即时事件
    g5b._aura = {"kind": "chaos", "name": "混乱漩涡", "desc": "x"}
    g5b._you["hp"] = g5b._her["hp"] = 20
    g5b._spin_wheel("you")
    check("即时事件清空灵场", g5b._aura is None)
    # W6 fallback 跳过禁牌
    g6 = _cb_open()
    g6._her["hand"] = [_mk_card("heavy", 981), _mk_card("light", 982)]
    g6._her["energy"] = 6
    g6._aura = {"kind": "ban_attack", "name": "停战协定", "desc": "禁攻"}
    d = g6.dealer_fallback_decision()
    check("停战协定下兜底不出攻击", d["action"] == "end_turn")
    # W7 state_text 携带灵场说明
    txt = g.state_text()
    check("她的文字局面含灵场说明", "命运灵场" in txt)

def test_cardbattle_v11():
    """v1.1 反馈调优（2026-08-30）：多牌递增 / extra_cards / 重骰 / 命运轮节奏 / announce。"""
    print("[cardbattle v1.1]")
    # N1 多牌递增：出牌不交棒，第 k 张 = 印刷费用 + (k-1)
    g = _cb_open()
    g._you["hand"] = [_mk_card("light", 901), _mk_card("light", 902), _mk_card("light", 903)]
    g._you["energy"] = 4
    g.act("play_card", 950, {"index": 0})            # 第 1 张：0⚡
    check("多牌：出牌后仍在你的回合", g.phase == "player_turn"
          and g.state_payload(950)["you"]["played"] == 1)
    g.act("play_card", 950, {"index": 0})            # 第 2 张：0+1=1⚡
    check("第 2 张递增 +1（能量 4→3）", g._you["energy"] == 3
          and g.state_payload(950)["you"]["played"] == 2)
    try:
        g._you["energy"] = 0
        g.act("play_card", 950, {"index": 0})        # 第 3 张：0+2=2⚡ > 0
        check("递增费用不足被拒", False)
    except GameError as e:
        check("递增费用不足被拒", e.code == "card_unaffordable")
    g.act("end_turn", 950)
    check("结束回合交棒且计数清零", g.phase == "dealer_turn")
    g.apply_dealer_decision({"action": "end_turn", "card": None, "extra_cards": []})
    check("新回合 played 归零", g.state_payload(950)["you"]["played"] == 0)
    # N2 extra_cards 合法性
    g2 = _cb_open()
    g2._her["hand"] = [_mk_card("light", 911), _mk_card("light", 912), _mk_card("heavy", 913)]
    g2._her["energy"] = 6
    ok = {"action": "play_card", "card": 0, "extra_cards": [1], "skill": None}
    check("连出合法（轻击+轻击=0+1⚡）", g2.is_dealer_decision_legal(ok) is True)
    check("连出非法（重复下标）",
          g2.is_dealer_decision_legal({"action": "play_card", "card": 0,
                                       "extra_cards": [0]}) is False)
    check("连出非法（非出牌主行动）",
          g2.is_dealer_decision_legal({"action": "end_turn", "card": None,
                                       "extra_cards": [1]}) is False)
    g2._her["energy"] = 1
    check("连出非法（累计能量不够：0+1+2+2=5>1）",
          g2.is_dealer_decision_legal({"action": "play_card", "card": 2,
                                       "extra_cards": [0, 1]}) is False)
    # N3 她的连出执行：一次决策打两张，回合结束
    g3 = _cb_open()
    g3.act("end_turn", 950)   # 交给她
    g3._her["hand"] = [_mk_card("light", 921), _mk_card("light", 922)]
    g3._her["energy"] = 4
    hp_before = g3._you["hp"]
    fx = g3.apply_dealer_decision({"action": "play_card", "card": 0,
                                   "extra_cards": [1], "skill": None})
    check("她的连出两张都生效", g3._you["hp"] == hp_before - 8)
    check("她的回合结束（她的 played 在她下回合开始时才清零）",
          g3.phase == "player_turn" and g3.state_payload(950)["her"]["played"] == 2)
    check("连出产生两条出牌审计",
          len([e for e in fx if e.get("kind") == "round" and e.get("action") == "play_card"]) == 2)
    # N4 命运重骰
    g4 = _cb_open()
    try:
        g4.act("skill", 950, {"id": "reroll"})
        check("无命运事件时重骰被拒", False)
    except GameError as e:
        check("无命运事件时重骰被拒", e.code == "skill_unavailable")
    g4._fortune = {"event": "coin", "name": "命运硬币", "desc": "随机一方回复 5 HP", "fresh": True}
    g4._you["energy"] = 2
    fx = g4.act("skill", 950, {"id": "reroll"})
    check("重骰替换命运事件且扣费", g4._you["skills_used"]["reroll"] is True
          and g4._you["energy"] == 1 and g4._fortune["fresh"] is True)
    try:
        g4.act("skill", 950, {"id": "reroll"})
        check("重骰限用一次", False)
    except GameError:
        check("重骰限用一次", True)
    check("重骰有 announce", g4._announce is not None and g4._announce["kind"] == "wheel")
    # 命运事件回合结束失效
    g4b = _cb_open()
    g4b._fortune = {"event": "coin", "name": "x", "desc": "x", "fresh": True}
    g4b.act("end_turn", 950)
    check("命运事件随回合结束失效", g4._fortune_fresh() is True and g4b._fortune["fresh"] is False)
    # N5 命运轮节奏：第 1/2 回合不转，第 3 回合必转
    g5 = _cb_game([])
    fx1 = g5._begin_turn("you")     # 第 1 回合
    fx2 = g5._begin_turn("her")     # 第 2 回合
    check("前两回合不转盘", g5._fortune is None
          and not any(e.get("action") == "wheel" for e in fx1 + fx2 if e.get("kind") == "round"))
    g5._begin_turn("you")           # 第 3 回合 → 必转
    check("第 3 回合必转盘", g5._fortune is not None and g5._fortune["fresh"] is True)
    # N6 announce：攻击/技能写入且进快照
    g6 = _cb_open()
    g6._you["hand"] = [_mk_card("light", 931)]
    g6.act("play_card", 950, {"index": 0})
    check("攻击写入 announce", g6._announce is not None
          and "伤害" in g6._announce["text"]
          and g6.state_payload(950)["announce"]["kind"] == "attack")
    # N7 fallback 连击
    g7 = _cb_open()
    g7._her["hand"] = [_mk_card("light", 941), _mk_card("light", 942), _mk_card("heavy", 943)]
    g7._her["energy"] = 6
    d = g7.dealer_fallback_decision()
    check("兜底优先打最大攻击并可连击",
          d["card"] == 2 and d["extra_cards"] == [0, 1]  # heavy(2) → light(0+1) → light(0+2)
          and d["action"] == "play_card" and d["skill"] is None)
    check("兜底决策自身合法", g7.is_dealer_decision_legal(d) is True)


def test_cardbattle_v13():
    """v1.3（2026-09-11 用户定案）：手牌融合 / 护盾量池 / 删偷看轻击+1 /
    她的 fuse 决策协议 / 斩杀融合兜底。"""
    print("[cardbattle v1.3]")
    # F1 卡池：删偷看、轻击 7，总数仍 20
    check("v1.3 卡池（无偷看，轻击 7，共 20）",
          "peek" not in CARD_DEFS and CARD_DEFS["light"]["count"] == 7
          and sum(d["count"] for d in CARD_DEFS.values()) == 20)
    # F2 她的融合决策：fuse 后主行动下标由精版顶替
    g = _cb_open()
    g.act("end_turn", 950)
    g._her["hand"] = [_mk_card("light", 1), _mk_card("light", 2)]
    g._her["energy"] = 1
    d = {"action": "play_card", "card": 0, "extra_cards": [], "skill": None, "fuse": 0}
    check("她的融合决策合法", g.is_dealer_decision_legal(d) is True)
    hp0 = g._you["hp"]
    g.apply_dealer_decision(d)
    check("融合后精版顶替主行动打出（10 伤）", g._you["hp"] == hp0 - 10
          and g.phase == "player_turn")
    # F3 融合决策非法形态：fuse 越界 / 精版 / 单张
    g2 = _cb_open()
    g2.act("end_turn", 950)
    g2._her["hand"] = [_mk_card("light", 1), _mk_card("heavy", 2)]
    check("fuse 越界非法", g2.is_dealer_decision_legal(
        {"action": "end_turn", "card": None, "extra_cards": [], "skill": None,
         "fuse": 5}) is False)
    check("单张组 fuse 非法", g2.is_dealer_decision_legal(
        {"action": "end_turn", "card": None, "extra_cards": [], "skill": None,
         "fuse": 0}) is False)
    # F4 兜底斩杀融合：重击×2 精版 18 ≥ HP+护盾量
    g3 = _cb_open()
    g3._her["hand"] = [_mk_card("heavy", 1), _mk_card("heavy", 2)]
    g3._her["energy"] = 2
    g3._you["hp"] = 17
    g3.act("end_turn", 950)   # 交棒（她的回合开始抽 2 张，重击仍在组内）
    d3 = g3.dealer_fallback_decision()
    check("兜底斩杀融合且自身合法", d3.get("fuse") is not None
          and g3.is_dealer_decision_legal(d3) is True)
    hp1 = g3._you["hp"]
    g3.apply_dealer_decision(d3)
    check("斩杀融合执行：重击·精 18", g3._you["hp"] == max(0, hp1 - 18))
    # F4b 差一点不斩杀就不融（保守）
    g3b = _cb_open()
    g3b._her["hand"] = [_mk_card("heavy", 1), _mk_card("heavy", 2)]
    g3b._her["energy"] = 2
    g3b._you["hp"] = 25
    check("不满足斩杀不融合", g3b.dealer_fallback_decision().get("fuse") is None)
    # F5 灵场：融合不被禁，产物按 kind 受禁
    g4 = _cb_open()
    g4._you["hand"] = [_mk_card("light", 1), _mk_card("light", 2)]
    g4._aura = {"kind": "ban_attack", "name": "停战协定", "desc": "无法使用攻击牌"}
    g4.act("fuse", 950, {"index": 0})
    check("停战协定不阻止融合", any(c.get("tier") == 2 for c in g4._you["hand"]))
    try:
        g4.act("play_card", 950, {"index": 0})
        check("精版攻击仍被灵场禁", False)
    except GameError as e:
        check("精版攻击仍被灵场禁", e.code == "card_banned")
    # F6 干扰·精：弃 2 张
    g5 = _cb_open()
    g5._you["hand"] = [_mk_card("disrupt", 1), _mk_card("disrupt", 2)]
    g5._you["energy"] = 4
    g5._her["hand"] = [_mk_card("light", 11), _mk_card("heavy", 12), _mk_card("heal", 13)]
    g5.act("fuse", 950, {"index": 0})
    g5.act("play_card", 950, {"index": 0})
    check("干扰·精(2) 弃她 2 张", len(g5._her["hand"]) == 1 and len(g5._her["discard"]) == 2)
    # F7 护盾量池叠加：两张护盾 = 12
    g6 = _cb_open()
    g6._you["hand"] = [_mk_card("shield", 1), _mk_card("shield", 2)]
    g6._you["energy"] = 4
    g6.act("play_card", 950, {"index": 0})
    g6.act("play_card", 950, {"index": 0})
    check("护盾量池叠加", g6._you["shield"] == SHIELD_POOL * 2)
    # F8 完全吸收：护盾 6 挡下轻击 4
    g6b = _cb_open()
    g6b._you["shield"] = SHIELD_POOL
    g6b._her["hand"] = [_mk_card("light", 21)]
    g6b._phase = "dealer_turn"   # 直接过到她的决策（跳过回合开始抽牌保确定性）
    g6b.apply_dealer_decision({"action": "play_card", "card": 0, "extra_cards": [],
                               "skill": None})
    check("护盾完全吸收不掉血", g6b._you["hp"] == MAX_HP
          and g6b._you["shield"] == SHIELD_POOL - 4)
    # F9 state_text：融合规则与她能看到的护盾量
    g7 = _cb_open()
    g7.act("end_turn", 950)
    txt = g7.state_text()
    check("她的回合提示含融合规则", "fuse" in txt and "·精" in txt)
    g7._you["shield"] = SHIELD_POOL
    check("护盾量进她的局面文字", f"护盾量{SHIELD_POOL}" in g7.state_text())
    # F10 快照往返：精版 tier 保留
    g8 = _cb_open()
    g8._you["hand"] = [_mk_card("light", 1), _mk_card("light", 2)]
    g8.act("fuse", 950, {"index": 0})
    g9 = CardBattleGame.from_snapshot(g8.to_snapshot())
    check("精版快照往返一致", g9.state_payload(0)["you"]["hand"]
          == g8.state_payload(0)["you"]["hand"])


def test_match3_service():
    """消除战斗 v2（双棋盘）service 级：编排/审计/她的兜底/结算幂等。"""
    print("[match3 service]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_m3_")
    svc, writer, reader, economy, store = make_service(tmpdir)

    async def scenario():
        def _base(side):
            _P = "ahse"
            return [[_P[(c + 2 * r) % 4] for c in range(8)] for r in range(8)]

        def _prime(engine):
            # 双棋盘都摆一手必成的交换
            for side in ("you", "foe"):
                engine._boards[side] = _base(side)
                engine._boards[side][7] = list("aaheseah")
                engine._boards[side][6][2] = "a"

        st = await svc.start("match3")
        check("match3 开局进入下注阶段",
              st["phase"] == "betting" and st["game_type"] == "match3")
        try:
            await svc.start("match3")
            check("单例 Gate 跨游戏生效", False)
        except GameError as e:
            check("单例 Gate 跨游戏生效", e.code == "game_conflict")

        st = await svc.bet(100)
        check("下注扣款进对局", st["balance"] == 900 and st["phase"] == "player_turn")
        check("双棋盘 64 格快照", len(st["boards"]["you"]) == 64
              and len(st["boards"]["foe"]) == 64)

        engine = svc._engine
        _prime(engine)
        st = await svc.action("swap", {"a": [7, 2], "b": [6, 2]})
        check("交换结算（v2 每回合 2 次，仍在你回合）",
              st["phase"] == "player_turn" and st["you"]["swaps_left"] == 1)
        check("resolve side=you", st["last_resolve"]["side"] == "you")
        _prime(engine)     # 连锁补充后重摆，保证第二次交换必成
        st = await svc.action("swap", {"a": [7, 2], "b": [6, 2]})
        check("2 次后交棒，她的回合走兜底",
              st["phase"] == "player_turn" and st["you"]["swaps_left"] == 2)
        her_rounds = rows(reader, "SELECT * FROM game_rounds WHERE actor='her'")
        check("她的行动有审计且标 fallback",
              len(her_rounds) >= 1 and all(r["fallback"] == 1 for r in her_rounds))
        check("系统消息进了待推队列", len(svc.drain_system_msgs()) >= 1)

        # 无效交换：报错不耗次数不改状态
        engine._turn = "you"
        engine._swaps_left = 1
        engine._boards["you"] = _base("you")
        try:
            await svc.action("swap", {"a": [0, 0], "b": [0, 1]})
            check("invalid_swap 冒泡为 GameError", False)
        except GameError as e:
            check("invalid_swap 冒泡为 GameError", e.code == "invalid_swap")
        check("无效交换不影响余额", svc.economy.balance() == 900)
        # P0-1 守卫回滚后引擎是重绑的新实例，旧引用已 stale，必须重取
        engine = svc._engine

        # 打到终局：压她 HP 后一手 27 伤
        engine._boards["you"] = _base("you")
        engine._boards["you"][7] = list("aaheseah")
        engine._boards["you"][6][2] = "a"
        engine._st["foe"]["hp"] = 10
        engine._st["foe"]["shield"] = 0
        st = await svc.action("swap", {"a": [7, 2], "b": [6, 2]})
        check("击杀结算 settled", st["phase"] == "settled" and st["result"] == "win")
        check("赢家入账（押注×2）", svc.economy.balance() == 1100)
        ev = rows(reader, "SELECT type FROM events WHERE type='game_end'")
        check("game_end 事件落库", len(ev) == 1)
        check("余额稳定", svc.economy.balance() == 1100)

    asyncio.run(scenario())


def test_recover_garbage_rows():
    """2026-09-09 体检整改：遗留脏对局（未知 game_type / 坏快照）不得砖化启动；
    有下注的作废行走退款；_persist 不得复活终态行。"""
    print("[recover 兜底]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_rec_")
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()

    def insert(gtype, status, bet, snap):
        writer.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet, snapshot) VALUES (?,?,?,?)",
            (gtype, status, bet, snap)))

    # 未知 game_type（如已删除的游戏）+ 有下注 → 构造不抛异常，行作废 + 退款
    insert("monopoly", "player_turn", 50, '{"phase": "player_turn"}')
    cfg = _FakeConfig({"game": {"bet_min": 10, "bet_max": 5000}})
    svc = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                      economy=economy, store=Store(writer, reader, lambda: 1))
    row = reader.query_one("SELECT status FROM game_sessions WHERE game_type='monopoly'")
    check("未知类型对局作废不炸启动", row["status"] == "abandoned")
    check("未知类型作废退押注", economy.balance() == 1050)

    # 坏快照 + 无下注 → 作废且不产生退款
    insert("blackjack", "player_turn", 0, 'not-json{')
    svc2 = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                       economy=economy, store=Store(writer, reader, lambda: 1))
    row2 = reader.query_one("SELECT status FROM game_sessions WHERE snapshot='not-json{'")
    check("坏快照对局作废", row2["status"] == "abandoned")
    check("坏快照无押注不退款", economy.balance() == 1050)

    # _persist 不复活终态：行已 settled 后再 persist，status/snapshot 均不被改回
    async def _settle_case():
        await svc2.start("blackjack")
        await svc2.bet(20)
        snap_before = reader.query_one(
            "SELECT snapshot FROM game_sessions WHERE id=?", (svc2._db_id,))["snapshot"]
        svc2.writer.execute(lambda c: c.execute(
            "UPDATE game_sessions SET status='settled' WHERE id=?", (svc2._db_id,)))
        await svc2._persist()
        return reader.query_one(
            "SELECT status, snapshot FROM game_sessions WHERE id=?", (svc2._db_id,)), snap_before

    row3, snap_before = asyncio.run(_settle_case())
    check("persist 不复活终态", row3["status"] == "settled"
          and row3["snapshot"] == snap_before)


def test_recover_bet_gap_refund():
    """批A8：押注恢复资金蒸发窗口。下注路径扣款事务（economy.apply）先提交、
    bet 列随 _persist() 后落库——两事务间隙被杀时 status=betting、bet 列为空
    但流水里已有 game_bet 扣款。恢复时按流水反查实扣额走 _abandon_row 退款；
    无扣款才是真"未下注"（静默作废，不退款）。"""
    print("[recover 押注蒸发窗口]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_betgap_")
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    cfg = _FakeConfig({"game": {"bet_min": 10, "bet_max": 5000}})

    def insert_betting_row():
        writer.execute(lambda c: c.execute(
            "INSERT INTO game_sessions (game_type, status, bet) "
            "VALUES ('blackjack', 'betting', NULL)"))
        return reader.query_one(
            "SELECT id FROM game_sessions WHERE status='betting' "
            "ORDER BY id DESC LIMIT 1")["id"]

    # 场景1：betting + bet 列 NULL + 流水有 game_bet 扣款 → 作废并退款
    sid1 = insert_betting_row()
    economy.apply(-30, "game_bet", "21点下注", game_session_id=sid1)
    check("场景1 前置：扣款已提交", economy.balance() == 970)
    GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                economy=economy, store=Store(writer, reader, lambda: 1))
    row1 = reader.query_one("SELECT status FROM game_sessions WHERE id=?", (sid1,))
    check("押注未落列的局作废", row1["status"] == "abandoned")
    check("按流水反查退还押注", economy.balance() == 1000)

    # 场景2：扣款 + 彩头开押都已提交（her_stake 列同事务已落）→ 双边退款
    sid2 = insert_betting_row()
    economy.apply(-30, "game_bet", "21点下注", game_session_id=sid2)
    side_ok = economy.sidepot_open(20, 20, description="对局彩头（blackjack）",
                                   game_session_id=sid2, her_stake=20)
    purse_after = economy.her_purse()
    check("场景2 前置：彩头开押已提交", side_ok and economy.balance() == 950
          and purse_after == 180)
    GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                economy=economy, store=Store(writer, reader, lambda: 1))
    row2 = reader.query_one("SELECT status FROM game_sessions WHERE id=?", (sid2,))
    check("彩头局作废", row2["status"] == "abandoned")
    check("本金+彩头双边退款", economy.balance() == 1000)
    check("她的彩头退还", economy.her_purse() == 200)
    side_refunds = reader.query(
        "SELECT amount FROM transactions WHERE type='game_sidepot' AND amount>0")
    check("彩头退款走 game_sidepot 附加流水", [t["amount"] for t in side_refunds] == [20])

    # 场景3：betting + bet 列 NULL + 无任何扣款流水 → 真"未下注"，作废不退款
    sid3 = insert_betting_row()
    GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                economy=economy, store=Store(writer, reader, lambda: 1))
    row3 = reader.query_one("SELECT status FROM game_sessions WHERE id=?", (sid3,))
    check("真未下注的局静默作废", row3["status"] == "abandoned")
    check("未下注不退款", economy.balance() == 1000)


# ----------------------------------------------------------------------
# A6 游戏修复批：放弃局台词场景串去 21点 偏置（2026-10-04）
# ----------------------------------------------------------------------
def _load_games_router():
    """桩装配层加载 app.routers.games（A6 测试专用）。

    真 app.composition 是 import 期就建真库连接+备份的装配单例（composition.py
    模块级 _backup_database），单测绝不触碰真实数据目录——test_proactive 端到端
    段同款规避口径；app.ws 又在 import 期 @C.app.websocket 挂路由，一并桩掉
    （router 只用 ws_message/_send/_push_ws/broadcast 四个口）。"""
    import types
    import importlib.util
    name = "app.routers.games"
    if name in sys.modules:
        return sys.modules[name]
    import app          # 包壳 __init__ 仅 docstring，零副作用
    import app.routers  # 同上
    fake_c = types.ModuleType("app.composition")

    class _StubGame:
        def bind_senders(self, push_state, push_comment, push_say=None):
            pass

    fake_c.game = _StubGame()
    sys.modules["app.composition"] = fake_c
    app.composition = fake_c
    fake_ws = types.ModuleType("app.ws")
    fake_ws.HANDLERS = {}
    fake_ws.ws_message = lambda msg_type: (lambda fn: fn)
    fake_ws._send = lambda t, p: {"type": t, "payload": p}

    async def _push_ws(*a, **k):
        return None

    async def _broadcast(msg):
        return None

    fake_ws._push_ws = _push_ws
    fake_ws.broadcast = _broadcast
    sys.modules["app.ws"] = fake_ws
    app.ws = fake_ws
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "app", "routers", "games.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_abandon_comment_scene():
    """A6：engine 不在场（abandon 先清引擎再 spawn 台词）台词场景绝不猜桌。

    旧三目把 engine is None 当 21点 同义词，卡战/钓鱼放弃局台词 prompt 场景
    恒是「正在和用户玩21点（你是庄家）」蹦做庄话术；改按 abandon 请求 game
    字段映射中文名（rivalry.GAME_NAMES 单源），取不到落中性兜底。"""
    print("[abandon comment scene]")
    router = _load_games_router()

    # --- 纯函数：engine 不在场（abandon 清盘后 / 崩溃恢复清盘）绝不猜桌 ---
    check("无线索 → 中性场景", router._comment_scene(None, "") == "正在和用户玩游戏")
    check("中性场景不含 21点 话术", "21点" not in router._comment_scene(None, ""))
    check("卡战线索映射中文名",
          router._comment_scene(None, "cardbattle") == "正在和用户玩卡牌战斗")
    check("钓鱼线索映射中文名",
          router._comment_scene(None, "fishing") == "正在和用户玩钓鱼对决")
    check("弹珠线索映射中文名",
          router._comment_scene(None, "pachinko") == "正在和用户玩弹珠对决")
    check("消除线索映射中文名",
          router._comment_scene(None, "match3") == "正在和用户玩消除战斗")
    check("非法/缺线索落中性兜底（GAME_NAMES 单源守卫）",
          router._comment_scene(None, "match2048") == "正在和用户玩游戏"
          and router._comment_scene(None, None) == "正在和用户玩游戏")
    # engine 在场：旧口径原样保留（本轮只动 engine None 分支）
    check("21点在场仍是庄家场景",
          router._comment_scene(create_game("blackjack"), "") == "正在和用户玩21点（你是庄家）")
    check("卡战在场仍按 display_name",
          router._comment_scene(create_game("cardbattle"), "") == "正在和用户玩卡牌战斗对决")

    # --- 端到端：h_game_abandon → service.abandon（先清引擎）→ 台词任务 ---
    tmpdir = tempfile.mkdtemp(prefix="aigirl_abandon_scene_")
    svc, writer, reader, economy, store = make_service(tmpdir)
    saved_game = router.C.game
    router.C.game = svc
    router.C.config = _FakeConfig({})
    router.C.persona = _FakePersona()
    router.C.store = store
    router.C.reader = reader
    saved_commentary = router.commentary
    captured = {}

    class _SceneRecorder:
        """按序录 scene 的台词桩：返回空串=她不说话，_game_push_comment 即返回。"""

        @staticmethod
        async def get_comment(*args, **kwargs):
            captured.setdefault("scenes", []).append(kwargs.get("scene"))
            return ""

    router.commentary = _SceneRecorder()

    class _FakeWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, msg):
            self.sent.append(msg)

    async def push_state():
        return None

    async def push_comment(event, db_id, round_id):
        await router._game_push_comment(event, db_id, round_id)

    svc.bind_senders(push_state, push_comment)

    async def scenario():
        ws = _FakeWS()
        await svc.start("cardbattle")
        await svc.bet(50)
        # 先 flush 下注时的 start 台词（place_bet 产 comment 事件，spawn 时引擎在场，
        # 卡战 cardbattle.py place_bet）——确保它是放弃前的在场消费，顺序确定化
        await asyncio.gather(*list(svc._comment_tasks))
        await router.h_game_abandon(ws, {"game": "cardbattle"})
        check("abandon 应答 game_state 快照",
              bool(ws.sent) and ws.sent[0]["type"] == "game_state", str(ws.sent))
        check("abandon 后引擎已清盘（台词任务在场外跑）", svc._engine is None)
        await asyncio.gather(*list(svc._comment_tasks))  # flush fire-and-forget 放弃台词任务
        # 线索已消费：恢复清盘同款 engine 不在场台词 → 中性兜底
        await router._game_push_comment("abandon", None, None)

    try:
        asyncio.run(scenario())
        check("卡战 abandon 退款清场", svc.state_payload()["active"] is False)
        scenes = captured.get("scenes", [])
        scene = scenes[1] if len(scenes) > 1 else None
        check("台词生成恰好三次（start 在场 + 放弃局 + 恢复清盘同款直调）",
              len(scenes) == 3, str(scenes))
        check("start 台词（spawn 时引擎在场）旧口径不变",
              (scenes[0] if scenes else None) == "正在和用户玩卡牌战斗对决", str(scenes))
        check("卡战 abandon 场景串来自请求 game 字段映射",
              scene == "正在和用户玩卡牌战斗", str(scenes))
        check("卡战 abandon 场景串不含「21点」（任务书点名断言）",
              scene is not None and "21点" not in scene, str(scenes))
        check("线索用完即清（不残留给后续 engine 不在场台词）",
              router._abandon_game_hint == "")
        check("线索消费后 engine 不在场台词落中性兜底（恢复清盘同款）",
              (scenes[-1] if scenes else None) == "正在和用户玩游戏", str(scenes))
    finally:
        # 桩装配单例复位（router 模块进程级缓存，别把真服务/台词桩漏给后续用）
        router.commentary = saved_commentary
        router.C.game = saved_game


def test_decision_retry_default():
    """F3（2026-10-06）：game.decision_retry 默认值三处对齐——config 声明 0
    （2026-09-10 体检定案降 0）= service._decision_retry 读 = 面板 game.js
    默认选中口径，G2 §6.2 文档同步。此前键未声明，get() 靠兜底参数隐式取 0、
    面板 `?? 1` 误显默认 1（推荐）与后端行为不符。"""
    print("[decision_retry default]")
    check("DEFAULT_CONFIG 声明 game.decision_retry=0",
          config_module.DEFAULT_CONFIG["game"]["decision_retry"] == 0)
    # 真 Config（无落盘文件 → 纯内置默认）：get 不给兜底参数也必须拿到 0，
    # 证明值来自声明而非 get() 第二参
    cfg = config_module.Config(os.path.join(
        tempfile.mkdtemp(prefix="aigirl_cfg_"), "config.json"))
    check("真 Config.get 无兜底参数返回 0（键已声明，不靠 get 兜底）",
          cfg.get("game.decision_retry") == 0)
    # 探针实例：_decision_retry 只读 self.cfg，免构造完整服务
    probe = object.__new__(GameService)
    probe.cfg = cfg
    check("service._decision_retry 读声明真值 0",
          GameService._decision_retry(probe) == 0)


if __name__ == "__main__":
    test_rules()
    test_engine()
    test_service()
    test_guard_rollback()
    test_sidepot_read_consistency()
    test_guard_compensate_amount()
    test_abandon_during_dealer_think()
    test_cardbattle_engine()
    test_cardbattle_contract()
    test_decision_repair_ladder()
    test_decision_transport_error_ladder()
    test_schema_hint_by_kind()
    test_dice_decision_parse()
    test_dice_comment_pools_and_fairness()
    test_cardbattle_service()
    test_match3_service()
    test_recover_garbage_rows()
    test_recover_bet_gap_refund()
    test_abandon_comment_scene()
    test_decide_comment_direct_push()   # B2：e2e 段依赖 _load_games_router，置于 A6 后
    test_dialogue_trigger_wiring()   # B3：台词触发点接线（引擎+服务消费链）
    test_cardbattle_v11()
    test_cardbattle_v12()
    test_cardbattle_v13()
    test_decision_retry_default()   # F3：decision_retry 默认值三处对齐断言
    print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
    sys.exit(1 if FAIL else 0)
