"""亲密度分级记忆注入单测（需求 03:35，2026-09-10）。

覆盖：_normalize_facts 抽取结果归一（兼容旧式字符串数组）、
intimate 记忆的 L1 过滤 / L2 放行检索门控、
LLM 提取 intimate 标记 → 落库 → 检索闭环、
decay_stale 豁免 kind='self'（批B 2026-10-01：自我记忆不按未命中衰减）。
零出网、零 LLM（fake 模型注入）。
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from store import Store                      # noqa: E402
from models.embedding import KeywordEmbedding  # noqa: E402
from memory.manager import MemoryManager, _normalize_facts  # noqa: E402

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


class _FakeChat:
    def __init__(self, reply):
        self.reply = reply
        self.purposes = []

    async def complete(self, messages, purpose=""):
        self.purposes.append(purpose)
        return self.reply


class _Rel:
    """亲密度桩：只暴露 level()。"""

    def __init__(self, level):
        self._level = level

    def level(self):
        return self._level


def _make_world(tmp, chat=None):
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    writer.execute(lambda c: schema.ensure_default_session(c, "xiaoying"))
    reader = Reader(os.path.join(tmp, "database.db"))
    store = Store(writer, reader, lambda: 1)
    mem = MemoryManager(cfg, writer, reader, chat, KeywordEmbedding({}), store=store)
    return cfg, mem, store, reader


def main():
    print("[intimate_memory]")

    # ---- 归一化 ----
    facts = _normalize_facts(["纯字符串", {"content": "私密事", "intimate": True},
                              {"content": "普通事"}, {"content": "", "intimate": True},
                              None])
    check("归一：字符串→(s,0)、dict→带标记、空/None 跳过",
          facts == [("纯字符串", 0), ("私密事", 1), ("普通事", 0)], str(facts))

    # ---- 门控：L1 过滤 / L2 放行 ----
    tmp1 = tempfile.mkdtemp(prefix="aigirl_inti_l1_")
    _, mem1, store1, _ = _make_world(tmp1)
    store1.insert_fact("用户喜欢蓝色", 3.0)
    store1.insert_fact("用户向她告白了", 4.0, intimate=1)
    mem1.bind_relationship(_Rel(1))
    hits_l1 = [h["content"] for h in mem1.retrieve("用户")]
    check("L1：intimate 记忆不进检索", "用户向她告白了" not in hits_l1, str(hits_l1))
    check("L1：普通记忆照常注入", "用户喜欢蓝色" in hits_l1, str(hits_l1))

    tmp2 = tempfile.mkdtemp(prefix="aigirl_inti_l2_")
    _, mem2, store2, _ = _make_world(tmp2)
    store2.insert_fact("用户喜欢蓝色", 3.0)
    store2.insert_fact("用户向她告白了", 4.0, intimate=1)
    mem2.bind_relationship(_Rel(2))
    hits_l2 = [h["content"] for h in mem2.retrieve("用户")]
    check("L2：intimate 记忆放开", "用户向她告白了" in hits_l2, str(hits_l2))

    # 关系模块缺席：fail-closed（缺席直接过滤 intimate=1，不因装配缺失而泄私密）
    tmp3 = tempfile.mkdtemp(prefix="aigirl_inti_nr_")
    _, mem3, store3, _ = _make_world(tmp3)
    store3.insert_fact("她记得的私密心事", 4.0, intimate=1)
    store3.insert_fact("普通心事", 3.0)
    check("未绑定关系模块：fail-closed 过滤 intimate",
          "她记得的私密心事" not in [h["content"] for h in mem3.retrieve("心事")])
    check("未绑定关系模块：普通记忆照常",
          "普通心事" in [h["content"] for h in mem3.retrieve("心事")])

    # 关系模块异常：fail-closed（level() 抛错同样收紧为 L1）
    class _BoomRel:
        def level(self):
            raise RuntimeError("boom")
    tmp3b = tempfile.mkdtemp(prefix="aigirl_inti_boom_")
    _, mem3b, store3b, _ = _make_world(tmp3b)
    store3b.insert_fact("异常时的私密心事", 4.0, intimate=1)
    mem3b.bind_relationship(_BoomRel())
    check("关系模块异常：fail-closed 过滤 intimate",
          "异常时的私密心事" not in [h["content"] for h in mem3b.retrieve("心事")])

    # ---- 提取闭环：LLM 标记 intimate → 落库 → L1 检索不可见 ----
    tmp4 = tempfile.mkdtemp(prefix="aigirl_inti_ext_")
    fake = _FakeChat('{"facts": [{"content":"用户是设计师","intimate":false},'
                     '{"content":"用户深夜向她诉说心事并被告白","intimate":true}]}')
    cfg4, mem4, store4, reader4 = _make_world(tmp4, chat=fake)
    cfg4.update({"memory": {"extract": {"mode": "llm", "batch": False}}})
    asyncio.run(mem4.extract("我其实一直很喜欢你", "真的吗……我也是", 1))
    rows = reader4.query("SELECT content, intimate FROM memories ORDER BY id")
    by_content = {r["content"]: r["intimate"] for r in rows}
    check("提取：intimate 标记随记忆落库",
          by_content.get("用户深夜向她诉说心事并被告白") == 1
          and by_content.get("用户是设计师") == 0, str(by_content))
    check("提取走 LLM 路径且入账用途=记忆提取", "记忆提取" in fake.purposes,
          str(fake.purposes))

    # ---- llm+batch 组合（批量深抽定案组合）：逐条 extract 不得炸、规则兜底照跑 ----
    # 回归：2026-09-11 修前该组合下 facts 未赋值 → UnboundLocalError，
    # 逐条事实+待办提取整链静默死亡（后台任务吞成 warning）
    tmp6 = tempfile.mkdtemp(prefix="aigirl_llmbatch_")
    fake6 = _FakeChat('{"facts": []}')
    cfg6, mem6, _, reader6 = _make_world(tmp6, chat=fake6)
    cfg6.update({"memory": {"extract": {"mode": "llm", "batch": True}}})
    asyncio.run(mem6.extract("我喜欢在周末爬山", "好啊，记得带水", 1))
    rows6 = reader6.query("SELECT content FROM memories")
    check("llm+batch：extract 不炸且规则事实照落",
          any("爬山" in r["content"] for r in rows6), str(rows6))
    check("llm+batch：不走出网 LLM 提取", "记忆提取" not in fake6.purposes,
          str(fake6.purposes))

    # ---- P37 回归：batch_extract 并发重入互斥（开机/每日/手动三触发点并发只跑一轮） ----
    class _SlowChat:
        def __init__(self):
            self.calls = 0

        async def complete(self, messages, purpose=""):
            self.calls += 1
            await asyncio.sleep(0.15)   # 让第二个并发调用落在第一个的在途窗口内
            return '{"facts": [{"content": "并发抽取的事实", "intimate": false}]}'

    tmp7 = tempfile.mkdtemp(prefix="aigirl_batchmux_")
    slow = _SlowChat()
    cfg7, mem7, _, reader7 = _make_world(tmp7, chat=slow)
    mem7.writer.execute(lambda c: c.executemany(
        "INSERT INTO messages (session_id, role, content) VALUES "
        "((SELECT id FROM sessions WHERE is_active=1), ?, ?)",
        [("user", "并发素材一"), ("assistant", "并发素材二")]))

    async def _both():
        return await asyncio.gather(mem7.batch_extract(), mem7.batch_extract())

    r1, r2 = asyncio.run(_both())
    check("P37 互斥：并发两次只跑一轮（一个出数一个跳过）",
          sorted([r1, r2]) == [0, 1] and slow.calls == 1,
          f"r=({r1},{r2}) calls={slow.calls}")
    check("P37 互斥：记忆只落一条不重复",
          len(reader7.query("SELECT id FROM memories WHERE content='并发抽取的事实'")) == 1)

    # ---- 衰减：只衰减连续未命中的，刚命中过的不动，floor 兜底 ----
    tmp5 = tempfile.mkdtemp(prefix="aigirl_decay_")
    cfg5, mem5, store5, reader5 = _make_world(tmp5)
    store5.insert_fact("陈年旧事", 3.0)            # id 最小
    store5.insert_fact("最近的事", 3.0)
    stale_id = 1
    # 把 id=1 的 updated_at 拨回 30 天前；id=2 保持现在（等同刚命中）
    def _backdate(conn):
        conn.execute("UPDATE memories SET updated_at=datetime('now','-30 days') WHERE id=?",
                     (stale_id,))
    writer5 = store5.writer if hasattr(store5, "writer") else None
    # 直接用 manager 的 writer（store 不暴露 writer 属性时兜底走 mem5）
    (writer5 or mem5.writer).execute(_backdate)
    n = mem5.decay_stale()
    check("衰减：仅未命中记忆被衰减", n == 1, f"n={n}")
    rows = {r["id"]: r["decay"] for r in reader5.query("SELECT id, decay FROM memories")}
    check("衰减：陈年旧事 decay 下降", abs(rows[stale_id] - 0.95) < 1e-9, str(rows))
    check("衰减：刚命中的不动", abs(rows[2] - 1.0) < 1e-9, str(rows))
    # 命中回升与衰减互不抵消：record_hit 刷新 updated_at 后不再衰减
    mem5.record_hit(stale_id)
    check("衰减：命中后再次衰减不动它", mem5.decay_stale() == 0)
    # floor 兜底：把 decay 压到接近 floor，衰减不越界
    def _tofloor(conn):
        conn.execute("UPDATE memories SET decay=0.12, updated_at=datetime('now','-30 days') WHERE id=?",
                     (stale_id,))
    (writer5 or mem5.writer).execute(_tofloor)
    mem5.decay_stale()
    d = reader5.query_one("SELECT decay FROM memories WHERE id=?", (stale_id,))["decay"]
    check("衰减：floor 兜底", d <= 0.1 + 1e-9 and d >= 0.1 - 1e-9, f"decay={d}")
    # 总闸关闭
    cfg5.update({"memory": {"decay": {"enabled": False}}})
    def _reset(conn):
        conn.execute("UPDATE memories SET decay=1.0, updated_at=datetime('now','-30 days')")
    (writer5 or mem5.writer).execute(_reset)
    check("衰减：总闸关闭不衰减", mem5.decay_stale() == 0)

    # ---- 批B（2026-10-01）：decay 豁免 kind='self'——自我记忆靠 recency 直读
    # 注入，不按未命中衰减；普通记忆同一 SQL 里照常衰减 ----
    tmp8 = tempfile.mkdtemp(prefix="aigirl_decay_self_")
    _, mem8, store8, reader8 = _make_world(tmp8)
    store8.insert_fact("普通陈年旧事", 3.0)
    mem8.writer.execute(lambda c: c.execute(
        "INSERT INTO memories (session_id, content, kind, importance, decay) "
        "VALUES (1, '她自己的自我记忆种子', 'self', 3.0, 1.0)"))

    def _backdate_all(conn):
        conn.execute("UPDATE memories SET updated_at=datetime('now','-30 days')")
    mem8.writer.execute(_backdate_all)
    n8 = mem8.decay_stale()
    rows8 = {r["content"]: r["decay"]
             for r in reader8.query("SELECT content, decay FROM memories")}
    check("decay 豁免 kind='self'：仅普通记忆计入衰减条数", n8 == 1, f"n={n8}")
    check("decay 豁免：self 记忆 decay 不动",
          abs(rows8["她自己的自我记忆种子"] - 1.0) < 1e-9, str(rows8))
    check("decay 豁免：普通记忆照常衰减一步",
          abs(rows8["普通陈年旧事"] - 0.95) < 1e-9, str(rows8))
    # 软删除的 self 记忆同样不复活、不衰减（is_deleted=1 本就不在 UPDATE 范围）
    check("decay 豁免：self 行仍为 kind='self' 未被改写",
          reader8.query_one(
              "SELECT kind FROM memories WHERE content='她自己的自我记忆种子'")["kind"]
          == "self")

    # ---- N18（2026-10-06）：kind='self' 排除出检索候选池——自我记忆只走
    # self_injection 独立小节，不再被 retrieve→candidates→curator 挑进通用
    # 记忆段（M 详设 §2.9「不经 curator、不进候选池」后半句落实）----
    tmp9 = tempfile.mkdtemp(prefix="aigirl_self_pool_")
    _, mem9, store9, _ = _make_world(tmp9)
    store9.insert_fact("用户喜欢蓝色", 3.0)
    mem9._insert_self("我最近总想起和他看展的那个下午")
    hits9 = [h["content"] for h in mem9.retrieve("看展")]
    check("N18：self 记忆不进检索候选池",
          "我最近总想起和他看展的那个下午" not in hits9, str(hits9))
    check("N18：普通记忆不受影响", "用户喜欢蓝色" in hits9, str(hits9))
    cand9 = [c["content"] for c in mem9.candidates("看展", limit=12)]
    check("N18：self 记忆不进 curator 粗筛候选",
          "我最近总想起和他看展的那个下午" not in cand9, str(cand9))
    check("N18：普通记忆照常进 curator 粗筛候选", "用户喜欢蓝色" in cand9, str(cand9))
    inj9 = mem9.self_injection()
    check("N18：self_injection 独立小节照常拿到自我记忆",
          "我最近总想起和他看展的那个下午" in inj9, inj9[:120])

    # ---- 关键词（03:25）：写入时 jieba 分词 + 检索命中加权 ----
    tmp6 = tempfile.mkdtemp(prefix="aigirl_kw_")
    _, mem6, store6, reader6 = _make_world(tmp6)
    low_id = mem6._insert("用户周末喜欢去美术馆看画展", 3.0, 1)
    store6.insert_fact("用户养了一只猫", 3.0)                     # 同重要度、无关键词命中
    kw = reader6.query_one("SELECT keywords FROM memories WHERE id=?", (low_id,))["keywords"]
    check("关键词：写入时自动生成", "画展" in kw or "美术馆" in kw, f"kw={kw!r}")
    hits = [h["content"] for h in mem6.retrieve("周末去美术馆看画展怎么样")]
    check("关键词：命中词在检索排序中获得加权", hits and hits[0] == "用户周末喜欢去美术馆看画展",
          str(hits))

    print(f"\n{'=' * 46}\nintimate_memory: {PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
