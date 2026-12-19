"""Curator 编排 agent 单测：精选校验/幻觉注入防护/失败回退。零网络。

运行：python tests/test_curator.py
批3（2026-10-01）追加 build_context 级：curator 非阻塞（上一轮单槽缓存注入/
无缓存规则兜底/blocking=True 恢复阻塞/后台任务更新缓存且失败静默）、
旧字符串形态兼容读、同一 query 只编码一次（mock 计数）。
批B（2026-10-01）追加自我记忆：self 注入块存在且不经 curator（build_context
三段无 self 小节、无 curator 模型照常产出）、inject_max 截断、enabled=false
全关（注入+sediment）、prompt 段位次（日总结<自我记忆<精选记忆）、
sediment LLM 路径 fake 注入（写库条数/prompt 防重复文案/当日标记幂等/
逐字去重/daily_max+60 字上限/失败静默不写标记）。
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from memory import curator as C  # noqa: E402
from memory.curator import CuratorError, curate  # noqa: E402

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


MEM = [{"id": 11, "content": "用户最喜欢蓝色"},
       {"id": 12, "content": "用户养了只猫"},
       {"id": 13, "content": "用户在学Python"},
       {"id": 14, "content": "用户讨厌加班"}]
DIG = [{"id": 21, "summary": "上周聊了项目上线"},
       {"id": 22, "summary": "前几天一起玩了21点"}]


class FakeModel:
    def __init__(self, reply):
        self.reply = reply

    async def complete(self, messages, purpose=""):
        return self.reply


def run(model_reply):
    return asyncio.run(curate(lambda: FakeModel(model_reply), "我今天好累啊", MEM, DIG))


def test_curator():
    print("[curator]")
    r = run('{"tone":"sad","memories":[1],"digests":[2],"aside":[3]}')
    check("正常精选", [m["id"] for m in r["memories"]] == [11] and r["tone"] == "sad")
    check("摘要精选", [d["id"] for d in r["digests"]] == [22])
    check("联想在候选池内", all(a["id"] in {13, 14, 11, 12} for a in r["aside"]) and len(r["aside"]) >= 1)

    r = run('{"tone":"happy","memories":[1,2],"digests":[],"aside":[]}')
    check("空摘要/空联想合法", r["digests"] == [] and len(r["aside"]) >= 1)  # aside 自动补足

    r = run('{"tone":"angry","memories":[99],"digests":[3],"aside":[999]}')
    check("池外编号被丢弃（aside自动补足仍限池内）",
          r["memories"] == [] and r["digests"] == []
          and all(a["id"] in {11, 12, 13, 14} for a in r["aside"]))

    try:
        run('这不是JSON')
        check("非法输出抛 CuratorError", False)
    except CuratorError:
        check("非法输出抛 CuratorError", True)
    except Exception as e:
        check("非法输出抛 CuratorError", False, str(e))

    r = run('前置说明{"tone":"nostalgic","memories":[2],"digests":[1],"aside":[]}后缀')
    check("带前后缀的JSON可解析", [m["id"] for m in r["memories"]] == [12] and r["tone"] == "nostalgic")

    try:
        asyncio.run(curate(lambda: None, "x", MEM, DIG))
        check("无模型抛 CuratorError", False)
    except CuratorError:
        check("无模型抛 CuratorError", True)


# ---------- 批3：MemoryManager.build_context 非阻塞/缓存/编码去重 ----------
from config import Config, DEFAULT_CONFIG  # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as _schema  # noqa: E402
from store import Store  # noqa: E402
from models.embedding import KeywordEmbedding  # noqa: E402
from memory.manager import MemoryManager  # noqa: E402
from prompt_builder import PromptBuilder  # noqa: E402
from app import tasks as _tasks  # noqa: E402

_MEM_SEED = "用户最喜欢蓝色"
_BM_SEED = {"id": 9001, "role": "user", "content": "用户收藏过的一句话", "by": "user"}
_DIGEST_SEED = "上周聊了项目上线"
# 精选剧本：memories/digests/bookmarks 各挑 1 号候选；aside 池为空天然不补
_CURATION = '{"tone":"happy","memories":[1],"digests":[1],"aside":[],"bookmarks":[1]}'


class _CuratorModel:
    """curator 精选桩：固定 JSON 回复 + 调用计数。"""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    async def complete(self, messages, purpose=""):
        self.calls += 1
        return self.reply


class _CountingEmbed:
    """真向量形态计数桩：name != "keyword" → retrieve 走 encode 路径。"""

    name = "counting-embed"

    def __init__(self):
        self.encodes = []

    def encode(self, text):
        self.encodes.append(text)
        return [1.0, 0.0]

    def similarity(self, a, b):
        return 0.5


def _make_world(tmp, curator_model=None, embed=None):
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(_schema.apply_schema)
    writer.execute(lambda c: _schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    store = Store(writer, reader, lambda: 1)
    mem = MemoryManager(cfg, writer, reader, None, embed or KeywordEmbedding({}),
                        store=store,
                        curator_model_getter=(lambda: curator_model) if curator_model else None)
    return cfg, mem, store, reader, writer


def _seed(store, writer):
    store.insert_fact(_MEM_SEED, 3.0)
    writer.execute(lambda c: c.execute(
        "INSERT INTO events (session_id, type, importance, payload) VALUES "
        "(1, 'event_summary', 2, ?)",
        (json.dumps({"summary": _DIGEST_SEED, "mood": "warm", "topics": []},
                    ensure_ascii=False),)))


async def _drain():
    """等 build_context spawn 的后台 curator 任务全部跑完。"""
    pending = [t for t in list(_tasks._TASKS) if not t.done()]
    if pending:
        await asyncio.gather(*pending)


def test_build_context():
    print("[build_context 非阻塞]")
    # ---- 默认配置键 ----
    check("DEFAULT_CONFIG：memory.curator 新形态 {mode, blocking, timeout_s}",
          DEFAULT_CONFIG["memory"]["curator"] == {"mode": "always", "blocking": False,
                                                  "timeout_s": 20.0},
          str(DEFAULT_CONFIG["memory"]["curator"]))

    # ---- 无缓存走规则兜底 + 后台任务更新缓存 + 上一轮缓存注入 ----
    # （同一 asyncio.run 内完成：spawn 的后台任务必须在本轮 loop 里 drain，
    #   跨 run 会被 asyncio.run 关停时取消）
    cm = _CuratorModel(_CURATION)
    _, mem, store, _, writer = _make_world(tempfile.mkdtemp(prefix="aigirl_cur_nb_"),
                                           curator_model=cm)
    _seed(store, writer)

    async def _nb_scenario():
        m1, past1, bm1 = await mem.build_context("我今天好累啊",
                                                 bookmark_candidates=[_BM_SEED])
        check("无缓存：本轮不内联等 curator（返回时精选未跑）", cm.calls == 0, str(cm.calls))
        check("无缓存：记忆段=规则检索兜底", _MEM_SEED in m1, m1)
        check("无缓存：过往摘要/收藏段为空（规则兜底三段口径）", past1 == "" and bm1 == "",
              f"past={past1!r} bm={bm1!r}")
        await _drain()
        check("后台 curator 已跑且恰好一次", cm.calls == 1, str(cm.calls))
        check("后台任务按本轮消息精选写入缓存（记来源 query）",
              isinstance(mem._curator_cache, dict)
              and mem._curator_cache["query"] == "我今天好累啊"
              and mem._curator_cache["picked"]["memories"][0]["content"] == _MEM_SEED,
              str(mem._curator_cache)[:80])
        # 上一轮缓存注入（记忆迟到一轮）
        m2, past2, bm2 = await mem.build_context("第二条消息")
        check("非阻塞：记忆段来自上一轮精选", _MEM_SEED in m2, m2)
        check("非阻塞：过往摘要段来自上一轮精选", _DIGEST_SEED in past2, past2)
        check("非阻塞：收藏段来自上一轮精选", "用户觉得珍贵" in bm2
              and "用户收藏过的一句话" in bm2, bm2)
        await _drain()
        check("第二条消息照常触发后台精选", cm.calls == 2
              and mem._curator_cache["query"] == "第二条消息", str(cm.calls))

    asyncio.run(_nb_scenario())

    # ---- blocking=True 恢复旧阻塞行为 ----
    cm_bl = _CuratorModel(_CURATION)
    cfg_bl, mem_bl, store_bl, _, writer_bl = _make_world(
        tempfile.mkdtemp(prefix="aigirl_cur_bl_"), curator_model=cm_bl)
    _seed(store_bl, writer_bl)
    cfg_bl.update({"memory": {"curator": {"blocking": True}}})

    async def _bl_scenario():
        mb, pastb, bmb = await mem_bl.build_context("第一条就要精选",
                                                    bookmark_candidates=[_BM_SEED])
        return mb, pastb, bmb

    mb, pastb, bmb = asyncio.run(_bl_scenario())
    check("blocking=True：首条消息即内联精选（记忆/摘要/收藏三段齐）",
          _MEM_SEED in mb and _DIGEST_SEED in pastb and "用户收藏过的一句话" in bmb,
          f"{mb[:40]} / {pastb[:40]} / {bmb[:40]}")
    check("blocking=True：不走单槽缓存", mem_bl._curator_cache is None)
    check("blocking=True：curator 调用恰一次", cm_bl.calls == 1, str(cm_bl.calls))

    # ---- 后台失败静默（坏 JSON → 缓存不动，下轮仍规则兜底）----
    cm_bad = _CuratorModel("这不是JSON")
    _, mem_bad, store_bad, _, writer_bad = _make_world(
        tempfile.mkdtemp(prefix="aigirl_cur_bad_"), curator_model=cm_bad)
    _seed(store_bad, writer_bad)

    async def _bad_scenario():
        m3, past3, _ = await mem_bad.build_context("消息A")
        await _drain()
        check("后台失败：本轮仍规则兜底", _MEM_SEED in m3 and past3 == "")
        check("后台失败：缓存保持空（下轮自然回退规则检索）",
              mem_bad._curator_cache is None)
        m4, past4, _ = await mem_bad.build_context("消息B")
        check("后台失败后下一条消息照常兜底不炸", _MEM_SEED in m4 and past4 == "")

    asyncio.run(_bad_scenario())

    # ---- mode 兼容读：旧出厂字符串形态 ----
    cm_str = _CuratorModel(_CURATION)
    cfg_s, mem_s, store_s, _, writer_s = _make_world(
        tempfile.mkdtemp(prefix="aigirl_cur_str_"), curator_model=cm_str)
    _seed(store_s, writer_s)

    async def _str_scenario():
        cfg_s.update({"memory": {"curator": "off"}})  # 旧形态：_deep_merge 整体压过新默认 dict
        mo, pasto, _ = await mem_s.build_context("关闭精选")
        check("旧字符串 off：纯规则检索且不调 curator", _MEM_SEED in mo and pasto == ""
              and cm_str.calls == 0, str(cm_str.calls))
        await _drain()
        check("旧字符串 off：不 spawn 后台精选", mem_s._curator_cache is None)
        cfg_s.update({"memory": {"curator": "always"}})
        await mem_s.build_context("恢复常开")
        await _drain()
        check("旧字符串 always：非阻塞默认生效（后台精选跑了）",
              isinstance(mem_s._curator_cache, dict)
              and mem_s._curator_cache["query"] == "恢复常开" and cm_str.calls == 1,
              str(cm_str.calls))

    asyncio.run(_str_scenario())

    # ---- config 迁移：旧字符串恰为出厂值时洗成新形态 ----
    _mig_path = os.path.join(tempfile.mkdtemp(prefix="aigirl_cur_mig_"), "config.json")
    with open(_mig_path, "w", encoding="utf-8") as _f:
        json.dump({"memory": {"curator": "off"}}, _f)
    _mig = Config(_mig_path)
    check("迁移：旧字符串 off 洗成新形态且 mode 保留",
          _mig.get("memory.curator") == {"mode": "off", "blocking": False,
                                         "timeout_s": 20.0},
          str(_mig.get("memory.curator")))
    with open(_mig_path, "w", encoding="utf-8") as _f:
        json.dump({"memory": {"curator": "custom"}}, _f)
    _mig2 = Config(_mig_path)
    check("迁移：自定义串不动（兼容读兜底，blocking 默认 False）",
          _mig2.get("memory.curator") == "custom"
          and _mig2.get("memory.curator.blocking", False) is False,
          str(_mig2.get("memory.curator")))


def test_encode_once():
    print("[query 双编码去重]")
    cem = _CountingEmbed()
    _, mem, store, _, writer = _make_world(tempfile.mkdtemp(prefix="aigirl_cur_enc_"),
                                           curator_model=_CuratorModel(_CURATION),
                                           embed=cem)
    _seed(store, writer)

    async def _enc_scenario():
        await mem.build_context("编码一次就够", bookmark_candidates=[_BM_SEED])
        await _drain()
        check("非阻塞链路：retrieve+后台 candidates 共用 qvec，每消息恰 1 次 encode",
              cem.encodes.count("编码一次就够") == 1, str(cem.encodes))
        await mem.build_context("第二条也只编一次")
        await _drain()
        check("第二条消息同样恰 1 次 encode",
              cem.encodes.count("第二条也只编一次") == 1, str(cem.encodes))
        mem.cfg.update({"memory": {"curator": {"blocking": True}}})
        await mem.build_context("阻塞路径单次编码")
        check("blocking 路径：retrieve+candidates 共用 qvec 恰 1 次 encode",
              cem.encodes.count("阻塞路径单次编码") == 1, str(cem.encodes))

    asyncio.run(_enc_scenario())
    # keyword 兜底模式整条链零 encode（语义相似度走 similarity，不走向量）
    cem_kw = _CountingEmbed()
    cem_kw.name = "keyword"
    _, mem_kw, store_kw, _, writer_kw = _make_world(
        tempfile.mkdtemp(prefix="aigirl_cur_kw_"), embed=cem_kw)
    _seed(store_kw, writer_kw)

    async def _kw_scenario():
        await mem_kw.build_context("keyword模式零编码")
        await _drain()

    asyncio.run(_kw_scenario())
    check("keyword 兜底模式：整条链零 encode", cem_kw.encodes == [], str(cem_kw.encodes))


# ---------- 批B：自我记忆（kind='self'）----------

_YDAY = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
_DIARY_TXT = "今天去爬山了，累死了但很开心"
_SUMMARY_TXT = "昨天一起爬山，还聊了项目上线的事"
_IMPRESS_TXT = "用户温柔，话不多但靠得住"


class _PBP:
    """PromptBuilder 的 persona 最小假体。"""

    def get(self):
        return {"name": "栗子"}


class _SedimentModel:
    """sediment 杂务模型桩：固定回复 + 调用/入参/用途捕获。"""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0
        self.last_messages = None
        self.purposes = []

    async def complete(self, messages, purpose=""):
        self.calls += 1
        self.last_messages = messages
        self.purposes.append(purpose)
        return self.reply


def _seed_self_rows(writer, n=7):
    """种 n 条 kind='self' 记忆（id 递增=时间新→旧序），供 inject_max 截断断言。"""
    for i in range(n):
        writer.execute(lambda c, i=i: c.execute(
            "INSERT INTO memories (session_id, content, kind, importance, decay) "
            "VALUES (1, ?, 'self', 3.0, 1.0)", (f"自我记忆{i:02d}",)))


def _seed_material(writer):
    """昨日素材三路：summaries 日总结 + 昨日日记 + impressions 总印象行。"""
    writer.execute(lambda c: c.execute(
        "INSERT INTO summaries (persona_id, type, summary_date, content) "
        "VALUES ('xiaoying', 'daily', ?, ?)", (_YDAY, _SUMMARY_TXT)))
    writer.execute(lambda c: c.execute(
        "INSERT INTO diary (persona_id, diary_date, body_first_person) "
        "VALUES ('xiaoying', ?, ?)", (_YDAY, _DIARY_TXT)))
    writer.execute(lambda c: c.execute(
        "INSERT INTO impressions (kind, stance, content) "
        "VALUES ('overall', 'pos', ?)", (_IMPRESS_TXT,)))


def _self_rows(reader):
    return [r["content"] for r in reader.query(
        "SELECT content FROM memories WHERE kind='self' ORDER BY id")]


def test_self_memory():
    print("[自我记忆：注入块/不经curator/截断/全关]")
    check("DEFAULT_CONFIG：memory.self 三键",
          DEFAULT_CONFIG["memory"]["self"] == {"enabled": True, "daily_max": 3,
                                               "inject_max": 5},
          str(DEFAULT_CONFIG.get("memory", {}).get("self")))

    # 无 curator 模型的世界：self 注入块照常产出（不经 curator），且
    # build_context 三段（规则检索/摘要/收藏）里都不夹带 self 小节
    tmp = tempfile.mkdtemp(prefix="aigirl_cur_self_")
    cfg, mem, store, reader, writer = _make_world(tmp)
    _seed_self_rows(writer)
    store.insert_fact("用户喜欢蓝色", 3.0)

    async def _ctx():
        m, p, b = await mem.build_context("今天怎么样")
        await _drain()
        return m, p, b

    m, p, b = asyncio.run(_ctx())
    check("build_context 三段无 self 小节（不经 curator、不进候选池）",
          all("她自己的心境" not in x for x in (m, p, b)), m)
    inj = mem.self_injection()
    check("self 注入块存在（无 curator 模型照常产出）",
          inj.startswith("（她自己的心境") and "不要背诵" in inj, inj[:50])
    check("inject_max 截断：只含最新 5 条（00/01 被挤出）",
          all(f"自我记忆{i:02d}" in inj for i in range(2, 7))
          and "自我记忆00" not in inj and "自我记忆01" not in inj, inj)

    # prompt 段端到端：getter 接线后段位次 日总结 < 自我记忆 < 精选记忆
    pb = PromptBuilder(cfg, _PBP())
    pb.self_memory_getter = mem.self_injection
    sys_txt = pb.build("在吗", [], "她会记得的事AAA",
                       daily="日总结DDD", past="过往摘要FFF")[0]["content"]
    i_d, i_s, i_m = (sys_txt.find("日总结DDD"), sys_txt.find("她自己的心境"),
                     sys_txt.find("关于你记得的事"))
    check("prompt 新段位次：日总结 < 自我记忆 < 精选记忆", 0 <= i_d < i_s < i_m,
          f"{i_d},{i_s},{i_m}")
    check("prompt 新段内容随 inject_max 截断",
          "自我记忆06" in sys_txt and "自我记忆00" not in sys_txt, "")

    # enabled=false：注入与 sediment 全关（模型零调用）
    cfg.update({"memory": {"self": {"enabled": False}}})
    check("enabled=false：注入全关", mem.self_injection() == "")
    fake_off = _SedimentModel('{"entries":["不该被调用"]}')
    mem.curator_model_getter = lambda: fake_off
    check("enabled=false：sediment 全关（0 条且模型零调用）",
          asyncio.run(mem.sediment_self_daily()) == 0 and fake_off.calls == 0,
          f"calls={fake_off.calls}")
    cfg.update({"memory": {"self": {"enabled": True}}})

    # ---- sediment LLM 路径：写库条数 / prompt 防重复文案 / purpose 入账 ----
    print("[自我记忆：sediment LLM 路径]")
    tmp2 = tempfile.mkdtemp(prefix="aigirl_cur_sed_")
    _, mem2, _, reader2, writer2 = _make_world(tmp2)
    _seed_material(writer2)
    fake = _SedimentModel('{"entries":["我今天有点想你","爬山之后腿还酸着"]}')
    mem2.curator_model_getter = lambda: fake

    n = asyncio.run(mem2.sediment_self_daily())
    check("sediment：按模型有效条数写库（2 条）", n == 2, f"n={n}")
    check("sediment：kind='self' 落库内容一致",
          _self_rows(reader2) == ["我今天有点想你", "爬山之后腿还酸着"],
          str(_self_rows(reader2)))
    check("sediment：purpose=自我记忆 入账", fake.purposes == ["自我记忆"],
          str(fake.purposes))
    sys_msg = fake.last_messages[0]["content"]
    usr_msg = fake.last_messages[1]["content"]
    check("sediment：prompt 附既有条目清单并写明不要重复",
          "既有自我记忆（不要重复）" in usr_msg and "不要重复" in sys_msg, usr_msg[:60])
    check("sediment：prompt 含昨日素材三路（日记/总结/总印象）",
          all(x in usr_msg for x in (_DIARY_TXT, _SUMMARY_TXT, _IMPRESS_TXT)),
          usr_msg[:120])
    check("sediment：prompt 声明 JSON entries 输出协议与条数上限",
          '"entries"' in sys_msg and "1~3 条" in sys_msg, sys_msg[:80])

    # 当日标记幂等：成功后同日重跑直接跳过（模型不再调用）
    check("sediment：当日标记幂等（二次调用 0 条、模型零新增调用）",
          asyncio.run(mem2.sediment_self_daily()) == 0 and fake.calls == 1,
          f"calls={fake.calls}")

    # 重跑 + 逐字去重：清标记后重跑，与既有逐字重复的丢弃、新的入库
    mem2._kv_set(mem2._LAST_SEDIMENT_KEY, "")
    fake.reply = '{"entries":["我今天有点想你","新的一条自我记忆"]}'
    n = asyncio.run(mem2.sediment_self_daily())
    check("sediment：重跑放行且逐字去重（重复丢弃只入新的 1 条）",
          n == 1 and _self_rows(reader2) == ["我今天有点想你", "爬山之后腿还酸着",
                                             "新的一条自我记忆"],
          str(_self_rows(reader2)))

    # daily_max 上限 + 60 字截断：5 条只取前 3，超长条截到 60 字
    tmp3 = tempfile.mkdtemp(prefix="aigirl_cur_sedmax_")
    _, mem3, _, reader3, writer3 = _make_world(tmp3)
    _seed_material(writer3)
    fake3 = _SedimentModel('{"entries":["' + "长" * 80 + '","短句一","短句二",'
                           '"短句三","短句四"]}')
    mem3.curator_model_getter = lambda: fake3
    n = asyncio.run(mem3.sediment_self_daily())
    rows3 = _self_rows(reader3)
    check("sediment：daily_max=3 截断（5 条只入 3 条）", n == 3 and len(rows3) == 3,
          f"n={n} rows={rows3}")
    check("sediment：单条 60 字上限截断",
          len(rows3[0]) == 60 and rows3[0] == "长" * 60, f"len={len(rows3[0])}")

    # 失败静默：模型回复不可解析 → 0 条、不抛错、不写当日标记（下周期可重试）
    tmp4 = tempfile.mkdtemp(prefix="aigirl_cur_sedbad_")
    _, mem4, _, reader4, writer4 = _make_world(tmp4)
    _seed_material(writer4)
    fake4 = _SedimentModel("这不是JSON")
    mem4.curator_model_getter = lambda: fake4
    try:
        n = asyncio.run(mem4.sediment_self_daily())
        check("sediment：失败静默（0 条不抛错）", n == 0, f"n={n}")
    except Exception as e:  # noqa: BLE001
        check("sediment：失败静默（0 条不抛错）", False, str(e))
    check("sediment：失败不写当日标记（下周期自动重试）",
          mem4._kv_get(mem4._LAST_SEDIMENT_KEY) == "",
          mem4._kv_get(mem4._LAST_SEDIMENT_KEY))

    # 无素材世界（昨日日记/总结/印象全空）→ 不烧 token 静默跳过（模型零调用）
    tmp5 = tempfile.mkdtemp(prefix="aigirl_cur_sedempty_")
    _, mem5, _, _, _ = _make_world(tmp5)
    fake5 = _SedimentModel('{"entries":["不会被用到"]}')
    mem5.curator_model_getter = lambda: fake5
    check("sediment：素材全空跳过（0 条且模型零调用）",
          asyncio.run(mem5.sediment_self_daily()) == 0 and fake5.calls == 0,
          f"calls={fake5.calls}")


if __name__ == "__main__":
    test_curator()
    test_build_context()
    test_encode_once()
    test_self_memory()
    print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
    sys.exit(1 if FAIL else 0)
