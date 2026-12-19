# -*- coding: utf-8 -*-
"""导入 API 配置：解析契约 + 两段式暂存/应用（2026-12-13 批C）。

运行：python tests/test_api_config_import.py
覆盖：
- 形状识别：整份 config / models 段 / 单模型 / 嵌套三槽 / 数组
- 空文本、超 256KB、畸形 JSON（错误不回带 key 明文）
- 脱敏：预览只回掩码，完整 key 不进 JSON；params 内密钥子键剔除
- URL 校验：ftp 跳过、公网 http 明文告警、内网 http 不告警
- provider 按 url 推断；数组混非 dict / 空对象跳过不炸
- WS 保存路径：h_save_settings 只动选中槽、回推脱敏、无 key 明文
- 两段式：apply 一次性取暂存；重复/过期 id 回 ok=False，不抛异常
"""
import asyncio
import copy
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# import settings 路由会连带拉起 app.composition 完整装配，DATA_DIR 必须先行
# （同 test_settings_mask 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_import_")

import api_config_import  # noqa: E402
from app.routers import settings  # noqa: E402
from app.routers.settings import _masked_settings  # noqa: E402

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


# ---------- 桩：内存假 Config + 记录发包的假 WS ----------
class _FakeConfig:
    def __init__(self, data):
        self.data = copy.deepcopy(data)

    def _merge(self, base, over):
        for k, v in over.items():
            if isinstance(base.get(k), dict) and isinstance(v, dict):
                self._merge(base[k], v)
            else:
                base[k] = v

    def update(self, new_data):
        self._merge(self.data, new_data)

    def save(self):
        pass

    def dpapi_broken_now(self):
        return []


class _FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


def _initial_config():
    return {"models": {
        "chat": {"provider": "deepseek", "model": "old-chat", "api_key": "sk-old-chat",
                 "url": "", "params": {}},
        "memory": {"provider": "deepseek", "model": "mem-model", "api_key": "sk-mem-real",
                   "url": "", "params": {"temperature": 0.0}},
        "embedding": {"provider": "keyword", "model": "", "api_key": "sk-emb-real", "url": ""},
    }}


def run_coro(coro):
    return asyncio.run(coro)


print("[1] 整份 config.json（persona/tts + models 三槽）")
cfg_text = json.dumps({
    "persona": {"name": "栗子"},
    "tts": {"online": {}},
    "models": {
        "chat": {"provider": "deepseek", "model": "c-model", "base_url": "https://api.deepseek.com/v1",
                 "api_key": "sk-chat-123456"},
        "memory": {"provider": "openai", "model": "m-model", "url": "https://api.openai.com/v1",
                   "api_key": "sk-mem-234567"},
        "embedding": {"provider": "siliconflow", "model": "e-model", "url": "https://api.siliconflow.cn/v1",
                      "api_key": "sk-emb-345678"},
    }}, ensure_ascii=False)
r = api_config_import.parse_api_config(cfg_text)
slots = [i["slot"] for i in r["items"]]
check("shape=config", r["ok"] and r["shape"] == "config", str(r.get("shape")))
check("3 条 item", len(r["items"]) == 3, str(len(r["items"])))
check("slot 正确（chat/memory/embedding）", slots == ["chat", "memory", "embedding"], str(slots))
check("带 import_id", bool(r.get("import_id")))

print("[2] 只有 models 段")
r = api_config_import.parse_api_config(json.dumps({
    "models": {"chat": {"provider": "deepseek", "model": "c", "base_url": "https://api.deepseek.com/v1",
                        "api_key": "sk-x"}}}, ensure_ascii=False))
check("shape=models", r["ok"] and r["shape"] == "models", str(r.get("shape")))
check("1 条 chat", len(r["items"]) == 1 and r["items"][0]["slot"] == "chat")

print("[3] 单模型对象")
r = api_config_import.parse_api_config(json.dumps({
    "provider": "openai", "base_url": "https://api.openai.com/v1", "api_key": "sk-single-987654",
    "model": "gpt-x", "params": {"temperature": 0.7, "api_key": "sk-should-strip-param"}},
    ensure_ascii=False))
check("shape=single", r["ok"] and r["shape"] == "single", str(r.get("shape")))
check("slot=None", r["items"][0]["slot"] is None)
check("params 保留非密钥键", r["items"][0]["params"] == {"temperature": 0.7}, str(r["items"][0]["params"]))
check("params 内密钥子键被剔除", "api_key" not in (r["items"][0]["params"] or {}))

print("[4] 嵌套三槽（无 models 包一层）")
r = api_config_import.parse_api_config(json.dumps({
    "chat": {"provider": "deepseek", "model": "c", "url": "https://d/v1", "api_key": "k1"},
    "memory": {"provider": "openai", "model": "m", "url": "https://o/v1", "api_key": "k2"},
    "embedding": {"provider": "siliconflow", "model": "e", "url": "https://s/v1", "api_key": "k3"},
}, ensure_ascii=False))
check("shape=nested", r["ok"] and r["shape"] == "nested", str(r.get("shape")))
check("3 条且 slot 齐全", [i["slot"] for i in r["items"]] == ["chat", "memory", "embedding"])

print("[5] 模型数组 3 条")
r = api_config_import.parse_api_config(json.dumps([
    {"provider": "openai", "model": "a", "url": "https://a/v1", "api_key": "ka"},
    {"provider": "deepseek", "model": "b", "url": "https://b/v1", "api_key": "kb"},
    {"provider": "glm", "model": "c", "url": "https://c/v1", "api_key": "kc"},
], ensure_ascii=False))
check("shape=array", r["ok"] and r["shape"] == "array", str(r.get("shape")))
check("3 条", len(r["items"]) == 3)
check("数组 slot 全 None", all(i["slot"] is None for i in r["items"]))

print("[6] 畸形 JSON：ok=False，error 含「JSON」且不带 key 明文")
bad = '{"provider": "openai", "api_key": "sk-leak-xyz-777", "model": '
r = api_config_import.parse_api_config(bad)
check("ok=False", r["ok"] is False)
check("error 含 JSON", "JSON" in r["error"], r["error"])
check("error 不含样例 key 明文", "sk-leak-xyz-777" not in r["error"], r["error"])

print("[7] 空文本 / 超 256KB")
r = api_config_import.parse_api_config("")
check("空文本拒绝", r["ok"] is False and "没有内容" in r["error"], r["error"])
r = api_config_import.parse_api_config("   ")
check("纯空白拒绝", r["ok"] is False and "没有内容" in r["error"])
r = api_config_import.parse_api_config("x" * 300_000)
check("超 256KB 拒绝", r["ok"] is False and "256 KB" in r["error"], r["error"])

print("[8] 脱敏：预览 JSON 不含完整 key，只有掩码；params 密钥剔除")
r = api_config_import.parse_api_config(json.dumps({
    "provider": "openai", "base_url": "https://api.openai.com/v1",
    "api_key": "sk-test-123456xyz", "model": "gpt-x",
    "params": {"api_key": "sk-leak-param-111", "temperature": 0.5}}, ensure_ascii=False))
preview_json = json.dumps(r, ensure_ascii=False)
check("预览不含完整 chat key", "sk-test-123456xyz" not in preview_json)
check("预览不含 params 泄漏 key", "sk-leak-param-111" not in preview_json)
check("has_key=True", r["items"][0]["has_key"] is True)
check("掩码前 3 后 4", r["items"][0]["key_mask"] == "sk-…6xyz", r["items"][0]["key_mask"])

print("[9] URL 校验")
r = api_config_import.parse_api_config(json.dumps([
    {"base_url": "ftp://example.com/x", "model": "m", "api_key": "k"},
    {"base_url": "http://api.example.com/v1", "model": "pub", "api_key": "k"},
    {"base_url": "http://192.168.1.9:8000/v1", "model": "lan", "api_key": "k"},
], ensure_ascii=False))
kept_urls = [i["url"] for i in r["items"]]
check("ftp 条目被跳过", "ftp://example.com/x" not in kept_urls)
check("ftp 跳过有 warning", any("不是 http/https" in w for w in r["warnings"]), str(r["warnings"]))
check("公网 http 保留并给明文告警",
      "http://api.example.com/v1" in kept_urls
      and any("api.example.com" in w and "http 明文" in w for w in r["warnings"]),
      str(r["warnings"]))
check("内网 http 不发明文告警",
      not any("192.168.1.9" in w for w in r["warnings"]), str(r["warnings"]))

print("[10] provider 按 url 推断 deepseek")
r = api_config_import.parse_api_config(json.dumps(
    {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"}, ensure_ascii=False))
check("推断为 deepseek", r["items"][0]["provider"] == "deepseek", r["items"][0]["provider"])
check("无 key 时 has_key=False", r["items"][0]["has_key"] is False)

print("[11] 数组混非 dict / 空对象：跳过 + warning，不炸")
r = api_config_import.parse_api_config(json.dumps([
    "not-a-dict",
    {},
    {"provider": "openai", "model": "ok-m", "url": "https://x.com/v1", "api_key": "sk-x"},
], ensure_ascii=False))
check("只保留 1 条有效", len(r["items"]) == 1 and r["items"][0]["model"] == "ok-m")
check("非 dict 跳过告警", any("第 1 项不是对象" in w for w in r["warnings"]), str(r["warnings"]))
check("空对象跳过告警", any("第 2 项没有模型名/密钥/地址" in w for w in r["warnings"]), str(r["warnings"]))

print("[12] WS 保存路径：h_save_settings 只动选中槽，回推脱敏无 key 明文")
fake = _FakeConfig(_initial_config())
orig_cfg, OrigInit = settings.C.config, settings.C.init_models
settings.C.config = fake
settings.C.init_models = lambda: None
try:
    ws = _FakeWS()
    run_coro(settings.h_save_settings(ws, {"models": {
        "chat": {"provider": "deepseek", "model": "new-chat", "api_key": "sk-test-123456",
                  "url": "https://api.deepseek.com/v1"}}}))
    chat = fake.data["models"]["chat"]
    check("chat 槽被更新", chat["model"] == "new-chat" and chat["api_key"] == "sk-test-123456")
    check("memory 原值不变", fake.data["models"]["memory"]["api_key"] == "sk-mem-real"
          and fake.data["models"]["memory"]["model"] == "mem-model")
    check("embedding 原值不变", fake.data["models"]["embedding"]["api_key"] == "sk-emb-real")
    masked = _masked_settings(fake.data, fake)
    check("脱敏后 chat key 为空串 + has_api_key",
          masked["models"]["chat"]["api_key"] == ""
          and masked["models"]["chat"]["has_api_key"] is True)
    sent_json = json.dumps(ws.sent, ensure_ascii=False)
    check("下发 JSON 无完整 key", "sk-test-123456" not in sent_json
          and "sk-mem-real" not in sent_json and "sk-emb-real" not in sent_json)
finally:
    settings.C.config, settings.C.init_models = orig_cfg, OrigInit

print("[13] 两段式 apply：正确 id + picks 落位；一次性；重复/过期 id 回 ok=False")
fake = _FakeConfig(_initial_config())
orig_cfg, OrigInit = settings.C.config, settings.C.init_models
settings.C.config = fake
settings.C.init_models = lambda: None
try:
    preview = api_config_import.parse_api_config(json.dumps({
        "models": {
            "chat": {"provider": "deepseek", "model": "apply-chat", "base_url": "https://d/v1",
                      "api_key": "sk-apply-chat-111"},
            "memory": {"provider": "openai", "model": "apply-mem", "url": "https://o/v1",
                       "api_key": "sk-apply-mem-222"},
        }}, ensure_ascii=False))
    import_id = preview["import_id"]
    chat_idx = next(i["index"] for i in preview["items"] if i["slot"] == "chat")
    mem_idx = next(i["index"] for i in preview["items"] if i["slot"] == "memory")

    ws = _FakeWS()
    run_coro(settings.h_import_api_apply(ws, {"import_id": import_id,
                                              "picks": {"chat": chat_idx, "memory": mem_idx}}))
    applied = next((m for m in ws.sent if m["type"] == "api_config_applied"), None)
    check("apply 回包 ok=True", applied is not None and applied["payload"]["ok"] is True,
          str(applied))
    check("应用槽位 chat/memory", applied and applied["payload"]["slots"] == ["chat", "memory"])
    check("chat 落位 provider/model/url/key",
          fake.data["models"]["chat"]["provider"] == "deepseek"
          and fake.data["models"]["chat"]["model"] == "apply-chat"
          and fake.data["models"]["chat"]["url"] == "https://d/v1"
          and fake.data["models"]["chat"]["api_key"] == "sk-apply-chat-111")
    check("memory 落位", fake.data["models"]["memory"]["model"] == "apply-mem"
          and fake.data["models"]["memory"]["api_key"] == "sk-apply-mem-222")
    check("embedding 未选槽原值不变", fake.data["models"]["embedding"]["api_key"] == "sk-emb-real")

    # 同一 id 第二次 → 一次性，ok=False
    ws2 = _FakeWS()
    run_coro(settings.h_import_api_apply(ws2, {"import_id": import_id, "picks": {"chat": chat_idx}}))
    again = next((m for m in ws2.sent if m["type"] == "api_config_applied"), None)
    check("重复 id → ok=False（一次性）", again is not None and again["payload"]["ok"] is False,
          str(again))

    # 不存在的 id → ok=False，可读，不抛异常
    ws3 = _FakeWS()
    run_coro(settings.h_import_api_apply(ws3, {"import_id": "no-such-id", "picks": {"chat": 0}}))
    bad = next((m for m in ws3.sent if m["type"] == "api_config_applied"), None)
    check("未知 id → ok=False 且 error 可读",
          bad is not None and bad["payload"]["ok"] is False and "重新粘贴" in bad["payload"]["error"],
          str(bad))
finally:
    settings.C.config, settings.C.init_models = orig_cfg, OrigInit

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
