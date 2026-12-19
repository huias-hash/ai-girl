"""日记/总结 + 亲密度 + 第一次见面注入 单元测试（第十刀）。

运行：python tests/test_diary.py
对照 D 详设 §3.1 与 M 详设 T-01/T-11 的程序层核心：
- D4 幂等（exists 短路 / ON CONFLICT user_edited 不覆盖）
- D3 补写原因=事实；D-02 只追昨天
- D6/D-04 亲密度边界 9/10/29/30/59/60 → access_allowed（注入/查看共用）
- 累计公式：消息加分/每日首次/单日封顶/stage_up 事件/游戏水位线
- D8/D-15 recap 注入权限过滤 + last_injected 防重复 + 截断标记
- N4 手动补写 gen_diary_now：缺失全补/幂等零调用/user_edited 跳过/失败进 missing
- 硬约束 9 / T-01：记忆为空注入"第一次见面"；有记忆不注入
"""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus          # noqa: E402
import db as schema                          # noqa: E402
from persona import PersonaManager, DEFAULT_PERSONA  # noqa: E402
from prompt_builder import PromptBuilder     # noqa: E402
from relationship import RelationshipManager, level_of  # noqa: E402
from diary.manager import DiaryManager       # noqa: E402

PASS = 0
FAIL = 0
NOW = datetime(2026, 9, 3, 20, 0, 0)         # 周四晚 8 点（23:59 之前）


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class RoutingModel:
    """按 system 内容分发回复（日记/日总结/月总结）。

    注意顺序：日总结 prompt 含"日记体"（禁止项），月总结含"第三人称"，
    因此用最独特的短语匹配。
    calls：complete 调用计数——幂等断言的区分器（gen_daily_summary 无 exists
    短路，重跑必打 LLM；行数断言因 exists 短路/upsert 对重跑不敏感）。
    """
    name = "fake"
    calls = 0

    @property
    def model_name(self):
        return "fake"

    async def complete(self, messages, purpose=""):
        self.calls += 1
        system = messages[0]["content"] if messages else ""
        if "月度总结" in system:
            return "这个月你们的关系稳步升温，游戏和日常聊天穿插。"
        if "客观第三人称" in system:
            return "今天双方聊了若干轮，话题围绕工作与游戏，无重大事件。"
        return "今天聊了不少，还一起玩了游戏，我挺开心的。"

    async def _chat_stream(self, messages):
        yield ""


class BrokenModel:
    """恒失败模型：complete 返回空 → DiaryManager._complete 得 None。"""
    name = "broken"
    model_name = "broken"

    async def complete(self, messages, purpose=""):
        return ""

    async def _chat_stream(self, messages):
        yield ""


def make_env():
    tmp = tempfile.mkdtemp(prefix="aigirl_diary_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    events = EventBus(writer, reader)
    personas = PersonaManager(os.path.join(tmp, "personas"), "xiaoying")
    return cfg, writer, reader, events, personas


def make_diary(cfg, writer, reader, events, personas):
    rel = RelationshipManager(cfg, writer, reader, events, personas)
    model = RoutingModel()
    diary = DiaryManager(cfg, writer, reader, events, lambda: model,
                         lambda: model, rel)
    return diary, rel, model


def scalar(reader, sql, params=()):
    row = reader.query_one(sql, params)
    return list(row.values())[0] if row else None


# ----------------------------------------------------------------------
# 1. 亲密度：累计公式 + 边界（D-04）
# ----------------------------------------------------------------------
def test_relationship():
    print("[relationship]")
    cfg, writer, reader, events, personas = make_env()
    rel = RelationshipManager(cfg, writer, reader, events, personas)

    check("初始 L1", rel.level() == 1 and rel.closeness() == 0)
    check("access 矩阵 L1", (not rel.access_allowed("diary"))
          and (not rel.access_allowed("daily")) and (not rel.access_allowed("monthly")))

    # 每日首次 +1.0 + 消息 0.2 → 第一条消息累计 1.2
    events.emit("chat_user", {"message": "在吗"}, session_id=1)
    check("每日首次互动 + 消息加分", abs(rel.closeness() - 1.2) < 1e-6, rel.closeness())
    events.emit("chat_assistant", {"message": "在的"}, session_id=1)
    check("她的回复 +0.1", abs(rel.closeness() - 1.3) < 1e-6, rel.closeness())

    # 边界（直接改库模拟长期积累）
    for closeness, expect_level in ((9, 1), (10, 2), (29, 2), (30, 3), (59, 3), (60, 4)):
        writer.execute(lambda c, cc=closeness: c.execute(
            "UPDATE relationship SET closeness=?", (cc,)))
        check(f"closeness={closeness} → L{expect_level}", rel.level() == expect_level)
    writer.execute(lambda c: c.execute("UPDATE relationship SET closeness=60"))
    check("L4 全放开", rel.access_allowed("diary") and rel.access_allowed("monthly")
          and rel.access_allowed("daily"))

    # 单日封顶
    cfg2, writer2, reader2, events2, personas2 = make_env()
    cfg2.update({"relationship": {"daily_cap": 1.0}})
    rel2 = RelationshipManager(cfg2, writer2, reader2, events2, personas2)
    for _ in range(20):
        events2.emit("chat_user", {"message": "刷屏"}, session_id=1)
    check("单日封顶 daily_cap", rel2.closeness() <= 1.01, rel2.closeness())

    # stage_up 事件 + 游戏水位线
    cfg3, writer3, reader3, events3, personas3 = make_env()
    rel3 = RelationshipManager(cfg3, writer3, reader3, events3, personas3)
    rel3.closeness()  # 先建行（否则 UPDATE 空表无效果）
    writer3.execute(lambda c: c.execute("UPDATE relationship SET closeness=9.9"))
    events3.emit("chat_user", {"message": "升温"}, session_id=1)  # 9.9+1+0.2 > 10 → acquaintance
    ev = reader3.query_one("SELECT type FROM events WHERE type='stage_up'")
    check("晋级写 stage_up 事件", ev is not None)
    before = rel3.closeness()
    writer3.execute(lambda c: c.execute(
        "INSERT INTO events (type, importance, payload) VALUES ('game_end', 3, '{}')"))
    rel3.process_game_events()
    check("game_end 水位线补算 +0.5", abs(rel3.closeness() - (before + 0.5)) < 1e-6)
    rel3.process_game_events()
    check("水位线防重复结算", abs(rel3.closeness() - (before + 0.5)) < 1e-6)


# ----------------------------------------------------------------------
# 2. 日记/总结：幂等、补写、月总结、注入、聊天回顾
# ----------------------------------------------------------------------
def test_diary():
    print("[diary]")
    cfg, writer, reader, events, personas = make_env()
    diary, rel, model = make_diary(cfg, writer, reader, events, personas)
    events.emit("chat_user", {"message": "今天好累"}, session_id=1)
    events.emit("chat_assistant", {"message": "抱抱"}, session_id=1)

    yesterday = (NOW - timedelta(days=1)).strftime("%Y-%m-%d")

    # D1：素材不含 messages 原文
    facts = diary._facts_prompt(yesterday, 0, None)
    check("素材不含 messages 原文（D1）", "今天好累" not in facts and "抱抱" not in facts)

    # 生成 + exists 短路（D4）
    body = asyncio.run(diary.gen_diary(yesterday))
    check("日记生成", body and "挺开心" in body, str(body))
    check("exists 短路不重写", asyncio.run(diary.gen_diary(yesterday)) is None
          and scalar(reader, "SELECT COUNT(*) FROM diary") == 1)
    check("非补写 is_supplement=0", scalar(reader,
          "SELECT is_supplement FROM diary") == 0)

    # user_edited 保护（D-17）
    diary.update_diary(scalar(reader, "SELECT id FROM diary"), "用户改过的日记")
    asyncio.run(diary.gen_daily_summary(yesterday))
    asyncio.run(diary.gen_diary((NOW - timedelta(days=2)).strftime("%Y-%m-%d")))
    row = reader.query_one("SELECT body_first_person, user_edited, version FROM diary "
                           "WHERE diary_date=?", (yesterday,))
    check("user_edited=1 自动生成不覆盖", row["user_edited"] == 1
          and row["body_first_person"] == "用户改过的日记")

    # 补写（D-02/D3）：只追昨天、is_supplement=1、rationale 是事实
    cfg2, writer2, reader2, events2, personas2 = make_env()
    diary2, _, _ = make_diary(cfg2, writer2, reader2, events2, personas2)
    asyncio.run(diary2.catchup(NOW))
    row2 = reader2.query_one("SELECT is_supplement, rationale FROM diary")
    check("启动补写昨天 is_supplement=1", row2 and row2["is_supplement"] == 1)
    check("补写原因=事实（D3）", row2 and "昨天全天未运行" in (row2["rationale"] or ""))
    check("只追 1 天（D-02）", scalar(reader2, "SELECT COUNT(*) FROM diary") == 1)
    check("last_diary_run 记账", diary2._setting("last_diary_run") == yesterday)
    asyncio.run(diary2.catchup(NOW))
    check("补写幂等：重启不重复", scalar(reader2, "SELECT COUNT(*) FROM diary") == 1)

    # 月总结消费日总结（D-12）
    asyncio.run(diary2.gen_daily_summary(yesterday))
    body_m = asyncio.run(diary2.gen_monthly_summary(yesterday[:8] + "01"))
    check("月总结生成", body_m and "稳步升温" in body_m)
    check("月总结落 summaries", scalar(reader2,
          "SELECT COUNT(*) FROM summaries WHERE type='monthly'") == 1)

    # recap 注入：权限过滤 + last_injected（D8/D-15）
    cfg3, writer3, reader3, events3, personas3 = make_env()
    diary3, rel3, _ = make_diary(cfg3, writer3, reader3, events3, personas3)
    asyncio.run(diary3.gen_daily_summary(yesterday))
    check("L1 无注入（权限不足整段过滤）", diary3.recap_for_inject() == "")
    check("L1 问日记 → 婉拒事实", "婉拒" in diary3.diary_chat_context("昨天日记写了什么"))
    writer3.execute(lambda c: c.execute("UPDATE relationship SET closeness=20"))  # L2
    recap = diary3.recap_for_inject()
    check("L2 注入日总结", "客观回顾" in recap and "无重大事件" in recap, recap[:60])
    check("L2 不注入月总结（L3+）", "整月" not in recap)
    check("last_injected 防重复（D-15）", diary3.recap_for_inject() == "")
    writer3.execute(lambda c: c.execute("UPDATE relationship SET closeness=60"))  # L4
    asyncio.run(diary3.gen_monthly_summary(yesterday[:8] + "01"))
    recap4 = diary3.recap_for_inject()
    check("L3+ 月总结注入", "整月" in recap4)

    # 聊天问日记：三路一致（D-11/D-04 边界：diary=L4，daily=L2+）
    cfg4, writer4, reader4, events4, personas4 = make_env()
    diary4, _, _ = make_diary(cfg4, writer4, reader4, events4, personas4)
    asyncio.run(diary4.gen_diary(yesterday))
    asyncio.run(diary4.gen_daily_summary(yesterday))
    check("L1 也不给正文", "不够熟" in diary4.diary_chat_context("看看你的日记"))
    writer4.execute(lambda c: c.execute("UPDATE relationship SET closeness=35"))  # L3
    ctx3 = diary4.diary_chat_context("昨天日记写了什么")
    # D 详设 §1.2 表与 §2.8/D-04 冲突，按 §2.8 落地：L3 拒完整日记、给日总结概要
    check("L3 → 日总结概要而非日记正文", "客观上发生了什么" in ctx3
          and "挺开心" not in ctx3, ctx3[:80])
    writer4.execute(lambda c: c.execute("UPDATE relationship SET closeness=60"))  # L4
    ctx4 = diary4.diary_chat_context("昨天日记写了什么")
    check("L4 → 完整日记正文", "挺开心" in ctx4)
    check("无关消息 → None", diary4.diary_chat_context("今天天气不错") is None)

    # 面板 CRUD + 软删溯源（T-D7）
    did = scalar(reader4, "SELECT id FROM diary")
    check("update user_edited", diary4.update_diary(did, "改后正文"))
    check("delete 软删", diary4.delete_diary(did)
          and scalar(reader4, "SELECT COUNT(*) FROM diary WHERE is_deleted=0") == 0)
    check("diary_deleted 事件可溯源",
          reader4.query_one("SELECT id FROM events WHERE type='diary_deleted'") is not None)


# ----------------------------------------------------------------------
# 3. 每日锚点（N1 根治）：bind_daily 触发生成 / 失败不写标记次日重试 /
#    catchup 补总结——旧链路要求周期恰好落进 23:59 分钟窗口（命中率约 1/15），
#    真实库 summaries 长期 0 行、月总结结构性不可能
# ----------------------------------------------------------------------
def test_daily_anchor():
    print("[daily_anchor]")
    from proactive.loop import ProactiveLoop     # noqa: E402
    from app import tasks                        # noqa: E402

    async def fire(loop, when):
        for fn in list(loop._daily_fns):         # 照 loop.py:84-88 周期派发方式触发
            fn(when)
        while tasks._TASKS:                      # 排干 on_cycle 火后不管的后台任务
            await asyncio.sleep(0.01)

    # --- 断言一：bind_daily 每日锚点触发生成（修复①） ---
    cfg, writer, reader, events, personas = make_env()
    diary, _, model = make_diary(cfg, writer, reader, events, personas)
    loop = ProactiveLoop(cfg, writer, reader, None, events, personas,
                         lambda: model, lambda: False, lambda t, p: None)
    loop.bind_daily(diary.on_cycle)
    check("bind_daily 注册 diary.on_cycle（D2 唯一每日调度源）",
          diary.on_cycle in loop._daily_fns)

    asyncio.run(fire(loop, datetime(2026, 9, 3, 23, 59, 0)))
    check("锚点到点：日总结落 summaries", scalar(reader,
          "SELECT COUNT(*) FROM summaries WHERE type='daily' "
          "AND summary_date='2026-09-03'") == 1)
    check("锚点到点：日记落 diary", scalar(reader,
          "SELECT COUNT(*) FROM diary WHERE diary_date='2026-09-03'") == 1)
    check("双落库才记完成标记", diary._setting("last_diary_run") == "2026-09-03")

    calls_before = model.calls
    asyncio.run(fire(loop, datetime(2026, 9, 3, 23, 59, 30)))
    check("完成标记幂等：当晚不重跑（模型零调用；行数对重跑不敏感，计数才有区分力）",
          model.calls == calls_before
          and scalar(reader, "SELECT COUNT(*) FROM diary") == 1)

    calls_before = model.calls
    asyncio.run(fire(loop, datetime(2026, 9, 4, 0, 14, 0)))   # 次日 00:14：锚点仍=09-03 且已完成
    check("次日 00:14 锚点已记账不重跑（模型零调用）",
          model.calls == calls_before
          and scalar(reader, "SELECT COUNT(*) FROM diary") == 1)

    # 月末锚点：日总结已量产 → 月总结结构性解锁（旧链路 dailies 恒空，:200-201 必返 None）
    asyncio.run(fire(loop, datetime(2026, 9, 30, 23, 59, 0)))
    check("月末锚点：当天日记+日总结齐落",
          scalar(reader, "SELECT COUNT(*) FROM diary WHERE diary_date='2026-09-30'") == 1
          and scalar(reader, "SELECT COUNT(*) FROM summaries WHERE type='daily' "
                     "AND summary_date='2026-09-30'") == 1)
    check("月末锚点：月总结消费日总结生成", scalar(reader,
          "SELECT COUNT(*) FROM summaries WHERE type='monthly' "
          "AND summary_date='2026-09-01'") == 1)

    # --- 断言二：失败不写标记 → 次日自动重试（修复③） ---
    cfg2, writer2, reader2, events2, personas2 = make_env()
    diary2, _, model2 = make_diary(cfg2, writer2, reader2, events2, personas2)
    loop2 = ProactiveLoop(cfg2, writer2, reader2, None, events2, personas2,
                          lambda: model2, lambda: False, lambda t, p: None)
    loop2.bind_daily(diary2.on_cycle)
    diary2.cheap_model_getter = lambda: BrokenModel()
    asyncio.run(fire(loop2, datetime(2026, 9, 3, 23, 59, 0)))
    check("失败不落库", scalar(reader2, "SELECT COUNT(*) FROM diary") == 0
          and scalar(reader2, "SELECT COUNT(*) FROM summaries") == 0)
    check("失败不写完成标记（旧 :241 无条件写）", diary2._setting("last_diary_run") is None)
    diary2.cheap_model_getter = lambda: model2                 # 当晚模型已恢复
    calls2_before = model2.calls
    asyncio.run(fire(loop2, datetime(2026, 9, 3, 23, 59, 30)))
    check("失败退避：模型已恢复仍被同日拦截（好模型零调用+双表 0 行，防每 15min 反复打 LLM）",
          model2.calls == calls2_before
          and scalar(reader2, "SELECT COUNT(*) FROM diary") == 0
          and scalar(reader2, "SELECT COUNT(*) FROM summaries") == 0
          and diary2._setting("last_diary_run") is None)
    asyncio.run(fire(loop2, datetime(2026, 9, 4, 0, 14, 0)))   # 次日：锚点仍=09-03 → 重试
    check("次日自动重试成功（日记+日总结齐落）",
          scalar(reader2, "SELECT COUNT(*) FROM diary WHERE diary_date='2026-09-03'") == 1
          and scalar(reader2, "SELECT COUNT(*) FROM summaries WHERE type='daily' "
                     "AND summary_date='2026-09-03'") == 1)
    check("重试成功后补记账", diary2._setting("last_diary_run") == "2026-09-03")

    # --- 断言三：catchup 补总结（修复②） ---
    cfg3, writer3, reader3, events3, personas3 = make_env()
    diary3, _, _ = make_diary(cfg3, writer3, reader3, events3, personas3)
    asyncio.run(diary3.catchup(NOW))
    check("catchup 补昨天日记（既有行为不回退）", scalar(reader3,
          "SELECT COUNT(*) FROM diary WHERE diary_date='2026-09-02' "
          "AND is_supplement=1") == 1)
    check("catchup 补昨天日总结", scalar(reader3,
          "SELECT COUNT(*) FROM summaries WHERE type='daily' "
          "AND summary_date='2026-09-02'") == 1)
    check("catchup 双落库才记账", diary3._setting("last_diary_run") == "2026-09-02")


# ----------------------------------------------------------------------
# 4. 手动补写今天/昨天（N4）：缺失全补 / 幂等已有零调用 / user_edited 跳过 /
#    LLM 失败进 missing——gen_daily_summary 无短路且 upsert 无条件覆盖，
#    gen_diary_now 必须先查重才算"只补缺失"，行数断言不敏感、模型计数才有区分力
# ----------------------------------------------------------------------
def test_diary_now():
    print("[diary_now]")
    today = datetime.now().strftime("%Y-%m-%d")
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    # 空库：今天+昨天的日记与日总结全部补齐（4 篇 = 4 次模型调用）
    cfg, writer, reader, events, personas = make_env()
    diary, _, model = make_diary(cfg, writer, reader, events, personas)
    events.emit("chat_user", {"message": "今天聊了好多"}, session_id=1)
    result = asyncio.run(diary.gen_diary_now())
    check("空库全补：4 篇新写", sorted(result["written"]) == sorted(
        [f"{today} 日记", f"{today} 日总结",
         f"{yesterday} 日记", f"{yesterday} 日总结"]), str(result))
    check("补写标记 is_supplement=1", scalar(reader,
          "SELECT COUNT(*) FROM diary WHERE is_supplement=1") == 2)
    check("日总结落库 2 行", scalar(reader,
          "SELECT COUNT(*) FROM summaries WHERE type='daily'") == 2)
    check("模型调用恰 4 次", model.calls == 4, model.calls)

    # 幂等：全齐再跑，一概不碰（模型零调用；行数对重跑不敏感，计数才有区分力）
    calls_before = model.calls
    result2 = asyncio.run(diary.gen_diary_now())
    check("幂等：全齐时模型零调用且双列表空", model.calls == calls_before
          and result2["written"] == [] and result2["missing"] == [], str(result2))
    check("幂等：行数不变", scalar(reader, "SELECT COUNT(*) FROM diary") == 2
          and scalar(reader, "SELECT COUNT(*) FROM summaries WHERE type='daily'") == 2)

    # user_edited 保护：删今天两篇制造部分缺失，昨天日记已被用户编辑 → 跳过不覆盖
    did = scalar(reader, "SELECT id FROM diary WHERE diary_date=?", (yesterday,))
    diary.update_diary(did, "用户改过的日记")
    writer.execute(lambda c: c.execute("DELETE FROM diary WHERE diary_date=?", (today,)))
    writer.execute(lambda c: c.execute(
        "DELETE FROM summaries WHERE summary_date=?", (today,)))
    result3 = asyncio.run(diary.gen_diary_now())
    check("user_edited 日记跳过：不覆盖不打 LLM 不进双列表",
          scalar(reader, "SELECT body_first_person FROM diary WHERE diary_date=?",
                 (yesterday,)) == "用户改过的日记"
          and f"{yesterday} 日记" not in result3["written"]
          and f"{yesterday} 日记" not in result3["missing"])
    check("部分缺失只补今天两篇", len(result3["written"]) == 2
          and model.calls - calls_before == 2, str(result3))

    # LLM 失败（模型未配/挂）：written 空、missing 列全缺项（前端"失败原因"数据源）
    cfg2, writer2, reader2, events2, personas2 = make_env()
    diary2, _, _ = make_diary(cfg2, writer2, reader2, events2, personas2)
    diary2.cheap_model_getter = lambda: BrokenModel()
    result4 = asyncio.run(diary2.gen_diary_now())
    check("LLM 全失败：written 空 missing 4 项", result4["written"] == []
          and len(result4["missing"]) == 4, str(result4))
    check("LLM 全失败：零落库", scalar(reader2, "SELECT COUNT(*) FROM diary") == 0
          and scalar(reader2, "SELECT COUNT(*) FROM summaries") == 0)


# ----------------------------------------------------------------------
# 5. 第一次见面注入（硬约束 9 / T-01）
# ----------------------------------------------------------------------
def test_first_meeting():
    print("[first_meeting]")
    cfg, writer, reader, events, personas = make_env()
    pb = PromptBuilder(cfg, personas)
    msgs = pb.build("你好", [], memories_injection="", past="")
    sys_text = msgs[0]["content"]
    check("记忆为空注入第一次见面（T-01）", "第一次见面" in sys_text
          and DEFAULT_PERSONA["first_meeting"][:8] in sys_text)
    msgs2 = pb.build("你好", [], memories_injection="- 用户喜欢猫", past="")
    check("有记忆不注入", "第一次见面" not in msgs2[0]["content"])
    # 角色字段可自定义（约束 1）
    personas.update({"first_meeting": "自定义见面背景：你们是老同学。"})
    msgs3 = pb.build("你好", [], memories_injection="", past="")
    check("first_meeting 可自定义", "老同学" in msgs3[0]["content"])


# ----------------------------------------------------------------------
def main():
    test_relationship()
    test_diary()
    test_daily_anchor()
    test_diary_now()
    test_first_meeting()
    print(f"\n===== diary: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
