#!/usr/bin/env python3
"""gen_bgm.py —— 合成 21点/卡牌战斗桌曲（2026-09-10 游戏批）。

产出（纯本地合成，CC0，无第三方素材授权负担）：
- godot-shell-src/bgm/bgm-blackjack.ogg   拉斯维加斯 lounge 爵士（80BPM，8 小节无缝循环）
- godot-shell-src/bgm/bgm-cardbattle.ogg  卡战紧张循环（104BPM，8 小节无缝循环）

用法：python tools/gen_bgm.py   （依赖 numpy + ffmpeg）

盘点（2026-10-05 批E1 入库时）：壳内另有 21 件本地合成音频的合成器脚本未入库、
当前不可再生（再生 jobs 另案），ogg 本体虽在库、删了就没了——
godot-shell-src/bgm/pachinko_bgm.ogg，sfx/pk-launch.ogg、pk-chain.ogg、
pk-settle.ogg，sfx/fs-*.ogg 17 件（bite_real/bob_fake/burst/card/cast/draw/
escape/land/lose/miss/reel_loop/round/snap/splash/strike_hit/win/wish）。
"""
import subprocess
import sys
from pathlib import Path

import numpy as np

SR = 44100
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "godot-shell-src" / "bgm"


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


def tone(freq, dur, decay, harmonics=((1, 1.0),)):
    n = int(dur * SR)
    t = np.arange(n) / SR
    w = np.zeros(n)
    for mult, amp in harmonics:
        w += amp * np.sin(2 * np.pi * freq * mult * t)
    return w * env_exp(n, decay)


def noise_hat(dur, hp=True):
    n = int(dur * SR)
    w = np.random.default_rng(7).standard_normal(n)
    if hp:
        w = np.diff(w, prepend=0.0)   # 一阶差分当高通：刷子质感
    return w * env_exp(n, 0.045)


# ------------------------------------------------------------------
# 21点：lounge 爵士（Cm9 F13 | BbMaj9 Eb9 ×2）
# ------------------------------------------------------------------
def blackjack_loop():
    bpm = 80.0
    beat = 60.0 / bpm
    bars = 8
    total = bars * 4 * beat
    buf = [np.zeros(int(total * SR)), np.zeros(int(total * SR))]
    rng = np.random.default_rng(42)

    # 和声（midi 音高）。bass 行进：root-3-5-approach（下一和弦 root 下方的半音邻音）
    chords = {
        "Cm9":  {"root": 36, "comp": [51, 55, 58, 62], "bass": [36, 40, 43, 46]},
        "F13":  {"root": 41, "comp": [53, 57, 60, 64], "bass": [41, 45, 48, 39]},
        "BbM9": {"root": 46, "comp": [57, 60, 65, 69], "bass": [46, 50, 53, 57]},
        "Eb9":  {"root": 39, "comp": [50, 54, 58, 61], "bass": [39, 43, 46, 49]},
    }
    prog = ["Cm9", "F13", "BbM9", "Eb9"] * 2

    # walking bass：四分音符
    for bar, name in enumerate(prog):
        ch = chords[name]
        nxt = chords[prog[(bar + 1) % len(prog)]]
        for b in range(4):
            step = ch["bass"][b] if b < 3 else ch["bass"][3]
            if b == 3:  # 第四拍走向下一和弦根音（半音/全音邻音）
                step = nxt["root"] - 1 if nxt["root"] > ch["root"] else nxt["root"] + 2
            f = midi(step)
            w = tone(f, beat * 0.95, beat * 0.9,
                     harmonics=((1, 1.0), (2, 0.35), (3, 0.12)))
            place(buf, bar * 4 * beat + b * beat, beat, w, 0.34)

    # 电钢琴 comping：2、4 拍短打 + 每两小节第 1 拍长铺
    for bar, name in enumerate(prog):
        ch = chords[name]
        for b, dur_g in ((1, 0.22), (3, 0.22)):
            t0 = bar * 4 * beat + b * beat + beat * 0.12  # 慢半拍的慵懒
            for i, m in enumerate(ch["comp"]):
                det = 1.0 + rng.uniform(-0.0015, 0.0015)
                w = tone(midi(m) * det, 0.5, 0.28, harmonics=((1, 1.0), (3, 0.10)))
                place(buf, t0, 0.5, w, dur_g * (1.0 - 0.06 * i),
                      pan=(-0.3 + 0.2 * i))
        if bar % 2 == 0:
            for i, m in enumerate(ch["comp"]):
                w = tone(midi(m + 12), beat * 2.2, 1.1, harmonics=((1, 1.0),))
                place(buf, bar * 4 * beat, beat * 2.2, w, 0.05, pan=0.25)

    # 刷子镲 + 轻 ride
    eighth = beat / 2
    for k in range(bars * 8):
        t0 = k * eighth + (0.06 * beat if k % 2 else 0.0)   # swing
        place(buf, t0, 0.12, noise_hat(0.12), 0.028 if k % 2 else 0.016, pan=0.4)
    for b in range(bars * 4):
        w = tone(midi(89), 0.18, 0.07, harmonics=((1, 1.0), (2.7, 0.2)))
        place(buf, b * beat, 0.18, w, 0.020, pan=-0.35)

    return finalize(buf, total)


# ------------------------------------------------------------------
# 卡牌战斗：紧张循环（Am F G Em，低音脉冲 + 钟琴琶音）
# ------------------------------------------------------------------
def cardbattle_loop():
    bpm = 104.0
    beat = 60.0 / bpm
    bars = 8
    total = bars * 4 * beat
    buf = [np.zeros(int(total * SR)), np.zeros(int(total * SR))]

    # 每和弦两小节：bass 根音 / pad 三和弦 / 琶音五声音阶
    seq = [
        {"bass": 33, "pad": [57, 60, 64], "arp": [69, 72, 74, 76, 79]},   # Am
        {"bass": 29, "pad": [53, 57, 60], "arp": [65, 69, 72, 74, 77]},   # F
        {"bass": 31, "pad": [55, 59, 62], "arp": [67, 71, 74, 76, 79]},   # G
        {"bass": 28, "pad": [52, 55, 59], "arp": [64, 67, 71, 74, 76]},   # Em
    ]
    eighth = beat / 2
    six = beat / 4

    for bar in range(bars):
        ch = seq[(bar // 2) % len(seq)]
        t0 = bar * 4 * beat
        # 低音脉冲：八分音符 gate（紧张驱动）
        for k in range(8):
            f = midi(ch["bass"] + (12 if k % 4 == 3 else 0))
            w = tone(f, eighth * 0.85, eighth * 0.8,
                     harmonics=((1, 1.0), (3, 0.30), (5, 0.12)))
            g = 0.30 if k % 2 == 0 else 0.22
            place(buf, t0 + k * eighth, eighth, w, g)
        # pad：双声部微失谐 + 慢颤音
        for m in ch["pad"]:
            for det in (0.9985, 1.0015):
                n = int(2 * 4 * beat * SR)
                t = np.arange(n) / SR
                w = np.sin(2 * np.pi * midi(m) * det * t) * (0.8 + 0.2 * np.sin(2 * np.pi * 0.5 * t))
                w *= env_adsr(n, 0.4, 0.6)
                place(buf, t0, 2 * 4 * beat, w, 0.055, pan=0.2 * (m % 7 - 3) / 3)
        # 钟琴琶音：十六分音符上行回落
        pattern = [0, 1, 2, 3, 4, 3, 2, 1] * 2
        for k, idx in enumerate(pattern):
            w = tone(midi(ch["arp"][idx]), 0.22, 0.12, harmonics=((1, 1.0), (4, 0.12)))
            place(buf, t0 + k * six, 0.22, w, 0.075, pan=-0.3)
        # 每 4 小节一记低鼓（心跳）
        if bar % 4 == 0:
            w = tone(55, 0.30, 0.12, harmonics=((1, 1.0), (2, 0.4)))
            place(buf, t0, 0.30, w, 0.22)
        # 十六分刷子
        for k in range(16):
            place(buf, t0 + k * six, 0.08, noise_hat(0.08), 0.012, pan=0.45)

    return finalize(buf, total)


def finalize(buf, total_s):
    n = int(total_s * SR)
    mix = np.stack([np.clip(b[:n] * 0.9, -0.98, 0.98) for b in buf])
    # 轻微限制器（tanh 软削），防叠加过冲
    mix = np.tanh(mix * 1.1) / 1.1
    return (mix.T * 32767).astype(np.int16)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [("bgm-blackjack", blackjack_loop), ("bgm-cardbattle", cardbattle_loop)]
    for name, fn in jobs:
        wav = OUT / f"{name}.wav"
        ogg = OUT / f"{name}.ogg"
        pcm = fn()
        import wave
        with wave.open(str(wav), "wb") as f:
            f.setnchannels(2)
            f.setsampwidth(2)
            f.setframerate(SR)
            f.writeframes(pcm.tobytes())
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
                        "-c:a", "libvorbis", "-qscale:a", "3", str(ogg)], check=True)
        wav.unlink()
        print(f"{ogg}  {ogg.stat().st_size // 1024} KB  {pcm.shape[0] / SR:.1f}s")


if __name__ == "__main__":
    sys.exit(main())
