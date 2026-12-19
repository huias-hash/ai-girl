"""情感状态单元测试（03 §3.7 P1 / D4，2026-09-09；批5 G3 情绪漂移 2026-09-23）。

运行：python tests/test_emotion.py
覆盖：五维默认/apply 钳制与非法维度忽略/parse_emotion_deltas（JSON 噪声/越界
钳制/垃圾输入）/读时回归基线（半衰期）/search_boost（loneliness/curiosity 抬升
与 2× 上限）/prompt_hint（冷淡/亲密/想你三建议）；
批5 G3：apply_event（drift 配置读取/嵌套键/维度覆盖/未知键/双闸 no-op）、
regressed() 纯函数（衰减单调/收敛/半衰期参数）、原子自增极值钳制、
并发原子性、apply_event 叠加（分层幂等契约）；
批A（2026-10-01）：事件情绪标签——normalize_emotion 枚举归一（五值恒等/
轻度包裹救回/非枚举 None）、judge 顺风车链路打标（_parse_judge_extras
emotion 键 → _tag_round_emotion 写回两行 events）、失败/非枚举/缺失不打标、
两行同标、id 缺失跳过、store.search_events 组合过滤；
N6（2026-10-06）：搜索分流轮补事件与情绪打标——_run_search_flow 结果气泡
补 emit chat_assistant（actor='assistant'）+ 段末判定 _run_round_judge
顺风车打标/五维增量（主链同口径：prompt 注入枚举行/垃圾不打标/失败仅
warning 不影响气泡/总闸关零调用但事件照落/all_failed 兜底文案同样有事件/
重发轮 ev_user_id=None 只打 assistant 行）。
零出网、零 LLM（judge 链路用真 Store + 假 raw，直调辅助函数；搜索轮端到端
用真 events/store + 假搜索器/假 judge）。
"""
import os
import sys
import tempfile
import threading

# 必须先于 import app.composition（judge 链路段内延迟 import）：预置数据目录
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="aigirl_emo_comp_"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from emotion import (EmotionManager, parse_emotion_deltas,  # noqa: E402
                     regressed, search_boost_value, BASELINES, DIMS,
                     EMOTION_LABELS, normalize_emotion)
from persona import PersonaManager           # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


def make_env():
    tmp = tempfile.mkdtemp(prefix="aigirl_emo_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    persona = PersonaManager(os.path.join(tmp, "personas"))
    return EmotionManager(cfg, writer, reader, persona), reader


def main():
    print("[emotion]")
    emo, reader = make_env()

    # 默认中位
    s = emo.state()
    check("默认基线", abs(s["happiness"] - 0.6) < 0.01 and abs(s["loneliness"] - 0.3) < 0.01)

    # apply：叠加 + 钳制 [0,1]
    emo.apply({"happiness": 0.5, "loneliness": 0.6})
    s = emo.state()
    check("apply 叠加", abs(s["happiness"] - 1.0) < 0.01
          and abs(s["loneliness"] - 0.9) < 0.01, str(s))
    emo.apply({"happiness": 5.0, "affection": -9.0})
    s = emo.state()
    check("apply 越界钳到 [0,1]", s["happiness"] == 1.0 and s["affection"] == 0.0, str(s))

    # 非法维度/垃圾增量忽略
    emo.apply({"anxiety": 0.5, "curiosity": "abc"})
    s = emo.state()
    check("非法维度/值忽略", "anxiety" not in s and abs(s["curiosity"] - 0.5) < 0.01)

    # parse_emotion_deltas
    d = parse_emotion_deltas('前置噪声 {"happiness": 0.2, "loneliness": -0.9, "mood": 1} 后缀')
    check("parse：提取+越界钳制+未知键忽略",
          abs(d.get("happiness", 0) - 0.2) < 1e-6 and d.get("loneliness") == -0.3
          and "mood" not in d, str(d))
    check("parse：垃圾输入空 dict", parse_emotion_deltas("我不是 JSON") == {})

    # search_boost：loneliness 0.9 / curiosity 0.5 → 1 + 0.4*2 = 1.8
    b = emo.search_boost()
    check("boost loneliness 抬升", abs(b - 1.8) < 0.01, str(b))
    emo.apply({"loneliness": -0.5, "curiosity": 0.3})  # lon 0.9→0.4（超落到低于基线取 clamp）、cur 0.5→0.8
    # loneliness: 0.9-0.5=0.4；curiosity: 0.5+0.3=0.8 → 1 + 0 + 0.1*2 = 1.2
    b = emo.search_boost()
    check("boost curiosity 抬升", abs(b - 1.2) < 0.01, str(b))
    emo.apply({"loneliness": -0.3, "curiosity": -0.3})  # 双双回到阈值下
    check("boost 回落后为 1", emo.search_boost() == 1.0)

    # prompt_hint 三建议
    emo.apply({"happiness": -0.8, "affection": 0.8, "loneliness": 0.3})
    hint = emo.prompt_hint()
    check("hint 含冷淡/亲密/想你建议", "提不起劲" in hint and "更黏" in hint and "想你" in hint)
    emo2, _ = make_env()
    check("平稳情绪 hint 无建议", "情绪平稳" in emo2.prompt_hint())

    # 总闸关闭 → hint 空
    emo2.cfg.set("emotion", "enabled", False) if hasattr(emo2.cfg, "set") else None
    # Config 无 set 接口时直接改内存字典
    emo2.cfg.data.setdefault("emotion", {})["enabled"] = False
    check("总闸关 hint 为空", emo2.prompt_hint() == "")

    # 读时回归：手工把 updated_at 拨回 12 小时前（半衰期 6h → 回归一半）
    # 此刻 happiness=0.2（上一组 apply 后），基线 0.6 → 0.6+(0.2-0.6)*0.25 = 0.5
    writer = emo.writer
    writer.execute(lambda c: c.execute(
        "UPDATE emotion_state SET updated_at=datetime('now','-12 hours')"))
    s = emo.state()
    check("12h 后向基线回归一半",
          abs(s["happiness"] - 0.5) < 0.02, str(s))

    # ---- 批5 G3：regressed() 纯函数（衰减单调 / 收敛 / half_life 参数） ----
    raw = {"happiness": 0.9, "affection": 0.45, "loneliness": 0.0,
           "curiosity": 1.0, "playfulness": 0.5}
    dists = [sum(abs(regressed(raw, h, 6.0)[k] - BASELINES[k]) for k in DIMS)
             for h in (1.0, 6.0, 24.0)]
    check("衰减单调：Δt=1/6/24h 距基线严格不增",
          dists[0] > dists[1] > dists[2], str(dists))
    r30 = regressed(raw, 30 * 6.0, 6.0)
    check("回归收敛：30×半衰期 ≈ BASELINES(±0.001)",
          all(abs(r30[k] - BASELINES[k]) < 0.001 for k in DIMS), str(r30))
    d1 = abs(regressed(raw, 6.0, 1.0)["happiness"] - BASELINES["happiness"])
    d10 = abs(regressed(raw, 6.0, 10.0)["happiness"] - BASELINES["happiness"])
    check("half_life_h 参数生效：同 Δt 下 T½=1 衰减远快于 T½=10",
          d1 < d10 and (d10 - d1) > 0.1, f"{d1:.3f} vs {d10:.3f}")
    check("search_boost_value 纯函数（2× 上限/阈值下 1.0）",
          search_boost_value(0.9, 0.5) == 1.8 and search_boost_value(0.3, 0.5) == 1.0
          and search_boost_value(1.0, 1.0) == 2.0)

    # ---- 批5 G3：apply_event 读 config（漂移方向 / 嵌套键 / 维度覆盖 / 未知键） ----
    emo3, _ = make_env()
    s0 = emo3.state()
    emo3.apply_event("game_result", outcome="win")
    s1 = emo3.state()
    check("apply_event 读 config：win hap+0.10 play+0.05",
          abs(s1["happiness"] - (s0["happiness"] + 0.10)) < 1e-6
          and abs(s1["playfulness"] - (s0["playfulness"] + 0.05)) < 1e-6, str(s1))
    emo3.apply_event("game_result", outcome="push")
    check("apply_event 空增量（push）不写入", emo3.state() == s1)
    emo3.apply_event("no_such_event")
    emo3.apply_event("game_result", outcome="unknown")
    check("apply_event 未知 key/未知 outcome 无写入", emo3.state() == s1)
    emo3.apply_event("game_result", outcome="lose")
    s3 = emo3.state()
    check("漂移方向与配置符号一致：lose hap↓ play↓",
          s3["happiness"] < s1["happiness"] and s3["playfulness"] < s1["playfulness"],
          str(s3))
    emo3.apply_event("shop_buy", happiness=0.2)
    s4 = emo3.state()
    check("apply_event 维度覆盖：shop_buy happiness=0.2 盖过 config 默认",
          abs(s4["happiness"] - (s3["happiness"] + 0.2)) < 1e-6
          and abs(s4["loneliness"] - (s3["loneliness"] - 0.05)) < 1e-6, str(s4))
    emo3.apply_event("shop_buy", happiness=None)
    s5 = emo3.state()
    check("apply_event 覆盖 None → 用 config 默认 hap+0.1 lon-0.05",
          abs(s5["happiness"] - (s4["happiness"] + 0.1)) < 1e-6
          and abs(s5["loneliness"] - (s4["loneliness"] - 0.05)) < 1e-6, str(s5))
    # reactions 键（批4 A5 迁入 emotion.drift.reactions.*）
    emo3.apply_event("reactions", kind="hug")
    s6 = emo3.state()
    check("apply_event reactions hug：hap+0.05 aff+0.02",
          abs(s6["happiness"] - (s5["happiness"] + 0.05)) < 1e-6
          and abs(s6["affection"] - (s5["affection"] + 0.02)) < 1e-6, str(s6))
    emo3.apply_event("reactions", kind="no_such_kind")
    check("apply_event reactions 未知 kind 无写入", emo3.state() == s6)

    # ---- 批5 G3：双闸 no-op ----
    emo4, _ = make_env()
    base = emo4.state()
    emo4.cfg.update({"emotion": {"drift": {"enabled": False}}})
    emo4.apply_event("moment_like")
    check("drift.enabled=false → apply_event 全 no-op", emo4.state() == base)
    emo4.cfg.update({"emotion": {"enabled": False}})
    emo4.apply_event("game_result", outcome="win")
    check("emotion.enabled=false → apply_event no-op（总闸优先）", emo4.state() == base)

    # ---- 批5 G3：极值钳制（原子自增 SQL 版，边界下沉进 SQL 同样断言） ----
    emo5, _ = make_env()
    emo5.apply({"happiness": 0.35})   # 0.6 → 0.95
    emo5.apply({"happiness": 0.2})
    check("极值钳制：raw 0.95 叠 +0.2 → 1.0", emo5.state()["happiness"] == 1.0)
    emo6, _ = make_env()
    emo6.apply({"happiness": -0.55})  # 0.6 → 0.05
    emo6.apply({"happiness": -0.2})
    check("极值钳制：raw 0.05 叠 -0.2 → 0.0", emo6.state()["happiness"] == 0.0)

    # ---- 批5 G3：并发原子性（单写队列串行 + SQL 自增，读-改-写竞态已消除） ----
    emo7, _ = make_env()
    threads = [threading.Thread(target=emo7.apply, args=({"happiness": 0.1},))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("并发 apply：两增量均生效（0.6+0.2=0.8 无丢失）",
          abs(emo7.state()["happiness"] - 0.8) < 1e-6, str(emo7.state()))
    # 分层幂等契约：apply_event 本身可叠加，"同局只漂一次"由上层守卫负责
    # （游戏结算=economy.settle 重放守卫，service 级断言在 test_rivalry）
    emo7.apply_event("invite_accept")
    a = emo7.state()
    emo7.apply_event("invite_accept")
    b = emo7.state()
    check("apply_event 两次调用可叠加（上层守卫负责幂等）",
          abs(b["happiness"] - a["happiness"] - 0.08) < 1e-6, f"{a} vs {b}")

    # ---- 批A：事件情绪标签（judge 顺风车 / 枚举归一 / 失败不打标 / 两行同标） ----
    import asyncio

    import app.chat_pipeline as cp          # noqa: E402  （连带 composition 装配，DATA_DIR 已隔离）
    from app import composition as CC       # noqa: E402

    check("normalize：五枚举恒等",
          [normalize_emotion(x) for x in EMOTION_LABELS] == list(EMOTION_LABELS))
    check("normalize：轻度包裹救回（引号/句号/空白）",
          normalize_emotion(' "开心"。 ') == "开心" and normalize_emotion("激动。") == "激动")
    check("normalize：非枚举/空/非字符串 → None",
          normalize_emotion("狂喜") is None and normalize_emotion("angry") is None
          and normalize_emotion("") is None and normalize_emotion(None) is None
          and normalize_emotion(3) is None)

    ex = cp._parse_judge_extras('{"grade": 3, "emotion": "生气"}')
    check("judge extras：emotion 入白名单", ex.get("emotion") == "生气" and ex.get("grade") == 3)
    check("judge extras：非枚举 emotion 丢弃",
          "emotion" not in cp._parse_judge_extras('{"emotion": "狂喜"}'))
    check("judge extras：垃圾输入空 dict", cp._parse_judge_extras("我不是JSON") == {})

    # judge 链路打标：emit 真两行（chat_user/chat_assistant）→ _tag_round_emotion 回填
    u = CC.events.emit("chat_user", {"message": "今天升职加薪了！"})
    a = CC.events.emit("chat_assistant", {"message": "太棒啦！"}, actor="assistant")
    label = asyncio.run(cp._tag_round_emotion(
        '{"happiness": 0.2, "emotion": "开心"}', u, a))
    check("judge 链路：标签归一返回", label == "开心", repr(label))
    tagged = CC.reader.query(
        "SELECT id, emotion FROM events WHERE id IN (?, ?) ORDER BY id", (u, a))
    check("两行同标：chat_user 与 chat_assistant 都打上",
          [(r["id"], r["emotion"]) for r in tagged] == [(u, "开心"), (a, "开心")],
          str([dict(r) for r in tagged]))

    # 失败/非枚举/缺失 → 不打标（两行保持 NULL=未打标）
    u2 = CC.events.emit("chat_user", {"message": "随便聊聊天气"})
    a2 = CC.events.emit("chat_assistant", {"message": "好呀"}, actor="assistant")
    check("失败不打标：垃圾 raw",
          asyncio.run(cp._tag_round_emotion("完全不是JSON", u2, a2)) == "")
    check("失败不打标：非枚举值",
          asyncio.run(cp._tag_round_emotion('{"emotion": "狂喜"}', u2, a2)) == "")
    check("失败不打标：缺失 emotion 键",
          asyncio.run(cp._tag_round_emotion('{"happiness": 0.1}', u2, a2)) == "")
    left = CC.reader.query_one("SELECT emotion FROM events WHERE id=?", (u2,))
    right = CC.reader.query_one("SELECT emotion FROM events WHERE id=?", (a2,))
    check("失败不打标：两行保持 NULL",
          left["emotion"] is None and right["emotion"] is None,
          f"{dict(left)} / {dict(right)}")
    check("事件 id 缺失（emit 失败/重发轮）→ 跳过不炸",
          asyncio.run(cp._tag_round_emotion('{"emotion": "平静"}', None, None)) == "平静")
    check("update_event_emotion：不存在行返回 False",
          CC.store.update_event_emotion(999999999, "开心") is False)

    # store.search_events：组合过滤（供批C search_events 工具与数据管理复用）
    hit = CC.store.search_events(type="chat_user", emotion="开心")
    check("search_events：type+emotion 过滤命中打标行",
          len(hit) == 1 and hit[0]["id"] == u, str([dict(r) for r in hit]))
    check("search_events：非枚举过滤宁空勿错",
          CC.store.search_events(emotion="狂喜") == [])
    both = CC.store.search_events(type="chat_user", emotion="开心", q="升职")
    check("search_events：q 对 payload LIKE 命中",
          len(both) == 1 and both[0]["id"] == u, str([dict(r) for r in both]))
    check("search_events：days 窗口可见刚打标行 + limit 上限 10",
          any(r["id"] == a for r in CC.store.search_events(days=1))
          and len(CC.store.search_events(limit=999)) <= 10)

    # ---- N6（2026-10-06）：搜索分流轮补事件与情绪打标 ----
    # 修复前：规则触发搜索后 handle_chat 直接 return，_post_reply_memory 不执行
    # ——结果气泡落库无 chat_assistant 事件、本轮 chat_user 行永不打标、零增量。
    import json as _jn                 # noqa: E402
    # asyncio 已在批A段引入（同在 main() 作用域内）

    from app import ws as _ws_bus      # noqa: E402
    from app import tasks as _tasks_mod  # noqa: E402

    class _JudgeStub:
        """假判定模型：回放剧本 raw，记录每次 prompt；fail=True 模拟模型挂。"""
        name = "fake-judge"
        model_name = "fake-judge"

        def __init__(self, reply=None, fail=False):
            self.reply = reply
            self.fail = fail
            self.prompts = []

        async def complete(self, messages, **kw):
            if self.fail:
                raise RuntimeError("judge 挂了")
            self.prompts.append(messages)
            return self.reply

    class _OkSearch:
        """成功搜索器替身（不经确认链，N5 已覆盖）。"""

        def __init__(self, content="今天大晴天，适合出门玩"):
            self.content = content

        async def execute(self, trigger):
            return {"status": "ok", "kind": "search",
                    "query": trigger.get("query", ""), "content": self.content}

    class _BoomSearch:
        async def execute(self, trigger):
            raise RuntimeError("全部搜索源失败")

    class _WsSpy:
        def __init__(self):
            self.sent = []

        async def send_json(self, msg):
            self.sent.append(msg)

    async def _wait_flow_done(timeout=5.0):
        """等后台 post_search_memory 任务收尾（tasks._TASKS 按名消失=写全落完）。"""
        loop = asyncio.get_event_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            if not any(t.get_name() == "post_search_memory"
                       for t in list(_tasks_mod._TASKS)):
                return True
            await asyncio.sleep(0.02)
        return False

    async def _search_round(judge, searcher, user_msg="帮我查下明天天气",
                            emit_user=True):
        """一轮搜索分流端到端：emit 真 chat_user 行 → _run_search_flow（stub
        搜索器 + fake judge）→ 等后台段末判定收尾。返回 (ev_user_id, spy)。"""
        ev_u = CC.events.emit("chat_user", {"message": user_msg}) if emit_user else None
        spy = _WsSpy()
        sm_bk, mmg_bk = CC.search_manager, CC.memory_model_getter
        CC.search_manager = searcher
        CC.memory_model_getter = lambda: judge
        _ws_bus._CLIENTS.add(spy)
        try:
            await asyncio.wait_for(
                cp._run_search_flow({"kind": "search", "query": "明天天气"},
                                    user_msg, ev_u), 10)
            await _wait_flow_done()
        finally:
            _ws_bus._CLIENTS.discard(spy)
            CC.search_manager, CC.memory_model_getter = sm_bk, mmg_bk
        return ev_u, spy

    def _aid_of(spy):
        for m in spy.sent:
            if m.get("type") == "search_done":
                return m["payload"]["message_id"]
        return None

    def _ev_assistant_row(aid):
        return CC.reader.query_one(
            "SELECT * FROM events WHERE type='chat_assistant' AND source_ids=?",
            (_jn.dumps([aid]),))

    def _emotion_of(eid):
        row = CC.reader.query_one("SELECT emotion FROM events WHERE id=?", (eid,))
        return row["emotion"] if row else "行不存在"

    # 正向：judge 给出增量+标签 → 事件落库、两行同标、增量 apply、气泡照常
    _hap0 = CC.emotion._raw()["happiness"]
    _judge_ok = _JudgeStub('{"happiness": 0.2, "emotion": "激动"}')
    _ev_u1, _spy1 = asyncio.run(_search_round(_judge_ok, _OkSearch()))
    _sd1 = [m for m in _spy1.sent if m.get("type") == "search_done"]
    check("N6 搜索轮：结果气泡照常 search_done（S4 无静默未被破坏）",
          len(_sd1) == 1 and _sd1[0]["payload"]["status"] == "ok"
          and "大晴天" in _sd1[0]["payload"]["content"], str(_spy1.sent)[:140])
    _aid1 = _sd1[0]["payload"]["message_id"] if _sd1 else None
    _msg1 = CC.store.get_message(_aid1) if _aid1 else None
    check("N6 搜索轮：结果气泡落库 messages（assistant）",
          _msg1 is not None and _msg1["role"] == "assistant"
          and "大晴天" in _msg1["content"], str(_msg1)[:90] if _msg1 else "None")
    _ev_a1 = _ev_assistant_row(_aid1)
    check("N6 搜索轮：结果气泡补 emit chat_assistant（actor=assistant 指向气泡行）",
          _ev_a1 is not None and _ev_a1["actor"] == "assistant"
          and _jn.loads(_ev_a1["payload"]).get("message_id") == _aid1
          and "大晴天" in (_jn.loads(_ev_a1["payload"]).get("message") or ""),
          str(_ev_a1)[:160] if _ev_a1 else "None")
    check("N6 搜索轮：本轮两行 events 顺风车打标（chat_user+chat_assistant 同标）",
          _ev_a1 is not None
          and {(_ev_u1, _emotion_of(_ev_u1)), (_ev_a1["id"], _emotion_of(_ev_a1["id"]))}
          == {(_ev_u1, "激动"), (_ev_a1["id"], "激动")},
          f"user={_emotion_of(_ev_u1)} ai={_emotion_of(_ev_a1['id']) if _ev_a1 else '无行'}")
    check("N6 搜索轮：judge 恰 1 次调用且 prompt 注入五枚举行（主链同口径）",
          len(_judge_ok.prompts) == 1
          and "开心/伤心/生气/平静/激动" in _judge_ok.prompts[0][0]["content"],
          f"calls={len(_judge_ok.prompts)}")
    _jp_user = _judge_ok.prompts[0][1]["content"] if _judge_ok.prompts else ""
    check("N6 搜索轮：judge 输入=用户消息+搜索结果气泡（分流轮真实上下文）",
          "帮我查下明天天气" in _jp_user and "大晴天" in _jp_user, _jp_user[:90])
    check("N6 搜索轮：五维增量照常 apply（happiness +0.2）",
          abs(CC.emotion._raw()["happiness"] - _hap0 - 0.2) < 1e-6,
          f"{_hap0} -> {CC.emotion._raw()['happiness']}")

    # 负向：垃圾 raw → 不打标不增量，但事件行与气泡照旧
    _judge_junk = _JudgeStub("完全不是JSON")
    _ev_u2, _spy2 = asyncio.run(_search_round(_judge_junk, _OkSearch("第二条搜索结果")))
    _aid2 = _aid_of(_spy2)
    _ev_a2 = _ev_assistant_row(_aid2)
    check("N6 搜索轮：垃圾 raw 不打标（两行保持 NULL）但 chat_assistant 事件照落库",
          _ev_a2 is not None and _emotion_of(_ev_a2["id"]) is None
          and _emotion_of(_ev_u2) is None,
          f"ai行={_ev_a2 is not None} 标签={_emotion_of(_ev_u2)}")
    check("N6 搜索轮：垃圾 raw 五维增量不 apply",
          abs(CC.emotion._raw()["happiness"] - (_hap0 + 0.2)) < 1e-6,
          str(CC.emotion._raw()["happiness"]))
    check("N6 搜索轮：垃圾 raw 气泡照常送达（打标失败绝不影响回复）",
          any(m.get("type") == "search_done" and "第二条" in m["payload"]["content"]
              for m in _spy2.sent), str(_spy2.sent)[:140])

    # 负向：judge 模型挂 → 异常被吞，事件照落、气泡照常
    _ev_u3, _spy3 = asyncio.run(_search_round(_JudgeStub(fail=True),
                                              _OkSearch("第三条结果")))
    _ev_a3 = _ev_assistant_row(_aid_of(_spy3))
    check("N6 搜索轮：judge 挂掉 → 事件照落库、气泡照常、无异常穿透",
          _ev_a3 is not None
          and any(m.get("type") == "search_done" and "第三条" in m["payload"]["content"]
                  for m in _spy3.sent),
          str(_spy3.sent)[:140] if _ev_a3 is None else "")

    # 总闸关闭 → judge 零调用零打标，chat_assistant 事件照落（打标闸不挡事件链）
    CC.config.update({"emotion": {"enabled": False}})
    _judge_gate = _JudgeStub('{"happiness": 0.3, "emotion": "开心"}')
    try:
        _ev_u4, _spy4 = asyncio.run(_search_round(_judge_gate, _OkSearch("第四条结果")))
    finally:
        CC.config.update({"emotion": {"enabled": True}})
    _ev_a4 = _ev_assistant_row(_aid_of(_spy4))
    check("N6 搜索轮：总闸关闭 → judge 零调用零打标，事件行照落库、气泡照常",
          len(_judge_gate.prompts) == 0 and _ev_a4 is not None
          and _emotion_of(_ev_a4["id"]) is None
          and any(m.get("type") == "search_done" and "第四条" in m["payload"]["content"]
                  for m in _spy4.sent),
          f"calls={len(_judge_gate.prompts)} ai行={_ev_a4 is not None}")

    # all_failed 兜底文案同样落库+emit（S4 无静默=无事件盲区）
    _ev_u5, _spy5 = asyncio.run(_search_round(_JudgeStub('{"emotion": "伤心"}'),
                                              _BoomSearch()))
    _ev_a5 = _ev_assistant_row(_aid_of(_spy5))
    check("N6 搜索轮：all_failed 兜底文案同样落库+emit chat_assistant",
          _ev_a5 is not None
          and "没查出来" in (_jn.loads(_ev_a5["payload"]).get("message") or ""),
          str(_ev_a5)[:140] if _ev_a5 else "None")

    # 重发轮语义（ev_user_id=None，handle_chat resend 分支不新写 chat_user 事件）：
    # 该行跳过，chat_assistant 行照打
    _judge_re = _JudgeStub('{"emotion": "平静"}')
    _spy_re = _WsSpy()
    _sm_bk, _mmg_bk = CC.search_manager, CC.memory_model_getter
    CC.search_manager, CC.memory_model_getter = _OkSearch("重发轮结果"), (lambda: _judge_re)
    _ws_bus._CLIENTS.add(_spy_re)

    async def _resend_flow():
        await asyncio.wait_for(cp._run_search_flow(
            {"kind": "search", "query": "重发"}, "帮我查下明天天气", None), 10)
        await _wait_flow_done()

    try:
        asyncio.run(_resend_flow())
    finally:
        _ws_bus._CLIENTS.discard(_spy_re)
        CC.search_manager, CC.memory_model_getter = _sm_bk, _mmg_bk
    _ev_a6 = _ev_assistant_row(_aid_of(_spy_re))
    check("N6 搜索轮：重发轮 ev_user_id=None → 只打 chat_assistant 行，链路不炸",
          _ev_a6 is not None and _emotion_of(_ev_a6["id"]) == "平静"
          and len(_judge_re.prompts) == 1,
          f"ai行={_ev_a6 is not None} 标签={_emotion_of(_ev_a6['id']) if _ev_a6 else '无行'}")

    print(f"\n===== emotion: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
