# -*- coding: utf-8 -*-
"""提示词面板（2026-12-12 批A3）· 设置页真点冒烟（随批入库）。

2026-12-12 批B：设置面板收成 hub + tab，本脚本改走 `__activatePanel(<旧id>)` 别名与 hub tab 断言。

背景：用户定案「提示词可由用户修改」——系统正文 / 语气 tone / 长对话锚点文案可改，
【想】【说】格式协议与破限三段式身份锚定锁定只读；正文落 data/prompts/*.md，不进 config.json。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入），
真点验证：
  1. 设置导航里有「提示词」面板，进面板零 JS 错误，三块 textarea + 锁定区 + 预览都在；
  2. 字数统计跟着输入走；
  3. 保存系统正文 → 发 save_prompt_template{name:'system',text}，回执 toast，
     徽标从「默认」变「已自定义」，预览随之更新；
  4. 「恢复默认」发 reset_prompt_template，textarea 回默认文本、徽标回「默认」；
  5. 清空再保存 = 恢复默认（下发空 text，等价 reset）；
  6. 长对话锚点阈值/开关走 save_config_key('prompt.long_dialog.*')；
  7. 「打开模型请求记录」跳到 lastprompt 面板；
  8. 手机端同一面板可开、可保存，全程零 JS 错误。

跑法（面板改动铁律：必须真点）：
    python tools/smoke_prompt_panel.py
脚本自起 8933 静态服务（已有则复用），测完自动关。
依赖：pip install playwright && playwright install chromium。
"""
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

WRAP = """() => {
  window.__sent = [];
  const api = window.electronAPI;
  const origWS = api.sendWS.bind(api);
  api.sendWS = (type, payload) => {
    window.__sent.push({ channel: 'ws', type, payload });
    return origWS(type, payload);
  };
  const origCfg = api.saveConfigKey.bind(api);
  api.saveConfigKey = (path, value) => {
    window.__sent.push({ channel: 'cfg', type: path, payload: value });
    return origCfg(path, value);
  };
}"""

def open_prompt_panel(page, wait=800):
    """切到设置视图 → 走旧 prompt 别名落到「人格」hub 的「提示词」tab（批B）。"""
    page.click('button.nav-btn[data-panel="settings"]')
    page.wait_for_timeout(350)
    page.evaluate("(id) => window.__activatePanel(id)", "prompt")
    page.wait_for_timeout(wait)


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def sent_of(page, ch, type_):
    return page.evaluate("""([ch, t]) => window.__sent.filter(
        (x) => x.channel === ch && x.type === t).map((x) => x.payload)""", [ch, type_])


def ensure_static_server(port: str):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", int(port))) == 0:
            return None
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "electron", "renderer")
    return subprocess.Popen([sys.executable, "-m", "http.server", port, "--bind", "127.0.0.1"], cwd=root)


SERVER = ensure_static_server(PORT)
time.sleep(1.2)
errors = []

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        print("[桌面] 提示词面板")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        page.evaluate(WRAP)

        # 导航里有「人格」hub，且其下有「提示词」tab（批B：prompt 不再是导航项）
        open_prompt_panel(page)
        hub_item = page.locator('#nav-list .nav-item[data-id="her_persona"]')
        check("设置导航出现「人格」hub 入口", hub_item.count() == 1)
        check("导航分组是「她」",
              page.evaluate("""() => {
                const it = document.querySelector('#nav-list .nav-item[data-id="her_persona"]');
                const g = it && it.closest('.nav-group');
                return g ? (g.querySelector('.nav-group-title') || {}).textContent : '';
              }""") == "她")
        check("hub 下有「提示词」tab 可用",
              page.locator('.hub-tabs > button[data-tab="prompt"]').count() == 1)
        check("tab 标题 = 提示词",
              page.locator('.hub-body > .section-title').inner_text().strip() == "提示词")
        check("三块可编辑 textarea",
              page.locator('#content-inner .prompt-card textarea').count() == 3)
        check("锁定协议区存在（只读，不可编辑）",
              page.locator('#content-inner [data-locked="1"]').count() == 1
              and page.locator('#content-inner [data-locked="1"] textarea').count() == 0)
        locked_titles = page.locator('.hub-tab-body .section-title').all_inner_texts()
        check("锁定区文案写明不可编辑",
              any("不可编辑" in t for t in locked_titles), str(locked_titles))
        check("生效预览区存在", page.locator('#content-inner [data-preview="1"]').count() == 1)
        check("预览内容含锁定协议段",
              "【想】" in page.evaluate(
                  "() => (document.querySelector('#content-inner [data-preview=\"1\"]') || {}).textContent"))
        check("长对话锚点预览渲染", page.locator('#content-inner [data-anchor="1"]').count() == 1)

        # 字数统计
        ta_sys = page.locator('#content-inner .prompt-card[data-prompt="system"] textarea')
        ta_sys.fill("一二三四五")
        page.wait_for_timeout(150)
        check("字数统计跟随输入",
              "5 字" in page.locator('#content-inner .prompt-card[data-prompt="system"] .prompt-count').inner_text())

        # 保存 → 回执 + 徽标 + 预览
        page.evaluate("() => { window.__sent = []; }")
        page.locator('#content-inner .prompt-card[data-prompt="system"] .btn-primary').click()
        page.wait_for_timeout(700)
        saves = sent_of(page, "ws", "save_prompt_template")
        check("保存下发 save_prompt_template{name:system}",
              any(s.get("name") == "system" and s.get("text") == "一二三四五" for s in saves), str(saves))
        check("保存后徽标变「已自定义」",
              "已自定义" in page.locator('#content-inner .prompt-card[data-prompt="system"] .badge').inner_text())
        check("保存回执 toast 出现", page.locator('#toast-root .toast').count() >= 1)

        # 恢复默认
        page.evaluate("() => { window.__sent = []; }")
        page.locator('#content-inner .prompt-card[data-prompt="system"] .btn:not(.btn-primary)').first.click()
        page.wait_for_timeout(700)
        resets = sent_of(page, "ws", "reset_prompt_template")
        check("恢复默认下发 reset_prompt_template",
              any(s.get("name") == "system" for s in resets), str(resets))
        check("恢复默认后 textarea 回默认文本（不再是刚填的）",
              ta_sys.input_value() != "一二三四五")
        check("恢复默认后徽标回「默认」",
              "默认" in page.locator('#content-inner .prompt-card[data-prompt="system"] .badge').inner_text())

        # 清空保存 = 恢复默认
        page.evaluate("() => { window.__sent = []; }")
        ta_sys.fill("")
        page.locator('#content-inner .prompt-card[data-prompt="system"] .btn-primary').click()
        page.wait_for_timeout(600)
        saves = sent_of(page, "ws", "save_prompt_template")
        check("清空后保存下发空 text（= 恢复默认）",
              any(s.get("name") == "system" and (s.get("text") or "") == "" for s in saves), str(saves))

        # 阈值 / 开关
        page.evaluate("() => { window.__sent = []; }")
        thr = page.locator('#content-inner .prompt-card[data-prompt="long_dialog"] input[type="number"]')
        thr.fill("20")
        page.locator('#content-inner .prompt-card[data-prompt="long_dialog"] .prompt-extra .btn').click()
        page.wait_for_timeout(500)
        cfg = sent_of(page, "cfg", "prompt.long_dialog.threshold")
        check("阈值应用下发 save_config_key(prompt.long_dialog.threshold, 20)",
              cfg and cfg[-1] == 20, str(cfg))
        page.locator('#content-inner .prompt-card[data-prompt="long_dialog"] .switch').click()
        page.wait_for_timeout(500)
        cfg = sent_of(page, "cfg", "prompt.long_dialog.enabled")
        check("开关切下发布尔值", cfg and cfg[-1] in (True, False), str(cfg))

        # 跳模型请求记录
        page.locator('#content-inner .prompt-row .btn').last.click()
        page.wait_for_timeout(700)
        check("「打开模型请求记录」跳到 lastprompt 面板",
              "模型请求" in page.locator('.hub-body > .section-title').inner_text(),
              page.locator('.hub-body > .section-title').inner_text())

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_prompt_desktop.png")
        check("桌面全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))

        # ---- 手机 ----
        print("\n[手机] 提示词面板")
        m = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1500)
        m.evaluate(WRAP)
        m.click("#hero-avatar")
        m.wait_for_timeout(350)
        m.click('.nav-drawer-item[data-route="settings"]')
        m.wait_for_timeout(600)
        m.evaluate("(id) => window.__activatePanel(id)", "prompt")
        m.wait_for_timeout(900)
        check("手机导航出现「人格」hub + 提示词 tab",
              m.locator('#nav-list .nav-item[data-id="her_persona"]').count() == 1
              and m.locator('.hub-tabs > button[data-tab="prompt"]').count() == 1)
        check("手机面板三块 textarea", m.locator('#content-inner .prompt-card textarea').count() == 3)
        m.evaluate("() => { window.__sent = []; }")
        ta = m.locator('#content-inner .prompt-card[data-prompt="tone"] textarea')
        ta.fill("手机改的语气")
        m.locator('#content-inner .prompt-card[data-prompt="tone"] .btn-primary').click()
        m.wait_for_timeout(600)
        saves = m.evaluate("""() => window.__sent.filter(
            (x) => x.channel === 'ws' && x.type === 'save_prompt_template').map((x) => x.payload)""")
        check("手机保存下发 name=tone + 文本",
              any(s.get("name") == "tone" and s.get("text") == "手机改的语气" for s in saves), str(saves))
        m.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_prompt_phone.png")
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
