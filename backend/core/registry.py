"""注册式模块工厂基类：新增能力=实现+注册，不改分发逻辑（需求 10.2b）。"""
import logging

logger = logging.getLogger(__name__)


class Registry:
    def __init__(self, name: str):
        self.name = name
        self._items: dict[str, type] = {}

    def register(self, key: str):
        """用作类装饰器：@registry.register('deepseek')."""
        def deco(cls):
            self._items[key] = cls
            logger.debug("Registered %s[%s] -> %s", self.name, key, cls.__name__)
            return cls
        return deco

    def create(self, key: str, *args, **kwargs):
        cls = self._items.get(key)
        if cls is None:
            raise KeyError(f"[{self.name}] unknown '{key}'. registered: {sorted(self._items)}")
        return cls(*args, **kwargs)

    def keys(self):
        return sorted(self._items)