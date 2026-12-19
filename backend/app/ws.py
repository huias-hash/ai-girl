"""WS 分发层：HANDLERS 注册表 + /ws 主循环 + 推送工具（自 main.py 迁入）。

职责（需求 10.2b）：注册式分发——新增消息类型 = 新增一个 ws_message 处理器，
不改分发循环；含 _safe_send/_send/_push_ws/broadcast 推送出口。
约束：装配单例（_local_origin_ok/session_id/game）一律经 app.composition 访问，
避免拿到拆包前旧值；连接存于 _CLIENTS 集合（主窗+游戏壳可并存），主动推送一律
经 broadcast/_push_ws 广播到全部连接，各端按 type 自行路由（不认识的类型忽略）。
"""
import json
import logging

from fastapi import WebSocket

from games.service import GameError

from app import composition as C

logger = logging.getLogger(__name__)


# ============================================================
# WebSocket：注册式分发（新增消息类型 = 新增一个 @ws_message 函数）
# ============================================================
HANDLERS: dict = {}


def ws_message(name: str):
    def deco(fn):
        HANDLERS[name] = fn
        return fn
    return deco


@C.app.websocket("/ws")
async def ws_handler(ws: WebSocket):
    # 浏览器 WebSocket 握手必带 Origin：非本机网页直接拒（握手层 403，重构方案 0.2）
    if not C._local_origin_ok(ws.headers.get("origin"), ws.headers.get("host")):
        await ws.close(code=1008)
        return
    # 一次性令牌（2026-09-09 体检）：Electron 注入 AIGIRL_TOKEN 后必须带 ?token= 连接；
    # 未设置（手动起后端/测试）不校验
    if C.AUTH_TOKEN and ws.query_params.get("token") != C.AUTH_TOKEN:
        await ws.close(code=1008)
        return
    await ws.accept()
    _CLIENTS.add(ws)
    logger.info("WS connected (session=%s)", C.session_id)
    # 崩溃时正处庄家回合：自动续完该局再推送（否则对局死锁，QA B5）
    if C.game.needs_dealer_resume:
        await C.game.resume_dealer()
    # 前端连上后立刻同步一次对局状态（崩溃恢复入口：有未完成对局则出"继续/放弃"卡片）
    await _safe_send(ws, {"type": "game_state", "payload": C.game.state_payload()})
    # 初始链状态快照（搜索命中源 / TTS 层级 / ASR 引擎；后端只读推送，前端可再发 chain_status 刷新）
    try:
        from app.routers.usage import build_chain_status
        await _safe_send(ws, _send("chain_status", await build_chain_status()))
    except Exception:  # noqa: BLE001  快照失败不阻断连接
        logger.exception("chain_status 初始推送失败")
    try:
        async for raw in ws.iter_text():
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await _safe_send(ws, {"type": "error", "payload": {
                    "code": "invalid_message", "message": "消息格式无效"}})
                continue
            msg_type = data.get("type")
            handler = HANDLERS.get(msg_type)
            if handler is None:
                await _safe_send(ws, {"type": "error", "payload": {
                    "code": "unknown_type", "message": f"未知类型 {msg_type}"}})
                continue
            try:
                await handler(ws, data.get("payload") or {})
            except GameError as e:
                await _safe_send(ws, {"type": "error", "payload": {
                    "code": e.code, "message": e.message}})
            except Exception as e:  # noqa: BLE001
                logger.exception("dispatch %s", msg_type)
                await _safe_send(ws, {"type": "error", "payload": {
                    "code": "internal", "message": str(e)}})
    except Exception as e:  # noqa: BLE001
        logger.error("WS error: %s", e)
    finally:
        _CLIENTS.discard(ws)
        logger.info("WS disconnected")


_CLIENTS: set = set()  # 所有活跃 WS 连接（主窗+游戏壳可并存，09-30 广播化：关壳/开壳不再影响主窗收推送）


async def _safe_send(ws, msg: dict):
    try:
        await ws.send_json(msg)
    except Exception:  # noqa: BLE001
        pass


def _send(type_: str, payload: dict) -> dict:
    return {"type": type_, "payload": payload}


async def broadcast(msg: dict):
    """广播任意消息到所有活跃连接（主窗+游戏壳），各自按 type 自行路由。"""
    for ws in list(_CLIENTS):
        await _safe_send(ws, msg)


# ---- 主动行为（04 章 / A 详设）推送出口（自 main.py 迁入；装配单例经 C 访问） ----
async def _push_ws(type_: str, payload: dict):
    """推送出口：广播到所有活跃连接（主窗+游戏壳），各自按 type 路由。

    无连接则静默——消息已落库，前端下次拉取。
    """
    msg = _send(type_, payload)
    for ws in list(_CLIENTS):
        await _safe_send(ws, msg)
