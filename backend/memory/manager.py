"""记忆系统最小闭环：提取 → 检索(排序融合) → 注入 → 衰减/命中回升。

对齐 M 详设与需求 03：
- 全部写库走单写队列；检索走只读。
- 提取：rule（零依赖默认）| llm（配置 memory 模型时用 JSON 抽取）。
- 检索：语义(embedding.similarity) 与 存量(importance*decay) 按 alpha/beta 融合排序。
- 衰减：未命中按 step 递减，命中 += hit_bonus，均不低于 floor。
- curator 非阻塞（批3 2026-10-01）：build_context 默认不内联等 curator 精选——
  精选段用上一轮结果（进程内单槽缓存 _curator_cache，记来源 query）或规则检索
  兜底，本轮精选经 tasks.spawn 后台跑、写缓存供下一轮（记忆迟到一轮，用户批准）；
  memory.curator.blocking=True 恢复旧阻塞行为。同一 query 的向量编码只算一次
  向下传（qvec 参数），检索链路不再对同一消息编两次。
- 自我记忆（批B 2026-10-01）：sediment_self_daily 每日沉淀——昨日素材（summaries
  总结 + 昨日日记 + 总印象行）→ 杂务模型产出 1~daily_max 条第一人称短句落
  kind='self'（复用 memories.kind，不动表结构）；失败/超时静默、成功才写当日标记
  （B3 口径，下周期自动重试）。self_injection 直读最新 inject_max 条独立注入小节
  （不经 curator、不进候选池，prompt_builder 经装配层 getter 拉取）；decay_stale
  豁免 kind='self'（自我记忆靠 recency 直读，不按未命中衰减）。
"""
import asyncio
import json
import logging
import re
import sqlite3
from app import tasks
from core.llm_json import parse_json_block
from .fts_text import index_text


def _normalize_facts(items) -> list[tuple[str, int]]:
    """抽取结果归一为 (content, intimate)：兼容旧式纯字符串数组（intimate=0）。"""
    out = []
    for x in items or []:
        if isinstance(x, dict):
            c = str(x.get("content") or "").strip()
            if c:
                out.append((c, 1 if x.get("intimate") else 0))
        elif isinstance(x, str):
            c = x.strip()
            if c:
                out.append((c, 0))
    return out


# ---- 关键词分词（需求 03:25：写入时自动生成，不依赖 AI）----
# jieba 缺失时回退规则分词（与 KeywordEmbedding 同思路：中文二元组 + 英文词）
try:
    import jieba as _jieba
    _jieba.setLogLevel(60)  # 关掉首次加载的 build 前缀日志
except ImportError:  # noqa: BLE001
    _jieba = None

_STOPWORDS = {"这个", "那个", "什么", "没有", "就是", "我们", "你们", "他们",
              "自己", "一个", "一些", "知道", "觉得", "还是", "已经", "可以",
              "因为", "但是", "所以", "如果", "时候", "现在", "一下"}


def extract_keywords(content: str, limit: int = 6) -> str:
    """记忆关键词：jieba 分词去停用词取前 limit 个，逗号分隔存储。"""
    text = (content or "").strip()
    if not text:
        return ""
    if _jieba is not None:
        words = _jieba.cut(text)
    else:
        words = (m.group(0) for m in re.finditer(r"[A-Za-z]{2,}|[\u4e00-\u9fff]+", text))
        words = (w for w in words)
    seen: set[str] = set()
    out: list[str] = []
    for w in words:
        w = w.strip()
        if len(w) < 2 or w in _STOPWORDS or w in seen:
            continue
        # 纯中文长串（fallback 路径）切不成词就丢给二元组
        if _jieba is None and re.fullmatch(r"[\u4e00-\u9fff]{3,}", w):
            for i in range(len(w) - 1):
                bg = w[i:i + 2]
                if bg not in seen:
                    seen.add(bg)
                    out.append(bg)
                    if len(out) >= limit:
                        break
            continue
        seen.add(w)
        out.append(w)
        if len(out) >= limit:
            break
    return ",".join(out)

from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

# 摘要情绪色彩 → 中文（与 summarizer 的 mood 词表一致）
_MOOD_CN = {"happy": "开心", "warm": "温馨", "tense": "紧绷", "angry": "生气",
            "sad": "低落", "mixed": "五味杂陈", "neutral": "平淡"}


def relative_time_label(ts) -> str:
    """DB 时间戳（UTC，双时钟约定）→ 相对时间标签，注入提示词防时间幻觉
    （用户定案 2026-09-05：时间感由程序计算，她只认标签不自己猜）。
    刚才(<2h)/今天/昨天/前天/N天前/N周前/更早；解析失败返回 ''（不标注）。"""
    if not ts:
        return ""
    try:
        s = str(ts).replace("T", " ").replace("Z", "").strip()[:19]
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        local = dt.astimezone()
        now = datetime.now().astimezone()
        hours = (now - local).total_seconds() / 3600
        if hours < 0:
            return ""                      # 时钟偏差/未来时间：不标
        if hours < 2:
            return f"刚才 {local.strftime('%H:%M')}"
        days = (now.date() - local.date()).days
        if days <= 0:
            return f"今天 {local.strftime('%H:%M')}"
        if days == 1:
            return "昨天"
        if days == 2:
            return "前天"
        if days <= 7:
            return f"{days}天前"
        if days <= 30:
            return f"{max(1, days // 7)}周前"
        return f"更早（{local.strftime('%Y-%m-%d')}）"
    except (ValueError, TypeError):
        return ""


def _label_line(m: dict, key: str = "content") -> str:
    """注入行统一格式：- [时间标签] 内容；无标签退回裸内容（兼容坏数据）。"""
    label = relative_time_label(m.get("created_at") or m.get("updated_at"))
    return f"- [{label}] {m[key]}" if label else f"- {m[key]}"


class MemoryManager:
    def __init__(self, config, writer, reader, chat_model_provider,
                 embedding_model, store=None, curator_model_getter=None):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.chat = chat_model_provider          # 可给完整/JSON，None 则仅 rule
        self.embed = embedding_model
        self.store = store                       # store.Store：插入统一走数据访问层
        self.curator_model_getter = curator_model_getter  # curator/摘要的模型（未配小模型则回退聊天模型）
        self.session_id = None
        self._relationship = None  # bind_relationship 注入（亲密度分级注入用）
        # curator 非阻塞单槽缓存（批3）：{"query": 产生它的用户消息, "picked": curate 结果}；
        # 仅进程内、不落盘——重启即空，首轮自然走规则检索兜底
        self._curator_cache = None
        # M-A：FTS5 可用性探测结果（None=未探测；True/False 缓存）
        self._fts_available = None

    def bind_relationship(self, relationship) -> None:
        """装配层注入 RelationshipManager：retrieve 据此做亲密度分级门控。"""
        self._relationship = relationship

    def _intimacy_level(self) -> int:
        """当前亲密度等级（1~4）；关系模块缺席/异常时 fail-closed 收紧为 L1。"""
        try:
            return int(self._relationship.level()) if self._relationship else 1
        except Exception:  # noqa: BLE001
            return 1

    # ---------- 提取 ----------
    async def extract(self, user_msg: str, reply: str, session_id: int):
        mode = self.cfg.get("memory.extract.mode", "rule")
        max_per_chat = int(self.cfg.get("memory.extract.max_per_chat", 3))
        # 批量模式（2026-09-10 定案）：LLM 深抽攒到开机/每日一次，逐条只跑零 token 规则。
        # 规则抽取是两条路共用的兜底初始值——llm+batch 组合也要先赋值，否则
        # 下面 for 直接 UnboundLocalError，逐条事实与待办提取整链静默死亡
        use_llm = mode == "llm" and not bool(self.cfg.get("memory.extract.batch", True))
        facts = [(c, 0) for c in self._extract_rule(user_msg, reply)]
        if use_llm and self.chat is not None:
            try:
                # 超时 8s（重构方案 0.8）：模型挂起不得阻塞聊天主路径
                facts = await asyncio.wait_for(self._extract_llm(user_msg, reply), 8.0)
            except asyncio.TimeoutError:
                logger.warning("LLM extract timeout (8s), fallback rule")
                facts = [(c, 0) for c in self._extract_rule(user_msg, reply)]
        for content, intimate in facts[:max_per_chat]:
            score = self._importance(content)
            mem_id = self._insert(content, score, session_id, intimate=intimate)
            # 真向量 provider：写后补嵌（线程池跑阻塞 HTTP，不卡事件循环）。
            # 必须 tasks.spawn 持强引用：裸 ensure_future 的任务可能被 GC 静默吞掉
            if mem_id and self._has_real_vectors():
                tasks.spawn(self._embed_store(mem_id, content))
            # M-B：后台取代判定（不阻塞聊天主链；失败静默）
            if mem_id:
                tasks.spawn(self._after_insert_supersede(mem_id, content),
                            "memory_supersede")
        # 待办独立提取（规则，两种模式都跑）：kind='todo' + due_at，
        # 主动循环据此提醒（04 章 / A 详设 §2.2 数据源）
        for todo in self._extract_todos(user_msg):
            self._insert_todo(todo)


    # ---------- 批量深抽（2026-09-10 定案：开机 + 每日一次，替代逐条 LLM 抽取） ----------

    _WATERMARK_KEY = "memory.extract.watermark"
    _LAST_BATCH_KEY = "memory.extract.last_batch"

    def _kv_get(self, key: str) -> str:
        try:
            r = self.reader.query("SELECT value FROM settings WHERE key=?", (key,))
            return str(r[0]["value"]) if r else ""
        except Exception:  # noqa: BLE001
            return ""

    def _kv_set(self, key: str, value: str):
        self.writer.execute(lambda c: c.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)))

    def _pending_messages(self, limit: int = 60) -> tuple[list[dict], int]:
        wm = int(self._kv_get(self._WATERMARK_KEY) or 0)
        rows = self.reader.query(
            "SELECT id, role, content, session_id FROM messages "
            "WHERE id > ? AND game_session_id IS NULL AND role IN ('user','assistant') "
            "ORDER BY id ASC LIMIT ?", (wm, limit))
        return [dict(r) for r in rows], (rows[-1]["id"] if rows else wm)

    async def batch_extract(self) -> int:
        """LLM 扫描上次水位以来的主聊天记录，产出长期记忆。返回新增条数。

        提取失败（超时/LLM 异常）上抛，由调用方各自兜底；失败路径不推水位
        （B3：每日循环据此不写当日标记，失败当天半小时粒度自动重试）。
        开机清账 + 每日循环 + 设置面板手动按钮三个触发点可能并发重入：
        在途互斥直接跳过，否则同一批消息抽两遍、记忆重复落库双花 token。"""
        if self.chat is None:
            return 0
        if self._batch_inflight:
            return 0
        self._batch_inflight = True
        try:
            return await self._batch_extract_locked()
        finally:
            self._batch_inflight = False

    _batch_inflight = False

    async def _batch_extract_locked(self):
        rows, last_id = self._pending_messages()
        if not rows:
            return 0
        transcript = chr(10).join(
            f"{'用户' if r['role'] == 'user' else '她'}：{(r['content'] or '')[:200]}"
            for r in rows)[-4000:]
        prompt = [
            {"role": "system", "content":
                "你从聊天记录里抽取值得长期记住的事实（用户的喜好/身份/约定/承诺/重要事件）。"
                '只输出 JSON 对象 {"facts": [...]}：每条形如 {"content":"一句第三人称事实","intimate":布尔}，'
                "intimate=true 表示涉及两人关系私密内容（心动/暧昧/亲密约定/用户不愿旁人知道的隐私）；"
                '没有值得记的输出 {"facts": []}。最多 10 条。\n'
                "取舍口径（宁缺毋滥）：\n"
                "1. 记\"用户\"透露的持久事实——身份、偏好、习惯、重要经历，以及两人之间的约定承诺。\n"
                "2. 她自己的台词、口头禅、游戏桌上的话不算事实，这里不收"
                "（对局战报另有 game_chain 通道）。\n"
                "3. 用户原话改写成一句第三人称事实（\"用户喜欢X\"），不照搬引用。\n"
                "4. 单次寒暄、问候、纯情绪抒发、瞬时状态（\"最近很忙\"\"几天没冒泡\"）略过。"},
            {"role": "user", "content": transcript},
        ]
        facts = []
        try:
            raw = await asyncio.wait_for(
                self.chat.complete(prompt, purpose="记忆提取"), 30)
            data = parse_json_block(raw)
            if isinstance(data, dict):
                facts = _normalize_facts(data.get("facts"))[:10]
        except Exception as e:  # noqa: BLE001
            # 失败上抛让调用方感知（B3）：每日循环据此不写当日标记、半小时后自动重试；
            # 开机（batch_extract_loop 开头）/手动按钮（content.py h_run_memory_extract）
            # 两个触发点各自 try-except 兜住，不会炸到无人接。水位未推，重试重扫同一批。
            logger.warning("batch extract failed: %s", e)
            raise
        for content, intimate in facts:
            mem_id = self._insert(content, self._importance(content),
                                  rows[-1].get("session_id"), intimate=intimate)
            if mem_id and self._has_real_vectors():
                tasks.spawn(self._embed_store(mem_id, content))
            if mem_id:
                tasks.spawn(self._after_insert_supersede(mem_id, content),
                            "memory_supersede")
        self._kv_set(self._WATERMARK_KEY, str(last_id))
        if facts:
            logger.info("batch extract: +%d memories (watermark→%d)", len(facts), last_id)
        return len(facts)

    async def batch_extract_loop(self):
        """每日定时批量（默认 4 点后首查，半小时粒度轮询），启动即先清一轮积压。"""
        try:
            await self.batch_extract()
        except Exception as e:  # noqa: BLE001
            logger.warning("startup batch extract failed: %s", e)
        while True:
            try:
                if bool(self.cfg.get("memory.extract.batch", True)):
                    hour = int(self.cfg.get("memory.extract.batch_hour", 4))
                    today = datetime.now().strftime("%Y-%m-%d")
                    if datetime.now().hour >= hour and self._kv_get(self._LAST_BATCH_KEY) != today:
                        # B3：当日标记在提取成功后才写——失败(超时/LLM 挂)上抛走不到写标记，
                        # 半小时后下一轮轮询自动重试（修前先写标记，失败当天不再重试）
                        await self.batch_extract()
                        self._kv_set(self._LAST_BATCH_KEY, today)
            except Exception as e:  # noqa: BLE001
                logger.warning("daily batch extract failed: %s", e)
            await asyncio.sleep(1800)

    def _extract_todos(self, user_msg: str) -> list[tuple[str, str]]:
        """抓"提醒我/别让我忘"类待办，返回 [(内容, due_at ISO)]。最多 1 条/句。"""
        from proactive.rules import parse_due
        out = []
        for m in re.finditer(r"(提醒我|记得提醒我|到时候叫我|别让我忘)", user_msg or ""):
            sent = _chunk_sentence(user_msg, m.start())
            if sent and 4 <= len(sent) <= 80:
                due = parse_due(sent)
                out.append((sent, due.strftime("%Y-%m-%d %H:%M:%S")))
        return list(dict.fromkeys(out))[:1]

    def _insert_todo(self, item: tuple[str, str]):
        if self.store is None:
            return
        content, due_at = item  # 停写 embedding 假向量（同 _insert，4.2/P2-8）
        self.store.insert_todo(content, due_at)

    def _extract_rule(self, user_msg: str, reply: str) -> list[str]:
        # 用代词规则抓"关于用户的陈述键"
        facts = []
        # 用户自述关键信息（'我喜欢/我讨厌/我住/我养/我是/我的'）
        for pat, label in [
            (r"我(?:喜欢|爱|想要|想|希望|讨厌|住|养|养着|是|在|家的)", "用户"),
        ]:
            for m in re.finditer(pat, user_msg):
                sent = _chunk_sentence(user_msg, m.start())
                sent = _strip_greeting(sent)
                if sent and 4 <= len(sent) <= 80:
                    facts.append(sent)
        # 她承诺/挂念用户的事（'我会记得/记住了/你要记得/别忘'）
        for m in re.finditer(r"(我会记得|记住了|我记住了|你要记得|别忘)", reply):
            sent = _chunk_sentence(reply, m.start())
            if sent and 4 <= len(sent) <= 80:
                facts.append(sent)
        return list(dict.fromkeys(facts))

    async def _extract_llm(self, user_msg: str, reply: str) -> list[tuple[str, int]]:
        prompt = [
            {"role": "system",
             "content": "你是记忆抽取器。从用户单句与你的回复中，抽取1-3条值得长期记住的事实，"
                        '只输出 JSON 对象 {"facts": [...]}：每条形如 {"content":"事实","intimate":布尔}，'
                        "intimate=true 表示涉及两人关系私密内容（心动/暧昧/亲密约定/用户不愿旁人知道的隐私）；"
                        '没提就 false。\n'
                        "取舍：用户透露的持久事实（身份/偏好/习惯/约定承诺）才记，"
                        "写成第三人称、用自己的话；她自己的台词与游戏桌词不算；"
                        "寒暄、问候、瞬时状态略过；拿不准就留空。"},
            {"role": "user", "content": f"用户：{user_msg}\n你：{reply}"},
        ]
        try:
            raw = await self.chat.complete(prompt, purpose="记忆提取")
            data = parse_json_block(raw)
            if isinstance(data, dict):
                facts = _normalize_facts(data.get("facts"))
                if facts:
                    return facts
        except Exception as e:  # noqa: BLE001
            logger.warning("LLM extract failed, fallback rule: %s", e)
        return [(c, 0) for c in self._extract_rule(user_msg, reply)]

    def _importance(self, content: str) -> float:
        # 重要性启发：长度、疑问/承诺信号、称号
        score = 2.0
        if len(content) > 40:
            score += 0.5
        if re.search(r"(规定|承诺|保证|一定|必须|生日|密码|重要)", content):
            score += 1.0
        return round(min(5.0, score), 1)

    def _insert(self, content: str, importance: float, session_id: int,
                intimate: int = 0):
        """落库一条记忆，返回行 id（embedding 由 _embed_store 写后补嵌，keyword 兜底不写假向量）。
        关键词在写入时本地分词生成（03:25，零 AI）。"""
        keywords = extract_keywords(content)
        if self.store is not None:
            # 统一数据访问层（session_id 由 store 绑定的活跃会话提供）
            return self.store.insert_fact(content, importance, intimate=intimate,
                                          keywords=keywords)

        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                """INSERT INTO memories (session_id, content, importance, decay, intimate,
                   keywords, search_text) VALUES (?, ?, ?, 1.0, ?, ?, ?)""",
                (session_id, content, importance, int(intimate), keywords,
                 index_text(content, keywords)),
            )
            return cur.lastrowid
        return self.writer.execute(_do)

    async def _embed_store(self, mem_id: int, content: str):
        """单条记忆补嵌；失败留空，由启动 backfill 兜底重试。"""
        try:
            vec = await asyncio.to_thread(self.embed.encode, (content or "")[:2000])
            payload = json.dumps(vec, ensure_ascii=False, separators=(",", ":"))

            def _do(conn: sqlite3.Connection):
                conn.execute("UPDATE memories SET embedding=? WHERE id=?", (payload, mem_id))
            await asyncio.to_thread(self.writer.execute, _do)
        except Exception as e:  # noqa: BLE001
            logger.warning("embed store failed (backfill will retry): %s", e)

    async def backfill_embeddings(self, limit: int = 500):
        """启动补嵌（2026-09-09 定案：存量一次性后台跑，无定时轮询）。仅真向量 provider 生效。"""
        if not self._has_real_vectors():
            return
        rows = self.reader.query(
            "SELECT id, content FROM memories WHERE is_deleted=0 "
            "AND embedding IS NULL ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            await self._embed_store(r["id"], r["content"])
        if rows:
            logger.info("Embedding backfill done: %d rows", len(rows))

    # ---------- M-B：记忆取代链 ----------

    async def _after_insert_supersede(self, mem_id: int, content: str):
        """新记忆落库后后台判定旧事实是否被取代；任何失败静默，绝不打断写入。"""
        try:
            old_ids = await self._resolve_supersede(content, exclude_id=mem_id)
            if old_ids:
                self._apply_supersede(mem_id, old_ids)
        except Exception as e:  # noqa: BLE001
            logger.warning("supersede post-insert failed: %s", e)

    async def _resolve_supersede(self, new_content: str,
                                 exclude_id: int | None = None) -> list[int]:
        """六步判定（文档 §2.4）：候选打分 → 空候选零 LLM 返回 [] → 杂务模型判
        「同主语 + 同属性 + 值不同」→ 解析失败/超时/无模型一律 []。

        候选 = 主题打分候选 + 近期活跃事实兜底：被更新的值不同时，FTS 隐式 AND 会把
        旧冲突行（只共享其余词）滤掉，近期池兜住这类同主题旧事实。exclude_id 排除
        新行自身，禁止自取代。"""
        if not bool(self.cfg.get("memory.supersede.enabled", True)):
            return []
        # 判定模型走 curator_model_getter（composition 挂 memory_model_getter）：
        # 显式配 models.memory.model 用杂务小模型，否则回落主聊天模型；仅当 getter
        # 缺失或主模型也不可用（None）才返回 []。调用经 base.py 预算闸，按后台
        # purpose 走子额度，不挤占聊天主链。
        getter = self.curator_model_getter
        try:
            model = getter() if getter else None
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return []
        cand_n = max(1, int(self.cfg.get("memory.supersede.candidates", 8)))
        candidates = self.candidates(new_content, limit=cand_n)
        seen = {c["id"] for c in candidates}
        recent = self.reader.query(
            "SELECT id, content FROM memories WHERE is_deleted=0 "
            "AND superseded_by IS NULL AND (kind IS NULL OR kind != 'self') "
            "ORDER BY updated_at DESC LIMIT ?", (cand_n,))
        for r in recent:
            if r["id"] not in seen and r["id"] != exclude_id:
                candidates.append(dict(r))
                seen.add(r["id"])
        if not candidates:
            return []
        cand_lines = "\n".join(f"- [{c['id']}] {c['content']}" for c in candidates)
        prompt = [
            {"role": "system", "content":
                "你在核对用户长期记忆。下面是一条新落库的用户事实，再列出候选旧记忆。"
                "只有满足「同主语 + 同属性 + 值不同」才算旧记忆已被新事实取代：\n"
                "·「用户喜欢猫」与「用户养了一只猫」不构成取代（属性/对象不同，不冲突）；\n"
                "·「用户在北京上班」与「用户在上海上班」构成取代（同主语、同属性工作地点，值不同）；\n"
                "·「用户喜欢猫」与「用户讨厌狗」不构成取代（对象不同）。\n"
                '只输出 JSON：{"superseded": [旧记忆 id 数组], "reason": "一句话依据"}；'
                '没有可取代的输出 {"superseded": []}。'},
            {"role": "user", "content":
                f"新事实：{new_content}\n候选旧记忆：\n{cand_lines}"},
        ]
        try:
            raw = await asyncio.wait_for(
                model.complete(prompt, purpose="记忆取代判定"),
                float(self.cfg.get("memory.supersede.timeout_s", 6.0)))
            data = parse_json_block(raw)
        except Exception as e:  # noqa: BLE001
            logger.warning("supersede judge failed: %s", e)
            return []
        if not isinstance(data, dict):
            return []
        superseded = data.get("superseded") or []
        max_per = max(1, int(self.cfg.get("memory.supersede.max_per_insert", 3)))
        cand_ids = {c["id"] for c in candidates}
        out: list[int] = []
        for x in superseded:
            try:
                mid = int(x)
            except (TypeError, ValueError):
                continue
            if mid != exclude_id and mid in cand_ids and mid not in out:
                out.append(mid)
            if len(out) >= max_per:
                break
        return out

    def _apply_supersede(self, new_id: int, old_ids: list[int], reason: str = ""):
        """同事务把旧记忆标记被取代并写事件；守卫 superseded_by IS NULL 防重复取代。"""
        def _do(conn: sqlite3.Connection):
            for old_id in old_ids:
                cur = conn.execute(
                    "UPDATE memories SET superseded_by=?, updated_at=CURRENT_TIMESTAMP "
                    "WHERE id=? AND superseded_by IS NULL AND is_deleted=0",
                    (new_id, old_id))
                if cur.rowcount > 0:
                    conn.execute(
                        "INSERT INTO events (session_id, type, importance, payload) "
                        "VALUES ((SELECT id FROM sessions WHERE is_active=1), "
                        "'memory_superseded', 2, ?)",
                        (json.dumps({"old_id": old_id, "new_id": new_id,
                                     "reason": reason}, ensure_ascii=False),))
        self.writer.execute(_do)

    # ---------- M-C：自然语言反馈纠错 ----------

    async def detect_correction(self, user_msg: str, reply: str) -> None:
        """聊天旁路识别用户主动否定/更正旧记忆（文档 §4.2）。

        不做 agent_tools 工具（工具环步数/整环超时不适合被动识别）；杂务模型判定，
        超时/解析失败/模型不可用一律静默返回，绝不打断聊天主链。判定为纠正时：
        插入 new_fact → 复用 M-B 取代判定把旧记忆 superseded_by 指向它 → 写
        events(type='memory_corrected')。"""
        if not bool(self.cfg.get("memory.correction.enabled", True)):
            return
        # 同 _resolve_supersede：getter 未配小模型时回落主聊天模型；主模型也不可用才静默返回
        getter = self.curator_model_getter
        try:
            model = getter() if getter else None
        except Exception:  # noqa: BLE001
            model = None
        if model is None:
            return
        prompt = [
            {"role": "system", "content":
                "用户在纠正她的记忆吗？只输出 JSON：\n"
                '{"correction": true/false, "target_hint": "被纠正的内容", '
                '"new_fact": "更正后的事实"}\n'
                "判定标准：用户明确否定/更正她之前记住的事"
                "（\"我早就不…了\"、\"不是…是…\"、\"我改主意了\"、\"我搬走了\"）。"
                "单纯的新信息不算纠正。"},
            {"role": "user", "content": f"用户：{user_msg}\n她：{reply}"},
        ]
        try:
            raw = await asyncio.wait_for(
                model.complete(prompt, purpose="记忆纠错判定"),
                float(self.cfg.get("memory.correction.timeout_s", 6.0)))
            data = parse_json_block(raw)
        except Exception as e:  # noqa: BLE001
            logger.warning("correction detect failed: %s", e)
            return
        if not isinstance(data, dict) or not data.get("correction"):
            return
        target_hint = str(data.get("target_hint") or "").strip()
        new_fact = str(data.get("new_fact") or "").strip()[:200]
        if not new_fact:
            return
        try:
            new_id = (self.store.insert_fact(new_fact, self._importance(new_fact))
                      if self.store is not None else None)
            if not new_id:
                return
            old_ids = await self._resolve_supersede(new_fact, exclude_id=new_id)
            # 取代判定未挑出时，按 target_hint 的检索候选兜底取首条活跃事实
            if not old_ids and target_hint:
                cands = self.retrieve(target_hint, top_k=3)
                old_ids = [c["id"] for c in cands[:1]]
            if old_ids:
                self._apply_supersede(new_id, old_ids, reason="自然语言纠错")
            self._write_correction_event(new_id, old_ids, target_hint, new_fact)
        except Exception as e:  # noqa: BLE001
            logger.warning("correction apply failed: %s", e)

    def _write_correction_event(self, new_id: int, old_ids: list[int],
                                target_hint: str, new_fact: str):
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "INSERT INTO events (session_id, type, importance, payload) "
                "VALUES ((SELECT id FROM sessions WHERE is_active=1), "
                "'memory_corrected', 2, ?)",
                (json.dumps({"new_id": new_id, "old_ids": old_ids,
                             "target_hint": target_hint, "new_fact": new_fact},
                            ensure_ascii=False),))
        self.writer.execute(_do)

    # ---------- 检索 + 注入 ----------
    def _has_real_vectors(self) -> bool:
        """配置了真向量 provider（ollama/api）才算；keyword 兜底走字符袋相似度。"""
        return getattr(self.embed, "name", "keyword") != "keyword"

    @staticmethod
    def _cosine(a: list, b: list) -> float:
        if not a or not b:
            return 0.0
        dot = sum(x * y for x, y in zip(a, b))
        na = sum(x * x for x in a) ** 0.5 or 1.0
        nb = sum(x * x for x in b) ** 0.5 or 1.0
        return max(0.0, min(1.0, dot / (na * nb)))

    # ---------- M-A：FTS5 混合检索 ----------
    def _has_fts(self) -> bool:
        """启动探测一次并缓存：memories_fts 虚拟表存在且可查询；失败返回 False 走降级。"""
        if self._fts_available is not None:
            return self._fts_available
        try:
            self.reader.query_one("SELECT rowid FROM memories_fts LIMIT 1")
            self._fts_available = True
        except Exception:  # noqa: BLE001
            self._fts_available = False
        return self._fts_available

    def _fts_match_query(self, query: str) -> str:
        """jieba 分词 → 每个 token 转义双引号并各自用 `"` 包起来，空格连接（隐式 AND）。

        用户原话里的 `-`、`*`、`"`、`AND/OR/NEAR` 会直接抛 FTS5 语法错，必须逐词
        包裹转义；无有效 token 返回空串（检索侧跳过 FTS 走全表扫）。"""
        if not query or _jieba is None:
            return ""
        tokens: list[str] = []
        for w in _jieba.cut_for_search(query):
            w = (w or "").strip()
            if not w or w in _STOPWORDS:
                continue
            tokens.append('"' + w.replace('"', '""') + '"')
        return " ".join(tokens)

    def _full_scan(self, cols: str) -> list:
        """降级路径：原样保留改造前的 LIMIT 200 最近更新全表扫。"""
        return self.reader.query(
            f"SELECT {cols} FROM memories WHERE is_deleted=0 "
            "AND (kind IS NULL OR kind != 'self') AND superseded_by IS NULL "
            "ORDER BY updated_at DESC LIMIT 200")

    def _retrieve_candidates(self, query: str, cols: str) -> list:
        """候选来源：FTS 命中回表（M-A）；FTS 关闭/不可用/查询空/MATCH 报错/零命中
        一律回退全表扫兜底，检索层永不炸聊天链。打分逻辑在调用方一行不动。"""
        fts_on = bool(self.cfg.get("memory.fts.enabled", True)) and self._has_fts()
        if not fts_on:
            return self._full_scan(cols)
        fts_query = self._fts_match_query(query)
        if not fts_query:
            return self._full_scan(cols)
        limit = int(self.cfg.get("memory.fts.limit", 200))
        try:
            rows = self.reader.query(
                f"SELECT {cols} FROM memories WHERE is_deleted=0 "
                "AND (kind IS NULL OR kind != 'self') AND superseded_by IS NULL "
                "AND id IN (SELECT rowid FROM memories_fts WHERE memories_fts MATCH ?) "
                "ORDER BY updated_at DESC LIMIT ?", (fts_query, limit))
        except sqlite3.OperationalError as e:
            logger.warning("FTS MATCH failed, fall back to full scan: %s", e)
            return self._full_scan(cols)
        return rows or self._full_scan(cols)

    def backfill_search_text(self) -> int:
        """启动期自愈（M-A）：content 非空而 search_text 为空的活跃行补算索引文本。

        幂等；补完若 FTS 可用则 rebuild 一次外部内容表索引（兜住漏改的写入路径）。
        返回补算条数。"""
        rows = self.reader.query(
            "SELECT id, content, keywords FROM memories WHERE is_deleted=0 "
            "AND content IS NOT NULL AND TRIM(content) != '' "
            "AND (search_text IS NULL OR search_text='')")
        if not rows:
            return 0

        def _do(conn: sqlite3.Connection):
            for r in rows:
                conn.execute("UPDATE memories SET search_text=? WHERE id=?",
                             (index_text(r["content"], r["keywords"] or ""), r["id"]))
        self.writer.execute(_do)
        if self._has_fts():
            try:
                self.writer.execute(
                    lambda c: c.execute(
                        "INSERT INTO memories_fts(memories_fts) VALUES('rebuild')"))
            except sqlite3.OperationalError:
                pass
        return len(rows)

    def _scored_rows(self, query: str, qvec: list | None = None) -> list[dict]:
        """全量打分列表（rank 序）。M-E：retrieve 与 candidates 共用同一批打分结果，
        候选扫描/打分/向量编码只做一次；两个对外方法只按各自上限切片。

        qvec：调用方已算好的 query 向量（批3 去重）；不传则就地编码（旧语义不变）。
        kind='self'（自我记忆）不进候选池（N18）：只走 self_injection 独立小节。"""
        alpha = float(self.cfg.get("memory.retrieve.alpha", 0.3))
        beta = float(self.cfg.get("memory.retrieve.beta", 0.7))
        real = self._has_real_vectors()
        # B4 SELECT 列收敛：评分只用 6 列，返回 dict 另需 id（record_hit 命中回升）与
        # created_at/updated_at（_label_line 时间标签）。embedding 大列（数 KB~20KB/行
        # JSON）仅真向量比对需要——keyword 兜底模式逐行余弦分支恒不执行，整列不取；
        # 真向量模式每条含向量行都要算余弦，列保留。
        cols = ("id, content, intimate, keywords, importance, decay, "
                "created_at, updated_at" + (", embedding" if real else ""))
        # N18（2026-10-06）：kind='self' 排除出检索候选池（M 详设 §2.9「不经
        # curator、不进候选池」后半句落实）——自我记忆只走 self_injection 独立
        # 小节，不再被 retrieve→candidates→curator 挑进通用记忆段造成同句双段；
        # NULL 兜底老行，写法对齐 decay_stale 的 kind 豁免先例
        rows = self._retrieve_candidates(query, cols)
        if qvec is None:
            qvec = self.embed.encode(query[:2000]) if real else None
        # 关键词命中加权（03:25：keywords 写入时分词，检索时轻量加分，不依赖 AI）
        query_kws = {w for w in extract_keywords(query, limit=8).split(",") if w}
        # 亲密度分级注入（需求 03:35）：私密记忆低于门槛不参与检索——
        # "她知道的"与"你能看的"共用同一套阈值（relationship.intimate_min_level）
        intimate_floor = int(self.cfg.get("relationship.intimate_min_level", 2))
        level = self._intimacy_level()
        scored = []
        for r in rows:
            if not r["content"].strip():
                continue
            if (r["intimate"] or 0) and (self._relationship is None or level < intimate_floor):
                continue
            if real and qvec:
                semantic = 0.0
                if r["embedding"]:
                    try:
                        semantic = self._cosine(qvec, json.loads(r["embedding"]))
                    except (ValueError, TypeError):
                        semantic = 0.0
            else:
                semantic = self.embed.similarity(query, r["content"])
            if query_kws and r["keywords"] and query_kws & set(r["keywords"].split(",")):
                semantic = min(1.0, semantic + 0.15)
            salience = (r["importance"] or 0) * (r["decay"] or 1.0)
            norm_sal = min(1.0, salience / 5.0)
            score = alpha * semantic + beta * norm_sal
            scored.append((score, r))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [dict(r) for _, r in scored]

    def retrieve(self, query: str, top_k: int = None, qvec: list | None = None) -> list[dict]:
        """检索打分取 top_k。qvec：调用方已算好的 query 向量（批3 去重）——
        同一消息在 build_context 里要过 retrieve 与 candidates 两道，向量只算
        一次向下传；不传则就地编码（旧调用点语义不变）。"""
        top_k = top_k or int(self.cfg.get("memory.retrieve.top_k", 5))
        return self._scored_rows(query, qvec)[:top_k]

    def candidates(self, query: str, limit: int = 12,
                   qvec: list | None = None) -> list[dict]:
        """curator 粗筛：比常规检索多捞几条备选（含摘要事件），精选交给 curator。
        qvec：透传（批3 同一 query 向量只算一次）；与 retrieve 共用同一批打分结果。"""
        limit = max(1, int(limit))
        return self._scored_rows(query, qvec)[:limit]

    def recent_summaries(self, limit: int = 3) -> list[dict]:
        """最近的过往日子（event_summary 事件，新→旧）。带 mood/topics（09-11）。"""
        rows = self.reader.query(
            "SELECT id, payload, created_at FROM events WHERE type='event_summary' "
            "ORDER BY id DESC LIMIT ?", (limit,))
        out = []
        for r in rows:
            try:
                payload = json.loads(r["payload"])
                out.append({"id": r["id"], "created_at": r["created_at"],
                            "summary": payload.get("summary", ""),
                            "mood": payload.get("mood") or "neutral",
                            "topics": payload.get("topics") or []})
            except (ValueError, TypeError, KeyError):
                continue
        return out

    def recent_highlights(self, days: int = 7, limit: int = 6) -> list[dict]:
        """N 天内的大事件（chat_highlight，judge 判级 3 才落）：两级检索的粗层素材。"""
        cutoff = (datetime.utcnow() - timedelta(days=max(1, days))
                  ).strftime("%Y-%m-%d %H:%M:%S")
        rows = self.reader.query(
            "SELECT payload, created_at FROM events "
            "WHERE type='chat_highlight' AND importance>=3 AND created_at>=? "
            "ORDER BY id DESC LIMIT ?", (cutoff, limit))
        out = []
        for r in rows:
            try:
                payload = json.loads(r["payload"]) if r["payload"] else {}
            except (ValueError, TypeError):
                continue
            out.append({"created_at": r["created_at"],
                        "text": str(payload.get("message") or "")[:160],
                        "mood": payload.get("mood") or ""})
        return out

    def _curator_mode(self) -> str:
        """memory.curator 的 mode 兼容读：旧出厂/老配置把 curator 存成字符串
        "always"/"off"，批3 起默认为 {mode, blocking} dict——两种形态都认
        （config 侧另有 _migrate_memory_curator 只洗恰为历史出厂值的旧串，
        用户自定义串原样留给这里兜底）。"""
        val = self.cfg.get("memory.curator")
        if isinstance(val, str):
            return val
        return str(self.cfg.get("memory.curator.mode", "always"))

    async def _curate_inline(self, getter, user_msg: str, qvec,
                             bookmark_candidates: list[dict]) -> dict | None:
        """粗筛→curator 精选（阻塞段）：成功返回 picked，任一失败记 warning
        返回 None（调用方回退规则检索）。blocking=True 逃生口与后台任务共用。"""
        from . import curator as _c
        from .curator import curate
        candidates = await asyncio.to_thread(
            self.candidates, user_msg, _c.CANDIDATE_LIMIT, qvec)
        digests = self.recent_summaries(_c.DIGEST_LIMIT)
        try:
            return await curate(
                getter, user_msg, candidates, digests,
                bookmark_candidates=bookmark_candidates,
                timeout=float(self.cfg.get("memory.curator.timeout_s", _c.TIMEOUT)))
        except Exception as e:  # noqa: BLE001
            logger.warning("Curator failed, fallback rule retrieval: %s", e)
            return None

    async def _curator_background(self, getter, user_msg: str,
                                  bookmark_candidates: list[dict], qvec):
        """后台精选本轮消息（批3 非阻塞主路径）：结果写单槽缓存供下一轮注入。

        失败静默（缓存不动）：下一轮要么用更早的缓存要么自然回退规则检索，
        绝不影响聊天主链（0.8 铁律的游戏记忆侧同源）。"""
        try:
            if getter() is None:
                logger.debug("curator background skipped: no model")
                return
            picked = await self._curate_inline(getter, user_msg, qvec,
                                               bookmark_candidates)
        except Exception as e:  # noqa: BLE001
            logger.warning("Background curator failed (cache kept): %s", e)
            return
        if picked is not None:
            self._curator_cache = {"query": user_msg, "picked": picked}

    def _format_pick(self, picked: dict) -> tuple[str, str, str]:
        """curator 精选结果 → (记忆注入, 过往摘要, 收藏注入) 三段文本。

        命中记账（record_hit/_touch_summary）随实际注入触发——上一轮精选经
        缓存重放注入时同样记命中（口径同 build_injection 的每次注入即命中）。"""
        lines = []
        for m in picked["memories"]:
            lines.append(_label_line(m))
        if picked["aside"]:
            lines.append("- " + "；".join(m["content"] for m in picked["aside"]) + "（忽然想起）")
        for m in picked["memories"] + picked["aside"]:
            try:
                self.record_hit(m["id"])
            except Exception:  # noqa: BLE001
                break
        memories_text = "\n".join(lines)

        dig_lines = [f"- [{relative_time_label(d.get('created_at')) or '最近'}] {d['summary']}"
                     + (f"（那阵子偏{_MOOD_CN.get(d.get('mood'), '平淡')}）"
                        if d.get("mood") and d.get("mood") != "neutral" else "")
                     for d in picked["digests"]]
        past_text = "\n".join(dig_lines)
        # 大事件层（09-11 两级检索）：N 天内的 chat_highlight 直接注入；更老的走
        # search_events 工具自查（她聊到命中线索再找详细）
        try:
            detail_days = int(self.cfg.get("memory.detail_days", 7))
            for h in self.recent_highlights(detail_days):
                tag = f"（{h['mood']}）" if h.get("mood") and h["mood"] != "neutral" else ""
                past_text += (f"\n- [大事件·{relative_time_label(h['created_at']) or '最近'}] "
                              f"{h['text']}{tag}")
        except Exception:  # noqa: BLE001  大事件层失败不影响摘要层
            pass
        if past_text:
            for d in picked["digests"]:
                self._touch_summary(d["id"])
        bm_lines = []
        for b in picked["bookmarks"]:
            if not (b.get("content") or "").strip():
                continue
            who = "她觉得重要" if b.get("by") == "ai" else "用户觉得珍贵"
            bm_lines.append(f"- [{who}] {(b.get('role') == 'user' and '用户') or '她'}：{b['content']}")
        bookmarks_text = ""
        if bm_lines:
            bookmarks_text = ("这些是你们各自收藏过的对话（标注了谁觉得重要，可自然地记得，"
                              "顺着记得就好）：\n" + "\n".join(bm_lines))
        return memories_text, past_text, bookmarks_text

    async def build_context(self, user_msg: str,
                            bookmark_candidates: list[dict] | None = None
                            ) -> tuple[str, str, str]:
        """两段式编排：粗筛→curator 精选→组装（失败回退规则检索）。

        批3（2026-10-01）curator 非阻塞（memory.curator.blocking=False 默认）：
        不再内联等本轮 curator——精选三段（记忆/过往摘要/收藏）用上一轮精选
        结果（进程内单槽缓存，记来源 query）或规则检索兜底，同时经 tasks.spawn
        后台按本轮消息精选写入缓存供下一轮（「记忆迟到一轮」=2026-10-01 用户
        批准的设计）；后台失败静默。blocking=True 恢复旧阻塞行为（内联等本轮
        curator，失败回退规则检索）。其余部分（规则检索/日总结/大事件层等本地
        DB 查询）保持同步不动；同一 query 的向量编码只算一次向下传。

        返回 (记忆注入文本, 过往摘要文本, 收藏注入文本)。收藏由 curator 判断
        要不要给（2026-09-09 定案），curator 关闭/失败时为空串，由调用方兜底。
        """
        if self._curator_mode() == "off":
            memory_hits = await asyncio.to_thread(self.retrieve, user_msg)
            return self._format_memories(memory_hits), "", ""

        getter = self.curator_model_getter or (lambda: self.chat)
        bms = bookmark_candidates or []
        # 同一 query 的向量编码只算一次（批3 去重）：retrieve 与 candidates 共用
        qvec = await asyncio.to_thread(self.embed.encode, user_msg[:2000]) \
            if self._has_real_vectors() else None
        memory_hits = await asyncio.to_thread(self.retrieve, user_msg, None, qvec)

        if not bool(self.cfg.get("memory.curator.blocking", False)):
            # 非阻塞主路径：上一轮精选或规则兜底；本轮精选后台跑供下一轮
            cached = self._curator_cache
            picked = cached.get("picked") if isinstance(cached, dict) else None
            tasks.spawn(self._curator_background(getter, user_msg, bms, qvec),
                        "curator_background")
            if picked is None:
                return self._format_memories(memory_hits), "", ""
            return self._format_pick(picked)

        # 旧阻塞路径（逃生口 memory.curator.blocking=True）：内联等本轮 curator
        picked = await self._curate_inline(getter, user_msg, qvec, bms)
        if picked is None:
            return self._format_memories(memory_hits), "", ""
        return self._format_pick(picked)

    def _format_memories(self, hits: list[dict]) -> str:
        return "\n".join(_label_line(m) for m in hits)

    def _touch_summary(self, event_id: int):
        """摘要被想起：重要度微升（被引用的内容更不容易淡忘）。"""
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "UPDATE events SET importance = MIN(5, importance + 0.2) WHERE id=?",
                (event_id,))
        try:
            self.writer.execute(_do)
        except Exception:  # noqa: BLE001
            pass

    def record_hit(self, memory_id: int):
        """命中回升：decay 上调并 +hit_count。"""
        step = float(self.cfg.get("memory.decay.hit_bonus", 0.05))
        def _do(conn: sqlite3.Connection):
            conn.execute(
                "UPDATE memories SET decay = MIN(1.0, decay + ?), hit_count = hit_count + 1,"
                " updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (step, memory_id),
            )
        self.writer.execute(_do)

    def decay_stale(self) -> int:
        """每日衰减（2026-09-10 接线定案，需求 03"被提及重新浮上来"的另一半）：
        连续 stale_days 天未被命中的记忆 decay 递减，到 floor 为止；刚命中过的
        （record_hit 刷新了 updated_at）不动——此前"衰减全部"会把命中回升直接
        抵消掉（体检 P2-6），且全库无调用点、机制整体未接线。现挂
        proactive.bind_daily（全库唯一每日调度源）。返回本轮衰减条数。
        批B（2026-10-01）：kind='self' 豁免——自我记忆靠 recency 直读注入，
        不按未命中衰减。"""
        if not bool(self.cfg.get("memory.decay.enabled", True)):
            return 0
        step = float(self.cfg.get("memory.decay.step", 0.05))
        floor = float(self.cfg.get("memory.decay.floor", 0.1))
        after_days = max(0, int(self.cfg.get("memory.decay.stale_days", 7)))
        if step <= 0:
            return 0

        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE memories SET decay = MAX(?, decay - ?) "
                "WHERE is_deleted=0 AND decay > ? "
                "AND (kind IS NULL OR kind != 'self') "
                "AND updated_at < datetime('now', ?)",
                (floor, step, floor, f"-{after_days} days"))
            return max(0, cur.rowcount)

        n = self.writer.execute(_do)
        if n:
            logger.info("Memory decay: %d stale entries decayed by %s", n, step)
        return n

    # ---------- 自我记忆（批B 2026-10-01：她会自己写「关于自己」的记忆） ----------

    _LAST_SEDIMENT_KEY = "memory.self.last_sediment"
    _SEDIMENT_TIMEOUT_S = 30   # 同 batch_extract 档：杂务模型挂起不得拖垮每日调度
    _SELF_MAX_CHARS = 60       # 单条上限（定案：≤60 字/条）

    async def sediment_self_daily(self) -> int:
        """每日自我沉淀：昨日素材（summaries 日/月总结 + 昨日日记 + 总印象行）→
        杂务模型（curator_model_getter 注入；未配小模型回落主模型，如实）产出
        1~daily_max 条第一人称短句，落 kind='self' 记忆。返回新增条数。

        幂等口径：LLM 轮成功（含模型正常回 0 条）才写当日标记，一天至多一轮；
        失败/超时/无模型/素材全空静默返回 0 且不写标记，下一周期自然重试
        （同 batch_extract 的 B3 口径）。重复内容靠 prompt「不要重复既有条目」
        + 本地逐字去重挡，不建硬性 UNIQUE（定案：一天可重跑）。
        素材自取「昨日」，不依赖当日日记是否已生成（composition 只负责挂锚点）。"""
        if not bool(self.cfg.get("memory.self.enabled", True)):
            return 0
        today = datetime.now().strftime("%Y-%m-%d")
        if self._kv_get(self._LAST_SEDIMENT_KEY) == today:
            return 0
        getter = self.curator_model_getter or (lambda: self.chat)
        model = getter()
        if model is None:
            return 0
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        material = self._self_material(yesterday)
        if not material:
            return 0
        daily_max = max(1, int(self.cfg.get("memory.self.daily_max", 3)))
        existing = [r["content"] for r in self.reader.query(
            "SELECT content FROM memories WHERE is_deleted=0 AND kind='self' "
            "ORDER BY id DESC LIMIT 10")]
        prompt = [
            {"role": "system", "content": (
                "你负责帮「她」沉淀自我记忆。根据材料（昨晚的日记、昨日总结、"
                "她对他的整体印象），以她的第一人称口吻写 "
                f"1~{daily_max} 条关于她自己（不是用户）的短句："
                "她自己的状态、最近在意的事、和用户相处的里程碑。"
                "只输出 JSON 对象 {\"entries\": [\"短句\", ...]}。\n"
                "口径：\n"
                f"1. 每条不超过 {self._SELF_MAX_CHARS} 字，第一人称「我」，"
                "口语、具体、像她本人写的，抒情和总结都省了。\n"
                "2. 写她自己的心境与状态；用户的事由别的记忆通道管。\n"
                "3. 「既有自我记忆」里已有的换个角度写，材料里的话用自己的说法。\n"
                "4. 没有值得写的就输出 {\"entries\": []}。")},
            {"role": "user", "content":
                "【既有自我记忆（已写过的）】\n"
                + ("\n".join(f"- {t}" for t in existing) or "（暂无）")
                + "\n\n" + material},
        ]
        try:
            raw = await asyncio.wait_for(
                model.complete(prompt, purpose="自我记忆"), self._SEDIMENT_TIMEOUT_S)
            data = parse_json_block(raw)
            entries = data.get("entries") if isinstance(data, dict) else None
        except Exception as e:  # noqa: BLE001
            # 失败/超时/坏输出静默跳过：不写标记，下周期重试（B3）；绝不炸每日调度
            logger.warning("self sediment failed (will retry next cycle): %s", e)
            return 0
        if entries is None:
            logger.warning("self sediment: unparsable reply, skipped (will retry)")
            return 0
        known = set(existing)
        items: list[str] = []
        for x in entries or []:
            t = str(x or "").strip()[:self._SELF_MAX_CHARS]
            if t and t not in items and t not in known:
                items.append(t)
        items = items[:daily_max]
        for t in items:
            self._insert_self(t)
        self._kv_set(self._LAST_SEDIMENT_KEY, today)
        if items:
            logger.info("Self sediment: +%d self memories", len(items))
        return len(items)

    def _self_material(self, yesterday: str) -> str:
        """昨日素材三路：summaries 总结行（type=daily/monthly）+ 昨日日记
        （diary 表第一人称正文）+ impressions 总印象行（kind='overall'）。
        全空返回空串——无米下锅，调用方跳过本轮、不烧 token。"""
        parts = []
        for r in self.reader.query(
                "SELECT type, content FROM summaries "
                "WHERE is_deleted=0 AND summary_date=? ORDER BY id", (yesterday,)):
            c = (r["content"] or "").strip()
            if c:
                parts.append(f"【昨日总结·{r['type']}】\n{c[:800]}")
        d = self.reader.query_one(
            "SELECT body_first_person FROM diary WHERE diary_date=? AND is_deleted=0 "
            "ORDER BY id DESC", (yesterday,))
        if d and (d["body_first_person"] or "").strip():
            parts.append("【昨晚的日记（她的第一人称）】\n"
                         + d["body_first_person"].strip()[:1200])
        imp = self.reader.query_one(
            "SELECT content FROM impressions WHERE kind='overall' ORDER BY id DESC")
        if imp and (imp["content"] or "").strip():
            parts.append("【她对他的整体印象】\n" + imp["content"].strip()[:300])
        return "\n\n".join(parts)

    def _insert_self(self, content: str) -> int:
        """落一条 kind='self' 自我记忆（批B），返回行 id。

        store.insert_fact 不带 kind 列且 store.py 本批禁改——照本文件
        record_hit/decay_stale 直写单写队列的先例执行 INSERT（数据访问层口径：
        仍走 writer 单写队列，业务 SQL 收敛在记忆模块内）；keywords 照 03:25
        写入时本地分词；不写 embedding（注入走 recency 直读，不占补嵌队列）；
        亲密度恒 0（她自己的心境，不属两人私密门控范畴）。"""
        keywords = extract_keywords(content)
        sid = self.store.session_id if self.store is not None else self.session_id

        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO memories (session_id, content, kind, importance, decay, "
                "keywords, search_text) VALUES (?, ?, 'self', 3.0, 1.0, ?, ?)",
                (sid, content, keywords, index_text(content, keywords)))
            return cur.lastrowid
        return self.writer.execute(_do)

    def self_injection(self) -> str:
        """她的自我记忆注入块（批B）：最新 inject_max 条 kind='self'（recency 直读，
        不经 curator、不进候选池），带相对时间标签防时间幻觉。
        memory.self.enabled=False 或无条目返回空串（enabled=false 全关）。"""
        if not bool(self.cfg.get("memory.self.enabled", True)):
            return ""
        n = int(self.cfg.get("memory.self.inject_max", 5))
        if n <= 0:
            return ""
        rows = self.reader.query(
            "SELECT content, created_at, updated_at FROM memories "
            "WHERE is_deleted=0 AND kind='self' ORDER BY id DESC LIMIT ?", (n,))
        lines = [_label_line(dict(r)) for r in rows if (r["content"] or "").strip()]
        if not lines:
            return ""
        return ("（她自己的心境——你最近自己留下的状态与在意的事，自然记得即可，"
                "想起什么顺着说）：\n" + "\n".join(lines))

    # ---------- 注入文本 ----------
    def build_injection(self, query: str) -> str:
        hits = self.retrieve(query)
        if not hits:
            return ""
        lines = []
        for m in hits:
            lines.append(_label_line(m))
        # 记命中，便于下轮 relevance 保持
        for m in hits:
            try:
                self.record_hit(m["id"])
            except Exception:  # noqa: BLE001
                break
        return "\n".join(lines)


def _chunk_sentence(text: str, pos: int) -> str:
    start = text.rfind("。", 0, pos) + 1
    start = max(start, text.rfind("！", 0, pos) + 1)
    start = max(start, text.rfind("？", 0, pos) + 1)
    end = text.find("。", pos)
    if end < 0:
        end = text.find("！", pos)
    if end < 0:
        end = text.find("？", pos)
    if end < 0:
        end = len(text)
    return text[start:end].strip()


# 寒暄剥离（2026-09-28 夜间批）：rule 通道抓到的句子剥掉开头的问候词，
# 避免把"你好，我是X"整句逐字入库（存量垃圾的来源之一）；剥完不足 4 字丢弃
_GREETING_RE = re.compile(r"^(你好|您好|哈喽|哈罗|嗨|哈咯|hello|hi|hey)[，,。！!～~、\s]+",
                          re.IGNORECASE)


def _strip_greeting(sent: str) -> str:
    return _GREETING_RE.sub("", sent or "", count=1).strip()