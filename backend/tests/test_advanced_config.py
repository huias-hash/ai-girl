"""高级配置单键通道（2026-10-17）：save_config_key 校验链 / 落盘 / 快照回推。

运行：python tests/test_advanced_config.py
覆盖（对照 app/routers/settings.py「高级配置面板」节头注）：
- 正常写：int/float/bool/str/list/深层叶子各类型经 ws 派发写内存 + 落盘；
  响应回显归一值；成功后回推脱敏 settings 快照（含 DPAPI 标记 = 确为脱敏版）
- 类型强校验：int 拒 "abc"/5.5、5.0 归一 int；bool 拒 "true"/1；float 收 int；
  str 拒数字/超长；list 拒标量；dict 拒整节替换
- 拒收：models/network/preset/character/version 根、system.start_with_windows、
  任意 api_key 路径、未知键、空/坏路径——不动配置（内存与落盘都不变）、
  不回推快照，失败响应必带 message（面板 toast 文案）
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_advcfg_")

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


import main  # noqa: E402
from app.routers.settings import h_save_config_key  # noqa: E402
from app.ws import HANDLERS  # noqa: E402


class _WS:
    """最小 ws 替身：收集 send_json 的消息。"""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


def call(path, value):
    ws = _WS()
    asyncio.run(h_save_config_key(ws, {"path": path, "value": value}))
    return ws.sent


def pick(msgs, mtype):
    return next((m["payload"] for m in msgs if m.get("type") == mtype), None)


def file_get(*segs):
    with open(main.config.path, encoding="utf-8") as f:
        node = json.load(f)
    for s in segs:
        node = node[s]
    return node


# ---------- 注册 ----------
check("save_config_key 已注册进 HANDLERS", "save_config_key" in HANDLERS)

# ---------- 正常写：五类型 + 深层叶子 ----------
m1 = call("memory.retrieve.top_k", 7)
p1 = pick(m1, "config_key_saved")
check("int 键写入成功", bool(p1) and p1["ok"] is True, str(m1[:1]))
check("回显归一值 int 7", p1.get("value") == 7 and isinstance(p1["value"], int), str(p1))
check("内存生效 top_k=7", main.config.get("memory.retrieve.top_k") == 7)
check("落盘同步 top_k=7", file_get("memory", "retrieve", "top_k") == 7)
_snap = pick(m1, "settings")
check("成功回推脱敏快照（带 DPAPI 标记）",
      _snap is not None and "dpapi_decrypt_failed" in _snap)

m2 = call("memory.retrieve.alpha", 0.42)
check("float 键写入成功", main.config.get("memory.retrieve.alpha") == 0.42)
m3 = call("memory.retrieve.alpha", 1)
p3 = pick(m3, "config_key_saved")
check("float 键收 int 归一 float 1.0",
      p3.get("value") == 1.0 and isinstance(p3["value"], float), str(p3))

m4 = call("chat.jailbreak", False)
check("bool 键写入成功", main.config.get("chat.jailbreak") is False
      and pick(m4, "config_key_saved")["value"] is False)

m5 = call("diary.time", "22:30")
check("str 键写入成功", main.config.get("diary.time") == "22:30")

m6 = call("proactive.invite_games", ["blackjack", "fishing"])
check("list 键整键写入成功",
      main.config.get("proactive.invite_games") == ["blackjack", "fishing"])

m7 = call("game.fishing.reel.progress_per_s.S", 0.06)
check("深层叶子写入成功",
      abs(main.config.get("game.fishing.reel.progress_per_s.S") - 0.06) < 1e-9)

# ---------- 类型强校验（含边界归一） ----------
r1 = call("memory.retrieve.top_k", "abc")
check("int 拒字符串且不改值",
      pick(r1, "config_key_saved")["ok"] is False
      and main.config.get("memory.retrieve.top_k") == 7)
r2 = call("memory.retrieve.top_k", 5.5)
check("int 拒小数", pick(r2, "config_key_saved")["ok"] is False)
check("拒收不回推快照", pick(r2, "settings") is None)
r3 = call("memory.retrieve.top_k", 5.0)
p3i = pick(r3, "config_key_saved")
check("int 收 5.0 归一 int",
      p3i["value"] == 5 and isinstance(p3i["value"], int), str(p3i))

r4 = call("chat.jailbreak", "true")
check("bool 拒字符串", pick(r4, "config_key_saved")["ok"] is False
      and main.config.get("chat.jailbreak") is False)
r5 = call("chat.jailbreak", 1)
check("bool 拒数字 1（防 int 子类混入）", pick(r5, "config_key_saved")["ok"] is False)

r6 = call("diary.time", 123)
check("str 拒数字", pick(r6, "config_key_saved")["ok"] is False)
r7 = call("diary.time", "x" * 4001)
check("str 拒超长 4001 字符", pick(r7, "config_key_saved")["ok"] is False
      and main.config.get("diary.time") == "22:30")

r8 = call("proactive.invite_games", "blackjack")
check("list 拒标量", pick(r8, "config_key_saved")["ok"] is False)
r9 = call("memory.retrieve", {"top_k": 3})
check("dict 拒整节替换", pick(r9, "config_key_saved")["ok"] is False
      and main.config.get("memory.retrieve.top_k") == 5)

# ---------- 拒收节 / 密钥 / 未知 / 坏路径 ----------
_rejects = {
    "models.chat.model": "deepseek-chat-x",
    "network.chat_via_proxy": True,
    "preset.active_id": "x",
    "character.session_name": "x",
    "version": "9.9",
    "system.start_with_windows": True,
    "search.providers.bing_api.api_key": "sk-x",
    "memory.not_a_key": 1,
    "": 1,
    "a..b": 1,
}
for _p, _v in _rejects.items():
    _pp = pick(call(_p, _v), "config_key_saved")
    check(f"拒收：{_p or '(空路径)'}",
          bool(_pp) and _pp["ok"] is False and bool(_pp.get("message")),
          str(_pp))

check("拒收后内存不变（抽查 models/system）",
      main.config.get("models.chat.model") == "deepseek-chat"
      and main.config.get("system.start_with_windows") in (False, 0))
check("拒收后落盘不变（抽查 models）",
      file_get("models", "chat", "model") == "deepseek-chat")

# ---------- 越权写密钥的实际内存键（防绕过：直写真值也被拒） ----------
_models_key_before = main.config.get("models.chat.api_key")
_rk = call("models.chat.api_key", "sk-injected")
check("密钥路径直写被拒", pick(_rk, "config_key_saved")["ok"] is False
      and main.config.get("models.chat.api_key") == _models_key_before)

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
