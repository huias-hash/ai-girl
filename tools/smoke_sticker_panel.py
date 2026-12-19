# -*- coding: utf-8 -*-
"""批A表情包（2026-09-23）· 贴纸面板浏览器 mock 真点冒烟（随批入库）。

用途：主窗（index.html + mock-api 假后端）真点验证贴纸面板全链路——
btn-sticker 开弹层 / 面板 57 张可见可点（脚本经 __emitForTest 注入 57 张测试数据，
mock-api 零改动）/ 点选把 [表情:名字] 插到光标处、可连点混在文字中间发（2026-10-15
用户定案：表情要像正常聊天软件一样插在正文里，不再只能当图片堆在气泡头部）/
点面板外收起 / 发送方纯表情消息同款 sticker-only 观感 / 历史用户消息（占位符形态）
原位行内渲染 / 她的回复带贴纸图与"自发收藏"轻提示 / 右键"收进表情库"collect_sticker
闭环 / 纯表情消息 sticker-only 样式（mock 历史样例 id=58）/ 全程零 JS 运行时错误。
贴纸图片经 Playwright 路由拦截供图（BACKEND_BASE 指向 8765，预览环境无真后端）。

跑法（面板/前端改动铁律：必须真点）：
  1) 另开终端起静态服务：  cd electron/renderer && python -m http.server 8933 --bind 127.0.0.1
     （脚本检测 8933 不在监听时会自动代起，测完自动关）
  2) 本脚本：              python tools/smoke_sticker_panel.py   [可选端口参数，默认 8933]

依赖：pip install playwright && playwright install chromium（headless）。
"""
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8933"
BASE = f"http://127.0.0.1:{PORT}/index.html"
SHOT_DIR = r"C:\Users\user\AppData\Local\Temp"

PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


# 8x8 橙色最小 PNG（路由拦截 fulfill 用，替代 8765 的贴纸图）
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
    """8933 已有静态服务（按范式另开终端起）就复用；否则代起一个，返回进程句柄。"""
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


def wait_send_idle(page, timeout_ms=15000):
    """等一轮生成结束（btn-send 恢复可用），mock 一轮约 1~2s。"""
    page.wait_for_function("() => !document.getElementById('btn-send').disabled",
                           timeout=timeout_ms)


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
        page = browser.new_page(viewport={"width": 1100, "height": 900})
        errs = []
        page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
        page.on("console", lambda m: errs.append(f"console: {m.text}")
                if m.type == "error" else None)
        # 预览环境无真后端（8765）：贴纸图全部路由拦截供图
        png = tiny_png()
        page.route("**/images/stickers/**", lambda route: route.fulfill(
            status=200, content_type="image/png", body=png))
        page.add_init_script("try { localStorage.clear(); } catch (e) {}")

        page.goto(BASE)
        page.wait_for_selector("#chat-messages .message[data-id]", timeout=8000)
        time.sleep(0.4)
        # 记录出站 WS 类型（collect_sticker 闭环断言用）
        page.evaluate("""() => {
            window.__sentTypes = [];
            const orig = window.electronAPI.sendWS.bind(window.electronAPI);
            window.electronAPI.sendWS = (t, p) => {
                window.__sentTypes.push(t); orig(t, p);
            };
        }""")

        # ---- 1) 开弹层 + 注入 57 张 + 断言可见 ----
        page.click("#btn-sticker")
        page.wait_for_selector("#sticker-pop:not(.hidden) .sticker-holder", timeout=5000)
        injected = [{"id": i, "name": f"贴纸{i:02d}",
                     "url": "/images/stickers/demo-kaixin.png",
                     "file": "/images/stickers/demo-kaixin.png",
                     "description": f"示例语义{i}号"} for i in range(1, 58)]
        page.evaluate("(items) => window.electronAPI.__emitForTest("
                      "{ type: 'stickers', payload: { items } })", injected)
        time.sleep(0.2)
        n = page.evaluate("document.querySelectorAll('#sticker-pop .sticker-holder').length")
        check("面板 57 张贴纸可见", n == 57, f"实际 {n}")
        vis = page.evaluate("""() => {
            const imgs = [...document.querySelectorAll('#sticker-pop .sticker-item')];
            return imgs.length && imgs.every((i) => i.src && i.offsetWidth > 0);
        }""")
        check("57 张缩略图均渲染为可点 <img>（非隐藏）", bool(vis))

        # ---- 2) 真点第 1 张：插到光标处（不直接发出），可连点插多张、混在文字中间发 ----
        n_user_before = page.evaluate(
            "document.querySelectorAll('#chat-messages .message.user').length")
        page.click("#sticker-pop .sticker-holder:nth-child(2) .sticker-item")
        time.sleep(0.25)
        v = page.evaluate("document.getElementById('input').value")
        check("点选贴纸 → [表情:名字] 插进输入框（不再走待发图片链）",
              v == "[表情:贴纸01]", repr(v))
        check("不做待发送图片（不再堆成气泡头部大图）", page.evaluate(
            "document.getElementById('attach-preview').classList.contains('hidden')"))
        check("弹层保持打开（可连点插多张）", not page.evaluate(
            "document.getElementById('sticker-pop').classList.contains('hidden')"))
        n_user_after = page.evaluate(
            "document.querySelectorAll('#chat-messages .message.user').length")
        check("点选后不直接发出（等用户按发送）", n_user_after == n_user_before,
              f"before={n_user_before} after={n_user_after}")
        # 光标落在标记之后：接着打字 → 文字接在表情后；再点一张 → 标记按落点混排
        page.keyboard.type("可是有点")
        page.click("#sticker-pop .sticker-holder:nth-child(3) .sticker-item")
        page.keyboard.type("叹气")
        v2 = page.evaluate("document.getElementById('input').value")
        check("可连点插多张，标记按落点顺序混在文字中间",
              v2 == "[表情:贴纸01]可是有点[表情:贴纸02]叹气", repr(v2))
        page.click("#btn-send")
        page.wait_for_function("""() => {
            const users = [...document.querySelectorAll('#chat-messages .message.user')];
            const last = users[users.length - 1];
            if (!last) return false;
            const imgs = [...last.querySelectorAll('img.sticker-inline')];
            return imgs.length === 2 && imgs.every((i) => i.naturalWidth > 0)
                && last.textContent.includes('叹气');
        }""", timeout=8000)
        mixed = page.evaluate("""() => {
            const users = [...document.querySelectorAll('#chat-messages .message.user')];
            const bubble = users[users.length - 1].querySelector('.bubble');
            const seq = [...bubble.childNodes].map((n) => n.nodeType === 3
                ? 'text:' + n.textContent : n.nodeName.toLowerCase());
            return { seq,
                     order_ok: seq[0] === 'img' && String(seq[1]).startsWith('text:可是有点')
                         && seq[2] === 'img' && String(seq[3]).startsWith('text:叹气') };
        }""")
        check("发送后用户气泡：表情跟文字混排（图在图应在的位置，不堆头部独占）",
              bool(mixed["order_ok"]), str(mixed.get("seq")))
        wait_send_idle(page)

        # ---- 2b) 点面板外收起 + 纯表情消息（发送方同样 sticker-only 观感）----
        page.click("#btn-sticker")
        page.wait_for_selector("#sticker-pop:not(.hidden) .sticker-item", timeout=5000)
        page.click("#input")
        check("点面板外自动收起（不再是「选一张就关」）", page.evaluate(
            "document.getElementById('sticker-pop').classList.contains('hidden')"))
        page.click("#btn-sticker")
        page.wait_for_selector("#sticker-pop:not(.hidden) .sticker-item", timeout=5000)
        page.click("#sticker-pop .sticker-holder:nth-child(2) .sticker-item")
        time.sleep(0.25)
        page.click("#btn-send")
        page.wait_for_function("""() => {
            const users = [...document.querySelectorAll('#chat-messages .message.user')];
            const last = users[users.length - 1];
            return last && last.querySelector('.bubble.sticker-only img.sticker-inline');
        }""", timeout=8000)
        only = page.evaluate("""() => {
            const users = [...document.querySelectorAll('#chat-messages .message.user')];
            const b = users[users.length - 1].querySelector('.bubble');
            const img = b.querySelector('img.sticker-inline');
            return { cls: b.classList.contains('sticker-only'),
                     rendered: !!img && img.naturalWidth > 0,
                     bare: b.textContent.replace(/\\s+/g, '').match(/^\\d{1,2}:\\d{2}$/) !== null };
        }""")
        check("纯表情消息（发送方）：sticker-only 样式 + 图渲染 + 无多余文字",
              bool(only["cls"] and only["rendered"] and only["bare"]), str(only))
        wait_send_idle(page)

        # ---- 2c) 历史/重载路径：用户消息落库正文（占位符形态）同款行内渲染 ----
        hist = page.evaluate("""() => {
            const el = document.querySelector('#chat-messages .message[data-id="59"]');
            if (!el) return { found: false };
            const bubble = el.querySelector('.bubble');
            const seq = [...bubble.childNodes].map((n) => n.nodeType === 3
                ? 'text:' + n.textContent : n.nodeName.toLowerCase());
            return { found: true, imgs: bubble.querySelectorAll('img.sticker-inline').length,
                     seq };
        }""")
        check("历史用户消息里的行内表情原位渲染（重开窗同款路径）",
              bool(hist["found"] and hist["imgs"] == 2 and hist["seq"][1] == 'img'
                   and str(hist["seq"][2]).startswith('text:可是有点')),
              str(hist))

        # ---- 2d) live 单段 done 终渲回归（2026-10-16 报障）：她的回复没有空行（单段）
        # 时必须同样重渲——流式帧画的是原始 [表情:名字] 文本 + 80ms 节流，done 又取消
        # 挂起的 rAF；不重渲则气泡永久停在半成品（表情显示标记原文、尾部 chunk 缺字）。
        page.evaluate("""() => {
            handleChunk('单段测试前半句，先占住画面\\n[表情:测试情绪]\\n再敢乱喊笨');
            handleDone({full_text: '单段测试前半句，先占住画面\\n[[stk:/images/stickers/demo-kaixin.png]]\\n再敢乱喊笨蛋可栗，栗子没收，哼',
                        message_id: 910001, tokens: {total: 0}});
        }""")
        time.sleep(0.3)
        r = page.evaluate("""() => {
            const m = [...document.querySelectorAll('.message.assistant')].pop();
            const b = m.querySelector('.bubble');
            const img = b.querySelector('img.sticker-inline');
            return { n: m.querySelectorAll('.bubble').length,
                     imgs: m.querySelectorAll('img.sticker-inline').length,
                     rendered: !!img && img.naturalWidth > 0,
                     raw: b.textContent.includes('[表情:'),
                     tail: b.textContent.includes('蛋可栗，栗子没收，哼') };
        }""")
        check("单段 done 终渲：行内表情出图、标记原文不残留（不重渲的旧 bug 回归）",
              r["imgs"] == 1 and r["rendered"] and not r["raw"], str(r))
        check("单段 done 终渲：节流窗口内的尾部 chunk 不丢字",
              bool(r["tail"]), str(r))

        # ---- 3) 聊到 mock 的带贴纸轮（每 3 轮一次）：她的回复渲染贴纸 + 自发收藏轻提示 ----
        for text in ("测试一下啦", "再说点什么嘛", "再聊一句嘛", "最后一句啦"):
            page.fill("#input", text)
            page.click("#btn-send")
            wait_send_idle(page)
            got = page.evaluate("""() => {
                const msgs = [...document.querySelectorAll('#chat-messages .message.assistant')];
                const last = msgs[msgs.length - 1];
                return !!last && !!last.querySelector('img.sticker-inline, img.bubble-img');
            }""")
            if got:
                break
        her = page.evaluate("""() => {
            const msgs = [...document.querySelectorAll('#chat-messages .message.assistant')];
            const last = msgs[msgs.length - 1];
            const img = last && last.querySelector(
                'img.sticker-inline, img.bubble-img');
            return { cls: img && img.className,
                     sticker_src: !!img && img.src.includes('/images/stickers/'),
                     rendered: !!img && img.naturalWidth > 0
                     && img.style.display !== 'none' };
        }""")
        check("她的回复消息里贴纸图真实渲染（行内/兼容路径皆可）",
              bool(her["sticker_src"] and her["rendered"]), str(her))
        noted = page.evaluate("document.body.textContent.includes('收进了表情库')")
        check("她的自发收藏轻提示出现（D3a）", bool(noted))

        # ---- 4) collect_sticker 收藏闭环：右键她的消息 → 收进表情库 ----
        page.evaluate("""() => {
            const msgs = [...document.querySelectorAll('#chat-messages .message.assistant')];
            const b = msgs[msgs.length - 1].querySelector('.bubble');
            b.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
        }""")
        page.wait_for_selector("#ctx-menu:not(.hidden)", timeout=5000)
        has_item = page.evaluate(
            "[...document.querySelectorAll('#ctx-menu div, #ctx-menu button')]"
            ".some((el) => el.textContent.includes('收进表情库'))")
        check("右键菜单含「收进表情库」", bool(has_item))
        page.click("#ctx-menu >> text=收进表情库")
        time.sleep(0.3)
        note = page.evaluate("document.body.textContent.includes('已收进表情库')")
        sent = page.evaluate("window.__sentTypes.includes('collect_sticker')")
        check("收藏操作发出 collect_sticker（WS 出站记录）", bool(sent))
        check("「已收进表情库」系统条出现", bool(note))

        # ---- 5) 纯表情消息 sticker-only 样式（mock 历史 id=58 样例）----
        only = page.evaluate("""() => {
            const el = document.querySelector('#chat-messages .message[data-id="58"]');
            if (!el) return { found: false };
            const bubble = el.querySelector('.bubble');
            return { found: true, cls: bubble.classList.contains('sticker-only'),
                     img: !!bubble.querySelector('img.sticker-inline'),
                     text_only: bubble.textContent.replace(/\\s+/g, '')
                        .match(/^\\d{1,2}:\\d{2}$/) !== null };
        }""")
        check("纯表情历史消息（id=58）存在且渲染行内贴纸",
              bool(only["found"] and only["img"]), str(only))
        check("sticker-only 样式类生效（无文字、去气泡底框）",
              bool(only["found"] and only["cls"]), str(only))
        page.screenshot(path=SHOT_DIR + r"\aigirl_sticker_panel.png")

        # ---- 6) 全程零 JS 运行时错误 ----
        check("零 pageerror / console error", not errs, str(errs))

        browser.close()

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    run()
