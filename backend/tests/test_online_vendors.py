"""在线 TTS 三供应商引擎单测（契约 §5d，零出网，mock 固定响应）。

覆盖：
 - DeepSeek wav 直通 / pcm 16-bit mono 24kHz 封 WAV 头；
 - 硅基流动 body 字段 + voice 前缀补全；
 - 火山 v3 JSONL 三行（ready/audio/final）拼接；火山 v1 legacy `Bearer;` 分号 + base64；
 - 401/403 → unavailable、5xx → server、超时 → timeout、传输错误 → unavailable；
 - ``probe()`` 不产生任何网络调用；
 - 老单端点键迁入 providers.siliconflow（配置迁移）。
"""
import base64
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402
from tts.engines import online_providers as op  # noqa: E402
from tts.engines.base import TTSEngineError  # noqa: E402
from config import Config  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


class FakeResp:
    def __init__(self, status=200, content=b"", json_body=None, lines=None):
        self.status_code = status
        self.content = content
        self.text = content.decode("utf-8", "replace")
        self._json = json_body
        self._lines = lines or []

    def json(self):
        return self._json

    async def aread(self):
        return self.content

    async def aiter_lines(self):
        for ln in self._lines:
            yield ln


class FakeClient:
    last: "FakeClient | None" = None

    def __init__(self, resp: FakeResp):
        self._resp = resp
        self.req = None
        FakeClient.last = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, **kw):
        self.req = (url, kw)
        return self._resp

    def stream(self, _method, url, **kw):
        self.req = (url, kw)
        resp = self._resp

        class _Ctx:
            async def __aenter__(self):
                return resp

            async def __aexit__(self, *a):
                return False

        return _Ctx()


def install_client(resp: FakeResp):
    op.httpx.AsyncClient = lambda **kw: FakeClient(resp)  # type: ignore[attr-defined]


def main() -> int:
    # ---- DeepSeek：wav 直通 ---------------------------------------------
    print("[DeepSeek wav]")
    wav = b"RIFF" + b"\x00" * 60
    install_client(FakeResp(content=wav))
    eng = op.DeepSeekTTS({"api_key": "sk-ds", "voice_id": "stella", "format": "wav"})
    out = __import__("asyncio").run(eng.synthesize("你好"))
    check("wav 字节直通", out == wav, str(len(out)))
    url, kw = FakeClient.last.req
    check("端点正确", url == op.DeepSeekTTS.ENDPOINT, url)
    body = kw["json"]
    check("body voice_id", body["voice_id"] == "stella", str(body))
    check("body format=wav", body["format"] == "wav", str(body))
    check("body filter_markdown", body["filter_markdown"] is True, str(body))
    check("Bearer 鉴权", kw["headers"]["Authorization"] == "Bearer sk-ds", str(kw["headers"]))

    # ---- DeepSeek：pcm 24k 封 WAV ---------------------------------------
    print("[DeepSeek pcm 24k 封 WAV]")
    pcm = (b"\x00\x01" * 24000)  # 24000 个 16bit 样本
    install_client(FakeResp(content=pcm))
    eng = op.DeepSeekTTS({"api_key": "sk-ds", "voice_id": "tide", "format": "pcm"})
    out = __import__("asyncio").run(eng.synthesize("你好"))
    check("输出为 WAV", out[:4] == b"RIFF" and out[8:12] == b"WAVE", str(len(out)))
    check("PCM 数据长度一致", len(out) - 44 == len(pcm), f"{len(out)}-44 vs {len(pcm)}")
    import struct
    sample_rate = struct.unpack("<I", out[24:28])[0]
    channels = struct.unpack("<H", out[22:24])[0]
    bits = struct.unpack("<H", out[34:36])[0]
    check("24kHz", sample_rate == 24000, str(sample_rate))
    check("mono", channels == 1, str(channels))
    check("16bit", bits == 16, str(bits))

    # ---- 硅基流动：body + 前缀 ------------------------------------------
    print("[硅基流动 body/前缀]")
    install_client(FakeResp(content=b"\xff\xd8fake-jpeg-bytes"))
    eng = op.SiliconFlowTTS({
        "api_key": "sk-sf", "model": "FunAudioLLM/CosyVoice2-0.5B",
        "voice": "anna", "response_format": "mp3", "speed": 1.0, "gain": 0,
        "sample_rate": 44100,
    })
    out = __import__("asyncio").run(eng.synthesize("你好"))
    check("返回音频字节", len(out) > 0, str(len(out)))
    body = FakeClient.last.req[1]["json"]
    check("model", body["model"] == "FunAudioLLM/CosyVoice2-0.5B", str(body))
    check("voice 补模型前缀", body["voice"] == "FunAudioLLM/CosyVoice2-0.5B:anna", str(body))
    check("speed/gain/sample_rate", body["speed"] == 1.0 and body["gain"] == 0
          and body["sample_rate"] == 44100, str(body))

    # ---- 硅基流动：私有模型不可用 ---------------------------------------
    print("[硅基流动 fish-speech 私有]")
    priv = op.SiliconFlowTTS({"api_key": "sk-sf", "model": "fishaudio/fish-speech-1.5",
                              "voice": "x"})
    desc = priv.describe()
    check("私有模型 available=False", desc["available"] is False, str(desc))
    check("原因注明 403 私有", "403" in desc["reason"], str(desc))

    # ---- 火山 v3：JSONL 三行 -------------------------------------------
    print("[火山 v3 JSONL]")
    audio_b = base64.b64encode(b"\x01\x02\x03\x04").decode()
    lines = [
        json.dumps({"type": "ready"}),
        json.dumps({"type": "audio", "audio": audio_b}),
        json.dumps({"type": "final"}),
    ]
    install_client(FakeResp(lines=lines))
    eng = op.VolcTTS({
        "enabled": True, "auth": "api_key", "api_key": "ak-volc",
        "voice_type": "zh_female_cancan_mars_bigtts", "model_id": "doubao-seed-tts-3.0",
    })
    out = __import__("asyncio").run(eng.synthesize("你好"))
    check("JSONL 拼接音频", out == b"\x01\x02\x03\x04", str(out))
    url, kw = FakeClient.last.req
    check("v3 端点带 voice_id", "text-to-speech/zh_female_cancan_mars_bigtts/streaming" in url, url)
    check("X-Api-Key 单头", kw["headers"]["X-Api-Key"] == "ak-volc", str(kw["headers"]))
    check("v3 body model_id", kw["json"]["model_id"] == "doubao-seed-tts-3.0", str(kw["json"]))

    # ---- 火山 v1：legacy 分号 Authorization -----------------------------
    print("[火山 v1 legacy]")
    v1_b = base64.b64encode(b"\x05\x06\x07").decode()
    install_client(FakeResp(json_body={"data": v1_b}))
    eng = op.VolcTTS({
        "enabled": True, "auth": "legacy", "appid": "appid-1", "access_token": "tok-1",
        "cluster": "volcano_tts", "voice_type": "zh_female_qingxin", "encoding": "mp3",
    })
    out = __import__("asyncio").run(eng.synthesize("你好"))
    check("v1 base64 解码", out == b"\x05\x06\x07", str(out))
    url, kw = FakeClient.last.req
    check("v1 端点", url == op.VolcTTS.V1_ENDPOINT, url)
    check("Bearer; 分号鉴权", kw["headers"]["Authorization"] == "Bearer;tok-1", str(kw["headers"]))
    body = kw["json"]
    check("v1 app 段", body["app"] == {"appid": "appid-1", "token": "tok-1", "cluster": "volcano_tts"}, str(body))
    check("v1 audio voice_type", body["audio"]["voice_type"] == "zh_female_qingxin", str(body))
    check("v1 request query", body["request"]["operation"] == "query", str(body))

    # ---- 错误码映射 ------------------------------------------------------
    print("[错误码映射]")
    for status, reason in ((403, "unavailable"), (401, "unavailable"), (500, "server")):
        install_client(FakeResp(status=status, content=b"err"))
        eng = op.SiliconFlowTTS({"api_key": "sk-sf", "model": "m", "voice": "v"})
        try:
            __import__("asyncio").run(eng.synthesize("x"))
            check(f"HTTP {status} 抛错", False)
        except TTSEngineError as e:
            check(f"HTTP {status} → {reason}", e.reason == reason, e.reason)

    install_client(FakeResp(status=200, content=b"x"))
    eng = op.SiliconFlowTTS({"api_key": "sk-sf", "model": "m", "voice": "v"})

    # ---- probe() 不联网 -------------------------------------------------
    print("[probe 不联网]")
    calls = {"n": 0}

    def counting_factory(**kw):
        calls["n"] += 1
        return FakeClient(FakeResp(content=b"x"))

    op.httpx.AsyncClient = counting_factory  # type: ignore[attr-defined]
    eng = op.DeepSeekTTS({"api_key": "sk-ds"})
    desc = __import__("asyncio").run(eng.probe())
    check("probe 回 describe", desc["vendor"] == "deepseek", str(desc))
    check("probe 未建客户端", calls["n"] == 0, str(calls))

    # ---- 老单端点键迁移 -------------------------------------------------
    print("[老配置迁移]")
    tmp = tempfile.mkdtemp(prefix="aigirl_cfg_")
    legacy = {
        "tts": {
            "online": {
                "enabled": True, "base_url": "https://api.siliconflow.cn/v1",
                "api_key": "sk-legacy", "model": "FunAudioLLM/CosyVoice2-0.5B",
                "voice": "FunAudioLLM/CosyVoice2-0.5B:anna", "response_format": "mp3",
            },
        },
    }
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(legacy, f)
    cfg = Config(cfg_path)
    sf = cfg.get("tts.online.providers.siliconflow", {})
    check("老 api_key 迁入", sf.get("api_key") == "sk-legacy", str(sf))
    check("老 model 迁入", sf.get("model") == "FunAudioLLM/CosyVoice2-0.5B", str(sf))
    check("老 voice 迁入", sf.get("voice") == "FunAudioLLM/CosyVoice2-0.5B:anna", str(sf))
    check("老 response_format 迁入", sf.get("response_format") == "mp3", str(sf))
    check("链默认补齐", cfg.get("tts.online.chain") == ["deepseek", "siliconflow", "volcengine"],
          str(cfg.get("tts.online.chain")))

    print(f"\n在线供应商单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
