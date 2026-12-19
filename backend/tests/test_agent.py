"""Agent 工具环测试（2026-09-09 定案：受限工具环 + 游戏话题直通，零出网）。

运行：python tests/test_agent.py
覆盖：
- agent_tools：关键词命中、tool_defs 总闸、execute_tool 三路（查表/坏参数/未知工具）
- deepseek 流式 tool_calls 分片拼装（_accumulate_tool_call）
- handle_chat 受限循环：round1 调 search_game_logs → 回灌 → round2 出正文；
  不支持 FC / max_steps=0 时自动降级单向流式
- N5（2026-10-06）every 档确认产品可达：web_search 工具路径 NeedConfirm 走
  既有 search_confirm 弹窗链（同意重跑/拒绝兜底/链不可用兜底）+ every 档
  tool_timeout 确认预算；分流路径 _run_search_flow 真弹窗链端到端（push →
  search_confirm_ack → 重跑/blocked 口语）
- 10-15 搜索意图判定入口 _resolve_search_trigger：带上文（近期对话进 prompt）/
  判为搜直接进流 / 判为不搜或判定炸了一律不搜且状态条撤回 / 总闸关不花判定调用
- 10-15 用户行内表情落库 _user_stored_content/_deinline_stickers：正文标记按原位
  换占位符（混在文字中间）/ 牌桌不解析 / 未知名字原样保留 / 重发还原协议标记
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须先于 import main：装配进临时数据目录（同 test_phase1_net 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_agent_")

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
from agent_tools import (GAME_KEYWORDS, execute_tool, hit_game_keyword,  # noqa: E402
                         prompt_hint, tool_defs)
from models.deepseek import _accumulate_tool_call  # noqa: E402


def _owner_mod():
    """chat_model 全局属主：拆包前是 main，拆包后是 app.composition。"""
    return sys.modules.get("app.composition", main)


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


class ScriptFakeModel:
    """按剧本回放的假模型：text=流式正文，tool=产生一次工具调用。记录每轮完整 messages。"""

    name = "fake-script"
    supports_tools = True

    @property
    def model_name(self):
        return self.name

    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.calls = []

    async def chat_stream(self, messages, on_reasoning=None, tools=None, tool_calls_acc=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
        for item in self.rounds.pop(0):
            if item[0] == "text":
                yield item[1]
            elif tool_calls_acc is not None:
                tool_calls_acc.append({"id": "call_1", "type": "function",
                                       "function": {"name": item[1],
                                                    "arguments": item[2]}})

    async def complete(self, messages, **kw):
        return "ok"


class PlainFakeModel(ScriptFakeModel):
    """不支持 function calling 的模型（如 ollama 部分模型）。"""
    supports_tools = False


# ---------- agent_tools 单元 ----------
check("关键词命中 21点", hit_game_keyword("来一把21点？") == "21点")
check("关键词命中 来一局", hit_game_keyword("咱们来一局呗") == "来一局")
check("无关消息不命中", hit_game_keyword("今天天气不错") is None)
# A3 游戏修复批：词表补钓鱼/弹珠两桌词（此前 14 词停在三桌时代，用户主聊天说
# 「刚才钓鱼真爽/来玩弹珠」不触发牌桌原文直通）
check("关键词命中 钓鱼（新桌词）", hit_game_keyword("刚才钓鱼真爽") == "钓鱼")
check("关键词命中 钓一局", hit_game_keyword("来钓一局鱼呗") == "钓一局")
check("钓鱼对决 命中完整桌名 不被泛词「对局」截胡",
      hit_game_keyword("来玩钓鱼对决") == "钓鱼对决")
check("关键词命中 弹珠（新桌词）", hit_game_keyword("来玩弹珠") == "弹珠")
check("弹珠对决 命中完整桌名 不被泛词「对局」截胡",
      hit_game_keyword("来玩弹珠对决") == "弹珠对决")
check("心愿鱼/鱼获/上钩 均命中（钓鱼桌语汇）",
      all(hit_game_keyword(f"聊到{w}") is not None
          for w in ("心愿鱼", "鱼获", "上钩")))
# N30：游戏文案实际用字是「渔获」（fishing.py/commentary.py/game_rules.gd
# 三处皆是），A3 照任务书加的「鱼获」在库内零出现——用户说「昨天渔获真爽」
# 此前不触发牌桌原文直通；「鱼获」保留无害。
check("关键词命中 渔获（N30，文案实际用字）",
      hit_game_keyword("昨天渔获真爽") == "渔获")
check("词表 渔获/鱼获 并存（鱼获 保留容错）",
      "渔获" in GAME_KEYWORDS and "鱼获" in GAME_KEYWORDS)
check("词表不含 2048 相关词（用户定案禁止）",
      not any("2048" in kw for kw in GAME_KEYWORDS)
      and hit_game_keyword("来玩2048") is None)

_defs = tool_defs(include_search=True)
check("工具表含搜索类+表情查询+邀约+委派+世界书自助+语音消息",
      {t["function"]["name"] for t in _defs}
      == {"search_game_logs", "search_moments", "search_stickers", "web_search",
          "search_events", "invite_game", "delegate", "add_worldbook_entry",
          "voice_options", "send_voice_message"})
check("search 总闸关闭不给 web_search（其余不受闸）",
      {t["function"]["name"] for t in tool_defs(include_search=False)}
      == {"search_game_logs", "search_moments", "search_stickers", "search_events",
          "invite_game", "delegate", "add_worldbook_entry",
          "voice_options", "send_voice_message"})

# 2026-12-17 用户定案：系统规则里的「你能用的工具」清单（与 tools_def 同源）
_guide = prompt_hint([t["function"]["name"] for t in _defs])
check("工具清单：列出表情查询/语音/游戏/回忆/世界书/委派/联网",
      all(k in _guide for k in ("search_stickers", "send_voice_message",
                                "invite_game", "search_game_logs", "search_events",
                                "search_moments", "add_worldbook_entry",
                                "delegate", "web_search")))
_guide_ns = prompt_hint([t["function"]["name"] for t in tool_defs(include_search=False)])
check("工具清单：search 关则不列 web_search；空集=空串（不支持 FC 不误导）",
      "web_search" not in _guide_ns and prompt_hint([]) == "")
check("工具清单：语音闸关时不提语音两件",
      "send_voice_message" not in prompt_hint(
          [t["function"]["name"] for t in _defs], voice_enabled=False))

_acc = []
for delta in ({"tool_calls": [{"index": 0, "id": "c1",
                               "function": {"name": "search_game_", "arguments": "{\"keyword\":"}}]},
              {"tool_calls": [{"index": 0,
                               "function": {"name": "logs", "arguments": " \"牌\"}"}}]}):
    _accumulate_tool_call(_acc, delta)
check("流式分片拼装 name+arguments",
      _acc[0]["function"]["name"] == "search_game_logs"
      and _acc[0]["function"]["arguments"] == '{"keyword": "牌"}'
      and _acc[0]["id"] == "c1",
      repr(_acc))


async def _tool_paths():
    out = await execute_tool("search_game_logs", "不是json", reader=main.reader,
                             search_manager=None)
    check("坏参数转错误 JSON", '"error"' in out, out[:60])
    out = await execute_tool("no_such_tool", "{}", reader=main.reader, search_manager=None)
    check("未知工具转错误 JSON", "未知工具" in out, out[:60])
    out = await execute_tool("search_game_logs", '{"keyword": "zzz无此词"}',
                             reader=main.reader, search_manager=None)
    check("查无结果返回空 hits", out.replace(" ", "").find('"hits":[]') >= 0, out[:80])
    # 2026-12-17 查询制：search_stickers 工具 → 表情库 search（名字/描述/次数）
    main.stickers.add_file("测试得意", "/images/stickers/agent_test.png",
                           "得意叉腰笑", "user_upload")
    out = await execute_tool("search_stickers", '{"query": "得意"}',
                             reader=main.reader, search_manager=None,
                             stickers=main.stickers)
    _sj = __import__("json").loads(out)
    check("search_stickers 工具返回命中（名字+描述+次数）",
          any(h["name"] == "测试得意" for h in _sj.get("hits") or [])
          and _sj.get("total", 0) >= 1, out[:120])
    out = await execute_tool("search_stickers", '{"query": "zzz无此词"}',
                             reader=main.reader, search_manager=None,
                             stickers=main.stickers)
    _sj = __import__("json").loads(out)
    check("search_stickers 查无返回空 hits + 换词提示",
          _sj.get("hits") == [] and "note" in _sj, out[:120])
    out = await execute_tool("search_stickers", '{}', reader=main.reader,
                             search_manager=None, stickers=None)
    check("search_stickers 未注入表情库转错误 JSON", '"error"' in out, out[:80])

asyncio.run(_tool_paths())

# ---------- handle_chat 工具环全流程 ----------
_owner = _owner_mod()
main.config.update({"agent": {"enabled": True, "max_steps": 3, "timeout_s": 20},
                    "search": {"enabled": False},
                    "memory": {"curator": "off", "extract": {"mode": "rule"}}})
# 库里放一条牌桌原文（挂 game_session_id，主聊天历史不可见、工具可查）
main.writer.execute(lambda c: c.execute(
    "INSERT INTO messages (session_id, role, content, game_session_id) VALUES "
    "((SELECT id FROM sessions WHERE is_active=1), 'assistant', "
    "'上次打牌你就这牌运还嘴硬', 424242)"))

_model = ScriptFakeModel([
    [("tool", "search_game_logs", '{"keyword": "牌"}')],
    [("text", "那是上次的牌局啦")],
])
_owner.chat_model = _model
_ws = FakeWS()
asyncio.run(main.handle_chat(_ws, "还记得上次打牌不"))
_done = _ws.sent[-1]["payload"]
check("工具环 full_text=第二轮正文", _done.get("full_text") == "那是上次的牌局啦",
      str(_done.get("full_text")))
check("round1 带工具定义且无 web_search（总闸关）",
      bool(_model.calls) and {t["function"]["name"] for t in (_model.calls[0]["tools"] or [])}
      == {"search_game_logs", "search_moments", "search_stickers", "search_events",
          "invite_game", "delegate", "add_worldbook_entry",
          "voice_options", "send_voice_message"})
check("游戏关键词直通：聊到「打牌」→ 牌桌原文经 turn_hint 注入 round1",
      any("嘴硬" in str(m.get("content")) for m in _model.calls[0]["messages"]))
check("round2 回灌 tool 结果且含牌桌原文",
      len(_model.calls) >= 2
      and any(m["role"] == "tool" and "嘴硬" in str(m.get("content"))
              for m in _model.calls[1]["messages"]),
      str([m["role"] for m in _model.calls[1]["messages"]] if len(_model.calls) > 1 else ""))
asyncio.run(asyncio.sleep(0))

# ---------- 降级：不支持 FC / max_steps=0 ----------
_plain = PlainFakeModel([[("text", " plain")]])
_owner.chat_model = _plain
_ws2 = FakeWS()
asyncio.run(main.handle_chat(_ws2, "随便聊聊"))
check("不支持 FC → 单向流式（tools 未传）", _plain.calls[0]["tools"] is None
      and len(_plain.calls) == 1)
asyncio.run(asyncio.sleep(0))

_zero = ScriptFakeModel([[("text", "zero")], [("text", "never")]])
_owner.chat_model = _zero
main.config.update({"agent": {"max_steps": 0}})
_ws3 = FakeWS()
asyncio.run(main.handle_chat(_ws3, "再聊聊"))
check("max_steps=0 → 不带工具直接收尾", _zero.calls[0]["tools"] is None
      and len(_zero.calls) == 1)
asyncio.run(asyncio.sleep(0))

# ---------- P33 回归：客户端中途断开，回复仍须落库 ----------
class DeadSocketWS:
    """首个 chat_chunk 推送即抛（模拟流式期间客户端断开）。"""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)
        if msg.get("type") == "chat_chunk":
            raise RuntimeError("connection closed")


_dead_model = ScriptFakeModel([[("text", "断线也要记得这句话")]])
_owner.chat_model = _dead_model
_dead_ws = DeadSocketWS()
asyncio.run(main.handle_chat(_dead_ws, "这条发完我就断线"))
_row = main.reader.query_one(
    "SELECT content FROM messages WHERE role='assistant' AND content LIKE '断线也要记得%' "
    "ORDER BY id DESC LIMIT 1")
check("P33 断线：管线不死（handle_chat 正常返回）且回复已落库",
      _row is not None, str(_row))
check("P33 断线：chunk 抛异常被吞、chat_done 仍尝试收尾",
      any(m.get("type") == "chat_done" for m in _dead_ws.sent),
      str([m.get("type") for m in _dead_ws.sent]))
asyncio.run(asyncio.sleep(0))

# ---------- 牌桌对话滚动摘要（token 阈值本地判定，2026-09-09 定案） ----------
class SumFakeModel:
    @property
    def model_name(self):
        return "fake-sum"

    async def complete(self, messages, **kw):
        return "牌桌摘要测试通过"

    async def chat_stream(self, messages, on_reasoning=None, tools=None, tool_calls_acc=None):
        yield "x"


_svc = _owner.game
asyncio.run(_svc._set_chat_watermark(0))
main.config.update({"game": {"chat_summary_tokens": 1}})
_svc._memory_model_getter = lambda: SumFakeModel()
asyncio.run(_svc.maybe_summarize_game_chat())
_row = main.reader.query_one(
    "SELECT payload FROM events WHERE type='event_summary' "
    "AND payload LIKE '%game_chat%' ORDER BY id DESC LIMIT 1")
check("滚动摘要：事件写入且含模型摘要", bool(_row) and "牌桌摘要测试通过" in _row["payload"],
      str(_row)[:80] if _row else "no row")
check("滚动摘要：水位线推进", _svc._chat_watermark() > 0)
_cnt = "SELECT COUNT(*) c FROM events WHERE type='event_summary' AND payload LIKE '%game_chat%'"
_before = main.reader.query_one(_cnt)["c"]
asyncio.run(_svc.maybe_summarize_game_chat())
_after = main.reader.query_one(_cnt)["c"]
check("滚动摘要：水位后无新消息不重复写", _before == _after)
# 无模型可用：静默跳过不写事件
_svc._memory_model_getter = lambda: None
_svc.model_getter = lambda: None
main.writer.execute(lambda c: c.execute(
    "UPDATE settings SET value='{\"last_id\": 0}' WHERE key='game_chat.summary.watermark'"))
asyncio.run(_svc.maybe_summarize_game_chat())
check("滚动摘要：无模型静默跳过", main.reader.query_one(_cnt)["c"] == _after)

# ---------- 游戏提示词对齐：全量角色卡 + 最近对话（2026-09-10 定案） ----------
from games import commentary as _cmt  # noqa: E402

_gp = {"name": "小樱", "age": "18岁（自称）", "personality": "活泼可爱",
       "speaking_style": "短句口语", "relationship": "青梅竹马",
       "background": "从小一起长大", "likes": ["猫", "甜食"], "dislikes": ["你熬夜"],
       "examples": "用户：好累\n她：要跟我吐槽吗"}
_sp, _up = _cmt._binary_prompts(_gp, "牌面X", "moderate", recent="用户：看我的\n她：来吧")
check("游戏 system=全量角色卡（年龄/喜欢/讨厌/背景/关系/示例/人设最高优先）",
      all(k in _sp for k in ("18岁", "喜欢：猫", "讨厌：你熬夜", "从小一起长大",
                             "青梅竹马", "要跟我吐槽吗", "【最高优先级】")))
check("决策 user=局面+最近对话块", "牌面X" in _up and "看我的" in _up
      and "这局到目前为止的对话" in _up)
_sp2, _up2 = _cmt._binary_prompts(_gp, "牌面X", "moderate")
check("recent 为空时不出现对话块", "这局到目前为止的对话" not in _up2)

# ---------- 本局对战记录块（2026-09-10 定案：几回合+大概干了什么） ----------
import types as _types  # noqa: E402
from games.service import GameService as _GS  # noqa: E402


class _Rdr:
    def query(self, sql, params):
        return [{"seq": 1, "actor": "user", "action": "hit", "say": None},
                {"seq": 2, "actor": "assistant", "action": "stand", "say": "到我了"}]


_stub = _types.SimpleNamespace(reader=_Rdr(), _db_id=7, _engine=None)
_dg = _GS.battle_digest_text(_stub)
check("对战记录：手数+每手动作+她的话", "共 2 手" in _dg and "第1手" in _dg
      and "hit" in _dg and "到我了" in _dg, _dg[:80])
_eng = _types.SimpleNamespace(state_text=lambda: "牌面Z")
_stub2 = _types.SimpleNamespace(reader=_Rdr(), _db_id=7, _engine=_eng)
_stub2.battle_digest_text = lambda cap=20: _GS.battle_digest_text(_stub2)
_full = _GS.battle_state_text(_stub2)
check("battle_state_text = 牌面+对战记录合并", "牌面Z" in _full and "对战记录" in _full)
_stub3 = _types.SimpleNamespace(reader=_Rdr(), _db_id=None, _engine=None)
check("无对局 → 空串（不注入）", _GS.battle_digest_text(_stub3) == "")

# ---------- 牌桌聊天历史=本局对话（各看各的，2026-09-10 修正） ----------
_owner.chat_model = _model
main.config.update({"agent": {"max_steps": 3}})
C_game = _owner.game
_saved_db = C_game._db_id
C_game._db_id = 424242          # 模拟"牌桌上"（本局=test_agent 前面插入的 424242 局）
_model.rounds = [[("text", "嗯")]]
_model.calls.clear()
_ws4 = FakeWS()
asyncio.run(main.handle_chat(_ws4, "牌桌聊天测试", scope="game"))
_r1 = _model.calls[0]["messages"] if _model.calls else []
check("牌桌聊天：历史=本局对话（含牌桌话，不含主聊天话）",
      any("嘴硬" in str(m.get("content")) for m in _r1)
      and not any("还记得上次打牌不" in str(m.get("content")) for m in _r1),
      str([m.get("content", "")[:20] for m in _r1]))
C_game._db_id = _saved_db
asyncio.run(asyncio.sleep(0))

# ---------- P1-2 工具超时空泡：deadline=0 + 首轮纯 tool（无正文）禁止空落库 ----------
# 复现：agent.timeout_s=0 → 首轮 allow_tools 即 False，tool 被丢弃且 full_text 为空；
# 旧代码直接落空 content 行 + 空 chat_done。修后必须纯文本收尾一轮（不空）或报错，
# 绝不写空行、绝不发空 chat_done。
main.config.update({"agent": {"enabled": True, "max_steps": 3, "timeout_s": 0},
                    "search": {"enabled": False}})
_empty_model = ScriptFakeModel([
    [("tool", "search_game_logs", '{"keyword": "牌"}')],
    [("text", "纯文本收尾成功")],
])
_owner.chat_model = _empty_model
_ws_empty = FakeWS()
asyncio.run(main.handle_chat(_ws_empty, "空泡复现测试"))
_empty_done = _ws_empty.sent[-1] if _ws_empty.sent else {}
_empty_payload = _empty_done.get("payload", {}) if isinstance(_empty_done, dict) else {}
_empty_types = [m.get("type") for m in _ws_empty.sent if isinstance(m, dict)]
if _empty_done.get("type") == "chat_done":
    check("P1-2 deadline=0 纯文本收尾：chat_done 非空",
          bool((_empty_payload.get("full_text") or "").strip()),
          str(_empty_payload.get("full_text")))
    _erow = main.reader.query_one(
        "SELECT content FROM messages WHERE id=?", (_empty_payload.get("message_id"),)) \
        if _empty_payload.get("message_id") else None
    check("P1-2 收尾行落库非空",
          bool(_erow) and bool((_erow["content"] or "").strip()),
          str(_erow))
else:
    # 兜底收尾也拿不到正文时必须走 error（同样禁止空 chat_done）
    check("P1-2 空泡时走 error 而非空 chat_done",
          _empty_done.get("type") == "error"
          and all(not (m.get("type") == "chat_done"
                       and not ((m.get("payload") or {}).get("full_text") or "").strip())
                  for m in _ws_empty.sent),
          str(_empty_types))
check("P1-2 全程无空 content 落库",
      not main.reader.query(
          "SELECT id FROM messages WHERE role='assistant' "
          "AND (content IS NULL OR TRIM(content)='') "
          "AND id > COALESCE((SELECT MAX(id) FROM messages WHERE content='上次打牌你就这牌运还嘴硬'),0) "
          "LIMIT 1"),
      "found empty assistant row")
asyncio.run(asyncio.sleep(0))

# ---------- 批C（2026-10-01）她自己的工具包：search_events / invite_game / delegate ----------
import json as _json  # noqa: E402
import re  # noqa: E402
import time as _time  # noqa: E402
from datetime import datetime as _dt, timedelta as _td  # noqa: E402

import agent_tools as _at  # noqa: E402
from app import ws as _ws_bus  # noqa: E402
from app.routers.games import h_invite_accept  # noqa: E402

from config import DEFAULT_CONFIG  # noqa: E402

check("DEFAULT agent.timeout_s=45（批C 20→45）",
      DEFAULT_CONFIG["agent"]["timeout_s"] == 45)
check("DEFAULT agent.invite_cooldown_s=60", main.config.get("agent.invite_cooldown_s") == 60)
check("DEFAULT agent.invite_pending_s=600", main.config.get("agent.invite_pending_s") == 600)
check("DEFAULT agent.delegate={enabled:True, timeout_s:25}",
      main.config.get("agent.delegate.enabled") is True
      and main.config.get("agent.delegate.timeout_s") == 25)
check("tool_timeout：查询工具默认 15s",
      _at.tool_timeout("search_game_logs", main.config) == 15.0)
check("tool_timeout：delegate 读 agent.delegate.timeout_s",
      _at.tool_timeout("delegate", main.config) == 25.0)
check("tool_timeout：无配置回落 15s", _at.tool_timeout("delegate", None) == 15.0)

# ---- search_events（批A store 口径）：直注 events 行造数据，组合过滤 ----
def _seed_ev(type_, importance, payload, emotion=None, hours_ago=0):
    ts = (_dt.utcnow() - _td(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")
    main.writer.execute(lambda c: c.execute(
        "INSERT INTO events (type, importance, payload, emotion, created_at) "
        "VALUES (?, ?, ?, ?, ?)", (type_, importance, payload, emotion, ts)))


_seed_ev("chat_user", 3, _json.dumps({"message": "我升职加薪啦，请客！"}, ensure_ascii=False),
         emotion="开心", hours_ago=1)
_seed_ev("event_summary", 2, _json.dumps({"summary": "输了比赛很难过"}, ensure_ascii=False),
         emotion="伤心", hours_ago=2)
_seed_ev("event_summary", 2, _json.dumps({"summary": "二十小时五前的平静一天"}, ensure_ascii=False),
         emotion="平静", hours_ago=25)
_seed_ev("chat_assistant", 2,
         _json.dumps({"message": "这是一段特别长的消息" + "长" * 200}, ensure_ascii=False),
         emotion="激动", hours_ago=1)
for _i in range(12):
    _seed_ev("game_end", 2, _json.dumps({"summary": f"第{_i}局结束"}, ensure_ascii=False),
             hours_ago=0.1)

_hits = _at.search_events(main.store, type="chat_user", emotion="开心", q="升职")
check("search_events：type+emotion+q 三重过滤恰中种行",
      len(_hits) == 1 and "升职" in _hits[0]["excerpt"]
      and _hits[0]["emotion"] == "开心", str(_hits))
check("search_events：紧凑行字段齐且摘录不超 100 字",
      _hits and set(_hits[0]) == {"time", "type", "emotion", "importance", "excerpt"}
      and 0 < len(_hits[0]["excerpt"]) <= 100, str(_hits[0])[:120])
_long_hits = _at.search_events(main.store, type="chat_assistant", q="特别长的消息")
check("search_events：超长 payload 摘录截断到 100 字",
      len(_long_hits) == 1 and len(_long_hits[0]["excerpt"]) == 100,
      str([len(h["excerpt"]) for h in _long_hits]))
check("search_events：days=1 挡住 25h 前的行、days=2 放行（同 type 过滤防挤出 limit 窗）",
      not any("二十小时五" in h["excerpt"]
              for h in _at.search_events(main.store, days=1, type="event_summary", limit=10))
      and any("二十小时五" in h["excerpt"]
              for h in _at.search_events(main.store, days=2, type="event_summary", limit=10)))
check("search_events：limit 默认 5", len(_at.search_events(main.store, type="game_end")) == 5,
      str(len(_at.search_events(main.store, type="game_end"))))
check("search_events：limit 上限 10（传 999 也只 10 条）",
      len(_at.search_events(main.store, type="game_end", limit=999)) == 10)
check("search_events：非枚举 emotion 宁空勿错",
      _at.search_events(main.store, emotion="狂喜") == [])
_out = asyncio.run(execute_tool("search_events", '{"type": "game_end"}',
                                reader=main.reader, search_manager=None,
                                store=main.store))
check("search_events：execute_tool 分支走 store（game_end 恰 5 条默认）",
      _json.loads(_out)["hits"][0]["type"] == "game_end"
      and len(_json.loads(_out)["hits"]) == 5, _out[:100])

# ---- invite_game：发起 / pending 守卫 / 冷却 / 非法桌种 / 回应后走 open_game 链 ----
class _PushSpy:
    def __init__(self):
        self.sent = []

    async def __call__(self, type_, payload):
        self.sent.append((type_, payload))


async def _invite_paths():
    spy = _PushSpy()
    _at._invite_state.update({"pending_since": 0.0, "last_sent": 0.0})
    out = await _at.invite_game(main.store, spy, "Blackjack", config=main.config)
    check("invite_game：发起成功立即返回已发出邀约（game 归一化小写）",
          out.get("status") == "已发出邀约" and out.get("game") == "blackjack", str(out))
    check("invite_game：proactive_message 推送带 action/game（复用既有邀约气泡）",
          len(spy.sent) == 1 and spy.sent[0][0] == "proactive_message"
          and spy.sent[0][1].get("action") == "invite_game"
          and spy.sent[0][1].get("game") == "blackjack", str(spy.sent))
    check("invite_game：邀约消息已落库且 message_id 回传",
          spy.sent[0][1].get("message_id") and main.reader.query_one(
              "SELECT id, role FROM messages WHERE id=?",
              (spy.sent[0][1]["message_id"],))["role"] == "assistant", "")
    out2 = await _at.invite_game(main.store, spy, "match3", config=main.config)
    check("invite_game：pending 未回应拒绝再邀且不推送",
          "error" in out2 and len(spy.sent) == 1, str(out2))
    _at.clear_invite_pending()
    out3 = await _at.invite_game(main.store, spy, "match3", config=main.config)
    check("invite_game：冷却期内拒绝（清了 pending 也不行）",
          "error" in out3 and "冷却" in out3["error"], str(out3))
    _at._invite_state["last_sent"] -= 61.0
    out4 = await _at.invite_game(main.store, spy, "match3", config=main.config)
    check("invite_game：冷却过后可再邀约（第二轮推送到位）",
          out4.get("status") == "已发出邀约" and len(spy.sent) == 2, str(out4))
    out5 = await _at.invite_game(main.store, spy, "gomoku", config=main.config)
    check("invite_game：非法桌种拒绝且枚举可读",
          "error" in out5 and "blackjack" in out5["error"], str(out5))


asyncio.run(_invite_paths())

# ---- A4 游戏修复批：邀约链四处口径统一派生 GAME_NAMES（工具侧） ----
# 旧工具枚举写六桌且别名词 match2048 与注册键 "2048" 不一致——模型照描述传参
# 反被 invite_game 的 GAME_REGISTRY 守卫拒绝；现枚举照 rivalry 单源派生。
from games.base import GAME_REGISTRY as _REG  # noqa: E402
from games.rivalry import GAME_NAMES as _GN, INVITE_GAMES as _IG  # noqa: E402
from proactive import decider as _decider  # noqa: E402

_invite_tool = next(t for t in _defs if t["function"]["name"] == "invite_game")
_game_desc = _invite_tool["function"]["parameters"]["properties"]["game"]["description"]
check("invite_game 工具枚举五桌齐且键名=注册键（照描述传参必被接受）",
      all(f"{k}({v})" in _game_desc for k, v in _GN.items())
      and all(k in _REG for k in _GN)
      and "match2048" not in _game_desc, _game_desc)
check("四处一致：config 默认/decider 校验集/GAME_NAMES/工具描述同一五桌",
      set(DEFAULT_CONFIG["proactive"]["invite_games"]) == set(_GN)
      and set(_IG) == set(_GN) and set(_decider._GAMES) == set(_GN),
      str(sorted(_GN)))
_at._invite_state.update({"pending_since": 0.0, "last_sent": 0.0})
_spy_fish = _PushSpy()
_out_fish = asyncio.run(execute_tool(
    "invite_game", '{"game": "fishing"}', reader=main.reader, search_manager=None,
    store=main.store, push_ws=_spy_fish, config=main.config))
check("execute_tool invite_game：钓鱼桌端到端可约（新桌进枚举后走真实链路）",
      _json.loads(_out_fish).get("status") == "已发出邀约"
      and _spy_fish.sent[0][1].get("game") == "fishing", _out_fish[:100])
_out_alias = asyncio.run(execute_tool(
    "invite_game", '{"game": "match2048"}', reader=main.reader, search_manager=None,
    store=main.store, push_ws=_PushSpy(), config=main.config))
check("execute_tool invite_game：别名词 match2048 仍被注册表守卫拒（枚举已无此词）",
      "未知桌种" in _json.loads(_out_alias).get("error", ""), _out_alias[:100])


class _ClientSpyWS:
    """塞进 ws_bus._CLIENTS 的假前端：验证 accept 后 open_game 广播（sender 可 fake）。"""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


async def _accept_flow():
    # 模拟她工具发起后 pending 在途 → 用户点「来一局」→ 既有 handler 回应
    _at._invite_state.update({"pending_since": _time.monotonic(),
                              "last_sent": _time.monotonic()})
    await h_invite_accept(FakeWS(), {"game": "blackjack"})


_spy_client = _ClientSpyWS()
_ws_bus._CLIENTS.add(_spy_client)
try:
    asyncio.run(_accept_flow())
finally:
    _ws_bus._CLIENTS.discard(_spy_client)
_og = [m for m in _spy_client.sent if m.get("type") == "open_game"]
check("invite_accept：既有链路广播 open_game 开游戏窗（工具复用同一出口）",
      len(_og) == 1 and _og[0]["payload"].get("game") == "blackjack",
      str([m.get("type") for m in _spy_client.sent]))
check("invite_accept：回应气泡 action=invite_accept 照旧",
      any(m.get("type") == "proactive_message"
          and (m.get("payload") or {}).get("action") == "invite_accept"
          for m in _spy_client.sent),
      str([m.get("type") for m in _spy_client.sent]))
check("invite_accept：清 pending（工具下一轮邀约放行）",
      _at._invite_state["pending_since"] == 0.0)

# ---- delegate：路由 getter / purpose 入账 / 每回合限 1 / 超时截断 / 总闸 / 截 800 ----
class _DelegateModel:
    def __init__(self, reply="要点一\n要点二"):
        self.reply = reply
        self.calls = []

    @property
    def model_name(self):
        return "fake-delegate"

    async def complete(self, messages, **kw):
        self.calls.append({"messages": messages, **kw})
        return self.reply


async def _delegate_paths():
    m = _DelegateModel()
    _at.begin_turn()
    out = await execute_tool("delegate", '{"task": "把聊天里提到的搬家注意事项整理成要点"}',
                             reader=main.reader, search_manager=None,
                             config=main.config, memory_model_getter=lambda: m)
    data = _json.loads(out)
    check("delegate：路由 memory_model_getter 且结果返回",
          data.get("result") == "要点一\n要点二", out[:80])
    check("delegate：complete purpose=杂务委派（入账可归因）",
          m.calls and m.calls[0].get("purpose") == "杂务委派", str(m.calls))
    sysm = m.calls[0]["messages"][0]["content"]
    userm = m.calls[0]["messages"][1]["content"]
    check("delegate：固定幕后助理 system（要点式≤300字）",
          "助理" in sysm and "要点" in sysm and "300" in sysm, sysm[:60])
    check("delegate：user=任务+时段级时间（无分钟级）",
          userm.startswith("任务：把聊天里提到的搬家注意事项")
          and bool(re.search(r"当前时间：\d{4}-\d{2}-\d{2} [^\s:]+$", userm)), userm[:90])
    out2 = await execute_tool("delegate", '{"task": "再办一件"}',
                              reader=main.reader, search_manager=None,
                              config=main.config, memory_model_getter=lambda: m)
    check("delegate：每回合限 1 次（第二次直接回额度已用、模型零调用）",
          "本回合委派额度已用" in out2 and len(m.calls) == 1, out2[:80])


asyncio.run(_delegate_paths())


class _SlowDelegate(_DelegateModel):
    async def complete(self, messages, **kw):
        await asyncio.sleep(5)
        return "太晚了"


_long = _DelegateModel(reply="长" * 900)
main.config.update({"agent": {"delegate": {"timeout_s": 0.2}}})
_at.begin_turn()
_out_slow = asyncio.run(execute_tool(
    "delegate", '{"task": "慢活"}', reader=main.reader, search_manager=None,
    config=main.config, memory_model_getter=lambda: _SlowDelegate()))
check("delegate：超时截断转错误 JSON（绝不挂主链）",
      '"error"' in _out_slow and "TimeoutError" in _out_slow, _out_slow[:80])
main.config.update({"agent": {"delegate": {"timeout_s": 25}}})
_at.begin_turn()
_out_long = asyncio.run(execute_tool(
    "delegate", '{"task": "写长文"}', reader=main.reader, search_manager=None,
    config=main.config, memory_model_getter=lambda: _long))
check("delegate：输出截 800 字",
      len(_json.loads(_out_long).get("result") or "") == 800, str(len(_out_long)))
main.config.update({"agent": {"delegate": {"enabled": False}}})
_at.begin_turn()
_out_off = asyncio.run(execute_tool(
    "delegate", '{"task": "x"}', reader=main.reader, search_manager=None,
    config=main.config, memory_model_getter=lambda: _DelegateModel()))
check("delegate：总闸 enabled=False 拒绝且模型零调用",
      "未开启" in _out_off, _out_off[:80])
main.config.update({"agent": {"delegate": {"enabled": True}}})
_at.begin_turn()
_out_nomodel = asyncio.run(execute_tool(
    "delegate", '{"task": "x"}', reader=main.reader, search_manager=None,
    config=main.config, memory_model_getter=lambda: None))
check("delegate：getter 给不出模型转错误 JSON",
      '"error"' in _out_nomodel, _out_nomodel[:80])

# ---- 工具环集成：handle_chat 一轮 delegate（begin_turn 重置额度 + 回灌）----
main.config.update({"agent": {"enabled": True, "max_steps": 3, "timeout_s": 45}})
_deleg_model = ScriptFakeModel([
    [("tool", "delegate", '{"task": "整理明天要说的话"}')],
    [("text", "我准备好啦")],
])
_owner.chat_model = _deleg_model
_ws5 = FakeWS()
asyncio.run(main.handle_chat(_ws5, "帮我准备一下明天要说的话"))
_done5 = _ws5.sent[-1]["payload"]
check("工具环 delegate：第二轮正文收尾", _done5.get("full_text") == "我准备好啦",
      str(_done5.get("full_text")))
check("工具环 delegate：tool 结果回灌含委派结果",
      len(_deleg_model.calls) >= 2
      and any(m["role"] == "tool" and "ok" in str(m.get("content"))
              for m in _deleg_model.calls[1]["messages"]),
      str([m.get("role") for m in _deleg_model.calls[1]["messages"]]))
asyncio.run(asyncio.sleep(0))

# ---------- N5（2026-10-06）every 档确认产品可达：两路径共用同一弹窗链 ----------
# 修复前：工具路径 NeedConfirm 直接回拒绝文案（指路不存在的设置项），every 档
# 只有手编 config 才能开启且体验断裂；修复后与分流路径 _run_search_flow 同款：
# push search_confirm + 登记 Future + await 回答，拒绝文案仅作兜底。
from app import chat_pipeline as _cpi  # noqa: E402
from app.routers.data import h_search_confirm_ack  # noqa: E402
from search.manager import NeedConfirm as _NeedConfirm  # noqa: E402


class _ConfirmSearchStub:
    """every 档替身搜索器：未带 _confirmed 一律抛 NeedConfirm（与 manager.execute
    search/manager.py:352 同约定），确认后重跑返回成功结果。"""

    def __init__(self):
        self.calls = []

    async def execute(self, trigger):
        self.calls.append(dict(trigger))
        if not trigger.get("_confirmed"):
            raise _NeedConfirm("将联网查询「天气」，搜索词/网址会发往对应服务")
        return {"status": "ok", "kind": "search",
                "query": trigger.get("query", ""), "content": "今天大晴天"}


async def _tool_confirm_out(ok):
    """工具路径：patch chat_pipeline._ask_search_confirm 的回答 → execute_tool
    返回值 + 搜索器调用轨迹（惰性导入按调用时取模块属性，patch 可达）。"""
    stub = _ConfirmSearchStub()
    got = []
    real = _cpi._ask_search_confirm

    async def _answer(description, timeout=120.0):
        got.append(description)
        return ok

    _cpi._ask_search_confirm = None if ok is None else _answer
    try:
        out = await execute_tool("web_search", '{"query": "天气"}',
                                 reader=main.reader, search_manager=stub,
                                 config=main.config)
    finally:
        _cpi._ask_search_confirm = real
    return out, stub, got


# ---- 工具路径：NeedConfirm → 弹窗问询 → 同意重跑 / 拒绝兜底 / 链不可用兜底 ----
_out_yes, _stub_yes_t, _got_yes = asyncio.run(_tool_confirm_out(True))
check("N5 工具路径：every 档弹窗问询且 NeedConfirm 描述原样透传",
      len(_got_yes) == 1 and "联网查询" in _got_yes[0], str(_got_yes))
check("N5 工具路径：同意 → 带 _confirmed 重跑、结果回模型（status ok + 正文）",
      len(_stub_yes_t.calls) == 2 and _stub_yes_t.calls[1].get("_confirmed") is True
      and _json.loads(_out_yes).get("status") == "ok"
      and "大晴天" in _json.loads(_out_yes).get("content", ""), _out_yes[:80])

_out_no, _stub_no_t, _got_no = asyncio.run(_tool_confirm_out(False))
check("N5 工具路径：拒绝 → 不重跑、旧拒绝文案仅作兜底",
      len(_got_no) == 1 and len(_stub_no_t.calls) == 1
      and "联网搜索需要用户先在设置里确认授权" in _json.loads(_out_no).get("error", ""),
      _out_no[:80])

_out_none, _stub_none_t, _got_none = asyncio.run(_tool_confirm_out(None))
check("N5 工具路径：确认链不可用 → 兜底文案、绝不炸主链",
      _got_none == [] and len(_stub_none_t.calls) == 1
      and "error" in _json.loads(_out_none), _out_none[:80])

# ---- 工具预算：every 档 web_search 要等人点弹窗，外层 wait_for 上限须放宽 ----
check("N5 tool_timeout：once 档 web_search 维持 15s（不弹窗）",
      _at.tool_timeout("web_search", main.config) == 15.0)
main.config.update({"search": {"confirm_mode": "every"}})
check("N5 tool_timeout：every 档 web_search 走确认预算 140s（否则外层 15s 掐死弹窗）",
      _at.tool_timeout("web_search", main.config) == 140.0)
check("N5 tool_timeout：web_search 无配置回落 15s",
      _at.tool_timeout("web_search", None) == 15.0)
main.config.update({"search": {"confirm_mode": "once"}})

# ---- 分流路径（_run_search_flow）：真确认链端到端（push → ack 处理器 → 重跑/兜底） ----
_sm_backup = _owner.search_manager


async def _routing_confirm(ok):
    stub = _ConfirmSearchStub()
    spy = _ClientSpyWS()
    _owner.search_manager = stub
    _ws_bus._CLIENTS.add(spy)

    async def _responder():
        # 模拟前端：收到 search_confirm 弹窗 → 走真实 search_confirm_ack 处理器回填
        for _ in range(300):
            for m in spy.sent:
                if m.get("type") == "search_confirm":
                    await h_search_confirm_ack(
                        FakeWS(), {"token": m["payload"]["token"], "ok": ok})
                    return
            await asyncio.sleep(0.01)

    try:
        await asyncio.wait_for(
            asyncio.gather(_cpi._run_search_flow({"kind": "search", "query": "天气"}),
                           _responder()), 15)
    finally:
        _ws_bus._CLIENTS.discard(spy)
        _owner.search_manager = _sm_backup
    return spy, stub


_spy_yes_r, _stub_yes_r = asyncio.run(_routing_confirm(True))
_sc_yes = [m for m in _spy_yes_r.sent if m.get("type") == "search_confirm"]
_sd_yes = [m for m in _spy_yes_r.sent if m.get("type") == "search_done"]
check("N5 分流路径：every 档广播 search_confirm（token+描述，与工具路径同一弹窗 UI）",
      len(_sc_yes) == 1 and _sc_yes[0]["payload"].get("token")
      and "联网查询" in (_sc_yes[0]["payload"].get("description") or ""),
      str(_spy_yes_r.sent)[:160])
check("N5 分流路径：同意 → 带 _confirmed 重跑且 search_done ok 气泡",
      len(_stub_yes_r.calls) == 2 and _stub_yes_r.calls[1].get("_confirmed") is True
      and len(_sd_yes) == 1 and _sd_yes[0]["payload"].get("status") == "ok"
      and "大晴天" in _sd_yes[0]["payload"].get("content", ""),
      str(_stub_yes_r.calls))

_spy_no_r, _stub_no_r = asyncio.run(_routing_confirm(False))
_sd_no = [m for m in _spy_no_r.sent if m.get("type") == "search_done"]
check("N5 分流路径：拒绝 → 不重跑、blocked 口语气泡（S4 无静默）",
      len(_stub_no_r.calls) == 1 and len(_sd_no) == 1
      and _sd_no[0]["payload"].get("status") == "blocked"
      and "先不搜了" in _sd_no[0]["payload"].get("content", ""), str(_sd_no)[:160])
check("N5 确认注册表无残留 Future（finally 必清，不泄漏）",
      _cpi._SEARCH_CONFIRMS == {}, str(_cpi._SEARCH_CONFIRMS))

# ---------- N7（2026-10-06）停止生成：chat_stop → Task.cancel → chat_done{aborted} ----------
# 修复前：handle_chat 被分发循环内联 await 占线，同一连接里 chat_stop 排队永不到达，
# 且长流期间前端看门狗被 chunk 续命、输入框无停止键——用户最长干等数分钟。
# 修复后：生成进 _ACTIVE_CHAT_TASKS 后台任务（按 scope 分键），chat_stop 取消该
# scope 任务；取消路径推 chat_done{aborted:true}，半截文本不落库（前端流式缓冲保留）。
from app.routers.chat import h_chat, h_chat_stop  # noqa: E402


class _SlowForeverModel:
    """首个 chunk 后挂起的假模型：模拟长流（chunk 持续续命看门狗、永不到 done）。"""

    name = "fake-slow-forever"
    supports_tools = False

    @property
    def model_name(self):
        return self.name

    def __init__(self):
        self.streams = 0

    async def chat_stream(self, messages, on_reasoning=None, tools=None,
                          tool_calls_acc=None):
        self.streams += 1
        yield "别急，我话还没说完——"
        await asyncio.sleep(3600)

    async def complete(self, messages, **kw):
        return "ok"


async def _wait_for(ws, pred, ticks=500):
    for _ in range(ticks):
        hit = [m for m in ws.sent if pred(m)]
        if hit:
            return hit
        await asyncio.sleep(0.01)
    return []


async def _n7_stop_paths():
    # thought 裁切器关掉：假模型不带【说】标记，关闸 chunk 才会即时上屏（真实长流同理）
    main.config.update({"thought": {"enabled": False}})
    _slow = _SlowForeverModel()
    _owner.chat_model = _slow
    _stop_ws = FakeWS()

    # 真实 WS 入口：h_chat 进后台任务（处理器立即返回，分发循环不再被占死）
    await h_chat(_stop_ws, {"message": "慢慢说，别停"})
    _chunks = await _wait_for(_stop_ws, lambda m: m.get("type") == "chat_chunk")
    check("N7 长流进行中：chunk 已流式上屏（生成真在跑）", bool(_chunks),
          str([m.get("type") for m in _stop_ws.sent]))
    check("N7 用户消息照常落库回执（chat_ack 先于停止）",
          any(m.get("type") == "chat_ack" for m in _stop_ws.sent),
          str([m.get("type") for m in _stop_ws.sent]))

    # scope 分键：牌桌 chat_stop 摸不到主聊天任务（搜索/游戏后台任务不在表内，同源隔离）
    check("N7 牌桌 scope chat_stop 不波及主聊天任务",
          _cpi.cancel_active_chat("game") is False
          and not _cpi._ACTIVE_CHAT_TASKS["main"].done())
    # 主聊天 chat_stop 命中取消表 → Task.cancel
    _task = _cpi._ACTIVE_CHAT_TASKS.get("main")
    check("N7 chat_stop 命中取消表（返回 True）",
          _cpi.cancel_active_chat(None) is True)
    try:
        if _task is not None:
            # 等取消真正落底：被取消任务 raise CancelledError；shield 防超时
            # 兜底顺手把任务杀掉（那会让 cancelled 断言假绿），超时只记红
            await asyncio.wait_for(asyncio.shield(_task), 8)
    except asyncio.CancelledError:
        pass
    except asyncio.TimeoutError:
        check("N7 后台任务 8s 内未终止（取消未生效）", False, "timeout")
    check("N7 后台任务真正终止（cancelled=True）",
          _task is not None and _task.cancelled(), str(_task))
    _dones = [m for m in _stop_ws.sent if m.get("type") == "chat_done"]
    check("N7 取消路径推 chat_done(aborted=true)",
          len(_dones) == 1 and _dones[0]["payload"].get("aborted") is True
          and _dones[0]["payload"].get("scope") is None,
          str(_dones))
    check("N7 aborted 包不带正文且无 message_id（半截不落库，前端拿流式缓冲保留）",
          _dones and _dones[0]["payload"].get("full_text") == ""
          and _dones[0]["payload"].get("message_id") is None, str(_dones))
    check("N7 半截正文确未落库",
          main.reader.query_one(
              "SELECT id FROM messages WHERE content LIKE '别急，我话还没说完%'") is None)
    check("N7 收尾后取消表已清（二次 stop 落空，供兜底包路径）",
          _cpi._ACTIVE_CHAT_TASKS.get("main") is None
          and _cpi.cancel_active_chat(None) is False)

    # 空点 stop（竞态：正常收尾已在路上）：处理器兜底推空 aborted 包保证解锁
    _idle_ws = FakeWS()
    await h_chat_stop(_idle_ws, {})
    _idle_done = [m for m in _idle_ws.sent if m.get("type") == "chat_done"]
    check("N7 空点 chat_stop：兜底推 aborted 包（解锁保证，无任务可杀）",
          len(_idle_done) == 1 and _idle_done[0]["payload"].get("aborted") is True
          and _idle_done[0]["payload"].get("full_text") == "", str(_idle_ws.sent))

    # 停完复用：新一轮生成照常端到端（后台任务壳可重入，无残留状态）
    _owner.chat_model = ScriptFakeModel([[("text", "停完接着聊")]])
    _next_ws = FakeWS()
    await h_chat(_next_ws, {"message": "停完接着聊"})
    _next_done = await _wait_for(
        _next_ws, lambda m: m.get("type") == "chat_done"
        and m["payload"].get("message_id") is not None)
    check("N7 停止后新一轮照常完成（full_text+message_id 正常收尾）",
          bool(_next_done) and _next_done[-1]["payload"].get("full_text") == "停完接着聊",
          str([m.get("type") for m in _next_ws.sent]))


asyncio.run(_n7_stop_paths())
asyncio.run(asyncio.sleep(0.05))

# ---------- 她自助记世界书（add_worldbook_entry，W §2.8） ----------
import agent_tools as _at2  # noqa: E402


def _wb_call(**kw):
    return _json.loads(asyncio.run(execute_tool(
        "add_worldbook_entry", _json.dumps(kw, ensure_ascii=False),
        reader=main.reader, search_manager=None, worldbook=main.worldbook)))


_at2.begin_turn()
_r1 = _wb_call(name="煮米", content="煮米就是猪咪，是用户给猪咪起的外号",
               keys=["煮米"])
check("关键词条目记下（煮米=猪咪）",
      _r1.get("status") == "已记下" and _r1.get("trigger") == "关键词：煮米",
      str(_r1)[:120])
_text, _trace = main.worldbook.match("今天煮米真可爱")
check("下轮发煮米即注入该知识",
      "猪咪" in _text and any(t["name"] == "煮米" and t["injected"] for t in _trace),
      _text[:80])
_r2 = _wb_call(name="别的", content="别的知识", keys=["别的"])
check("同回合第二条被限（每回合限1条）", "error" in _r2 and "下回合" in _r2["error"],
      str(_r2)[:80])
_at2.begin_turn()
_r3 = _wb_call(name="煮米", content="煮米是猪咪的新叫法，以前叫小猪",
               keys=["煮米", "小猪"])
check("同名条目走更新不另起行",
      _r3.get("status") == "已更新" and _r3.get("id") == _r1.get("id"),
      str(_r3)[:120])
_at2.begin_turn()
_r4 = _wb_call(name="换个名", content="煮米是猪咪的新叫法，以前叫小猪",
               keys=["换个名"])
check("同内容条目复用旧行", _r4.get("status") == "已记过"
      and _r4.get("id") == _r1.get("id"), str(_r4)[:120])
_at2.begin_turn()
_r5 = _wb_call(name="常驻 fact", content="用户每天早上七点起床", constant=True)
check("常驻条目免关键词记下", _r5.get("status") == "已记下"
      and _r5.get("trigger") == "常驻", str(_r5)[:120])
_t2, _ = main.worldbook.match("今天天气真好")
check("常驻条目每轮都注入", "七点起床" in _t2, _t2[:80])
_at2.begin_turn()
_r6 = _wb_call(name="", content="空名", keys=["空"])
check("空名称被拒", "error" in _r6, str(_r6)[:80])
_at2.begin_turn()
_r7 = _wb_call(name="无键", content="没有关键词也不是常驻")
check("无关键词非“常驻被拒", "error" in _r7 and "关键词" in _r7["error"],
      str(_r7)[:80])
_r8 = _json.loads(asyncio.run(execute_tool(
    "add_worldbook_entry", '{"name":"x","content":"y","keys":["y"]}',
    reader=main.reader, search_manager=None)))
check("worldbook 未注入报 error 不抛错", "error" in _r8, str(_r8)[:80])
_src = main.reader.query_one(
    "SELECT source FROM worldbook_entries WHERE id=?", (_r1.get("id"),))
check("她记的条目 source='assistant'（面板标✎她记的）",
      _src and _src["source"] == "assistant", str(_src))

# ---------- 10-15 搜索意图判定入口：_resolve_search_trigger（带上文 / 兜底一律不搜） ----------
# 病根：旧规则把触发词后面的残渣当查询词（我说搜索吧 → 查「吧」）。现在线索词只做预筛，
# 分流入口先推状态条，再由杂务模型带上文判「要不要搜 / 搜什么词」；判不搜 / 失败 / 超时
# → 返回 None（消息照常走主链，无空泡、无静默）。


class _JudgeSMStub:
    """只实现 judge_intent 的搜索器替身：记下被问的消息与上文，按剧本返回或抛错。"""

    def __init__(self, out=None, boom=False):
        self.out = out
        self.boom = boom
        self.seen = []

    async def judge_intent(self, text, context=None):
        self.seen.append((text, list(context or [])))
        if self.boom:
            raise RuntimeError("judge 炸了")
        return dict(self.out) if self.out else None


_JUDGE_SM_BK = _cpi.C.search_manager
_ENABLED_BK = _cpi.C.config.get("search.enabled", False)


async def _resolve_round(stub, text="我说搜索吧", enabled=True):
    spy = _ClientSpyWS()
    _ws_bus._CLIENTS.add(spy)
    _cpi.C.search_manager = stub
    _cpi.C.config.update({"search": {"enabled": enabled}})
    try:
        out = await asyncio.wait_for(_cpi._resolve_search_trigger(text, None), 10)
    finally:
        _ws_bus._CLIENTS.discard(spy)
        _cpi.C.search_manager = _JUDGE_SM_BK
        _cpi.C.config.update({"search": {"enabled": _ENABLED_BK}})
    return out, [m for m in spy.sent if m.get("type") == "search_status"]


# 上文进判定：先落两行主聊天消息（「搜索吧」要查什么只可能藏在这里）
_cpi.C.store.insert_message("user", "上海明天天气怎么样")
_cpi.C.store.insert_message("assistant", "上海明天多云，挺热的。")

_stub_yes = _JudgeSMStub({"kind": "search", "query": "上海 天气"})
_out_yes, _ss_yes = asyncio.run(_resolve_round(_stub_yes))
check("判定入口：判为搜 → 用模型给的独立 query（不是「吧」）",
      _out_yes == {"kind": "search", "query": "上海 天气"}, str(_out_yes))
check("判定入口：先推状态条让她的思考可见（未完成态）",
      len(_ss_yes) == 1 and _ss_yes[0]["payload"]["done"] is False
      and "我想想" in _ss_yes[0]["payload"]["text"], str(_ss_yes))
check("判定入口：带上文（近期对话行进 prompt，我=用户 她=助手）",
      bool(_stub_yes.seen) and "上海明天天气" in "".join(_stub_yes.seen[0][1])
      and any(line.startswith("我：") for line in _stub_yes.seen[0][1]),
      str(_stub_yes.seen)[:160])

_stub_no = _JudgeSMStub(None)
_out_no, _ss_no = asyncio.run(_resolve_round(_stub_no))
check("判定入口：判为不搜 → None（交回主链，主模型可自主调 web_search）",
      _out_no is None, str(_out_no))
check("判定入口：判为不搜 → 状态条即时撤回（done=true）",
      len(_ss_no) == 2 and _ss_no[-1]["payload"]["done"] is True, str(_ss_no))

_stub_boom = _JudgeSMStub(boom=True)
_out_boom, _ss_boom = asyncio.run(_resolve_round(_stub_boom))
check("判定入口：判定炸了 → 一律不搜、不炸主链、状态条撤回",
      _out_boom is None and bool(_ss_boom) and _ss_boom[-1]["payload"]["done"] is True,
      f"{_out_boom} {_ss_boom}")

_stub_off = _JudgeSMStub({"kind": "search", "query": "不该走到这"})
_out_off, _ss_off = asyncio.run(_resolve_round(_stub_off, enabled=False))
check("判定入口：总闸关 → 不花判定调用直通搜索流（她口语说明先不连网，S5）",
      _out_off == {"kind": "search", "query": "我说搜索吧"}
      and _stub_off.seen == [] and _ss_off == [],
      f"{_out_off} {_stub_off.seen} {_ss_off}")

# ---------- 10-15 用户行内表情落库：_user_stored_content / _deinline_stickers ----------
# 用户点表情面板把 [表情:名字] 插在文字中间（2026-10-15 用户定案：表情要能像正常
# 聊天软件一样混在正文里）→ 落库正文换成行内占位符（前端画成跟文字混排的小表情）；
# 重发时再还原成协议标记（模型视野里不出现磁盘路径）。
_cpi.C.stickers.add_file("测试笑", "/images/stickers/测试笑.png", "测试用", "user_upload")
check("用户行内表情：正文标记按原位解析成占位符（不再只能当图片堆气泡头部）",
      _cpi._user_stored_content("a[表情:测试笑]可是有点") ==
      "a[[stk:/images/stickers/测试笑.png]]可是有点",
      repr(_cpi._user_stored_content("a[表情:测试笑]可是有点")))
check("用户行内表情：牌桌上不解析（游戏窗是 Godot 壳，不认占位符）",
      _cpi._user_stored_content("a[表情:测试笑]b", game=True) == "a[表情:测试笑]b")
check("用户行内表情：库里没有的名字原样保留当文字",
      _cpi._user_stored_content("嘿[表情:库里没有]") == "嘿[表情:库里没有]")
check("重发/历史：占位符还原成协议标记（不把 /images 路径喂给模型）",
      _cpi._deinline_stickers("[[stk:/images/stickers/测试笑.png]]你好") == "[表情:测试笑]你好"
      and _cpi._deinline_stickers("") == "")

# ---------- 12-17 识图提示文本（带图消息轮内提示，用户提案） ----------
check("识图提示：命中单图 → 点名【xx】+总次数/近7天次数+免再收藏",
      _cpi._image_sticker_hint([{"name": "奶猫", "use_count": 4, "recent_count": 2}], 1)
      == "（这张图就是你表情库里的【奶猫】（你一共用过 4 次，最近 7 天用过 2 次）。"
         "它已经是你的表情了，不用再收藏；想甩这张图，直接写 [表情:名字] 就行。）",
      repr(_cpi._image_sticker_hint([{"name": "奶猫", "use_count": 4, "recent_count": 2}], 1)))
_h2 = _cpi._image_sticker_hint([None, {"name": "笑", "use_count": 0, "recent_count": 0}], 2)
check("识图提示：多图按张编号、未用过写你还没用过、未命中跳过",
      "第2张图就是你表情库里的【笑】" in _h2 and "你还没用过" in _h2
      and "第1张图" not in _h2 and _cpi._image_sticker_hint([None, None], 2) == "")

print(f"\n===== agent: {PASS} passed, {FAIL} failed =====")
sys.exit(1 if FAIL else 0)
