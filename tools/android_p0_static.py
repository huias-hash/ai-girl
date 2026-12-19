#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0 隔离静态服务器：镜像后端 /godot 挂载，供 MuMu 内置浏览器加载壳 web 产物。

用途（仅 P0 验证 COOP/COEP）：
- 不连数据库、不初始化 LLM、不跑 FastAPI 护栏；纯静态托管仓库内现成的 Godot web 产物。
- 目录锚点与 backend/app/composition.py 的 _godot_dir 一致：
  <repo>/electron/renderer/game/godot，浏览器入口 http://<host>:8931/shell/
- 响应头刻意与后端 StaticFiles 对齐：Cache-Control: no-store、ACAO:*；
  **不** 发 Cross-Origin-Opener-Policy / Cross-Origin-Embedder-Policy（本产品为 nothreads 构建）。

用法：
    python tools/android_p0_static.py            # 默认 0.0.0.0:8931
    python tools/android_p0_static.py 9000      # 自定义端口
"""
import http.server
import os
import socketserver
import sys
import urllib.parse

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GODOT_DIR = os.path.join(REPO_ROOT, "electron", "renderer", "game", "godot")

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".pck": "application/octet-stream",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".json": "application/json",
    ".css": "text/css; charset=utf-8",
    ".worklet.js": "text/javascript; charset=utf-8",
}


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=GODOT_DIR, **kwargs)

    def end_headers(self):
        # 对齐后端 _NoCacheStaticFiles + 媒体 CORS；不添加任何 COOP/COEP 头。
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def guess_type(self, path):
        ext = os.path.splitext(path)[1].lower()
        return MIME.get(ext, super().guess_type(path))

    def log_message(self, fmt, *args):
        sys.stderr.write("[p0-static] %s\n" % (fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8931
    if not os.path.isdir(GODOT_DIR):
        sys.exit("godot product dir not found: %s" % GODOT_DIR)
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("0.0.0.0", port), Handler) as httpd:
        print("P0 static serving %s on http://0.0.0.0:%d/shell/" % (GODOT_DIR, port))
        httpd.serve_forever()


if __name__ == "__main__":
    main()
