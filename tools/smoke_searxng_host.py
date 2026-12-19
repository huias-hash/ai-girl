# -*- coding: utf-8 -*-
"""SearXNG 本机托管入口（2026-12-12 批A）· 设置页真点冒烟（随批入库）。

背景：本机托管其实早有（`设置 → 本地服务`），但 `设置 → 搜索与联网` 里完全没提，
用户以为没做；而「选择文件夹」按钮调的 `api.pickDirectory()` 在 preload/main 里
根本没有 IPC，点下去只弹「当前环境无法弹出目录选择框」——死按钮。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入），
真点验证：
  1. 搜索页顶部出现「SearXNG 本机托管」卡：状态徽标「未启动」+ 实际地址 http://127.0.0.1:8888；
  2. 点「选择文件夹」（stub 目录对话框）→ 输入框回填所选路径 → 自动下发
     save_settings{search.providers.searxng.dir}；离开面板再回来仍是新目录（落库生效）；
  3. 用户取消对话框（stub 返回 null）→ 输入框不变、不再发保存；
  4. 点「启动」→ 真发 local_service{service:'searxng',action:'start'}，徽标变「运行中」，
     地址跟着出来；「停止」→ 徽标「已关闭」；
  5. 搜索页与「本地服务」面板共用同一份状态（同一时刻两边徽标一致）；
  6. 「端口 / 启动方式 / 空闲关闭 → 完整设置」→ 真的切到 services 面板；
  7. 手机端设置页同样能开、无 JS 错误（services 面板不加载时不显示跳转行）；
  8. 全程零 JS 运行时错误。

跑法（面板改动铁律：必须真点）：
    python tools/smoke_searxng_host.py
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

# 抓下发消息：wrap mock 的 sendWS / saveSettings（mock 内部闭包捕不到）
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
    """打开设置 → 搜索与联网（批B：面板收进 hub，走旧 id 别名落 conn_search/sources）。"""
    page.click('button.nav-btn[data-panel="settings"]')
    page.wait_for_timeout(350)
    page.evaluate("() => window.__activatePanel('search')")
    page.wait_for_timeout(wait)


def sent_of(page, channel, type_=None):
    items = page.evaluate("() => window.__sent")
    return [m for m in items if m["channel"] == channel and (type_ is None or m["type"] == type_)]


SERVER = ensure_static_server(PORT)
time.sleep(1.2)

errors = []
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # ============ 桌面 ============
        print("[桌面] 搜索与联网 · SearXNG 本机托管卡")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_timeout(1300)
        page.evaluate(WRAP)
        open_search_panel(page)

        # ① 卡片存在 + 初始徽标/地址
        title = page.locator('div.field-title', has_text="SearXNG 本机托管")
        check("搜索页出现「SearXNG 本机托管」卡", title.count() == 1, f"count={title.count()}")
        badge = page.locator("#search-sx-badge")
        check("状态徽标存在且为「未启动」", badge.count() == 1 and badge.inner_text().strip() == "未启动",
              badge.inner_text() if badge.count() else "无")
        addr = page.locator("#search-sx-addr")
        check("显示实际地址 http://127.0.0.1:8888",
              addr.count() == 1 and addr.inner_text().strip() == "http://127.0.0.1:8888",
              addr.inner_text() if addr.count() else "无")
        starts = [m for m in sent_of(page, "ws", "local_service")
                  if (m["payload"] or {}).get("action") == "status"]
        check("进面板即拉一次 local_service status", len(starts) >= 1,
              json.dumps(sent_of(page, "ws"), ensure_ascii=False)[:200])

        # ② 选目录 → 回填 + 落库
        picked = "E:\\demo\\searxng"
        page.evaluate("(v) => { window.__pickDirNext = v; }", picked)
        page.evaluate("() => { window.__sent = []; }")
        page.click("#search-sx-pick")
        page.wait_for_timeout(450)
        val = page.locator("#search-sx-dir").input_value()
        check("选完目录回填到输入框", val == picked, repr(val))
        saves = [m for m in sent_of(page, "save", "save_settings")
                 if isinstance(m["payload"], dict) and "search" in m["payload"]]
        dirs = []
        for m in saves:
            searx = (((m["payload"] or {}).get("search") or {}).get("providers") or {}).get("searxng") or {}
            if "dir" in searx:
                dirs.append(searx["dir"])
        check("所选目录自动下发 save_settings（search.providers.searxng.dir）",
              bool(dirs) and dirs[-1] == picked, json.dumps(dirs, ensure_ascii=False))

        # ③ 取消对话框 → 不改、不发保存
        page.evaluate("() => { window.__pickDirNext = null; }")
        page.evaluate("() => { window.__sent = []; }")
        page.click("#search-sx-pick")
        page.wait_for_timeout(400)
        check("取消对话框后输入框不被覆盖",
              page.locator("#search-sx-dir").input_value() == picked,
              repr(page.locator("#search-sx-dir").input_value()))
        check("取消对话框不发保存",
              not [m for m in sent_of(page, "save", "save_settings")
                   if "search" in (m["payload"] or {})],
              json.dumps(sent_of(page, "save"), ensure_ascii=False)[:160])

        # ④ 离开面板再回来：目录来自已保存快照（模拟刷新恢复）
        page.evaluate("() => window.__activatePanel('model')")
        page.wait_for_timeout(350)
        page.evaluate("() => window.__activatePanel('search')")
        page.wait_for_timeout(650)
        check("再进面板目录仍是已保存值（落库生效）",
              page.locator("#search-sx-dir").input_value() == picked,
              repr(page.locator("#search-sx-dir").input_value()))

        # ⑤ 启动 / 停止 → 正确 action + 徽标
        page.evaluate("() => { window.__sent = []; }")
        page.click('button[aria-label="启动本机 SearXNG"]')
        page.wait_for_timeout(500)
        acts = [(m["payload"] or {}).get("service") + ":" + (m["payload"] or {}).get("action")
                for m in sent_of(page, "ws", "local_service")]
        check("点「启动」下发 local_service{searxng,start}", "searxng:start" in acts, str(acts))
        check("启动后徽标「运行中」",
              page.locator("#search-sx-badge").inner_text().strip() == "运行中",
              page.locator("#search-sx-badge").inner_text())

        # ⑥ 与 SearXNG 完整设置共用状态（批B：同一 services 面板按 section 挂在
        # 「搜索与联网 → SearXNG 本机托管」这一页，不再有独立的「本地服务」平级面板）
        page.click("#search-sx-full")
        page.wait_for_timeout(700)
        landed = page.evaluate("""() => ({
          hub: document.querySelector('#nav-list .nav-item.active')?.dataset.id || null,
          tab: (document.querySelector('.hub-tabs > button.active') || {}).dataset?.tab || null,
        })""")
        check("「完整设置」切到 搜索与联网/SearXNG 本机托管页",
              landed["hub"] == "conn_search" and landed["tab"] == "searxng", landed)
        svc_badges = page.locator(".svc-searxng .tts-local-badge")
        texts = [svc_badges.nth(i).inner_text().strip() for i in range(svc_badges.count())]
        check("SearXNG 完整设置页徽标同为「运行中」", "运行中" in texts, str(texts))

        page.evaluate("() => window.__activatePanel('search')")
        page.wait_for_timeout(600)
        page.evaluate("() => { window.__sent = []; }")
        page.click('button[aria-label="停止本机 SearXNG"]')
        page.wait_for_timeout(500)
        acts = [(m["payload"] or {}).get("service") + ":" + (m["payload"] or {}).get("action")
                for m in sent_of(page, "ws", "local_service")]
        check("点「停止」下发 local_service{searxng,stop}", "searxng:stop" in acts, str(acts))
        check("停止后徽标「已关闭」",
              page.locator("#search-sx-badge").inner_text().strip() == "已关闭",
              page.locator("#search-sx-badge").inner_text())

        # ⑦ 原有 provider 卡文案改成「本机托管时地址自动填」
        desc = page.locator('div.field-desc', has_text="本机托管时地址自动填")
        check("SearXNG 源卡文案改为「本机托管时地址自动填 127.0.0.1:8888」", desc.count() == 1,
              f"count={desc.count()}")

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_searxng_host_desktop.png")
        check("桌面全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))

        # ============ 手机 ============
        print("\n[手机] 设置 → 搜索与联网（同一响应式面板）")
        m = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1400)
        # 手机入口：头像抽屉 → 设置 → 搜索与联网
        m.click("#hero-avatar")
        m.wait_for_timeout(350)
        m.click('.nav-drawer-item[data-route="settings"]')
        m.wait_for_timeout(600)
        m.evaluate("() => window.__activatePanel('search')")
        m.wait_for_timeout(800)
        check("手机：托管卡存在",
              m.locator('div.field-title', has_text="SearXNG 本机托管").count() == 1)
        check("手机：徽标为「未启动」",
              m.locator("#search-sx-badge").inner_text().strip() == "未启动",
              m.locator("#search-sx-badge").inner_text())
        check("手机：无 services 面板时不显示跳转行",
              not m.locator("#search-sx-full").is_visible())
        m.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_searxng_host_phone.png")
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
