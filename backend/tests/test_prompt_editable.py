# -*- coding: utf-8 -*-
"""长对话锚点 + 可编辑提示词 + 世界书最新一对（2026-12-12 批A1/A2/A3）。

运行：python tests/test_prompt_editable.py
口径：
- A1 长对话锚点：历史条数到阈值才出现，位置在**历史之后、本轮 user 之前**；
  短历史不出现；文案/阈值/开关可覆盖；默认正文不堆「不要 / 禁止」排比。
- A2 世界书：只扫「本轮 + 她最近一条文本回复」；旧关键词退到 5 条前就不该命中；
  批D 新追加语音行不参战，老的「就地翻转」语音行仍可兜底；图片-only 用最近用户文本兜底。
- A3 PromptStore：文件覆盖 > 默认；空文本 = 恢复默认；锁定协议段拒绝保存；
  tone 覆盖与恢复默认回到预设自带 tone；预览含锁定协议。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import prompts_defaults as DEFAULTS          # noqa: E402
from app import chat_pipeline                # noqa: E402
from config import Config                    # noqa: E402
from prompt_builder import PromptBuilder     # noqa: E402
from prompt_store import PromptStore         # noqa: E402
import presets                               # noqa: E402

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
    def get(self):
        return {"name": "栗子", "personality": "活泼", "speaking_style": "口语"}


def make_env():
    tmp = tempfile.mkdtemp(prefix="aigirl_pe_")
    cfg = Config(os.path.join(tmp, "config.json"))
    return cfg, PromptStore(tmp), tmp


def history(n, *, tail_assistant_thought=False):
    """n 条纯文本历史（user/assistant 交替，升序）。"""
    out = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        item = {"role": role, "content": f"历史{i}", "content_type": "text",
                "voice_of_message_id": None}
        if tail_assistant_thought and role == "assistant":
            item["thought"] = "内心"
        out.append(item)
    return out


def anchor_of(msgs):
    """返回锚点所在 system 的下标（取最后一条短 system，排除 turn_hint 之外的干扰）。"""
    idx = [i for i, m in enumerate(msgs)
           if m["role"] == "system" and "还是刚才那个语气" in (m["content"] or "")]
    return idx[0] if idx else None


print("[A1 长对话锚点]")
cfg, store, tmp = make_env()
pb = PromptBuilder(cfg, _FakePersona(), prompt_store=store)

msgs = pb.build("这一句", history(4))
check("短历史（4 条）不插锚点", anchor_of(msgs) is None)

msgs = pb.build("这一句", history(11))
check("阈值前一条（11 < 12）不插锚点", anchor_of(msgs) is None)

msgs = pb.build("这一句", history(20))
i = anchor_of(msgs)
check("20 条历史插入了长对话锚点", i is not None)
check("锚点位置：最后一条历史之后", i is not None and i > max(
    k for k, m in enumerate(msgs) if m["role"] in ("user", "assistant")
    and m["content"].startswith("历史")))
check("锚点位置：本轮 user 输入之前",
      i is not None and msgs[-1]["role"] == "user" and msgs[-1]["content"] == "这一句" and i == len(msgs) - 2)
check("锚点是 system 角色", i is not None and msgs[i]["role"] == "system")
check("锚点里用了角色名（{name} 占位符被替换）", "栗子" in msgs[i]["content"], msgs[i]["content"])

# 阈值 / 开关可配
cfg.update({"prompt": {"long_dialog": {"threshold": 30}}})
check("阈值抬到 30：20 条历史不再插", anchor_of(pb.build("这一句", history(20))) is None)
cfg.update({"prompt": {"long_dialog": {"threshold": 6}}})
check("阈值降到 6：6 条历史就插", anchor_of(pb.build("这一句", history(6))) is not None)
cfg.update({"prompt": {"long_dialog": {"enabled": False}}})
check("开关关掉：20 条历史也不插", anchor_of(pb.build("这一句", history(20))) is None)
cfg.update({"prompt": {"long_dialog": {"enabled": True, "threshold": 12}}})

# 锚点文案可覆盖
store.save("long_dialog", "（刚说到哪儿了？接着聊。）")
msgs = pb.build("这一句", history(20))
i = anchor_of(msgs)
check("用户覆盖的锚点文案生效", i is None and any(
    m["role"] == "system" and "刚说到哪儿了" in m["content"] for m in msgs))
store.reset("long_dialog")
msgs = pb.build("这一句", history(20))
i = anchor_of(msgs)
check("恢复默认后回到出厂锚点文案", i is not None and "栗子" in msgs[i]["content"], str(i))

# 默认文案口径（2026-12-11 定案：不堆禁令排比）
body = DEFAULTS.SYSTEM_BODY
check("默认系统正文不含「不要」（禁令排比会被模仿成八股）", "不要" not in body)
check("默认系统正文不含「禁止」", "禁止" not in body)
check("默认系统正文含长内容规则（正面叙述）",
      "一段话本来就不必句句回应" in body and "交付" in body)
check("默认锚点文案不含「不要 / 禁止」",
      "不要" not in DEFAULTS.DEFAULT_LONG_DIALOG_ANCHOR
      and "禁止" not in DEFAULTS.DEFAULT_LONG_DIALOG_ANCHOR)

print("\n[A2 世界书只扫最新一对]")
h = [{"role": "user", "content": "我昨天去钓鱼了", "content_type": "text", "voice_of_message_id": None},
     {"role": "assistant", "content": "钓到没", "content_type": "text", "voice_of_message_id": None},
     {"role": "user", "content": "今天加班", "content_type": "text", "voice_of_message_id": None},
     {"role": "assistant", "content": "又加班啊", "content_type": "text", "voice_of_message_id": None},
     {"role": "user", "content": "晚饭吃面", "content_type": "text", "voice_of_message_id": None},
     {"role": "assistant", "content": "什么面", "content_type": "text", "voice_of_message_id": None}]
scan = chat_pipeline._worldbook_scan("随便问问", h)
check("旧关键词（5 条前）不进扫描", "钓鱼" not in scan, scan)
check("本轮用户消息在扫描里", "随便问问" in scan)
check("她最近一条回复在扫描里", "什么面" in scan, scan)
check("更早的她的回复不进扫描", "又加班啊" not in scan)

h2 = h + [{"role": "user", "content": "记得钓鱼的事吗", "content_type": "text", "voice_of_message_id": None},
          {"role": "assistant", "content": "记得，你昨天钓了", "content_type": "text", "voice_of_message_id": None}]
scan = chat_pipeline._worldbook_scan("钓鱼", h2)
check("关键词在本轮 → 命中扫描", "钓鱼" in scan)

# 批D 新追加语音行：转写重复，不当 assistant 文本
h3 = h + [{"role": "assistant", "content": "新追加的语音转写-钓鱼",
           "content_type": "voice", "voice_of_message_id": 99}]
scan = chat_pipeline._worldbook_scan("今天天气", h3)
check("新追加语音行（voice_of_message_id 非空）不参与扫描", "语音转写-钓鱼" not in scan, scan)
check("跳过语音行后回退到上一条普通 assistant 文本", "什么面" in scan, scan)

# 老的「就地翻转」语音行：正文就是她那轮原话，可作兜底
h4 = h + [{"role": "assistant", "content": "老语音原话-钓鱼",
           "content_type": "voice", "voice_of_message_id": None}]
scan = chat_pipeline._worldbook_scan("今天天气", h4)
check("老翻转语音行（voice_of_message_id 为 NULL）可作兜底", "老语音原话-钓鱼" in scan, scan)

# 图片-only：本轮用户文本为空 → 最近一条用户文本兜底
scan = chat_pipeline._worldbook_scan("", h)
check("图片-only 用最近一条用户文本兜底", "晚饭吃面" in scan, scan)
check("图片-only 仍带她最近一条回复", "什么面" in scan, scan)

# 历史项透传落库形态（扫描要看得到 content_type）
item = chat_pipeline._history_item({"role": "assistant", "content": "x", "asset_ids": None,
                                    "thought": None, "content_type": "voice",
                                    "voice_of_message_id": 7})
check("history_item 透传 content_type", item["content_type"] == "voice")
check("history_item 透传 voice_of_message_id", item["voice_of_message_id"] == 7)

print("\n[A3 PromptStore / 可编辑与锁定]")
check("默认正文 = 出厂常量", store.effective("system") == DEFAULTS.SYSTEM_BODY)
check("未保存时 is_custom 为假", not store.is_custom("system"))

store.save("system", "我的自定义人格正文")
check("保存后 read 返回用户文本", store.read("system") == "我的自定义人格正文")
check("保存后 is_custom 为真", store.is_custom("system"))
check("文件落在 data/prompts/system.md", os.path.exists(os.path.join(tmp, "prompts", "system.md")))
check("生效正文换成用户文本", pb.system_body() == "我的自定义人格正文")
seg = pb.system_segment()
check("system 段 = 用户正文 + 锁定协议（协议还在）",
      "我的自定义人格正文" in seg and "【想】" in seg and "【说】" in seg)
check("预览含锁定协议段", "回复格式协议" in seg)

store.save("system", "   ")
check("空文本保存 = 恢复默认（删文件）", not store.is_custom("system")
      and store.effective("system") == DEFAULTS.SYSTEM_BODY)
check("空文本保存后文件不存在", not os.path.exists(os.path.join(tmp, "prompts", "system.md")))

check("超长文本拒绝保存", store.save("system", "x" * (store.MAX_CHARS + 1)) is False)
check("未知段名拒绝保存", store.save("../evil", "x") is False)
check("未知段名读为空", store.read("../evil") == "")

# tone 覆盖：默认跟预设走，覆盖后生效，恢复默认回到预设
preset_tone = presets.active(cfg)["segments"][1]["content"]
check("tone 未覆盖时 = 预设自带", pb.build("x", [])[0]["content"] != "" and preset_tone in pb.build("x", [])[0]["content"])
store.save("tone", "我的语气：慢一点、少说多听")
seg0 = pb.build("x", [])[0]["content"]
check("tone 覆盖生效", "我的语气：慢一点、少说多听" in seg0)
check("tone 覆盖后预设自带 tone 不再出现", preset_tone not in seg0)
store.reset("tone")
check("tone 恢复默认回到预设自带", preset_tone in pb.build("x", [])[0]["content"])

snap = store.snapshot()
check("snapshot 三段齐全", set(snap["items"]) == {"system", "tone", "long_dialog"})
check("snapshot 带锁定段", "thought_protocol" in snap["locked"])
check("snapshot 带 max_chars", snap["items"]["system"]["max_chars"] == store.MAX_CHARS)

print(f"\n{'=' * 46}\n长对话锚点/世界书/可编辑提示词：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
