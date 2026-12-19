"""日记与日/月总结（需求 05 / D 详设）。

铁律（D 详设）：
- D1 数据来源只用 events 梗概 + memories，不喂 messages 原文（chat 事件只计条数）
- D2 不新起定时器：DailyScheduler 挂在 ProactiveLoop 周期信号上（on_cycle 回调）
- D3 补写原因作为"事实"传 LLM，程序不拼"太忙/睡着了"台词
- D4 幂等三重保障：UNIQUE(persona_id, diary_date) + ON CONFLICT DO UPDATE
  WHERE user_edited=0 + exists 短路
- D5 日记=第一人称感受；日总结=客观第三人称，同源不同 Prompt
- D8 总结不进聊天区，注入 prompt 供她"心里有数"；聊天问日记走 access_allowed 分级

偏差（已回写 D 详设）：情绪基线 2026-09-09 起由 emotion.prompt_hint() 注入
（composition 属性注入 diary_manager.emotion）；温度无法按调用覆盖，
沿用模型配置；字数预算按字符近似（非 token）。

N1 根治（2026-10-06）：每日生成改挂 bind_daily 每日锚点——旧 on_cycle 要求
某次周期恰好落进 target 的分钟窗口（ProactiveLoop 相位 15min，命中率约 1/15，
真实库 summaries 长期 0 行、月总结因 dailies/big_events 双空结构性不可能）；
现锚点=「目标时刻最近一次已过去的那天」，diary+daily 总结双落库才写完成标记
（对齐 sediment_self_daily 的 B3 口径：成功才记账，失败次日自动重试）；
catchup 同步补日总结。

N4（2026-10-06）：手动补写入口 gen_diary_now（面板按钮，ws gen_diary_now）——
当天生成失败曾永久缺失且无手动入口；幂等=日记 exists/user_edited 双保护 +
日总结先查 _summary_exists（gen_daily_summary 本身无短路，勿直接调）。
"""
import logging
import sqlite3
from datetime import datetime, timedelta

from app import tasks  # 火后不管任务统一出口（持强引用防 GC，异常记日志）

logger = logging.getLogger(__name__)

_LAST_DIARY_RUN = "last_diary_run"      # settings key：已完成每日生成的那天（YYYY-MM-DD）
_LAST_DIARY_ATTEMPT = "last_diary_attempt"  # settings key：`锚点|尝试日`（失败退避：每锚点每天至多一试）
_NOISE_BRIEF = {"event_summary"}        # 这些事件自带梗概，直接用


def _utc_range_for_local_date(date: str, now: datetime | None = None,
                              utcnow: datetime | None = None) -> tuple[str, str]:
    """本地日期 → UTC 时间戳窗口（左闭右开）。

    DB created_at 全 UTC（铁律 6）；直接拿本地日期字符串当 UTC 窗口查，UTC+8 下
    本地 0~8 点的事件会系统性落进前一天的窗口（重构方案 0.6）。
    now/utcnow 供单测注入（真实时区偏移 = now - utcnow）。
    """
    now = now or datetime.now()
    utcnow = utcnow or datetime.utcnow()
    offset = now - utcnow
    day = datetime.strptime(date, "%Y-%m-%d")
    start = day - offset
    end = day + timedelta(days=1) - offset
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")


class DiaryManager:
    def __init__(self, config, writer, reader, events, cheap_model_getter,
                 main_model_getter, relationship, failover=None):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.events = events
        self.cheap_model_getter = cheap_model_getter   # 日记/日总结
        self.main_model_getter = main_model_getter     # 月总结（主力模型，D 详设 §2.5）
        self.relationship = relationship
        self.failover = failover                       # 统一失败链（X 文档）

    # ------------------------------------------------------------------
    # 素材（D1：只有梗概，无 messages 原文）
    # ------------------------------------------------------------------
    def _briefs(self, start: str, end: str) -> list[str]:
        rows = self.reader.query(
            "SELECT type, payload, actor, importance FROM events "
            "WHERE created_at >= ? AND created_at < ? ORDER BY id", (start, end))
        briefs, chat_count = [], 0
        for r in rows:
            try:
                payload = __import__("json").loads(r["payload"]) if r["payload"] else {}
            except (ValueError, TypeError):
                payload = {}
            t = r["type"]
            if t in _NOISE_BRIEF:
                if payload.get("summary"):
                    briefs.append(str(payload["summary"])[:120])
            elif t == "chat_user":
                chat_count += 1
            elif t == "chat_assistant":
                chat_count += 1
            elif t == "game_start":
                briefs.append(f"和用户开了一局{payload.get('display_name', '游戏')}")
            elif t == "game_end":
                briefs.append("和用户玩完了一局游戏")
            elif t == "search_done":
                briefs.append(f"帮用户查了「{payload.get('query', '')[:30]}」")
            elif t == "stage_up":
                briefs.append(f"你们的关系更进一步了（{payload.get('stage', '')}）")
            elif t == "proactive_done" and r["actor"] == "assistant":
                briefs.append(f"她主动找了用户（{payload.get('action', '')}）")
        if chat_count:
            briefs.insert(0, f"今天你们聊了 {chat_count} 句话")
        return briefs[:40]

    def _memories_of_day(self, start: str, end: str) -> list[str]:
        rows = self.reader.query(
            "SELECT content FROM memories WHERE is_deleted=0 AND created_at >= ? "
            "AND created_at < ? ORDER BY id LIMIT 10", (start, end))
        return [r["content"][:80] for r in rows]

    def _facts_prompt(self, date: str, is_supplement: int, rationale: str | None) -> str:
        start, end = _utc_range_for_local_date(date)
        lines = [f"- {b}" for b in self._briefs(start, end)]
        lines += [f"- 她记住了：{m}" for m in self._memories_of_day(start, end)]
        if is_supplement and rationale:
            # D3：补写原因作为"事实"传入，台词交给 LLM
            lines.append(f"- 事实：{rationale}")
        if not lines:
            lines = ["- 今天基本没有互动，没有发生什么事"]
        return f"日期：{date}\n已知事实：\n" + "\n".join(lines)

    async def _complete(self, system: str, user: str, main: bool = False) -> str | None:
        import asyncio
        model = None
        try:
            model = (self.main_model_getter if main else self.cheap_model_getter)()
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return None
        try:
            call = lambda: model.complete([{"role": "system", "content": system},
                                           {"role": "user", "content": user}],
                                          purpose="日记")
            if self.failover is not None:
                text = await asyncio.wait_for(self.failover.run_async(call, attempts=1), 90.0)
            else:
                text = await asyncio.wait_for(call(), 60.0)
            return (text or "").strip() or None
        except Exception as e:  # noqa: BLE001
            logger.warning("Diary generate failed: %s", e)
            return None

    def _persona_id(self) -> str:
        return self.relationship.persona.active_persona

    # ------------------------------------------------------------------
    # 生成（D4 幂等 upsert）
    # ------------------------------------------------------------------
    async def gen_diary(self, date: str, is_supplement: int = 0,
                        rationale: str | None = None) -> str | None:
        if self._exists(self._persona_id(), date):
            return None                          # exists 短路（D4 第三重保险）
        chars = int(self.cfg.get("diary.daily_chars", 200))
        facts = self._facts_prompt(date, is_supplement, rationale)
        # D4 情绪基线（03 §3.7）：写日记时带上她此刻的情绪状态（属性注入，可缺席）
        emo = getattr(self, "emotion", None)
        if emo is not None:
            try:
                hint = emo.prompt_hint()
                if hint:
                    facts = f"{hint}\n\n{facts}"
            except Exception:  # noqa: BLE001
                pass
        body = await self._complete(
            f"你写一篇只有自己看的日记。第一人称，写今天发生了什么和你的感受，"
            f"不超过 {chars} 字。就着给出的已知事实写，没发生的事编不出来。"
            "直接给日记正文，日期抬头和署名都省了。",
            facts)
        if not body:
            return None

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO diary (persona_id, diary_date, is_supplement, rationale, "
                "body_first_person, generated_by, status) VALUES (?,?,?,?,?,?,'done') "
                "ON CONFLICT(persona_id, diary_date) DO UPDATE SET "
                "version=version+1, is_deleted=0, updated_at=CURRENT_TIMESTAMP "
                "WHERE diary.user_edited=0",
                (self._persona_id(), date, is_supplement, rationale, body[:1000],
                 self._model_name()))
        self.writer.execute(_do)
        return body

    async def gen_daily_summary(self, date: str, is_supplement: int = 0) -> str | None:
        chars = int(self.cfg.get("diary.daily_chars", 200))
        body = await self._complete(
            f"写一段客观第三人称的当日总结，不超过 {chars} 字：发生了什么、聊了什么、"
            f"有什么值得日后想起的事。就着已知事实写，没发生的不编。"
            "这是记录不是日记，'她'的第一人称感受留给自己那份。直接给总结本身。",
            self._facts_prompt(date, is_supplement, None))
        if not body:
            return None
        self._upsert_summary("daily", date, body[:800], is_supplement,
                             self._model_name(False))
        return body

    async def gen_monthly_summary(self, month_start: str,
                                  is_supplement: int = 0) -> str | None:
        """消费当月日总结 + 重要事件（D 详设 §2.5），主力模型。"""
        month_end = self._month_end(month_start)
        # 重要事件窗口同样换算 UTC（0.6 同源问题：月首/月末当天 0~8 点事件会丢）
        month_start_utc, month_end_utc = _utc_range_for_local_date(month_start)[0], \
            _utc_range_for_local_date(month_end)[1]
        dailies = [r["content"] for r in self.reader.query(
            "SELECT content FROM summaries WHERE persona_id=? AND type='daily' "
            "AND is_deleted=0 AND summary_date>=? AND summary_date<=? ORDER BY summary_date",
            (self._persona_id(), month_start, month_end))]
        big_events = [f"- {r['type']}" for r in self.reader.query(
            "SELECT DISTINCT type FROM events WHERE importance>=4 "
            "AND created_at>=? AND created_at<? ORDER BY id LIMIT 8",
            (month_start_utc, month_end_utc))]
        if not dailies and not big_events:
            return None
        chars = int(self.cfg.get("diary.monthly_chars", 450))
        body = await self._complete(
            f"写一段客观第三人称的月度总结，{chars} 字左右：这个月你们的关系与日常的走向、"
            "重要的事。就着素材写，没发生的不编。直接给总结本身。",
            "本月日总结：\n" + "\n".join(f"- {d[:120]}" for d in dailies[:31])
            + ("\n本月重要事件：\n" + "\n".join(big_events) if big_events else ""),
            main=True)
        if not body:
            return None
        self._upsert_summary("monthly", month_start, body[:1200], is_supplement,
                             self._model_name(True))
        return body

    def _model_name(self, main: bool = False) -> str:
        try:
            model = (self.main_model_getter if main else self.cheap_model_getter)()
            return getattr(model, "model_name", "") or ""
        except Exception:  # noqa: BLE001
            return ""

    # ------------------------------------------------------------------
    # 调度（D2：挂在 ProactiveLoop 周期信号，不另起定时器）
    # ------------------------------------------------------------------
    def on_cycle(self, now_local: datetime):
        """每个主动周期调用一次：每日锚点到点后的首个周期触发（D2/N1）；顺带结算游戏亲密度。

        N1（2026-10-06）：旧实现要求某次周期恰好落进 target 的分钟窗口
        （ProactiveLoop 相位 15min，命中率约 1/15）；现锚点=「目标时刻最近一次
        已过去的那天」——当晚到点后或次日起的任意周期都能补上，完成标记保证
        每天恰跑一次。
        """
        self.relationship.process_game_events()
        anchor = self._anchor_date(now_local)
        if self._setting(_LAST_DIARY_RUN) == anchor:
            return
        attempt = f"{anchor}|{now_local.strftime('%Y-%m-%d')}"
        if self._setting(_LAST_DIARY_ATTEMPT) == attempt:
            return          # 该锚点今天已试过仍失败（未写完成标记）→ 次日自动重试
        tasks.spawn(self._run_daily(anchor, attempt), "diary_daily")

    def _anchor_date(self, now_local: datetime) -> str:
        """每日锚点（N1 修复①）：目标时刻已过→今天；未到→昨天（把昨天补上）。"""
        target = str(self.cfg.get("diary.time", "23:59"))
        hh, mm = (int(x) for x in target.split(":"))
        due = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now_local >= due:
            return now_local.strftime("%Y-%m-%d")
        return (now_local - timedelta(days=1)).strftime("%Y-%m-%d")

    async def _run_daily(self, today: str, attempt: str = ""):
        try:
            await self.gen_daily_summary(today)
            await self.gen_diary(today)
            # N1 修复③：双落库才算完成——失败不写完成标记，后续周期/次日自动重试
            # （对齐 sediment_self_daily 的 B3 口径：成功才记账）
            if self._summary_exists("daily", today) and self._exists(self._persona_id(), today):
                self._set_setting(_LAST_DIARY_RUN, today)
            if attempt:
                self._set_setting(_LAST_DIARY_ATTEMPT, attempt)
            if self._is_month_end(today):
                await self.gen_monthly_summary(today[:8] + "01")
        except Exception:  # noqa: BLE001
            logger.exception("Daily diary run failed")

    async def catchup(self, now_local: datetime):
        """启动补写（D 详设 §2.6）：只追昨天（日记+日总结，N1 修复②）；月末错过的月总结补写。"""
        if not bool(self.cfg.get("diary.auto_supplement", True)):
            return
        yesterday = (now_local - timedelta(days=1)).strftime("%Y-%m-%d")
        last_run = self._setting(_LAST_DIARY_RUN)
        if last_run and last_run >= yesterday:
            self._maybe_monthly_catchup(now_local, yesterday)
            return
        await self.gen_daily_summary(yesterday, is_supplement=1)
        await self.gen_diary(yesterday, is_supplement=1, rationale="昨天全天未运行，今天补写")
        # N1 修复③同口径：双落库才记账，失败则下次启动再补（last_run 仍落后于昨天）
        if self._summary_exists("daily", yesterday) and self._exists(self._persona_id(), yesterday):
            self._set_setting(_LAST_DIARY_RUN, yesterday)
        self._maybe_monthly_catchup(now_local, yesterday)

    def _maybe_monthly_catchup(self, now_local: datetime, yesterday: str):
        if not self._is_month_end(yesterday):
            return
        month_start = yesterday[:8] + "01"
        if not self._summary_exists("monthly", month_start):
            tasks.spawn(
                self.gen_monthly_summary(month_start, is_supplement=1),
                "diary_monthly_catchup")

    async def gen_diary_now(self) -> dict:
        """手动补写今天与昨天缺失的日记+日总结（N4 面板按钮，2026-10-06）。

        背景：当天生成失败（后端没起/LLM 挂）该日即永久缺失，自动链路只顾
        昨天与每日锚点，用户无手动入口。幂等安全：日记 gen_diary 自带 exists
        短路 + user_edited 保护（D4）；日总结 gen_daily_summary 无短路且
        _upsert_summary 无条件覆盖，此处必须先查 _summary_exists 只补缺失，
        已有的一概不碰。不动 last_diary_run/attempt 记账（与自动调度解耦，
        锚点自会按双落库口径记账）。返回 {"written": [...], "missing": [...]}：
        本次新写 / 仍缺（模型未配或生成失败，前端展示失败原因）。
        """
        now = datetime.now()
        written, missing = [], []
        for date in (now.strftime("%Y-%m-%d"),
                     (now - timedelta(days=1)).strftime("%Y-%m-%d")):
            if not self._exists(self._persona_id(), date):
                body = await self.gen_diary(
                    date, is_supplement=1,
                    rationale="这天没能自动写成日记，用户让我现在补上")
                (written if body else missing).append(f"{date} 日记")
            if not self._summary_exists("daily", date):
                body = await self.gen_daily_summary(date, is_supplement=1)
                (written if body else missing).append(f"{date} 日总结")
        return {"written": written, "missing": missing}

    # ------------------------------------------------------------------
    # 注入（D8/D7：recap 供 prompt，预算截断打标记）与聊天回顾（D6 三路一致）
    # ------------------------------------------------------------------
    def recap_monthly_for_inject(self) -> str:
        """月总结注入块（段序 4：稳定靠上）；权限不足/当天已注入过返回空。"""
        if not self.relationship.access_allowed("monthly"):
            return ""
        row = self.reader.query_one(
            "SELECT content, summary_date, last_injected FROM summaries "
            "WHERE persona_id=? AND type='monthly' AND is_deleted=0 "
            "ORDER BY summary_date DESC LIMIT 1", (self._persona_id(),))
        if not (row and row["last_injected"] != datetime.now().strftime("%Y-%m-%d")):
            return ""
        self._bump_injected("monthly", row["summary_date"])
        return (f"（{row['summary_date'][:7]} 这个整月，客观回顾，想起什么顺着说）：\n"
                + self._truncate(row["content"],
                                 int(self.cfg.get("diary.inject_budget_monthly", 500))))

    def recap_daily_for_inject(self) -> str:
        """日总结注入块（段序 5：贴天更新）；权限不足/当天已注入过返回空。"""
        if not self.relationship.access_allowed("daily"):
            return ""
        row = self.reader.query_one(
            "SELECT content, summary_date, last_injected FROM summaries "
            "WHERE persona_id=? AND type='daily' AND is_deleted=0 "
            "ORDER BY summary_date DESC LIMIT 1", (self._persona_id(),))
        if not (row and row["last_injected"] != datetime.now().strftime("%Y-%m-%d")):
            return ""
        self._bump_injected("daily", row["summary_date"])
        return (f"（{row['summary_date'][:10]} 那天，客观回顾，想起什么顺着说）：\n"
                + self._truncate(row["content"],
                                 int(self.cfg.get("diary.inject_budget_daily", 300))))

    def recap_for_inject(self) -> str:
        """兼容旧调用：月+日合并注入文本（聊天主管线已拆成两块分别注入）。"""
        parts = [x for x in (self.recap_monthly_for_inject(),
                             self.recap_daily_for_inject()) if x]
        if not parts:
            return ""
        return "你们最近的日子：\n" + "\n".join(parts)

    def diary_chat_context(self, user_msg: str) -> str | None:
        """聊天里问"日记/总结"：经 access_allowed 分级（D6 第三路，与注入/面板一致）。"""
        msg = user_msg or ""
        if "日记" not in msg and "总结" not in msg:
            return None
        if self.relationship.access_allowed("diary"):
            row = self.reader.query_one(
                "SELECT body_first_person, diary_date FROM diary WHERE persona_id=? "
                "AND is_deleted=0 AND status='done' ORDER BY diary_date DESC LIMIT 1",
                (self._persona_id(),))
            if row:
                return (f"事实：这是你 {row['diary_date']} 的日记正文。用户问起了日记，"
                        f"用第一人称自然讲述你的感受，不要整段背诵：\n{row['body_first_person']}")
            return "事实：用户问起日记，但你最近还没写过日记。如实说，不要编造内容。"
        if self.relationship.access_allowed("daily"):
            row = self.reader.query_one(
                "SELECT content, summary_date FROM summaries WHERE persona_id=? "
                "AND type='daily' AND is_deleted=0 ORDER BY summary_date DESC LIMIT 1",
                (self._persona_id(),))
            if row:
                return (f"事实：用户想看你的日记。你们还不够熟，完整的日记先不说；"
                        f"可以讲讲 {row['summary_date']} 那天客观上发生了什么（不要编感受细节）：\n"
                        + self._truncate(row["content"], 200))
        return ("事实：用户想看你的日记，但你们现在还不够熟。你按自己的性格自然婉拒，"
                "绝不透露日记或总结里的内容。")

    # ------------------------------------------------------------------
    # 面板 CRUD（L4 才可见，handler 层先过 access_allowed）
    # ------------------------------------------------------------------
    def list_diary(self, limit: int = 60) -> list[dict]:
        return self.reader.query(
            "SELECT id, diary_date, is_supplement, user_edited, status, "
            "length(body_first_person) AS chars FROM diary "
            "WHERE persona_id=? AND is_deleted=0 ORDER BY diary_date DESC LIMIT ?",
            (self._persona_id(), limit))

    def get_diary(self, diary_id: int) -> dict | None:
        return self.reader.query_one(
            "SELECT * FROM diary WHERE id=? AND persona_id=? AND is_deleted=0",
            (diary_id, self._persona_id()))

    def update_diary(self, diary_id: int, body: str) -> bool:
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE diary SET body_first_person=?, user_edited=1, version=version+1, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=? AND persona_id=?",
                (body[:2000], diary_id, self._persona_id()))
            return cur.rowcount > 0
        ok = bool(self.writer.execute(_do))
        if ok:
            self.events.emit("diary_edited", {"diary_id": diary_id}, importance=2,
                             actor="assistant")
        return ok

    def delete_diary(self, diary_id: int) -> bool:
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE diary SET is_deleted=1, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND persona_id=?", (diary_id, self._persona_id()))
            return cur.rowcount > 0
        ok = bool(self.writer.execute(_do))
        if ok:
            self.events.emit("diary_deleted", {"diary_id": diary_id}, importance=2,
                             actor="assistant")
        return ok

    # ------------------------------------------------------------------
    # 小工具
    # ------------------------------------------------------------------
    def _exists(self, persona_id: str, date: str) -> bool:
        return self.reader.query_one(
            "SELECT id FROM diary WHERE persona_id=? AND diary_date=? AND is_deleted=0",
            (persona_id, date)) is not None

    def _summary_exists(self, type_: str, date: str) -> bool:
        return self.reader.query_one(
            "SELECT id FROM summaries WHERE persona_id=? AND type=? AND summary_date=? "
            "AND is_deleted=0", (self._persona_id(), type_, date)) is not None

    def _upsert_summary(self, type_: str, date: str, content: str,
                        is_supplement: int, model: str):
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO summaries (persona_id, type, summary_date, is_supplement, "
                "model, content) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(persona_id, type, summary_date) DO UPDATE SET "
                "content=excluded.content, model=excluded.model, "
                "is_supplement=excluded.is_supplement, updated_at=CURRENT_TIMESTAMP",
                (self._persona_id(), type_, date, is_supplement, model, content))
        self.writer.execute(_do)

    def _bump_injected(self, type_: str, date: str):
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "UPDATE summaries SET last_injected=? WHERE persona_id=? AND type=? "
                "AND summary_date=?",
                (datetime.now().strftime("%Y-%m-%d"), self._persona_id(), type_, date))
        self.writer.execute(_do)

    @staticmethod
    def _truncate(text: str, budget: int) -> str:
        text = text or ""
        if len(text) <= budget:
            return text
        return text[:budget] + "… [truncated]"

    def _setting(self, key: str) -> str | None:
        row = self.reader.query_one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else None

    def _set_setting(self, key: str, value: str):
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.writer.execute(_do)

    @staticmethod
    def _is_month_end(date: str) -> bool:
        d = datetime.strptime(date, "%Y-%m-%d")
        nxt = d + timedelta(days=1)
        return nxt.month != d.month

    @staticmethod
    def _month_end(month_start: str) -> str:
        d = datetime.strptime(month_start, "%Y-%m-%d")
        nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return nxt.strftime("%Y-%m-%d")
