"""core/db_writer 单写队列单测（L 批：execute per-item Event 精确等待）。

运行：python tests/test_db_writer.py
覆盖：
① execute 只等自己那一条：队列里还有排在后面的慢活时，本调用先返回
   （旧 queue.join() 整队排空语义会被本用例抓住）
② worker 抛异常：异常原样传回调用方，不死锁，写通道随后仍可用
③ execute_async 与 execute 混用：结果不串号、回写顺序不串
④ 既有行为不回归：FIFO 顺序、单条批量写事务原子性
⑤ 观测打点冒烟：metrics 计数自洽（submitted = completed + failed）

纯临时库，零出网，不碰用户 data 目录。
"""
import asyncio
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_writer_")

from core.db_writer import DatabaseWriter, Reader  # noqa: E402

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


def _writer():
    tmp = tempfile.mkdtemp(prefix="aigirl_writer_")
    return DatabaseWriter(os.path.join(tmp, "w.db"))


# ---------------------------------------------------------------- ①
def test_execute_waits_only_own_item():
    """B 占住 worker，A 排在 B 后、C 排在 A 后；A 的 execute 返回时 C 必须还在跑。

    旧 join() 语义：A 方等到整队排空才返回（C 已完成），'未等整队排空' 断言失败。
    新 per-item Event：A 只等自己这条落库即返回，C 仍在队尾/在跑。
    """
    w = _writer()
    w.execute(lambda c: c.execute("CREATE TABLE t (v)"))

    b_started = threading.Event()
    release = threading.Event()
    c_done = threading.Event()

    def op_b(_c):
        b_started.set()
        release.wait(2)

    def op_c(_c):
        time.sleep(0.2)
        c_done.set()

    res_a = {}

    def submit_a():
        res_a["v"] = w.execute(lambda _c: "a-ok")

    tb = threading.Thread(target=w.execute, args=(op_b,), daemon=True)
    tb.start()
    b_started.wait(2)

    ta = threading.Thread(target=submit_a, daemon=True)
    ta.start()
    # 等 A 确已入队再放 C 进来，排除入队时序抖动造成的顺序歧义
    deadline = time.monotonic() + 2
    while w.queue_size() < 1 and time.monotonic() < deadline:
        time.sleep(0.005)

    tc = threading.Thread(target=lambda: w.execute(op_c), daemon=True)
    tc.start()

    release.set()  # B 放行 → A → C
    ta.join(2)
    check("① execute 自身条目落库后返回", res_a.get("v") == "a-ok", str(res_a))
    check("① 未等整队排空：A 返回时队尾 C 仍未完成", not c_done.is_set(),
          f"c_done={c_done.is_set()}")
    tc.join(2)
    w.shutdown()


# ---------------------------------------------------------------- ②
def test_execute_exception_propagates_no_deadlock():
    w = _writer()
    w.execute(lambda c: c.execute("CREATE TABLE t (v)"))

    class Boom(Exception):
        pass

    def bad(_c):
        raise Boom("boom")

    got = None
    try:
        w.execute(bad)
    except Boom as e:
        got = str(e)
    check("② 同步 execute 异常原样抛回调用方", got == "boom", str(got))

    # 写通道未被异常毒死：再写一条可读回
    w.execute(lambda c: c.execute("INSERT INTO t VALUES (1)"))
    reader = Reader(w._path)
    rows = reader.query("SELECT v FROM t")
    check("② 异常后写通道仍可用", [r["v"] for r in rows] == [1], str(rows))
    reader.close()

    # 异步路径同口径：异常回填 future，await 方拿到
    async def _err_async():
        await w.execute_async(bad)

    raised = False
    try:
        asyncio.run(_err_async())
    except Boom:
        raised = True
    check("② execute_async 异常同样回填 await 方", raised)
    w.shutdown()


# ---------------------------------------------------------------- ③
def test_mixed_sync_async_no_cross_talk():
    w = _writer()
    w.execute(lambda c: c.execute("CREATE TABLE t (v)"))

    async def _mix():
        def _r1(c):
            c.execute("INSERT INTO t VALUES (11)")
            return "async-1"

        def _r2(c):
            c.execute("INSERT INTO t VALUES (22)")
            return "sync-2"

        r1 = await w.execute_async(_r1)
        r2 = w.execute(_r2)
        r3 = await w.execute_async(lambda c: "async-3")
        return r1, r2, r3

    r1, r2, r3 = asyncio.run(_mix())
    check("③ 混用结果不串号", (r1, r2, r3) == ("async-1", "sync-2", "async-3"),
          f"{r1},{r2},{r3}")
    reader = Reader(w._path)
    vals = [r["v"] for r in reader.query("SELECT v FROM t ORDER BY rowid")]
    check("③ 混用回写顺序正确", vals == [11, 22], str(vals))
    reader.close()
    w.shutdown()


# ---------------------------------------------------------------- ④
def test_ordering_and_batch_atomic():
    w = _writer()
    w.execute(lambda c: c.execute("CREATE TABLE t (v INTEGER UNIQUE)"))

    for i in range(1, 6):
        w.execute(lambda c, i=i: c.execute("INSERT INTO t VALUES (?)", (i,)))
    reader = Reader(w._path)
    vals = [r["v"] for r in reader.query("SELECT v FROM t ORDER BY rowid")]
    check("④ FIFO 顺序不回归", vals == [1, 2, 3, 4, 5], str(vals))

    def _batch(c):
        c.execute("INSERT INTO t VALUES (9)")
        c.execute("INSERT INTO t VALUES (1)")  # UNIQUE 冲突 → 整体回滚

    err = None
    try:
        w.execute(_batch)
    except Exception as e:  # noqa: BLE001
        err = type(e).__name__
    check("④ 批量写部分失败抛异常", err is not None, str(err))
    vals2 = [r["v"] for r in reader.query("SELECT v FROM t ORDER BY rowid")]
    check("④ 批量写整体回滚无半提交", vals2 == [1, 2, 3, 4, 5], str(vals2))
    reader.close()
    w.shutdown()


# ---------------------------------------------------------------- ⑤
def test_metrics_smoke():
    w = _writer()
    w.execute(lambda c: c.execute("CREATE TABLE t (v)"))
    w.execute(lambda c: c.execute("INSERT INTO t VALUES (1)"))
    try:
        w.execute(lambda c: 1 / 0)
    except ZeroDivisionError:
        pass
    m = w.metrics()
    check("⑤ 打点：submitted = completed + failed",
          m["submitted"] == m["completed"] + m["failed"], str(m))
    check("⑤ 打点：等待条数与收尾条数一致",
          m["wait_count"] == m["completed"] + m["failed"], str(m))
    check("⑤ 打点：等待峰值/累计非负",
          m["wait_max_ms"] >= 0 and m["wait_total_ms"] >= 0, str(m))
    w.shutdown()


if __name__ == "__main__":
    test_execute_waits_only_own_item()
    test_execute_exception_propagates_no_deadlock()
    test_mixed_sync_async_no_cross_talk()
    test_ordering_and_batch_atomic()
    test_metrics_smoke()
    print(f"\n{'=' * 46}\ndb_writer: {PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)
