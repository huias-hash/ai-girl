#!/usr/bin/env python3
"""prep_dice_records.py —— G7 骰子对决 CC0 真录音转码 + 素材清单 JSON 生成。

做两件事：
1. 把两包 CC0 真录音（底噪床 29 条 WAV / 落定层 4 条 FLAC）转码为 Vorbis ogg，
   落到 godot-shell-src/sfx/，命名与 sfx.gd 键位约定一致（dc-bed-01… / dc-settle-1…）。
2. 扫描已入库的 dc-* 音效与 dice_bgm.ogg，测量时长/采样率/声道/峰值 dBFS/RMS，
   连同出处、许可、原始文件名写入 godot-shell-src/sfx/dice_assets_manifest.json，
   供批5 叠音混音（§10.2 错开 40~120ms、低频只在密集处 1~2 下、压 -6~-10dB）引用。

真录音来源（CC0，授权红线见详设 §10.2）：
- 底噪床：https://opengameart.org/content/2-dice-roll-29-throws  作者 RPG
- 落定层：https://opengameart.org/content/wooden-dice-on-wodden-table-roll  作者 Wuzzy

用法：
  python tools/prep_dice_records.py --bed-dir <dice-N.wav 所在目录> \
      --settle-dir <落定 FLAC 所在目录>
  # 不带参数时默认读本地暂存 tools/_oga/_dice 与 tools/_oga（gitignored 暂存区）。

只转码与登记，不碰后端/前端/WS 协议；不跑 Godot 导出。
"""
import argparse
import json
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 44100
ROOT = Path(__file__).resolve().parent.parent
SFX = ROOT / "godot-shell-src" / "sfx"
BGM = ROOT / "godot-shell-src" / "bgm"
MANIFEST = SFX / "dice_assets_manifest.json"

# ---- 出处登记表（逐条真实可核；新增素材先确认许可再补表）----
BED_SOURCE = {
    "title": "2 dice roll (29 throws)",
    "author": "RPG",
    "url": "https://opengameart.org/content/2-dice-roll-29-throws",
    "license": "CC0 1.0 (Public Domain Dedication)",
    "pack_file": "Dice sound.7z",
}
SETTLE_SOURCE = {
    "title": "Wooden dice on wodden table roll",
    "author": "Wuzzy",
    "url": "https://opengameart.org/content/wooden-dice-on-wodden-table-roll",
    "license": "CC0 1.0 (Public Domain Dedication)",
}
SELF_MADE = {
    "title": "本项目自合成（numpy 程序合成，无第三方素材）",
    "author": "本项目",
    "url": "",
    "license": "自制（CC0 口径，随项目分发）",
}

# 落定层原始文件名（OGA 原包内名）
SETTLE_ORIG = {
    1: "Holzwürfel_auf_Holztisch_1.flac",
    2: "Holzwürfel_auf_Holztisch_2.flac",
    3: "Holzwürfel_auf_Holztisch_3.flac",
    4: "Holzwürfel_auf_Holztisch_4.flac",
}

# 各层推荐回放基准音量（dB，对应 sfx.gd VOLUMES；低频层口径 §10.2 -6~-10dB）
RECOMMENDED_DB = {
    "bed": -10.0,
    "settle": -6.0,
    "thud": -8.0,
}


def _ffprobe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=sample_rate,channels,codec_name",
         "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    meta = json.loads(out)
    st = meta["streams"][0]
    return {
        "sample_rate": int(st["sample_rate"]),
        "channels": int(st["channels"]),
        "codec": st["codec_name"],
        "duration_s": round(float(meta["format"]["duration"]), 3),
    }


def _measure(path: Path) -> dict:
    """解码 shipped ogg，算峰值/RMS dBFS（单声道口径）。"""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le",
         "-ac", "1", "-ar", str(SR), "-"],
        capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    peak = float(20 * np.log10(max(1e-9, np.abs(a).max())))
    rms = float(20 * np.log10(max(1e-9, np.sqrt((a ** 2).mean()))))
    return {"peak_dbfs": round(peak, 1), "rms_dbfs": round(rms, 1)}


def _decode_mono(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le",
         "-ac", "1", "-ar", str(SR), "-"],
        capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _encode_ogg(mono: np.ndarray, ogg: Path) -> None:
    wav = ogg.with_suffix(".wav")
    pcm = (np.clip(mono, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(pcm.tobytes())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
                    "-c:a", "libvorbis", "-qscale:a", "3", str(ogg)], check=True)
    wav.unlink()


def _fade(a: np.ndarray, fade_in_s: float, fade_out_s: float) -> np.ndarray:
    n = len(a)
    fi, fo = int(fade_in_s * SR), int(fade_out_s * SR)
    if fi > 0:
        a[:fi] *= np.linspace(0, 1, fi)
    if fo > 0:
        a[-fo:] *= np.linspace(1, 0, fo)
    return a


def convert_beds(bed_dir: Path) -> list[dict]:
    entries = []
    for i in range(1, 30):
        src = bed_dir / f"dice-{i}.wav"
        if not src.exists():
            print(f"[warn] 缺底噪床源文件 {src}")
            continue
        a = _decode_mono(src)
        a = _fade(a, 0.005, 0.015)  # 首尾短淡入淡出，消端点爆音；不裁剪不增益
        out = SFX / f"dc-bed-{i:02d}.ogg"
        _encode_ogg(a, out)
        entries.append({
            "file": f"godot-shell-src/sfx/{out.name}",
            "sfx_key": f"dc_bed_{i:02d}",
            "layer": "bed",
            "role": "掷骰底噪床：每回合轮换一条，铺在掷骰全程（§10.2）",
            "source": {**BED_SOURCE, "original_file": f"Dice sound.7z → dice-{i}.wav"},
            "processing": "源 mono 44.1kHz s16le；首尾 5/15ms 淡入淡出；未裁剪、未变速、未响度均衡；Vorbis q3 mono",
        })
    return entries


def convert_settles(settle_dir: Path) -> list[dict]:
    entries = []
    for i in range(1, 5):
        candidates = [settle_dir / f"die_settle_{i}.flac",
                      settle_dir / SETTLE_ORIG[i]]
        src = next((c for c in candidates if c.exists()), None)
        if src is None:
            print(f"[warn] 缺落定层源文件 #{i}")
            continue
        a = _decode_mono(src)
        a = _fade(a, 0.010, 0.010)  # 源 FLAC 立体声 → 单声道；短淡入淡出
        out = SFX / f"dc-settle-{i}.ogg"
        _encode_ogg(a, out)
        entries.append({
            "file": f"godot-shell-src/sfx/{out.name}",
            "sfx_key": f"dc_settle_{i}",
            "layer": "settle",
            "role": "落定层：每颗骰子落定时各一条短音，错开 40~120ms（§10.2）",
            "source": {**SETTLE_SOURCE, "original_file": SETTLE_ORIG[i]},
            "processing": "源 stereo 44.1kHz FLAC；下混单声道；首尾 10ms 淡入淡出；未裁剪、未变速、未响度均衡；Vorbis q3 mono",
        })
    return entries


def build_manifest(extra: list[dict]) -> dict:
    """扫描已入库的 dc-* 与 dice_bgm.ogg，补齐实测规格与体积，写清单 JSON。"""
    assets = list(extra)

    # 自合成低频层（gen_dice_audio.py 产出）
    for f in sorted(SFX.glob("dc-thud-*.ogg")):
        assets.append({
            "file": f"godot-shell-src/sfx/{f.name}",
            "sfx_key": f"dc_thud_{f.stem.split('-')[-1]}",
            "layer": "thud",
            "role": "低频层：50~120Hz 衰减正弦咚，撞击最密集处放 1~2 下，压 -6~-10dB（§10.2）",
            "source": {**SELF_MADE, "original_file": f.name},
            "processing": "numpy 程序合成（tools/gen_dice_audio.py）；未引入任何第三方采样",
        })

    # 桌曲
    bgm = BGM / "dice_bgm.ogg"
    if bgm.exists():
        assets.append({
            "file": "godot-shell-src/bgm/dice_bgm.ogg",
            "sfx_key": "bgm_dice",
            "layer": "bgm",
            "role": "骰子桌桌曲，96BPM 8 小节无缝循环；回放走既有 BGM 恒定 -12dB 契约（不受用户音量控制）",
            "source": {**SELF_MADE, "original_file": "dice_bgm.ogg"},
            "processing": "numpy 程序合成（tools/gen_dice_audio.py）；立体声 Vorbis q3",
        })

    # 实测规格回填
    for e in assets:
        p = ROOT / e["file"]
        if not p.exists():
            e["status"] = "缺失（待生成）"
            continue
        probe = _measure(p)
        meta = _ffprobe(p)
        e.update({
            "duration_s": meta["duration_s"],
            "sample_rate": meta["sample_rate"],
            "channels": meta["channels"],
            "codec": meta["codec"],
            "size_bytes": p.stat().st_size,
            **probe,
        })
        if e["layer"] in RECOMMENDED_DB:
            e["recommended_volume_db"] = RECOMMENDED_DB[e["layer"]]

    shipped = [e for e in assets if "size_bytes" in e]
    manifest = {
        "game": "dice",
        "spec_ref": "需求/详细/G7骰子对决_详细设计.md §10.2 / §10.3",
        "generated_note": "批6 演出音效素材；真录音仅收 CC0/CC-BY，授权逐条登记于 electron/renderer/game/assets/LICENSE.md",
        "mixing_rules": [
            "六颗骰子错开播（间隔 40~120ms），禁止同时播放（相位抵消成闷响）",
            "低频层只在撞击最密集那一刻放 1~2 下，不是每颗都放",
            "低频层音量压到 -6~-10dB；耳朵听不出存在，但少了会飘",
            "翻开 / 推线 / 终局三处必须叠低频",
        ],
        "assets": assets,
        "summary": {
            "count": len(shipped),
            "total_duration_s": round(sum(e["duration_s"] for e in shipped), 2),
            "total_size_bytes": sum(e["size_bytes"] for e in shipped),
        },
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bed-dir", default=str(ROOT / "tools" / "_oga" / "_dice"))
    ap.add_argument("--settle-dir", default=str(ROOT / "tools" / "_oga"))
    args = ap.parse_args()

    SFX.mkdir(parents=True, exist_ok=True)
    beds = convert_beds(Path(args.bed_dir))
    settles = convert_settles(Path(args.settle_dir))
    manifest = build_manifest(beds + settles)

    s = manifest["summary"]
    print(f"清单写入 {MANIFEST}")
    print(f"条数 {s['count']}  总时长 {s['total_duration_s']}s  总体积 {s['total_size_bytes']} B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
