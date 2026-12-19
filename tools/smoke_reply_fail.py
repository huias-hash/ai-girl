# -*- coding: utf-8 -*-
"""「回复失败 · 点击重试」内联状态（2026-12-12 批）· 桌面 + 手机真点冒烟（随批入库）。

背景（用户原话）：「现在的重试是上面报错横幅的重试；横幅没了就没法重试，只能重新
发一条新消息。」本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、
零真配置写入）真点验证：

  1. 400 失败后，**触发这一轮的用户消息**气泡下出现「回复失败 · 点击重试」；
  2. 把横幅从 DOM 上摘掉（模拟 connected 后 hideBanner）→ 红字仍在，入口不丢；
  3. 点红字 → 下发 chat{resend_message_id: 原消息 id}（复用原文，不新增消息），
     状态当场消失；收到成功 chat_done 后不残留、用户气泡数量不变；
  4. 重载/切会话：messages 应答里最后一条 user 带 pending_reply → 状态自动恢复，可直接重试；
  5. 助手消息右键菜单有「重新生成回复」→ 点击走它前一条 user 的 resend_message_id；
     用户消息右键仍是「重新发送」（两套叫法不混用）；
  6. 手机（data-form=phone）长按菜单同款两项，底部 sheet 形态；
  7. 全程零 JS 运行时错误。

跑法（面板改动铁律：必须真点）：
    python tools/smoke_reply_fail.py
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
PASS, FAIL = 0, []

REPLY_FAIL_TEXT = "回复失败 · 点击重试"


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


WRAP_SEND = """() => {
  window.__sent = [];
  const api = window.electronAPI;
  const orig = api.sendWS.bind(api);
  api.sendWS = (type, payload) => {
    window.__sent.push({ type, payload });
    // chat 由测试自己驱动（要模拟 400 而不是 mock 的自动成功回复）
    if (type === 'chat') return true;
    return orig(type, payload);
  };
  // 纯文本发送走 sendChat IPC（mock 里直接触发 fakeChat 自动成功）——一并拦掉，
  // 否则 mock 的 chat_done 会在测试中途把红字清掉（首版踩过）
  api.sendChat = (message, images) => {
    window.__sent.push({ type: 'chat', payload: { message, images: images || [] } });
    return true;
  };
}"""

EMIT = """(m) => window.electronAPI.__emitForTest(m)"""

BANNER_OFF = """() => document.getElementById('banner').classList.add('hidden')"""


def sent_of(page, kind):
    return [m for m in page.evaluate("() => window.__sent") if m["type"] == kind]


SERVER = ensure_static_server(PORT)
time.sleep(1.2)
errors = []
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # ============ 桌面 ============
        print("\n[桌面] 400 → 红字 → 关横幅仍在 → 点重试")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{ROOT}/index.html", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        page.evaluate(WRAP_SEND)

        page.fill("#input", "在吗")
        page.press("#input", "Enter")
        page.wait_for_timeout(200)
        # 后端：ack 落库 → 400 失败（error + 同形 chat_done{error}，与 chat_pipeline 一致）
        page.evaluate(EMIT, {"type": "chat_ack", "payload": {"user_message_id": 501}})
        page.evaluate(EMIT, {"type": "error", "payload": {
            "code": "model_call_failed",
            "message": 'HTTP 400: {"error":{"message":"The provider rejected this request."}}'}})
        page.evaluate(EMIT, {"type": "chat_done", "payload": {
            "full_text": "", "error": "model_call_failed"}})
        page.wait_for_timeout(300)

        mark = page.locator('.message.user[data-id="501"] .reply-fail')
        check("失败后用户消息下出现内联状态", mark.count() == 1, f"count={mark.count()}")
        txt = mark.first.inner_text() if mark.count() else ""
        check(f"文案统一为「{REPLY_FAIL_TEXT}」", txt.strip() == REPLY_FAIL_TEXT, repr(txt))

        page.evaluate(BANNER_OFF)
        check("横幅摘掉后红字仍在（入口不随横幅消失）",
              page.locator('.message.user[data-id="501"] .reply-fail').first.is_visible())

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_reply_fail_desktop.png")

        page.wait_for_timeout(400)   # 等 fade-in 动画收尾（Playwright 要求元素 stable）
        try:
            page.locator('.message.user[data-id="501"] .reply-fail-btn').first.click(timeout=10000)
        except Exception:
            print("  [diag]", page.evaluate("""() => {
              const btn = document.querySelector('.reply-fail-btn');
              if (!btn) return 'no btn';
              const r = btn.getBoundingClientRect();
              const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
              const cs = getComputedStyle(btn);
              return JSON.stringify({rect: [r.x, r.y, r.width, r.height],
                top: top ? (top.className || '') + '/' + top.tagName : null,
                pe: cs.pointerEvents, vis: cs.visibility, disp: cs.display,
                scroll: document.getElementById('chat-container').scrollTop});
            }"""))
            raise
        page.wait_for_timeout(200)
        sends = sent_of(page, "chat")
        check("点重试 → resend_message_id 指向原消息（不新增消息）",
              bool(sends) and sends[-1]["payload"].get("resend_message_id") == 501,
              str(sends[-1] if sends else None))
        check("点击即收红字", page.locator('.reply-fail').count() == 0)
        user_before = page.locator(".message.user").count()

        page.evaluate(EMIT, {"type": "chat_ack", "payload": {"user_message_id": 501}})
        page.evaluate(EMIT, {"type": "chat_chunk", "payload": {"text": "在的呀"}})
        page.evaluate(EMIT, {"type": "chat_done", "payload": {
            "full_text": "在的呀", "message_id": 601, "tokens": {"total": 12}}})
        page.wait_for_timeout(300)
        check("成功收到回复后无残留红字", page.locator(".reply-fail").count() == 0)
        check("用户气泡数量不变（没有多出一条重复消息）",
              page.locator(".message.user").count() == user_before)
        check("助手回复已上屏", page.locator('.message.assistant[data-id="601"]').count() == 1)

        print("\n[桌面] 右键菜单：用户=重新发送 / 助手=重新生成回复")
        page.click('.message.user[data-id="501"]', button="right")
        page.wait_for_timeout(200)
        menu = page.locator("#ctx-menu")
        check("用户消息菜单含「重新发送」",
              menu.is_visible() and menu.locator('[role="menuitem"]', has_text="重新发送").count() == 1)
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)
        page.click('.message.assistant[data-id="601"]', button="right")
        page.wait_for_timeout(200)
        regen = page.locator('#ctx-menu [role="menuitem"]', has_text="重新生成回复")
        check("助手消息菜单含「重新生成回复」", menu.is_visible() and regen.count() == 1,
              f"count={regen.count()}")
        if regen.count():
            page.evaluate("() => { window.__sent = []; }")
            regen.first.click()
            page.wait_for_timeout(200)
            sends = sent_of(page, "chat")
            check("点「重新生成回复」→ 走它前一条 user 的 resend_message_id",
                  bool(sends) and sends[-1]["payload"].get("resend_message_id") == 501,
                  str(sends[-1] if sends else None))
        check("两种叫法不混用（菜单里没有第三种文案）",
              page.locator('#ctx-menu [role="menuitem"]', has_text="重试").count() == 0)

        print("\n[桌面] 刷新/切会话：pending_reply 恢复状态")
        page2 = browser.new_page(viewport={"width": 1280, "height": 900})
        page2.on("pageerror", lambda e: errors.append(str(e)))
        page2.goto(f"{ROOT}/index.html", wait_until="domcontentloaded")
        page2.wait_for_timeout(1200)
        page2.evaluate(WRAP_SEND)
        page2.evaluate(EMIT, {"type": "messages", "payload": {"has_more": False, "messages": [
            {"id": 900001, "role": "user", "content": "这条上次没回成",
             "timestamp": "2026-12-12 03:00:00", "pending_reply": True},
        ]}})
        page2.wait_for_timeout(400)
        restored = page2.locator('.message.user[data-id="900001"] .reply-fail')
        check("重载后按 pending_reply 自动恢复红字", restored.count() == 1, f"count={restored.count()}")
        page2.click('.message.user[data-id="900001"] .reply-fail-btn')
        page2.wait_for_timeout(200)
        sends = sent_of(page2, "chat")
        check("恢复后可直接重试（同一 id）",
              bool(sends) and sends[-1]["payload"].get("resend_message_id") == 900001,
              str(sends[-1] if sends else None))

        # ============ 桌面：断线 / 后端崩溃（不只有 400） ============
        print("\n[桌面] 断线重连 / 后端崩溃也要挂红字")
        page3 = browser.new_page(viewport={"width": 1280, "height": 900})
        page3.on("pageerror", lambda e: errors.append(str(e)))
        page3.goto(f"{ROOT}/index.html", wait_until="domcontentloaded")
        page3.wait_for_timeout(1200)
        page3.evaluate(WRAP_SEND)
        page3.fill("#input", "崩溃试试")
        page3.press("#input", "Enter")
        page3.wait_for_timeout(150)
        page3.evaluate(EMIT, {"type": "chat_ack", "payload": {"user_message_id": 801}})
        page3.evaluate("(c) => window.electronAPI.__emitCrashForTest(c)", 3)
        page3.wait_for_timeout(250)
        check("后端崩溃（生成中）→ 立刻挂红字",
              page3.locator('.message.user[data-id="801"] .reply-fail').count() == 1)

        page3.evaluate("() => { window.electronAPI.__emitCrashForTest(0); }")  # 复位计数不影响断言
        page3.evaluate("(s) => window.electronAPI.__emitStatusForTest(s)", "connected")
        page3.wait_for_timeout(250)
        check("断线重连收尾（resetStreaming）后红字仍在",
              page3.locator('.message.user[data-id="801"] .reply-fail').count() == 1)

        # ============ 手机 ============
        print("\n[手机] 长按菜单（底部 sheet）+ pending_reply 恢复")
        m = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        m.on("pageerror", lambda e: errors.append(str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1400)
        m.evaluate(WRAP_SEND)
        m.evaluate(EMIT, {"type": "messages", "payload": {"has_more": False, "messages": [
            {"id": 900101, "role": "user", "content": "手机这边也没回成",
             "timestamp": "2026-12-12 03:00:00", "pending_reply": True},
            {"id": 900102, "role": "assistant", "content": "这条是她的旧回复",
             "timestamp": "2026-12-12 03:00:05"},
        ]}})
        m.wait_for_timeout(400)
        check("手机：pending_reply 恢复红字（user 消息）",
              m.locator('.message.user[data-id="900101"] .reply-fail').count() == 1)
        m.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_reply_fail_phone.png")

        # 长按用户消息 → sheet 有「重新发送」
        box = m.locator('.message.user[data-id="900101"]').bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        m.dispatch_event('.message.user[data-id="900101"]', "pointerdown",
                         {"pointerType": "touch", "clientX": cx, "clientY": cy,
                          "isPrimary": True, "bubbles": True})
        m.wait_for_timeout(700)
        menu = m.locator("#ctx-menu")
        check("手机长按弹出菜单", menu.is_visible())
        check("手机用户消息菜单含「重新发送」",
              menu.locator('[role="menuitem"]', has_text="重新发送").count() == 1)
        m.evaluate("() => { window.__sent = []; }")
        if menu.locator('[role="menuitem"]', has_text="重新发送").count():
            menu.locator('[role="menuitem"]', has_text="重新发送").first.click()
            m.wait_for_timeout(200)
            sends = sent_of(m, "chat")
            check("手机点「重新发送」→ resend_message_id 正确",
                  bool(sends) and sends[-1]["payload"].get("resend_message_id") == 900101,
                  str(sends[-1] if sends else None))

        m.evaluate(EMIT, {"type": "chat_done", "payload": {
            "full_text": "手机这边也在", "message_id": 900103, "tokens": {"total": 8}}})
        m.wait_for_timeout(300)

        # 长按助手消息 → sheet 有「重新生成回复」
        m.dispatch_event('.message.assistant[data-id="900102"]', "pointerdown",
                         {"pointerType": "touch", "clientX": 100, "clientY": 300,
                          "isPrimary": True, "bubbles": True})
        m.wait_for_timeout(700)
        check("手机助手消息菜单含「重新生成回复」",
              m.locator('#ctx-menu [role="menuitem"]', has_text="重新生成回复").count() == 1)
        m.evaluate("() => { window.__sent = []; }")
        if m.locator('#ctx-menu [role="menuitem"]', has_text="重新生成回复").count():
            m.locator('#ctx-menu [role="menuitem"]', has_text="重新生成回复").first.click()
            m.wait_for_timeout(200)
            sends = sent_of(m, "chat")
            check("手机点「重新生成回复」→ 走前一条 user 的 id",
                  bool(sends) and sends[-1]["payload"].get("resend_message_id") == 900101,
                  str(sends[-1] if sends else None))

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
