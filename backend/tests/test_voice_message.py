"""语音消息工作流单测（契约 W-B/W-C/W-D，设计 §8.1 全 13 条；零出网 / fake 引擎）。

运行：python tests/test_voice_message.py

覆盖：
- ① voice_options 结构固定、与配置（音色索引/情绪表/范围/max_chars）同步；
- ② 枚举校验：未知音色 / 未知情绪 → 拒绝，不合成；
- ③ 数值校验与钳制：越界钳回范围并告警；非法类型（字符串/null/bool）→ bad_number；
- ④ 非法参数回包自带 voice_options 同款有效值；
- ⑤ text 省略 → 占位 None（主链回填）；给出则清洗；
- ⑥ 字数边界：≤240 全文交引擎（应用层不切段）；>240 → too_long，不拼接；
- ⑦ 频率闸：回调不放行 → rate_limited，不排队；
- ⑧ 正常回合一次登记即排队（stage/take_spec 单槽，不占第二步）；
- ⑨ 标记路径与工具路径同一校验器、同一 spec 形态；
- ⑩ 表情/贴纸/Markdown/URL 不进合成文本；
- ⑪ 落库形态：content_type=voice + audio_id，正本 source='her'，sha256 去重复用；
- ⑫ 合成失败不动文字，不出空语音泡；
- ⑬ 朗读关时朗读出口 disabled；语音消息闸独立生效。

环境：临时 DATA_DIR + 临时明文库，不连真实 DB/HTTP/WS，不碰 9880/9881。
"""
import asyncio
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
REPO = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)

_PROBE_TMP = os.path.join(REPO, ".trash", "tmp")
os.makedirs(_PROBE_TMP, exist_ok=True)
os.environ["TEMP"] = _PROBE_TMP
os.environ["TMP"] = _PROBE_TMP

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


from tts import voice_message as vm  # noqa: E402
from tts.manager import TTSManager  # noqa: E402
from tts.engines.base import (  # noqa: E402
    BaseTTSEngine,
    TTS_ENGINES,
    TTSEngineError,
)
from tts.engines import openai_compat as compat  # noqa: E402
from tts.textclean import (  # noqa: E402
    plain_text_for_tts,
    split_for_tts,
    parse_voice_marker_spec,
)
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema  # noqa: E402
from store import Store  # noqa: E402
from audio import AudioLibrary  # noqa: E402


class StubConfig:
    """只支持 .get("tts.xxx", default) 的假配置（同 test_tts 口径）。"""

    def __init__(self, values: dict):
        self._values = values

    def get(self, key, default=None):
        if key in self._values:
            return self._values[key]
        node = self._values
        for part in key.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node


def base_values(**overrides):
    tts = {
        "enabled": False,
        "voice_message_enabled": True,
        "engine": "auto",
        "max_chars": 240,
        "speed_factor": 1.0,
        "timeout_s": 30.0,
        "her_voice": {"max_per_hour": 4, "min_gap_s": 120},
        "local": {
            "base_url": "http://127.0.0.1:9880/v1",
            "fallback_base_url": "http://127.0.0.1:9881/v1",
            "voice": "voice_03",
            "fallback_voice": "zh_CN-huayan-medium",
            "response_format": "wav",
            "lang": "",
            "num_beams": 1,
            "emo_vector": [],
            "emo_alpha": 1.0,
            "seed": -1,
        },
        "voice_message": {
            "emotion_source": "rule",
            "intensity_range": [0.2, 1.0],
            "speed_range": [0.7, 1.3],
            "max_chars": 240,
            "emotions": [
                {"id": "gentle_calm", "label": "温柔平静",
                 "vector": [0, 0, 0, 0, 0, 0, 0, 0.6]},
                {"id": "cheerful", "label": "轻快",
                 "vector": [0.5, 0, 0, 0, 0, 0, 0, 0.3]},
                {"id": "down", "label": "低落",
                 "vector": [0, 0, 0.4, 0, 0, 0.3, 0, 0.3]},
                {"id": "surprised", "label": "惊讶",
                 "vector": [0, 0, 0, 0, 0, 0, 0.5, 0.4]},
                {"id": "angry", "label": "生气",
                 "vector": [0.1, 0.4, 0, 0, 0.1, 0, 0, 0.4]},
            ],
        },
    }
    values = {"tts": tts}
    for dotted, val in overrides.items():
        parts = dotted.split(".")
        node = values
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = val
    return values


def _tmp_data_dir() -> str:
    tmp = tempfile.mkdtemp(prefix="aigirl_vm_data_")
    voices = os.path.join(tmp, "voices")
    os.makedirs(voices, exist_ok=True)
    with open(os.path.join(voices, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"voices": [
            {"id": "voice_03", "label": "可栗",
             "path": "C:/Users/user/IndexTTS2.5/examples/voice_03.wav",
             "source": "内置", "duration_s": 2.11},
        ]}, f, ensure_ascii=False)
    return tmp


RECORDER: list[dict] = []


def fake_rec(name="local", healthy=True, fail=False):
    class _Fake(BaseTTSEngine):
        pass

    _Fake.name = name

    async def _health(self):
        return healthy

    async def _synthesize(self, text, voice_id=None, extra=None):
        RECORDER.append({"text": text, "voice_id": voice_id, "extra": extra})
        if fail:
            raise TTSEngineError("server", "fake engine down")
        return b"fake-voice-bytes"

    _Fake.health = _health
    _Fake.synthesize = _synthesize
    return _Fake


_orig_items = dict(TTS_ENGINES._items)


def install_fakes(local=None, fallback=None):
    compat._HEALTH_CACHE.clear()
    RECORDER.clear()
    TTS_ENGINES._items["local"] = local or fake_rec("local")
    TTS_ENGINES._items["fallback"] = fallback or fake_rec("fallback")


def restore_registry():
    compat._HEALTH_CACHE.clear()
    TTS_ENGINES._items.clear()
    TTS_ENGINES._items.update(_orig_items)


def make_manager(values, tts_dir=None):
    tts_dir = tts_dir or tempfile.mkdtemp(prefix="aigirl_vm_tts_")
    return TTSManager(writer=None, reader=None, tts_dir=tts_dir,
                      config=StubConfig(values))


def _tmp_db():
    tmp = tempfile.mkdtemp(prefix="aigirl_vm_db_")
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    return tmp, writer, reader


def make_voice_manager(values, tts_dir, audio_dir, writer, reader):
    mgr = make_manager(values, tts_dir=tts_dir)
    mgr.audio = AudioLibrary(writer, reader, audio_dir, config=None)
    mgr.store = Store(writer, reader, session_id_provider=lambda: 1)
    mgr.base_url = "http://127.0.0.1:8765"
    return mgr


def run(coro):
    return asyncio.run(coro)


# ===========================================================================
# ① voice_options 结构固定、与配置同步
# ===========================================================================
print("[§8.1 ① voice_options]")
DATA = _tmp_data_dir()
cfg = StubConfig(base_values())
opts = vm.voice_options(config=cfg, data_dir=DATA)
check("① 返回固定顶层键",
      set(opts) == {"voices", "emotions", "intensity_range", "speed_range",
                    "max_chars", "delivery"}, str(set(opts)))
check("① 音色白名单只有 voice_03",
      [v["id"] for v in opts["voices"]] == ["voice_03"], str(opts["voices"]))
check("① 音色条目带 label/duration_s",
      opts["voices"][0]["label"] == "可栗"
      and opts["voices"][0]["duration_s"] == 2.11, str(opts["voices"][0]))
check("① 情绪枚举 5 项",
      [e["id"] for e in opts["emotions"]]
      == ["gentle_calm", "cheerful", "down", "surprised", "angry"],
      str(opts["emotions"]))
check("① 模型侧不下发 8 维向量",
      all("vector" not in e for e in opts["emotions"]), str(opts["emotions"]))
check("① 范围 / max_chars / delivery 就位",
      opts["intensity_range"] == [0.2, 1.0]
      and opts["speed_range"] == [0.7, 1.3]
      and opts["max_chars"] == 240
      and "点击才播放" in opts["delivery"], str(opts))

# 索引缺失 → 内建回退条目，不抛异常、不列全量素材
DATA_MISSING = tempfile.mkdtemp(prefix="aigirl_vm_noidx_")
opts_fb = vm.voice_options(config=cfg, data_dir=DATA_MISSING)
check("① 索引缺失回退内建 voice_03，不抛异常",
      [v["id"] for v in opts_fb["voices"]] == ["voice_03"], str(opts_fb))

# ===========================================================================
# ② 枚举校验：未知音色 / 未知情绪 → 拒绝
# ===========================================================================
print("[§8.1 ② 枚举校验]")
r = vm.validate({"voice": "voice_99"}, config=cfg, data_dir=DATA)
check("② 未知音色 → unknown_voice",
      r.get("ok") is False and r.get("error") == "unknown_voice", str(r))
r = vm.validate({"emotion": "sleepy"}, config=cfg, data_dir=DATA)
check("② 未知情绪 → unknown_emotion",
      r.get("ok") is False and r.get("error") == "unknown_emotion", str(r))
# 情绪按 label 也能命中（标记路径写中文标签）
r = vm.validate({"emotion": "轻快"}, config=cfg, data_dir=DATA)
check("② 情绪按中文标签命中 cheerful",
      r.get("ok") and r["spec"]["emotion"] == "cheerful", str(r))

# ===========================================================================
# ③ 数值钳制 / 非法类型
# ===========================================================================
print("[§8.1 ③ 数值校验与钳制]")
r = vm.validate({"intensity": 5.0, "speed": 9.0}, config=cfg, data_dir=DATA)
check("③ 越界强度/语速钳回范围",
      r.get("ok") and r["spec"]["intensity"] == 1.0
      and r["spec"]["speed"] == 1.3, str(r))
check("③ 钳制写入 warnings", len(r.get("warnings", [])) >= 2, str(r))

r = vm.validate({"intensity": "fast"}, config=cfg, data_dir=DATA)
check("③ 字符串强度 → bad_number",
      r.get("ok") is False and r.get("error") == "bad_number", str(r))
r = vm.validate({"speed": None}, config=cfg, data_dir=DATA)
check("③ null 语速 → bad_number",
      r.get("ok") is False and r.get("error") == "bad_number", str(r))
r = vm.validate({"intensity": True}, config=cfg, data_dir=DATA)
check("③ bool 强度视为非法 → bad_number",
      r.get("ok") is False and r.get("error") == "bad_number", str(r))
r = vm.validate({"intensity": 0.1, "speed": 0.2}, config=cfg, data_dir=DATA)
check("③ 低于下限同样钳到下限",
      r["spec"]["intensity"] == 0.2 and r["spec"]["speed"] == 0.7, str(r))

# ===========================================================================
# ④ 错误回包自带 voice_options 有效值
# ===========================================================================
print("[§8.1 ④ 错误回包有效值]")
r = vm.validate({"voice": "nope"}, config=cfg, data_dir=DATA)
vo = r.get("voice_options") or {}
check("④ 失败回包带 voice_options", r.get("ok") is False and bool(vo), str(r))
check("④ 回包有效值与 ① 同结构",
      [v["id"] for v in vo.get("voices", [])] == ["voice_03"]
      and len(vo.get("emotions", [])) == 5
      and vo.get("speed_range") == [0.7, 1.3], str(vo))

# ===========================================================================
# ⑤ text 省略占位 / 给出则清洗
# ===========================================================================
print("[§8.1 ⑤ 文本回填]")
r = vm.validate({}, config=cfg, data_dir=DATA, full_text=None)
check("⑤ 无 text 且无全文 → spec.text 占位 None（主链回填）",
      r.get("ok") and r["spec"]["text"] is None, str(r))
r = vm.validate({}, config=cfg, data_dir=DATA, full_text="今晚好累呀，想抱抱你")
check("⑤ 省略 text → 取本条回复全文并清洗",
      r.get("ok") and r["spec"]["text"] == "今晚好累呀，想抱抱你", str(r))
r = vm.validate({"text": "  "}, config=cfg, data_dir=DATA,
                full_text="回退到全文")
check("⑤ 空白 text → 回退全文", r["spec"]["text"] == "回退到全文", str(r))
r = vm.validate({"text": "[表情:开心] 你好 [[stk:x.png]]"},
                config=cfg, data_dir=DATA)
check("⑤ 给出的文本同样剥标记", r["spec"]["text"] == "你好", str(r))
r = vm.validate({"text": "[表情:难过]"}, config=cfg, data_dir=DATA)
check("⑤ 剥后为空 → empty_text",
      r.get("ok") is False and r.get("error") == "empty_text", str(r))

# ===========================================================================
# ⑥ 字数边界（W-F：≤240 全文交引擎，应用层不再切段；>240 → too_long）
# ===========================================================================
print("[§8.1 ⑥ 字数边界]")
# textclean 的分段辅助函数仍在（引擎分段口径之外的纯工具），单测保留其形状
_helper_text = "今天天气真好，我们一起出去走走吧。" * 8
segs = split_for_tts(_helper_text, 120)
check("⑥ split_for_tts 工具仍可切段（纯工具，校验器不再调用）",
      len(segs) >= 2, f"segs={len(segs)}")

t239 = "啊" * 239
r = vm.validate({"text": t239}, config=cfg, data_dir=DATA)
check("⑥ 239 字校验通过、全文保留（不截第一段）",
      r.get("ok") and len(r["spec"]["text"]) == 239,
      f"ok={r.get('ok')} len={len(r.get('spec', {}).get('text') or '')}")

t240 = "啊" * 240
r = vm.validate({"text": t240}, config=cfg, data_dir=DATA)
check("⑥ 240 字校验通过",
      r.get("ok") and len(r["spec"]["text"]) == 240, str(r.get("ok")))

t241 = "啊" * 241
r = vm.validate({"text": t241}, config=cfg, data_dir=DATA)
check("⑥ 241 字 → too_long，不出 spec",
      r.get("ok") is False and r.get("error") == "too_long"
      and "spec" not in r, str(r))

# ===========================================================================
# ⑦ 频率闸
# ===========================================================================
print("[§8.1 ⑦ 频率闸]")
r = vm.validate({}, config=cfg, data_dir=DATA, allow_voice=lambda: False)
check("⑦ 闸不放行 → rate_limited，不排队",
      r.get("ok") is False and r.get("error") == "rate_limited", str(r))
r = vm.validate({}, config=cfg, data_dir=DATA, allow_voice=lambda: True)
check("⑦ 闸放行 → 登记", r.get("ok") is True, str(r))

# 闸关（voice_message_enabled=false）→ disabled，独立于朗读闸
r = vm.validate({}, config=StubConfig(base_values(
    **{"tts.voice_message_enabled": False})), data_dir=DATA)
check("⑦ 语音闸关 → disabled",
      r.get("ok") is False and r.get("error") == "disabled", str(r))

# ===========================================================================
# ⑧ 一次登记即排队（stage / take_spec 单槽）
# ===========================================================================
print("[§8.1 ⑧ 登记排队]")
vm.reset()
r = vm.validate({"text": "来找我玩嘛"}, config=cfg, data_dir=DATA)
check("⑧ 校验通过", r.get("ok") is True, str(r))
vm.stage(r["spec"])
taken = vm.take_spec(1)
check("⑧ take_spec 取出已登记 spec", taken is not None
      and taken["voice"] == "voice_03", str(taken))
check("⑧ 取出后单槽清空（二次取 None）", vm.take_spec(1) is None)

# ===========================================================================
# ⑨ 标记路径与工具路径同校验器、同 spec 形态
# ===========================================================================
print("[§8.1 ⑨ 标记 == 工具路径]")
marker_text, marker = parse_voice_marker_spec(
    '[语音:{"emotion":"轻快","intensity":0.8}] 你来啦，坐近一点')
r_marker = vm.validate(marker or {}, config=cfg, data_dir=DATA,
                       full_text=marker_text)
r_tool = vm.validate({"emotion": "cheerful", "intensity": 0.8},
                      config=cfg, data_dir=DATA, full_text="你来啦，坐近一点")
check("⑨ 标记路径校验通过", r_marker.get("ok"), str(r_marker))
check("⑨ 两路情绪 id 一致",
      r_marker["spec"]["emotion"] == r_tool["spec"]["emotion"] == "cheerful",
      f'{r_marker["spec"]["emotion"]} vs {r_tool["spec"]["emotion"]}')
check("⑨ 两路强度一致",
      r_marker["spec"]["intensity"] == r_tool["spec"]["intensity"] == 0.8,
      str(r_marker["spec"]["intensity"]))
check("⑨ 两路向量一致",
      r_marker["spec"]["emotion_vector"] == r_tool["spec"]["emotion_vector"],
      str(r_marker["spec"]["emotion_vector"]))
check("⑨ 标记正文剥净、参数不进文本",
      r_marker["spec"]["text"] == "你来啦，坐近一点", r_marker["spec"]["text"])

# 载体不是合法 JSON → 当没写参数，按纯标记走
_bad_text, _bad_marker = parse_voice_marker_spec("[语音:{oops] 随便聊聊")
check("⑨ 非法标记载体 → spec None（按纯文字/纯标记）", _bad_marker is None,
      str(_bad_marker))

# ===========================================================================
# ⑩ 表情 / 贴纸 / Markdown / URL 不进合成文本
# ===========================================================================
print("[§8.1 ⑩ 文本剥除]")
dirty = "[表情:难过] [[stk:a.png]] **粗体** 看[链接文字](http://x.com) 裸链 https://y.com"
clean = plain_text_for_tts(dirty)
check("⑩ 表情/贴纸/粗体/链接符号剥净",
      "表情" not in clean and "stk" not in clean and "**" not in clean
      and "](" not in clean and "http" not in clean, clean)
check("⑩ 可读文字保留", "粗体" in clean and "链接文字" in clean, clean)

# ===========================================================================
# ⑪ 落库形态 + sha256 去重（fake 引擎 + 临时明文库 / 音频库）
# ===========================================================================
print("[§8.1 ⑪ 落库形态 / 去重]")


async def _voice_ok():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_vm_ok_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes()
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        text = "今天好累，想跟你说说话呀。"
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        spec = {"voice": "voice_03", "emotion": "gentle_calm",
                "emotion_vector": [0, 0, 0, 0, 0, 0, 0, 0.6],
                "intensity": 0.6, "speed": 1.0, "text": None}
        before = set(os.listdir(audio_dir))
        res = await mgr.synthesize_voice_message(msg_id, spec=spec)
        row = mgr.store.get_message(msg_id)
        clip = mgr.audio.get(res["audio_id"]) if res.get("audio_id") else None
        after = set(os.listdir(audio_dir))
        return res, row, text, before, after, clip, msg_id, spec
    finally:
        restore_registry()


res, row, text, before, after, clip, msg_id, spec = run(_voice_ok())
check("⑪ 语音合成 ok", res.get("ok") is True, str(res))
check("⑪ 消息行翻 voice", row["content_type"] == "voice", str(dict(row)))
check("⑪ audio_id 等于返回值", row["audio_id"] == res["audio_id"], str(dict(row)))
check("⑪ content 逐字不动", row["content"] == text, repr(row["content"]))
check("⑪ 正本进 data/audio/", after - before != set(), f"{before} {after}")
check("⑪ audio_clips source='her'",
      clip is not None and clip["source"] == "her"
      and clip["id"] == res["audio_id"], str(clip))
check("⑪ 引擎收到 spec 音色/情绪/语速",
      RECORDER and RECORDER[0]["voice_id"] == "voice_03"
      and RECORDER[0]["extra"] and RECORDER[0]["extra"]["speed"] == 1.0
      and RECORDER[0]["extra"]["emo_vector"] == spec["emotion_vector"],
      str(RECORDER))


async def _voice_dedup():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_vm_dd_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes()
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        text = "去重验证：同一条消息连发两次语音。"
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        spec = {"voice": "voice_03", "emotion": "gentle_calm",
                "emotion_vector": [0, 0, 0, 0, 0, 0, 0, 0.6],
                "intensity": 0.6, "speed": 1.0, "text": None}
        r1 = await mgr.synthesize_voice_message(msg_id, spec=spec)
        n1 = len(RECORDER)
        r2 = await mgr.synthesize_voice_message(msg_id, spec=spec)
        clips = reader.query(
            "SELECT COUNT(*) AS c FROM audio_clips WHERE source='her'")[0]["c"]
        return r1, r2, n1, clips
    finally:
        restore_registry()


r1, r2, n1, clips = run(_voice_dedup())
check("⑪ 两次都 ok", r1.get("ok") and r2.get("ok"), f"{r1} {r2}")
check("⑪ 同 spec 二次命中缓存、引擎仅 1 次",
      r2.get("cached") is True and len(RECORDER) == n1 == 1,
      f"recorder={len(RECORDER)} n1={n1}")
check("⑪ file_hash 去重：audio_id 相同、her 行 1 条",
      r1["audio_id"] == r2["audio_id"] and clips == 1,
      f'{r1["audio_id"]} vs {r2["audio_id"]} clips={clips}')


async def _cache_key_differs():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_vm_ck_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes()
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        base = {"voice": "voice_03", "emotion": "gentle_calm",
                "emotion_vector": [0, 0, 0, 0, 0, 0, 0, 0.6],
                "intensity": 0.6, "speed": 1.0, "text": None}
        msg1 = await mgr.store.insert_message_async(
            "assistant", "缓存键验证文本一。", content_type="text")
        await mgr.synthesize_voice_message(msg1, spec=base)
        # 换语速 → 缓存键不同，引擎再调一次
        msg2 = await mgr.store.insert_message_async(
            "assistant", "缓存键验证文本一。", content_type="text")
        spec2 = {**base, "speed": 1.2}
        await mgr.synthesize_voice_message(msg2, spec=spec2)
        return len(RECORDER)
    finally:
        restore_registry()


n_calls = run(_cache_key_differs())
check("⑪ 语速不同 → 不命中同一缓存（引擎再合成）", n_calls == 2,
      f"calls={n_calls}")

# ===========================================================================
# ⑫ 合成失败不动文字、不出空语音泡
# ===========================================================================
print("[§8.1 ⑫ 失败不动文字]")


async def _voice_down():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_vm_dn_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes(local=fake_rec("local", healthy=False),
                  fallback=fake_rec("fallback", healthy=False))
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        text = "引擎全挂时的短文本。"
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        spec = {"voice": "voice_03", "emotion": "gentle_calm",
                "emotion_vector": [0, 0, 0, 0, 0, 0, 0, 0.6],
                "intensity": 0.6, "speed": 1.0, "text": None}
        res = await mgr.synthesize_voice_message(msg_id, spec=spec)
        row = mgr.store.get_message(msg_id)
        return res, row, text
    finally:
        restore_registry()


res, row, text = run(_voice_down())
check("⑫ 引擎全挂 → ok:False 不抛异常", res.get("ok") is False, str(res))
check("⑫ content_type 仍 text（不出空语音泡）",
      row["content_type"] == "text", str(dict(row)))
check("⑫ content 逐字保留", row["content"] == text, repr(row["content"]))

# ===========================================================================
# ⑬ 朗读关：朗读出口 disabled；语音消息闸独立生效
# ===========================================================================
print("[§8.1 ⑬ 双闸独立]")


async def _gates():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_vm_gate_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes()
    try:
        # 朗读关、语音开
        mgr = make_voice_manager(
            base_values(**{"tts.enabled": False,
                           "tts.voice_message_enabled": True}),
            tts_dir, audio_dir, writer, reader)
        msg_id = await mgr.store.insert_message_async(
            "assistant", "双闸独立用例正文。", content_type="text")
        res_voice = await mgr.synthesize_voice_message(msg_id)
        res_read = await mgr.synthesize_for_message(msg_id, "朗读用例正文。")
        return res_voice, res_read
    finally:
        restore_registry()


rv, rr = run(_gates())
check("⑬ 语音闸开 → 语音消息 ok", rv.get("ok") is True, str(rv))
check("⑬ 朗读闸关 → 朗读 disabled（零朗读角标）",
      rr.get("ok") is False and rr.get("reason") == "disabled", str(rr))

# 情绪向量总和 ≤ 0.8（angry 基础和 1.0，强度 1.0 时应被缩到上限）
r = vm.validate({"emotion": "angry", "intensity": 1.0}, config=cfg, data_dir=DATA)
vec = r["spec"]["emotion_vector"]
check("⑬ 情绪向量 8 维", len(vec) == 8, str(vec))
check("⑬ 向量总和 ≤ 0.8", sum(vec) <= 0.8 + 1e-6, f"sum={sum(vec)} vec={vec}")

# W-F：emotion_source=delegate 未实现 → 静默回落 rule，校验仍通过、不报错
cfg_delegate = StubConfig(base_values(**{"tts.voice_message.emotion_source": "delegate"}))
r = vm.validate({"emotion": "cheerful"}, config=cfg_delegate, data_dir=DATA,
                full_text="回落 rule 用例。")
check("⑭ delegate 配置静默回落 rule（校验通过）", r.get("ok") is True, str(r))
check("⑭ 回落仍取 rule 情绪向量",
      r["spec"]["emotion"] == "cheerful" and len(r["spec"]["emotion_vector"]) == 8,
      str(r["spec"]))

# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
print(f"\n{'=' * 46}")
print(f"voice_message（W-B/W-C/W-D + W-F 字数边界/rule 回落）：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
