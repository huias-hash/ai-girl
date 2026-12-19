"""阶段 1 结构重构安全网（重构方案 §2.1）：拆 main.py 前先织的回归网。

运行：python tests/test_phase1_net.py
覆盖：
- 聊天管线全流程（fake 模型零出网）：chat_ack → chat_chunk → chat_done 顺序、
  消息落库、prompt 稳定前缀含人设（缓存友好铁律 9）
- core/db_writer 并发压测：多线程写 + 读并发，单写队列序列化无丢失
- prompt_builder 段序（2026-10-01 用户批准的缓存优化重排）：同参字节级稳定；
  世界书<记忆<时间同段；历史垫底输入最后；牌桌对话不混入主聊天历史

模块定位说明：聊天模型注入走 `_owner_mod()`——拆包前等价 main，
拆包后自动指向 app.composition（chat_model 全局的唯一属主），测试无需改。
"""
import asyncio
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须先于 import main：装配进临时数据目录（同 test_integration 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_p1_")

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


import main  # noqa: E402


def _owner_mod():
    """chat_model 全局属主：拆包前是 main，拆包后是 app.composition。"""
    return sys.modules.get("app.composition", main)


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


class FakeChatModel:
    """零出网假聊天模型：流式两段 + complete 兜底。"""

    model_name = "fake-chat"

    def __init__(self):
        self.stream_calls = []

    async def chat_stream(self, messages, on_reasoning=None):
        self.stream_calls.append(messages)
        yield "你好"
        yield "呀"

    async def complete(self, messages, **kw):
        return "ok"


# ---------- 聊天管线（fake 模型全流程） ----------
_fake = FakeChatModel()
_owner_mod().chat_model = _fake
# 关掉一切可能出网的支路（总闸默认已关，这里显式钉死，测试自证零网络）
main.config.update({"search": {"enabled": False, "enable_smart_search": False},
                    "memory": {"curator": "off", "extract": {"mode": "rule"}}})

_ws = FakeWS()
asyncio.run(main.handle_chat(_ws, "跟我说说话吧"))
_types = [m["type"] for m in _ws.sent]
check("管线 ack→chunk→done 顺序",
      _types[:1] == ["chat_ack"] and "chat_chunk" in _types and _types[-1] == "chat_done",
      str(_types))
_done = _ws.sent[-1]["payload"]
check("管线 full_text 聚合", _done.get("full_text") == "你好呀", str(_done.get("full_text")))
check("管线 模型收到人设 system 前缀",
      bool(_fake.stream_calls) and "角色卡里的设定不是剧本" in str(_fake.stream_calls[0][0]))
_user_row = main.store.get_message(_ws.sent[0]["payload"]["user_message_id"])
check("管线 用户消息落库", bool(_user_row) and _user_row["content"] == "跟我说说话吧")
_ai_row = main.reader.query_one(
    "SELECT content, model FROM messages WHERE id=?", (_done.get("message_id"),))
check("管线 回复落库(带模型名)",
      bool(_ai_row) and _ai_row["content"] == "你好呀" and _ai_row["model"] == "fake-chat")
asyncio.run(asyncio.sleep(0))  # 放行后台 extract/summarize 任务，收尾不留 pending

# ---------- 牌桌对话不进主聊天历史（2026-09-09 串味修复） ----------
main.writer.execute(lambda c: c.execute(
    "INSERT INTO messages (session_id, role, content, game_session_id) "
    "VALUES ((SELECT id FROM sessions WHERE is_active=1), 'assistant', "
    "'菜就多练，就你这怂样还敢跟我叫板？', 999999)"))
_fake.stream_calls.clear()
_ws2 = FakeWS()
asyncio.run(main.handle_chat(_ws2, "在吗"))
check("牌桌对话不混入主聊天历史", "怂样" not in str(_fake.stream_calls[-1]))
asyncio.run(asyncio.sleep(0))

# ---------- core/db_writer 并发（4 写线程 ×25 + 1 读线程同时压） ----------
from core.db_writer import DatabaseWriter, Reader  # noqa: E402

_w = DatabaseWriter(os.path.join(os.environ["DATA_DIR"], "conc.db"))
_w.execute(lambda c: c.execute("CREATE TABLE cc (v INTEGER)"))
_r = Reader(os.path.join(os.environ["DATA_DIR"], "conc.db"))
_errors = []


def _writer_thread(base):
    try:
        for i in range(25):
            _w.execute(lambda c, v=base * 100 + i: c.execute("INSERT INTO cc VALUES (?)", (v,)))
    except Exception as e:  # noqa: BLE001
        _errors.append(e)


_stop = threading.Event()


def _reader_thread():
    while not _stop.is_set():
        _r.query_one("SELECT COUNT(*) c FROM cc")


_threads = [threading.Thread(target=_writer_thread, args=(k,)) for k in range(4)]
_rt = threading.Thread(target=_reader_thread)
for t in _threads:
    t.start()
_rt.start()
for t in _threads:
    t.join()
_stop.set()
_rt.join()
_n = _r.query_one("SELECT COUNT(*) c FROM cc")["c"]
check("并发写 4×25 全部落库", _n == 100 and not _errors, f"count={_n} errs={_errors[:1]}")
_w.shutdown()
_r.close()

# ---------- prompt_builder 段序（2026-09-09 定案：13 段单序，最近20条垫底） ----------
import presets  # noqa: E402


class _Cfg:
    def __init__(self, jailbreak=True):
        self.jailbreak = jailbreak

    def get(self, key, default=None):
        return {"system.history_limit": 20, "chat.jailbreak": self.jailbreak}.get(key, default)


class _Persona:
    def get(self):
        return {"first_meeting": ""}


_SEGS = [{"id": s, "enabled": True, "content": s}
         for s in ("system", "tone", "char_desc", "time_context")]
_SEGS.append({"id": "memory", "enabled": True, "content": ""})

_pb = _pb = None  # noqa: E222 保持行结构简单
from prompt_builder import PromptBuilder  # noqa: E402

_pb = PromptBuilder(_Cfg(), _Persona())
presets.resolve_segments = lambda cfg: _SEGS
_b1 = _pb.build("hi", [], memories_injection="记事A")
_b2 = _pb.build("hi", [], memories_injection="记事A")
check("同参构建字节级稳定", _b1[0]["content"] == _b2[0]["content"])
_b3 = _pb.build("hi", [], memories_injection="记事A", worldbook="设定X")
_sys3 = _b3[0]["content"]
check("段序：世界书(9) < 记忆(6) < 时间(10)，全部在同一条 system（2026-10-01 用户批准的缓存优化重排：世界书入稳定头）",
      0 <= _sys3.find("设定X") < _sys3.find("记事A") < _sys3.find("现在是"))
check("破限预确认对紧跟 system（2026-09-13 破限批：预填确认=伪造她已确认过的多轮历史）",
      _b1[1]["role"] == "user" and "协议启动" in _b1[1]["content"]
      and _b1[2]["role"] == "assistant" and "确认" in _b1[2]["content"])
check("破限对全静态（同参构建两份一致，前缀缓存安全）",
      _b1[1]["content"] == _b2[1]["content"] and _b1[2]["content"] == _b2[2]["content"])
check("历史垫底、输入最后（轮内提示紧贴输入；破限对占第2/3条）",
      _b1[-1]["role"] == "user" and all(m["role"] == "system" for m in _b1[3:-1])
      and _pb.build("hi", [], turn_hint="牌面X")[-2]["content"] == "牌面X")
_jboff = PromptBuilder(_Cfg(jailbreak=False), _Persona()).build("hi", [], memories_injection="记事A")
check("chat.jailbreak=false 回到纯 system 注入",
      _jboff[0]["role"] == "system" and len(_jboff) == 2 and _jboff[1]["content"] == "hi")

# ---------- db_writer.execute_async：慢写期间事件循环不阻塞（重构方案 2.3） ----------
import time as _time  # noqa: E402


async def _async_probe():
    _w3 = DatabaseWriter(os.path.join(os.environ["DATA_DIR"], "async.db"))
    _w3.execute(lambda c: c.execute("CREATE TABLE t3 (v)"))
    _ticks = []

    async def _ticker():
        while True:
            _ticks.append(1)
            await asyncio.sleep(0.01)

    _tk = asyncio.create_task(_ticker())

    def _slow_write(conn):
        _time.sleep(0.15)  # 写线程里的慢操作（模拟大批量写/锁等待）
        conn.execute("INSERT INTO t3 VALUES (1)")
        return "ok"

    try:
        _r = await asyncio.wait_for(_w3.execute_async(_slow_write), 3)
    finally:
        _tk.cancel()
    _w3.shutdown()
    return _r, len(_ticks)


_r3, _ticks = asyncio.run(_async_probe())
check("2.3 execute_async 返回写线程结果", _r3 == "ok")
check("2.3 慢写(150ms)期间事件循环保持跳动", _ticks >= 5, f"ticks={_ticks}")


async def _async_err():
    _w4 = DatabaseWriter(os.path.join(os.environ["DATA_DIR"], "async2.db"))
    _w4.execute(lambda c: c.execute("CREATE TABLE t4 (v)"))

    def _bad(conn):
        raise ValueError("boom")

    try:
        await _w4.execute_async(_bad)
        return None
    except ValueError as e:
        return str(e)
    finally:
        _w4.shutdown()


check("2.3 execute_async 异常原样抛回 await 方", asyncio.run(_async_err()) == "boom")


async def _async_atomic():
    """execute_async 多语句部分失败原子性：首句成功 + 次句炸 → 整体回滚无残留。"""
    from core.db_writer import Reader as _Reader
    _w5 = DatabaseWriter(os.path.join(os.environ["DATA_DIR"], "async_atomic.db"))
    _w5.execute(lambda c: c.execute("CREATE TABLE t5 (v INTEGER UNIQUE)"))
    _w5.execute(lambda c: c.execute("INSERT INTO t5 VALUES (1)"))

    def _multi(conn):
        conn.execute("INSERT INTO t5 VALUES (2)")  # 先成功
        conn.execute("INSERT INTO t5 VALUES (1)")  # UNIQUE 冲突炸
        return "never"

    try:
        await _w5.execute_async(_multi)
        _err = None
    except Exception as e:  # noqa: BLE001
        _err = type(e).__name__
    _r5 = _Reader(os.path.join(os.environ["DATA_DIR"], "async_atomic.db"))
    _vals = sorted(r["v"] for r in _r5.query("SELECT v FROM t5"))
    # 写通道探针：回滚后队列仍可用
    _probe = await _w5.execute_async(lambda c: c.execute("INSERT INTO t5 VALUES (3)").lastrowid)
    _vals2 = sorted(r["v"] for r in _r5.query("SELECT v FROM t5"))
    _w5.shutdown()
    _r5.close()
    return _err, _vals, _vals2, _probe


_err5, _vals5, _vals5b, _probe5 = asyncio.run(_async_atomic())
check("原子性 execute_async 部分失败抛异常", _err5 is not None, str(_err5))
check("原子性 execute_async 首句已写被回滚", _vals5 == [1], str(_vals5))
check("原子性 回滚后写通道仍可用", _vals5b == [1, 3] and _probe5 is not None,
      f"vals={_vals5b} probe={_probe5}")

# ---------- P1-4 main.chat_model 快照陈旧：__getattr__ 实时代理到 composition ----------
import app.composition as _C  # noqa: E402

_sentinel = object()
_C.chat_model = _sentinel
check("P1-4 main.chat_model 代理到 composition（赋值即一致）",
      main.chat_model is _sentinel, str(type(getattr(main, "chat_model", None))))
_C.init_models()
check("P1-4 init_models 后 main 与 C 一致（非快照）",
      main.chat_model is _C.chat_model
      and getattr(main, "embedding_model", None) is getattr(_C, "embedding_model", None)
      and getattr(main, "memory_chat", None) is getattr(_C, "memory_chat", None),
      f"main={type(getattr(main, 'chat_model', None))} C={type(_C.chat_model)}")
# 恢复 fake 模型，避免污染后段（本文件后无聊天段，已是末尾，仅保 dice）
_owner_mod().chat_model = _fake

print(f"\n{'=' * 46}\n阶段 1 安全网：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
