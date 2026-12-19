"""SearchManager：搜索与网页阅读的调度中枢（S 详设 §2.1~2.4/§2.7~2.8）。

触发判定两层（2026-10-15 用户定案）：
- **程序管确定性**：URL → 网页阅读直通（不走 AI）；触发词只做**本地预筛**（0 AI、
  0 延迟），命中说明这条消息有搜索嫌疑、值得花一次判定；≤3 字符短消息跳过（S-T02）。
- **AI 管理解判断**：真正的"要不要搜 / 搜什么词"由杂务模型**带上文**判定
  （`judge_intent`）。此前"搜索吧"会被本地规则抠出语气词当查询词（僵化反应的根因），
  现在 query 由模型从上下文补全成能独立成立的搜索词；判为不搜 → 该消息照常走聊天主链
  （主模型仍可自主调 web_search 工具）。

判定失败/超时/输出垃圾/query 空 → **一律不搜**（2026-10-15 定案），绝不让"拿不到判定"
退化成"用残渣去搜"。取代 2026-09-09~2026-10-15 之间"智能判定全废、模糊意图只交主模型"
的过渡定案。

执行一律后台任务（main._run_search_flow），绝不阻塞 WS 主线程（G9 铁律）；
并发由 asyncio 信号量限流（max_concurrent），每分钟配额超限友好缓一缓。
"""
import asyncio
import hashlib
import logging
import os
import re
import sqlite3
import time
from collections import deque
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

from core.cache import TtlLruCache
from core.llm_json import parse_json_block
from . import providers as _providers
from .webreader import WebReader, WebReadError, ReadResult, page_domain

logger = logging.getLogger(__name__)

# 搜索线索词（**本地预筛**用，0 AI：命中才值得让杂务模型带上下文判一次，S 详设 §2.1.1）
SEARCH_TRIGGER_WORDS = ("帮我查查", "帮我查", "帮我搜", "帮我找找", "查一下", "搜一下",
                        "查一查", "搜索一下", "查查", "搜搜", "找找", "搜索")

# 搜索意图判定 prompt（杂务模型 + temperature≈0）：判定 + 把 query 从上文补全成独立搜索词
SEARCH_JUDGE_SYS = (
    "你在判断用户最新一条消息是不是在让助手联网去查东西，并给出搜索词。\n"
    "规则：\n"
    "1. 明确让你查/搜（如「帮我查X」「搜一下X」「搜索吧」）→ search=true。\n"
    "2. 只是提到「搜索/查/找」这些字眼、但不是在让你去查（抱怨搜索慢、陈述自己查过、"
    "开玩笑、泛指）→ search=false。\n"
    "3. 问候、情绪、闲聊、评价、发链接 → search=false。\n"
    "4. search=true 时，query 给**能独立成立的搜索关键词**：消息里没写要查什么，"
    "就从上面的对话里找回刚聊到的主题；补全代词和省略（「那北京呢」→「北京 天气」），"
    "「吧/啊/一下/帮我」这类语气词去掉，用自己的词概括，引号省掉。\n"
    "5. 上下文里也找不到可查的主题 → search=false。\n"
    "只给 JSON：{\"search\": true/false, \"query\": \"关键词\", \"reason\": \"一句理由\"}"
)
_URL_RE = re.compile(r"https?://[^\s<>\"'）】」』。，！？；、]+")
_TRACKING_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                  "ref", "ref_src", "spm", "from", "share_token")


# 裁剪模式下剔除的重依赖源（契约 §2）：ddgs 依赖 Rust primp 原生库，安卓编不过；
# 纯 httpx+HTML 解析的源（deepseek/searxng/ddg_html/bing_html/baidu_html）全部保留。
CUT_PRUNED_PROVIDERS = {"ddgs", "ddgs_news"}

# 未显式配置 enabled 时默认启用的源（HTML/零 Key 源 + deepseek；其余 API 源默认关）
_DEFAULT_ENABLED = {"ddgs", "ddg_html", "bing_html", "baidu_html", "deepseek"}


class SearchBlocked(Exception):
    """联网总闸关闭：绝不发起出网请求（S5）。"""

    def __init__(self, message: str = ""):
        super().__init__(message)
        self.message = message


class RateLimited(Exception):
    """每分钟配额用尽：本轮缓一缓（偏差 P6：排队延后改为提示+可重试）。"""


class EmptyResults(Exception):
    """源都正常但没搜到东西（区别于"全失败"，话术不同）。"""


class NeedConfirm(Exception):
    """every 档：每次联网前需用户确认（S 详设 §2.6 档 B）。"""

    def __init__(self, description: str):
        super().__init__(description)
        self.description = description


def query_hash(query: str) -> str:
    return hashlib.sha1("".join(query.lower().split()).encode("utf-8")).hexdigest()[:16]


def url_sig(url: str) -> str:
    """URL 归一化：去追踪参数/fragment，host 小写（跨源去重 key，§2.3.2）。"""
    try:
        p = urlparse(url)
        keep = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                if k.lower() not in _TRACKING_KEYS]
        return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"),
                           p.params, urlencode(keep), ""))
    except ValueError:
        return url


def extract_urls(text: str, limit: int = 5) -> list[str]:
    """从消息里抽 URL（去尾部标点），供网页阅读分支。"""
    urls = []
    for m in _URL_RE.finditer(text or ""):
        url = m.group(0).rstrip(".,;:)）】」』\"'")
        if url not in urls:
            urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def keyword_hit(text: str) -> bool:
    """本地预筛：命中搜索线索词 → True（只表示"值得花一次杂务模型判定"，不产出 query）。

    2026-10-15 定案：旧 `keyword_query` 把触发词后面的残渣直接当查询词（"我说搜索吧"→
    "吧"），是僵化反应的根因，已废除；query 一律归杂务模型带上文生成（见 judge_intent）。
    """
    return any(w in (text or "") for w in SEARCH_TRIGGER_WORDS)


def decide_trigger(text: str, cfg: dict) -> dict | None:
    """入口分流（确定性部分，0 AI）：read（URL 直通）| candidate（待判定）| None。

    触发词命中不直接搜，只返回 candidate：调用方（chat_pipeline 分流）再让杂务模型
    带上文判定要不要搜、搜什么（judge_intent）——"程序管确定性，AI 管理解判断"。
    """
    text = text or ""
    if urls := extract_urls(text, int(cfg.get("search.max_batch_web", 5))):
        return {"kind": "read", "urls": urls}
    if len(text.strip()) <= 3:      # 短消息跳过一切搜索决策（S-T02）
        return None
    if keyword_hit(text):
        return {"kind": "candidate"}
    return None


# 失败/兜底台词池（她不在线也能给可见回应，S4；与游戏台词池同先例）
FAIL_LINES = {
    "blocked": "那我先不连网啦……你要是想让我查，去「设置 → 搜索」把联网总闸打开就行。",
    "rate_limited": "刚刚连查得有点多，我缓一缓哈，你过会儿再说一次～",
    "all_failed": ["啊，我这边好像连不上网了……可能是没网，也可能是搜索口都堵了，你帮我看看连接？",
                   "呜，这次没查出来，网络好像不太给面子……要不要再试一次？"],
    "empty": ["「{query}」这个我没查到什么有用的，换个说法我们再试一次？"],
    "read_fail": ["那篇好像拿不到了……链接可能失效了，或者网站把咱们拒了。你要不要再发一个？"],
    "low_ratio": ["这页好像没啥好读的……正文被脚本和导航裹住了，你点开原文看看吧。"],
}


class SearchManager:
    def __init__(self, config, writer, reader, events, model_getter,
                 web_reader: WebReader | None = None, failover=None):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.events = events
        self.model_getter = model_getter        # 摘要用便宜模型（memory 小模型回退聊天模型）
        self.failover = failover                # core.failover.FailoverHelper（统一失败链）
        self.reader_web = web_reader or WebReader(config)
        self.search_cache = TtlLruCache(max_entries=100)
        self.web_cache = TtlLruCache(max_entries=50)
        self._sent_timestamps: deque = deque()  # 每分钟滑动窗口
        self._semaphore = asyncio.Semaphore(max(1, int(config.get("search.max_concurrent", 2))))
        # 本机 SearXNG 监督者（composition 属性注入；None=未托管，直连配置地址）
        self.searxng_supervisor = None
        # 最近一次成功命中源（chain_status 状态条只读展示；进程内记忆，重启清零）
        self.last_hit = {"active": "", "hit": "", "hit_index": 0}

    # ------------------------------------------------------------------
    # 限流 / 总闸（程序确定性，S5/§2.7）
    # ------------------------------------------------------------------
    @staticmethod
    def _is_cut_mode(cfg) -> bool:
        """能力裁剪判定（契约 §2）：env ``AIGIRL_SEARCH_CUT`` 优先，配置 ``search.cut_mode`` 次之。

        裁剪语义已从「整链禁搜」改为「只裁安卓编不过的重依赖」：在线 HTML/HTTPS 源保留。
        """
        env = os.environ.get("AIGIRL_SEARCH_CUT", "").strip().lower()
        if env in ("1", "true", "yes", "on"):
            return True
        return bool(cfg.get("search.cut_mode", False))

    def _is_android_mode(self) -> bool:
        """安卓/裁剪运行时：``AIGIRL_PLATFORM=android`` / 安卓桥可用 / cut 模式任一命中。"""
        plat = os.environ.get("AIGIRL_PLATFORM", "").strip().lower()
        if plat in ("android", "mobile", "手机"):
            return True
        try:
            from security.providers import running_on_android
            if running_on_android():
                return True
        except Exception:  # noqa: BLE001  桥不可用时按配置口径走
            pass
        return self._is_cut_mode(self.cfg)

    def _gate(self):
        # 裁剪模式不再整链禁搜（契约 §2）：只裁重依赖源，在线源照常可被选中。
        if not bool(self.cfg.get("search.enabled", False)):
            raise SearchBlocked()

    def _acquire(self):
        max_per_min = int(self.cfg.get("search.max_per_minute", 10))
        now = time.monotonic()
        while self._sent_timestamps and now - self._sent_timestamps[0] > 60:
            self._sent_timestamps.popleft()
        if len(self._sent_timestamps) >= max_per_min:
            raise RateLimited()
        self._sent_timestamps.append(now)

    # ------------------------------------------------------------------
    # 搜索（§2.2.3 降级换源 + §2.1.4 缓存 + §2.3.2 去重）
    # ------------------------------------------------------------------
    def _chain(self) -> list:
        android = self._is_android_mode()
        order_key = ("search.provider_order_android" if android
                     else "search.provider_order")
        order = self.cfg.get(
            order_key,
            ["deepseek", "searxng", "ddgs", "ddg_html", "bing_html",
             "baidu_html", "bing_api"])
        conf = self.cfg.get("search.providers", {}) or {}
        chain: list = []
        skipped: list[str] = []
        for name in order:
            provider = _providers.PROVIDERS.get(name)
            if provider is None:
                continue
            if android and name in CUT_PRUNED_PROVIDERS:
                skipped.append(name)   # primp 无 Android wheel：记日志跳过，不抛错中断
                continue
            enabled = bool((conf.get(name) or {}).get("enabled", name in _DEFAULT_ENABLED))
            if enabled:
                chain.append(provider)
        if skipped:
            logger.info("裁剪模式跳过不可用源：%s（在线源保留）", skipped)
        return chain

    def chain_names(self) -> list[str]:
        """当前生效链上的源名（启动日志 / 设置页状态条用）。"""
        return [p.name for p in self._chain()]

    def chain_snapshot(self) -> dict:
        """chain_status · 搜索段：order=当前生效链；active/hit=最近命中源；hit_index=位次。"""
        names = self.chain_names()
        last = self.last_hit
        return {"order": names, "active": last["active"], "hit": last["hit"],
                "hit_index": last["hit_index"]}

    def _dedupe(self, items: list[dict], block_domains: list[str]) -> list[dict]:
        """跨源 URL 去重（归一化 sig，保留先到=优先级高的源）+ 域名黑名单。"""
        blocked = [d.lower().strip() for d in (block_domains or []) if d.strip()]
        seen, out = set(), []
        for item in items:
            sig = url_sig(item["url"])
            if not sig or sig in seen:
                continue
            host = page_domain(item["url"]).lower()
            if any(host == b or host.endswith("." + b) for b in blocked):
                continue
            seen.add(sig)
            out.append(item)
        return out

    async def _ensure_searxng_ready(self) -> None:
        """调 searxng 源前：本机且 manage_local 时先 ensure_ready（manual 档不自动起）。

        起不来只记日志 + 抛 SearchUnavailable 跳过该源，不阻断后续 ddgs/ddg_html
        （契约 §2.2/§5；验收口径 5）。监督者内部已判非本机 / 外部托管 / manual。
        """
        sup = self.searxng_supervisor
        if sup is None:
            return
        conf = self.cfg.get("search.providers.searxng", {}) or {}
        url = str(conf.get("url") or "").strip()
        # 远程地址 / 外部托管（manage_local=False）：本机 supervisor 不托管，
        # 跳过就绪闸，直接交 provider 发远程 HTTP 请求（手机连 PC SearXNG 场景）。
        if conf.get("manage_local") is False or (url and not _providers._is_local(url)):
            return
        res = await sup.ensure_ready()
        if not res.get("ok"):
            raise _providers.SearchUnavailable(
                f"searxng 未就绪: {res.get('reason')}")
        sup.note_activity()

    async def run_search(self, query: str) -> tuple[list[dict], dict]:
        """返回 (items, meta)；全失败抛 SearchError（调用方兜底）。meta 带来源链/缓存命中。"""
        key = query_hash(query)
        ttl = float(self.cfg.get("search.cache_ttl_sec", 3600))
        cached = self.search_cache.get(key)
        if cached is not None:
            return cached, {"cache_hit": True, "source_chain": ["cache"]}

        timeout = float(self.cfg.get("search.timeout", 10.0))
        num = int(self.cfg.get("search.max_results", 5))
        errors, chain, any_source_ok = [], [], False
        for provider in self._chain():
            if provider.name == "searxng":
                try:
                    await self._ensure_searxng_ready()
                except _providers.SearchUnavailable as e:
                    errors.append(f"searxng#pre: {e}")
                    logger.warning("searxng 未就绪，跳过该源: %s", e)
                    continue
            for attempt in (1, 2):  # 单源重试 1 次再换源（§2.2.3）
                try:
                    async with self._semaphore:
                        items = await provider.search(self.cfg.data, query, num=num,
                                                      timeout=timeout)
                    any_source_ok = True
                    items = self._dedupe(items, self.cfg.get("search.block_domains", []))
                    if items:
                        chain.append(provider.name)
                        self.last_hit = {"active": provider.name, "hit": provider.name,
                                         "hit_index": len(chain)}
                        self.search_cache.put(key, items, ttl)
                        return items, {"cache_hit": False, "source_chain": chain,
                                       "errors": errors}
                    break  # 源正常但零结果 → 试下一源
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{provider.name}#{attempt}: {e}")
                    logger.warning("Search via %s attempt %d failed: %s",
                                   provider.name, attempt, e)
        if any_source_ok and not errors:
            raise EmptyResults(query)   # 源都正常、确实没结果
        raise _providers.SearchError("; ".join(errors)[:200] or "所有搜索源都失败了")

    # ------------------------------------------------------------------
    # 网页阅读（§2.4，web_cache 短留）
    # ------------------------------------------------------------------
    async def read_url(self, url: str) -> ReadResult:
        key = f"web:{url_sig(url)}"
        ttl = float(self.cfg.get("web_reading.cache_ttl_sec", 3600))
        cached = self.web_cache.get(key)
        if cached is not None:
            return cached
        result = await self.reader_web.read(url)
        self.web_cache.put(key, result, ttl)
        return result

    # ------------------------------------------------------------------
    # 意图判定（§2.1.1/§2.1.3：杂务模型带上文，失败一律不搜）
    # ------------------------------------------------------------------
    async def judge_intent(self, text: str, context: list[str] | None = None) -> dict | None:
        """杂务模型带上文判定：返回 {"kind": "search", "query": q} 或 None（不搜）。

        context 是近期对话行（["我：…", "她：…"]），query 允许由模型从上文补全
        ——"我说搜索吧"要查的东西在上文里，本地规则抠不出来，这一步就是为了它。
        判定失败/超时/输出垃圾/query 空 → 一律 None（交主链，由主模型自主调 web_search）。
        """
        text = (text or "").strip()
        if not text:
            return None
        lines = "\n".join(context or [])
        user = (f"近期对话（我=用户，她=助手）：\n{lines}\n\n" if lines else "") + f"最新消息：{text}"
        raw = await self._complete(
            [{"role": "system", "content": SEARCH_JUDGE_SYS},
             {"role": "user", "content": user}],
            timeout=float(self.cfg.get("search.intent_timeout", 6.0)), purpose="搜索判定")
        try:
            data = parse_json_block(raw or "")
        except Exception:  # noqa: BLE001
            data = None
        if not isinstance(data, dict) or not data.get("search"):
            return None
        query = str(data.get("query") or "").strip().strip("\"'“”「」").strip()
        if not query:
            return None       # 说要搜却没给词 = 判定不可用，一律不搜
        return {"kind": "search", "query": query[:60]}

    # ------------------------------------------------------------------
    # 摘要（§2.3.5：便宜模型，失败模板兜底不阻塞送达）
    # ------------------------------------------------------------------
    async def _complete(self, prompt: list[dict], timeout: float = 25.0,
                        purpose: str = "搜索摘要") -> str | None:
        model = None
        try:
            model = self.model_getter()
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return None
        try:
            import asyncio as _aio
            if self.failover is not None:
                # 统一失败链（X 文档）：便宜模型调用重试 1 次
                text = await _aio.wait_for(
                    self.failover.run_async(lambda: model.complete(prompt, purpose=purpose), attempts=1),
                    timeout)
            else:
                text = await _aio.wait_for(model.complete(prompt, purpose=purpose), timeout)
            text = (text or "").strip()
            return text[:800] or None
        except Exception as e:  # noqa: BLE001
            logger.warning("Search cheap-model call failed (%s): %s", purpose, e)
            return None

    async def summarize_search(self, query: str, items: list[dict]) -> str:
        model = None
        try:
            model = self.model_getter()
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return self._rule_search_summary(query, items)   # S-T20：小模型未配 → 规则兜底
        lines = "\n".join(
            f"{i + 1}. [{item['title']}]（{page_domain(item['url'])}）：{item['snippet'][:120]}"
            for i, item in enumerate(items[:5]))
        text = await self._complete([
            {"role": "system",
             "content": f"你刚帮用户搜了「{query}」。用你的口吻告诉用户查到了什么："
                        "一两句话概括主要信息，可以点出值得看的来源。"
                        "就着来源里的内容讲，来源没有的就别替它补。"
                        "动作标注、罗列、'AI'都不出现，只给这段话。"},
            {"role": "user", "content": f"搜索来源：\n{lines}"},
        ])
        return text or self._rule_search_summary(query, items)

    @staticmethod
    def _rule_search_summary(query: str, items: list[dict]) -> str:
        first = items[0]["snippet"] or items[0]["title"]
        return f"帮你查了「{query}」，比较靠谱的说法是：{first[:120]}"

    async def summarize_read(self, url: str, result: ReadResult) -> str:
        model = None
        try:
            model = self.model_getter()
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return f"这篇我大概读了一下：{result.text[:120]}……" if result.text else ""
        text = await self._complete([
            {"role": "system",
             "content": "你刚替用户读了一篇网页，把内容讲给他听：3~5 句，说清楚这篇讲了什么、"
                        "关键结论是什么。就着正文讲，正文没有的就别替它补。"
                        "动作标注和'AI'都不出现，只给这段话。"},
            {"role": "user", "content": f"标题：{result.title or url}\n正文：\n{result.text[:6000]}"},
        ])
        return text or (f"这篇我大概读了一下：{result.text[:120]}……" if result.text else "")

    # ------------------------------------------------------------------
    # 执行入口（供 main 的后台任务调用）：gate → 限流 → 执行 → 留痕
    # ------------------------------------------------------------------
    async def execute(self, trigger: dict) -> dict:
        """执行一次触发，返回 {status, content, kind, query}。status 对应 S 详设失败矩阵。"""
        kind = trigger["kind"]
        query = trigger.get("query") or ""
        status, content, source_chain, cache_hit = "ok", "", "", False
        blocked_reason = ""
        try:
            self._gate()
            # every 档：每次联网前确认（S 详设 §2.6 档 B；once 开启即授权）
            if str(self.cfg.get("search.confirm_mode", "once")) == "every" \
                    and not trigger.get("_confirmed"):
                what = trigger.get("query") or (trigger.get("urls") or [""])[0]
                raise NeedConfirm(f"将联网查询「{what[:30]}」，搜索词/网址会发往对应服务")
            # 缓存命中不耗配额：先查缓存，命中则跳过 _acquire（配额只限真实出网）
            _cached = False
            try:
                if kind == "read" and trigger.get("urls"):
                    _cached = self.web_cache.get(f"web:{url_sig(trigger['urls'][0])}") is not None
                elif kind != "read" and query:
                    _cached = self.search_cache.get(query_hash(query)) is not None
            except Exception:  # noqa: BLE001
                _cached = False
            if not _cached:
                self._acquire()
            if kind == "read":
                content, status, source_chain, cache_hit = await self._do_read(trigger)
            else:
                content, status, source_chain, cache_hit = await self._do_search(trigger)
        except NeedConfirm:
            raise                       # 档 B 确认问询：透传给调用方（main 弹确认）
        except SearchBlocked as e:
            status, content = "blocked", FAIL_LINES["blocked"]
            blocked_reason = e.message
        except RateLimited:
            status, content = "rate_limited", FAIL_LINES["rate_limited"]
        except EmptyResults:
            status = "empty"
            content = FAIL_LINES["empty"][0].format(query=trigger.get("query") or "")
        except Exception as e:  # noqa: BLE001
            logger.warning("Search execute failed: %s", e)
            status = "read_fail" if kind == "read" else "all_failed"
            import random as _r
            content = _r.choice(FAIL_LINES[status])
        self._log(kind, status, trigger, source_chain, cache_hit)
        self.events.emit("search_done", {"query": query, "kind": kind, "status": status},
                         importance=2, session_id=self._session_id(), actor="assistant")
        return {"status": status, "content": content, "kind": kind, "query": query,
                "reason": blocked_reason}

    async def _do_search(self, trigger: dict) -> tuple[str, str, list, bool]:
        query = trigger["query"]
        items, meta = await self.run_search(query)
        summary = await self.summarize_search(query, items)
        sources = "\n".join(
            f"{i + 1}. [{item['title'][:40] or page_domain(item['url'])}]({item['url']})"
            for i, item in enumerate(items[:5]))
        content = f"{summary}\n\n来源：\n{sources}"
        return content, "ok", meta["source_chain"], meta["cache_hit"]

    async def _do_read(self, trigger: dict) -> tuple[str, str, list, bool]:
        url = trigger["urls"][0]     # 刀9：批量读 URL 列表由调用方逐条触发
        result = await self.read_url(url)
        min_ratio = float(self.cfg.get("web_reading.min_text_ratio", 0.1))
        if result.used_source == "local" and result.text_ratio < min_ratio:
            import random as _r
            return _r.choice(FAIL_LINES["low_ratio"]), "low_ratio", ["local"], False
        summary = await self.summarize_read(url, result)
        if not summary:
            raise WebReadError("empty page")
        note = "（全文太长，以上是要点，点原文看完整版）" if result.truncated else ""
        title = result.title or page_domain(url)
        content = f"{summary}{note}\n\n原文：[{title[:40]}]({url})"
        return content, "ok", [result.used_source], False

    def _session_id(self):
        row = self.reader.query_one("SELECT id FROM sessions WHERE is_active=1 LIMIT 1")
        return row["id"] if row else None

    def _log(self, kind: str, status: str, trigger: dict, source_chain, cache_hit: bool):
        """search_log 留痕（§1.3.2：本地留"够还原"的记录，网页正文不落盘）。"""
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO search_log (query, kind, status, source_chain, cache_hit) "
                "VALUES (?,?,?,?,?)",
                (trigger.get("query") or trigger.get("urls", [""])[0], kind, status,
                 ",".join(source_chain or []), 1 if cache_hit else 0))
        try:
            self.writer.execute(_do)
        except Exception:  # noqa: BLE001
            logger.exception("search_log write failed")

    async def ping_source(self, name: str) -> tuple[bool, str]:
        """测试源（设置页按钮）。异步：handler 用 create_task 调，不占消息循环。"""
        provider = _providers.PROVIDERS.get(name)
        if provider is None:
            return False, "未知源"
        try:
            return await provider.ping(self.cfg.data)
        except Exception as e:  # noqa: BLE001
            return False, str(e)[:120]
