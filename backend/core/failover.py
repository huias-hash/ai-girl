"""统一失败兜底：重试(指数退避) → 降级 → 兜底默认 → 日志+可提示。

集中配置处见 config["failover"]，禁止各模块散落 if-else 重试逻辑（需求 09.8 / 10.2b）。
"""
import logging
from typing import Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class FailoverHelper:
    def __init__(self, config: dict):
        # config: {"retry": [0.5,1,2], "max_retries":3, "backoff":true}
        retry_cfg = config or {}
        self._delays = retry_cfg.get("retry", [0.5, 1.0, 2.0])
        self._max_retries = int(retry_cfg.get("max_retries", 3))

    async def run_async(self, afn: Callable[[], T], attempts: int = 1) -> T:
        """异步版重试（协程工厂）：便宜模型调用等 IO 场景用，asyncio.sleep 不阻塞事件循环。

        attempts=额外重试次数；仍失败抛最后异常，调用方自行降级。
        """
        import asyncio
        last_exc = None
        for attempt in range(1 + max(0, attempts)):
            try:
                return await afn()
            except Exception as e:  # noqa: BLE001
                last_exc = e
                if attempt < attempts:
                    delay = self._delays[min(attempt, len(self._delays) - 1)]
                    logger.warning("Async retry %d/%d after %.1fs: %s",
                                   attempt + 1, attempts, delay, e)
                    await asyncio.sleep(delay)
        raise last_exc