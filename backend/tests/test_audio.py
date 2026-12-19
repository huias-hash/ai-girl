"""音频库 / 语音输入（ASR）单测（设计 §9.1 十项 + 契约附加项，零出网）。

运行：python tests/test_audio.py

覆盖（对照设计文档 §9.1 验收清单，断言名与条目对齐）：
- #1  WAV 封装：Float32/int16 PCM 封出 RIFF....WAVE/fmt 头，采样率/位深/声道正确
- #2  体积闸：超 max_bytes 的 payload 被拒，且不落盘、不写库
- #3  时长闸：前端上报时长超限拒；ASR 回传 duration_ms 超 max_input_s*1000 拒（不写 transcript）
- #4  魔数校验：非 RIFF/WAVE 的 base64 被拒
- #5  识别失败不丢音频：audio_clips 行在、transcript 为空、messages.content 为失败占位
- #6  file_hash 去重：同字节音频只留一行活记录（转正 / 收藏两条入口）
- #7  软删除：delete 后 list 不可见，文件移 data/audio/_trash/，行保留 is_deleted=1
- #8  拉取再发送：use_count+1、新消息行 audio_id 正确、未调用 ASR
- #9  转写文本不被 [表情:名字] 解析器污染（语音路径不过用户表情解析）
- #10 daily_max_seconds 超限后 voice_input 被拒

附加项：
- promote_from_tts 只复制进 data/audio/，不动源 data/tts/ 文件
- /audio/ 进 _TOKEN_EXEMPT_GET 免令牌白名单与 CORS 前缀
- voice.enabled=False 时 voice_input 被拒（voice_disabled），且 get_voice_status 仍正常上报
- 空转写（识别失败/空音频）拉取再发送不插消息行、不送模型（D1 防御）

环境补丁说明：本机沙箱 SQLite 在 WAL/delete journal 下 DDL/事务提交被拦（留侧车
但回滚，报 no such table）。本测试在 import main 之前把 db_crypto / db_writer 的连接
补丁为 journal_mode=OFF —— 该补丁仅用于绕开本机环境限制，生产代码走 WAL 不受影响
（security/db_crypto.py 一行未改）。
"""
import asyncio
import base64
import hashlib
import inspect
import os
import sqlite3
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
REPO = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)

# 本机默认 Temp 目录不可写：临时目录重定向到仓库内 .probe_tmp（既有测试通用前提）
_PROBE_TMP = os.path.join(REPO, ".probe_tmp")
os.makedirs(_PROBE_TMP, exist_ok=True)
os.environ["TEMP"] = _PROBE_TMP
os.environ["TMP"] = _PROBE_TMP

# --- SQLite journal 测试补丁（仅本机环境绕开；生产 WAL 不改）---
import sqlite3 as _sq3  # noqa: E402
import security.db_crypto as _dc  # noqa: E402


def _patched_connect(path, key, *, readonly=False):
    if key is None:
        conn = _sq3.connect(path, check_same_thread=False)
        conn.row_factory = _sq3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        if readonly:
            conn.execute("PRAGMA query_only = ON")
        else:
            conn.execute("PRAGMA journal_mode=OFF")
        return conn
    driver = _dc._driver()
    conn = driver.connect(path, check_same_thread=False)
    conn.row_factory = driver.Row
    # PRAGMA key 必须是连接后第一条 SQL（口径同 db_crypto.connect）
    conn.execute('PRAGMA key = "x\'%s\'"' % key.hex())
    conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    conn.execute("PRAGMA busy_timeout = 5000")
    if readonly:
        conn.execute("PRAGMA query_only = ON")
    else:
        conn.execute("PRAGMA journal_mode=OFF")
    return conn


_dc.connect = _patched_connect
import core.db_writer as _dw  # noqa: E402
_dw._db_connect = _patched_connect

_DATA = tempfile.mkdtemp(prefix="aigirl_audio_")
os.environ["DATA_DIR"] = _DATA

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


import main  # noqa: E402
from app import composition as C  # noqa: E402
from app import ws as ws_mod  # noqa: E402
from app.routers import audio as audio_router  # noqa: E402
import audio as A  # noqa: E402
import asr as asr_mod  # noqa: E402

PLACEHOLDER_PENDING = audio_router.PLACEHOLDER_PENDING
PLACEHOLDER_FAILED = audio_router.PLACEHOLDER_FAILED


# ------------------------------------------------------------------
# 测试替身
# ------------------------------------------------------------------
class FakeWS:
    """记录 send_json 推送的假连接。"""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


class FakeASR:
    """注入的假 ASR 引擎：零出网，不触 httpx。可配置成功结果或抛出 ASRError。"""

    def __init__(self, result=None, error=None):
        self.result = result or {"text": "你好，测试", "duration_ms": 1200}
        self.error = error
        self.transcribe_calls = []

    async def transcribe(self, file_path):
        self.transcribe_calls.append(file_path)
        if self.error:
            raise self.error
        return dict(self.result)


# 主链触发间谍：记录 spawn_chat_generation 被调次数，不真实跑模型
chat_spy = {"count": 0}
_orig_spawn = audio_router.spawn_chat_generation


def _spy_spawn(ws, message, images, **kw):
    chat_spy["count"] += 1
    return None


audio_router.spawn_chat_generation = _spy_spawn


# ------------------------------------------------------------------
# 辅助
# ------------------------------------------------------------------
def _make_wav(pcm16: bytes, sample_rate: int = 16000, channels: int = 1,
              bits: int = 16) -> bytes:
    return A.pcm_to_wav(pcm16, sample_rate=sample_rate, channels=channels,
                        bits_per_sample=bits, sample_fmt="int16")


def _data_url(wav: bytes) -> str:
    return "data:audio/wav;base64," + base64.b64encode(wav).decode()


def _clip_count(where: str = "1=1", params: tuple = ()) -> int:
    return C.reader.query_one(
        f"SELECT COUNT(*) c FROM audio_clips WHERE {where}", params)["c"]


def _voice_msg_count() -> int:
    return C.reader.query_one(
        "SELECT COUNT(*) c FROM messages WHERE content_type='voice'")["c"]


def _disk_files() -> set:
    return set(os.listdir(C.AUDIO_DIR))


def _last_voice_msg():
    return C.reader.query_one(
        "SELECT * FROM messages WHERE content_type='voice' ORDER BY id DESC LIMIT 1")


def _err(ws: FakeWS):
    for m in ws.sent:
        if m["type"] == "error":
            return m["payload"]
    return None


def _msg_of_type(ws: FakeWS, mtype: str):
    return [m["payload"] for m in ws.sent if m["type"] == mtype]


async def _setup_clip_message(wav: bytes):
    """直接落一条音频库行 + 一条语音消息（绕过 voice_input 落盘闸，专供后台识别断言）。"""
    rel = C.audio.write_user_file(wav)
    digest = hashlib.sha256(wav).hexdigest()
    clip_id = C.audio.add_clip(rel_file=rel, source="user", transcript="",
                               duration_ms=1200, file_hash=digest)
    msg_id = await C.store.insert_message_async(
        "user", PLACEHOLDER_PENDING, content_type="voice", audio_id=clip_id)
    C.audio.bind_message(clip_id, msg_id)
    return clip_id, msg_id, rel


def run(coro):
    return asyncio.run(coro)


# ==================================================================
print("[§9.1 #1 WAV 封装]")
pcm16 = struct.pack("<4h", 100, -200, 0, 300)
wav = _make_wav(pcm16)
check("魔数 RIFF....WAVE", wav[0:4] == b"RIFF" and wav[8:12] == b"WAVE",
      f"{wav[:12]!r}")
check("fmt chunk 标识在位", wav[12:16] == b"fmt ")
info = A.wav_info(wav)
check("采样率 16000", info and info["sample_rate"] == 16000, str(info))
check("位深 16", info and info["bits_per_sample"] == 16, str(info))
check("单声道", info and info["channels"] == 1, str(info))
f32 = struct.pack("<3f", 0.5, -0.5, 0.0)
wav_f = A.pcm_to_wav(f32, sample_fmt="float32")
info_f = A.wav_info(wav_f)
check("Float32 量化封装可读（16bit/mono）",
      info_f and info_f["bits_per_sample"] == 16 and info_f["channels"] == 1,
      str(info_f))

print("[静态装配：/audio 白名单与 CORS]")
check("/audio/ 进免令牌 GET 白名单", "/audio/" in C._TOKEN_EXEMPT_GET)
_comp_src = inspect.getsource(sys.modules["app.composition"])
check("CORS 前缀含 /audio/", '("/images/", "/godot/", "/audio/")' in _comp_src)
check("/audio 静态目录已挂载", any(
    getattr(r, "name", "") == "audio" for r in C.app.routes))

print("[voice.enabled=False 拒绝 + voice_status 正常上报]")
C.config.data["voice"]["enabled"] = False
clips0, msgs0, disk0 = _clip_count(), _voice_msg_count(), _disk_files()
ws = FakeWS()
run(audio_router.h_voice_input(ws, {
    "data_url": _data_url(_make_wav(b"\x00\x00" * 200)), "duration_ms": 1000}))
check("关闭时拒绝 voice_disabled",
      _err(ws) and _err(ws)["code"] == "voice_disabled", str(ws.sent))
check("关闭时不落库", _clip_count() == clips0 and _voice_msg_count() == msgs0)
check("关闭时不落盘", _disk_files() == disk0)
# 关闭状态下 get_voice_status 仍要正常回 enabled:false（前端靠它隐藏入口）
ws = FakeWS()
run(audio_router.h_get_voice_status(ws, {}))
status = _msg_of_type(ws, "voice_status")
check("关闭时 voice_status 正常上报 enabled=false",
      status and status[0]["enabled"] is False, str(ws.sent))
check("status 带额度/上限字段",
      status and {"remaining_seconds", "max_input_s", "max_bytes",
                  "daily_max_seconds"} <= set(status[0]))

# 后续用例统一开启
C.config.data["voice"]["enabled"] = True

print("[§9.1 #2 体积闸]")
old_max = C.config.data["voice"]["max_bytes"]
C.config.data["voice"]["max_bytes"] = 64  # 压到极小，任何合法 WAV 都超限
clips0, msgs0, disk0 = _clip_count(), _voice_msg_count(), _disk_files()
ws = FakeWS()
run(audio_router.h_voice_input(ws, {
    "data_url": _data_url(_make_wav(b"\x00\x00" * 200)), "duration_ms": 1000}))
C.config.data["voice"]["max_bytes"] = old_max
check("体积闸拒绝 voice_too_large",
      _err(ws) and _err(ws)["code"] == "voice_too_large", str(ws.sent))
check("体积闸不写音频库行", _clip_count() == clips0)
check("体积闸不写消息行", _voice_msg_count() == msgs0)
check("体积闸不落盘", _disk_files() == disk0)

print("[§9.1 #4 魔数校验]")
clips0, msgs0, disk0 = _clip_count(), _voice_msg_count(), _disk_files()
bad_b64 = base64.b64encode(b"WEBM;000000 -- not a RIFF/WAVE container --").decode()
ws = FakeWS()
run(audio_router.h_voice_input(ws, {
    "data_url": "data:audio/wav;base64," + bad_b64, "duration_ms": 1000}))
check("非 WAVE 魔数拒绝 voice_invalid",
      _err(ws) and _err(ws)["code"] == "voice_invalid", str(ws.sent))
check("魔数闸不写音频库行", _clip_count() == clips0)
check("魔数闸不写消息行", _voice_msg_count() == msgs0)
check("魔数闸不落盘", _disk_files() == disk0)

print("[§9.1 #3 时长闸（输入上报口径）]")
clips0, msgs0, disk0 = _clip_count(), _voice_msg_count(), _disk_files()
ws = FakeWS()
run(audio_router.h_voice_input(ws, {
    "data_url": _data_url(_make_wav(b"\x00\x00" * 200)), "duration_ms": 61000}))
check("上报时长超限拒绝 voice_too_long",
      _err(ws) and _err(ws)["code"] == "voice_too_long", str(ws.sent))
check("时长闸不写音频库行", _clip_count() == clips0)
check("时长闸不写消息行", _voice_msg_count() == msgs0)
check("时长闸不落盘", _disk_files() == disk0)

print("[§9.1 #10 日额度闸]")
# 先落一条已用满额度的 user 音频（当日口径：source='user'）
C.audio.add_clip(rel_file="/audio/seed_quota.wav", source="user",
                 transcript="", duration_ms=1000, file_hash="seed-quota")
old_daily = C.config.data["voice"]["daily_max_seconds"]
C.config.data["voice"]["daily_max_seconds"] = 1  # 1 秒额度，已用满
clips0, msgs0, disk0 = _clip_count(), _voice_msg_count(), _disk_files()
ws = FakeWS()
run(audio_router.h_voice_input(ws, {
    "data_url": _data_url(_make_wav(b"\x00\x00" * 200)), "duration_ms": 1000}))
C.config.data["voice"]["daily_max_seconds"] = old_daily
check("额度超限拒绝 voice_quota",
      _err(ws) and _err(ws)["code"] == "voice_quota", str(ws.sent))
check("额度闸不写音频库行", _clip_count() == clips0)
check("额度闸不写消息行", _voice_msg_count() == msgs0)
check("额度闸不落盘", _disk_files() == disk0)

print("[§9.1 #5 识别失败不丢音频]")
wav_ok = _make_wav(b"\x01\x02" * 120)
clip_id, msg_id, rel = run(_setup_clip_message(wav_ok))
fake = FakeASR(error=asr_mod.ASRError("network", retryable=True))
audio_router.get_engine = lambda cfg: fake
ws = FakeWS()
ws_mod._CLIENTS.add(ws)
run(audio_router._run_asr(ws, msg_id, clip_id, rel, 1200))
ws_mod._CLIENTS.discard(ws)
row = C.audio.get(clip_id)
check("失败后音频库行仍在", row is not None)
check("失败后 transcript 为空", row is not None and row["transcript"] == "")
msg = C.store.get_message(msg_id)
check("失败消息正文=识别失败占位", msg["content"] == PLACEHOLDER_FAILED, msg["content"])
check("推送 voice_failed(reason=network)",
      any(p["reason"] == "network" for p in _msg_of_type(ws, "voice_failed")))
check("音频文件仍在磁盘", os.path.isfile(C.audio.abs_path(rel)))

print("[§9.1 #3 时长闸（ASR 回传口径）]")
clip_id2, msg_id2, rel2 = run(_setup_clip_message(wav_ok))
fake_long = FakeASR(result={"text": "很长的一句话", "duration_ms": 61000})
audio_router.get_engine = lambda cfg: fake_long
ws = FakeWS()
ws_mod._CLIENTS.add(ws)
run(audio_router._run_asr(ws, msg_id2, clip_id2, rel2, 1200))
ws_mod._CLIENTS.discard(ws)
check("回传超时长不写 transcript", C.audio.get(clip_id2)["transcript"] == "")
check("回传超时长消息正文=失败占位",
      C.store.get_message(msg_id2)["content"] == PLACEHOLDER_FAILED)
check("回传超时长推 voice_failed(too_long)",
      any(p["reason"] == "too_long" for p in _msg_of_type(ws, "voice_failed")))
check("回传超时长不触发主链", chat_spy["count"] == 0)

print("[§9.1 #9 转写文本不被表情解析器污染]")
_orig_parse = C.stickers.parse_user_markers
parse_calls = {"n": 0}


def _spy_parse(text, game=False):
    parse_calls["n"] += 1
    return _orig_parse(text, game)


C.stickers.parse_user_markers = _spy_parse
clip_id3, msg_id3, rel3 = run(_setup_clip_message(wav_ok))
fake_txt = FakeASR(result={"text": "你好 [表情:开心] 呀", "duration_ms": 1000})
audio_router.get_engine = lambda cfg: fake_txt
ws = FakeWS()
ws_mod._CLIENTS.add(ws)
run(audio_router._run_asr(ws, msg_id3, clip_id3, rel3, 1000))
ws_mod._CLIENTS.discard(ws)
msg3 = C.store.get_message(msg_id3)
check("转写原文未被表情解析器改写", msg3["content"] == "你好 [表情:开心] 呀",
      repr(msg3["content"]))
check("未生成 stk 占位符", "[[stk:" not in msg3["content"])
check("库内 transcript 原样保留",
      C.audio.get(clip_id3)["transcript"] == "你好 [表情:开心] 呀")
check("语音路径未走用户表情解析", parse_calls["n"] == 0, f"calls={parse_calls['n']}")
C.stickers.parse_user_markers = _orig_parse

print("[§9.1 #6 file_hash 去重]")
# 入口一：TTS 产物转正（promote_from_tts）——同字节两次转正复用同一行
tts_dir = os.path.join(_DATA, "tts")
os.makedirs(tts_dir, exist_ok=True)
tts_file = os.path.join(tts_dir, "hello.mp3")
tts_bytes = b"FAKETTS-AUDIO-BYTES-0001"
with open(tts_file, "wb") as f:
    f.write(tts_bytes)
id1 = C.audio.promote_from_tts(tts_file, "她的台词", "gptsovits", name="测试转正")
id2 = C.audio.promote_from_tts(tts_file, "她的台词", "gptsovits", name="测试转正")
tts_hash = hashlib.sha256(tts_bytes).hexdigest()
check("同字节转正复用同一行", id1 == id2, f"{id1} vs {id2}")
check("同哈希活记录仅一行", _clip_count("file_hash=?", (tts_hash,)) == 1)
row_her = C.audio.get(id1)
check("转正 source=her", row_her["source"] == "her")
check("转正文件已复制进 data/audio/",
      os.path.isfile(C.audio.abs_path(row_her["file"])))
check("源 tts 文件未被移动/删除", os.path.isfile(tts_file))

# 入口二：收藏命中哈希 → 复用已有活行
b_bytes = b"USER-VOICE-BYTES-AA"
b_hash = hashlib.sha256(b_bytes).hexdigest()
c1 = C.audio.add_clip(rel_file="/audio/dedup_a.wav", source="user",
                      transcript="甲", file_hash=b_hash, duration_ms=1000)
c2 = C.audio.add_clip(rel_file="/audio/dedup_b.wav", source="user",
                      transcript="乙", file_hash=b_hash, duration_ms=1000)
res = C.audio.collect_clip(c2)
check("收藏命中哈希复用活行（duplicate）",
      res["duplicate"] is True and res["id"] == c1, str(res))
check("命中哈希不改写原行收藏态", C.audio.get(c1)["is_favorite"] == 0)
check("未在重复行上落收藏", C.audio.get(c2)["is_favorite"] == 0)

print("[§9.1 #7 软删除]")
rel_del = C.audio.write_user_file(_make_wav(b"\x03\x04" * 100))
cid_del = C.audio.add_clip(rel_file=rel_del, source="user", transcript="待删",
                           duration_ms=800, file_hash="del-hash")
ws = FakeWS()
run(audio_router.h_delete_audio(ws, {"id": cid_del}))
check("删除后列表不可见", all(it["id"] != cid_del for it in C.audio.list_items()))
check("行保留在库且 is_deleted=1",
      C.reader.query_one("SELECT is_deleted FROM audio_clips WHERE id=?",
                         (cid_del,))["is_deleted"] == 1)
trash_dir = C.audio._trash_dir()
check("文件移入 _trash 目录",
      any(os.path.isfile(os.path.join(trash_dir, f)) for f in os.listdir(trash_dir)))
check("原位置文件已移走", not os.path.isfile(C.audio.abs_path(rel_del)))
check("删除回执 audio_deleted ok",
      any(p["ok"] is True and p["id"] == cid_del
          for p in _msg_of_type(ws, "audio_deleted")))

print("[§9.1 #8 拉取再发送（不重跑 ASR）]")
rel_send = C.audio.write_user_file(wav_ok)
cid_send = C.audio.add_clip(rel_file=rel_send, source="user", transcript="你好呀",
                            duration_ms=900, file_hash="send-hash")
fake = FakeASR()
audio_router.get_engine = lambda cfg: fake
msgs_before = _voice_msg_count()
use_before = C.audio.get(cid_send)["use_count"]
spy_before = chat_spy["count"]
ws = FakeWS()
ws_mod._CLIENTS.add(ws)
run(audio_router.h_send_audio(ws, {"id": cid_send}))
ws_mod._CLIENTS.discard(ws)
check("拉取再发送未调用 ASR", fake.transcribe_calls == [])
check("use_count +1",
      C.audio.get(cid_send)["use_count"] == use_before + 1)
check("新增一条语音消息行", _voice_msg_count() == msgs_before + 1)
msg_new = _last_voice_msg()
check("新消息行 audio_id 正确", msg_new["audio_id"] == cid_send)
check("新消息正文=库内转写", msg_new["content"] == "你好呀")
check("回执 audio_sent", any(p["ok"] is True for p in _msg_of_type(ws, "audio_sent")))
check("主链按契约触发一次", chat_spy["count"] == spy_before + 1)

print("[D1 防御：空转写拉取再发送不送模型]")
cid_empty = C.audio.add_clip(rel_file="/audio/empty.wav", source="user",
                             transcript="", duration_ms=0, file_hash="empty-hash")
msgs_before = _voice_msg_count()
spy_before = chat_spy["count"]
ws = FakeWS()
run(audio_router.h_send_audio(ws, {"id": cid_empty}))
check("空转写拒绝 audio_failed",
      _err(ws) and _err(ws)["code"] == "audio_failed", str(ws.sent))
check("空转写不插消息行", _voice_msg_count() == msgs_before)
check("空转写不触发主链", chat_spy["count"] == spy_before)

print("[附加：library.enabled=False 暂停自动清理]")
rel_old = C.audio.write_user_file(_make_wav(b"\x05\x06" * 80))
cid_old = C.audio.add_clip(rel_file=rel_old, source="user", transcript="超龄旧语音",
                           duration_ms=600, file_hash="old-hash")
# 造一条超龄未收藏行（created_at 拨到很久以前）
C.writer.execute(lambda c: c.execute(
    "UPDATE audio_clips SET created_at=? WHERE id=?", ("2000-01-01 00:00:00", cid_old)))
old_lib_enabled = C.config.data["voice"]["library"]["enabled"]
C.config.data["voice"]["library"]["enabled"] = False
C.audio.cleanup_daily()
check("library.enabled=False 不清不删：行仍可见", C.audio.get(cid_old) is not None)
check("library.enabled=False：is_deleted 仍为 0",
      C.reader.query_one(
          "SELECT is_deleted FROM audio_clips WHERE id=?", (cid_old,))["is_deleted"] == 0)
check("library.enabled=False：文件仍在原位",
      os.path.isfile(C.audio.abs_path(rel_old)))
C.config.data["voice"]["library"]["enabled"] = old_lib_enabled

print("[schema 落库等效验证（本机 WAL 侧车提交受限，改用连接内复核）]")
import db as db_mod  # noqa: E402

conn = sqlite3.connect(":memory:")
conn.row_factory = sqlite3.Row
db_mod.apply_schema(conn)
names = {r["name"] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")}
check("apply_schema 建出 audio_clips 表", "audio_clips" in names)
mcols = [r["name"] for r in conn.execute("PRAGMA table_info(messages)")]
check("新库 messages 带 audio_id 列", "audio_id" in mcols)
conn.close()

# 老库幂等补列：messages 旧表无 audio_id，跑迁移后应补出
old = sqlite3.connect(":memory:")
old.row_factory = sqlite3.Row
old.execute("CREATE TABLE game_sessions (id INTEGER PRIMARY KEY)")
old.execute(
    "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id INTEGER, role TEXT, "
    "content TEXT, content_type TEXT, asset_ids TEXT)")
db_mod._migrate_columns(old)
ocols = [r["name"] for r in old.execute("PRAGMA table_info(messages)")]
check("老库迁移补出 audio_id 列", "audio_id" in ocols)
old.close()

# 装配后的真实库（reader 连接）同样可见
live = C.reader.query_one(
    "SELECT name FROM sqlite_master WHERE type='table' AND name='audio_clips'")
check("装配库 sqlite_master 含 audio_clips", bool(live))
lcols = [r["name"] for r in C.reader.query("PRAGMA table_info(messages)")]
check("装配库 messages 含 audio_id 列", "audio_id" in lcols)

print(f"\n{'=' * 46}\n音频库/语音输入（V-D）：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
