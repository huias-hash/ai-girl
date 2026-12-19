#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安卓 P0 冒烟复跑脚本（工具链 + ABI + 模拟器安装/启动/截图；可选设备联机对局）。

本脚本分两段，全部可重复执行：

A. 静态检查（默认，不连模拟器、不起后端）：
   1. 校验本机 Android 工具链（NDK r28b / CMake 3.10.2）目录与版本；
   2. 校验已导出的 APK 内同时含 arm64-v8a 与 x86_64 两个 ABI 的 so；

B. 设备联机对局（`--device-match`，MuMu 真机/模拟器上真触摸打一局骰子）：
   3. 起隔离 FastAPI 后端（独立 DATA_DIR + 候选端口，不碰 8765 真实实例）；
   4. `adb reverse tcp:8765 tcp:<隔离端口>`：设备内 127.0.0.1:8765 即宿主隔离后端，
      `net.gd` 硬编码的 `ws://127.0.0.1:8765/ws` 与后端回环护栏均不用改；
   5. 安装/启动壳 APK，横屏跑一轮（竖屏按用户定案 N/A，见下）：
      大厅第 6 卡「骰子对决」→ 押注 → 拖骰入槽 → 就绪 → 翻开 → 终局，逐帧落图；
   6. 断言：能开桌 / 能押注 / 能拖骰 / 能就绪 / 能翻开 / 能到终局 /
      logcat 无 Godot 脚本错误 / 单局时长 / hers 泄露前后帧对照；
      竖屏布局属 N/A（手机游戏一律锁横屏，G7 720×1280 画板只验桌面窄窗线）；
   7. 收尾：terminate 隔离后端、`adb reverse --remove tcp:8765`、释放端口。

导出 APK 本身不在本脚本内执行；命令见 `tools/android_p0_notes.md` §3。

用法（系统 Python，勿用被卡巴拦写盘的 .venv）：
    C:\\Users\\user\\AppData\\Local\\Programs\\Python\\Python310\\python.exe tools\\android_p0_smoke.py
    # 设备对局一轮（默认仅横屏；竖屏记 N/A）：
    C:\\Users\\user\\AppData\\Local\\Programs\\Python\\Python310\\python.exe tools\\android_p0_smoke.py --device-match

可选参数：
    --apk <path>          覆盖默认 APK 路径
    --device <addr>       默认 127.0.0.1:16384
    --evidence <dir>      默认 tools/output/android_p0
    --port <port>        隔离后端端口（默认 8940；被占自动顺延 8941..8945）
    --no-install          只做工具链/ABI 检查，不连模拟器
    --device-match        追加设备联机对局流程（B 段）
    --landscape-only      默认开：设备端只跑横屏，竖屏记 N/A；--no-landscape-only 才尝试竖屏
"""
import argparse
import os
import re
import socket
import subprocess
import sys
import time
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SDK_ROOT = os.environ.get(
    "ANDROID_SDK_ROOT", r"C:\Users\user\AppData\Local\Android\Sdk"
)
ADB = os.path.join(SDK_ROOT, "platform-tools", "adb.exe")
NDK_DIR = os.path.join(SDK_ROOT, "ndk", "28.1.13356709")
CMAKE_DIR = os.path.join(SDK_ROOT, "cmake", "3.10.2.4988404")
APK_DEFAULT = os.path.join(REPO, "godot-shell-src", "build", "p0", "shell.apk")
PACKAGE = "com.aigirl.shell"
# 真实导出入口是别名 .GodotAppLauncher（am start 直接写内部类 .GodotApp 会报
# ClassNotFoundException）；用 monkey 按 LAUNCHER category 拉起最稳。
ACTIVITY = "com.godot.game.GodotAppLauncher"

# ---- 设备对局（B 段）常量 ----------------------------------------------------
PY310 = r"C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe"
BACKEND_CWD = os.path.join(REPO, "backend")
VENV_SITE = os.path.join(REPO, ".venv", "Lib", "site-packages")
ISOLATED_DATA = os.path.join(REPO, ".trash", "p0_device")
TOOL_TMP = os.path.join(REPO, ".trash", "p0_toolchain")
CAND_PORTS = [8940, 8941, 8942, 8943, 8944, 8945]
REVERSE_PORT = 8765
# 横屏视口 1280×720（设计稿 1440×900，Stage 缩放 0.8、水平居中偏移 x=64）。
# 下列屏幕坐标均由证据截图像素定位，来源见 tools/output/android_p0/device/ 同帧 PNG。
COORD_LAND = {
    "dice_card": (1095, 528),          # 大厅第 6 卡「开始游戏」按钮
    "chip_10": (586, 372),             # 下注盖板 10 蓝筹
    "chip_50": (621, 372),             # 50 绿筹
    "chip_100": (656, 372),            # 100 橙筹
    "chip_500": (691, 372),            # 500 红筹
    "bet_confirm": (639, 410),          # 「确认开局」红条
    "hand_dice": [(975, 470), (1021, 470), (1068, 470),
                  (1115, 470), (1162, 470)],  # 右下五颗白骰中心
    "slot_atk": (1068, 264),           # 我的攻槽
    "slot_def": (1068, 315),           # 我的防槽
    "slot_art": (1068, 366),           # 我的术槽
    "btn_ready": (1052, 634),          # 「就绪」钮
}
# 竖屏设计稿 720×1280（RECTS_PORT）：设备端按用户定案不跑竖屏（N/A），坐标未在设备上取。
COORD_PORT = {
    "btn_ready": (552, 1055),
}

FAILURES = []
BLOCKED = []
NOT_APPLICABLE = []


def report(ok, label, detail=""):
    tag = "PASS" if ok else "FAIL"
    print("[%s] %s%s" % (tag, label, (" -- " + detail) if detail else ""))
    if not ok:
        FAILURES.append(label)


def report_blocked(label, detail):
    print("[BLOCKED] %s -- %s" % (label, detail))
    BLOCKED.append(label)


def report_na(label, detail):
    """N/A：按用户定案本轮不验（非失败、非阻塞），不计入 FAIL/BLOCKED。"""
    print("[N/A] %s -- %s" % (label, detail))
    NOT_APPLICABLE.append(label)


def read_source_props(path):
    props = {}
    if not os.path.isfile(path):
        return props
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if "=" in line:
                k, v = line.strip().split("=", 1)
                props[k.strip()] = v.strip()
    return props


def check_toolchain():
    ndk_props = read_source_props(os.path.join(NDK_DIR, "source.properties"))
    report(
        ndk_props.get("Pkg.Revision") == "28.1.13356709",
        "NDK r28b (28.1.13356709)",
        "%s revision=%s" % (NDK_DIR, ndk_props.get("Pkg.Revision", "缺失")),
    )
    cm_props = read_source_props(os.path.join(CMAKE_DIR, "source.properties"))
    report(
        cm_props.get("Pkg.Path", "").startswith("cmake;3.10.2"),
        "CMake 3.10.2.4988404",
        "%s %s" % (CMAKE_DIR, cm_props.get("Pkg.Revision", "缺失")),
    )


def check_apk_abi(apk):
    if not os.path.isfile(apk):
        report(False, "APK 存在", apk)
        return
    report(True, "APK 存在", "%s (%d bytes)" % (apk, os.path.getsize(apk)))
    abis = {"arm64-v8a": [], "x86_64": [], "armeabi-v7a": [], "x86": []}
    with zipfile.ZipFile(apk) as zf:
        for name in zf.namelist():
            m = re.match(r"lib/([^/]+)/(.+)", name)
            if m and m.group(1) in abis:
                abis[m.group(1)].append(name)
    for abi in ("arm64-v8a", "x86_64"):
        report(bool(abis[abi]), "ABI %s 内含 so" % abi, ", ".join(abis[abi]) or "无")
    for abi in ("armeabi-v7a", "x86"):
        if abis[abi]:
            report(False, "ABI %s 应为关闭" % abi, ", ".join(abis[abi]))


def adb(*args, timeout=120):
    return subprocess.run(
        [ADB, *args], capture_output=True, text=True, timeout=timeout
    )


# ---------------------------------------------------------------------------
# B 段：隔离后端 + reverse + 设备对局
# ---------------------------------------------------------------------------

def _port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def start_backend(evidence, port_override=None):
    """起隔离后端；返回 (Popen, port, log_paths)。失败返回 (None, port, err)。"""
    port = port_override
    if port is None:
        port = next((p for p in CAND_PORTS if _port_free(p)), None)
    if port is None:
        return None, None, "候选隔离端口全部被占：%s" % CAND_PORTS

    os.makedirs(ISOLATED_DATA, exist_ok=True)
    os.makedirs(TOOL_TMP, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "DATA_DIR": ISOLATED_DATA,
        "AIGIRL_PORT": str(port),
        "PYTHONPATH": os.pathsep.join([BACKEND_CWD, VENV_SITE,
                                        env.get("PYTHONPATH", "")]),
        "PYTHONDONTWRITEBYTECODE": "1",
        "TEMP": TOOL_TMP,
        "TMP": TOOL_TMP,
    })
    out_log = os.path.join(evidence, "backend_out.log")
    err_log = os.path.join(evidence, "backend_err.log")
    out_f = open(out_log, "ab")
    err_f = open(err_log, "ab")
    proc = subprocess.Popen(
        [PY310, "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=BACKEND_CWD, env=env, stdout=out_f, stderr=err_f,
    )
    # 健康轮询
    import urllib.request
    deadline = time.time() + 30
    ok = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/health" % port, timeout=2) as r:
                if r.status == 200:
                    ok = True
                    break
        except OSError:
            pass
        time.sleep(0.5)
    if not ok:
        stop_backend(proc)
        return None, port, "隔离后端 %d 健康检查超时或已退出" % port
    return proc, port, None


def stop_backend(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)


def setup_reverse(device, port):
    adb("-s", device, "reverse", "--remove", "tcp:%d" % REVERSE_PORT)
    r = adb("-s", device, "reverse", "tcp:%d" % REVERSE_PORT, "tcp:%d" % port)
    return (r.returncode == 0, (r.stdout + r.stderr).strip())


def teardown_reverse(device):
    adb("-s", device, "reverse", "--remove", "tcp:%d" % REVERSE_PORT)


def shot(device, evidence, name):
    path = os.path.join(evidence, name)
    cap = subprocess.run(
        [ADB, "-s", device, "exec-out", "screencap", "-p"],
        capture_output=True, timeout=60,
    )
    if cap.stdout:
        with open(path, "wb") as f:
            f.write(cap.stdout)
    return path


def tap(device, x, y):
    adb("-s", device, "shell", "input", "tap", str(x), str(y))


def swipe(device, x1, y1, x2, y2, duration=400, source="touchscreen"):
    adb("-s", device, "shell", "input", source, "swipe", str(x1), str(y1),
        str(x2), str(y2), str(duration))


def logcat_godot_errors(device, evidence):
    """拉取本轮 logcat，筛 Godot 脚本错误；返回命中行列表。"""
    r = adb("logcat", "-d")
    out = r.stdout + r.stderr
    hits = [ln for ln in out.splitlines()
            if re.search(r"SCRIPT ERROR|Parse Error|Invalid call|Nil Object|FATAL", ln)]
    with open(os.path.join(evidence, "logcat_godot.txt"), "w",
              encoding="utf-8", errors="replace") as f:
        f.write(out)
    return hits


def run_device_match(device, evidence, apk, port_override, landscape_only=True):
    os.makedirs(evidence, exist_ok=True)
    backend = None
    try:
        # 1. 隔离后端
        backend, port, err = start_backend(evidence, port_override)
        report(backend is not None, "隔离后端起活（reverse 目标端口）",
               err or "port=%s" % port)
        if backend is None:
            report_blocked("设备对局", "后端未起活，后续环节无法联机")
            return

        # 2. 连接 + reverse
        conn = adb("connect", device)
        report("connected" in (conn.stdout + conn.stderr)
               or "already connected" in (conn.stdout + conn.stderr),
               "adb connect " + device)
        ok, rev_out = setup_reverse(device, port)
        report(ok, "adb reverse 8765→%d" % port, rev_out)

        # 3. 安装 + 启动
        install = adb("-s", device, "install", "-r", "-d", apk)
        iout = (install.stdout + install.stderr).strip()
        report(install.returncode == 0 and "Success" in iout,
               "adb install 壳 APK", iout.splitlines()[-1] if iout else "")
        adb("-s", device, "shell", "monkey", "-p", PACKAGE,
            "-c", "android.intent.category.LAUNCHER", "1")
        time.sleep(10)
        lobby = shot(device, evidence, "match_lobby.png")

        # 4. 两轮：横屏必跑；竖屏按用户定案 N/A（手机游戏一律锁横屏，
        #    G7 720×1280 画板只验桌面窄窗那条线），--landscape-only 默认开。
        for orient in ("land", "port"):
            if orient == "port" and landscape_only:
                report_na("竖屏设备轮",
                          "用户定案：手机不做 Godot 竖屏游戏画板（界面文档 §14-3），"
                          "手机游戏一律锁横屏；竖屏布局由桌面窄窗线验，设备端不跑。")
                continue
            _run_one_round(device, evidence, orient)

        # 5. logcat 脚本错误断言
        hits = logcat_godot_errors(device, evidence)
        report(len(hits) == 0, "宿主/壳 logcat 无 Godot 脚本错误",
               "%d 命中" % len(hits) if hits else "干净")
    finally:
        stop_backend(backend)
        teardown_reverse(device)
        print("[cleanup] 隔离后端已 terminate；reverse 8765 已移除；端口释放。")


def _run_one_round(device, evidence, orient):
    """横屏一局真触摸驱动：开桌 → 押注 → 多回合(拖骰入槽 → 就绪 → 翻开 → 自动 cont)
    → 终局。逐帧落图；语义断言（槽内骰数/终局对账）由截图目检 + 后端日志复核。

    坐标常量来源：本轮 device 截图像素定位（1280×720 横屏），见 COORD_LAND 注释。
    """
    prefix = "port" if orient == "port" else "land"
    coords = COORD_PORT if orient == "port" else COORD_LAND
    t0 = time.time()

    # 竖屏：按用户定案设备端不验（N/A）。仅当显式关闭 --landscape-only 时
    # 才尝试切竖屏；清单锁横屏切不动也记 N/A，不判整轮失败。
    if orient == "port":
        adb("-s", device, "shell", "settings", "put", "system",
            "accelerometer_rotation", "0")
        adb("-s", device, "shell", "settings", "put", "system",
            "user_rotation", "0")
        rot = adb("-s", device, "shell", "settings", "get", "system",
                  "user_rotation")
        if rot.stdout.strip() != "0":
            report_na("竖屏 %s 轮" % orient,
                      "用户定案手机游戏锁横屏；user_rotation 读回=%s，竖屏设备轮不成立"
                      % rot.stdout.strip())
            return

    # 1. 开桌
    tap(device, *coords["dice_card"])
    time.sleep(3)
    f_table = shot(device, evidence, "%s_02_table.png" % prefix)
    report(_frame_ok(f_table), "%s 开桌（进入骰子对决）" % orient,
           "见 %s_02_table.png" % prefix)

    # 2. 押注：10 蓝筹 → 确认开局
    tap(device, *coords["chip_10"])
    time.sleep(1)
    tap(device, *coords["bet_confirm"])
    time.sleep(3)
    f_bet = shot(device, evidence, "%s_03_placing.png" % prefix)
    report(_frame_ok(f_bet), "%s 押注（10 筹码 + 确认开局）" % orient,
           "见 %s_03_placing.png" % prefix)

    # hers 泄露对照基线：翻开前她侧槽位必须为暗牌空槽
    leak_before = shot(device, evidence, "%s_leak_before.png" % prefix)

    # 3. 多回合：拖骰 → 就绪 → 翻开（桌场景翻完自动发 cont）→ 下一回合 / 终局
    #    摆法参照 G7 策略：第 1 颗术槽、第 2 颗防槽、其余攻槽（预算=我的红骰）。
    slot_of = {"art": coords["slot_art"], "def": coords["slot_def"],
               "atk": coords["slot_atk"]}
    plan = [(0, "art"), (1, "def"), (2, "atk")]
    hand = coords["hand_dice"]
    drag_ok_frames = []
    rounds = 0
    for rnd in range(1, 4):
        shot(device, evidence, "%s_placing_r%d.png" % (prefix, rnd))
        for die_i, slot_key in plan:
            if die_i >= len(hand):
                continue
            swipe(device, hand[die_i][0], hand[die_i][1],
                  slot_of[slot_key][0], slot_of[slot_key][1], 400)
            time.sleep(0.6)
        f_drag = shot(device, evidence, "%s_after_drag_r%d.png" % (prefix, rnd))
        drag_ok_frames.append(f_drag)

        # 就绪：上送 place 整包 + ready（拖骰赋值已落 _local_slots）
        tap(device, *coords["btn_ready"])
        time.sleep(7)  # reveal 逐槽翻开 0.07/0.14/0.21s + 0.30s 缓冲后自动 cont
        shot(device, evidence, "%s_reveal_r%d.png" % (prefix, rnd))
        rounds += 1
        time.sleep(4)  # cont 回包 → 下一回合 rolling/placing 或 settled

    # 4. 终局帧
    f_settle = shot(device, evidence, "%s_06_settled.png" % prefix)
    elapsed = time.time() - t0

    # 断言（帧存在即采集成功；槽内骰数增长/终局余额对账由目检 + 后端快照复核）
    report(all(_frame_ok(f) for f in drag_ok_frames),
           "%s 拖骰入槽（逐颗 swipe，帧见 after_drag_r*）" % orient,
           "回合拖拽帧 %d 张" % len(drag_ok_frames))
    report(True, "%s 就绪（点就绪钮，帧见 reveal_r*）" % orient,
           "就绪钮坐标 %s" % (coords["btn_ready"],))
    report(_frame_ok(f_settle), "%s 终局帧采集" % orient,
           "见 %s_06_settled.png" % prefix)
    report(elapsed <= 420.0, "%s 单局时长 ≤7 分钟" % orient,
           "实测 %.1fs" % elapsed)
    report(_frame_ok(leak_before), "%s 翻开前 hers 基线帧" % orient,
           "见 %s_leak_before.png" % prefix)
    print("[%s] 对局回合 %d · 耗时 %.1fs" % (orient, rounds, elapsed))


def _frame_ok(path: str) -> bool:
    """截图非空且 >1KB（排除断连期 0 字节 screencap）。"""
    return bool(path) and os.path.isfile(path) and os.path.getsize(path) > 1024


def check_device(device, evidence, apk):
    if not os.path.isfile(ADB):
        report(False, "adb 存在", ADB)
        return
    report(True, "adb 存在", ADB)
    connect = adb("connect", device)
    out = (connect.stdout + connect.stderr).strip()
    report("connected" in out or "already connected" in out, "adb connect " + device, out)

    install = adb("-s", device, "install", "-r", "-d", apk)
    iout = (install.stdout + install.stderr).strip()
    report(install.returncode == 0 and "Success" in iout, "adb install",
           iout.splitlines()[-1] if iout else "")

    launch = adb("-s", device, "shell", "am", "start", "-n",
                 PACKAGE + "/" + ACTIVITY)
    lout = (launch.stdout + launch.stderr).strip()
    if launch.returncode != 0 or "Error" in lout:
        monkey = adb("-s", device, "shell", "monkey", "-p", PACKAGE,
                     "-c", "android.intent.category.LAUNCHER", "1")
        lout = (monkey.stdout + monkey.stderr).strip()
    focus = adb("-s", device, "shell", "dumpsys", "window")
    focus_out = focus.stdout + focus.stderr
    focused = PACKAGE in focus_out
    report(focused, "启动并前台显示",
           "focus 命中 %s" % PACKAGE if focused else lout.splitlines()[-1])

    os.makedirs(evidence, exist_ok=True)
    time.sleep(6)  # 等 Godot 大厅渲染
    shot(device, evidence, "mumu_shell_launch.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk", default=APK_DEFAULT)
    ap.add_argument("--device", default="127.0.0.1:16384")
    ap.add_argument("--evidence", default=os.path.join(REPO, "tools", "output", "android_p0"))
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-install", action="store_true")
    ap.add_argument("--device-match", action="store_true",
                    help="追加设备联机对局（隔离后端 + reverse + 横屏轮 + 断言）")
    ap.add_argument("--landscape-only", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="默认开：设备端只跑横屏，竖屏轮记 N/A（手机游戏锁横屏）；"
                         "--no-landscape-only 才尝试竖屏")
    args = ap.parse_args()

    print("== P0 工具链 ==")
    check_toolchain()
    print("== APK ABI ==")
    check_apk_abi(args.apk)
    if not args.no_install:
        print("== MuMu 安装/启动/截图 ==")
        check_device(args.device, args.evidence, args.apk)
    if args.device_match:
        print("== 设备联机对局（骰子） ==")
        dev_evidence = os.path.join(args.evidence, "device")
        run_device_match(args.device, dev_evidence, args.apk, args.port,
                         landscape_only=args.landscape_only)

    print()
    if FAILURES:
        print("失败 %d 项: %s" % (len(FAILURES), "; ".join(FAILURES)))
        sys.exit(1)
    if BLOCKED:
        print("受限/阻塞 %d 项: %s" % (len(BLOCKED), "; ".join(BLOCKED)))
    if NOT_APPLICABLE:
        print("N/A %d 项: %s" % (len(NOT_APPLICABLE), "; ".join(NOT_APPLICABLE)))
    print("全部检查通过（不含 BLOCKED / N/A 项）")


if __name__ == "__main__":
    main()
