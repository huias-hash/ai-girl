"""后端入口：模块化装配 + WebSocket 注册式分发。

架构（需求 10.2）：
- 本文件只做**组装与粘合**（谁依赖谁、WS 消息名 → 处理函数），不写业务 SQL——
  消息/收藏/记忆走 store.Store，金币走 economy.Economy，游戏规则在 games/ 引擎，
  记忆在 memory/，模型在 models/。新增能力 = 新建模块 + 一个 @ws_message 处理器，
  不改分发循环（对齐 10.2b 注册式、无 switch-case）。
拆分后本文件只做组装导入与启动：装配在 app/composition.py，WS 分发在 app/ws.py，
聊天管线在 app/chat_pipeline.py，头像在 app/media.py，WS 处理器在 app/routers/*；
下方 re-export 保持外部/测试按 main.X 访问与拆分前等价。
"""
import logging

# 1) 触发装配：路径常量/日志/config/DB/全部单例/FastAPI app/护栏中间件/挂载
#    （执行顺序 = 原 main.py 装配段顺序，含在原位置导入 app.ws / app.media 完成注册与绑定）
from app import composition  # noqa: F401
# 2) WS 分发层（/ws 路由已在 composition 原位置随 app.ws 导入注册，此处取回引用）
from app.ws import ws_handler  # noqa: F401
# 3) 头像绑定（game.bind_avatars 已在 composition 原位置触发，此处取回模块引用）
from app import media  # noqa: F401
# 4) WS 处理器注册（导入即写入 HANDLERS；顺序尽量对应原文件出现顺序）
from app.routers import chat, games, settings, content, proactive, data, shop, moments, audio, tts, connect, usage, local_service  # noqa: F401
# P3 同步 HTTP 路由（manifest/pull/push）：composition 已装配完成，此处再挂路由，
# 避免 routers.sync → composition → routers.sync 的循环导入
from app.routers import sync_http as _sync_router  # noqa: E402
composition.app.include_router(_sync_router.router)
# 独钓（solo fishing）HTTP 路由：bootstrap/cast/land/dispose/经济四接口
from app.routers import fishing_solo as _fishing_solo_router  # noqa: E402
composition.app.include_router(_fishing_solo_router.router)
# 5) 聊天主流程
from app.chat_pipeline import handle_chat  # noqa: F401

# ---- 显式 re-export（测试与外部按 main.X 访问，必须与拆分前等价）----
# P1 快照陈旧：chat_model/embedding_model/memory_chat 会被 init_models() 重新赋值，
# 直接 from-import 会拿到旧值快照。此处不再直接导入三者，改由下方 __getattr__
# 实时代理到 composition；其余不可变单例仍直接 re-export。外部/测试读模型一律
# 以 C（app.composition）为准，`import main; main.chat_model` 与 C.chat_model 恒一致；
# `from main import chat_model` 仍是快照语义，禁止使用。
from app.composition import (  # noqa: F401
    app, config, writer, reader, store, economy, game, memory, summarizer,
    diary_manager, relationship, worldbook, search_manager, proactive, dnd,
    stickers, audio, persona, prompt_builder, presets, events, session_id,
    DATA_DIR, IMAGES_DIR, STICKERS_DIR, AUDIO_DIR, TTS_DIR, BASE_URL, LOG_PATH,
    DB_KEY, DB_ENCRYPT,
    tts, tts_turn_job, tts_voice_job,
    _local_origin_ok, _token_ok, AUTH_TOKEN, init_models,
    _upsert_token_stats, _get_token_stats,
    budget_guard, BudgetExceeded,
)
from app.ws import HANDLERS, ws_message, _send, _safe_send, _push_ws  # noqa: F401
from app.media import _avatar_path  # noqa: F401


def __getattr__(name: str):
    """P1：可变模型单例实时代理到 composition（init_models 后恒一致）。"""
    if name in ("chat_model", "embedding_model", "memory_chat"):
        return getattr(composition, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    base = sorted(list(globals().keys())
                  + ["chat_model", "embedding_model", "memory_chat"])
    return base

logger = logging.getLogger(__name__)

# ---- 启动 ----
if __name__ == "__main__":
    import uvicorn
    logger.info("Backend started session=%s", session_id)
    print("READY", flush=True)
    import os
    uvicorn.run(app, host="127.0.0.1",
                port=int(os.environ.get("AIGIRL_PORT", "8765")), log_level="info")
