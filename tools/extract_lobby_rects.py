#!/usr/bin/env python3
"""大厅 7 卡视觉稿几何提取（誊抄流程第 1 步；2026-12-13 新增第 7 卡「独自垂钓」）。

用法：
    python tools/extract_lobby_rects.py

做什么：
  1. Playwright + 本机 Edge headless 打开 tools/lobby_mockup.html（file://，离线）；
  2. 收集 console error / pageerror（有则失败——对应"宿主零 console error"惯例）；
  3. 执行 tools/mockup_rects.js（页内读 window.MOCKUP_SELS）→ 矩形 JSON；
  4. 自检：画板 1440×900 / 全部选择器命中 / 七卡互斥不重叠 / 卡 ⊂ felt /
     行对齐（4+3：行1 四列 x=68/400/732/1064，行2 三列居中 x=234/566/898，
     y=224/456，卡 308×208）；
  5. 落盘 tools/lobby_rects.json（交 tools/rects_to_gd.py 生成 lobby_layout.gd）。

环境处置：卡巴斯基拦 playwright mkdtemp，先把 TEMP/TMP 指到仓库内目录（mobile_ui_probe 同款）。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MOCKUP = ROOT / "lobby_mockup.html"
OUT = ROOT / "lobby_rects.json"
EXTRACT_JS = ROOT / "mockup_rects.js"
TMPDIR = ROOT / "output" / "pw-tmp"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

TMPDIR.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(TMPDIR)
os.environ["TMP"] = str(TMPDIR)

CARD_KEYS = ["card_21", "card_cardbattle", "card_match3", "card_pachinko",
             "card_fishing", "card_fishing_solo", "card_dice"]


def box(rects, key):
    v = rects.get(key)
    if v is None:
        return None
    return (v[0], v[1], v[0] + v[2], v[1] + v[3])


def main() -> int:
    from playwright.sync_api import sync_playwright

    failures = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=EDGE, headless=True,
            args=["--use-gl=angle", "--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("console", lambda m: errors.append("console." + m.type + ": " + m.text)
                if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.goto(MOCKUP.as_uri())
        page.wait_for_selector(".artboard")

        rects = page.evaluate(EXTRACT_JS.read_text(encoding="utf-8"))
        page.wait_for_timeout(60)

        art = rects.get("_meta", {}).get("artboard", [])
        if art != [1440.0, 900.0]:
            failures.append(f"画板尺寸 {art} != [1440, 900]")
        for k, v in rects.items():
            if k != "_meta" and v is None:
                failures.append(f"选择器未命中: {k}")

        felt = box(rects, "felt")
        for k in CARD_KEYS:
            c = box(rects, k)
            if c and felt and (c[0] < felt[0] - 1 or c[1] < felt[1] - 1
                               or c[2] > felt[2] + 1 or c[3] > felt[3] + 1):
                failures.append(f"{k} 越出 felt: {c}")

        # 六卡两两互斥
        for i, a in enumerate(CARD_KEYS):
            for b in CARD_KEYS[i + 1:]:
                ra, rb = box(rects, a), box(rects, b)
                if ra and rb:
                    ox = min(ra[2], rb[2]) - max(ra[0], rb[0])
                    oy = min(ra[3], rb[3]) - max(ra[1], rb[1])
                    if ox > 0 and oy > 0:
                        failures.append(f"卡重叠 {a}×{b}: x{ox:.0f}×y{oy:.0f}px")

        # 行对齐：行1 y=224 四列 x=68/400/732/1064；行2 y=456 三列居中 x=234/566/898；卡 308×208
        expected = {
            "card_21": [68, 224], "card_cardbattle": [400, 224], "card_match3": [732, 224],
            "card_pachinko": [1064, 224],
            "card_fishing": [234, 456], "card_fishing_solo": [566, 456],
            "card_dice": [898, 456],
        }
        for k, (ex, ey) in expected.items():
            v = rects.get(k)
            if v:
                if abs(v[0] - ex) > 1 or abs(v[1] - ey) > 1:
                    failures.append(f"{k} 位置 {v[:2]} 偏离栅格 ({ex},{ey})")
                if abs(v[2] - 308) > 1 or abs(v[3] - 208) > 1:
                    failures.append(f"{k} 尺寸 {v[2:]} 偏离 308×208")

        if errors:
            failures.append("页面报错: " + " | ".join(errors))

        browser.close()

    OUT.write_text(json.dumps(rects, ensure_ascii=False, indent=1), encoding="utf-8")

    print("== 大厅 7 卡提取自检 ==")
    if failures:
        for f in failures:
            print("  FAIL:", f)
        print(f"结果：{len(failures)} 项失败 → {OUT.name} 已写出（勿用于生成）")
        return 1
    print(f"  全部通过（{sum(1 for k in rects if k != '_meta')} 块）→ {OUT.name}")
    print(json.dumps(rects, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
