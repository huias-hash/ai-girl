# -*- coding: utf-8 -*-
"""分卡代理开关（2026-10-11）· 模型面板浏览器 mock 真点冒烟（随批入库）。

用途：设置内嵌视图（index.html + mock-api 假后端）真点验证三卡代理开关——
模型面板渲染 / 三开关初始关 / 逐个真点打开 → saveSettings 出站带 network
三键 true / 开关视觉置 on / 再点关闭回落 false / 全程零 JS 运行时错误。

跑法：
  1) 另开终端起静态服务：  cd electron/renderer && python -m http.server 8934 --bind 127.0.0.1
     （脚本检测 8934 不在监听时会自动代起，测完自动关）
  2) 本脚本：              python tools/smoke_proxy_switch.py   [可选端口参数，默认 8934]

依赖：pip install playwright && playwright install chromium（headless）。
"""
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8934"
BASE = f"http://127.0.0.1:{PORT}/index.html"

PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


# 8x8 橙色最小 PNG（路由拦截 fulfill 用：mock 假历史里的贴纸图指向真后端 8765，
# 预览环境无真后端，照 smoke_sticker_panel.py先例供图，免 console error 误报）
def tiny_png() -> bytes:
    import struct
    import zlib

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xE8\x74\x6A\xFF" * 8 for _ in range(8))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def ensure_static_server(port: str) -> "subprocess.Popen | None":
    """端口已有静态服务就复用；否则代起一个，返回进程句柄。"""
    host, p = "127.0.0.1", int(port)
    with socket.socket() as s:
        if s.connect_ex((host, p)) == 0:
            return None
    import os
    return subprocess.Popen([sys.executable, "-m", "http.server", str(p),
                             "--bind", host], cwd=os.path.join(
                                 os.path.dirname(os.path.abspath(__file__)),
                                 "..", "electron", "renderer"),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run():
    server = ensure_static_server(PORT)
    try:
        _run_inner()
    finally:
        if server:
            server.terminate()


def _run_inner():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        errs = []
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        page.on("console", lambda m: errs.append(f"console: {m.text}")
                if m.type == "error" else None)
        bad_req = []
        page.on("requestfailed", lambda r: bad_req.append(r.url))
        page.add_init_script("try { localStorage.clear(); } catch (e) {}")
        # 预览环境无真后端（8765）：mock 假历史贴纸图路由拦截供图
        _png = tiny_png()
        page.route("**/images/stickers/**", lambda route: route.fulfill(
            status=200, content_type="image/png", body=_png))

        page.goto(BASE)
        page.wait_for_selector("#chat-messages .message[data-id]", timeout=10000)
        # 记录 saveSettings 出站载荷
        page.evaluate("""() => {
            window.__savedPayloads = [];
            const api = window.electronAPI;
            const orig = api.saveSettings.bind(api);
            api.saveSettings = (s) => { window.__savedPayloads.push(s); return orig(s); };
        }""")
        # 进设置 → 模型面板
        page.click('.nav-btn[data-panel="settings"]')
        page.evaluate("window.__activatePanel('model')")
        page.wait_for_selector('[x-data="modelPanel"]', timeout=8000)
        time.sleep(0.6)  # 等 Alpine 绑定 + fill

        switches = page.evaluate("""() => [...document.querySelectorAll(
            '[x-data="modelPanel"] .switch[title*="系统代理"]')].map((el) => el.title)""")
        check("三卡代理开关全部渲染", len(switches) == 3, str(switches))

        init_state = page.evaluate("""() => [...document.querySelectorAll(
            '[x-data="modelPanel"] .switch[title*="系统代理"]')].map(
            (el) => el.classList.contains('on'))""")
        check("三开关初始全关（默认直连）", init_state == [False, False, False],
              str(init_state))

        # ---- 嵌入卡默认 keyword（开关行隐藏）：先切到 api 再点 ----
        emb_visible0 = page.evaluate("""() => {
            const el = document.querySelector(
                '[x-data="modelPanel"] .switch[title="嵌入模型是否走系统代理"]');
            return el && el.offsetParent !== null;
        }""")
        check("嵌入卡 keyword 下开关行隐藏（开关对它无意义）", emb_visible0 is False)
        page.select_option('[x-data="modelPanel"] select[x-model="embProvider"]', 'api')
        page.wait_for_selector(
            '[x-data="modelPanel"] .switch[title="嵌入模型是否走系统代理"]:visible',
            timeout=5000)

        # ---- 逐个真点打开 ----
        titles = ["聊天主力是否走系统代理", "杂务小模型是否走系统代理",
                  "嵌入模型是否走系统代理"]
        for t in titles:
            page.click(f'[x-data="modelPanel"] .switch[title="{t}"]')
            time.sleep(0.4)  # saveSettings → mock 100ms 回推 settings → fill
        on_state = page.evaluate("""() => [...document.querySelectorAll(
            '[x-data="modelPanel"] .switch[title*="系统代理"]')].map(
            (el) => el.classList.contains('on'))""")
        check("三开关真点后全置 on", on_state == [True, True, True], str(on_state))

        last_net = page.evaluate("""() => {
            const ps = window.__savedPayloads.filter((s) => s && s.network);
            return ps.length ? ps[ps.length - 1].network : null;
        }""")
        check("saveSettings 出站带 network 三键全 true",
              last_net == {"chat_via_proxy": True, "memory_via_proxy": True,
                           "embedding_via_proxy": True}, str(last_net))

        # ---- 再点关闭一卡，验证双向 ----
        page.click(f'[x-data="modelPanel"] .switch[title="{titles[0]}"]')
        time.sleep(0.4)
        off_state = page.evaluate("""() => [...document.querySelectorAll(
            '[x-data="modelPanel"] .switch[title*="系统代理"]')].map(
            (el) => el.classList.contains('on'))""")
        check("主力卡再点后回落关（其余保持开）",
              off_state == [False, True, True], str(off_state))
        last_net2 = page.evaluate("""() => {
            const ps = window.__savedPayloads.filter((s) => s && s.network);
            return ps.length ? ps[ps.length - 1].network : null;
        }""")
        check("关闭后出站 chat_via_proxy=false",
              last_net2 is not None and last_net2.get("chat_via_proxy") is False
              and last_net2.get("memory_via_proxy") is True, str(last_net2))

        check("零 pageerror / console error", not errs, str(errs)[:500] + " bad_req=" + str(bad_req))
        browser.close()

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    run()
