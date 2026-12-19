# -*- coding: utf-8 -*-
"""参数守卫（2026-12-12 线上 400 故障批）· 「她的性格」参数区真点冒烟（随批入库）。

2026-12-12 批B：设置面板收成 hub + tab，本脚本改走 `__activatePanel(<旧id>)` 别名与 hub tab 断言。

用途：主窗 index.html + mock-api 假后端（浏览器预览态，零真后端/零真配置写入），
真点验证本批前端改动：
  1. 单次回复长度输入框：placeholder="自动"、min=256、max=32768；
  2. 留空点「保存参数」→ 下发 save_preset_params 且 max_tokens 为 null（不是 0/NaN/undefined）；
  3. 填 999999 再保存 → 仍按数字下发（归一由后端做，前端不静默改用户输入）；
  4. 后端回 preset_params_saved 带 warnings → 弹 warning toast（且只一条，不重复）；
  5. 无 warnings → 成功 toast「参数已保存」；
  6. 收到 presets 快照里 params.max_tokens 缺失 → 输入框留空（= 自动的显示口径）；
  7. 全程零 JS 运行时错误。

跑法（面板改动铁律：必须真点）：
    python tools/smoke_preset_params.py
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


def ensure_static_server(port: str):
    host = "127.0.0.1"
    with socket.socket() as s:
        if s.connect_ex((host, int(port))) == 0:
            return None
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "electron", "renderer")
    return subprocess.Popen([sys.executable, "-m", "http.server", port, "--bind", host],
                            cwd=root)


SERVER = ensure_static_server(PORT)
time.sleep(1.2)

errors = []
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_timeout(1200)

        # mock 预览态：抓下发的 save_preset_params（wrap 假后端方法，mock 的 saveWS 走闭包捕不到）
        page.evaluate("""() => {
          window.__sent = [];
          const api = window.electronAPI;
          const orig = api.savePresetParams.bind(api);
          api.savePresetParams = (params) => {
            window.__sent.push({type: 'save_preset_params', payload: {params}});
            return orig(params);
          };
        }""")

        # 进设置视图 → 走旧 preset 别名落到「人格」hub 的「性格预设」tab（批B）
        page.click('button.nav-btn[data-panel="settings"]')
        page.wait_for_timeout(400)
        page.evaluate("(id) => window.__activatePanel(id)", "preset")
        page.wait_for_timeout(600)
        check("设置导航里有「人格」hub 入口",
              page.locator('#nav-list .nav-item[data-id="her_persona"]').count() == 1)
        check("hub 下有「性格预设」tab 可用",
              page.locator('.hub-tabs > button[data-tab="preset"]').count() == 1)

        box = page.locator('input[type="number"][placeholder="自动"]')
        check("长度输入框存在且 placeholder=自动", box.count() == 1, f"count={box.count()}")
        attrs = box.first.evaluate("e => [e.getAttribute('min'), e.getAttribute('max'), e.getAttribute('step')]")
        check("范围 256~32768 / step 128", attrs == ["256", "32768", "128"], str(attrs))

        desc = page.locator('div.field-desc').filter(has_text="留空 = 自动").first
        check("描述里写明「留空 = 自动」与「不是越大越好」",
              desc.count() == 1 and "不是越大越好" in desc.inner_text(), desc.inner_text()[:80])

        # ① 留空保存 → max_tokens: null
        box.first.fill("")
        page.click('button:has-text("保存参数")')
        page.wait_for_timeout(400)
        sent = page.evaluate("() => window.__sent")
        saves = [m for m in sent if m["type"] == "save_preset_params"]
        check("点保存确实下发 save_preset_params", len(saves) >= 1, json.dumps(sent, ensure_ascii=False)[:200])
        last = saves[-1]["payload"]["params"] if saves else {}
        check("留空 → max_tokens 为 null（自动）",
              last.get("max_tokens", "MISSING") is None and "max_tokens" in last,
              json.dumps(last, ensure_ascii=False))
        check("temperature/top_p 仍是数字", isinstance(last.get("temperature"), (int, float))
              and isinstance(last.get("top_p"), (int, float)), json.dumps(last))

        # ② 填 999999 保存 → 前端原样下发（归一归后端，不许静默篡改）
        box.first.fill("999999")
        page.click('button:has-text("保存参数")')
        page.wait_for_timeout(400)
        saves = [m for m in page.evaluate("() => window.__sent") if m["type"] == "save_preset_params"]
        check("999999 原样下发（不在前端静默改）",
              saves[-1]["payload"]["params"].get("max_tokens") == 999999,
              json.dumps(saves[-1]["payload"], ensure_ascii=False))

        # ③ 后端带 warnings → warning toast，且只有一条
        page.evaluate("""() => {
          window.electronAPI.__emitForTest({type: 'preset_params_saved',
            payload: {ok: true, warnings: ['最大输出 999999 超出模型上限，已按 8192 保存（256~32768 之间才稳；留空=自动）']}});
        }""")
        page.wait_for_timeout(500)
        warns = page.locator('.toast.warning, .toast-warning')
        check("warnings → 弹出 warning toast", warns.count() == 1, f"count={warns.count()}")
        if warns.count():
            txt = warns.first.inner_text()
            check("toast 文案点名 999999 与 8192", "999999" in txt and "8192" in txt, txt[:80])
            check("同一条告警只弹一次（settings.js 与面板没双弹）", warns.count() == 1, f"count={warns.count()}")
        page.wait_for_timeout(4200)  # 等 toast 自动消失，避免干扰下一条计数

        # ④ 无 warnings → 成功 toast
        page.evaluate("""() => window.electronAPI.__emitForTest(
          {type: 'preset_params_saved', payload: {ok: true, warnings: []}})""")
        page.wait_for_timeout(400)
        ok_toast = page.locator('.toast').filter(has_text="参数已保存")
        check("无 warnings → 成功 toast「参数已保存」", ok_toast.count() >= 1, f"count={ok_toast.count()}")

        # ⑤ presets 快照 max_tokens 缺失 → 控件留空（自动）
        page.evaluate("""() => {
          const presets = (window.__presetSnapshot || []).length ? window.__presetSnapshot : null;
          window.electronAPI.__emitForTest({type: 'presets', payload: {
            active: 'p1',
            presets: [{id: 'p1', name: '温柔', desc: '默认', params: {temperature: 0.9, top_p: 0.9}}],
            segments: []
          }});
        }""")
        page.wait_for_timeout(500)
        check("快照无 max_tokens → 输入框留空（不编 512）",
              (box.first.input_value() or "") == "", repr(box.first.input_value()))

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_preset_params.png")
        check("全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))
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
