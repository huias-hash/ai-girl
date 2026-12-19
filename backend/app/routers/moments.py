"""WS 处理器 · 说说（2026-09-10）：读取 / 点赞。

生成走 MomentsManager（games 结算钩子 + chat_pipeline 事件判定流），
这里只做前端 feed 的读取与点赞回写。
"""
import asyncio
import logging

from app import composition as C
from app.ws import ws_message, _send

logger = logging.getLogger(__name__)


@ws_message("get_moments")
async def h_get_moments(ws, payload):
    await ws.send_json(_send("moments", {"items": C.moments.recent(limit=30)}))


@ws_message("like_moment")
async def h_like_moment(ws, payload):
    mid = int(payload.get("id") or 0)
    liked = bool(payload.get("liked"))
    # P1：async 内禁止同步 writer.execute 堵 loop；like 结果仍需同步判定奖励，
    # 经 to_thread 等结果（不占事件循环），情绪奖励后台落库。
    rewarded = await asyncio.to_thread(C.moments.like, mid, liked)
    if liked and rewarded:
        # 首次点赞她才知道：情绪向好（增量走 config emotion.drift.moment_like，批5）
        # + 事件入账（重复点赞/取消再点不重复奖励）
        try:
            from app import tasks as _tasks

            async def _emotion():
                try:
                    await asyncio.to_thread(C.emotion.apply_event, "moment_like")
                except Exception:  # noqa: BLE001
                    logger.debug("moment_like emotion failed", exc_info=True)

            _tasks.spawn(_emotion(), "moment_like_emotion")
        except Exception:  # noqa: BLE001
            pass
    await ws.send_json(_send("moment_liked", {"ok": True, "id": mid, "liked": liked}))
