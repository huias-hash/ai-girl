# -*- coding: utf-8 -*-
"""生成安卓启动图标全套（可复跑）。

输入：electron/assets/icon.png（256×256 品牌笑脸）。
产物（android/app/src/main/res/）：
  mipmap-mdpi/hdpi/xhdpi/xxhdpi/xxxhdpi/ic_launcher.png        48/72/96/144/192
  同名 ic_launcher_round.png
  mipmap-*/ic_launcher_foreground.png                          108dp 安全区前景层
  mipmap-anydpi-v26/ic_launcher.xml, ic_launcher_round.xml     adaptive
  values/colors.xml                                            ic_launcher_background 主题底色

跑法：python tools/gen_app_icons.py
"""
import os
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "electron" / "assets" / "icon.png"
RES = ROOT / "android" / "app" / "src" / "main" / "res"

# density: (launcher px, foreground px @108dp)
DENS = {
    "mdpi": (48, 108),
    "hdpi": (72, 162),
    "xhdpi": (96, 216),
    "xxhdpi": (144, 324),
    "xxxhdpi": (192, 432),
}
# 品牌底色 = UIKit.COL_BG #f5f5f7
BG = (245, 245, 247, 255)


def save(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")


def main() -> None:
    src = Image.open(SRC).convert("RGBA")
    for dens, (launcher_px, fg_px) in DENS.items():
        folder = RES / f"mipmap-{dens}"
        # legacy 方形 / 圆形图标：整图缩放（系统对 round 自行裁圆）
        legacy = src.resize((launcher_px, launcher_px), Image.LANCZOS)
        save(legacy, folder / "ic_launcher.png")
        save(legacy, folder / "ic_launcher_round.png")

        # adaptive 前景层：透明 108dp 画布，笑脸缩到 72% 居中（留安全区）
        fg = Image.new("RGBA", (fg_px, fg_px), (0, 0, 0, 0))
        inner = int(round(fg_px * 0.72))
        face = src.resize((inner, inner), Image.LANCZOS)
        off = (fg_px - inner) // 2
        fg.paste(face, (off, off), face)
        save(fg, folder / "ic_launcher_foreground.png")

    # adaptive XML（v26+）
    anydpi = RES / "mipmap-anydpi-v26"
    anydpi.mkdir(parents=True, exist_ok=True)
    xml_body = """<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/ic_launcher_background" />
    <foreground android:drawable="@mipmap/ic_launcher_foreground" />
</adaptive-icon>
"""
    (anydpi / "ic_launcher.xml").write_text(xml_body, encoding="utf-8")
    (anydpi / "ic_launcher_round.xml").write_text(xml_body, encoding="utf-8")

    # 背景色
    values = RES / "values"
    values.mkdir(parents=True, exist_ok=True)
    (values / "colors.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<resources>\n'
        '    <color name="ic_launcher_background">#F5F5F7</color>\n'
        '</resources>\n',
        encoding="utf-8")
    print("icons generated under", RES)


if __name__ == "__main__":
    main()
