"""胜负史（翻旧账）/ 情绪打风 / 押注彩头 / 邀约 / 赛后收尾 单元测试。

运行：python tests/test_rivalry.py
覆盖（2026-09-10 游戏批）：
- rivalry 纯函数（outcome 归类 / 战绩块 / 情绪块）
- economy 她的钱包（sidepot_open 原子开押 / her_apply / settle extra_tx+her_delta 幂等）
- GameService 彩头闭环（赢通吃/输全归她/平退还/放弃退/钱包不足降级/崩溃恢复退款）
- GameService 连续对局聚合记忆（桌名查 rivalry.GAME_NAMES 单源，五桌中文齐全）
- commentary mood/rivalry 注入 + after_settle/treat 兜底池
- proactive 邀约候选 + decider game 字段
- Aftercare 赛后闲聊 / 她请自己
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from games import rivalry, commentary      # noqa: E402
from games.service import GameService      # noqa: E402
from games.aftercare import Aftercare      # noqa: E402
from games.blackjack import BlackjackGame  # noqa: E402
from economy import Economy                # noqa: E402
from store import Store                    # noqa: E402
from proactive import rules as pro_rules   # noqa: E402
from proactive import decider as pro_dec   # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus               # noqa: E402
import db as schema                        # noqa: E402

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

    active_persona = "xiaoying"


class _Cfg:
    """点路径取值的假配置（语义同 config.Config.get）。"""

    def __init__(self, data):
        self.data = data

    def get(self, path, default=None):
        v = self.data
        for k in path.split("."):
            if isinstance(v, dict):
                v = v.get(k)
            else:
                return default
        return v if v is not None else default


_orig_draw = None


def _patch_cards(deck):
    global _orig_draw
    from games import rules as _rules
    if _orig_draw is None:
        _orig_draw = _rules.draw_card
    it = iter(deck)
    _rules.draw_card = lambda: next(it)


def _restore_cards():
    from games import rules as _rules
    if _orig_draw is not None:
        _rules.draw_card = _orig_draw


def make_env(tmpdir, cfg_data):
    db_path = os.path.join(tmpdir, "test.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    economy = Economy(writer, reader, initial_balance=1000)
    economy.ensure()
    store = Store(writer, reader, lambda: 1)
    svc = GameService(_Cfg(cfg_data), writer, reader, _FakePersona(), lambda: None,
                      economy=economy, store=store)
    return svc, writer, reader, economy, store


# ----------------------------------------------------------------------
# 1. rivalry 纯函数
# ----------------------------------------------------------------------
def test_rivalry_pure():
    print("[rivalry 纯函数]")
    check("outcome 归类",
          rivalry.classify_outcome("win") == "win"
          and rivalry.classify_outcome("player_blackjack") == "win"
          and rivalry.classify_outcome("dealer_bust") == "win"
          and rivalry.classify_outcome("player_bust") == "lose"
          and rivalry.classify_outcome("dealer_blackjack") == "lose"
          and rivalry.classify_outcome("push") == "push"
          and rivalry.classify_outcome("???") == "unknown")
    check("game 名归一", rivalry.normalize_game("Match3") == "match3"
          and rivalry.normalize_game("monopoly") == ""
          and rivalry.normalize_game(None) == "")
    m = rivalry.mood_text({"happiness": 0.2, "playfulness": 0.9,
                           "loneliness": 0.7, "affection": 0.4, "curiosity": 0.5})
    check("情绪块：低开心/爱玩/想你都触发", "心情不佳" in m and "玩心很重" in m and "想你" in m)
    check("情绪块：铁律禁止放水", "不许放水" in m and "不许故意输" in m)
    check("情绪块：空输入空输出", rivalry.mood_text(None) == "")


# ----------------------------------------------------------------------
# 2. economy 她的钱包 + settle 附加流水
# ----------------------------------------------------------------------
def test_economy():
    print("[economy 她的钱包]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_rv_eco_")
    db_path = os.path.join(tmpdir, "t.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    eco = Economy(writer, reader, initial_balance=1000)
    eco.ensure()
    check("她的钱包默认 200", eco.her_purse() == 200)

    check("开押：两边都扣+落列", eco.sidepot_open(
        100, 100, description="彩头", game_session_id=1, her_stake=100))
    check("开押后 用户900/她100", eco.balance() == 900 and eco.her_purse() == 100)
    check("她钱包不足拒绝开押（150>100 且整单不动）",
          eco.sidepot_open(150, 150, description="彩头", game_session_id=1,
                           her_stake=150) is False
          and eco.balance() == 900 and eco.her_purse() == 100)
    check("用户余额不足拒绝开押", eco.sidepot_open(
        5000, 5000, description="彩头", game_session_id=1, her_stake=5000) is False)
    check("her_apply 增减与守卫",
          eco.her_apply(50) == 150 and eco.her_apply(-500) is None
          and eco.her_apply(-50) == 100)

    # settle 附加流水 + 她钱包增量：同事务同守卫（先造一条 game_sessions 行供守卫命中）
    writer.execute(lambda c: c.execute(
        "INSERT INTO game_sessions (id, game_type, status) VALUES (1, 'blackjack', 'betting')"))
    r = eco.settle(event_type="game_end", event_payload={}, summary="s", amount=200,
                   tx_type="game_win", game_session_id=1,
                   extra_tx=[("game_sidepot", 100, "彩头通吃")], her_delta=20,
                   finish_session_sql=("UPDATE game_sessions SET status='settled' "
                                       "WHERE id=?", (1,)))
    check("settle 携带附加流水", r is not None and r["balance"] == 900 + 200 + 100)
    check("她的钱包同事务扣", eco.her_purse() == 120)
    txs = reader.query("SELECT type, amount FROM transactions ORDER BY id")
    check("流水三条按序", [(t["type"], t["amount"]) for t in txs][-3:] ==
          [("game_sidepot", -100), ("game_win", 200), ("game_sidepot", 100)])
    # 重放守卫：同事务的附加流水一起被拦（与 service 同款：带终态守卫）
    r2 = eco.settle(event_type="game_end", event_payload={}, summary="s", amount=200,
                    tx_type="game_win", game_session_id=1,
                    extra_tx=[("game_sidepot", 100, "彩头通吃")], her_delta=20,
                    guard_sql=("SELECT id FROM game_sessions WHERE id=? AND "
                               "status='settled'", (1,)))
    check("重放整体拦截（含附加）", r2 is None and eco.balance() == 1200
          and eco.her_purse() == 120)


# ----------------------------------------------------------------------
# 3. GameService 彩头闭环
# ----------------------------------------------------------------------
def test_service_sidepot():
    print("[service 彩头闭环]")
    cfg = {"game": {"bet_min": 10, "bet_max": 5000,
                    "wager": {"enabled": True, "cap": 100}}}

    async def scenario():
        tmpdir = tempfile.mkdtemp(prefix="aigirl_rv_svc_")
        svc, writer, reader, eco, store = make_env(tmpdir, cfg)
        db_path = os.path.join(tmpdir, "test.db")

        # --- 赢：通吃 ---
        st = await svc.start()
        check("快照带 her_purse/her_stake 增列",
              st.get("her_purse") == 200 and st.get("her_stake") == 0)
        _patch_cards(["10♠", "K♥", "10♦", "9♥"])  # 玩家20 庄19
        try:
            st = await svc.bet(100)
        finally:
            _restore_cards()
        check("下注后彩头开押 100", st.get("her_stake") == 100 and eco.her_purse() == 100)
        check("开押是单事务（用户 1000-100-100=800）", st["balance"] == 800)
        st = await svc.action("stand")  # 20 vs 19 → win
        check("赢局通吃：+200 本金 +200 彩头", st["balance"] == 1200)
        check("她输了彩头：钱包不动 100", eco.her_purse() == 100)
        sysmsgs = [m["content"] for m in reader.query(
            "SELECT content FROM messages WHERE role='system'")]
        check("彩头开押+结算系统消息", any("彩头开押" in m for m in sysmsgs)
              and any("彩头结算" in m and "通吃" in m for m in sysmsgs))
        ev = reader.query("SELECT payload FROM events WHERE type='game_end' "
                          "ORDER BY id DESC LIMIT 1")[0]
        check("game_end 记录 her_stake", json.loads(ev["payload"]).get("her_stake") == 100)

        # --- 输：全归她 ---
        svc2, _, reader2, eco2, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rv_l_"), cfg)
        await svc2.start()
        _patch_cards(["10♠", "9♥", "10♦", "9♥", "5♣"])  # 玩家19 hit 5 → 24 爆
        try:
            await svc2.bet(100)
            st = await svc2.action("hit")
        finally:
            _restore_cards()
        check("输局：她拿走全部彩头（100+200=300）", eco2.her_purse() == 300)
        check("输局：用户净 -200（本金+彩头）", st["balance"] == 800)

        # --- 平：各退各的 ---
        svc3, _, _, eco3, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rv_p_"), cfg)
        await svc3.start()
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])  # 19 vs 19
        try:
            await svc3.bet(100)
            st = await svc3.action("stand")
        finally:
            _restore_cards()
        check("平局：钱包与余额都回原样", st["balance"] == 1000 and eco3.her_purse() == 200)

        # --- 放弃：两边退 ---
        svc4, _, _, eco4, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rv_a_"), cfg)
        await svc4.start()
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])   # 防"起手黑杰克当场结算"
        try:
            await svc4.bet(100)
        finally:
            _restore_cards()
        st = await svc4.abandon()
        check("放弃：本金+彩头全退", st["balance"] == 1000 and eco4.her_purse() == 200)

        # --- 她钱包不足：降级无彩头 ---
        svc5, _, _, eco5, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rv_poor_"), cfg)
        eco5.her_apply(-195)  # 200 → 5
        await svc5.start()
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])
        try:
            st = await svc5.bet(100)
        finally:
            _restore_cards()
        check("她钱包不足 → 本局无彩头", st.get("her_stake") == 0
              and st["balance"] == 900 and eco5.her_purse() == 5)

        # --- 天牌直结：下注即结算，绝不能再开彩头（开押=双边扣款无人派彩=蒸发） ---
        svcBJ, _, _, ecoBJ, _ = make_env(tempfile.mkdtemp(prefix="aigirl_rv_bj_"), cfg)
        await svcBJ.start()
        _patch_cards(["A♠", "K♥", "10♦", "9♥"])  # 玩家天牌BJ，庄19（非庄BJ）
        try:
            st = await svcBJ.bet(100)
        finally:
            _restore_cards()
        check("天牌直结不开彩头", st.get("her_stake") == 0
              and st.get("phase") == "settled" and ecoBJ.her_purse() == 200)

        # --- 崩溃恢复：行恢复带彩头，放弃时退两边 ---
        tmp6 = tempfile.mkdtemp(prefix="aigirl_rv_rec_")
        db6 = os.path.join(tmp6, "test.db")
        w6 = DatabaseWriter(db6)
        r6 = Reader(db6)
        w6.execute(schema.apply_schema)
        w6.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
        eco6 = Economy(w6, r6, initial_balance=1000)
        eco6.ensure()
        svc6 = GameService(_Cfg(cfg), w6, r6, _FakePersona(), lambda: None,
                           economy=eco6, store=Store(w6, r6, lambda: 1))
        await svc6.start()
        _patch_cards(["10♠", "9♥", "10♦", "9♥"])   # 防"起手黑杰克当场结算"
        try:
            await svc6.bet(100)
        finally:
            _restore_cards()
        # 新实例挂同一 DB 恢复（GameService.recover 走行状态）
        w6b = DatabaseWriter(db6)
        r6b = Reader(db6)
        eco6b = Economy(w6b, r6b, initial_balance=1000)
        eco6b.ensure()
        svc6r = GameService(_Cfg(cfg), w6b, r6b, _FakePersona(), lambda: None,
                            economy=eco6b, store=Store(w6b, r6b, lambda: 1))
        check("恢复出进行中对局+彩头", svc6r._engine is not None
              and svc6r._her_stake == 100)
        st = await svc6r.abandon()
        check("恢复后放弃：两边都退", st["balance"] == 1000 and eco6b.her_purse() == 200)

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 3b. GameService 结算情绪漂移（批5 G3：settle 守卫内 apply_event，同局只漂一次）
# ----------------------------------------------------------------------
def test_service_emotion_drift():
    print("[service 结算情绪漂移]")
    from config import Config as RealConfig
    from emotion import EmotionManager

    async def scenario():
        tmpdir = tempfile.mkdtemp(prefix="aigirl_rv_drift_")
        db_path = os.path.join(tmpdir, "test.db")
        writer = DatabaseWriter(db_path)
        reader = Reader(db_path)
        writer.execute(schema.apply_schema)
        writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
        economy = Economy(writer, reader, initial_balance=1000)
        economy.ensure()
        store = Store(writer, reader, lambda: 1)
        cfg = RealConfig(os.path.join(tmpdir, "config.json"))  # 内置默认含 emotion.drift
        emo = EmotionManager(cfg, writer, reader, _FakePersona())
        svc = GameService(cfg, writer, reader, _FakePersona(), lambda: None,
                          economy=economy, store=store, emotion=emo)

        async def drain():
            pending = [t for t in asyncio.all_tasks()
                       if t is not asyncio.current_task()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

        await svc.start()
        h0 = emo.state()["happiness"]
        _patch_cards(["10♠", "K♥", "10♦", "9♥"])  # 玩家20 庄19 → win
        try:
            await svc.bet(100)
            await svc.action("stand")
        finally:
            _restore_cards()
        await drain()  # 漂移是后台任务（emotion_drift_game），收完再断言
        h1 = emo.state()["happiness"]
        check("settle win → happiness 恰好 +0.10",
              abs(h1 - (h0 + 0.10)) < 1e-6, f"{h0} → {h1}")
        check("settle win → playfulness +0.05",
              abs(emo.state()["playfulness"] - 0.55) < 1e-6,
              str(emo.state()["playfulness"]))

        # 重放同一 settle 效果：economy.settle 守卫拦截（result=None）→
        # apply_event 不被调用，情绪不再变化（幂等分层：上层守卫负责）
        replay_effect = {"kind": "settle", "outcome": "win", "summary": "重放",
                         "payout": 0, "tx_type": "blackjack_win",
                         "event_payload": {}, "system": "",
                         "memory": {"importance": 2},
                         "comment": {"event": None}}
        comment = await svc._process([replay_effect])
        await drain()
        check("重放被守卫拦截：不再产台词", comment is None)
        check("重放被守卫拦截：情绪不再漂移",
              abs(emo.state()["happiness"] - h1) < 1e-6, str(emo.state()))

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 4. 战绩块 / commentary 注入
# ----------------------------------------------------------------------
def test_history_and_prompts():
    print("[战绩块与提示词注入]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_rv_h_")
    db_path = os.path.join(tmpdir, "t.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    check("无战绩返回空", rivalry.history_text(reader, "blackjack") == "")

    for outcome in ("lose", "push", "win", "win"):   # 时间序；最新在尾部
        writer.execute(lambda c, o=outcome: c.execute(
            "INSERT INTO game_sessions (game_type, status, outcome) "
            "VALUES ('blackjack', 'settled', ?)", (o,)))
    h = rivalry.history_text(reader, "blackjack")
    check("战绩块：总局数/胜负", "共 4 局" in h and "用户 2 胜" in h and "你 1 胜" in h)
    check("战绩块：最近走势", "最近几局" in h and "胜胜平负" in h)
    check("战绩块：连败上头提示", "连赢" in h and "上头" in h)
    other = rivalry.history_text(reader, "match3")
    check("战绩按桌隔离", other == "")

    persona_p, user_p = commentary._binary_prompts(
        {"name": "小樱"}, "牌面", "moderate", "", mood="MOOD_X", rivalry="RIVAL_Y")
    check("21点决策带 mood/rivalry", "MOOD_X" in user_p and "RIVAL_Y" in user_p)
    _, cb_p = commentary._cardbattle_prompts({"name": "小樱"}, "局", "moderate", "",
                                             mood="MOOD_X", rivalry="RIVAL_Y")
    check("卡战决策带 mood/rivalry", "MOOD_X" in cb_p and "RIVAL_Y" in cb_p)
    _, m3_p = commentary._match3_prompts({"name": "小樱"}, "局", "moderate", "",
                                         mood="MOOD_X", rivalry="RIVAL_Y")
    check("消除决策带 mood/rivalry", "MOOD_X" in m3_p and "RIVAL_Y" in m3_p)
    _, pk_p = commentary._pachinko_prompts({"name": "小樱"}, "局", "moderate", "",
                                           mood="MOOD_X", rivalry="RIVAL_Y")
    check("弹珠决策带 mood/rivalry", "MOOD_X" in pk_p and "RIVAL_Y" in pk_p)
    _, fs_p = commentary._fishing_prompts({"name": "小樱"}, "局", "moderate", "",
                                          mood="MOOD_X", rivalry="RIVAL_Y")
    check("钓鱼决策带 mood/rivalry", "MOOD_X" in fs_p and "RIVAL_Y" in fs_p)
    check("after_settle/treat 兜底池存在",
          commentary.FALLBACK_LINES.get("after_settle") and commentary.FALLBACK_LINES.get("treat"))
    line = asyncio.run(commentary.get_comment(lambda: None, {"name": "小樱"}, "",
                                              "after_settle"))
    check("无模型 → after_settle 兜底池", line in commentary.FALLBACK_LINES["after_settle"])
    check("_ctx_block 空入空出", commentary._ctx_block("", "") == "")


# ----------------------------------------------------------------------
# 4b. GameService 连续对局聚合记忆：桌名查 rivalry.GAME_NAMES 单源
#     （A2 修复：旧局部 names_map 只有前三桌，fishing/pachinko 聚合记忆
#     兜底落英文键名「连玩了 2 局pachinko/fishing」）
# ----------------------------------------------------------------------
def test_chain_memory_names():
    print("[chain 聚合记忆桌名]")
    cfg = {"game": {"bet_min": 10, "bet_max": 5000,
                    "wager": {"enabled": True, "cap": 100}}}

    def _end_event(game, outcome, delta, bet=50):
        # payload 键照生产口径（fishing.py settle 的 event_payload：game/outcome/bet/delta）
        return lambda c: c.execute(
            "INSERT INTO events (type, payload) VALUES ('game_end', ?)",
            (json.dumps({"game": game, "outcome": outcome,
                         "bet": bet, "delta": delta}),))

    def _last_chain(reader):
        rows = reader.query("SELECT content FROM memories WHERE kind='game_chain' "
                            "AND is_deleted=0 ORDER BY id DESC LIMIT 1")
        return rows[0]["content"] if rows else ""

    async def scenario():
        # 多局聚合：fishing + pachinko 同窗（旧实现两桌都落英文）
        svc, writer, reader, _, _ = make_env(
            tempfile.mkdtemp(prefix="aigirl_rv_chain_"), cfg)
        writer.execute(_end_event("fishing", "win", 100))
        writer.execute(_end_event("pachinko", "lose", -50))
        await svc._upsert_chain_memory(2.0)
        content = _last_chain(reader)
        check("聚合记忆：fishing/pachinko 落中文桌名",
              "钓鱼对决" in content and "弹珠对决" in content
              and "fishing" not in content and "pachinko" not in content, content)
        check("聚合记忆：局数/胜负/净额口径不变",
              "连玩了 2 局" in content and "1 胜 1 负" in content
              and "净赢 50" in content, content)

        # 单局退化句：桌名同样走单源
        svc2, writer2, reader2, _, _ = make_env(
            tempfile.mkdtemp(prefix="aigirl_rv_chain1_"), cfg)
        writer2.execute(_end_event("pachinko", "win", 80))
        await svc2._upsert_chain_memory(2.0)
        content2 = _last_chain(reader2)
        check("单局记忆：pachinko 落中文桌名",
              "玩了一局弹珠对决" in content2 and "pachinko" not in content2, content2)

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# 5. 邀约：候选 + 决策字段
# ----------------------------------------------------------------------
def test_invite():
    print("[邀约候选与决策]")
    cfg = _Cfg({"proactive": {"actions": {"invite_game": True},
                              "invite_probability": 5.0,
                              "invite_games": ["match3"]}})
    snap = {"game_busy": False,
            "emotion": {"playfulness": 0.9, "loneliness": 0.3, "search_boost": 1.0},
            "game_recent": [{"game": "blackjack", "outcome": "win", "ended_at": "2026-09-10 20:00:00"}],
            "now_utc": None, "now_local": None}
    cands = pro_rules.precandidates(snap, cfg)
    inv = [c for c in cands if c["action"] == "invite_game"]
    check("高概率必出邀约候选", len(inv) == 1 and inv[0]["game"] == "match3")
    # 素材必须同桌：她赢的是21点、约的是三消 → 跨桌战绩不得泄漏进 hint（P31 修复）
    check("跨桌战绩不张冠李戴（走中性素材）",
          "有点闲" in inv[0]["hint"] and "翻盘" not in inv[0]["hint"],
          inv[0]["hint"])
    snap_same = dict(snap, game_recent=[
        {"game": "match3", "outcome": "lose", "ended_at": "2026-09-10 20:00:00"}])
    inv_same = [c for c in pro_rules.precandidates(snap_same, cfg)
                if c["action"] == "invite_game"]
    check("同桌她刚赢 → 趁热再约素材", "兴致正高" in inv_same[0]["hint"],
          inv_same[0]["hint"])
    snap_busy = dict(snap, game_busy=True)
    check("对局中不出邀约候选", [c for c in pro_rules.precandidates(snap_busy, cfg)
                                 if c["action"] == "invite_game"] == [])

    d = pro_dec.parse_decision('{"should_act":true,"action":"invite_game",'
                               '"game":"match3","content":"来一局","reason":"r","confidence":0.9}')
    check("decider 带 game 字段", d and d["game"] == "match3" and d["action"] == "invite_game")
    d2 = pro_dec.parse_decision('{"should_act":true,"action":"invite_game",'
                                '"game":"monopoly","content":"来一局","reason":"r","confidence":0.9}')
    check("非法桌名 → 空（loop 回填兜底）", d2 and d2["game"] == "")
    d3 = pro_dec.parse_decision('{"should_act":true,"action":"ambient",'
                                '"content":"嗯","reason":"r","confidence":0.9}')
    check("非邀约动作 game 可缺省", d3 and d3["game"] == "")


# ----------------------------------------------------------------------
# 6. Aftercare：赛后闲聊 + 她请自己
# ----------------------------------------------------------------------
def test_aftercare():
    print("[aftercare 赛后收尾]")
    tmpdir = tempfile.mkdtemp(prefix="aigirl_rv_ac_")
    db_path = os.path.join(tmpdir, "t.db")
    writer = DatabaseWriter(db_path)
    reader = Reader(db_path)
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    eco = Economy(writer, reader, initial_balance=1000)
    eco.ensure()
    store = Store(writer, reader, lambda: 1)
    pushed = []

    async def push(t, p):
        pushed.append((t, p))

    cfg = _Cfg({
        "game": {"afterchat": {"enabled": True, "delay_min_sec": 0, "delay_max_sec": 0},
                 "wager": {"treat_chance": 1.0, "treat_delay_min_sec": 0,
                           "treat_delay_max_sec": 0}},
        # share_prob 钉 0：本段只测原分支（带一份变体在下方单独注入 1.0）
        "aftercare": {"share_prob": 0.0},
        "shop": {"items": [
            {"id": "flower", "name": "一朵花", "price": 30},
            {"id": "game_night", "name": "游戏之夜", "price": 100000},
        ]},
    })
    ac = Aftercare(cfg, store, eco, reader, lambda: None, _FakePersona(), push)

    async def scenario():
        await ac.on_settle({"outcome": "win", "summary": "用户赢了 21点"},
                           "blackjack")
        check("赛后闲聊落库+推送", len(pushed) == 1 and pushed[0][0] == "proactive_message")
        row = reader.query("SELECT content FROM messages WHERE role='assistant' "
                           "ORDER BY id DESC LIMIT 1")[0]
        check("赛后闲聊进主聊天（无战绩也说话）", len(row["content"]) > 0)

        await ac.maybe_treat(her_won=True, stake=100)
        check("她请自己：钱包扣款（200-30=170）", eco.her_purse() == 170)
        check("她请自己：推送一句显摆", len(pushed) == 2)
        await ac.maybe_treat(her_won=False, stake=100)
        check("她没赢不请", len(pushed) == 2 and eco.her_purse() == 170)
        eco.her_apply(-170)  # 钱包清零
        await ac.maybe_treat(her_won=True, stake=50)
        check("买不起任何东西 → 不硬买", len(pushed) == 2 and eco.her_purse() == 0)

    asyncio.run(scenario())

    # ---- 批4 A2-2：她也给你带一份（share_prob=1.0 注入；0.0 原分支见上）----
    cfg2 = _Cfg({
        "game": {"afterchat": {"enabled": False},
                 "wager": {"treat_chance": 1.0, "treat_delay_min_sec": 0,
                           "treat_delay_max_sec": 0}},
        "aftercare": {"share_prob": 1.0,
                      "share_lines": ["给自己买了「{item}」，喏，也给你带了一份。"]},
        "shop": {"items": [
            {"id": "flower", "name": "一朵花", "price": 30},
            {"id": "game_night", "name": "游戏之夜", "price": 100000},
        ]},
    })
    ev = EventBus(writer, reader)
    ac2 = Aftercare(cfg2, store, eco, reader, lambda: None, _FakePersona(), push)
    ac2.events = ev

    async def scenario_share():
        bal_before = eco.balance()
        eco.her_apply(200)  # 钱包充到 200（前段清零了）
        await ac2.maybe_treat(her_won=True, stake=100)
        check("带一份：她钱包扣两份（200-2×30=140）", eco.her_purse() == 140,
              f"purse={eco.her_purse()}")
        check("带一份：用户 balance 不动（她买单）", eco.balance() == bal_before,
              f"bal={eco.balance()}")
        check("带一份：推送显摆+送你（action=treat_share）",
              len(pushed) == 3 and pushed[2][0] == "proactive_message"
              and pushed[2][1].get("action") == "treat_share",
              str(pushed[2:] if len(pushed) > 2 else pushed))
        check("带一份：无模型落 config 台词池（{item} 已替换）",
              pushed[2][1].get("content") == "给自己买了「一朵花」，喏，也给你带了一份。",
              repr(pushed[2][1].get("content")))
        rows = ev.recent("treat_share")
        check("带一份：口头事件落库且 actor=assistant",
              len(rows) == 1 and rows[0]["actor"] == "assistant",
              str(rows[:1]))
        payload = json.loads(rows[0]["payload"]) if rows else {}
        check("带一份：事件 payload 记两份账", payload.get("price") == 30
              and payload.get("cost") == 60, str(payload))
        await ac2.maybe_treat(her_won=False, stake=100)
        check("带一份：她没赢不触发", len(pushed) == 3 and eco.her_purse() == 140)

    asyncio.run(scenario_share())

    # 两份买不起（钱包恰够一份）→ 退回原分支只给自己买
    eco.her_apply(-140)  # 清零
    eco.her_apply(30)    # 恰够一份
    ev2 = EventBus(writer, reader)
    ac3 = Aftercare(cfg2, store, eco, reader, lambda: None, _FakePersona(), push)
    ac3.events = ev2

    async def scenario_share_fallback():
        bal_before = eco.balance()
        n0 = len(ev2.recent("treat_share"))
        await ac3.maybe_treat(her_won=True, stake=100)
        check("带一份钱不够：退回原分支（30-30=0）", eco.her_purse() == 0
              and eco.balance() == bal_before)
        check("带一份钱不够：action=treat 无口头事件",
              len(pushed) == 4 and pushed[3][1].get("action") == "treat"
              and len(ev2.recent("treat_share")) == n0)

    asyncio.run(scenario_share_fallback())


if __name__ == "__main__":
    test_rivalry_pure()
    test_economy()
    test_service_sidepot()
    test_service_emotion_drift()
    test_history_and_prompts()
    test_chain_memory_names()
    test_invite()
    test_aftercare()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)
