"""设置脱敏与回写还原（纯函数）：_masked_settings / _restore_secrets。

运行：python tests/test_settings_mask.py
覆盖（对照 app/routers/settings.py 的 _SECRET_PATHS 四条路径）：
- _masked_settings：models.chat/memory/embedding 与 search.providers.bing_api 的
  api_key 有值 → 输出副本该字段为 "" 且 has_api_key=True；原 dict 不被修改（深拷贝）
- _restore_secrets：回写时 api_key 为空串 → 字段被摘除（不覆盖现有真实 key）；
  显式填新值 → 保留新值；快照附带的 DPAPI 告警标记回显 → 剥除（防落盘成垃圾）
- 无 key / 空 key：不误加 has_api_key
N3（2026-10-06）：_masked_settings 传 cfg（Config）→ 快照附 dpapi_decrypt_failed
布尔 + dpapi_broken_count 残留路径数；单参调用不含标记键（向后兼容）
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# import settings 路由会连带拉起 app.composition 完整装配，DATA_DIR 必须先行
# （同 test_phase0 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_cfg_")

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


from app.routers.settings import _masked_settings, _restore_secrets  # noqa: E402

# ---------- _masked_settings ----------
_SECRETS = {
    "models": {
        "chat": {"api_key": "sk-chat-1", "model": "chat-model"},
        "memory": {"api_key": "sk-mem-2"},
        "embedding": {"api_key": "sk-emb-3"},
    },
    "search": {"providers": {"bing_api": {"api_key": "sk-bing-4"}}},
}

out = _masked_settings(_SECRETS)
_chat = out["models"]["chat"]
check("chat key 脱敏为空串 + has_api_key",
      _chat.get("api_key") == "" and _chat.get("has_api_key") is True, str(_chat))
check("memory key 脱敏", out["models"]["memory"].get("api_key") == ""
      and out["models"]["memory"].get("has_api_key") is True)
check("embedding key 脱敏", out["models"]["embedding"].get("api_key") == ""
      and out["models"]["embedding"].get("has_api_key") is True)
_bing = out["search"]["providers"]["bing_api"]
check("bing key 脱敏", _bing.get("api_key") == "" and _bing.get("has_api_key") is True)
check("非密钥字段保留", _chat.get("model") == "chat-model")
check("原 dict 不被修改（深拷贝）",
      _SECRETS["models"]["chat"]["api_key"] == "sk-chat-1"
      and _SECRETS["models"]["memory"]["api_key"] == "sk-mem-2"
      and _SECRETS["models"]["embedding"]["api_key"] == "sk-emb-3"
      and _SECRETS["search"]["providers"]["bing_api"]["api_key"] == "sk-bing-4"
      and "has_api_key" not in _SECRETS["models"]["chat"])

empty = _masked_settings({"models": {"chat": {"api_key": "", "model": "x"}}})
check("空 key 不加 has_api_key",
      empty["models"]["chat"].get("api_key") == ""
      and "has_api_key" not in empty["models"]["chat"])
missing = _masked_settings({"models": {"chat": {"model": "x"}}})
check("缺 key 不加 has_api_key", "has_api_key" not in missing["models"]["chat"])

# ---------- _restore_secrets ----------
current = {"models": {"chat": {"api_key": "sk-real", "model": "old"}}}
payload = {"models": {"chat": {"api_key": "", "model": "new"}}}
restored = _restore_secrets(payload, current)
check("空串回写摘除 key 字段", "api_key" not in restored["models"]["chat"],
      str(restored["models"]["chat"]))
check("其他字段照常回写", restored["models"]["chat"]["model"] == "new")
check("入参 payload 不被修改", payload["models"]["chat"]["api_key"] == "")
check("current 不被修改", current["models"]["chat"]["api_key"] == "sk-real")

newp = {"models": {"chat": {"api_key": "sk-new-99"}}}
r2 = _restore_secrets(newp, current)
check("显式新 key 保留", r2["models"]["chat"]["api_key"] == "sk-new-99")

cur_bing = {"search": {"providers": {"bing_api": {"api_key": "sk-bing-real"}}}}
p_bing = {"search": {"providers": {"bing_api": {"api_key": ""}}}}
r3 = _restore_secrets(p_bing, cur_bing)
check("bing 空串回写摘除", "api_key" not in r3["search"]["providers"]["bing_api"])

# ---------- N3：settings 快照附 DPAPI 跨机告警标记 ----------
class _StubCfg:
    """最小 Config 替身：只暴露快照用到的 dpapi_broken_now（动态扫描）。"""
    def __init__(self, broken):
        self._broken = broken
    def dpapi_broken_now(self):
        return list(self._broken)

_alert = _masked_settings(_SECRETS, _StubCfg(["models.chat.api_key", "models.memory.api_key"]))
check("快照附 dpapi_decrypt_failed=True + 路径数 2",
      _alert.get("dpapi_decrypt_failed") is True
      and _alert.get("dpapi_broken_count") == 2,
      str({k: _alert.get(k) for k in ("dpapi_decrypt_failed", "dpapi_broken_count")}))
check("附标记不破坏脱敏口径（key 仍为空串 + has_api_key）",
      _alert["models"]["chat"]["api_key"] == ""
      and _alert["models"]["chat"]["has_api_key"] is True)
_ok = _masked_settings(_SECRETS, _StubCfg([]))
check("残留清零 → False + 0（重填后动态清零，横幅随之消失）",
      _ok.get("dpapi_decrypt_failed") is False and _ok.get("dpapi_broken_count") == 0)
check("单参调用不含标记键（向后兼容旧调用方）",
      "dpapi_decrypt_failed" not in out and "dpapi_broken_count" not in out)

# ---------- N3：_restore_secrets 剥回显标记（防 _deep_merge 写进 config.json） ----------
echo = {"dpapi_decrypt_failed": True, "dpapi_broken_count": 2,
        "models": {"chat": {"api_key": "sk-new"}}}
r4 = _restore_secrets(echo, current)
check("回显的告警标记被剥除",
      "dpapi_decrypt_failed" not in r4 and "dpapi_broken_count" not in r4, str(r4))
check("剥标记不影响正常回写", r4["models"]["chat"]["api_key"] == "sk-new")

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
