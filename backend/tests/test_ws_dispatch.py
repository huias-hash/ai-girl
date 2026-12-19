"""/ws 分发层行为回归（TestClient 真握手，零出网）。

运行：python tests/test_ws_dispatch.py
覆盖（对照 app/ws.py 分发循环）：
- 连接即收到一条 game_state 欢迎快照（payload.active 为 bool）
- 发非 JSON 文本 → error{code:'invalid_message'} 且连接保持（循环 continue）
- 发 {"type":"no_such_type"} → error{code:'unknown_type'}
- 发 {"type":"ping","payload":{}} → pong
- 缺 payload 的消息：分发层 `data.get("payload") or {}` 兜底为空 dict，
  ping 不带 payload 仍正常回 pong
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须先于 import main：把后端整个装配进临时数据目录（同 test_phase0 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_wsd_")

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

client = TestClient(main.app, base_url="http://127.0.0.1:8765")
# starlette TestClient 的 WS 握手 Host 恒为 testserver，与 base_url 无关，显式带上
_LOCAL_HOST = {"Host": "127.0.0.1:8765"}

with client.websocket_connect("/ws", headers=_LOCAL_HOST) as cw:
    # ---- 欢迎快照 ----
    msg = cw.receive_json()
    payload = msg.get("payload") or {}
    check("连接即收到 game_state", msg.get("type") == "game_state", str(msg)[:120])
    check("快照 payload.active 为 bool", isinstance(payload.get("active"), bool),
          repr(payload.get("active")))
    check("快照带余额", isinstance(payload.get("balance"), int),
          repr(payload.get("balance")))

    # 连接即推的 chain_status 初始快照（搜索命中源/TTS 层级/ASR 引擎），先消费掉
    chain = cw.receive_json()
    check("连接即收到 chain_status", chain.get("type") == "chain_status", str(chain)[:120])

    # ---- 非 JSON 文本 ----
    cw.send_text("not-json{{{")
    err = cw.receive_json()
    check("非 JSON → invalid_message", err.get("type") == "error"
          and (err.get("payload") or {}).get("code") == "invalid_message", str(err)[:120])

    # ---- 未知类型 ----
    cw.send_json({"type": "no_such_type"})
    err = cw.receive_json()
    check("未知类型 → unknown_type", err.get("type") == "error"
          and (err.get("payload") or {}).get("code") == "unknown_type", str(err)[:120])

    # ---- ping（错误后连接仍活着，循环未退出）----
    cw.send_json({"type": "ping", "payload": {}})
    pong = cw.receive_json()
    check("ping → pong", pong.get("type") == "pong", str(pong)[:120])

    # ---- 缺 payload：兜底空 dict ----
    cw.send_json({"type": "ping"})
    pong = cw.receive_json()
    check("缺 payload 兜底空 dict 仍回 pong", pong.get("type") == "pong", str(pong)[:120])

    # ---- shop_list（批4 A2-1）：应答带 her_purse（她的零花钱只读展示）----
    cw.send_json({"type": "shop_list", "payload": {}})
    shop = cw.receive_json()
    check("shop_list → shop_items 带 her_purse", shop.get("type") == "shop_items"
          and isinstance((shop.get("payload") or {}).get("her_purse"), int),
          str(shop)[:160])

    # ---- proactive_reaction（批4 A5）：无应答类型，未知 kind 静默忽略不炸连接 ----
    cw.send_json({"type": "proactive_reaction", "payload": {"kind": "no_such_kind"}})
    cw.send_json({"type": "ping", "payload": {}})
    pong = None
    for _ in range(3):  # 容忍中间偶发推送，读到 pong 为止
        pong = cw.receive_json()
        if pong.get("type") == "pong":
            break
    check("proactive_reaction 静默后连接仍活", pong is not None and pong.get("type") == "pong",
          str(pong)[:120])

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
