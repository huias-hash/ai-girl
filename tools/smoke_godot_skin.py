# -*- coding: utf-8 -*-
"""批二v2步3b 真 Electron 冒烟：Godot 壳「暖木牌桌final-v2」三主题 + 头像动态化。

用途（step9，范式沿用 step8 换肤冒烟）：
① 隔离开游戏窗 → 壳 iframe src 带 theme/primary 透传 → 壳真加载 →
   浅/深/暮三主题大厅截图（v2 稿语义块：ID 卡/缝线桌沿/点数胶囊）；
② 头像动态化断言：隔离 DATA_DIR 预置可分辨头像（品红 marker PNG → data/images/
   avatar_her.png，persona 快照默认 avatar=/images/avatar_her.png）→ 壳内她侧
   ID 卡头像位（layout idcard_her 块内 46px 框，框心=块位+(31,31)）像素采样：
   截图出现品红 ⇒ 壳完成 WS get_persona → GET /avatar/her → 解码成纹理全链路，
   非打包兜底图；三桌（blackjack/cardbattle/match3）下注界面同断言；
   marker 不可读时退化为"零错误+不白屏+请求发出"口径（本次有 marker，全量断言）。
③ 三桌下注截图：enterFromInvite('?game=') 直达 → 自动开局到 betting 即截
   （不打完整局——她回合会调真 LLM）。三游戏互为单例 Gate（残局挡别桌），
   故 21点/卡战/消除各用独立隔离 Electron 实例（串行、按 PID 树杀净），
   不做画布内点击，规避对局内状态污染。
④ 每实例宿主零 console error / 零 pageerror。

隔离（不碰真身）：临时 user-data-dir（单实例锁/数据库全隔离）+ AIGIRL_PORT=8799
（Electron 自拉隔离后端）+ CDP 9222；测完按 PID 树杀净并复核 8765 真身零接触。
截图落 需求/视觉稿/游戏UI_20260923/施工截图/step9-shell-{light,dark,dusk}.png、
step9-{blackjack,cardbattle,match3}-betting.png（供评审比对 final-v2/*.html）。

跑法：
  python tools/smoke_godot_skin.py   [--cdp 9222] [--api 8799]

依赖：pip install playwright pillow（连真实 Electron 只用 CDP）；electron/node_modules 已装。
OOPIF 说明：跨源壳 iframe 的 Playwright frames 不可见（批G 实测），壳加载以
CDP /json/list target URL 为准；截图对游戏窗整页截（OOPIF 在合成面里）；
像素采样坐标 = iframe rect（宿主 DOM 可读）× 拉伸比 × 截图 DPR。
"""

import argparse
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ELECTRON_DIR = ROOT / "electron"
ELECTRON_EXE = ELECTRON_DIR / "node_modules" / "electron" / "dist" / "electron.exe"
GAME_URL_MARK = "game/window.html"
MAIN_URL_MARK = "renderer/index.html"
SHELL_URL_MARK = "/godot/shell/index.html"
SHOT_DIR = ROOT / "需求" / "视觉稿" / "游戏UI_20260923" / "施工截图"

# 设计稿基准 1440×900（project.godot viewport；stretch=canvas_items + aspect=keep）
DESIGN_W, DESIGN_H = 1440.0, 900.0
# 她 ID 卡头像框心（逻辑坐标）：layout idcard_her 块位 + PanelContainer 左/上
# content_margin 8 + 46px 头像框心 23（id_card.gd AV=46，各桌/大厅 idcard_her 块同起点 44,82）
AV_CX, AV_CY = 44.0 + 31.0, 82.0 + 31.0
# marker 头像品红（与内置兜底 SVG 粉肤/砖红牌背完全不同色域）
MARKER_RGB = (255, 0, 255)

PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def port_free(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def wait_port_up(port, timeout, what):
    dead = time.time() + timeout
    while time.time() < dead:
        if not port_free(port):
            return True
        time.sleep(0.5)
    print(f"  [环境] {what} 端口 {port} 在 {timeout}s 内未就绪", file=sys.stderr)
    return False


def kill_tree(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True, text=True, errors="replace")


def pid_on_port(port):
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                         errors="replace").stdout or ""
    for line in out.splitlines():
        if f":{port}" in line and "LISTENING" in line.upper():
            parts = line.split()
            if parts and parts[-1].isdigit():
                return int(parts[-1])
    return None


def write_marker_png(path, w=64, h=64, rgb=MARKER_RGB):
    """纯 stdlib 写纯色 PNG（无 PIL 依赖）：隔离环境可分辨头像素材。"""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b""))


def place_marker_avatar(smoke):
    """隔离 DATA_DIR 预置可分辨头像 + 校验 persona 快照已配置 avatar 字段。

    persona 快照由后端启动即写（PersonaManager._ensure_snapshot，默认 avatar=
    /images/avatar_her.png）；文件本体在请求时才读（FileResponse），后端起来后
    放入即可，无需重启。返回 (文件就位, persona 配置的 avatar 字段值)。
    """
    data_dir = smoke.tmp / "data"
    img_path = data_dir / "images" / "avatar_her.png"
    write_marker_png(img_path)
    avatar_cfg = ""
    for pj in (data_dir / "personas").glob("*.json"):
        try:
            card = json.loads(pj.read_text(encoding="utf-8"))
        except Exception:   # noqa: BLE001
            continue
        avatar_cfg = str(card.get("avatar") or "")
        if avatar_cfg:
            break
    return img_path.exists(), avatar_cfg


class RealElectron:
    """拉起隔离 Electron（自带隔离后端），负责清理。同 smoke_godot_host.py 范式。"""

    def __init__(self, cdp_port, api_port):
        self.cdp_port = cdp_port
        self.api_port = api_port
        self.tmp = Path(tempfile.mkdtemp(prefix="aigirl-skin-smoke-"))
        self.log_path = self.tmp / "electron.log"
        self.proc = None

    def start(self):
        if not ELECTRON_EXE.exists():
            raise RuntimeError(
                f"找不到 Electron 可执行文件：{ELECTRON_EXE}\n"
                "先在 electron/ 下 npm install（或跑一次 启动.bat）")
        for p, what in ((self.cdp_port, "CDP 远程调试"), (self.api_port, "隔离后端")):
            if not port_free(p):
                raise RuntimeError(
                    f"端口 {p} 已被占用，无法用于{what}。"
                    f"换端口重跑：--cdp/--api，或先释放该端口。")
        env = dict(os.environ)
        env["AIGIRL_PORT"] = str(self.api_port)
        env.pop("NO_SPAWN_BACKEND", None)
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [str(ELECTRON_EXE), ".",
             f"--user-data-dir={self.tmp}",
             f"--remote-debugging-port={self.cdp_port}"],
            cwd=str(ELECTRON_DIR), env=env,
            stdout=self.log, stderr=subprocess.STDOUT)
        time.sleep(3)
        if self.proc.poll() is not None:
            raise RuntimeError(
                f"Electron 启动即退出（code={self.proc.poll()}），日志尾部：\n"
                + self.log_tail())
        if not wait_port_up(self.cdp_port, 60, "Electron CDP"):
            raise RuntimeError(
                f"Electron CDP 端口 {self.cdp_port} 未就绪，日志尾部：\n" + self.log_tail())
        dead = time.time() + 60
        while time.time() < dead:
            if (self.tmp / "backend.pid").exists() or (self.tmp / "data").exists():
                break
            if self.proc.poll() is not None:
                raise RuntimeError("Electron 启动后立刻退出（隔离自检阶段），日志尾部：\n"
                                   + self.log_tail())
            time.sleep(0.5)
        else:
            raise RuntimeError(
                "临时 user-data-dir 内未见 backend.pid/data——隔离未生效，已中止（日志尾部：\n"
                + self.log_tail() + "）")
        if not wait_port_up(self.api_port, 60, "隔离后端"):
            raise RuntimeError(
                f"隔离后端（AIGIRL_PORT={self.api_port}）未就绪，日志尾部：\n" + self.log_tail())
        print(f"  [环境] 隔离 Electron 已起：CDP={self.cdp_port} 后端={self.api_port} "
              f"user-data-dir={self.tmp}")

    def log_tail(self, n=25):
        try:
            self.log.flush()
            lines = self.log_path.read_text(encoding="utf-8", errors="replace"
                                            ).splitlines()
            return "\n".join(lines[-n:])
        except Exception as e:   # noqa: BLE001
            return f"(日志读取失败: {e})"

    def cleanup(self):
        if self.proc and self.proc.poll() is None:
            kill_tree(self.proc.pid)
            time.sleep(2)
        pid = pid_on_port(self.api_port)
        if pid:
            kill_tree(pid)
            time.sleep(1)
        leftover = pid_on_port(self.api_port)
        shutil.rmtree(self.tmp, ignore_errors=True)
        return leftover


def collect_host_errors(page, shell_base):
    """只收宿主页（非壳 iframe）的 console error / 全部 pageerror（同批G 口径）。"""
    errors = []
    active = [True]

    def on_console(m):
        if not active[0] or m.type != "error":
            return
        loc = ""
        try:
            loc = m.location or ""
            if isinstance(loc, dict):
                loc = loc.get("url", "")
        except Exception:   # noqa: BLE001
            loc = ""
        if loc and loc.startswith(shell_base):
            return
        errors.append(f"console.error: {m.text} @ {loc}")

    def on_pageerror(e):
        if active[0]:
            errors.append(f"pageerror: {e}")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    return errors, active


def wait_shell_url(smoke, want_sub, timeout=45):
    """等壳 iframe target URL 出现且含 want_sub（OOPIF 经 /json/list 可见）。"""
    shell_prefix = f"http://127.0.0.1:{smoke.api_port}{SHELL_URL_MARK}"
    dead = time.time() + timeout
    while time.time() < dead:
        try:
            raw = urllib.request.urlopen(
                f"http://127.0.0.1:{smoke.cdp_port}/json/list", timeout=3
            ).read().decode("utf-8", "replace")
            for t in json.loads(raw):
                url = str(t.get("url", ""))
                if t.get("type") in ("iframe", "page") and url.startswith(shell_prefix):
                    if want_sub in url:
                        return url
        except Exception:   # noqa: BLE001
            pass
        time.sleep(0.4)
    return None


def set_theme(game, theme, primary="peach"):
    """主窗 localStorage 写主题/主色 → 重载游戏窗 → 宿主重建 iframe src。"""
    game.evaluate(
        "([t, p]) => { localStorage.setItem('theme', t); localStorage.setItem('primary', p); }",
        [theme, primary])
    game.reload(wait_until="load", timeout=20000)


def avatar_magenta_in_shot(game, shot_path, min_px=25):
    """壳动态头像断言：截图里她 ID 卡头像位出现 marker 品红 ⇒ 后端取图链路打通。

    坐标链：宿主 DOM 读 #gw-godot iframe rect（铺满窗口）→ 内容 1440×900 等比
    （16:10 窗无 letterbox，仍按 min 兜底）→ 头像框心 (75,113) 逻辑坐标 →
    × 截图 DPR（png 宽 / CSS 宽）→ 品红像素计数。
    """
    try:
        from PIL import Image
    except ImportError:
        return False, "无 PIL，跳过像素断言"
    rect = game.evaluate(
        "() => { const r = document.getElementById('gw-godot').getBoundingClientRect();"
        " return [r.x, r.y, r.width, r.height, window.innerWidth]; }")
    ix, iy, iw, ih, css_w = (float(v) for v in rect)
    s = min(iw / DESIGN_W, ih / DESIGN_H)
    img = Image.open(shot_path).convert("RGB")
    dpr = img.width / css_w if css_w else 1.0
    cx, cy = (ix + AV_CX * s) * dpr, (iy + AV_CY * s) * dpr
    rad = 16.0 * s * dpr   # 框内 46px 头像实际绘制约 28~33 CSS px，取 16px 半径足够
    x0, x1 = max(0, int(cx - rad)), min(img.width, int(cx + rad) + 1)
    y0, y1 = max(0, int(cy - rad)), min(img.height, int(cy + rad) + 1)
    px = img.load()
    n = 0
    for yy in range(y0, y1):
        for xx in range(x0, x1):
            r, g, b = px[xx, yy]
            if r > 200 and b > 200 and g < 110:
                n += 1
    return n >= min_px, f"品红像素 {n}（阈值 {min_px}）@ 采样区 [{x0},{y0},{x1},{y1}] dpr={dpr:.2f}"


def open_game_window(ctx):
    """主窗真实 IPC 开游戏窗（同批G 路径），返回 (main_page, game_page)。"""
    main_page = None
    dead = time.time() + 30
    while time.time() < dead and not main_page:
        for pg in ctx.pages:
            if MAIN_URL_MARK in pg.url:
                main_page = pg
                break
        if not main_page:
            time.sleep(0.5)
    check("CDP 连上真 Electron 主窗口", main_page is not None,
          f"pages={[pg.url for pg in ctx.pages]}")
    if not main_page:
        raise RuntimeError("主窗口未找到，中止")
    with ctx.expect_page(timeout=30000) as page_info:
        main_page.evaluate("() => window.electronAPI.openGameWindow()")
    game = page_info.value
    dead = time.time() + 15
    while time.time() < dead and GAME_URL_MARK not in game.url:
        time.sleep(0.3)
    check("游戏窗真实开出", GAME_URL_MARK in game.url, game.url)
    return main_page, game


def run_instance_a(smoke, ctx, shot_prefix="step9"):
    """实例 A：三主题大厅 + 头像动态化主断言 + 21点下注。"""
    from playwright.sync_api import sync_playwright  # noqa: F401  （ctx 由调用方传入）

    shell_base = f"http://127.0.0.1:{smoke.api_port}{SHELL_URL_MARK}"
    marker_ok, avatar_cfg = place_marker_avatar(smoke)
    check("隔离头像素材就位（marker PNG + persona avatar 已配置）",
          marker_ok and avatar_cfg != "", f"marker={marker_ok} avatar_cfg={avatar_cfg!r}")

    _, game = open_game_window(ctx)
    errors, err_active = collect_host_errors(game, shell_base)

    # ---- 1) 缺省主题透传：localStorage 未设 → theme=light&primary=peach ----
    game.wait_for_selector("#gw-godot:not([hidden])", timeout=15000)
    src = game.evaluate("() => document.getElementById('gw-godot').src")
    check("iframe src 带主题透传参数（缺省 theme=light&primary=peach）",
          "theme=light" in src and "primary=peach" in src, src)

    # ---- 2) 浅色大厅：壳真加载 + v2 暖木视觉截图 + 动态头像断言 ----
    url = wait_shell_url(smoke, "theme=light")
    check("壳真加载进 iframe（CDP target）", url is not None, str(url))
    time.sleep(9)   # wasm 启动 + 字体/纹理就绪 + 后端快照首渲 + persona 取图
    shot = SHOT_DIR / f"{shot_prefix}-shell-light.png"
    game.screenshot(path=str(shot))
    check(f"浅色大厅截图（v2 暖木桌）：{shot.name}",
          shot.exists() and shot.stat().st_size > 30000,
          f"size={shot.stat().st_size if shot.exists() else 0}")
    ok, detail = avatar_magenta_in_shot(game, shot)
    check("大厅她侧 ID 卡动态头像已加载（品红 marker 上屏，非打包兜底图）", ok, detail)

    # ---- 3) dark / dusk 重载壳再截（P76 通道：localStorage → ?theme= 重载生效）----
    for theme in ("dark", "dusk"):
        set_theme(game, theme)
        url = wait_shell_url(smoke, f"theme={theme}")
        check(f"{theme} 重载：壳 URL 带 theme={theme}", url is not None, str(url))
        time.sleep(9)
        shot = SHOT_DIR / f"{shot_prefix}-shell-{theme}.png"
        game.screenshot(path=str(shot))
        check(f"{theme} 大厅截图：{shot.name}",
              shot.exists() and shot.stat().st_size > 30000,
              f"size={shot.stat().st_size if shot.exists() else 0}")

    # ---- 4) 邀约直达 21点（真 enterFromInvite 路径）→ 下注截图 + 动态头像 ----
    set_theme(game, "light")
    wait_shell_url(smoke, "theme=light")
    game.evaluate("() => enterFromInvite('blackjack')")
    url = wait_shell_url(smoke, "game=blackjack")
    check("邀约直达：壳 URL 带 game=blackjack", url is not None, str(url))
    time.sleep(16)   # 直达牌桌：wasm 启动 + WS 快照 + 自动开局到 betting
    shot = SHOT_DIR / f"{shot_prefix}-blackjack-betting.png"
    game.screenshot(path=str(shot))
    check(f"21点下注界面截图：{shot.name}",
          shot.exists() and shot.stat().st_size > 30000,
          f"size={shot.stat().st_size if shot.exists() else 0}")
    ok, detail = avatar_magenta_in_shot(game, shot)
    check("21点她侧 ID 卡动态头像已加载（品红 marker 上屏）", ok, detail)

    # ---- 5) 宿主零 console error / 零 pageerror ----
    time.sleep(1.0)
    err_active[0] = False
    check("实例A 宿主零 console error / 零 pageerror", not errors, str(errors[:4]))


def run_table_instance(smoke, ctx, game_kind, shot_name):
    """实例 B/C：独立隔离后端（无残局挡别桌）→ 邀约直达 → 下注截图 + 头像断言。"""
    shell_base = f"http://127.0.0.1:{smoke.api_port}{SHELL_URL_MARK}"
    place_marker_avatar(smoke)
    _, game = open_game_window(ctx)
    errors, err_active = collect_host_errors(game, shell_base)
    game.wait_for_selector("#gw-godot:not([hidden])", timeout=15000)
    game.evaluate(f"() => enterFromInvite('{game_kind}')")
    url = wait_shell_url(smoke, f"game={game_kind}")
    check(f"邀约直达：壳 URL 带 game={game_kind}", url is not None, str(url))
    time.sleep(16)   # wasm 启动 + WS 快照 + 自动开局到 betting
    shot = SHOT_DIR / shot_name
    game.screenshot(path=str(shot))
    check(f"{game_kind} 下注界面截图：{shot.name}",
          shot.exists() and shot.stat().st_size > 30000,
          f"size={shot.stat().st_size if shot.exists() else 0}")
    ok, detail = avatar_magenta_in_shot(game, shot)
    check(f"{game_kind} 她侧 ID 卡动态头像已加载（品红 marker 上屏）", ok, detail)
    time.sleep(1.0)
    err_active[0] = False
    check(f"实例[{game_kind}] 宿主零 console error / 零 pageerror", not errors,
          str(errors[:4]))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:   # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--cdp", default="9222", help="Electron 远程调试端口（默认 9222）")
    ap.add_argument("--api", default="8799", help="隔离后端端口（默认 8799）")
    args = ap.parse_args()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)

    flows = [
        ("实例A 大厅三主题+21点", run_instance_a),
        ("实例B 卡牌战斗", lambda sm, ctx: run_table_instance(
            sm, ctx, "cardbattle", "step9-cardbattle-betting.png")),
        ("实例C 消除战斗", lambda sm, ctx: run_table_instance(
            sm, ctx, "match3", "step9-match3-betting.png")),
    ]
    exit_code = 0
    for label, flow in flows:
        smoke = RealElectron(int(args.cdp), int(args.api))
        print(f"\n======== {label}（CDP={args.cdp} 后端={args.api}）========")
        try:
            smoke.start()
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{smoke.cdp_port}")
                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                flow(smoke, ctx)
                browser.close()
        except Exception:   # noqa: BLE001
            traceback.print_exc()
            if smoke.proc:
                print("---- Electron 日志尾部 ----\n" + smoke.log_tail(), file=sys.stderr)
            exit_code = 1
        finally:
            leftover = smoke.cleanup()
            still_user = pid_on_port(8765)
            print(f"[清理] 隔离端口 {smoke.api_port} 残留监听："
                  f"{'PID ' + str(leftover) if leftover else '无（已杀净）'}；"
                  f"真身 8765：{'仍在（PID ' + str(still_user) + '，未触碰）' if still_user else '本就未运行'}")

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        exit_code = 1
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
