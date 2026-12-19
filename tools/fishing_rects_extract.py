# -*- coding: utf-8 -*-
"""视觉稿几何提取（钓鱼）：起 Edge headless → 载 mockup → 执行 tools/mockup_rects.js → 落 JSON。

    python tools/fishing_rects_extract.py                       # 默认：独自垂钓整桌
    python tools/fishing_rects_extract.py --html tools/fishing_track_mockup.html \
        --out tools/fishing_track_rects.json                    # 对决桌追带面板（P5）

产物默认 tools/fishing_solo_rects.json（供 tools/rects_to_gd.py fishing_solo 生成 layout）。
边界：只读本地视觉稿，不联网；页面内 window.MOCKUP_SELS 即该稿的语义块清单。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets
from websockets.sync.client import connect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "tools", "mockup_rects.js")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9223


def _page_ws():
    # 2026-12-17：Edge 新版首次带新 profile 启动会先弹 edge://sync-confirmation-dialog 的 page 目标，
    # 排第一但不是我们的稿子（在上面对它 Page.navigate 会一直等不到回包）→ 只认本稿那条 .html 目标。
    for _ in range(60):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % PORT, timeout=1) as r:
                items = json.load(r)
            for it in items:
                if it.get("type") == "page" and it.get("webSocketDebuggerUrl") \
                        and ".html" in str(it.get("url", "")):
                    return it["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.25)
    raise SystemExit("Edge CDP 未就绪（没找到 .html 页面目标）")


def main():
    ap = argparse.ArgumentParser(description="视觉稿取矩形（本地 file://，不联网）")
    ap.add_argument("--html", default="tools/fishing_solo_mockup.html")
    ap.add_argument("--out", default="tools/fishing_solo_rects.json")
    args = ap.parse_args()
    html = args.html if os.path.isabs(args.html) else os.path.join(ROOT, args.html)
    out_path = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
    HTML, OUT = html, out_path
    with open(JS, encoding="utf-8") as f:
        expr = f.read()
    profile = tempfile.mkdtemp(prefix="edge_rects_")
    # 2026-12-17：本机 Edge 带扩展/沙箱起 headless=new 时渲染进程会 Inspector.targetCrashed（CDP 永远等不到回包）
    # → 加 --no-sandbox + 禁扩展/同步/后台网络；收尾 taskkill /T 连子进程一起清（只 terminate 会留孤儿占 9223）。
    proc = subprocess.Popen([
        EDGE, "--headless=new", "--disable-gpu", "--no-first-run", "--no-sandbox",
        "--disable-extensions", "--disable-sync", "--disable-component-update",
        "--disable-background-networking",
        "--remote-debugging-port=%d" % PORT, "--user-data-dir=" + profile,
        "--window-size=1500,1000", "file:///" + HTML.replace("\\", "/"),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ws_url = _page_ws()
        with connect(ws_url, max_size=None, open_timeout=10) as ws:
            def call(mid, method, params=None):
                ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
                while True:
                    d = json.loads(ws.recv())
                    if d.get("id") == mid:
                        return d.get("result", {})

            call(1, "Page.enable")
            call(2, "Page.navigate", {"url": "file:///" + HTML.replace("\\", "/")})
            # 等本地稿 readyState=complete（最多 10s；原来死等 1.5s 在慢机上会读到空布局）
            jd = {}
            for _ in range(40):
                time.sleep(0.25)
                jd = call(3, "Runtime.evaluate", {
                    "expression": "document.readyState + '|' + document.title + '|' + !!document.querySelector('.artboard')",
                    "returnByValue": True})
                if str(jd.get("result", {}).get("value", "")).startswith("complete|"):
                    break
            print("PAGE", jd.get("result", {}).get("value"))
            res = call(4, "Runtime.evaluate", {
                "expression": expr, "returnByValue": True, "awaitPromise": True})
            if "exceptionDetails" in res:
                raise SystemExit("JS 异常: %s" % res["exceptionDetails"])
            out = res["result"]["value"]
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        print("WROTE", OUT)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
