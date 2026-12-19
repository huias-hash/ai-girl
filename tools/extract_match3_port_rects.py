#!/usr/bin/env python3
"""G4 消除战斗竖屏视觉稿几何提取（誊抄流程第 1 步，godot-mobile 720×1280）。

用法：python tools/extract_match3_port_rects.py
Playwright + Edge headless 离线打开 match3_mockup_port.html → mockup_rects.js 收集矩形 →
自检画板 720×1280 / 选择器命中 / felt 内嵌 / 右界 ≤704 → 落盘 match3_rects_port.json。
TEMP/TMP 指到仓库内目录规避杀软拦系统 Temp。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MOCKUP = ROOT / "match3_mockup_port.html"
OUT = ROOT / "match3_rects_port.json"
EXTRACT_JS = ROOT / "mockup_rects.js"
TMPDIR = ROOT / "output" / "mobile_ui" / "tmp"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

TMPDIR.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(TMPDIR)
os.environ["TMP"] = str(TMPDIR)

SAFE_LEFT, SAFE_RIGHT = 16.0, 704.0

KEYS = ["topbar", "table", "felt", "idcard_her", "bubble_her", "board_her",
        "center_card", "board_me", "idcard_me", "combo", "controls", "chatline"]
FELT_INSIDE = ["board_her", "center_card",
               "board_me", "combo"]


def box(rects, key):
    v = rects.get(key)
    return None if v is None else (v[0], v[1], v[0] + v[2], v[1] + v[3])


def main() -> int:
    from playwright.sync_api import sync_playwright
    failures = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=EDGE, headless=True,
            args=["--use-gl=angle", "--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 720, "height": 1280})
        errors = []
        page.on("console", lambda m: errors.append("console." + m.type + ": " + m.text)
                if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.goto(MOCKUP.as_uri() + "?state=play")
        page.wait_for_selector(".artboard")
        rects = page.evaluate(EXTRACT_JS.read_text(encoding="utf-8"))
        page.wait_for_timeout(60)

        art = rects.get("_meta", {}).get("artboard", [])
        if art != [720.0, 1280.0]:
            failures.append(f"画板尺寸 {art} != [720, 1280]")
        for k in KEYS:
            if rects.get(k) is None:
                failures.append(f"选择器未命中: {k}")

        felt = box(rects, "felt")
        for k in FELT_INSIDE:
            c = box(rects, k)
            if c and felt and (c[0] < felt[0] - 1 or c[1] < felt[1] - 1
                               or c[2] > felt[2] + 1 or c[3] > felt[3] + 1):
                failures.append(f"{k} 越出 felt: {c}")
        for k in KEYS:
            if k in ("topbar", "chatline", "table"):
                continue
            c = box(rects, k)
            if c and (c[0] < SAFE_LEFT - 1 or c[2] > SAFE_RIGHT + 1):
                failures.append(f"{k} 越出安全区(16..704): {c}")
        if errors:
            failures.append("页面报错: " + " | ".join(errors))
        browser.close()

    OUT.write_text(json.dumps(rects, ensure_ascii=False, indent=1), encoding="utf-8")
    print("== G4 消除战斗竖屏稿提取自检 ==")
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
