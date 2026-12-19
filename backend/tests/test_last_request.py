"""「模型请求」面板后端链路（2026-09-25）：调用快照历史 / 脱敏 / 结果收口 / WS 处理器。

运行：python tests/test_last_request.py
覆盖：
- BaseChatModel.complete / chat_stream 包装器收口 history（purpose/模型名/时间/成败/回复长度）
- data URL 递归摘除：字符串 content 与 image_url parts 两形态
- 失败/调用方中断（GeneratorExit）的调用也留档且标失败
- 环形队列上限 HISTORY_MAX=20、id 单调
- usage 收口（provider 上报官方用量进条目）
- 进行中条目 ok=None
- WS get_last_llm_requests：TestClient 真握手回数组；伪造 C.chat_model 后取到历史
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须先于 import main：把后端整个装配进临时数据目录（同 test_ws_dispatch 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_lastreq_")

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


from models.base import BaseChatModel, _sanitize_for_view  # noqa: E402

DATA_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


class _FakeModel(BaseChatModel):
    name = "fake"

    def __init__(self, config=None, usage=None):
        super().__init__(config or {})
        self._usage = usage

    async def _chat_stream(self, messages, on_reasoning=None, tools=None, tool_calls_acc=None):
        if self._usage is not None:
            self.last_usage = self._usage
        for c in ("你", "好"):
            yield c


class _EmptyModel(BaseChatModel):
    name = "empty"

    async def _chat_stream(self, messages, **kwargs):
        yield ""


class _BoomModel(BaseChatModel):
    name = "boom"

    async def _chat_stream(self, messages, **kwargs):
        yield "半"
        raise RuntimeError("网络炸了")


async def _consume(gen):
    out = []
    async for c in gen:
        out.append(c)
    return "".join(out)


# ---- 脱敏：字符串与 image_url parts 两形态 ----
msgs = [
    {"role": "system", "content": "看图 " + DATA_URL},
    {"role": "user", "content": [
        {"type": "text", "text": DATA_URL},
        {"type": "image_url", "image_url": {"url": DATA_URL}},
    ]},
]
safe = _sanitize_for_view(msgs)
check("字符串 content 摘 data URL", "[img]" in safe[0]["content"] and "base64" not in safe[0]["content"],
      repr(safe[0]["content"])[:80])
check("parts[].text 摘 data URL", safe[1]["content"][0]["text"] == "[img]",
      repr(safe[1]["content"][0])[:80])
check("image_url.url 摘 data URL", safe[1]["content"][1]["image_url"]["url"] == "[img]",
      repr(safe[1]["content"][1])[:80])
check("原消息不被就地修改", msgs[0]["content"].startswith("看图 data:"), repr(msgs[0]["content"])[:60])

# ---- complete：条目字段齐全（成功收口） ----
fake = _FakeModel({"model": "fake-x"})
reply = asyncio.run(fake.complete(msgs, purpose="记忆精选"))
check("complete 返回聚合全文", reply == "你好", repr(reply))
check("历史一条", len(fake.history) == 1, str(len(fake.history)))
e = fake.history[-1]
check("条目带用途/模型/时间/id", e["purpose"] == "记忆精选" and e["model"] == "fake-x"
      and isinstance(e["time"], str) and len(e["time"]) == 19 and e["id"] == 1, repr(e)[:120])
check("成功收口 ok=True 且无错误", e["ok"] is True and e["error"] is None, repr(e["ok"]))
check("回复长度与空标记", e["reply_chars"] == 2 and e["empty_reply"] is False,
      f'{e["reply_chars"]}/{e["empty_reply"]}')
check("未上报 usage 时条目 usage=None", e["usage"] is None, repr(e["usage"]))
check("条目消息已脱敏", "[img]" in e["messages"][0]["content"], repr(e["messages"][0])[:80])

# ---- chat_stream：默认用途"聊天"，显式 purpose 可覆盖 ----
fake2 = _FakeModel({"model": "fake-y"})
streamed = asyncio.run(_consume(fake2.chat_stream([{"role": "user", "content": "早"}])))
check("chat_stream 流式全文", streamed == "你好", repr(streamed))
check("chat_stream 默认用途=聊天", fake2.history[-1]["purpose"] == "聊天",
      repr(fake2.history[-1]["purpose"]))
fake2b = _FakeModel({"model": "fake-y2"})
asyncio.run(_consume(fake2b.chat_stream([{"role": "user", "content": "早"}], purpose="游戏台词")))
check("chat_stream 显式 purpose 透传", fake2b.history[-1]["purpose"] == "游戏台词",
      repr(fake2b.history[-1]["purpose"]))

# ---- usage 收口：provider 上报进条目 ----
fake_u = _FakeModel({"model": "fake-u"}, usage={"prompt": 10, "completion": 5,
                                                "cache_hit": 3, "cache_miss": 7})
asyncio.run(fake_u.complete([{"role": "user", "content": "hi"}]))
u = fake_u.history[-1]["usage"]
check("usage 收口进条目", u == {"prompt": 10, "completion": 5, "cache_hit": 3, "cache_miss": 7},
      repr(u))

# ---- 失败请求留档且标失败 ----
boom = _BoomModel({})
try:
    asyncio.run(boom.complete([{"role": "user", "content": "会炸"}], purpose="情绪判定"))
    raised = False
except RuntimeError:
    raised = True
check("异常向上传播不吞", raised)
eb = boom.history[-1]
check("失败请求留档 ok=False", eb["ok"] is False and "网络炸" in (eb["error"] or ""),
      repr(eb)[:160])
check("失败条目消息保留", eb["messages"][0]["content"] == "会炸", repr(eb["messages"])[:80])

# ---- 调用方弃流（GeneratorExit）也收口 ----
abandon = _FakeModel({"model": "fake-z"})


async def _abandon_flow():
    gen = abandon.chat_stream([{"role": "user", "content": "弃"}])
    first = await gen.__anext__()
    e_open = {**abandon.history[-1]}  # 快照副本：aclose 会就地改写同一条目
    await gen.aclose()
    return first, e_open, abandon.history[-1]


first, e_open, e_ab = asyncio.run(_abandon_flow())
check("流进行中条目 ok=None", e_open["ok"] is None and first == "你",
      f'{e_open["ok"]}/{first!r}')
check("弃流收口标中断", e_ab["ok"] is False and "中断" in (e_ab["error"] or ""), repr(e_ab)[:160])

# ---- 空输出：成功但 empty_reply=True（P75 症状可见） ----
empty = _EmptyModel({})
asyncio.run(empty.complete([{"role": "user", "content": "空"}], purpose="事件摘要"))
ee = empty.history[-1]
check("空输出标 empty_reply 且仍算成功", ee["ok"] is True and ee["empty_reply"] is True,
      f'{ee["ok"]}/{ee["empty_reply"]}')

# ---- 环形队列：上限 20、id 单调、新在后 ----
ring = _FakeModel({"model": "ring"})
for _ in range(25):
    asyncio.run(ring.complete([{"role": "user", "content": "n"}]))
check("环形队列上限 20", len(ring.history) == 20, str(len(ring.history)))
ids = [x["id"] for x in ring.history]
check("id 单调递增且新在后", ids == sorted(ids) and len(set(ids)) == 20, str(ids[:5]))

# ---- WS 处理器：TestClient 真握手 ----
import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app import composition as C  # noqa: E402

client = TestClient(main.app, base_url="http://127.0.0.1:8765")
_LOCAL_HOST = {"Host": "127.0.0.1:8765"}

_orig_chat, _orig_mem = C.chat_model, C.memory_chat
try:
    with client.websocket_connect("/ws", headers=_LOCAL_HOST) as cw:
        cw.receive_json()  # 连接欢迎快照 game_state
        cw.receive_json()  # chain_status 初始快照
        cw.send_json({"type": "get_last_llm_requests", "payload": {}})
        resp = cw.receive_json()
        check("WS 回 last_llm_requests", resp.get("type") == "last_llm_requests", str(resp)[:120])
        p = resp.get("payload") or {}
        check("payload 三字段齐全", set(p) >= {"chat", "memory", "memory_configured"}, repr(p)[:120])
        check("槽位值为数组", isinstance(p.get("chat"), list) and isinstance(p.get("memory"), list),
              repr(p)[:120])

        # 伪造主力槽位实例并真实跑一次 complete → 历史经 WS 可取
        C.chat_model = fake
        with client.websocket_connect("/ws", headers=_LOCAL_HOST) as cw2:
            cw2.receive_json()
            cw2.receive_json()  # chain_status 初始快照
            cw2.send_json({"type": "get_last_llm_requests", "payload": {}})
            resp2 = cw2.receive_json()
            arr = (resp2.get("payload") or {}).get("chat") or []
            check("WS 取到主力槽位历史（新→旧）", arr and arr[0]["model"] == "fake-x"
                  and arr[0]["purpose"] == "记忆精选" and arr[0]["ok"] is True, str(resp2)[:160])
finally:
    C.chat_model, C.memory_chat = _orig_chat, _orig_mem

# ---- 游戏提示词落盘（llm_prompt_log·对局复盘）----
import games.commentary as commentary  # noqa: E402

_fake_p = _FakeModel({"model": "fake-台词"})
text = asyncio.run(commentary.get_comment(
    lambda: _fake_p, {"name": "可栗"}, "你的明牌：♠A。", "deal",
    ctx={"session_id": 7, "round_id": 3}))
check("get_comment 台词生成", text == "你好", repr(text))
rows = main.store.query_prompt_log(limit=5)
check("游戏台词落盘一行", rows and rows[0]["purpose"] == "游戏台词"
      and rows[0]["ok"] is True and rows[0]["session_id"] == 7
      and rows[0]["round_id"] == 3, str(rows)[:160])
check("落盘 messages 可反序列化且带对局上下文",
      len(rows[0]["messages"]) == 2 and rows[0]["messages"][1]["role"] == "user"
      and "♠A" in rows[0]["messages"][1]["content"], str(rows[0]["messages"])[:120])
check("落盘 reply_chars", rows[0]["reply_chars"] == 2, repr(rows[0]["reply_chars"]))

boom2 = _BoomModel({})
asyncio.run(commentary.get_comment(lambda: boom2, {"name": "可栗"}, "局面", "hit",
                                   ctx={"session_id": 8, "round_id": None}))
rows2 = main.store.query_prompt_log(limit=2)
check("失败的游戏台词也落盘 ok=0", rows2[0]["ok"] is False and "网络炸" in (rows2[0]["error"] or ""),
      str(rows2[0])[:160])

# 决策链路：合法 JSON → 游戏决策一行；不带 ctx → 链路为空
class _JsonModel(BaseChatModel):
    name = "jsonfake"

    async def _chat_stream(self, messages, **kwargs):
        yield '{"action": "stand", "comment": "稳了"}'


fake_d = _JsonModel({"model": "fake-决策"})
decision, comment = asyncio.run(commentary.game_decide(
    "binary", lambda: fake_d, {"name": "可栗"}, "你的明牌：♠A。",
    trash_talk="moderate", repair_enabled=False, retry=0))
check("binary 决策解析成功", decision is not None and decision.get("action") == "stand"
      and comment == "稳了", repr((decision, comment)))
rows3 = main.store.query_prompt_log(limit=3)
check("游戏决策落盘（无 ctx 链路为空）", rows3[0]["purpose"] == "游戏决策"
      and rows3[0]["session_id"] is None, str(rows3[0])[:140])

# 超长 content 截断（防病态行，截断后仍是合法 JSON）；input_chars 记录截断前原始长度
big = _FakeModel({"model": "big"})
big_msgs = [{"role": "user", "content": "长" * 20000}]
asyncio.run(commentary._log_prompt("游戏台词", big, big_msgs, reply="x"))
row_big = main.store.query_prompt_log(limit=1)[0]
content = row_big["messages"][0]["content"]
check("超长 content 截断且 JSON 完整", row_big["input_chars"] == 20000
      and content.endswith("…[截断]") and len(content) == 8000 + len("…[截断]"),
      f'input_chars={row_big["input_chars"]} len={len(content)}')

print(f"\n通过 {PASS} / 失败 {FAIL}")
sys.exit(1 if FAIL else 0)
