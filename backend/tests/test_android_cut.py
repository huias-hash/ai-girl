"""安卓/裁剪模式搜索开关单测（契约 §2，2026-12-11 改口径）。

裁剪语义已从「整链禁搜」改为「能力裁剪」：只裁安卓编不过的重依赖（ddgs/ddgs_news，
依赖 Rust primp），纯 HTTPS/HTML 源全部保留可被选中。

覆盖：
- 裁剪模式判定：配置 `search.cut_mode` / 环境变量 `AIGIRL_SEARCH_CUT`；
- 裁剪模式闸门**不再**抛 SearchBlocked（只有总闸关才 block）；
- 裁剪链剔除 ddgs/ddgs_news，保留 searxng/bing_html/baidu_html/ddg_html；
- 安卓链序 deepseek 首位；桌面默认链与新口径一致。

零出网零 LLM，provider 全部 fake 注入。
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus  # noqa: E402
import db as schema  # noqa: E402
from search.manager import SearchManager, SearchBlocked  # noqa: E402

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


def make_env(overrides=None):
    tmp = tempfile.mkdtemp(prefix="aigirl_cut_")
    cfg = Config(os.path.join(tmp, "config.json"))
    if overrides:
        cfg.update(overrides)
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    events = EventBus(writer, reader)
    return cfg, writer, reader, events


def make_manager(cfg, writer, reader, events):
    return SearchManager(cfg, writer, reader, events, lambda: None)


def main():
    print("[android-cut]")

    # 1. 桌面默认：cut_mode 关，判定 False；默认链 deepseek 排头
    cfg, writer, reader, events = make_env()
    check("桌面默认 search.cut_mode=False", cfg.get("search.cut_mode") is False)
    check("桌面默认 _is_cut_mode=False", SearchManager._is_cut_mode(cfg) is False)
    check("桌面链 deepseek 排头",
          cfg.get("search.provider_order")[0] == "deepseek",
          str(cfg.get("search.provider_order")))
    check("deepseek 默认启用（契约 §1）",
          cfg.get("search.providers.deepseek.enabled") is True)

    # 2. 配置开裁剪 → 判定 True
    cfg_c, w_c, r_c, e_c = make_env({"search": {"cut_mode": True, "enabled": True}})
    check("配置 cut_mode=True → 裁剪", SearchManager._is_cut_mode(cfg_c) is True)

    # 3. 环境变量强制裁剪（配置 False 也生效）
    old = os.environ.get("AIGIRL_SEARCH_CUT")
    try:
        os.environ["AIGIRL_SEARCH_CUT"] = "1"
        check("AIGIRL_SEARCH_CUT=1 → 裁剪（覆盖配置）",
              SearchManager._is_cut_mode(cfg) is True)
        os.environ["AIGIRL_SEARCH_CUT"] = "false"
        check("AIGIRL_SEARCH_CUT=false → 不裁剪",
              SearchManager._is_cut_mode(cfg) is False)
    finally:
        if old is None:
            os.environ.pop("AIGIRL_SEARCH_CUT", None)
        else:
            os.environ["AIGIRL_SEARCH_CUT"] = old

    # 4. 闸门：裁剪模式不再 block；只有总闸关闭才抛 SearchBlocked
    mgr_c = make_manager(cfg_c, w_c, r_c, e_c)
    try:
        mgr_c._gate()
        check("裁剪模式闸门不抛 SearchBlocked", True)
    except SearchBlocked as e:
        check("裁剪模式闸门不抛 SearchBlocked", False, e.message)

    cfg_off, w_off, r_off, e_off = make_env({"search": {"enabled": False}})
    mgr_off = make_manager(cfg_off, w_off, r_off, e_off)
    try:
        mgr_off._gate()
        check("旧总闸关闭抛 SearchBlocked", False)
    except SearchBlocked as e:
        check("旧总闸关闭路径 message 为空（行为不变）", e.message == "", repr(e.message))

    # 5. 裁剪链：剔除 ddgs/ddgs_news，保留在线 HTML/HTTPS 源
    chain = mgr_c.chain_names()
    check("裁剪链不含 ddgs", "ddgs" not in chain, str(chain))
    check("裁剪链不含 ddgs_news", "ddgs_news" not in chain, str(chain))
    check("裁剪链保留 bing_html", "bing_html" in chain, str(chain))
    check("裁剪链保留 baidu_html", "baidu_html" in chain, str(chain))
    check("安卓链 deepseek 排头", chain[0] == "deepseek", str(chain))

    # 6. 非裁剪桌面链：含 ddgs
    mgr_desktop = make_manager(cfg, writer, reader, events)
    dchain = mgr_desktop.chain_names()
    check("桌面链保留 ddgs", "ddgs" in dchain, str(dchain))

    print(f"\n===== android_cut: {PASS} passed, {FAIL} failed =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
