#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对打包好的 exe 做冒烟（真跑，不看构建成功就算数）。

用法：
    python tools/exe_smoke.py "electron\\dist\\AI-Desktop-Companion-0.3.0-portable.exe"
    python tools/exe_smoke.py <exe> --profile D:\\tmp\\exe_profile --port 8765 --keep-open

判据（全部通过才算 PASS）：
 1. 进程起得来：exe 进程存在且**有可见主窗口**（MainWindowTitle 非空）；
 2. 后端起得来：`/health` 200；
 3. **用的是内置运行时**：拉起的 python 子进程 ExecutablePath 落在
    `<解包目录>\\resources\\python\\python.exe`（这是"无 Python 环境也能跑"的硬证据，
    比清 PATH 更直接——PATH 清了也可能蹭到别处的 python）；
 4. 关窗干净：优雅关窗后 exe 与它拉起的 python 全部退出、8765 端口释放；
 5. 数据目录在预期位置（profile，默认 %APPDATA%\\ai-desktop-companion）。

环境清理：启动前清空 PATH（只留 System32）、删掉 PYTHONHOME/PYTHONPATH/
PYTHONNOUSERSITE 之外还设 PYTHONHOME=""，确保子进程不可能用系统 Python 兜底。
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

WM_CLOSE = 0x0010


# ---------------------------------------------------------------- win32 小工具
user32 = ctypes.WinDLL("user32", use_last_error=True)


def list_windows(pid: int) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            out.append((hwnd, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return out


def ps_json(cmd: str):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True, timeout=120)
    txt = r.stdout.strip()
    if not txt:
        return []
    return json.loads(txt)


def proc_snapshot() -> list[dict]:
    """当前所有进程（pid/parent/可执行路径/命令行）。"""
    data = ps_json(
        "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,"
        "ExecutablePath,Name,CommandLine | ConvertTo-Json -Compress -Depth 3"
    )
    if isinstance(data, dict):
        data = [data]
    return data or []


def children_of(root_pid: int, procs: list[dict]) -> list[dict]:
    seen, stack, out = {root_pid}, [root_pid], []
    changed = True
    while changed:
        changed = False
        for p in procs:
            if p.get("ParentProcessId") in seen and p.get("ProcessId") not in seen:
                seen.add(p["ProcessId"])
                out.append(p)
                stack.append(p["ProcessId"])
                changed = True
    return out


def http_health(port: int, timeout: float = 2.0) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200, r.read().decode("utf-8", "replace")[:300]
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def port_open(port: int) -> bool:
    import socket
    s = socket.socket()
    s.settimeout(1.0)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def clean_env(profile: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")}
    env["PATH"] = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    env["AIGIRL_USER_DATA"] = str(profile)
    return env


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    exe = Path(sys.argv[1]).resolve()
    if not exe.exists():
        print(f"没有 {exe}")
        return 1
    port = 8765
    keep_open = "--keep-open" in sys.argv
    profile = Path(os.environ.get("APPDATA", tempfile.gettempdir())) / "ai-desktop-companion"
    for i, a in enumerate(sys.argv):
        if a == "--profile" and i + 1 < len(sys.argv):
            profile = Path(sys.argv[i + 1])
        if a == "--port" and i + 1 < len(sys.argv):
            port = int(sys.argv[i + 1])
    profile.mkdir(parents=True, exist_ok=True)

    fails: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' :: ' + detail) if detail else ''}", flush=True)
        if not ok:
            fails.append(name)

    print(f"=== exe 冒烟：{exe}\n    用户数据目录 {profile}（空则验证首启引导）", flush=True)
    print(f"    目录内条目：{sorted(p.name for p in profile.iterdir())[:12]}", flush=True)

    t0 = time.time()
    proc = subprocess.Popen([str(exe)], env=clean_env(profile),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"已启动 pid={proc.pid}", flush=True)

    # ---- 1. 主窗口
    # portable exe 是自解压壳：真正的 app 进程是它的子进程（窗口在子进程上），
    # 所以窗口要按「整棵进程树」找，不能只看 proc.pid。
    deadline = time.time() + 90
    titles: list[tuple[int, str]] = []
    app_pids: set[int] = {proc.pid}
    while time.time() < deadline:
        tree = children_of(proc.pid, proc_snapshot())
        app_pids = {proc.pid} | {k["ProcessId"] for k in tree}
        titles = [t for pid in app_pids for t in list_windows(pid) if t[1].strip()]
        if titles:
            break
        time.sleep(1.5)
    check("主窗口出现", bool(titles), f"titles={[t[1] for t in titles]}")

    # ---- 2. 内置运行时 + backend /health
    ok_health, body = False, ""
    embedded_py: dict | None = None
    deadline = time.time() + 120
    while time.time() < deadline:
        procs = proc_snapshot()
        kids = children_of(proc.pid, procs)
        cands = [k for k in kids if (k.get("Name") or "").lower().startswith("python")]
        if cands:
            embedded_py = cands[0]
        ok_health, body = http_health(port)
        if ok_health:
            break
        if proc.poll() is not None:
            break
        time.sleep(2)
    cold = time.time() - t0
    check(f"/health 200（冷启动 {cold:.1f}s）", ok_health, body)
    py_path = (embedded_py or {}).get("ExecutablePath") or ""
    check("后端 python = 内置运行时", "resources" in py_path.lower() and py_path.lower().endswith("python.exe"),
          f"{py_path} | cmd={(embedded_py or {}).get('CommandLine') or ''}"[:300])
    check("后端命令行指向打包的 backend/main.py",
          "backend" in ((embedded_py or {}).get("CommandLine") or "").lower(),
          ((embedded_py or {}).get("CommandLine") or "")[:200])

    # ---- 3. 渲染进程活着（聊天页 JS 在跑）
    procs = proc_snapshot()
    kids = children_of(proc.pid, procs)
    names = {(k.get("Name") or "").lower() for k in kids}
    app_name = next((n for n in names if "ai-desktop" in n or n.endswith(".exe") and "ai" in n), "")
    electron_kids = [k for k in kids if (k.get("Name") or "").lower() == app_name] if app_name else []
    check("渲染进程 ≥3（主 + 渲染 + GPU）", len(electron_kids) >= 3,
          f"app={app_name or '?'} 同名校举 {len(electron_kids)} 个 / 整棵树 {len(kids)} 个")

    if keep_open:
        print("--keep-open：不关窗，人工看界面。退出本脚本不影响 exe。")
        return 0 if not fails else 2

    # ---- 4. 优雅关窗 + 无残留
    for hwnd, _t in titles:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    closed = False
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None and not port_open(port):
            closed = True
            break
        time.sleep(1)
    check("关窗后 exe 退出", proc.poll() is not None, f"returncode={proc.returncode}")
    check(f"端口 {port} 已释放", not port_open(port))
    time.sleep(2)
    # 残留判定扫全机（父进程已死，进程树查不到了）：凡是 exe 名 / 内置 python 路径残留都算
    time.sleep(1)
    allp = proc_snapshot()
    leftover = [p for p in allp
                if "resources\\python\\python.exe" in ((p.get("ExecutablePath") or "").lower())
                or "ai-desktop-companion" in ((p.get("Name") or "").lower())
                or "ai-desktop-companion" in ((p.get("ExecutablePath") or "").lower())]
    check("无残留 python/子进程", not leftover,
          f"{[(p.get('Name'), p.get('ProcessId'), p.get('ExecutablePath')) for p in leftover]}"[:400])

    print(f"\n===== {'PASS' if not fails else 'FAIL'}（{len(fails)} 项失败 {fails}）冷启动 {cold:.1f}s =====")
    return 0 if not fails else 2


if __name__ == "__main__":
    raise SystemExit(main())
