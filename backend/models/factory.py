"""模型注册表工厂：注册式扩展，无 switch-case（需求 10.2b / T 详设 2.2）。

用法：@chat_registry.register("deepseek")。创建：create_chat_model(key, cfg)。
新增 provider=新增一个 @register 实现文件，不改本文件。
"""
from .base import BaseChatModel, BaseEmbeddingModel

chat_registry = __import__("core.registry", fromlist=["Registry"]).Registry("chat")
embedding_registry = __import__("core.registry", fromlist=["Registry"]).Registry("embedding")

# 触发新侧 import（装饰器自注册）。避免顶层 import 循环，用函数内导入。
from . import deepseek, ollama, embedding  # noqa: E402,F401
# claude / gemini（2026-09-10 新增）：models/__init__ 的 register 循环未含它们，
# 此处导入后显式调用 register()，注册路径与其余 provider 保持同款
from . import claude, gemini  # noqa: E402,F401

claude.register()
gemini.register()


def create_chat_model(config: dict, slot: str = "chat") -> BaseChatModel:
    """建聊天模型并绑定代理槽位（2026-10-11 分卡代理：chat/memory 各取各的 API 池，
    本地端点恒直连不受槽位影响）。直构/老调用默认 chat，行为不变。"""
    model = chat_registry.create(config.get("provider"), config)
    model._proxy_slot = slot if slot in ("chat", "memory") else "chat"
    return model


def create_embedding_model(config: dict) -> BaseEmbeddingModel:
    return embedding_registry.create(config.get("provider") or "keyword", config)