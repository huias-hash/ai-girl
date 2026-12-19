# -*- coding: utf-8 -*-
"""语音识别面板（2026-12-12 批C）· 设置页真点冒烟（随批入库）。

2026-12-12 批B：设置面板收成 hub + tab，本脚本改走 `__activatePanel(<旧id>)` 别名与 hub tab 断言。

背景：用户质疑「语音识别不能看起来内置」——仓库里没有 `sk-` 明文 Key，但
`asr._siliconflow_key()` 会在没配 ASR Key 时**运行时借用** `models.embedding.api_key`，
界面上又完全没有 ASR 设置面板，于是像是把 Key 封进了安装包。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入），
真点验证：
  1. 设置 → 常规 里有「语音识别」面板，旧版没有的入口现在存在，进面板零 JS 错误；
  2. 启用开关 / 引擎下拉 / Base URL / API Key / 模型都能落库（`voice.*`）；
  3. API Key 空 = 保持：未填时下发**不含** api_key，placeholder 显示「已配置」；
     填了才下发，下发后输入框清空、placeholder 变「已配置」；
  4. 候选链可加 / 上下移 / 删，下发 `voice.asr.model_chain` 与界面完全一致；
  5. 「复用 Embedding 的硅基密钥」取消勾选 → 下发 `reuse_embedding_key:false`；
  6. 「当前生效」读后端 asr_status：引擎 / Key 来源徽标 / 本月用量都渲染；
  7. 「检查配置」发 `asr_check` 并渲染 `asr_check_result`（ok 与 problems 两种）；
     关掉复用且没有自备 Key 时明确报「没有可用的 Key」；
  8. 手机端同一面板可用（可开关、可检查），全程零 JS 错误。

跑法（面板改动铁律：必须真点）：
    python tools/smoke_asr_panel.py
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

READ_CHAIN = """() => Array.from(document.querySelectorAll('#asr-chain-list .src-order-row'))
  .map((r) => r.dataset.model)"""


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


def saved_voices(page):
    out = []
    for m in page.evaluate("() => window.__sent"):
        if m["channel"] != "save":
            continue
        voice = (m["payload"] or {}).get("voice")
        if isinstance(voice, dict):
            out.append(voice)
    return out


def sent_types(page):
    return [m["type"] for m in page.evaluate("() => window.__sent") if m["channel"] == "ws"]


def open_panel(page, pid, wait=800):
    """进设置视图后走旧 id 别名归一到对应 hub 的 tab（批B：asr 不再是导航项）。"""
    page.click('button.nav-btn[data-panel="settings"]')
    page.wait_for_timeout(350)
    page.evaluate("(id) => window.__activatePanel(id)", pid)
    page.wait_for_timeout(wait)


SERVER = ensure_static_server(PORT)
time.sleep(1.2)

errors = []
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # ============ 桌面 ============
        print("[桌面] 设置 → 常规 → 语音识别")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_timeout(1300)
        page.evaluate(WRAP)
        open_panel(page, "asr")

        # ① 面板入口与初始状态（批B：入口 = 「声音」hub + asr tab）
        check("设置导航里有「声音」hub 入口",
              page.locator('#nav-list .nav-item[data-id="her_voice"]').count() == 1)
        check("hub 下有「语音识别」tab 可用",
              page.locator('.hub-tabs > button[data-tab="asr"]').count() == 1)
        check("tab 标题是「语音识别」",
              "语音识别" in page.locator('.hub-body > .section-title').inner_text())
        check("启用语音输入开关初始为开",
              page.locator('button[aria-label="启用语音输入"]').get_attribute("aria-checked") == "true")
        check("引擎下拉初值 auto",
              page.locator('select[aria-label="语音识别引擎"]').input_value() == "auto")
        chain0 = page.evaluate(READ_CHAIN)
        check("候选链来自配置（5 条，首条 SenseVoice）",
              len(chain0) == 5 and "SenseVoice" in chain0[0], str(chain0))

        # ② 当前生效：asr_status 渲染
        src = page.locator("#asr-key-source").inner_text().strip()
        check("Key 来源徽标渲染（复用 Embedding 文案，不是空白）",
              "复用" in src, src)
        monthly = page.locator("#asr-monthly").inner_text().strip()
        check("本月用量渲染（次数 + 秒）", "本月" in monthly and "次" in monthly, monthly)
        check("生效引擎渲染为硅基流动", "硅基" in page.locator("#asr-eff-engine").inner_text())

        # ③ 关掉复用 → 明确 nokey + 检查配置报问题
        page.evaluate("() => { window.__sent = []; }")
        page.click("#asr-reuse")
        page.wait_for_timeout(500)
        voices = saved_voices(page)
        check("取消「复用 Embedding」后下发 reuse_embedding_key=false",
              bool(voices) and voices[-1].get("asr", {}).get("reuse_embedding_key") is False,
              json.dumps(voices[-1] if voices else None))
        page.evaluate("() => { window.__sent = []; }")
        page.click("#asr-check")
        page.wait_for_timeout(700)
        check("「检查配置」真的发了 asr_check", "asr_check" in sent_types(page),
              str(sent_types(page)))
        result = page.locator("#asr-check-result").inner_text().strip()
        check("关掉复用且没自备 Key → 结果明确报「没有可用的 Key」",
              "没有可用的 Key" in result, result)
        check("结果区在报错时用了 err 样式",
              "err" in (page.locator("#asr-check-result").get_attribute("class") or ""))

        # ④ 填 Key → 下发；空 Key 时不回写
        page.evaluate("() => { window.__sent = []; }")
        key_input = page.locator('input[aria-label="语音识别 API Key"]')
        check("未填 Key 时 placeholder 提示「已配置」",
              "已配置" in (key_input.get_attribute("placeholder") or ""),
              key_input.get_attribute("placeholder"))
        page.fill('#asr-chain-input', "")  # 不提交，仅确保焦点不在 key 上
        key_input.fill("sk-smoke-asr-key-0001")
        key_input.dispatch_event("change")
        page.wait_for_timeout(500)
        voices = saved_voices(page)
        check("填了 Key 才下发 voice.asr.api_key",
              bool(voices) and voices[-1].get("asr", {}).get("api_key") == "sk-smoke-asr-key-0001",
              json.dumps(voices[-1] if voices else None))
        check("下发后输入框清空（界面不回显明文）",
              page.locator('input[aria-label="语音识别 API Key"]').input_value() == "")
        page.evaluate("() => { window.__sent = []; }")
        page.locator('input[aria-label="语音识别 Base URL"]').dispatch_event("change")
        page.wait_for_timeout(400)
        voices = saved_voices(page)
        check("空 Key 场景下再保存：payload 里不带 api_key（留空=保持原值）",
              bool(voices) and "api_key" not in voices[-1].get("asr", {}),
              json.dumps(voices[-1] if voices else None))

        # ⑤ 引擎 / Base URL / 模型
        page.evaluate("() => { window.__sent = []; }")
        page.select_option('select[aria-label="语音识别引擎"]', "siliconflow")
        page.wait_for_timeout(450)
        check("切引擎下发 voice.engine=siliconflow",
              saved_voices(page)[-1].get("engine") == "siliconflow", str(saved_voices(page)[-1:]))
        page.locator('input[aria-label="语音识别 Base URL"]').fill("https://asr.proxy.local/v1")
        page.locator('input[aria-label="语音识别 Base URL"]').dispatch_event("change")
        page.wait_for_timeout(450)
        check("Base URL 按用户填的下发（不被改写）",
              saved_voices(page)[-1].get("asr", {}).get("base_url") == "https://asr.proxy.local/v1",
              json.dumps(saved_voices(page)[-1].get("asr", {})))

        # ⑥ 候选链增删与换位
        page.evaluate("() => { window.__sent = []; }")
        page.fill('#asr-chain-input', "my-org/my-asr-v9")
        page.click("#asr-chain-add")
        page.wait_for_timeout(450)
        chain = page.evaluate(READ_CHAIN)
        check("添加后候选链末尾是新增模型", chain[-1] == "my-org/my-asr-v9", str(chain))
        check("添加后下发 model_chain 与界面一致",
              saved_voices(page)[-1].get("asr", {}).get("model_chain") == chain,
              json.dumps(saved_voices(page)[-1].get("asr", {}).get("model_chain")))
        page.click('#asr-chain-list [data-act="up:my-org/my-asr-v9"]')
        page.wait_for_timeout(450)
        chain2 = page.evaluate(READ_CHAIN)
        check("上移生效（新模型到倒数第二）",
              chain2[-2] == "my-org/my-asr-v9", str(chain2[-3:]))
        check("上移后下发顺序与界面一致",
              saved_voices(page)[-1].get("asr", {}).get("model_chain") == chain2)
        page.click('#asr-chain-list [data-act="down:my-org/my-asr-v9"]')
        page.wait_for_timeout(450)
        check("下移恢复原位置", page.evaluate(READ_CHAIN) == chain)
        page.click('#asr-chain-list [data-act="del:my-org/my-asr-v9"]')
        page.wait_for_timeout(450)
        chain3 = page.evaluate(READ_CHAIN)
        check("删除后回到 5 条", len(chain3) == 5 and "my-org/my-asr-v9" not in chain3, str(chain3))

        # ⑦ 超时 / 重试 + 启用开关
        page.evaluate("() => { window.__sent = []; }")
        page.fill("#asr-timeout", "45")
        page.locator("#asr-timeout").dispatch_event("change")
        page.wait_for_timeout(400)
        check("超时落库为数字 45",
              saved_voices(page)[-1].get("asr", {}).get("timeout_s") == 45,
              json.dumps(saved_voices(page)[-1].get("asr", {})))
        page.fill("#asr-retry", "1")
        page.locator("#asr-retry").dispatch_event("change")
        page.wait_for_timeout(400)
        check("重试次数落库为 1",
              saved_voices(page)[-1].get("asr", {}).get("max_retry") == 1)
        page.evaluate("() => { window.__sent = []; }")
        page.click('button[aria-label="启用语音输入"]')
        page.wait_for_timeout(450)
        check("关掉「启用语音输入」下发 voice.enabled=false",
              saved_voices(page)[-1].get("enabled") is False,
              json.dumps(saved_voices(page)[-1]))
        page.click('button[aria-label="启用语音输入"]')
        page.wait_for_timeout(400)

        # ⑧ 复选打开 + 有自备 Key → 检查配置通过
        page.evaluate("() => { window.__sent = []; }")
        page.click("#asr-reuse")
        page.wait_for_timeout(400)
        page.click("#asr-check")
        page.wait_for_timeout(700)
        check("有自备 Key 时检查通过的文案不是报错",
              "没有可用的 Key" not in page.locator("#asr-check-result").inner_text(),
              page.locator("#asr-check-result").inner_text())

        # ⑨ 离开再回来：配置从快照恢复（先切到别的 hub，再经别名回 asr tab）
        page.evaluate("() => window.__activatePanel('model')")
        page.wait_for_timeout(350)
        page.evaluate("(id) => window.__activatePanel(id)", "asr")
        page.wait_for_timeout(700)
        check("回来之后引擎仍是 siliconflow",
              page.locator('select[aria-label="语音识别引擎"]').input_value() == "siliconflow")
        check("回来之后 Base URL 仍是填的值",
              page.locator('input[aria-label="语音识别 Base URL"]').input_value()
              == "https://asr.proxy.local/v1")

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_asr_panel_desktop.png")
        check("桌面全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))

        # ============ 手机 ============
        print("\n[手机] 设置 → 语音识别")
        m = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1400)
        m.evaluate(WRAP)
        m.click("#hero-avatar")
        m.wait_for_timeout(350)
        m.click('.nav-drawer-item[data-route="settings"]')
        m.wait_for_timeout(600)
        m.evaluate("(id) => window.__activatePanel(id)", "asr")
        m.wait_for_timeout(900)
        check("手机：hub 下有「语音识别」tab",
              m.locator('.hub-tabs > button[data-tab="asr"]').count() == 1)
        check("手机：面板打开（有启用开关）",
              m.locator('button[aria-label="启用语音输入"]').count() == 1)
        check("手机：候选链行数与桌面一致", len(m.evaluate(READ_CHAIN)) == 5,
              str(m.evaluate(READ_CHAIN)))
        m.evaluate("() => { window.__sent = []; }")
        m.click('button[aria-label="启用语音输入"]')
        m.wait_for_timeout(500)
        check("手机：开关下发 voice.enabled=false",
              bool(saved_voices(m)) and saved_voices(m)[-1].get("enabled") is False)
        m.evaluate("() => { window.__sent = []; }")
        m.click("#asr-check")
        m.wait_for_timeout(800)
        check("手机：「检查配置」发 asr_check", "asr_check" in sent_types(m), str(sent_types(m)))
        m.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_asr_panel_phone.png")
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
