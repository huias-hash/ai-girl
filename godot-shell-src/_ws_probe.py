#!/usr/bin/env python3
"""_ws_probe.py —— 用真后端实测 Godot 壳要走的完整消息序列（协议验证，不用浏览器）。

模拟 Godot 客户端时序：
  连接（服务端主动推欢迎 game_state）→ 清理残留局（如有）→
  game_start(blackjack) → game_bet(50) → game_action hit →（未结算则 stand）→
  等 settle → get_game_state → 退出前放弃未完成局（退款，不留垃圾局）。
每步打印收到的 type 与关键字段；game_comment（她的 LLM 台词）一并打印——
这是"Godot + 后端 + LLM 台词"全链路的证据。
"""
import asyncio
import json
import sys

import websockets

URL = "ws://127.0.0.1:8765/ws"
BET = 50
SETTLE_TIMEOUT = 120   # 庄家回合走 LLM 决策，单次可达 24s+


def key_fields(snap):
    """快照的关键字段摘要（state_payload 契约）。"""
    if not snap.get("active") and "phase" not in snap:
        return "无对局外壳: balance=%s bet_min=%s bet_max=%s" % (
            snap.get("balance"), snap.get("bet_min"), snap.get("bet_max"))
    ph = snap.get("player_hand", [])
    dh = snap.get("dealer_hand", [])
    p_txt = ",".join(
        "暗" if c.get("hidden") else "%s%s" % (c.get("rank"), c.get("suit")) for c in ph)
    d_txt = ",".join(
        "暗" if c.get("hidden") else "%s%s" % (c.get("rank"), c.get("suit")) for c in dh)
    return ("phase=%s bet=%s balance=%s 玩家[%s]=%s 庄家[%s]=可见%s can_double=%s "
            "result=%s last_event=%s").strip() % (
        snap.get("phase"), snap.get("bet"), snap.get("balance"),
        p_txt, snap.get("player_total"), d_txt,
        snap.get("dealer_visible_total"), snap.get("can_double"),
        snap.get("result"), snap.get("last_event"))


class Probe:
    def __init__(self, ws):
        self.ws = ws
        self.comments = 0
        self.log = []

    async def recv_msg(self, timeout=40):
        raw = await asyncio.wait_for(self.ws.recv(), timeout)
        return json.loads(raw)

    async def send(self, type_, payload=None):
        msg = {"type": type_, "payload": payload or {}}
        print(">>> 发送 %s %s" % (type_, json.dumps(payload or {}, ensure_ascii=False)))
        await self.ws.send(json.dumps(msg, ensure_ascii=False))

    async def wait_state(self, want_phase=None, timeout=SETTLE_TIMEOUT):
        """读消息直到下一条 game_state；沿途记录 game_comment/chat_system。"""
        while True:
            msg = await self.recv_msg(timeout)
            t, p = msg.get("type"), msg.get("payload") or {}
            if t == "game_state":
                line = "<<< game_state %s" % key_fields(p)
                print(line)
                self.log.append(line)
                if want_phase is None or p.get("phase") == want_phase:
                    return p
            elif t == "game_comment":
                self.comments += 1
                line = "<<< game_comment (event=%s) 她说：%s" % (p.get("event"), p.get("text"))
                print(line)
                self.log.append(line)
            elif t == "chat_system":
                print("<<< chat_system %s" % p.get("text"))
            elif t == "error":
                print("<<< error %s: %s" % (p.get("code"), p.get("message")))
                return {"__error__": p}
            else:
                print("<<< %s（忽略）" % t)

    async def settle(self, snap):
        """驱动到结算：玩家回合先站停，庄家回合等她逐张推到 settled。"""
        deadline = asyncio.get_event_loop().time() + SETTLE_TIMEOUT
        while snap.get("phase") not in ("settled", "abandoned") and not snap.get("__error__"):
            if snap.get("phase") == "player_turn":
                await self.send("game_action", {"action": "stand"})
            snap = await self.wait_state()
            if asyncio.get_event_loop().time() > deadline:
                print("!! 超时未结算")
                break
        return snap


async def main():
    async with websockets.connect(URL) as ws:
        probe = Probe(ws)
        print("== 连接成功，等服务端欢迎快照 ==")
        snap = await probe.wait_state()

        # 残留局清理：active 的旧局会堵住单例 Gate（game_conflict）
        if snap.get("active"):
            print("== 发现未完成对局，先 game_abandon 清场 ==")
            await probe.send("game_abandon")
            snap = await probe.wait_state()

        print("== 1. game_start(blackjack) ==")
        await probe.send("game_start", {"game_type": "blackjack"})
        snap = await probe.wait_state("betting")

        print("== 2. game_bet(%d) ==" % BET)
        await probe.send("game_bet", {"amount": BET})
        snap = await probe.wait_state()   # betting→player_turn（或天胡直接 settled）
        if snap.get("phase") == "settled":
            print("== 首两张即分出胜负，跳过要牌 ==")
        else:
            print("== 3. game_action hit ==")
            await probe.send("game_action", {"action": "hit"})
            snap = await probe.wait_state()
            print("== 4. 驱动到结算（stand → 她的庄家回合）==")
            snap = await probe.settle(snap)

        print("== 5. get_game_state（终态快照）==")
        await probe.send("get_game_state")
        snap = await probe.wait_state()

        if snap.get("active"):
            print("== 6. 收尾：放弃未完成局（退款），不留垃圾局 ==")
            await probe.send("game_abandon")
            await probe.wait_state()

        # 台词是后台任务，多等几秒收尾
        try:
            while True:
                msg = await asyncio.wait_for(probe.recv_msg(), 8)
                if msg.get("type") == "game_comment":
                    p = msg["payload"]
                    probe.comments += 1
                    print("<<< game_comment (event=%s) 她说：%s" % (p.get("event"), p.get("text")))
        except asyncio.TimeoutError:
            pass

        print("\n===== PROBE 总结 =====")
        print("收到她的 LLM 台词 %d 条" % probe.comments)
        print("全链路 %s" % ("OK" if not snap.get("__error__") else "存在 error"))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
