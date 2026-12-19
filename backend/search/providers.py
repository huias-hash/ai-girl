"""搜索源注册式多源（S 详设 §2.2，S1/S2）。

- BaseSearchProvider 抽象 + REGISTRY 注册表：新增源=新实现类+注册，不改调度主线。
- 失败降级换源在 SearchManager（§2.2.3）；本模块只做"单源一次查询"。
- 在线端点沿用系统代理（trust_env，Windows 实测 Clash 可达）；本地端点直连
  （与 models/deepseek.py 同一约定）。

偏差（已回写 S 详设）：deepseek_native 不落地——DeepSeek API 无真实联网检索
能力，让 LLM 编"搜索结果"必然虚构 URL，违反约束 3；改内置 DDG HTML
（无需 Key，开箱即用的真实 web 搜索），详设注册表本就预留 DuckDuckGo 位。
2026-09-10：新增 ddgs 库源（MIT，多引擎，国内可直连）为默认
首选，ddg_html 降为无依赖后备；另注册 ddgs_news 新闻时效检索可插拔。
2026-10-14：默认 text 引擎改 yahoo,duckduckgo——ddgs 9.16 起 text 引擎
无 bing（仅 images/news 有），默认 bing 会回落 auto 全量试探，又慢
（常超工具 12s 上限）又易被限流；yahoo 首位抗限流，duckduckgo 保质量。
"""
import asyncio
import html as html_mod
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from models.http_client import get_client, is_local_url

try:                       # 可选依赖：未安装仅该源不可用，拖不垮其他源（pip install ddgs）
    from ddgs import DDGS as _DDGS
except ImportError:        # pragma: no cover
    _DDGS = None

logger = logging.getLogger(__name__)

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# 移动 UA + 中文语言头（契约 §3：bing_html / baidu_html 两个源统一携带）
_UA_MOBILE = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36")
_MOBILE_HEADERS = {"User-Agent": _UA_MOBILE, "Accept-Language": "zh-CN,zh;q=0.9"}

# 本地直连/在线走代理的判定收口到 models/http_client（2.4）；保留旧名供 webreader 等引用
_is_local = is_local_url


class _PooledSession:
    """共享连接池会话（2.4）：async with 兼容；超时/UA/重定向在此注入每个请求，
    退出时**不关闭**底层连接池——进程级复用，消灭每请求 TLS 握手。"""

    def __init__(self, client: httpx.AsyncClient, timeout: float):
        self._client = client
        self._timeout = timeout

    async def __aenter__(self) -> "_PooledSession":
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def get(self, url: str, **kw):
        headers = {"User-Agent": _UA}
        headers.update(kw.pop("headers", None) or {})
        kw.setdefault("timeout", self._timeout)
        kw.setdefault("follow_redirects", True)
        kw["headers"] = headers
        return await self._client.get(url, **kw)

    async def post(self, url: str, **kw):
        """POST（DeepSeek tools/search、tools/fetch 用）。JSON body 走 json=。

        API 类端点不需要 UA 伪装，但统一注入不伤（部分网关按 UA 拦裸客户端）。
        """
        headers = {"User-Agent": _UA}
        headers.update(kw.pop("headers", None) or {})
        kw.setdefault("timeout", self._timeout)
        kw["headers"] = headers
        return await self._client.post(url, **kw)


class SearchError(Exception):
    """搜索失败基类（统一失败链入口）。"""


class SearchUnavailable(SearchError):
    """源不可用：网络/Key 错/HTTP 错误码 → 换下一源。"""


def _is_local(url: str) -> bool:
    return any(h in url for h in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0"))


def _client(url: str, timeout: float) -> _PooledSession:
    """共享连接池会话（2.4）：签名与返回形态兼容旧版，调用点零改动。

    web=True 走网页抓取池（恒走系统代理——ddg/wikipedia 国际站须代理才能通），
    与模型 API 池（默认直连）分属两池，见 models/http_client.py。
    """
    return _PooledSession(get_client(is_local_url(url), web=True), timeout)


def _api_client(url: str, timeout: float) -> _PooledSession:
    """API 池（直连，不走网页代理）：DeepSeek 等模型/工具类端点用。

    与 models/deepseek.py 同一约定——国内 API 直连更快，走 Clash 反而绕远；
    用户自建代理场景由 models/http_client 的 trust_env 兜底。
    """
    return _PooledSession(get_client(is_local_url(url), web=False), timeout)


def _clean(text) -> str:
    """去标签 + 解实体 + 压空白（DDG 标题/摘要带 <b> 等）。"""
    text = re.sub(r"<[^>]+>", "", str(text or ""))
    text = html_mod.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


class BaseSearchProvider(ABC):
    name = ""
    display_name = ""

    @abstractmethod
    async def search(self, cfg: dict, query: str, *, num: int, timeout: float) -> list[dict]:
        """返回 [{title, url, snippet}]；网络/配置问题抛 SearchUnavailable。"""

    @abstractmethod
    async def ping(self, cfg: dict) -> tuple[bool, str]:
        """测试连接（设置页[测试源]）：(ok, 说明)。"""


class DdgHtmlProvider(BaseSearchProvider):
    """DuckDuckGo HTML 版：无需 Key，真实 web 搜索的开箱默认源。"""
    name = "ddg_html"
    display_name = "DuckDuckGo"

    async def search(self, cfg, query, *, num, timeout):
        async with _client("https://html.duckduckgo.com/html/", timeout) as client:
            resp = await client.get("https://html.duckduckgo.com/html/", params={"q": query})
        if resp.status_code != 200:
            raise SearchUnavailable(f"ddg http {resp.status_code}")
        items = parse_ddg_html(resp.text, num)
        if not items:
            raise SearchUnavailable("ddg 解析为空（页面结构变化或被反爬）")
        return items

    async def ping(self, cfg):
        try:
            async with _client("https://html.duckduckgo.com/html/", 8.0) as client:
                resp = await client.get("https://html.duckduckgo.com/html/", params={"q": "test"})
            ok = resp.status_code == 200 and "result__a" in resp.text
            return ok, ("可用" if ok else f"HTTP {resp.status_code} 或页面结构变化")
        except Exception as e:  # noqa: BLE001
            return False, str(e)[:120]


def parse_ddg_html(page: str, num: int) -> list[dict]:
    """DDG HTML 结果解析（纯函数，可测）：result__a 标题链接 + result__snippet 摘要。

    链接是 //duckduckgo.com/l/?uddg=<urlencode 目标>&rut=...，须解出真实 URL。
    """
    items = []
    links = re.findall(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        page, re.S)
    snippets = re.findall(
        r'<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', page, re.S)
    for i, (href, title) in enumerate(links[:num]):
        url = _resolve_ddg_href(href)
        if not url:
            continue
        snippet = _clean(snippets[i]) if i < len(snippets) else ""
        items.append({"title": _clean(title), "url": url, "snippet": snippet})
    return [x for x in items if x["url"].startswith("http")]


def _resolve_ddg_href(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    if "uddg=" in href:
        try:
            qs = parse_qs(urlparse(href).query)
            return unquote(qs.get("uddg", [""])[0])
        except ValueError:
            return ""
    return href if href.startswith("http") else ""


_RECENCY_RE = re.compile(r"最新|最近|今天|今日|刚刚|现在|新闻|热点|热门|热搜|动态")


def recency_timelimit(query: str) -> str | None:
    """"最新/新闻"类意图 → ddgs timelimit 一周内（d/w/m/y；不支持的引擎自动忽略）。"""
    return "w" if _RECENCY_RE.search(query or "") else None


class DdgsProvider(BaseSearchProvider):
    """ddgs 库源（原 duckduckgo-search 继任，MIT）：backend 逗号分隔多引擎，
    库内失败自动换引擎；region 默认 cn-zh 中文优先。

    默认 text 引擎 yahoo,duckduckgo（2026-10-14：ddgs 9.16 的 text 引擎
    无 bing，单引擎被限流即 0 结果，逗号多引擎库内换源又快又稳；
    news 默认单引擎 yahoo 见下）。

    库是同步的 → asyncio.to_thread 包裹，wait_for 强制超时（线程本身停不掉，
    靠 DDGS(timeout) 内部超时收敛）；text=全网页，news=新闻检索（字段
    title/url/body/date/source，这里只取前三）。零结果原样返回 []（调度层
    按"源正常但没搜到"换下一源），异常一律 SearchUnavailable 进降级链。
    """
    MODE_TEXT, MODE_NEWS = "text", "news"

    def __init__(self, name: str, mode: str = MODE_TEXT,
                 default_timelimit: str | None = None):
        self.name = name
        self.display_name = "DDGS" if mode == self.MODE_TEXT else "DDGS 新闻"
        self._mode = mode
        self._default_timelimit = default_timelimit

    def _conf(self, cfg: dict) -> dict:
        return (cfg.get("search", {}).get("providers", {}) or {}).get(self.name, {}) or {}

    @staticmethod
    def _normalize(rows, num: int) -> list[dict]:
        out = []
        for r in rows or []:
            url = str(r.get("href") or r.get("url") or "")
            if not url.startswith("http"):
                continue
            out.append({"title": _clean(r.get("title")), "url": url,
                        "snippet": _clean(r.get("body"))})
            if len(out) >= num:
                break
        return out

    def _collect(self, client, query: str, *, num: int, conf: dict) -> list[dict]:
        # 实测（cn-zh）：text 用 yahoo,duckduckgo 逗号双引擎（yahoo 首位抗限流、
        # duckduckgo 保质量；库内失败自动换引擎，一次调用 2~4s）；news 默认单
        # 引擎 yahoo（逗号多引擎在 news 上一个引擎失败会拖崩整次调用——库的
        # err 聚合机制，故 news 保持单引擎，引擎级容错交给 provider 链）。
        # 用户在设置里填了 backend 则以用户为准。
        default_backend = "yahoo" if self._mode == self.MODE_NEWS else "yahoo,duckduckgo"
        kwargs = {"max_results": num,
                  "region": str(conf.get("region") or "cn-zh"),
                  "backend": str(conf.get("backend") or default_backend)}
        timelimit = (conf.get("timelimit") or self._default_timelimit
                     or recency_timelimit(query))
        if timelimit:
            kwargs["timelimit"] = str(timelimit)
        try:
            rows = client.news(query, **kwargs) if self._mode == self.MODE_NEWS \
                else client.text(query, **kwargs)
        except Exception as e:  # noqa: BLE001  库把零结果也抛成异常 → 归一为合法空
            if "no results" in str(e).lower():
                return []
            raise
        return self._normalize(rows, num)

    async def search(self, cfg, query, *, num, timeout):
        if _DDGS is None:
            raise SearchUnavailable("ddgs 库未安装（pip install ddgs）")
        conf = self._conf(cfg)
        # 库不读系统代理环境变量，需要时显式配 search.providers.ddgs.proxy
        client = _DDGS(timeout=max(1, int(timeout)),
                       proxy=str(conf.get("proxy") or "") or None)
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._collect, client, query, num=num, conf=conf),
                timeout)
        except asyncio.TimeoutError as e:
            raise SearchUnavailable(f"ddgs 超时({timeout}s)") from e
        except Exception as e:  # noqa: BLE001  引擎错统一进降级链
            raise SearchUnavailable(f"ddgs: {e}") from e

    async def ping(self, cfg):
        try:
            await self.search(cfg, "test", num=1, timeout=8.0)
            return True, "可用"
        except SearchUnavailable as e:
            return False, str(e)[:120]


class BingApiProvider(BaseSearchProvider):
    name = "bing_api"
    display_name = "Bing API"

    async def search(self, cfg, query, *, num, timeout):
        conf = (cfg.get("search", {}).get("providers", {}) or {}).get("bing_api", {}) or {}
        key = (conf.get("api_key") or "").strip()
        if not key:
            raise SearchUnavailable("Bing API Key 未配置")
        try:
            async with _client("https://api.bing.microsoft.com", timeout) as client:
                resp = await client.get(
                    "https://api.bing.microsoft.com/v7.0/search",
                    params={"q": query, "count": num, "responseFilter": "Webpages"},
                    headers={"Ocp-Apim-Subscription-Key": key})
        except httpx.HTTPError as e:
            raise SearchUnavailable(f"bing 网络错误: {e}") from e
        if resp.status_code != 200:
            raise SearchUnavailable(f"bing http {resp.status_code}")
        try:
            web = (resp.json().get("webPages") or {}).get("value") or []
        except json.JSONDecodeError as e:
            raise SearchUnavailable("bing 响应非 JSON") from e
        return [{"title": _clean(x.get("name")), "url": x.get("url", ""),
                 "snippet": _clean(x.get("snippet"))}
                for x in web[:num] if x.get("url")]

    async def ping(self, cfg):
        try:
            await self.search(cfg, "test", num=1, timeout=8.0)
            return True, "可用"
        except SearchUnavailable as e:
            return False, str(e)[:120]


class SearxngProvider(BaseSearchProvider):
    name = "searxng"
    display_name = "SearXNG"

    async def search(self, cfg, query, *, num, timeout):
        conf = (cfg.get("search", {}).get("providers", {}) or {}).get("searxng", {}) or {}
        base = (conf.get("url") or "").strip().rstrip("/")
        # 手机端 manage_local=False 或 url 留空：经 connect.py 派生 PC 局域网基址（契约 §4）
        if not base or conf.get("manage_local") is False:
            try:
                import connect
                derived = (await connect.resolve_searxng_url(cfg)).rstrip("/")
            except Exception:  # noqa: BLE001  派生失败不阻断，按未配置走降级
                derived = ""
            base = base or derived
        if not base:
            raise SearchUnavailable("SearXNG 实例地址未配置")
        try:
            async with _client(base, timeout) as client:
                resp = await client.get(f"{base}/search", params={"q": query, "format": "json"})
        except httpx.HTTPError as e:
            raise SearchUnavailable(f"searxng 网络错误: {e}") from e
        if resp.status_code != 200:
            raise SearchUnavailable(f"searxng http {resp.status_code}")
        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            # 未开 json 输出格式（S-T17）
            raise SearchUnavailable("SearXNG需在其实例 settings.yml 启用 json 输出格式") from e
        return [{"title": _clean(x.get("title")), "url": x.get("url", ""),
                 "snippet": _clean(x.get("content"))}
                for x in (data.get("results") or [])[:num] if x.get("url")]

    async def ping(self, cfg):
        try:
            await self.search(cfg, "test", num=1, timeout=8.0)
            return True, "可用"
        except SearchUnavailable as e:
            return False, str(e)[:120]


class DeepSeekSearchProvider(BaseSearchProvider):
    """DeepSeek 官方 Search API（2026-12-10 接入，S 详设 §2.2 注册式）。

    两个端点（均为 POST + JSON + Bearer）：
    - ``/v1/tools/search``：body ``{query, count(1~50), need_content, ori_question}``，
      回 ``results[]``，每条含 ``rerank_score / title / url / snippet / summary /
      content / site_name / date / authority``；
    - ``/v1/tools/fetch``：body ``{url}``，回正文 Markdown（给 webreader 前置兜底）。

    与 ddgs 的分工：**DeepSeek 优先（质量高、带 rerank 与正文），ddgs 兜底（无 key 也能用）**。
    一键切换 = 改 ``search.provider_order`` 或把 ``providers.deepseek.enabled`` 置 False，
    调度层的换源链自动衔接（本类不做任何跨源逻辑）。

    计费口径（官方价目）：Search 与 Fetch 各 5 元 / 1000 次**成功**请求；
    QPS 上限 Search 100 / Fetch 25。所以：**空结果/HTTP 非 200 不计成功**，
    失败重试由 SearchManager 控制（单源 1 次），本类不自加重试放大成本。
    """
    name = "deepseek"
    display_name = "DeepSeek 搜索"
    SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
    FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
    COUNT_MIN, COUNT_MAX = 1, 50

    def _conf(self, cfg: dict) -> dict:
        return (cfg.get("search", {}).get("providers", {}) or {}).get(self.name, {}) or {}

    def _resolve(self, cfg: dict) -> str:
        """密钥解析（契约 §2b）：手填 > 同 host 模型槽 > env > 未配置；记 ``last_key_from``。"""
        from key_slot import DEEPSEEK_HOSTS, resolve_key
        key, key_from = resolve_key(cfg, self._conf(cfg),
                                     slot_hosts=DEEPSEEK_HOSTS,
                                     env_name="DEEPSEEK_API_KEY")
        self.last_key_from = key_from
        return key

    @classmethod
    def _count(cls, conf: dict, num: int) -> int:
        """count 取配置显式值，缺省跟随调度层的 num（max_results），并夹到 1~50。"""
        raw = conf.get("count")
        try:
            v = int(raw) if raw is not None else int(num)
        except (TypeError, ValueError):
            v = int(num)
        return max(cls.COUNT_MIN, min(cls.COUNT_MAX, v))

    @staticmethod
    def _snippet(row: dict) -> str:
        """摘要兜底序：snippet → summary → content 截断（DeepSeek 三者可能只给其一）。"""
        for key in ("snippet", "summary", "content"):
            v = _clean(row.get(key))
            if v:
                return v[:240]
        return ""

    @classmethod
    def _normalize(cls, rows, num: int) -> list[dict]:
        """归一化 + **按 rerank_score 降序**（同分保持接口原序，用 -score 稳定排序）。

        返回项除三联字段外带上 site_name/date/authority/score，供摘要与排序提示词使用；
        下游 SearchManager 只依赖 title/url/snippet，额外键不会破坏去重与缓存。
        """
        items = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            url = str(r.get("url") or "").strip()
            if not url.startswith("http"):
                continue
            try:
                score = float(r.get("rerank_score") or 0.0)
            except (TypeError, ValueError):
                score = 0.0
            items.append({
                "title": _clean(r.get("title")) or url,
                "url": url,
                "snippet": cls._snippet(r),
                "score": score,
                "site_name": _clean(r.get("site_name")),
                "date": str(r.get("date") or ""),
                "authority": r.get("authority"),
            })
        items.sort(key=lambda x: -x["score"])
        return items[:max(0, int(num))]

    async def search(self, cfg, query, *, num, timeout):
        conf = self._conf(cfg)
        key = self._resolve(cfg)
        if not key:
            raise SearchUnavailable(
                "DeepSeek 搜索未配置密钥（当前 chat/memory 槽为 commandcode 密钥，"
                "不可用于 api.deepseek.com）；请在设置→连接与服务填写")
        payload = {
            "query": query,
            "count": self._count(conf, num),
            "need_content": bool(conf.get("need_content", False)),
            "ori_question": query,
        }
        try:
            async with _api_client(self.SEARCH_URL, timeout) as client:
                resp = await client.post(self.SEARCH_URL, json=payload,
                                         headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as e:
            raise SearchUnavailable(f"deepseek 网络错误: {e}") from e
        if resp.status_code != 200:
            raise SearchUnavailable(f"deepseek http {resp.status_code}")
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError) as e:
            raise SearchUnavailable("deepseek 响应非 JSON") from e
        if not isinstance(data, dict):
            raise SearchUnavailable("deepseek 响应结构异常")
        raw = data.get("results")
        self.last_raw = raw if isinstance(raw, list) else []   # 排障/实测探查用
        return self._normalize(raw, num)

    async def fetch_markdown(self, cfg: dict, url: str, *, timeout: float = 10.0) -> str:
        """抓正文 Markdown（``/v1/tools/fetch``）；失败抛 SearchUnavailable。

        **实测记录（2026-12-10）**：该端点在当前密钥下返回 404（路由未开放或路径不同），
        所以默认地址可被 ``providers.deepseek.fetch_url`` 覆盖，留待官方口径确认；
        正文抓取的线上链路仍是既有 webreader，本方法只作可选前置兜底。
        """
        conf = self._conf(cfg)
        key = self._resolve(cfg)
        if not key:
            raise SearchUnavailable("DeepSeek 搜索未配置密钥")
        if not str(url or "").startswith("http"):
            raise SearchUnavailable("fetch 需要 http(s) URL")
        fetch_url = str(conf.get("fetch_url") or "").strip() or self.FETCH_URL
        try:
            async with _api_client(fetch_url, timeout) as client:
                resp = await client.post(fetch_url, json={"url": url},
                                         headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as e:
            raise SearchUnavailable(f"deepseek fetch 网络错误: {e}") from e
        if resp.status_code != 200:
            raise SearchUnavailable(f"deepseek fetch http {resp.status_code}")
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError):
            # 也有实现直接回纯文本/Markdown 正文，按原文收下
            return resp.text.strip()
        if isinstance(data, dict):
            for k in ("content", "markdown", "text", "data"):
                v = data.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        return ""

    async def ping(self, cfg):
        try:
            items = await self.search(cfg, "人工智能", num=1, timeout=8.0)
            return True, ("可用（%d 条）" % len(items)) if items else "可用（0 条）"
        except SearchUnavailable as e:
            return False, str(e)[:120]


# ---------------------------------------------------------------------------
# Bing HTML（cn.bing.com，纯 HTML 解析，移动 UA，零 Key；契约 §3）
# ---------------------------------------------------------------------------
_BING_BLOCK_RE = re.compile(r'<li[^>]*class="[^"]*b_algo[^"]*"[^>]*>(.*?)</li>', re.S)
_BING_LINK_RE = re.compile(r'<a[^>]+href="(http[^"]+)"[^>]*>(.*?)</a>', re.S)
_BING_P_RE = re.compile(r'<p[^>]*>(.*?)</p>', re.S)
_BING_H2_RE = re.compile(r'<h2[^>]*>(.*?)</h2>', re.S)
_BING_URL_NOISE_RE = re.compile(r'https?://\S+')
_BING_CRUMB_RE = re.compile(r'\s*[›»].*$')


def _bing_title(block: str, link_text: str) -> str:
    """标题优先取块内 ``<h2>``；没有再退回锚点文本并剔掉混进来的展示 URL。

    2026-12-11 真站实测：移动版部分结果块的第一个 ``<a href=…>`` 里装的是
    「站点名 + 完整 URL + 面包屑」（如 ``weather.com.cnhttps://www.weather.com.cn › weather``），
    直接当标题会出现一串网址——所以要么用 h2，要么把 URL 噪音剪掉。
    """
    m = _BING_H2_RE.search(block)
    title = _clean(m.group(1)) if m else ""
    if title:
        return title
    title = _BING_URL_NOISE_RE.sub("", _clean(link_text))
    title = _BING_CRUMB_RE.sub("", title).strip()
    return title


def parse_bing_html(page: str, num: int) -> list[dict]:
    """解析 Bing 网页结果（纯函数，可测）：``li.b_algo → 首个标题 <a[href]> + 摘要 <p>``。

    真机样本里 `<a>` 包裹 `<h2><strong>…</strong></h2>`，锚点在 h2 之前，故不要求
    h2 紧邻 a。
    """
    items: list[dict] = []
    for block in _BING_BLOCK_RE.findall(page or "")[:num]:
        link = _BING_LINK_RE.search(block)
        if not link:
            continue
        href, link_text = link.group(1).strip(), link.group(2)
        title = _bing_title(block, link_text)
        if not title:
            continue
        snippet = ""
        for pm in _BING_P_RE.finditer(block):
            text = _clean(pm.group(1))
            if text:
                snippet = text
                break
        items.append({"title": title, "url": href, "snippet": snippet})
    return items


class BingHtmlProvider(BaseSearchProvider):
    name = "bing_html"
    display_name = "Bing 网页"

    def _conf(self, cfg: dict) -> dict:
        return (cfg.get("search", {}).get("providers", {}) or {}).get(self.name, {}) or {}

    async def search(self, cfg, query, *, num, timeout):
        conf = self._conf(cfg)
        locale = str(conf.get("locale") or "zh-Hans")
        market = str(conf.get("market") or "zh-CN")
        try:
            async with _client("https://cn.bing.com", timeout) as client:
                resp = await client.get(
                    "https://cn.bing.com/search",
                    params={"q": query, "count": num, "setlang": locale, "cc": market},
                    headers=_MOBILE_HEADERS)
        except httpx.HTTPError as e:
            raise SearchUnavailable(f"bing_html 网络错误: {e}") from e
        if resp.status_code != 200:
            raise SearchUnavailable(f"bing_html http {resp.status_code}")
        items = parse_bing_html(resp.text, num)
        if not items:
            raise SearchUnavailable("bing_html 结构可能变化或被反爬（解析为空）")
        return items

    async def ping(self, cfg):
        try:
            await self.search(cfg, "test", num=1, timeout=8.0)
            return True, "可用"
        except SearchUnavailable as e:
            return False, str(e)[:120]


# ---------------------------------------------------------------------------
# Baidu HTML（baidu.com/s，纯 HTML 解析；风控页先于解析识别；契约 §3）
# ---------------------------------------------------------------------------
_BAIDU_RISK_RE = re.compile(r"百度安全验证|wappass|请输入验证码|安全验证|验证码")
_BAIDU_BLOCK_RE = re.compile(
    r'<div[^>]*class="[^"]*(?:result|c-container)[^"]*"[^>]*>(.*?)'
    r'(?=<div[^>]*class="[^"]*(?:result|c-container)|$)', re.S)
_BAIDU_LINK_RE = re.compile(r'<h3[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_BAIDU_SNIP_RE = re.compile(r'<(?:span|div)[^>]*(?:class="[^"]*(?:content-right|c-abstract)[^"]*")[^>]*>(.*?)</(?:span|div)>', re.S)


def _baidu_display_url(href: str) -> str:
    """包装链接（``/link?url=…``）保留原始 href；直链取 host 作 display_url。"""
    if href.startswith("http") and "baidu.com/link" not in href:
        return urlparse(href).netloc or href
    return href


def parse_baidu_html(page: str, num: int) -> list[dict]:
    """解析百度结果（纯函数，可测）。

    风控/验证页先于解析识别，命中即抛 ``SearchUnavailable``，不静默返回空。
    跳转包装链接原始 href 留在 ``url``，另存 ``display_url``。
    """
    if _BAIDU_RISK_RE.search(page or ""):
        raise SearchUnavailable("baidu_html 触发风控验证")
    items: list[dict] = []
    for block in _BAIDU_BLOCK_RE.findall(page or "")[:num]:
        link = _BAIDU_LINK_RE.search(block)
        if not link:
            continue
        href, title = link.group(1).strip(), _clean(link.group(2))
        snippet = ""
        sm = _BAIDU_SNIP_RE.search(block)
        if sm:
            snippet = _clean(sm.group(1))
        if not href:
            continue
        items.append({"title": title, "url": href,
                      "display_url": _baidu_display_url(href), "snippet": snippet})
    if not items:
        raise SearchUnavailable("baidu_html 解析为空（结构变化或被反爬）")
    return items


class BaiduHtmlProvider(BaseSearchProvider):
    name = "baidu_html"
    display_name = "百度网页"

    def _conf(self, cfg: dict) -> dict:
        return (cfg.get("search", {}).get("providers", {}) or {}).get(self.name, {}) or {}

    async def search(self, cfg, query, *, num, timeout):
        conf = self._conf(cfg)
        per_page = int(conf.get("per_page") or num)
        try:
            async with _client("https://www.baidu.com", timeout) as client:
                resp = await client.get(
                    "https://www.baidu.com/s",
                    params={"wd": query, "pn": 0, "rn": per_page},
                    headers=_MOBILE_HEADERS)
        except httpx.HTTPError as e:
            raise SearchUnavailable(f"baidu_html 网络错误: {e}") from e
        if resp.status_code != 200:
            raise SearchUnavailable(f"baidu_html http {resp.status_code}")
        items = parse_baidu_html(resp.text, num)
        return items

    async def ping(self, cfg):
        try:
            await self.search(cfg, "test", num=1, timeout=8.0)
            return True, "可用"
        except SearchUnavailable as e:
            return False, str(e)[:120]


_DDGS_TEXT = DdgsProvider("ddgs")
_DDGS_NEWS = DdgsProvider("ddgs_news", mode=DdgsProvider.MODE_NEWS,
                          default_timelimit="w")

PROVIDERS: dict[str, BaseSearchProvider] = {
    DeepSeekSearchProvider.name: DeepSeekSearchProvider(),
    _DDGS_TEXT.name: _DDGS_TEXT,
    _DDGS_NEWS.name: _DDGS_NEWS,
    DdgHtmlProvider.name: DdgHtmlProvider(),
    BingApiProvider.name: BingApiProvider(),
    SearxngProvider.name: SearxngProvider(),
    BingHtmlProvider.name: BingHtmlProvider(),
    BaiduHtmlProvider.name: BaiduHtmlProvider(),
}

# 正文抓取源（/v1/tools/fetch 类）：与搜索源分开注册，避免混进搜索换源链
FETCHERS: dict[str, DeepSeekSearchProvider] = {
    DeepSeekSearchProvider.name: PROVIDERS[DeepSeekSearchProvider.name],
}
