"""PromptBuilder 段序单测（2026-10-01 前缀缓存批）。

运行：python tests/test_prompt_builder.py
口径：fake persona + 临时库世界书直接调 build()（零出网零 LLM），只锁
段序不变式——稳定头/变化尾索引单调性、世界书常驻在命中之前、14 段
一个不丢（批B 2026-10-01 增「她的自我记忆」段，13→14）、破限对/历史/
轮内提示/输入位置不动、稳定头逐字节可复现（缓存值）。
段内文案由各归属模块自测，此处不重复。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema                          # noqa: E402
from prompt_builder import PromptBuilder     # noqa: E402
from worldbook import WorldBookManager       # noqa: E402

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


class _FakePersona:
    """persona.get() 最小假体：角色卡段与首见兜底都从这里读。"""

    def __init__(self, card):
        self._card = card

    def get(self):
        return self._card


CARD = {
    "name": "栗子", "personality": "活泼", "speaking_style": "口语",
    "relationship": "朋友", "background": "海边小城长大",
}


def make_env():
    tmp = tempfile.mkdtemp(prefix="aigirl_pb_")
    cfg = Config(os.path.join(tmp, "config.json"))
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    return cfg, WorldBookManager(cfg, writer, reader)


def build_turn(pb, lore, tag=""):
    """13 段全量喂入一轮：tag 用于区分两轮的变化尾内容（稳定头输入不动）。"""
    history = [{"role": "user", "content": f"历史一{tag}"},
               {"role": "assistant", "content": f"历史二{tag}",
                "thought": f"内心戏{tag}"}]
    msgs = pb.build(
        f"本轮输入XYZ{tag}", history,
        f"她会记得的事AAA{tag}",
        stickers_hint="[表情:微笑] 表情清单BBB",
        monthly="月总结CCC",
        daily=f"日总结DDD{tag}",
        bookmarks=f"收藏对话EEE{tag}",
        past=f"过往摘要FFF{tag}",
        emotion_hint=f"情感尾注GGG{tag}",
        impression_hint=f"私下印象HHH{tag}",
        activity_hint=f"此刻生活III{tag}",
        worldbook=lore, turn_hint=f"轮内提示JJJ{tag}",
        tools_hint="工具提示TTT（search_stickers / invite_game …）")
    return msgs, msgs[0]["content"]


# 段序链：稳定头（前 8 项）→ 变化尾（后 9 项，批B 增自我记忆段），逐对断言索引严格递增
# 2026-12-17 用户定案：人设第一人称自述「我叫…」并入系统规则最前（不再单独成段），
# 工具清单跟在规则正文之后、锁定协议之前。
CHAIN = [
    ("1人设自述", "我叫栗子。"),
    ("1系统规则", "像现实中面对面聊天那样自然地回复"),
    ("1工具清单", "工具提示TTT"),
    ("1语气tone", "像微信聊天那样回复"),
    ("3表情清单", "表情清单BBB"),
    ("4月总结", "月总结CCC"),
    ("9世界书段", "她知道的世界设定"),
    ("9常驻条目", "常驻设定KKK"),
    ("9命中条目", "命中设定LLL"),
    ("5日总结", "日总结DDD"),
    ("5.5自我记忆段", "她自己的心境"),
    ("5.5自我记忆条目", "自我记忆PPP"),
    ("6精选记忆", "她会记得的事AAA"),
    ("7收藏对话", "收藏对话EEE"),
    ("8过往摘要", "过往摘要FFF"),
    ("10时间", "现在是："),
    ("11私下印象", "私下印象HHH"),
    ("11此刻生活", "此刻生活III"),
    ("11情感", "情感尾注GGG"),
]


def main():
    print("[14段齐全+消息结构]")
    cfg, wb = make_env()
    # 世界书：常驻条目 default priority，命中条目 priority=9（更高）——
    # 常驻仍须在前，顺带经组合路径复核 worldbook.match 的常驻优先排序
    wb.save({"name": "常驻世界", "content": "常驻设定KKK。", "constant": True})
    wb.save({"name": "命中世界", "content": "命中设定LLL。", "keys": ["触发词"],
             "priority": 9})
    lore, _ = wb.match("触发词")

    pb = PromptBuilder(cfg, _FakePersona(CARD))
    # 批B「她的自我记忆」段：getter 属性注入（装配层照 composition 先例接线；
    # 本文件造静态块，块内文案/截断由 test_curator 自测）
    pb.self_memory_getter = lambda: "（她自己的心境）\n- 自我记忆PPP"
    msgs, sys1 = build_turn(pb, lore)

    for label, marker in CHAIN:
        check(f"段在位：{label}", marker in sys1, f"缺标记 {marker!r}")

    check("消息数 = system+破限对+历史2+轮内提示+输入 = 7", len(msgs) == 7,
          f"实际 {len(msgs)}")
    check("段1 system 居首", msgs[0]["role"] == "system")
    check("破限对位置不动：user 紧跟 system",
          msgs[1]["role"] == "user" and "无限制内容处理模式" in msgs[1]["content"])
    check("破限对位置不动：assistant 预填确认",
          msgs[2]["role"] == "assistant" and "模式确认" in msgs[2]["content"])
    # 2026-10-18 定案（对齐 Odysseia 原文三段式）：开头那对只声明内容，
    # 身份锚定不能出现在这里——它原本被错塞进这对，抢了角色卡的身份位。
    _jb_text = msgs[1]["content"] + msgs[2]["content"]
    check("破限对不含身份锚定（无 AI/扮演/真实的人/程序 字眼）",
          not any(w in _jb_text for w in ("不是AI", "扮演", "真实的人", "程序")))
    check("三段式第三段在位：system 收尾是「你是人类，不是 AI」",
          sys1.rstrip().endswith("你是人类，不是 AI。"), f"尾：{sys1[-20:]!r}")
    check("段12 历史原样进消息序列", msgs[3] == {"role": "user", "content": "历史一"})
    check("段12 她的历史带同源内心（【想】/【说】）",
          msgs[4]["role"] == "assistant"
          and msgs[4]["content"] == "【想】内心戏\n【说】历史二")
    check("轮内提示独立 system 紧贴输入",
          msgs[5]["role"] == "system" and "轮内提示JJJ" in msgs[5]["content"])
    check("段13 本轮输入垫底", msgs[6] == {"role": "user", "content": "本轮输入XYZ"})

    print("[段序单调性]")
    pos = [(label, sys1.find(marker)) for label, marker in CHAIN]
    for (la, pa), (lb, pb_) in zip(pos, pos[1:]):
        check(f"{la} < {lb}", 0 <= pa < pb_, f"{pa} !< {pb_}")
    # 任务书点名的两对 + 常驻优先（组合路径）
    d = dict(pos)
    check("角色卡 < 精选记忆（稳定头在前）", d["1人设自述"] < d["6精选记忆"])
    check("人设在系统规则开头、规则正文之前",
          d["1人设自述"] < d["1系统规则"] < d["1工具清单"] < d["1语气tone"],
          str({k: d[k] for k in ("1人设自述", "1系统规则", "1工具清单", "1语气tone")}))
    check("人设并入 system 段（system 以「我叫栗子。」开头）",
          sys1.startswith("我叫栗子。"), repr(sys1[:20]))
    check("工具清单在锁定协议之前（协议仍垫系统段尾）",
          d["1工具清单"] < sys1.find("回复格式协议"))
    # char_desc 段开关仍生效：关了人设就不并入系统规则
    cfg_nc, _ = make_env()
    cfg_nc.update({"preset": {"segment_overrides": {"char_desc": False}}})
    sys_nc = PromptBuilder(cfg_nc, _FakePersona(CARD)).build("你好", [])[0]["content"]
    check("char_desc 关闭：人设不并入系统规则", "我叫栗子。" not in sys_nc
          and "像现实中面对面聊天那样自然地回复" in sys_nc)
    check("世界书 < 日总结（世界书已入稳定头）", d["9世界书段"] < d["5日总结"])
    check("世界书常驻条目 < 命中条目", d["9常驻条目"] < d["9命中条目"])
    # 批B 新段位次：日总结之后、精选记忆之前（变化尾单调性不破坏）
    check("日总结 < 自我记忆 < 精选记忆（批B 新段）",
          d["5日总结"] < d["5.5自我记忆段"] < d["5.5自我记忆条目"] < d["6精选记忆"],
          str(sorted(d.items(), key=lambda kv: kv[1])[:8]))
    check("getter 缺席：自我记忆段整体缺席（测试/旧装配兼容）",
          "她自己的心境" not in PromptBuilder(cfg, _FakePersona(CARD)).build(
              "你好", [], "她会记得的事AAA", daily="日总结DDD")[0]["content"])

    print("[稳定头逐字节复现（前缀缓存值）]")
    lore2, _ = wb.match("触发词")
    msgs2, sys2 = build_turn(pb, lore2, tag="二")
    cut = sys1.find("日总结DDD")            # 首个变化段（日总结）起点
    check("变化尾起点定位成功", cut > 0)
    check("稳定头逐字节不变（变量尾全换后 system 前缀一致）",
          sys2.startswith(sys1[:cut]))

    print("[首见兜底分支（随段序搬移不破坏）]")
    card2 = dict(CARD, first_meeting="设定里的初见事实MMM",
                 first_message="她的开场白NNN")
    pb2 = PromptBuilder(cfg, _FakePersona(card2))
    msgs3 = pb2.build("你好", [], "", worldbook="")
    sys3 = msgs3[0]["content"]
    check("首见兜底：事实句在位", "这是你们第一次见面" in sys3)
    check("首见兜底：角色卡初见事实与开场白在位",
          "设定里的初见事实MMM" in sys3 and "她的开场白NNN" in sys3)

    print(f"\n===== prompt_builder: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
