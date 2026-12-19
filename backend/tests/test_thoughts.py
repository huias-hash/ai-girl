"""她的内心想法（2026-09-10 用户定案「同源裁切」）单元测试。

运行：python tests/test_thoughts.py
覆盖：
- messages.thought 列迁移（老库 ALTER 幂等）
- 「想/说」协议裁切器 _ThoughtGate：正常剥离/分块流式/未守格式兜底/超长兜底
- build()：assistant 消息以【想】/【说】成对注入、user 消息不附、开关关闭不注入
- 预设段 thoughts 注册 + 系统段协议存在/总闸关闭无协议
"""
import os
import sqlite3
import sys
import tempfile

# 必须先于 import app.chat_pipeline：预置数据目录（composition 装配要用）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_th_")
sys.path.insert(0, __file__.rsplit("tests", 1)[0])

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


import prompt_builder as pb  # noqa: E402
import presets  # noqa: E402
from app.chat_pipeline import _ThoughtGate  # noqa: E402
from db import _migrate_columns  # noqa: E402


class FakeConfig:
    """duck-typing 最小 config：PromptBuilder 只用 history_limit/预设两键/总闸。"""

    def __init__(self, overrides=None, thought_enabled=True):
        self.overrides = overrides or {}
        self.thought_enabled = thought_enabled

    def get(self, key, default=None):
        if key == "preset.active_id":
            return "daily_chat"
        if key == "preset.segment_overrides":
            return self.overrides
        if key == "system.history_limit":
            return 20
        if key == "thought.enabled":
            return self.thought_enabled
        return default


class FakePersona:
    def get(self):
        return {"name": "可栗", "personality": "活泼毒舌"}


def build(history, overrides=None, thought_enabled=True):
    b = pb.PromptBuilder(FakeConfig(overrides, thought_enabled), FakePersona())
    return b.build("嗯", history)


HISTORY = [
    {"role": "user", "content": "哪有糖葫芦？你识图是假的吧"},
    {"role": "assistant", "content": "行吧行吧，我瞎编的，你赢了",
     "thought": "被抓包有点心虚，但他这么大惊小怪真好笑，回头找补"},
]

# ---------- 1 裁切器 ----------
g = _ThoughtGate()
out = g.feed("【想】有点心虚，但他真好笑\n【说】行吧行吧，我瞎编的")
check("整块到达：话语剥离上屏", out == "行吧行吧，我瞎编的", repr(out))
check("想法捕获", g.thought == "有点心虚，但他真好笑", repr(g.thought))

g = _ThoughtGate()
o1 = g.feed("【想】abc")
o2 = g.feed("\n【说】hello world")
check("分块流式：想法块不上屏", o1 == "", repr(o1))
check("分块流式：【说】后放行话语", o2 == "hello world", repr(o2))
check("分块流式：想法捕获", g.thought == "abc", repr(g.thought))
check("剥离后后续 chunk 透传", g.feed(" more") == " more")

g = _ThoughtGate()
o1 = g.feed("普通无协议回复")
o2 = g.flush()
check("未守格式：先缓冲不上屏", o1 == "", repr(o1))
check("未守格式：流结束兜底放行", o2 == "普通无协议回复", repr(o2))

g = _ThoughtGate()
check("超 200 字符兜底放行", g.feed("x" * 250) == "x" * 250)

# ---------- 2 随历史注入 ----------
msgs = build(HISTORY)
# 破限预填确认（2026-09-13）也是 assistant 角色：带【想】的历史消息才是要找的那条
asst = [m for m in msgs if m["role"] == "assistant" and "【想】" in (m["content"] or "")][0]
check("assistant 消息以【想】/【说】成对注入",
      asst["content"] == "【想】被抓包有点心虚，但他这么大惊小怪真好笑，回头找补\n"
                        "【说】行吧行吧，我瞎编的，你赢了", repr(asst["content"]))
check("破限确认对在历史之前，预填确认不带【想】",
      msgs[1]["role"] == "user" and "协议启动" in msgs[1]["content"]
      and msgs[2]["role"] == "assistant" and "【想】" not in msgs[2]["content"])
user = [m for m in msgs if m["role"] == "user" and m["content"] == "哪有糖葫芦？你识图是假的吧"]
check("user 消息不附想法", user and "【想】" not in user[0]["content"])

msgs = build([{"role": "assistant", "content": "嗨"}])
_injected = [m for m in msgs if m["role"] == "assistant" and m["content"] == "嗨"]
check("无想法不带标记", _injected and "【想】" not in _injected[0]["content"],
      repr(_injected))

# ---------- 3 开关 ----------
msgs = build(HISTORY, overrides={"thoughts": False})
asst = [m for m in msgs if m["role"] == "assistant" and "行吧行吧" in (m["content"] or "")][0]
check("预设段关闭不注入想法", "【想】" not in asst["content"], repr(asst["content"]))
msgs = build(HISTORY, thought_enabled=False)
asst = [m for m in msgs if m["role"] == "assistant" and "行吧行吧" in (m["content"] or "")][0]
check("总闸关闭不注入想法", "【想】" not in asst["content"], repr(asst["content"]))
check("总闸关闭无协议段",
      all("回复格式协议" not in m.get("content", "") for m in build([], thought_enabled=False)))
check("总闸开启系统带协议段",
      any("回复格式协议" in m.get("content", "") for m in build([])))

segs = {s["id"] for s in presets.resolve_segments(FakeConfig())}
check("thoughts 预设段已注册（面板可见可关）", "thoughts" in segs)

# ---------- 4 老库迁移 thought 列（幂等） ----------
conn = sqlite3.connect(":memory:")
conn.execute("CREATE TABLE game_sessions (id INTEGER PRIMARY KEY)")
conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
             "role TEXT, content TEXT, is_deleted INTEGER DEFAULT 0)")
for t in ("events", "memories", "worldbook_entries", "token_stats"):
    conn.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY)")
_migrate_columns(conn)
cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
check("老库迁移出 thought 列", "thought" in cols)
_migrate_columns(conn)
check("迁移幂等不报错", True)

print(f"\n{'='*46}\nPASS {PASS} / FAIL {FAIL}")
raise SystemExit(1 if FAIL else 0)
