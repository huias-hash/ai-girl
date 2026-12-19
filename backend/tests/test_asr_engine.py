"""ASR 引擎选路单测（零出网）：siliconflow 引擎 + 密钥借调 + 基址覆盖。

覆盖：
 #1 只有 embedding(硅基流动) key 时 resolve_engine → siliconflow（即使 voice.engine=deepseek）
 #2 siliconflow 的 api_key 借 embedding 槽；base_url 不被 voice.asr.base_url(DeepSeek) 污染
 #3 deepseek 有 key 时仍优先 deepseek（不改变既有口径）
 #4 全无 key → 回落 voice.engine，且 transcribe 以 reason='nokey' 快速失败（不发请求）
 #5 默认机型 TeleAI/TeleSpeechASR；voice.asr.model 可覆盖
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asr as asr_mod  # noqa: E402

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


class FakeCfg:
    """最小 config 桩：get 支持点号路径，缺省返回 default。"""

    def __init__(self, data: dict):
        self.data = data

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


SF_CFG = FakeCfg({
    "voice": {"engine": "deepseek", "enabled": False,
              "asr": {"base_url": "https://api.deepseek.com", "api_key": "",
                      "api_key_env": "DEEPSEEK_API_KEY"}},
    "models": {
        "chat": {"provider": "openai", "api_key": "chat-key-must-not-be-used"},
        "embedding": {"provider": "api", "model": "Qwen/Qwen3-VL-Embedding-8B",
                      "url": "https://api.siliconflow.cn/v1", "api_key": "sk-sf-test"},
    },
})

DEEPSEEK_CFG = FakeCfg({
    "voice": {"engine": "deepseek", "asr": {"base_url": "https://api.deepseek.com"}},
    "models": {"chat": {"provider": "deepseek", "api_key": "sk-ds-test"},
               "embedding": {"url": "https://api.siliconflow.cn/v1", "api_key": "sk-sf-test"}},
})

NO_KEY_CFG = FakeCfg({
    "voice": {"engine": "deepseek", "asr": {"base_url": "https://api.deepseek.com"}},
    "models": {"chat": {"provider": "openai", "api_key": "chat-key"},
               "embedding": {"url": "https://example.com/v1", "api_key": ""}},
})


def main() -> int:
    print("[#1 只有硅基流动 key → siliconflow]")
    check("resolve_engine", asr_mod.resolve_engine(SF_CFG) == "siliconflow",
          asr_mod.resolve_engine(SF_CFG))
    check("resolve_api_key 借 embedding", asr_mod.resolve_api_key(SF_CFG, "siliconflow") == "sk-sf-test")
    check("deepseek 无 key", asr_mod.resolve_api_key(SF_CFG, "deepseek") == "")

    print("[#2 引擎实例：基址/机型]")
    eng = asr_mod.get_engine(SF_CFG)
    check("引擎类型", type(eng).__name__ == "SiliconFlowASR", type(eng).__name__)
    check("base_url 换成硅基流动", eng.base_url == "https://api.siliconflow.cn/v1", eng.base_url)
    check("默认机型", eng.model == "TeleAI/TeleSpeechASR", eng.model)
    check("key 正确", eng.api_key == "sk-sf-test")

    print("[#3 deepseek 有 key 时优先 deepseek]")
    check("resolve_engine", asr_mod.resolve_engine(DEEPSEEK_CFG) == "deepseek")
    eng_ds = asr_mod.get_engine(DEEPSEEK_CFG)
    check("DeepSeekASR", type(eng_ds).__name__ == "DeepSeekASR", type(eng_ds).__name__)
    check("base_url 保持 deepseek", eng_ds.base_url == "https://api.deepseek.com", eng_ds.base_url)

    print("[#4 全无 key → 回落 + nokey 快速失败]")
    check("回落 deepseek", asr_mod.resolve_engine(NO_KEY_CFG) == "deepseek")
    eng_no = asr_mod.get_engine(NO_KEY_CFG)
    try:
        asyncio.run(eng_no.transcribe(__file__))
        check("应抛 ASRError", False)
    except asr_mod.ASRError as e:
        check("reason=nokey", e.reason == "nokey", e.reason)

    print("[#5 voice.asr.model 覆盖默认机型]")
    cfg5 = FakeCfg({
        "voice": {"engine": "siliconflow", "asr": {"model": "FunAudioLLM/SenseVoiceSmall"}},
        "models": {"embedding": {"url": "https://api.siliconflow.cn/v1", "api_key": "sk-x"}},
    })
    eng5 = asr_mod.get_engine(cfg5)
    check("机型被覆盖", eng5.model == "FunAudioLLM/SenseVoiceSmall", eng5.model)

    # ---- 链式降级（契约 §5c，零出网 mock）------------------------------------
    print("[#6 链式降级：空文本 → 下一候选]")
    chain = ["FunAudioLLM/SenseVoiceSmall", "TeleAI/TeleSpeechASR"]
    calls: list[str] = []

    class _Resp:
        def __init__(self, status, body):
            self.status_code = status
            self._body = body
            self.content = str(body).encode("utf-8")
        def json(self):
            return self._body
        async def aread(self):
            return self.content

    class _Client:
        def __init__(self, resps):
            self._resps = list(resps)
            self.urls: list[str] = []
        async def post(self, url, **kw):
            self.urls.append(url)
            calls.append((kw.get("data") or {}).get("model"))
            return self._resps.pop(0)

    recorded: list[dict] = []
    orig_record = asr_mod.usage_mod.record_asr
    asr_mod.usage_mod.record_asr = lambda *a, **k: recorded.append({"args": a, "kw": k})
    orig_get_client = asr_mod.get_client
    try:
        asr_mod.get_client = lambda **_kw: _Client([
            _Resp(200, {"text": "", "duration_ms": 1200}),
            _Resp(200, {"text": "你好，今天天气不错", "duration_ms": 1200}),
        ])
        eng = asr_mod.SiliconFlowASR({
            "api_key": "sk-x", "base_url": "https://api.siliconflow.cn/v1",
            "model_chain": chain,
            "paid_models": {"Qwen/Qwen3-ASR-1.7B": 0.00022},
        })
        out = asyncio.run(eng.transcribe(__file__))
        check("降级后出文本", out["text"] == "你好，今天天气不错", out["text"])
        check("两个候选都被试", calls == chain, str(calls))
        check("回执带命中模型", out["model"] == "TeleAI/TeleSpeechASR", str(out))
        check("回执带秒数", abs(out["seconds"] - 1.2) < 1e-6, str(out))
        check("回执 tier=free", out["tier"] == "free", str(out))
        check("回执 realname_required=False", out["realname_required"] is False, str(out))

        print("[#7 403 实名文案映射]")
        asr_mod.get_client = lambda **_kw: _Client([
            _Resp(403, {"error": "real name certification required"}),
            _Resp(403, {"error": "real name certification required"}),
            _Resp(403, {"error": "real name certification required"}),
            _Resp(403, {"error": "real name certification required"}),
        ])
        try:
            asyncio.run(eng.transcribe(__file__))
            check("实名 403 应抛 ASRError", False)
        except asr_mod.ASRError as e:
            check("文案带实名认证指引", "实名认证" in str(e), str(e))
            check("realname_required=True", e.realname_required is True, str(e))

        print("[#8 显式单模型不降级]")
        asr_mod.get_client = lambda **_kw: _Client([
            _Resp(200, {"text": "单模型结果", "duration_ms": 800}),
        ])
        eng_single = asr_mod.SiliconFlowASR({
            "api_key": "sk-x", "base_url": "https://api.siliconflow.cn/v1",
            "model": "FunAudioLLM/SenseVoiceSmall", "model_chain": chain,
        })
        out = asyncio.run(eng_single.transcribe(__file__))
        check("单模型出文本", out["text"] == "单模型结果", out["text"])
        check("候选只有显式模型", eng_single._candidates() == ["FunAudioLLM/SenseVoiceSmall"],
              str(eng_single._candidates()))

        print("[#9 用量累加：付费级计费与记录]")
        asr_mod.get_client = lambda **_kw: _Client([
            _Resp(200, {"text": "付费模型", "duration_ms": 2000}),
        ])
        eng_paid = asr_mod.SiliconFlowASR({
            "api_key": "sk-x", "base_url": "https://api.siliconflow.cn/v1",
            "model": "Qwen/Qwen3-ASR-1.7B",
            "paid_models": {"Qwen/Qwen3-ASR-1.7B": 0.00022},
        })
        asyncio.run(eng_paid.transcribe(__file__))
        check("成功记录一条用量", len(recorded) >= 1, str(recorded))
        last = recorded[-1]
        # record_asr(model, seconds, billed, est_cost, ok) 全位置参数
        _model, seconds, billed, est_cost, ok = last["args"]
        check("付费级 billed=True", billed is True, str(last))
        check("估算金额=2s×0.00022", abs(est_cost - 2 * 0.00022) < 1e-9, str(last))
        out_paid = asyncio.run(eng_paid.transcribe(__file__))
        check("付费级 tier=paid", out_paid["tier"] == "paid", str(out_paid))
        check("付费级回执模型", out_paid["model"] == "Qwen/Qwen3-ASR-1.7B", str(out_paid))

        print("[#10 DeepSeek ASR 第 5 级兜底（伪项 deepseek_asr）]")
        ds_client = _Client([_Resp(200, {"text": "兜底出字", "duration_ms": 900})])
        asr_mod.get_client = lambda **_kw: ds_client
        eng_ds = asr_mod.SiliconFlowASR({
            "api_key": "sk-sf", "ds_api_key": "sk-ds",
            "model_chain": ["deepseek_asr"],
            "paid_models": {"deepseek_asr": 0.00010833},
        })
        out_ds = asyncio.run(eng_ds.transcribe(__file__))
        check("兜底文本", out_ds["text"] == "兜底出字", str(out_ds))
        check("回执模型 deepseek_asr", out_ds["model"] == "deepseek_asr", str(out_ds))
        check("兜底 tier=paid", out_ds["tier"] == "paid", str(out_ds))
        check("走 DeepSeek /v1/tools/asr 端点",
              "tools/asr" in ds_client.urls[-1], str(ds_client.urls))
    finally:
        asr_mod.get_client = orig_get_client
        asr_mod.usage_mod.record_asr = orig_record

    print(f"\nASR 选路单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
