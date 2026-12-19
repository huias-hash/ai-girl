#!/usr/bin/env python3
"""手机竖屏大厅 6 卡视觉稿几何提取（godot-mobile 管线第 1 步）。

用法：
    python tools/extract_mobile_lobby_rects.py

1. Playwright + 本机 Edge headless 打开 tools/mobile_mockup_lobby.html（720×1280，离线）；
2. 执行 tools/mockup_rects.js（页内 window.MOCKUP_SELS）→ 矩形 JSON；
3. 自检：画板 720×1280 / 选择器全命中 / 六卡不重叠 / 卡片不越出画板；
4. 落盘 tools/mobile_lobby_rects.json，交 tools/rects_to_gd.py 生成手机 lobby_layout.gd。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MOCKUP = ROOT / "mobile_mockup_lobby.html"
OUT = ROOT / "mobile_lobby_rects.json"
EXTRACT_JS = ROOT / "mockup_rects.js"
TMPDIR = ROOT / "output" / "pw-tmp"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

TMPDIR.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(TMPDIR)
os.environ["TMP"] = str(TMPDIR)

CARD_KEYS = ["card_21", "card_cardbattle", "card_match3",
             "card_pachinko", "card_fishing", "card_dice"]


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
        page = browser.new_page(viewport={"width": 720, "height": 1280})
        errors = []
        page.on("console", lambda m: errors.append("console." + m.type + ": " + m.text)
                if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.goto(MOCKUP.as_uri())
        page.wait_for_selector(".artboard")

        rects = page.evaluate(EXTRACT_JS.read_text(encoding="utf-8"))
        page.wait_for_timeout(60)

        art = rects.get("_meta", {}).get("artboard", [])
        if art != [720.0, 1280.0]:
            failures.append(f"画板尺寸 {art} != [720, 1280]")
        for k, v in rects.items():
            if k != "_meta" and v is None:
                failures.append(f"选择器未命中: {k}")

        for k in CARD_KEYS:
            c = box(rects, k)
            if c and (c[0] < 0 or c[1] < 0 or c[2] > 720 or c[3] > 1280):
                failures.append(f"{k} 越出画板: {c}")

        for i, a in enumerate(CARD_KEYS):
            for b in CARD_KEYS[i + 1:]:
                ra, rb = box(rects, a), box(rects, b)
                if ra and rb:
                    ox = min(ra[2], rb[2]) - max(ra[0], rb[0])
                    oy = min(ra[3], rb[3]) - max(ra[1], rb[1])
                    if ox > 0 and oy > 0:
                        failures.append(f"卡重叠 {a}×{b}: x{ox:.0f}×y{oy:.0f}")

        if errors:
            failures.append("页面报错: " + " | ".join(errors))

        browser.close()

    OUT.write_text(json.dumps(rects, ensure_ascii=False, indent=1), encoding="utf-8")
    print("== 手机竖屏大厅提取自检 ==")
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
