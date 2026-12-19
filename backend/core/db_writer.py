"""数据库单写队列 + 只读访问。

核心约束（见需求 10.2b / 09.8）：
- 所有写操作通过单写队列由唯一写线程顺序消费，杜绝多线程写 SQLite 锁竞争。
- 读操作走只读短连接，无写锁。
- 本模块是唯一数据库入口，禁止业务模块自建 sqlite3 连接。
"""
import asyncio
import logging
import sqlite3
import threading
import queue
import time
from typing import Callable, Any

from security.db_crypto import connect as _db_connect

logger = logging.getLogger(__name__)


class DatabaseWriter:
    """单写者队列：把任意数据库写操作放入队列，由唯一线程顺序执行。"""

    def __init__(self, path: str, key: bytes | None = None,
                 write_warn_ms: float | None = None):
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._worker, name="db-writer", daemon=True)
        # 专用写连接，仅本线程使用；key=None 时退化为普通 sqlite3（测试/禁用加密）
        self._path = path
        self._key = key
        # 写队列等待超阈值才记 warning（毫秒）；默认值与 config.py db.write_warn_ms
        # 对齐，装配层（composition）可用 config 覆盖。正常路径静默。
        self.write_warn_ms = 500.0 if write_warn_ms is None else float(write_warn_ms)
        # 观测打点（低成本、无第三方依赖）：提交/完成/失败计数、队列峰值、
        # 排队等待时长（条数/累计/峰值，毫秒）；排障时 metrics() 取快照。
        self._metrics = {
            "submitted": 0, "completed": 0, "failed": 0,
            "queue_peak": 0,
            "wait_count": 0, "wait_total_ms": 0.0, "wait_max_ms": 0.0,
        }
        self._metrics_lock = threading.Lock()
        self._thread.start()

    def _connect(self):
        # WAL / synchronous / busy_timeout 与 PRAGMA key 的顺序统一由 db_crypto 负责：
        # PRAGMA key 必须是连接后的第一条 SQL，写在这里最容易被后人插队破坏。
        return _db_connect(self._path, self._key)

    def _worker(self):
        # 首连失败（磁盘满/库被锁等）不假死：重试连接而非让写线程直接死亡；
        # 等待重试期间 _stop.wait 可被 shutdown 及时打断（不阻塞退出）。
        conn = None
        while conn is None:
            try:
                conn = self._connect()
            except Exception as e:  # noqa: BLE001
                logger.error("DB connect failed, retry in 3s: %s", e)
                if self._stop.wait(3.0):
                    return
        while not self._stop.is_set():
            try:
                op = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            fn, result_holder, exc_holder, t0, done = op
            wait_ms = (time.monotonic() - t0) * 1000.0
            settled = getattr(fn, "on_committed", None)
            try:
                with conn:  # 事务
                    result_holder.append(fn(conn))
                self._queue.task_done()
                self._record_done(wait_ms, failed=False)
                if settled:
                    settled()   # 提交后才回填 future（await 返回 = 已落盘可见）
            except Exception as e:  # noqa: BLE001
                exc_holder.append(e)
                logger.exception("DB write op failed")
                self._queue.task_done()
                self._record_done(wait_ms, failed=True)
                if settled:
                    settled()   # 失败同样要唤醒等待者（拿异常）
            finally:
                # per-item Event 收尾路径无条件 set：即便 settled() 抛错，同步
                # 等待方也不被永久挂死（L 批异常路径防线）。
                if done is not None:
                    done.set()
        conn.close()

    def _record_submitted(self):
        with self._metrics_lock:
            self._metrics["submitted"] += 1
            q = self._queue.qsize()
            if q > self._metrics["queue_peak"]:
                self._metrics["queue_peak"] = q

    def _record_done(self, wait_ms: float, failed: bool):
        with self._metrics_lock:
            self._metrics["failed" if failed else "completed"] += 1
            self._metrics["wait_count"] += 1
            self._metrics["wait_total_ms"] += wait_ms
            if wait_ms > self._metrics["wait_max_ms"]:
                self._metrics["wait_max_ms"] = wait_ms
        # 只在真超阈值时告警；阈值来自 config db.write_warn_ms（默认 500ms）
        if wait_ms > self.write_warn_ms:
            logger.warning(
                "DB write queue wait %.1fms exceeds threshold %.0fms (queued=%d, failed=%s)",
                wait_ms, self.write_warn_ms, self._queue.qsize(), failed)

    def metrics(self) -> dict:
        """观测快照（拷贝）：写队列拥堵/等待定位用，字段见 __init__ 的 _metrics。"""
        with self._metrics_lock:
            return dict(self._metrics)

    def queue_size(self) -> int:
        return self._queue.qsize()

    def execute(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        """把写函数 fn(conn) 提交到写队列阻塞等待执行，返回其结果；出错抛异常。

        L 批：等待语义由 queue.join()（整队排空）改为 per-item Event——只精确等
        自己这一条落库，排在后面的别的活不再拖住本调用方；与 execute_async 的
        Future 精确等待同构。对外语义不变：返回即本条已落库，异常原样抛回。"""
        # 写线程已死（如首连重试后停机）时等待永不唤醒，入口先守卫直接失败
        if not self._thread.is_alive():
            raise RuntimeError("db-writer thread dead; DB writes unavailable")
        result: list = []
        exc: list = []
        done = threading.Event()
        t0 = time.monotonic()
        self._queue.put((fn, result, exc, t0, done))
        self._record_submitted()
        # 分段 wait 复查线程存活：worker 中途死亡不会把调用方永久挂死
        while not done.wait(timeout=1.0):
            if not self._thread.is_alive():
                raise RuntimeError("db-writer thread dead; DB writes unavailable")
        if exc:
            raise exc[0]
        return result[0] if result else None

    async def execute_async(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        """把写操作提交到唯一写线程，以 await 等结果（重构方案 2.3）。

        单写铁律不变：仍由同一写线程顺序消费，只是调用方从"阻塞等 queue.join()"
        变为"挂起等 Future"——写队列拥堵时事件循环照常跳动，不再整程卡住。
        future 的回填由 worker 在事务提交之后触发（on_committed，2026-09-10 修复：
        此前在 _job 的 finally 里回填，commit 尚未发生，await 返回后立刻读可能
        读不到刚写入的行——aftercare 赛后闲聊测试实测踩中）。"""
        # 同 execute 的线程死亡守卫：写线程死时 future 永不回填，入口直接抛错
        if not self._thread.is_alive():
            raise RuntimeError("db-writer thread dead; DB writes unavailable")
        loop = asyncio.get_running_loop()
        result: list = []
        exc: list = []
        fut = loop.create_future()

        def _resolve():
            if fut.done():
                return
            if exc:
                fut.set_exception(exc[0])
            else:
                fut.set_result(result[0] if result else None)

        def _settle():
            # worker 线程触发，回填必须再调度回事件循环线程（asyncio 线程安全）
            loop.call_soon_threadsafe(_resolve)

        def _job(conn: sqlite3.Connection):
            # 原子铁律：禁止在此吞异常。_job 只透传 fn(conn) 的返回值/异常，
            # 由 worker 的 `with conn:` 统一提交或回滚、except 统一回填 future。
            # 此前在此 try/except 只记 exc 不重抛，`with conn:` 视为成功提交，
            # 多语句（composition 入账 / economy spend_async 扣钱+流水）部分失败
            # 会留下半提交脏账；现捕获后必须重抛保证整体回滚。
            try:
                return fn(conn)
            except Exception:
                raise

        _job.on_committed = _settle   # worker 在 with conn（提交）退出后调用
        t0 = time.monotonic()
        self._queue.put((_job, result, exc, t0, None))
        self._record_submitted()
        return await fut

    def shutdown(self):
        self._stop.set()
        self._thread.join(timeout=2)


class Reader:
    """读访问：短连接只读，带简单互斥，避免并发读冲突。"""

    def __init__(self, path: str, key: bytes | None = None):
        self._path = path
        self._key = key
        self._lock = threading.Lock()
        self._conn = _db_connect(self._path, self._key, readonly=True)
        self._conn.execute("PRAGMA busy_timeout = 5000")

    def query(self, sql: str, params: tuple = ()) -> list:
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: tuple = ()):
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def close(self):
        with self._lock:
            self._conn.close()