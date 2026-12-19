"""WS · 用量只读汇总（契约 §5c）：``get_usage_summary`` → ``usage_status``、
``get_asr_status`` → ``asr_status``、``chain_status`` → ``chain_status``。

近 24h + 本月：ASR 次数/秒数/估算金额，TTS 次数/字数/估算金额。纯展示，不做扣费。
"""
import logging

from app import composition as C  # noqa: F401 （装配单例占位，保持路由包口径一致）
from app.ws import ws_message, _send, _safe_send, _push_ws
import usage as usage_mod
from asr import get_engine, key_source, resolve_engine

logger = logging.getLogger(__name__)


def _asr_snapshot() -> dict:
    """ASR 段：当前生效引擎/模型/Key 来源 / 免费付费 / 本月用量（只读，前端不算账）。"""
    engine = get_engine(C.config)
    model = str(getattr(engine, "model", "") or "")
    paid_models = getattr(engine, "paid_models", {}) or {}
    billed = model in paid_models
    month = usage_mod.asr_summary()["month"]
    return {
        "engine": resolve_engine(C.config),
        "engine_config": str(C.config.get("voice.engine", "") or "deepseek"),
        "key_source": key_source(C.config),      # own / reuse_embedding / reuse_chat / env / nokey
        "base_url": str(getattr(engine, "base_url", "") or ""),
        "reuse_embedding_key": C.config.get("voice.asr.reuse_embedding_key", True) is not False,
        "model": model,
        "paid": billed,
        "billed": billed,
        "price_per_sec": float(paid_models.get(model, 0) or 0),
        "monthly_count": int(month["count"]),
        "monthly_seconds": float(month["seconds"]),
        "estimated_cost": float(month["est_cost"]),
        "realname_required": False,
    }


async def _tts_snapshot() -> dict:
    """TTS 段：生效层级 online/local/system/none + 模型名。"""
    st = await C.tts.status()
    eff = st.get("engine_effective") or "none"
    online = st.get("online", {}) or {}
    local = st.get("local", {}) or {}
    if eff == "online":
        providers = online.get("providers") or {}
        vendor = ""
        for vname, desc in providers.items():
            if isinstance(desc, dict) and desc.get("available"):
                vendor = desc.get("vendor") or vname
                break
        return {"tier": "online", "model": online.get("model", "") or "",
                "vendor": vendor}
    if eff in ("local", "fallback"):
        return {"tier": "local", "model": local.get("voice", "") or ""}
    if eff == "system":
        return {"tier": "system", "model": ""}
    return {"tier": "none", "model": ""}


async def build_chain_status() -> dict:
    """chain_status 三段快照：search / tts / asr（外加 voice=引擎名兼容旧口径）。"""
    asr = _asr_snapshot()
    return {
        "search": C.search_manager.chain_snapshot(),
        "tts": await _tts_snapshot(),
        "asr": {"model": asr["model"], "billed": asr["billed"]},
        "voice": resolve_engine(C.config),
    }


@ws_message("get_usage_summary")
async def h_get_usage_summary(ws, _payload):
    await _safe_send(ws, _send("usage_status", {
        "asr": usage_mod.asr_summary(),
        "tts": usage_mod.tts_summary(),
    }))


@ws_message("get_asr_status")
async def h_get_asr_status(ws, _payload):
    await _safe_send(ws, _send("asr_status", _asr_snapshot()))


@ws_message("asr_check")
async def h_asr_check(ws, _payload):
    """「检查配置」（2026-12-12 批C）：只做**本地解析**，零网络调用、零费用。

    解析出引擎 / Key 来源 / base_url / 模型 / 候选链，并把明显问题直说
    （nokey、base_url 空、候选链空且没指定模型），绝不偷偷发一次试别请求。
    """
    cfg = C.config
    problems: list[str] = []
    try:
        engine_name = resolve_engine(cfg)
        src = key_source(cfg, engine_name)
        engine = get_engine(cfg)
        base_url = str(getattr(engine, "base_url", "") or "")
        model = str(getattr(engine, "model", "") or "")
        chain = list(getattr(engine, "model_chain", []) or [])
        if src == "nokey":
            problems.append("没有可用的 Key：填一个 API Key，或打开「复用 Embedding 的硅基密钥」")
        if not base_url:
            problems.append("Base URL 为空：硅基流动填 https://api.siliconflow.cn/v1")
        if not model and not chain:
            problems.append("候选链为空且没有指定模型：至少要有一个模型")
        payload = {
            "ok": not problems,
            "engine": engine_name,
            "engine_config": str(cfg.get("voice.engine", "") or "deepseek"),
            "key_source": src,
            "base_url": base_url,
            "model": model,
            "model_chain": chain,
            "reuse_embedding_key": cfg.get("voice.asr.reuse_embedding_key", True) is not False,
            "problems": problems,
            "text": "" if problems else f"引擎 {engine_name} · Key 来源 {src} · 模型 {model or '（候选链首条）'}",
        }
    except Exception as e:  # noqa: BLE001  配置坏到引擎都建不出来，也要回人话
        logger.warning("asr_check 解析失败: %s", e)
        payload = {"ok": False, "engine": "", "key_source": "nokey", "base_url": "",
                   "model": "", "model_chain": [], "reuse_embedding_key": True,
                   "problems": [f"配置解析失败：{e}"], "text": ""}
    await _safe_send(ws, _send("asr_check_result", payload))


@ws_message("chain_status")
async def h_chain_status(ws, _payload):
    await _safe_send(ws, _send("chain_status", await build_chain_status()))


@ws_message("get_chain_status")
async def h_get_chain_status(ws, _payload):
    """刷新链状态（2026-12-12 批B）：改完搜索源顺序后前端主动要一份新的生效链。

    与入站 `chain_status` 同义（历史写法保留），新代码统一用 `get_chain_status`：
    c2s 无 payload、s2c 回 `chain_status`，避免与 s2c 同名消息混淆。
    """
    await _safe_send(ws, _send("chain_status", await build_chain_status()))
