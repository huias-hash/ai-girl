# -*- coding: utf-8 -*-
"""G5 批6/批6.5 真启动冒烟：弹珠对决（pachinko）全链路（范式沿用 smoke_godot_skin/host）。

四条通道（批6.5 起大厅卡点击=壳 iframe 帧内合成点击，四通道全通）：
① 隔离 Electron 开游戏窗：壳 iframe 真加载（src 带 token/vol/api 契约）→ 三主题大厅
   截图 → 2×2 大厅卡像素核对（21点/卡战/消除/弹珠对决四卡稿位）→ 大厅卡点击进桌。
② python WS 客户端连隔离后端（token 取自游戏窗查询串=main.js 注入口径）：完整打一局
   game_start（params.seed=3 定案局，R2 后 draft 池必含 warp_gate）→game_bet→5 把
   （skip/place+drop+draft，第 3 把传送门成对上阵+整体摘除）→settled；阶段间重载壳截
   各阶段桌面图；断言 timeline 下发 / my_total·her_total 累计 / 余额对账（含彩头
   her_stake）/ transactions 流水 / game_rounds 审计 / 单局纯对局时长 ≤8min。
③ headless 场景驱动（godot-shell-src/_test_pachinko_live.gd，独立无 token 后端 8931）：
   程序化触发筹码/确认开局/点选机关+点槽位布阵（含传送门 A 槽待配对/成对/摘除）/
   落珠/draft/跳过/玩法浮层/记录抽屉/回大厅按钮 handler——真点等价，断言状态推进
   全程无脚本错误。
④ 全程宿主零 console error / 零 pageerror。

批6 现场三 bug + 布阵 UX 缺口已于批6.5 修复（lobby_layout 补 card_pachinko 键 /
_build_stage 毛毡垫底 / "%.4g" 换 _fmt_ratio / 传送门成对布阵交互），本脚本对应
4 个留证断言已转通过断言。seed 说明：引擎 setup() 的开局选项 hook（backend
games/service.py start 透传 params），生产壳路径不传 seed，测试用于确定性覆盖。

隔离（不碰真身 8765）：临时 user-data-dir + AIGIRL_PORT=8799（Electron 自拉隔离后端，
随机 token）+ CDP 9222；headless 段独立 DATA_DIR + 8931 无 token 后端。结束按 PID 树
杀净并复核真身。测试全程零出网（无 LLM key → 她的决策走 fallback）。

跑法：
  python tools/smoke_pachinko.py [--cdp 9222] [--api 8799] [--headless 8931]

依赖：pip install playwright pillow websockets；electron/node_modules 已装。
OOPIF 说明同 skin 冒烟：壳 iframe 截图对游戏窗整页截；像素坐标 = iframe rect ×
拉伸比 × 截图 DPR；大厅稿基准 1440×900，弹珠桌画板 960×640（舞台 ×1.40625 居中）。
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
# 截图输出=系统临时目录（勿写回 需求/视觉稿/施工截图/——历史定稿工件，
# 每次冒烟重拍造成工作树恒脏，2026-10-05 定案迁移，与 smoke_fishing 同口径）
SHOT_DIR = Path(tempfile.gettempdir()) / "smoke_pachinko_shots"
SHOT_DIR.mkdir(parents=True, exist_ok=True)

# 设计稿基准（project.godot viewport；stretch=canvas_items + aspect=keep）
DESIGN_W, DESIGN_H = 1440.0, 900.0
# 大厅卡语义块（LobbyLayout.RECTS，final-v2/lobby.html 2×2 阵型）
LOBBY_CARDS = {
    "card_21": (299.0, 220.0, 412.0, 210.2),
    "card_cardbattle": (729.0, 220.0, 412.0, 210.2),
    "card_match3": (299.0, 448.2, 412.0, 204.0),
    "card_pachinko": (729.0, 448.2, 412.0, 204.0),   # 批6.5：card_soon_1 稿位同名改键入 layout
}
# 弹珠引擎开局种子（setup() 注入 hook，测试定案用）：seed=3 时 R2 后 draft 池必含
# warp_gate → 第 3 把确定性走"成对上阵/整体摘除"；生产壳路径不传 seed。
PK_TEST_SEED = 3
# 她 ID 卡头像框心（设计坐标）：大厅 idcard_her(44,82)+31；弹珠桌画板 idcard_her(674,76)+31
# （批三稿 v2：她卡移画板右上；IdCard 头像框 46×46+卡边距 8 → 框心仍 = 卡原点+(31,31)）
AV_LOBBY = (44.0 + 31.0, 82.0 + 31.0)
PK_SC = 900.0 / 640.0            # 弹珠桌舞台等比缩放（min(1440/960, 900/640)=1.40625）
PK_OFF = ((1440.0 - 960.0 * PK_SC) / 2.0, 0.0)   # 舞台居中 → (45, 0)
AV_TABLE = (PK_OFF[0] + (674.0 + 31.0) * PK_SC, PK_OFF[1] + (76.0 + 31.0) * PK_SC)
# 弹珠桌稿位节选（pachinko_layout.RECTS 批三稿 v2 24 键，画板 960×640 坐标）：
# 舞台坐标 = PK_OFF + 画板×PK_SC
PK_HER_CARD = (674.0, 76.0, 910.0, 172.0)   # idcard_her（右上她卡）
PK_BOARD = (20.0, 61.0, 623.4, 589.0)       # board（深绒板块，引擎 0.943 缩放自绘）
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
        self.tmp = Path(tempfile.mkdtemp(prefix="aigirl-pk-smoke-"))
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
        self.tmp = Path(tempfile.mkdtemp(prefix="aigirl-pk-headless-"))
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

    壳侧脚本错误会被 Godot wasm 以 location=index.js 上报——skin 冒烟的
    startswith(index.html) 过滤接不住，这里按 /godot/shell/ 路径整段排除到壳侧。"""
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
    """region(设计坐标 box x0,y0,x1,y1) 内找 marker 品红 ⇒ /avatar/her 取图链路上屏。

    返回 (ok, detail)；detail 带品红 bbox。批三稿 v2 起她卡按稿落右上 idcard_her
    块，区域口径保留（整卡窗+边距搜索，兼容细微排版偏移）；bbox 记录实际落点。"""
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


# 卡面板/色带颜色判别（light 主题 token：panel ffffff，strap e8746a/4a7fd4/3d9a6c/e2b94e）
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
            elif kind in ("wait_push", "drain_active", "drain_phase"):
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
    tmp = Path(tempfile.mktemp(prefix="pk-audit-", suffix=".db"))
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
    """带 game=pachinko 重载游戏窗：?game= 在 window URL 上（开窗参数），壳启动
    即直达牌桌。game.reload() 会丢 game 参数（邀约参数在 iframe src 上）→
    回大厅，各阶段截图变大厅照——本函数用 goto 保参导航并在外层断言。"""
    url = game.url   # window.html?token=…&api=…（开窗必有查询串）
    if "game=" not in url:
        url += "&game=pachinko"
    try:
        game.goto(url, wait_until="load", timeout=20000)
    except Exception:   # noqa: BLE001  goto 不可用（Electron CDP 限制）→ JS 导航兜底
        game.evaluate("(u) => { location.href = u; }", url)
    u = wait_shell_url(smoke, "game=pachinko")
    time.sleep(settle_s)
    return u


# ============================================================
# Part A+B：隔离 Electron × 三主题大厅 × 邀约直达 × WS 完整一局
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
    shot = SHOT_DIR / "step11-pachinko-light.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"浅色大厅截图：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")
    img = Image.open(shot).convert("RGB")

    # ---- 3) 2×2 大厅卡像素核对（layout 常量坐标）----
    names = {"card_21": "21点", "card_cardbattle": "卡牌战斗",
             "card_match3": "消除战斗", "card_pachinko": "弹珠对决"}
    for key in ("card_21", "card_cardbattle", "card_match3"):
        panel, strap = card_pixels(game, img, key)
        check(f"大厅 2×2 卡「{names[key]}」稿位渲染（面板+色带像素核对）",
              panel > 2000 and strap > 50, f"panel={panel} strap={strap}")
    panel, strap = card_pixels(game, img, "card_pachinko")
    check("大厅 2×2 卡「弹珠对决」稿位渲染（面板+色带像素核对，批6.5 补键后可见可点）",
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
        shot = SHOT_DIR / f"step11-pachinko-{theme}.png"
        ok, _ = shot_with_retry(game, shot)
        check(f"{theme} 大厅截图：{shot.name}", ok and shot.exists(),
              f"size={shot.stat().st_size if shot.exists() else 0}")

    # ---- 4) 大厅卡点击通道（批6.5 弹珠卡已可见；壳 iframe 是 OOPIF，宿主层合成
    #      事件不可达（批二v2 已登记）→ 改 Playwright 帧内定位 canvas 真实点击）----
    set_theme(game, "light")
    wait_shell_url(smoke, "theme=light")
    time.sleep(9)
    x, y, w, h = LOBBY_CARDS["card_pachinko"]
    ix, iy, iw, ih, _css = _shot_geometry(game)
    s = min(iw / DESIGN_W, ih / DESIGN_H)
    # iframe 视口内 CSS 像素（canvas 铺满 iframe，原点一致）
    cx = (iw - DESIGN_W * s) / 2.0 + (x + w / 2.0) * s
    cy = (ih - DESIGN_H * s) / 2.0 + (y + h / 2.0) * s
    before_rows = db_query(smoke.tmp / "data",
                           "SELECT COUNT(*) c FROM game_sessions "
                           "WHERE game_type='pachinko'")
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
                          "WHERE game_type='pachinko'")
    entered = after_rows[0]["c"] > before_rows[0]["c"]
    check("大厅卡点击进桌（壳 iframe 帧内合成点击 → 自动开局）", clicked and entered,
          f"clicked={clicked} entered={entered} err={click_err[:120]}")

    # ---- 5) 邀约直达弹珠桌（真 enterFromInvite 路径）→ betting 截图 ----
    game.evaluate("() => enterFromInvite('pachinko')")
    url = wait_shell_url(smoke, "game=pachinko")
    check("邀约直达：壳 URL 带 game=pachinko", url is not None, str(url))
    time.sleep(14)   # wasm 启动 + WS 快照 + 自动开局到 betting
    shot = SHOT_DIR / "step11-pachinko-table-betting.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"弹珠桌 betting 阶段截图：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")
    img = Image.open(shot).convert("RGB")
    # 她卡稿位（批三稿 v2：idcard_her 移画板右上 [674,76,236,96]）→ 舞台区域 + 6px 边距
    ok, detail = magenta_in_region(
        game, img,
        (PK_OFF[0] + PK_HER_CARD[0] * PK_SC - 6.0,
         PK_OFF[1] + PK_HER_CARD[1] * PK_SC - 6.0,
         PK_OFF[0] + PK_HER_CARD[2] * PK_SC + 6.0,
         PK_OFF[1] + PK_HER_CARD[3] * PK_SC + 6.0))
    check("弹珠桌她侧 ID 卡动态头像已加载（品红 marker 上屏，右上她卡稿位区域核对）", ok, detail)
    # board 块稿位（批三稿 v2：board[20,61,603.4,528] → 舞台 (73,86)-(922,828)）应见深色绒面板
    bx, by, _k = design_to_px(
        game, img, (PK_BOARD[0] + PK_BOARD[2]) / 2.0 * PK_SC + PK_OFF[0],
        (PK_BOARD[1] + PK_BOARD[3]) / 2.0 * PK_SC + PK_OFF[1])
    n_board = count_px(img, bx, by, 40.0,
                       lambda r, g, b: r < 80 and g < 95 and b < 90)
    check("弹珠板在 board 稿位可见（深色绒面像素核对）", n_board > 500,
          f"深色板像素 {n_board}（阈值 500）")

    # ---- 6) WS 完整一局（阶段间重载壳截桌面图）----
    port = smoke.api_port

    # seg1: 壳自开的 betting 局退场（若有）→ 新开一局 → 押注（她 fallback 摆钉）
    r0 = ws_run(port, ws_token, [("wait_push", None, 15), ("capture", "initial")])
    initial = r0["marks"].get("initial", {})
    steps = []
    if initial.get("active"):
        steps += [("send", "game_abandon", {}), ("drain_active", False, 10)]
    steps += [
        ("send", "game_start",
         {"game_type": "pachinko", "params": {"seed": PK_TEST_SEED}}),
        ("drain_active", True, 15),
        ("capture", "betting"),
        ("send", "game_bet", {"amount": 100}),
        ("drain_phase", "placing", 30),
        ("capture", "placing"),
    ]
    r = ws_run(port, ws_token, steps)
    game_secs = r0["elapsed"] + r["elapsed"]
    check("WS 连上隔离后端（一次性 token 认证过，全程零错误）",
          not r0["errors"] and not r["errors"],
          str((r0["errors"] + r["errors"])[:3]))
    betting = r["marks"].get("betting", {})
    placing = r["marks"].get("placing", {})
    sid = int(betting.get("session_id") or 0)
    check("game_start → betting 快照（session/bet_min/bet_max/her_purse 增列）",
          sid > 0 and int(betting.get("bet_min", 0)) >= 1
          and int(betting.get("bet_max", 0)) >= 100 and "her_purse" in betting,
          f"session={sid} bet_min={betting.get('bet_min')} "
          f"bet_max={betting.get('bet_max')}")
    check("game_bet → placing 且 fallback_used=true（无 LLM key 她摆钉走兜底不卡局）",
          str(placing.get("phase", "")) == "placing"
          and bool(placing.get("fallback_used")),
          json.dumps({k: placing.get(k) for k in ("phase", "fallback_used")},
                     ensure_ascii=False))
    pegs = (placing.get("layout", {}) or {}).get("pegs", []) or []
    stake = int(placing.get("her_stake") or 0)
    check("她的钉已下发（layout.pegs 非空）且 her_stake 记账（彩头口径随配置）",
          len(pegs) >= 5 and stake >= 0, f"pegs={len(pegs)} her_stake={stake}")
    bal_after_bet = int(placing.get("balance", 0))
    bet = int(placing.get("bet", 0))

    # placing 桌面截图（她钉已落 + 布阵操作区）
    u = reload_shell(game, smoke, 13)
    check("重载保参：壳 URL 仍带 game=pachinko（ placing）", u is not None, str(u))
    shot = SHOT_DIR / "step11-pachinko-table-placing.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"弹珠桌 placing 阶段截图：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")

    # seg2 (R1): 跳过布阵 → 落珠 → dropping（时间轴回放数据）
    r = ws_run(port, ws_token, [
        ("drain_phase", "placing", 15),
        ("send", "game_action", {"action": "skip"}),
        ("drain_phase", "placing", 15),
        ("send", "game_action", {"action": "drop"}),
        ("drain_phase", "dropping", 20),
        ("capture", "dropping"),
    ])
    game_secs += r["elapsed"]
    check("WS 零错误（R1 skip+drop）", not r["errors"], str(r["errors"][:3]))
    d1 = r["marks"].get("dropping", {})
    tl = (d1.get("timeline", {}) or {}).get("balls", []) or []
    check("第一把 drop → 时间轴下发（≥3 珠航点回放数据）", len(tl) >= 3,
          f"balls={len(tl)}")

    # dropping 桌面截图（回放进行/结果态均可）
    reload_shell(game, smoke, 14)
    shot = SHOT_DIR / "step11-pachinko-table-dropping.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"弹珠桌 dropping 阶段截图（回放）：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")

    # seg3~6 (R2~R5): draft 三选一 → 布阵 → 落珠；第 3 把传送门成对+摘除；第 5 把直结
    slot_ids = [str(sl.get("id")) for sl in
                ((d1.get("layout", {}) or {}).get("slots", []) or [])]
    marks = {"dropping": d1}
    seg_err = []
    wpair_snap: dict = {}
    wremove_snap: dict = {}

    def slot_item(snap_: dict, sid_: str) -> str:
        for sl_ in ((snap_.get("layout", {}) or {}).get("slots", []) or []):
            if str(sl_.get("id")) == sid_:
                return str(sl_.get("item_id") or "")
        return ""

    for rnd in range(2, 6):
        last = marks.get("end") or marks.get("dropping") or {}
        pool = (last.get("draft", []) or [])
        if not pool:
            seg_err.append(f"R{rnd} draft 池为空")
            break
        item = "warp_gate" if "warp_gate" in pool else str(pool[0])
        steps = [
            ("drain_phase", "dropping", 15),
            ("send", "game_action", {"action": "draft", "params": {"item_id": item}}),
            ("drain_phase", "placing", 25),
        ]
        if item == "warp_gate":
            # seed 定案池：R2 后必含传送门 → 本把成对上阵（引擎校验 0/2）→
            # 任一双槽整体摘除 → 再正常落珠（批6.5 前该机关不可合法上阵）
            steps += [
                ("send", "game_action",
                 {"action": "place",
                  "params": {"slots": {slot_ids[0]: item, slot_ids[1]: item}}}),
                ("drain_phase", "placing", 15),
                ("capture", "wpair"),
                ("send", "game_action",
                 {"action": "place",
                  "params": {"slots": {slot_ids[0]: None, slot_ids[1]: None}}}),
                ("drain_phase", "placing", 15),
                ("capture", "wremove"),
            ]
        else:
            steps += [
                ("send", "game_action",
                 {"action": "place",
                  "params": {"slots": {slot_ids[(rnd - 2) % max(1, len(slot_ids))]: item}}}),
                ("drain_phase", "placing", 15),
            ]
        steps += [
            ("send", "game_action", {"action": "drop"}),
            ("drain_phase", "settled" if rnd == 5 else "dropping", 20),
            ("capture", "end"),
        ]
        r = ws_run(port, ws_token, steps)
        game_secs += r["elapsed"]
        seg_err += [str(e) for e in r["errors"]]
        if r["errors"]:
            break
        marks = r["marks"]
        # 只在 warp 把（R3）捕获；R4/R5 的 marks 无该键，不得覆盖
        if marks.get("wpair"):
            wpair_snap = marks["wpair"]
        if marks.get("wremove"):
            wremove_snap = marks["wremove"]
    check("WS 零错误（R2~R5 draft+place+drop 逐把推进）", not seg_err,
          str(seg_err[:3]))
    pair_ids = slot_ids[0:2]
    check("传送门成对上阵成功（第 3 把两槽均 warp_gate，引擎成对 0/2 校验过）",
          bool(wpair_snap) and all(slot_item(wpair_snap, s_) == "warp_gate"
                                   for s_ in pair_ids),
          f"slots={[(s_, slot_item(wpair_snap, s_)) for s_ in pair_ids]}")
    check("点已上阵传送门任一槽＝整体摘除（两槽复空，单摘不留残门）",
          bool(wremove_snap) and all(slot_item(wremove_snap, s_) == ""
                                     for s_ in pair_ids),
          f"slots={[(s_, slot_item(wremove_snap, s_)) for s_ in pair_ids]}")
    settled = marks.get("end", marks.get("dropping", {}))
    hist = settled.get("history", []) or []
    check("五把逐把推进（history 5 把、round_no=5、settled 到达）",
          str(settled.get("phase", "")) == "settled" and len(hist) == 5
          and int(settled.get("round_no", 0)) == 5,
          f"phase={settled.get('phase')} rounds={len(hist)}")

    # settled 桌面截图（终局照位慢放 → 双色结算板）
    reload_shell(game, smoke, 18)
    shot = SHOT_DIR / "step11-pachinko-table-settled.png"
    ok, _ = shot_with_retry(game, shot)
    check(f"弹珠桌 settled 阶段截图（终局板）：{shot.name}", ok and shot.exists(),
          f"size={shot.stat().st_size if shot.exists() else 0}")

    # ---- 7) 结算对账（payload 口径）----
    oc = str(settled.get("outcome", ""))
    my_total = int(settled.get("my_total", 0))
    her_total = int(settled.get("her_total", 0))
    par_curve = settled.get("par_curve", []) or []
    check("settled outcome ∈ win/lose/draw（push→draw 映射口径）",
          oc in ("win", "lose", "draw"), f"outcome={oc!r}")
    check("my_total = Σhistory.my 累计对账",
          my_total == sum(int(h.get("my", 0)) for h in hist),
          f"my_total={my_total} Σ={sum(int(h.get('my', 0)) for h in hist)}")
    check("her_total = Σpar_curve 累计对账（她钉分=目标线累计）",
          her_total == sum(int(p) for p in par_curve[:len(hist)]),
          f"her_total={her_total} Σpar={sum(int(p) for p in par_curve[:len(hist)])}")
    check("比分与 outcome 一致（win>线 / lose<线 / draw=线）",
          (my_total > her_total and oc == "win")
          or (my_total < her_total and oc == "lose")
          or (my_total == her_total and oc == "draw"),
          f"{my_total} vs {her_total} → {oc}")
    # bal_after_bet 已含彩头开押托管（-stake）：还原 pre_bet 再对账
    pre_bet = bal_after_bet + bet + stake
    if oc in ("win", "draw", "lose"):
        delta = {"win": bet + stake, "draw": 0, "lose": -(bet + stake)}[oc]
        check("settled 余额对账（win=+bet+彩头 / push=0 / lose=-bet-彩头，流水口径）",
              int(settled.get("balance", 0)) == pre_bet + delta,
              f"balance={settled.get('balance')} expect={pre_bet + delta} "
              f"(pre_bet={pre_bet} bet={bet} stake={stake} oc={oc})")
    lt = (settled.get("last_timeline", {}) or {}).get("balls", []) or []
    check("settled 附 last_timeline（终局照位慢放数据，批4遗留①接线）", len(lt) >= 3,
          f"last_timeline balls={len(lt)}")
    check("单局纯对局时长 ≤8min（WS 动作钟，不含截图暂停）", game_secs <= 480,
          f"{game_secs:.1f}s")

    # ---- 8) 落账审计（sqlite 只读副本）----
    txs = db_query(smoke.tmp / "data",
                   "SELECT type, amount FROM transactions WHERE game_session_id=? "
                   "ORDER BY id", (sid,))
    tx_pairs = [(t["type"], int(t["amount"])) for t in txs]
    if oc in ("win", "draw", "lose"):
        settle_tx = {"win": ("game_win", 2 * bet), "draw": ("game_push", bet),
                     "lose": ("game_lose", 0)}[oc]
        want = [("game_bet", -bet)]
        if stake > 0:
            want.append(("game_sidepot", -stake))
        want.append(settle_tx)
        if stake > 0 and oc in ("win", "draw"):
            want.append(("game_sidepot", 2 * stake if oc == "win" else stake))
        check("transactions 流水对账（下注/彩头开押/结算派彩/彩头派彩）", tx_pairs == want,
              f"got={tx_pairs} want={want}")
    rounds = db_query(smoke.tmp / "data",
                      "SELECT actor, action, fallback FROM game_rounds "
                      "WHERE game_session_id=? ORDER BY id", (sid,))
    her_rows = [x for x in rounds if x["actor"] == "her"]
    acts = [x for x in rounds if x["actor"] == "user"
            and x["action"] in ("skip", "place", "drop", "draft")]
    bet_rows = [x for x in rounds if x["action"] == "bet"]
    settle_rows = [x for x in rounds if x["action"] == "settle"]
    check("game_rounds 审计：她 5 行（摆钉）全 fallback=1",
          len(her_rows) == 5 and all(int(x["fallback"]) == 1 for x in her_rows),
          f"her={len(her_rows)} fallbacks={[x['fallback'] for x in her_rows]}")
    check("game_rounds 审计：user 15 行（R1 skip+drop，R2 place+drop，"
          "R3 传送门成对+整体摘除+drop，R4/R5 place+drop，draft×4）+ bet/settle 行各 1",
          len(acts) == 15 and len(bet_rows) == 1 and len(settle_rows) == 1,
          f"acts={len(acts)} bet={len(bet_rows)} settle={len(settle_rows)} "
          f"all={[x['action'] for x in rounds]}")

    # ---- 9) 零脚本错误（宿主 + 壳分口径）----
    time.sleep(1.0)
    err_active[0] = False
    check("宿主零 console error / 零 pageerror", not host_errors,
          str(host_errors[:4]))
    check("壳侧零脚本错误（弹珠桌全流程）", not shell_errors,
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
            [GODOT_EXE, "--headless", "--path", ".", "-s", "_test_pachinko_live.gd"],
            cwd=str(SHELL_SRC), env=env, capture_output=True, text=True,
            errors="replace", timeout=420)
    except subprocess.TimeoutExpired as e:
        tail = str(e.stdout or "")[-400:]
        check("headless 场景驱动 _test_pachinko_live.gd（420s 内完成）", False,
              f"超时：{tail}")
        return
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    pass_n = out.count("  PASS  ")
    fail_n = out.count("  FAIL  ")
    print(out.rstrip()[-2200:])
    check("headless 场景驱动 _test_pachinko_live.gd 退出码 0（全程无脚本错误）",
          r.returncode == 0, f"code={r.returncode}")
    check(f"headless 场景驱动断言全绿（PASS {pass_n} 行 / FAIL {fail_n} 行）",
          r.returncode == 0 and fail_n == 0 and pass_n >= 26,
          f"PASS={pass_n} FAIL={fail_n}")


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
    ap.add_argument("--headless", default="8931",
                    help="headless 场景驱动用的无 token 后端端口（默认 8931）")
    args = ap.parse_args()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)

    exit_code = 0
    smoke = RealElectron(int(args.cdp), int(args.api))
    print(f"\n======== Part A+B 弹珠对决冒烟（CDP={args.cdp} 后端={args.api}）========")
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
