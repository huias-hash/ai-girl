"""TTS 引擎基类、注册表与引擎异常（契约 §1.1 / §1.4）。

注册式扩展（同 models/factory.chat_registry、asr.ASR_REGISTRY 范式，无 switch-case）：
加引擎 = 新类 + `@TTS_ENGINES.register("key")`，manager 调度主线不改。
引擎只负责 health() 探测与 synthesize(text) -> bytes；缓存/并发/落盘/降级在 manager。
"""
from core.registry import Registry

TTS_ENGINES = Registry("tts")


class TTSEngineError(Exception):
    """引擎合成失败：reason ∈ unavailable/not_configured/timeout/content_risk/server/error。

    引擎内部抛出，由 manager 捕获后转成 skip 结果，绝不向上抛到聊天主链。
    """

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


class BaseTTSEngine:
    """TTS 引擎抽象。cfg=该引擎配置段 dict；timeout_s=单次合成超时（秒）。"""

    name = "base"

    def __init__(self, cfg: dict, timeout_s: float = 12.0):
        self.cfg = cfg or {}
        self.timeout_s = float(timeout_s or 12.0)

    async def health(self) -> bool:
        """引擎当前是否可用；探测失败不抛，返回 False。"""
        raise NotImplementedError

    async def synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        """合成整段文本，返回音频字节；失败抛 TTSEngineError。

        voice_id：本条音色（覆盖引擎配置默认）；extra：per-call 引擎参数
        （emo_vector/emo_alpha/speed 等），由 manager 按 spec 装配。
        """
        raise NotImplementedError
