"""赛后收尾（2026-09-10 游戏批）：结算后的两件"棋盘外"小事，全部后台任务。

- 赛后闲聊：对局结束随机延迟 45~120s 后，她在主聊天窗口主动复盘一句
  （挂主会话，不进牌桌 scope；带战绩块，会翻旧账）。触发点在 GameService
  settle 分支，生成走 commentary.get_comment（失败落台词池，永不打扰）。
- 她请自己：押彩头且她赢了 → 概率性用赢来的零花钱去"小卖部"给自己买一样
  买得起的（purse 扣款 + happiness 上抬 + 一句显摆）。把 游戏→钱包→商店
  串成闭环。
- 她也给你带一份（批4 A2-2）：她请自己的低概率变体（aftercare.share_prob）——
  给自己买的同时也给你带一份：她钱包扣两份（用户 balance 不动），气泡显摆+
  送你台词（LLM 失败落 config 台词池），并记一条口头事件（actor='assistant'）。

模块边界：零内联 LLM 于任何游戏动作路径（本模块只在结算后的后台任务里跑）；
DB 写只经 economy/store；emotion/events 为可选注入（composition 属性注入，
同 diary 惯例）。
"""
import asyncio
import logging
import random

from . import commentary

logger = logging.getLogger(__name__)


class Aftercare:
    def __init__(self, config, store, economy, reader, model_getter, persona, push_fn):
        self.cfg = config
        self.store = store
        self.economy = economy
        self.reader = reader
        self.model_getter = model_getter      # 聊天模型 getter（可为 None → 兜底池）
        self.persona = persona
        self._push = push_fn                  # async (type_, payload) -> None
        self.emotion = None                   # EmotionManager（composition 属性注入）
        self.events = None                    # EventBus（composition 属性注入，口头事件用）

    # ------------------------------------------------------------------
    # 赛后闲聊
    # ------------------------------------------------------------------
    async def on_settle(self, settle: dict, game_type: str) -> None:
        """对局结算后的延迟复盘。settle 是引擎的 settle 效果 dict
        （outcome/summary/payout…）；任何失败静默——绝不影响对局与聊天。"""
        try:
            # 桌专属情绪转发钩子（G6 详设 §5.3，批3）：引擎在 settle
            # event_payload.drift_events 里声明的情绪键逐键转发 apply_event
            # （键在 config emotion.drift 不存在 = apply_event 天然 no-op）。
            # 钩子不 fishing 特化、后续桌可复用；情绪未注入（旧测试装配）跳过；
            # afterchat 开关只管下面的闲聊，不拦情绪。
            drift = (settle.get("event_payload") or {}).get("drift_events") or []
            if drift and self.emotion is not None:
                for key in drift:
                    try:
                        self.emotion.apply_event(str(key))
                    except Exception:  # noqa: BLE001
                        logger.warning("drift event %r apply failed", key,
                                       exc_info=True)
            if not bool(self.cfg.get("game.afterchat.enabled", True)):
                return
            lo = float(self.cfg.get("game.afterchat.delay_min_sec", 45))
            hi = float(self.cfg.get("game.afterchat.delay_max_sec", 120))
            await asyncio.sleep(random.uniform(min(lo, hi), max(lo, hi)))
            from . import rivalry
            history = rivalry.history_text(self.reader, game_type)
            text = await commentary.get_comment(
                self.model_getter, self.persona.get(), "", "after_settle",
                scene="游戏刚结束，你在主聊天窗口，想起刚才那局",
                fact=str(settle.get("summary") or "")[:120],
                rivalry=history,
                trash_talk=str(self.cfg.get("game.trash_talk_level", "moderate")))
            if not text:
                return
            mid = await self.store.insert_message_async("assistant", text)
            await self._push("proactive_message", {
                "message_id": mid, "content": text,
                "action": "after_game", "urgency": "low"})
            logger.info("Aftercare recap sent: %s", text[:40])
        except Exception as exc:  # noqa: BLE001
            logger.warning("Aftercare recap failed: %s", exc)

    # ------------------------------------------------------------------
    # 她请自己（彩头赢了 → 小卖部消费 → 闭环）
    # ------------------------------------------------------------------
    async def maybe_treat(self, *, her_won: bool, stake: int) -> None:
        """她赢下彩头后的概率性自我犒赏；失败静默。

        批4 A2-2：aftercare.share_prob 概率升级为「她也给你带一份」变体——
        她钱包扣两份（用户 balance 不动），台词换显摆+送你，另记口头事件。"""
        try:
            if not her_won or int(stake or 0) <= 0:
                return
            chance = float(self.cfg.get("game.wager.treat_chance", 0.35))
            if random.random() >= chance:
                return
            lo = float(self.cfg.get("game.wager.treat_delay_min_sec", 6.0))
            hi = float(self.cfg.get("game.wager.treat_delay_max_sec", 18.0))
            await asyncio.sleep(random.uniform(min(lo, hi), max(lo, hi)))
            item = await self._affordable_item()
            if item is None:
                return  # 钱包买不起任何东西：不硬买
            price = int(item.get("price") or 0)
            if price <= 0:
                return
            name = str(item.get("name") or "")
            # 带一份变体：她买单两份（her_delta=-2*price），用户钱包分文不动
            share = random.random() < float(self.cfg.get("aftercare.share_prob", 0.10))
            cost = price * 2 if share else price
            note = f"她请自己并给你带了一份：{name}" if share else f"她请自己：{name}"
            if await self.economy.her_apply_async(-cost, note) is None:
                if not share:
                    return  # 一份都买不起（理论上选品已保证不会到这）
                # 两份买不起：退回只给自己买（选品保证了一份买得起）
                share, cost, note = False, price, f"她请自己：{name}"
                if await self.economy.her_apply_async(-cost, note) is None:
                    return
            if self.emotion is not None:
                try:
                    # 批5 G3：增量走 config emotion.drift.treat_herself（参数化）
                    self.emotion.apply_event("treat_herself")
                except Exception:  # noqa: BLE001
                    pass
            if share:
                text = await self._share_comment(name, price, stake)
            else:
                text = await commentary.get_comment(
                    self.model_getter, self.persona.get(), "", "treat",
                    scene="刚赢了用户一局的对局彩头，正在小卖部给自己买点东西",
                    fact=f"赢彩头 +{stake} 金币，然后花了 {price} 金币给自己买了「{name}」",
                    trash_talk=str(self.cfg.get("game.trash_talk_level", "moderate")))
            if not text:
                return
            mid = await self.store.insert_message_async("assistant", text)
            await self._push("proactive_message", {
                "message_id": mid, "content": text,
                "action": "treat_share" if share else "treat", "urgency": "low"})
            if share:
                self._emit_share_event(name, price, cost)
            logger.info("Aftercare treat%s: %s (%s 金币)",
                        "+share" if share else "", name, cost)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Aftercare treat failed: %s", exc)

    async def _share_comment(self, name: str, price: int, stake: int) -> str:
        """「她也给你带一份」台词：模型一句（显摆 + 给你带了），失败落 config 池。

        不走 commentary.get_comment——它的失败兜底是"只给自己买"的 treat 池，
        会丢掉"给你带了"这半句，叙事对不上；此处直连模型（同 shop 反应范式，
        wait_for 封顶不阻塞），任何失败/未配模型都落 aftercare.share_lines。"""
        text = None
        model = None
        try:
            model = self.model_getter()
        except Exception:  # noqa: BLE001
            model = None
        if model is not None:
            try:
                raw = await asyncio.wait_for(model.complete([
                    {"role": "system", "content":
                        "你刚赢了用户的对局彩头，正在小卖部给自己买东西，心情很好，"
                        "决定也给用户带一份回去。用你的第一人称说一句 40 字以内的话："
                        "先小小显摆赢钱给自己买了一份，再告诉他你也给他带了一份。"
                        "口语、活泼、符合性格，说到做到，引号省掉。"},
                    {"role": "user", "content":
                        f"事实（照这个说）：赢彩头 +{stake} 金币；"
                        f"两份「{name}」共 {price * 2} 金币，全部你买单"},
                ], purpose="游戏台词"), 12.0)
                text = (raw or "").strip().strip('"「」')[:100] or None
            except Exception as exc:  # noqa: BLE001
                logger.warning("share comment LLM failed, fallback pool: %s", exc)
        if text:
            return text
        pool = self.cfg.get("aftercare.share_lines") or []
        if not pool:
            return ""
        return str(random.choice(pool)).replace("{item}", name)

    def _emit_share_event(self, name: str, price: int, cost: int) -> None:
        """口头事件（防自触发铁律 5：actor='assistant'）；events 未注入（旧测试）跳过。"""
        if self.events is None:
            return
        try:
            self.events.emit("treat_share",
                             {"item": name, "price": price, "cost": cost},
                             importance=2, actor="assistant")
        except Exception as exc:  # noqa: BLE001
            logger.warning("treat_share event failed: %s", exc)

    async def _affordable_item(self) -> dict | None:
        """她的钱包买得起的商店条目（随机挑一个，偏好便宜的：太贵的买不起就不硬买）。"""
        purse = await self.economy.her_purse_async()
        items = [i for i in (self.cfg.get("shop.items") or [])
                 if int(i.get("price") or 0) > 0 and int(i.get("price")) <= purse]
        if not items:
            return None
        items.sort(key=lambda i: int(i.get("price")))
        return random.choice(items[:max(1, len(items) // 2 + 1)])
