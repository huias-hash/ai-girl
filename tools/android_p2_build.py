#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安卓 P2 后端上机：复跑构建 / 安装 / 自检 / 清理脚本（2026-12-09）。

流水线（每步可单独触发）：
  1. --wheels：Rust/pyo3 交叉编译 pydantic-core 双 ABI .so 并封 wheel（x86_64 / arm64-v8a，
     tag android_24_*）；sqlcipher3 本期未编，走明文私有库兜底。
  2. Gradle assembleDebug（Chaquopy 17.2 + Python 3.10，后端源码随 APK 打包）
  3. adb 连设备（默认 MuMu 127.0.0.1:16384）→ 安装 debug APK
  4. 启动 App → 抓 logcat（[p2] 自检标记）→ 机内回环探 8765 → 截图
  5. 清理：移除本线路 reverse、恢复 wifi/数据开关

红线（与 P2 定案一致）：
  - 不跑 启动.bat；不碰用户 8765 与真实 DATA_DIR；隔离反向用宿主 8938。
  - 零付费 LLM：模型不可达走兜底/报错，不做长对话收费测试。
  - 不杀用户进程；reverse 用完移除。

原生 wheel 现状（详见 tools/output/android_p2/报告.md）：
  - pydantic-core 2.33.2：已编双 ABI wheel，设备加载通过（PEP 738：显式链接 libpython3.10.so）。
  - sqlcipher3 0.6.4：未编。机内 AIGIRL_DB_ENCRYPT=0，stdlib sqlite3 明文写 App 私有目录；
    桌面加密路径一字未动。安卓一期整库加密未落地，下一步见报告 W2。
  - android/wheels/ 为本地轮子落点；Chaquopy pip 经 --find-links 取用。

常用：
  python tools/android_p2_build.py --build --install --selftest
  python tools/android_p2_build.py --cleanup
  python tools/android_p2_build.py --regression
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANDROID_DIR = REPO / "android"
SDK = os.environ.get("ANDROID_SDK_ROOT", r"C:\Users\user\AppData\Local\Android\Sdk")
ADB = Path(SDK) / "platform-tools" / "adb.exe"
JDK_HOME = os.environ.get("JAVA_HOME", r"C:\Program Files\Java\jdk-21")
PYTHON310 = os.environ.get("PYTHON310", r"C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe")

MUYU = "127.0.0.1:16384"
OUT_DIR = REPO / "tools" / "output" / "android_p2"
APK = ANDROID_DIR / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
WHEELS_DIR = ANDROID_DIR / "wheels"
PACKAGE = "com.aigirl.shell"
DEVICE_PORT = "8765"
REVERSE_HOST_PORT = "8938"  # 隔离：宿主 8938 → 设备 8765，不碰用户 8765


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


def connect(device):
    adb(["connect", device], check=False)
    time.sleep(1)
    adb(["devices"])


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
    print("APK：%s (%d bytes, %.2f MB)" % (
        APK, APK.stat().st_size, APK.stat().st_size / 1024 / 1024))


WHEEL_BUILD = WHEELS_DIR / "_build"
RUST_TARGETS = ["x86_64-linux-android", "aarch64-linux-android"]


def build_wheels():
    """编译 pydantic-core 双 ABI 交叉 .so 并封 wheel（依赖 Rust/NDK 环境，见报告 W1）。"""
    ps1 = WHEEL_BUILD / "build_pydantic.ps1"
    if not ps1.is_file():
        raise SystemExit("编译脚本缺失：%s" % ps1)
    for target in RUST_TARGETS:
        print("\n=== 编 pydantic-core %s ===" % target)
        run(["powershell", "-ExecutionPolicy", "Bypass", "-File", str(ps1), "-Target", target])
    pack = WHEEL_BUILD / "pack_wheels.py"
    print("\n=== 封 wheel ===")
    run([PYTHON310, str(pack)])
    wheel_inventory()


def install(device):
    connect(device)
    adb(["install", "-r", str(APK)])


def wheel_inventory():
    if not WHEELS_DIR.is_dir():
        return []
    wheels = sorted(p.name for p in WHEELS_DIR.iterdir() if p.suffix == ".whl")
    print("本地 wheel：%d 个" % len(wheels))
    for w in wheels:
        print("  - %s" % w)
    return wheels


def health_probe(device):
    """机内 nc 直连桩口（MuMu 宿主反向转发不稳，故走机内回环探测）。"""
    cmd = ("printf 'GET / HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n' | nc -w 3 127.0.0.1 %s"
           % DEVICE_PORT)
    proc = adb(["shell", cmd], check=False)
    body = (proc.stdout or "")
    ok = "200 OK" in body and '"status": "ok"' in body
    print("桩口探测：%s" % ("OK" if ok else "未通过"))
    return ok


def selftest(device):
    connect(device)
    adb(["logcat", "-c"])
    adb(["shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity"])
    time.sleep(8)
    # 全量 logcat 落盘 + 抽取关键行
    log = OUT_DIR / "logcat_p2.log"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dump = adb(["logcat", "-d", "-v", "brief"], check=False)
    log.write_text(dump.stdout or "", encoding="utf-8", errors="replace")
    key_lines = [ln for ln in (dump.stdout or "").splitlines()
                 if "[p2]" in ln or "python.stderr" in ln or "Traceback" in ln]
    print("\n".join(key_lines) if key_lines else "（无 [p2] / python.stderr 关键行）")
    health_probe(device)
    # 截图
    remote = "/sdcard/p2_selftest.png"
    adb(["shell", "screencap", "-p", remote])
    local = OUT_DIR / "02_selftest.png"
    adb(["pull", remote, str(local)])
    adb(["shell", "rm", remote])
    print("截图：%s" % local)


def restore_network(device):
    # 恢复 wifi / 数据开关；svc 在部分模拟器上会阻塞，失败仅记录不中断。
    adb(["shell", "svc", "wifi", "enable"], check=False)
    adb(["shell", "svc", "data", "enable"], check=False)


def cleanup(device):
    # 只清本线路反向映射；不碰其他线路端口。
    adb(["reverse", "--remove", f"tcp:{REVERSE_HOST_PORT}"], check=False)
    restore_network(device)
    print("清理完成：reverse 已移除，网络开关已恢复。")


def regression():
    """跑三条桌面回归（系统 Python310 + PYTHONPATH，零出网零 LLM）。"""
    env = os.environ.copy()
    tmp = OUT_DIR / "_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(tmp)
    env["TMP"] = str(tmp)
    env["TMPDIR"] = str(tmp)
    env["PYTHONPATH"] = str(REPO / "backend") + ";" + str(REPO / ".venv" / "Lib" / "site-packages")
    backend = REPO / "backend"
    for test in ("test_secret_provider.py", "test_db_crypto.py", "test_games.py"):
        print("\n=== %s ===" % test)
        run([PYTHON310, str(backend / "tests" / test)], cwd=backend, env=env)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wheels", action="store_true", help="编译 pydantic-core 双 ABI wheel")
    ap.add_argument("--build", action="store_true", help="gradle assembleDebug")
    ap.add_argument("--install", action="store_true", help="安装到设备")
    ap.add_argument("--selftest", action="store_true", help="启动自检 + 抓日志/探桩口/截图")
    ap.add_argument("--cleanup", action="store_true", help="移除 reverse、恢复网络")
    ap.add_argument("--regression", action="store_true", help="跑三条桌面回归单测")
    ap.add_argument("--device", default=MUYU)
    args = ap.parse_args()

    wheel_inventory()
    if args.cleanup:
        cleanup(args.device)
        return
    if args.regression:
        regression()
    if args.wheels:
        build_wheels()
    if args.build:
        build_gradle()
    if args.install:
        install(args.device)
    if args.selftest:
        selftest(args.device)


if __name__ == "__main__":
    main()
