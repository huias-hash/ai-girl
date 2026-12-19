#!/usr/bin/env python3
"""视觉稿几何 → Godot 布局常量（誊抄流程第 2 步）。

两种用法（向后兼容：现有五桌的单画板产物与引用语义不变）：

1) 单画板（旧路径，单 JSON 走 stdin）：
    python tools/rects_to_gd.py match3 < rects.json \
        > ../godot-shell-src/scripts/layout/match3_layout.gd
   产物：class_name <名>Layout，const RECTS := {key: [x, y, w, h]}。

2) 横竖双画板（G7 起新路径，两份 JSON 文件）：
    python tools/rects_to_gd.py dice --land rects_land.json --port rects_port.json \
        > ../godot-shell-src/scripts/layout/dice_layout.gd
   产物：const RECTS_LAND := {...} / const RECTS_PORT := {...} +
   static func pick(landscape: bool) -> Dictionary。
   两份表键应一致；某侧缺键时该侧记 null 并告警到 stderr。

几何变更 = 改视觉稿 → 重跑提取（mockup_rects.js）→ 重新生成，场景代码零魔数。
"""
import argparse
import json
import sys


def _class_name(name: str) -> str:
    return "".join(w.capitalize() for w in name.split("_"))


def _dump_table(table_name: str, data: dict, lines: list) -> None:
    lines.append("const %s := {" % table_name)
    for k, v in data.items():
        if v is None:
            print("WARN: 选择器未命中: %s" % k, file=sys.stderr)
            continue
        lines.append('\t"%s": [%s],' % (k, ", ".join(str(x) for x in v)))
    lines.append("}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name", nargs="?", default="scene",
                    help="场景名（下划线分词 → class_name）")
    ap.add_argument("--land", help="横屏 rects JSON（1440×900）")
    ap.add_argument("--port", help="竖屏 rects JSON（720×1280）")
    args = ap.parse_args()

    dual = bool(args.land) and bool(args.port)
    header_meta = ""

    if dual:
        with open(args.land, encoding="utf-8") as f:
            land = json.load(f)
        with open(args.port, encoding="utf-8") as f:
            port = json.load(f)
        land_meta = land.pop("_meta", {})
        port_meta = port.pop("_meta", {})
        header_meta = "横屏 %s / 竖屏 %s" % (
            land_meta.get("artboard", ""), port_meta.get("artboard", ""))
        # 键对齐：缺侧补 null，避免 pick 取到缺键
        for k in land.keys():
            port.setdefault(k, None)
        for k in port.keys():
            land.setdefault(k, None)
        lines = [
            "class_name %sLayout" % _class_name(args.name),
            "## 由视觉稿自动提取（tools/mockup_rects.js + tools/rects_to_gd.py），勿手改。",
            "## 画板：%s。几何变更 = 改视觉稿 → 重跑提取 → 重新生成，场景代码零魔数。"
            % header_meta,
        ]
        _dump_table("RECTS_LAND", land, lines)
        _dump_table("RECTS_PORT", port, lines)
        lines.append("")
        lines.append("## 按当前画板取表：landscape=true 横屏，false 竖屏。")
        lines.append("static func pick(landscape: bool) -> Dictionary:")
        lines.append("\treturn RECTS_LAND if landscape else RECTS_PORT")
        print("\n".join(lines))
        return

    # 旧路径：单 JSON stdin，产物 const RECTS（语义与历史产物一致）
    data = json.load(sys.stdin)
    meta = data.pop("_meta", {})
    lines = [
        "class_name %sLayout" % _class_name(args.name),
        "## 由视觉稿自动提取（%s；tools/mockup_rects.js + tools/rects_to_gd.py），勿手改。"
        % meta.get("source", "mockup"),
        "## 画板 %s。几何变更 = 改视觉稿 → 重跑提取 → 重新生成，场景代码零魔数。"
        % meta.get("artboard", ""),
        "const RECTS := {",
    ]
    for k, v in data.items():
        if v is None:
            print("WARN: 选择器未命中: %s" % k, file=sys.stderr)
            continue
        lines.append('\t"%s": [%s],' % (k, ", ".join(str(x) for x in v)))
    lines.append("}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
