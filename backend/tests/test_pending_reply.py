"""「回复失败」持久化：load_messages 的 pending_reply 判定（零出网）。

背景（2026-12-12 用户定案）：重试入口原先只挂在临时横幅和隐藏的右键菜单上，横幅
一消失就不可发现，刷新/切会话后更是完全没有。现在后端在消息分页里给"最后一条
主聊天消息是 user"的那条打 pending_reply=True，前端据此恢复气泡下的
「回复失败 · 点击重试」。

口径（同一处判定，将来有"她故意不回"的场景只改 _pending_reply_id）：
- 只看主聊天（game_session_id IS NULL），游戏轮次不参与；
- 她主动发起的消息（问候/反思/搜索/邀约）落库是 assistant 行 → 不误判；
- 用户手删掉她的回复也命中（此时给重试是对的）；
- 只给命中的那一行下发该字段，其余行不带（省带宽）。

运行：python tests/test_pending_reply.py（系统 Python310，隔离 DATA_DIR）
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_pending_")

PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL.append(name)
        print(f"  ✗ {name}  {detail}")


import app.composition as C  # noqa: E402  （顺带装配 DB / store）
from app.routers import content as content_router  # noqa: E402


class _FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


async def _load(**payload):
    ws = _FakeWS()
    await content_router.h_load_messages(ws, payload)
    assert len(ws.sent) == 1, ws.sent
    return ws.sent[0]["payload"]


def _pending(rows):
    return [r["id"] for r in rows if r.get("pending_reply")]


# ---------- 1. 空库 ----------
print("\n[1] 空库")
p = asyncio.run(_load())
check("空库：无消息、无 pending", p["messages"] == [] and not _pending(p["messages"]), str(p))

# ---------- 2. 最后一条是 user → 该条 pending ----------
print("\n[2] 最后一条是 user")
uid1 = C.store.insert_message("user", "在吗")
p = asyncio.run(_load())
check("最后一条是 user → 它带 pending_reply", _pending(p["messages"]) == [uid1],
      str(p["messages"]))
check("行内只有一条带该字段（不广播给其它行）",
      sum(1 for r in p["messages"] if "pending_reply" in r) == 1, str(p["messages"]))

# ---------- 3. 收到回复后 pending 消失 ----------
print("\n[3] 收到回复后")
aid1 = C.store.insert_message("assistant", "在的在的")
p = asyncio.run(_load())
check("最后一条是 assistant → 无 pending", _pending(p["messages"]) == [], str(p["messages"]))

# ---------- 4. 新一轮失败（user 末尾）→ 新那条 pending ----------
print("\n[4] 新一轮末尾是 user")
uid2 = C.store.insert_message("user", "帮我看个东西")
p = asyncio.run(_load())
check("pending 只落在最新的那条 user 上", _pending(p["messages"]) == [uid2],
      str(p["messages"]))

# ---------- 5. 游戏行不参与判定 ----------
print("\n[5] 游戏消息不参与")
gid = C.store.insert_message("user", "（牌桌：跟注）", game_session_id=999)
p = asyncio.run(_load())
check("最后一条是游戏 user 行 → 不产生 pending（仍按上一条主聊天判定）",
      _pending(p["messages"]) == [uid2], f"gid={gid} {_pending(p['messages'])}")
check("游戏行本身不带 pending_reply",
      all("pending_reply" not in r for r in p["messages"] if r["id"] == gid), str(p["messages"]))

# ---------- 6. 软删除（她那条被删）→ 回到 pending ----------
print("\n[6] 删掉回复（is_deleted）")


def _soft_delete(mid):
    def _do(conn):
        conn.execute("UPDATE messages SET is_deleted=1 WHERE id=?", (mid,))
        conn.commit()
    C.store.writer.execute(_do)


aid1_id = aid1
_soft_delete(aid1_id)
p = asyncio.run(_load())
check("她的回复被软删 → 那条 user 重新带 pending", _pending(p["messages"]) == [uid2],
      str(_pending(p["messages"])))

# ---------- 7. around 模式同样带 pending ----------
print("\n[7] around（跳转定位）模式")
p = asyncio.run(_load(around_id=uid2))
check("around 应答里 pending 同样在场", _pending(p["messages"]) == [uid2],
      str(_pending(p["messages"])))

# ---------- 8. 分页 older（before_id）不误判 ----------
print("\n[8] 上拉更早（before_id）")
p = asyncio.run(_load(before_id=uid1))
check("只取 uid1 之前（空）→ 无 pending", p["messages"] == [] and not _pending(p["messages"]),
      str(p["messages"]))

print(f"\n===== 结果: {PASS} 通过, {len(FAIL)} 失败 =====")
sys.exit(1 if FAIL else 0)
