# -*- coding: utf-8 -*-
"""「导入 API 配置」解析 + 两段式暂存（2026-12-13 批C，契约修正）。

只做解析与脱敏预览：**不落盘、不发请求、不记日志**；所有异常在内部吃掉并转成
中文 error，绝不向上抛。密钥只回掩码，完整 key 不进预览、不进 params、不进
异常/告警文本。

两段式（前端不回传 key）：
1. `parse_api_config(text)` → 预览（items 只带 `has_key`/`key_mask`，无 api_key
   明文），同时把「带 key 的完整 items + shape」存进模块内存 `_STASH`，顶层回
   `import_id`（uuid4 hex）。暂存只留最近 5 份、TTL 600 秒，不落盘不写日志。
2. `pop_stash(import_id)`：apply 成功后一次性取出并摘除；过期/不存在返回 None。

预览契约（前端严格按此渲染，字段名勿改）：
    成功：
        {"ok": True, "import_id": str,
         "shape": "config"|"models"|"nested"|"single"|"array",
         "items": [{"index": int, "slot": "chat"|"memory"|"embedding"|None,
                     "provider": str, "model": str, "url": str,
                     "has_key": bool, "key_mask": str,
                     "params": dict|None, "warnings": [str]}],
         "warnings": [str]}
    失败：
        {"ok": False, "error": "<中文可读>"}
"""
import json
import re
import time
import uuid
from urllib.parse import urlsplit

MAX_BYTES = 256 * 1024
_STASH_TTL = 600.0
_STASH_MAX = 5

_SLOTS = ("chat", "memory", "embedding")

# 顶层「整份 config.json」常见兄弟段（models 之外再带任意一段即判 config）
_SIBLING_KEYS = {
    "persona", "character", "search", "tts", "voice", "network", "prompt",
    "preset", "game", "stickers", "proactive", "diary", "moments", "shop",
    "worldbook", "memory", "failover", "system",
}

# params 里按名剔除的密钥子键（防泄漏）
_SECRET_PARAM_KEYS = {"api_key", "apiKey", "key", "token"}

_PRIVATE_HOST_RE = re.compile(
    r"^(localhost|127\.\d{1,3}\.\d{1,3}\.\d{1,3}|::1|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})$"
)

# import_id → (时间戳, 完整 items[含 api_key 原文], shape)；纯内存，一次性
_STASH: dict[str, tuple[float, list[dict], str]] = {}


def _mask_key(key: str) -> str:
    """密钥掩码：无 key → 空串；≤8 位 → 全点；否则前 3 + … + 后 4。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "••••"
    return f"{key[:3]}…{key[-4:]}"


def _infer_provider(url: str) -> tuple[str, str | None]:
    """按 url 推断 provider；推不出回落 openai 并给一条 item 告警。"""
    u = (url or "").lower()
    if "deepseek" in u:
        return "deepseek", None
    if "anthropic" in u or "claude" in u:
        return "claude", None
    if "generativelanguage" in u or "googleapis" in u:
        return "gemini", None
    if "bigmodel" in u or "zhipu" in u:
        return "glm", None
    if ":11434" in u or "ollama" in u:
        return "ollama", None
    if "openai" in u or "/v1" in u:
        return "openai", None
    return "openai", "没认出是哪家，请导入后核对"


def _is_private_host(host: str) -> bool:
    if not host:
        return True  # 无主机名（本机/空）不发公网明文告警
    h = host.lower().rstrip(".")
    if _PRIVATE_HOST_RE.match(h):
        return True
    if h.endswith(".local") or h.endswith(".lan"):
        return True
    return False


def _clean_params(params):
    """params 仅保留 dict；剔除密钥子键；非 dict → None。"""
    if not isinstance(params, dict):
        return None
    out = {k: v for k, v in params.items() if k not in _SECRET_PARAM_KEYS}
    return out or None


def _str(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse_item(raw, emitted_index: int, slot, src_pos: int,
                top_warnings: list, item_warnings: list) -> dict | None:
    """解析单条模型卡片，返回**内部记录**（含 api_key 原文，仅用于暂存）。

    emitted_index：最终落进 items 的序号（item.index）；src_pos：来源容器里的
    位置（跳过告警「第 N 项」按它数）。
    """
    if not isinstance(raw, dict):
        item_warnings.append(f"第 {src_pos + 1} 项不是对象，已跳过")
        return None

    provider = _str(raw.get("provider")).lower()
    url = _str(raw.get("base_url")) or _str(raw.get("url"))
    model = _str(raw.get("model")) or _str(raw.get("model_name"))
    key_raw = raw.get("api_key") if isinstance(raw.get("api_key"), str) else raw.get("apiKey")
    key = key_raw.strip() if isinstance(key_raw, str) else ""
    params = _clean_params(raw.get("params") if "params" in raw else raw.get("options"))

    # 三者皆空 → 丢弃
    if not (model or key or url):
        item_warnings.append(f"第 {src_pos + 1} 项没有模型名/密钥/地址，已跳过")
        return None

    # URL 协议校验：有地址但非 http/https → 跳过
    if url:
        try:
            parts = urlsplit(url)
        except ValueError:
            parts = None
        if parts is None or parts.scheme not in ("http", "https"):
            item_warnings.append(f"第 {src_pos + 1} 项地址不是 http/https，已跳过")
            return None
        if parts.scheme == "http" and not _is_private_host(parts.hostname or ""):
            top_warnings.append(
                f"{parts.hostname or url} 走的是 http 明文，公网地址建议用 https")

    if not provider:
        provider, warn = _infer_provider(url)
        if warn:
            item_warnings.append(warn)

    return {
        "index": emitted_index,
        "slot": slot if slot in _SLOTS else None,
        "provider": provider,
        "model": model,
        "url": url,
        "api_key": key,
        "has_key": bool(key),
        "key_mask": _mask_key(key),
        "params": params,
        "warnings": list(item_warnings),
    }


def _to_preview(rec: dict) -> dict:
    """内部记录 → 预览条目：剔除 api_key 原文。"""
    return {k: v for k, v in rec.items() if k != "api_key"}


def _purge_expired(now: float) -> None:
    expired = [k for k, (ts, _, _) in _STASH.items() if now - ts > _STASH_TTL]
    for k in expired:
        _STASH.pop(k, None)


def _stash(shape: str, full_items: list[dict]) -> str:
    """暂存一份带 key 的解析结果，返回 import_id；只留最近 5 份、清过期。"""
    now = time.time()
    _purge_expired(now)
    import_id = uuid.uuid4().hex
    _STASH[import_id] = (now, full_items, shape)
    if len(_STASH) > _STASH_MAX:
        oldest = sorted(_STASH.items(), key=lambda kv: kv[1][0])[0][0]
        _STASH.pop(oldest, None)
    return import_id


def pop_stash(import_id: str):
    """一次性取出暂存：返回 (full_items, shape)；不存在/过期返回 None 并摘除。"""
    if not isinstance(import_id, str) or import_id not in _STASH:
        return None
    ts, items, shape = _STASH.pop(import_id)
    if time.time() - ts > _STASH_TTL:
        return None
    return items, shape


def parse_api_config(text: str) -> dict:
    """解析粘贴/上传的 API 配置文本 → 预览（只解析不落盘，key 只回掩码）。

    成功时把带 key 的完整 items 存进内存暂存并回 `import_id`；任何异常内部兜底
    为中文 error，不抛给 WS 层。
    """
    top_warnings: list[str] = []
    try:
        if not isinstance(text, str):
            text = ""
        if text.strip() == "":
            return {"ok": False, "error": "没有内容：请选择 .json 文件，或把 JSON 粘贴进来"}
        if len(text.encode("utf-8")) > MAX_BYTES:
            return {"ok": False, "error": "文件太大（超过 256 KB），请精简后再导入"}

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            if getattr(e, "lineno", None) and getattr(e, "colno", None):
                msg = e.msg or "JSON 格式不正确"
                return {"ok": False,
                        "error": f"JSON 格式不对：第 {e.lineno} 行第 {e.colno} 列附近…（{msg}）"}
            return {"ok": False, "error": "JSON 格式不对，请检查括号/引号/逗号"}
        except Exception:  # noqa: BLE001  其余解析异常（如编码/递归）兜底
            return {"ok": False, "error": "JSON 格式不对，请检查括号/引号/逗号"}

        full_items: list[dict] = []

        def _collect(card, slot, src_pos: int):
            warns: list[str] = []
            item = _parse_item(card, len(full_items), slot, src_pos, top_warnings, warns)
            if item is not None:
                full_items.append(item)
            elif not warns:
                warns.append(f"第 {src_pos + 1} 项没有模型名/密钥/地址，已跳过")
            if warns:
                top_warnings.extend(warns)

        shape = None

        # 形状识别（按 spec 顺序判）
        if isinstance(data, dict) and isinstance(data.get("models"), dict):
            models = data["models"]
            if any(k in _SLOTS for k in models):
                sibling = any(k != "models" for k in data)
                shape = "config" if sibling else "models"
                for pos, (slot, card) in enumerate(models.items()):
                    if slot in _SLOTS:
                        _collect(card, slot, pos)
        elif isinstance(data, dict) and any(k in _SLOTS for k in data):
            nested = all(v is None or isinstance(v, dict)
                         for k, v in data.items() if k in _SLOTS)
            if nested:
                shape = "nested"
                for pos, (slot, card) in enumerate(data.items()):
                    if slot in _SLOTS:
                        _collect(card, slot, pos)
        elif isinstance(data, dict) and any(k in data for k in
                                            ("provider", "api_key", "apiKey", "model", "base_url", "url")):
            shape = "single"
            _collect(data, None, 0)
        elif isinstance(data, list):
            shape = "array"
            for pos, card in enumerate(data):
                if pos >= 20:
                    top_warnings.append("只解析了前 20 项")
                    break
                if not isinstance(card, dict):
                    top_warnings.append(f"第 {pos + 1} 项不是对象，已跳过")
                    continue
                _collect(card, None, pos)
        else:
            return {"ok": False,
                    "error": "没认出这种结构：需要本应用的 config.json / models 段 / "
                             "单模型对象 / {chat,memory,embedding} / 模型数组"}

        import_id = _stash(shape, full_items)
        return {"ok": True, "import_id": import_id, "shape": shape,
                "items": [_to_preview(r) for r in full_items],
                "warnings": top_warnings}
    except Exception:  # noqa: BLE001  兜底：任何未预料异常都不抛给 WS 层
        return {"ok": False, "error": "解析失败：内容无法识别，请检查后重试"}
