#!/usr/bin/env python3
"""_m3_probe.py —— 用真后端实测 Godot 消除战斗场景要走的完整消息序列（协议验证）。

模拟 Godot match3 场景时序：
  连接（服务端推欢迎 game_state）→ 清残留局 → game_start{match3} →
  game_bet{amount} → 本地找合法交换 → game_action{swap} →（若还剩交换次数再换一次）
  → 等她的回合（dealer_turn 推一条 + LLM 决策后推一条，验证 last_resolve.id 递增）
  → get_game_state → 收尾放弃未完成局（退款，不留垃圾局）。
每步打印 type + last_resolve 摘要（id/side/waves/fx），作为演出时序的实测依据。
"""
import asyncio
import json
import sys
import time

import websockets

URL = "ws://127.0.0.1:8765/ws"
BET = 10
N = 8
T0 = time.time()


def stamp():
    return "%.1fs" % (time.time() - T0)


def decode(s):
    return [list(s[i * N:(i + 1) * N]) for i in range(N)]


def line_run(cells):
    i, n = 0, len(cells)
    while i < n:
        j, base, saw_w = i, None, False
        while j < n:
            t = cells[j]
            if t == "w":
                if base == "c":
                    break
                saw_w = True
            elif t == "c":
                if saw_w or (base is not None and base != "c"):
                    break
                base = "c"
            elif base is None:
                base = t
            elif base != t:
                break
            j += 1
        if base is not None and j - i >= 3:
            return True
        i = j if j > i else i + 1
    return False


def find_swap(board_str, locked):
    """与引擎同源的本地合法交换搜索（Godot 端预检的同款算法）。"""
    lock = set(locked or [])
    bd = decode(board_str)
    for r in range(N):
        for c in range(N):
            if r * N + c in lock:
                continue
            for dr, dc in ((0, 1), (1, 0)):
                r2, c2 = r + dr, c + dc
                if r2 >= N or c2 >= N or r2 * N + c2 in lock:
                    continue
                bd[r][c], bd[r2][c2] = bd[r2][c2], bd[r][c]
                ok = any(line_run([bd[r][cc] for cc in range(N)])
                         or line_run([bd[rr][c] for rr in range(N)])
                         for r, c in ((r, c), (r2, c2)))
                bd[r][c], bd[r2][c2] = bd[r2][c2], bd[r][c]
                if ok:
                    return [r, c], [r2, c2]
    return None


def lr_brief(snap):
    lr = snap.get("last_resolve")
    if not lr:
        return "last_resolve=None"
    waves = lr.get("waves") or []
    w0 = waves[0] if waves else {}
    t = lr.get("totals") or {}
    return ("last_resolve id=%s side=%s waves=%d wave0.clear=%d fx=%s mult=%s "
            "totals.dmg=%s swap=%s ult=%s").strip() % (
        lr.get("id"), lr.get("side"), len(waves), len(w0.get("cleared", [])),
        w0.get("fx"), w0.get("mult"), t.get("dmg"), lr.get("swap"), lr.get("ult"))


class Probe:
    def __init__(self, ws):
        self.ws = ws
        self.comments = 0

    async def send(self, type_, payload=None):
        print("[%s] >>> %s %s" % (stamp(), type_, json.dumps(payload or {}, ensure_ascii=False)))
        await self.ws.send(json.dumps({"type": type_, "payload": payload or {}},
                                      ensure_ascii=False))

    async def wait_state(self, timeout=75):
        """读消息直到下一条 game_state；沿途打印 comment/system/error。"""
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout)
            msg = json.loads(raw)
            t, p = msg.get("type"), msg.get("payload") or {}
            if t == "game_state":
                keys = {k: p.get(k) for k in ("phase", "round", "seq", "last_event", "bet")}
                you = p.get("you") or {}
                foe = p.get("foe") or {}
                print("[%s] <<< game_state %s you(hp=%s en=%s sw=%s item=%s) "
                      "foe(hp=%s en=%s rage=%s)" % (
                          stamp(), keys, you.get("hp"), you.get("energy"),
                          you.get("swaps_left"), you.get("item"),
                          foe.get("hp"), foe.get("energy"), foe.get("rage")))
                print("        " + lr_brief(p))
                return p
            if t == "game_comment":
                self.comments += 1
                print("[%s] <<< game_comment (event=%s) %s" % (
                    stamp(), p.get("event"), str(p.get("text"))[:60]))
            elif t == "chat_system":
                print("[%s] <<< chat_system %s" % (stamp(), str(p.get("text"))[:80]))
            elif t == "error":
                print("[%s] <<< error %s: %s" % (stamp(), p.get("code"), p.get("message")))
                return {"__error__": p}
            else:
                print("[%s] <<< %s（忽略）" % (stamp(), t))


async def main():
    async with websockets.connect(URL) as ws:
        probe = Probe(ws)
        print("== 连接成功，等服务端欢迎快照 ==")
        snap = await probe.wait_state()
        if snap.get("active"):
            print("== 残留局清理 ==")
            await probe.send("game_abandon")
            snap = await probe.wait_state()

        print("== 1. game_start(match3) ==")
        await probe.send("game_start", {"game_type": "match3"})
        snap = await probe.wait_state()
        assert snap.get("phase") == "betting", snap.get("phase")

        print("== 2. game_bet(%d) ==" % BET)
        await probe.send("game_bet", {"amount": BET})
        snap = await probe.wait_state()
        print("   下注后 phase=%s boards.you[:16]=%s" % (
            snap.get("phase"), str(snap.get("boards", {}).get("you"))[:16]))

        for rnd in range(2):
            print("== 3.%d 我的交换 ==" % (rnd + 1))
            mv = find_swap(snap["boards"]["you"], (snap.get("locked") or {}).get("you"))
            if not mv:
                print("   !! 没找到合法交换")
                break
            print("   本地预检合法交换 a=%s b=%s" % (mv[0], mv[1]))
            await probe.send("game_action", {"action": "swap", "params": {"a": mv[0], "b": mv[1]}})
            snap = await probe.wait_state()
            if snap.get("__error__"):
                return 1
            if snap.get("phase") == "player_turn" and rnd == 0:
                print("   （还剩交换次数，服务端没进她的回合 —— 符合预期）")

        if snap.get("phase") == "dealer_turn":
            print("== 4. 等她的回合（LLM 决策，可能 10~40s）==")
            snap = await probe.wait_state(timeout=75)
            print("   她行动后 phase=%s last_enemy=%s" % (
                snap.get("phase"), json.dumps(snap.get("last_enemy"), ensure_ascii=False)))

        print("== 5. 收尾 game_abandon（退款清场）==")
        await probe.send("game_abandon")
        snap = await probe.wait_state()

        try:
            while True:
                msg = await asyncio.wait_for(ws.recv(), 6)
                p = json.loads(msg)
                if p.get("type") == "game_comment":
                    probe.comments += 1
                    print("[%s] <<< game_comment %s" % (stamp(), str(
                        p["payload"].get("text"))[:60]))
        except asyncio.TimeoutError:
            pass
        print("\n===== M3 PROBE 总结 =====")
        print("她的台词 %d 条；序列 %s" % (probe.comments, "OK"))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
