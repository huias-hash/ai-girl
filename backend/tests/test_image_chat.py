"""图片聊天回归测试：图片必须以 base64 内嵌传给 vision 模型。

背景 bug：曾把本机 http://127.0.0.1:8765/images/... 链接直接发给远端 API，
服务器无法访问导致 400 Bad Request（此类 400 = 真回归，exit 1）。
运行：python tests/test_image_chat.py（真实调用配置里的 vision 槽模型——**本套件
是 run_all 里唯一出网套件**，模型环境不可用时按"环境失败"退出 77，run_all 不计回归）：
  exit 0  = 通过
  exit 1  = 真失败（如 400 Bad Request、落库缺 asset_ids）
  exit 77 = 环境失败（模型 401/403/429、模型名不存在、连接超时/无响应——跳过非回归）
"""
import base64
import faulthandler
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import zlib

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

REAL_CONFIG = os.path.join(os.environ["APPDATA"], "ai-desktop-companion", "data", "config.json")
TMPDIR = tempfile.mkdtemp(prefix="aigirl_img_")
os.environ["DATA_DIR"] = TMPDIR
shutil.copyfile(REAL_CONFIG, os.path.join(TMPDIR, "config.json"))
print(f"[img] DATA_DIR = {TMPDIR}")

# 环境失败识别（2026-10-17）：两级兜底——
# ①100s 看门狗线程（daemon，os._exit(77)）：模型/网络无响应时按"环境失败"退出，
#   不再以通用 exit 1 冒充回归（此前 120s faulthandler 硬杀，无法区分两类失败）；
# ②150s faulthandler 真卡死兜底（看门狗自身失常时才会走到，dump 栈后 exit）。
faulthandler.dump_traceback_later(150, exit=True)

# 环境失败特征（匹配即 77 跳过；400 Bad Request"服务器取不到图"是真回归，不在此列）
_ENV_SIGNS = ("403", "401", "429", "unauthorized", "forbidden", "not found",
              "does not exist", "不存在", "timeout", "timed out", "超时",
              "connect", "连接", "proxy", "ssl", "dns")


def _watchdog() -> None:
    """100s 无响应 → 环境失败（77）；正常路径先 cancel，不会走到这里。"""
    print("  ⚠ 环境失败：100 秒内模型无响应（网络/模型不可用），exit 77")
    sys.stdout.flush()
    os._exit(77)


def _is_env_failure(msg: str) -> bool:
    low = (msg or "").lower()
    return any(s in low for s in _ENV_SIGNS)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def tiny_png() -> str:
    """64x64 左红右蓝 PNG 的 data URL（内容对视觉模型足够明确，避免 1x1 退化图误报）。"""
    W = H = 64
    red = b"\x00" + b"\xff\x00\x00" * (W // 2)
    blue = b"\x00\x00\xff" * (W // 2)
    raw = (red + blue) * H

    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        return c + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def main_test():
    client = TestClient(main.app)
    # 本机护栏（重构方案 0.2）：TestClient 默认 Host=testserver 会被拒，显式带本机 Host
    with client.websocket_connect("/ws", headers={"Host": "127.0.0.1:8765"}) as ws:
        ws.receive_json()  # 连接即推 game_state

        ws.send_json({"type": "chat", "payload": {
            "message": "我发了张图片给你，图片里主要是什么颜色？一句话回答",
            "images": [tiny_png()],
        }})
        wd = threading.Timer(100, _watchdog)
        wd.daemon = True   # 关键：非 daemon 会在正常退出时被 join，白等 100s 再 77
        wd.start()
        full = ""
        err = None
        done = False
        deadline = time.time() + 90
        while time.time() < deadline:
            m = ws.receive_json()
            if m["type"] == "chat_chunk":
                full += m["payload"]["text"]
            elif m["type"] == "chat_done":
                done = True
                break
            elif m["type"] == "error":
                err = m["payload"].get("message")
                break
        wd.cancel()
        if err:
            if _is_env_failure(err):
                print(f"  ⚠ 环境失败（模型/网络不可用，跳过非回归）: {err}")
                sys.exit(77)
            print(f"  ✗ 图片聊天失败: {err}")
            sys.exit(1)
        if not done:
            print("  ⚠ 环境失败：90 秒内未见 chat_done（模型无响应/网络不可达），exit 77")
            sys.exit(77)
        ok = len(full.strip()) > 0
        print(f"  {'✓' if ok else '✗'} 图片聊天成功，她的回答: {full.strip()[:60]!r}")

        # 消息落库带 asset_ids，前端可回显缩略图（主库 SQLCipher 加密，用 DB_KEY 打开）
        from security.db_crypto import connect as db_connect
        conn = db_connect(os.path.join(TMPDIR, "database.db"), main.DB_KEY, readonly=True)
        row = conn.execute(
            "SELECT asset_ids, content FROM messages WHERE role='user' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assets = json.loads(row["asset_ids"] or "[]")
        print(f"  {'✓' if assets else '✗'} 图片落盘并记入消息 asset_ids: {assets}")
        img_file = os.path.join(TMPDIR, "images", os.path.basename(assets[0])) if assets else ""
        print(f"  {'✓' if img_file and os.path.exists(img_file) else '✗'} 图片文件存在")
        conn.close()
        sys.exit(0 if ok and assets else 1)


if __name__ == "__main__":
    main_test()
