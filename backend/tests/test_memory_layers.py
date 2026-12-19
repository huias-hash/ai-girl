"""记忆分层单测（09-11 批：事件分级/摘要色彩/印象表）。

覆盖：
- judge 附加键解析（grade/mood/topic/impression，垃圾输入静默）
- 总结器摘要 JSON 解析（含纯文本兜底）
- 印象表：写入/去重/懒刷新总印象/注入块格式（她私有，不进面板）
- search_events：type/emotion/days 组合过滤（批C 换批A store 口径）
- 记忆分层：kind='self' 只走 self_injection 独立小节、不进检索/curator 候选池
  （N18 2026-10-06）
零出网、零 LLM（假模型注入）。
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_layers_")

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from store import Store                      # noqa: E402
from impressions import ImpressionManager    # noqa: E402
from memory.summarizer import _parse_summary  # noqa: E402
from models.embedding import KeywordEmbedding  # noqa: E402
from memory.manager import MemoryManager     # noqa: E402
from agent_tools import search_events        # noqa: E402
from app.chat_pipeline import _parse_judge_extras  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class FakeChat:
    name = "fake"

    def __init__(self):
        self.out = "他对用户的总印象：嘴硬心软，靠得住。"

    @property
    def model_name(self):
        return "fake"

    async def complete(self, messages, purpose=""):
        return self.out


def _make_world():
    tmp = tempfile.mkdtemp(prefix="aigirl_layers_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    store = Store(writer, reader, lambda: 1)
    return cfg, writer, reader, store


def main():
    print("[memory_layers]")

    # ---- judge 附加键解析 ----
    raw = json.dumps({"happiness": 0.2, "grade": 3, "mood": "tense",
                      "impression": {"stance": "neg", "content": "他说话有点欠"}})
    ex = _parse_judge_extras(raw)
    check("judge 附加键：grade/mood/impression 全解析",
          ex.get("grade") == 3 and ex.get("mood") == "tense"
          and ex["impression"]["stance"] == "neg", str(ex))
    check("judge 附加键：垃圾 grade/mood 丢弃",
          _parse_judge_extras('{"grade": 9, "mood": "狂喜"}') == {},
          str(_parse_judge_extras('{"grade": 9, "mood": "狂喜"}')))
    check("judge 附加键：非 JSON 静默", _parse_judge_extras("不是json") == {})

    # ---- 总结器摘要解析：JSON 契约 + 纯文本兜底 ----
    s, mood, topics, happy, angry = _parse_summary(
        '{"summary":"聊了约定","mood":"warm","topics":["约定"],"happy":2,"angry":0}')
    check("摘要解析：JSON 契约", s == "聊了约定" and mood == "warm"
          and topics == ["约定"] and happy == 2, str((s, mood, topics, happy, angry)))
    s2, mood2, t2, h2, a2 = _parse_summary("就一句普通摘要")
    check("摘要解析：纯文本兜底 neutral", s2 == "就一句普通摘要" and mood2 == "neutral"
          and t2 == [] and h2 == 0, str((s2, mood2)))

    # ---- 印象表：写入/去重/懒刷新/注入 ----
    cfg, writer, reader, store = _make_world()
    imp = ImpressionManager(cfg, writer, reader, lambda: FakeChat())
    check("空表注入为空串", imp.injection() == "")

    async def _seed():
        imp.apply_judge({"stance": "pos", "content": "修电脑很利索"}, [11])
        imp.apply_judge({"stance": "neg", "content": "嘴有点欠"}, [12])
        imp.apply_judge({"stance": "neg", "content": "嘴有点欠"}, [13])   # 去重
        imp.apply_judge({"stance": "pos", "content": "记性好得吓人"}, [14])  # 第 3 条 → 懒刷新
        for _ in range(40):
            if reader.query_one("SELECT id FROM impressions WHERE kind='overall'"):
                break
            await asyncio.sleep(0.05)

    asyncio.run(_seed())
    rows = reader.query("SELECT content, stance FROM impressions WHERE kind='point'")
    check("印象点去重后 3 条", len(rows) == 3, str(rows))
    ov = reader.query_one("SELECT content FROM impressions WHERE kind='overall'")
    check("攒够 3 条 → 总印象自动改写",
          ov is not None and "总印象" in ov["content"], str(ov))
    inj = imp.injection()
    check("注入块含总印象禁令与明细",
          "私下的印象" in inj and "嘴有点欠" in inj and "有好感" in inj, inj[:120])
    # 同步上下文（无事件循环）调用：点照落，spawn 静默跳过不炸
    imp.apply_judge({"stance": "pos", "content": "同步上下文的印象"}, [15])
    check("同步上下文：点照落、不炸",
          reader.query_one("SELECT id FROM impressions WHERE content='同步上下文的印象'")
          is not None)

    # ---- search_events（批C 2026-10-01 换批A store 口径：type/emotion/days/q
    #      组合过滤；旧 mood payload 口径随旧工具删除，等价覆盖如下）----
    from datetime import datetime, timedelta
    def seed_event(emotion, importance, summary, days_ago, type_="event_summary"):
        ts = (datetime.utcnow() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")
        writer.execute(lambda c: c.execute(
            "INSERT INTO events (type, importance, payload, emotion, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (type_, importance,
             json.dumps({"summary": summary, "message": summary, "topics": []},
                        ensure_ascii=False),
             emotion, ts)))

    seed_event("开心", 2, "阶段摘要：这周很开心", 3)
    seed_event("生气", 2, "阶段摘要：大吵一架", 9)
    seed_event("平静", 3, "大事件：和好了", 2, type_="chat_highlight")
    seed_event(None, 2, "一个多月前的低落期", 40)
    hits = search_events(store, days=30)
    check("search_events：30 天窗口 3 条（40 天前的被滤掉）", len(hits) == 3,
          str([(h["emotion"], h["time"]) for h in hits]))
    check("search_events：紧凑行字段齐（time/type/emotion/importance/excerpt）",
          hits and set(hits[0]) == {"time", "type", "emotion", "importance", "excerpt"},
          str(hits[:1]))
    hits_angry = search_events(store, days=30, emotion="生气")
    check("search_events：情绪过滤只留生气",
          len(hits_angry) == 1 and "大吵一架" in hits_angry[0]["excerpt"],
          str(hits_angry))
    hits_7 = search_events(store, days=7)
    check("search_events：7 天窗口 2 条", len(hits_7) == 2, str(len(hits_7)))
    hits_hl = search_events(store, type="chat_highlight")
    check("search_events：type 精确过滤（不再有 importance 下限）",
          len(hits_hl) == 1 and hits_hl[0]["type"] == "chat_highlight"
          and hits_hl[0]["importance"] == 3, str(hits_hl))
    check("search_events：非枚举情绪宁空勿错", search_events(store, emotion="狂喜") == [])

    # ---- N18（2026-10-06）记忆分层：kind='self' 与检索候选池互斥——同一句
    # 心境只进 self_injection 独立小节，不再经 retrieve→candidates 进通用记忆段 ----
    cfgm, writerm, readerm, storem = _make_world()
    memm = MemoryManager(cfgm, writerm, readerm, None,
                         KeywordEmbedding({}), store=storem)
    storem.insert_fact("用户养了一只猫", 3.0)
    memm._insert_self("我今天有点想他")
    hitm = [h["content"] for h in memm.retrieve("猫")]
    check("分层：普通记忆走检索层", "用户养了一只猫" in hitm, str(hitm))
    check("分层：self 记忆不进检索层", "我今天有点想他" not in hitm, str(hitm))
    candm = [c["content"] for c in memm.candidates("猫", limit=12)]
    check("分层：self 记忆不进 curator 候选池", "我今天有点想他" not in candm,
          str(candm))
    injm = memm.self_injection()
    check("分层：self 记忆只出现在独立注入小节",
          "我今天有点想他" in injm and "用户养了一只猫" not in injm, injm[:120])

    print(f"===== memory_layers: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
