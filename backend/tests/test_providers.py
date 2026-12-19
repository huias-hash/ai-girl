"""Claude / Gemini provider 单测（零出网）：注册、SSE 解析、system 去向、报错路径。

运行：python tests/test_providers.py
手法：替换各 provider 模块命名空间里的 get_client（provider 经 from-import 把
http_client.get_client 绑定进自己模块，需在 provider 模块上打补丁），换成
httpx.MockTransport 假客户端注入假 SSE 流；请求头/请求体在 handler 内捕获供断言。
覆盖：
- 注册表：claude/gemini 已注册、create_chat_model 可造实例、supports_tools=False
- Claude：x-api-key + anthropic-version 头、system 进 body["system"]、
  content_block_delta.text 聚合、message_start/message_delta 的 usage 记账、
  params.max_tokens 覆盖必填默认值
- Gemini：x-goog-api-key 头、url 内嵌模型名 + alt=sse、system 进 systemInstruction、
  parts[].text 聚合、usageMetadata 记账、params 进 generationConfig
- 错误路径：4xx 带错误体抛 ProviderHTTPError(RuntimeError 子族，.status) 不静默；
  缺 API Key 直接抛
- usage 并发隔离（批2 ContextVar）：同实例两次 complete 交错，各自入账不串
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_prov_")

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
from config import DEFAULT_CONFIG  # noqa: E402
import models.base as base_mod  # noqa: E402
import models.claude as claude_mod  # noqa: E402
import models.deepseek as deepseek_mod  # noqa: E402
import models.gemini as gemini_mod  # noqa: E402
from models.base import ProviderHTTPError  # noqa: E402
from models.factory import chat_registry, create_chat_model  # noqa: E402

MSGS = [
    {"role": "system", "content": "你是小樱"},
    {"role": "user", "content": "早上好"},
    {"role": "assistant", "content": "早呀"},
    {"role": "user", "content": "今天吃什么"},
]


def _sse(*frames: str):
    """把若干完整 SSE 帧文本转成异步字节流（httpx 流式响应用）。"""
    async def gen():
        for f in frames:
            yield f.encode("utf-8")
    return gen()


def _patch_get_client(mod, handler):
    """把 provider 模块里的 get_client 换成 MockTransport 假池（零出网）。"""
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    mod.get_client = lambda local=False, **kw: client


async def _collect(model, messages):
    """流完收集正文，并在同一调用上下文内回读 usage（批2 ContextVar 化后，
    usage 只在调用所在的 asyncio Task 上下文可见，出 Task 即不可见——
    对账口径与基类收口一致）。返回 (正文, usage)。"""
    chunks = []
    async for c in model._chat_stream(messages):
        chunks.append(c)
    return "".join(chunks), model.last_usage


# ---------- 注册与工厂 ----------
check("注册表含 claude/gemini", {"claude", "gemini"} <= set(chat_registry.keys()),
      str(chat_registry.keys()))
cm = create_chat_model({"provider": "claude", "model": "claude-sonnet-4-5", "api_key": "k"})
gm = create_chat_model({"provider": "gemini", "model": "gemini-2.5-flash", "api_key": "k"})
check("工厂造出 ClaudeModel", isinstance(cm, claude_mod.ClaudeModel)
      and cm.model_name == "claude-sonnet-4-5")
check("工厂造出 GeminiModel", isinstance(gm, gemini_mod.GeminiModel)
      and gm.model_name == "gemini-2.5-flash")
check("claude 默认端点", cm.url == "https://api.anthropic.com/v1/messages", cm.url)
check("gemini 默认端点内嵌模型名+alt=sse",
      gm.url == "https://generativelanguage.googleapis.com/v1beta/models"
                "/gemini-2.5-flash:streamGenerateContent?alt=sse", gm.url)
check("两 provider 均不支持 tools", cm.supports_tools is False and gm.supports_tools is False)
check("last_usage 初始为 None", cm.last_usage is None and gm.last_usage is None)

# ---------- config 占位条目 ----------
m = DEFAULT_CONFIG["models"]
check("DEFAULT_CONFIG 有 claude 占位",
      m["claude"]["provider"] == "claude" and m["claude"]["model"] == "claude-sonnet-4-5"
      and m["claude"]["api_key"] == "" and m["claude"]["params"] == {}, str(m.get("claude")))
check("DEFAULT_CONFIG 有 gemini 占位",
      m["gemini"]["provider"] == "gemini" and m["gemini"]["model"] == "gemini-2.5-flash",
      str(m.get("gemini")))

# ---------- Claude：SSE 解析 + system 去向 + 头/体 ----------
CLAUDE_FRAMES = (
    'event: message_start\ndata: {"type":"message_start","message":{"usage":'
    '{"input_tokens":120,"output_tokens":1,"cache_read_input_tokens":80,'
    '"cache_creation_input_tokens":10}}}\n\n',
    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"text_delta","text":"你好"}}\n\n',
    'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
    '"delta":{"type":"text_delta","text":"，世界"}}\n\n',
    'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},'
    '"usage":{"output_tokens":42}}\n\n',
    'event: message_stop\ndata: {"type":"message_stop"}\n\n',
)
_captured = {}


def claude_handler(request):
    _captured["url"] = str(request.url)
    _captured["headers"] = dict(request.headers)
    _captured["body"] = json.loads(request.content.decode("utf-8"))
    return httpx.Response(200, content=_sse(*CLAUDE_FRAMES),
                          headers={"content-type": "text/event-stream"})


_patch_get_client(claude_mod, claude_handler)
cc = claude_mod.ClaudeModel({"model": "claude-sonnet-4-5", "api_key": "sk-claude-test",
                             "params": {"max_tokens": 512, "temperature": 0.7}})
text, cc_usage = asyncio.run(_collect(cc, MSGS))
check("claude 正文聚合", text == "你好，世界", text)
check("claude usage 记账（message_start+message_delta）",
      cc_usage == {"prompt": 120, "completion": 42, "cache_hit": 80, "cache_miss": 10},
      str(cc_usage))
check("claude 认证头 x-api-key + anthropic-version",
      _captured["headers"].get("x-api-key") == "sk-claude-test"
      and _captured["headers"].get("anthropic-version") == "2023-06-01",
      str(_captured["headers"]))
_sys, _rest = cc._split_messages([
    {"role": "system", "content": "规则"},
    {"role": "user", "content": "协议启动"},
    {"role": "assistant", "content": "确认"},
    {"role": "assistant", "content": "她先说"},
    {"role": "user", "content": "你好"},
])
check("claude 连续同角色合并（Anthropic 交替约束：破限对/她的消息打头窗口防 400）",
      _sys == "规则" and [(m["role"], m["content"]) for m in _rest] ==
      [("user", "协议启动"), ("assistant", "确认\n她先说"), ("user", "你好")], str(_rest))
_gsys, _gcontents = gm._to_contents([
    {"role": "system", "content": "规则"},
    {"role": "user", "content": "协议启动"},
    {"role": "assistant", "content": "确认"},
    {"role": "assistant", "content": "她先说"},
    {"role": "user", "content": "你好"},
])
check("gemini 连续同角色合并（同 claude：破限对/assistant 行相邻落库防 400）",
      _gsys == "规则" and [(c["role"], c["parts"][0]["text"]) for c in _gcontents] ==
      [("user", "协议启动"), ("model", "确认\n她先说"), ("user", "你好")], str(_gcontents))
body = _captured["body"]
check("claude system 单独进 body.system", body.get("system") == "你是小樱", str(body.get("system")))
check("claude messages 不含 system 角色",
      all(m["role"] != "system" for m in body["messages"])
      and [m["role"] for m in body["messages"]] == ["user", "assistant", "user"],
      str([m["role"] for m in body["messages"]]))
check("claude user/assistant 直传", body["messages"][0]["content"] == "早上好"
      and body["messages"][1]["content"] == "早呀")
check("claude params 覆盖 max_tokens 且其余参数透传",
      body["max_tokens"] == 512 and body["temperature"] == 0.7, str(body.get("max_tokens")))
check("claude 请求模型名/端点正确", body["model"] == "claude-sonnet-4-5"
      and _captured["url"] == "https://api.anthropic.com/v1/messages"
      and body["stream"] is True)

# ---------- Gemini：SSE 解析 + systemInstruction 去向 + 头/体 ----------
GEMINI_FRAMES = (
    'data: {"candidates":[{"content":{"parts":[{"text":"早"},{"text":"安"}],"role":"model"},'
    '"index":0}],"usageMetadata":{"promptTokenCount":30,"candidatesTokenCount":18,'
    '"totalTokenCount":48},"modelVersion":"gemini-2.5-flash"}\n\n',
    'data: {"candidates":[{"content":{"parts":[{"text":"，世界"}],"role":"model"},'
    '"finishReason":"STOP","index":0}],'
    '"usageMetadata":{"promptTokenCount":30,"candidatesTokenCount":21,"totalTokenCount":51,'
    '"cachedContentTokenCount":12}}\n\n',
)
_gcaptured = {}


def gemini_handler(request):
    _gcaptured["url"] = str(request.url)
    _gcaptured["headers"] = dict(request.headers)
    _gcaptured["body"] = json.loads(request.content.decode("utf-8"))
    return httpx.Response(200, content=_sse(*GEMINI_FRAMES),
                          headers={"content-type": "text/event-stream"})


_patch_get_client(gemini_mod, gemini_handler)
gg = gemini_mod.GeminiModel({"model": "gemini-2.5-flash", "api_key": "sk-gemini-test",
                             "params": {"temperature": 0.3}})
text, gg_usage = asyncio.run(_collect(gg, MSGS))
check("gemini 正文聚合（parts 跨帧拼接）", text == "早安，世界", text)
check("gemini usage 记账（末帧 usageMetadata 为准）",
      gg_usage == {"prompt": 30, "completion": 21, "cache_hit": 12, "cache_miss": 0},
      str(gg_usage))
check("gemini 认证头 x-goog-api-key",
      _gcaptured["headers"].get("x-goog-api-key") == "sk-gemini-test", str(_gcaptured["headers"]))
gbody = _gcaptured["body"]
si = (gbody.get("systemInstruction") or {}).get("parts") or [{}]
check("gemini system 进 systemInstruction", si[0].get("text") == "你是小樱", str(gbody.get("systemInstruction")))
check("gemini contents 角色映射 user/model",
      [c["role"] for c in gbody["contents"]] == ["user", "model", "user"]
      and all("system" not in c["role"] for c in gbody["contents"]),
      str([c["role"] for c in gbody["contents"]]))
check("gemini 生成参数进 generationConfig",
      (gbody.get("generationConfig") or {}).get("temperature") == 0.3,
      str(gbody.get("generationConfig")))
check("gemini url 内嵌模型名且 alt=sse",
      "/v1beta/models/gemini-2.5-flash:streamGenerateContent" in _gcaptured["url"]
      and "alt=sse" in _gcaptured["url"], _gcaptured["url"])

# ---------- 错误路径：不静默 ----------
def err_claude_handler(request):
    return httpx.Response(401, content=b'{"type":"error","error":{"type":"authentication_error",'
                                       b'"message":"invalid x-api-key"}}')


_patch_get_client(claude_mod, err_claude_handler)
ce = claude_mod.ClaudeModel({"model": "claude-sonnet-4-5", "api_key": "bad"})
_ce_err = None
try:
    asyncio.run(_collect(ce, MSGS))
    check("claude 401 抛 RuntimeError", False, "未抛异常")
except RuntimeError as e:
    _ce_err = e
    check("claude 401 抛 RuntimeError", "HTTP 401" in str(e), str(e))
except Exception as e:  # noqa: BLE001
    check("claude 401 抛 RuntimeError", False, f"异常类型不对: {type(e).__name__}: {e}")
check("claude 401 为 ProviderHTTPError 且 .status=401（message 文本不变）",
      isinstance(_ce_err, ProviderHTTPError) and isinstance(_ce_err, RuntimeError)
      and _ce_err.status == 401, repr(_ce_err))


def err_gemini_handler(request):
    return httpx.Response(429, content=b'{"error":{"code":429,"message":"Resource exhausted"}}')


_patch_get_client(gemini_mod, err_gemini_handler)
ge = gemini_mod.GeminiModel({"model": "gemini-2.5-flash", "api_key": "bad"})
_ge_err = None
try:
    asyncio.run(_collect(ge, MSGS))
    check("gemini 429 抛 RuntimeError", False, "未抛异常")
except RuntimeError as e:
    _ge_err = e
    check("gemini 429 抛 RuntimeError", "HTTP 429" in str(e), str(e))
except Exception as e:  # noqa: BLE001
    check("gemini 429 抛 RuntimeError", False, f"异常类型不对: {type(e).__name__}: {e}")
check("gemini 429 为 ProviderHTTPError 且 .status=429（message 文本不变）",
      isinstance(_ge_err, ProviderHTTPError) and isinstance(_ge_err, RuntimeError)
      and _ge_err.status == 429, repr(_ge_err))

try:
    asyncio.run(_collect(claude_mod.ClaudeModel({"model": "m"}), MSGS))
    check("claude 缺 key 抛异常", False, "未抛异常")
except RuntimeError as e:
    check("claude 缺 key 抛异常", "API Key missing" in str(e), str(e))
try:
    asyncio.run(_collect(gemini_mod.GeminiModel({"model": "m"}), MSGS))
    check("gemini 缺 key 抛异常", False, "未抛异常")
except RuntimeError as e:
    check("gemini 缺 key 抛异常", "API Key missing" in str(e), str(e))

# ---------- settings：列表端点/请求头推导（导入连带装配，走临时 DATA_DIR） ----------
from app.routers.settings import _models_endpoint, _models_headers  # noqa: E402

check("claude 列表端点", _models_endpoint("claude", "") == "https://api.anthropic.com/v1/models",
      _models_endpoint("claude", ""))
check("gemini 列表端点",
      _models_endpoint("gemini", "") == "https://generativelanguage.googleapis.com/v1beta/models",
      _models_endpoint("gemini", ""))
check("claude 列表头 x-api-key", _models_headers("claude", "kk") == {"x-api-key": "kk"})
check("gemini 列表头 x-goog-api-key", _models_headers("gemini", "kk") == {"x-goog-api-key": "kk"})
check("旧 provider 仍 Bearer 头",
      _models_headers("deepseek", "kk") == {"Authorization": "Bearer kk"}
      and _models_headers("ollama", "kk") == {"Authorization": "Bearer kk"})
check("空 key 不出认证头", _models_headers("claude", "") == {})

# ---------- DeepSeek：stream_options 4xx 降级重试（P57，09-11） ----------
_ds_calls = {"n": 0, "bodies": []}


def _ds_handler(request):
    """兼容端点桩：带 stream_options 的请求一律 400，去掉后 200 但不给 usage 块。"""
    _ds_calls["n"] += 1
    body = json.loads(request.content.decode("utf-8"))
    _ds_calls["bodies"].append(body)
    if "stream_options" in body:
        return httpx.Response(
            400, content=b'{"error":{"message":"Unknown field: stream_options"}}',
            headers={"content-type": "application/json"})
    return httpx.Response(200, content=_sse(
        'data: {"choices":[{"delta":{"content":"降级"}}]}\n\n',
        'data: [DONE]\n\n',
    ), headers={"content-type": "text/event-stream"})


_patch_get_client(deepseek_mod, _ds_handler)
_dsm = deepseek_mod.DeepSeekModel({"model": "deepseek-chat", "api_key": "k"})
_ds_text, _ds_usage = asyncio.run(_collect(_dsm, [{"role": "user", "content": "hi"}]))
check("P57 stream_options 4xx → 去字段重试成功",
      _ds_text == "降级" and _ds_calls["n"] == 2,
      f"n={_ds_calls['n']} text={_ds_text!r}")
check("P57 重试请求体已无 stream_options",
      "stream_options" not in _ds_calls["bodies"][-1])
check("P57 降级调用无 usage 块 → last_usage 保持 None（入账走估算兜底）",
      _ds_usage is None, str(_ds_usage))

_ds_official_calls = {"n": 0}


def _ds_official_handler(request):
    """官方端点桩：认识 stream_options，一次成功并回 usage 块。"""
    _ds_official_calls["n"] += 1
    return httpx.Response(200, content=_sse(
        'data: {"choices":[{"delta":{"content":"正常"}}]}\n\n',
        'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":3,'
        '"prompt_cache_hit_tokens":4}}\n\n',
        'data: [DONE]\n\n',
    ), headers={"content-type": "text/event-stream"})


_patch_get_client(deepseek_mod, _ds_official_handler)
_ds_ok = deepseek_mod.DeepSeekModel({"model": "deepseek-chat", "api_key": "k"})
_, _ds_ok_usage = asyncio.run(_collect(_ds_ok, [{"role": "user", "content": "hi"}]))
check("P57 官方端点不受影响（带 stream_options 一次成功+usage 入账）",
      _ds_official_calls["n"] == 1 and _ds_ok_usage is not None
      and _ds_ok_usage.get("cache_hit") == 4,
      f"n={_ds_official_calls['n']} usage={_ds_ok_usage}")

# ---- P75 杂务槽 max_tokens 饿死思考模型：出厂默认 / 迁移洗除 / 撞上限告警 ----

import logging  # noqa: E402
from config import Config  # noqa: E402

check("P75 杂务槽出厂默认 max_tokens=4096（给思考模型留正文预算）",
      DEFAULT_CONFIG["models"]["memory"]["params"]["max_tokens"] == 4096)

_mig_path = os.path.join(tempfile.mkdtemp(prefix="aigirl_p75_"), "config.json")
with open(_mig_path, "w", encoding="utf-8") as _f:
    json.dump({"models": {"memory": {"params": {"temperature": 0.0, "max_tokens": 256}}}}, _f)
_mig = Config(_mig_path)
check("P75 旧出厂默认 256 残留迁移洗成新默认 4096",
      _mig.get("models.memory.params.max_tokens") == 4096)

_capm = deepseek_mod.DeepSeekModel(
    {"model": "deepseek-v4-flash", "api_key": "k", "params": {"max_tokens": 256}})
_records: list = []


class _Rec(logging.Handler):
    def emit(self, record):
        _records.append(record)


_h = _Rec()
_base_log = logging.getLogger("models.base")
_base_log.addHandler(_h)
try:
    _capm.last_usage = {"completion": 256}
    _capm._warn_capped_empty("", "事件摘要")
    check("P75 空输出且撞满上限 → 喊话（思考吃光预算）",
          any("max_tokens=256" in r.getMessage() for r in _records), str(_records))
    _records.clear()
    _capm._warn_capped_empty("有正文", "事件摘要")
    check("P75 有正文不喊话", not _records)
    _capm.last_usage = {"completion": 100}
    _capm._warn_capped_empty("", "事件摘要")
    check("P75 未撞满上限不喊话", not _records)
finally:
    _base_log.removeHandler(_h)

# ---------- P1-5 stream_options 脆弱：400 即去参重试一次（不限子串） ----------
# 旧逻辑仅 detail 含 "stream_options" 才重试；无字段名的通用 400（如网关 "Invalid
# request"）直接抛，聊天链路锁死。修后任何 400 都去参重试一次。
_ds_noname_calls = {"n": 0, "bodies": []}


def _ds_noname_handler(request):
    _ds_noname_calls["n"] += 1
    body = json.loads(request.content.decode("utf-8"))
    _ds_noname_calls["bodies"].append(body)
    if "stream_options" in body:
        return httpx.Response(
            400, content=b'{"error":{"message":"Invalid request"}}',
            headers={"content-type": "application/json"})
    return httpx.Response(200, content=_sse(
        'data: {"choices":[{"delta":{"content":"无名重试成功"}}]}\n\n',
        'data: [DONE]\n\n',
    ), headers={"content-type": "text/event-stream"})


_patch_get_client(deepseek_mod, _ds_noname_handler)
_dsm_noname = deepseek_mod.DeepSeekModel({"model": "deepseek-chat", "api_key": "k"})
_ds_noname_text, _ = asyncio.run(_collect(_dsm_noname, [{"role": "user", "content": "hi"}]))
check("P1-5 无字段名 400 → 去参重试成功",
      _ds_noname_text == "无名重试成功" and _ds_noname_calls["n"] == 2,
      f"n={_ds_noname_calls['n']} text={_ds_noname_text!r}")
check("P1-5 重试请求体已无 stream_options",
      "stream_options" not in _ds_noname_calls["bodies"][-1])

# ---------- 批2：deepseek 4xx（非 400 可重试态）→ ProviderHTTPError ----------
_ds_401_calls = {"n": 0}


def _ds_401_handler(request):
    _ds_401_calls["n"] += 1
    return httpx.Response(401, content=b'{"error":{"message":"Authentication Fails"}}')


_patch_get_client(deepseek_mod, _ds_401_handler)
_dse = deepseek_mod.DeepSeekModel({"model": "deepseek-chat", "api_key": "bad"})
_dse_err = None
try:
    asyncio.run(_collect(_dse, [{"role": "user", "content": "hi"}]))
    check("deepseek 401 抛 RuntimeError", False, "未抛异常")
except RuntimeError as e:
    _dse_err = e
    check("deepseek 401 抛 RuntimeError", "HTTP 401" in str(e), str(e))
except Exception as e:  # noqa: BLE001
    check("deepseek 401 抛 RuntimeError", False, f"异常类型不对: {type(e).__name__}: {e}")
check("deepseek 401 为 ProviderHTTPError 且 .status=401（401 不触发去参重试）",
      isinstance(_dse_err, ProviderHTTPError) and _dse_err.status == 401
      and _ds_401_calls["n"] == 1, f"{_dse_err!r} n={_ds_401_calls['n']}")

# ---------- P1-3 DPAPI 跨机：伪造 dpapi:xxx 不丢失 ----------
_dpapi_dir = tempfile.mkdtemp(prefix="aigirl_dpapi_")
_dpapi_path = os.path.join(_dpapi_dir, "config.json")
with open(_dpapi_path, "w", encoding="utf-8") as _f:
    json.dump({"models": {"chat": {"api_key": "dpapi:xxx"}}}, _f)
_dpapi_cfg = Config(_dpapi_path)
check("P1-3 伪造 dpapi 串保留不丢失（不写空覆盖）",
      _dpapi_cfg.get("models.chat.api_key") == "dpapi:xxx",
      str(_dpapi_cfg.get("models.chat.api_key")))
check("P1-3 跨机告警标记置位",
      bool(getattr(_dpapi_cfg, "dpapi_decrypt_failed", False)),
      str(getattr(_dpapi_cfg, "dpapi_decrypt_failed", None)))
check("P1-3 备份 .prev 落盘",
      os.path.exists(_dpapi_path + ".prev"),
      _dpapi_path + ".prev")
_dpapi_cfg.save()
with open(_dpapi_path, "r", encoding="utf-8") as _f:
    _saved = json.load(_f)
_saved_key = ((_saved.get("models") or {}).get("chat") or {}).get("api_key")
check("P1-3 save() 不拿空覆盖原串",
      _saved_key == "dpapi:xxx", str(_saved_key))
# N3（2026-10-06）：动态扫描 dpapi_broken_now（settings 快照的跨机告警标记数据源）
# memory 继承 chat 的残串（__init__ 的 _merge_placeholder_model 复写），故初载两条
check("N3 初载残留路径动态可见（chat + memory 继承）",
      _dpapi_cfg.dpapi_broken_now() == ["models.chat.api_key", "models.memory.api_key"],
      str(_dpapi_cfg.dpapi_broken_now()))
_dpapi_cfg.update({"models": {"chat": {"api_key": "sk-refilled"}}})
check("N3 重填 chat 后残剩 memory 一条（动态反映现状，横幅不误消失）",
      _dpapi_cfg.dpapi_broken_now() == ["models.memory.api_key"],
      str(_dpapi_cfg.dpapi_broken_now()))
_dpapi_cfg.update({"models": {"memory": {"api_key": "sk-refilled-mem"}}})
check("N3 全部重填后动态清零（前端横幅随之消失，无需重启）",
      _dpapi_cfg.dpapi_broken_now() == [],
      str(_dpapi_cfg.dpapi_broken_now()))
check("N3 load 置位的属性仍为 True（证明必须动态扫描而非读属性，否则重填后横幅误报）",
      _dpapi_cfg.dpapi_decrypt_failed is True,
      str(_dpapi_cfg.dpapi_decrypt_failed))

# ---------- 批2：usage 并发隔离（ContextVar）——同实例两次 complete 交错不串 ----------
_conc_calls = {"n": 0}


def _conc_handler(request):
    """按请求标记回不同官方用量；流中途 sleep 强制两个调用真实交错
    （旧实例属性实现在此互相覆盖 → 记账张冠李戴，本段测试即回归锚）。"""
    _conc_calls["n"] += 1
    body = json.loads(request.content.decode("utf-8"))
    tag = body["messages"][-1]["content"]  # "并发A" / "并发B"
    usage = ({"prompt_tokens": 101, "completion_tokens": 13} if tag.endswith("A")
             else {"prompt_tokens": 202, "completion_tokens": 24})

    async def stream():
        yield f'data: {json.dumps({"choices": [{"delta": {"content": tag}}]}, ensure_ascii=False)}\n\n'.encode("utf-8")
        await asyncio.sleep(0.01)  # 交错点：让另一个 complete 的流先走
        yield f'data: {json.dumps({"choices": [], "usage": usage}, ensure_ascii=False)}\n\n'.encode("utf-8")
        yield b"data: [DONE]\n\n"

    return httpx.Response(200, content=stream(),
                          headers={"content-type": "text/event-stream"})


_patch_get_client(deepseek_mod, _conc_handler)
_cm = deepseek_mod.DeepSeekModel({"model": "deepseek-chat", "api_key": "k"})
_seen = []


def _conc_listener(model, usage, messages, reply, purpose):
    _seen.append((messages[-1]["content"], dict(usage or {})))


_listeners_before = list(base_mod._usage_listeners)
base_mod.add_usage_listener(_conc_listener)
try:
    async def _two_concurrent():
        return await asyncio.gather(
            _cm.complete([{"role": "user", "content": "并发A"}], purpose="并发测试A"),
            _cm.complete([{"role": "user", "content": "并发B"}], purpose="并发测试B"),
        )
    _replies = asyncio.run(_two_concurrent())
finally:
    base_mod._usage_listeners.remove(_conc_listener)

check("并发两次 complete 各自拿到自己的正文",
      sorted(_replies) == ["并发A", "并发B"], str(_replies))
_by_tag = dict(_seen)
check("并发 usage 不串：A 入账 A 的官方用量",
      _by_tag.get("并发A") == {"prompt": 101, "completion": 13,
                               "cache_hit": 0, "cache_miss": 0}, str(_seen))
check("并发 usage 不串：B 入账 B 的官方用量",
      _by_tag.get("并发B") == {"prompt": 202, "completion": 24,
                               "cache_hit": 0, "cache_miss": 0}, str(_seen))
check("并发调用快照各留各的 usage（面板 history 对账不张冠李戴）",
      sorted((e["messages"][-1]["content"], (e.get("usage") or {}).get("prompt"))
             for e in list(_cm.history) if e["purpose"].startswith("并发测试"))
      == [("并发A", 101), ("并发B", 202)],
      str([(e["purpose"], e.get("usage")) for e in _cm.history]))
check("并发用后监听者表复原", base_mod._usage_listeners == _listeners_before,
      str(base_mod._usage_listeners))

# ---------- 批3：聊天主链连接期重试（app/chat_pipeline._consume_with_retry） ----------
# 手法：假模型按剧本抛连接期错（首 chunk 前）/半截流（首 chunk 后），直接驱动
# handle_chat 同款消费包装；delays 全 0 避免真实退避等待。零出网。
from app.chat_pipeline import _consume_with_retry, _prechunk_retryable  # noqa: E402

check("DEFAULT_CONFIG：models.chat.retry_attempts=2（总尝试=1+2）",
      DEFAULT_CONFIG["models"]["chat"]["retry_attempts"] == 2)
_ZERO_DELAYS = [0.0, 0.0]


class _FlakyStream:
    """首调连接期抛 first_error、次调正常出流的假模型（chat_stream 形态同主链）。"""

    def __init__(self, first_error):
        self.first_error = first_error
        self.calls = 0

    async def chat_stream(self, messages, **kw):
        self.calls += 1
        if self.calls == 1:
            raise self.first_error
        for c in ("你", "好"):
            yield c


class _AlwaysFailStream:
    def __init__(self, err):
        self.err = err
        self.calls = 0

    async def chat_stream(self, messages, **kw):
        self.calls += 1
        raise self.err
        yield  # noqa: 不可达——使本函数成为 async generator（首 anext 即抛，同真流形态）


_m429 = _FlakyStream(ProviderHTTPError(429, "HTTP 429: rate limited"))
_got: list = []
asyncio.run(_consume_with_retry(lambda: _m429.chat_stream(MSGS), _got.append,
                                3, _ZERO_DELAYS))
check("连接期 429：恰一次重试后拿到完整流", "".join(_got) == "你好", str(_got))
check("连接期 429：总调用 2 次（1+1 重试）", _m429.calls == 2, str(_m429.calls))

_mnet = _FlakyStream(ConnectionError("connection reset"))
_got2: list = []
asyncio.run(_consume_with_retry(lambda: _mnet.chat_stream(MSGS), _got2.append,
                                3, _ZERO_DELAYS))
check("连接期网络错（ConnectionError）：退避重发后成功且恰一次重试",
      "".join(_got2) == "你好" and _mnet.calls == 2, f"{_got2} calls={_mnet.calls}")


class _HalfStream:
    """首 chunk 后才炸的半截流：绝不重发。"""

    def __init__(self):
        self.calls = 0

    async def chat_stream(self, messages, **kw):
        self.calls += 1
        yield "半"
        raise ProviderHTTPError(500, "HTTP 500: boom after first chunk")


_mh = _HalfStream()
_got3: list = []
try:
    asyncio.run(_consume_with_retry(lambda: _mh.chat_stream(MSGS), _got3.append,
                                    3, _ZERO_DELAYS))
    check("半截流失败上抛", False, "未抛异常")
except ProviderHTTPError as _he:
    check("半截流失败上抛", _he.status == 500, repr(_he))
check("半截流：绝不重试（调用恰 1 次）", _mh.calls == 1, str(_mh.calls))
check("半截流：已产出 chunk 不丢（走既有失败路径收尾）", _got3 == ["半"], str(_got3))

_m401 = _AlwaysFailStream(ProviderHTTPError(401, "HTTP 401: bad key"))
try:
    asyncio.run(_consume_with_retry(lambda: _m401.chat_stream(MSGS), lambda c: None,
                                    3, _ZERO_DELAYS))
    check("401 连接期失败不重试直接上抛", False, "未抛异常")
except ProviderHTTPError:
    check("401 连接期失败不重试直接上抛", True)
check("401：调用恰 1 次", _m401.calls == 1, str(_m401.calls))

_m503 = _AlwaysFailStream(ProviderHTTPError(503, "HTTP 503: unavailable"))
try:
    asyncio.run(_consume_with_retry(lambda: _m503.chat_stream(MSGS), lambda c: None,
                                    3, _ZERO_DELAYS))
    check("503 重试耗尽后上抛", False, "未抛异常")
except ProviderHTTPError:
    check("503 重试耗尽后上抛", True)
check("503：总尝试 = 1+retry_attempts(2) = 3", _m503.calls == 3, str(_m503.calls))

check("可重试判定：429/5xx/传输型（Timeout/ConnectionError/OSError/TransportError）",
      _prechunk_retryable(ProviderHTTPError(429, "x"))
      and _prechunk_retryable(ProviderHTTPError(500, "x"))
      and _prechunk_retryable(ConnectionError("x"))
      and _prechunk_retryable(TimeoutError("x"))
      and _prechunk_retryable(httpx.TransportError("x")))
check("不可重试判定：其余 4xx 与普通异常（含服务端明确应答的 HTTPStatusError 不在列）",
      not _prechunk_retryable(ProviderHTTPError(401, "x"))
      and not _prechunk_retryable(ProviderHTTPError(403, "x"))
      and not _prechunk_retryable(ValueError("x")))

# ---- http_client 分槽池口径（10-01 SSL 批：API 池默认直连绕开 Clash MITM；
# 10-11 分卡代理：chat/memory/embedding 各一池，各卡开关独立）----
from models import http_client as _hc


async def _reset_pools():
    await _hc.reset_api_pool()
    _hc._web = None
    _hc._local = None   # 还原空池默认态，不污染其他测试

_hc.configure(chat=True, memory=False, embedding=True)
_api_chat = _hc.get_client(local=False, slot="chat")
_api_mem = _hc.get_client(local=False, slot="memory")
_api_emb = _hc.get_client(local=False, slot="embedding")
_web_c = _hc.get_client(local=False, web=True)
_loc_c = _hc.get_client(local=True)
check("chat 槽开代理（configure chat=True）", _api_chat.trust_env is True)
check("memory 槽默认直连（configure memory=False）", _api_mem.trust_env is False)
check("embedding 槽开代理（configure embedding=True）", _api_emb.trust_env is True)
check("web 池恒走系统代理（搜索抓取 ddg/wikipedia 需代理）", _web_c.trust_env is True)
check("local 池绝不走代理", _loc_c.trust_env is False)
check("三槽是独立池（各卡开关互不串扰）",
      _api_chat is not _api_mem and _api_mem is not _api_emb and _api_chat is not _api_emb)
check("未知 slot 回落 chat 池", _hc.get_client(local=False, slot="nope") is _api_chat)
check("api_trust_env 按槽取口径（embedding 同步客户端用）",
      _hc.api_trust_env("chat") is True and _hc.api_trust_env("memory") is False
      and _hc.api_trust_env("embedding") is True)
asyncio.run(_reset_pools())   # 清池重建，验证默认口径
_hc.configure(chat=False, memory=False, embedding=False)
check("api 池默认直连（默认 False=修复开箱即用）",
      _hc.get_client(local=False, slot="chat").trust_env is False)
check("老单键兼容：configure(api_via_system_proxy=True) 三槽全开",
      (_hc.configure(api_via_system_proxy=True),
       _hc.get_client(local=False, slot="memory").trust_env is True)[1])
_hc.configure(api_via_system_proxy=False)
asyncio.run(_reset_pools())

print(f"===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
