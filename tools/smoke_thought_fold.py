# -*- coding: utf-8 -*-
"""批2 思维链折叠展示 · 浏览器 mock 真点冒烟（2026-09-22 批随批入库）。

用途：主窗（index.html + mock-api 假后端）验证她的消息 thought 折叠交互——
默认收起 ▸ / 点击展开 ▾ 全文 / 再点收起 / 长文本 200px 滚动不撑破布局 /
上拉历史后旧消息同款折叠 / 发消息 chat_done 实时折叠 / 游戏消息不渲染 /
protocol 校验零漂移。

跑法（面板/前端改动铁律：必须真点）：
  1) 另开终端起静态服务：  cd electron/renderer && python -m http.server 8931 --bind 127.0.0.1
  2) 本脚本：              python tools/smoke_thought_fold.py   [可选端口参数，默认 8931]

依赖：pip install playwright && playwright install chromium（headless）。
"""

import sys
import time
from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8931"
BASE = f"http://127.0.0.1:{PORT}/index.html"
SHOT_DIR = r"C:\Users\user\AppData\Local\Temp"   # 截图落系统临时目录，便于人工复核

PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 900})
        warnings = []
        page.on("console", lambda m: warnings.append(m.text)
                if "[protocol]" in m.text or m.type == "error" else None)

        page.goto(BASE)
        page.wait_for_selector(".thought-fold", timeout=8000)
        page.wait_for_selector("#chat-messages .message[data-id]", timeout=8000)
        time.sleep(0.4)

        # 1) 初始页（mock ids 51..80，其中 id=78 assistant 带长 thought）
        n_folds = page.locator(".thought-fold").count()
        check("初始页出现 1 条折叠行（id=78）", n_folds == 1, f"count={n_folds}")
        fold78 = page.locator('[data-id="78"] .thought-fold')
        check("折叠行文案=她心里在想 ▸", fold78.text_content().strip() == "她心里在想 ▸",
              repr(fold78.text_content()))
        check("默认收起（body hidden）", page.evaluate(
            "document.querySelector('[data-id=\"78\"] .thought-body').hidden"))
        check("用户消息无折叠行", page.locator('[data-id="51"] .thought-fold').count() == 0)

        # 2) 点击展开
        fold78.click()
        time.sleep(0.2)
        check("点击后展开（body 可见）", not page.evaluate(
            "document.querySelector('[data-id=\"78\"] .thought-body').hidden"))
        check("展开后箭头 ▾", fold78.text_content().strip() == "她心里在想 ▾",
              repr(fold78.text_content()))
        txt = page.locator('[data-id="78"] .thought-body').text_content()
        check("展开显示 thought 全文", "火锅" in txt and "先不戳穿他" in txt, repr(txt[:40]))

        # 3) 长文本：200px 上限滚动，不撑破布局
        metrics = page.evaluate("""() => {
            const b = document.querySelector('[data-id="78"] .thought-body');
            const msg = document.querySelector('[data-id="78"]');
            const cont = document.getElementById('chat-container');
            return { sh: b.scrollHeight, ch: b.clientHeight,
                     msgW: msg.getBoundingClientRect().width,
                     contW: cont.getBoundingClientRect().width };
        }""")
        check("长文本触底滚动（scrollHeight>clientHeight）",
              metrics["sh"] > metrics["ch"], str(metrics))
        check("展开区高度 ≈200px 上限（含内边距）", 180 <= metrics["ch"] <= 240,
              f"clientHeight={metrics['ch']}")
        check("消息宽度未超出容器", metrics["msgW"] <= metrics["contW"],
              str(metrics))
        page.screenshot(path=SHOT_DIR + r"\aigirl_thought_expanded.png")

        # 4) 再点收起
        fold78.click()
        time.sleep(0.2)
        check("再点收起（body hidden）", page.evaluate(
            "document.querySelector('[data-id=\"78\"] .thought-body').hidden"))
        check("收起后箭头 ▸", fold78.text_content().strip() == "她心里在想 ▸")
        page.screenshot(path=SHOT_DIR + r"\aigirl_thought_collapsed.png")

        # 5) 上拉加载更早历史：滚两次到顶 → ids 21..50、1..20 → id=2 短折叠出现
        for _ in range(2):
            page.evaluate("document.getElementById('chat-container').scrollTop = 0")
            time.sleep(0.9)
        fold2 = page.locator('[data-id="2"] .thought-fold')
        check("上拉历史后 id=2 出现折叠行", fold2.count() == 1, f"count={fold2.count()}")
        if fold2.count():
            fold2.click()
            time.sleep(0.2)
            t2 = page.locator('[data-id="2"] .thought-body').text_content()
            check("历史消息展开全文（蓝色记忆）", "蓝色" in t2, repr(t2))

        # 6) 发一条消息：mock chat_done 带 thought → 新气泡出现折叠行
        page.fill("#input", "在忙吗？陪我聊两句")
        page.click("#btn-send")
        page.wait_for_selector("#btn-send:not([disabled])", timeout=8000)
        time.sleep(0.3)
        n_folds2 = page.locator(".thought-fold").count()
        check("发送后新回复带折叠行", n_folds2 == 2 + (1 if fold2.count() else 0),
              f"count={n_folds2}")
        new_fold = page.locator(".message.assistant .thought-fold").last
        new_fold.click()
        time.sleep(0.2)
        new_body = page.locator(".message.assistant .thought-body").last.text_content()
        check("实时回复展开=她的心里话",
              "说话轻一点" in new_body, repr(new_body))
        page.screenshot(path=SHOT_DIR + r"\aigirl_thought_live_reply.png")

        # 7) 游戏消息隔离：mock id=45 是 game_session 消息，主聊天不渲染 → 无折叠
        check("游戏消息（id=45）未渲染进主聊天",
              page.locator('[data-id="45"]').count() == 0)
        check("页面无任何游戏消息折叠（游戏内容零出现）",
              page.locator("text=21点对局记录").count() == 0)

        # 8) 协议校验零漂移（mock emit 两侧 guard）
        proto = [w for w in warnings if "[protocol]" in w]
        check("protocol 校验零警告", not proto, str(proto))
        errs = [w for w in warnings if "Uncaught" in w or "ReferenceError" in w]
        check("无 JS 运行时错误", not errs, str(errs))

        browser.close()

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    run()
