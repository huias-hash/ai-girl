"""网页阅读：抓正文（S 详设 §2.4）。

- 主通道 Jina Reader（`https://r.jina.ai/<url>`，需求 7.3 本项目约束）：
  服务端渲染 JS/过反爬，返回 Markdown 正文。
- Jina 失败 → 本地降级：直抓 HTML → extract_main_text 去噪提取（零第三方依赖）。
- 正文率 `text_ratio`（S6 确定性规则）：本地抽取路径计算，低于
  `web_reading.min_text_ratio`（默认 0.1）→ 调用方按"这页读不了"口语兜底（S-T18）。
- 隐私：正文仅进 web_cache 短留缓存，不落盘（§1.3.2）。

fetch_fn 可注入（测试用）：`async def fetch(url, *, timeout, headers) -> (status:int, text:str)`。
"""
import logging
import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import urlparse

import httpx

from .providers import _client, _is_local  # 同一代理约定与 UA

logger = logging.getLogger(__name__)

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


class WebReadError(Exception):
    """两个通道都拿不到页面（404/超时/反爬）。"""


@dataclass
class ReadResult:
    url: str
    title: str = ""
    text: str = ""
    text_ratio: float = 1.0
    truncated: bool = False
    chars: int = 0
    used_source: str = "jina"      # jina | local
    took_ms: int = 0
    meta: dict = field(default_factory=dict)


# ------------------------------------------------------------------
# 本地 HTML 正文提取（纯函数，可测）
# ------------------------------------------------------------------
_NOISE_RE = re.compile(
    r"<(script|style|noscript|svg|iframe|nav|header|footer|aside|form)[^>]*>.*?</\1>",
    re.S | re.I)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_BLOCK_RE = re.compile(r"\n\s*\n\s*")


def extract_main_text(html: str) -> tuple[str, str, float]:
    """HTML → (title, 正文文本, 正文率)。

    正文率 = 去噪后可读文本 / 全部去标签文本（S 详设 §2.4.2）：
    导航/脚本占比过高（壳页面）时正文率低，调用方据此兜底。
    """
    if not html:
        return "", "", 0.0
    title_m = _TITLE_RE.search(html)
    title = _WS_RE.sub(" ", unescape(title_m.group(1))).strip() if title_m else ""

    cleaned = _NOISE_RE.sub(" ", html)
    all_text = _normalize(_TAG_RE.sub(" ", cleaned))
    body = _normalize(_TAG_RE.sub("\n", cleaned))
    # 行级去噪：丢掉过短的行（导航项/按钮/日期条），保留连续正文段
    lines = [ln.strip() for ln in body.split("\n")]
    kept = [ln for ln in lines if len(ln) >= 8]
    main = "\n".join(kept).strip()
    ratio = (len(main) / len(all_text)) if all_text else 0.0
    return title, main, round(min(1.0, ratio), 3)


def _normalize(s: str) -> str:
    s = unescape(_WS_RE.sub(" ", s))
    return _BLOCK_RE.sub("\n", s).strip()


# ------------------------------------------------------------------
# WebReader
# ------------------------------------------------------------------
class WebReader:
    def __init__(self, config, fetch_fn=None):
        self.cfg = config
        self._fetch = fetch_fn or self._http_fetch

    async def read(self, url: str) -> ReadResult:
        """Jina 主 → 本地降级 → 全失败抛 WebReadError（调用方口语兜底）。"""
        import time
        started = time.monotonic()
        errors = []
        max_chars = int(self.cfg.get("web_reading.max_chars", 20000))
        for source in ("jina", "local"):
            try:
                if source == "jina":
                    status, text = await self._fetch(
                        f"https://r.jina.ai/{url}",
                        timeout=float(self.cfg.get("web_reading.fetch_timeout", 8.0)),
                        headers={"Accept": "text/plain", "User-Agent": _UA})
                    if status != 200 or not text.strip():
                        raise WebReadError(f"jina http {status}")
                    title_m = re.search(r"^Title:\s*(.+)$", text, re.M)
                    title = title_m.group(1).strip() if title_m else ""
                    result = ReadResult(url=url, title=title, text=text, text_ratio=1.0,
                                        used_source="jina")
                else:
                    status, raw = await self._fetch(
                        url, timeout=float(self.cfg.get("web_reading.fetch_timeout", 8.0)),
                        headers={"User-Agent": _UA})
                    if status != 200 or not raw:
                        raise WebReadError(f"local http {status}")
                    title, main, ratio = extract_main_text(raw)
                    result = ReadResult(url=url, title=title, text=main, text_ratio=ratio,
                                        used_source="local")
                result.chars = len(result.text)
                if result.chars > max_chars:
                    result.text = result.text[:max_chars]
                    result.truncated = True
                result.took_ms = int((time.monotonic() - started) * 1000)
                return result
            except (WebReadError, httpx.HTTPError) as e:
                logger.warning("Web read via %s failed for %s: %s", source, url, e)
                errors.append(f"{source}: {e}")
        raise WebReadError("; ".join(errors)[:200])

    @staticmethod
    async def _http_fetch(url: str, *, timeout: float, headers: dict) -> tuple[int, str]:
        # 本地地址直连，在线地址走系统代理（与 deepseek.py 同约定）
        async with _client(url, timeout) as client:
            resp = await client.get(url, headers=headers)
        if _is_local(url):
            return resp.status_code, resp.text
        encoding = resp.encoding or "utf-8"
        try:
            return resp.status_code, resp.content.decode(encoding, errors="replace")
        except LookupError:
            return resp.status_code, resp.text


def page_domain(url: str) -> str:
    try:
        return urlparse(url).netloc or url
    except ValueError:
        return url
