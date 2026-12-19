# -*- coding: utf-8 -*-
"""发布安检：仓库与安装包都不许带 Key / 用户数据（2026-12-12 批C）。

起因（用户原话「语音识别不能看起来内置」）：仓库里其实没有 `sk-` 明文 Key，
`voice.asr.api_key` 在本机也是空串；但 `backend/asr.py` 会在 ASR 没配 Key 时
**运行时借用** `models.embedding.api_key`，界面又缺 ASR 面板，看起来像 Key 被封进安装包。
隐式借用已在批C 改成明示开关；本脚本负责把「仓库/安装包不含 Key」变成可自动验证的事实。

三件事：
  1. `scan_repo()`    —— 扫仓库里有文本（已跟踪 + 未跟踪但没被 .gitignore 的）文件的 Key 模式；
  2. `scan_artifacts()` —— 断言 `electron/dist`、`electron/resources` 里没有 `config.json`
     / `db.key` / `database.db`（用户数据只该在 `%APPDATA%\\ai-desktop-companion\\data`），
     并扫产物二进制里的 Key 模式；
  3. `--history`     —— 扫 `git log -p` 可见历史（只报告，**不重写历史**）。

跑法：
    python tools/check_no_secrets.py            # 仓库 + 产物（CI/构建前用）
    python tools/check_no_secrets.py --history  # 额外扫 git 历史（慢，出货前跑一次）
    python tools/check_no_secrets.py --repo     # 只扫仓库
退出码：0 = 干净；1 = 命中（命中行只打印前 200 字符，避免把 Key 又抄进日志）。
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "electron" / "dist"
RES = ROOT / "electron" / "resources"


def git_exe() -> str | None:
    """git 不一定在 PATH 上（本机装在 scoop shims），按常见位置兜底找。"""
    found = shutil.which("git")
    if found:
        return found
    cands = [
        Path(os.path.expanduser("~")) / "scoop" / "shims" / "git.exe",
        Path(r"C:\Program Files\Git\cmd\git.exe"),
        Path(r"C:\Program Files (x86)\Git\cmd\git.exe"),
        Path(r"C:\Program Files\Git\bin\git.exe"),
    ]
    for p in cands:
        if p.exists():
            return str(p)
    return None


# 只认「真 Key 形状」：真实 sk- Key 的正文是 32~64 位连续字母数字，不会带连字符单词，
# 所以测试用的 `sk-smoke-asr-key-0001` / `sk-embedding-test-0001` 不会被误报。
PATTERNS = [
    ("OpenAI/硅基/DeepSeek 风格 sk- Key", re.compile(r"sk-[A-Za-z0-9]{24,}")),
    ("OpenAI sk-proj Key", re.compile(r"sk-proj-[A-Za-z0-9_-]{20,}")),
    ("GitHub Token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("GitHub PAT", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("Slack Token", re.compile(r"xox[abp]-[A-Za-z0-9-]{10,}")),
    ("私钥文件", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
]

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
             ".pytest_cache", ".mypy_cache", "resources", ".idea", ".vscode"}
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".mp3", ".wav", ".ogg",
               ".mp4", ".webm", ".zip", ".7z", ".gz", ".exe", ".dll", ".pyd", ".so",
               ".dylib", ".ttf", ".otf", ".woff", ".woff2", ".db", ".godot", ".pck",
               ".bin", ".silk", ".pdf", ".pth", ".onnx", ".pt"}
MAX_BYTES = 4 * 1024 * 1024  # 单文件超过 4MB 当二进制跳过

# 用户数据三件套：只允许出现在 %APPDATA% 的数据目录里
FORBIDDEN_NAMES = {"db.key", "database.db", "config.json"}
# 运行时内置 Python 的 site-packages 里可能有同名的示例 config.json，不算泄漏
RUNTIME_ALLOW = ("resources" + os.sep + "python" + os.sep + "Lib" + os.sep).lower()

hits = []          # [(kind, where, snippet)]
checked_files = 0


def _looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def _scan_text(text: str, where: str) -> None:
    for label, pat in PATTERNS:
        for m in pat.finditer(text):
            start = max(0, m.start() - 40)
            snippet = text[start:m.end() + 20].replace("\n", " ")
            hits.append((label, where, snippet[:200]))


def _scan_file(path: Path, where: str) -> None:
    global checked_files
    try:
        if path.stat().st_size > MAX_BYTES:
            return
        data = path.read_bytes()
    except OSError:
        return
    if _looks_binary(data):
        return
    checked_files += 1
    _scan_text(data.decode("utf-8", "replace"), where)


def _tracked_files() -> list[Path]:
    """已跟踪 + 未跟踪但不被 .gitignore 忽略的文件（走 git；没有 git 就退化成遍历）。"""
    g = git_exe()
    if g:
        try:
            r = subprocess.run([g, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                               cwd=str(ROOT), capture_output=True)
            if r.returncode == 0:
                names = [n for n in r.stdout.decode("utf-8", "replace").split("\x00") if n]
                return [ROOT / n for n in names]
        except (OSError, ValueError):
            pass
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            out.append(Path(dirpath) / f)
    return out


def scan_repo(verbose: bool = True) -> int:
    files = _tracked_files()
    before = len(hits)
    for p in files:
        if p.suffix.lower() in SKIP_SUFFIX or not p.exists() or not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        if any(part in SKIP_DIRS for part in Path(rel).parts):
            continue
        _scan_file(p, rel)
    n = len(hits) - before
    if verbose:
        print(f"[仓库] 扫了 {checked_files} 个文本文件（共 {len(files)} 个候选），命中 {n} 处")
    return n


def scan_artifacts(verbose: bool = True) -> int:
    before = len(hits)
    for base in (DIST, RES):
        if not base.exists():
            if verbose:
                print(f"[产物] 跳过（不存在）：{base.relative_to(ROOT)}")
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            rel = str(p.relative_to(ROOT)).lower()
            if p.name in FORBIDDEN_NAMES and not rel.replace("/", os.sep).endswith(RUNTIME_ALLOW + p.name) \
                    and RUNTIME_ALLOW not in rel.replace("/", os.sep):
                hits.append(("用户数据文件混进产物", str(p.relative_to(ROOT)), p.name))
                continue
            if p.suffix.lower() == ".exe":
                try:
                    data = p.read_bytes()
                except OSError:
                    continue
                # 产物二进制里直接搜 Key 模式（安装包不该包含任何真 Key）
                for label, pat in PATTERNS:
                    m = pat.search(data.decode("latin-1"))
                    if m:
                        hits.append((f"产物二进制含{label}", str(p.relative_to(ROOT)), m.group(0)[:24] + "…"))
    n = len(hits) - before
    if verbose:
        print(f"[产物] 检查 electron/dist、electron/resources，命中 {n} 处")
    return n


def scan_history(verbose: bool = True) -> int:
    """扫 git 历史（只报告；绝不改写历史）。"""
    before = len(hits)
    g = git_exe()
    if not g:
        print("[历史] 没有 git，跳过")
        return 0
    try:
        r = subprocess.run([g, "log", "-p", "--all", "--no-color", "--unified=0", "--no-renames"],
                           cwd=str(ROOT), capture_output=True)
    except (OSError, ValueError):
        print("[历史] 没有 git，跳过")
        return 0
    if r.returncode != 0:
        print("[历史] git log 失败：" + r.stderr.decode("utf-8", "replace")[:200])
        return 0
    text = r.stdout.decode("utf-8", "replace")
    for i, line in enumerate(text.splitlines(), 1):
        if not line.startswith("+") or line.startswith("+++"):
            continue
        for label, pat in PATTERNS:
            if pat.search(line):
                hits.append((f"历史提交里的{label}", f"git log 第 {i} 行", line[:200]))
                break
    n = len(hits) - before
    if verbose:
        print(f"[历史] 扫 git log -p --all，命中 {n} 处（只报告，不重写历史）")
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description="发布安检：仓库与安装包不含 Key / 用户数据")
    ap.add_argument("--repo", action="store_true", help="只扫仓库")
    ap.add_argument("--history", action="store_true", help="额外扫 git 历史（只报告）")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    total = scan_repo(verbose=not a.quiet)
    if not a.repo:
        total += scan_artifacts(verbose=not a.quiet)
    if a.history:
        total += scan_history(verbose=not a.quiet)

    if total:
        print(f"\n✗ 命中 {total} 处，发布前必须处理：")
        for label, where, snippet in hits[:40]:
            print(f"  - [{label}] {where}\n      {snippet}")
        if len(hits) > 40:
            print(f"  …还有 {len(hits) - 40} 处")
        print("\n（历史命中只提示，不自动改写 git 历史；请人工判断是否需要轮换 Key。）")
        return 1
    if not a.quiet:
        print("\n✓ 干净：仓库与产物里没有 Key 形状的字符串，也没有 config.json / db.key / database.db")
    return 0


if __name__ == "__main__":
    sys.exit(main())
