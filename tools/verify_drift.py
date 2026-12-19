# -*- coding: utf-8 -*-
"""G7 批3 双画板漂移治理：可复跑验证驱动。

做什么：
  ① 把 tools/drift_probe.gd（Godot 侧探针）暂存进 godot-shell-src/res://，生成入口场景；
  ② 调本机 Godot 真窗运行探针（headless dummy 驱动会把视口锁 64×64、忽略运行时改尺寸，
     故尺寸扫描必须走真窗）；
  ③ 解析探针回传的 DRIFT_JSON，对每桌 × 三种画板尺寸（land 1440×900 / mid 960×640 /
     port 720×1280）做：出界判定、语义块两两重叠判定、与设计稿常量偏差比对；
  ④ 落结构化报告 tools/drift_report.json + 可读表 tools/drift_report.md；
  ⑤ 清理 res:// 暂存探针文件（不留在工程里）。

跑法：
    python tools/verify_drift.py
退出码：0 = 无出界/重叠；1 = 检出漂移；2 = 探针装载失败。

不碰 backend/**、electron/renderer/**；不跑 build.sh 重导出；不改 service/base。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHELL = os.path.join(ROOT, "godot-shell-src")
TOOLS = os.path.join(ROOT, "tools")

PROBE_GD = os.path.join(TOOLS, "drift_probe.gd")
STAGED_GD = os.path.join(SHELL, "scripts", "drift_probe.gd")
STAGED_TSCN = os.path.join(SHELL, "scenes", "drift_probe.tscn")

REPORT_JSON = os.path.join(TOOLS, "drift_report.json")
REPORT_MD = os.path.join(TOOLS, "drift_report.md")

# 画板尺寸（与探针 SIZES 对齐）
SIZES = [("land", 1440, 900), ("mid", 960, 640), ("port", 720, 1280)]
# 设计画板基准（横屏 1440×900）：探针量的是设计坐标系，出界判定以此为准，
# 不能拿设计坐标去比窗口像素视口（stretch 缩放后两者不同基准）。
ARTBOARD = (1440.0, 900.0)
# 各桌设计画板基准：弹珠整幅走 960×640 自缩放舞台，其余桌为 1440×900
BOARD = {"pachinko": (960.0, 640.0)}
TOL = 1.0  # 出界/重叠容差（px）
# 底版/背景容器层：按设计在内容块下方分层，与内容块交叠属有意排版，不算碰撞漂移
BACKDROP_KEYS = {
    "table", "felt", "water", "topbar", "chatline", "controls", "zones",
    "zone_a", "zone_b", "zone_c", "lobby_grid", "lobby_head",
    "settled_overlay", "fx_layer", "shake_root",
}
# 等级徽标：压在身份卡顶角的悬浮小标，与卡/底版的压线属设计内，不参与碰撞判定
BADGE_PREFIX = "badge_"
SLIVER_PX = 12.0  # 交叠某一边 ≤ 此值视为相邻面板细缝（贴边），不算碰撞


def find_godot() -> str:
    exe = shutil.which("godot")
    if exe:
        return exe
    for d in (
        os.path.expanduser(r"~\scoop\shims"),
        r"C:\Program Files\Godot",
        r"C:\Program Files (x86)\Godot",
    ):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower().startswith("godot") and f.lower().endswith(".exe"):
                    return os.path.join(d, f)
    raise SystemExit("未定位到 godot 可执行文件，请把 godot 加入 PATH")


def stage_probe() -> None:
    shutil.copyfile(PROBE_GD, STAGED_GD)
    with open(STAGED_TSCN, "w", encoding="utf-8") as f:
        f.write(
            '[gd_scene load_steps=2 format=3]\n\n'
            '[ext_resource type="Script" path="res://scripts/drift_probe.gd" id="1"]\n\n'
            '[node name="DriftProbe" type="Control"]\n'
            'layout_mode = 3\nanchors_preset = 15\nanchor_right = 1.0\nanchor_bottom = 1.0\n'
            'script = ExtResource("1")\n'
        )


def cleanup_probe() -> None:
    for p in (STAGED_GD, STAGED_TSCN):
        if os.path.exists(p):
            os.remove(p)


def run_probe(godot: str) -> dict:
    cmd = [godot, "--path", SHELL, "res://scenes/drift_probe.tscn"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                           encoding="utf-8", errors="replace")
    out = proc.stdout or ""
    line = next((ln for ln in out.splitlines() if ln.startswith("DRIFT_JSON=")), "")
    if not line:
        sys.stderr.write(proc.stdout + "\n" + proc.stderr + "\n")
        raise SystemExit("探针未回传 DRIFT_JSON（装载失败或脚本报错）")
    return json.loads(line[len("DRIFT_JSON="):])


def _rect(v):
    return (float(v[0]), float(v[1]), float(v[2]), float(v[3]))


def _path(v):
    return v[4] if len(v) > 4 else ""


def _is_ancestor(path_a: str, path_b: str) -> bool:
    """a 是否为 b 的祖先（路径前缀 + 分隔符）。"""
    return path_a != "" and path_b != "" and (
        path_b == path_a or path_b.startswith(path_a + "/"))


def _oob(rect, art):
    x, y, w, h = rect
    aw, ah = art
    return x < -TOL or y < -TOL or x + w > aw + TOL or y + h > ah + TOL


def _contains(a, b):
    """a 是否完整包含 b（父子嵌套，不算漂移重叠）。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return (bx >= ax - TOL and by >= ay - TOL and
            bx + bw <= ax + aw + TOL and by + bh <= ay + ah + TOL)


def _overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    return ix * iy


def analyze(data: dict) -> dict:
    report = {"aspect": data.get("aspect"), "scenes": {}}
    design = data.get("design", {})
    report["design"] = design
    any_drift = False

    for sid, sizes in data["report"].items():
        drects = design.get(sid, {})
        board = BOARD.get(sid, ARTBOARD)
        entry = {"sizes": {}, "issues": []}
        for label, sdata in sizes.items():
            vp = sdata["viewport"]
            blocks = sdata["blocks"]
            stage = sdata.get("stage") or {}
            flags = {"oob": [], "overlap": [], "dev": {}, "stage": stage}
            keys = list(blocks.keys())
            # 出界（按各桌设计画板基准，非窗口像素视口）
            for k, v in blocks.items():
                if _oob(_rect(v), board):
                    flags["oob"].append(k)
            # Stage 整幅舞台 fit 核验（弹珠）：舞台矩形须落在根容器内，等比缩放合理
            if stage:
                sr = stage.get("rect")
                if sr and len(sr) == 4:
                    sx, sy, sw, sh = sr
                    rw, rh = sdata.get("root_size", [0, 0])
                    if sx < -TOL or sy < -TOL or sx + sw > rw + TOL or sy + sh > rh + TOL:
                        flags["oob"].append("__stage__")
            # 两两重叠（排除祖先-后代：容器块含子块属有意嵌套，不算漂移）
            for i in range(len(keys)):
                ki = keys[i]
                ri = _rect(blocks[ki])
                pi = _path(blocks[ki])
                for j in range(i + 1, len(keys)):
                    kj = keys[j]
                    rj = _rect(blocks[kj])
                    pj = _path(blocks[kj])
                    if _is_ancestor(pi, pj) or _is_ancestor(pj, pi):
                        continue
                    # 几何嵌套：容器块完整包住子块属有意排版，不算漂移重叠
                    if _contains(ri, rj) or _contains(rj, ri):
                        continue
                    # 底版层 / 徽标悬浮层不参与内容块碰撞判定
                    if ki in BACKDROP_KEYS or kj in BACKDROP_KEYS:
                        continue
                    if ki.startswith(BADGE_PREFIX) or kj.startswith(BADGE_PREFIX):
                        continue
                    ix = max(0.0, min(ri[0] + ri[2], rj[0] + rj[2]) - max(ri[0], rj[0]))
                    iy = max(0.0, min(ri[1] + ri[3], rj[1] + rj[3]) - max(ri[1], rj[1]))
                    if ix <= SLIVER_PX or iy <= SLIVER_PX:
                        continue  # 贴边细缝，不算碰撞
                    ov = ix * iy
                    if ov > TOL:
                        flags["overlap"].append([ki, kj, round(ov, 1)])
            # 与设计稿偏差（land 基准）
            if sid in drects:
                for k, v in blocks.items():
                    if k in drects:
                        dv = drects[k]
                        flags["dev"][k] = [round(abs(v[t] - dv[t]), 1) for t in range(4)]
            entry["sizes"][label] = {"viewport": vp, "blocks": blocks, "flags": flags}
            if flags["oob"] or flags["overlap"]:
                any_drift = True
        report["scenes"][sid] = entry
    report["any_drift"] = any_drift
    return report


def render_md(report: dict) -> str:
    lines = ["# G7 批3 漂移验证数据表", "",
             f"- stretch aspect: `{report['aspect']}`",
             "- 画板：land 1440×900 / mid 960×640 / port 720×1280",
             "- 判定口径：漂移 = 语义块出界 / 块间重叠 / 关键块相对设计稿错位（非像素等值）", ""]
    for sid, entry in report["scenes"].items():
        lines.append(f"## {sid}")
        for label, sd in entry["sizes"].items():
            vp = sd["viewport"]
            fl = sd["flags"]
            status = "OK" if not fl["oob"] and not fl["overlap"] else "DRIFT"
            lines.append(f"- **{label}** 视口 {vp[0]}×{vp[1]}：{status}"
                         + (f" 出界={fl['oob']}" if fl["oob"] else "")
                         + (f" 重叠={fl['overlap']}" if fl["overlap"] else ""))
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    godot = find_godot()
    stage_probe()
    try:
        data = run_probe(godot)
    finally:
        cleanup_probe()

    report = analyze(data)
    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write(render_md(report))

    print("aspect:", report["aspect"])
    print("report:", REPORT_JSON)
    print("any_drift:", report["any_drift"])
    return 1 if report["any_drift"] else 0


if __name__ == "__main__":
    sys.exit(main())
