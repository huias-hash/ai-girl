"""说说（2026-09-10 定案）：她的"空间动态"，与日记分离。

- 生成时机（全部后台任务，绝不阻塞聊天——铁律 0.8）：
  ① 游戏结算战报（games/service settle 钩子）；
  ② 事件判定流：她根据最近事件自己判断要不要发（moments.judge，一次调用
     同时决定"发不发+发什么"，配额与间隔由本地先行把关）。
- 事件化（2026-09-10 用户定案）：每条说说同步写 event_summary → 过往摘要层
  按 curator 相关性携带；原话留在 moments 表，聊到旧事经 search_moments 工具取回。
- 配置：moments.enabled / moments.share_daily_limit（分享类每日上限，0=不限）
  / moments.judge（是否启用"她自己判断发不发"）/ moments.judge_timeout_s
  （判定调用超时，批2 前裸奔无超时；超时=本轮不发，静默跳过）。
"""
import asyncio
import json
import logging

from games.rivalry import classify_outcome
from models.base import BudgetExceeded

logger = logging.getLogger(__name__)

_SHARE_INTERVAL_H = 2  # 分享类最小间隔（小时），防刷屏


class MomentsManager:
    def __init__(self, config, writer, reader, memory_model_getter):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self._memory_model_getter = memory_model_getter

    # ---- 基础存取 ----
    def add(self, content: str, source: str) -> int:
        """落说说并同时写一条 event_summary（2026-09-10 用户定案：说说也是事件）。
        提示词里不再直注原文——最近的事件由"过往摘要"层自然携带；
        原话留在 moments 表，聊到旧事时经 search_moments 工具按需取回。"""
        content = content.strip()[:300]

        def op(c):
            c.execute("INSERT INTO moments (content, source) VALUES (?,?)",
                      (content, source))
            mid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
            # 自触发隔离（PA-1）：说说也是她自己产生的，事件必须标 actor='assistant'
            # 且带 session_id，同事务写——否则 build_snapshot 会当外部事件误触发
            try:
                sess = c.execute(
                    "SELECT id FROM sessions WHERE is_active=1 LIMIT 1").fetchone()
                sid = sess[0] if sess else None
            except Exception:  # noqa: BLE001
                sid = None
            c.execute(
                "INSERT INTO events (session_id, type, importance, payload, actor) VALUES "
                "(?, 'event_summary', 2, ?, 'assistant')",
                (sid, json.dumps({"kind": "moment", "summary": content,
                             "source": source, "source_table": "moments",
                             "source_ids": [mid]}, ensure_ascii=False),))
            return mid
        mid = self.writer.execute(op)
        # 主窗实时感知（签名区/说说面板即时刷新）：此前只有 mock 在推，真后端漏推
        try:
            from app import tasks
            from app.ws import _push_ws
            tasks.spawn(_push_ws("moment_new", {"id": mid, "content": content,
                                                "source": source}))
        except Exception:  # noqa: BLE001  无事件循环（单测）时静默，前端下次拉取可见
            pass
        return mid

    @staticmethod
    def search(reader, keyword: str, limit: int = 5) -> list[dict]:
        """按关键词翻旧说说（含很久以前的），给 agent 工具环用。"""
        rows = reader.query(
            "SELECT id, content, source, created_at FROM moments "
            "WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{keyword}%", max(1, min(10, limit))))
        return [{"id": r["id"], "content": r["content"], "source": r["source"],
                 "created_at": r["created_at"]} for r in rows]

    def recent(self, limit: int = 20) -> list[dict]:
        rows = self.reader.query(
            "SELECT id, created_at, content, source, liked FROM moments "
            "ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def today_share_count(self) -> int:
        r = self.reader.query_one(
            "SELECT COUNT(*) n FROM moments WHERE source='share' "
            "AND date(created_at,'localtime')=date('now','localtime')")
        return r["n"] if r else 0

    def hours_since_last(self) -> float:
        # created_at 是 UTC（铁律 6），'now' 也必须用 UTC——
        # 此前混用 localtime 在 UTC+8 下恒 +8h，间隔守卫永不生效（2026-09-10 体检 P1）
        r = self.reader.query_one(
            "SELECT (julianday('now') - julianday(created_at)) * 24.0 h "
            "FROM moments ORDER BY id DESC LIMIT 1")
        return r["h"] if r and r["h"] is not None else 999.0

    def like(self, moment_id: int, liked: bool) -> bool:
        """点赞/取消。返回是否"首次点赞"——情绪奖励只发一次，
        防反复切换点赞刷情绪（2026-09-10 体检 P3）。"""
        def op(conn):
            conn.execute("UPDATE moments SET liked=? WHERE id=?",
                         (1 if liked else 0, moment_id))
            if liked:
                cur = conn.execute(
                    "UPDATE moments SET liked_rewarded=1 "
                    "WHERE id=? AND COALESCE(liked_rewarded,0)=0", (moment_id,))
                return cur.rowcount > 0
            return False
        return bool(self.writer.execute(op))

    # ---- 游戏结算战报 ----
    def _today_game_stats(self) -> dict:
        """今天战绩按「结局」归类（2026-10-04 A1 修复）：
        旧口径只认 transactions.type IN ('game_win','game_lose')——而钓鱼结算恒
        tx_type='game_fishing_settle'（games/fishing.py，win/lose/push 同词）、
        21点天牌直结 'game_blackjack'（games/blackjack.py _TX_BY_OUTCOME）、
        各游戏平局 'game_push'，这些局全部隐身：纯钓鱼日 wins+losses<1 恒不发战报。
        新口径照 games/service.py _upsert_chain_memory 先例，从 events 表
        type='game_end' 行的 payload 现算（economy.settle 落库；六游戏 settle 的
        event_payload 均已携带 outcome/delta，无需 fishing 补字段）：
        - outcome 归一复用 games.rivalry.classify_outcome（WIN/LOSE_OUTCOMES 单源，
          player_blackjack/dealer_bust 等天牌变体归 win）；
        - push/unknown（outcome 缺失或认不出）→ 按平局不计入胜负（宁缺勿错，
          纯平局日 wins+losses<1 维持不发战报）；net 照 service 先例按
          payload 的 delta 无条件累加（delta 缺失/非数值按 0）。"""
        rows = self.reader.query(
            "SELECT payload FROM events WHERE type='game_end' "
            "AND date(created_at,'localtime')=date('now','localtime')")
        wins = losses = net = 0
        for r in rows:
            try:
                pl = json.loads(r["payload"])
            except (ValueError, TypeError):
                continue
            if not isinstance(pl, dict):
                continue
            oc = classify_outcome(str(pl.get("outcome") or ""))
            if oc == "win":
                wins += 1
            elif oc == "lose":
                losses += 1
            # push/unknown：平局不计胜负，仅 net 累计（与 service 同口径）
            try:
                net += int(pl.get("delta") or 0)
            except (TypeError, ValueError):
                pass
        return {"wins": wins, "losses": losses, "net": net}

    def _gen_model(self):
        if not bool(self.cfg.get("moments.enabled", True)):
            return None
        return self._memory_model_getter()

    async def on_settle(self, event_text: str) -> None:
        """结算钩子：今天打过牌且配置开启 → 战报体说说（她今天的胜负统计入文）。"""
        if not bool(self.cfg.get("moments.game_moment", True)):
            return
        model = self._gen_model()
        if model is None:
            return
        st = self._today_game_stats()
        if st.get("wins", 0) + st.get("losses", 0) < 1:
            return
        prompt = [
            {"role": "system", "content":
                "你在帮一个女孩写「说说」（QQ空间动态那种短内容）。根据今天战绩写一条"
                "得意/不服气/自嘲的战报，1~2 句，可以带时间开头和「特此记录！」这类收尾，"
                "符合她的语气。只输出说说正文。"},
            {"role": "user", "content":
                f"她今天战绩：{st.get('wins', 0)} 胜 {st.get('losses', 0)} 负，"
                f"净胜负 {st.get('net', 0)} 金币。刚刚这一场：{event_text[:100]}"},
        ]
        try:
            # wait_for 兜底：模型挂起只废这一条说说，不占死后台任务槽
            text = (await asyncio.wait_for(
                model.complete(prompt, purpose="说说生成"), 30)).strip()
        except BudgetExceeded:
            logger.info("moment generate skipped: daily budget exceeded")
            return
        except asyncio.TimeoutError:
            logger.warning("moment generate timeout (30s), skip")
            return
        if text:
            self.add(text[:300], "game")
            logger.info("moment posted (game): %s", text[:50])

    # ---- 事件判定流：她根据最新事件自己决定发不发 ----
    def _recent_events_text(self) -> str:
        rows = self.reader.query(
            "SELECT payload FROM events WHERE type='event_summary' "
            "ORDER BY id DESC LIMIT 3")
        out = []
        for r in rows:
            try:
                p = json.loads(r["payload"])
                out.append(str(p.get("summary") or p.get("text") or "")[:80])
            except Exception:  # noqa: BLE001
                continue
        return "\n".join(f"- {x}" for x in out if x)

    async def maybe_judge_and_post(self) -> None:
        """分享类判定：配额/间隔本地把关 → 一次调用决定"发不发+发什么"。"""
        if not (bool(self.cfg.get("moments.enabled", True))
                and bool(self.cfg.get("moments.judge", True))):
            return
        limit = int(self.cfg.get("moments.share_daily_limit", 1) or 0)
        if limit > 0 and self.today_share_count() >= limit:
            return
        if self.hours_since_last() < _SHARE_INTERVAL_H:
            return
        events = self._recent_events_text()
        if not events:
            return
        model = self._gen_model()
        if model is None:
            return
        recent = self.recent(limit=3)
        recent_txt = "\n".join(f"- {r['content'][:40]}" for r in recent) or "（还没有发过）"
        prompt = [
            {"role": "system", "content":
                "你在帮一个女孩管理她的「说说」（空间动态）。根据她最近发生的事判断："
                "有没有值得发一条说说的素材（赢游戏/发现好玩的/心情特别）。"
                "只输出 JSON：{\"post\": true/false, \"content\": \"说说正文（1~2 句，符合她的语气）\"}。"
                "不值得发就 post=false；发了也不许和最近几条重复。"},
            {"role": "user", "content":
                f"最近发生的事：\n{events}\n\n她最近发过的说说：\n{recent_txt}"},
        ]
        from core.llm_json import parse_json_block
        # 批2：判定调用此前裸奔无超时，便宜模型卡死会挂住整条判定流——
        # 包 wait_for，超时按"本轮不发"处理（配额/间隔闸门同口径，静默跳过）
        timeout = float(self.cfg.get("moments.judge_timeout_s", 20) or 20)
        try:
            raw = await asyncio.wait_for(
                model.complete(prompt, purpose="说说判定"), timeout)
        except BudgetExceeded:
            logger.info("说说判定跳过：当日预算已达上限")
            return
        except asyncio.TimeoutError:
            logger.warning("说说判定超时（%.0fs），本轮跳过不发", timeout)
            return
        data = parse_json_block(raw)
        if not isinstance(data, dict) or not data.get("post"):
            return
        content = str(data.get("content") or "").strip()
        if content:
            self.add(content[:300], "share")
            logger.info("moment posted (share): %s", content[:50])
