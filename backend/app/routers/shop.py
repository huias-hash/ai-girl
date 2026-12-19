"""金币商店路由（06 §6.6 金币出口 / D5，2026-09-09）。

消费入口：shop_list（余额+条目）/ shop_buy（扣款 + 她的反应）。
她的反应 = 便宜/聊天模型一句第一人称短消息（后台生成），失败落
reaction_pool 兜底池；恒走 proactive_message 气泡契约（已落库，主窗渲染），
不发系统通知（用户就在商店面板点购买，人在线）。每次购买：
- economy.spend 原子扣款（余额不足 error insufficient_funds）；
- emotion.happiness 小幅上抬（D4 联动，礼物让她开心）；
- 记一条事实记忆（"用户送过她花/请过奶茶"——花过钱的事她记得）。
"""
import asyncio
import logging
import random

from app import tasks
from app.ws import ws_message, _send
from app import composition as C

logger = logging.getLogger(__name__)


def _items() -> list[dict]:
    return list(C.config.get("shop.items") or [])


def _find_item(item_id: str) -> dict | None:
    return next((i for i in _items() if i.get("id") == item_id), None)


def _fallback_reaction(item: dict) -> str:
    pool = item.get("reaction_pool") or ["谢谢你……我收下啦。"]
    return random.choice(pool)


async def _deliver_reaction(item: dict):
    """她的反应：模型生成一句短消息（失败用兜底池），落库 + 气泡推送。"""
    text = None
    try:
        model = C.chat_model
        if model is not None:
            raw = await asyncio.wait_for(model.complete([
                {"role": "system", "content":
                    f"用户刚在商店为你消费了「{item.get('name')}」（{item.get('desc') or ''}）。"
                    "用你的第一人称说一句 30 字以内的即时反应，自然、符合性格，"
                    "感情是真的就行，商品名说过一遍就够了，引号省掉。"},
                {"role": "user", "content": "（刚买下，现在送达）"},
            ], purpose="商店反应"), 12.0)
            text = (raw or "").strip().strip('"「」')[:80] or None
    except Exception as e:  # noqa: BLE001
        logger.warning("shop reaction LLM failed, fallback pool: %s", e)
    if not text:
        text = _fallback_reaction(item)

    from app.ws import _push_ws
    mid = await C.store.insert_message_async("assistant", text)
    await _push_ws("proactive_message", {
        "message_id": mid, "content": text,
        "action": "shop", "urgency": "low"})


@ws_message("shop_list")
async def h_shop_list(ws, payload):
    enabled = bool(C.config.get("shop.enabled", True))
    await ws.send_json(_send("shop_items", {
        "enabled": enabled,
        "balance": (await C.economy.balance_async()) if enabled else 0,
        # 她的零花钱（批4 A2-1）：只读展示，商店面板头部与用户钱包并排
        "her_purse": (await C.economy.her_purse_async()) if enabled else 0,
        "items": _items() if enabled else [],
    }))


@ws_message("shop_buy")
async def h_shop_buy(ws, payload):
    if not bool(C.config.get("shop.enabled", True)):
        await ws.send_json({"type": "error", "payload": {
            "code": "shop_disabled", "message": "商店没有开门哦"}})
        return
    item = _find_item(str(payload.get("item_id") or ""))
    if not item and str(payload.get("item_id") or "") == "custom":
        # 口胡礼物（2026-09-10 定案）：用户随口想要的，名字必填，价格用户定（10~999 钳制）
        name = str(payload.get("custom_name") or "").strip()[:30]
        if name:
            try:
                price_raw = int(payload.get("custom_price") or 30)
            except (TypeError, ValueError):
                price_raw = 30
            item = {"id": "custom", "name": name,
                    "price": max(10, min(999, price_raw))}
    if not item:
        await ws.send_json({"type": "error", "payload": {
            "code": "invalid_params", "message": "没有这个商品"}})
        return
    price = int(item.get("price") or 0)
    if price <= 0:
        # spend 对 ≤0 一律 None，不拦会误报"金币不够"（2026-09-10 体检 P2）
        await ws.send_json({"type": "error", "payload": {
            "code": "invalid_params", "message": "这个商品价格有问题，先别买"}})
        return
    # P66 购买幂等（2026-10-06）：前端生成的购买单号透传给 economy（落
    # transactions.source_event_id 唯一索引），同号重放（双击/15s 超时兜底复位
    # 后重试）返回首次结果不二次扣款；旧客户端不带此字段 → None 走原路径兼容
    order_id = str(payload.get("client_order_id") or "").strip()[:64] or None
    new_bal = await C.economy.spend_async(price, summary=f"商店消费：{item.get('name')}",
                                          order_id=order_id)
    if new_bal is None:
        await ws.send_json({"type": "error", "payload": {
            "code": "insufficient_funds",
            "message": f"金币不够啦（需要 {price}），去游戏里赢一点？"}})
        return

    # 礼物让她开心（D4 联动；增量走 config emotion.drift.shop_buy，item.happiness
    # 可覆盖默认，批5 G3）+ 她记得这件事
    # P1：async 内禁止同步 writer.execute 堵 loop，情绪/记忆后台落库（各单事务不变）
    try:
        _fact = f"用户在商店「{item.get('name')}」（{price} 金币）"

        async def _shop_side_effects():
            try:
                await asyncio.to_thread(C.emotion.apply_event, "shop_buy",
                                        happiness=item.get("happiness"))
            except Exception as e:  # noqa: BLE001
                logger.warning("shop emotion apply failed: %s", e)
            try:
                await asyncio.to_thread(C.store.insert_fact, _fact, 2.0)
            except Exception as e:  # noqa: BLE001
                logger.warning("shop memory failed: %s", e)

        tasks.spawn(_shop_side_effects(), "shop_side_effects")
    except Exception as e:  # noqa: BLE001
        logger.warning("shop side-effects spawn failed: %s", e)

    tasks.spawn(_deliver_reaction(item), "shop_reaction")
    await ws.send_json(_send("shop_bought", {
        "ok": True, "item_id": item.get("id"), "name": item.get("name"),
        "balance": new_bal}))
