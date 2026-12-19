"""TTS 三级回落决策矩阵（契约 §5/§5d，零出网）。

档位：auto=online链(deepseek→siliconflow→volcengine)→local→system；
local=local→online链→system；online=online链→system；system=仅系统接管。覆盖：
 #1 auto 在线链可用 → engine_tier=online（deepseek 成功即止）
 #2 在线链全失败、本机可用 → engine_tier=local，fallback_reason 带在线原因
 #3 在线+本机都失败 → system 接管（ok=True，engine_tier=system）
 #4 mode=online 在线链失败 → system 接管
 #5 mode=system → 直接 system 接管
 #6 在线未配置 + 本机失败 → 旧口径 ok=False（回归兼容），不静默
 #7 链序：deepseek 未配置 → siliconflow 成功即止，vendor=siliconflow
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tts.manager import TTSManager  # noqa: E402
from tts.engines.base import TTS_ENGINES, TTSEngineError, BaseTTSEngine  # noqa: E402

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


class StubConfig:
    def __init__(self, values: dict):
        self.data = values

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def fake_cls(vendor: str, healthy: bool = True, fail_reason: str | None = None):
    class _Fake(BaseTTSEngine):
        pass

    _Fake.name = vendor
    _Fake.vendor = vendor

    async def _health(self) -> bool:
        return healthy

    def _describe(self) -> dict:
        return {"vendor": vendor, "available": healthy,
                "missing_fields": [], "reason": ""}

    async def _synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        if fail_reason:
            raise TTSEngineError(fail_reason, "fake engine")
        return b"fake-tts-bytes"

    _Fake.health = _health
    _Fake.describe = _describe
    _Fake.synthesize = _synthesize
    return _Fake


def install(vendors: dict, local=None, fallback=None):
    TTS_ENGINES._items["local"] = local or fake_cls("local", healthy=True)
    TTS_ENGINES._items["fallback"] = fallback or fake_cls("fallback", healthy=True)
    for v in ("deepseek", "siliconflow", "volcengine"):
        if v in vendors:
            TTS_ENGINES._items[v] = vendors[v]


def base_values(mode: str = "auto", online_configured: bool = True, **overrides):
    tts = {
        "enabled": True,
        "mode": mode,
        "max_chars": 200,
        "speed_factor": 1.0,
        "timeout_s": 30.0,
        "local": {
            "base_url": "http://127.0.0.1:9880/v1",
            "fallback_base_url": "http://127.0.0.1:9881/v1",
            "voice": "voice_03",
            "fallback_voice": "zh_CN-huayan-medium",
            "response_format": "wav",
        },
    }
    if online_configured:
        tts["online"] = {
            "enabled": True,
            "chain": ["deepseek", "siliconflow", "volcengine"],
            "providers": {
                "deepseek": {"enabled": True, "voice_id": "stella", "format": "wav"},
                "siliconflow": {"enabled": True, "model": "FunAudioLLM/CosyVoice2-0.5B",
                                "voice": "FunAudioLLM/CosyVoice2-0.5B:anna"},
                "volcengine": {"enabled": False},
            },
        }
    values = {"tts": tts}
    for dotted, val in overrides.items():
        parts = dotted.split(".")
        node = values
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = val
    return values


def make_manager(values):
    return TTSManager(writer=None, reader=None, tts_dir=tempfile.mkdtemp(prefix="aigirl_tier_"),
                      config=StubConfig(values))


def main() -> int:
    print("[#1 auto 在线链可用 → online（deepseek 成功即止）]")
    install({"deepseek": fake_cls("deepseek", True)})
    res = asyncio.run(make_manager(base_values()).preview("今天天气不错"))
    check("ok", res["ok"] is True, str(res))
    check("engine_tier=online", res.get("engine_tier") == "online", str(res))
    check("vendor=deepseek", res.get("vendor") == "deepseek", str(res))

    print("[#2 在线链全失败、本机可用 → local + fallback_reason]")
    install({
        "deepseek": fake_cls("deepseek", True, fail_reason="server"),
        "siliconflow": fake_cls("siliconflow", True, fail_reason="server"),
        "volcengine": fake_cls("volcengine", True, fail_reason="server"),
    })
    res = asyncio.run(make_manager(base_values()).preview("今天天气不错"))
    check("ok", res["ok"] is True, str(res))
    check("engine_tier=local", res.get("engine_tier") == "local", str(res))
    check("fallback_reason 非空", bool(res.get("fallback_reason")), str(res))

    print("[#3 在线+本机都失败 → system 接管]")
    install(
        vendors={
            "deepseek": fake_cls("deepseek", True, fail_reason="server"),
            "siliconflow": fake_cls("siliconflow", True, fail_reason="server"),
        },
        local=fake_cls("local", healthy=False),
        fallback=fake_cls("fallback", healthy=False),
    )
    res = asyncio.run(make_manager(base_values()).preview("今天天气不错"))
    check("ok=True（系统接管不算失败）", res["ok"] is True, str(res))
    check("engine_tier=system", res.get("engine_tier") == "system", str(res))
    check("fallback_reason 带失败原因", bool(res.get("fallback_reason")), str(res))

    print("[#4 mode=online 在线链失败 → system]")
    install({"deepseek": fake_cls("deepseek", True, fail_reason="server")})
    res = asyncio.run(make_manager(base_values(mode="online")).preview("测试"))
    check("ok=True", res["ok"] is True, str(res))
    check("engine_tier=system", res.get("engine_tier") == "system", str(res))

    print("[#5 mode=system → 直接 system]")
    install({"deepseek": fake_cls("deepseek", True)})
    res = asyncio.run(make_manager(base_values(mode="system")).preview("测试"))
    check("ok=True", res["ok"] is True, str(res))
    check("engine_tier=system", res.get("engine_tier") == "system", str(res))

    print("[#6 在线未配置 + 本机失败 → 旧口径 ok=False]")
    install(
        vendors={},
        local=fake_cls("local", healthy=False),
        fallback=fake_cls("fallback", healthy=False),
    )
    res = asyncio.run(make_manager(base_values(online_configured=False)).preview("测试"))
    check("ok=False", res["ok"] is False, str(res))
    check("reason 可读", bool(res.get("reason")), str(res))

    print("[#7 链序：deepseek 未配置 → siliconflow 成功即止]")
    install({
        "deepseek": fake_cls("deepseek", healthy=False),  # 未配置/不可用
        "siliconflow": fake_cls("siliconflow", True),
    })
    res = asyncio.run(make_manager(base_values()).preview("测试"))
    check("ok", res["ok"] is True, str(res))
    check("vendor=siliconflow", res.get("vendor") == "siliconflow", str(res))
    check("engine_tier=online", res.get("engine_tier") == "online", str(res))

    print(f"\nTTS 三级回落单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
