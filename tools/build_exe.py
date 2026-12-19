#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包 Windows 桌面版 exe（electron-builder + 内置 Python 运行时）。

为什么需要这个脚本：`electron-builder` 只能把 Electron 侧打进 exe；后端是独立
Python 进程（backend/main.py），装到没装 Python 的机器上会 ENOENT。于是必须先
在 `electron/resources/python/` 造一份**自带依赖的 embeddable 运行时**
（python310 embeddable + _pth 开 site + requirements 装进 Lib/site-packages），
再让 electron-builder 通过 extraResources 以 `resources/python` 带进安装包。

用法（在仓库根执行）：
    python tools/build_exe.py runtime    # 只组装内置运行时（幂等，--force 重做）
    python tools/build_exe.py verify     # 只校验运行时（清环境 import + 起后端 /health）
                                         # 先跑 tools/check_no_secrets.py（仓库/产物不含 Key 与用户数据）
    python tools/build_exe.py pack       # 只出包（nsis 安装版 + portable 免安装）
    python tools/build_exe.py all        # 三步连做

产物：electron/dist/AI-Desktop-Companion-<ver>-setup.exe / -portable.exe，
脚本末尾打印路径、体积、sha256。

注意：
- `electron/resources/python/` 与 `electron/dist/` 都不入库（.gitignore 已排）。
- 装依赖用**系统 Python 的 pip**（`.venv\\Scripts\\python.exe` 被卡巴拦写盘时，
  用它 pip install --target 会到处 PermissionError）。
- electron / electron-builder 走 npmmirror 镜像（ELECTRON_MIRROR 等），避免
  GitHub 拉 electron 二进制卡死。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ELECTRON = ROOT / "electron"
RES_PY = ELECTRON / "resources" / "python"
PY_VER = "3.10.11"
EMBED_NAME = f"python-{PY_VER.replace('.', '')}-embed-amd64.zip"  # python-3.10.11-embed-amd64.zip
EMBED_URLS = [
    # npmmirror 的 python 二进制镜像（国内最快，与 npmmirror 其它前缀同源）
    f"https://registry.npmmirror.com/-/binary/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip",
    f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip",
]
REQ = ROOT / "backend" / "requirements.txt"
PIP_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
NPMMIRROR = "https://registry.npmmirror.com"


def log(msg: str) -> None:
    print(f"[build_exe] {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dir_size(path: Path) -> tuple[int, int]:
    total = files = 0
    for p in path.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
            files += 1
    return total, files


# ---------------------------------------------------------------- 系统 Python
def find_system_python() -> str:
    """找一个**能跑 pip** 的解释器（不是要打包进 exe 的那个 embeddable）。"""
    cands = []
    if os.environ.get("AIGIRL_BUILD_PYTHON"):
        cands.append(os.environ["AIGIRL_BUILD_PYTHON"])
    for name in ("python", "python3"):
        p = shutil.which(name)
        if p:
            cands.append(p)
    cands.append(str(Path.home() / "AppData/Local/Programs/Python/Python310/python.exe"))
    cands.append(r"C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe")
    for c in cands:
        if not c or not Path(c).exists():
            continue
        try:
            r = subprocess.run([c, "-m", "pip", "--version"], capture_output=True, text=True, timeout=60)
        except Exception:
            continue
        if r.returncode == 0:
            return c
    raise SystemExit("找不到能跑 pip 的系统 Python（可设 AIGIRL_BUILD_PYTHON 指定）")


# ---------------------------------------------------------------- runtime
def download_embed(dst_zip: Path) -> str:
    last = ""
    for url in EMBED_URLS:
        try:
            log(f"下载 {url}")
            with urllib.request.urlopen(url, timeout=120) as r, dst_zip.open("wb") as f:
                shutil.copyfileobj(r, f)
            if dst_zip.stat().st_size < 5 * 1024 * 1024:
                last = f"{url} 体积异常 {dst_zip.stat().st_size}B"
                continue
            return url
        except Exception as e:  # noqa: BLE001 换下一个镜像
            last = f"{url} -> {e}"
            log(f"失败：{last}")
    raise SystemExit(f"embeddable 下载失败（试过 {len(EMBED_URLS)} 个源）：{last}")


def patch_pth() -> Path:
    """embeddable 的 ._pth 决定 sys.path：默认只含 zip 与当前目录且 site 被注释。

    不开 `import site` + 不加 `Lib\\site-packages`，pip --target 装进去的包
    一个都 import 不到（表现是 ModuleNotFoundError: fastapi）。
    """
    pths = list(RES_PY.glob("python*._pth"))
    if not pths:
        raise SystemExit(f"{RES_PY} 里找不到 python*._pth")
    pth = pths[0]
    lines = [ln.rstrip("\r\n") for ln in pth.read_text(encoding="utf-8").splitlines()]
    out = []
    has_sp = False
    for ln in lines:
        s = ln.strip()
        if s.lower() in ("#import site", "import site"):
            out.append("import site")
            continue
        if s.lower().replace("/", "\\") in ("lib\\site-packages", "lib/site-packages"):
            has_sp = True
        out.append(ln)
    if not has_sp:
        out.insert(1, "Lib\\site-packages")
    pth.write_text("\r\n".join(out) + "\r\n", encoding="utf-8")
    log(f"已改 {pth.name}: {out}")
    return pth


def build_runtime(force: bool = False) -> Path:
    if RES_PY.exists() and not force:
        size, n = dir_size(RES_PY)
        if (RES_PY / "python.exe").exists() and (RES_PY / "Lib" / "site-packages").is_dir() and n > 50:
            log(f"运行时已存在（{size / 1e6:.1f} MB / {n} 文件），跳过；--force 可重做")
            return RES_PY
    if RES_PY.exists():
        log("清理旧运行时")
        shutil.rmtree(RES_PY, ignore_errors=True)
    RES_PY.mkdir(parents=True, exist_ok=True)

    tmp_zip = Path(tempfile.gettempdir()) / EMBED_NAME
    src = download_embed(tmp_zip)
    log(f"解压 → {RES_PY}")
    with zipfile.ZipFile(tmp_zip) as z:
        z.extractall(RES_PY)
    patch_pth()

    py = find_system_python()
    sp = RES_PY / "Lib" / "site-packages"
    sp.mkdir(parents=True, exist_ok=True)
    cmd = [
        py, "-m", "pip", "install", "--target", str(sp),
        "--upgrade", "--no-warn-script-location",
        "--disable-pip-version-check", "-i", PIP_INDEX,
        "-r", str(REQ),
    ]
    log("装后端依赖：" + " ".join(cmd[:6]) + " -r backend/requirements.txt")
    r = subprocess.run(cmd)
    if r.returncode != 0:
        raise SystemExit("pip install --target 失败；若是 sqlcipher3 无 wheel，"
                         "改从 .venv\\Lib\\site-packages 复制 sqlcipher3* 与 DLL 后重试")
    size, n = dir_size(RES_PY)
    log(f"运行时就绪：{RES_PY}  {size / 1e6:.1f} MB / {n} 文件（源 {src}，zip sha256 {sha256(tmp_zip)[:16]}…）")
    return RES_PY


# ---------------------------------------------------------------- verify
def clean_env() -> dict:
    """清掉一切能让 embeddable 蹭到系统包的变量（PATH/PYTHONHOME/PYTHONPATH）。"""
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")}
    env["PATH"] = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
    env["PYTHONNOUSERSITE"] = "1"
    return env


def check_secrets() -> bool:
    """发布安检（批C）：仓库与产物不含 Key / 用户数据（见 tools/check_no_secrets.py）。

    只跑仓库 + 产物两段（`--history` 要扫全量 git log，出货前人工跑一次即可）。
    """
    script = ROOT / "tools" / "check_no_secrets.py"
    if not script.exists():
        log("没有 tools/check_no_secrets.py，跳过发布安检")
        return True
    r = subprocess.run([sys.executable, str(script)], cwd=str(ROOT))
    log(f"发布安检 exit={r.returncode}")
    return r.returncode == 0


def verify_runtime(port: int = 8931) -> bool:
    exe = RES_PY / "python.exe"
    if not exe.exists():
        raise SystemExit(f"没有 {exe}，先跑 runtime")
    env = clean_env()
    probe = (
        "import sys, json, os\n"
        "import fastapi, uvicorn, httpx, ddgs, jieba, PIL, sqlcipher3\n"
        "info = {'exe': sys.executable, 'prefix': sys.prefix, 'ver': sys.version.split()[0]}\n"
        "c = sqlcipher3.connect(':memory:')\n"
        "c.execute(\"PRAGMA key='k'\")\n"
        "c.execute('create table t(a)')\n"
        "c.execute('insert into t values (1)')\n"
        "info['sqlcipher_rows'] = c.execute('select count(*) from t').fetchone()[0]\n"
        "info['fastapi'] = fastapi.__version__\n"
        "print(json.dumps(info))\n"
    )
    r = subprocess.run([str(exe), "-c", probe], capture_output=True, text=True, env=env, cwd=str(RES_PY))
    log(f"import 探针 exit={r.returncode} stdout={r.stdout.strip()} stderr={r.stderr.strip()[:400]}")
    # 2026-12-12 批C 顺手修：原来拿 str(RES_PY) 去 in 探针 stdout，但 stdout 是 json.dumps
    # 的输出、反斜杠被转义成 `\\`，永远匹配不上 → 每次 verify 都在这里假失败。改成解析 JSON 比对路径。
    ok = False
    if r.returncode == 0:
        try:
            info = json.loads(r.stdout.strip().splitlines()[-1])
            ok = Path(info["exe"]).resolve() == exe.resolve()
        except Exception as e:  # noqa: BLE001
            log(f"解析 import 探针输出失败：{e}")
    if not ok:
        log("运行时自检失败")
        return False

    # 真起后端：隔离 DATA_DIR + 隔离端口，curl /health
    data_dir = Path(tempfile.gettempdir()) / "aigirl_exe_verify_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    benv = dict(env)
    benv.update({"DATA_DIR": str(data_dir), "AIGIRL_PORT": str(port)})
    log(f"起后端：{RES_PY / 'python.exe'} backend\\main.py  DATA_DIR={data_dir} port={port}")
    p = subprocess.Popen([str(exe), str(ROOT / "backend" / "main.py")], cwd=str(ROOT / "backend"),
                         env=benv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}/health"
    ok_health = False
    try:
        for _ in range(120):
            time.sleep(1)
            if p.poll() is not None:
                break
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:
                    body = resp.read().decode("utf-8", "replace")
                    log(f"/health {resp.status} {body[:200]}")
                    ok_health = resp.status == 200
                    break
            except Exception:
                continue
    finally:
        p.terminate()
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()
    log(f"后端自检 {'通过' if ok_health else '失败'}；退出码 {p.returncode}")
    return ok_health


# ---------------------------------------------------------------- pack
def pack() -> list[Path]:
    if not RES_PY.exists():
        raise SystemExit("没有 electron/resources/python，先跑 runtime")
    builder = ELECTRON / "node_modules" / ".bin" / "electron-builder.cmd"
    env = dict(os.environ)
    env.setdefault("ELECTRON_MIRROR", f"{NPMMIRROR}/-/binary/electron/")
    env.setdefault("ELECTRON_BUILDER_BINARIES_MIRROR", f"{NPMMIRROR}/-/binary/electron-builder-binaries/")
    env.setdefault("npm_config_registry", NPMMIRROR)
    if builder.exists():
        cmd = [str(builder)]
    else:
        cmd = ["npx", "--yes", "electron-builder@24"]
    cmd += ["--win", "nsis", "portable"]
    log("出包：" + " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(ELECTRON), env=env)
    if r.returncode != 0:
        raise SystemExit(f"electron-builder 失败 exit={r.returncode}")
    dist = ELECTRON / "dist"
    outs = sorted([p for p in dist.glob("*.exe")], key=lambda p: p.stat().st_mtime)
    meta = {"version": json.loads((ELECTRON / "package.json").read_text(encoding="utf-8"))["version"],
            "artifacts": [{"path": str(p), "bytes": p.stat().st_size, "sha256": sha256(p)} for p in outs]}
    (dist / "build-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for a in meta["artifacts"]:
        log(f"产物 {a['path']}  {a['bytes'] / 1e6:.1f} MB  sha256={a['sha256']}")
    return outs


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "all"
    force = "--force" in sys.argv
    if action in ("runtime", "all"):
        build_runtime(force=force)
    if action in ("verify", "all"):
        # 批C：先做发布安检（仓库/产物不含 Key 与用户数据），再做运行时自检
        if not check_secrets():
            return 3
        if not verify_runtime():
            return 2
    if action in ("pack", "all"):
        pack()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
