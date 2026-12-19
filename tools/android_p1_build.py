#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安卓 P1 壳复跑构建 / 安装 / 截图脚本（2026-12-09）。

流水线（每步可单独跳过）：
  1. Godot headless 导出壳 PCK → android/app/src/main/assets/shell.pck
  2. Gradle assembleDebug（syncRenderer 任务随 preBuild 把 electron/renderer 拷进 assets）
  3. adb 连 MuMu（127.0.0.1:16384）→ 卸旧包 → 安装 debug APK
  4. 可选：起隔离后端 8937 + adb reverse（设备 127.0.0.1:8765 → 宿主 8937），启动 App 截三段图

红线（与 P1 定案一致）：
  - 不跑 启动.bat；不碰用户 8765 与真实 DATA_DIR；隔离后端 DATA_DIR 单独目录。
  - 零付费 LLM：后端不可达 / 无 API Key 时前端走兜底，不做长对话收费测试。
  - 不杀用户进程；adb reverse / forward 用完 --cleanup 移除。

常用：
  python tools/android_p1_build.py --build                 # 导出 pck + gradle 构建
  python tools/android_p1_build.py --start-backend --setup-reverse --install --shots
  python tools/android_p1_build.py --cleanup              # 移除 reverse / 停隔离后端
"""
import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANDROID_DIR = REPO / "android"
SDK = os.environ.get("ANDROID_SDK_ROOT", r"C:\Users\user\AppData\Local\Android\Sdk")
ADB = Path(SDK) / "platform-tools" / "adb.exe"
GODOT = os.environ.get("GODOT_BIN", r"C:\Users\user\scoop\shims\godot.exe")
JDK_HOME = os.environ.get("JAVA_HOME", r"C:\Program Files\Java\jdk-21")
PYTHON = os.environ.get("PYTHON310", r"C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe")

MUYU = "127.0.0.1:16384"
OUT_DIR = REPO / "tools" / "output" / "android_p1"
APK = ANDROID_DIR / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
PACKAGE = "com.aigirl.shell"
ISOLATED_DATA = REPO / "tools" / "android-p1" / "isolated-data"
ISOLATED_PORT = "8937"
REVERSE_PORT = "8765"
PID_FILE = REPO / "tools" / "android-p1" / "backend.pid"


def run(cmd, cwd=None, env=None, check=True):
    print("\n$ %s" % " ".join(str(c) for c in cmd))
    proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if proc.stdout:
        print(proc.stdout)
    if proc.stderr:
        print(proc.stderr)
    if check and proc.returncode != 0:
        raise SystemExit("命令失败：%s" % " ".join(str(c) for c in cmd))
    return proc


def adb(args, device=MUYU, check=True):
    return run([str(ADB), "-s", device] + args, check=check)


def export_pck():
    assets = ANDROID_DIR / "app" / "src" / "main" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    pck = assets / "shell.pck"
    run([GODOT, "--headless", "--path", str(REPO / "godot-shell-src"),
         "--export-pack", "Android", str(pck)])
    print("PCK 导出：%s (%d bytes)" % (pck, pck.stat().st_size))


def build_gradle():
    env = os.environ.copy()
    env["ANDROID_HOME"] = SDK
    env["ANDROID_SDK_ROOT"] = SDK
    env["JAVA_HOME"] = JDK_HOME
    wrapper = ANDROID_DIR / "gradlew.bat"
    run([str(wrapper), ":app:assembleDebug", "--no-daemon", "--console=plain"],
        cwd=ANDROID_DIR, env=env)
    if not APK.is_file():
        raise SystemExit("APK 未产出：%s" % APK)
    print("APK：%s (%d bytes)" % (APK, APK.stat().st_size))


def connect(device):
    adb(["connect", device], check=False)
    time.sleep(1)
    adb(["devices"])


def install(device):
    connect(device)
    # 旧包签名（P0 Godot 模板）与本包不一致，先卸再装。
    adb(["uninstall", PACKAGE], check=False)
    adb(["install", str(APK)])


def start_backend():
    """隔离后端：独立 DATA_DIR + 8937 端口，不碰 8765 / 真实库。"""
    ISOLATED_DATA.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["DATA_DIR"] = str(ISOLATED_DATA)
    env["AIGIRL_PORT"] = ISOLATED_PORT
    env["PYTHONPATH"] = str(REPO / "backend") + ";" + str(REPO / ".venv" / "Lib" / "site-packages")
    # 不传 AIGIRL_TOKEN 时后端不校验令牌；需要联调令牌则在环境里预设 AIGIRL_TOKEN。
    log = open(REPO / "tools" / "android-p1" / "backend-isolated.log", "ab")
    proc = subprocess.Popen(
        [PYTHON, "main.py"],
        cwd=REPO / "backend", env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    PID_FILE.write_text(str(proc.pid))
    print("隔离后端 PID=%s 端口=%s 日志=%s" % (proc.pid, ISOLATED_PORT,
          REPO / "tools" / "android-p1" / "backend-isolated.log"))
    time.sleep(4)


def stop_backend():
    if not PID_FILE.is_file():
        return
    pid = int(PID_FILE.read_text().strip())
    try:
        os.kill(pid, signal.SIGTERM)
        print("隔离后端已停 PID=%s" % pid)
    except ProcessLookupError:
        pass
    PID_FILE.unlink(missing_ok=True)


def setup_reverse(device):
    adb(["reverse", f"tcp:{REVERSE_PORT}", f"tcp:{ISOLATED_PORT}"])
    adb(["reverse", "--list"])


def cleanup(device):
    # 只移除本脚本建立的 reverse（8765→8937），不碰其他线路的端口映射。
    adb(["reverse", "--remove", f"tcp:{REVERSE_PORT}"], check=False)
    stop_backend()
    print("清理完成：本线路 reverse 已移除，隔离后端已停。")


def launch_app():
    adb(["shell", "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1"])


def screencap(name):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    remote = "/sdcard/%s.png" % name
    adb(["shell", "screencap", "-p", remote])
    adb(["pull", remote, str(OUT_DIR / (name + ".png"))])
    adb(["shell", "rm", remote])
    print("截图：%s" % (OUT_DIR / (name + ".png")))


def shots(device):
    connect(device)
    launch_app()
    time.sleep(8)
    screencap("p1_main_chat")
    # 底部 tab：游戏为第 2 个（720 宽五等分估算；坐标可按实机分辨率微调）。
    adb(["shell", "input", "tap", "216", "1230"])
    time.sleep(8)
    screencap("p1_game_landscape")
    adb(["shell", "input", "keyevent", "KEYCODE_BACK"])
    time.sleep(3)
    screencap("p1_back_chat")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true", help="导出 PCK + gradle 构建")
    ap.add_argument("--install", action="store_true", help="安装到 MuMu")
    ap.add_argument("--shots", action="store_true", help="启动并截三段图")
    ap.add_argument("--start-backend", action="store_true", help="起隔离后端 8937")
    ap.add_argument("--setup-reverse", action="store_true", help="adb reverse 设备 8765 → 宿主 8937")
    ap.add_argument("--cleanup", action="store_true", help="移除 reverse / forward 并停隔离后端")
    ap.add_argument("--device", default=MUYU)
    args = ap.parse_args()

    if args.cleanup:
        cleanup(args.device)
        return
    if args.start_backend:
        start_backend()
    if args.setup_reverse:
        setup_reverse(args.device)
    if args.build:
        export_pck()
        build_gradle()
    if args.install:
        install(args.device)
    if args.shots:
        shots(args.device)


if __name__ == "__main__":
    main()
