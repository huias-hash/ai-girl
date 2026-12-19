"""统一缓存最小实现（S 详设 S3 / X 文档 CacheService 的种子）。

TTL + LRU：search_cache（搜索结果）/ web_cache（网页正文）共用此结构。
线程安全（粗锁）；值不落盘（隐私：网页正文默认不持久，详设 §1.3.2）。
X 文档 CacheService 落地时由此合并，业务代码只认 get/put/clear 接口。
"""
import threading
import time
from collections import OrderedDict


class TtlLruCache:
    def __init__(self, max_entries: int = 128):
        self._data: "OrderedDict[str, tuple[float, object]]" = OrderedDict()
        self._max = max(1, int(max_entries))
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires, value = entry
            if expires < time.monotonic():
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return value

    def put(self, key: str, value, ttl: float):
        with self._lock:
            self._data[key] = (time.monotonic() + max(0.0, float(ttl)), value)
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def clear(self):
        with self._lock:
            self._data.clear()
