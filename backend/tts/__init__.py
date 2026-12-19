"""TTS 包总管出口（契约 §1.1）：装配层/测试按 `from tts import TTSManager, plain_text_for_tts`。

子模块：textclean（朗读文本清洗）、manager（缓存/并发/降级/落盘/清理）、
engines/（注册式引擎：local=IndexTTS-2.5、fallback=Piper，OpenAI 兼容适配器）。
"""
from tts.manager import TTSManager
from tts.textclean import plain_text_for_tts
from tts.local_engine import LocalEngineSupervisor

__all__ = ["TTSManager", "plain_text_for_tts", "LocalEngineSupervisor"]
