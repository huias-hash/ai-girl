"""Bing / Baidu HTML 源解析单测（契约 §3，零出网）。

固定样本（backend/tests/fixtures/）：
- bing_cn_result.html：2026-12-11 真站抓取 cn.bing.com 搜索「重庆 天气」，移动 UA；
- baidu_captcha.html：2026-12-11 真站抓取 baidu.com/s 同词，命中「百度安全验证 / wappass」风控；
- baidu_normal.html：手写最小正常结构（4 条，包装链接 / 直链各一）。

覆盖：正常解析出 title/url/snippet；结构变化、风控页、空结果三种情况都抛
SearchUnavailable 并带可读原因，不静默返回空列表。
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from search.providers import (  # noqa: E402
    SearchUnavailable, BingHtmlProvider, BaiduHtmlProvider,
    parse_bing_html, parse_baidu_html,
)

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


def _read(name: str) -> str:
    with open(os.path.join(FIX, name), "r", encoding="utf-8") as f:
        return f.read()


class _FakeResp:
    def __init__(self, status: int, text: str):
        self.status_code = status
        self.text = text


class _FakeClient:
    """替代 providers._client：固定返回状态码与正文，零出网。"""

    def __init__(self, status: int, text: str):
        self._resp = _FakeResp(status, text)

    async def get(self, _url, **_kwargs):
        return self._resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def main() -> int:
    # ---- Bing 正常样本 -------------------------------------------------
    print("[bing 正常样本]")
    bing_page = _read("bing_cn_result.html")
    items = parse_bing_html(bing_page, 10)
    check("解析出多条结果", len(items) >= 5, f"n={len(items)}")
    if items:
        first = items[0]
        check("title 非空", bool(first["title"]), first["title"])
        check("url 是 http 直链", first["url"].startswith("http"), first["url"])
        check("snippet 非空", bool(first["snippet"]), first["snippet"][:40])
        # 真站移动版会把「站点名+URL+面包屑」塞进首个 <a>，标题不许带网址（2026-12-11 实测缺陷）
        check("标题不含 http 串", not any("http" in it["title"] for it in items),
              str([it["title"] for it in items if "http" in it["title"]])[:120])
        check("标题不含面包屑 ›", not any("›" in it["title"] for it in items),
              str([it["title"] for it in items if "›" in it["title"]])[:120])

    # ---- Bing 结构变化 / 空结果 ----------------------------------------
    print("[bing 结构变化/空结果]")
    junk = "<html><body><div>没有任何 b_algo 结构</div></body></html>"
    check("结构变化 → 空列表", parse_bing_html(junk, 10) == [])
    check("空页 → 空列表", parse_bing_html("", 10) == [])

    # ---- Baidu 正常样本（手写）------------------------------------------
    print("[baidu 正常样本]")
    baidu_page = _read("baidu_normal.html")
    items = parse_baidu_html(baidu_page, 10)
    check("解析出 4 条", len(items) == 4, f"n={len(items)}")
    if items:
        wrap = items[0]
        check("包装链接保留在 url", "/link?url=" in wrap["url"], wrap["url"])
        check("display_url 同存", wrap["display_url"] == wrap["url"])
        direct = items[1]
        check("直链 display_url 取 host", direct["display_url"] == "example.com",
              direct["display_url"])
        check("snippet 非空", bool(items[0]["snippet"]), items[0]["snippet"][:40])

    # ---- Baidu 风控页（真站样本）---------------------------------------
    print("[baidu 风控页]")
    captcha = _read("baidu_captcha.html")
    try:
        parse_baidu_html(captcha, 10)
        check("风控页应抛 SearchUnavailable", False)
    except SearchUnavailable as e:
        check("抛 SearchUnavailable", "风控" in str(e), str(e))

    # ---- Baidu 结构变化 / 空结果 ----------------------------------------
    print("[baidu 结构变化/空结果]")
    for junk in ("<html><body><p>空</p></body></html>", ""):
        try:
            parse_baidu_html(junk, 10)
            check(f"结构变化应抛: {junk[:10]}", False)
        except SearchUnavailable as e:
            check(f"抛 SearchUnavailable: {junk[:10]}", "解析为空" in str(e), str(e))

    # ---- Provider 级：空结果抛错（mock HTTP，零出网）--------------------
    print("[provider 级空结果抛错]")
    import search.providers as providers_mod

    providers_mod._client = lambda *a, **k: _FakeClient(200, junk)
    try:
        asyncio.run(BingHtmlProvider().search({}, "测试", num=1, timeout=5.0))
        check("bing 空结果应抛", False)
    except SearchUnavailable as e:
        check("bing 抛结构变化", "结构" in str(e), str(e))
    try:
        asyncio.run(BaiduHtmlProvider().search({}, "测试", num=1, timeout=5.0))
        check("baidu 空结果应抛", False)
    except SearchUnavailable as e:
        check("baidu 抛解析为空", "解析为空" in str(e), str(e))

    print(f"\nHTML 搜索源源单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
