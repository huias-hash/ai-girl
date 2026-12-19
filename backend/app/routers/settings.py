"""WS 处理器 · 设置：密钥脱敏/统计/人设/预设（自 main.py 迁入）。

职责（重构方案 0.2、需求 08·8.3）：get_settings 密钥脱敏下发，save_settings
空串回写=保持原值；参数/预设变更后重建模型（init_models）。
约束：config/persona 单例与 init_models 一律经 C 访问；token 统计按例外规则
从 composition 按名导入（纯函数，无重赋值）。
2026-09-10：save_settings 后回推新 settings（此前前端快照停留在开窗时刻，
模型面板"保存后再渲染显示旧值"被当成没保存）；test_model 支持按卡 target；
新增 list_models（/models 或 /api/tags 拉模型名）与模型设置预设 CRUD。
2026-10-01：get_stats 响应补 planes 聚合（主回复=purpose「聊天」精确匹配 vs
杂务=其余全部用途，今日/本月本地日窗口；模型面板「用量构成」区数据源）。
聚合在本路由就地完成（composition.py/db.py 零改动、零新表零新列、无新 WS
类型）；call_log.created_at 为 CURRENT_TIMESTAMP 按 UTC 存储，本地窗口起点
先折算成 UTC 再比较，原生列值比较让 idx_call_log_created 保持可用。
2026-10-06（N3）：settings 快照附 DPAPI 跨机告警标记（dpapi_decrypt_failed
布尔 + dpapi_broken_count 残留路径数，动态扫 config.dpapi_broken_now）——
跨机还原后解不开的密钥此前只有后端日志可见，用户只看到来源不明的 401；
前端数据面板据标记显示一次性横幅引导重填。_restore_secrets 剥回显标记，
防 _deep_merge 把它写进 config.json 落盘成垃圾。
"""
import copy
import json
import logging

import httpx

import api_config_import
import presets
from config import DEFAULT_CONFIG

from app import composition as C
from app.composition import _get_token_stats
from app.ws import ws_message, _send, _safe_send
from models.factory import create_chat_model, create_embedding_model
from models.http_client import get_client, is_local_url

logger = logging.getLogger(__name__)


# 密钥字段（重构方案 0.2）：get_settings 脱敏下发，save_settings 空串回写=保持原值
_SECRET_PATHS = (
    ("models", "chat", "api_key"),
    ("models", "memory", "api_key"),
    ("models", "embedding", "api_key"),
    ("search", "providers", "bing_api", "api_key"),
    ("search", "providers", "deepseek", "api_key"),   # 2026-12-10 DeepSeek 搜索源
    ("voice", "asr", "api_key"),
    ("tts", "online", "providers", "deepseek", "api_key"),
    ("tts", "online", "providers", "siliconflow", "api_key"),
    ("tts", "online", "providers", "volcengine", "api_key"),
    ("tts", "online", "providers", "volcengine", "access_token"),
)


def _masked_settings(data: dict, cfg=None) -> dict:
    """下发副本：密钥清空，改标 has_api_key 布尔。

    cfg（Config 实例，可选）供附 DPAPI 跨机告警标记（N3 2026-10-06）：
    dpapi_decrypt_failed 布尔 + dpapi_broken_count 残留路径数。动态扫描
    内存残留 dpapi 串（config.Config.dpapi_broken_now）而非 _load 置位的
    属性——用户重填密钥保存后计数当场清零，前端横幅随之消失，无需重启。
    脱敏口径不变：密钥本体仍不下发。
    """
    out = copy.deepcopy(data)
    for path in _SECRET_PATHS:
        node = out
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and node.get(path[-1]):
            node[path[-1]] = ""
            node["has_api_key"] = True
    if cfg is not None:
        broken = cfg.dpapi_broken_now()
        out["dpapi_decrypt_failed"] = bool(broken)
        out["dpapi_broken_count"] = len(broken)
    return out


def _restore_secrets(payload: dict, current: dict) -> dict:
    """前端拿到的永远是脱敏副本，回写空串不得清掉真实 Key；显式填新值才覆盖。

    N3：快照附带的 dpapi 告警标记（dpapi_decrypt_failed/dpapi_broken_count）
    若被面板原样回显，在此剥除——它们是 Config 对象的动态标记不是 data 键，
    混进 update 会被 _deep_merge 写进 config.json 落盘成垃圾。
    """
    payload = copy.deepcopy(payload)
    for _k in ("dpapi_decrypt_failed", "dpapi_broken_count"):
        payload.pop(_k, None)
    for path in _SECRET_PATHS:
        node, cur = payload, current
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
            cur = cur.get(key) if isinstance(cur, dict) else None
        if isinstance(node, dict) and node.get(path[-1]) == "" and isinstance(cur, dict):
            node.pop(path[-1], None)
    return payload


def _push_settings(ws):
    """保存后回推脱敏快照：前端 currentSettings 靠这条刷新（面板重渲染读它）。"""
    return _safe_send(ws, {"type": "settings",
                           "payload": _masked_settings(C.config.data, C.config)})


# 槽位 → 告警里的人话前缀（params 校验文案，2026-12-12 400 故障批）
_SLOT_LABEL = {"chat": "对话", "memory": "杂务", "embedding": "向量", "claude": "Claude", "gemini": "Gemini"}


def _sanitize_models_params(data: dict) -> tuple[list[str], list[str]]:
    """就地归一 data["models"][*]["params"]，返回 (人话告警, 需清 max_tokens 的槽位)。

    2026-12-12 线上故障：用户把 `models.chat.params.max_tokens` 填成 999999 当"不限"，
    服务方（commandcode / minimax-m4）直接 400 invalid_request_error，而同一请求
    4096/8192 全 200——坏在参数，不在网络/密钥/上下文。这里在**落库前**按
    presets.sanitize_params 归一（超限不静默：回 settings_saved 带 warnings）。
    只处理 payload 里真的带了的 params 字典，不碰用户没提交的卡片。

    第二个返回值给 h_save_settings 用：`max_tokens` 显式填 null/""/0 是有语义的
    "自动"，但 sanitize 只是把键摘掉，而 Config.update 是深合并——旧值会原地留下。
    所以要在合并后再按槽位 pop 一次，用户才真的能清空回自动。
    """
    warns: list[str] = []
    clears: list[str] = []
    models = (data or {}).get("models")
    if not isinstance(models, dict):
        return warns, clears
    for slot, card in models.items():
        if not isinstance(card, dict):
            continue
        params = card.get("params")
        if isinstance(params, dict):
            auto_mt = "max_tokens" in params and "max_tokens" not in \
                presets.sanitize_params({"max_tokens": params["max_tokens"]})[0]
            clean, w = presets.sanitize_params(params, label=_SLOT_LABEL.get(slot, slot) + " ")
            card["params"] = clean
            if auto_mt:
                clears.append(slot)
            for item in w:
                if item not in warns:
                    warns.append(item)
    return warns, clears


@ws_message("get_settings")
async def h_get_settings(ws, payload):
    await ws.send_json(_send("settings", _masked_settings(C.config.data, C.config)))


# 搜索源名单兜底（唯一口径仍是 search.providers.PROVIDERS；import 失败时用这份静态表，
# 保证 settings 路由在任何机型上都能清洗 provider_order 而不被可选依赖拖死）
_SEARCH_PROVIDERS_FALLBACK = ("deepseek", "searxng", "ddgs", "ddgs_news",
                              "ddg_html", "bing_api", "bing_html", "baidu_html")


def _known_search_providers() -> tuple:
    try:
        from search.providers import PROVIDERS
        names = tuple(PROVIDERS.keys())
        return names or _SEARCH_PROVIDERS_FALLBACK
    except Exception:  # noqa: BLE001  可选依赖缺失（如裁剪模式 primp 不在）
        return _SEARCH_PROVIDERS_FALLBACK


def _sanitize_provider_order(data: dict) -> list[str] | None:
    """清洗 search.provider_order：只留已知源、去重、保序；**不强制补源**。

    2026-12-12 批B（用户要「所有搜索源都能自己排」）：顺序完全由用户决定，
    所以这里只做"不让脏数据进链"的三件事，绝不把用户删掉的源塞回去，
    也绝不重排——`manager._chain` 已按这份顺序跳过停用源（停用源保留位置是
    界面语义：用户把停用源拖到某处，重新启用时还在原位）。

    返回清洗后的顺序（未提交该键时返回 None，调用方不做任何改动）。
    """
    if not isinstance(data, dict):
        return None
    search = data.get("search")
    if not isinstance(search, dict) or "provider_order" not in search:
        return None
    raw = search.get("provider_order")
    if not isinstance(raw, list):
        # 类型都不对：摘掉该键 = 保持库里现有顺序，绝不把链清空
        search.pop("provider_order", None)
        return None
    known = _known_search_providers()
    order: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if not name or name in order or name not in known:
            continue
        order.append(name)
    search["provider_order"] = order
    return order


@ws_message("save_settings")
async def h_save_settings(ws, payload):
    incoming = _restore_secrets(payload, C.config.data)
    warnings, auto_mt_slots = _sanitize_models_params(incoming)
    # 搜索源顺序（批B）：只留已知源 / 去重 / 保序，不强制补源；停用源靠界面保留位置
    _sanitize_provider_order(incoming)
    C.config.update(incoming)
    # "留空 = 自动"要真的生效：深合并会把旧 max_tokens 原地留下，这里按槽位清掉
    for _slot in auto_mt_slots:
        _p = ((C.config.data.get("models") or {}).get(_slot) or {}).get("params")
        if isinstance(_p, dict):
            _p.pop("max_tokens", None)
    C.config.save()
    C.init_models()  # 含分卡代理旗标重注（network.*_via_proxy）
    # 分卡代理切开关后丢旧池即时生效（不必重启后端）：异步池正常关闭，
    # 嵌入同步池同步关闭；失败只告警不影响保存主流程。
    try:
        from models.http_client import reset_api_pool
        await reset_api_pool()
    except Exception as e:  # noqa: BLE001
        logger.warning("proxy pool reset failed: %s", e)
    try:
        from models import embedding as _emb
        if hasattr(_emb, "reset_sync_clients"):
            _emb.reset_sync_clients()
    except Exception as e:  # noqa: BLE001
        logger.warning("embedding pool reset failed: %s", e)
    await ws.send_json(_send("settings_saved", {"warnings": warnings}))
    await _push_settings(ws)


def _local_bound_utc(day: str) -> str:
    """本地日/月零点折算成 UTC 文本。

    call_log.created_at=CURRENT_TIMESTAMP 按 UTC 存储（db.py 双时钟铁律），
    而统计窗口沿用 _get_token_stats 的本地日口径（token_stats.date 同款，
    composition.py:450 定案"统计页今天/本月按用户视角"）——边界先取本地零点
    再折回 UTC，与 created_at 的原生列值比较，idx_call_log_created 可用。
    """
    from datetime import datetime, timezone
    dt = datetime.strptime(day, "%Y-%m-%d").astimezone()  # naive 视作本地时区（Py3.6+）
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _usage_planes() -> dict:
    """主回复 vs 杂务平面的分组用量（模型面板「用量构成」区数据源，2026-10-01）。

    主回复 = call_log.purpose == "聊天"（models.base chat_stream 默认用途，
    精确匹配——"聊天记录"之类形近用途算杂务）；杂务 = 其余全部 purpose
    （记忆精选/情绪判定/事件摘要/对局总结/日记/游戏决策/游戏台词/主动决策/
    搜索摘要/说说/连接测试…）。窗口沿用 _get_token_stats 现有口径：今日/本月
    （本地日）。只读 call_log 现表现列，零新表零新列（db.py 不动）。
    """
    from datetime import datetime
    now = datetime.now()
    today_utc = _local_bound_utc(now.strftime("%Y-%m-%d"))
    month_utc = _local_bound_utc(now.strftime("%Y-%m-01"))
    rows = C.reader.query(
        "SELECT purpose,"
        " COALESCE(SUM(CASE WHEN created_at>=? THEN prompt_tokens END),0) t_i,"
        " COALESCE(SUM(CASE WHEN created_at>=? THEN completion_tokens END),0) t_o,"
        " COALESCE(SUM(CASE WHEN created_at>=? THEN cache_hit_tokens END),0) t_ch,"
        " COALESCE(SUM(CASE WHEN created_at>=? THEN cache_miss_tokens END),0) t_cm,"
        " COALESCE(SUM(CASE WHEN created_at>=? THEN 1 END),0) t_n,"
        " COALESCE(SUM(prompt_tokens),0) m_i,"
        " COALESCE(SUM(completion_tokens),0) m_o,"
        " COALESCE(SUM(cache_hit_tokens),0) m_ch,"
        " COALESCE(SUM(cache_miss_tokens),0) m_cm,"
        " COUNT(*) m_n"
        " FROM call_log WHERE created_at>=? GROUP BY purpose",
        (today_utc, today_utc, today_utc, today_utc, today_utc, month_utc))

    def _zero():
        return {"input": 0, "output": 0, "cache_hit": 0, "cache_miss": 0, "calls": 0}

    planes = {w: {"main": _zero(), "chores": _zero()} for w in ("today", "month")}
    for r in rows:
        for win, pre in (("today", "t"), ("month", "m")):
            bucket = planes[win]["main" if r["purpose"] == "聊天" else "chores"]
            bucket["input"] += r[pre + "_i"]
            bucket["output"] += r[pre + "_o"]
            bucket["cache_hit"] += r[pre + "_ch"]
            bucket["cache_miss"] += r[pre + "_cm"]
            bucket["calls"] += r[pre + "_n"]
    return planes


@ws_message("get_stats")
async def h_get_stats(ws, payload):
    """全局 token 统计（主窗顶栏）+ planes 分组用量（模型面板「用量构成」，2026-10-01）。

    planes 在本路由就地聚合（composition.py 不动）：主回复=purpose「聊天」
    精确匹配，杂务=其余全部用途；窗口沿用 _get_token_stats 的今日/本月本地日
    口径。无新 WS 类型（protocol.js stats keys=[] 透传新字段），主窗 chat.js
    旧读者只读 today/month/history 零感知。
    """
    stats = _get_token_stats()
    stats["planes"] = _usage_planes()
    await ws.send_json(_send("stats", stats))


@ws_message("get_model_health")
async def h_get_model_health(ws, payload):
    """模型健康巡检状态（09-11，P69）：前端面板健康条 + 聊天横幅用。"""
    await ws.send_json(_send("model_health", C.health.status()))


@ws_message("get_last_llm_requests")
async def h_get_last_llm_requests(ws, payload):
    """「模型请求」面板（2026-09-25）：各槽位模型的调用快照历史（最近 20 次）。

    快照由 models/base 基类包装在每次调用时收进 model.history（内存态环形
    队列，含成败/错误/用量/空输出标记，失败的调用也留档）；这里只读当前
    槽位实例——init_models 重建后自然指向新实例。数组新→旧。
    memory_configured 对齐 memory_model_getter 的回落语义：provider 配了但
    模型名为空时杂务实际由主力代跑，必须报 False 让前端明示，不许让
    杂物卡等一条永远不会来的快照（隔离端口冒烟 09-25 实测踩中）。
    """
    chat_hist = list(C.chat_model.history)[::-1] if C.chat_model else []
    mem_hist = list(C.memory_chat.history)[::-1] if C.memory_chat else []
    mem_ready = C.memory_chat is not None and bool(C.config.get("models.memory.model"))
    await ws.send_json(_send("last_llm_requests", {
        "chat": chat_hist,
        "memory": mem_hist,
        "memory_configured": mem_ready,
    }))


@ws_message("get_game_prompt_log")
async def h_get_game_prompt_log(ws, payload):
    """「模型请求」面板·对局复盘（2026-09-25）：落盘的游戏用途提示词快照
    （llm_prompt_log 表，最近 50 条新→旧，挂 game_sessions/game_rounds 链路）。
    内存历史只够看"刚才"，落盘这份管"复盘任意一局"。"""
    await ws.send_json(_send("game_prompt_log", {
        "rows": C.store.query_prompt_log(limit=50),
    }))


@ws_message("get_usage")
async def h_get_usage(ws, payload):
    """用量明细查询（2026-09-10，官网式筛选页）：日期范围 × 模型 分组行。

    token_stats 本就按 日期+模型 攒行（零新增存储），这里只做范围查询；
    模型汇总/每日明细的透视由前端做。缺省 = 近 7 天。
    """
    from datetime import datetime, timedelta
    now = datetime.now()

    def _valid_date(v):
        # 前端传来的日期串不设防：非法值回退缺省而不是让 strptime 炸成 internal
        try:
            return datetime.strptime(str(v), "%Y-%m-%d").strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            return None

    end = _valid_date(payload.get("end") or "") or now.strftime("%Y-%m-%d")
    start = _valid_date(payload.get("start") or "") or (now - timedelta(days=6)).strftime("%Y-%m-%d")
    if start > end:
        start, end = end, start
    rows = C.reader.query(
        "SELECT date, model, COALESCE(SUM(prompt_tokens),0) i, COALESCE(SUM(completion_tokens),0) o, "
        "COALESCE(SUM(cache_hit_tokens),0) ch, COALESCE(SUM(cache_miss_tokens),0) cm "
        "FROM token_stats WHERE date>=? AND date<=? GROUP BY date, model ORDER BY date DESC, model",
        (start, end))
    # 调用流水（2026-09-10 体检新增 call_log）：同一日期范围的逐次调用明细，
    # 用量页可见"钱花在哪"（聊天/记忆精选/日记/游戏决策…）
    end_next = (datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    calls = C.reader.query(
        "SELECT created_at ts, purpose, model, prompt_tokens pt, completion_tokens ct, "
        "cache_hit_tokens ch, cache_miss_tokens cm FROM call_log "
        "WHERE created_at>=? AND created_at<? ORDER BY id DESC LIMIT 80",
        (f"{start} 00:00:00", f"{end_next} 00:00:00"))
    await ws.send_json(_send("usage", {"start": start, "end": end, "rows": [
        {"date": r["date"], "model": r["model"], "input": r["i"], "output": r["o"],
         "cache_hit": r["ch"], "cache_miss": r["cm"]} for r in rows],
        "calls": [{"ts": c["ts"], "purpose": c["purpose"], "model": c["model"],
                   "input": c["pt"], "output": c["ct"],
                   "cache_hit": c["ch"], "cache_miss": c["cm"]} for c in calls],
        "budget": C.budget_guard.snapshot()}))


@ws_message("get_persona")
async def h_get_persona(ws, payload):
    await ws.send_json(_send("persona", C.persona.get()))


@ws_message("update_persona")
async def h_update_persona(ws, payload):
    C.persona.update(payload)
    await ws.send_json(_send("persona_saved", {}))


@ws_message("reset_persona")
async def h_reset_persona(ws, payload):
    reset = C.persona.reset_default()
    await ws.send_json(_send("persona_reset", {"reset": reset}))


@ws_message("set_persona_default")
async def h_set_persona_default(ws, payload):
    """把当前生效角色卡固化为"出厂默认"（2026-09-10 定案）：
    之后"恢复默认"回到的就是现在这套设定。"""
    card = C.persona.set_default()
    await ws.send_json(_send("persona_default_saved",
                             {"ok": True, "name": card.get("name", "")}))
    await ws.send_json(_send("persona", card))


@ws_message("get_presets")
async def h_get_presets(ws, payload):
    active = presets.active_id(C.config)
    items = [dict(b, active=b["id"] == active) for b in presets.all_brief()]
    await ws.send_json(_send("presets", {
        "active_id": active, "presets": items,
        "params": presets.resolve_params(C.config),
        "segments": presets.resolve_segments(C.config)}))


@ws_message("apply_preset")
async def h_apply_preset(ws, payload):
    ok = presets.set_active(C.config, payload.get("id", ""))
    warnings: list[str] = []
    if ok:
        # 预设推荐参数落到 config（合并链 config 层），保证切换后参数即预设值。
        # 2026-09-28 夜间批：合并而非整字段替换——用户手加进 params 的额外键
        # （如 frequency/presence_penalty）不再被切预设冲掉；预设自带键仍以预设为准。
        preset = presets.active(C.config)
        merged = dict(C.config.get("models.chat.params", {}) or {})
        merged.update(preset["params"])
        # 2026-12-12：预设自带值恒合法，但合并进来的用户残留（如 999999）要归一
        merged, warnings = presets.sanitize_params(merged, label="对话")
        C.config.update({"models": {"chat": {"params": merged}}})
        C.config.save()
        C.init_models()  # 参数变化，重建模型实例（08·8.3）
    await ws.send_json(_send("preset_applied", {"ok": ok, "warnings": warnings}))


@ws_message("save_preset_params")
async def h_save_preset_params(ws, payload):
    params, warnings = presets.sanitize_params(payload.get("params") or {}, label="对话")
    current = C.config.get("models.chat.params", {}) or {}
    current.update(params)
    C.config.update({"models": {"chat": {"params": current}}})
    C.config.save()
    C.init_models()
    await ws.send_json(_send("preset_params_saved",
                             {"ok": True, "warnings": warnings, "params": params}))


@ws_message("save_preset_segments")
async def h_save_preset_segments(ws, payload):
    overrides = payload.get("overrides") or {}
    C.config.update({"preset": {"segment_overrides": overrides}})
    C.config.save()
    await ws.send_json(_send("preset_segments_saved", {"ok": True}))


# ---- 模型面板：逐卡连通测试 / 拉模型列表 / 模型设置预设（2026-09-10） ----

_TEST_PROMPT = [{"role": "user", "content": "请只回复两个字：成功"}]


@ws_message("test_model")
async def h_test_model(ws, payload):
    """按卡测试：target = chat（默认，兼容旧版无参调用）/ memory / embedding。

    memory 未单独配置模型名时如实告知"跟随主力"并测主力；embedding 测真实向量。
    """
    import asyncio

    async def _run():
        target = payload.get("target") or "chat"
        try:
            if target == "embedding":
                cfg = C.config.embedding_config
                provider = cfg.get("provider") or "keyword"
                if provider == "keyword":
                    ok, message = True, "未启用向量（关键词兜底），无需测试"
                else:
                    emb = create_embedding_model(cfg)
                    vec = await asyncio.to_thread(emb.encode, "连接测试")
                    ok = bool(vec)
                    message = f"嵌入成功 ✓ 向量维度 {len(vec)}"
            else:
                if target == "memory" and C.config.get("models.memory.model"):
                    model = create_chat_model(C.config.memory_model_config, slot="memory")
                    who = f"杂务模型 {model.model_name}"
                else:
                    model = C.chat_model
                    who = "主力模型" if target == "chat" else "杂务模型（未单独配置，跟随主力）"
                    if model is None:
                        raise RuntimeError("模型未配置，请先保存设置")
                text = await asyncio.wait_for(
                    model.complete(_TEST_PROMPT, purpose="连接测试"), 30)
                ok = bool(text and text.strip())
                message = f"{who}连接成功 ✓" if ok else f"{who}返回了空响应：{text!r}"
                # 入账由基类监听者统一完成（官方 usage 缺失时本地估算），不再在此重复记
        except Exception as e:  # noqa: BLE001
            ok, message = False, str(e)
        await _safe_send(ws, {"type": "model_test",
                              "payload": {"ok": ok, "message": message, "target": target}})

    from app import tasks
    tasks.spawn(_run(), "model_test")


def _models_endpoint(provider: str, url: str) -> str:
    """按 provider 推导模型列表端点（chat/completions → /models，ollama → /api/tags，
    claude → /v1/models，gemini → /v1beta/models）。"""
    if provider == "ollama":
        base = (url or "http://localhost:11434").rstrip("/")
        return base + "/api/tags"
    defaults = {
        "deepseek": "https://api.deepseek.com/v1/models",
        "glm": "https://open.bigmodel.cn/api/paas/v4/models",
        "openai": "https://api.openai.com/v1/models",
        "claude": "https://api.anthropic.com/v1/models",
        "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
    }
    if url:
        base = url.split("/chat/completions")[0].rstrip("/")
        return base + ("/models" if provider != "ollama" else "/api/tags")
    return defaults.get(provider, defaults["openai"])


def _models_headers(provider: str, api_key: str) -> dict:
    """按 provider 推导模型列表请求头（claude/gemini 不用 Bearer，2026-09-10）。"""
    if not api_key:
        return {}
    if provider == "claude":
        return {"x-api-key": api_key}
    if provider == "gemini":
        return {"x-goog-api-key": api_key}
    return {"Authorization": f"Bearer {api_key}"}


@ws_message("list_models")
async def h_list_models(ws, payload):
    """拉取 provider 的模型名列表（写未保存的 key 先保存由前端负责）。

    api_key 留空 = 用该卡已保存的 key（memory/embedding 缺省继承 chat 的）。
    """
    target = payload.get("target") or "chat"
    provider = payload.get("provider") or "deepseek"
    url = (payload.get("url") or "").strip()
    api_key = (payload.get("api_key") or "").strip() or \
        C.config.get(f"models.{target}.api_key", "") or ""
    endpoint = _models_endpoint(provider, url)
    try:
        # 取模型列表走被测卡自己的槽位池（各卡代理开关独立，2026-10-11）
        _slot = target if target in ("chat", "memory", "embedding") else "chat"
        client = get_client(local=is_local_url(endpoint), slot=_slot)
        headers = _models_headers(provider, api_key)
        resp = await client.get(endpoint, headers=headers, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if provider == "ollama":
            names = sorted(m.get("name", "") for m in data.get("models") or [])
        elif provider == "gemini":
            # v1beta/models 返回 {"models":[{"name":"models/gemini-2.5-flash"}]}，剥前缀
            names = sorted(m.get("name", "").split("models/", 1)[-1]
                           for m in data.get("models") or [])
        else:
            # OpenAI 兼容系与 Claude /v1/models 同为 {"data":[{"id":...}]}
            names = sorted(m.get("id", "") for m in data.get("data") or [])
        names = [n for n in names if n]
        await ws.send_json(_send("models_list", {
            "ok": bool(names), "target": target, "models": names,
            "message": "" if names else "端点返回了空列表"}))
    except httpx.HTTPStatusError as e:
        detail = ""
        try:
            detail = e.response.text[:200]
        except Exception:  # noqa: BLE001
            pass
        await ws.send_json(_send("models_list", {
            "ok": False, "target": target, "models": [],
            "message": f"HTTP {e.response.status_code}: {detail or str(e)}"}))
    except Exception as e:  # noqa: BLE001
        await ws.send_json(_send("models_list", {
            "ok": False, "target": target, "models": [], "message": str(e)}))


_PRESET_FIELDS = ("provider", "model", "url")  # 预设不含 api_key/params（key 永远跟随当前卡）


def _model_presets() -> list:
    return C.config.get("models.presets", []) or []


def _preset_snapshot() -> dict:
    return {t: {k: C.config.get(f"models.{t}.{k}", "") or "" for k in _PRESET_FIELDS}
            for t in ("chat", "memory", "embedding")}


@ws_message("save_model_preset")
async def h_save_model_preset(ws, payload):
    name = (payload.get("name") or "").strip()
    if not name:
        await ws.send_json(_send("model_preset_saved", {"ok": False, "message": "预设名不能为空"}))
        return
    presets_list = [p for p in _model_presets() if p.get("name") != name]
    presets_list.append({"name": name, "targets": _preset_snapshot()})
    C.config.update({"models": {"presets": presets_list}})
    C.config.save()
    await ws.send_json(_send("model_preset_saved", {"ok": True, "name": name}))
    await _push_settings(ws)


@ws_message("apply_model_preset")
async def h_apply_model_preset(ws, payload):
    name = payload.get("name") or ""
    preset = next((p for p in _model_presets() if p.get("name") == name), None)
    if not preset:
        await ws.send_json(_send("model_preset_applied", {"ok": False, "message": "预设不存在"}))
        return
    # 只覆盖 provider/model/url 三键：api_key/params 留在当前卡上（预设不搬密钥）
    for target, fields in preset.get("targets", {}).items():
        for k in _PRESET_FIELDS:
            if k in fields:
                C.config.update({"models": {target: {k: fields[k]}}})
    C.config.save()
    C.init_models()
    await ws.send_json(_send("model_preset_applied", {"ok": True, "name": name}))
    await _push_settings(ws)


@ws_message("delete_model_preset")
async def h_delete_model_preset(ws, payload):
    name = payload.get("name") or ""
    rest = [p for p in _model_presets() if p.get("name") != name]
    C.config.update({"models": {"presets": rest}})
    C.config.save()
    await ws.send_json(_send("model_preset_deleted", {"ok": True, "name": name}))
    await _push_settings(ws)


# ============================================================
# 高级配置面板（2026-10-17）：config.json 单键可视编辑
# ============================================================
# 需求 08 设置可达性：面板此前只覆盖一部分 config 键，其余（记忆检索权重/情绪
# 漂移/游戏参数/搜索超时/日记预算/工具环预算/表情去重阈值……）只能手改
# config.json。本通道是这些键的兜底可视入口：面板逐键改写，改一个键发一条。
# 受理规则（前端同口径渲染，后端强校验防绕过）：
#   1) 只受理 DEFAULT_CONFIG 中存在的路径（拼错→拒收，不给运行期埋雷）；
#   2) 整节由专属面板/内部管理的直接拒收：models/network/preset/character/
#      version，外加 system.start_with_windows（专属面板管主进程登录项）；
#   3) api_key 类键一律不受理（密钥走各自面板，快照里本就不回显）；
#   4) 类型按默认值强校验：bool 收布尔；int 只收整数（5.0 归一 5）；float
#      收数字；str 收文本（≤4000 字符）；list 收 JSON 数组（整键替换）；
#      dict 拒收——面板对 dict 逐叶子展开编辑，防整节替换丢兄弟键。
# 生效口径：受理的键读取点都在运行期（改即生效，含 stickers.dedup.* 本日改
# 实时读取）；不重建模型（models/network 已整体拒收，故无需 init_models）。
# 失败走 config_key_saved{ok:false,message}，不占全局 error 通道，面板就地回显。
_CONFIG_KEY_REJECT_ROOTS = ("version", "character", "models", "network", "preset")
_CONFIG_KEY_REJECT_PATHS = ("system.start_with_windows",)
_CONFIG_KEY_STR_MAX = 4000
_CONFIG_KEY_JSON_MAX = 200_000


def _config_default_at(path: str):
    """按点路径取 DEFAULT_CONFIG 默认值；不存在返回 (False, None)。"""
    node = DEFAULT_CONFIG
    for seg in path.split("."):
        if not isinstance(node, dict) or seg not in node:
            return False, None
        node = node[seg]
    return True, node


def _coerce_config_value(default, value):
    """按默认值类型强校验并归一 value，返回 (ok, coerced 或错误文案)。"""
    if isinstance(default, bool):          # bool 必须先判（bool 是 int 子类）
        if not isinstance(value, bool):
            return False, "该键需要 true / false"
        return True, value
    if isinstance(default, int):
        if isinstance(value, int) and not isinstance(value, bool):
            return True, value
        if isinstance(value, float) and value.is_integer():
            return True, int(value)        # 前端 number 输入 5.0 → 5
        return False, "该键需要整数"
    if isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False, "该键需要数字"
        return True, float(value)
    if isinstance(default, str):
        if not isinstance(value, str):
            return False, "该键需要文本"
        if len(value) > _CONFIG_KEY_STR_MAX:
            return False, f"文本过长（上限 {_CONFIG_KEY_STR_MAX} 字符）"
        return True, value
    if isinstance(default, list):
        if not isinstance(value, list):
            return False, "该键需要 JSON 数组"
    elif isinstance(default, dict):
        return False, "该节需逐键编辑（不支持整节替换）"
    else:
        return False, "该键类型不支持在线编辑"
    try:
        if len(json.dumps(value, ensure_ascii=False)) > _CONFIG_KEY_JSON_MAX:
            return False, "该值过大"
    except (TypeError, ValueError):
        return False, "值不是合法 JSON"
    return True, value


def _nested_wrap(path: str, value) -> dict:
    """'a.b.c' + v → {a: {b: {c: v}}}（交给 Config.update 深合并落位）。"""
    node = value
    for seg in reversed(path.split(".")):
        node = {seg: node}
    return node


@ws_message("save_config_key")
async def h_save_config_key(ws, payload):
    """高级配置面板单键写入（校验链与生效口径见本节头注）。"""
    path = str(payload.get("path") or "").strip()
    value = payload.get("value")

    async def _fail(message: str):
        await _safe_send(ws, {"type": "config_key_saved",
                              "payload": {"ok": False, "path": path, "message": message}})

    segs = path.split(".")
    if not path or "" in segs:
        await _fail("配置键路径无效")
        return
    if segs[0] in _CONFIG_KEY_REJECT_ROOTS:
        await _fail("该节由专门面板或内部管理，请用对应面板")
        return
    if path in _CONFIG_KEY_REJECT_PATHS:
        await _fail("该键由系统面板管理，请去那里改")
        return
    if "api_key" in segs:
        await _fail("密钥类键请到对应模型/搜索面板里填")
        return
    found, default = _config_default_at(path)
    if not found:
        await _fail("未知配置键（要求存在于 config.py DEFAULT_CONFIG）")
        return
    ok, coerced = _coerce_config_value(default, value)
    if not ok:
        await _fail(coerced)
        return
    C.config.update(_nested_wrap(path, coerced))
    C.config.save()
    await _safe_send(ws, {"type": "config_key_saved",
                          "payload": {"ok": True, "path": path, "value": coerced}})
    await _push_settings(ws)


# ============================================================
# 提示词模板（2026-12-12 批A3，用户定案「提示词可由用户修改」）
# 正文落 data/prompts/{system,tone,long_dialog}.md（PromptStore），绝不进 config.json；
# 【想】【说】格式协议与破限三段式为**锁定段**，只读展示、保存接口拒绝覆盖。
# 保存后下一轮 build 直接读文件 → 立即生效，不需要重启后端。
# ============================================================

def _prompt_snapshot() -> dict:
    """三段现状 + 锁定段 + 生效整条 system 段（设置页预览用）。"""
    snap = C.prompt_store.snapshot()
    st = C.prompt_builder.long_dialog_settings()
    try:
        snap["preview"] = C.prompt_builder.system_segment()
    except Exception:  # noqa: BLE001  预览失败不能拖垮设置页
        logger.exception("prompt preview failed")
        snap["preview"] = ""
    snap["long_dialog"] = {"enabled": st["enabled"], "threshold": st["threshold"]}
    snap["anchor_preview"] = C.prompt_builder.long_dialog_anchor()
    return snap


@ws_message("get_prompt_template")
async def h_get_prompt_template(ws, payload):
    await _safe_send(ws, {"type": "prompt_template", "payload": _prompt_snapshot()})


@ws_message("save_prompt_template")
async def h_save_prompt_template(ws, payload):
    """保存一段可编辑正文；空文本 = 恢复默认。锁定段名一律拒绝。"""
    name = str(payload.get("name") or "").strip()
    text = payload.get("text")
    locked = {"thought_protocol", "jailbreak", "protocol"}

    async def _fail(message: str):
        await _safe_send(ws, {"type": "prompt_template_saved",
                              "payload": {"ok": False, "name": name, "message": message}})

    if name in locked:
        await _fail("协议段由程序锁定，不能编辑（改了会破坏【想】【说】解析）")
        return
    if name not in ("system", "tone", "long_dialog"):
        await _fail("未知提示词段")
        return
    if text is not None and not isinstance(text, str):
        await _fail("文本格式不对")
        return
    ok = C.prompt_store.save(name, text or "")
    if not ok:
        await _fail(f"保存失败（单段上限 {C.prompt_store.MAX_CHARS} 字，或数据目录不可写）")
        return
    await _safe_send(ws, {"type": "prompt_template_saved",
                          "payload": {"ok": True, "name": name,
                                      "is_custom": C.prompt_store.is_custom(name)}})
    await _safe_send(ws, {"type": "prompt_template", "payload": _prompt_snapshot()})


@ws_message("reset_prompt_template")
async def h_reset_prompt_template(ws, payload):
    name = str(payload.get("name") or "").strip()
    if name not in ("system", "tone", "long_dialog"):
        await _safe_send(ws, {"type": "prompt_template_saved",
                              "payload": {"ok": False, "name": name,
                                          "message": "未知提示词段"}})
        return
    ok = C.prompt_store.reset(name)
    await _safe_send(ws, {"type": "prompt_template_saved",
                          "payload": {"ok": ok, "name": name, "is_custom": False}})
    await _safe_send(ws, {"type": "prompt_template", "payload": _prompt_snapshot()})


@ws_message("import_api_config")
async def h_import_api_config(ws, payload):
    """解析粘贴/上传的 API 配置文本 → 预览（只解析不落盘，密钥只回脱敏）。

    日志只打 shape/条数/成败计数；文本、密钥、异常原文一律不进日志与返回值。
    """
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        text = ""
    result = api_config_import.parse_api_config(text)
    logger.info("导入解析 shape=%s items=%d ok=%s",
                result.get("shape") if result.get("ok") else "-",
                len(result.get("items") or []), bool(result.get("ok")))
    await ws.send_json(_send("api_config_import", result))


@ws_message("import_api_apply")
async def h_import_api_apply(ws, payload):
    """按预览 picks 把选定槽位写入既有保存路径。

    带 key 的完整记录从内存暂存一次性取出（pop），不复制第二份保存逻辑——组装好
    `models` 后直接走 h_save_settings（DPAPI/Keystore 加密、回推脱敏快照照旧）。
    日志只打槽位数/成败；import_id、key、原始文本一律不进日志与回包明文。
    """
    import_id = payload.get("import_id") if isinstance(payload, dict) else None
    picks = payload.get("picks") if isinstance(payload, dict) else None
    stash = api_config_import.pop_stash(import_id)
    if stash is None:
        await ws.send_json(_send("api_config_applied",
                                 {"ok": False, "error": "这次导入已过期，请重新粘贴解析"}))
        return
    full_items, _shape = stash
    items_by_index = {it["index"]: it for it in full_items}

    models: dict = {}
    for slot in ("chat", "memory", "embedding"):
        if not isinstance(picks, dict) or slot not in picks:
            continue
        idx = picks[slot]
        if isinstance(idx, bool) or not isinstance(idx, int):
            continue
        rec = items_by_index.get(idx)
        if rec is None:
            continue
        card = {"provider": rec["provider"], "model": rec["model"], "url": rec["url"]}
        if rec.get("has_key"):
            card["api_key"] = rec["api_key"]
        if rec.get("params"):
            card["params"] = rec["params"]
        models[slot] = card

    if not models:
        await ws.send_json(_send("api_config_applied",
                                 {"ok": False, "error": "没有可导入的槽位"}))
        return

    await h_save_settings(ws, {"models": models})
    logger.info("导入应用 slots=%d", len(models))
    await ws.send_json(_send("api_config_applied",
                             {"ok": True, "slots": sorted(models.keys())}))
