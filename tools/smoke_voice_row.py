# -*- coding: utf-8 -*-
"""语音消息「保留原文 + 追加独立语音行」DOM 真点冒烟（2026-12-12 批D，随批入库）。

用户报障（截图）：她回了文字 + 表情包，语音合成完成后**文字气泡整个消失**，只剩一个
语音气泡，展开转写还带 `[[stk:/images/stickers/keli3_biekan.png]]`。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入），
真点验证新口径：
  1. 带 `[[stk:...]]` 的文字消息先上屏（表情小图在气泡里）；
  2. 点「转成语音」→ 语音作为**独立第二条消息**追加：文字气泡与表情图仍在，
     语音气泡在下面，转写是干净文本（无 `[[stk:` / `[表情:`）；
  3. 源文字气泡上的「转成语音」按钮被清掉（不会重复触发）；
  4. 语音气泡上失败 → 在该气泡内显示失败/重试，不新增第三条；点重试不重复追加；
  5. 刷新（F5）后历史里仍是「文字 + 语音」两条（mock 把新增行写进 sessionStorage）；
  6. 手机端同样表现，全程零 JS 运行时错误。

跑法（面板/聊天气泡改动铁律：必须真点）：
    python tools/smoke_voice_row.py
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

RAW = "哈哈[[stk:/images/stickers/demo-kaixin.png]]真的假的[表情:惊讶]"
TEXT_ID = 777
VOICE_ID = 901

TTS_STATUS = """() => window.electronAPI.__emitForTest({type: 'tts_status', payload: {
  enabled: false, voice_message_enabled: true, engine: 'local', engine_effective: 'local',
  volume: 0.8, speed_factor: 1.0, speed_supported: true }})"""

INJECT_TEXT = """(raw) => {
  window.electronAPI.__mockSetMessage(%d, raw);
  window.electronAPI.__emitForTest({type: 'chat_done', payload: {
    full_text: raw, message_id: %d, asset_ids: [], collected_sticker: null,
    thought: null, tokens: {total: 8}, scope: null }});
}""" % (TEXT_ID, TEXT_ID)

COUNT_ASSISTANT = """() => Array.from(document.querySelectorAll('#chat-messages .message.assistant[data-id]'))
  .map((m) => Number(m.dataset.id))"""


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


SERVER = ensure_static_server(PORT)
time.sleep(1.2)

errors = []
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        print("[桌面] 文字气泡保留 + 语音独立追加")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_timeout(1400)
        page.evaluate(TTS_STATUS)
        page.wait_for_timeout(150)

        # ① 文字 + 表情先上屏
        page.evaluate(INJECT_TEXT, RAW)
        page.wait_for_timeout(700)
        src = page.locator(f'#chat-messages .message.assistant[data-id="{TEXT_ID}"]')
        check("文字消息上屏（data-id=777）", src.count() == 1)
        check("表情小图渲染在气泡里（行内 sticker）",
              src.locator('img.sticker-inline').count() >= 1,
              str(src.inner_html()[:200]))
        check("文字气泡里能看到正文文字", "真的假的" in src.inner_text())
        check("文字气泡挂了「转成语音」按钮", src.locator('.tts-make-voice').count() == 1)

        # ② 点「转成语音」→ 追加独立语音消息
        page.evaluate("() => { window.__sent = []; }")
        src.locator('.tts-make-voice').first.click()
        page.wait_for_timeout(900)
        ids = page.evaluate(COUNT_ASSISTANT)
        check("追加了第二条 assistant 消息（语音行）",
              VOICE_ID in ids and TEXT_ID in ids, str(ids))
        check("总条数是 2（文字 + 语音，没有更多）",
              ids.count(TEXT_ID) == 1 and ids.count(VOICE_ID) == 1, str(ids))
        check("文字气泡仍在（content_type 没被翻成 voice）",
              page.locator(f'#chat-messages .message.assistant[data-id="{TEXT_ID}"] .bubble-tts-voice').count() == 0)
        check("文字气泡里的表情图仍在（用户原消息没被动）",
              page.locator(f'#chat-messages .message.assistant[data-id="{TEXT_ID}"] img.sticker-inline').count() >= 1)
        voice = page.locator(f'#chat-messages .message.assistant[data-id="{VOICE_ID}"] .bubble-tts-voice')
        check("第二条是语音气泡", voice.count() == 1)
        check("语音气泡在文字气泡后面（DOM 顺序）",
              page.evaluate("""() => {
                const all = Array.from(document.querySelectorAll('#chat-messages .message.assistant[data-id]'));
                return all.findIndex((m) => m.dataset.id === '%d')
                     > all.findIndex((m) => m.dataset.id === '%d');
              }""" % (VOICE_ID, TEXT_ID)))
        transcript = voice.locator(".tts-voice-transcript").inner_text()
        check("语音转写是干净文本（无 [[stk:）", "[[stk:" not in transcript, transcript)
        check("语音转写不含 [表情:", "[表情:" not in transcript, transcript)
        check("语音转写保留了可读文字", "真的假的" in transcript, transcript)
        check("源文字气泡上的「转成语音」按钮已清掉",
              src.locator('.tts-make-voice').count() == 0)

        # ③ 语音气泡失败 → 气泡内失败/重试，不新增第三条
        page.evaluate("""() => window.electronAPI.__emitForTest({type: 'tts_voice_failed',
          payload: {message_id: %d, source_message_id: %d, reason: 'error'}})"""
                      % (VOICE_ID, TEXT_ID))
        page.wait_for_timeout(500)
        ids2 = page.evaluate(COUNT_ASSISTANT)
        check("失败后条数不变（不新增气泡）",
              len(ids2) == len(ids) and ids2.count(VOICE_ID) == 1, f"{len(ids)}->{len(ids2)}")
        failed_btn = page.locator(f'#chat-messages .message[data-id="{VOICE_ID}"] .tts-voice-failed')
        check("失败态显示在语音气泡内部（而不是源文字气泡）", failed_btn.count() == 1)
        check("源文字气泡上没有出现失败按钮",
              src.locator('.tts-voice-failed').count() == 0)

        # ④ 语音气泡重试 → 只更新该气泡，不重复追加
        failed_btn.first.click()
        page.wait_for_timeout(900)
        ids3 = page.evaluate(COUNT_ASSISTANT)
        check("重试后仍只有两条（不重复追加）", ids3.count(TEXT_ID) == 1 and ids3.count(VOICE_ID) == 1, str(ids3))
        check("重试成功后回到可播放态",
              page.locator(f'#chat-messages .message[data-id="{VOICE_ID}"] .tts-voice-play').count() == 1)

        page.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_voice_row_desktop.png")

        # ⑤ 刷新（真 F5）后历史里仍是两条
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(1600)
        page.evaluate(TTS_STATUS)
        page.wait_for_timeout(400)
        ids4 = page.evaluate(COUNT_ASSISTANT)
        check("刷新后文字行还在", ids4.count(TEXT_ID) == 1, str(ids4[-6:]))
        check("刷新后语音行还在（不是又变回一条）", ids4.count(VOICE_ID) == 1, str(ids4[-6:]))
        check("刷新后文字行仍带表情图",
              page.locator(f'#chat-messages .message.assistant[data-id="{TEXT_ID}"] img.sticker-inline').count() >= 1)
        tr2 = page.locator(f'#chat-messages .message.assistant[data-id="{VOICE_ID}"] .tts-voice-transcript').inner_text()
        check("刷新后语音转写仍是干净文本", "[[stk:" not in tr2 and "真的假的" in tr2, tr2)
        check("桌面全程零 JS 运行时错误", not errors, "; ".join(errors[:3]))

        # ⑥ 手机端同表现
        print("\n[手机] 文字保留 + 语音独立追加")
        m = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1600)
        m.evaluate(TTS_STATUS)
        m.wait_for_timeout(150)
        m.evaluate(INJECT_TEXT, RAW)
        m.wait_for_timeout(700)
        msrc = m.locator(f'#chat-messages .message.assistant[data-id="{TEXT_ID}"]')
        check("手机：文字消息 + 表情上屏",
              msrc.count() == 1 and msrc.locator('img.sticker-inline').count() >= 1)
        # 手机端 `.tts-make-voice` 按设计隐藏（mobile.css: html[data-form="phone"] … display:none），
        # 手动入口只存在于桌面；手机走的是后端自动/指令触发 → 这里直接投递 tts_voice_ready 真包
        check("手机：桌面专有的「转成语音」按钮已隐藏",
              m.locator(f'#chat-messages .message[data-id="{TEXT_ID}"] .tts-make-voice').is_hidden())
        m.evaluate("""(args) => window.electronAPI.__emitForTest({type: 'tts_voice_ready', payload: {
          message_id: args[0], source_message_id: args[0], voice_message_id: args[1],
          text: args[2], timestamp: '2026-12-12 21:30:00', abs_url: '', url: '/audio/mock_her_voice.wav',
          duration_ms: 3200, engine: 'local', cached: false}})""",
                   [TEXT_ID, VOICE_ID, "哈哈真的假的"])
        m.wait_for_timeout(600)
        mids = m.evaluate(COUNT_ASSISTANT)
        check("手机：语音作为第二条追加（文字没消失）",
              mids.count(TEXT_ID) == 1 and mids.count(VOICE_ID) == 1, str(mids))
        check("手机：文字气泡表情仍在",
              m.locator(f'#chat-messages .message.assistant[data-id="{TEXT_ID}"] img.sticker-inline').count() >= 1)
        mtr = m.locator(f'#chat-messages .message.assistant[data-id="{VOICE_ID}"] .tts-voice-transcript').inner_text()
        check("手机：转写干净", "[[stk:" not in mtr, mtr)
        m.screenshot(path=r"C:\Users\user\AppData\Local\Temp\smoke_voice_row_phone.png")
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
