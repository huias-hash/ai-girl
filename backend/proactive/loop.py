"""ProactiveLoop 周期主循环（A 详设 §2.1 伪代码落地）。

硬约束优先级：免打扰/游戏/冷却/多样性是程序层判断，AI 只在第 4~5 步
决定"要不要动/说什么"，撞上硬拦截一律拦下（程序管确定性，AI 管判断创造）。
每个周期无论结果（含各种跳过）都写 proactive_log，主动动作另写
events(proactive_done, actor='assistant') 闭环（PA-1）。

调度偏差（已回写详设）：不引入 APScheduler，asyncio 后台任务
`sleep(初始延迟) → loop { cycle(); sleep(周期) }`——单任务串行天然满足
max_instances=1，另加 _running 标志双保险（T-11）。
"""
import asyncio
import json
import logging
import sqlite3
from datetime import datetime, timedelta

from . import decider, rules
from .dnd import DndManager
from .sender import Sender

logger = logging.getLogger(__name__)


def _parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s))
    except ValueError:
        return None


class ProactiveLoop:
    def __init__(self, config, writer, reader, store, events, persona,
                 model_getter, game_busy_fn, push_fn,
                 dnd: DndManager | None = None, sender: Sender | None = None,
                 now_fn=None, local_fn=None, share_fn=None):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.store = store
        self.events = events
        self.persona = persona
        self.model_getter = model_getter          # 便宜模型（决策/反思/提醒措辞）
        self.game_busy_fn = game_busy_fn          # () -> bool，游戏对局进行中
        self.dnd = dnd or DndManager(config, writer, reader)
        self.sender = sender or Sender(store, writer, reader, push_fn,
                                       title_fn=lambda: self.persona.get().get("name", "可栗"))
        self.now_fn = now_fn or datetime.utcnow   # DB 时间戳同约定（UTC）
        self.local_fn = local_fn or datetime.now  # 用户体感时间（免打扰/深夜/问候窗口）
        self.share_fn = share_fn                  # 主动搜索分享（main 注入，S 详设 §2.1.5）
        self._task = None
        self._running = False
        self._daily_fns = []                      # D 详设 D2：日记/记忆衰减统一挂本循环

    def bind_daily(self, fn):
        """注册"每周期到点回调"（日记 on_cycle、记忆衰减等，全库唯一每日调度源）。"""
        if fn not in self._daily_fns:
            self._daily_fns.append(fn)

    # ------------------------------------------------------------------
    # 生命周期（main 的 lifespan 里 start/stop）
    # ------------------------------------------------------------------
    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._run_forever())

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _run_forever(self):
        # 启动先等一拍：兜住"应用刚启动、有待办迟到该补提醒"（T-14），也避开启动风暴
        delay = max(5.0, float(self.cfg.get("proactive.initial_delay_sec", 90)))
        try:
            await asyncio.sleep(delay)
            while True:
                try:
                    await self.cycle()
                except Exception:  # noqa: BLE001
                    logger.exception("Proactive cycle failed")
                for daily_fn in list(self._daily_fns):  # 日记/衰减等到点检查（失败只记日志）
                    try:
                        daily_fn(self.local_fn())
                    except Exception:  # noqa: BLE001
                        logger.exception("Daily scheduler callback failed")
                interval = max(1, int(self.cfg.get("proactive.interval_min", 15)))
                await asyncio.sleep(interval * 60)
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------
    # 单周期（§2.1）
    # ------------------------------------------------------------------
    async def cycle(self, now_utc: datetime | None = None,
                    now_local: datetime | None = None) -> dict:
        """一个完整自检周期，返回 {'status': ...} 供测试断言。

        now_utc 对 DB 时间戳比较；now_local 驱动免打扰/深夜/问候窗口（默认取真实时钟）。
        """
        if self._running:                      # 上一周期仍在跑 → 本轮跳过（T-11）
            return {"status": "busy"}
        self._running = True
        try:
            return await self._cycle(now_utc or self.now_fn(),
                                     now_local or self.local_fn())
        finally:
            self._running = False

    async def _cycle(self, now_utc: datetime, now_local: datetime) -> dict:
        if not bool(self.cfg.get("proactive.enabled", True)):
            return {"status": "disabled"}

        now_utc = now_utc or self.now_fn()
        now_local = now_local or self.local_fn()
        snapshot = rules.build_snapshot(
            self.reader, self.store.session_id, self.cfg,
            now_utc=now_utc, now_local=now_local,
            game_busy=bool(self._game_busy_safe()))
        todo_cand = self._todo_candidate(snapshot)

        # ---- 1. 免打扰硬拦截（PA-2/DA-8）：low/medium 只记录不送达 ----
        dnd = self.dnd.is_dnd(now_local)
        if dnd["active"]:
            if dnd["allows_high"] and todo_cand:
                return await self._dispatch_todo(todo_cand, snapshot, now_utc)
            return self._log("dnd_skipped", snapshot, now_utc)

        # ---- 2. 游戏互斥（PA-3/DA-4）：对局中只放行到期待办 ----
        if snapshot["game_busy"]:
            if todo_cand:
                return await self._dispatch_todo(todo_cand, snapshot, now_utc)
            return self._log("game_deferred", snapshot, now_utc)

        # ---- 3. 到期待办（high 豁免冷却/刚聊完，DA-1） ----
        if todo_cand:
            return await self._dispatch_todo(todo_cand, snapshot, now_utc)

        # ---- 4. 冷却 / 刚聊完 / 深夜频控（程序层，DA-1/DA-5） ----
        night = rules.in_night(now_local, self.cfg)
        min_gap = float(self.cfg.get("proactive.night_min_gap_min", 60)) if night else \
            float(self.cfg.get("proactive.cooldown_min", 30))
        if snapshot["last_proactive_at"] and self._minutes_since(snapshot["last_proactive_at"], now_utc) < min_gap:
            return self._log("night_capped" if night else "cooldown", snapshot, now_utc)
        guard = float(self.cfg.get("proactive.recent_chat_guard_min", 5))
        if snapshot["last_user_at"] and self._minutes_since(snapshot["last_user_at"], now_utc) < guard:
            return self._log("recent_chat", snapshot, now_utc)

        # ---- 5. 规则预候选（0 AI）：没有候选就不惊动模型 ----
        candidates = rules.precandidates(snapshot, self.cfg,
                                         now_utc=now_utc, now_local=now_local)
        if not candidates:
            return self._log("skip", snapshot, now_utc, reason="no_candidates")

        # ---- 6. AI 决策（便宜模型，失败静默 PA-6） ----
        decision = await decider.decide(self.model_getter, self.persona.get(), snapshot,
                                        candidates)
        if decision is None:
            return self._log("ai_fail", snapshot, now_utc)
        if not decision["should_act"]:
            return self._log("skip", snapshot, now_utc,
                             reason=decision["reason"] or "decided_not", decision=decision)
        # 邀约：她没点桌（game 字段缺失/非法）→ 回填候选里的桌，保证可开局
        if decision["action"] == "invite_game" and not decision.get("game"):
            cand = next((c for c in candidates
                         if c.get("action") == "invite_game" and c.get("game")), None)
            decision["game"] = (cand or {}).get("game") or "blackjack"
        # confidence 门槛（保守策略，防话痨）
        urgency = {"todo_remind": "high", "comfort": "medium",
                   "thinking_about": "medium"}.get(decision["action"], "low")
        floor = float(self.cfg.get("proactive.confidence_floor", 0.4))
        if urgency != "high" and decision["confidence"] < floor:
            return self._log("skip", snapshot, now_utc,
                             reason="low_confidence", decision=decision)
        # 同类动作间隔（PA-7 多样性槽）
        if self._same_action_recent(decision["action"], now_utc):
            return self._log("dedup_blocked", snapshot, now_utc, decision=decision)
        # 空文案防护：通知可以为空弹（不该发生），但不能连一句话都没有
        if not decision.get("content"):
            return self._log("skip", snapshot, now_utc, reason="empty_content", decision=decision)

        # ---- 7. 落事件 + 送达（PA-1 事件闭环） ----
        return await self._dispatch(decision, snapshot, now_utc, urgency)

    # ------------------------------------------------------------------
    # 待办专用分支（唯一可穿透免打扰/游戏的 high 类型）
    # ------------------------------------------------------------------
    def _todo_candidate(self, snapshot: dict) -> dict | None:
        if not (self.cfg.get("proactive.actions", {}) or {}).get("todo_remind", True):
            return None
        todos = snapshot.get("todos_due") or []
        if not todos:
            return None
        return {"action": "todo_remind", "urgency": "high", "todos": todos}

    async def _dispatch_todo(self, cand: dict, snapshot: dict, now_utc: datetime) -> dict:
        todo = cand["todos"][0]
        content = await decider.todo_text(self.model_getter, self.persona.get(),
                                          todo["content"], todo["due_at"])
        decision = {"should_act": True, "action": "todo_remind", "content": content,
                    "reason": f"待办到期：{todo['content'][:60]}", "confidence": 1.0}
        return await self._dispatch(decision, snapshot, now_utc, "high",
                                    todo_ids=[t["id"] for t in cand["todos"]])

    def _mark_todos(self, todo_ids: list[int]):
        """单 todo 冷却：提醒过一次即标记，直到用户重设 due（DA-1）。"""
        if not todo_ids:
            return
        def _do(conn: sqlite3.Connection):
            conn.executemany(
                "UPDATE memories SET processed_for_proactive=1, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?", [(i,) for i in todo_ids])
        try:
            self.writer.execute(_do)
        except Exception:  # noqa: BLE001
            logger.warning("mark todos failed: %s", todo_ids)

    # ------------------------------------------------------------------
    # 送达 + 记录
    # ------------------------------------------------------------------
    async def _dispatch(self, decision: dict, snapshot: dict, now_utc: datetime,
                        urgency: str, todo_ids: list[int] | None = None) -> dict:
        """落 events(proactive_done, actor=assistant) → 送达 → 写 sent 日志。"""
        # share（主动搜索分享）：素材由 main 的搜索管道现做，拿不到就本轮跳过
        if decision["action"] == "share" and self.share_fn is not None:
            try:
                content = await self.share_fn()
            except Exception:  # noqa: BLE001
                logger.exception("Proactive share failed")
                content = None
            if not content:
                return self._log("skip", snapshot, now_utc, reason="share_no_result",
                                 decision=decision)
            decision["content"] = content
        eid = self.events.emit(
            "proactive_done",
            {"action": decision["action"], "reason": decision["reason"],
             "confidence": decision["confidence"]},
            importance=3, session_id=self.store.session_id, actor="assistant")
        try:
            result = await self.sender.deliver(decision, eid, urgency)
        except Exception:  # noqa: BLE001 — 送达失败同样落 proactive_log（每周期无论结果留痕）
            logger.exception("Proactive delivery failed")
            return self._log("send_failed", snapshot, now_utc,
                             decision=decision, event_id=eid)
        if result.get("dedup"):
            return self._log("dedup_blocked", snapshot, now_utc, decision=decision, event_id=eid)
        if todo_ids:
            self._mark_todos(todo_ids)
        return self._log("sent", snapshot, now_utc, decision=decision, event_id=eid)

    def _log(self, status: str, snapshot: dict, now_utc: datetime,
             reason: str | None = None, decision: dict | None = None,
             event_id: int | None = None) -> dict:
        """每个周期无论结果都写 proactive_log（调优与"她为什么没说话"可解释）。"""
        decision = decision or {}
        brief = {
            "todos_due": len(snapshot.get("todos_due") or []),
            "last_user_min": (self._minutes_since(snapshot["last_user_at"], snapshot["now_utc"])
                              if snapshot.get("last_user_at") else None),
            "game_busy": snapshot.get("game_busy"),
        }
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO proactive_log (persona_id, status, event_id, input_snapshot, "
                "action, content, reason, confidence, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (self.persona.active_persona, status, event_id,
                 json.dumps(brief, ensure_ascii=False),
                 decision.get("action"), decision.get("content"),
                 reason or decision.get("reason"), decision.get("confidence"),
                 now_utc.strftime("%Y-%m-%d %H:%M:%S")))
        try:
            self.writer.execute(_do)
        except Exception:  # noqa: BLE001
            logger.exception("proactive_log write failed")
        return {"status": status, "action": decision.get("action"),
                "content": decision.get("content")}

    # ------------------------------------------------------------------
    # 小工具
    # ------------------------------------------------------------------
    def _game_busy_safe(self) -> bool:
        try:
            return bool(self.game_busy_fn())
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _minutes_since(then: datetime, now: datetime) -> float:
        return max(0.0, (now - then).total_seconds() / 60)

    def _same_action_recent(self, action: str, now: datetime) -> bool:
        """同类动作 N 分钟内只来一次（PA-7 多样性，greet 每日上限另由规则层管）。"""
        gap = float(self.cfg.get("proactive.same_action_gap_min", 180))
        rows = self.reader.query(
            "SELECT created_at FROM proactive_log WHERE action=? AND status='sent' "
            "ORDER BY id DESC LIMIT 5", (action,))
        for r in rows:
            created = _parse_dt(r["created_at"])
            if created and (now - created).total_seconds() < gap * 60:
                return True
        return False

    # ------------------------------------------------------------------
    # 反思按钮（硬约束 7，「看看她在干嘛」，M 详设 §1.7）
    # ------------------------------------------------------------------
    async def reflect(self) -> str | None:
        """对最近事件做第一人称反思，返回她要说的话；失败返回 None（静默）。

        只读：不产生记忆、不改状态；结果作为一条普通聊天消息进聊天区。
        """
        model = None
        try:
            model = self.model_getter()
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return None
        rows = self.reader.query(
            "SELECT type, payload, created_at FROM events "
            "WHERE actor IS NULL OR actor != 'assistant' ORDER BY id DESC LIMIT 3")
        material = []
        for r in rows:
            try:
                payload = json.loads(r["payload"]) if r["payload"] else {}
            except (ValueError, TypeError):
                payload = {}
            brief = payload.get("message") or payload.get("summary") or payload.get("text") or ""
            if brief:
                material.append(f"- {str(brief)[:60]}")
        persona = self.persona.get()
        style = persona.get("speaking_style", "") or ""
        prompt = [
            {"role": "system",
             "content": f"我叫{persona.get('name', '可栗')}。{(persona.get('personality') or '')}"
                        f"{('平时说话：' + style) if style else ''}"
                        "用户点了「看看她在干嘛」。用第一人称、一两句话说说你此刻在做什么、"
                        "或者由最近发生的事想到了什么。没素材就像刚坐下发呆一样说两句。"
                        "动作标注、旁白、'AI'这些词都不出现，只给这句话。"},
            {"role": "user",
             "content": "最近发生的事：\n" + ("\n".join(material) if material else "（今天还没有发生什么）")},
        ]
        try:
            text = (await asyncio.wait_for(model.complete(prompt, purpose="反思"), 25.0) or "").strip()
            return text[:200] or None
        except Exception as e:  # noqa: BLE001
            logger.warning("Reflect failed: %s", e)
            return None
