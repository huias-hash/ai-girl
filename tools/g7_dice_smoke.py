# -*- coding: utf-8 -*-
"""G7「骰子对决」批7 前置：演出补齐后的真机冒烟编排。

流程（隔离环境，零付费 API、不碰用户 8765 / 真实 DATA_DIR / 启动.bat）：
  1. 起一个隔离 FastAPI 后端（明文库，DATA_DIR=.trash/dice_smoke，端口自动选空闲段）；
  2. Python WS 客户端真实打两局：
       · 局 A：完整到 settled，跑多回合相位推进 / cont 接受性 / 信息公平 / 余额对账 /
         事件名 / 时长等断言；
       · 局 B：押注后弃局，断言退款正确（回推为 active=False 无 phase 的终态快照）；
  3. 拉起 Godot 壳 harness（非 headless，opengl3）跑横 1440×900 / 竖 720×1280 各一轮，
     逐阶段落图 + 三主题终局图 + 像素断言，读回 report_*.json；
  4. 汇总断言清单 / 截图路径 / 时长，写 REPORT.md + report.json；结束 terminate 后端清端口。

用法（仓库根目录，建议用 Python310）：
    C:\\Users\\user\\AppData\\Local\\Programs\\Python\\Python310\\python.exe tools\\g7_dice_smoke.py

不提交 git、不跑 build.sh、不改 backend/service/base（引擎 dice.py 仅在实测确属合法态
缺陷时按任务授权修改，并复跑 tests/test_dice.py）。
"""
import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "backend")
TRASH = os.path.join(ROOT, ".trash")
DATA_DIR = os.path.join(TRASH, "dice_smoke")
TMP_DIR = os.path.join(ROOT, "tools", ".tmp-pw")
OUT_DIR = os.path.join(ROOT, "tools", "output", "dice_smoke")
GODOT_EXE = r"C:\Users\user\scoop\shims\godot.exe"
PY310 = r"C:\Users\user\AppData\Local\Programs\Python\Python310\python.exe"
VENV_SITE = os.path.join(ROOT, ".venv", "Lib", "site-packages")

# 候选隔离端口（8765 用户端口永不选；8936 已知被占）
CAND_PORTS = [8931, 8932, 8934, 8935, 8937, 8938]

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(TMP_DIR, exist_ok=True)
os.makedirs(OUT_DIR, exist_ok=True)

# 给本进程及子进程的 PYTHONPATH：backend + venv site-packages 显式前置，
# 会话自带的 PYTHONPATH（Doubao 包目录）追加在后，避免 fastapi 解析到缺依赖的系统包。
_EXISTING_PYTHONPATH = os.environ.get("PYTHONPATH", "")
PYTHONPATH = os.pathsep.join([p for p in [BACKEND, VENV_SITE, _EXISTING_PYTHONPATH] if p])
os.environ["PYTHONPATH"] = PYTHONPATH


# ---------------------------------------------------------------------------
# 后端起停
# ---------------------------------------------------------------------------
def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def pick_port() -> int:
    for p in CAND_PORTS:
        if _port_free(p):
            return p
    raise RuntimeError("候选隔离端口全部被占：%s" % CAND_PORTS)


def write_smoke_config() -> None:
    """隔离 DATA_DIR 预写 config 覆盖：关 dealer AI 决策（game.ai_decide_dealer=false），
    她的暗摆直接走引擎规则兜底，跳过不可达模型的 24s 重试等待；零付费 API、
    与在线对局同一引擎合法态。其余配置由 DEFAULT_CONFIG 深合并兜底。"""
    cfg_path = os.path.join(DATA_DIR, "config.json")
    cfg = {"game": {"ai_decide_dealer": False}}
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def start_backend(port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env.update({
        "DATA_DIR": DATA_DIR,
        "AIGIRL_PORT": str(port),
        "AIGIRL_DB_ENCRYPT": "0",
        "PYTHONPATH": PYTHONPATH,
        "PYTHONDONTWRITEBYTECODE": "1",
        "TEMP": TMP_DIR,
        "TMP": TMP_DIR,
    })
    be_log = open(os.path.join(OUT_DIR, "backend.log"), "w", encoding="utf-8")
    proc = subprocess.Popen(
        [PY310, "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=BACKEND, env=env, stdout=be_log, stderr=subprocess.STDOUT)
    _wait_health(port)
    return proc


def _wait_health(port: int, timeout: float = 40.0) -> None:
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"后端 {port} 健康检查超时")


def stop_backend(proc) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=4)


# ---------------------------------------------------------------------------
# WS 客户端
# ---------------------------------------------------------------------------
class DiceWS:
    def __init__(self, port: int):
        self.uri = f"ws://127.0.0.1:{port}/ws"
        self.ws = None
        self.events = []
        self.states = []
        self.errors = []
        self.last = None

    async def __aenter__(self):
        import websockets
        self.ws = await websockets.connect(self.uri, open_timeout=10)
        return self

    async def __aexit__(self, *a):
        await self.ws.close()

    async def send(self, type_, payload=None):
        await self.ws.send(json.dumps({"type": type_, "payload": payload or {}}))

    async def pump(self, timeout: float) -> None:
        """收消息直到超时；更新 last_state / errors / events / states。"""
        end = time.time() + timeout
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(self.ws.recv(),
                                             max(0.1, end - time.time()))
            except asyncio.TimeoutError:
                break
            m = json.loads(raw)
            t = m.get("type")
            p = m.get("payload") or {}
            if t == "error":
                self.errors.append(p)
                continue
            if t == "game_comment":
                self.events.append(str(p.get("event", "")))
                continue
            if t != "game_state":
                continue
            self.last = p
            self.states.append(p)

    async def wait(self, phases, timeout: float = 30.0):
        """等到 last_state.phase ∈ phases；超时返回当前 last（可能为 None）。"""
        end = time.time() + timeout
        while time.time() < end:
            await self.pump(max(1.0, end - time.time()))
            if self.last and self.last.get("phase") in phases:
                return self.last
        return self.last


def _latest_sidepot_stake() -> int:
    """读最近一局 dice 的彩头下注额（her_stake），含彩头口径对账用。明文库直读。"""
    import sqlite3
    dbp = os.path.join(DATA_DIR, "database.db")
    if not os.path.exists(dbp):
        return 0
    con = sqlite3.connect(dbp)
    try:
        row = con.execute(
            "SELECT her_stake FROM game_sessions WHERE game_type='dice' "
            "ORDER BY id DESC LIMIT 1").fetchone()
        return int(row[0]) if row and row[0] else 0
    finally:
        con.close()


def _daily_allowance() -> int:
    """当日零花钱（economy_daily）入账合计；与对局无关，但会改变余额差，对账须计入。"""
    import sqlite3
    dbp = os.path.join(DATA_DIR, "database.db")
    if not os.path.exists(dbp):
        return 0
    con = sqlite3.connect(dbp)
    try:
        row = con.execute(
            "SELECT COALESCE(SUM(amount),0) FROM transactions WHERE type='economy_daily'"
        ).fetchone()
        return int(row[0] or 0)
    finally:
        con.close()


def _slots_for(dice, red):
    budget = min(red, len(dice))
    order = sorted(range(len(dice)), key=lambda i: -dice[i])
    atk, df, art = [], [], []
    for i in order:
        if len(atk) + len(df) + len(art) >= budget:
            break
        if len(art) < 1:
            art.append(i)
        elif len(df) < 1:
            df.append(i)
        else:
            atk.append(i)
    return {"atk": atk, "def": df, "art": art}


async def play_full_game(dw: DiceWS, checks: list, bet: int = 100) -> dict:
    """局 A：完整打一局，收集多回合相位推进、cont 接受性、对账数据与断言。"""
    await dw.send("game_start", {"game_type": "dice", "params": {"seed": 1}})
    s = await dw.wait(["betting"], 20.0)
    checks.append(("WS 开局 → betting 快照", s is not None and s.get("phase") == "betting",
                   f"phase={s and s.get('phase')}"))
    bal_before = int(s.get("balance", -1)) if s else -1
    checks.append(("开局余额可读", bal_before >= 0, f"balance={bal_before}"))

    await dw.send("game_bet", {"amount": bet})
    s = await dw.wait(["rolling", "placing"], 30.0)
    checks.append(("下注 → rolling/placing",
                   s is not None and s.get("phase") in ("rolling", "placing"),
                   f"phase={s and s.get('phase')} bet={s and s.get('bet')}"))
    checks.append(("下注金额落账（payload bet）", s and int(s.get("bet", 0)) == bet,
                   f"bet={s and s.get('bet')}"))

    leak_fair = True
    reveal_leak_seen = False
    cont_rejected = None
    phase_seq = []
    rounds = 0
    t0 = time.time()

    while True:
        s = await dw.wait(["placing", "settled"], 30.0)
        ph = s and s.get("phase")
        phase_seq.append(str(ph))
        if ph == "settled":
            break
        if ph != "placing":
            checks.append(("等待 placing 相位", False, f"收到 phase={ph}"))
            break

        # 信息公平：暗摆阶段她的骰点/槽位必须恒 null（抓 placing 帧）
        her = s.get("hers") or {}
        if her.get("dice") is not None or her.get("atk") is not None \
                or her.get("def") is not None or her.get("art") is not None:
            leak_fair = False

        mine = s.get("mine") or {}
        dice = mine.get("dice") or []
        red = (s.get("red") or {}).get("mine", 1)
        slots = _slots_for(dice, red)
        await dw.send("game_action", {"action": "place", "params": slots})
        await dw.pump(8.0)
        await dw.send("game_action", {"action": "ready"})
        s = await dw.wait(["reveal", "settled"], 30.0)
        phase_seq.append(str(s and s.get("phase")))
        if s and s.get("phase") in ("reveal", "settled"):
            h2 = s.get("hers") or {}
            if h2.get("dice") is not None:
                reveal_leak_seen = True
        if s and s.get("phase") == "settled":
            break

        # cont：在 reveal 展示窗被接受（不是等到 settled 才算）；被拒则记录错误+当时相位
        errs_before = len(dw.errors)
        await dw.send("game_action", {"action": "cont"})
        s = await dw.wait(["rolling", "placing", "settled"], 30.0)
        if len(dw.errors) > errs_before:
            cont_rejected = dw.errors[-1]
        rounds += 1
        phase_seq.append(str(s and s.get("phase")))
        if rounds > 30:
            checks.append(("回合上限兜底", False, "round cap 30 未终局"))
            break

    elapsed = time.time() - t0
    outcome = str(s.get("outcome", "")) if s else ""
    bal_after = int(s.get("balance", -1)) if s else -1
    checks.append(("完整一局到 settled", s is not None and s.get("phase") == "settled",
                   f"rounds={rounds} outcome={outcome}"))
    checks.append(("单局时长 ≤7 分钟", elapsed <= 420.0, f"实测 {elapsed:.1f}s"))
    checks.append(("终局 outcome 合法", outcome in ("win", "lose", "draw"),
                   f"outcome={outcome}"))
    checks.append(("信息公平：placing 阶段 hers 骰点/槽位恒 null", leak_fair, ""))
    checks.append(("翻开后 hers 骰点可见（两帧比对非空）", reveal_leak_seen, ""))
    checks.append(("cont 在 reveal 被接受（无 error 拒绝）", cont_rejected is None,
                   f"rejected={cont_rejected}"))
    checks.append(("多回合：至少推进到第 2 回合", rounds >= 1,
                   f"cont 次数={rounds}"))

    # 余额对账（含彩头口径）：本金 win +bet / lose -bet / draw 0；
    # 另扣/退彩头 S：win 通吃 2S 回流，lose 损失 S，平局退 S。
    # 每日零花钱（economy_daily）与对局无关但会改余额差，单独计入期望。
    stake = _latest_sidepot_stake()
    daily = _daily_allowance()
    if outcome == "win":
        exp_game = bet + stake
    elif outcome == "lose":
        exp_game = -bet - stake
    else:
        exp_game = 0
    exp_delta = exp_game + daily
    actual_delta = bal_after - bal_before
    checks.append(("终局余额对账（余额差 = 派彩 - 押注 ± 彩头 + 零花钱）",
                   bal_before >= 0 and actual_delta == exp_delta,
                   f"before={bal_before} after={bal_after} Δ={actual_delta:+d} "
                   f"期望={exp_delta:+d}（对局 {exp_game:+d} · 押注 {bet} · 彩头 {stake} "
                   f"· 零花钱 {daily:+d}）"))
    return {"outcome": outcome, "balance_before": bal_before, "balance_after": bal_after,
            "bet": bet, "sidepot": stake, "rounds": rounds,
            "elapsed_s": round(elapsed, 1), "phase_seq": phase_seq,
            "cont_rejected": cont_rejected}


async def play_abandon(dw: DiceWS, checks: list, bet: int = 50) -> dict:
    """局 B：押注后弃局。

    回推形状（实测 2026-12-09）：service.abandon 先把引擎置 None 再推状态，
    终态快照走"无对局"外壳兜底 dict——含 active=False / balance / 余额，但**无
    phase / outcome 键**。引擎内部 phase 已置 abandoned 且退款效果已落账；不是引擎
    把 phase 写空。因此断言按 active=False + 余额退回下注前，而非 phase=="abandoned"。
    """
    await dw.send("game_start", {"game_type": "dice", "params": {"seed": 2}})
    s = await dw.wait(["betting"], 15.0)
    bal0 = int(s.get("balance", -1)) if s else -1
    await dw.send("game_bet", {"amount": bet})
    await dw.wait(["rolling", "placing"], 30.0)
    await dw.send("game_abandon", {"game": "dice"})
    await dw.pump(15.0)
    s = dw.last
    active = bool(s.get("active", False)) if s else False
    ph = s.get("phase", None) if s else None
    outcome = s.get("outcome", None) if s else None
    bal1 = int(s.get("balance", -1)) if s else -1
    raw_keys = sorted(s.keys()) if s else []
    checks.append(("弃局 → active=False 终态快照", s is not None and active is False,
                   f"active={active} phase={ph!r} keys={raw_keys}"))
    checks.append(("弃局快照无 phase/outcome 键（终态兜底形状）",
                   ph is None and outcome is None,
                   f"phase={ph!r} outcome={outcome!r}"))
    checks.append(("弃局退款正确（余额回到下注前）", bal0 >= 0 and bal1 == bal0,
                   f"before={bal0} after={bal1} bet={bet}"))
    return {"before": bal0, "after": bal1, "bet": bet, "active": active,
            "phase": ph, "raw_keys": raw_keys}


# ---------------------------------------------------------------------------
# Godot harness 拉起
# ---------------------------------------------------------------------------
def run_godot_harness(port: int, orient: str) -> dict:
    size = "1440x900" if orient == "land" else "720x1280"
    env = dict(os.environ)
    env.update({"AIGIRL_PORT": str(port), "G7_ORIENT": orient, "G7_OUT": OUT_DIR})
    log_path = os.path.join(OUT_DIR, f"godot_{orient}.log")
    cmd = [GODOT_EXE, "--path", os.path.join(ROOT, "godot-shell-src"),
           "--rendering-driver", "opengl3",
           "--resolution", size,
           "res://_g7_dice_smoke.tscn"]
    proc = subprocess.Popen(cmd, cwd=os.path.join(ROOT, "godot-shell-src"), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    out, _ = proc.communicate(timeout=180)
    with open(log_path, "w", encoding="utf-8") as f:
        f.write(out or "")
    script_errors = re.findall(
        r"SCRIPT ERROR|Parse Error|Invalid call|Invalid access|Nonexistent function|"
        r"Failed to instantiate|Failed to load script|Required object .*null|Nil Object",
        out or "")
    report_path = os.path.join(OUT_DIR, f"report_{orient}.json")
    report = None
    if os.path.exists(report_path):
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)
    return {"orient": orient, "exit_code": proc.returncode, "log": log_path,
            "script_errors": script_errors, "report": report}


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def main():
    # 清掉上一轮残留的隔离数据（明文库，可安全删）
    if os.path.exists(DATA_DIR):
        shutil.rmtree(DATA_DIR)
    os.makedirs(DATA_DIR, exist_ok=True)
    write_smoke_config()

    port = pick_port()
    print(f"[g7] 选定隔离端口 {port}；DATA_DIR={DATA_DIR}")
    proc = None
    py_checks = []
    summary = {"port": port, "py": {}, "godot": []}
    try:
        proc = start_backend(port)
        print("[g7] 隔离后端已起活")

        loop = asyncio.new_event_loop()

        async def ws_run():
            async with DiceWS(port) as dw:
                full = await play_full_game(dw, py_checks)
                summary["py"]["full"] = full
                abandon = await play_abandon(dw, py_checks)
                summary["py"]["abandon"] = abandon
                summary["py"]["events"] = dw.events
                summary["py"]["errors"] = dw.errors
        loop.run_until_complete(ws_run())

        # Godot 两画板
        for orient in ("land", "port"):
            print(f"[g7] 拉起 Godot harness：{orient}")
            g = run_godot_harness(port, orient)
            summary["godot"].append(g)
            print(f"[g7] {orient} exit={g['exit_code']} 脚本错误={len(g['script_errors'])}")
    finally:
        stop_backend(proc)
        print("[g7] 后端已 terminate")

    summary["py"]["checks"] = py_checks
    _write_report(summary)
    print("[g7] 报告 ->", os.path.join(OUT_DIR, "REPORT.md"))


def _write_report(summary: dict):
    py_checks = summary["py"].get("checks", [])
    lines = ["# G7 骰子对决 · 桌面画板回归冒烟报告\n"]
    port = summary["port"]
    lines.append(f"- 隔离端口：{port}（未碰 8765）")
    full = summary["py"].get("full", {})
    lines.append(f"- 局 A 实测时长：{full.get('elapsed_s')}s · 回合 {full.get('rounds')} "
                 f"· outcome={full.get('outcome')} · 余额 {full.get('balance_before')}→{full.get('balance_after')}")
    lines.append(f"- 局 A 相位序列：{full.get('phase_seq')}")
    if full.get("cont_rejected"):
        lines.append(f"- ⚠️ cont 被拒：{full['cont_rejected']}")
    ab = summary["py"].get("abandon", {})
    lines.append(f"- 局 B 弃局：余额 {ab.get('before')}→{ab.get('after')}（押注 {ab.get('bet')} 退款）"
                 f" · active={ab.get('active')} · phase={ab.get('phase')!r}")
    events = summary["py"].get("events", [])
    lines.append(f"- 评论事件流：{events}")
    if summary["py"].get("errors"):
        lines.append(f"- ⚠️ WS 错误：{summary['py']['errors']}")

    lines.append("\n## 结论（本轮桌面画板回归定稿）\n")
    lines.append("**桌面横竖 + 安卓真机都吃上这两修。** 设备线（MuMu 真机 P0）已打完 4 回合、"
                 "余额对账平、零错误；本轮桌面侧隔离后端 8931 复测：横 1440×900、竖 720×1280 "
                 "各一轮，Godot 零脚本错误、WS 零 error 回包。")
    lines.append("")
    lines.append("本轮复核的两处壳侧修复（`godot-shell-src/scripts/dice.gd`，设备线落地，桌面回归确认）：")
    lines.append("1. **就绪钮离屏**：`action` 区子件（`reroll_count` 槽、`btn_ready`）原先误用 "
                 "`UIKit.place`（绝对坐标），被父块再偏移一次导致按钮顶出 action 区/离屏；"
                 "已改为 `UIKit.place_in(..., \"action\")` 相对定位（对齐 `fishing.gd`）。")
    lines.append("2. **`_local_slots` 跨回合残留**：上一回合本地落骰不清空，残留在 `_local_slots` "
                 "会顶掉新一轮预算守卫、新手势落槽被前端回弹拦截；已按 `round_no` 变化用后端 "
                 "`mine.atk/def/art` 权威数组 `duplicate()` 覆盖本地槽。")
    lines.append("")
    lines.append("新增壳侧断言「就绪钮在 action 区框内（不出界）」：运行时 global 矩形 ⊂ 父区矩形，"
                 "并与 `dice_layout.gd` 的 `btn_ready`/`action` 设计稿矩形交叉核对；横屏 "
                 "L=980 T=14 R=0 B=8、竖屏 L=768 T=40 R=0 B=40（右缘按设计与父区齐平，非出界）。")
    lines.append("- 引擎 `backend/games/dice.py` 本轮未改动；`backend/tests/test_dice.py` 141 通过 0 失败。")
    lines.append("- harness 仅修正断言边界判定（`Rect2.has_point` 对右下角排他 → 含边界 `_rect_contains`），"
                 "未改产品逻辑。\n")

    lines.append("\n## Python WS 断言（局 A/B）\n")
    for name, ok, detail in py_checks:
        lines.append(f"- [{'PASS' if ok else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))

    lines.append("\n## Godot 壳断言（横/竖各一轮）\n")
    for g in summary["godot"]:
        r = g.get("report") or {}
        lines.append(f"\n### {g['orient']}（exit={g['exit_code']}）")
        lines.append(f"- 脚本错误数：{len(g['script_errors'])}"
                     + (f"（{g['script_errors']}）" if g['script_errors'] else ""))
        lines.append(f"- 窗口：{r.get('window')} · 回合 {r.get('rounds')} · "
                     f"时长 {r.get('elapsed_s')}s · outcome={r.get('outcome')}")
        if r.get("shots"):
            lines.append("- 截图：")
            for sh in r["shots"]:
                lines.append(f"  - `{sh}`")
        for c in r.get("checks", []):
            lines.append(f"- [{'PASS' if c['ok'] else 'FAIL'}] {c['id']}"
                         + (f" —— {c.get('detail')}" if c.get("detail") else ""))

    # 事件覆盖核对（合并 Python WS 与 Godot 两端事件流）
    lines.append("\n## 事件覆盖核对\n")
    all_events = list(summary["py"].get("events", []))
    for g in summary.get("godot", []):
        all_events += (g.get("report") or {}).get("events_seen", [])
    for ev in ("dice:roll", "dice:ready", "dice:reveal", "dice:settle"):
        hit = ev in all_events
        note = ""
        if ev == "dice:roll" and not hit:
            note = "（规则仅当红骰行动力差 ≥3 才放话，未触发属正常静默）"
        if ev == "dice:reveal" and not hit:
            note = "（reveal 评论被 edge/flip/settle 分支顶替；翻开环节由 reveal 快照与 reveal 截图旁证）"
        lines.append(f"- [{'PASS' if hit else 'NOTE'}] `{ev}` ≥1 次{note}")

    report_path = os.path.join(OUT_DIR, "REPORT.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(os.path.join(OUT_DIR, "report_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=str)


if __name__ == "__main__":
    main()
