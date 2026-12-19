"""后台任务统一出口：持强引用防 GC 中途回收（重构方案 2.5 / 体检 P1-6）。

裸 asyncio.create_task 的任务没有任何引用，事件循环只持弱引用——任务可能被
垃圾回收中途静默消失。async 上下文的"火后不管"任务一律走 spawn()；
异常不再无声，done 回调统一记 error 日志。范式与 games/service.py 一致。
"""
import asyncio
import logging

logger = logging.getLogger(__name__)

_TASKS: set = set()


def spawn(coro, name: str = "") -> asyncio.Task:
    """创建并持强引用的后台任务；异常只记日志（等价原 create_task 的容错语义）。"""
    task = asyncio.create_task(coro)
    if name:
        task.set_name(name)
    _TASKS.add(task)
    task.add_done_callback(_on_done)
    return task


def _on_done(task: asyncio.Task):
    _TASKS.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("Background task %s failed: %s",
                     task.get_name() or "unnamed", task.exception())
