# -*- coding: utf-8 -*-
"""批A表情包·真身库只读诊断（2026-09-23）。

三问：她全史发过多少贴纸消息（[[stk: 占位）与最后时间 / 09-15 之后普通聊天量
（对照"没聊天"假设）/ 未命中落库的旧协议 [表情: 痕迹计数。
注意：call_log 表只存 token 计数不存生成文本（db.py DDL 所限），
故以 purpose=聊天 的调用量 + messages 表里未解析的 [表情: 标记作替代证据。
铁律：sqlite3 以 URI mode=ro 只读打开，绝不写真身库；真身后端在跑也不受影响。
"""
import os
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_DB = Path(os.environ.get("APPDATA", "")) / "ai-desktop-companion" / "data" / "database.db"
db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB
if not db_path.is_file():
    print(f"[!] 找不到真身库：{db_path}")
    sys.exit(1)

# file: URI + mode=ro：SQLite 层面拒绝任何写，只读担保
con = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
q = lambda sql, args=(): con.execute(sql, args).fetchall()  # noqa: E731

print(f"=== 真身库只读诊断：{db_path} ===\n")

print("--- 1. 贴纸消息（content 含 [[stk: 占位，落库前解析产物）---")
row = q("SELECT COUNT(*) c, MIN(timestamp) a, MAX(timestamp) b FROM messages "
        "WHERE content LIKE '%[[stk:%'")[0]
print(f"全史条数: {row['c']}    首条: {row['a']}    末条: {row['b']} (UTC)")
for r in q("SELECT role, COUNT(*) c FROM messages WHERE content LIKE '%[[stk:%' GROUP BY role"):
    print(f"  role={r['role']}: {r['c']}")
print("末尾 3 条样本：")
for r in q("SELECT id, timestamp, role, substr(content, 1, 90) s FROM messages "
           "WHERE content LIKE '%[[stk:%' ORDER BY id DESC LIMIT 3"):
    print(f"  #{r['id']} {r['timestamp']} [{r['role']}] {r['s']!r}")

print("\n--- 2. 普通聊天量（game_session_id IS NULL，未删）---")
row = q("SELECT COUNT(*) c, MAX(timestamp) b FROM messages "
        "WHERE game_session_id IS NULL AND is_deleted=0")[0]
print(f"全史条数: {row['c']}    最后一条消息: {row['b']} (UTC)")
for r in q("SELECT role, COUNT(*) c FROM messages WHERE game_session_id IS NULL "
           "AND is_deleted=0 GROUP BY role"):
    print(f"  role={r['role']}: {r['c']}")
row = q("SELECT COUNT(*) c FROM messages WHERE game_session_id IS NULL AND is_deleted=0 "
        "AND timestamp >= '2026-09-15'")[0]
print(f"2026-09-15（UTC）之后条数: {row['c']}")

print("\n--- 3. call_log 调用量（该表只存 token 计数，无生成文本可查）---")
for r in q("SELECT purpose, COUNT(*) c, MIN(created_at) a, MAX(created_at) b "
           "FROM call_log GROUP BY purpose ORDER BY c DESC"):
    print(f"  {r['purpose']}: {r['c']} 次  ({r['a']} ~ {r['b']})")
row = q("SELECT COUNT(*) c FROM call_log WHERE purpose LIKE '%聊天%'")[0]
print(f"purpose 含'聊天'合计: {row['c']} 次（≈她生成回复的次数，对照贴纸消息条数）")

print("\n--- 4. 旧协议痕迹：落库文本里仍有未解析的 [表情:（=她生成了标记但名字未命中）---")
# 只看 assistant：用户也可能手打字面 [表情:名字]（2026-10-15 用户侧行内表情协议），
# 那是用户输入不是她的协议漏网
row = q("SELECT COUNT(*) c FROM messages WHERE role='assistant' "
        "AND content LIKE '%[表情:%' AND content NOT LIKE '%[[stk:%'")[0]
print(f"条数: {row['c']}")
for r in q("SELECT id, timestamp, substr(content, 1, 90) s FROM messages "
           "WHERE role='assistant' AND content LIKE '%[表情:%' "
           "AND content NOT LIKE '%[[stk:%' ORDER BY id DESC LIMIT 5"):
    print(f"  #{r['id']} {r['timestamp']} {r['s']!r}")

print("\n--- 5. 表情库现状（注入面的家底）---")
row = q("SELECT COUNT(*) c FROM stickers WHERE is_deleted=0")[0]
print(f"可见表情: {row['c']} 张")
row = q("SELECT COUNT(*) c FROM stickers WHERE is_deleted=1")[0]
print(f"软删表情: {row['c']} 张（铁律15：她与用户都不可见）")
row = q("SELECT COUNT(*) c FROM stickers WHERE is_deleted=0 AND description != ''")[0]
print(f"可见且带一句话语义: {row['c']} 张")

con.close()
print("\n（完）所有查询均为 mode=ro 只读。")
