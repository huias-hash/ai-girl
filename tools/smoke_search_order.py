# -*- coding: utf-8 -*-
"""搜索源自定义排序（2026-12-12 批B）· 设置页真点冒烟（随批入库）。

2026-12-12 批B：设置面板收成 hub + tab，本脚本改走 `__activatePanel(<旧id>)` 别名与 hub tab 断言。

背景：原来只有一个「首选搜索源」下拉（DeepSeek 优先 / DDGS 优先），其余顺序写死在后端；
用户要求所有搜索源都由自己排，且**停用的源也保留位置**、未知/新源不丢名字。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入），
真点验证：
  1. 下拉已换成「搜索源顺序（从上到下优先）」列表，覆盖 8 个源（含 ddgs_news），
     每行有中文名 + 启用/停用徽标；旧的「首选搜索源」下拉不存在；
  2. 点 ↓/↑ 真的换位，且下发的 `search.provider_order` 与界面顺序完全一致（完整顺序）；
  3. 拖拽（HTML5 dragstart/dragover/drop）同样生效并落盘；
  4. 「恢复默认顺序」回到默认 8 项顺序；
  5. 离开面板再回来，顺序来自已保存快照（刷新恢复）；停用的源仍在列表里；
  6. 「生效链（后端回报）」跟着变：停用源不进链，顺序与列表一致；
  7. 手机端同一列表可用（↑/↓ 可点），全程零 JS 错误。

跑法（面板改动铁律：必须真点）：
    python tools/smoke_search_order.py
脚本自起 8933 静态服务（已有则复用），测完自动关。
依赖：pip install playwright && playwright install chromium。
"""
import json
import os
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8933"
ROOT = f"http://127.0.0.1:{PORT}"
BASE = f"{ROOT}/index.html"
PASS, FAIL = 0, []

DEFAULT_ORDER = ["deepseek", "searxng", "ddgs", "ddgs_news", "ddg_html",
                 "bing_html", "baidu_html", "bing_api"]

WRAP = """() => {
  window.__sent = [];
  const api = window.electronAPI;
  const origWS = api.sendWS.bind(api);
  api.sendWS = (type, payload) => {
    window.__sent.push({ channel: 'ws', type, payload });
    return origWS(type, payload);
  };
  const origSave = api.saveSettings.bind(api);
  api.saveSettings = (s) => {
    window.__sent.push({ channel: 'save', type: 'save_settings', payload: s });
    return origSave(s);
  };
}"""

READ_ORDER = """() => Array.from(document.querySelectorAll('#src-order-list .src-order-row'))
  .map((r) => r.dataset.src)"""

READ_BADGES = """() => Array.from(document.querySelectorAll('#src-order-list .src-order-row'))
  .map((r) => [r.dataset.src, r.querySelector('.badge').textContent.trim()])"""


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def ensure_static_server(port: str):
    host = "127.0.0.1"
    with socket.socket() as s:
        if s.connect_ex((host, int(port))) == 0:
            return None
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "electron", "renderer")
    return subprocess.Popen([sys.executable, "-m", "http.server", port, "--bind", host], cwd=root)


def open_search_panel(page, wait=700):
    """进设置视图后走旧 search 别名落到「搜索与联网」hub 的「搜索源」tab（批B）。"""
    page.click('button.nav-btn[data-panel="settings"]')
    page.wait_for_timeout(350)
    page.evaluate("(id) => window.__activatePanel(id)", "search")
    page.wait_for_timeout(wait)


def saved_orders(page):
    items = page.evaluate("() => window.__sent")
    out = []
    for m in items:
        if m["channel"] != "save":
            continue
        order = (((m["payload"] or {}).get("search") or {}).get("provider_order"))
        if isinstance(order, list):
            out.append(order)
    return out


SERVER = ensure_static_server(PORT)
time.sleep(1.2)

errors = []
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # ============ 桌面 ============
        print("[桌面] 搜索与联网 · 搜索源顺序列表")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_timeout(1300)
        page.evaluate(WRAP)
        open_search_panel(page)
        check("设置导航里有「搜索与联网」hub 入口",
              page.locator('#nav-list .nav-item[data-id="conn_search"]').count() == 1)
        check("hub 下有「搜索源」tab 可用",
              page.locator('.hub-tabs > button[data-tab="sources"]').count() == 1)

        # ① 列表结构
        check("旧的「首选搜索源」下拉已移除",
              page.locator('select[aria-label="首选搜索源"]').count() == 0)
        order = page.evaluate(READ_ORDER)
        check("列表覆盖 8 个源", len(order) == 8, str(order))
        check("默认顺序首位 deepseek、含 ddgs_news",
              order[0] == "deepseek" and "ddgs_news" in order, str(order))
        names = page.locator("#src-order-list .src-order-name").all_inner_texts()
        check("每行显示中文名（不是裸 id）",
              all(("DeepSeek" in n or "SearXNG" in n or "DDGS" in n or "DuckDuckGo" in n
                   or "Bing" in n or "百度" in n) for n in names), str(names[:3]))
        badges = dict(page.evaluate(READ_BADGES))
        check("停用源（ddgs_news）仍在列表且徽标为「停用」", badges.get("ddgs_news") == "停用",
              str(badges))
        check("启用源（ddgs）徽标为「启用」", badges.get("ddgs") == "启用", str(badges))

        # ② ↓ / ↑ 真点换位 + 下发完整顺序
        page.evaluate("() => { window.__sent = []; }")
        page.click('#src-order-list [data-act="down:deepseek"]')
        page.wait_for_timeout(450)
        order2 = page.evaluate(READ_ORDER)
        check("点 ↓ 后首位变 searxng、deepseek 落到第二",
              order2[:2] == ["searxng", "deepseek"], str(order2[:3]))
        orders = saved_orders(page)
        check("↓ 后下发的 provider_order 与界面完全一致（完整顺序）",
              bool(orders) and orders[-1] == order2, json.dumps(orders[-1] if orders else None))

        page.evaluate("() => { window.__sent = []; }")
        page.click('#src-order-list [data-act="up:deepseek"]')
        page.wait_for_timeout(450)
        order3 = page.evaluate(READ_ORDER)
        check("点 ↑ 把 deepseek 换回首位", order3[0] == "deepseek", str(order3[:3]))
        orders = saved_orders(page)
        check("↑ 后同样下发完整顺序", bool(orders) and orders[-1] == order3)

        # ③ 拖拽：把第 3 行拖到第 1 行
        page.evaluate("() => { window.__sent = []; }")
        before = page.evaluate(READ_ORDER)
        src = before[2]
        page.evaluate("""() => {
          const rows = Array.from(document.querySelectorAll('#src-order-list .src-order-row'));
          const dt = new DataTransfer();
          rows[2].dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: dt}));
          rows[0].dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: dt}));
          rows[0].dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: dt}));
          rows[2].dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: dt}));
        }""")
        page.wait_for_timeout(450)
        after = page.evaluate(READ_ORDER)
        check(f"拖拽把「{src}」搬到首位", after[0] == src, str(after[:3]))
        check("拖拽后行数不变（没丢源）", len(after) == 8, str(len(after)))
        orders = saved_orders(page)
        check("拖拽后下发顺序与界面一致", bool(orders) and orders[-1] == after)

        # ④ 恢复默认顺序
        page.evaluate("() => { window.__sent = []; }")
        page.click("#src-order-reset")
        page.wait_for_timeout(450)
        check("「恢复默认顺序」回到默认 8 项顺序",
              page.evaluate(READ_ORDER) == DEFAULT_ORDER, str(page.evaluate(READ_ORDER)))
        orders = saved_orders(page)
        check("恢复默认也落盘（provider_order = 默认顺序）",
              bool(orders) and orders[-1] == DEFAULT_ORDER)

        # ⑤ 刷新恢复：换成非默认顺序 → 离开再回来仍是它
        page.click('#src-order-list [data-act="down:deepseek"]')
        page.wait_for_timeout(400)
        moved = page.evaluate(READ_ORDER)
        page.evaluate("() => window.__activatePanel('model')")
        page.wait_for_timeout(350)
        page.evaluate("(id) => window.__activatePanel(id)", "search")
        page.wait_for_timeout(700)
        check("离开面板再回来顺序仍是已保存值（刷新恢复）",
              page.evaluate(READ_ORDER) == moved, str(page.evaluate(READ_ORDER)[:3]))
        badges = dict(page.evaluate(READ_BADGES))
        check("回来之后停用源依旧在列表里（不丢位置）", badges.get("ddgs_news") == "停用", str(badges))

        # ⑥ 生效链预览：以后端回报为准，停用源不进链
        preview = page.locator("#src-chain-preview").inner_text().strip()
        check("生效链预览不是空", bool(preview) and "没有启用" not in preview, preview)
        chain = [x.strip() for x in preview.split("→")] if preview else []
        check("生效链里没有停用源（searxng / ddgs_news / bing_api 默认关）",
              not ({"searxng", "ddgs_news", "bing_api"} & set(chain)), str(chain))
        page.evaluate("() => { window.__sent = []; }")
        page.click('button[aria-label="DDGS 搜索源"]')   # 关掉 ddgs → 保存 → 后端重算链
        page.wait_for_timeout(700)
        preview2 = page.locator("#src-chain-preview").inner_text().strip()
        check("关掉 ddgs 后生效链里不再有 ddgs", "ddgs" not in preview2.split("→")[0:1] and
              "ddgs" not in [x.strip() for x in preview2.split("→")], preview2)
        page.click('button[aria-label="DDGS 搜索源"]')   # 恢复
        page.wait_for_timeout(400)

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_search_order_desktop.png")
        check("桌面全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))

        # ============ 手机 ============
        print("\n[手机] 设置 → 搜索与联网 · 搜索源顺序")
        m = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1400)
        m.evaluate(WRAP)
        m.click("#hero-avatar")
        m.wait_for_timeout(350)
        m.click('.nav-drawer-item[data-route="settings"]')
        m.wait_for_timeout(600)
        m.evaluate("(id) => window.__activatePanel(id)", "search")
        m.wait_for_timeout(800)
        check("手机：hub 下有「搜索源」tab",
              m.locator('.hub-tabs > button[data-tab="sources"]').count() == 1)
        check("手机：顺序列表 8 行", len(m.evaluate(READ_ORDER)) == 8, str(m.evaluate(READ_ORDER)))
        m.evaluate("() => { window.__sent = []; }")
        m.click('#src-order-list [data-act="down:deepseek"]')
        m.wait_for_timeout(450)
        morder = m.evaluate(READ_ORDER)
        check("手机：点 ↓ 可换位", morder[0] != "deepseek", str(morder[:3]))
        check("手机：换位后同样下发完整顺序",
              bool(saved_orders(m)) and saved_orders(m)[-1] == morder)
        m.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_search_order_phone.png")
        check("手机全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))
        browser.close()
finally:
    if SERVER:
        SERVER.terminate()
        try:
            SERVER.wait(timeout=5)
        except Exception:  # noqa: BLE001
            SERVER.kill()

print(f"\n===== 结果: {PASS} 通过, {len(FAIL)} 失败 =====")
if FAIL:
    print("失败项：" + " | ".join(FAIL))
sys.exit(1 if FAIL else 0)
