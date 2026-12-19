"""TTS 引擎子包：基类/注册表 + OpenAI 兼容适配器（local=IndexTTS，fallback=Piper）。

导入本子包即触发各引擎类向 TTS_ENGINES 注册表登记（注册式扩展，无 switch-case）。
"""
from tts.engines.base import BaseTTSEngine, TTS_ENGINES, TTSEngineError  # noqa: F401
from tts.engines import openai_compat  # noqa: F401,E402
from tts.engines import online_providers  # noqa: F401,E402
