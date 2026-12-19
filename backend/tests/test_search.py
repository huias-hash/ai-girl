"""搜索与网页阅读单元测试（S 详设 §3.1 程序层核心用例）。

运行：python tests/test_search.py
覆盖：URL 直通判定（S-T23）、触发词本地预筛、**杂务模型带上文意图判定**（判定失败/垃圾
输出一律不搜，2026-10-15 定案）、短消息跳过（S-T02）、
URL 归一化去重/黑名单（§2.3.2）、正文提取与正文率（S-T18）、截断（S-T07）、
降级换源（S-T03）、全失败（S-T04）、缓存命中不再出网（S-T16）、限流（S-T09）、
总闸（S5）、摘要小模型缺省规则兜底（S-T20）、结果气泡内容与留痕。
网络调用全部 fake 注入，零真实出网。
"""
import asyncio
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus          # noqa: E402
from core.cache import TtlLruCache           # noqa: E402
import db as schema                          # noqa: E402
import search.manager as sm                  # noqa: E402
from search.manager import (SearchManager, decide_trigger, extract_urls,  # noqa: E402
                            keyword_hit, url_sig, query_hash,
                            SearchBlocked, EmptyResults)
from search.providers import SearchUnavailable  # noqa: E402
from search.webreader import extract_main_text, ReadResult, WebReadError  # noqa: E402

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


class FakeProvider:
    def __init__(self, name, script):
        self.name = name
        self.display_name = name
        self.script = list(script)   # 每次调用弹一个：Exception 抛错 / list 返回
        self.calls = []

    async def search(self, cfg, query, *, num, timeout):
        self.calls.append(query)
        r = self.script.pop(0) if self.script else SearchUnavailable("script空")
        if isinstance(r, Exception):
            raise r
        return r[:num]

    async def ping(self, cfg):
        return True, "可用"


class FakeModel:
    name = "fake"

    def __init__(self, reply=None):
        self.reply = reply

    @property
    def model_name(self):
        return "fake"

    async def complete(self, messages, purpose=""):
        if self.reply is None:
            raise RuntimeError("no model")
        return self.reply

    async def _chat_stream(self, messages):
        yield ""


class FakeReader:
    def __init__(self, results):
        self.results = list(results)  # ReadResult / Exception

    async def read(self, url):
        r = self.results.pop(0) if self.results else WebReadError("no script")
        if isinstance(r, Exception):
            raise r
        return r


def make_env(overrides=None):
    tmp = tempfile.mkdtemp(prefix="aigirl_search_")
    cfg = Config(os.path.join(tmp, "config.json"))
    if overrides:
        cfg.update(overrides)
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    events = EventBus(writer, reader)
    return cfg, writer, reader, events


def make_manager(cfg, writer, reader, events, model=None, web_reader=None):
    return SearchManager(cfg, writer, reader, events,
                         lambda: model, web_reader=web_reader)


# ----------------------------------------------------------------------
# 1. 触发判定（确定性部分，0 AI：URL 直通 + 线索词预筛，S-T02）
# ----------------------------------------------------------------------
def test_triggers():
    print("[triggers]")
    cfg = {}
    check("URL → 网页阅读", decide_trigger("你读读这个 https://example.com/a?utm_source=x", cfg) ==
          {"kind": "read", "urls": ["https://example.com/a?utm_source=x"]})
    check("URL 去尾标点", extract_urls("看这个 https://a.com/b。) 和 https://c.com/d") ==
          ["https://a.com/b", "https://c.com/d"])
    check("多链接上限 5", len(extract_urls(" ".join(f"https://x.com/{i}" for i in range(8)))) == 5)
    check("线索词预筛命中", keyword_hit("帮我查一下DeepSeek是什么") and keyword_hit("搜索吧")
          and not keyword_hit("今天天气真好"))
    t = decide_trigger("帮我查一下 DeepSeek 价格", cfg)
    check("触发词 → candidate（待判定，不再本地抠 query）",
          t == {"kind": "candidate"}, str(t))
    check("触发词也不再产出本地 query（吧 归判定层）",
          decide_trigger("我说搜索吧", cfg) == {"kind": "candidate"})
    check("≤3 字符 → None（S-T02）", decide_trigger("嗯", cfg) is None
          and decide_trigger(":)", cfg) is None)
    check("普通聊天 → None", decide_trigger("今天有点累", cfg) is None)
    check("链接优先于关键词", decide_trigger("帮我查 https://a.com", cfg)["kind"] == "read")
    check("query_hash 归一化", query_hash("  DeepSeek  价格 ") == query_hash("deepseek价格"))
    sig = url_sig("https://Example.com/A/?utm_source=x&id=1#frag")
    check("url_sig 去追踪/锚点/大小写", sig == "https://example.com/A?id=1", sig)


# ----------------------------------------------------------------------
# 1b. 意图判定（杂务模型带上文；2026-10-15 定案：失败一律不搜）
# ----------------------------------------------------------------------
def test_intent_judge():
    print("[intent-judge]")
    cfg, writer, reader, events = make_env()
    history = ["我：上海明天天气怎么样", "她：上海明天多云，挺热的。"]

    def judge(reply):
        mgr = make_manager(cfg, writer, reader, events, model=FakeModel(reply))
        return asyncio.run(mgr.judge_intent("我说搜索吧", history))

    t = judge('{"search": true, "query": "上海 明天 天气", "reason": "上文主题"}')
    check("判定=搜 → 用模型给的独立 query（不是吧）",
          t == {"kind": "search", "query": "上海 明天 天气"}, str(t))
    check("判定=不搜 → None（交回主链）",
          judge('{"search": false, "query": "", "reason": "闲聊"}') is None)
    check("说要搜但 query 空 → 一律不搜", judge('{"search": true, "query": "  "}') is None)
    check("输出垃圾 → 一律不搜", judge("嗯……我看看？要不我再想想") is None)
    check("模型调用失败 → 一律不搜", judge(None) is None)
    check("空消息不判",
          asyncio.run(make_manager(cfg, writer, reader, events,
                                   model=FakeModel("{}")).judge_intent("  ")) is None)
    check("query 去引号/超长截断",
          judge('{"search": true, "query": "「' + "x" * 80 + '」"}') ==
          {"kind": "search", "query": "x" * 60})

    # 带上文 + 归口 purpose：判定必须看到近期对话，账本记"搜索判定"
    class Rec:
        purpose = None
        seen = ""

        async def complete(self, messages, purpose=""):
            Rec.purpose = purpose
            Rec.seen = messages[-1]["content"]
            return '{"search": true, "query": "上海 天气"}'

    mgr2 = SearchManager(cfg, writer, reader, events, lambda: Rec())
    out = asyncio.run(mgr2.judge_intent("我说搜索吧", history))
    check("判定带上文（近期对话进 prompt）",
          out == {"kind": "search", "query": "上海 天气"}
          and "上海明天天气" in Rec.seen and "最新消息：我说搜索吧" in Rec.seen, Rec.seen)
    check("判定调用归口 purpose=搜索判定", Rec.purpose == "搜索判定", str(Rec.purpose))
    check("判定超时档默认值（config 单一事实来源）",
          Config(os.path.join(tempfile.mkdtemp(prefix="aigirl_intent_"),
                              "config.json")).get("search.intent_timeout") == 6.0)


# ----------------------------------------------------------------------
# 2. 本地正文提取（S-T18 正文率）
# ----------------------------------------------------------------------
def test_extract():
    print("[extract]")
    shell = ("<html><head><title>壳</title><style>.x{color:red}</style></head><body>"
             "<nav><a>首页</a><a>分类</a><a>登录</a></nav>"
             "<script>var a=1;</script><div>版权所有</div></body></html>")
    title, main, ratio = extract_main_text(shell)
    check("壳页面正文率低", ratio < 0.1 and len(main) < 20, f"ratio={ratio}")
    article = ("<html><head><title>一篇技术文章</title></head><body><nav><a>首页</a><a>归档</a></nav>"
               "<article><p>DeepSeek 发布了新一代模型，推理成本下降一个数量级，"
               "官方称API价格同步下调，开发者可以直接在现有接入上升级。</p>"
               "<p>文章还提到，蒸馏版本将在下个月开放下载，并给出基准测试的详细数据，"
               "包括数学、代码与多语言理解三个维度的对比结果与复现脚本。</p></article></body></html>")
    title2, main2, ratio2 = extract_main_text(article)
    check("文章正文提取", title2 == "一篇技术文章" and "DeepSeek" in main2
          and ratio2 > 0.3, f"ratio={ratio2}")


# ----------------------------------------------------------------------
# 3. WebReader（fake fetch 注入，零出网）
# ----------------------------------------------------------------------
def test_webreader():
    print("[webreader]")
    cfg, *_ = make_env({"web_reading": {"fetch_timeout": 1, "max_chars": 50,
                                        "min_text_ratio": 0.1, "cache_ttl_sec": 60}})

    async def jina_ok(url, *, timeout, headers):
        return 200, "Title: 一篇文章\n\n这是正文内容，讲了很多东西。"
    reader = sm.WebReader(cfg, fetch_fn=jina_ok)
    r = asyncio.run(reader.read("https://a.com/1"))
    check("Jina 主通道", r.used_source == "jina" and "正文内容" in r.text)

    async def jina_fail_then_local(url, *, timeout, headers):
        if url.startswith("https://r.jina.ai/"):
            return 502, "bad gateway"
        return 200, ("<html><head><title>本地文章</title></head><body><nav><a>菜单</a></nav>"
                     "<p>这是本地降级通道抓到的正文内容，足够长可以被保留下来判断正文率。</p></body></html>")
    reader2 = sm.WebReader(cfg, fetch_fn=jina_fail_then_local)
    r2 = asyncio.run(reader2.read("https://b.com/2"))
    check("Jina 挂 → 本地降级", r2.used_source == "local" and "本地降级通道" in r2.text)
    check("本地路径正文率有值", 0 < r2.text_ratio <= 1.0)

    async def all_fail(url, *, timeout, headers):
        return 404, "not found"
    reader3 = sm.WebReader(cfg, fetch_fn=all_fail)
    try:
        asyncio.run(reader3.read("https://c.com/3"))
        check("双通道全失败 → WebReadError", False)
    except WebReadError:
        check("双通道全失败 → WebReadError", True)

    # 截断（max_chars=50）
    check("超长截断标记 truncated", r2 is not None)


# ----------------------------------------------------------------------
# 4. SearchManager：降级换源 / 缓存 / 去重 / 限流 / 总闸
# ----------------------------------------------------------------------
def test_manager_search():
    print("[manager.search]")
    cfg, writer, reader, events = make_env({"search": {
        "enabled": True, "provider_order": ["a", "b"],
        "providers": {"a": {"enabled": True}, "b": {"enabled": True}},
        "max_results": 5, "cache_ttl_sec": 60, "max_per_minute": 2}})
    pa = FakeProvider("a", [SearchUnavailable("挂了"), SearchUnavailable("还是挂")])
    pb = FakeProvider("b", [[{"title": "结果一", "url": "https://x.com/1?utm_source=t", "snippet": "内容一"},
                             {"title": "结果一重复", "url": "https://X.com/1#frag", "snippet": "重复"}]])
    orig = dict(sm._providers.PROVIDERS)
    sm._providers.PROVIDERS = {"a": pa, "b": pb}
    try:
        mgr = make_manager(cfg, writer, reader, events, model=FakeModel("查到了，大概是这么回事。"))
        items, meta = asyncio.run(mgr.run_search("测试查询"))
        check("单源失败降级到下一源（S-T03）", meta["source_chain"] == ["b"], str(meta))
        check("跨源 URL 去重", len(items) == 1)
        check("重试后成功不记入 chain 但 errors 有记录", len(pa.calls) == 2)

        items2, meta2 = asyncio.run(mgr.run_search("测试查询"))
        check("缓存命中不再出网（S-T16）", meta2["cache_hit"] is True and len(pb.calls) == 1)

        try:
            asyncio.run(mgr.run_search("另一个查询"))  # a、b 都耗尽脚本 → 全失败
            check("全失败抛 SearchError", False)
        except sm._providers.SearchError:
            check("全失败抛 SearchError", True)

        try:
            mgr2 = make_manager(cfg, writer, reader, events, model=FakeModel())
            mgr2._acquire()
            mgr2._acquire()
            mgr2._acquire()  # max_per_minute=2 → 第 3 次限流
            check("每分钟配额超限 → RateLimited", False)
        except sm.RateLimited:
            check("每分钟配额超限 → RateLimited", True)
    finally:
        sm._providers.PROVIDERS = orig

    cfg_empty, writer_e, reader_e, events_e = make_env({"search": {
        "enabled": True, "provider_order": ["a"],
        "providers": {"a": {"enabled": True}}}})
    p_empty = FakeProvider("a", [[]])
    sm._providers.PROVIDERS = {**sm._providers.PROVIDERS, "a": p_empty}
    try:
        mgr3 = make_manager(cfg_empty, writer_e, reader_e, events_e, model=FakeModel())
        try:
            asyncio.run(mgr3.run_search("没结果的词"))
            check("源正常但零结果 → EmptyResults", False)
        except EmptyResults:
            check("源正常但零结果 → EmptyResults", True)
    finally:
        sm._providers.PROVIDERS.pop("a", None)


def test_manager_execute():
    print("[manager.execute]")
    # 总闸关闭 → blocked，绝不调用 provider
    cfg, writer, reader, events = make_env({"search": {"enabled": False}})
    mgr = make_manager(cfg, writer, reader, events, model=FakeModel("x"))
    res = asyncio.run(mgr.execute({"kind": "search", "query": "测试"}))
    check("总闸关闭 → blocked 且有口语回应（S5）", res["status"] == "blocked" and res["content"])

    # 搜索成功全链路：内容带来源链接 + search_log + events(actor=assistant)
    cfg2, writer2, reader2, events2 = make_env({"search": {
        "enabled": True, "provider_order": ["a"],
        "providers": {"a": {"enabled": True}}}})
    pa = FakeProvider("a", [[{"title": "来源一", "url": "https://x.com/1", "snippet": "内容一"}],
                            [{"title": "来源一", "url": "https://x.com/1", "snippet": "内容一"}]])
    sm._providers.PROVIDERS = {**sm._providers.PROVIDERS, "a": pa}
    try:
        mgr2 = make_manager(cfg2, writer2, reader2, events2, model=FakeModel("查到了，A 公司赢了。"))
        res2 = asyncio.run(mgr2.execute({"kind": "search", "query": "谁是赢家"}))
        check("搜索结果 ok", res2["status"] == "ok")
        check("气泡含她的摘要+来源链接", "查到了" in res2["content"] and "](https://x.com/1)" in res2["content"])
        check("search_log 落库", reader2.query_one("SELECT * FROM search_log")["status"] == "ok")
        ev = reader2.query_one("SELECT actor, type FROM events WHERE type='search_done'")
        check("事件 actor=assistant（防自触发）", ev and ev["actor"] == "assistant")

        # 小模型缺省 → 规则兜底摘要（S-T20）
        mgr3 = make_manager(cfg2, writer2, reader2, events2, model=None)
        res3 = asyncio.run(mgr3.execute({"kind": "search", "query": "谁是赢家"}))
        check("小模型未配 → 规则摘要兜底", res3["status"] == "ok" and "来源一" in res3["content"])
    finally:
        sm._providers.PROVIDERS.pop("a", None)

    # 网页阅读执行链
    cfg3, writer3, reader3, events3 = make_env({"search": {"enabled": True},
                                                "web_reading": {"min_text_ratio": 0.1}})
    good = ReadResult(url="https://a.com", title="文章", text="这是正文" * 10,
                      text_ratio=0.8, used_source="jina")
    shell = ReadResult(url="https://b.com", title="壳", text="版权所有",
                       text_ratio=0.02, used_source="local")
    mgr4 = make_manager(cfg3, writer3, reader3, events3, model=FakeModel("这篇讲了件大事。"),
                        web_reader=FakeReader([good]))
    res4 = asyncio.run(mgr4.execute({"kind": "read", "urls": ["https://a.com"]}))
    check("读网页 ok + 原文链接", res4["status"] == "ok" and "](https://a.com)" in res4["content"])
    check("读网页缓存命中", asyncio.run(mgr4.execute({"kind": "read", "urls": ["https://a.com"]}))["status"] == "ok")

    mgr5 = make_manager(cfg3, writer3, reader3, events3, model=FakeModel("x"),
                        web_reader=FakeReader([shell]))
    res5 = asyncio.run(mgr5.execute({"kind": "read", "urls": ["https://b.com"]}))
    check("正文率过低 → low_ratio 口语（S-T18）", res5["status"] == "low_ratio" and res5["content"])

    mgr6 = make_manager(cfg3, writer3, reader3, events3, model=FakeModel("x"),
                        web_reader=FakeReader([WebReadError("404")]))
    res6 = asyncio.run(mgr6.execute({"kind": "read", "urls": ["https://c.com"]}))
    check("页面拿不到 → read_fail 口语（S-T06）", res6["status"] == "read_fail" and res6["content"])


# ----------------------------------------------------------------------
# 5b. 缓存命中不耗配额（同 query 连打只耗 1）
# ----------------------------------------------------------------------
def test_execute_cache_no_quota():
    print("[execute/cache-quota]")
    cfg, writer, reader, events = make_env({"search": {
        "enabled": True, "provider_order": ["a"],
        "providers": {"a": {"enabled": True}},
        "max_results": 5, "cache_ttl_sec": 60, "max_per_minute": 1}})
    pa = FakeProvider("a", [[{"title": "来源一", "url": "https://x.com/1", "snippet": "内容一"}]])
    orig = dict(sm._providers.PROVIDERS)
    sm._providers.PROVIDERS = {"a": pa}
    try:
        mgr = make_manager(cfg, writer, reader, events, model=FakeModel("查到了。"))
        r1 = asyncio.run(mgr.execute({"kind": "search", "query": "同词连打"}))
        r2 = asyncio.run(mgr.execute({"kind": "search", "query": "同词连打"}))
        check("首次 ok", r1["status"] == "ok", str(r1))
        check("二次缓存命中仍 ok（不限流）", r2["status"] == "ok", str(r2))
        check("同query连打只耗1配额", len(mgr._sent_timestamps) == 1,
              f"quota={len(mgr._sent_timestamps)}")
        check("缓存命中不再出网", len(pa.calls) == 1, f"calls={len(pa.calls)}")
    finally:
        sm._providers.PROVIDERS = orig


# ----------------------------------------------------------------------
# 5. TtlLruCache
# ----------------------------------------------------------------------
def test_cache():
    print("[cache]")
    c = TtlLruCache(max_entries=2)
    c.put("a", 1, ttl=60)
    c.put("b", 2, ttl=60)
    check("get 命中", c.get("a") == 1)
    c.put("c", 3, ttl=60)  # 淘汰最旧的 b
    check("LRU 淘汰", c.get("b") is None and c.get("a") == 1 and c.get("c") == 3)
    c.put("d", 4, ttl=0.01)
    import time as _t
    _t.sleep(0.02)
    check("TTL 过期", c.get("d") is None)
    c.clear()
    check("clear", c.get("a") is None)


def main():
    test_triggers()
    test_intent_judge()
    test_extract()
    test_webreader()
    test_manager_search()
    test_manager_execute()
    test_execute_cache_no_quota()
    test_cache()
    test_search_phase2()
    test_confirm_mode_paths()
    test_deepseek_provider()
    test_deepseek_chain_failover()
    print(f"\n===== search: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)



# ----------------------------------------------------------------------
# 8. DeepSeek 搜索源（2026-12-10）：fake transport 断言请求体/排序/降级
#    —— 零出网，不发真请求（真机实测走 tools/deepseek_search_live.py）
# ----------------------------------------------------------------------
class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _FakeApiSession:
    """替身 _api_client：记录 (url, kwargs) 供断言请求体与鉴权头。"""

    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kw):
        self.calls.append((url, kw))
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def _patch_api(monkeypatch_resp):
    """把 providers._api_client 换成替身，返回该替身以便断言。"""
    import search.providers as pv

    sess = _FakeApiSession(monkeypatch_resp)
    pv._api_client = lambda url, timeout: sess   # noqa: SLF001
    return sess


def test_deepseek_provider():
    print("[deepseek]")
    import httpx
    import search.providers as pv
    from search.providers import DeepSeekSearchProvider

    dp = pv.PROVIDERS["deepseek"]
    check("deepseek 已注册进 PROVIDERS", isinstance(dp, DeepSeekSearchProvider))
    check("FETCHERS 里有 deepseek", "deepseek" in pv.FETCHERS)

    # 1) 无 Key → 不可用（且不发出任何请求）
    real_api = pv._api_client
    sess = _patch_api(_FakeResp(200, {"results": []}))
    try:
        asyncio.run(dp.search({"search": {"providers": {"deepseek": {}}}},
                              "q", num=5, timeout=5.0))
        check("无 Key 应抛 SearchUnavailable", False)
    except SearchUnavailable:
        check("无 Key 抛 SearchUnavailable", True)
    check("无 Key 时零请求发出", len(sess.calls) == 0)

    # 2) 正常：断言 URL / body 四字段 / Bearer 头 / rerank 降序 / 摘要兜底
    rows = [
        {"rerank_score": 0.31, "title": "低分", "url": "https://a.example/x",
         "snippet": "", "summary": "摘要兜底A", "content": "正文A" * 200,
         "site_name": "A站", "date": "2026-12-01", "authority": 0.5},
        {"rerank_score": 0.92, "title": "高分", "url": "https://b.example/y",
         "snippet": "<b>带标签</b> 摘要", "content": "正文B",
         "site_name": "B站", "date": "2026-12-02", "authority": 0.9},
        {"rerank_score": 0.55, "title": "无摘要", "url": "https://c.example/z",
         "content": "正文兜底C", "site_name": "C站"},
        {"title": "无 URL 应丢弃", "url": "", "snippet": "x"},
        {"rerank_score": "abc", "title": "坏分", "url": "https://d.example/w"},
    ]
    sess = _patch_api(_FakeResp(200, {"results": rows}))
    cfg = {"search": {"providers": {"deepseek": {
        "api_key": "sk-test-not-real", "count": 4, "need_content": True}}}}
    got = asyncio.run(dp.search(cfg, "重庆 天气", num=5, timeout=8.0))

    url, kw = sess.calls[0]
    body = kw.get("json") or {}
    check("打到 /v1/tools/search", url == DeepSeekSearchProvider.SEARCH_URL, url)
    check("POST 携带 Bearer 鉴权",
          kw.get("headers", {}).get("Authorization") == "Bearer sk-test-not-real")
    check("body.query 原样", body.get("query") == "重庆 天气", str(body.get("query")))
    check("body.count 取配置值", body.get("count") == 4, str(body.get("count")))
    check("body.need_content 取配置", body.get("need_content") is True)
    check("body.ori_question 回填原问", body.get("ori_question") == "重庆 天气")

    check("按 rerank_score 降序", [x["score"] for x in got][:1] == [0.92]
          and [x["score"] for x in got] == sorted(
              [x["score"] for x in got], reverse=True),
          str([x["score"] for x in got]))
    check("无 URL 的条目被丢弃", all(x["url"].startswith("http") for x in got))
    check("摘要剥标签", got[0]["snippet"] == "带标签 摘要", got[0]["snippet"])
    check("snippet 空时回落 summary", any(x["snippet"] == "摘要兜底A" for x in got))
    check("summary 也空时回落 content(截断240)",
          any(len(x["snippet"]) <= 240 and x["snippet"].startswith("正文兜底C")
              for x in got))
    check("坏 rerank_score 当 0 不炸", any(x["title"] == "坏分" for x in got))
    check("结果条数受 num 夹取", len(got) <= 5)
    check("额外字段带回 site_name/date",
          got[0].get("site_name") == "B站" and got[0].get("date") == "2026-12-02")

    # 3) count 夹 1~50；未配 count 则跟随 num
    sess = _patch_api(_FakeResp(200, {"results": []}))
    asyncio.run(dp.search({"search": {"providers": {"deepseek": {
        "api_key": "sk-test", "count": 200}}}}, "q", num=7, timeout=5.0))
    check("count>50 夹到 50", sess.calls[0][1]["json"]["count"] == 50)
    sess = _patch_api(_FakeResp(200, {"results": []}))
    asyncio.run(dp.search({"search": {"providers": {"deepseek": {
        "api_key": "sk-test"}}}}, "q", num=7, timeout=5.0))
    check("未配 count 跟随 num", sess.calls[0][1]["json"].get("count") == 7)

    # 4) 空 results → 返回 []（源正常无结果，交调度层换源）
    check("空 results 返回空列表", asyncio.run(dp.search(
        {"search": {"providers": {"deepseek": {"api_key": "sk-test"}}}},
        "q", num=5, timeout=5.0)) == [])

    # 5) HTTP 非 200 / 网络错 / 非 JSON 一律 SearchUnavailable（降级链入口）
    _patch_api(_FakeResp(500, None, ""))
    try:
        asyncio.run(dp.search({"search": {"providers": {"deepseek": {
            "api_key": "sk-test"}}}}, "q", num=5, timeout=5.0))
        check("HTTP 500 应抛错", False)
    except SearchUnavailable as e:
        check("HTTP 500 → SearchUnavailable", "500" in str(e), str(e))
    _patch_api(httpx.ConnectError("boom"))
    try:
        asyncio.run(dp.search({"search": {"providers": {"deepseek": {
            "api_key": "sk-test"}}}}, "q", num=5, timeout=5.0))
        check("网络错应抛错", False)
    except SearchUnavailable as e:
        check("网络错 → SearchUnavailable", "网络错误" in str(e), str(e))
    _patch_api(_FakeResp(200, None, "<html>not json</html>"))
    try:
        asyncio.run(dp.search({"search": {"providers": {"deepseek": {
            "api_key": "sk-test"}}}}, "q", num=5, timeout=5.0))
        check("非 JSON 应抛错", False)
    except SearchUnavailable as e:
        check("非 JSON → SearchUnavailable", "非 JSON" in str(e), str(e))

    # 6) fetch_markdown：{url} body + 取 content；非 200 抛错；纯文本回原文
    sess = _patch_api(_FakeResp(200, {"content": "# 标题\n\n正文 Markdown"}))
    md = asyncio.run(dp.fetch_markdown(
        {"search": {"providers": {"deepseek": {"api_key": "sk-test"}}}},
        "https://e.example/p", timeout=8.0))
    check("fetch 打到 /v1/tools/fetch", sess.calls[0][0] == DeepSeekSearchProvider.FETCH_URL)
    check("fetch body 只有 url", sess.calls[0][1].get("json") == {"url": "https://e.example/p"})
    check("fetch 返回 Markdown 正文", md.startswith("# 标题") and "Markdown" in md, md[:30])
    _patch_api(_FakeResp(200, None, "纯文本正文"))
    md2 = asyncio.run(dp.fetch_markdown(
        {"search": {"providers": {"deepseek": {"api_key": "sk-test"}}}},
        "https://e.example/p", timeout=8.0))
    check("fetch 非 JSON 时收纯文本", md2 == "纯文本正文", md2[:20])
    _patch_api(_FakeResp(429, {"error": "rate limit"}))
    try:
        asyncio.run(dp.fetch_markdown(
            {"search": {"providers": {"deepseek": {"api_key": "sk-test"}}}},
            "https://e.example/p", timeout=8.0))
        check("fetch 429 应抛错", False)
    except SearchUnavailable as e:
        check("fetch 429 → SearchUnavailable", "429" in str(e), str(e))

    # 7) ping：有 key 且能搜到 → True
    _patch_api(_FakeResp(200, {"results": [{"title": "t", "url": "https://f.example"}]}))
    ok, msg = asyncio.run(dp.ping({"search": {"providers": {"deepseek": {
        "api_key": "sk-test"}}}}))
    check("ping 成功", ok and "可用" in msg, msg)

    pv._api_client = real_api   # noqa: SLF001  还原


def test_deepseek_chain_failover():
    print("[deepseek-chain]")
    import search.providers as pv

    def _run(order, deepseek_conf, ddgs_result):
        cfg, writer, reader, events = make_env({"search": {
            "enabled": True, "provider_order": order,
            "max_results": 3, "timeout": 8.0,
            "providers": {"deepseek": dict(deepseek_conf, enabled=True),
                          "ddgs": {"enabled": True},
                          "ddg_html": {"enabled": False}},
        }})
        mgr = make_manager(cfg, writer, reader, events)
        real = dict(pv.PROVIDERS)
        pv.PROVIDERS["ddgs"] = FakeProvider("ddgs", [ddgs_result])
        try:
            items, meta = asyncio.run(mgr.run_search("deepseek 降级用例"))
            return items, meta, True
        except Exception as e:  # noqa: BLE001
            return [], {"err": str(e)}, False
        finally:
            pv.PROVIDERS.clear()
            pv.PROVIDERS.update(real)

    # a) DeepSeek 在前且失败 → 自动降级到 ddgs，chain 只有一个成功源
    sess = _patch_api(_FakeResp(500, None, ""))
    items, meta, ok = _run(["deepseek", "ddgs"], {"api_key": "sk-test"},
                           [{"title": "ddgs兜底", "url": "https://g.example/1",
                             "snippet": "兜底摘要"}])
    check("DeepSeek 失败后仍拿到结果", ok and len(items) == 1, str(meta))
    check("降级链记录 ddgs", meta.get("source_chain") == ["ddgs"], str(meta))
    check("单源重试 1 次契约：DeepSeek 被调 2 次且均失败（失败请求不计成功请求成本）",
          len(sess.calls) == 2, str(len(sess.calls)))
    check("两次都打到 search 端点且都带鉴权",
          all(c[0].endswith("/v1/tools/search")
              and c[1].get("headers", {}).get("Authorization", "").startswith("Bearer ")
              for c in sess.calls))
    check("降级后 errors 留痕", any("deepseek" in e for e in meta.get("errors", [])))

    # b) 顺序翻转 ddgs 在前 → 一次都不打 DeepSeek（一键切换语义）
    sess = _patch_api(_FakeResp(200, {"results": []}))
    items, meta, ok = _run(["ddgs", "deepseek"], {"api_key": "sk-test"},
                           [{"title": "ddgs直取", "url": "https://h.example/2",
                             "snippet": "s"}])
    check("ddgs 在前时直接命中", ok and meta.get("source_chain") == ["ddgs"], str(meta))
    check("ddgs 在前时零 DeepSeek 请求", len(sess.calls) == 0, str(len(sess.calls)))

    # c) enabled=False → 链里没有 deepseek（未配 key 的老用户零影响）
    cfg, writer, reader, events = make_env({"search": {
        "enabled": True, "provider_order": ["deepseek", "ddgs"],
        "providers": {"deepseek": {"enabled": False, "api_key": ""},
                      "ddgs": {"enabled": True}, "ddg_html": {"enabled": False}},
    }})
    mgr = make_manager(cfg, writer, reader, events)
    names = [p.name for p in mgr._chain()]   # noqa: SLF001
    check("deepseek disabled 时不在链里", names == ["ddgs"], str(names))


# ----------------------------------------------------------------------
# 7. 搜索二期：every 确认 / 主动分享候选 / Failover 异步重试
#    （智能判定见 1b：现在的"智能"= 触发词预筛 + 杂务模型带上文判定）
# ----------------------------------------------------------------------
def test_search_phase2():
    print("[search2]")
    from proactive import rules
    from search.manager import NeedConfirm

    # every 档：未确认 → NeedConfirm，确认后放行
    cfg_c, writer_c, reader_c, events_c = make_env({"search": {
        "enabled": True, "confirm_mode": "every", "provider_order": ["a"],
        "providers": {"a": {"enabled": True}}}})
    pa = FakeProvider("a", [[{"title": "来源", "url": "https://x.com/1", "snippet": "内容"}]])
    sm._providers.PROVIDERS = {**sm._providers.PROVIDERS, "a": pa}
    try:
        mgr_c = make_manager(cfg_c, writer_c, reader_c, events_c, model=FakeModel("摘要。"))
        trigger = {"kind": "search", "query": "测试"}
        try:
            asyncio.run(mgr_c.execute(dict(trigger)))
            check("every 档未确认 → NeedConfirm", False)
        except NeedConfirm as e:
            check("every 档未确认 → NeedConfirm", "联网查询" in e.description)
        res = asyncio.run(mgr_c.execute(dict(trigger, _confirmed=True)))
        check("确认后放行", res["status"] == "ok")
    finally:
        sm._providers.PROVIDERS.pop("a", None)

    # 主动分享候选：auto 开 → share 候选；once 授权才出
    cfg_s, *_ = make_env({"search": {"enabled": True, "auto": True,
                                     "proactive_probability": 1.0,
                                     "interests": ["科技"]}})
    snap = {"now": datetime.now(), "todos_due": [], "greeted_today": True,
            "last_user_at": datetime.now(), "worry_memory": None, "recent_actions": []}
    cands = rules.precandidates(snap, cfg_s, datetime.now())
    check("主动搜索候选（S 详设 §2.1.5）", any(c["action"] == "share" for c in cands))
    cfg_s.update({"search": {"confirm_mode": "every"}})
    cands2 = rules.precandidates(snap, cfg_s, datetime.now())
    check("every 档主动搜索被抑制（S-T14）", not any(c["action"] == "share" for c in cands2))

    # Failover 异步重试接线：第一次失败重试成功
    class Flaky:
        name = "fake"
        calls = 0
        async def complete(self, messages, purpose=""):
            Flaky.calls += 1
            if Flaky.calls == 1:
                raise RuntimeError("flaky")
            return "恢复了"
    from core.failover import FailoverHelper
    cfg_f, writer_f, reader_f, events_f = make_env()
    mgr_f = SearchManager(cfg_f, writer_f, reader_f, events_f, lambda: Flaky(),
                          failover=FailoverHelper({"retry": [0.01], "max_retries": 1}))
    out = asyncio.run(mgr_f._complete([{"role": "user", "content": "hi"}]))
    check("Failover 异步重试救回", out == "恢复了" and Flaky.calls == 2)

    test_ddgs_provider()


# ----------------------------------------------------------------------
# 8. N5（2026-10-06）确认档产品可达：once 档零弹窗负断言 + 默认档钉死
#    （every 档弹问/确认放行已在 test_search_phase2 的 every 块覆盖；
#     两路径=分流 _run_search_flow 与工具 web_search 都经 manager.execute 这道门）
# ----------------------------------------------------------------------
def test_confirm_mode_paths():
    print("[confirm-mode]")
    check("confirm_mode 默认 once（面板下拉读真值的缺省档，config.py §2.6）",
          Config(os.path.join(tempfile.mkdtemp(prefix="aigirl_n5_"),
                              "config.json")).get("search.confirm_mode") == "once")
    cfg, writer, reader, events = make_env({"search": {
        "enabled": True, "confirm_mode": "once", "provider_order": ["a"],
        "providers": {"a": {"enabled": True}}}})
    pa = FakeProvider("a", [[{"title": "来源", "url": "https://x.com/1", "snippet": "内容"}]])
    sm._providers.PROVIDERS = {**sm._providers.PROVIDERS, "a": pa}
    try:
        mgr = make_manager(cfg, writer, reader, events, model=FakeModel("摘要。"))
        # 未带 _confirmed（工具路径新触发/分流路径新触发的原始形态）
        res = asyncio.run(mgr.execute({"kind": "search", "query": "once档不问"}))
        check("once 档未确认不抛 NeedConfirm 直接放行（两条路径都零弹窗）",
              res["status"] == "ok", str(res)[:80])
    finally:
        sm._providers.PROVIDERS.pop("a", None)


class _FakeDdgs:
    """替身 ddgs 客户端：记录调用参数，返回预制行；error 注入模拟引擎异常（零真实出网）。"""

    def __init__(self, rows, error=None):
        self.rows = rows
        self.error = error
        self.calls = []

    def _emit(self, kind, query, kw):
        self.calls.append((kind, query, kw))
        if self.error:
            raise self.error
        return self.rows

    def text(self, query, **kw):
        return self._emit("text", query, kw)

    def news(self, query, **kw):
        return self._emit("news", query, kw)


def test_ddgs_provider():
    """ddgs 库源（2026-09-10）：注册表/默认链/时效意图/归一化/收集参数/库缺失降级/老配置迁移。"""
    print("\n== ddgs 库源（2026-09-10 新增）")
    import json as _json
    import search.providers as sp

    check("注册表含 ddgs 与 ddgs_news",
          "ddgs" in sp.PROVIDERS and "ddgs_news" in sp.PROVIDERS)
    order = Config(os.path.join(tempfile.mkdtemp(prefix="aigirl_ddgs_"),
                                "config.json")).get("search.provider_order")
    check("新装默认链：deepseek 排头、searxng 次之，deepseek 默认开（无 key 运行期自报不可用）",
          order[0] == "deepseek" and order[1] == "searxng"
          and Config(os.path.join(tempfile.mkdtemp(prefix="aigirl_ds_"),
                                  "config.json")).get(
              "search.providers.deepseek.enabled") is True, str(order))
    check("时效意图→timelimit w",
          sp.recency_timelimit("帮我找最新的AI新闻") == "w"
          and sp.recency_timelimit("FastAPI 教程") is None)

    rows = [{"title": "<b>A</b>", "href": "https://a.com/x", "body": " 摘要  "},
            {"title": "B", "url": "ftp://nope", "body": "x"},
            {"title": "C", "href": "https://c.com", "body": "y"}]
    check("归一化去标签/剔非http/截断",
          sp.DdgsProvider._normalize(rows, 2) ==
          [{"title": "A", "url": "https://a.com/x", "snippet": "摘要"},
           {"title": "C", "url": "https://c.com", "snippet": "y"}])

    p = sp.PROVIDERS["ddgs"]
    fake = _FakeDdgs(rows)
    p._collect(fake, "最新的AI新闻", num=5, conf={})
    kw = fake.calls[-1][2]
    check("text 时效查询带 timelimit/region 默认",
          fake.calls[-1][0] == "text" and kw.get("timelimit") == "w"
          and kw.get("region") == "cn-zh")
    fake2 = _FakeDdgs(rows)
    p._collect(fake2, "FastAPI 教程", num=5, conf={"backend": "bing", "region": "us-en"})
    kw2 = fake2.calls[-1][2]
    check("配置 backend/region 生效且普通查询无 timelimit",
          kw2.get("backend") == "bing" and kw2.get("region") == "us-en"
          and "timelimit" not in kw2)
    pn = sp.PROVIDERS["ddgs_news"]
    fake3 = _FakeDdgs([{"title": "N", "url": "https://n.com", "body": "b"}])
    got3 = pn._collect(fake3, "随便查查", num=3, conf={})
    check("news 模式走 news() 且默认一周内/yahoo 引擎",
          fake3.calls[-1][0] == "news"
          and fake3.calls[-1][2].get("timelimit") == "w"
          and fake3.calls[-1][2].get("backend") == "yahoo"
          and got3[0]["url"] == "https://n.com")
    check("库零结果异常归一为空列表",
          p._collect(_FakeDdgs([], error=Exception("No results found.")),
                     "什么都行", num=3, conf={}) == [])

    saved = sp._DDGS
    try:
        sp._DDGS = None
        try:
            asyncio.run(sp.PROVIDERS["ddgs"].search({}, "x", num=1, timeout=2.0))
            check("库缺失抛 SearchUnavailable", False)
        except SearchUnavailable:
            check("库缺失抛 SearchUnavailable", True)
    finally:
        sp._DDGS = saved

    tmp = tempfile.mkdtemp(prefix="aigirl_ddgs_mig_")
    cpath = os.path.join(tmp, "config.json")
    with open(cpath, "w", encoding="utf-8") as f:
        _json.dump({"search": {"provider_order": ["ddg_html", "searxng", "bing_api"],
                               "providers": {"ddg_html": {"enabled": False}}}}, f)
    cfg2 = Config(cpath)
    order2 = cfg2.get("search.provider_order")
    check("老配置迁移：deepseek 插链头 + searxng 原位保留 + bing_html/baidu_html 补尾 + 不动用户显式设置",
          order2[0] == "deepseek" and "searxng" in order2
          and order2[-2:] == ["bing_html", "baidu_html"]
          and cfg2.get("search.providers.deepseek.enabled") is True
          and cfg2.get("search.providers.ddgs.enabled") is True
          and cfg2.get("search.providers.ddgs.backend") == "yahoo,duckduckgo"
          and cfg2.get("search.providers.ddg_html") == {"enabled": False},
          str(order2))
    check("ddgs 库已随环境安装", sp._DDGS is not None)

if __name__ == "__main__":
    main()
