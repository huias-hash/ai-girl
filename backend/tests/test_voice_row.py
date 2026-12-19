"""语音消息「保留原文 + 追加独立语音行」的数据层与上下文去重单测（2026-12-12 批D）。

用户报障（截图）：她回了文字 + 表情包，语音合成完成后**文字气泡整个消失**，只剩一个
语音气泡，展开转写还带 `[[stk:/images/stickers/xxx.png]]`。定案口径：
文字/表情原消息保留不动，语音作为一条**新的独立消息追加**在后面；上下文不能把两行
重复内容都喂给模型。

本测试锁死三件事（零出网，临时明文库）：
  1. `messages.voice_of_message_id` 列：建表自带 + 老库幂等补列 + 写入/读出；
  2. `HISTORY_VOICE_FILTER`：新追加语音行排除；老「就地翻转」语音行保留；
     用户自己发的语音保留；
  3. 老数据不被改写（voice_of_message_id IS NULL 的行原样）。

跑法：python tests/test_voice_row.py
"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_voice_row_")

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


import db as schema  # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from store import Store  # noqa: E402
from app.chat_pipeline import HISTORY_VOICE_FILTER  # noqa: E402


def tmp_db():
    tmp = tempfile.mkdtemp(prefix="aigirl_voice_row_db_")
    path = os.path.join(tmp, "database.db")
    w = DatabaseWriter(path)
    w.execute(schema.apply_schema)
    return path, w, Reader(path)


print("[① 列与迁移]")
path, writer, reader = tmp_db()
cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(messages)")}
check("新库建表自带 voice_of_message_id", "voice_of_message_id" in cols, str(sorted(cols)))

# 老库（没有该列）→ apply_schema 幂等补列
old_dir = tempfile.mkdtemp(prefix="aigirl_voice_row_old_")
old_path = os.path.join(old_dir, "database.db")
raw = sqlite3.connect(old_path)
raw.execute(
    "CREATE TABLE messages ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER,"
    " timestamp DATETIME DEFAULT CURRENT_TIMESTAMP, role TEXT NOT NULL,"
    " content TEXT NOT NULL, content_type TEXT DEFAULT 'text', model TEXT,"
    " prompt_tokens INTEGER DEFAULT 0, completion_tokens INTEGER DEFAULT 0,"
    " is_bookmarked INTEGER DEFAULT 0, bookmarked_by TEXT, annotation TEXT,"
    " game_session_id INTEGER, game_round_id INTEGER, asset_ids TEXT,"
    " segment_id INTEGER, priority INTEGER DEFAULT 3, is_deleted INTEGER DEFAULT 0,"
    " thought TEXT DEFAULT '', audio_id INTEGER DEFAULT NULL)")  # 缺 voice_of_message_id
raw.execute("INSERT INTO messages (session_id, role, content) VALUES (1, 'assistant', '老消息')")
raw.commit()
raw.close()
w2 = DatabaseWriter(old_path)
w2.execute(schema.apply_schema)
old_cols = {r[1] for r in sqlite3.connect(old_path).execute("PRAGMA table_info(messages)")}
check("老库补列成功（voice_of_message_id）", "voice_of_message_id" in old_cols, str(sorted(old_cols)))
old_row = sqlite3.connect(old_path).execute(
    "SELECT voice_of_message_id, content FROM messages WHERE id=1").fetchone()
check("老消息补列后 voice_of_message_id 为 NULL（不迁移不改写）",
      old_row[0] is None and old_row[1] == "老消息", str(old_row))
sqlite3.connect(old_path).close()

print("[② 写入与读出]")
store = Store(writer, reader, session_id_provider=lambda: 1)
plain_id = store.insert_message("assistant", "普通文字回复")
rows = reader.query("SELECT voice_of_message_id FROM messages WHERE id=?", (plain_id,))
check("普通 insert_message 不写 voice_of_message_id（NULL）",
      rows[0]["voice_of_message_id"] is None, str(dict(rows[0])))

voice_id = store.insert_message("assistant", "干净转写文本", content_type="voice",
                                audio_id=7, voice_of_message_id=plain_id)
got = store.get_message(voice_id)
check("insert_message 支持 voice_of_message_id 并落库",
      got["voice_of_message_id"] == plain_id, str(dict(got)))
check("get_message 返回 audio_id / content_type",
      got["audio_id"] == 7 and got["content_type"] == "voice", str(dict(got)))

async def _async_insert():
    return await store.insert_message_async("assistant", "异步干净转写",
                                            content_type="voice", audio_id=8,
                                            voice_of_message_id=plain_id)
import asyncio  # noqa: E402
async_id = asyncio.run(_async_insert())
async_row = store.get_message(async_id)
check("insert_message_async 同样支持 voice_of_message_id",
      async_row["voice_of_message_id"] == plain_id and async_row["audio_id"] == 8,
      str(dict(async_row)))

print("[③ 上下文过滤（HISTORY_VOICE_FILTER）]")
# 造四类行：源文字行（plain_id 已存在）/ 新追加语音行（voice_id）/ 老翻转语音行 / 用户语音
old_flipped = store.insert_message("assistant", "老的就地翻转语音（原文字）", content_type="voice",
                                  audio_id=9)
user_voice = store.insert_message("user", "用户自己发的语音转写", content_type="voice",
                                  audio_id=10)
ctx_rows = reader.query(
    f"SELECT id, role, content_type, voice_of_message_id FROM messages "
    f"WHERE session_id=? AND is_deleted=0 AND {HISTORY_VOICE_FILTER} ORDER BY id",
    (1,))
ids = [r["id"] for r in ctx_rows]
check("新追加语音行不进上下文（voice_of_message_id 非空）", voice_id not in ids, str(ids))
check("异步追加的语音行同样不进上下文", async_id not in ids, str(ids))
check("源文字行仍在上下文里（她说过的话没丢）", plain_id in ids, str(ids))
check("老翻转语音行仍保留在上下文里（不迁移老数据）", old_flipped in ids, str(ids))
check("用户自己发的语音仍保留", user_voice in ids, str(ids))
check("过滤后行数 = 3（文字行 + 老翻转 + 用户语音）", len(ids) == 3, str(ids))

# 老翻转行 voice_of_message_id 仍是 NULL（没被新逻辑补写）
old_row2 = reader.query("SELECT voice_of_message_id, content_type FROM messages WHERE id=?",
                        (old_flipped,))[0]
check("老翻转语音行 voice_of_message_id 保持 NULL", old_row2["voice_of_message_id"] is None,
      str(dict(old_row2)))

# 反面：用「错误口径」（只按 content_type 过滤）会丢老语音行，证明本过滤是必要的
wrong = reader.query(
    "SELECT id FROM messages WHERE session_id=? AND is_deleted=0 AND content_type != 'voice'",
    (1,))
check("对照：只按 content_type 过滤会丢掉老翻转语音行",
      old_flipped not in [r["id"] for r in wrong])

print(f"\n===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
