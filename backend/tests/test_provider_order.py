"""搜索源顺序（provider_order）清洗单测（零出网、零真配置）。

背景（2026-12-12 批B，用户要求「所有搜索源都能自己排」）：前端把「首选搜索源」
下拉换成完整顺序列表，保存时写 `search.provider_order` 的**完整顺序**（含停用源，
停用也保留位置）。后端 `save_settings` 只做三件事——**只留已知源、去重、保序**，
绝不强制补源、绝不重排；`manager._chain` 已按这份顺序跳过停用源。

本测试覆盖：
1. `_sanitize_provider_order`：保序 / 去重 / 丢未知源 / 跳过非字符串 / trim /
   空串跳过 / 不补源 / 空列表尊重 / 非列表摘键（不清空链）/ 未提交不动；
2. `h_save_settings` 集成：落库后顺序即清洗结果，且只提交 provider_order 时
   不清掉 search 的其他键；
3. `manager._chain` 生效链：按顺序走、跳过停用源、停用源重新启用后回到原位。

运行：python tests/test_provider_order.py（系统 Python310；.venv 的 python 被杀软拦写盘）
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_provider_order_")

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


# ----------------------------------------------------------------------
# 1. 纯函数：_sanitize_provider_order
# ----------------------------------------------------------------------
from app.routers.settings import _sanitize_provider_order  # noqa: E402

print("[sanitize]")


def sanitize(order):
    return _sanitize_provider_order({"search": {"provider_order": order}})


check("保序 + 去重", sanitize(["ddgs", "deepseek", "ddgs", "searxng"]) ==
      ["ddgs", "deepseek", "searxng"], str(sanitize(["ddgs", "deepseek", "ddgs", "searxng"])))
check("未知源丢弃", sanitize(["ddgs", "weird_source", "deepseek"]) == ["ddgs", "deepseek"])
check("非字符串项跳过", sanitize(["ddgs", None, 123, {"a": 1}, "searxng"]) == ["ddgs", "searxng"])
check("首尾空白 trim", sanitize(["  ddgs  ", "deepseek"]) == ["ddgs", "deepseek"])
check("空串 / 纯空白跳过", sanitize(["", "  ", "ddgs"]) == ["ddgs"])
check("不强制补源（只给一个就只有一个）", sanitize(["ddgs"]) == ["ddgs"])
check("空列表被尊重（= 用户清空，不偷偷补回默认链）", sanitize([]) == [])
check("停用源照样保留位置（ddgs_news / bing_api 只被收集，不看 enabled）",
      sanitize(["ddgs_news", "deepseek", "bing_api"]) == ["ddgs_news", "deepseek", "bing_api"])
check("全部已知源按序全收",
      sanitize(["deepseek", "searxng", "ddgs", "ddgs_news", "ddg_html",
                "bing_api", "bing_html", "baidu_html"]) ==
      ["deepseek", "searxng", "ddgs", "ddgs_news", "ddg_html",
       "bing_api", "bing_html", "baidu_html"])

# 非列表 / 未提交：不动（返回 None，且非列表时摘键以免把链清空）
payload_bad = {"search": {"provider_order": "ddgs,deepseek"}}
ret = _sanitize_provider_order(payload_bad)
check("非列表 → 摘键 + 返回 None（保持库里现有顺序）",
      ret is None and "provider_order" not in payload_bad["search"], json.dumps(payload_bad))
payload_none = {"search": {"enabled": True}}
check("未提交 provider_order → 返回 None 且不新增键",
      _sanitize_provider_order(payload_none) is None and "provider_order" not in payload_none["search"])
check("payload 不是 dict → None", _sanitize_provider_order(None) is None)
check("search 不是 dict → None", _sanitize_provider_order({"search": "x"}) is None)

# ----------------------------------------------------------------------
# 2. WS 落库：h_save_settings 真的按清洗结果写库
# ----------------------------------------------------------------------
print("[save_settings]")
import app.composition as C  # noqa: E402
import app.routers.settings as settings_router  # noqa: E402


class _FakeWS:
    def __init__(self):
        self.msgs = []

    async def send_json(self, msg):
        self.msgs.append(msg)


ws = _FakeWS()
asyncio.run(settings_router.h_save_settings(ws, {"search": {
    "provider_order": ["ddgs", "weird_source", "ddgs", "deepseek"],
    "timeout": 12.0,
}}))
saved = (C.config.data.get("search") or {})
check("save_settings：provider_order 落库即清洗（保序去重丢未知）",
      saved.get("provider_order") == ["ddgs", "deepseek"], json.dumps(saved.get("provider_order")))
check("save_settings：同批其他 search 键照常落库（timeout=12）",
      saved.get("timeout") == 12.0, str(saved.get("timeout")))
check("save_settings：回执 settings_saved 正常",
      any(m.get("type") == "settings_saved" for m in ws.msgs))

ws2 = _FakeWS()
asyncio.run(settings_router.h_save_settings(ws2, {"search": {"provider_order": ["searxng"]}}))
saved2 = (C.config.data.get("search") or {})
check("save_settings：只提交一个源也不补源（不硬塞 deepseek 回第一位）",
      saved2.get("provider_order") == ["searxng"], json.dumps(saved2.get("provider_order")))
check("save_settings：上面那批的 timeout 不被这次提交清掉（深合并）",
      saved2.get("timeout") == 12.0, str(saved2.get("timeout")))

# ----------------------------------------------------------------------
# 3. 生效链：manager._chain 按顺序走、跳过停用源
# ----------------------------------------------------------------------
print("[_chain]")
from search.manager import SearchManager  # noqa: E402
from search import providers as _providers  # noqa: E402


class _Null:
    def execute(self, *a, **k):
        return None

    def query(self, *a, **k):
        return []


mgr = SearchManager(C.config, _Null(), _Null(), None, lambda: None)

C.config.update({"search": {
    "provider_order": ["ddgs", "searxng", "deepseek", "ddg_html"],
    "providers": {"ddgs": {"enabled": True}, "searxng": {"enabled": False},
                  "deepseek": {"enabled": True}, "ddg_html": {"enabled": True}},
}})
check("生效链：按 provider_order 顺序、跳过停用源",
      mgr.chain_names() == ["ddgs", "deepseek", "ddg_html"], str(mgr.chain_names()))

C.config.update({"search": {"providers": {"searxng": {"enabled": True}}}})
check("停用源重新启用 → 回到原来位置（第 2 位）",
      mgr.chain_names() == ["ddgs", "searxng", "deepseek", "ddg_html"], str(mgr.chain_names()))

C.config.update({"search": {"provider_order": ["baidu_html", "ddgs"]}})
check("整表换序即刻生效（baidu_html 到首位）",
      mgr.chain_names() == ["baidu_html", "ddgs"], str(mgr.chain_names()))

C.config.update({"search": {"provider_order": []}})
check("空顺序 = 空链（用户显式清空，不回落默认）", mgr.chain_names() == [], str(mgr.chain_names()))

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
