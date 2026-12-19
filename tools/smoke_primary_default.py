# -*- coding: utf-8 -*-
"""主色默认切蜜桃（2026-09-23 用户定案）· 浏览器 mock 真点冒烟（随批入库）。

用途：主窗（index.html + mock-api 假后端）验证主色默认值对调——
全新 localStorage 下默认 --primary=#E8746A（蜜桃）且不落 data-primary 属性 /
外观面板单选默认选中蜜桃 / 真点切栗色 → data-primary="chestnut" + #8A4A2E /
真点切回蜜桃 → 属性移除 + 回蜜桃 / localStorage 双向记忆 / 无 JS 运行时错误。

跑法（面板/前端改动铁律：必须真点）：
  1) 另开终端起静态服务：  cd electron/renderer && python -m http.server 8933 --bind 127.0.0.1
  2) 本脚本：              python tools/smoke_primary_default.py   [可选端口参数，默认 8933]

依赖：pip install playwright && playwright install chromium（headless）。
"""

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


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 900})
        errs = []
        page.on("console", lambda m: errs.append(m.text)
                if "Uncaught" in m.text or m.type == "error" else None)
        # 全新用户视角：清空 localStorage，验证真正的"默认值"
        page.add_init_script("try { localStorage.clear(); } catch (e) {}")

        page.goto(BASE)
        page.wait_for_selector("#chat-messages .message[data-id]", timeout=8000)
        time.sleep(0.4)

        def computed_primary():
            return page.evaluate(
                "getComputedStyle(document.documentElement)"
                ".getPropertyValue('--primary').trim()")

        # 1) 全新默认 = 蜜桃，且不落属性
        check("默认 --primary = #E8746A（蜜桃）", computed_primary() == "#E8746A",
              computed_primary())
        check("默认不落 data-primary 属性", not page.evaluate(
            "document.documentElement.hasAttribute('data-primary')"))

        # 2) 打开外观面板：单选默认选中蜜桃（输入框为自定义样式视觉隐藏，点外层选项卡片）
        page.evaluate("openSettingsPanel('appearance')")
        page.wait_for_selector('label.theme-option:has(input[name="primary"])', timeout=8000)
        time.sleep(0.3)
        checked = page.evaluate(
            "document.querySelector('input[name=\"primary\"]:checked')?.value")
        check("面板单选默认选中 peach", checked == "peach", repr(checked))

        # 3) 真点"栗色"选项卡片：属性落地 + 色板生效 + localStorage 记忆
        page.click('label.theme-option:has(input[name="primary"][value="chestnut"])')
        time.sleep(0.3)
        check("切栗色后 data-primary=chestnut", page.evaluate(
            "document.documentElement.dataset.primary") == "chestnut")
        check("切栗色后 --primary = #8A4A2E", computed_primary() == "#8A4A2E",
              computed_primary())
        check("localStorage 记住 chestnut", page.evaluate(
            "localStorage.getItem('primary')") == "chestnut")

        # 4) 真点"蜜桃"选项卡片：属性移除 + 回到 root 蜜桃
        page.click('label.theme-option:has(input[name="primary"][value="peach"])')
        time.sleep(0.3)
        check("切回蜜桃后属性移除", not page.evaluate(
            "document.documentElement.hasAttribute('data-primary')"))
        check("切回蜜桃后 --primary = #E8746A", computed_primary() == "#E8746A",
              computed_primary())
        page.screenshot(path=SHOT_DIR + r"\aigirl_primary_peach_default.png")

        # 5) 存量用户兼容：预先存 chestnut 的旧用户重开页面仍栗色
        page2 = browser.new_page(viewport={"width": 1100, "height": 900})
        page2.add_init_script("try { localStorage.setItem('primary', 'chestnut');"
                              " } catch (e) {}")
        page2.goto(BASE)
        page2.wait_for_selector("#chat-messages .message[data-id]", timeout=8000)
        time.sleep(0.4)
        v2 = page2.evaluate(
            "getComputedStyle(document.documentElement)"
            ".getPropertyValue('--primary').trim()")
        check("存量 chestnut 用户重开仍栗色", v2 == "#8A4A2E", v2)
        page2.close()

        # 6) 无 JS 运行时错误
        check("无 JS 运行时错误", not errs, str(errs))

        browser.close()

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    run()
