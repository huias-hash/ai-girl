"""WS 处理器 · 基础与模型连通：ping / chat 转发 / chat_stop / test_model（自 main.py 迁入）。

职责（需求 10.2b）：注册式处理器——chat 只做 scope 判定后转 chat_pipeline，
test_model 走后台任务（禁止内联等待 LLM）。
N7（2026-10-06）：chat 改进可取消后台任务（spawn_chat_generation）——
分发循环 await 串行，生成内联占线时 chat_stop 在同一连接里排队永不到达；
chat_stop 取消登记表里该 scope 的生成任务（Task.cancel），取消路径由
chat_pipeline 推 chat_done{aborted:true} 解锁前端。
约束：chat_model 会被 init_models() 重新赋值，必须经 C.chat_model 访问。
"""
from app.chat_pipeline import cancel_active_chat, spawn_chat_generation
from app.ws import ws_message, _send


@ws_message("ping")
async def h_ping(ws, payload):
    await ws.send_json(_send("pong", {}))


@ws_message("chat")
async def h_chat(ws, payload):
    scope = payload.get("scope") if payload.get("scope") == "game" else None
    # N7：生成挪进可取消后台任务，本处理器立即返回（分发循环不再被长流占死）
    spawn_chat_generation(ws, payload.get("message", ""), payload.get("images") or [],
                          resend_message_id=payload.get("resend_message_id"), scope=scope,
                          voice_reply=bool(payload.get("voice_reply")))


@ws_message("chat_stop")
async def h_chat_stop(ws, payload):
    scope = payload.get("scope") if payload.get("scope") == "game" else None
    if not cancel_active_chat(scope):
        # 没有在跑的生成任务（正常收尾已在路上/竞态空点）：兜底推空 aborted 包，
        # 前端收到即解锁；无流式现场时该包是 no-op，绝不污染已有气泡
        await ws.send_json({"type": "chat_done", "payload": {
            "full_text": "", "message_id": None, "scope": scope,
            "aborted": True,
            "tokens": {"input": 0, "output": 0, "total": 0}}})

# test_model 已迁 settings.py（2026-09-10）：按卡 target 测试 + 杂务/嵌入卡支持
