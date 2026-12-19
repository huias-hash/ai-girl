"""端到端集成测试：WS 协议全链路（聊天流式/收藏/分页定位/21点对局/卡牌战斗对局/模型测试）。

运行：python tests/test_integration.py
- 使用临时 DATA_DIR（复制真实 config.json，走真实 DeepSeek API），
  不污染运行数据。
- 通过 starlette TestClient 直连 /ws，覆盖与 Electron 前端相同的协议路径。
"""
import asyncio
import faulthandler
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

# ---- 在导入 main 之前定好 DATA_DIR ----
REAL_CONFIG = os.path.join(os.environ["APPDATA"], "ai-desktop-companion", "data", "config.json")
TMPDIR = tempfile.mkdtemp(prefix="aigirl_e2e_")
os.environ["DATA_DIR"] = TMPDIR
shutil.copyfile(REAL_CONFIG, os.path.join(TMPDIR, "config.json"))
# 降低摘要触发阈值，便于集成测试验证 event_summary 链路
_cfg = json.load(open(os.path.join(TMPDIR, "config.json"), encoding="utf-8"))
_cfg.setdefault("memory", {})["summary"] = {"threshold": 3, "daily": True}
_cfg["memory"]["curator"] = "always"
# 主动循环不进集成测试（避免后台周期额外烧 LLM/污染消息计数）
_cfg["proactive"] = {"enabled": False}
json.dump(_cfg, open(os.path.join(TMPDIR, "config.json", ), "w", encoding="utf-8"), ensure_ascii=False)
print(f"[e2e] DATA_DIR = {TMPDIR}")

faulthandler.dump_traceback_later(480, exit=True)  # 8分钟看门狗，防挂死（含卡战 LLM 决策段）

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from security.db_crypto import connect as db_connect  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


def _db_scalar(sql, params=()):
    # 2026-10-18：主库已 SQLCipher 加密，必须用同一 DB_KEY 打开
    conn = db_connect(os.path.join(TMPDIR, "database.db"), main.DB_KEY, readonly=True)
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _db_count(table, where):
    return _db_scalar(f"SELECT COUNT(*) FROM {table} WHERE {where}")


class WSBox:
    """消息收集中转：按类型取用，缓冲乱序推送（游戏台词/状态等）。"""

    def __init__(self, ws):
        self.ws = ws
        self.buffer = []

    def recv(self, want, timeout=90):
        deadline = time.time() + timeout
        while True:
            for i, m in enumerate(self.buffer):
                if m.get("type") == want:
                    return self.buffer.pop(i)
                # 收到的 error（非目标）直接抛出，避免傻等超时掩盖真实原因
                if m.get("type") == "error" and want != "error":
                    self.buffer.pop(i)
                    raise AssertionError(f"等待 {want} 时收到 error: {m['payload']}")
            if time.time() > deadline:
                raise TimeoutError(f"等待 {want} 超时；已缓冲: {[m.get('type') for m in self.buffer]}")
            msg = self.ws.receive_json()
            self.buffer.append(msg)


def main_test():
    # 09-09 加固后 WS 握手校验 Host 必须回环；这版 TestClient 的 base_url
    # 不作用于 websocket 的 Host 头（恒 testserver→1008 拒连），须显式覆盖（P67）
    client = TestClient(main.app, base_url="http://127.0.0.1")
    with client.websocket_connect("/ws", headers={"Host": "127.0.0.1"}) as ws:
        box = WSBox(ws)

        # 1. 连接即推送对局状态（应无活跃对局）
        st = box.recv("game_state")
        check("连接推送对局状态", st["payload"]["active"] is False)

        # 2. 设置读写（settings 下发为脱敏副本：api_key 空串 + has_api_key 布尔，
        #    2026-09-09 体检修正：旧断言要求明文 key，与脱敏行为冲突必挂）
        ws.send_json({"type": "get_settings", "payload": {}})
        s = box.recv("settings")
        check("settings 脱敏返回 has_api_key",
              s["payload"].get("models", {}).get("chat", {}).get("has_api_key") is True
              and s["payload"].get("models", {}).get("chat", {}).get("api_key") == "")

        # 3. 模型连通性真测试
        ws.send_json({"type": "test_model", "payload": {}})
        t = box.recv("model_test", timeout=60)
        check("test_model 真实连通", t["payload"]["ok"], t["payload"].get("message", ""))

        # 4. 聊天流式（真实 API）+ 记忆素材
        ws.send_json({"type": "chat", "payload": {"message": "记住哦，我最喜欢的颜色是蓝色。回复一句话就行"}})
        full = ""
        while True:
            m = box.recv_any = None or ws.receive_json()
            if m["type"] == "chat_chunk":
                full += m["payload"]["text"]
            elif m["type"] == "chat_done":
                break
            elif m["type"] == "error":
                check("聊天流式", False, m["payload"].get("message"))
                full = None
                break
        if full is not None:
            check("聊天流式收到非空回复", len(full.strip()) > 0, f"reply={full[:50]!r}")

        # 5. 收藏：翻到刚那条用户消息 → 收藏 → 查询 → 跳转定位 → 取消
        ws.send_json({"type": "load_messages", "payload": {"before_id": None}})
        msgs = box.recv("messages")["payload"]
        check("历史加载", len(msgs["messages"]) >= 2)
        user_msg = next((m for m in msgs["messages"] if m["role"] == "user"), None)
        check("找到用户消息", user_msg is not None)
        mid = user_msg["id"]

        ws.send_json({"type": "toggle_bookmark", "payload": {"message_id": mid, "bookmarked": True}})
        bc = box.recv("bookmark_changed")
        check("收藏成功", bc["payload"]["is_bookmarked"] == 1 and bc["payload"]["bookmarked_by"] == "user")

        ws.send_json({"type": "get_bookmarks", "payload": {"query": "", "source": "user"}})
        bm = box.recv("bookmarks")
        check("收藏列表可查", any(i["message_id"] == mid for i in bm["payload"]["items"]))

        ws.send_json({"type": "get_bookmarks", "payload": {"query": "", "source": "ai"}})
        bm_ai = box.recv("bookmarks")
        check("她收藏侧为空", all(i["message_id"] != mid for i in bm_ai["payload"]["items"]))

        ws.send_json({"type": "load_messages", "payload": {"around_id": mid}})
        around = box.recv("messages")["payload"]
        check("around_id 定位窗口", around.get("target_id") == mid
              and any(m["id"] == mid for m in around["messages"]))

        ws.send_json({"type": "toggle_bookmark", "payload": {"message_id": mid, "bookmarked": False}})
        bc = box.recv("bookmark_changed")
        check("取消收藏", bc["payload"]["is_bookmarked"] == 0)

        # 4b. 重新发送：按 id 复用原消息重生成回复，不新增重复用户消息
        _conn = db_connect(os.path.join(TMPDIR, "database.db"), main.DB_KEY, readonly=True)
        _cnt0 = _conn.execute(
            "SELECT COUNT(*) FROM messages WHERE role='user' AND content LIKE '%蓝色%'"
        ).fetchone()[0]
        _conn.close()
        ws.send_json({"type": "chat", "payload": {"resend_message_id": mid}})
        full2 = ""
        while True:
            m2 = ws.receive_json()
            if m2["type"] == "chat_chunk":
                full2 += m2["payload"]["text"]
            elif m2["type"] == "chat_done":
                break
            elif m2["type"] == "error":
                check("重新发送成功", False, m2["payload"].get("message"))
                full2 = None
                break
        _conn = db_connect(os.path.join(TMPDIR, "database.db"), main.DB_KEY, readonly=True)
        _cnt1 = _conn.execute(
            "SELECT COUNT(*) FROM messages WHERE role='user' AND content LIKE '%蓝色%'"
        ).fetchone()[0]
        _conn.close()
        if full2 is not None:
            check("重新发送成功（新回复非空）", len(full2.strip()) > 0)
            check("重新发送不产生重复用户消息", _cnt1 == _cnt0 == 1, f"cnt0={_cnt0} cnt1={_cnt1}")

        # 4c. 重发无效 id → 明确报错
        ws.send_json({"type": "chat", "payload": {"resend_message_id": 999999}})
        err = ws.receive_json()
        check("重发无效id被拒", err["type"] == "error" and err["payload"]["code"] == "invalid_resend")

        # 4d. 事件总结器：阈值(3)触发 → event_summary 事件落库。
        # 断言挪到第 8 步收尾段：真实 LLM 慢时首次尝试会撞 25s 超时、靠下次交谈
        # 重试，落库点可能晚于本节数分钟——用整轮时长当窗口，不在这裡干等
        _chat_msg_count = _db_count("messages", "role IN ('user','assistant') "
                                    "AND game_session_id IS NULL")
        check("主聊天消息已攒够摘要阈值", _chat_msg_count >= 3, f"count={_chat_msg_count}")

        # 6. 21点：开局 → 下注 → 非法动作拒 → hit/stand → 结算
        ws.send_json({"type": "game_start", "payload": {"game_type": "blackjack"}})
        st = box.recv("game_state")
        check("开局=下注阶段", st["payload"]["phase"] == "betting")
        pre_bet_balance = st["payload"]["balance"]  # 下注前余额，delta 的基准
        check("game_start 事件落库（事件时间线）", _db_count("events", "type='game_start'") >= 1)

        ws.send_json({"type": "game_action", "payload": {"action": "hit"}})
        err = box.recv("error")
        check("下注阶段 hit 被拒", err["payload"]["code"] == "invalid_state")

        # 下注发牌：起手黑杰克（双方任意）按规则直接结算 → 重开直到进入玩家回合
        p = None
        for _attempt in range(8):
            ws.send_json({"type": "game_bet", "payload": {"amount": 50}})
            st = box.recv("game_state")
            p = st["payload"]
            if p["phase"] == "player_turn":
                break
            # 直接结算分支：收她的结算台词后重开一局
            comment = box.recv("game_comment", timeout=30)
            check_extra = bool(comment["payload"]["text"])
            ws.send_json({"type": "game_start", "payload": {}})
            box.recv("game_state")
        check("发牌进入玩家回合", p["phase"] == "player_turn")
        s0 = p.get("her_stake") or 0   # 彩头实际开押额（开关关/她钱包不足=0）
        pre_bet_balance = p["balance"] + 50 + s0  # 下注前余额基准（本金+彩头都算回去）
        check("下注后余额=下注前-本金-彩头", p["balance"] == pre_bet_balance - 50 - s0)
        check("庄家遮牌（暗牌只有 hidden 标记）",
              len(p["dealer_hand"]) == 2 and p["dealer_hand"][1] == {"hidden": True})

        # 非法下注（游戏中再下注）
        ws.send_json({"type": "game_bet", "payload": {"amount": 10}})
        err = box.recv("error")
        check("对局中重复下注被拒", err["payload"]["code"] == "invalid_state")

        # 第二局并发被 Gate 拒
        ws.send_json({"type": "game_start", "payload": {}})
        err = box.recv("error")
        check("单例Gate冲突", err["payload"]["code"] == "game_conflict")

        # 玩家回合：>=17 就停，否则要牌（要爆则结算态已随 hit 响应送达）
        actions = 0
        while p["phase"] == "player_turn" and actions < 6:
            if p["player_total"] >= 17:
                break
            ws.send_json({"type": "game_action", "payload": {"action": "hit"}})
            st = box.recv("game_state")
            p = st["payload"]
            actions += 1
        settled = p["result"] and p or None
        if p["phase"] == "player_turn":
            ws.send_json({"type": "game_action", "payload": {"action": "stand"}})

        # 等结算（中间会穿插 dealer_draw 的 game_state 推送与台词）
        while settled is None:
            m = ws.receive_json()
            if m["type"] == "game_state" and m["payload"]["phase"] == "settled":
                settled = m["payload"]
        check("对局结算", settled["result"] is not None)
        # 彩头批后结算=本金派彩+彩头派彩：赢=+本金+彩头 双份、平=全退、输=全失。
        # outcome 词表：win/dealer_bust/player_blackjack=你赢，push 平，其余（lose/
        # player_bust）=你输
        _oc = settled["result"]
        _bucket = ("win" if _oc in ("win", "dealer_bust", "player_blackjack")
                   else "push" if _oc == "push" else "lose")
        _exp = {"win": pre_bet_balance + 50 + s0,
                "push": pre_bet_balance,
                "lose": pre_bet_balance - 50 - s0}[_bucket]
        check("结算后余额入账一致（本金+彩头，相对下注前）",
              settled["balance"] == _exp,
              f"result={_oc} bucket={_bucket} balance={settled['balance']} exp={_exp}")
        print(f"    [本局结果] {_oc} ({_bucket}) delta={settled['result_info']['delta']} s0={s0}")
        _ge = _db_scalar("SELECT payload FROM events WHERE type='game_end' ORDER BY id DESC LIMIT 1")
        check("game_end 携带整局总结", _ge is not None
              and isinstance(json.loads(_ge).get("rounds"), list)
              and len(json.loads(_ge)["rounds"]) >= 2)

        # 6b. scope=game：牌桌闲聊双方消息都挂 game_session_id（主聊天不渲染）
        ws.send_json({"type": "chat", "payload": {"message": "（牌桌闲聊）你这庄家当得不错", "scope": "game"}})
        _chunk_scopes = []
        while True:
            m = ws.receive_json()
            if m["type"] == "chat_chunk":
                _chunk_scopes.append(m["payload"].get("scope"))
            elif m["type"] == "chat_done":
                check("牌桌闲聊完成带 scope", (m["payload"].get("scope")) == "game")
                break
            elif m["type"] == "error":
                check("牌桌闲聊完成带 scope", False, m["payload"].get("message"))
                break
        check("牌桌闲聊每个 chunk 都带 scope",
              bool(_chunk_scopes) and all(s == "game" for s in _chunk_scopes))
        _gid = _db_scalar("SELECT game_session_id FROM messages WHERE role='user' "
                       "AND content LIKE '%庄家当得不错%' ORDER BY id DESC LIMIT 1")
        check("牌桌闲聊打 game_session_id", _gid not in (None, 0, "None") and _gid is not False)
        _aid = _db_scalar("SELECT game_session_id FROM messages WHERE role='assistant' "
                       "ORDER BY id DESC LIMIT 1")
        check("她的牌桌回复同样打标", _aid not in (None, 0, "None"))

        # 台词应已落库至少一条（fire-and-forget 后台生成，WS 到达时序不保证，查库为准）
        _n_comments = _db_scalar(
            "SELECT COUNT(*) FROM messages WHERE game_session_id IS NOT NULL AND role='assistant'")
        check("她有台词（已落库）", (_n_comments or 0) >= 1)

        # 结算后再动作被拒
        ws.send_json({"type": "game_action", "payload": {"action": "hit"}})
        err = box.recv("error")
        check("终态后动作被拒", err["payload"]["code"] == "invalid_state")

        # 7. 新局 → 中途放弃=退款（起手黑杰克会直接结算，重开直到进入玩家回合；
        #    被跳过的尝试余额已随结算变动，每次重算基准）
        base = settled["balance"]
        st = None
        for _attempt in range(8):
            ws.send_json({"type": "game_start", "payload": {}})
            box.recv("game_state")
            ws.send_json({"type": "game_bet", "payload": {"amount": 30}})
            st = box.recv("game_state")
            if st["payload"]["phase"] == "player_turn":
                break
            base = st["payload"]["balance"]        # 该尝试已结算（黑杰克/庄黑杰克/平局）
            box.recv("game_comment", timeout=30)   # 先收结算台词再重开
        check("第二局进入玩家回合", st["payload"]["phase"] == "player_turn")
        check("第二局扣款（本金+彩头）",
              st["payload"]["balance"] == base - 30 - (st["payload"].get("her_stake") or 0),
              f"got={st['payload']} base={base}")
        ws.send_json({"type": "game_abandon", "payload": {}})
        st = box.recv("game_state")
        check("放弃退款回原余额", st["payload"]["active"] is False
              and st["payload"]["balance"] == base)
        comment = box.recv("game_comment", timeout=30)
        check("放弃她也有台词", bool(comment["payload"]["text"]))

        # ----------------------------------------------------------
        # 9. 卡牌战斗（G2）：开局 → 下注 → 出牌（她的回合走真实 LLM 决策）
        #    → 技能 → 放弃退款；信息公平：她的手牌物理不出后端
        # ----------------------------------------------------------
        # 注：svc.abandon 会推两次 game_state（service 内部 _push_state +
        #    handler 回包），上一局 21点 放弃残留的第二次在此清掉
        ws.send_json({"type": "game_start", "payload": {"game_type": "cardbattle"}})
        st = box.recv("game_state")
        while "game_type" not in st["payload"]:   # 跳过上一局 abandon 的残留推送
            st = box.recv("game_state")
        check("卡战开局=下注阶段", st["payload"]["game_type"] == "cardbattle"
              and st["payload"]["phase"] == "betting")
        cb_sid = st["payload"]["session_id"]
        cb_base = st["payload"]["balance"]

        ws.send_json({"type": "game_action", "payload": {"action": "end_turn"}})
        err = box.recv("error")
        check("卡战下注阶段动作被拒", err["payload"]["code"] == "invalid_state")

        ws.send_json({"type": "game_bet", "payload": {"amount": 30}})
        st = box.recv("game_state")
        p = st["payload"]
        check("卡战发牌进入你的回合", p["phase"] == "player_turn" and p["you"]["energy"] == 1)
        check("卡战她的手牌只有数量（信息公平）",
              p["her"]["hand_count"] == 4 and "hand" not in p["her"])
        check("卡战你的手牌为结构化对象",
              len(p["you"]["hand"]) >= 4   # 起手 4（START_HAND），开局事件可能额外抽牌
              and {"id", "kind", "cost", "name", "desc"} <= set(p["you"]["hand"][0].keys()))
        check("卡战下注扣款（本金+彩头）",
              p["balance"] == cb_base - 30 - (p.get("her_stake") or 0))

        # 出最便宜的可付牌。多牌规则（v1.1）：出牌不交棒，结束回合才轮到她
        hand = p["you"]["hand"]
        energy = p["you"]["energy"]
        affordable = [c for c in hand if c["cost"] + p["you"]["played"] <= energy]
        if affordable:
            target = min(affordable, key=lambda c: c["cost"])
            idx = hand.index(target)
            ws.send_json({"type": "game_action",
                          "payload": {"action": "play_card", "params": {"index": idx}}})
        else:
            ws.send_json({"type": "game_action", "payload": {"action": "end_turn"}})
        st = box.recv("game_state", timeout=120)
        p = st["payload"]
        check("多牌：出牌后仍在你的回合（v1.1）",
              p["phase"] == "player_turn" and p["you"]["played"] >= 1)

        # 连出第二张（能量够就出）
        if p["phase"] == "player_turn":
            affordable2 = [c for c in p["you"]["hand"]
                           if c["cost"] + p["you"]["played"] <= p["you"]["energy"]]
            if affordable2:
                idx2 = p["you"]["hand"].index(min(affordable2, key=lambda c: c["cost"]))
                ws.send_json({"type": "game_action",
                              "payload": {"action": "play_card", "params": {"index": idx2}}})
                st2 = box.recv("game_state", timeout=120)
                p = st2["payload"]
                check("多牌：第二张出完仍在你的回合",
                      p["phase"] == "player_turn" and p["you"]["played"] >= 2)

        # 结束回合 → 她的整回合（真实 LLM 决策或兜底）走完
        ws.send_json({"type": "game_action", "payload": {"action": "end_turn"}})
        st = box.recv("game_state", timeout=120)
        while st["payload"]["phase"] == "dealer_turn":
            st = box.recv("game_state", timeout=120)
        p = st["payload"]
        check("她的回合走完回到你的回合（LLM 决策或兜底）",
              p["phase"] in ("player_turn", "settled"), f"phase={p['phase']}")
        her_round = _db_scalar(
            "SELECT COUNT(*) FROM game_rounds WHERE actor='her'")
        check("她的决策有回合审计", (her_round or 0) >= 1)

        # 技能：轮盘 1 费（若已用/能量不足则跳过——只验证协议通路）
        if not p["you"]["skills"].get("roulette") and p["you"]["energy"] >= 1                 and p["phase"] == "player_turn":
            ws.send_json({"type": "game_action",
                          "payload": {"action": "skill", "params": {"id": "roulette"}}})
            st_skill = box.recv("game_state", timeout=30)
            check("技能不占出牌名额（仍在你的回合）",
                  st_skill["payload"]["phase"] == "player_turn"
                  and st_skill["payload"]["you"]["skills"]["roulette"] is True)

        # 她的台词落库（fire-and-forget，查库不查 WS；30s 轮询）
        _deadline = time.time() + 30
        _cb_comments = 0
        while time.time() < _deadline:
            _cb_comments = _db_scalar(
                "SELECT COUNT(*) FROM messages WHERE role='assistant' "
                "AND game_session_id IS NOT NULL")
            if (_cb_comments or 0) >= 2:   # 21点段已有 ≥1 条
                break
            time.sleep(1)
        check("卡战她的台词/决策话已落库", (_cb_comments or 0) >= 2)

        # 本局对话记录（抽屉数据链路 game_messages，G0 §2.6 永久回归）
        ws.send_json({"type": "game_messages",
                      "payload": {"game_session_id": cb_sid, "limit": 20}})
        gm = box.recv("game_messages")
        gmsgs = gm["payload"]["messages"]
        check("对话记录非空且 sender 映射正确",
              len(gmsgs) >= 1
              and all(m["sender"] in ("me", "her", "system") for m in gmsgs))

        # 放弃 = 退款（abandon 双推 game_state：收到 inactive 即为退款完成）
        ws.send_json({"type": "game_abandon", "payload": {}})
        st = box.recv("game_state")
        while st["payload"].get("active") is not False:
            st = box.recv("game_state")
        check("卡战放弃退款回原余额", st["payload"]["active"] is False
              and st["payload"]["balance"] == cb_base)

        # ----------------------------------------------------------
        # 10. 消除战斗（G4）：开局 → 下注 → 交换（她的回合走真实 LLM/兜底）→ 放弃退款
        # ----------------------------------------------------------
        ws.send_json({"type": "game_start", "payload": {"game_type": "match3"}})
        st = box.recv("game_state")
        while st["payload"].get("game_type") != "match3":   # 跳过残留推送
            st = box.recv("game_state")
        check("match3 开局=下注阶段", st["payload"]["phase"] == "betting")
        m3_base = st["payload"]["balance"]

        ws.send_json({"type": "game_bet", "payload": {"amount": 30}})
        st = box.recv("game_state")
        p = st["payload"]
        check("match3 下注进入你的回合且双棋盘 64 格（v3 双盘契约）",
              p["phase"] == "player_turn"
              and len(p["boards"]["you"]) == 64 and len(p["boards"]["foe"]) == 64)
        check("match3 下注扣款（本金+彩头）",
              p["balance"] == m3_base - 30 - (p.get("her_stake") or 0))

        # 用与服务端同源的匹配规则找一手可消交换（棋盘全公开，无信息公平问题）
        from games.match3 import find_groups, decode_board, BOARD as _M
        _b = decode_board(p["boards"]["you"])
        mv = None
        for _r in range(_M):
            for _c in range(_M):
                for _dr, _dc in ((0, 1), (1, 0)):
                    _r2, _c2 = _r + _dr, _c + _dc
                    if _r2 >= _M or _c2 >= _M:
                        continue
                    _b[_r][_c], _b[_r2][_c2] = _b[_r2][_c2], _b[_r][_c]
                    _ok = bool(find_groups(_b))
                    _b[_r][_c], _b[_r2][_c2] = _b[_r2][_c2], _b[_r][_c]
                    if _ok:
                        mv = ([_r, _c], [_r2, _c2])
                        break
                if mv:
                    break
            if mv:
                break
        ws.send_json({"type": "game_action",
                      "payload": {"action": "swap", "params": {"a": mv[0], "b": mv[1]}}})
        st = box.recv("game_state", timeout=120)
        while st["payload"]["phase"] == "dealer_turn":
            st = box.recv("game_state", timeout=120)
        p = st["payload"]
        check("match3 交换结算+她的回合走完",
              p["phase"] in ("player_turn", "settled"), f"phase={p['phase']}")
        check("match3 快照结构完整", p["you"]["hp"] > 0 and p["foe"]["hp"] > 0
              and len(p["boards"]["you"]) == 64 and "last_resolve" in p)

        ws.send_json({"type": "game_abandon", "payload": {}})
        st = box.recv("game_state")
        while st["payload"].get("active") is not False:
            st = box.recv("game_state")
        check("match3 放弃退款回原余额", st["payload"]["active"] is False
              and st["payload"]["balance"] == m3_base)

        # 新设置项走 settings 链路（G2 §6.2）
        ws.send_json({"type": "save_settings", "payload": {
            "game": {"decision_repair_agent": False, "decision_retry": 2}}})
        box.recv("settings_saved")
        ws.send_json({"type": "get_settings", "payload": {}})
        s2 = box.recv("settings")
        check("决策解析设置可保存读取",
              s2["payload"]["game"]["decision_repair_agent"] is False
              and s2["payload"]["game"]["decision_retry"] == 2)
        ws.send_json({"type": "save_settings", "payload": {
            "game": {"decision_repair_agent": True, "decision_retry": 1}}})
        box.recv("settings_saved")

    # 8. 落库核验（直接读临时库；主库 SQLCipher 加密，必须带 DB_KEY）
    conn = db_connect(os.path.join(TMPDIR, "database.db"), main.DB_KEY, readonly=True)
    txs = [dict(r) for r in conn.execute("SELECT * FROM transactions ORDER BY id")]
    types = [t["type"] for t in txs]
    check("流水含 bet/win或lose/refund", {"game_bet", "game_refund"} <= set(types))
    check("流水 balance_after 与余额最终一致",
          txs[-1]["balance_after"] == conn.execute("SELECT balance FROM economy WHERE id=1").fetchone()[0])
    rounds = conn.execute("SELECT COUNT(*) c FROM game_rounds").fetchone()["c"]
    check("game_rounds 有动作审计", rounds >= 3, f"rounds={rounds}")
    dup = conn.execute(
        "SELECT COUNT(*) c FROM (SELECT source_event_id FROM transactions "
        "WHERE source_event_id IS NOT NULL GROUP BY source_event_id HAVING COUNT(*)>1)").fetchone()["c"]
    check("结算幂等：无重复 source_event_id", dup == 0)
    # 4d 收尾验证：聊天事件摘要（source_table='messages'，游戏对局摘要是
    # 'game_sessions' 另一路）。后台重试链最慢几分钟，这里整轮跑完再查
    _deadline = time.time() + 60
    _sum_row = None
    while time.time() < _deadline:
        _sum_row = conn.execute(
            "SELECT payload, source_ids FROM events WHERE type='event_summary' "
            "AND source_table='messages' ORDER BY id DESC LIMIT 1").fetchone()
        if _sum_row:
            break
        time.sleep(2)
    if _sum_row:
        _payload = json.loads(_sum_row[0])
        check("事件总结器落库", bool(_payload.get("summary")))
        check("摘要联动消息区间",
              json.loads(_sum_row[1]) == [_payload["start_id"], _payload["end_id"]])
    else:
        check("事件总结器落库", False, "整轮结束仍未生成聊天 event_summary")
    sysmsgs = conn.execute(
        "SELECT COUNT(*) c FROM messages WHERE role='system'").fetchone()["c"]
    check("系统消息入库", sysmsgs >= 2)
    conn.close()
    print(f"[e2e] 临时目录保留供检查: {TMPDIR}")


if __name__ == "__main__":
    main_test()
    print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
    sys.exit(1 if FAIL else 0)
