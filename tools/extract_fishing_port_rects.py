#!/usr/bin/env python3
"""G6 钓鱼对决竖屏视觉稿几何提取（誊抄流程第 1 步，godot-mobile 720×1280）。

用法：
    python tools/extract_fishing_port_rects.py

做什么：
  1. Playwright + 本机 Edge headless 打开 tools/fishing_mockup_port.html（file://，离线）；
  2. 收集 console error / pageerror（有则失败——对应"宿主零 console error"惯例）；
  3. 执行 tools/mockup_rects.js（页内读 window.MOCKUP_SELS）→ 矩形 JSON；
  4. 自检：画板 720×1280 / 选择器全部命中 / 块不越出 felt / 右界 ≤704 安全区；
  5. 落盘 tools/fishing_rects_port.json（交 tools/rects_to_gd.py 生成 fishing_layout.gd）。

环境处置：TEMP/TMP 指到仓库内目录（杀软拦系统 Temp 写库）。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MOCKUP = ROOT / "fishing_mockup_port.html"
OUT = ROOT / "fishing_rects_port.json"
EXTRACT_JS = ROOT / "mockup_rects.js"
TMPDIR = ROOT / "output" / "mobile_ui" / "tmp"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

TMPDIR.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(TMPDIR)
os.environ["TMP"] = str(TMPDIR)

SAFE_LEFT = 16.0
SAFE_RIGHT = 704.0   # 720 - 16

KEYS = [
    "topbar", "table", "felt", "idcard_her", "bubble_her", "phasepill", "water",
    "bigtext", "fishcard", "scorebars", "wish_slot", "idcard_me", "controls",
    "zones", "zone_a", "zone_b", "zone_c", "tension_bar", "hold_pad",
    "btn_reel_in", "btn_reel_out", "bet_row",
    "settled_overlay", "chatline", "float_bob", "fishshadow", "burst",
]

# 必须 ⊂ felt 的桌面块（顶栏/聊天条/操作区不在 felt 内，不做此校验）
FELT_INSIDE = ["water", "scorebars", "wish_slot", "idcard_me", "fishcard"]

# controls 子件：JSON 落 controls 本地坐标（与 Godot place_in 语义一致）
CONTROL_LOCAL = ["zones", "zone_a", "zone_b", "zone_c", "tension_bar", "hold_pad",
    "btn_reel_in", "btn_reel_out", "bet_row"]
# water 子件：JSON 落 water 本地坐标（与 Godot rect_in 语义一致）
WATER_LOCAL = ["float_bob", "fishshadow", "burst"]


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
        for k in KEYS:
            if rects.get(k) is None:
                failures.append(f"选择器未命中: {k}")

        felt = box(rects, "felt")
        for k in FELT_INSIDE:
            c = box(rects, k)
            if c and felt and (c[0] < felt[0] - 1 or c[1] < felt[1] - 1
                               or c[2] > felt[2] + 1 or c[3] > felt[3] + 1):
                failures.append(f"{k} 越出 felt: {c}")

        # 安全区：内容块左 ≥16、右 ≤704（顶栏/聊天条/桌板为满宽，豁免）
        for k in KEYS:
            if k in ("topbar", "chatline", "table"):
                continue
            c = box(rects, k)
            if c and (c[0] < SAFE_LEFT - 1 or c[2] > SAFE_RIGHT + 1):
                failures.append(f"{k} 越出安全区(16..704): {c}")

        if errors:
            failures.append("页面报错: " + " | ".join(errors))

        # controls 子件换算到本地坐标（JSON 与 place_in 语义一致）
        ctrl = box(rects, "controls")
        if ctrl:
            for k in CONTROL_LOCAL:
                v = rects.get(k)
                if v:
                    v[0] = round(v[0] - ctrl[0], 1)
                    v[1] = round(v[1] - ctrl[1], 1)
        # water 子件换算到本地坐标（JSON 与 rect_in 语义一致）
        wt = box(rects, "water")
        if wt:
            for k in WATER_LOCAL:
                v = rects.get(k)
                if v:
                    v[0] = round(v[0] - wt[0], 1)
                    v[1] = round(v[1] - wt[1], 1)

        browser.close()

    OUT.write_text(json.dumps(rects, ensure_ascii=False, indent=1), encoding="utf-8")

    print("== G6 钓鱼对决竖屏稿提取自检 ==")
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
