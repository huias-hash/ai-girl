"""chain_status / asr_status WS 快照单测（零出网，TestClient 真握手）。

覆盖契约 §4/§5c 对接前端字段：
- 连接即收到 chain_status：search{order,active,hit,hit_index} / tts{tier,model} /
  asr{model,billed} / voice(引擎名)；
- get_asr_status → asr_status{model,paid,billed,price_per_sec,monthly_count,
  monthly_seconds,estimated_cost,realname_required}；
- get_usage_summary → usage_status{asr,tts} 两段汇总。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_chain_")

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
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
_HOST = {"Host": "127.0.0.1:8765"}

with client.websocket_connect("/ws", headers=_HOST) as cw:
    # 首条 game_state，第二条 chain_status（ws_handler 连接即推）
    first = cw.receive_json()
    check("首条为 game_state", first.get("type") == "game_state", str(first)[:120])
    chain = cw.receive_json()
    check("第二条为 chain_status", chain.get("type") == "chain_status", str(chain)[:120])
    p = chain.get("payload") or {}

    search = p.get("search") or {}
    check("search.order 为列表", isinstance(search.get("order"), list), str(search))
    check("search.active 存在", "active" in search, str(search))
    check("search.hit 存在", "hit" in search, str(search))
    check("search.hit_index 存在", "hit_index" in search, str(search))

    tts = p.get("tts") or {}
    check("tts.tier 存在", "tier" in tts, str(tts))
    check("tts.model 存在", "model" in tts, str(tts))

    asr = p.get("asr") or {}
    check("asr.model 存在", "model" in asr, str(asr))
    check("asr.billed 为布尔", isinstance(asr.get("billed"), bool), str(asr))
    check("voice=引擎名", isinstance(p.get("voice"), str) and p["voice"], str(p))

    # get_asr_status
    cw.send_json({"type": "get_asr_status", "payload": {}})
    asr_msg = cw.receive_json()
    check("asr_status 类型", asr_msg.get("type") == "asr_status", str(asr_msg)[:120])
    ap = asr_msg.get("payload") or {}
    for key in ("model", "paid", "billed", "price_per_sec", "monthly_count",
                "monthly_seconds", "estimated_cost", "realname_required"):
        check(f"asr_status 带 {key}", key in ap, str(ap))
    check("realname_required 为布尔", isinstance(ap.get("realname_required"), bool), str(ap))

    # get_usage_summary
    cw.send_json({"type": "get_usage_summary", "payload": {}})
    usage_msg = cw.receive_json()
    check("usage_status 类型", usage_msg.get("type") == "usage_status", str(usage_msg)[:120])
    up = usage_msg.get("payload") or {}
    check("usage_status 含 asr", "asr" in up, str(up))
    check("usage_status 含 tts", "tts" in up, str(up))
    for seg in ("asr", "tts"):
        bucket = (up.get(seg) or {}).get("last_24h") or {}
        check(f"{seg} last_24h 有 count/估算", "count" in bucket and "est_cost" in bucket,
              str(bucket))

print(f"\nchain_status 快照单测：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
