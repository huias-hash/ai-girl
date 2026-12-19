"""主动周期链路 fake-LLM 端到端测试（P1-2 / A 详设 §2.1 链路）。

链路：proactive/loop.py 快照 → rules 候选(0 AI) → decider 决策 → sender 送达。
零出网、零真实 LLM：决策模型全部走脚本 FakeModel；DB / 配置 / 事件全隔离临时目录。

核心契约（代码地图 §4.3、loop.py 文件头）：每个周期无论结果——送达成功 /
决定不动 / 模型异常 / 送达失败——都必须在 proactive_log 留一条记录。本套件
断言打在"有一条 log"上，而不是"没抛异常"。

运行：python tests/test_proactive_cycle.py
"""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 先于一切 app 导入把数据目录隔离进临时目录（同 test_proactive / test_emotion 手法）
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="aigirl_proactive_cycle_comp_"))

from config import Config                       # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus             # noqa: E402
import db as schema                             # noqa: E402
from store import Store                         # noqa: E402
from persona import PersonaManager              # noqa: E402
from proactive import rules                     # noqa: E402
from proactive.loop import ProactiveLoop        # noqa: E402

PASS = 0
FAIL = 0

# 固定双时钟：本地周四 08:00（greet 窗口内、非深夜）= UTC 00:00（+8 时区）
LOCAL_NOW = datetime(2026, 9, 3, 8, 0, 0)
UTC_NOW = LOCAL_NOW - timedelta(hours=8)
DT_FMT = "%Y-%m-%d %H:%M:%S"

GREET_OK = ('{"should_act": true, "action": "greet", "content": "早呀，今天也要加油哦", '
            '"reason": "早上好", "confidence": 0.9}')
DECIDE_NOT = '{"should_act": false, "reason": "此刻不该打扰"}'


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class FakeModel:
    """脚本化模型：按序返回回复；Exception 元素抛错模拟超时/异常。零出网。"""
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
    tmp = tempfile.mkdtemp(prefix="aigirl_cycle_")
    cfg = Config(os.path.join(tmp, "config.json"))
    # 测试确定性：关随机闲聊 / 随机约局（否则空库无候选时概率分支翻车）
    cfg.update({"proactive": {"ambient_probability": 0, "invite_probability": 0}})
    if overrides:
        cfg.update(overrides)
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    store = Store(writer, reader, lambda: 1)
    events = EventBus(writer, reader)
    personas = PersonaManager(os.path.join(tmp, "personas"), "xiaoying")
    return cfg, writer, reader, store, events, personas


def make_loop(cfg, writer, reader, store, events, personas, model,
              pushes=None, push_fn=None, sender=None, game_busy=False):
    async def default_push(t, p):
        pushes.append((t, p))

    loop = ProactiveLoop(
        cfg, writer, reader, store, events, personas,
        lambda: model, lambda: game_busy,
        push_fn or default_push, sender=sender,
        now_fn=lambda: UTC_NOW, local_fn=lambda: LOCAL_NOW)
    return loop


def seed_user_msg(writer, when_utc: datetime, text="在吗"):
    """messages.timestamp 与库约定一致：UTC。"""
    writer.execute(lambda c: c.execute(
        "INSERT INTO messages (session_id, role, content, timestamp) VALUES (1, 'user', ?, ?)",
        (text, when_utc.strftime(DT_FMT))))


def log_rows(reader):
    return reader.query(
        "SELECT id, status, action, content, reason, event_id, created_at "
        "FROM proactive_log ORDER BY id ASC")


def scalar(reader, sql, params=()):
    row = reader.query_one(sql, params)
    return list(row.values())[0] if row else None


# ----------------------------------------------------------------------
# 1. 决定说话 → 送达成功：整条链路走通，log 记 sent
# ----------------------------------------------------------------------
def test_success_delivered():
    print("[success 决策说话 → 送达成功]")
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))

    # 链路第 2 段：rules 0-AI 快照 + 预候选（决策前必须有候选，否则不惊动模型）
    snap = rules.build_snapshot(reader, 1, cfg, now_utc=UTC_NOW,
                                now_local=LOCAL_NOW, game_busy=False)
    cands = rules.precandidates(snap, cfg, now_utc=UTC_NOW, now_local=LOCAL_NOW)
    check("规则层产出候选（0 AI 段走通）", len(cands) > 0, str(cands))

    model = FakeModel([GREET_OK])
    pushes = []
    loop = make_loop(cfg, writer, reader, store, events, personas, model, pushes=pushes)
    res = asyncio.run(loop.cycle())

    check("周期返回 sent", res["status"] == "sent", str(res))
    rows = log_rows(reader)
    check("本周期留 1 条 proactive_log", len(rows) == 1, f"rows={len(rows)}")
    check("log 状态=sent", rows and rows[0]["status"] == "sent", str(rows))
    check("log 带动作与文案", rows and rows[0]["action"] == "greet"
          and "早呀" in (rows[0]["content"] or ""), str(rows))
    check("她的消息落库 1 条",
          scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 1)
    check("两个渠道推送齐全",
          {t for t, _ in pushes} == {"proactive_push", "proactive_message"}, str(pushes))
    check("events 闭环 actor=assistant",
          scalar(reader, "SELECT actor FROM events WHERE type='proactive_done'") == "assistant")
    check("决策模型被 fake 调用 1 次", len(model.calls) == 1, f"calls={len(model.calls)}")


# ----------------------------------------------------------------------
# 2. 决定不说：log 记 skip，不落消息不推送
# ----------------------------------------------------------------------
def test_decide_not():
    print("[decide_not 决定不动]")
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))

    model = FakeModel([DECIDE_NOT])
    pushes = []
    loop = make_loop(cfg, writer, reader, store, events, personas, model, pushes=pushes)
    res = asyncio.run(loop.cycle())

    check("周期返回 skip", res["status"] == "skip", str(res))
    rows = log_rows(reader)
    check("本周期留 1 条 proactive_log", len(rows) == 1, f"rows={len(rows)}")
    check("log 状态=skip", rows and rows[0]["status"] == "skip", str(rows))
    check("没写她的消息",
          scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 0)
    check("没产生推送", pushes == [])
    check("决策模型被 fake 调用 1 次", len(model.calls) == 1, f"calls={len(model.calls)}")


# ----------------------------------------------------------------------
# 3. 模型抛异常 / 超时：decider 重试 1 次仍失败 → log 记 ai_fail
# ----------------------------------------------------------------------
def test_model_exception():
    print("[model_fail 模型异常/超时]")
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))

    # 第一次 TimeoutError 模拟决策超时，第二次 RuntimeError 模拟模型崩；两次都被吞
    model = FakeModel([asyncio.TimeoutError("decision timed out"),
                       RuntimeError("decision boom")])
    pushes = []
    loop = make_loop(cfg, writer, reader, store, events, personas, model, pushes=pushes)
    res = asyncio.run(loop.cycle())

    check("周期返回 ai_fail", res["status"] == "ai_fail", str(res))
    rows = log_rows(reader)
    check("失败周期也留 1 条 proactive_log", len(rows) == 1, f"rows={len(rows)}")
    check("log 状态=ai_fail", rows and rows[0]["status"] == "ai_fail", str(rows))
    check("没落她的消息",
          scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 0)
    check("没产生推送", pushes == [])
    check("失败重试 1 次（共 2 次 fake 调用）",
          len(model.calls) == 2, f"calls={len(model.calls)}")


# ----------------------------------------------------------------------
# 4. 送达失败路径
#    4a. push 通道抛错（WS 断连）；4b. 注入的 sender.deliver 抛错（消息写库失败）。
#    两种都必须：不把异常逃逸出周期，且 proactive_log 留 send_failed 记录。
# ----------------------------------------------------------------------
def test_sender_push_failure():
    print("[sender_fail 推送通道抛错]")
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))

    model = FakeModel([GREET_OK])

    async def broken_push(t, p):
        raise RuntimeError("ws disconnected")

    loop = ProactiveLoop(
        cfg, writer, reader, store, events, personas,
        lambda: model, lambda: False, broken_push,
        now_fn=lambda: UTC_NOW, local_fn=lambda: LOCAL_NOW)

    raised = None
    res = None
    try:
        res = asyncio.run(loop.cycle())
    except Exception as e:  # noqa: BLE001 — 断言失败不逃逸出周期
        raised = e

    check("送达失败不逃逸出 cycle", raised is None, repr(raised))
    check("周期返回 send_failed", res and res["status"] == "send_failed", str(res))
    rows = log_rows(reader)
    check("送达失败也留 1 条 proactive_log", len(rows) == 1, f"rows={len(rows)}")
    check("log 状态=send_failed", rows and rows[0]["status"] == "send_failed", str(rows))
    check("log 挂事件 id 与动作", rows and rows[0]["event_id"] is not None
          and rows[0]["action"] == "greet", str(rows))
    check("推送先抛、未写她的消息",
          scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 0)


class _FailingSender:
    """假送达器：deliver 直接抛错，模拟消息落库环节失败。"""

    def __init__(self):
        self.deliveries = []

    async def deliver(self, decision, event_id, urgency):
        self.deliveries.append((decision, event_id, urgency))
        raise RuntimeError("message store write failed")


def test_sender_deliver_failure():
    print("[sender_fail 注入 sender.deliver 抛错]")
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))

    model = FakeModel([GREET_OK])
    failing = _FailingSender()
    pushes = []
    loop = ProactiveLoop(
        cfg, writer, reader, store, events, personas,
        lambda: model, lambda: False,
        lambda t, p: pushes.append((t, p)), sender=failing,
        now_fn=lambda: UTC_NOW, local_fn=lambda: LOCAL_NOW)

    res = asyncio.run(loop.cycle())
    check("周期返回 send_failed", res["status"] == "send_failed", str(res))
    rows = log_rows(reader)
    check("送达失败也留 1 条 proactive_log", len(rows) == 1, f"rows={len(rows)}")
    check("log 状态=send_failed", rows and rows[0]["status"] == "send_failed", str(rows))
    check("失败前确实尝试过送达", len(failing.deliveries) == 1, str(len(failing.deliveries)))
    check("没落她的消息",
          scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 0)


# ----------------------------------------------------------------------
# 5. 多周期不互相污染：3 个周期 → 3 条 log，不重复、不丢失、状态顺序一致
# ----------------------------------------------------------------------
def test_multi_cycle_isolation():
    print("[multi 多周期隔离]")
    cfg, writer, reader, store, events, personas = make_env()
    seed_user_msg(writer, UTC_NOW - timedelta(hours=2))

    # 剧本：① 决定不说 → skip；② 模型超时/异常 → ai_fail；③ 送达成功 → sent
    model = FakeModel([DECIDE_NOT,
                       asyncio.TimeoutError("timeout"), RuntimeError("boom"),
                       GREET_OK])
    pushes = []
    loop = make_loop(cfg, writer, reader, store, events, personas, model, pushes=pushes)

    statuses = []
    for i in range(3):
        res = asyncio.run(loop.cycle(now_utc=UTC_NOW + timedelta(minutes=3 * i),
                                    now_local=LOCAL_NOW))
        statuses.append(res["status"])

    check("三轮状态序列 skip/ai_fail/sent",
          statuses == ["skip", "ai_fail", "sent"], str(statuses))
    rows = log_rows(reader)
    check("3 周期 → 3 条 log（不重复不丢失）", len(rows) == 3, f"rows={len(rows)}")
    check("log 状态顺序与周期一致",
          [r["status"] for r in rows] == statuses, str(rows))
    check("log id 严格递增",
          [r["id"] for r in rows] == sorted(r["id"] for r in rows), str(rows))
    check("只有成功那轮落她的消息",
          scalar(reader, "SELECT COUNT(*) FROM messages WHERE role='assistant'") == 1)
    check("推送只来自成功轮（push+message 两条）", len(pushes) == 2, str(pushes))
    # 调用次数：① 1 次；② 重试 1 次共 2 次；③ 1 次
    check("模型 fake 调用次数 = 1+2+1", len(model.calls) == 4, f"calls={len(model.calls)}")


# ----------------------------------------------------------------------
def main():
    test_success_delivered()
    test_decide_not()
    test_model_exception()
    test_sender_push_failure()
    test_sender_deliver_failure()
    test_multi_cycle_isolation()
    print(f"\n===== proactive_cycle: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
