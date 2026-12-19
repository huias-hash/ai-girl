"""数据库 schema（DDL）与常用读写帮助函数。

表集合对齐需求 03/01/09：messages / token_stats / settings / sessions /
events / memories / todos / annotations。

只读访问建议用 db.Reader，写操作一律走 db.DatabaseWriter。
"""
import logging
import sqlite3

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT DEFAULT '默认会话',
    active_persona_id TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    is_active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    content_type TEXT DEFAULT 'text',
    model TEXT,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    is_bookmarked INTEGER DEFAULT 0,
    bookmarked_by TEXT,
    annotation TEXT,
    game_session_id INTEGER,
    game_round_id INTEGER,
    asset_ids TEXT,
    segment_id INTEGER,
    priority INTEGER DEFAULT 3,
    is_deleted INTEGER DEFAULT 0,
    thought TEXT DEFAULT '',
    -- 语音消息追加行（2026-12-12 批D）：新语音行指向源文字消息 id；
    -- NULL = 普通消息 / 用户自己发的语音 / 老的就地翻转语音行（保留在上下文里）
    voice_of_message_id INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS token_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date DATE NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    cache_hit_tokens INTEGER DEFAULT 0,
    cache_miss_tokens INTEGER DEFAULT 0
);

-- LLM 调用流水（2026-09-10 体检新增，需求 09：call_log）：每次模型调用一行，
-- 用途标注 purpose（聊天/记忆精选/日记/游戏决策…）。运行期数据，随 retention 物理清理。
CREATE TABLE IF NOT EXISTS call_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    cache_hit_tokens INTEGER DEFAULT 0,
    cache_miss_tokens INTEGER DEFAULT 0,
    marker TEXT DEFAULT ''
);

-- 游戏用途提示词快照（2026-09-25 模型请求面板·对局复盘）：游戏台词/决策/修复/
-- 重发每次调用一行，"她当时看到了什么"事后可回查。messages=脱敏后 JSON
-- （单条 content 超 8000 字截断）。运行期数据，随 retention 物理清理。
CREATE TABLE IF NOT EXISTS llm_prompt_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    purpose TEXT NOT NULL,
    model TEXT,
    ok INTEGER DEFAULT 1,
    error TEXT,
    reply_chars INTEGER DEFAULT 0,
    input_chars INTEGER DEFAULT 0,
    session_id INTEGER,
    round_id INTEGER,
    messages TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    type TEXT NOT NULL,
    importance INTEGER DEFAULT 2,
    payload TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    source_table TEXT,
    source_ids TEXT,
    processed INTEGER DEFAULT 0,
    actor TEXT DEFAULT 'user',
    -- 事件情绪标签（批A 2026-10-01）：五枚举 开心/伤心/生气/平静/激动（emotion.EMOTION_LABELS）；
    -- NULL=未打标（历史行不回填）。低基数（恒 5 值）不加索引——按 emotion 过滤
    -- 只走 store.search_events 的小 limit 组合查询，全表扫代价可忽略。
    emotion TEXT
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    persona_id TEXT,
    content TEXT NOT NULL,
    kind TEXT DEFAULT 'fact',
    intimate INTEGER DEFAULT 0,
    keywords TEXT DEFAULT '',
    importance REAL DEFAULT 2.0,
    decay REAL DEFAULT 1.0,
    hit_count INTEGER DEFAULT 0,
    embedding TEXT,
    source_event_id INTEGER,
    due_at DATETIME,
    processed_for_proactive INTEGER DEFAULT 0,
    search_text TEXT DEFAULT '',
    superseded_by INTEGER DEFAULT NULL,
    stale_check_at DATETIME DEFAULT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    is_deleted INTEGER DEFAULT 0
);

-- 她对用户的印象（09-11 用户提案）：评价层，与 memories 的事实层分离。
-- 用户定案：对她私有——不进任何面板，只注入她自己的提示词。
CREATE TABLE IF NOT EXISTS impressions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'point',        -- overall(总印象，恒一行) | point(印象点)
    stance TEXT NOT NULL DEFAULT 'neutral',    -- pos | neg | neutral
    content TEXT NOT NULL,
    source_ids TEXT,                           -- JSON：来源消息/事件 id
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    content TEXT NOT NULL,
    due_date DATETIME,
    done INTEGER DEFAULT 0,
    reminder_sent INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER,
    kind TEXT NOT NULL,
    value TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 游戏：一局对局的生命周期（单例活跃约束由 GameService 内存 Gate 保证）
-- status: betting → playing → settled | abandoned；引擎快照 JSON 落库供崩溃恢复
-- 表情库（01·1.7 / I2 详设 2026-09-08）：她的表情包与 emoji 表；
-- 删除一律软删除（is_deleted=1 双端默认不可见，铁律 15）
CREATE TABLE IF NOT EXISTS stickers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    file TEXT NOT NULL DEFAULT '',
    description TEXT DEFAULT '',
    source TEXT NOT NULL DEFAULT 'user_upload',
    emoji TEXT DEFAULT '',
    use_count INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    file_hash TEXT NOT NULL DEFAULT '',
    dhash TEXT NOT NULL DEFAULT '',
    phash TEXT NOT NULL DEFAULT '',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 音频库（2026-12-07 语音输入/输出）：她的 TTS 产物与用户的语音输入。
-- 文件落 data/audio/，库里只存路径 + 转写文本（元信息），不存二进制（铁律 4）。
-- 删除一律软删除（is_deleted=1 双端默认不可见，铁律 15）；file 存 /audio/<文件名> 相对路径。
CREATE TABLE IF NOT EXISTS audio_clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL DEFAULT '',
    file TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'user',
    engine TEXT NOT NULL DEFAULT '',
    message_id INTEGER,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    file_hash TEXT NOT NULL DEFAULT '',
    is_favorite INTEGER NOT NULL DEFAULT 0,
    use_count INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_audio_favorite ON audio_clips(is_favorite);
CREATE INDEX IF NOT EXISTS idx_audio_msg ON audio_clips(message_id);

CREATE TABLE IF NOT EXISTS game_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    game_type TEXT NOT NULL DEFAULT 'blackjack',
    status TEXT NOT NULL DEFAULT 'betting',
    bet INTEGER DEFAULT 0,
    her_stake INTEGER DEFAULT 0,
    outcome TEXT,
    player_hand TEXT,
    dealer_hand TEXT,
    snapshot TEXT,
    double_used INTEGER DEFAULT 0,
    started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    ended_at DATETIME
);

-- 游戏每回合动作审计；UNIQUE(session_id, round_seq) 防双写/重放
CREATE TABLE IF NOT EXISTS game_rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_session_id INTEGER NOT NULL,
    round_seq INTEGER NOT NULL,
    actor TEXT DEFAULT 'user',
    action TEXT NOT NULL,
    params TEXT,
    result TEXT,
    fallback INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(game_session_id, round_seq)
);

-- 主动行为：每个周期"要不要主动"的判断与结果（A 详设 §2.11）
-- status: sent/skip/dnd_skipped/game_deferred/cooldown/recent_chat/ai_fail/dedup_blocked/night_capped
CREATE TABLE IF NOT EXISTS proactive_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT,
    status TEXT NOT NULL,
    event_id INTEGER,
    input_snapshot TEXT,
    action TEXT,
    content TEXT,
    reason TEXT,
    confidence REAL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 通知历史：同一事件只送达一次（event_id/notif_key 双 UNIQUE，A 详设 §2.7）
-- status: sent/deferred/failed
CREATE TABLE IF NOT EXISTS notification_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER UNIQUE,
    notif_key TEXT UNIQUE,
    channel_used TEXT,
    status TEXT DEFAULT 'sent',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 搜索留痕（S 详设 §1.3.2：本地只留"够还原"的记录；搜索词存 hash 于缓存，正文不落盘）
-- status: ok/empty/all_failed/read_fail/low_ratio/blocked/rate_limited
CREATE TABLE IF NOT EXISTS search_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    source_chain TEXT,
    cache_hit INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 世界书（02·2.4 / W 详设 §2.1）：关键词 → 注入内容 的知识条目
CREATE TABLE IF NOT EXISTS worldbook_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT,
    name TEXT NOT NULL,
    content TEXT DEFAULT '',
    keys_json TEXT DEFAULT '[]',
    match_mode TEXT DEFAULT 'any',
    regex_source TEXT,
    constant INTEGER DEFAULT 0,
    selective INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    injection_position INTEGER DEFAULT 0,
    anchor TEXT DEFAULT 'after_char',
    priority INTEGER DEFAULT 0,
    injection_order INTEGER DEFAULT 0,
    probability REAL DEFAULT 1,
    cooldown_sec INTEGER DEFAULT 0,
    scan_depth INTEGER DEFAULT 5,
    case_sensitive INTEGER DEFAULT 0,
    exclude_recursion INTEGER DEFAULT 0,
    hit_count INTEGER DEFAULT 0,
    last_hit_at REAL,
    source TEXT DEFAULT 'global',
    import_batch_id TEXT,
    is_deleted INTEGER NOT NULL DEFAULT 0,  -- 软删除（铁律 15）
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 情感状态（03 §3.7 P1 / D4 2026-09-09）：五维 0-1，便宜模型段末判定增量，
-- 读时向基线指数回归（半衰期 emotion.half_life_h），单行 per persona
CREATE TABLE IF NOT EXISTS emotion_state (
    persona_id TEXT PRIMARY KEY,
    happiness REAL DEFAULT 0.6,
    affection REAL DEFAULT 0.45,
    loneliness REAL DEFAULT 0.3,
    curiosity REAL DEFAULT 0.5,
    playfulness REAL DEFAULT 0.5,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 亲密度（硬约束 8 / D 详设 §2.8）：单行 per persona，closeness 累计值驱动 L1~L4
CREATE TABLE IF NOT EXISTS relationship (
    persona_id TEXT PRIMARY KEY,
    closeness REAL DEFAULT 0,
    trust REAL DEFAULT 0,
    first_met_at TEXT,
    last_active_date TEXT,
    today_gain REAL DEFAULT 0,
    days_together INTEGER DEFAULT 0,
    stage TEXT DEFAULT 'stranger',
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 日记（D 详设 §2.3）：每天一线，UNIQUE(persona_id, diary_date) 幂等主键
CREATE TABLE IF NOT EXISTS diary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT,
    diary_date TEXT NOT NULL,
    is_supplement INTEGER DEFAULT 0,
    rationale TEXT,
    is_deleted INTEGER DEFAULT 0,
    user_edited INTEGER DEFAULT 0,
    version INTEGER DEFAULT 1,
    body_first_person TEXT,
    source_event_ids TEXT,
    emotion_snapshot TEXT,
    generated_by TEXT,
    status TEXT DEFAULT 'done',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(persona_id, diary_date)
);

-- 日/月总结（D 详设 §2.3）：客观第三人称，UNIQUE(persona_id, type, summary_date) 幂等
CREATE TABLE IF NOT EXISTS summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT,
    type TEXT NOT NULL,
    summary_date TEXT NOT NULL,
    is_supplement INTEGER DEFAULT 0,
    model TEXT,
    content TEXT,
    source_event_ids TEXT,
    source_summary_ids TEXT,
    last_injected TEXT,
    is_deleted INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(persona_id, type, summary_date)
);

-- 经济系统：单行钱包（id=1）；her_purse=她的零花钱（彩头闭环，非记账级）
CREATE TABLE IF NOT EXISTS economy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    currency_name TEXT DEFAULT '金币',
    balance INTEGER DEFAULT 1000,
    total_earned INTEGER DEFAULT 0,
    total_spent INTEGER DEFAULT 0,
    her_purse INTEGER DEFAULT 200,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 她的说说（空间动态，2026-09-10 定案）：与日记分离的碎片化分享
CREATE TABLE IF NOT EXISTS moments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    source TEXT DEFAULT 'share',
    liked INTEGER DEFAULT 0,
    liked_rewarded INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 流水：source_event_id UNIQUE 是结算/退款幂等的最后一道防线
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    amount INTEGER NOT NULL,
    balance_after INTEGER NOT NULL,
    description TEXT,
    source_event_id INTEGER,
    game_session_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_messages_time ON messages(timestamp);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
CREATE INDEX IF NOT EXISTS idx_messages_bookmark ON messages(is_bookmarked);
CREATE INDEX IF NOT EXISTS idx_messages_game ON messages(game_session_id);
CREATE INDEX IF NOT EXISTS idx_token_stats_date ON token_stats(date);
CREATE INDEX IF NOT EXISTS idx_call_log_created ON call_log(created_at);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);
CREATE INDEX IF NOT EXISTS idx_memories_session ON memories(session_id);
CREATE INDEX IF NOT EXISTS idx_memories_deleted ON memories(is_deleted);
CREATE INDEX IF NOT EXISTS idx_annotations_message ON annotations(message_id);
CREATE INDEX IF NOT EXISTS idx_game_rounds_session ON game_rounds(game_session_id);
CREATE INDEX IF NOT EXISTS idx_proactive_created ON proactive_log(created_at);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
CREATE INDEX IF NOT EXISTS idx_notifications_key ON notification_history(notif_key);
CREATE INDEX IF NOT EXISTS idx_search_log_created ON search_log(created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_diary_persona_date ON diary(persona_id, diary_date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_summaries_persona_type_date
    ON summaries(persona_id, type, summary_date);
CREATE INDEX IF NOT EXISTS idx_transactions_event ON transactions(source_event_id);
-- 按局对账/查流水（games/service.py 崩溃恢复结算、routers.data 流水查询走 game_session_id）
CREATE INDEX IF NOT EXISTS idx_transactions_game ON transactions(game_session_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_source_event
    ON transactions(source_event_id) WHERE source_event_id IS NOT NULL;

-- 独钓（solo fishing，2026-12-14）：玩家钱包/图鉴/鱼护/每日配额/抛竿台账+幂等。
-- 权威数值表在 games/fishing_solo.py（对齐 godot-shell-src/.../solo_data.gd）。
CREATE TABLE IF NOT EXISTS fishing_profile (
    id INTEGER PRIMARY KEY CHECK (id=1),
    coins INTEGER DEFAULT 0,
    points INTEGER DEFAULT 0,
    gear_rod INTEGER DEFAULT 0,
    gear_line INTEGER DEFAULT 0,
    gear_hook INTEGER DEFAULT 0,
    spot TEXT DEFAULT 'stream',
    spots_unlocked TEXT DEFAULT '["stream"]',
    baits TEXT DEFAULT '{"dough":3}',
    items TEXT DEFAULT '{}',
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fishing_dex (
    species_id TEXT PRIMARY KEY,
    count INTEGER DEFAULT 0,
    best_weight REAL DEFAULT 0,
    first_at DATETIME,
    best_stars INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS fishing_inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    species_id TEXT NOT NULL,
    name TEXT,
    size TEXT,
    weight REAL,
    stars INTEGER DEFAULT 1,
    perfect INTEGER DEFAULT 0,
    caught_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'creel'   -- creel / kept / sold / gifted / released / reported / used
);

CREATE TABLE IF NOT EXISTS fishing_daily (
    day TEXT PRIMARY KEY,
    gifts_used INTEGER DEFAULT 0,
    shares_used INTEGER DEFAULT 0,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fishing_catches (
    cast_id TEXT PRIMARY KEY,
    spot TEXT,
    bait TEXT,
    species_id TEXT,
    rarity TEXT,
    size TEXT,
    weight REAL,
    stars INTEGER DEFAULT 1,
    perfect INTEGER DEFAULT 0,
    chest INTEGER DEFAULT 0,
    outcome TEXT,
    fish_id INTEGER,
    settled INTEGER DEFAULT 0,
    payload TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_fishing_catches_cast ON fishing_catches(cast_id);
"""

# 收藏双写一致性（2026-09-09 体检）：历史重复 bookmark 行先去重（保留最早一条），
# 再上 (message_id, kind, value) 唯一约束——防重复收藏行与双侧互覆导致
# 收藏列表（annotations）与消息标记位（messages）漂移。幂等可重复执行。
_POST_SCHEMA_SQL = (
    "DELETE FROM annotations WHERE kind='bookmark' AND id NOT IN ("
    " SELECT MIN(id) FROM annotations WHERE kind='bookmark'"
    " GROUP BY message_id, kind, value)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_annotations_msg_kind_value "
    "ON annotations(message_id, kind, value)",
)


def _ensure_fts(conn: sqlite3.Connection) -> None:
    """M-A：memories FTS5 外部内容表 + 增/改/删同步触发器。

    FTS5 被编译裁剪时静默跳过——retrieve 侧 `_has_fts()` 探测为 False 走全表扫
    降级，不影响启动。AU 触发器带 `search_text` 等值守卫：decay_stale 批量 UPDATE、
    record_hit、processed_for_proactive 等非内容更新逐行不碰 FTS（文档 §3.2 性能坑）。
    """
    try:
        conn.executescript(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                search_text, content='memories', content_rowid='id', tokenize='unicode61'
            );
            CREATE TRIGGER IF NOT EXISTS memories_fts_ai AFTER INSERT ON memories BEGIN
              INSERT INTO memories_fts(rowid, search_text) VALUES (new.id, new.search_text);
            END;
            CREATE TRIGGER IF NOT EXISTS memories_fts_ad AFTER DELETE ON memories BEGIN
              INSERT INTO memories_fts(memories_fts, rowid, search_text)
              VALUES('delete', old.id, old.search_text);
            END;
            CREATE TRIGGER IF NOT EXISTS memories_fts_au AFTER UPDATE ON memories
            WHEN old.search_text IS NOT new.search_text BEGIN
              INSERT INTO memories_fts(memories_fts, rowid, search_text)
              VALUES('delete', old.id, old.search_text);
              INSERT INTO memories_fts(rowid, search_text) VALUES (new.id, new.search_text);
            END;
            """)
    except sqlite3.OperationalError:
        logger.warning("FTS5 unavailable, memory retrieval falls back to full scan")


SCHEMA_VERSION = 1  # 2026-09-10 起点版本（需求 03：schema_version 迁移机制）


def get_schema_version(conn: sqlite3.Connection) -> int:
    """读取库结构版本（PRAGMA user_version，SQLite 原生单整数版本槽）。"""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def apply_schema(conn: sqlite3.Connection):
    """建表 + 幂等迁移 + 版本图章。

    迁移分两层：
    - 加列/建索引类：继续走 _migrate_columns 的幂等清单（无需版本号）；
    - 破坏性变更（改类型/拆表/数据重排）：新增 SCHEMA_VERSION 并在
      _migrate_versions 里挂 vN→vN+1 步骤，按 user_version 断点续跑。
    """
    old_version = get_schema_version(conn)
    conn.executescript(SCHEMA)
    for sql in _POST_SCHEMA_SQL:
        conn.execute(sql)
    _ensure_fts(conn)
    _migrate_columns(conn)
    _run_version_migrations(conn, old_version)
    _one_off_cleanups(conn)
    if get_schema_version(conn) != SCHEMA_VERSION:
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def _run_version_migrations(conn: sqlite3.Connection, from_version: int):
    """破坏性迁移步骤表：{目标版本: 迁移函数}，按版本序断点续跑。

    现在 v1 是干净起点，表为空；将来第一个破坏性变更加
    ``2: _migrate_v1_to_v2`` 即可（老库 user_version=0 时视为 1 起步）。
    """
    steps = {
        # 2: _migrate_v1_to_v2,
    }
    start = max(from_version, 1)
    for target in sorted(v for v in steps if v > start):
        steps[target](conn)
        conn.execute(f"PRAGMA user_version={target}")


def _one_off_cleanups(conn: sqlite3.Connection):
    """一次性数据清理（settings 旗标幂等，重构方案 4.2）。"""
    done = conn.execute(
        "SELECT value FROM settings WHERE key='migration.embedding_cleared'").fetchone()
    if not done:
        # memories.embedding 历史上存的是无意义假向量（从未被读回，体检 P2-8）：停写并清空
        conn.execute("UPDATE memories SET embedding=NULL WHERE embedding IS NOT NULL")
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('migration.embedding_cleared', '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'")
    # M-A：FTS5 外部内容表首次建出后回填老数据（幂等旗标；search_text 由 Python 侧
    # 自愈补算后，manager 启动期还会再跑一次 rebuild 兜漏）。FTS5 不可用时跳过。
    fts_done = conn.execute(
        "SELECT value FROM settings WHERE key='memory.fts_rebuilt'").fetchone()
    if not fts_done:
        try:
            conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
        except sqlite3.OperationalError:
            pass
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('memory.fts_rebuilt', '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'")


def _migrate_columns(conn: sqlite3.Connection):
    """老库补列（幂等）：新库建表已带列，老库走 ALTER。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(game_sessions)")}
    if "snapshot" not in cols:
        conn.execute("ALTER TABLE game_sessions ADD COLUMN snapshot TEXT")
    # 主动行为（04 章/A 详设）：事件触发源标记 + 待办记忆的到期与提醒标记
    for table, col, ddl in (
        ("events", "actor", "TEXT DEFAULT 'user'"),
        # 事件情绪标签（批A 2026-10-01）：老库幂等补列，历史行保持 NULL=未打标
        ("events", "emotion", "TEXT"),
        ("memories", "due_at", "DATETIME"),
        ("memories", "processed_for_proactive", "INTEGER DEFAULT 0"),
        ("worldbook_entries", "is_deleted", "INTEGER NOT NULL DEFAULT 0"),
        ("token_stats", "cache_hit_tokens", "INTEGER DEFAULT 0"),
        ("token_stats", "cache_miss_tokens", "INTEGER DEFAULT 0"),
        # 预算闸跳过标记（2026-12-06 P0-1）：marker='budget_skip' = 本次调用被预算拦下
        ("call_log", "marker", "TEXT DEFAULT ''"),
        # 她的内心想法（2026-09-10）：回复后后台生成，挂在 assistant 消息上随历史注入
        ("messages", "thought", "TEXT DEFAULT ''"),
        # 语音消息关联音频库行（2026-12-07 语音输入/音频库）；NULL=普通文本/图片消息
        ("messages", "audio_id", "INTEGER DEFAULT NULL"),
        # 语音消息独立行（2026-12-12 批D）：她的语音不再把文字气泡就地翻成语音，
        # 而是**追加**一条 voice 行并指向源文字消息 id；NULL=普通消息/用户语音/老翻转行
        ("messages", "voice_of_message_id", "INTEGER DEFAULT NULL"),
        # 说说点赞奖励标记（2026-09-10 体检 P3）：只对首次点赞发情绪奖励
        ("moments", "liked_rewarded", "INTEGER DEFAULT 0"),
        # 私密记忆标记（2026-09-10 亲密度分级注入，需求 03:35）：L1 不注入进提示词
        ("memories", "intimate", "INTEGER DEFAULT 0"),
        # 记忆关键词（需求 03:25：jieba 写入时分词，零 AI）
        ("memories", "keywords", "TEXT DEFAULT ''"),
        # M-A（2026-12-06）：FTS5 索引文本（Python 侧 jieba 算好落库，SQLite 内无 jieba）
        ("memories", "search_text", "TEXT DEFAULT ''"),
        # M-B（2026-12-06）：取代链——旧行 superseded_by=新行 id；NULL=未被取代。
        # 不加 is_stale 布尔列：过期是「被谁取代」的关系，不是布尔状态
        ("memories", "superseded_by", "INTEGER DEFAULT NULL"),
        ("memories", "stale_check_at", "DATETIME DEFAULT NULL"),
        # 同图去重（2026-10-12）：stickers 内容哈希，同字节图只留一行活记录
        ("stickers", "file_hash", "TEXT DEFAULT ''"),
        # 三重漏斗视觉指纹（2026-10-14）：dhash/phash 抓复制/下载/转格式/缩放变体
        ("stickers", "dhash", "TEXT DEFAULT ''"),
        ("stickers", "phash", "TEXT DEFAULT ''"),
        # 她的零花钱 + 对局彩头（2026-09-10 游戏批：押注闭环）
        ("economy", "her_purse", "INTEGER DEFAULT 200"),
        ("game_sessions", "her_stake", "INTEGER DEFAULT 0"),
    ):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if not cols:
            # 表还不存在（测试可能只建部分表）：跳过——将来建表时 DDL 自带新列
            continue
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def ensure_default_session(conn: sqlite3.Connection, persona_id: str) -> int:
    """确保存在一个活跃会话，返回其 id。"""
    row = conn.execute(
        "SELECT id FROM sessions WHERE is_active=1 LIMIT 1"
    ).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO sessions (name, active_persona_id, is_active) VALUES (?, ?, 1)",
        ("默认会话", persona_id),
    )
    return cur.lastrowid