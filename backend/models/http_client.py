"""应用级共享 httpx 连接池（重构方案 2.4 / 体检 P2-6）。

此前每条 LLM/搜索请求都新建 AsyncClient——每轮聊天一次完整 TLS 握手，
DeepSeek 前缀缓存省下的钱被握手延迟吃回一半。进程级常驻池：
- local：本机端点（Ollama 等），trust_env=False 绝不走系统代理
- api：模型 API（DeepSeek/硅基流动等国内可直连端点），按槽位独立成池
  （chat/memory/embedding 各一，设置→模型面板每卡独立开关，2026-10-11）——
  默认 trust_env=False 直连：系统代理若经 Clash MITM 会间歇性换出自签名证书
  （2026-10-01 实锤：同一分钟 200 OK 与 SSL CERTIFICATE_VERIFY_FAILED 交替），
  直连绕开；遇需代理的端点（Gemini 等）把对应卡的 network.*_via_proxy 置 true
  切回。口径经 configure() 注入（启动 + 每次 save_settings），切开关后
  settings 路由主动 reset_api_pool() 丢旧池、即时生效不必重启
- web：搜索/网页抓取（ddg/wikipedia 等国际站须走系统代理），trust_env=True 恒定
桌面单机并发极低，默认连接数上限足够；生命周期归 app/composition.py 的 lifespan。
"""
import asyncio
import logging

import httpx

logger = logging.getLogger(__name__)

_PROXY_SLOTS = ("chat", "memory", "embedding")

_local: httpx.AsyncClient | None = None
_web: httpx.AsyncClient | None = None
_api_pools: dict[str, httpx.AsyncClient] = {}  # slot → 模型 API 池
_api_trust: dict[str, bool] = {}               # slot → 建池时的 trust_env（漂移自愈用）
_flags: dict[str, bool] = {s: False for s in _PROXY_SLOTS}  # network.*_via_proxy


def configure(chat: bool = False, memory: bool = False,
              embedding: bool = False,
              api_via_system_proxy: bool | None = None) -> None:
    """注入各槽位代理口径（composition 启动 + init_models 每次重建时调用）。

    api_via_system_proxy 为老单键兼容口（已由 config 迁移抹掉，此处兜底直调
    场景如单测）：非 None 时一次性置三槽同值。
    只记旗标不碰现存池——切开关后的旧池丢弃由 reset_api_pool()（设置保存
    路径）或 get_client() 的漂移自愈完成。
    """
    if api_via_system_proxy is not None:
        v = bool(api_via_system_proxy)
        chat = memory = embedding = v
    _flags["chat"] = bool(chat)
    _flags["memory"] = bool(memory)
    _flags["embedding"] = bool(embedding)


def api_trust_env(slot: str = "chat") -> bool:
    """同步客户端（embedding 等）取所属槽位口径：该卡模型 API 是否沿用系统代理。"""
    return _flags.get(slot, False)


def is_local_url(url: str) -> bool:
    return any(h in url for h in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0"))


def _drop_stale_pool(slot: str) -> None:
    """丢弃与当前旗标不一致的旧池（同步上下文无法 await 关闭，尽力后台关，
    关不上也只是偶发一次的连接泄漏——设置保存主路径走 reset_api_pool 正常关）。"""
    old = _api_pools.pop(slot, None)
    _api_trust.pop(slot, None)
    if old is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        try:
            loop.create_task(old.aclose())
            return
        except RuntimeError:
            pass
    logger.warning("proxy pool slot=%s dropped without close (no running loop)", slot)


def get_client(local: bool = False, web: bool = False,
               slot: str = "chat") -> httpx.AsyncClient:
    """取共享池。调用方不得 with/close——关闭统一走 aclose_clients()/reset_api_pool()。

    web=True：搜索/网页抓取池（恒走系统代理）；local=True：本机池（恒直连）；
    其余在线调用走所属槽位的模型 API 池（默认直连，对应卡 network.*_via_proxy
    可切回）。未知 slot 回落 chat。
    """
    global _local, _web
    if local:
        if _local is None:
            _local = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(300))
        return _local
    if web:
        if _web is None:
            _web = httpx.AsyncClient(trust_env=True, timeout=httpx.Timeout(120))
        return _web
    if slot not in _flags:
        slot = "chat"
    pool = _api_pools.get(slot)
    if pool is not None and _api_trust.get(slot) != _flags[slot]:
        _drop_stale_pool(slot)  # 旗标漂移（如单测直调 configure）：自愈重建
        pool = None
    if pool is None:
        pool = httpx.AsyncClient(trust_env=_flags[slot], timeout=httpx.Timeout(120))
        _api_pools[slot] = pool
        _api_trust[slot] = _flags[slot]
    return pool


async def reset_api_pool(slot: str | None = None) -> None:
    """丢弃模型 API 池（设置页切代理开关后即时生效，不必重启）。

    slot=None 全清；传入槽位名单只清该槽。local/web 池不受代理开关影响，不动。
    """
    targets = [slot] if slot else list(_api_pools.keys())
    for s in targets:
        pool = _api_pools.pop(s, None)
        _api_trust.pop(s, None)
        if pool is not None:
            try:
                await pool.aclose()
            except Exception:  # noqa: BLE001
                pass


async def aclose_clients():
    """应用退出时关闭各连接池（lifespan shutdown 调用）。"""
    global _local, _web
    await reset_api_pool()
    for c in (_local, _web):
        if c is not None:
            await c.aclose()
    _local = _web = None
