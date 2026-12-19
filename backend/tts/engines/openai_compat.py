"""OpenAI 兼容本地 TTS 适配器（IndexTTS-2.5 = local，Piper = fallback）。

两个本机服务同形：`POST {base}/audio/speech` 收 `{input, voice, response_format,
speed, ...}`，`GET {origin}/health` 探活；鉴权照 OpenAI 形状发 `Bearer local`
（服务端不校验）。`GET /audio/voices` 在 Piper 上 404，禁止调用。

health 缓存按 base_url **模块级**存放（manager 每次 `_build_engine` 都 new 实例，
实例级缓存等于没有——上一版的实际失效点），TTL 30s。模型加载期 IndexTTS 的
/health 也回 200，需按 body 的 `status` 字段二次判定（Piper body 无 status）。
"""
import logging
import time

import httpx

from tts.engines.base import BaseTTSEngine, TTS_ENGINES, TTSEngineError

logger = logging.getLogger(__name__)

_HEALTH_TTL_S = 30.0
_PROBE_TIMEOUT_S = 3.0
# 模型加载 / 故障期：health 虽回 200 也不算可用
_DOWN_STATUSES = {"loading", "error", "starting"}

# base_url -> (monotonic ts, healthy)；模块级跨实例复用
_HEALTH_CACHE: dict[str, tuple[float, bool]] = {}


def _origin(base_url: str) -> str:
    """从 base_url（可能带 /v1 路径）拆出 scheme://host:port，health 挂根路径。"""
    parsed = httpx.URL(base_url)
    return f"{parsed.scheme}://{parsed.host}:{parsed.port}"


def _clamp_speed(value) -> float:
    # IndexTTS ge=0.5, le=2.0；统一 clamp 到 0.5–2.0 最安全（Piper 0.25–4.0）
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 1.0
    return min(2.0, max(0.5, v))


class OpenAICompatTTSEngine(BaseTTSEngine):
    """OpenAI 兼容适配器基类；子类只分化端点字段名与可选透传参数。"""

    name = "compat"
    supports_speed = True
    _BASE_URL_KEY = "base_url"
    _VOICE_KEY = "voice"

    def __init__(self, cfg: dict, timeout_s: float = 12.0):
        super().__init__(cfg, timeout_s)
        self.base_url = (self.cfg.get(self._BASE_URL_KEY) or "").rstrip("/")
        self.voice = (self.cfg.get(self._VOICE_KEY) or "").strip()
        self.response_format = (self.cfg.get("response_format") or "wav").lower() or "wav"
        self.speed_factor = float(self.cfg.get("speed_factor", 1.0) or 1.0)

    # ------------------------------------------------------------------
    # health：HTTP 200 且 body 无 status 字段，或 status 不在下载/故障集合内
    # ------------------------------------------------------------------
    async def health(self) -> bool:
        if not self.base_url:
            return False
        now = time.monotonic()
        cached = _HEALTH_CACHE.get(self.base_url)
        if cached is not None and now - cached[0] < _HEALTH_TTL_S:
            return cached[1]
        ok = await self._probe()
        _HEALTH_CACHE[self.base_url] = (now, ok)
        return ok

    async def _probe(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as client:
                resp = await client.get(f"{_origin(self.base_url)}/health")
            if resp.status_code != 200:
                return False
            try:
                body = resp.json()
            except ValueError:
                return True  # body 形状不依赖：能取到 200 即视为在线
            if isinstance(body, dict) and "status" in body:
                if str(body["status"]).lower() in _DOWN_STATUSES:
                    return False
            return True
        except Exception:  # noqa: BLE001  探测失败不抛，返回 False
            return False

    # ------------------------------------------------------------------
    # synthesize：整段合成，返回音频字节；失败抛 TTSEngineError
    # ------------------------------------------------------------------
    async def synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        if not self.base_url:
            raise TTSEngineError("not_configured", "TTS 端点未配置")
        voice = (voice_id or self.voice).strip()
        if not voice:
            raise TTSEngineError("not_configured", "TTS 音色未配置")
        extra = extra or {}
        speed = extra.get("speed")
        speed = _clamp_speed(speed if speed is not None else self.speed_factor)
        payload = {
            "input": text,
            "voice": voice,
            "response_format": self.response_format or "wav",
            "speed": speed,
        }
        self._extend_payload(payload, extra)
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(
                    f"{self.base_url}/audio/speech",
                    json=payload,
                    headers={"Authorization": "Bearer local"},
                )
        except httpx.TimeoutException:
            raise TTSEngineError("timeout", "TTS 合成超时")
        except (httpx.TransportError, ConnectionError, OSError) as e:
            raise TTSEngineError("unavailable", f"TTS 连接失败: {e}")

        if resp.status_code in (400, 422):
            raise TTSEngineError("error", resp.text[:200])
        if resp.status_code >= 500:
            raise TTSEngineError("server", resp.text[:200])
        if resp.status_code >= 400:
            raise TTSEngineError("error", resp.text[:200])
        if not resp.content:
            raise TTSEngineError("error", "TTS 返回空音频")
        return resp.content

    def _extend_payload(self, payload: dict, extra: dict | None = None) -> None:
        """子类追加各自支持的可选参数；不支持的不污染请求体。
        extra 为 per-call 参数（manager 按 spec 装配），覆盖 config 默认值。"""


@TTS_ENGINES.register("local")
class LocalTTSEngine(OpenAICompatTTSEngine):
    """IndexTTS-2.5（9880）：支持 emo_vector/emo_alpha/num_beams/lang/seed，非空才透传。"""

    name = "local"

    def _extend_payload(self, payload: dict, extra: dict | None = None) -> None:
        cfg = self.cfg
        extra = extra or {}
        lang = (cfg.get("lang") or "").strip()
        if lang:
            payload["lang"] = lang
        num_beams = cfg.get("num_beams")
        if isinstance(num_beams, int) and num_beams >= 1:
            payload["num_beams"] = num_beams
        # 情绪向量：per-call spec 优先，否则配置默认；正好 8 个数才透传
        emo_vector = extra.get("emo_vector") or cfg.get("emo_vector")
        if isinstance(emo_vector, list) and len(emo_vector) == 8:
            payload["emo_vector"] = [float(x) for x in emo_vector]
        emo_alpha = extra.get("emo_alpha")
        if not isinstance(emo_alpha, (int, float)):
            emo_alpha = cfg.get("emo_alpha")
        if isinstance(emo_alpha, (int, float)):
            payload["emo_alpha"] = float(emo_alpha)
        seed = cfg.get("seed")
        if isinstance(seed, int) and seed >= 0:
            payload["seed"] = seed


@TTS_ENGINES.register("fallback")
class FallbackTTSEngine(OpenAICompatTTSEngine):
    """Piper（9881）：低延迟兜底；emo/num_beams/lang 它不认，一律不传。"""

    name = "fallback"
    _BASE_URL_KEY = "fallback_base_url"
    _VOICE_KEY = "fallback_voice"
