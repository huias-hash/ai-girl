"""世界书单元测试（W 详设 M-01~M-12 程序层核心）。

运行：python tests/test_worldbook.py
覆盖：any/all/regex 匹配、大小写、常驻、概率、冷却、防递归、selective、
同内容去重、排序（position→anchor→priority→order）、预算裁剪与 min_reserve、
MAX_HITS、命中统计、CRUD 校验、ST 导入映射与导出回环。
"""
import asyncio
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from worldbook import WorldBookManager, WorldBookError  # noqa: E402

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


def make_env():
    tmp = tempfile.mkdtemp(prefix="aigirl_wb_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    return cfg, writer, reader, WorldBookManager(cfg, writer, reader)


def add(wb, name, content, keys=None, **kw):
    return wb.save({"name": name, "content": content, "keys": keys or [], **kw})


def main():
    print("[match]")
    cfg, writer, reader, wb = make_env()
    add(wb, "生日", "用户的生日是5月20日。", ["生日", "birthday"])
    add(wb, "猫", "用户养了一只叫团子的猫。", ["猫", "团子"])
    text, trace = wb.match("还记得我的生日吗？")
    check("ANY 任一命中", "5月20日" in text and "团子" not in text)
    check("trace 记录命中", any(t["name"] == "生日" and t["injected"] for t in trace))

    text2, _ = wb.match("随便聊聊")
    check("无关键词不触发（触发才占 token）", text2 == "")

    # ALL 模式
    add(wb, "游戏+周末", "用户喜欢在周末打游戏。", ["游戏", "周末"], match_mode="all")
    check("ALL 部分命中不触发", "周末打游戏" not in wb.match("我们打游戏吧")[0])
    check("ALL 全部命中触发", "周末打游戏" in wb.match("周末一起打游戏吗")[0])

    # REGEX
    add(wb, "时间正则", "用户提到具体时间时在聊安排。", [],
        match_mode="regex", regex_source=r"\d{1,2}[点:：]\d{0,2}")
    check("REGEX 命中", "聊安排" in wb.match("明天3点见")[0])
    check("REGEX 不中", wb.match("明天见")[0] == "")
    try:
        add(wb, "坏正则", "x", [], match_mode="regex", regex_source="([a-z")
        check("坏正则保存被拦", False)
    except WorldBookError:
        check("坏正则保存被拦（E-W-116）", True)

    # 大小写
    add(wb, "Case", "CASE SENSITIVE ENTRY.", ["HELLO"], case_sensitive=True)
    check("区分大小写不中", wb.match("hello there")[0] == "")
    check("区分大小写命中", "CASE SENSITIVE" in wb.match("say HELLO now")[0])

    # 常驻
    add(wb, "基石", "世界观：这是一座海边小城。", [], constant=True)
    check("constant 恒注入", "海边小城" in wb.match("你好")[0])

    # 概率 0 恒不触发（constant 基石常在，只断言本条内容不出现）
    add(wb, "零概率", "这条永远不出现。", ["触发词"], probability=0)
    check("概率=0 恒不触发", "永远不出现" not in wb.match("触发词看看")[0])

    # 冷却
    add(wb, "冷却条目", "冷却中的知识。", ["冷却词"], cooldown_sec=3600)
    first = wb.match("冷却词测试")[0]
    check("命中后进入冷却", "冷却中的知识" in first
          and "冷却中的知识" not in wb.match("冷却词再来一次")[0])

    print("[order/budget]")
    cfg2, writer2, reader2, wb2 = make_env()
    cfg2.update({"worldbook": {"budget_chars": 60, "min_reserve": True}})
    wb2.cfg = cfg2
    add(wb2, "低优先", "低" * 50, ["低"], priority=1)
    add(wb2, "高优先", "高" * 50, ["高"], priority=9)
    add(wb2, "中优先", "中" * 50, ["中"], priority=5)
    text3, trace3 = wb2.match("低 高 中 一起出现")
    check("预算裁剪保高弃低", "高" in text3 and text3.count("高") >= 1 and "低低" not in text3.replace("低高", ""))
    check("被裁条目 trace 标记 quota", any(t["name"] == "低优先" and not t["injected"]
                                        and t["reason"] == "quota" for t in trace3))

    # min_reserve：预算=0 也保 1 条
    cfg2.update({"worldbook": {"budget_chars": 0, "min_reserve": True}})
    text3b, _ = wb2.match("高")
    check("min_reserve 保底 1 条", "高" in text3b or len(text3b) > 0)

    # 排序：anchor + priority
    cfg3, writer3, reader3, wb3 = make_env()
    add(wb3, "甲", "甲设定。", ["共同"], anchor="before_user", priority=1)
    add(wb3, "乙", "乙设定。", ["共同"], anchor="before_char", priority=1)
    t4, _ = wb3.match("共同出现")
    check("anchor 排序 before_char 在前", t4.index("乙") < t4.index("甲"))

    # 常驻优先（2026-10-01 前缀缓存批）：常驻条目恒在命中条目之前——
    # 常驻部分逐轮不变，先出才能保住 system 前缀缓存；组内排序语义不变
    cfg5, writer5, reader5, wb5 = make_env()
    add(wb5, "高优命中", "命中内容甲甲甲。", ["触发词"], priority=9)
    add(wb5, "常驻基石", "常驻内容乙乙乙。", constant=True)
    t7, _ = wb5.match("触发词")
    check("常驻优先：命中 priority 更高仍排常驻后",
          t7.index("常驻内容乙乙乙") < t7.index("命中内容甲甲甲"))
    cfg6, writer6, reader6, wb6 = make_env()
    add(wb6, "先入库命中", "命中内容丙丙丙。", ["触发词"])
    add(wb6, "后入库常驻", "常驻内容丁丁丁。", constant=True)
    t8, _ = wb6.match("触发词")
    check("常驻优先：全默认按入库序命中仍排常驻后",
          t8.index("常驻内容丁丁丁") < t8.index("命中内容丙丙丙"))

    # 防递归 + selective（M-07：关键词与其他命中条目重叠）
    cfg4, writer4, reader4, wb4 = make_env()
    add(wb4, "源头", "这个条目内容里提到递归诱饵。", ["源头"], exclude_recursion=True)
    add(wb4, "诱饵", "递归诱饵的条目不该被注入。", ["递归诱饵"], exclude_recursion=True)
    t5, tr5 = wb4.match("源头 递归诱饵")
    check("防递归：命中点在已注入内容内被拦", "不该被注入" not in t5
          and any(t["name"] == "诱饵" and t["reason"] == "recursion" for t in tr5))
    add(wb4, "甲源", "甲的设定内容。", ["甲"])
    add(wb4, "甲选", "甲被选择性触发，本条不该出现。", ["甲"], selective=True)
    t6, tr6 = wb4.match("甲")
    check("selective：关键词已被其他命中覆盖则跳过", "本条不该出现" not in t6
          and any(t["name"] == "甲选" and t["reason"] == "selective" for t in tr6))

    # 命中统计
    row = reader4.query_one("SELECT hit_count FROM worldbook_entries WHERE name='甲源'")
    check("hit_count 累计", row and row["hit_count"] >= 1)

    print("[crud/import]")
    try:
        wb.save({"name": "无关键词", "content": "x", "keys": []})
        check("非常驻无关键词被拦", False)
    except WorldBookError:
        check("非常驻无关键词被拦", True)
    try:
        wb.save({"name": "", "content": "x", "keys": ["a"]})
        check("空名称被拦", False)
    except WorldBookError:
        check("空名称被拦", True)

    st = """{"entries": {"0": {"uid": 0, "key": ["魔法"], "content": "这个世界有魔法。",
        "enabled": true, "constant": false, "insertion_order": 3, "position": 1,
        "extensions": {"probability": 50, "useProbability": true, "scan_depth": 7}},
        "1": {"uid": 1, "key": [], "content": "", "enabled": true}}}"""
    stats = wb.import_st(st)
    check("ST 导入计数", stats["imported"] == 1 and stats["skipped"] == 1, str(stats))
    row = reader.query_one("SELECT * FROM worldbook_entries WHERE name LIKE '%魔法%'")
    check("ST 字段映射", row and row["priority"] == 3 and row["injection_position"] == 1
          and abs(row["probability"] - 0.5) < 1e-6 and row["scan_depth"] == 7)
    try:
        wb.import_st("{broken json")
        check("坏 JSON 整体拒入", False)
    except WorldBookError:
        check("坏 JSON 整体拒入", True)
    exported = wb.export()
    check("导出可再解析", '"entries"' in exported and "魔法" in exported)

    # 软删除（2026-09-09 体检整改，铁律 15）：删后双端不可见但物理保留
    del_id = wb.save({"name": "待删条目", "content": "已删除内容XYZ",
                      "keys": ["待删"], "enabled": 1})
    check("删除返回 True", wb.delete(del_id) is True)
    check("重复删除返回 False", wb.delete(del_id) is False)
    check("删除后列表不可见",
          all(r["id"] != del_id for r in wb.list_entries()))
    hit2, trace2 = wb.match("待删")
    check("删除后不再注入", "已删除内容XYZ" not in hit2
          and all(t["name"] != "待删条目" for t in trace2))
    row = reader.query_one(
        "SELECT is_deleted FROM worldbook_entries WHERE id=?", (del_id,))
    check("物理保留 is_deleted=1", row and row["is_deleted"] == 1)
    check("导出不含已删条目", "待删条目" not in wb.export())

    print(f"\n===== worldbook: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
