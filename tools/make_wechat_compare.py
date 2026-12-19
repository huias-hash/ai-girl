# -*- coding: utf-8 -*-
## 微信对照图拼装：左 = 本 App 聊天页 0.2.1 实机截图；右 = 公开参考图（Mobbin 收录的 WeChat iOS 聊天页）。
## 纪律：右侧不是本机截图（机内未装微信），图注与来源必须随图保留，禁止拿参考图充实机证据。
## 跑法：python tools/make_wechat_compare.py

from PIL import Image, ImageDraw, ImageFont
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "tools" / "output" / "mobile_ui"
OURS = ROOT / "tools" / "output" / "android_uireturn" / "v021" / "v021_main.png"
REF = OUT_DIR / "wechat_ref_mobbin.png"
OUT = OUT_DIR / "wechat_compare.png"

FONT = r"C:\Windows\Fonts\msyh.ttc"
REF_W = 300          # 右图（参考图）先按宽缩放
PAD = 24
GAP = 24
TOP_CAP_H = 86
BOTTOM_NOTE_H = 96  # 三行图注
BG = (245, 246, 248)
INK = (34, 36, 40)
MUTED = (110, 116, 124)
LINE = (210, 214, 220)


def fit_width(img: Image.Image, w: int) -> Image.Image:
    h = round(img.height * w / img.width)
    return img.resize((w, h), Image.LANCZOS)


def fit_height(img: Image.Image, h: int) -> Image.Image:
    w = round(img.width * h / img.height)
    return img.resize((w, h), Image.LANCZOS)


def main() -> None:
    ours = Image.open(OURS).convert("RGB")
    ref = Image.open(REF).convert("RGB")

    # 右图按宽缩放；左图等比缩放到与右图同高（不拉伸变形）
    ref_p = fit_width(ref, REF_W)
    ours_p = fit_height(ours, ref_p.height)
    panel_h = ref_p.height

    canvas_w = PAD * 2 + ours_p.width + GAP + ref_p.width
    canvas_h = TOP_CAP_H + panel_h + BOTTOM_NOTE_H
    canvas = Image.new("RGB", (canvas_w, canvas_h), BG)
    d = ImageDraw.Draw(canvas)

    f_cap = ImageFont.truetype(FONT, 17)
    f_sub = ImageFont.truetype(FONT, 13)
    f_note = ImageFont.truetype(FONT, 13)

    x_l = PAD
    x_r = PAD + ours_p.width + GAP

    def cap(x: int, title: str, sub: str) -> None:
        d.text((x, 18), title, font=f_cap, fill=INK)
        d.text((x, 46), sub, font=f_sub, fill=MUTED)

    cap(x_l, "本 App 聊天页（实机截图）", "0.2.1-20261211 / 2026-12-11")
    cap(x_r, "微信聊天界面（公开参考图）", "Mobbin 收录 · iOS 版 · 非本机非实机")

    y = TOP_CAP_H
    canvas.paste(ours_p, (x_l, y))
    canvas.paste(ref_p, (x_r, y))
    d.rectangle([x_l, y, x_l + ours_p.width, y + ours_p.height], outline=LINE, width=1)
    d.rectangle([x_r, y, x_r + ref_p.width, y + ref_p.height], outline=LINE, width=1)

    note_y = y + panel_h + 18
    notes = [
        "右侧为公开设计参考，不是本机截图：本机（MuMu 实例 0）未安装微信，仅作聊天布局对照。",
        "参考来源：Mobbin — WeChat iOS Chat Detail · https://mobbin.com/explore/mobile/screens/chat-detail",
        "图片直链：https://aka.doubaocdn.com/l/VGVzEtbcDm ；对照图基于 0.2.1 实机截图重制于 2026-12-11。",
    ]
    ny = note_y
    for i, t in enumerate(notes):
        d.text((PAD, ny), t, font=f_note, fill=INK if i == 0 else MUTED)
        ny += 26

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    canvas.save(OUT, "PNG")
    print("saved", OUT, canvas.size)


if __name__ == "__main__":
    main()
