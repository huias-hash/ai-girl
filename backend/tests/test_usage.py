"""本地用量统计单测（契约 §5c，零出网）。

ASR/TTS 写 `DATA_DIR/usage/*.jsonl`，只读汇总近 24h + 本月：次数 / 时长(字数) / 估算金额。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import usage as usage_mod  # noqa: E402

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


def main() -> int:
    tmp = tempfile.mkdtemp(dir=os.path.dirname(__file__))
    os.environ["DATA_DIR"] = tmp

    usage_mod.record_asr("FunAudioLLM/SenseVoiceSmall", 10.0, False, 0.0, True)
    usage_mod.record_asr("Qwen/Qwen3-ASR-1.7B", 2.0, True, 2 * 0.00022, True)
    usage_mod.record_tts(30, 30 / 1000 * 0.05, True)

    asr = usage_mod.asr_summary()
    check("ASR 两条", asr["last_24h"]["count"] == 2, str(asr))
    check("ASR 秒数合计 12", abs(asr["last_24h"]["seconds"] - 12) < 1e-6, str(asr))
    check("ASR 估算金额=2s×0.00022",
          abs(asr["last_24h"]["est_cost"] - 2 * 0.00022) < 1e-9, str(asr))

    tts = usage_mod.tts_summary()
    check("TTS 一条", tts["last_24h"]["count"] == 1, str(tts))
    check("TTS 字数 30", tts["last_24h"]["chars"] == 30, str(tts))

    print(f"\n用量统计单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
