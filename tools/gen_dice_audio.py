#!/usr/bin/env python3
"""gen_dice_audio.py —— G7 骰子对决 自合成音频（低频"咚"层 + 桌曲 BGM）。

纯本地 numpy 合成 + ffmpeg libvorbis 转码，无第三方素材、无外部授权负担
（自制，CC0 口径随项目分发）。管线与 gen_bgm.py 同源。

产出：
- godot-shell-src/sfx/dc-thud-1.ogg … dc-thud-6.ogg  低频撞击层（50~120Hz 衰减正弦"咚"）
- godot-shell-src/bgm/dice_bgm.ogg                    骰子桌桌曲（96BPM 8 小节无缝循环）

用法：python tools/gen_dice_audio.py   （依赖 numpy + ffmpeg 在 PATH）

对应详设：需求/详细/G7骰子对决_详细设计.md §10.2（低频层自合成）、§10.3（BGM 走 gen_bgm 管线）。
真录音层（底噪床 dc-bed-* / 落定层 dc-settle-*）由 prep_dice_records.py 转码，不在本脚本。
"""
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

SR = 44100
ROOT = Path(__file__).resolve().parent.parent
SFX = ROOT / "godot-shell-src" / "sfx"
BGM = ROOT / "godot-shell-src" / "bgm"


def midi(n: float) -> float:
    return 440.0 * 2.0 ** ((n - 69) / 12.0)


def place(buf, start_s, dur_s, wave, gain, pan=0.0):
    """把 wave（-1..1 float32）叠进立体声 buf；越界截断。pan ∈ [-1,1]。"""
    i0 = int(start_s * SR)
    n = min(len(wave), int(dur_s * SR), len(buf[0]) - i0)
    if n <= 0:
        return
    gl = gain * min(1.0, 1.0 - pan)
    gr = gain * min(1.0, 1.0 + pan)
    seg = wave[:n]
    buf[0][i0:i0 + n] += seg * gl
    buf[1][i0:i0 + n] += seg * gr


def env_exp(n, decay_s):
    t = np.arange(n) / SR
    return np.exp(-t / decay_s)


def env_adsr(n, a_s=0.01, r_s=0.1):
    e = np.ones(n)
    na, nr = int(a_s * SR), int(r_s * SR)
    if na > 0:
        e[:na] = np.linspace(0, 1, na)
    if nr > 0:
        e[-nr:] *= np.linspace(1, 0, nr)
    return e


# ------------------------------------------------------------------
# 低频撞击层：50~120Hz 衰减正弦"咚"（§10.2：提供体感重量，垫在关键撞击下）
# 6 条不同长度/力度/音高：轻落定 / 中撞 / 重撞 / 深沉翻开 / 短脆逐格 / 终局三叠
# ------------------------------------------------------------------
THUDS = [
    # name, 基频 Hz, 总长 s, 衰减 s, 二次谐波幅度, 瞬态噪声幅度, 目标峰值 dBFS
    ("dc-thud-1", 52.0, 0.40, 0.30, 0.30, 0.16, -3.0),   # 轻：落定垫音
    ("dc-thud-2", 60.0, 0.50, 0.38, 0.30, 0.18, -3.0),   # 中：普通撞击
    ("dc-thud-3", 72.0, 0.60, 0.45, 0.32, 0.20, -3.0),   # 重：强撞击
    ("dc-thud-4", 55.0, 0.70, 0.55, 0.28, 0.18, -3.0),   # 深沉：翻开/格挡主场
    ("dc-thud-5", 85.0, 0.32, 0.22, 0.30, 0.14, -3.0),   # 短脆：逐格累加
    ("dc-thud-6", 50.0, 0.80, 0.60, 0.26, 0.16, -3.0),   # 终极：终局三叠低频
]


def make_thud(freq: float, dur: float, decay: float, harm: float,
              click: float, peak_dbfs: float, rng: np.random.Generator) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    env = np.exp(-t / decay)
    atk = int(0.003 * SR)  # 3ms 快攻，避免起音爆音
    env[:atk] *= np.linspace(0, 1, atk)
    body = np.sin(2 * np.pi * freq * t) + harm * np.sin(2 * np.pi * freq * 2 * t)
    # 起音瞬态：短衰减噪声，模拟木头/桌面接触的"咔"
    nz = rng.standard_normal(n) * np.exp(-t / 0.018) * click
    w = body * env + nz
    peak = np.abs(w).max()
    target = 10.0 ** (peak_dbfs / 20.0)
    if peak > 0:
        w *= target / peak
    return w.astype(np.float32)


# ------------------------------------------------------------------
# 骰子桌曲：casino noir 紧张循环（Am F C G，96BPM，8 小节无缝循环）
# 低音脉冲驱动 + 拨弦断奏 + 慢 pad + 摇摆刷镲；每 2 小节一记低鼓心跳。
# ------------------------------------------------------------------
def dice_bgm_loop() -> np.ndarray:
    bpm = 96.0
    beat = 60.0 / bpm
    bars = 8
    total = bars * 4 * beat
    buf = [np.zeros(int(total * SR)), np.zeros(int(total * SR))]
    rng = np.random.default_rng(7)

    # midi 音高：根音 / pad 三和弦 / 五声拨弦音阶
    seq = [
        {"bass": 33, "pad": [57, 60, 64], "pluck": [69, 72, 74, 76, 79]},  # Am
        {"bass": 29, "pad": [53, 57, 60], "pluck": [65, 69, 72, 74, 77]},  # F
        {"bass": 36, "pad": [55, 60, 64], "pluck": [67, 72, 76, 79, 81]},  # C
        {"bass": 31, "pad": [55, 59, 62], "pluck": [67, 71, 74, 76, 79]},  # G
    ]
    eighth = beat / 2
    six = beat / 4

    def tone(freq, dur, decay, harmonics=((1, 1.0),)):
        nn = int(dur * SR)
        tt = np.arange(nn) / SR
        w = np.zeros(nn)
        for mult, amp in harmonics:
            w += amp * np.sin(2 * np.pi * freq * mult * tt)
        return w * env_exp(nn, decay)

    def noise_hat(dur):
        nn = int(dur * SR)
        w = rng.standard_normal(nn)
        w = np.diff(w, prepend=0.0)
        return w * env_exp(nn, 0.04)

    for bar in range(bars):
        ch = seq[(bar // 2) % len(seq)]
        t0 = bar * 4 * beat
        # 低音脉冲：八分音符 gate（拔河驱动感）
        for k in range(8):
            f = midi(ch["bass"] + (12 if k % 4 == 3 else 0))
            w = tone(f, eighth * 0.85, eighth * 0.8,
                     harmonics=((1, 1.0), (3, 0.28), (5, 0.10)))
            place(buf, t0 + k * eighth, eighth, w, 0.28 if k % 2 == 0 else 0.20)
        # pad：双声部微失谐 + 慢颤音
        for m in ch["pad"]:
            for det in (0.9985, 1.0015):
                nn = int(2 * 4 * beat * SR)
                tt = np.arange(nn) / SR
                w = np.sin(2 * np.pi * midi(m) * det * tt) * (0.8 + 0.2 * np.sin(2 * np.pi * 0.5 * tt))
                w *= env_adsr(nn, 0.4, 0.6)
                place(buf, t0, 2 * 4 * beat, w, 0.05, pan=0.2 * (m % 7 - 3) / 3)
        # 拨弦断奏：反拍十六分音符上行回落
        pattern = [1, 2, 3, 4, 3, 2]
        for k, idx in enumerate(pattern):
            w = tone(midi(ch["pluck"][idx]), 0.20, 0.11, harmonics=((1, 1.0), (4, 0.10)))
            place(buf, t0 + beat * 0.5 + k * six, 0.20, w, 0.07, pan=-0.3)
        # 摇摆刷镲
        for k in range(16):
            off = 0.05 * beat if k % 2 else 0.0
            place(buf, t0 + k * six + off, 0.08, noise_hat(0.08), 0.012, pan=0.45)
        # 每 2 小节一记低鼓心跳
        if bar % 2 == 0:
            w = tone(55, 0.28, 0.12, harmonics=((1, 1.0), (2, 0.35)))
            place(buf, t0, 0.28, w, 0.20)

    n = int(total * SR)
    mix = np.stack([np.clip(b[:n] * 0.9, -0.98, 0.98) for b in buf])
    mix = np.tanh(mix * 1.1) / 1.1  # 软削限幅
    return (mix.T * 32767).astype(np.int16)


def encode_ogg(pcm: np.ndarray, ogg: Path, channels: int) -> None:
    wav = ogg.with_suffix(".wav")
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(pcm.tobytes())
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
                    "-c:a", "libvorbis", "-qscale:a", "3", str(ogg)], check=True)
    wav.unlink()


def main() -> int:
    SFX.mkdir(parents=True, exist_ok=True)
    BGM.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261209)

    for name, freq, dur, decay, harm, click, peak_db in THUDS:
        w = make_thud(freq, dur, decay, harm, click, peak_db, rng)
        pcm = (w * 32767).astype(np.int16)
        encode_ogg(pcm, SFX / f"{name}.ogg", channels=1)
        print(f"{SFX / (name + '.ogg')}  {len(pcm) / SR:.2f}s")

    pcm = dice_bgm_loop()
    encode_ogg(pcm, BGM / "dice_bgm.ogg", channels=2)
    print(f"{BGM / 'dice_bgm.ogg'}  {pcm.shape[0] / SR:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
