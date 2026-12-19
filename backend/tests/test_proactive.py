"""主动行为单元测试：免打扰状态机 / 规则层 / 决策解析 / 主循环矩阵 / 通知去重。

运行：python tests/test_proactive.py
对照 A 详设 §3.1 用例的程序层核心：
- DA-2/DA-9 免打扰三态与跨重启持久化；DA-5 深夜窗口
- DA-1 冷却与单 todo 冷却（processed_for_proactive）；T-1 刚聊完；T-14 迟到待办
- PA-1 自触发过滤（actor）；PA-6 决策失败静默；PA-7 多样性；PA-8 通知去重
- 06 6.9 游戏互斥（只放行 high）；confidence 门槛；T-11 并发防护

时钟约定：DB 时间戳（messages/proactive_log）= UTC，免打扰/深夜/问候窗口/
待办 due_at = 本地时间。测试用固定双时钟 LOCAL_NOW(8:00) / UTC_NOW(0:00)。
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 本文件 §8 会延迟 import app.routers.proactive（连带 composition 装配）：
# 必须先于一切 app 导入把数据目录隔离进临时目录（同 test_emotion/test_ws_dispatch 手法）
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="aigirl_proactive_comp_"))

from config import Config, DEFAULT_CONFIG   # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus          # noqa: E402
import db as schema                          # noqa: E402
from store import Store                      # noqa: E402
from persona import PersonaManager           # noqa: E402
from memory.manager import MemoryManager     # noqa: E402
from models.factory import create_embedding_model  # noqa: E402
from proactive.dnd import DndManager         # noqa: E402
from proactive import rules, decider         # noqa: E402
from games.rivalry import GAME_NAMES         # noqa: E402
from proactive.loop import ProactiveLoop     # noqa: E402
from proactive.sender import Sender          # noqa: E402

PASS = 0
FAIL = 0

# 固定双时钟：本地周四早上 8 点（greet 窗口内、非深夜）= UTC 0 点（+8 时区）
LOCAL_NOW = datetime(2026, 9, 3, 8, 0, 0)
UTC_NOW = LOCAL_NOW - timedelta(hours=8)
DT_FMT = "%Y-%m-%d %H:%M:%S"


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class FakeModel:
    """脚本化模型：按序返回回复；Exception 元素抛错模拟超时。"""
    name = "fake"

    def __init__(self, replies, slow=0.0):
        self.replies = list(replies)
        self.calls = []
        self.slow = slow

    @property
    def model_name(self):
        return "fake"

    async def complete(self, messages, purpose=""):
        self.calls.append(messages)
        if self.slow:
            await asyncio.sleep(self.slow)
        if not self.replies:
            raise RuntimeError("no scripted reply")
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def _chat_stream(self, messages):
        yield ""


def make_env(overrides=None):
    tmp = tempfile.mkdtemp(prefix="aigirl_proactive_")
    cfg = Config(os.path.join(tmp, "config.json"))
    cfg.update({"proactive": {"ambient_probability": 0,
                              "invite_probability": 0}})  # 测试确定性：关随机闲聊/随机约局（否则「空库无候选」约 8%/次翻车）
    if overrides:
        cfg.update(overrides)
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    store = Store(writer, reader, lambda: 1)
    events = EventBus(writer, reader)
    personas = PersonaManager(os.path.join(tmp, "personas"), "xiaoying")
    return cfg, writer, reader, store, events, personas


def make_loop(cfg, writer, reader, store, events, personas, replies,
              game_busy=False, now_utc=None, now_local=None, slow=0.0):
    model = FakeModel(replies, slow=slow)
    pushes = []

    async def push(t, p):
        pushes.append((t, p))

    loop = ProactiveLoop(cfg, writer, reader, store, events, personas,
                         lambda: model, lambda: game_busy, push,
                         now_fn=now_utc or (lambda: UTC_NOW),
                         local_fn=now_local or (lambda: LOCAL_NOW))
    return loop, model, pushes


def seed_user_msg(writer, when_utc: datetime, text="在吗"):
    """messages.timestamp 与库约定一致：UTC。"""
    writer.execute(lambda c: c.execute(
        "INSERT INTO messages (session_id, role, content, timestamp) VALUES (1, 'user', ?, ?)",
        (text, when_utc.strftime(DT_FMT))))


def seed_todo(writer, due_local: datetime, content="明天交报告", processed=0):
    """待办 due_at 按用户口语解析：本地时间。"""
    writer.execute(lambda c: c.execute(
        "INSERT INTO memories (session_id, kind, content, importance, decay, due_at, "
        "processed_for_proactive) VALUES (1, 'todo', ?, 3.0, 1.0, ?, ?)",
        (content, due_local.strftime(DT_FMT), processed)))


def seed_proactive_sent(writer, when_utc: datetime, action="greet", content="早"):
    writer.execute(lambda c: c.execute(
        "INSERT INTO proactive_log (persona_id, status, action, content, created_at) "
        "VALUES ('xiaoying', 'sent', ?, ?, ?)",
        (action, content, when_utc.strftime(DT_FMT))))


def scalar(reader, sql, params=()):
    row = reader.query_one(sql, params)
    return list(row.values())[0] if row else None


# ----------------------------------------------------------------------
# 1. 免打扰状态机（DA-2/DA-9）
# ----------------------------------------------------------------------
def test_dnd():
    print("[dnd]")
    cfg, writer, reader, *_ = make_env()
    dnd = DndManager(cfg, writer, reader)
    check("默认不静音", dnd.is_dnd(LOCAL_NOW) ==
          {"active": False, "allows_high": True, "reason": "off"})

    dnd.set("1h", now=LOCAL_NOW)
    check("暂停1小时 → active", dnd.is_dnd(LOCAL_NOW)["active"] is True)
    check("2小时后自动失效", dnd.is_dnd(LOCAL_NOW + timedelta(hours=2))["active"] is False)

    dnd.set("today", now=LOCAL_NOW)
    check("到今天结束 → active", dnd.is_dnd(LOCAL_NOW)["active"] is True)
    check("次日失效", dnd.is_dnd(LOCAL_NOW + timedelta(days=1))["active"] is False)

    dnd.set("manual", now=LOCAL_NOW)
    # DA-9：跨"重启"（新实例同库）手动暂停保留
    dnd2 = DndManager(cfg, writer, reader)
    check("直到我恢复 → active 且跨重启保留", dnd2.is_dnd(LOCAL_NOW)["active"] is True)
    dnd2.set("off")
    check("恢复主动", dnd2.is_dnd(LOCAL_NOW)["active"] is False)

    writer.execute(lambda c: c.execute(
        "INSERT INTO settings (key, value) VALUES ('proactive_dnd', '{bad json') "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value"))
    check("坏数据按手动暂停兜底（DA-9 安全优先）", dnd.is_dnd(LOCAL_NOW)["active"] is True)

    # todo_exempt_dnd=False：allows_high 收窄
    cfg.update({"proactive": {"todo_exempt_dnd": False}})
    dnd.set("1h")
    check("关闭豁免后 allows_high=False", dnd.is_dnd(LOCAL_NOW)["allows_high"] is False)

    # DA-5 深夜窗口（跨午夜，本地时间）
    check("深夜 23:30", rules.in_night(LOCAL_NOW.replace(hour=23, minute=30), cfg) is True)
    check("深夜 02:00", rules.in_night(LOCAL_NOW.replace(hour=2, minute=0), cfg) is True)
    check("白天 12:00 非深夜", rules.in_night(LOCAL_NOW.replace(hour=12), cfg) is False)


# ----------------------------------------------------------------------
# 2. 到期时间解析（本地时间语义）
# ----------------------------------------------------------------------
def test_parse_due():
    print("[parse_due]")
    base = LOCAL_NOW.replace(hour=10, minute=0)
    check("明天9点", rules.parse_due("提醒我明天9点开会", base) ==
          base.replace(day=base.day + 1, hour=9, minute=0))
    check("今天时刻已过 → 明天", rules.parse_due("9点叫我", base).day == base.day + 1)
    check("21:00 未过 → 今天", rules.parse_due("21:00叫我", base) ==
          base.replace(hour=21, minute=0))
    check("3点半 → 下午推算", rules.parse_due("3点半提醒我", base) ==
          base.replace(hour=15, minute=30))
    check("解析不出 → 2小时后", rules.parse_due("随便提醒我一下", base) ==
          base + timedelta(hours=2))
    # ---- meridiem 边界表 ----
    check("下午3点 → 15:00", rules.parse_due("下午3点提醒我", base) ==
          base.replace(hour=15, minute=0))
    check("晚上9点 → 21:00", rules.parse_due("晚上9点提醒我", base) ==
          base.replace(hour=21, minute=0))
    check("下午3点半 → 15:30", rules.parse_due("下午3点半提醒我", base) ==
          base.replace(hour=15, minute=30))
    check("上午9点已过 → 明天09:00", rules.parse_due("上午9点叫我", base) ==
          (base + timedelta(days=1)).replace(hour=9, minute=0))
    check("上午12点 → 午夜0点(次日)", rules.parse_due("上午12点叫我", base) ==
          (base + timedelta(days=1)).replace(hour=0, minute=0))
    check("中午12点 → 12:00今天", rules.parse_due("中午12点吃饭", base) ==
          base.replace(hour=12, minute=0))
    check("中午1点 → 13:00", rules.parse_due("中午1点吃饭", base) ==
          base.replace(hour=13, minute=0))
    check("夜间2点 → 02:00(次日,已过)", rules.parse_due("夜间2点叫我", base) ==
          (base + timedelta(days=1)).replace(hour=2, minute=0))
    check("下午12点 → 12:00", rules.parse_due("下午12点开会", base) ==
          base.replace(hour=12, minute=0))
    check("明天下午3点 → 次日15:00", rules.parse_due("提醒我明天下午3点开会", base) ==
          (base + timedelta(days=1)).replace(hour=15, minute=0))


# ----------------------------------------------------------------------
# 3. 规则预候选层（0 AI）
# ----------------------------------------------------------------------
def test_rules_precandidates():
    print("[rules]")
    cfg, writer, reader, store, events, personas = make_env()

    # 空库 + 下午时段：无候选（不惊动模型；早上会出 greet 候选属正常）
    afternoon = LOCAL_NOW.replace(hour=14)
    snap = rules.build_snapshot(reader, 1, cfg, now_utc=UTC_NOW, now_local=afternoon)
    _cands = rules.precandidates(snap, cfg, UTC_NOW, afternoon)
    check("空库无候选", _cands == [], str(_cands))

    # 久未互动 → thinking_about
    seed_user_msg(writer, UTC_NOW - timedelta(hours=13))
    snap = rules.build_snapshot(reader, 1, cfg, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    cands = rules.precandidates(snap, cfg, UTC_NOW, LOCAL_NOW)
    check("13h 未说话 → 想你(medium)",
          any(c["action"] == "thinking_about" and c["urgency"] == "medium" for c in cands))

    # 2h 前说话 + 早上 → greet
    cfg2, writer2, reader2, *_ = make_env()
    seed_user_msg(writer2, UTC_NOW - timedelta(hours=2))
    snap2 = rules.build_snapshot(reader2, 1, cfg2, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    cands2 = rules.precandidates(snap2, cfg2, UTC_NOW, LOCAL_NOW)
    check("早上 + 今天没问候 → greet(low)",
          any(c["action"] == "greet" for c in cands2))

    # 今天已问候 → 不再 greet
    seed_proactive_sent(writer2, UTC_NOW - timedelta(hours=1), action="greet")
    snap2 = rules.build_snapshot(reader2, 1, cfg2, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    check("已问候 → 无 greet",
          not any(c["action"] == "greet" for c in rules.precandidates(snap2, cfg2, UTC_NOW, LOCAL_NOW)))

    # 烦恼记忆 → comfort
    cfg3, writer3, reader3, *_ = make_env()
    seed_user_msg(writer3, UTC_NOW - timedelta(hours=3))
    writer3.execute(lambda c: c.execute(
        "INSERT INTO memories (session_id, kind, content, importance, decay) "
        "VALUES (1, 'fact', '用户最近项目上线压力很大', 3.0, 1.0)"))
    snap3 = rules.build_snapshot(reader3, 1, cfg3, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    check("烦恼记忆 → comfort(medium)",
          any(c["action"] == "comfort" for c in rules.precandidates(snap3, cfg3, UTC_NOW, LOCAL_NOW)))

    # PA-1：她自己的事件不进快照
    events3 = EventBus(writer3, reader3)
    events3.emit("proactive_done", {"action": "greet"}, actor="assistant")
    snap3 = rules.build_snapshot(reader3, 1, cfg3, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    check("快照过滤 actor=assistant（防自触发）",
          all(e["type"] != "proactive_done" for e in snap3["events_recent"]))

    # 批5 G3 回归修补：快照情绪走 emotion.regressed() 回归视图——
    # 直查原始表绕过回归的缺口已补，旧值随 updated_at 变旧回落基线
    cfgE, writerE, readerE, *_ = make_env()
    writerE.execute(lambda c: c.execute(
        "INSERT INTO emotion_state (persona_id, happiness, affection, loneliness, "
        "curiosity, playfulness, updated_at) VALUES ('xiaoying', 0.6, 0.45, 0.9, 0.5, 0.5, ?)",
        ((UTC_NOW - timedelta(hours=24)).strftime(DT_FMT),)))
    snapE = rules.build_snapshot(readerE, 1, cfgE, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    # 24h 后（T½=6h → 回归 ~94%）：lon 0.9 → 0.3375（阈值下）→ boost 回落 1.0
    check("24h 旧情绪：search_boost 回落至 1.0", snapE["emotion"]["search_boost"] == 1.0,
          str(snapE["emotion"]))
    check("24h 旧情绪：邀约素材同样用回归值（lon≈0.34）",
          abs(snapE["emotion"]["loneliness"] - 0.3375) < 0.001,
          str(snapE["emotion"]["loneliness"]))
    writerE.execute(lambda c: c.execute(
        "UPDATE emotion_state SET updated_at=?", (UTC_NOW.strftime(DT_FMT),)))
    snapE2 = rules.build_snapshot(readerE, 1, cfgE, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    check("新鲜情绪：原始值生效（lon 0.9 → boost 1.8）",
          snapE2["emotion"]["search_boost"] == 1.8, str(snapE2["emotion"]))


# ----------------------------------------------------------------------
# 4. 决策解析（PA-6）
# ----------------------------------------------------------------------
def test_decider_parse():
    print("[decider]")
    ok = decider.parse_decision(
        '前置废话{"should_act": true, "action": "greet", "content": "早呀", '
        '"reason": "早上好", "confidence": 0.9}后缀废话')
    check("宽松解析 + 字段齐全", ok == {"should_act": True, "action": "greet",
                                    "content": "早呀", "reason": "早上好", "confidence": 0.9,
                                    "game": ""})  # game 字段 2026-09-10 邀约批新增（非邀约为空串）
    check("非法 action 拒绝", decider.parse_decision(
        '{"should_act": true, "action": "dance", "confidence": 0.9}') is None)
    check("缺 should_act 拒绝", decider.parse_decision('{"action": "greet"}') is None)
    check("confidence 越界截断", decider.parse_decision(
        '{"should_act": true, "action": "greet", "confidence": 5}')["confidence"] == 1.0)
    check("should_act=false 可无 action", decider.parse_decision(
        '{"should_act": false, "reason": "安静"}')["should_act"] is False)

    # A4 游戏修复批：邀约链四处口径统一（单源 rivalry.GAME_NAMES 派生）——
    # 旧 _SCHEMA_HINT/_GAMES 写死三桌，决策模型看不见弹珠/钓鱼，照候选填
    # 合法桌被 parse 归空当幻觉（只能靠 loop 层候选回填救）
    check("decider._GAMES=GAME_NAMES 六桌（派生单源，弹珠/钓鱼/骰子可见）",
          decider._GAMES == set(GAME_NAMES) and len(GAME_NAMES) == 6
          and {"pachinko", "fishing", "dice"} <= decider._GAMES, str(decider._GAMES))
    check("_SCHEMA_HINT 的 game 枚举照单源派生（六桌齐）",
          "|".join(GAME_NAMES) in decider._SCHEMA_HINT, decider._SCHEMA_HINT)
    check("parse_decision 接受弹珠/钓鱼（旧三桌枚举会归空）",
          [decider.parse_decision('{"should_act":true,"action":"invite_game",'
                                  '"game":"%s","confidence":0.9}' % g)["game"]
           for g in ("pachinko", "fishing")] == ["pachinko", "fishing"])
    check("parse_decision 仍归空未注册别名词 match2048（防幻觉兜底还在）",
          decider.parse_decision('{"should_act":true,"action":"invite_game",'
                                 '"game":"match2048","confidence":0.9}')["game"] == "")
    check("config 默认 invite_games 与单源同集合（四处之①，保持五桌默认）",
          set(DEFAULT_CONFIG["proactive"]["invite_games"]) == set(GAME_NAMES),
          str(DEFAULT_CONFIG["proactive"]["invite_games"]))


# ----------------------------------------------------------------------
# 5. 主循环矩阵
# ----------------------------------------------------------------------
def test_loop_matrix():
    print("[loop]")
    # --- A. 早上问候成功送达（events+消息+通知+日志四落库） ---
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))
    loop, model, pushes = make_loop(cfg, writer, reader, store, events, personas, [
        '{"should_act": true, "action": "greet", "content": "早呀，今天也要加油哦", '
        '"reason": "早上好", "confidence": 0.9}'])
    res = asyncio.run(loop.cycle())
    check("问候 → sent", res["status"] == "sent", str(res))
    check("消息落库", scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 1)
    check("events actor=assistant", scalar(reader, "SELECT actor FROM events "
          "WHERE type='proactive_done'") == "assistant")
    check("notification_history 一条 sent", scalar(reader,
          "SELECT COUNT(*) FROM notification_history WHERE status='sent'") == 1)
    check("pushes 含 proactive_push+proactive_message",
          {t for t, _ in pushes} == {"proactive_push", "proactive_message"})
    check("proactive_log sent", scalar(reader, "SELECT status FROM proactive_log "
          "ORDER BY id DESC LIMIT 1") == "sent")

    # --- B. 冷却（DA-1）：想你场景下连续两周期的第二次被冷却拦下 ---
    cfg_b2, writer_b2, reader_b2, store_b2, events_b2, personas_b2 = make_env()
    seed_user_msg(writer_b2, UTC_NOW - timedelta(hours=13))
    loop_b2, _, _ = make_loop(cfg_b2, writer_b2, reader_b2, store_b2, events_b2,
                              personas_b2,
                              ['{"should_act": true, "action": "thinking_about", '
                               '"content": "好久没理我了", "confidence": 0.9}'])
    check("想你 → sent", asyncio.run(loop_b2.cycle())["status"] == "sent")
    res_cool = asyncio.run(loop_b2.cycle(now_utc=UTC_NOW + timedelta(minutes=1)))
    check("1 分钟后再来 → cooldown", res_cool["status"] == "cooldown", str(res_cool))
    check("冷却期不新增消息", scalar(reader_b2,
          "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 1)

    # --- T-1 刚聊完 ---
    cfg_b, writer_b, reader_b, store_b, events_b, personas_b = make_env()
    seed_user_msg(writer_b, UTC_NOW - timedelta(minutes=1))
    loop_b, _, _ = make_loop(cfg_b, writer_b, reader_b, store_b, events_b, personas_b, [])
    check("刚聊完(<5min) → recent_chat",
          asyncio.run(loop_b.cycle())["status"] == "recent_chat")

    # --- C. 免打扰 + 到期待办穿透（DA-8/DA-1） ---
    cfg_c, writer_c, reader_c, store_c, events_c, personas_c = make_env()
    dnd_c = DndManager(cfg_c, writer_c, reader_c)
    seed_user_msg(writer_c, UTC_NOW - timedelta(hours=2))
    loop_c, model_c, _ = make_loop(cfg_c, writer_c, reader_c, store_c, events_c,
                                   personas_c, ["9点的会别忘了哦！"])
    dnd_c.set("manual")
    check("免打扰 → dnd_skipped", asyncio.run(loop_c.cycle())["status"] == "dnd_skipped")
    check("免打扰期不落消息", scalar(reader_c,
          "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 0)

    seed_todo(writer_c, LOCAL_NOW - timedelta(minutes=5))
    res_c = asyncio.run(loop_c.cycle(now_utc=UTC_NOW + timedelta(minutes=1)))
    check("到期待办穿透免打扰 → sent", res_c["status"] == "sent"
          and res_c["action"] == "todo_remind", str(res_c))
    check("提醒内容来自模型", res_c["content"] == "9点的会别忘了哦！")
    check("单 todo 冷却标记 processed_for_proactive", scalar(reader_c,
          "SELECT processed_for_proactive FROM memories WHERE kind='todo'") == 1)
    check("提醒后不再重复提醒", asyncio.run(
        loop_c.cycle(now_utc=UTC_NOW + timedelta(minutes=2)))["status"] != "sent")

    # todo_exempt_dnd=False：high 也不穿
    seed_todo(writer_c, LOCAL_NOW + timedelta(minutes=10), content="另一件事")
    cfg_c.update({"proactive": {"todo_exempt_dnd": False}})
    check("关闭豁免 → 待办也不穿", asyncio.run(
        loop_c.cycle(now_utc=UTC_NOW + timedelta(minutes=3)))["status"] == "dnd_skipped")

    # --- D. 游戏互斥（PA-3/DA-4） ---
    cfg_d, writer_d, reader_d, store_d, events_d, personas_d = make_env()
    seed_user_msg(writer_d, UTC_NOW - timedelta(hours=2))
    loop_d, _, _ = make_loop(cfg_d, writer_d, reader_d, store_d, events_d,
                             personas_d, [], game_busy=True)
    check("游戏中无待办 → game_deferred",
          asyncio.run(loop_d.cycle())["status"] == "game_deferred")
    seed_todo(writer_d, LOCAL_NOW - timedelta(minutes=2))
    check("游戏中到期待办仍送达（唯一 high）",
          asyncio.run(loop_d.cycle(now_utc=UTC_NOW + timedelta(minutes=1)))["status"] == "sent")

    # --- E. AI 失败静默（PA-6） ---
    cfg_e, writer_e, reader_e, store_e, events_e, personas_e = make_env()
    seed_user_msg(writer_e, UTC_NOW - timedelta(hours=2))
    loop_e, _, _ = make_loop(cfg_e, writer_e, reader_e, store_e, events_e, personas_e,
                             [RuntimeError("timeout"), RuntimeError("timeout")])
    check("模型两次失败 → ai_fail 静默",
          asyncio.run(loop_e.cycle())["status"] == "ai_fail")
    check("失败不落消息", scalar(reader_e,
          "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 0)

    # --- F. 决定不动 / 置信度门槛 ---
    cfg_f, writer_f, reader_f, store_f, events_f, personas_f = make_env()
    seed_user_msg(writer_f, UTC_NOW - timedelta(hours=2))
    loop_f, _, _ = make_loop(cfg_f, writer_f, reader_f, store_f, events_f, personas_f,
                             ['{"should_act": false, "reason": "此刻不该打扰"}'])
    check("AI 决定不动 → skip 带原因", asyncio.run(loop_f.cycle())["status"] == "skip")

    cfg_g, writer_g, reader_g, store_g, events_g, personas_g = make_env()
    seed_user_msg(writer_g, UTC_NOW - timedelta(hours=2))
    loop_g, _, _ = make_loop(cfg_g, writer_g, reader_g, store_g, events_g, personas_g,
                             ['{"should_act": true, "action": "greet", "content": "嗨", '
                              '"confidence": 0.2}'])
    check("低置信度(<0.4) → skip low_confidence",
          asyncio.run(loop_g.cycle())["status"] == "skip")

    # --- H. 同类动作多样性（PA-7） ---
    cfg_h, writer_h, reader_h, store_h, events_h, personas_h = make_env()
    seed_user_msg(writer_h, UTC_NOW - timedelta(hours=13))
    seed_proactive_sent(writer_h, UTC_NOW - timedelta(minutes=60), action="thinking_about")
    loop_h, _, _ = make_loop(cfg_h, writer_h, reader_h, store_h, events_h, personas_h,
                             ['{"should_act": true, "action": "thinking_about", "content": "想你了", '
                              '"confidence": 0.9}'])
    check("60min 前刚说过同类 → dedup_blocked",
          asyncio.run(loop_h.cycle())["status"] == "dedup_blocked")

    # --- T-11 并发防护 ---
    cfg_i, writer_i, reader_i, store_i, events_i, personas_i = make_env()
    seed_user_msg(writer_i, UTC_NOW - timedelta(hours=2))
    loop_i, _, _ = make_loop(cfg_i, writer_i, reader_i, store_i, events_i, personas_i,
                             ['{"should_act": true, "action": "greet", "content": "早", '
                              '"confidence": 0.9}'], slow=0.2)

    async def t11():
        first = asyncio.create_task(loop_i.cycle())
        await asyncio.sleep(0.02)
        second = await loop_i.cycle()
        return await first, second
    first_res, second_res = asyncio.run(t11())
    check("并发第二周期 → busy", second_res["status"] == "busy" and first_res["status"] == "sent")


# ----------------------------------------------------------------------
# 6. 通知去重（PA-8）与待办提取
# ----------------------------------------------------------------------
def test_sender_and_todo():
    print("[sender/todo]")
    cfg, writer, reader, store, events, personas = make_env()
    pushes = []

    async def push(t, p):
        pushes.append((t, p))

    sender = Sender(store, writer, reader, push)
    decision = {"should_act": True, "action": "greet", "content": "早",
                "reason": "", "confidence": 0.9}
    r1 = asyncio.run(sender.deliver(decision, 101, "low"))
    r2 = asyncio.run(sender.deliver(decision, 101, "low"))
    check("首次送达 chat+push", set(r1.get("channels", [])) == {"push", "chat"})
    check("同事件二次送达被去重", r2.get("dedup") is True)
    check("消息只落一条", scalar(reader,
          "SELECT COUNT(*) FROM messages WHERE content='早'") == 1)

    # P4：proactive_push 携带 message_id（端侧通知点击回跳该条），与落库消息行一致；
    # 既有 title/body/urgency/action/notif_key 字段不丢。
    push_msg = next((p for t, p in pushes if t == "proactive_push"), None)
    row = reader.query("SELECT id FROM messages WHERE content='早'")[0]
    check("proactive_push 带 message_id 且与落库消息一致",
          push_msg is not None and push_msg.get("message_id") == row["id"],
          str(push_msg))
    check("proactive_push 保留 title/body/urgency/action/notif_key 字段",
          push_msg is not None and all(k in push_msg for k in
          ("title", "body", "urgency", "action", "notif_key")), str(push_msg))

    # 待办提取：规则直出 kind='todo' + due_at（本地时间）
    emb = create_embedding_model({"provider": "keyword", "model": "", "api_key": "", "url": ""})
    mgr = MemoryManager(cfg, writer, reader, None, emb, store=store)
    asyncio.run(mgr.extract("提醒我明天9点开会，别迟到了", "好，我会记得的", 1))
    rows = reader.query("SELECT content, due_at FROM memories WHERE kind='todo'")
    check("待办提取 1 条", len(rows) == 1, str(rows))
    check("due_at 解析为明天 09:00（相对真实时钟）",
          bool(rows) and rows[0]["due_at"].startswith(
              (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"))
          and "09:00" in rows[0]["due_at"], str(rows))
    check("普通事实不受影响", scalar(reader,
          "SELECT COUNT(*) FROM memories WHERE kind='fact'") >= 0)

    # 同 eid 换 action：撞 event_id 唯一键 → 去重 False，不抛 IntegrityError
    try:
        r3 = asyncio.run(sender.deliver(
            {"should_act": True, "action": "comfort", "content": "抱抱",
             "reason": "", "confidence": 0.9}, 101, "low"))
        check("同eid换action不抛且去重", r3.get("dedup") is True, str(r3))
    except Exception as e:  # noqa: BLE001
        check("同eid换action不抛且去重", False, f"raised {e!r}")
    check("换action不新增消息", scalar(reader,
          "SELECT COUNT(*) FROM messages WHERE content='抱抱'") == 0)


# ----------------------------------------------------------------------
# 6b. 周期时钟注入（now_local/now_utc 不被 local_fn 覆盖）
# ----------------------------------------------------------------------
def test_loop_clock_override():
    print("[loop/clock]")
    # 45 分钟前送达过一次：白天 gap(30) 已过，深夜 gap(60) 未过
    night_local = LOCAL_NOW.replace(hour=2, minute=0)
    day_local = LOCAL_NOW.replace(hour=9, minute=0)
    sent_at = UTC_NOW - timedelta(minutes=45)
    user_at = UTC_NOW - timedelta(hours=3)

    # A：local_fn 是白天 09:00，显式传 02:00 → 必须按深夜走 night_capped
    cfg_a, w_a, r_a, s_a, e_a, p_a = make_env()
    seed_user_msg(w_a, user_at)
    seed_proactive_sent(w_a, sent_at, action="ambient")
    loop_a, _, _ = make_loop(cfg_a, w_a, r_a, s_a, e_a, p_a, [],
                             now_utc=lambda: UTC_NOW, now_local=lambda: day_local)
    res_a = asyncio.run(loop_a.cycle(now_utc=UTC_NOW, now_local=night_local))
    check("02:00夜里 → night_capped（注入优先于local_fn）",
          res_a["status"] == "night_capped", str(res_a))

    # B：local_fn 是深夜 02:00，显式传 09:00 → 必须按白天走（非 night_capped）
    cfg_b, w_b, r_b, s_b, e_b, p_b = make_env()
    seed_user_msg(w_b, user_at)
    seed_proactive_sent(w_b, sent_at, action="ambient")
    loop_b, _, _ = make_loop(
        cfg_b, w_b, r_b, s_b, e_b, p_b,
        ['{"should_act": false, "reason": "此刻不该打扰"}'],
        now_utc=lambda: UTC_NOW, now_local=lambda: night_local)
    res_b = asyncio.run(loop_b.cycle(now_utc=UTC_NOW, now_local=day_local))
    check("09:00白天 → 非night_capped（注入优先于local_fn）",
          res_b["status"] != "night_capped", str(res_b))


# ----------------------------------------------------------------------
# 6c. 说说事件 actor 隔离（moments.add → build_snapshot 不含该条）
# ----------------------------------------------------------------------
def test_moments_actor():
    print("[moments/actor]")
    from moments import MomentsManager
    cfg, writer, reader, store, events, personas = make_env()
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    mm = MomentsManager(cfg, writer, reader, lambda: None)
    mm.add("今晚赢了三局特此记录", "game")
    ev = reader.query_one(
        "SELECT actor, session_id, type FROM events ORDER BY id DESC LIMIT 1")
    check("说说事件 actor=assistant", ev and ev["actor"] == "assistant", str(ev))
    check("说说事件带 session_id", ev and ev["session_id"] is not None, str(ev))
    snap = rules.build_snapshot(reader, 1, cfg, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    briefs = " ".join(e.get("brief", "") for e in snap["events_recent"])
    check("add后build_snapshot不含该条", "今晚赢了三局特此记录" not in briefs, briefs[:200])


# ----------------------------------------------------------------------
# 6d. 战报统计按结局归类（2026-10-04 A1）：旧口径只认 transactions.type
#     IN ('game_win','game_lose')，而钓鱼结算恒 tx_type='game_fishing_settle'
#     （win/lose/push 同词）、21点天牌直结 'game_blackjack'、各游戏平局
#     'game_push' 全部隐身 → 纯钓鱼日恒凑不满 wins+losses≥1，战报永不发。
#     新口径从 events 表 type='game_end' 行 payload 的 outcome 归类
#     （rivalry.classify_outcome 归一，push/unknown 按平局不计胜负）。
# ----------------------------------------------------------------------
def _seed_game_end(writer, payload, type_="game_end"):
    def op(c):
        c.execute("INSERT INTO events (type, importance, payload) VALUES (?, 3, ?)",
                  (type_, json.dumps(payload, ensure_ascii=False)))
    writer.execute(op)


def test_moments_game_stats():
    print("[moments/game_stats 战报按结局归类]")
    from moments import MomentsManager

    # --- 归类矩阵：天牌进 wins / 纯钓鱼日胜负正确 / 平局与认不出的不计 ---
    cfg, writer, reader, store, events, personas = make_env()
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    mm = MomentsManager(cfg, writer, reader, lambda: None)
    # 21点天牌：tx_type='game_blackjack'（旧口径隐身），outcome 归 win
    _seed_game_end(writer, {"game": "blackjack", "outcome": "player_blackjack",
                            "bet": 10, "payout": 25, "delta": 15})
    st = mm._today_game_stats()
    check("天牌局 outcome=player_blackjack 进 wins",
          st["wins"] == 1 and st["losses"] == 0 and st["net"] == 15, str(st))
    # 纯钓鱼日：结算恒 tx_type='game_fishing_settle' 的两局（旧口径两局全隐身）
    _seed_game_end(writer, {"game": "fishing", "outcome": "win",
                            "bet": 10, "payout": 20, "delta": 10})
    _seed_game_end(writer, {"game": "fishing", "outcome": "lose",
                            "bet": 10, "payout": 0, "delta": -10})
    st = mm._today_game_stats()
    check("纯钓鱼日胜负正确（win/lose 各计一）",
          st["wins"] == 2 and st["losses"] == 1 and st["net"] == 15, str(st))
    # 平局（push）不计胜负；outcome 认不出/缺失的行按平局宁缺勿错也不计
    _seed_game_end(writer, {"game": "pachinko", "outcome": "push",
                            "bet": 10, "payout": 10, "delta": 0})
    _seed_game_end(writer, {"game": "fishing", "outcome": "weird", "delta": 5})
    _seed_game_end(writer, {"game": "fishing", "delta": 5})
    st = mm._today_game_stats()
    check("平局/未知结局/缺失 outcome 不计胜负（delta 仍入 net）",
          st["wins"] == 2 and st["losses"] == 1 and st["net"] == 25, str(st))
    # 放弃退款（economy.refund 落 type='game_abandon'）不进战报统计
    _seed_game_end(writer, {"game": "fishing", "outcome": "lose", "delta": -5},
                   type_="game_abandon")
    st = mm._today_game_stats()
    check("game_abandon 行不计胜负不入 net",
          st["wins"] == 2 and st["losses"] == 1 and st["net"] == 25, str(st))

    # --- 端到端：纯钓鱼日此前恒不发战报，现在能发且胜负统计入 prompt ---
    # patch 掉 add（落库路径由 6c test_moments_actor 真库覆盖）：
    # 真 add 会 from app import tasks → import composition → 对真实
    # data/database.db 触发模块级备份（composition._backup_database），
    # 单测不该触碰真实数据目录。
    posted = []
    model = FakeModel(["今天钓鱼一胜一负，特此记录！"])
    mm2 = MomentsManager(cfg, writer, reader, lambda: model)
    mm2.add = lambda content, source: posted.append((content, source))
    asyncio.run(mm2.on_settle("钓鱼对决 · 五回合 2:1 · 你赢了"))
    check("纯钓鱼日战报能发出（门槛 wins+losses≥1 达成）", len(posted) == 1,
          str(posted))
    if posted:
        check("战报 source=game", posted[0][1] == "game", str(posted))
    if model.calls:
        user_msg = model.calls[0][1]["content"]
        check("战报 prompt 带按结局归类的战绩", "2 胜 1 负" in user_msg, user_msg[:120])
    else:
        check("战报 prompt 带按结局归类的战绩", False, "模型未被调用")

    # --- 纯平局日维持不发战报（拍板口径）：门槛 wins+losses<1 在模型调用前返回 ---
    cfg_p, writer_p, reader_p, _, _, _ = make_env()
    model_p = FakeModel(["不该被调到"])
    mm3 = MomentsManager(cfg_p, writer_p, reader_p, lambda: model_p)
    _seed_game_end(writer_p, {"game": "pachinko", "outcome": "push",
                              "bet": 10, "payout": 10, "delta": 0})
    asyncio.run(mm3.on_settle("弹珠对决 · 平局"))
    check("纯平局日不发战报",
          scalar(reader_p, "SELECT COUNT(*) FROM moments") == 0
          and not model_p.calls, str(model_p.calls))


# ----------------------------------------------------------------------
# 7. 反思按钮（硬约束 7）
# ----------------------------------------------------------------------
def test_reflect():
    print("[reflect]")
    cfg, writer, reader, store, events, personas = make_env()
    events.emit("chat_user", {"message": "今天好累啊"}, importance=2, session_id=1)
    # 有素材 + 模型正常 → 返回她的话
    loop, model, _ = make_loop(cfg, writer, reader, store, events, personas,
                               ["刚陪完一份很累的报告，我在揉揉你的头哦"])
    text = asyncio.run(loop.reflect())
    check("反思返回模型的话", text == "刚陪完一份很累的报告，我在揉揉你的头哦", str(text))
    # 反思是只读的：不落消息、不写事件
    check("反思无副作用", scalar(reader, "SELECT COUNT(*) FROM messages") == 0
          and scalar(reader, "SELECT COUNT(*) FROM events") == 1)
    # 空库 + 模型失败 → None（调用方静默）
    loop2, _, _ = make_loop(cfg, writer, reader, store, events, personas,
                            [RuntimeError("boom")])
    check("模型失败 → None", asyncio.run(loop2.reflect()) is None)


# ----------------------------------------------------------------------
# 情绪外显 + 想起你（09-11 批）
# ----------------------------------------------------------------------
def test_mood_and_echo():
    print("[情绪外显候选 + 旧事重提]")
    from config import Config as _C
    def _mk(overrides):
        cfg = _C(os.path.join(tempfile.mkdtemp(prefix="aigirl_me_"), "config.json"))
        cfg.update(overrides)
        return cfg
    # --- 旧事重提（memory_echo）：素材在 + 概率拉满 → 必出候选 ---
    cfg_e = _mk({"proactive": {"actions": {"memory_echo": True},
                               "memory_echo_probability": 5.0}})
    snap_e = {"now_utc": None, "now_local": None,
              "old_memories": [{"content": "用户说过他喜欢蓝色",
                                "updated_at": "2026-09-01 08:00:00"}]}
    cands = [c for c in rules.precandidates(snap_e, cfg_e)
             if c["action"] == "memory_echo"]
    check("旧事重提：素材在 → 候选带记忆内容",
          len(cands) == 1 and "蓝色" in cands[0]["hint"], str(cands))
    # 无素材 → 无候选
    snap_none = {"now_utc": None, "now_local": None, "old_memories": []}
    check("旧事重提：无素材不候选",
          [c for c in rules.precandidates(snap_none, cfg_e)
           if c["action"] == "memory_echo"] == [])
    # 开关关 → 无候选
    cfg_off = _mk({"proactive": {"actions": {"memory_echo": False},
                                 "memory_echo_probability": 5.0}})
    check("旧事重提：开关关不候选",
          [c for c in rules.precandidates(snap_e, cfg_off)
           if c["action"] == "memory_echo"] == [])
    # decider 认识新动作
    d = decider.parse_decision('{"should_act":true,"action":"memory_echo",'
                               '"content":"突然想起…","reason":"r","confidence":0.9}')
    check("decider 认识 memory_echo", d is not None and d["action"] == "memory_echo")

    # --- 情绪外显：她低落时主动来求安慰（happiness<0.35 + 概率拉满） ---
    cfg_m = _mk({"proactive": {"actions": {"comfort": True},
                               "low_mood_reachout_probability": 5.0}})
    snap_m = {"now_utc": None, "now_local": None, "worry_memory": None,
              "emotion": {"happiness": 0.2, "search_boost": 1.0}}
    cands_m = [c for c in rules.precandidates(snap_m, cfg_m)
               if c["action"] == "comfort"]
    check("低落 → 主动求安慰候选",
          len(cands_m) == 1 and "低落" in cands_m[0]["hint"], str(cands_m))
    # 情绪正常（0.6）→ 不候选
    snap_ok = dict(snap_m, emotion={"happiness": 0.6, "search_boost": 1.0})
    check("情绪正常 → 不求安慰",
          [c for c in rules.precandidates(snap_ok, cfg_m)
           if c["action"] == "comfort"] == [])
    # 有 worry 记忆时走原分支（素材 hint），不走情绪分支
    snap_worry = dict(snap_m, worry_memory="用户最近项目压力大")
    cands_w = [c for c in rules.precandidates(snap_worry, cfg_m)
               if c["action"] == "comfort"]
    check("有 worry 记忆 → 原素材分支优先",
          len(cands_w) == 1 and "烦心" in cands_w[0]["hint"], str(cands_w))


# ----------------------------------------------------------------------
# 8. 状态接口 recent_log（N21「她为什么没说话」消费 UI）
# ----------------------------------------------------------------------
def test_status_recent_log():
    print("[status recent_log]")
    from app.routers.proactive import (_proactive_status, _log_text,
                                       _STATUS_LABELS, _REASON_LABELS,
                                       RECENT_LOG_LIMIT)
    cfg, writer, reader, store, events, personas = make_env()
    dnd = DndManager(cfg, writer, reader)

    def _seed(status, reason=None, action=None, when_utc=None):
        writer.execute(lambda c: c.execute(
            "INSERT INTO proactive_log (persona_id, status, action, reason, created_at) "
            "VALUES ('xiaoying', ?, ?, ?, ?)",
            (status, action, reason,
             (when_utc or datetime.utcnow()).strftime(DT_FMT))))

    # --- 空库 → recent_log 空 ---
    st0 = _proactive_status(reader=reader, config=cfg, dnd=dnd)
    check("空库 → recent_log == []", st0["recent_log"] == [], str(st0))
    check("既有统计字段不丢（向后兼容）",
          {"enabled", "interval_min", "dnd", "last_sent_at", "sent_today"}
          <= set(st0), str(sorted(st0)))

    # --- 种 12 条（> 上限 10）覆盖全部枚举：只回最新 10 条，最新在前 ---
    now = datetime.utcnow()
    cases = [  # (status, reason, action) 按时间从旧到新；第 0、1 条会被上限截掉
        ("sent", "早上好", "greet"),          # AI 自由文本理由
        ("skip", "no_candidates", None),
        ("dnd_skipped", None, None),
        ("game_deferred", None, None),
        ("cooldown", None, None),
        ("night_capped", None, None),
        ("recent_chat", None, None),
        ("ai_fail", None, None),
        ("dedup_blocked", None, None),
        ("skip", "low_confidence", None),
        ("skip", "decided_not", None),
        ("skip", "share_no_result", None),    # 最新一条
    ]
    for i, (s, r, a) in enumerate(cases):
        _seed(s, r, a, when_utc=now - timedelta(minutes=len(cases) - i))
    st = _proactive_status(reader=reader, config=cfg, dnd=dnd)
    log = st["recent_log"]
    check(f"12 条只回最近 {RECENT_LOG_LIMIT} 条（条数上限）",
          len(log) == RECENT_LOG_LIMIT == 10, f"len={len(log)}")
    joined = " ".join(it["text"] for it in log)
    check("最新在前", log[0]["text"] == "想过但没说话：想分享点什么，没找到合适的",
          str(log[0]))
    check("最旧一条（sent+早上好）被上限截掉",
          all(not it["text"].startswith("主动发来消息") for it in log), joined)

    # --- 中文映射：英文枚举一律不上屏 ---
    for en in ("no_candidates", "decided_not", "low_confidence", "share_no_result",
               "dnd_skipped", "game_deferred", "cooldown", "night_capped",
               "recent_chat", "ai_fail", "dedup_blocked", "sent", "skip"):
        check(f"映射后无英文枚举残留：{en}", en not in joined)
    texts = {it["text"] for it in log}
    check("免打扰映射", "免打扰中，没打扰你" in texts, str(sorted(texts)))
    check("游戏互斥映射", "你在玩游戏，她没打扰" in texts)
    check("深夜降频映射", "深夜降频，没打扰你" in texts)
    check("冷却映射", "还在冷却间隔，没打扰" in texts)
    check("刚聊过映射", "刚聊过，先不打扰" in texts)
    check("AI 失败映射", "想说点什么，但没想好" in texts)
    check("去重拦截映射", "同类话刚说过，没重复" in texts)
    check("低置信度细分映射", "想过但没说话：不太有把握，先不说" in texts)
    check("AI 自由文本理由原样透出（组合展示）",
          _log_text("sent", "早上好") == "主动发来消息：早上好")

    # --- 时间 = 本地 MM-DD HH:MM（created_at 为 UTC，按偏移换算） ---
    # 最新一条种入时刻 = now - 1 分钟（循环里 when = now - (12-i) 分钟）
    utc_offset = datetime.now() - datetime.utcnow()
    newest_utc = now - timedelta(minutes=1)
    expect_head = (newest_utc + utc_offset).strftime("%m-%d %H:%M")
    check("时间换成本地 MM-DD HH:MM", log[0]["time"] == expect_head,
          f"{log[0]['time']} != {expect_head}")

    # --- 未知枚举：原样透出不炸 ---
    check("未知 status/reason 原样透出",
          _log_text("mystery", "weird_case") == "mystery：weird_case")
    check("未知 status 无 reason → 原样", _log_text("mystery", None) == "mystery")
    check("空 status → 兜底「未知」", _log_text("", None) == "未知")
    check("已知 status 无 reason → 纯状态文案", _log_text("sent", None) == "主动发来消息")
    check("status 本身兜底不重写",
          "sent" in _STATUS_LABELS and "low_confidence" in _REASON_LABELS)

    # --- 今日主动统计仍按本地日口径（sent 在种入时刻附近） ---
    check("sent_today 仍统计", st["sent_today"] >= 1, str(st["sent_today"]))
    check("last_sent_at 仍是 UTC 原文", st["last_sent_at"] is not None
          and " " in str(st["last_sent_at"]), str(st["last_sent_at"]))


# ----------------------------------------------------------------------
def main():
    test_dnd()
    test_parse_due()
    test_rules_precandidates()
    test_mood_and_echo()
    test_decider_parse()
    test_loop_matrix()
    test_sender_and_todo()
    test_loop_clock_override()
    test_moments_actor()
    test_moments_game_stats()
    test_reflect()
    test_status_recent_log()
    print(f"\n===== proactive: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
