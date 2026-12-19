# -*- coding: utf-8 -*-
"""骰子桌输入双路（触摸 / 鼠标）合成事件探针 wrapper。

不依赖后端、不依赖 adb / 真机：把归档的 GDScript 探针
`tools/_verify_dice_touch.gd` 临时投放到 Godot 源工程，用引擎真实事件类型
（InputEventScreenTouch / InputEventScreenDrag / InputEventMouseButton /
InputEventMouseMotion）喂盘面模块 `DiceBoard._gui_input`，走宿主 dice.gd 的
`DiceDrag` 拖拽状态机，断言：

  1. 触摸路：三颗手牌骰分别落 术/防/攻 槽；
  2. 去重：同一手势触摸 + 合成鼠标双发，只落槽一次；
  3. 短按：同点按下/抬起弹出拨骰弹窗且命中正确骰下标；
  4. 鼠标路回归：MouseButton + MouseMotion 落槽结果与触摸路一致。

探针产物 `report_touch.json` 由本脚本汇总成 `TOUCH_PROBE.md`。

用法（仓库根目录）：
    C:\\Users\\user\\AppData\\Local\\Programs\\Python\\Python310\\python.exe tools\\verify_dice_touch.py

约束：不提交 git、不起后端、不碰 8765 / 真实 DATA_DIR；跑完清理工程内临时探针文件。
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "godot-shell-src")
ARCHIVE_GD = os.path.join(HERE, "_verify_dice_touch.gd")
TMP_GD = os.path.join(SRC, "_verify_dice_touch.gd")
TMP_TSCN = os.path.join(SRC, "_verify_dice_touch.tscn")
OUT_DIR = os.path.join(ROOT, "tools", "output", "dice_smoke")
REPORT_JSON = os.path.join(OUT_DIR, "report_touch.json")
REPORT_MD = os.path.join(OUT_DIR, "TOUCH_PROBE.md")
GODOT_EXE = r"C:\Users\user\scoop\shims\godot.exe"

TSCN = """[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://_verify_dice_touch.gd" id="1_tp"]

[node name="VerifyDiceTouch" type="Control"]
layout_mode = 3
anchors_preset = 15
anchor_right = 1.0
anchor_bottom = 1.0
grow_horizontal = 2
grow_vertical = 2
script = ExtResource("1_tp")
"""


def _cleanup() -> None:
    for p in (TMP_GD, TMP_TSCN):
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    _cleanup()
    try:
        shutil.copyfile(ARCHIVE_GD, TMP_GD)
        with open(TMP_TSCN, "w", encoding="utf-8") as f:
            f.write(TSCN)

        env = dict(os.environ)
        env["TOUCH_PROBE_OUT"] = OUT_DIR

        cmd = [
            GODOT_EXE, "--path", SRC,
            "--rendering-driver", "opengl3",
            "--resolution", "1440x900",
            "res://_verify_dice_touch.tscn",
        ]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if not os.path.exists(REPORT_JSON):
            print("探针未产出 report_touch.json，日志：\n" + log, file=sys.stderr)
            return 2

        with open(REPORT_JSON, "r", encoding="utf-8") as f:
            report = json.load(f)
        _write_markdown(report, log)
        ok = bool(report.get("all_pass", False))
        print("TOUCH_PROBE all_pass=%s" % ok)
        return 0 if ok else 1
    finally:
        _cleanup()


def _write_markdown(report: dict, log: str) -> None:
    checks = report.get("checks", [])
    info = report.get("info", {})
    all_pass = bool(report.get("all_pass", False))
    passed = sum(1 for c in checks if c.get("ok"))

    lines = [
        "# 骰子桌输入双路 · 合成事件探针报告",
        "",
        "- 探针：`tools/_verify_dice_touch.gd`（wrapper `tools/verify_dice_touch.py`）",
        "- 投递路径：构造引擎真实 `InputEvent*` 对象，喂盘面模块 `DiceBoard._gui_input`，"
        "其转成 `input_press/move/release` 信号交宿主的 `DiceDrag` 状态机；与 "
        "`_test_m3_swap.gd` C 段同一离线注入范式，"
        "不直调 `_try_assign` / `_open_nudge_popup` 等动作方法。",
        "- 视口：1440×900，scale=1，设计坐标 == 视口坐标；离线、无后端、无 adb。",
        "- 结论：**%s**（%d/%d 通过）" % ("全部通过" if all_pass else "存在失败", passed, len(checks)),
        "",
        "## 逐条断言",
        "",
        "| # | 断言 | 结果 | 关键中间量 |",
        "| -: | --- | --- | --- |",
    ]
    for i, c in enumerate(checks, 1):
        mark = "PASS" if c.get("ok") else "FAIL"
        lines.append("| %d | %s | %s | `%s` |" %
                     (i, c.get("id", ""), mark, c.get("detail", "")))

    lines += ["", "## 关键中间量", ""]
    if info.get("hand_centers"):
        lines.append("- 手牌骰中心：`%s`" % ", ".join(info["hand_centers"]))
    if info.get("slot_centers"):
        sc = info["slot_centers"]
        lines.append("- 槽中心：atk=%s，def=%s，art=%s" %
                     (sc.get("atk"), sc.get("def"), sc.get("art")))
    for label, key in [("触摸路落槽", "touch_slots"), ("去重落槽", "dedup_slots"),
                       ("鼠标路落槽", "mouse_slots")]:
        if key in info:
            lines.append("- %s：`%s`" % (label, json.dumps(info[key], ensure_ascii=False)))

    script_err = [ln for ln in log.splitlines()
                  if "SCRIPT ERROR" in ln or "Parse Error" in ln]
    lines += ["", "## 引擎日志", ""]
    if script_err:
        lines.append("发现脚本错误：")
        lines += ["- `%s`" % ln for ln in script_err]
    else:
        lines.append("无 SCRIPT ERROR / Parse Error。")

    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
