"""GameService：游戏调度层（游戏无关）。

模块化边界（需求 6.3 / G 详设）：
- 规则与状态机在 games/<game>.py 的纯引擎里（注册表 create_game），零 IO；
- 本模块只做编排：单例 Gate、串行锁、快照持久化、效果清单落库（store/economy）、
  台词推送（commentary）、崩溃恢复。新增游戏不改本模块一行。
- 终态与金钱在 economy.settle/refund 的同一写事务里落库，杜绝"钱动了状态没动"。
"""
import asyncio
import copy
import json
import logging
import sqlite3

from .base import GameError, create_game
from . import commentary
from . import rivalry
from . import blackjack  # noqa: F401  触发内置游戏自注册（同 models/factory 惯例）
from . import cardbattle  # noqa: F401
from . import match3  # noqa: F401  （G4：消除战斗）
from . import pachinko  # noqa: F401  （G5：弹珠台对决）
from . import fishing  # noqa: F401  （G6：钓鱼对决）
from . import dice  # noqa: F401  （G7：骰子对决，自注册一行，零逻辑改动）
from token_counter import TokenCounter
from memory.fts_text import index_text

logger = logging.getLogger(__name__)

_TOKEN_COUNTER = TokenCounter()  # 本地估算（中文按字/1.5），滚动摘要的零出网判定用


def _settle_emotion(outcome: str) -> str:
    """结算结局 → 事件情绪标签（批A 2026-10-01，确定性映射零 LLM，用户视角）。

    用户赢→开心 / 用户输→伤心 / 平局·放弃·未知→平静（放弃局不写结算事件，
    此兜底覆盖 classify_outcome 的 push/unknown 与未来可能的 abandoned 落点）。"""
    oc = rivalry.classify_outcome(outcome)
    if oc == "win":
        return "开心"
    if oc == "lose":
        return "伤心"
    return "平静"


class GameService:
    def __init__(self, config, writer, reader, persona, model_getter,
                 economy, store, memory_model_getter=None, moments=None,
                 emotion=None, aftercare=None):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.persona = persona
        self.model_getter = model_getter
        self.economy = economy        # economy.Economy：账本与幂等入账
        self.store = store            # store.Store：消息/记忆统一数据访问
        self._memory_model_getter = memory_model_getter  # 杂务小模型（对局摘要用）
        self.moments = moments  # MomentsManager：结算战报说说（可 None，旧测试兼容）
        self.emotion = emotion        # EmotionManager（可选）：情绪→打风注入
        self.aftercare = aftercare    # Aftercare（可选）：赛后闲聊/她请自己
        self._lock = asyncio.Lock()   # 同局内所有动作严格串行（G §2.5）
        self._engine = None           # 当前对局引擎；None=无对局
        self._db_id = None            # game_sessions.id
        self._her_stake = 0           # 本局彩头（她押的等额注；0=本局无彩头）
        self._last_round_id = None    # 最近写入的回合行 id（台词挂回合用）
        self._pending_system = []     # 待推送的系统消息（main 推给前端后取走）
        self._comment_tasks = set()   # 在途台词后台任务（持强引用防 GC）
        self.recover()

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    @property
    def bet_min(self) -> int:
        return int(self.cfg.get("game.bet_min", 10))

    @property
    def bet_max(self) -> int:
        return int(self.cfg.get("game.bet_max", 1000))

    # ------------------------------------------------------------------
    # 启动恢复（G §1.7）：DB status 是钱的真相（与入账同事务），按它恢复
    # ------------------------------------------------------------------
    def recover(self):
        row = self.reader.query_one(
            "SELECT * FROM game_sessions WHERE status IN ('betting','player_turn','dealer_turn') "
            "ORDER BY id DESC LIMIT 1")
        if not row:
            return
        if row["status"] == "betting" and not row["bet"]:
            # 只开房没下注：钱未动，静默作废——但下注路径扣款事务（economy.apply）
            # 先提交、bet 列随 _persist() 后落库，两事务间隙被杀时钱已扣、bet 列
            # 为空。按流水反查实扣额，有扣款则走 _abandon_row 退款，无扣款才是
            # 真"未下注"（批A8：押注恢复资金蒸发窗口）。
            txs = self.reader.query(
                "SELECT type, amount FROM transactions WHERE game_session_id = ? "
                "AND type IN ('game_bet', 'game_sidepot')", (row["id"],))
            if not txs:
                self._abandon_row(row, "betting 未下注")
                return
            # 流水扣款记负数（game_bet/-N、sidepot_open 的 game_sidepot/-N），
            # 取负还原为正押注额供退款；彩头金额从流水反查兜底 her_stake 列
            bet = -sum(int(t["amount"]) for t in txs if t["type"] == "game_bet")
            side = -sum(int(t["amount"]) for t in txs if t["type"] == "game_sidepot")
            row = dict(row, bet=bet or None, her_stake=side or row["her_stake"])
            self._abandon_row(row, "恢复时按流水反查押注退款（扣款已提交、bet 列未落）")
            return
        try:
            snap = json.loads(row["snapshot"]) if row["snapshot"] else None
        except (TypeError, ValueError):
            snap = None  # 快照损坏：降级为作废而不是拒绝启动（QA B4）
        engine = None
        if snap:
            try:
                engine = create_game(row["game_type"]).from_snapshot(snap)
            except Exception as e:  # noqa: BLE001
                # 未知 game_type（如已删除的游戏）/快照与当前引擎不兼容：
                # 作废该行而不是让装配 import 失败砖化整个后端启动
                logger.warning("Recover failed id=%s type=%s: %s",
                               row["id"], row["game_type"], e)
                engine = None
        if engine is None:
            self._abandon_row(row, "快照损坏或未知游戏类型")
            return
        self._engine = engine
        self._db_id = row["id"]
        self._her_stake = int(row["her_stake"] or 0)  # 彩头随行恢复（退款事实源）
        logger.info("Recovered unfinished game id=%s type=%s phase=%s",
                    row["id"], row["game_type"], row["status"])

    def _abandon_row(self, row, reason: str):
        """恢复兜底：该行标 abandoned（有下注则退款同事务），绝不阻断启动。
        彩头随行退还（her_stake 列，2026-09-10 游戏批）。"""
        if row["bet"]:
            side = int(row["her_stake"] or 0)
            # 保留同步 refund：本方法在 __init__ → recover() 启动恢复路径上，
            # 无运行中事件循环，不能用 *_async 变体（get_running_loop 会抛）。
            self.economy.refund(
                summary=f"对局恢复失败已退还押注（{reason}）", amount=int(row["bet"]),
                game_session_id=row["id"], event_payload={"reason": reason},
                extra_tx=([("game_sidepot", side, "恢复失败退还彩头")] if side else None),
                her_delta=side,
                guard_sql=("SELECT id FROM game_sessions WHERE id=? AND "
                           "status IN ('settled','abandoned')", (row["id"],)),
                finish_session_sql=("UPDATE game_sessions SET status='abandoned', "
                                    "ended_at=CURRENT_TIMESTAMP WHERE id=?", (row["id"],)))
        else:
            # P0-4 审：此处保留同步 writer.execute——调用链是 __init__ → recover()
            # → _abandon_row，属后端启动恢复同步路径，此时没有运行中的事件循环，
            # 不能用 execute_async（get_running_loop 会抛 RuntimeError）。
            self.writer.execute(lambda c: c.execute(
                "UPDATE game_sessions SET status='abandoned', ended_at=CURRENT_TIMESTAMP "
                "WHERE id=?", (row["id"],)))
        logger.warning("Recovered-abandoned game id=%s type=%s (%s)",
                       row["id"], row["game_type"], reason)

    @property
    def needs_dealer_resume(self) -> bool:
        """崩溃时正处庄家回合：恢复后需自动续完，否则对局死锁（QA B5）。"""
        return bool(self._engine and self._engine.phase == "dealer_turn")

    async def resume_dealer(self):
        """恢复的庄家回合自动续完并结算，完成后照常推送。"""
        if not self.needs_dealer_resume:
            return
        # P1-15：_dealer_loop 自带分段锁，外层不再整段持锁（否则与 bet/action
        # 同因抱锁顶住 abandon；恢复期本就单线程，循环内锁足以串行）。
        comment, ran = await self._dealer_loop()
        if not ran:
            await self._push_state()
        self._spawn_comment(comment)

    # ------------------------------------------------------------------
    # 状态对外
    # ------------------------------------------------------------------
    def state_payload(self) -> dict:
        """渲染快照（游戏无关外壳统一在此附挂 session_id 与头像，G0 §2.4）。"""
        avatars = self._avatars()
        if self._engine is None:
            return {"active": False, "session_id": None, "avatars": avatars,
                    "balance": self.economy.balance(),
                    "her_purse": self.economy.her_purse(), "her_stake": 0,
                    "bet_min": self.bet_min, "bet_max": self.bet_max}
        payload = self._engine.state_payload(self.economy.balance())
        payload["session_id"] = self._db_id
        payload["avatars"] = avatars
        payload["her_purse"] = self.economy.her_purse()   # 增列（快照契约 v1 兼容性扩展）
        payload["her_stake"] = self._her_stake
        return payload

    def bind_avatars(self, fn):
        """main 注入头像解析（persona.avatar > 内置默认图由前端兜底）。"""
        self._avatars_fn = fn

    def _avatars(self) -> dict:
        fn = getattr(self, "_avatars_fn", None)
        try:
            return fn() if fn else {"her": None, "me": None}
        except Exception:  # noqa: BLE001
            return {"her": None, "me": None}

    def state_text(self) -> str:
        """给 AI 看的文字牌面；无进行中对局返回空串（需求 6.10 不扰人设）。"""
        return self._engine.state_text() if self._engine else ""

    # ------------------------------------------------------------------
    # 动作（全部经 self._lock 串行）
    # ------------------------------------------------------------------
    async def start(self, game_type: str = "blackjack", params: dict | None = None) -> dict:
        async with self._lock:
            if self._engine and self._engine.is_active:
                raise GameError("game_conflict", "上一局还没打完呢，先回去把它结束吧")
            engine = create_game(game_type)
            engine.new_round(self.bet_min, self.bet_max)
            if hasattr(engine, "setup"):
                # 开局选项合并：客户端 params（seed 等）打底，config game.<type>.*
                # 手感节（现仅 fishing 有，G6 §2.3）压过客户端同名键——服务端
                # 参数不可被客户端伪造（改手感=改 config 重启后端生效）。
                p = dict(params) if isinstance(params, dict) else {}
                tuned = self.cfg.get(f"game.{game_type}")
                if isinstance(tuned, dict):
                    p.update(tuned)
                if p:
                    engine.setup(p)   # 引擎自定义收口（白名单外键引擎自弃）
            self._db_id = await self.writer.execute_async(lambda c: c.execute(
                "INSERT INTO game_sessions (game_type, status) VALUES (?, ?)",
                (game_type, engine.phase)).lastrowid)
            self._engine = engine
            self._her_stake = 0
            self._last_round_id = None
            await self._persist()
            # 一场游戏=一个事件：开局也进事件表，与终局总结构成完整时间线
            await self.store.insert_event_async(
                "game_start",
                {"game": game_type, "display_name": engine.display_name},
                importance=2)
            return self.state_payload()

    async def bet(self, amount) -> dict:
        # P1-15 缩锁：锁内只做推进+_process+_persist+推送，LLM 等待放锁外。
        # 此前整段（含 _dealer_loop 内 sleep/LLM）持锁，abandon 被顶住几十秒。
        async with self._lock:
            engine = self._require()

            # P78 收口（G9 :99）：引擎级 her_mood（弹珠 fallback 摆钉权重）与
            # rivalry_hint（候选针对语义）设计为 setup 注入，壳从不发这些键→
            # 生产恒 normal。下注路径（候选生成/兜底决策之前）补注一次，数据源
            # 与 LLM 决策注入同源（_mood_text/_rivalry_text 同款取法，情绪五维→
            # 引擎键词的收敛见 _mood_key）；两值皆空（无情绪系统/首局无战绩）
            # 整跳过，引擎未实现 setup（21点/卡战/消除）也跳过，别桌零影响。
            # fishing 的 setup 白名单不收情绪键（陌生键无视）；弹珠此处有意
            # 压过客户端经 WS 传的同名键（服务端情绪为真相，防伪造——同 C1
            # fishing config 注入先例）。
            if hasattr(engine, "setup"):
                p = {"her_mood": self._mood_key(),
                     "rivalry_hint": self._rivalry_text()}
                if any(p.values()):
                    engine.setup(p)

            async def _advance():
                bal = await self.economy.balance_async()
                effects = engine.place_bet(amount, bal)
                return await self._process(effects)

            comment = await self._guarded_advance(_advance)
            # 下注即终局的局（天牌直结/开局绝境）彩头不能再开：结算已过，
            # 此时开押两边扣款却永远等不到派彩。彩头失败也不拖垮本金对局。
            if self._engine.is_active:
                try:
                    await self._open_sidepot(amount)
                except Exception:
                    pass
            await self._persist()
        # 锁外：她的回合（LLM 等待不持锁，abandon 可秒获锁优先执行）
        # 与 action() 同款解包：_dealer_loop 返回 (comment, ran) 元组，
        # 直接 or comment 会拿元组当台词（恒真覆盖下注台词+垃圾调用）
        loop_comment, dealer_ran = await self._dealer_loop()
        comment = loop_comment or comment or None
        if not dealer_ran:
            await self._push_state()
        self._spawn_comment(comment)
        return self.state_payload()

    async def _open_sidepot(self, bet_amount) -> None:
        """押注彩头（2026-09-10 游戏批）：她同步押等额彩头，赢家通吃。

        开关 game.wager.enabled / 上限 game.wager.cap 可配；她的钱包或用户余额
        不够就降级为本局无彩头（S=0），引擎本金流完全不受影响。彩头开押是
        单写事务（用户扣款+她扣款+her_stake 落列），崩溃不会只扣一边。
        代码内默认关（旧测试/裸装配不受影响）：产品默认配置 config.py 里开。"""
        self._her_stake = 0
        if not bool(self.cfg.get("game.wager.enabled", False)):
            return
        try:
            cap = int(self.cfg.get("game.wager.cap", 100))
        except (TypeError, ValueError):
            cap = 100
        purse_now = await self.economy.her_purse_async()
        bal_now = await self.economy.balance_async()
        stake = min(int(bet_amount or 0), max(0, cap),
                    max(0, purse_now), max(0, bal_now))
        if stake <= 0 or stake < self.bet_min:
            return
        if await self.economy.sidepot_open_async(
                stake, stake, description=f"对局彩头（{self._engine.game_type}）",
                game_session_id=self._db_id, her_stake=stake):
            self._her_stake = stake
            msg = (f"彩头开押：你们各押 {stake} 金币，赢家通吃"
                   f"（她的钱包还剩 {purse_now}）")
            await self.store.insert_system_message_async(msg, game_session_id=self._db_id)
            self._pending_system.append(msg)

    async def action(self, act: str, params: dict | None = None) -> dict:
        # P1-15 缩锁：同 bet()，推进段持锁，庄家循环放锁外。
        async with self._lock:
            engine = self._require("player_turn")

            async def _advance():
                bal = await self.economy.balance_async()
                effects = engine.act(act, bal, params)
                # 本动作自身的台词事件（爆牌/庄家17+立即结算都在 act 内结算产出）
                return await self._process(effects)

            comment = await self._guarded_advance(_advance)
            await self._persist()
        loop_comment, dealer_ran = await self._dealer_loop()
        # 循环内台词优先，但绝不覆盖丢失动作本身的台词
        # （此前直接解包覆盖，爆牌/即时结算的结束语会凭空消失——用户实测反馈）
        comment = loop_comment or comment or None
        # 庄家循环内已逐张推送（末张即终局态）；只有未进庄家回合才补推
        if not dealer_ran:
            await self._push_state()
        self._spawn_comment(comment)
        return self.state_payload()

    async def _guarded_advance(self, advance):
        """动作推进 + 效果落地的补偿守卫（重构方案 2.5 / 体检 P2-9）。

        引擎推进与效果落地横跨多个独立写事务，中途失败会留下"引擎内存已推进、
        落地不完整"，重放同一动作会重复入账。守卫：失败即回滚引擎到动作前快照，
        并把钱包按差额补偿回动作前余额，然后原样抛出（WS 层报错、用户可重试）。
        重试的重复面都有既有防线：rounds 是 INSERT OR IGNORE，settle/refund 有
        终态守卫 + source_event_id 幂等，system 消息最多重复显示一次（无害）。
        """
        # 深拷贝：to_snapshot 内嵌套 list/dict 与引擎共享引用时，原地 append
        # 会同步污染 pre（hit 加牌/血量改），回滚即失效，必须此处截断别名。
        pre = copy.deepcopy(self._engine.to_snapshot())
        balance_before = await self.economy.balance_async()
        try:
            return await advance()
        except Exception:
            try:
                # from_snapshot 是 @classmethod 返回新实例（base.py:115-118，
                # blackjack.py:328 / cardbattle.py:934 / match3.py:1146）：
                # 直接调用会丢弃返回值导致回滚空操作，必须重新绑定。
                self._engine = type(self._engine).from_snapshot(pre)
                bal_after = await self.economy.balance_async()
                delta = bal_after - balance_before
                if delta:
                    await self.economy.apply_async(-delta, "guard_compensate",
                                       "系统对账补偿（动作中断回滚）", self._db_id)
                await self._persist()
                logger.warning("Guard: engine rolled back, wallet compensated %+d",
                               -delta)
            except Exception:  # noqa: BLE001
                logger.exception("Guard rollback failed")
            raise

    def _decision_retry(self) -> int:
        """修复阶梯 L2 重发次数（G2 §6，设置页可配 0~2，默认 0）。

        2026-09-10 体检定案：默认降 0——retry=2 时总超时 24+12*2=48s 且全程
        持局锁，用户操作排队；L0 宽松解析+L1 修复 agent 已兜住绝大多数格式错。"""
        try:
            return max(0, min(2, int(self.cfg.get("game.decision_retry", 0))))
        except (TypeError, ValueError):
            return 0

    def battle_digest_text(self, cap: int = 20) -> str:
        """本局对战记录（2026-09-10 用户定案：几回合+大概干了什么）→ 提示词块。

        从 game_rounds 生成事实流水（第几手谁干了什么+她当时顺口说的话），
        零 LLM；无回合（刚开局）返回空串。之前只有 settle 时压缩进事件，
        每回合提示词里她完全不知道本局过程——打了几手、谁刚干了啥全靠编。"""
        if not self._db_id:
            return ""
        rows = self.reader.query(
            "SELECT g.round_seq seq, g.actor actor, g.action action, m.content say "
            "FROM game_rounds g LEFT JOIN messages m "
            "ON m.game_round_id = g.id AND m.role = 'assistant' "
            "WHERE g.game_session_id=? ORDER BY g.round_seq", (self._db_id,))
        if not rows:
            return ""
        who = {"user": "用户", "assistant": "她", "system": "系统"}
        lines = [f"- 第{r['seq']}手，{who.get(r['actor'], r['actor'])}：{r['action']}"
                 + (f"（顺口说：{str(r['say'])[:40]}）" if r.get("say") else "")
                 for r in rows[-cap:]]
        return f"【本局对战记录】共 {len(rows)} 手，最近的过程：\n" + "\n".join(lines)

    def battle_state_text(self) -> str:
        """游戏回合提示词统一入口：引擎牌面（实时公开状态）+ 本局对战记录。"""
        engine = self._engine
        state = engine.state_text() if engine else ""
        digest = self.battle_digest_text()
        if state and digest:
            return f"{state}\n{digest}"
        return digest or state

    def recent_chat_text(self, limit: int = 5) -> str:
        """本局牌桌对话最近 N 条（时间正序）；刚开局没对话则回退主聊天最近 N 条。

        供决策/台词提示词接上下文（2026-09-10 用户定案：最近 5 条，防失忆 OOC）。"""
        rows = []
        if self._db_id:
            rows = self.reader.query(
                "SELECT role, content FROM messages WHERE game_session_id=? "
                "AND is_deleted=0 AND role IN ('user','assistant') "
                "ORDER BY id DESC LIMIT ?", (self._db_id, limit))
        if not rows:
            rows = self.reader.query(
                "SELECT role, content FROM messages WHERE session_id=? "
                "AND game_session_id IS NULL AND is_deleted=0 "
                "AND role IN ('user','assistant') "
                "ORDER BY id DESC LIMIT ?", (self.store.session_id, limit))
        return "\n".join(
            f"{'用户' if r['role'] == 'user' else '她'}：{(r['content'] or '')[:100]}"
            for r in reversed(rows))

    async def _dealer_decision(self) -> tuple[dict | None, str | None]:
        """她的决策：由"她"判断（用户需求）——引擎给文字局面，LLM 出决策 dict，
        程序只校验合法性。格式解析走修复阶梯（G2 §6：宽松解析→修复 agent→
        重发→程序兜底），超时/非法/模型缺席 → (None, None)，绝不卡局。

        引擎经 ai_decision_kind 声明决策形状（21点=binary 二选一，
        卡战=cardbattle），commentary.game_decide 据此分发 prompt 与解析器。
        """
        if getattr(self._engine, "dealer_cpu", False):
            # 电脑对手：本地策略直连，零 LLM 零等待（G3 M-19/20）
            return self._engine.dealer_cpu_decision(), None
        retry = self._decision_retry()
        if not bool(self.cfg.get("game.ai_decide_dealer", True)):
            return None, None
        try:
            return await asyncio.wait_for(
                commentary.game_decide(
                    getattr(self._engine, "ai_decision_kind", "binary"),
                    self.model_getter, self.persona.get(), self.battle_state_text(),
                    trash_talk=str(self.cfg.get("game.trash_talk_level", "moderate")),
                    repair_enabled=bool(self.cfg.get("game.decision_repair_agent", True)),
                    retry=retry, recent=self.recent_chat_text(),
                    mood=self._mood_text(), rivalry=self._rivalry_text(),
                    ctx={"session_id": self._db_id, "round_id": self._last_round_id}),
                timeout=24.0 + 12.0 * retry)
        except Exception as e:  # noqa: BLE001
            logger.warning("Dealer AI decision failed (%s), rules fallback", e)
            return None, None

    def _mood_text(self) -> str:
        """情绪→打风块（2026-09-10 游戏批）：未注入 emotion / 总闸关 → 空串。"""
        emo = getattr(self, "emotion", None)
        if emo is None or not bool(self.cfg.get("emotion.enabled", True)):
            return ""
        try:
            return rivalry.mood_text(emo.state())
        except Exception:  # noqa: BLE001
            return ""

    def _mood_key(self) -> str:
        """情绪五维→引擎 mood 键词（P78 收口，G9 :99）：弹珠 _MOOD_WEIGHTS
        只认 normal/savage/gentle/petty 四键词，散文块（_mood_text）会被
        _MOOD_WEIGHTS.get 静默回落 normal——在此收敛。触发阈值照抄
        rivalry.mood_text 的打风语义（单一语义源，不另立标准）：情绪低落
        上头 / 想你急赢→savage（贪吃阵权重↑）、玩心重爱花活→gentle（乱流阵
        权重↑）；未注入 emotion / 总闸关 / 情绪系统异常 → 空串（bet 路径
        整跳过）；平静 → normal（明确的权重行，非"没意见"）。petty（记仇
        封路↑）的触发数据（连败 streak）在 rivalry 内部无结构化出口，本片
        不另造查询——petty 仍仅引擎级 setup 直注可达（G9 台账如实挂账）。"""
        emo = getattr(self, "emotion", None)
        if emo is None or not bool(self.cfg.get("emotion.enabled", True)):
            return ""
        try:
            s = emo.state()
            if (float(s.get("happiness", 0.6)) < 0.35
                    or float(s.get("loneliness", 0.3)) > 0.5):
                return "savage"
            if float(s.get("playfulness", 0.5)) > 0.7:
                return "gentle"
        except Exception:  # noqa: BLE001
            return ""
        return "normal"

    def _rivalry_text(self) -> str:
        """战绩块（翻旧账）：从 game_sessions 现查，零 LLM；无历史返回空串。"""
        if not self._engine:
            return ""
        try:
            return rivalry.history_text(self.reader, self._engine.game_type)
        except Exception:  # noqa: BLE001
            return ""

    async def _dealer_loop(self):
        """她的回合：决策、停不停，由"她"决定（G2 §4 决策协议，游戏无关）。

        超时/非法 → 引擎规则兜底（dealer_fallback_decision）并标记 fallback；
        0.5s 的表现节奏保留。进入她的回合先立刻推一次状态：'她在想'可见——
        决策 LLM 最多要十几秒，不先推的话桌面纹丝不动（G9 P10 铁律）。
        P1-15：LLM 等待（sleep + _dealer_decision）全程不持锁，锁内只做
        推进+_process+_persist+推送；每次落锁前重查 phase，abandon/终局后
        即停并丢弃在途决策，不双退。返回 (结算台词事件, 是否进过她的回合)。
        """
        comment = None
        ran = False
        while True:
            async with self._lock:
                engine = self._engine
                if engine is None or not engine.dealer_should_act():
                    break
                if not ran:
                    ran = True
                    await self._push_state()
            # 锁外节奏 + 锁外 LLM：abandon 在此窗口秒获锁优先执行
            await asyncio.sleep(0.5)
            decision, say = await self._dealer_decision()
            async with self._lock:
                engine = self._engine
                # phase 变即停：abandon 已清盘 / 对局已终态 → 丢弃本次决策
                if engine is None or not engine.dealer_should_act():
                    break
                fallback_used = False
                if decision is None or not engine.is_dealer_decision_legal(decision):
                    decision = engine.dealer_fallback_decision()
                    fallback_used = True
                    logger.info("Dealer decision -> rules fallback (%s)", decision)

                async def _advance(_engine=engine, _decision=decision,
                                   _say=say, _fallback=fallback_used):
                    effects = _engine.apply_dealer_decision(_decision)
                    if _fallback:
                        for e in effects:
                            if e.get("kind") == "round":
                                e["fallback"] = 1
                    # say 必须在 _process 成功后才 spawn：_process 中段抛会触发
                    # _guarded_advance 回滚引擎+钱包，已 spawn 的台词无法撤回，
                    # 回滚后会留下与牌面无关的幽灵台词。
                    result = await self._process(effects)
                    self._spawn_say(_say)   # 决策随口话直推（B2；None=沉默）
                    return result

                comment = await self._guarded_advance(_advance) or comment
                await self._persist()
                await self._push_state()
        return comment, ran

    async def abandon(self) -> dict:
        async with self._lock:
            engine = self._require()
            effects = engine.abandon()
            await self._process(effects)
            await self._persist()
            self._engine = None
            await self._push_state()
            self._spawn_comment(
                next((e["event"] for e in effects if e["kind"] == "comment"), None))
            return self.state_payload()

    # 连续对局聚合窗：距上一局超过它算新的一段（用户定案 2026-09-05）
    CHAIN_WINDOW_MIN = 45
    _CHAIN_WIN = {"win", "player_blackjack", "dealer_bust"}
    _CHAIN_LOSE = {"lose", "player_bust", "dealer_blackjack"}

    async def _upsert_chain_memory(self, importance: float) -> None:
        """连续对局聚合成一条记忆（用户定案 2026-09-05）：哪段时间、玩了几局、
        几胜几负、押注、净输赢。统计从窗口内 game_end 事件现算（单局退化为
        一句局结果），已有 chain 记忆则原位更新，不逐局刷记忆。"""
        import json as _json
        from datetime import datetime, timezone

        def _local_hm(utc_str: str) -> str:
            try:
                dt = datetime.strptime(str(utc_str)[:19], "%Y-%m-%d %H:%M:%S")
                return dt.replace(tzinfo=timezone.utc).astimezone().strftime("%H:%M")
            except (ValueError, TypeError):
                return "??:??"

        def _do(conn):
            rows = conn.execute(
                "SELECT payload, created_at FROM events WHERE type='game_end' "
                "AND created_at >= datetime('now', ?) ORDER BY id",
                (f'-{self.CHAIN_WINDOW_MIN} minutes',)).fetchall()
            games, wins, losses, pushes, net, bets, times = [], 0, 0, 0, 0, [], []
            for r in rows:
                try:
                    pl = _json.loads(r["payload"])
                except (ValueError, TypeError):
                    continue
                out = str(pl.get("outcome", ""))
                if out in self._CHAIN_WIN:
                    wins += 1
                elif out in self._CHAIN_LOSE:
                    losses += 1
                else:
                    pushes += 1
                g = str(pl.get("game", ""))
                # 桌名单源 rivalry.GAME_NAMES（五桌中文齐全，rivalry.py）；
                # get 兜底落原键名：未知桌名宁真勿空，绝不编中文名。
                games.append(rivalry.GAME_NAMES.get(g, g))
                net += int(pl.get("delta", 0) or 0)
                bets.append(int(pl.get("bet", 0) or 0))
                times.append(_local_hm(r["created_at"]))
            if not rows:
                # 窗口里查不到事件（异常兜底）：退回单局原始记忆
                conn.execute(
                    "INSERT INTO memories (session_id, content, importance, decay, search_text) "
                    "VALUES (?, ?, ?, 1.0, ?)", (self.store.session_id,
                                              "玩了一局游戏。", importance,
                                              index_text("玩了一局游戏。", "")))
                return
            uniq = "、".join(dict.fromkeys(g for g in games if g)) or "游戏"
            push_txt = f" {pushes} 平" if pushes else ""
            if len(rows) == 1:
                content = (f"刚才 {times[0]} 和用户玩了一局{uniq}："
                           f"你 {wins} 胜 {losses} 负{push_txt}，押注 {bets[0]}，"
                           f"净{'赢' if net >= 0 else '输'} {abs(net)} 金币。")
            else:
                content = (f"刚才那段时间（{times[0]}~{times[-1]}）和用户连玩了 "
                           f"{len(rows)} 局{uniq}：你 {wins} 胜 {losses} 负{push_txt}，"
                           f"押注 {min(bets)}~{max(bets)} 共 {sum(bets)}，"
                           f"净{'赢' if net >= 0 else '输'} {abs(net)} 金币。")
            imp = min(5.0, round(importance + (0.2 * (len(rows) - 1)), 2))
            prev = conn.execute(
                "SELECT id FROM memories WHERE kind='game_chain' AND is_deleted=0 "
                "AND updated_at >= datetime('now', ?) ORDER BY updated_at DESC LIMIT 1",
                (f'-{self.CHAIN_WINDOW_MIN} minutes',)).fetchone()
            if prev:
                conn.execute(
                    "UPDATE memories SET content=?, importance=?, search_text=?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (content, imp, index_text(content, ""), prev["id"]))
            else:
                conn.execute(
                    "INSERT INTO memories (session_id, kind, content, importance, decay, search_text) "
                    "VALUES (?, 'game_chain', ?, ?, 1.0, ?)",
                    (self.store.session_id, content, imp, index_text(content, "")))

        await self.writer.execute_async(_do)

    async def setup(self, params: dict) -> dict:
        """下注阶段的开局选项（对手/难度等，引擎自定义）。"""
        async with self._lock:
            if self._engine and self._engine.phase == "betting" and hasattr(self._engine, "setup"):
                self._engine.setup(params or {})
            return self.state_payload()

    def close_if_idle(self):
        if self._engine and not self._engine.is_active:
            self._engine = None

    # ------------------------------------------------------------------
    # 效果清单落地：规则引擎与持久化的唯一边界。返回台词事件名（可空）。
    # ------------------------------------------------------------------
    async def _process(self, effects: list[dict]) -> str | None:
        comment_event = None
        for e in effects:
            kind = e["kind"]
            if kind == "round":
                await self._write_round(e)
            elif kind == "tx":
                await self.economy.apply_async(e["amount"], e["type"], e["description"], self._db_id)
            elif kind == "settle":
                # 彩头派彩与本金结算同一事务同一守卫（2026-09-10 游戏批）：
                # 赢家通吃 / 平局各退 / 她赢全归她——绝不出现"本金结了彩头没派"
                s = self._her_stake or 0
                oc = rivalry.classify_outcome(e["outcome"])
                extra_tx, her_delta = [], 0
                if s > 0:
                    if oc == "win":
                        extra_tx = [("game_sidepot", 2 * s, "彩头获胜通吃（本金+她的彩头）")]
                    elif oc == "lose":
                        her_delta = 2 * s
                    else:
                        # push / 未识别结果：按平局各退兜底——绝不静默判她赢通吃
                        extra_tx = [("game_sidepot", s, "彩头平局退还")]
                        her_delta = s
                # 一场游戏=一个事件：终局 payload 携带整局回合/台词压缩摘要
                event_payload = dict(e["event_payload"], rounds=self._rounds_digest(),
                                     her_stake=s or None)
                result = await self.economy.settle_async(
                    event_type="game_end", event_payload=event_payload,
                    summary=e["summary"], amount=e["payout"], tx_type=e["tx_type"],
                    game_session_id=self._db_id,
                    extra_tx=extra_tx or None, her_delta=her_delta,
                    # 重放守卫（主防线）：对局已终态则拒绝二次入账
                    guard_sql=(
                        "SELECT id FROM game_sessions WHERE id=? AND "
                        "status IN ('settled','abandoned')", (self._db_id,)),
                    finish_session_sql=(
                        "UPDATE game_sessions SET status='settled', outcome=?, "
                        "ended_at=CURRENT_TIMESTAMP WHERE id=?",
                        (e["outcome"], self._db_id)))
                if result is not None:  # None=重放已被守卫拦截，不重复副作用
                    await self.store.insert_system_message_async(e["system"], game_session_id=self._db_id)
                    self._pending_system.append(e["system"])
                    if s > 0:
                        purse = await self.economy.her_purse_async()
                        side_msg = {
                            "win": f"彩头结算：你通吃 {2 * s} 金币（她的钱包剩 {purse}）",
                            "push": f"彩头平局，各退 {s} 金币（她的钱包 {purse}）",
                        }.get(oc, f"彩头结算：她拿走 {2 * s} 金币，钱包涨到 {purse}")
                        await self.store.insert_system_message_async(side_msg, game_session_id=self._db_id)
                        self._pending_system.append(side_msg)
                        self._her_stake = 0
                    await self._upsert_chain_memory(e["memory"]["importance"])
                    from app import tasks
                    tasks.spawn(self._write_settle_event(e), "game_settle_event")
                    # G3 情绪漂移（批5）：游戏结果→五维缓慢漂移，纯规则零 LLM
                    # 后台落库（铁律 3）；幂等由本守卫分层负责（重放不二次漂移）。
                    if self.emotion is not None:
                        tasks.spawn(asyncio.to_thread(
                            self.emotion.apply_event, "game_result", outcome=oc),
                            "emotion_drift_game")
                    if self.moments is not None:
                        tasks.spawn(self.moments.on_settle(e.get("summary", "")),
                                    "moment_settle")
                    if self.aftercare is not None:
                        tasks.spawn(self.aftercare.on_settle(e, self._engine.game_type),
                                    "aftercare_recap")
                        tasks.spawn(self.aftercare.maybe_treat(
                            her_won=(oc == "lose"), stake=s), "aftercare_treat")
                    # P2：台词事件只在真实结算时产出，重放（result is None）
                    # 被守卫拦截时不发台词，避免重放凭空再说一句结算语。
                    comment_event = e["comment"]["event"]
            elif kind == "refund":
                side = self._her_stake or 0
                result = await self.economy.refund_async(
                    summary=e["summary"], amount=e["amount"],
                    game_session_id=self._db_id, event_payload=e["event_payload"],
                    extra_tx=([("game_sidepot", side, "放弃对局退还彩头")]
                              if side else None),
                    her_delta=side,
                    # 终态与退款同事务，杜绝"钱退了局还在"的二次退款窗（QA B3b）
                    guard_sql=(
                        "SELECT id FROM game_sessions WHERE id=? AND "
                        "status IN ('settled','abandoned')", (self._db_id,)),
                    finish_session_sql=(
                        "UPDATE game_sessions SET status='abandoned', "
                        "ended_at=CURRENT_TIMESTAMP WHERE id=?", (self._db_id,)))
                if result is not None:
                    if side > 0:
                        side_msg = f"对局放弃：彩头各退 {side} 金币"
                        await self.store.insert_system_message_async(side_msg, game_session_id=self._db_id)
                        self._pending_system.append(side_msg)
                        self._her_stake = 0
                    if e.get("system"):
                        await self.store.insert_system_message_async(e["system"], game_session_id=self._db_id)
                        self._pending_system.append(e["system"])
            elif kind == "system":
                await self.store.insert_system_message_async(e["text"], game_session_id=self._db_id,
                                                 game_round_id=self._last_round_id)
                self._pending_system.append(e["text"])
            elif kind == "memory":
                await self.store.insert_fact_async(e["content"], e["importance"])
            elif kind == "comment":
                comment_event = e["event"]
        return comment_event

    async def _write_settle_event(self, e: dict):
        """对局结束当场写一条摘要事件（2026-09-09 定案：游戏只以事件形式进提示词）。

        杂务小模型润色成一句第三人称记录，失败用结算 summary 兜底；静默，绝不影响对局。
        落 events 表 type='event_summary'（payload.kind='game'），过往摘要层自然取到。
        批A（2026-10-01）：结局确定性映射情绪标签（零 LLM）随行写入 events.emotion
        （用户赢→开心 / 输→伤心 / 平局·放弃·未知→平静，_settle_emotion）。
        """
        try:
            base = str(e.get("summary") or "").strip()
            model = self._memory_model_getter() if self._memory_model_getter else None
            if model is not None and base:
                prompt = [
                    {"role": "system",
                     "content": "你是对局记录员。把这场游戏结果改写成一句客观的第三人称记录"
                                "（谁玩了什么游戏、结果如何、输赢多少），只输出这一句，"
                                "不要形容词堆砌，不要台词。"},
                    {"role": "user", "content": base[:200]},
                ]
                try:
                    text = (await asyncio.wait_for(model.complete(prompt, purpose="对局记录"), 8.0)).strip()
                    if text:
                        base = text[:300]
                except Exception:  # noqa: BLE001  润色失败用原始 summary
                    pass
            if not base:
                return
            emotion = _settle_emotion(str(e.get("outcome") or ""))

            def _do(conn: sqlite3.Connection):
                conn.execute(
                    "INSERT INTO events (session_id, type, importance, payload, source_table, emotion) "
                    "VALUES ((SELECT id FROM sessions WHERE is_active=1), "
                    "'event_summary', 2, ?, 'game_sessions', ?)",
                    (json.dumps({"summary": base, "kind": "game"}, ensure_ascii=False),
                     emotion))
            await self.writer.execute_async(_do)
            logger.info("Game settle event written: %s", base[:60])
        except Exception as exc:  # noqa: BLE001  摘要失败绝不影响对局
            logger.warning("Game settle event failed: %s", exc)

    # ------------------------------------------------------------------
    # 牌桌对话滚动摘要（2026-09-09 定案：本地数 token，攒够阈值压成事件）。
    # 触发点：退出游戏视图(game_exit) / 主聊天每轮 / game_start（隐含离开上一局视图）。
    # 未结束对局的长局对骂从此也能被她记住；已结算对局另有 _write_settle_event。
    # ------------------------------------------------------------------
    _CHAT_WM_KEY = "game_chat.summary.watermark"

    def _chat_watermark(self) -> int:
        row = self.reader.query_one("SELECT value FROM settings WHERE key=?",
                                    (self._CHAT_WM_KEY,))
        try:
            return int(json.loads(row["value"])["last_id"]) if row else 0
        except (ValueError, TypeError, KeyError):
            return 0

    async def _set_chat_watermark(self, last_id: int):
        value = json.dumps({"last_id": last_id})

        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (self._CHAT_WM_KEY, value))
        await self.writer.execute_async(_do)

    async def maybe_summarize_game_chat(self):
        """牌桌对话 token 阈值摘要：够数→杂务小模型压成 event_summary(kind=game_chat)。

        零出网判定（token_counter 本地计数）；无模型可用时静默跳过（同事件总结器口径）。
        任何失败只记日志，绝不影响对局与聊天。
        在途互斥：主聊天每轮/开局/退场三个触发点并发 spawn，一次 LLM 最长 25s，
        不加锁会读同一水位重复出摘要——她"记两遍"+token 双花。
        """
        if self._chat_summary_busy:
            return
        self._chat_summary_busy = True
        try:
            await self._maybe_summarize_game_chat_locked()
        finally:
            self._chat_summary_busy = False

    _chat_summary_busy = False

    async def _maybe_summarize_game_chat_locked(self):
        try:
            last = self._chat_watermark()
            rows = self.reader.query(
                "SELECT id, role, content FROM messages "
                "WHERE game_session_id IS NOT NULL AND is_deleted=0 "
                "AND id>? AND role IN ('user','assistant') ORDER BY id ASC", (last,))
            if not rows:
                return
            counter = _TOKEN_COUNTER
            total = sum(counter.count(r["content"] or "") for r in rows)
            threshold = int(self.cfg.get("game.chat_summary_tokens", 600))
            if total < threshold:
                return
            window = rows[:120]
            transcript = "\n".join(
                f"{'用户' if r['role'] == 'user' else '她'}：{(r['content'] or '')[:80]}"
                for r in window)
            model = None
            if self._memory_model_getter:
                model = self._memory_model_getter()
            if model is None and self.model_getter:
                model = self.model_getter()
            if model is None:
                return
            prompt = [
                {"role": "system",
                 "content": "你是对话总结器。这是你们在游戏牌桌上的对话，压缩成 2~4 句"
                            "客观摘要（第三人称，写玩了什么、当时聊了什么、有什么值得"
                            "日后想起的事），只输出摘要本身。"},
                {"role": "user", "content": transcript},
            ]
            summary = (await asyncio.wait_for(model.complete(prompt, purpose="对局总结"), 25.0)).strip()[:500]
            if not summary:
                return

            def _do(conn: sqlite3.Connection):
                conn.execute(
                    "INSERT INTO events (session_id, type, importance, payload, "
                    "source_table, source_ids) "
                    "VALUES ((SELECT id FROM sessions WHERE is_active=1), "
                    "'event_summary', 2, ?, 'messages', ?)",
                    (json.dumps({"summary": summary, "kind": "game_chat",
                                 "tokens": total, "count": len(window)},
                                ensure_ascii=False),
                     json.dumps([window[0]["id"], window[-1]["id"]])))
            await self.writer.execute_async(_do)
            await self._set_chat_watermark(window[-1]["id"])
            logger.info("Game chat summary written: %d msgs ~%d tokens (watermark→%d)",
                        len(window), total, window[-1]["id"])
        except Exception as exc:  # noqa: BLE001  摘要失败绝不影响对局与聊天
            logger.warning("Game chat summary failed: %s", exc)

    async def _write_round(self, e: dict) -> int:
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT OR IGNORE INTO game_rounds (game_session_id, round_seq, actor, "
                "action, params, result, fallback) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self._db_id, e["seq"], e["actor"], e["action"],
                 json.dumps(e["params"], ensure_ascii=False) if e.get("params") else None,
                 json.dumps(e["result"], ensure_ascii=False) if e.get("result") else None,
                 1 if e.get("fallback") else 0))
            if cur.rowcount == 0:
                # IGNORE（重放场景）：lastrowid 是写连接上一条成功插入的陈旧 rowid，
                # 回查真实行，避免台词挂错回合
                row = conn.execute(
                    "SELECT id FROM game_rounds WHERE game_session_id=? AND round_seq=?",
                    (self._db_id, e["seq"])).fetchone()
                return row["id"] if row else cur.lastrowid
            return cur.lastrowid
        self._last_round_id = await self.writer.execute_async(_do)
        return self._last_round_id

    def _rounds_digest(self, cap: int = 20) -> list:
        """整局总结素材：每回合谁做了什么+她说了什么（详细层→总结层压缩）。"""
        rows = self.reader.query(
            "SELECT g.round_seq seq, g.actor actor, g.action action, m.content say "
            "FROM game_rounds g LEFT JOIN messages m "
            "ON m.game_round_id = g.id AND m.role = 'assistant' "
            "WHERE g.game_session_id=? ORDER BY g.round_seq", (self._db_id,))
        out = []
        for r in rows[:cap]:
            item = {"seq": r["seq"], "who": r["actor"], "act": r["action"]}
            if r.get("say"):
                item["say"] = r["say"][:50]
            out.append(item)
        return out

    async def _persist(self):
        """引擎快照落库（崩溃恢复依据）。status 与钱同事务由 economy 维护，
        这里同步一份数值列，保证二者一致。终态行不再更新——防止守卫回滚后
        把已结算的局写回进行中（击穿结算幂等主防线）。

        P0-4：改 async + execute_async，写操作挂起等 Future，不再在事件循环
        线程上同步阻塞 writer.execute（同文件 :217/:788/:882 既有范式）。
        只动落库时序，to_snapshot()/payload 字段不变。"""
        engine = self._engine
        snap = json.dumps(engine.to_snapshot(), ensure_ascii=False)
        await self.writer.execute_async(lambda c: c.execute(
            "UPDATE game_sessions SET status=?, bet=?, snapshot=? "
            "WHERE id=? AND status NOT IN ('settled','abandoned')",
            (engine.phase, engine.db_bet, snap, self._db_id)))

    def _require(self, phase=None):
        if self._engine is None:
            raise GameError("no_game", "还没有开局哦")
        if phase and self._engine.phase != phase:
            raise GameError("invalid_state", "现在不是可以这么做的时机")
        return self._engine

    # ------------------------------------------------------------------
    # 推送（main 注入 send 回调；未绑定时为空实现，服务可独立测试）
    # ------------------------------------------------------------------
    def bind_senders(self, push_state, push_comment, push_say=None):
        self._push_state_fn = push_state      # async () -> None
        self._push_comment_fn = push_comment  # async (event, db_id, round_id) -> None
        # B2（2026-10-04）：决策随口话直推通道，可缺省——旧两参装配照常工作，
        # say 通道缺席时 _spawn_say 静默跳过（绝不回落事件名通道重蹈二次 LLM）。
        self._push_say_fn = push_say          # async (text, db_id, round_id) -> None

    async def _push_state(self):
        fn = getattr(self, "_push_state_fn", None)
        if fn:
            await fn()

    def _spawn_bg_comment(self, coro, label: str):
        """台词后台任务统一入册（fire-and-forget，持强引用防 GC + 失败告警）。"""
        task = asyncio.create_task(coro)

        def _done(t: asyncio.Task):
            self._comment_tasks.discard(t)
            if not t.cancelled() and t.exception():
                logger.warning("Game comment task failed (%s): %s", label, t.exception())

        self._comment_tasks.add(task)
        task.add_done_callback(_done)

    def _spawn_comment(self, event: str | None):
        """台词事件后台任务（fire-and-forget）。

        实测 LLM 单次可达 20s+：内联 await 会把庄家节奏/结算后的操作全部
        顶住（用户体感"卡死"）。台词一律后台生成，绝不阻塞动作路径；
        db_id/round_id 在创建时刻捕获，迟到台词不会挂错局。
        """
        if not event:
            return
        fn = getattr(self, "_push_comment_fn", None)
        if fn is None:
            return
        db_id, round_id = self._db_id, self._last_round_id
        self._spawn_bg_comment(fn(event, db_id, round_id), event)

    def _spawn_say(self, say: str | None):
        """决策随口话直推（B2 2026-10-04）：不经事件名查询、零二次 LLM。

        决策协议的 comment 是自由文本台词（G 详设 §2.4「决策+随口一句一次调用」/
        G2 §6.1「comment 是自由文本，不走阶梯」），原文即台词。绝不当台词事件名传
        _spawn_comment——get_comment 会拿文本查 _EVENT_DESC、查不到就把它当
        「刚刚发生的事件描述」再调一次 LLM（commentary.get_comment），失败还必落
        deal 池：随口话从未上屏 + 庄家回合双倍 LLM 的根因。say 为空=她沉默零推送；
        say 通道未绑定（旧两参装配/独立测试）静默跳过。db_id/round_id 创建时刻捕获，
        同 _spawn_comment 口径。
        """
        if not say:
            return
        fn = getattr(self, "_push_say_fn", None)
        if fn is None:
            return
        db_id, round_id = self._db_id, self._last_round_id
        self._spawn_bg_comment(fn(say, db_id, round_id), "decide_say")

    def drain_system_msgs(self) -> list:
        out, self._pending_system = self._pending_system, []
        return out
