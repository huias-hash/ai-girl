"""生成参数防复发单测（零出网）：max_tokens 越界归一 + 400 自愈 + 人话报错。

背景（2026-12-12 线上故障）：用户把 `models.chat.params.max_tokens` 填 999999 当"不限"，
commandcode 的 `minimax/minimax-m4` 直接回 400 `{"error":{"message":"The provider
rejected this request.","type":"invalid_request_error"}}`；同一请求改 4096/8192 全 200。
坏在**参数**，与网络/密钥/上下文长度无关。

本测试覆盖四层防线：
1. `presets.sanitize_params`：> 32768 → 8192（带告警）、< 256 → 256、0/空/null → 摘键（自动）、
   temperature/top_p/frequency_penalty/presence_penalty 超范围钳制、非数字清除、未知键保留。
2. `Config` 加载期归一：config.json 里存着 999999 → 加载后内存即 8192（旧文件不会继续炸）。
3. 模型构造期兜底：`BaseChatModel` 就地钳制传入的 params（覆盖 claude/gemini 这类必填 max_tokens 的 provider）。
4. `DeepSeekModel` 400 自愈：400 且 max_tokens 超限 → 去掉该字段重试一次成功；
   两次 400 → 抛 ProviderHTTPError，文案含"最大输出"/"建议改回 8192"人话。
   另测 WS 处理入口：save_preset_params / save_settings 落库前归一并在回执里带 warnings。

运行：python tests/test_param_guard.py（系统 Python310；.venv 的 python 被杀软拦写盘）
"""
import asyncio
import json
import logging
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_pguard_")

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


import httpx  # noqa: E402

import presets  # noqa: E402
from config import Config, DEFAULT_CONFIG  # noqa: E402
import models.deepseek as deepseek_mod  # noqa: E402
from models.base import ProviderHTTPError  # noqa: E402

# ---------- 1. sanitize_params ----------
print("\n[1] presets.sanitize_params")
clean, warns = presets.sanitize_params({"max_tokens": 999999, "temperature": 1.0})
check("999999 → 8192", clean.get("max_tokens") == presets.MAX_TOKENS_SAFE, str(clean))
check("超限有告警且点名数值与建议值",
      any("999999" in w and "8192" in w for w in warns), str(warns))
check("未越界的键原样保留", clean.get("temperature") == 1.0)

clean, warns = presets.sanitize_params({"max_tokens": 30000})
check("30000（≤32768）原样保留", clean.get("max_tokens") == 30000 and not warns, str(clean))

clean, warns = presets.sanitize_params({"max_tokens": 100})
check("100（<256）抬到 256 并告警",
      clean.get("max_tokens") == 256 and warns, f"{clean} {warns}")

for auto in (None, "", 0, -1):
    clean, warns = presets.sanitize_params({"max_tokens": auto, "temperature": 0.7})
    check(f"max_tokens={auto!r} = 自动（摘键、不残留 0/None）",
          "max_tokens" not in clean and clean.get("temperature") == 0.7 and not warns,
          f"{clean} {warns}")

clean, warns = presets.sanitize_params({"max_tokens": "abc"})
check("非数字 max_tokens → 摘键 + 告警", "max_tokens" not in clean and warns, f"{clean} {warns}")

clean, warns = presets.sanitize_params(
    {"temperature": 9, "top_p": -1, "frequency_penalty": 5, "presence_penalty": -3})
check("temperature/top_p/penalty 全钳制",
      clean["temperature"] == 2.0 and clean["top_p"] == 0.0
      and clean["frequency_penalty"] == 2.0 and clean["presence_penalty"] == 0.0, str(clean))
check("每个越界键都有一条告警（不静默）", len(warns) == 4, str(warns))

clean, warns = presets.sanitize_params({"max_tokens": 4096, "seed": 42, "custom_vendor_flag": True})
check("不认识的自定义键不被删", clean.get("seed") == 42 and clean.get("custom_vendor_flag") is True,
      str(clean))
check("非 dict 入参安全返回", presets.sanitize_params(None) == ({}, []))

# ---------- 2. Config 加载期归一 ----------
print("\n[2] Config 加载期归一")
_tmp = tempfile.mkdtemp(prefix="aigirl_pguard_cfg_")
_cfg_path = os.path.join(_tmp, "config.json")
with open(_cfg_path, "w", encoding="utf-8") as f:
    json.dump({"models": {"chat": {"params": {"temperature": 1.0, "max_tokens": 999999}},
                          "memory": {"params": {"max_tokens": 9999999}}}}, f)
_cfg = Config(_cfg_path)
check("chat max_tokens 999999 → 加载后 8192",
      _cfg.get("models.chat.params.max_tokens") == 8192,
      str(_cfg.get("models.chat.params")))
check("memory max_tokens 越界同样归一",
      _cfg.get("models.memory.params.max_tokens") == 8192,
      str(_cfg.get("models.memory.params")))

_cfg2_path = os.path.join(_tmp, "config_ok.json")
with open(_cfg2_path, "w", encoding="utf-8") as f:
    json.dump({"models": {"chat": {"params": {"max_tokens": 4096}}}}, f)
_cfg2 = Config(_cfg2_path)
check("合法值 4096 不被改动", _cfg2.get("models.chat.params.max_tokens") == 4096)

# ---------- 3. 模型构造期兜底 ----------
print("\n[3] 模型构造期兜底")
_cfg_in = {"model": "m", "api_key": "k", "params": {"max_tokens": 999999}}
_dsm_bad = deepseek_mod.DeepSeekModel(_cfg_in)
check("DeepSeekModel 收到 999999 → self.params 变 8192",
      _dsm_bad.params.get("max_tokens") == 8192, str(_dsm_bad.params))
_cfg_auto = {"model": "m", "api_key": "k", "params": {"max_tokens": 0, "temperature": 0.5}}
_dsm_auto = deepseek_mod.DeepSeekModel(_cfg_auto)
check("max_tokens=0 → 请求体不带该字段（自动）",
      "max_tokens" not in _dsm_auto.params and _dsm_auto.params.get("temperature") == 0.5,
      str(_dsm_auto.params))

# ---------- 4. DeepSeek 400 自愈（mock transport，零出网） ----------
print("\n[4] DeepSeek 400 自愈")


def _sse(*frames: str):
    async def gen():
        for fr in frames:
            yield fr.encode("utf-8")
    return gen()


def _patch_get_client(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    deepseek_mod.get_client = lambda local=False, **kw: client


async def _collect(model, messages):
    out = []
    async for c in model._chat_stream(messages):
        out.append(c)
    return "".join(out)


_calls = {"n": 0, "bodies": []}


def _reject_oversized(request):
    """模拟 commandcode/minimax：max_tokens>32768 直接 400，其余 200。"""
    _calls["n"] += 1
    body = json.loads(request.content.decode("utf-8"))
    _calls["bodies"].append(body)
    if (body.get("max_tokens") or 0) > 32768:
        return httpx.Response(400, content=b'{"error":{"message":"The provider rejected '
                                           b'this request.","type":"invalid_request_error"}}',
                              headers={"content-type": "application/json"})
    return httpx.Response(200, content=_sse(
        'data: {"choices":[{"delta":{"content":"好了"}}]}\n\n',
        'data: [DONE]\n\n'), headers={"content-type": "text/event-stream"})


_patch_get_client(_reject_oversized)
# 注意：构造期兜底会把 999999 压成 8192，这里直接改实例 params 模拟"绕过兜底"的极端路径
_m = deepseek_mod.DeepSeekModel({"model": "minimax/minimax-m4", "api_key": "k"})
_m.params = {"max_tokens": 999999}
_text = asyncio.run(_collect(_m, [{"role": "user", "content": "hi"}]))
check("400(超限) → 去 max_tokens 重试成功", _text == "好了", f"n={_calls['n']} text={_text!r}")
check("重试请求体已无 max_tokens", "max_tokens" not in _calls["bodies"][-1],
      str(_calls["bodies"][-1]))
# 默认请求带 stream_options，第一步先被既有机制摘掉（这是 P57 的旧行为，本批不改），
# 第二次仍 400 才轮到 max_tokens；断言顺序而不是总数，避免与旧逻辑耦合
check("先走 stream_options 重试、再去 max_tokens（各一次）",
      "stream_options" in _calls["bodies"][0]
      and "stream_options" not in _calls["bodies"][1]
      and "max_tokens" in _calls["bodies"][1],
      str([sorted(b.keys()) for b in _calls["bodies"]]))

_all400 = {"n": 0}


def _always400(request):
    _all400["n"] += 1
    return httpx.Response(400, content=b'{"error":{"message":"The provider rejected '
                                       b'this request.","type":"invalid_request_error"}}',
                          headers={"content-type": "application/json"})


_patch_get_client(_always400)
_m2 = deepseek_mod.DeepSeekModel({"model": "minimax/minimax-m4", "api_key": "k"})
_m2.params = {"max_tokens": 999999}
_err = None
try:
    asyncio.run(_collect(_m2, [{"role": "user", "content": "hi"}]))
except Exception as e:  # noqa: BLE001
    _err = e
check("两次 400 → 抛 ProviderHTTPError(400)", isinstance(_err, ProviderHTTPError)
      and getattr(_err, "status", None) == 400, repr(_err))
_msg = str(_err or "")
check("报错文案点出 max_tokens 与建议值（人话）",
      "最大输出" in _msg and "8192" in _msg, _msg)
check("重试后仍未成功时提示'已去掉该字段重试仍被拒'",
      "已自动去掉该字段重试仍被服务方拒绝" in _msg, _msg)
check("max_tokens 只被摘掉一次（第 3 次请求起不再带该字段）",
      _all400["n"] == 3, f"n={_all400['n']}")  # 1 原始 + 1 stream_options + 1 去 max_tokens

# 非 max_tokens 的 400（不带该字段）不该被"顺手"重试两次
_plain = {"n": 0}


def _plain400(request):
    _plain["n"] += 1
    return httpx.Response(400, content=b'{"error":{"message":"bad temperature"}}',
                          headers={"content-type": "application/json"})


_patch_get_client(_plain400)
_m3 = deepseek_mod.DeepSeekModel({"model": "m", "api_key": "k"})
_m3.params = {"max_tokens": 1024}
_plain["bodies"] = []
_orig_plain = _plain400


def _plain400_tracked(request):
    _plain["bodies"].append(json.loads(request.content.decode("utf-8")))
    return _orig_plain(request)


_patch_get_client(_plain400_tracked)
_err3 = None
try:
    asyncio.run(_collect(_m3, [{"role": "user", "content": "hi"}]))
except Exception as e:  # noqa: BLE001
    _err3 = e
check("无 max_tokens 线索的 400 不触发该重试（max_tokens 全程保留）",
      isinstance(_err3, ProviderHTTPError)
      and all("max_tokens" in b for b in _plain["bodies"]),
      f"n={_plain['n']} bodies={[sorted(b) for b in _plain['bodies']]}")

# ---------- 5. WS 落库前校验（save_settings / save_preset_params） ----------
print("\n[5] WS 落库前校验")
from app.routers import settings as settings_router  # noqa: E402  （连带装配，DATA_DIR 已先设）
import app.composition as C  # noqa: E402


class _FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


_ws = _FakeWS()
asyncio.run(settings_router.h_save_preset_params(
    _ws, {"params": {"temperature": 0.9, "max_tokens": 999999}}))
_saved = C.config.get("models.chat.params") or {}
_reply = next((m["payload"] for m in _ws.sent if m.get("type") == "preset_params_saved"), {})
check("save_preset_params：落库值被归一为 8192", _saved.get("max_tokens") == 8192, str(_saved))
check("save_preset_params：回执带 warnings（不静默）",
      bool(_reply.get("warnings")) and any("8192" in w for w in _reply["warnings"]), str(_reply))

_ws2 = _FakeWS()
asyncio.run(settings_router.h_save_settings(
    _ws2, {"models": {"chat": {"params": {"max_tokens": 123456}}}}))
_saved2 = C.config.get("models.chat.params") or {}
_reply2 = next((m["payload"] for m in _ws2.sent if m.get("type") == "settings_saved"), {})
check("save_settings：models.chat.params 归一", _saved2.get("max_tokens") == 8192, str(_saved2))
check("save_settings：settings_saved 带 warnings", bool(_reply2.get("warnings")), str(_reply2))

_ws3 = _FakeWS()
asyncio.run(settings_router.h_save_settings(
    _ws3, {"models": {"chat": {"params": {"max_tokens": None}}}}))
_saved3 = C.config.get("models.chat.params") or {}
check("save_settings：null = 自动（键被摘掉）",
      "max_tokens" not in _saved3, str(_saved3))

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
