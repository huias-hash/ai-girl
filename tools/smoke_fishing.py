# -*- coding: utf-8 -*-
"""G6 批7 真启动冒烟：钓鱼对决（fishing）全链路（范式照抄 smoke_pachinko.py）。

四条通道（详设 §11 冒烟段）：
① 隔离 Electron 开游戏窗：壳 iframe 真加载（src 带 token/vol 契约）→ 三主题大厅
   截图 → 五卡大厅像素核对（3+2 阵型：21点/卡战/消除/弹珠对决/钓鱼对决，G6批5
   重排稿位）→ 大厅卡点击进桌（自动开局）→ 邀约直达（?game=fishing）→ betting
   桌面截图（湖面暗色像素 + 她卡头像 marker）。
② python WS 客户端连隔离后端（token 取自游戏窗查询串=main.js 注入口径）：完整打
   一局 game_start → game_bet（彩头 sidepot 开押）→ 5 回合（R1 故意 t_ms=0 抢跳
   =空竿路径；R2~R5 咬口时刻表真咬 T 提竿中钩 → reel landed 档内时长）→ settled；
   断言 performing 剧本隐私（无 seed/weight_kg，bite_schedule 带 real）/ reeling
   bite_schedule 收起 + size_tier 公开 / 总分累计对账 / 余额对账（含彩头 her_stake）
   / her_purse 彩头三态映射 / transactions 流水（tx_type=game_fishing_settle）/
   game_rounds 审计（她 pick_zone×5 全 fallback=1 + rod_result×5 / settle×1）/
   game_sessions 终态 / 单局纯对局时长 ≤6min。
   ※ fishing 特有：壳在 performing/reeling 相恢复会补发动作（自动 miss/本地收竿
   发 reel），壳截图只在 betting/settled 被动相取，防双客户端互踩。
③ headless 场景驱动（godot-shell-src/_test_fishing_live.gd，独立无 token 后端
   8931）：程序化下注/选区卡三原语真点（右键+触摸轮换）/剧本时间轴推进/R1 真咬窗
   关闭自动补发 miss/R2~R5 真咬提竿大字/遛鱼按住收线 bang-bang 控带/入护鱼卡/
   settled 终局/玩法浮层/残局 Gate/回大厅——真点等价，全程无脚本错误。
④ 全程宿主零 console error / 零 pageerror。

隔离（不碰真身 8765）：临时 user-data-dir + AIGIRL_PORT=8798（Electron 自拉隔离后端，
随机 token）+ CDP 9223；headless 段独立 DATA_DIR + 8931 无 token 后端。结束按 PID 树
杀净并复核真身。测试全程零出网（无 LLM key → 她的选区走 fallback）。

跑法：
  python tools/smoke_fishing.py [--cdp 9223] [--api 8798] [--headless 8931]

依赖：pip install playwright pillow websockets；electron/node_modules 已装。
OOPIF 说明同 pachinko 冒烟：壳 iframe 截图对游戏窗整页截；像素坐标 = iframe rect ×
拉伸比 × 截图 DPR。钓鱼桌画板 1440×900 = 壳视口 1:1（批4 定案），无舞台缩放。
"""

import argparse
import asyncio
import json
import os
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ELECTRON_DIR = ROOT / "electron"
ELECTRON_EXE = ELECTRON_DIR / "node_modules" / "electron" / "dist" / "electron.exe"
BACKEND_DIR = ROOT / "backend"
GODOT_EXE = "C:/Users/user/scoop/apps/godot/4.7.2/godot.exe"
SHELL_SRC = ROOT / "godot-shell-src"
GAME_URL_MARK = "game/window.html"
MAIN_URL_MARK = "renderer/index.html"
SHELL_URL_MARK = "/godot/shell/index.html"
# 截图输出=系统临时目录（勿写回 需求/视觉稿/施工截图/——那里是历史定稿工件，
# 每次冒烟重拍会造成工作树恒脏，2026-10-05 定案迁移）
SHOT_DIR = Path(tempfile.gettempdir()) / "smoke_fishing_shots"
SHOT_DIR.mkdir(parents=True, exist_ok=True)

# 设计稿基准（project.godot viewport；stretch=canvas_items + aspect=keep）
DESIGN_W, DESIGN_H = 1440.0, 900.0
# 大厅卡语义块（LobbyLayout.RECTS；G6批5 五卡 3+2 重排——行1 三卡 84/514/944，
# 行2 双卡 299/729，推导见 lobby_layout.gd 头注）
LOBBY_CARDS = {
    "card_21": (84.0, 220.0, 412.0, 210.2),
    "card_cardbattle": (514.0, 220.0, 412.0, 210.2),
    "card_match3": (944.0, 220.0, 412.0, 210.2),
    "card_pachinko": (299.0, 448.2, 412.0, 204.0),
    "card_fishing": (729.0, 448.2, 412.0, 204.0),
}
# 她 ID 卡头像框心（设计坐标）：idcard_her 均在 (44,82)+31（大厅与钓鱼桌同稿位，
# 钓鱼桌画板 1440×900=视口 1:1 无舞台缩放；IdCard 头像框 46×46 → 框心=卡原点+(31,31)）
AV_LOBBY = (44.0 + 31.0, 82.0 + 31.0)
AV_TABLE = AV_LOBBY
# 湖面暗色核对点（fishing_layout water [54,166,1332,550] 下段中心；湖面渐变底
# ≈felt_outer×#0e2226 混色，暗绿；红白浮漂/鱼影/芦苇均不在该采样邻域）
WATER_PROBE = (720.0, 620.0)
# 遛鱼时长界（backend/games/fishing.py REEL.duration_bounds_ms；reel landed 上报取中值；
# 10-16 拉扯加长：S≈20s/M≈30s/L≈45s/XL≈90s 基准，界放宽到 3s~5min 级防磨蹭误杀）
REEL_BOUNDS = {"S": (3000, 120000), "M": (4000, 180000),
               "L": (5000, 240000), "XL": (6000, 300000)}
# 五回合钓区（R1 抢跳空竿路径；R2~R5 真咬提竿+遛鱼入护）
WS_ZONES = ["shallow", "reed", "shallow", "deep", "shallow"]
BET = 100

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
    path.parent.mkdir(parents=True, exist_ok=True)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b""))


def place_marker_avatar(data_dir):
    """隔离 DATA_DIR 预置可分辨头像 + 校验 persona 快照已配置 avatar（skin 冒烟同款）。"""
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
    """拉起隔离 Electron（自带隔离后端），负责清理。同 smoke_godot_skin.py 范式。"""

    def __init__(self, cdp_port, api_port):
        self.cdp_port = cdp_port
        self.api_port = api_port
        self.tmp = Path(tempfile.mkdtemp(prefix="aigirl-fishing-smoke-"))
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
                    "换端口重跑：--cdp/--api，或先释放该端口。")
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
                f"隔离后端（AIGIRL_PORT={self.api_port}）未就绪，Electron 日志尾部：\n"
                + self.log_tail())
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


class HeadlessBackend:
    """Part C 用：直接拉起无 token 隔离后端（独立 DATA_DIR），Godot headless 连它。"""

    def __init__(self, port):
        self.port = port
        self.tmp = Path(tempfile.mkdtemp(prefix="aigirl-fishing-headless-"))
        self.log_path = self.tmp / "backend.log"
        self.proc = None

    def start(self):
        if not port_free(self.port):
            raise RuntimeError(f"端口 {self.port} 已被占用，换 --headless 重跑。")
        env = dict(os.environ)
        env["DATA_DIR"] = str(self.tmp)
        env["AIGIRL_PORT"] = str(self.port)
        env.pop("AIGIRL_TOKEN", None)   # 无 token：Godot headless 裸连（net.gd 无 JS 注入口）
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "main.py"], cwd=str(BACKEND_DIR), env=env,
            stdout=self.log, stderr=subprocess.STDOUT)
        if not wait_port_up(self.port, 60, "无 token 隔离后端"):
            raise RuntimeError("无 token 隔离后端未就绪，日志尾部：\n" + self.log_tail())
        # persona 快照（启动即写）就绪后预置可分辨头像，走完整取图链路
        ok, cfg = place_marker_avatar(self.tmp / "data")
        print(f"  [环境] 无 token 隔离后端已起：port={self.port} DATA_DIR={self.tmp} "
              f"(marker={ok}, avatar_cfg={cfg!r})")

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
        pid = pid_on_port(self.port)
        if pid:
            kill_tree(pid)
            time.sleep(1)
        leftover = pid_on_port(self.port)
        shutil.rmtree(self.tmp, ignore_errors=True)
        return leftover


def collect_host_errors(page, shell_base):
    """按来源分拣 console error / pageerror：宿主页（非壳）与壳 iframe（index.js）。

    壳侧脚本错误会被 Godot wasm 以 location=index.js 上报——按 /godot/shell/
    路径整段排除到壳侧（pachinko 冒烟同款）。"""
    host, shell = [], []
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
        entry = f"console.error: {m.text} @ {loc}"
        if "/godot/shell/" in loc:
            shell.append(entry)
        else:
            host.append(entry)

    def on_pageerror(e):
        if active[0]:
            host.append(f"pageerror: {e}")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    return host, shell, active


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
    """游戏窗 localStorage 写主题 → 重载 → 宿主重建 iframe src（P76 通道）。"""
    game.evaluate(
        "([t, p]) => { localStorage.setItem('theme', t); localStorage.setItem('primary', p); }",
        [theme, primary])
    game.reload(wait_until="load", timeout=20000)


def open_game_window(ctx):
    """主窗真实 IPC 开游戏窗（批G 路径），返回 (main_page, game_page)。"""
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
    check("游戏窗真实开出（main.js 建窗+查询串注入）", GAME_URL_MARK in game.url,
          game.url)
    return main_page, game


# ============================================================
# 像素断言（截图与数据分离：坐标=iframe rect×拉伸比×截图 DPR）
# ============================================================
def _shot_geometry(game):
    """iframe rect（铺满窗口）与 CSS 宽（DPR 基准）。"""
    rect = game.evaluate(
        "() => { const r = document.getElementById('gw-godot').getBoundingClientRect();"
        " return [r.x, r.y, r.width, r.height, window.innerWidth]; }")
    return tuple(float(v) for v in rect)   # ix, iy, iw, ih, css_w


def design_to_px(game, img, dx, dy):
    """设计坐标(1440×900) → 截图像素坐标。"""
    ix, iy, iw, ih, css_w = _shot_geometry(game)
    s = min(iw / DESIGN_W, ih / DESIGN_H)
    dpr = img.width / css_w if css_w else 1.0
    ox = ix + (iw - DESIGN_W * s) / 2.0   # aspect=keep 无黑边，兜底 letterbox
    oy = iy + (ih - DESIGN_H * s) / 2.0
    return (ox + dx * s) * dpr, (oy + dy * s) * dpr, s * dpr


def count_px(img, cx, cy, rad, pred):
    """以 (cx,cy) 为心 rad 为半径的方形区内统计满足 pred(r,g,b) 的像素数。"""
    px = img.load()
    x0, x1 = max(0, int(cx - rad)), min(img.width, int(cx + rad) + 1)
    y0, y1 = max(0, int(cy - rad)), min(img.height, int(cy + rad) + 1)
    n = 0
    for yy in range(y0, y1):
        for xx in range(x0, x1):
            if pred(*px[xx, yy]):
                n += 1
    return n


def magenta_in_region(game, img, region, min_px=25):
    """region(设计坐标 box x0,y0,x1,y1) 内找 marker 品红 ⇒ /avatar/her 取图链路上屏。"""
    x0, y0, x1, y1 = region
    ax0, ay0, k = design_to_px(game, img, x0, y0)
    ax1, ay1, _ = design_to_px(game, img, x1, y1)
    px = img.load()
    X0, Y0 = max(0, int(ax0)), max(0, int(ay0))
    X1, Y1 = min(img.width, int(ax1)), min(img.height, int(ay1))
    n = 0
    bx0 = by0 = 10 ** 9
    bx1 = by1 = -1
    for yy in range(Y0, Y1):
        for xx in range(X0, X1):
            r, g, b = px[xx, yy]
            if r > 200 and b > 200 and g < 110:
                n += 1
                bx0, by0 = min(bx0, xx), min(by0, yy)
                bx1, by1 = max(bx1, xx), max(by1, yy)
    bbox = f"({bx0},{by0})-({bx1},{by1})" if n else "无"
    detail = (f"品红像素 {n}（阈值 {min_px}）bbox={bbox} "
              f"region_px=({X0},{Y0},{X1},{Y1}) k={k:.2f}")
    return n >= min_px, detail


# 卡面板/色带颜色判别（light 主题 token：panel ffffff，strap e8746a/4a7fd4/3d9a6c/e2b94e/c98a1b）
_IS_PANEL = lambda r, g, b: r > 230 and g > 230 and b > 225            # noqa: E731
_IS_PINK = lambda r, g, b: r > 195 and 80 < g < 160 and 70 < b < 150   # noqa: E731
_IS_BLUE = lambda r, g, b: r < 130 and 95 < g < 175 and b > 175        # noqa: E731
_IS_GREEN = lambda r, g, b: r < 120 and g > 125 and 75 < b < 150       # noqa: E731
_IS_GOLD = lambda r, g, b: r > 195 and 145 < g < 220 and b < 130       # noqa: E731


def card_pixels(game, img, rect_key):
    """大厅卡语义块的 (panel 中心白像素, strap 色带像素) 计数。"""
    x, y, w, h = LOBBY_CARDS[rect_key]
    cx, cy, k = design_to_px(game, img, x + w / 2, y + h / 2 + 10)
    panel = count_px(img, cx, cy, min(w, h) * 0.28 * k, _IS_PANEL)
    sx, sy, _ = design_to_px(game, img, x + w / 2, y + 2.5)
    strap = sum(count_px(img, sx, sy, (w / 2 - 20) * k, pred)
                for pred in (_IS_PINK, _IS_BLUE, _IS_GREEN, _IS_GOLD))
    return panel, strap


# ============================================================
# WS 客户端（完整一局 E2E；token=main.js 注入游戏窗查询串的一次性令牌）
# ============================================================
async def _ws_run(port, token, steps):
    """steps:
      ("wait_push", phase|None, timeout)   收下一个 game_state（可校验 phase）
      ("drain_active", bool, timeout)      一直收到 active==bool 的状态为止（清堆积）
      ("drain_phase", phase, timeout)      一直收到 phase==phase 的状态为止
      ("wait_her", None, timeout)          一直收到 rod 相且她已选区（her_zone 非空）
      ("wait_last", no, timeout)           一直收到回合 no 闭合（last_round.no==no）
      ("send", type, payload) / ("capture", key) / ("clock", key)
    error 消息计入 out["errors"]；旁路消息（台词/系统/头像）只跳过。"""
    import websockets
    uri = f"ws://127.0.0.1:{port}/ws?token={token}"
    out = {"states": [], "marks": {}, "errors": [], "elapsed": 0.0}
    async with websockets.connect(uri, open_timeout=10) as ws:
        t0 = time.perf_counter()

        async def next_state(timeout):
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    raw = await asyncio.wait_for(
                        ws.recv(), timeout=max(0.05, deadline - time.time()))
                except asyncio.TimeoutError:
                    return None
                m = json.loads(raw)
                mtype = m.get("type")
                if mtype == "error":
                    out["errors"].append(m.get("payload"))
                    continue
                if mtype != "game_state":
                    continue   # game_comment/chat_system/persona/settings 等旁路消息
                p = m.get("payload") or {}
                out["states"].append(p)
                return p
            return None

        for st in steps:
            kind = st[0]
            if kind == "send":
                await ws.send(json.dumps({"type": st[1], "payload": st[2]}))
            elif kind in ("wait_push", "drain_active", "drain_phase",
                          "wait_her", "wait_last"):
                deadline = time.time() + st[2]
                p = None
                while time.time() < deadline:
                    p = await next_state(max(0.05, deadline - time.time()))
                    if p is None:
                        break
                    if kind == "wait_push":
                        break
                    if kind == "drain_active" \
                            and bool(p.get("active")) == bool(st[1]):
                        break
                    # settled/abandoned 快照 active=False（对局已终态），只按 phase 认
                    if kind == "drain_phase" \
                            and str(p.get("phase", "")) == st[1]:
                        break
                    if kind == "wait_her":
                        lr = p.get("her_zone")
                        if str(p.get("phase", "")) == "rod" \
                                and isinstance(lr, str) and lr:
                            break
                    if kind == "wait_last":
                        lr_ = p.get("last_round")
                        if isinstance(lr_, dict) and int(lr_.get("no", 0)) == int(st[1]):
                            break
                if p is None:
                    out["errors"].append(f"{st[0]}({st[1]}) 等待超时")
                elif kind == "wait_push" and st[1] is not None \
                        and str(p.get("phase", "")) != st[1]:
                    out["errors"].append(
                        f"wait_push 期望 phase={st[1]} 实得 {p.get('phase')}")
            elif kind == "capture":
                out["marks"][st[1]] = json.loads(json.dumps(out["states"][-1])) \
                    if out["states"] else {}
            elif kind == "clock":
                out["marks"][st[1]] = time.perf_counter() - t0
        out["elapsed"] = time.perf_counter() - t0
    return out


def ws_run(port, token, steps):
    """asyncio.run 独立线程包一层：playwright sync API 主线程自带事件循环，
    直接 asyncio.run 会 RuntimeError（coroutine 永不被 await，静默断流）。"""
    box = {}

    def _target():
        try:
            box["out"] = asyncio.run(_ws_run(port, token, steps))
        except BaseException as e:   # noqa: BLE036
            box["err"] = e
    t = threading.Thread(target=_target, daemon=True)
    t.start()
    t.join()
    if "err" in box:
        raise box["err"]
    return box["out"]


# ============================================================
# 审计读取（sqlite 只读副本：运行中的库直接读会撞写锁）
# ============================================================
def db_query(data_dir, sql, args=()):
    src = data_dir / "database.db"
    tmp = Path(tempfile.mktemp(prefix="fishing-audit-", suffix=".db"))
    shutil.copy2(src, tmp)
    for extra in ("-wal", "-journal"):
        if (data_dir / f"database.db{extra}").exists():
            shutil.copy2(data_dir / f"database.db{extra}", str(tmp) + extra)
    try:
        con = sqlite3.connect(str(tmp))
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(sql, args).fetchall()]
        con.close()
        return rows
    finally:
        for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-journal")):
            if p.exists():
                p.unlink()


def shot_with_retry(game, path, min_size=30000):
    """截图 + IAB 抽风对策：失败/过小 → 重载壳再截一次再判。"""
    for attempt in (1, 2):
        try:
            game.screenshot(path=str(path))
            if path.exists() and path.stat().st_size > min_size:
                return True, attempt
        except Exception as e:   # noqa: BLE001
            print(f"  [截图重试 {attempt}] {path.name}: {e}")
        game.reload(wait_until="load", timeout=20000)
        time.sleep(8)
    return False, 2


def reload_shell(game, smoke, settle_s):
    """带 game=fishing 重载游戏窗：?game= 在 window URL 上（开窗参数），壳启动
    即直达牌桌。game.reload() 会丢 game 参数（邀约参数在 iframe src 上）→
    回大厅，各阶段截图变大厅照——本函数用 goto 保参导航并在外层断言。"""
    url = game.url   # window.html?token=…&api=…（开窗必有查询串）
    if "game=" not in url:
        url += "&game=fishing"
    try:
        game.goto(url, wait_until="load", timeout=20000)
    except Exception:   # noqa: BLE001  goto 不可用（Electron CDP 限制）→ JS 导航兜底
        game.evaluate("(u) => { location.href = u; }", url)
    u = wait_shell_url(smoke, "game=fishing")
    time.sleep(settle_s)
    return u


# ============================================================
# Part A+B：隔离 Electron × 三主题大厅 × 点卡进桌 × 邀约直达 × WS 完整一局
# ============================================================
def run_electron_flow(smoke, ctx):
    from PIL import Image

    shell_base = f"http://127.0.0.1:{smoke.api_port}{SHELL_URL_MARK}"
    marker_ok, avatar_cfg = place_marker_avatar(smoke.tmp / "data")
    check("隔离头像素材就位（marker PNG + persona avatar 已配置）",
          marker_ok and avatar_cfg != "", f"marker={marker_ok} avatar_cfg={avatar_cfg!r}")

    _, game = open_game_window(ctx)
    host_errors, shell_errors, err_active = collect_host_errors(game, shell_base)

    # ---- 1) 壳宿主契约：iframe src 指向隔离后端 + token/vol ----
    game.wait_for_selector("#gw-godot:not([hidden])", timeout=15000)
    src = game.evaluate("() => document.getElementById('gw-godot').src")
    check("iframe src 指向隔离后端壳入口", src.startswith(shell_base), src)
    check("src 带 token 参数（壳 WS 认证，main.js 注入转发）", "token=" in src, src)
    check("src 带 vol 参数（A3 音量契约）", "vol=" in src, src)
    qs = dict(re.findall(r"([a-z_]+)=([^&]+)", src))
    ws_token = qs.get("token", "")
    check("游戏窗查询串可解出一次性 token（WS E2E 认证凭据）", len(ws_token) >= 32,
          f"len={len(ws_token)}")

    # ---- 2) 壳真加载 + 三主题大厅截图 ----
    url = wait_shell_url(smoke, "theme=light")
    check("Godot 壳真加载进 iframe（CDP target）", url is not None, str(url))
    time.sleep(9)   # wasm 启动 + 字体/纹理就绪 + 快照首渲 + persona 取图
    shot = SHOT_DIR / "step12-fishing-light.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"浅色大厅截图：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")
    img = Image.open(shot).convert("RGB")

    # ---- 3) 五卡大厅像素核对（3+2 阵型 layout 常量坐标；G6批5 重排稿位）----
    names = {"card_21": "21点", "card_cardbattle": "卡牌战斗",
             "card_match3": "消除战斗", "card_pachinko": "弹珠对决",
             "card_fishing": "钓鱼对决"}
    for key, nm in names.items():
        panel, strap = card_pixels(game, img, key)
        check(f"大厅五卡「{nm}」稿位渲染（面板+色带像素核对）",
              panel > 2000 and strap > 50, f"panel={panel} strap={strap}")
    ok, detail = magenta_in_region(
        game, img, (AV_LOBBY[0] - 12, AV_LOBBY[1] - 12,
                    AV_LOBBY[0] + 12, AV_LOBBY[1] + 12))
    check("大厅她侧 ID 卡动态头像已加载（品红 marker 上屏）", ok, detail)

    for theme in ("dark", "dusk"):
        set_theme(game, theme)
        url = wait_shell_url(smoke, f"theme={theme}")
        check(f"{theme} 重载：壳 URL 带 theme={theme}", url is not None, str(url))
        time.sleep(9)
        shot = SHOT_DIR / f"step12-fishing-{theme}.png"
        ok, _ = shot_with_retry(game, shot)
        check(f"{theme} 大厅截图：{shot.name}", ok and shot.exists(),
              f"size={shot.stat().st_size if shot.exists() else 0}")

    # ---- 4) 大厅卡点击通道（壳 iframe 是 OOPIF，宿主层合成事件不可达（批二v2
    #      已登记）→ Playwright 帧内定位 canvas 真实点击钓鱼卡）----
    set_theme(game, "light")
    wait_shell_url(smoke, "theme=light")
    time.sleep(9)
    x, y, w, h = LOBBY_CARDS["card_fishing"]
    ix, iy, iw, ih, _css = _shot_geometry(game)
    s = min(iw / DESIGN_W, ih / DESIGN_H)
    # iframe 视口内 CSS 像素（canvas 铺满 iframe，原点一致）
    cx = (iw - DESIGN_W * s) / 2.0 + (x + w / 2.0) * s
    cy = (ih - DESIGN_H * s) / 2.0 + (y + h / 2.0) * s
    before_rows = db_query(smoke.tmp / "data",
                           "SELECT COUNT(*) c FROM game_sessions "
                           "WHERE game_type='fishing'")
    clicked = False
    click_err = ""
    for fr in game.frames:
        if not fr.url.startswith(shell_base):
            continue
        try:
            fr.locator("canvas").first.click(position={"x": cx, "y": cy}, timeout=8000)
            clicked = True
            break
        except Exception as e:   # noqa: BLE001
            click_err = str(e)
    time.sleep(3)
    after_rows = db_query(smoke.tmp / "data",
                          "SELECT COUNT(*) c FROM game_sessions "
                          "WHERE game_type='fishing'")
    entered = after_rows[0]["c"] > before_rows[0]["c"]
    check("大厅钓鱼卡点击进桌（壳 iframe 帧内合成点击 → 自动开局）", clicked and entered,
          f"clicked={clicked} entered={entered} err={click_err[:120]}")

    # ---- 5) 邀约直达钓鱼桌（真 enterFromInvite 路径）→ betting 桌面截图 ----
    game.evaluate("() => enterFromInvite('fishing')")
    url = wait_shell_url(smoke, "game=fishing")
    check("邀约直达：壳 URL 带 game=fishing", url is not None, str(url))
    time.sleep(14)   # wasm 启动 + WS 快照 + 自动开局到 betting
    shot = SHOT_DIR / "step12-fishing-table-betting.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"钓鱼桌 betting 阶段截图：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")
    img = Image.open(shot).convert("RGB")
    ok, detail = magenta_in_region(
        game, img, (AV_TABLE[0] - 12, AV_TABLE[1] - 12,
                    AV_TABLE[0] + 12, AV_TABLE[1] + 12))
    check("钓鱼桌她侧 ID 卡动态头像已加载（品红 marker 上屏，左上她卡稿位核对）", ok, detail)
    wx, wy, _k = design_to_px(game, img, *WATER_PROBE)
    n_water = count_px(img, wx, wy, 30.0,
                       lambda r, g, b: r < 100 and g < 110 and b < 110
                       and g >= r - 10)
    check("湖面在 water 稿位可见（下段暗绿湖色像素核对）", n_water > 400,
          f"暗湖色像素 {n_water}（阈值 400）")

    # ---- 6) WS 完整一局（壳停在 betting 相=被动渲染，无 performing/reeling
    #      相桌面截图——fishing 特有：壳在动相恢复会补发动作，防双客户端互踩）----
    port = smoke.api_port

    # seg1: 壳自开的 betting 局退场（若有）→ 新开一局 → 押注（她 fallback 选区）
    r0 = ws_run(port, ws_token, [("wait_push", None, 15), ("capture", "initial")])
    initial = r0["marks"].get("initial", {})
    steps = []
    if initial.get("active"):
        steps += [("send", "game_abandon", {}), ("drain_active", False, 10)]
    steps += [
        ("send", "game_start", {"game_type": "fishing"}),
        ("drain_phase", "betting", 15),
        ("capture", "betting"),
        ("send", "game_bet", {"amount": BET}),
        ("wait_her", None, 30),
        ("capture", "rod_ready"),
    ]
    r = ws_run(port, ws_token, steps)
    game_secs = r0["elapsed"] + r["elapsed"]
    check("WS 连上隔离后端（一次性 token 认证过，全程零错误）",
          not r0["errors"] and not r["errors"],
          str((r0["errors"] + r["errors"])[:3]))
    betting = r["marks"].get("betting", {})
    rod_ready = r["marks"].get("rod_ready", {})
    sid = int(betting.get("session_id") or 0)
    check("game_start → betting 快照（fishing 外壳增列齐）",
          sid > 0 and str(betting.get("game_type")) == "fishing"
          and str(betting.get("display_name")) == "钓鱼对决"
          and bool(betting.get("active"))
          and int(betting.get("bet_min", 0)) >= 1
          and int(betting.get("bet_max", 0)) >= 100,
          f"session={sid} gt={betting.get('game_type')} "
          f"min={betting.get('bet_min')} max={betting.get('bet_max')}")
    check("betting 相心愿鱼未点名（wish=null，place_bet 后恒有）",
          betting.get("wish") is None, str(betting.get("wish"))[:60])
    check("game_bet → rod 相她已选区且 fallback_used=true（无 LLM key 兜底不卡局）",
          str(rod_ready.get("phase", "")) == "rod"
          and str(rod_ready.get("her_zone") or "") != ""
          and bool(rod_ready.get("fallback_used")),
          json.dumps({k: rod_ready.get(k)
                      for k in ("phase", "her_zone", "fallback_used")},
                     ensure_ascii=False))
    wish = rod_ready.get("wish") or {}
    check("心愿鱼已点名（wish.name/rarity/tier 公开）",
          isinstance(wish, dict) and str(wish.get("name", "")) != ""
          and str(wish.get("rarity", "")) != "" and str(wish.get("tier", "")) != "",
          str(wish)[:80])
    bal_after_bet = int(rod_ready.get("balance", 0))
    stake = int(rod_ready.get("her_stake") or 0)
    purse_after_bet = int(rod_ready.get("her_purse", 0))
    check("彩头开押（her_stake=100=min(bet,cap100,钱包,余额) 双方托管）",
          int(rod_ready.get("bet", 0)) == BET and stake == BET
          and bal_after_bet == 1000 - BET - stake and purse_after_bet == 200 - stake,
          f"bet={rod_ready.get('bet')} stake={stake} bal={bal_after_bet} "
          f"purse={purse_after_bet}")

    # seg2 (R1): 抢跳空竿路径 —— performing 后 t_ms=0（窗外）strike → 回合闭合
    steps = [
        ("send", "game_action", {"action": "cast", "params": {"zone": WS_ZONES[0]}}),
        ("drain_phase", "performing", 15),
        ("capture", "performing1"),
        ("send", "game_action", {"action": "strike", "params": {"t_ms": 0}}),
        ("wait_last", 1, 20),
        ("capture", "closed1"),
    ]
    r = ws_run(port, ws_token, steps)
    game_secs += r["elapsed"]
    check("WS 零错误（R1 cast+抢跳 strike）", not r["errors"], str(r["errors"][:3]))
    perf1 = r["marks"].get("performing1", {})
    sched = perf1.get("bite_schedule") or []
    perf1_s = json.dumps(perf1, ensure_ascii=False)
    check("performing 剧本隐私（无 seed 键 / 无 weight_kg / last_round 已收起）",
          "seed" not in perf1 and '"weight_kg"' not in perf1_s
          and perf1.get("last_round") is None,
          f"keys={sorted(perf1.keys())[:8]}…")
    check("咬口时刻表下发且带真咬 real 标记（假咬+真咬混合升序）",
          len(sched) >= 1 and any(bool(b.get("real")) for b in sched)
          and all(int(sched[i]["t_ms"]) <= int(sched[i + 1]["t_ms"])
                  for i in range(len(sched) - 1)),
          f"schedule={sched}")
    check("提竿窗/容差随快照（3000/200=真咬后 3s 充足反应）+ 挣扎档表 4 档 + 鱼种目录 16 种",
          int(perf1.get("strike_window_ms", 0)) == 3000
          and int(perf1.get("strike_tolerance_ms", 0)) == 200
          and len(perf1.get("struggle_table") or {}) == 4
          and len(perf1.get("species_catalog") or {}) == 16,
          f"w={perf1.get('strike_window_ms')} tol={perf1.get('strike_tolerance_ms')} "
          f"struggle={len(perf1.get('struggle_table') or {})} "
          f"catalog={len(perf1.get('species_catalog') or {})}")
    closed1 = r["marks"].get("closed1", {})
    lr1 = closed1.get("last_round") or {}
    check("R1 抢跳 → 空竿闭合（last_round.my=empty、round_no=2、history 1 行）",
          str((lr1.get("my") or {}).get("result")) == "empty"
          and int(closed1.get("round_no", 0)) == 2
          and len(closed1.get("history") or []) == 1,
          f"my={lr1.get('my')} round_no={closed1.get('round_no')} "
          f"hist={len(closed1.get('history') or [])}")

    # seg3 (R2~R5): 真咬 T 提竿中钩 → reeling（size_tier 公开/bite_schedule 收起）
    # → reel landed（档内中值时长）→ 闭合；R5 直结 settled。
    # 每段独立连接（WS 连接即推当前态，ws.py:52），三段=cast拍/Strike拍/reel拍。
    marks = {"closed": closed1}
    seg_err = []
    for rnd in range(2, 6):
        r = ws_run(port, ws_token, [
            ("wait_her", None, 20),
            ("send", "game_action",
             {"action": "cast", "params": {"zone": WS_ZONES[rnd - 1]}}),
            ("drain_phase", "performing", 20),
            ("capture", f"perf{rnd}"),
        ])
        game_secs += r["elapsed"]
        seg_err += [str(e) for e in r["errors"]]
        if r["errors"]:
            break
        perf = r["marks"].get(f"perf{rnd}", {})
        t_real = next((int(b["t_ms"]) for b in (perf.get("bite_schedule") or [])
                       if bool(b.get("real"))), None)
        if t_real is None:
            seg_err.append(f"R{rnd} 咬口时刻表缺真咬")
            break
        r = ws_run(port, ws_token, [
            ("drain_phase", "performing", 15),
            ("send", "game_action", {"action": "strike", "params": {"t_ms": t_real}}),
            ("drain_phase", "reeling", 20),
            ("capture", f"reel{rnd}"),
        ])
        game_secs += r["elapsed"]
        seg_err += [str(e) for e in r["errors"]]
        if r["errors"]:
            break
        reeling = r["marks"].get(f"reel{rnd}", {})
        tier = str(reeling.get("size_tier") or "")
        if tier not in REEL_BOUNDS:
            seg_err.append(f"R{rnd} reeling size_tier 异常：{tier!r}")
            break
        lo, hi = REEL_BOUNDS[tier]
        r = ws_run(port, ws_token, [
            ("drain_phase", "reeling", 15),
            ("send", "game_action",
             {"action": "reel",
              "params": {"result": "landed", "duration_ms": (lo + hi) // 2}}),
            ("drain_phase", "settled" if rnd == 5 else "rod", 25),
            ("capture", "end" if rnd == 5 else f"closed{rnd}"),
        ])
        game_secs += r["elapsed"]
        seg_err += [str(e) for e in r["errors"]]
        if r["errors"]:
            break
        marks = r["marks"]
        check(f"R{rnd} 真咬提竿 → reeling（size_tier={tier} 公开、bite_schedule 收起）",
              str(reeling.get("phase")) == "reeling" and tier in ("S", "M", "L", "XL")
              and reeling.get("bite_schedule") is None,
              f"phase={reeling.get('phase')} tier={tier} "
              f"sched={reeling.get('bite_schedule')}")
        closed = marks.get(f"closed{rnd}") or marks.get("end") or {}
        lrx = closed.get("last_round") or {}
        check(f"R{rnd} 遛鱼入护揭晓（last_round.my=landed 带鱼种/重量/分数）",
              str((lrx.get("my") or {}).get("result")) == "landed"
              and str((lrx.get("my") or {}).get("species_id") or "") != ""
              and float((lrx.get("my") or {}).get("weight_kg") or 0) > 0
              and int((lrx.get("my") or {}).get("score", 0)) > 0,
              f"my={lrx.get('my')}")
        if rnd == 5:
            marks["end"] = marks.get("end") or closed
    check("WS 零错误（R2~R5 cast+strike(T)+reel 逐回合推进）", not seg_err,
          str(seg_err[:3]))

    # ---- 7) 结算对账（payload 口径）----
    settled = marks.get("end", {})
    oc = str(settled.get("outcome", ""))
    my_total = int(settled.get("my_total", 0))
    her_total = int(settled.get("her_total", 0))
    hist = settled.get("history", []) or []
    check("settled 到达且五回合打满（history 5 行、round_no=5）",
          str(settled.get("phase", "")) == "settled" and len(hist) == 5
          and int(settled.get("round_no", 0)) == 5,
          f"phase={settled.get('phase')} rounds={len(hist)}")
    check("settled outcome ∈ win/lose/draw（push→draw 映射口径）",
          oc in ("win", "lose", "draw"), f"outcome={oc!r}")
    check("my_total = Σhistory.my 累计对账",
          my_total == sum(int(h.get("my", 0)) for h in hist),
          f"my_total={my_total} Σ={sum(int(h.get('my', 0)) for h in hist)}")
    check("her_total = Σhistory.her 累计对账",
          her_total == sum(int(h.get("her", 0)) for h in hist),
          f"her_total={her_total} Σ={sum(int(h.get('her', 0)) for h in hist)}")
    check("比分与 outcome 一致（win>线 / lose<线 / draw=线）",
          (my_total > her_total and oc == "win")
          or (my_total < her_total and oc == "lose")
          or (my_total == her_total and oc == "draw"),
          f"{my_total} vs {her_total} → {oc}")
    # bal_after_bet 已含本金+彩头托管（-bet-stake）：还原 pre_bet 再对账
    pre_bet = bal_after_bet + BET + stake
    if oc in ("win", "draw", "lose"):
        delta = {"win": BET + stake, "draw": 0, "lose": -(BET + stake)}[oc]
        check("settled 余额对账（win=+bet+彩头 / draw=0 / lose=-bet-彩头，流水口径）",
              int(settled.get("balance", 0)) == pre_bet + delta,
              f"balance={settled.get('balance')} expect={pre_bet + delta} "
              f"(pre_bet={pre_bet} bet={BET} stake={stake} oc={oc})")
        want_purse = {"win": 200 - stake, "draw": 200 - stake + stake,
                      "lose": 200 - stake + 2 * stake}[oc]
        check("her_purse 彩头三态映射（win 她输彩头/draw 各退/lose 她通吃）",
              int(settled.get("her_purse", -1)) == want_purse,
              f"her_purse={settled.get('her_purse')} expect={want_purse}")
    check("单局纯对局时长 ≤6min（WS 动作钟，不含截图暂停）", game_secs <= 360,
          f"{game_secs:.1f}s")

    # ---- 8) 落账审计（sqlite 只读副本）----
    txs = db_query(smoke.tmp / "data",
                   "SELECT type, amount FROM transactions WHERE game_session_id=? "
                   "ORDER BY id", (sid,))
    tx_pairs = [(t["type"], int(t["amount"])) for t in txs]
    if oc in ("win", "draw", "lose"):
        settle_tx = {"win": ("game_fishing_settle", 2 * BET),
                     "draw": ("game_fishing_settle", BET),
                     "lose": ("game_fishing_settle", 0)}[oc]
        want = [("game_bet", -BET)]
        if stake > 0:
            want.append(("game_sidepot", -stake))
        want.append(settle_tx)
        if stake > 0 and oc in ("win", "draw"):
            want.append(("game_sidepot", 2 * stake if oc == "win" else stake))
        check("transactions 流水对账（下注/彩头开押/game_fishing_settle 结算/彩头派彩）",
              tx_pairs == want, f"got={tx_pairs} want={want}")
    sess = db_query(smoke.tmp / "data",
                    "SELECT status, outcome FROM game_sessions WHERE id=?", (sid,))
    check("game_sessions 终态（status=settled + outcome 落列）",
          bool(sess) and sess[0]["status"] == "settled"
          and str(sess[0]["outcome"] or "") != "",
          f"got={sess}")
    rounds = db_query(smoke.tmp / "data",
                      "SELECT actor, action, fallback FROM game_rounds "
                      "WHERE game_session_id=? ORDER BY id", (sid,))
    her_pick = [x for x in rounds if x["actor"] == "her" and x["action"] == "pick_zone"]
    her_rod = [x for x in rounds if x["actor"] == "her" and x["action"] == "rod_result"]
    acts = [x for x in rounds if x["actor"] == "user"
            and x["action"] in ("cast", "strike", "reel")]
    bet_rows = [x for x in rounds if x["action"] == "bet"]
    settle_rows = [x for x in rounds if x["action"] == "settle"]
    check("game_rounds 审计：她 pick_zone 5 行全 fallback=1（选区兜底标记）",
          len(her_pick) == 5 and all(int(x["fallback"]) == 1 for x in her_pick),
          f"pick={len(her_pick)} fallbacks={[x['fallback'] for x in her_pick]}")
    check("game_rounds 审计：她 rod_result 5 行（回合闭合裁决，非她回合不标 fallback）",
          len(her_rod) == 5 and all(int(x["fallback"]) == 0 for x in her_rod),
          f"rod={len(her_rod)} fallbacks={[x['fallback'] for x in her_rod]}")
    check("game_rounds 审计：user 动作 14 行（cast×5+strike×5+reel×4，R1 空竿无 reel）"
          "+ bet/settle 行各 1",
          len(acts) == 14 and len(bet_rows) == 1 and len(settle_rows) == 1,
          f"acts={len(acts)} bet={len(bet_rows)} settle={len(settle_rows)} "
          f"all={[x['action'] for x in rounds]}")

    # ---- 9) settled 桌面截图（终局条，被动相）+ 零脚本错误（宿主+壳分口径）----
    u = reload_shell(game, smoke, 12)
    check("重载保参：壳 URL 仍带 game=fishing（settled 相）", u is not None, str(u))
    shot = SHOT_DIR / "step12-fishing-table-settled.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"钓鱼桌 settled 阶段截图（终局条）：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")
    time.sleep(1.0)
    err_active[0] = False
    check("宿主零 console error / 零 pageerror", not host_errors,
          str(host_errors[:4]))
    check("壳侧零脚本错误（钓鱼桌全流程）", not shell_errors,
          str(shell_errors[:3]))


# ============================================================
# Part C：headless 场景驱动真点等价（独立无 token 后端）
# ============================================================
def run_headless_scene_test(hb):
    env = dict(os.environ)
    env["AIGIRL_PORT"] = str(hb.port)
    env.pop("AIGIRL_TOKEN", None)
    try:
        r = subprocess.run(
            [GODOT_EXE, "--headless", "--path", ".", "-s", "_test_fishing_live.gd"],
            cwd=str(SHELL_SRC), env=env, capture_output=True, text=True,
            errors="replace", timeout=900)
    except subprocess.TimeoutExpired as e:
        tail = str(e.stdout or "")[-400:]
        check("headless 场景驱动 _test_fishing_live.gd（900s 内完成）", False,
              f"超时：{tail}")
        return
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    pass_n = out.count("  PASS  ")
    fail_n = out.count("  FAIL  ")
    print(out.rstrip()[-2200:])
    check("headless 场景驱动 _test_fishing_live.gd 退出码 0（全程无脚本错误）",
          r.returncode == 0, f"code={r.returncode}")
    check(f"headless 场景驱动断言全绿（PASS {pass_n} 行 / FAIL {fail_n} 行）",
          r.returncode == 0 and fail_n == 0 and pass_n >= 100,
          f"PASS={pass_n} FAIL={fail_n}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:   # noqa: BLE001
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--cdp", default="9223", help="Electron 远程调试端口（默认 9223）")
    ap.add_argument("--api", default="8798", help="隔离后端端口（默认 8798）")
    ap.add_argument("--headless", default="8931",
                    help="headless 场景驱动用的无 token 后端端口（默认 8931）")
    args = ap.parse_args()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)

    exit_code = 0
    smoke = RealElectron(int(args.cdp), int(args.api))
    print(f"\n======== Part A+B 钓鱼对决冒烟（CDP={args.cdp} 后端={args.api}）========")
    try:
        smoke.start()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{smoke.cdp_port}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            run_electron_flow(smoke, ctx)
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

    hb = HeadlessBackend(int(args.headless))
    print(f"\n======== Part C headless 场景驱动（无 token 后端={args.headless}）========")
    try:
        hb.start()
        run_headless_scene_test(hb)
    except Exception:   # noqa: BLE001
        traceback.print_exc()
        if hb.proc:
            print("---- 后端日志尾部 ----\n" + hb.log_tail(), file=sys.stderr)
        exit_code = 1
    finally:
        leftover = hb.cleanup()
        still_user = pid_on_port(8765)
        print(f"[清理] headless 后端端口 {hb.port} 残留监听："
              f"{'PID ' + str(leftover) if leftover else '无（已杀净）'}；"
              f"真身 8765：{'仍在（PID ' + str(still_user) + '，未触碰）' if still_user else '本就未运行'}")

    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        exit_code = 1
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
