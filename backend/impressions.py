"""她对你的印象（09-11 用户提案）：评价层，与记忆的事实层分离。

- 用户不可见（用户定案）：不进任何面板，只注入她自己的提示词——她对你的
  看法你看不见，只能从态度和分寸里猜，这才是活人感。
- 结构：overall 一行（总印象，随相处懒改写）+ point 多行（印象点，
  stance=pos/neg/neutral，挂来源消息 id）。
- 写入：情绪判定顺风车——judge 每轮读对话时顺带输出 impression（有才写），
  零额外调用；point 比上次总印象刷新多攒 3 条 → 后台让杂务模型改写总印象。
- 注入：[你对他私下的印象] 块，硬规则禁止直接念出来。
"""
import asyncio
import json
import logging

from app import tasks

logger = logging.getLogger(__name__)

_KV_COUNT = "impressions.overall_at_count"
_STANCE_CN = {"pos": "有好感/认可", "neg": "有介意/不满的点", "neutral": "了解"}


class ImpressionManager:
    def __init__(self, config, writer, reader, model_getter):
        self.cfg = config
        self.writer = writer
        self.reader = reader
        self.model_getter = model_getter

    # ---- kv（沿用 summarizer 的 settings 表水位手法） ----
    def _kv_get(self, key: str) -> str:
        try:
            r = self.reader.query("SELECT value FROM settings WHERE key=?", (key,))
            return str(r[0]["value"]) if r else ""
        except Exception:  # noqa: BLE001
            return ""

    def _kv_set(self, key: str, value: str):
        def _do(conn):
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.writer.execute(_do)

    # ---- 写入 ----
    def apply_judge(self, impression: dict, source_ids: list | None = None) -> None:
        """judge 顺带的单条印象：去重后落库；攒够 3 条懒触发总印象改写。"""
        content = str((impression or {}).get("content") or "").strip()
        stance = str((impression or {}).get("stance") or "neutral")
        if not content or stance not in _STANCE_CN:
            return
        if self.reader.query_one(
                "SELECT id FROM impressions WHERE kind='point' AND content=?",
                (content,)):
            return
        self.writer.execute(lambda c: c.execute(
            "INSERT INTO impressions (kind, stance, content, source_ids) "
            "VALUES ('point', ?, ?, ?)",
            (stance, content[:120], json.dumps(source_ids or []))))
        total = int(self.reader.query_one(
            "SELECT COUNT(*) c FROM impressions WHERE kind='point'")["c"])
        last_n = int(self._kv_get(_KV_COUNT) or 0)
        if total - last_n >= 3:
            self._kv_set(_KV_COUNT, str(total))
            model = self.model_getter() if self.model_getter else None
            if model is not None:
                try:
                    tasks.spawn(self.refresh_overall(model), "impression_overall")
                except RuntimeError:
                    pass   # 无事件循环（单测/同步调用）：跳过，下次有循环的写入再刷新

    async def refresh_overall(self, model) -> None:
        """杂务模型把印象点归纳成一段新的总印象（失败静默，点还在）。"""
        rows = self.reader.query(
            "SELECT content FROM impressions WHERE kind='point' "
            "ORDER BY updated_at DESC LIMIT 30")
        if not rows:
            return
        pts = "；".join(r["content"][:60] for r in rows)[:1500]
        prompt = [
            {"role": "system",
             "content": "以她的口吻重写'她对用户的总印象'：根据这些印象点归纳成 2~3 句"
                        "私下想法，具体、不空洞，可以辩证（既有认可也有介意的点）。"
                        "只输出这段话本身。"},
            {"role": "user", "content": pts},
        ]
        try:
            text = (await asyncio.wait_for(
                model.complete(prompt, purpose="印象改写"), 20)).strip()
        except Exception as e:  # noqa: BLE001
            logger.warning("impression overall refresh failed: %s", e)
            return
        if not text:
            return

        def _do(conn):
            conn.execute("DELETE FROM impressions WHERE kind='overall'")
            conn.execute(
                "INSERT INTO impressions (kind, stance, content) "
                "VALUES ('overall', 'neutral', ?)", (text[:300],))
        self.writer.execute(_do)
        logger.info("impression overall refreshed (%d chars)", len(text))

    # ---- 注入 ----
    def injection(self) -> str:
        """她私下的印象块（仅进她的提示词；用户不可见）。空表返回空串。"""
        try:
            ov = self.reader.query_one(
                "SELECT content FROM impressions WHERE kind='overall' "
                "ORDER BY updated_at DESC LIMIT 1")
            pts = self.reader.query(
                "SELECT stance, content FROM impressions WHERE kind='point' "
                "ORDER BY updated_at DESC LIMIT 3")
        except Exception:  # noqa: BLE001
            return ""
        if not ov and not pts:
            return ""
        lines = []
        if ov:
            lines.append("总印象：" + ov["content"])
        for p in pts:
            lines.append(f"-（{_STANCE_CN.get(p['stance'], '了解')}）{p['content']}")
        return ("[你对他私下的印象（只有你自己知道，念头说出来就出戏了；"
                "让它自然影响你的语气和分寸）]\n" + "\n".join(lines))
