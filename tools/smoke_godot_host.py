# -*- coding: utf-8 -*-
"""批G 真 Electron 冒烟：游戏窗=纯 Godot 壳宿主（2026-09-24 用户定案删 HTML 层）。

用途：验证「游戏窗瘦身后壳宿主四件事」行为与删除前一帧不差——
真 Electron 开游戏窗即 Godot 壳大厅（#gw-godot 可见、src 带 token/vol、壳真加载）/
宿主零 HTML 大厅残留（#gw-shell 不存在、GameRenderers/GAMES_META/GAME_RULES 不在）/
断网态（死端口）8s 探测出错误层且只有"重试"钮（无"回退 HTML 大厅"）、点重试收层/
邀约直达 enterFromInvite 带 ?game= 重载壳（白盒真点）/宿主零 console error·零 pageerror。

隔离（不碰真身）：临时 user-data-dir（单实例锁/数据库全隔离）+ AIGIRL_PORT=8799
（main.js 贯通：WS 连接与自拉后端同端口）→ Electron 自拉的隔离后端带随机 token
与独立 DATA_DIR，游戏窗查询串里的 token 转发给壳 iframe 完成认证。真身 8765 全程
零接触，结束按 PID 树杀净并复核。

跑法：
  python tools/smoke_godot_host.py   [--cdp 9222] [--api 8799] [--dead 8931]

依赖：pip install playwright（连真实 Electron 只用 CDP，无需浏览器二进制）；
      electron/node_modules 已装（启动.bat 装过）。Electron 起不来时打印
      其 stdout/stderr 尾部并明确报错退出，不挂死。
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ELECTRON_DIR = ROOT / "electron"
ELECTRON_EXE = ELECTRON_DIR / "node_modules" / "electron" / "dist" / "electron.exe"
GAME_URL_MARK = "game/window.html"
MAIN_URL_MARK = "renderer/index.html"
SHELL_URL_MARK = "/godot/shell/index.html"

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


class RealElectron:
    """拉起隔离 Electron（自带隔离后端），负责清理。"""

    def __init__(self, cdp_port, api_port):
        self.cdp_port = cdp_port
        self.api_port = api_port
        self.tmp = Path(tempfile.mkdtemp(prefix="aigirl-smoke-"))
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
        env.pop("NO_SPAWN_BACKEND", None)   # 让 Electron 自拉隔离后端
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [str(ELECTRON_EXE), ".",
             f"--user-data-dir={self.tmp}",
             f"--remote-debugging-port={self.cdp_port}"],
            cwd=str(ELECTRON_DIR), env=env,
            stdout=self.log, stderr=subprocess.STDOUT)
        # Electron 主进程秒退（如 user-data-dir 未生效撞真身单实例锁）→ 提前报错
        time.sleep(3)
        if self.proc.poll() is not None:
            raise RuntimeError(
                f"Electron 启动即退出（code={self.proc.poll()}），日志尾部：\n"
                + self.log_tail())
        if not wait_port_up(self.cdp_port, 60, "Electron CDP"):
            raise RuntimeError(
                f"Electron CDP 端口 {self.cdp_port} 未就绪，日志尾部：\n" + self.log_tail())
        # 隔离自检：Electron 往临时 user-data-dir 写 backend.pid/拉起 data 目录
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
                "临时 user-data-dir 内未见 backend.pid/data——--user-data-dir 隔离未生效，"
                "为不误伤真身已中止（日志尾部：\n" + self.log_tail() + "）")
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
        # 兜底：只清隔离端口上的残留后端，绝不碰 8765 真身
        pid = pid_on_port(self.api_port)
        if pid:
            kill_tree(pid)
            time.sleep(1)
        leftover = pid_on_port(self.api_port)
        shutil.rmtree(self.tmp, ignore_errors=True)
        return leftover


def collect_host_errors(page, shell_base):
    """只收宿主页（非壳 iframe）的 console error / 全部 pageerror。

    壳 iframe 是跨源 http://127.0.0.1（OOPIF），其日志不在"宿主"断言范围；
    宿主断言只看 location 不落在壳 URL 下的 console error。
    active[0]=False 后停止收集（断网态探测导航会制造预期内的加载错误）。
    """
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
            return   # 壳 iframe 自己的日志不算宿主错
        errors.append(f"console.error: {m.text} @ {loc}")

    def on_pageerror(e):
        if active[0]:
            errors.append(f"pageerror: {e}")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    return errors, active


def wait_shell_frame(smoke, game, ctx, timeout=25):
    """等壳 iframe 真加载（出现壳 URL 的存活 target）。

    跨源 http://127.0.0.1 壳 iframe 是 OOPIF：Playwright 的 game.frames /
    ctx.pages 均不暴露（实测），但 CDP HTTP 端点 /json/list 以 type=iframe
    如实上报——轮询三处，任一命中即为真加载。
    """
    shell_prefix = f"http://127.0.0.1:{smoke.api_port}{SHELL_URL_MARK}"
    dead = time.time() + timeout
    while time.time() < dead:
        for fr in game.frames:
            if fr.url.startswith(shell_prefix):
                return "frame", fr
        for pg in ctx.pages:
            if pg.url.startswith(shell_prefix):
                return "page", pg
        try:
            raw = urllib.request.urlopen(
                f"http://127.0.0.1:{smoke.cdp_port}/json/list", timeout=3
            ).read().decode("utf-8", "replace")
            for t in json.loads(raw):
                if t.get("type") in ("iframe", "page") \
                        and str(t.get("url", "")).startswith(shell_prefix):
                    return "target", t.get("url")
        except Exception:   # noqa: BLE001
            pass
        time.sleep(0.4)
    return None, None


def run(smoke, dead_port):
    from playwright.sync_api import sync_playwright

    shell_base = f"http://127.0.0.1:{smoke.api_port}{SHELL_URL_MARK}"

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{smoke.cdp_port}")
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()

        # ---- 主窗口（真实 BrowserWindow，带 preload）----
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

        # ---- 走真实 IPC 开游戏窗（preload → open-game-window → main.js 建窗）----
        with ctx.expect_page(timeout=30000) as page_info:
            main_page.evaluate("() => window.electronAPI.openGameWindow()")
        game = page_info.value
        dead = time.time() + 15
        while time.time() < dead and GAME_URL_MARK not in game.url:
            time.sleep(0.3)
        check("游戏窗真实开出（main.js 建窗+查询串注入）",
              GAME_URL_MARK in game.url, game.url)
        qs = game.url.split("?")[1] if "?" in game.url else ""
        check("查询串带一次性 token（main.js 注入，转发给壳 WS 认证）",
              "token=" in qs, game.url)

        errors, err_active = collect_host_errors(game, shell_base)

        # ---- 1) 开窗即壳大厅：#gw-godot 可见 + src 契约参数 ----
        game.wait_for_selector("#gw-godot:not([hidden])", timeout=15000)
        src = game.evaluate("() => document.getElementById('gw-godot').src")
        check("开窗即壳大厅（#gw-godot 可见）", True)
        check("iframe src 指向隔离后端壳入口",
              src.startswith(shell_base), src)
        check("src 带 token 参数（壳 WS 认证）", "token=" in src, src)
        check("src 带 vol 参数（A3 音量契约）", "vol=" in src, src)

        # ---- 2) 壳真加载进 iframe ----
        kind, shell_target = wait_shell_frame(smoke, game, ctx)
        check("Godot 壳真加载进 iframe（壳 URL 出现在 frames/独立页/CDP target）",
              kind is not None,
              f"frames={[f.url for f in game.frames]}")

        # ---- 3) 零 HTML 层残留 ----
        residue = game.evaluate("""() => ({
            shell: document.getElementById('gw-shell') !== null,
            lobby: document.querySelector('.gw-lobby, .gw-lb-grid') !== null,
            renderers: typeof window.GameRenderers,
            meta: typeof window.GAMES_META,
            rules: typeof window.GAME_RULES,
            mock: typeof window.__MOCK_API__,
            electron: !!window.electronAPI,
        })""")
        check("无 gw-shell 五区外壳 DOM", not residue["shell"], str(residue))
        check("无 HTML 大厅 DOM", not residue["lobby"], str(residue))
        check("渲染器/meta/规则全局已随层删除",
              residue["renderers"] == "undefined" and residue["meta"] == "undefined"
              and residue["rules"] == "undefined", str(residue))
        check("真 Electron 环境（electronAPI 在、mock 未注入）",
              residue["electron"] and residue["mock"] == "undefined", str(residue))

        # ---- 4) 邀约直达（白盒真点 enterFromInvite：带 ?game= 重载壳 + 4s 去重）----
        game.evaluate("() => enterFromInvite('blackjack')")
        time.sleep(0.3)
        src2 = game.evaluate("() => document.getElementById('gw-godot').src")
        check("邀约直达：src 带 game=blackjack 重载壳",
              "game=blackjack" in src2, src2)
        game.evaluate("() => enterFromInvite('blackjack')")
        src3 = game.evaluate("() => document.getElementById('gw-godot').src")
        check("4s 去重生效（同邀约不重复重载）", src2 == src3, f"{src2} vs {src3}")

        # ---- 5) 断网态探测（死端口=后端没起同路径）：错误层只有"重试" ----
        # Electron 的 CDP 不支持 Target.createTarget（ctx.new_page 报 Not
        # supported），改为把真实游戏窗导航到死端口变体（api=死端口，无 token
        # 也无妨——探测只看壳资源可达性）；导航前停收宿主错误（加载失败是预期）。
        # goto 也不可用时降级为白盒 DOM 单测（showGodotErrorLayer）。
        err_active[0] = False
        dead_url = (f"file:///{ELECTRON_DIR.as_posix()}"
                    f"/renderer/game/window.html?api={dead_port}")
        e2e_probe = True
        try:
            game.goto(dead_url, timeout=15000)
        except Exception as e:   # noqa: BLE001
            e2e_probe = False
            print(f"  [降级] 页面导航不可用（{e}），错误层改白盒 DOM 单测")
            game.evaluate("() => showGodotErrorLayer()")
        probe_note = "死端口导航 8s 探测" if e2e_probe else "白盒调用 showGodotErrorLayer"
        game.wait_for_selector("button:has-text('重试')", timeout=20000)
        layer_state = game.evaluate("""() => {
            const btns = [...document.querySelectorAll('body button')];
            return {
                count: btns.length,
                texts: btns.map(b => b.textContent.trim()),
                fallback: btns.some(b => b.textContent.includes('回退')),
                text: document.body.textContent.includes('游戏大厅没能加载出来'),
            };
        }""")
        check(f"断网态（{probe_note}）出错误层：后端没起提示", layer_state["text"],
              str(layer_state))
        check("错误层只有'重试'一个钮（回退 HTML 大厅已随层删除）",
              layer_state["count"] == 1 and layer_state["texts"] == ["重试"]
              and not layer_state["fallback"], str(layer_state))
        game.click("button:has-text('重试')")
        game.wait_for_selector("button:has-text('重试')", state="detached",
                               timeout=5000)
        check("点重试：错误层收起、iframe 重新加载", True)

        # ---- 6) 宿主零 console error / 零 pageerror ----
        time.sleep(1.0)
        check("宿主零 console error / 零 pageerror（壳 iframe 日志不在宿主断言内）",
              not errors, str(errors[:4]))

        browser.close()   # 仅断开 CDP，不关 Electron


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
    ap.add_argument("--dead", default="8931",
                    help="断网态探测用的死端口（默认 8931；8123 属 Windows 保留段禁用）")
    args = ap.parse_args()
    dead_port = int(args.dead)
    smoke = RealElectron(int(args.cdp), int(args.api))
    exit_code = 0
    try:
        if not port_free(dead_port):
            raise RuntimeError(
                f"死端口 {dead_port} 竟有监听，断网态探测不成立。换 --dead 重跑。")
        smoke.start()
        run(smoke, dead_port)
    except Exception:   # noqa: BLE001
        traceback.print_exc()
        if smoke.proc:
            print("---- Electron 日志尾部 ----\n" + smoke.log_tail(), file=sys.stderr)
        exit_code = 1
    finally:
        leftover = smoke.cleanup()
        still_user = pid_on_port(8765)
        print(f"\n[清理] 隔离端口 {smoke.api_port} 残留监听："
              f"{'PID ' + str(leftover) if leftover else '无（已杀净）'}；"
              f"真身 8765：{'仍在（PID ' + str(still_user) + '，未触碰）' if still_user else '本就未运行'}")
    print(f"\n==== SMOKE: {PASS} passed / {len(FAIL)} failed ====")
    if FAIL:
        print("failed:", FAIL)
        exit_code = 1
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
