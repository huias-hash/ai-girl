"""模型提供商实现包。"""


def _register_all():
    from . import factory
    from . import deepseek, ollama, embedding  # noqa: F401
    for mod in (deepseek, ollama, embedding):
        mod.register()


_register_all()