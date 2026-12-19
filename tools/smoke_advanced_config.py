# -*- coding: utf-8 -*-
"""高级配置面板（2026-10-17）· 浏览器 mock 真点冒烟（随批入库）。

用途：设置内嵌视图（index.html + mock-api 假后端）真点验证高级配置面板——
导航出现 / 节懒渲染与跳过专属节 / 数字·开关·JSON 数组三类控件真改真出站 /
非法输入就地还原不出站 / api_key 只读 / ⚠ 重启标 / 越权直调拒收 toast /
全程零 JS 运行时错误。

跑法：
  1) 另开终端起静态服务：  cd electron/renderer && python -m http.server 8935 --bind 127.0.0.1
     （脚本检测 8935 不在监听时会自动代起，测完自动关）
  2) 本脚本：              python tools/smoke_advanced_config.py   [可选端口参数，默认 8935]

依赖：pip install playwright && playwright install chromium（headless）。
"""
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8935"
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


def tiny_png() -> bytes:
    """8x8 橙色最小 PNG（mock 假历史贴纸图指向真后端 8765，预览无真后端，
    照 smoke_proxy_switch.py 先例路由供图，免 console error 误报）。"""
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


def ensure_static_server(port: str):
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


def _toasts(page):
    return page.evaluate(
        "() => [...document.querySelectorAll('#toast-root .toast')]"
        ".map((t) => t.textContent).join('|')")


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
        _png = tiny_png()
        page.route("**/images/stickers/**", lambda route: route.fulfill(
            status=200, content_type="image/png", body=_png))

        page.goto(BASE)
        page.wait_for_selector("#chat-messages .message[data-id]", timeout=10000)
        # 记录单键出站载荷 + 全量回执消息（面板收到的同款）
        page.evaluate("""() => {
            window.__cfgSaves = [];
            const api = window.electronAPI;
            const orig = api.saveConfigKey.bind(api);
            api.saveConfigKey = (path, value) => {
                window.__cfgSaves.push({ path, value });
                return orig(path, value);
            };
            window.__cfgMsgs = [];
            api.onMessage((m) => window.__cfgMsgs.push(m));
        }""")
        page.click('.nav-btn[data-panel="settings"]')
        page.evaluate("window.__activatePanel('advanced')")
        page.wait_for_selector('.nav-item[data-id="advanced"]', timeout=8000)
        page.wait_for_selector('.adv-panel', timeout=8000)

        # ---- 导航与节渲染 ----
        nav_txt = page.evaluate("""() => document.querySelector(
            '.nav-item[data-id="advanced"]').textContent.trim()""")
        check("导航出现「高级配置」", nav_txt == "高级配置", nav_txt)

        secs = page.evaluate("""() => [...document.querySelectorAll(
            '.adv-sec')].map((d) => d.dataset.sec)""")
        check("节渲染且跳过 models/network/preset",
              "economy" in secs and "models" not in secs and "network" not in secs
              and "preset" not in secs, str(secs))
        check("mock 代表性节齐（≥8）", len(secs) >= 8, str(secs))

        empty_before = page.evaluate("""() => document.querySelector(
            'details[data-sec="economy"] .adv-body').children.length""")
        check("节体懒渲染（未展开时为空）", empty_before == 0, str(empty_before))
        page.click('details[data-sec="economy"] summary')
        time.sleep(0.25)
        empty_after = page.evaluate("""() => document.querySelector(
            'details[data-sec="economy"] .adv-body').children.length""")
        check("展开后渲染出行", empty_after > 0, str(empty_after))

        # ---- 数字控件：真改真出站 + 回执 + 快照回推 ----
        num_sel = '[data-path="economy.daily_allowance"] input'
        val0 = page.evaluate(f"() => document.querySelector('{num_sel}').value")
        check("int 初值来自快照 20", val0 == "20", str(val0))
        page.fill(num_sel, "25")
        page.dispatch_event(num_sel, "change")
        time.sleep(0.4)
        saves = page.evaluate("window.__cfgSaves")
        check("数字改动出站 path/value",
              saves and saves[-1] == {"path": "economy.daily_allowance", "value": 25},
              str(saves[-1:]))
        ok_msg = page.evaluate("""() => window.__cfgMsgs.filter(
            (m) => m.type === 'config_key_saved').slice(-1)[0] || null""")
        check("回执 ok:true 归一值 25",
              ok_msg and ok_msg["payload"].get("ok") is True
              and ok_msg["payload"].get("value") == 25, str(ok_msg))
        snap_val = page.evaluate("""() => { const s = window.__cfgMsgs.filter(
            (m) => m.type === 'settings').slice(-1)[0]; return s && s.payload.economy
            ? s.payload.economy.daily_allowance : null; }""")
        check("保存后快照回推新值（mock 同后端口径）", snap_val == 25, str(snap_val))

        # ---- 非法数字（int 键给 5.5）：就地还原不出站 ----
        n_before = page.evaluate("window.__cfgSaves.length")
        page.fill(num_sel, "5.5")
        page.dispatch_event(num_sel, "change")
        time.sleep(0.3)
        n_after = page.evaluate("window.__cfgSaves.length")
        val_restored = page.evaluate(f"() => document.querySelector('{num_sel}').value")
        t_int = _toasts(page)
        check("int 键拒 5.5：不出站、控件还原 25、toast 提示",
              n_after == n_before and val_restored == "25" and "整数" in t_int,
              f"{n_after}/{n_before} {val_restored} {t_int[:120]}")

        # ---- 开关控件 ----
        page.click('details[data-sec="chat"] summary')
        time.sleep(0.25)
        sw_sel = '[data-path="chat.jailbreak"] .switch'
        on0 = page.evaluate(f"() => document.querySelector('{sw_sel}').classList.contains('on')")
        page.click(sw_sel)
        time.sleep(0.4)
        saves2 = page.evaluate("window.__cfgSaves")
        check("开关初值 true、真点后出站 false",
              on0 is True and saves2[-1] == {"path": "chat.jailbreak", "value": False},
              f"{on0} {saves2[-1:]}")

        # ---- JSON 数组控件：合法提交 / 非法还原 ----
        page.click('details[data-sec="proactive"] summary')
        time.sleep(0.25)
        ta_sel = '[data-path="proactive.invite_games"] textarea'
        ta0 = page.evaluate(f"() => document.querySelector('{ta_sel}').value")
        check("数组以 JSON 文本域渲染", '"blackjack"' in ta0, ta0[:80])
        page.fill(ta_sel, '["blackjack","fishing"]')
        page.dispatch_event(ta_sel, "change")
        time.sleep(0.4)
        saves3 = page.evaluate("window.__cfgSaves")
        check("JSON 数组解析后出站",
              saves3[-1] == {"path": "proactive.invite_games",
                             "value": ["blackjack", "fishing"]},
              str(saves3[-1:]))
        n3 = page.evaluate("window.__cfgSaves.length")
        page.fill(ta_sel, "not json[")
        page.dispatch_event(ta_sel, "change")
        time.sleep(0.3)
        n4 = page.evaluate("window.__cfgSaves.length")
        ta_back = page.evaluate(f"() => document.querySelector('{ta_sel}').value")
        t_json = _toasts(page)
        check("非法 JSON：不出站、还原、toast 提示",
              n4 == n3 and '"blackjack"' in ta_back and "JSON" in t_json,
              f"{n4}/{n3} {ta_back[:60]} {t_json[:160]}")

        # ---- ⚠ 重启标 + api_key 只读 ----
        warn = page.evaluate("""() => !!document.querySelector(
            '[data-path="proactive.initial_delay_sec"] .adv-warn')""")
        check("initial_delay_sec 带 ⚠ 重启标", warn is True)

        page.click('details[data-sec="search"] summary')
        time.sleep(0.25)
        key_row = page.evaluate("""() => {
            const row = document.querySelector(
                '[data-path="search.providers.bing_api.api_key"]');
            if (!row) return null;
            const ro = row.querySelector('.adv-ro');
            return { hasInput: !!row.querySelector('input'),
                     text: ro ? ro.textContent : '' };
        }""")
        check("api_key 行只读展示不发编辑框",
              key_row and key_row["hasInput"] is False and "不回显" in key_row["text"],
              str(key_row))

        # ---- 越权直调拒收：面板监听回执就地 toast ----
        page.evaluate("window.electronAPI.saveConfigKey('models.chat.model', 'x')")
        time.sleep(0.4)
        t_rej = _toasts(page)
        check("拒收路径 toast 提示（面板监听回执）", "拒" in t_rej, t_rej[:200])

        check("零 pageerror / console error", not errs,
              str(errs)[:500] + " bad_req=" + str(bad_req))
        browser.close()

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    run()
