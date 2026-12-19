"""语音识别 Key 来源与「不隐式借用」单测（零出网、零真配置）。

背景（2026-12-12 批C，用户原话「语音识别不能看起来内置」）：仓库里没有任何 `sk-` 明文
Key，`voice.asr.api_key` 本机也是空串；但 `asr._siliconflow_key()` 会在 ASR 没配 Key 时
**运行时借用** `models.embedding.api_key`（用户自己的硅基 Key），看起来像封装进代码。

本测试锁定新口径：
1. `asr.key_source()` 四态（own / reuse_embedding / env / nokey）+ reuse_chat 明示态；
2. `voice.asr.reuse_embedding_key` 关掉后**不再借用** embedding key，没自备就是 nokey；
3. `transcribe` 的 nokey 文案要指路（「设置 → 语音识别」），不能只说「未配置」；
4. 引擎切 siliconflow 时 base_url **按用户填的走**，不再无声覆盖；
5. `DEFAULT_CONFIG` 含 reuse_embedding_key（默认 True，界面必须明示）；
6. `save_settings` 回写空 api_key 不清掉已存密钥（脱敏回写口径不变）。

运行：python tests/test_asr_key_source.py（系统 Python310）
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_asr_key_")

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


from config import Config, DEFAULT_CONFIG  # noqa: E402
import asr  # noqa: E402


def new_cfg():
    tmp = tempfile.mkdtemp(prefix="aigirl_asr_cfg_")
    return Config(os.path.join(tmp, "config.json"))


def clean_env():
    for k in ("SILICONFLOW_API_KEY", "DEEPSEEK_API_KEY", "AIGIRL_ASR_TEST_KEY"):
        os.environ.pop(k, None)


print("[默认值]")
check("DEFAULT_CONFIG 含 voice.asr.reuse_embedding_key=True",
      DEFAULT_CONFIG["voice"]["asr"].get("reuse_embedding_key") is True,
      str(DEFAULT_CONFIG["voice"]["asr"].get("reuse_embedding_key")))
check("DEFAULT_CONFIG 的 voice.asr.api_key 是空串（仓库不含任何 Key）",
      DEFAULT_CONFIG["voice"]["asr"].get("api_key") == "")

print("[key_source 五态]")
clean_env()
cfg = new_cfg()
cfg.update({"voice": {"engine": "siliconflow", "asr": {"api_key": ""}},
            "models": {"embedding": {"provider": "siliconflow",
                                     "url": "https://api.siliconflow.cn/v1",
                                     "api_key": "sk-embedding-test-0001"}}})
check("没自备 Key + 复用开 → reuse_embedding",
      asr.key_source(cfg, "siliconflow") == "reuse_embedding",
      asr.key_source(cfg, "siliconflow"))

cfg.update({"voice": {"asr": {"api_key": "sk-own-test-0002"}}})
check("自备 Key → own（优先于任何复用）", asr.key_source(cfg, "siliconflow") == "own")

cfg.update({"voice": {"asr": {"reuse_embedding_key": False}}})
check("关掉复用 + 有自备 Key → own（自有 Key 不受开关影响）",
      asr.key_source(cfg, "siliconflow") == "own")

cfg.update({"voice": {"asr": {"api_key": "", "reuse_embedding_key": False}}})
check("关掉复用 + 没自备 Key + embedding 有 Key → nokey（不再隐式借用）",
      asr.key_source(cfg, "siliconflow") == "nokey", asr.key_source(cfg, "siliconflow"))
check("resolve_api_key 同样不借（硅基）", asr.resolve_api_key(cfg, "siliconflow") == "",
      asr.resolve_api_key(cfg, "siliconflow"))

os.environ["SILICONFLOW_API_KEY"] = "sk-env-test-0003"
check("关掉复用 + 没自备 Key + 环境变量 → env",
      asr.key_source(cfg, "siliconflow") == "env", asr.key_source(cfg, "siliconflow"))
clean_env()

# deepseek 引擎：环境变量 / 复用 chat 槽 / 无
cfg2 = new_cfg()
cfg2.update({"voice": {"engine": "deepseek", "asr": {"api_key": ""}},
             "models": {"chat": {"provider": "commandcode", "api_key": "sk-chat-test-0004"}}})
check("deepseek 引擎 + chat 不是 deepseek → nokey", asr.key_source(cfg2, "deepseek") == "nokey",
      asr.key_source(cfg2, "deepseek"))
cfg2.update({"models": {"chat": {"provider": "deepseek"}}})
check("deepseek 引擎 + chat 槽是 deepseek → reuse_chat（明示复用，不藏）",
      asr.key_source(cfg2, "deepseek") == "reuse_chat", asr.key_source(cfg2, "deepseek"))
os.environ["DEEPSEEK_API_KEY"] = "sk-ds-env-0005"
cfg2.update({"models": {"chat": {"api_key": ""}}})
check("deepseek 引擎 + 环境变量 → env（优先于 chat 复用）",
      asr.key_source(cfg2, "deepseek") == "env", asr.key_source(cfg2, "deepseek"))
clean_env()

print("[base_url 不无声覆盖]")
cfg3 = new_cfg()
cfg3.update({"voice": {"engine": "siliconflow",
                       "asr": {"reuse_embedding_key": False}}})
check("没填 base_url → 硅基默认基址",
      asr.get_engine(cfg3).base_url.rstrip("/") == "https://api.siliconflow.cn/v1",
      asr.get_engine(cfg3).base_url)
cfg3.update({"voice": {"asr": {"base_url": "https://my-proxy.local/v1"}}})
check("用户填了非硅基地址 → 原样使用（不再被装回官方基址）",
      asr.get_engine(cfg3).base_url.rstrip("/") == "https://my-proxy.local/v1",
      asr.get_engine(cfg3).base_url)
cfg3.update({"voice": {"asr": {"base_url": "https://api.deepseek.com"}}})
check("残留的 DeepSeek 默认值 → 切硅基时换成硅基基址（不算覆盖用户输入）",
      "siliconflow" in asr.get_engine(cfg3).base_url, asr.get_engine(cfg3).base_url)

print("[nokey 文案指路]")
cfg4 = new_cfg()
cfg4.update({"voice": {"engine": "siliconflow",
                       "asr": {"api_key": "", "reuse_embedding_key": False}},
             "models": {"embedding": {"provider": "siliconflow",
                                      "url": "https://api.siliconflow.cn/v1",
                                      "api_key": "sk-embedding-test-0006"}}})
eng = asr.get_engine(cfg4)
err = None
try:
    asyncio.run(eng.transcribe("not-exist.wav"))
except asr.ASRError as e:  # noqa: PERF203
    err = e
check("关掉复用时 nokey 报错文案指路「设置 → 声音 → 语音识别」",
      err is not None and err.reason == "nokey" and "语音识别" in (err.detail or ""),
      f"{getattr(err, 'reason', None)} {getattr(err, 'detail', None)}")

cfg5 = new_cfg()
cfg5.update({"voice": {"engine": "siliconflow",
                       "asr": {"api_key": "", "reuse_embedding_key": True}},
             "models": {"embedding": {"provider": "siliconflow",
                                      "url": "https://api.siliconflow.cn/v1",
                                      "api_key": "sk-embedding-test-0007"}}})
eng5 = asr.get_engine(cfg5)
check("复用打开时 key 确实来自 embedding（行为保持兼容）",
      eng5.api_key == "sk-embedding-test-0007", eng5.api_key)

print("[save_settings 脱敏回写]")
import app.composition as C  # noqa: E402
import app.routers.settings as settings_router  # noqa: E402


class _FakeWS:
    def __init__(self):
        self.msgs = []

    async def send_json(self, msg):
        self.msgs.append(msg)


C.config.update({"voice": {"asr": {"api_key": "sk-keep-me-0008"}}})
asyncio.run(settings_router.h_save_settings(_FakeWS(), {"voice": {"asr": {"api_key": ""}}}))
check("回写空 api_key 不清掉已存密钥（脱敏口径不变）",
      C.config.get("voice.asr.api_key") == "sk-keep-me-0008",
      str(C.config.get("voice.asr.api_key"))[:12])

ws = _FakeWS()
asyncio.run(settings_router.h_save_settings(ws, {"voice": {"asr": {"reuse_embedding_key": False}}}))
check("保存 reuse_embedding_key=false 真的落库",
      C.config.get("voice.asr.reuse_embedding_key") is False,
      str(C.config.get("voice.asr.reuse_embedding_key")))

print("[asr_check 只做本地解析]")
import app.routers.usage as usage_router  # noqa: E402

C.config.update({"voice": {"engine": "siliconflow",
                           "asr": {"api_key": "", "reuse_embedding_key": False,
                                   "base_url": "https://api.siliconflow.cn/v1"}},
                 "models": {"embedding": {"provider": "siliconflow", "api_key": "sk-embedding-test-0009"}}})
ws2 = _FakeWS()
asyncio.run(usage_router.h_asr_check(ws2, {}))
msg = ws2.msgs[-1] if ws2.msgs else {}
check("asr_check 回 asr_check_result", msg.get("type") == "asr_check_result", str(msg.get("type")))
check("关掉复用 → ok=False 且 problems 指路填 Key",
      msg.get("payload", {}).get("ok") is False
      and any("没有可用的 Key" in p for p in msg.get("payload", {}).get("problems", [])),
      str(msg.get("payload", {}).get("problems")))
check("asr_check 回报 key_source=nokey 与 base_url",
      msg.get("payload", {}).get("key_source") == "nokey"
      and "siliconflow" in msg.get("payload", {}).get("base_url", ""),
      str(msg.get("payload"))[:120])

C.config.update({"voice": {"asr": {"reuse_embedding_key": True}}})
ws3 = _FakeWS()
asyncio.run(usage_router.h_asr_check(ws3, {}))
p3 = (ws3.msgs[-1] if ws3.msgs else {}).get("payload", {})
check("打开复用 → 检查通过（ok=True，无 problems）",
      p3.get("ok") is True and p3.get("problems") == [], str(p3.get("problems")))
check("通过时给一行人话（引擎 · Key 来源 · 模型）",
      "引擎" in (p3.get("text") or "") and "Key 来源" in (p3.get("text") or ""), p3.get("text"))

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
