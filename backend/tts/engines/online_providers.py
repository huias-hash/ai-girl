"""在线 TTS 三供应商引擎（契约 §5d，按官方文档实现，本轮不实调、不消耗额度）。

三家统一接口：
- ``health()`` / ``probe()``：``probe`` 留空不实调；``health`` 按 ``describe()`` 判定。
- ``synthesize(text, voice_id, extra) -> bytes``：返回可落盘的音频字节。
- ``describe()``：``{vendor, price, required_fields, verified, missing_fields,
  available, reason}``，供设置页角标/灰显/缺字段提示。

鉴权差异（详见设计文档「在线 TTS 三家对接」）：
- DeepSeek：``Authorization: Bearer <key>``，PCM 为 16-bit mono 24kHz，落盘前封 WAV；
- 硅基流动：``Bearer <key>``，voice 必须带 ``模型前缀:``；
- 火山：api_key 单头 ``X-Api-Key`` 走 v3 JSONL；legacy 走 v1，Header
  ``Authorization: Bearer;<token>``（分号），回 JSON ``data`` base64。
"""
import base64
import binascii
import json
import logging
import uuid

import httpx

from audio import pcm_to_wav
from tts.engines.base import BaseTTSEngine, TTS_ENGINES, TTSEngineError

logger = logging.getLogger(__name__)

# 硅基流动已实测出音频的音色（其余在 describe 里标 verified=False）
_SF_VERIFIED_VOICES = {"alex", "anna", "diana"}
# 实测 403 Model is private，UI 灰显不可用
_SF_PRIVATE_MODELS = {"fishaudio/fish-speech-1.5"}


class _VendorBase(BaseTTSEngine):
    """在线供应商公共口径：describe 骨架 + 错误码映射。"""

    vendor = ""
    price = ""

    def describe(self) -> dict:
        raise NotImplementedError

    async def probe(self) -> dict:  # noqa: D401  本轮留空，不实调
        """健康探测：本轮不发网络请求，仅回 describe 快照。"""
        return self.describe()

    async def health(self) -> bool:
        return bool(self.describe().get("available"))

    # ---- 错误映射：传输/超时/4xx/5xx → TTSEngineError（manager 捕获后回落）----
    def _raise_http(self, resp: httpx.Response) -> None:
        detail = resp.text[:200] if resp.content else ""
        if resp.status_code in (401, 403):
            raise TTSEngineError("unavailable", f"HTTP {resp.status_code}: {detail}")
        if resp.status_code in (400, 422):
            raise TTSEngineError("error", f"HTTP {resp.status_code}: {detail}")
        if resp.status_code >= 500:
            raise TTSEngineError("server", f"HTTP {resp.status_code}: {detail}")
        raise TTSEngineError("error", f"HTTP {resp.status_code}: {detail}")


@TTS_ENGINES.register("deepseek")
class DeepSeekTTS(_VendorBase):
    """DeepSeek 语音合成：``POST /v1/tools/tts``（契约 §5d 第 1 级）。"""

    vendor = "deepseek"
    price = "1.5 元/万字符（限时 5 折，刊例 3 元）"
    ENDPOINT = "https://api.deepseek.com/v1/tools/tts"

    def describe(self) -> dict:
        missing = [f for f in ("api_key", "voice_id") if not str(self.cfg.get(f, "")).strip()]
        available = not missing
        reason = "" if available else "未配置 DeepSeek 密钥/音色，链将落到下一级"
        return {
            "vendor": self.vendor, "price": self.price,
            "required_fields": ["api_key", "voice_id"],
            "verified": False, "missing_fields": missing,
            "available": available, "reason": reason,
        }

    async def synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        desc = self.describe()
        if not desc["available"]:
            raise TTSEngineError("not_configured", "DeepSeek TTS 缺：" + ", ".join(desc["missing_fields"]))
        voice = str(voice_id or self.cfg.get("voice_id") or "stella").strip()
        fmt = str(self.cfg.get("format") or "wav").strip().lower()
        body = {
            "text": text,
            "voice_id": voice,
            "format": fmt,
            "filter_markdown": bool(self.cfg.get("filter_markdown", True)),
        }
        headers = {"Authorization": f"Bearer {self.cfg.get('api_key', '')}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self.ENDPOINT, json=body, headers=headers)
        except httpx.TimeoutException:
            raise TTSEngineError("timeout", "DeepSeek TTS 合成超时")
        except (httpx.TransportError, ConnectionError, OSError) as e:
            raise TTSEngineError("unavailable", f"DeepSeek TTS 连接失败: {e}")
        if resp.status_code >= 400:
            self._raise_http(resp)
        raw = resp.content or b""
        if not raw:
            raise TTSEngineError("error", "DeepSeek TTS 返回空音频")
        # pcm = 16-bit signed mono 24kHz；落盘前封标准 WAV 头再入库
        if fmt == "pcm":
            return pcm_to_wav(raw, sample_rate=24000, channels=1,
                             bits_per_sample=16, sample_fmt="int16")
        return raw


@TTS_ENGINES.register("siliconflow")
class SiliconFlowTTS(_VendorBase):
    """硅基流动语音合成：``POST /v1/audio/speech``（契约 §5d 第 2 级，唯一实测跑通）。"""

    vendor = "siliconflow"
    price = "¥0.05/千 UTF-8 字节"
    ENDPOINT = "https://api.siliconflow.cn/v1/audio/speech"

    def describe(self) -> dict:
        missing = [f for f in ("api_key", "model", "voice")
                   if not str(self.cfg.get(f, "")).strip()]
        model = str(self.cfg.get("model") or "")
        if model in _SF_PRIVATE_MODELS:
            return {"vendor": self.vendor, "price": self.price,
                    "required_fields": ["api_key", "model", "voice"],
                    "verified": False, "missing_fields": missing,
                    "available": False,
                    "reason": "fish-speech-1.5 实测 403 Model is private，不可用"}
        available = not missing
        reason = "" if available else "未配置硅基流动密钥/模型/音色，链将落到下一级"
        return {"vendor": self.vendor, "price": self.price,
                "required_fields": ["api_key", "model", "voice"],
                "verified": True, "missing_fields": missing,
                "available": available, "reason": reason}

    @staticmethod
    def _prefixed_voice(model: str, voice: str) -> str:
        """voice 必须带 ``模型前缀:``；缺前缀时按当前模型补上。"""
        if not voice or ":" in voice:
            return voice
        return f"{model}:{voice}" if model else voice

    async def synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        desc = self.describe()
        if not desc["available"]:
            raise TTSEngineError("not_configured", desc["reason"] or "硅基流动 TTS 未配置")
        model = str(self.cfg.get("model") or "")
        voice = self._prefixed_voice(model, str(voice_id or self.cfg.get("voice") or ""))
        body = {
            "model": model,
            "input": text,
            "voice": voice,
            "response_format": str(self.cfg.get("response_format") or "mp3"),
            "speed": float(self.cfg.get("speed") or 1.0),
            "gain": int(self.cfg.get("gain") or 0),
            "sample_rate": int(self.cfg.get("sample_rate") or 44100),
        }
        headers = {"Authorization": f"Bearer {self.cfg.get('api_key', '')}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self.ENDPOINT, json=body, headers=headers)
        except httpx.TimeoutException:
            raise TTSEngineError("timeout", "硅基流动 TTS 合成超时")
        except (httpx.TransportError, ConnectionError, OSError) as e:
            raise TTSEngineError("unavailable", f"硅基流动 TTS 连接失败: {e}")
        if resp.status_code >= 400:
            self._raise_http(resp)
        raw = resp.content or b""
        if not raw:
            raise TTSEngineError("error", "硅基流动 TTS 返回空音频")
        return raw


@TTS_ENGINES.register("volcengine")
class VolcTTS(_VendorBase):
    """火山引擎/豆包语音（契约 §5d 第 3 级，default disabled）。

    - ``auth=api_key``：v3 单向流式 JSONL（ready/audio/base64/final），``X-Api-Key`` 单头；
    - ``auth=legacy``：v1 老接口，``Authorization: Bearer;<token>``（分号），回 JSON ``data`` base64。
    v3 只认 3.0 音色；v1 老音色只走旧接口，不混用。
    """

    vendor = "volcengine"
    price = "按火山控制台账单"
    V3_ENDPOINT = "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice}/streaming"
    V1_ENDPOINT = "https://openspeech.bytedance.com/api/v1/tts"

    def describe(self) -> dict:
        auth = str(self.cfg.get("auth") or "api_key").strip().lower()
        if auth == "legacy":
            required = ["appid", "access_token", "cluster", "voice_type"]
        else:
            required = ["api_key", "voice_type", "model_id"]
        missing = [f for f in required if not str(self.cfg.get(f, "")).strip()]
        enabled = bool(self.cfg.get("enabled", False))
        available = enabled and not missing
        reason = "" if available else (
            "火山 TTS 默认关闭" if not enabled else "缺：" + ", ".join(missing))
        return {"vendor": self.vendor, "price": self.price, "auth": auth,
                "required_fields": required, "verified": False,
                "missing_fields": missing, "available": available, "reason": reason}

    # ---- v3：JSONL ready / audio(base64) / final ----
    async def _synth_v3(self, text: str) -> bytes:
        voice = str(self.cfg.get("voice_type") or "")
        url = self.V3_ENDPOINT.format(voice=voice)
        body = {"text": text, "model_id": str(self.cfg.get("model_id") or ""),
                "enable_subtitle": False}
        headers = {"X-Api-Key": str(self.cfg.get("api_key") or "")}
        chunks: list[bytes] = []
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                async with client.stream("POST", url, json=body, headers=headers) as resp:
                    if resp.status_code >= 400:
                        self._raise_http(resp)
                    async for line in resp.aiter_lines():
                        line = (line or "").strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if rec.get("type") == "audio" or "audio" in rec:
                            audio_b64 = rec.get("audio") or ""
                            if audio_b64:
                                chunks.append(base64.b64decode(audio_b64))
        except httpx.TimeoutException:
            raise TTSEngineError("timeout", "火山 TTS 合成超时")
        except (httpx.TransportError, ConnectionError, OSError, binascii.Error) as e:
            raise TTSEngineError("unavailable", f"火山 TTS 连接/解码失败: {e}")
        if not chunks:
            raise TTSEngineError("error", "火山 TTS 返回空音频")
        return b"".join(chunks)

    # ---- v1：legacy 分号 Authorization，JSON data base64 ----
    async def _synth_v1(self, text: str) -> bytes:
        token = str(self.cfg.get("access_token") or "")
        body = {
            "app": {"appid": str(self.cfg.get("appid") or ""),
                    "token": token, "cluster": str(self.cfg.get("cluster") or "")},
            "user": {"uid": "aigirl"},
            "audio": {"voice_type": str(self.cfg.get("voice_type") or ""),
                      "encoding": str(self.cfg.get("encoding") or "mp3")},
            "request": {"reqid": uuid.uuid4().hex, "text": text, "operation": "query"},
        }
        headers = {"Authorization": f"Bearer;{token}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                resp = await client.post(self.V1_ENDPOINT, json=body, headers=headers)
        except httpx.TimeoutException:
            raise TTSEngineError("timeout", "火山 TTS 合成超时")
        except (httpx.TransportError, ConnectionError, OSError) as e:
            raise TTSEngineError("unavailable", f"火山 TTS 连接失败: {e}")
        if resp.status_code >= 400:
            self._raise_http(resp)
        try:
            data = resp.json().get("data") or ""
            raw = base64.b64decode(data) if data else b""
        except (json.JSONDecodeError, binascii.Error) as e:
            raise TTSEngineError("error", f"火山 TTS 响应解码失败: {e}")
        if not raw:
            raise TTSEngineError("error", "火山 TTS 返回空音频")
        return raw

    async def synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        desc = self.describe()
        if not desc["available"]:
            raise TTSEngineError("not_configured", desc["reason"] or "火山 TTS 未配置")
        if voice_id:
            self.cfg["voice_type"] = voice_id
        if desc["auth"] == "legacy":
            return await self._synth_v1(text)
        return await self._synth_v3(text)
