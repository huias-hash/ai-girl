"""装配层：路径常量、日志、全部单例组装与 FastAPI 骨架（自 main.py 装配段整体迁入）。

职责（需求 10.2）：按依赖顺序组装 config/DB/persona/events/store/economy/models/
memory/summarizer/game/dnd/proactive/search/relationship/diary/worldbook，并持有
FastAPI app、本机访问护栏（重构方案 0.2）、lifespan、/health、/avatar、静态挂载。
约束：业务模块一律 `from app import composition as C` 后经 C.xxx 访问单例——
chat_model 会被 init_models() 重新赋值，直接 from-import 会拿到旧值。
"""
import asyncio
import logging
import json
import os
import random
import shutil
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config import Config
import security.db_crypto as db_crypto
from core.db_writer import DatabaseWriter, Reader
import db as schema
import agent_tools  # noqa: F401  （agent 工具注册表，聊天管线经 C.agent_tools 访问）
from core.event_bus import EventBus
from core.failover import FailoverHelper
from persona import PersonaManager
import presets  # noqa: F401  （保留原名供 main.py re-export / 设置面板使用）
from economy import Economy
from games import commentary
from games.service import GameService
from models.factory import create_chat_model, create_embedding_model
from models import base as _models_base
from models.base import BudgetExceeded
from proactive.dnd import DndManager
from proactive.loop import ProactiveLoop
from relationship import RelationshipManager
from diary.manager import DiaryManager
from worldbook import WorldBookManager
from search.manager import SearchManager
from prompt_builder import PromptBuilder
from prompt_store import PromptStore
from memory.manager import MemoryManager
from memory.summarizer import EventSummarizer
from store import Store
from token_counter import TokenCounter

# ---- 数据目录（以本文件位置为锚，独立于工作目录/启动方式）----
# （自 main.py 迁入：原锚点是 main.py 所在目录；迁入 app/ 子包后上跳一级，backend/ 锚点不变）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(os.path.join(DATA_DIR, "logs"), exist_ok=True)
IMAGES_DIR = os.path.join(DATA_DIR, "images")
os.makedirs(IMAGES_DIR, exist_ok=True)
# 音频库目录（2026-12-07 语音输入/音频库）：用户语音输入 + 她的 TTS 转正产物；
# 先于下方 /audio 静态挂载建出（StaticFiles 初始化校验目录存在）。
AUDIO_DIR = os.path.join(DATA_DIR, "audio")
os.makedirs(AUDIO_DIR, exist_ok=True)
# TTS 合成缓存目录（2026-12-08 T-A/T-B）：产物落 data/tts/，不进 data/images/（铁律 5）；
# 先于 /tts 静态挂载建出（StaticFiles 初始化校验目录存在）。
TTS_DIR = os.path.join(DATA_DIR, "tts")
os.makedirs(TTS_DIR, exist_ok=True)
_PORT = int(os.environ.get("AIGIRL_PORT", "8765"))
# P4 语音走网络地址：默认回环（桌面行为一字不变）；跨机/手机联调时经
# AIGIRL_PUBLIC_BASE_URL 显式给一个对端可达的 http(s) 基址，合成产物 abs_url
# 才不是手机打不开的 127.0.0.1。留空 = 仍走回环。
_public_base = (os.environ.get("AIGIRL_PUBLIC_BASE_URL") or "").strip().rstrip("/")
BASE_URL = _public_base or f"http://127.0.0.1:{_PORT}"
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
DB_PATH = os.path.join(DATA_DIR, "database.db")
PERSONAS_DIR = os.path.join(DATA_DIR, "personas")

# ---- 日志（5MB×3 轮转，防长跑无限膨胀拖垮 get_logs，重构方案 0.11）----
# 2026-10-18 启动韧性：app.log 可能被杀软/旧进程/漫游配置锁住。日志文件打不开
# 绝不能拖死整个后端（否则 Electron 看到的是 PermissionError 无限重启）。
LOG_PATH = os.path.join(DATA_DIR, "logs", "app.log")
_PRIMARY_LOG_NAME = os.path.basename(LOG_PATH)


def _make_log_file_handler():
    candidates = [
        LOG_PATH,
        os.path.join(DATA_DIR, "logs", "app_fallback.log"),
        os.path.join(DATA_DIR, "logs",
                     f"app_fallback_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"),
    ]
    for path in candidates:
        try:
            fh = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024,
                                     backupCount=3, encoding="utf-8")
            if path != LOG_PATH:
                globals()["LOG_PATH"] = path
                print(f"[logging] primary log unavailable; using {path}",
                      file=sys.stderr)
            return fh
        except OSError as e:
            print(f"[logging] cannot open {path} ({type(e).__name__}, errno={e.errno})",
                  file=sys.stderr)
    print("[logging] no writable log file; stderr only", file=sys.stderr)
    return None


_log_file_handler = _make_log_file_handler()
_log_handlers = [logging.StreamHandler(sys.stdout)]
if _log_file_handler is not None:
    _log_handlers.insert(0, _log_file_handler)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=_log_handlers,
)
logger = logging.getLogger(__name__)

# ============================================================
# 装配：按依赖顺序组装各模块（本文件唯一职责之一，自 main.py 迁入）
# ============================================================
def _assert_data_dir_writable():
    """启动期写探针：数据目录不可写时给一条人能看懂的英文错误（stderr 防乱码）。

    典型场景：从带文件沙箱的终端启动（进程继承“工作区外只读”），或杀软/受控文件夹
    拦截。没有写权限时数据库/日志/配置都跑不了，必须在装配前 fail fast。
    """
    probe = os.path.join(DATA_DIR, f".write_probe_{os.getpid()}")
    try:
        with open(probe, "w", encoding="ascii") as f:
            f.write("ok")
    except OSError as e:
        msg = (
            f"[startup] DATA_DIR is not writable: {DATA_DIR} "
            f"({type(e).__name__}, errno={e.errno}).\n"
            "[startup] If this app was started from a sandboxed terminal/agent, close it "
            "and launch the app from Windows Explorer or a normal terminal. "
            "Otherwise add the data directory to antivirus / Controlled Folder Access "
            "exclusions."
        )
        print(msg, file=sys.stderr)
        raise RuntimeError(msg) from e
    finally:
        try:
            if os.path.exists(probe):
                os.remove(probe)
        except OSError:
            pass


_assert_data_dir_writable()
config = Config(CONFIG_PATH)
config.save()  # 确保默认存在，供坏文件回退参照

# ---- 数据库加密（2026-10-18 本地加密批，需求 08/11）----
# 默认开启：SQLCipher 整库加密，db.key 由 DPAPI 包装（启动无感）。
# AIGIRL_DB_ENCRYPT=0 仅供单测/排障，普通用户不要关；已加密库在关闭时会拒绝启动。
DB_ENCRYPT = os.environ.get("AIGIRL_DB_ENCRYPT", "1").strip().lower() \
    not in ("0", "false", "no", "off")
if DB_ENCRYPT:
    db_crypto.ensure_driver()
    # 已有密文库但密钥文件丢失：绝不能再生成一把新钥匙假装能开（那样只会得到
    # “密钥不匹配”并覆盖现场），直接给可恢复指引。
    if (os.path.isfile(DB_PATH) and os.path.getsize(DB_PATH) > 0
            and not db_crypto.is_plaintext(DB_PATH)
            and not db_crypto.has_key_file(DATA_DIR)):
        raise db_crypto.DBKeyError(
            "database.db 已加密，但 data/db.key 与 db.key.bak 都丢失：数据库无法解密。"
            "请从一键备份 zip 里恢复配套的 db.key（同机同用户才可解），或恢复整个数据目录。")
    DB_KEY = db_crypto.load_or_create_key(DATA_DIR)
    _enc_status = db_crypto.migrate_plaintext_if_needed(
        DB_PATH, DB_KEY, os.path.join(DATA_DIR, "backups"))
    if _enc_status == "migrated":
        logger.info("database encryption enabled (plaintext DB migrated)")
    # 旧版本留下的明文热备份也一起加密（失败只告警，保留原文件）
    db_crypto.migrate_backup_dir(os.path.join(DATA_DIR, "backups"), DB_KEY)
else:
    DB_KEY = None
    logger.warning("AIGIRL_DB_ENCRYPT=0: database encryption disabled (development only)")
    if os.path.isfile(DB_PATH) and not db_crypto.is_plaintext(DB_PATH):
        raise db_crypto.DBKeyError(
            "database.db 已加密，AIGIRL_DB_ENCRYPT=0 无法打开；请恢复加密启动。")

writer = DatabaseWriter(DB_PATH, key=DB_KEY)
reader = Reader(DB_PATH, key=DB_KEY)
writer.write_warn_ms = config.get("db.write_warn_ms", 500)


def _backup_database(keep: int | None = None):
    """加密热备份：库文件 + db.key/db.key.bak 成对落 backups/，同 stamp、同轮换。

    启动跑一次 + 挂 proactive 每日锚点（D2 全库唯一调度源，不新造调度器）。
    加密库用 SQLCipher backup API（跨密钥会重新加密）；备份文件同样是密文。
    database_pre_encrypt_* 豁免轮换（迁移安全网，第一次启动不能被删掉）。
    失败写一条 events(type=backup_failed) 让 proactive 能感知；启动期 events
    总线尚未装配时退化为只记日志。key 副本仍是 DPAPI 包装（同机同用户可解），
    不做跨机可用（DPAPI 机器绑定是设计边界，P0-3 范畴）。
    """
    import glob as _glob
    if not os.path.isfile(DB_PATH):
        return
    bdir = os.path.join(DATA_DIR, "backups")
    os.makedirs(bdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst_path = os.path.join(bdir, f"database_{stamp}.db")
    keep = int(keep if keep is not None else config.get("data.backup_keep", 7))
    try:
        db_crypto.backup_database(DB_PATH, dst_path, DB_KEY)
        # db.key 成对入备份（同 stamp）：DPAPI 包装原样复制，随库一起轮换
        for rel, suffix in (("db.key", f"db.key_{stamp}"),
                             ("db.key.bak", f"db.key.bak_{stamp}")):
            src = os.path.join(DATA_DIR, rel)
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(bdir, suffix))
        # 轮换：库与 key 副本成对保留最近 keep 份；pre_encrypt 安全网豁免
        olds = sorted(
            p for p in _glob.glob(os.path.join(bdir, "database_*.db"))
            if not os.path.basename(p).startswith("database_pre_encrypt_"))
        for old in olds[:-keep]:
            try:
                os.remove(old)
            except OSError:
                pass
            old_stamp = os.path.basename(old)[len("database_"):-len(".db")]
            for key_copy in (f"db.key_{old_stamp}", f"db.key.bak_{old_stamp}"):
                kp = os.path.join(bdir, key_copy)
                if os.path.isfile(kp):
                    try:
                        os.remove(kp)
                    except OSError:
                        pass
        logger.info("DB backup -> %s", dst_path)
    except Exception as e:  # noqa: BLE001
        logger.warning("DB backup failed: %s", e)
        events_bus = globals().get("events")
        if events_bus is not None:
            try:
                events_bus.emit("backup_failed", {"error": str(e)[:200]},
                                importance=3, actor="system")
            except Exception:  # noqa: BLE001
                pass


def _backup_daily(now_local) -> None:
    """每日锚点回调：当天已生成过库备份则跳过（幂等，避免每周期重复打备份）。"""
    bdir = os.path.join(DATA_DIR, "backups")
    today = now_local.strftime("%Y%m%d")
    if os.path.isdir(bdir) and any(
            n.startswith("database_") and today in n
            and not n.startswith("database_pre_encrypt_")
            for n in os.listdir(bdir)):
        return
    _backup_database()


_backup_database()
writer.execute(schema.apply_schema)


def _prune_expired():
    """过期数据清理（重构方案 4.2）：六张只增不减的表按 config.data.retention_days
    保留期裁剪（默认 180 天，0=关）。启动时跑一次 + 挂 proactive 每日调度锚点
    （D2 全库唯一调度源）——后端常驻不重启也能到期清理；清理幂等，每周期重跑零副作用。"""
    days = int(config.get("data.retention_days", 180))
    if days <= 0:
        return
    cutoff = (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

    def _do(conn):
        removed = 0
        for table in ("events", "proactive_log", "search_log", "notification_history",
                      "call_log", "llm_prompt_log"):
            cur = conn.execute(f"DELETE FROM {table} WHERE created_at < ?", (cutoff,))
            removed += max(0, cur.rowcount)
        return removed

    try:
        removed = writer.execute(_do)
        if removed:
            logger.info("Retention prune: removed %d rows older than %dd", removed, days)
    except Exception as e:  # noqa: BLE001
        logger.warning("Retention prune failed: %s", e)


_prune_expired()

persona = PersonaManager(PERSONAS_DIR, config.get("character.active_persona", "xiaoying"))
session_id = writer.execute(
    lambda conn: schema.ensure_default_session(conn, persona.active_persona))
writer.execute(lambda conn: conn.execute(
    "UPDATE sessions SET active_persona_id=? WHERE id=?", (persona.active_persona, session_id)))

events = EventBus(writer, reader)
failover = FailoverHelper(config.failover_config)

store = Store(writer, reader, lambda: session_id)
economy = Economy(writer, reader, initial_balance=1000)  # 经济系统初值（需求 6.8）
economy.ensure()

chat_model = None
embedding_model = None
memory_chat = None


def init_models():
    """重建全部模型实例（重构方案 2.5 / 体检 P1-2：此前 save_settings 只重建
    chat，memory/embedding 改配置后静默不生效）。单个失败不影响其余；
    memory 装配完成后每次重建同步回写持有者。"""
    global chat_model, embedding_model, memory_chat
    # 分卡代理口径（2026-10-11）：network.chat/memory/embedding_via_proxy；
    # 只记旗标不碰现存池，旧池丢弃由 settings 保存路径 reset（即时生效）。
    from models.http_client import configure as _hc_configure
    _hc_configure(chat=bool(config.get("network.chat_via_proxy", False)),
                  memory=bool(config.get("network.memory_via_proxy", False)),
                  embedding=bool(config.get("network.embedding_via_proxy", False)))
    try:
        chat_model = create_chat_model(config.chat_model_config, slot="chat")
    except Exception as e:  # noqa: BLE001
        logger.error("Chat model init failed: %s", e)
        chat_model = None
    try:
        embedding_model = create_embedding_model(config.embedding_config)
    except Exception as e:  # noqa: BLE001
        logger.error("Embedding model init failed: %s (keep previous)", e)
    # 记忆提取用的小模型（可选）：配置了 memory 模型的 provider 才实例化，否则 None → 走 rule
    try:
        if config.get("models.memory.provider"):
            memory_chat = create_chat_model(config.memory_model_config, slot="memory")
        else:
            memory_chat = None
    except Exception as e:  # noqa: BLE001
        logger.warning("Memory model init failed (%s), use rule extract", e)
        memory_chat = None
    # 同步到已装配持有者（首次装配时 memory 尚未创建，跳过）
    mem = globals().get("memory")
    if mem is not None:
        mem.chat = memory_chat
        mem.embed = embedding_model


init_models()

token_counter = TokenCounter()
# 用户可编辑提示词（2026-12-12 批A3）：正文落 data/prompts/*.md，不进 config.json；
# 装配层持有唯一实例，PromptBuilder 与设置路由（get/save/reset_prompt_template）共用。
prompt_store = PromptStore(DATA_DIR)
prompt_builder = PromptBuilder(config, persona, prompt_store=prompt_store)


def memory_model_getter():
    """curator/摘要用便宜模型：显式配了 memory 小模型就用它，否则回退聊天模型。"""
    if memory_chat is not None and config.get("models.memory.model"):
        return memory_chat
    return chat_model


memory = MemoryManager(config, writer, reader, memory_chat, embedding_model, store=store,
                       curator_model_getter=memory_model_getter)
summarizer = EventSummarizer(config, writer, reader, memory_model_getter)

# 模型健康巡检（09-11，P69 教训）：三槽位低频探针，空输出也算失败；降级/恢复广播
from app import tasks
from model_health import ModelHealthMonitor


def _embedding_getter():
    return embedding_model


def _health_push(type_, payload):
    tasks.spawn(_push_ws(type_, payload), "model_health_push")


health = ModelHealthMonitor(config, lambda: chat_model, memory_model_getter,
                            _embedding_getter, push_fn=_health_push)

# 说说（空间动态，2026-09-10 定案）：结算战报 + 事件判定流；事件化进过往摘要层
from moments import MomentsManager
moments = MomentsManager(config, writer, reader, memory_model_getter)

# 她对用户的印象（09-11 用户提案）：评价层，她私有（不进面板），judge 顺风车写入
from impressions import ImpressionManager
impressions = ImpressionManager(config, writer, reader, memory_model_getter)

# 游戏调度层（引擎注册表见 games/base.py，需求 06/G）
game = GameService(config, writer, reader, persona, lambda: chat_model,
                   economy=economy, store=store, moments=moments,
                   memory_model_getter=memory_model_getter)

@asynccontextmanager
async def lifespan(_app):
    """主动行为周期循环随服务启停（uvicorn 运行时才启动；TestClient 直连 /ws 不触发）。"""
    from app import tasks
    # 模型 API 池的分卡代理口径随配置注入（network.chat/memory/embedding_via_proxy，
    # 默认直连绕开 Clash MITM 自签名证书；搜索抓取池恒走系统代理，见 models/http_client.py）
    # init_models 已注入过旗标，此处重复一次兜住"import 后、lifespan 前配置被改"的缝隙。
    from models.http_client import configure as _hc_configure
    _hc_configure(chat=bool(config.get("network.chat_via_proxy", False)),
                  memory=bool(config.get("network.memory_via_proxy", False)),
                  embedding=bool(config.get("network.embedding_via_proxy", False)))
    proactive.start()
    # 启动补写（D 详设 §2.6）：昨天没写日记 → 补；游戏亲密度事件结算。
    # 后台执行：内联 await 会让 LLM 链路（最长 90s）拖住启动、延迟对外服务
    tasks.spawn(diary_manager.catchup(datetime.now()), "diary_catchup")
    # 向量补嵌（2026-09-09 定案：存量一次性后台跑；keyword 兜底时方法内直接返回）
    tasks.spawn(memory.backfill_embeddings(), "embedding_backfill")
    # M-A 启动自愈：补算老行缺失的 search_text 并 rebuild FTS 索引（本地 DB，无 LLM）
    tasks.spawn(asyncio.to_thread(memory.backfill_search_text), "memory_fts_heal")
    # 批量记忆深抽（2026-09-10 定案）：开机清积压 + 每日定时（默认 4 点后），替代逐条 LLM 抽取
    tasks.spawn(memory.batch_extract_loop(), "memory_batch_extract")
    # 模型健康巡检（09-11，P69 教训）：三槽位低频探针，连续异常广播告警
    tasks.spawn(health.run(), "model_health")
    # W-F 本地引擎空闲监视：超时只释放本进程自起的薄壳（用户手动起的不杀）
    tasks.spawn(tts.local_engine.run_idle_watcher(), "tts_local_idle")
    # 本机 SearXNG 空闲监视（契约 §3）；start_mode=always 时启动即拉起，释放后不自动回起
    if getattr(search_manager, "searxng_supervisor", None) is not None:
        tasks.spawn(search_manager.searxng_supervisor.run_idle_watcher(),
                    "searxng_local_idle")
        if str(config.get("search.providers.searxng.start_mode", "cold")) == "always":
            tasks.spawn(search_manager.searxng_supervisor.ensure_ready(),
                        "searxng_always_start")
    yield
    proactive.stop()
    # 2.4：共享 httpx 连接池随应用退出关闭
    from models.http_client import aclose_clients
    await aclose_clients()


app = FastAPI(lifespan=lifespan)


# ============================================================
# 本机访问护栏（重构方案 0.2）：后端无鉴权，靠 Origin/Host 校验挡住
# 浏览器里恶意网页跨源直连 WS 偷 API Key / 拖聊天记录。
# Electron 主进程 ws 客户端无 Origin；file:// 页面跨源请求 Origin 为 "null"。
# ============================================================
# 一次性令牌鉴权（2026-09-09 体检整改）：Electron 每次启动生成随机 token，
# 经环境变量注入后端；设置后本机其他进程不再能直连 WS/HTTP 拖数据/烧 token。
# 未设置（手动 python main.py / 测试）= 不校验，预览联调不受影响。
AUTH_TOKEN = os.environ.get("AIGIRL_TOKEN", "").strip()

# 无 token 也能访问的 GET 路径（<img>/iframe/<audio> 标签无法带请求头；均为只读媒体）
_TOKEN_EXEMPT_GET = ("/images/", "/godot/", "/avatar", "/health", "/audio/", "/tts/")


def _token_ok(request) -> bool:
    return (request.headers.get("x-aigirl-token") == AUTH_TOKEN
            or (AUTH_TOKEN and request.query_params.get("token") == AUTH_TOKEN))


def _local_origin_ok(origin: str | None, host: str | None) -> bool:
    if host:
        host_only = host.rsplit(":", 1)[0].strip("[]")
        if host_only not in ("127.0.0.1", "localhost", "::1"):
            return False  # DNS rebinding / 局域网访问
    if not origin or origin == "null":
        return True
    # 精确比对回环主机名：startswith 前缀匹配会被 http://localhost.evil.com 绕过
    hostname = urlparse(origin).hostname
    if hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    # 安卓壳（P1）：WebViewAssetLoader 加载前端的 Origin 仅此一个域名，其余规则不动（§1.5 定案）
    return hostname == "appassets.androidplatform.net"


@app.middleware("http")
async def _local_guard(request, call_next):
    # P3 同步例外（2026-12-09）：仅 `/sync/` 前缀放行回环 Origin/Host 护栏与本机
    # token 校验；配对密钥由 app/routers/sync_http.py 的 _auth 独立校验。其余路径的
    # 回环白名单 / token 豁免表 / CORS 语义一字不动。
    if request.url.path.startswith("/sync/"):
        return await call_next(request)
    if not _local_origin_ok(request.headers.get("origin"), request.headers.get("host")):
        return JSONResponse({"code": "forbidden", "message": "仅限本机应用访问"},
                            status_code=403)
    if AUTH_TOKEN and not _token_ok(request) and not (
            request.method == "GET"
            and request.url.path.startswith(_TOKEN_EXEMPT_GET)):
        return JSONResponse({"code": "unauthorized", "message": "缺少有效访问令牌"},
                            status_code=401)
    response = await call_next(request)
    # 媒体资源放行 file:// 页面读取（webSecurity 回归后 fetch 跨源需要 CORS 头）；
    # 恶意网页已在上面被 Origin 校验 403，不会走到这一步
    if request.url.path.startswith(("/images/", "/godot/", "/audio/")) \
            or request.url.path.startswith("/tts/"):
        response.headers["Access-Control-Allow-Origin"] = "*"
    return response


app.mount("/images", StaticFiles(directory=IMAGES_DIR), name="images")
# 音频库产物（<audio src> 直读；file:// 页面读音频需 CORS 放行，见上方中间件）
app.mount("/audio", StaticFiles(directory=AUDIO_DIR), name="audio")
# TTS 合成缓存产物（<audio src> 直读；file:// 页面读音频需 CORS 放行，见上方中间件）
app.mount("/tts", StaticFiles(directory=TTS_DIR), name="tts")
# Godot 壳导出产物（WASM 需 http 提供，file:// 下 fetch 会被拦截）
import os as _os
_godot_dir = _os.path.join(
    # （自 main.py 迁入：多上跳一级 app/ 子包，仍锚定项目根目录）
    _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))),
    "electron", "renderer", "game", "godot")
if _os.path.isdir(_godot_dir):
    class _NoCacheStaticFiles(StaticFiles):
        def file_response(self, *args, **kwargs):
            resp = super().file_response(*args, **kwargs)
            resp.headers["Cache-Control"] = "no-store"
            return resp

    app.mount("/godot", _NoCacheStaticFiles(directory=_godot_dir, html=True), name="godot")


# ============================================================
# 头像（G0 §2.4 解析链的服务端一侧）：她=persona.avatar，你=config 自定义图
# 未配置/文件缺失 → 404，前端回退内置默认图（assets/common/avatars/）
# （_avatar_path/_avatar_payload 本体在 app/media.py，见下方导入处）
# ============================================================
@app.get("/health")
async def health_check():
    # 函数名禁止改回 health：与本文件上方 health = ModelHealthMonitor(...) 巡检实例
    # 模块级重名会覆盖它，lifespan 里 health.run() 即炸 AttributeError（09-12 启动炸，台账 P72）
    """健康检查（启动脚本据此识别"新代码后端"，避免复用旧进程服务旧格式数据）。"""
    return {"ok": True, "version": 5, "db_encrypted": bool(DB_ENCRYPT)}


@app.get("/avatar/{kind}")
async def avatar_file(kind: str):
    path = _avatar_path(kind)
    if not path:
        raise HTTPException(status_code=404, detail="avatar not set")
    return FileResponse(path)


# ============================================================
# WebSocket 分发层（HANDLERS/ws_message/ws_handler/_safe_send/_send/_push_ws）
# 自 main.py 迁至 app/ws.py；此处导入即完成 /ws 路由注册（装饰器随模块导入生效，
# 保持原注册顺序）并取回 _push_ws 供主动循环使用。
# ============================================================
from app.ws import _push_ws, ws_handler  # noqa: E402,F401  （ws_handler：/ws 已随导入注册）


# 头像解析/绑定（自 main.py 451-460 行迁至 app/media.py）：此处导入即触发
# game.bind_avatars 绑定，并向 /avatar/{kind} 端点提供 _avatar_path（保持原装配位置）。
from app.media import _avatar_path  # noqa: E402  （导入即触发 game.bind_avatars 绑定）


# ============================================================
# 主动行为（04 章 / A 详设）：免打扰状态机 + 周期自检循环
# ============================================================
dnd = DndManager(config, writer, reader)
proactive = ProactiveLoop(
    config, writer, reader, store, events, persona, memory_model_getter,
    game_busy_fn=lambda: bool(game._engine and game._engine.is_active),
    push_fn=_push_ws, share_fn=None)  # share_fn 在 search_manager 建好后绑定


async def _proactive_search_share() -> str | None:
    """主动搜索分享（S 详设 §2.1.5）：按关注领域搜一把 → 她的口吻摘要+来源。"""
    if not bool(config.get("search.enabled")):
        return None
    domains = config.get("search.interests") or []
    domain = random.choice(domains) if domains else "今天的新鲜事"
    items, _ = await search_manager.run_search(f"{domain} 最新动态")
    if not items:
        return None
    summary = await search_manager.summarize_search(f"{domain}的最新动态", items)
    sources = "\n".join(
        f"{i + 1}. [{it['title'][:40] or '链接'}]({it['url']})"
        for i, it in enumerate(items[:3]))
    return f"{summary}\n\n来源：\n{sources}"


proactive.share_fn = _proactive_search_share

# 联网搜索 · 网页阅读（07 章 / S 详设）：总闸默认关，隐私先导
search_manager = SearchManager(config, writer, reader, events, memory_model_getter,
                               failover=failover)

# 本机 SearXNG 监督者（契约 §2/§3）：状态迁移回调 → 广播 searxng_local_state；
# 回调内只 spawn，不内联 await WS（同 tts.local_engine 口径）。
from search.searxng_engine import SearxngLocalSupervisor  # noqa: E402


def _on_searxng_state(state, detail, payload):
    tasks.spawn(_push_ws("searxng_local_state", payload), "searxng_local_state")


search_manager.searxng_supervisor = SearxngLocalSupervisor(
    config, os.path.join(DATA_DIR, "logs"), on_state=_on_searxng_state)

# 启动口径：打印裁剪后链（契约 §2）；裁剪模式不含 ddgs/ddgs_news
logger.info("裁剪后链：%s", search_manager.chain_names())

# 亲密度（硬约束 8）+ 日记与总结（05 章 / D 详设）：日记调度挂主动循环，不另起定时器
relationship = RelationshipManager(config, writer, reader, events, persona)


# D1 亲密度仪式感：晋级实时推前端。回调内延迟导入避免与 app.ws 循环；
# 无 WS 连接时 _push_ws 静默（stage_up 事件已落库，前端下次拉取仍可见）
def _notify_stage_up(payload: dict):
    from app import tasks
    from app.ws import _push_ws
    try:
        tasks.spawn(_push_ws("stage_up", payload), "stage_up_push")
    except RuntimeError:  # 无运行中的事件循环（极端早期晋级）：跳过实时推送
        logger.warning("stage_up push skipped: no running event loop")


relationship.on_stage_up = _notify_stage_up

# D4 情感状态（03 §3.7 P1）：五维 emotion_state，便宜模型段末判定 + 时间回归基线
from emotion import EmotionManager
emotion = EmotionManager(config, writer, reader, persona)

# 游戏侧接线（2026-09-10 游戏批）：情绪→打风注入 + 赛后收尾（复盘/她请自己）。
# 构造晚于 game 单例，按 diary_manager.emotion 惯例属性注入，不改构造签名。
from games.aftercare import Aftercare
aftercare = Aftercare(config, store, economy, reader,
                      lambda: chat_model, persona, _push_ws)
aftercare.emotion = emotion
aftercare.events = events   # 批4 A2-2：「带一份」口头事件（actor='assistant'）
game.emotion = emotion
game.aftercare = aftercare

# 亲密度分级注入（需求 03:35）：记忆检索按 level 过滤私密记忆（intimate=1）
memory.bind_relationship(relationship)

diary_manager = DiaryManager(config, writer, reader, events, memory_model_getter,
                             lambda: chat_model, relationship, failover=failover)
diary_manager.emotion = emotion  # D4：日记情绪基线（属性注入，构造签名不变）
proactive.bind_daily(diary_manager.on_cycle)
# 记忆衰减每日接线（2026-09-10 体检 P2-6 定案）：连续未命中的记忆 decay 递减
proactive.bind_daily(lambda _now_local: memory.decay_stale())
# 保留期清理每日接线（优化批5）：此前只在启动跑一次，常驻后端六张运行期表永不清理；
# 照既有绑法挂同一调度信号（D2 唯一调度源），启动跑一次保留（上方模块级调用）
proactive.bind_daily(lambda _now_local: _prune_expired())
# 加密热备份每日接线（2026-12-06 P0-2）：此前只在启动跑一次，常驻不重启再无新备份；
# 照 prune 先例挂同一每日锚点，当日已备份则幂等跳过，不另起定时器。
proactive.bind_daily(_backup_daily)

# ---- N29（2026-10-06）经济每日小额救济（config economy.*，0=关）----
# 她零花钱唯一来源=赢彩头，输光后彩头静默永久关闭；用户余额见底后商店
# 「去游戏里赢一点？」不可达——每日锚点给双方各发一笔小额零花钱兜底。
# 幂等=transactions.source_event_id='economy_daily_YYYYMMDD' 唯一索引
# （结算先例）：bind_daily 每周期都会跑本回调，同日重放由 economy 拦下。
# 日期取本地口径（local_fn 传入，用户体感"今天"；铁律 6 的 UTC 约定指
# created_at 类时间戳列，token_stats 先例同款处理）。
def _grant_daily_allowance(now_local) -> None:
    user_amt = int(config.get("economy.daily_allowance", 20) or 0)
    her_amt = int(config.get("economy.her_daily_allowance", 10) or 0)
    if user_amt <= 0 and her_amt <= 0:
        return  # 0=关
    day = now_local.strftime("%Y%m%d")
    r = economy.grant_daily(user_amt, her_amt, day=day)
    if r is not None:
        logger.info("Daily allowance granted day=%s user=+%d her=+%d",
                    day, user_amt, her_amt)


proactive.bind_daily(_grant_daily_allowance)

# ---- 批B（2026-10-01）她的自我记忆（memory.self.*）----
# 「她的自我记忆」prompt 段直读 memory 的 self 注入块（最新 inject_max 条
# kind='self'，不经 curator/候选池）：chat_pipeline 解包 build_context 固定三元组
# 且本批禁改，故经 prompt_builder.self_memory_getter 属性注入拉取（照
# diary_manager.emotion / aftercare.emotion 的属性注入先例），管线零改动。
prompt_builder.self_memory_getter = memory.self_injection
# 自我记忆每日沉淀挂同一每日锚点（照 retention 先例，D2 唯一调度源，不另起定时器）：
# sediment 内部自取「昨日」素材、不依赖当日日记是否已生成；成功才写当日标记，
# 失败/超时静默、下一周期自动重试（B3 口径）——异步 LLM 走 tasks.spawn 后台，
# 不堵主动周期（0.8 铁律：动作路径零内联 await LLM）
proactive.bind_daily(lambda _now_local: tasks.spawn(
    memory.sediment_self_daily(), "memory_self_sediment"))

# 世界书（02·2.4 / W 详设）：独立模块，PromptBuilder 只消费命中结果
worldbook = WorldBookManager(config, writer, reader)

# 表情包目录（I 详设子集 / I2 详设）：用户自有表情，存 data/images/stickers/
STICKERS_DIR = os.path.join(IMAGES_DIR, "stickers")
os.makedirs(STICKERS_DIR, exist_ok=True)
# 表情库（I2 详设 2026-09-08）：她的表情包/emoji 表 + 软删除（铁律 15）
from stickers import StickerLibrary
stickers = StickerLibrary(writer, reader, STICKERS_DIR, IMAGES_DIR, config)
stickers.ensure_imported()
stickers.backfill_visual_hashes()  # 2026-10-14 三重漏斗：存量行补 sha/dhash/phash（旗标幂等）

# 音频库（2026-12-07 语音输入/音频库）：用户语音 + TTS 转正产物；软删除（铁律 15），
# 库里只存路径 + 转写文本 + 元信息，音频文件不进数据库（铁律 4）。
from audio import AudioLibrary
audio = AudioLibrary(writer, reader, AUDIO_DIR, config)
# 保留期/容量清理挂同一每日锚点（D2 唯一调度源，不另起定时器；收藏行永不自动清）
proactive.bind_daily(lambda _now_local: audio.cleanup_daily())


# ============================================================
# 预算闸（2026-12-06 P0-1）：当日 token/金额硬上限，事前拦截在 LLM 请求发出之前。
# 默认 daily_tokens=0 / daily_cost_cny=0 → 恒放行，不配预算时行为与此前完全一致。
# ============================================================
class _BudgetReservation:
    """守卫发出的在途预留凭证：调用结束 release() 退还预扣计数（可重复释放）。"""

    def __init__(self, guard: "BudgetGuard", reserved: int):
        self._guard = guard
        self._reserved = reserved
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._guard._release(self._reserved)
            self._released = True


class BudgetGuard:
    """当日 token/花费预算守卫。

    - 读当日 token_stats 合计 + 进程内"在途预扣"计数：入账是异步落库的，纯读表
      必然低估（并发下会双花），所以进行中的调用先预扣一份 prompt 估算量，结束退还。
    - 后台任务（purpose != "聊天"）在剩余额度低于 reserve_chat_ratio 时先让位聊天；
      聊天主链始终可用满全额。
    - 拦截时写一条 call_log（marker='budget_skip'），供用量页回查是哪类调用被跳过。
    """

    CHAT_PURPOSE = "聊天"

    def __init__(self, cfg, reader, writer, token_counter):
        self._cfg = cfg
        self._reader = reader
        self._writer = writer
        self._token_counter = token_counter
        self._lock = threading.Lock()
        self._reserved = 0

    def _get(self, key, default=None):
        return self._cfg.get(f"budget.{key}", default)

    @property
    def enabled(self) -> bool:
        return int(self._get("daily_tokens", 0) or 0) > 0 \
            or float(self._get("daily_cost_cny", 0) or 0) > 0

    def _today_totals(self):
        """返回 (used_tokens, used_cost_cny)。金额仅按 price_table 计价，未配表不计价。"""
        today = datetime.now().strftime("%Y-%m-%d")
        rows = self._reader.query(
            "SELECT model, COALESCE(SUM(prompt_tokens),0) pt, "
            "COALESCE(SUM(completion_tokens),0) ct "
            "FROM token_stats WHERE date=? GROUP BY model", (today,))
        price_table = self._get("price_table", {}) or {}
        used_tokens = 0
        used_cost = 0.0
        for r in rows:
            pt, ct = int(r["pt"] or 0), int(r["ct"] or 0)
            used_tokens += pt + ct
            price = price_table.get(r["model"]) or {}
            pin = float(price.get("in") or 0)
            pout = float(price.get("out") or 0)
            used_cost += pt * pin / 1_000_000 + ct * pout / 1_000_000
        return used_tokens, used_cost

    def _estimate_prompt(self, messages) -> int:
        if not messages:
            return 0
        try:
            flat = json.dumps(messages, ensure_ascii=False)
        except (TypeError, ValueError):
            flat = str(messages)
        return self._token_counter.count(self._token_counter.strip_data_urls(flat))

    def check(self, purpose: str, messages=None, model=None) -> _BudgetReservation:
        """入口预检。未启用预算 → 空凭证恒放行；超限且 hard_stop 抛 BudgetExceeded。"""
        purpose = purpose or "杂务"
        role = "chat" if purpose == self.CHAT_PURPOSE else "background"
        if not self.enabled:
            return _BudgetReservation(self, 0)

        daily_tokens = int(self._get("daily_tokens", 0) or 0)
        daily_cost = float(self._get("daily_cost_cny", 0) or 0)
        hard_stop = bool(self._get("hard_stop", True))
        reserve_ratio = float(self._get("reserve_chat_ratio", 0.3) or 0)

        used_tokens, used_cost = self._today_totals()
        est_prompt = self._estimate_prompt(messages)

        # 后台让位聊天：后台可用额度 = 全额 ×(1 - reserve_chat_ratio)
        token_limit = daily_tokens
        if role == "background" and daily_tokens > 0:
            token_limit = int(daily_tokens * (1 - reserve_ratio))

        over_tokens = (daily_tokens > 0
                       and used_tokens + self._reserved + est_prompt > token_limit)
        price_table = self._get("price_table", {}) or {}
        cost_active = daily_cost > 0 and bool(price_table)
        over_cost = cost_active and used_cost > daily_cost

        if (over_tokens or over_cost) and hard_stop:
            self._log_skip(purpose, model, over_tokens, over_cost)
            reason = "cost" if over_cost and not over_tokens else "token"
            raise BudgetExceeded(role, purpose, used_tokens, token_limit,
                                  reason=f"daily_{reason} limit reached")

        with self._lock:
            self._reserved += est_prompt
        return _BudgetReservation(self, est_prompt)

    def _release(self, reserved: int) -> None:
        with self._lock:
            self._reserved = max(0, self._reserved - reserved)

    def _log_skip(self, purpose, model, over_tokens: bool, over_cost: bool) -> None:
        model_name = (getattr(model, "model_name", "") or getattr(model, "name", "")
                      or "chat")
        marker = "budget_skip:" + ("token" if over_tokens else "") \
            + ("+cost" if over_cost else "")

        def _do(c):
            c.execute(
                "INSERT INTO call_log (purpose, model, prompt_tokens, completion_tokens, marker) "
                "VALUES (?,?,?,?,?)",
                (f"预算跳过:{purpose}", model_name, 0, 0, marker))

        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                self._writer.execute(_do)
            else:
                from app import tasks as _tasks
                _tasks.spawn(self._writer.execute_async(_do), "budget_skip_log")
        except Exception as e:  # noqa: BLE001
            logger.warning("budget skip log failed: %s", e)

    def snapshot(self) -> dict:
        """给用量面板的当日预算快照（零新表，读 token_stats + 在途预扣）。"""
        daily_tokens = int(self._get("daily_tokens", 0) or 0)
        daily_cost = float(self._get("daily_cost_cny", 0) or 0)
        used_tokens, used_cost = self._today_totals()
        return {
            "enabled": self.enabled,
            "daily_tokens": daily_tokens,
            "daily_cost_cny": round(daily_cost, 4),
            "warn_ratio": float(self._get("warn_ratio", 0.8) or 0),
            "reserve_chat_ratio": float(self._get("reserve_chat_ratio", 0.3) or 0),
            "used_tokens": used_tokens,
            "used_cost_cny": round(used_cost, 4),
            "reserved": self._reserved,
            "hard_stop": bool(self._get("hard_stop", True)),
        }


# P0-1 预算闸装配：默认全关（0/False），未配预算时 check 恒放行；注册到模型基类入口
budget_guard = BudgetGuard(config, reader, writer, token_counter)
_models_base.set_budget_guard(budget_guard)

# ---- TTS 语音合成总管（2026-12-08 T-A/T-B）----
# 构造晚于 budget_guard / audio / store 单例；audio/store/base_url 走属性注入
# （照 aftercare.emotion / diary_manager.emotion 先例，不改 manager 构造签名）。
# 缓存清理挂同一每日锚点（D2 唯一调度源，不另起定时器）。
from tts import TTSManager  # noqa: E402
from tts.local_engine import LocalEngineSupervisor  # noqa: E402
tts = TTSManager(writer, reader, TTS_DIR, config, budget_guard=budget_guard)
tts.audio = audio
tts.store = store
tts.base_url = BASE_URL


def _on_local_state(state, detail, payload):
    # 监督者状态迁移 → 广播 tts_local_state；回调内只 spawn，不内联 await WS
    tasks.spawn(_push_ws("tts_local_state", payload), "tts_local_state")


tts.local_engine = LocalEngineSupervisor(
    config, os.path.join(DATA_DIR, "logs"), on_state=_on_local_state)
proactive.bind_daily(lambda _now_local: tts.cleanup_daily())


def _voice_progress_phase(state) -> str:
    """合成开始帧的 pending 阶段：引擎已 running → synthesizing（正在合成…）；
    其余状态（未启动/启动中/已停/失败/WebUI 占用/监督者缺失）→ starting（正在启动…）。"""
    return "synthesizing" if state == "running" else "starting"


def _push_starting_progress(message_id) -> None:
    """引擎未在运行时，推一条「正在启动本地引擎…」进度；ready/failed 由前端自清。"""
    le = getattr(tts, "local_engine", None)
    if le is None or message_id is None:
        return
    if le.state != "running":
        tasks.spawn(_push_ws("tts_voice_progress",
                             {"message_id": message_id, "phase": "starting"}),
                    "tts_voice_progress")


async def _push_voice_progress(message_id) -> None:
    """每次她侧语音合成开始推一帧 tts_voice_progress：引擎已就绪 → synthesizing，
    未就绪 → starting；ready/failed 由前端自清。message_id 为 None 不推。

    W-G：这里是 await 而不是 spawn——engine_busy 这类"极快失败"若并发推送，
    失败帧可能先到、进度帧后到，前端会把已结束的消息重新挂成 pending（真机抓到）。
    合成本身仍在后台任务里跑，await 一帧 WS 不占聊天主链。
    """
    if message_id is None:
        return
    le = getattr(tts, "local_engine", None)
    state = le.state if le is not None else None
    await _push_ws("tts_voice_progress",
                   {"message_id": message_id, "phase": _voice_progress_phase(state)})


async def tts_turn_job(message_id: int, text: str) -> None:
    """聊天回合 TTS 薄包装（契约 §4）：后台任务内调用。成功推 tts_audio，失败推
    tts_skip；总闸关 / reason=disabled / empty 不推。推送走 _push_ws 广播，断线
    重连也能收到；本函数绝不内联阻塞聊天主链（铁律 1）。"""
    _push_starting_progress(message_id)
    try:
        result = await tts.synthesize_for_message(message_id, text)
    except Exception as e:  # noqa: BLE001
        logger.warning("TTS 回合任务异常: %s", e)
        return
    if result.get("ok"):
        await _push_ws("tts_audio", {
            "message_id": message_id,
            "url": result["abs_url"],
            "engine": result["engine"],
            "text_hash": result["text_hash"],
            "duration_ms": result["duration_ms"],
            "preview": False,
        })
        return
    reason = result.get("reason", "error")
    if reason in ("disabled", "empty"):
        return
    await _push_ws("tts_skip", {"message_id": message_id, "reason": reason, "preview": False})


async def tts_voice_job(message_id: int, spec: dict | None = None) -> None:
    """她侧语音消息薄包装（T-E）：后台任务内调用。成功推 tts_voice_ready，失败推
    tts_voice_failed{reason}；绝不打断聊天。推送走 _push_ws 广播，断线重连收得到。
    spec（W-C）：工具/标记链路登记的音色/情绪/语速，随合成链透传。

    2026-12-12 批D：语音不再就地翻转文字气泡，而是追加一条独立 voice 消息（见
    `tts/manager.synthesize_voice_message`）。推送同时带 `source_message_id`（= 源文字行）
    与 `voice_message_id`（新追加的语音行；重试语音气泡时与源相同）；`message_id` 仍等于
    源 id 以兼容旧前端。`text` 是清洗后的干净转写（不含 [[stk:...]]/[表情:...]），
    前端转写必须只用它。
    """
    await _push_voice_progress(message_id)
    try:
        result = await tts.synthesize_voice_message(message_id, spec=spec)
    except Exception as e:  # noqa: BLE001
        logger.warning("TTS 语音消息任务异常 msg=%s: %s", message_id, e)
        await _push_ws("tts_voice_failed",
                       {"message_id": message_id, "source_message_id": message_id,
                        "reason": "error"})
        return
    if result.get("ok"):
        voice_id = result.get("voice_message_id") or message_id
        # 时间戳：新追加行用库里那条的时间，前端据此排序/占位
        stamp = None
        try:
            row = reader.query_one("SELECT timestamp FROM messages WHERE id=?",
                                   (int(voice_id),)) if voice_id else None
            stamp = (row or {}).get("timestamp")
        except Exception:  # noqa: BLE001
            stamp = None
        await _push_ws("tts_voice_ready", {
            "message_id": message_id,
            "source_message_id": result.get("source_message_id", message_id),
            "voice_message_id": voice_id,
            "text": result.get("text") or "",
            "timestamp": stamp,
            "audio_id": result["audio_id"],
            "url": result["url"],
            "abs_url": result["abs_url"],
            "duration_ms": result["duration_ms"],
            "engine": result["engine"],
            "cached": result["cached"],
        })
    else:
        await _push_ws("tts_voice_failed",
                       {"message_id": message_id,
                        "source_message_id": result.get("source_message_id", message_id),
                        "reason": result.get("reason", "error")})


def _upsert_token_stats(c, model, pt, ct, cache_hit=0, cache_miss=0):
    from datetime import datetime
    # date 为本地日期（统计页"今天/本月"按用户视角；铁律 6 的 UTC 约定指 created_at 类
    # 时间戳列，2026-09-08 定案：token_stats 保留本地日口径，勿"统一"成 UTC）
    # cache_hit/miss 为 provider 真实上报（无上报的 provider 恒 0）
    today = datetime.now().strftime("%Y-%m-%d")
    row = c.execute(
        "SELECT id FROM token_stats WHERE date=? AND model=?", (today, model)).fetchone()
    if row:
        c.execute(
            "UPDATE token_stats SET prompt_tokens=prompt_tokens+?, completion_tokens=completion_tokens+?, "
            "cache_hit_tokens=cache_hit_tokens+?, cache_miss_tokens=cache_miss_tokens+? "
            "WHERE id=?", (pt, ct, cache_hit, cache_miss, row["id"]))
    else:
        c.execute(
            "INSERT INTO token_stats (date, model, prompt_tokens, completion_tokens, "
            "cache_hit_tokens, cache_miss_tokens) VALUES (?,?,?,?,?,?)",
            (today, model, pt, ct, cache_hit, cache_miss))


def _estimate_tokens(messages, reply, pt, ct):
    """本地 token 估算兜底（同步重活，仅经 asyncio.to_thread 在线程池调——B2：
    json.dumps 全量 + 全文字符扫描跑在事件循环上会堵流）。已有官方数的字段
    原样跳过，返回 (pt, ct)，估算口径与拆出前逐字相同。"""
    if not pt:
        try:
            flat = json.dumps(messages, ensure_ascii=False)
        except (TypeError, ValueError):
            flat = str(messages)
        pt = token_counter.count(token_counter.strip_data_urls(flat))
    if not ct:
        ct = token_counter.count(reply or "")
    return pt, ct


async def _llm_usage_accounting(model, usage, messages, reply, purpose):
    """全局 LLM 入账唯一出口（2026-09-10 体检定案，挂在 models.base 监听者上）。

    覆盖聊天/游戏台词决策/curator/情绪/摘要/主动/日记/搜索/说说/商店等全部
    调用路径——此前只有聊天与游戏入账，便宜模型调用全部漏记。官方 usage
    优先（与账单口径一致），未上报时本地估算（data URL 不计）。同事务写
    call_log 流水，供用量页看"钱花在哪"。记账失败只告警，绝不影响主流程。

    P1：调用方在 async 内（base._emit_usage_async），禁止同步 writer.execute
    堵 loop——有运行中事件循环时 spawn(writer.execute_async) 异步落库，
    无循环（启动/单测同步上下文）才同步落库。事务仍是单个 _do 同事务。
    B2：本地估算（json.dumps 全量+正则/字符扫描）是同步重活，监听者改 async
    （base._emit_usage_async 对 awaitable 结果逐个 await，base.py:49 约定支持
    异步监听者）经 asyncio.to_thread 跑线程池；写入逻辑与入账结果不变。
    """
    try:
        usage = usage or {}
        model_name = getattr(model, "model_name", "") or getattr(model, "name", "") or "chat"
        pt = int(usage.get("prompt") or 0)
        ct = int(usage.get("completion") or 0)
        if not pt or not ct:
            pt, ct = await asyncio.to_thread(_estimate_tokens, messages, reply, pt, ct)
        ch = int(usage.get("cache_hit") or 0)
        cm = int(usage.get("cache_miss") or 0)

        def _do(c):
            _upsert_token_stats(c, model_name, pt, ct, cache_hit=ch, cache_miss=cm)
            c.execute(
                "INSERT INTO call_log (purpose, model, prompt_tokens, completion_tokens, "
                "cache_hit_tokens, cache_miss_tokens) VALUES (?,?,?,?,?,?)",
                (purpose, model_name, pt, ct, ch, cm))

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            writer.execute(_do)
        else:
            from app import tasks as _tasks
            try:
                _tasks.spawn(writer.execute_async(_do), "llm_accounting")
            except RuntimeError:
                writer.execute(_do)
    except Exception as e:  # noqa: BLE001
        logger.warning("LLM accounting failed: %s", e)


_models_base.add_usage_listener(_llm_usage_accounting)


def _get_token_stats():
    from datetime import datetime, timedelta
    today = datetime.now().strftime("%Y-%m-%d")
    month_start = datetime.now().strftime("%Y-%m-01")
    def _sum(where, arg):
        r = reader.query_one(
            "SELECT COALESCE(SUM(prompt_tokens),0) i, COALESCE(SUM(completion_tokens),0) o, "
            "COALESCE(SUM(cache_hit_tokens),0) ch, COALESCE(SUM(cache_miss_tokens),0) cm "
            f"FROM token_stats WHERE {where}", (arg,))
        return {"input": r["i"], "output": r["o"],
                "cache_hit": r["ch"], "cache_miss": r["cm"]}
    # 按日历史（2026-09-10）：token_stats 本就按 日期+模型 攒行（存储可忽略），
    # 这里聚成"每天一行"给面板画近 30 天，新日期在前
    hist_start = (datetime.now() - timedelta(days=29)).strftime("%Y-%m-%d")
    rows = reader.query(
        "SELECT date, COALESCE(SUM(prompt_tokens),0) i, COALESCE(SUM(completion_tokens),0) o, "
        "COALESCE(SUM(cache_hit_tokens),0) ch, COALESCE(SUM(cache_miss_tokens),0) cm "
        "FROM token_stats WHERE date>=? GROUP BY date ORDER BY date DESC LIMIT 30", (hist_start,))
    history = [{"date": r["date"], "input": r["i"], "output": r["o"],
                "cache_hit": r["ch"], "cache_miss": r["cm"]} for r in rows]
    return {"today": _sum("date=?", today),
            "month": _sum("date>=?", month_start),
            "history": history}
