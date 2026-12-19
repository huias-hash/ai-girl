"""预设(Preset)系统：内置预设注册表 + 校验 + 三级参数合并。

对齐 P 详设：
- §1.1/§1.3 三套内置预设：深度角色扮演 / 日常聊天(默认) / 助手模式。
- §2.1.3 prompts[] 段：identifier 唯一、marker=程序填充段、enabled 开关。
- §2.3 参数合并：内置默认 < 预设 < config（用户设置面板）。
- §2.6.3 幂等：重复应用同一预设结果一致；内存永不改预设源。

内置预设为只读模板（BUILTIN_PRESETS 常量），用户的段开关存
config.preset.segment_overrides，激活预设存 config.preset.active_id。
"""
import copy
import re

IDENT_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")

# 段公共定义：五段固定骨架，各预设只差 tone 文本与参数。
# marker=True 的段由 PromptBuilder 程序填充；tone 为预设自带固定文本。
_SEGMENTS = [
    {"id": "system", "name": "系统框架", "desc": "人设自述 + 基本对话规则 + 工具清单（程序拼装，不可关闭）", "marker": True, "locked": True},
    {"id": "tone", "name": "语气风格", "desc": "预设自带的说话方式与氛围", "marker": False, "locked": False},
    {"id": "time_context", "name": "当前时间", "desc": "由程序计算的实时时间", "marker": True, "locked": False},
    {"id": "char_desc", "name": "角色卡", "desc": "她的名字、性格、背景（设置-角色；已并入系统规则开头）", "marker": True, "locked": False},
    {"id": "memory", "name": "记忆回忆", "desc": "她记得的关于你的事", "marker": True, "locked": False},
    {"id": "thoughts", "name": "内心想法", "desc": "历史消息附带她当时没说出口的内心（潜台词）", "marker": False, "locked": False},
]


def _preset(pid, name, description, tone, params):
    return {
        "id": pid,
        "name": name,
        "description": description,
        "params": params,
        "segments": [dict(s, content=tone if s["id"] == "tone" else None) for s in _SEGMENTS],
    }


BUILTIN_PRESETS = [
    _preset(
        "deep_roleplay", "深度角色扮演",
        "沉浸感优先：她有完整的情绪和内心戏，回复细腻、有画面感。",
        "你就是她本人，情绪和细节都可以放开写，"
        "语气亲昵自然，想主动聊就主动聊；读着像真实聊天就好，舞台腔会出戏。",
        {"temperature": 1.0, "top_p": 0.95, "max_tokens": 1024},
    ),
    _preset(
        "daily_chat", "日常聊天",
        "像微信聊天一样自然，轻松日常，情绪反应先行。",
        "像微信聊天那样回复：短句、口语、可以拆成几行发，语气词和省略号随便用。"
        "情绪反应永远先于讲道理——被逗会笑场、被撩会炸毛、被冒犯会跳脚，"
        "反应完了再说不说道理随她；玩笑开到底，书面腔和总结陈词出戏，"
        "聊到哪儿是哪儿，收尾自在点，不必每次都安排点什么。",
        {"temperature": 0.9, "top_p": 0.9, "max_tokens": 1024},
    ),
    _preset(
        "assistant", "助手模式",
        "认真可靠：回答清晰准确，需要时列要点，仍保留她的性格底色。",
        "先把话说清楚说准，再按需补充，内容多就分点。语气还是她本人，"
        "情绪收着点，别让表达盖过事情本身。",
        {"temperature": 0.5, "top_p": 0.9, "max_tokens": 1024},
    ),
]

_PRESET_INDEX = {p["id"]: p for p in BUILTIN_PRESETS}

# max_tokens 三档（2026-12-12 线上 400 故障）：用户把 max_tokens 填 999999 当"不限"，
# commandcode 的 minimax/minimax-m4 直接 400 invalid_request_error（同请求 4096/8192 全 200），
# 与网络、密钥、上下文长度无关——是**参数**被服务方拒。
#   MIN..MAX 正常区间；> MAX 视为误填 → 落到 SAFE（不是静默钳到上限：上限本身就是可疑值）
MAX_TOKENS_MIN = 256
MAX_TOKENS_MAX = 32768
MAX_TOKENS_SAFE = 8192

# 预设参数合法范围（对齐 §2.1.2 字段表）
# frequency/presence_penalty（2026-09-28 夜间批）：API 侧治复读的唯一手段
# （DRY/XTC 只有本地 llama.cpp 系后端有），白名单纳入后 resolve_params 自动
# 合并与钳制；请求体实际发送仍走 models.chat.params 整体透传（**self.params）。
PARAM_RANGES = {
    "temperature": (0.0, 2.0),
    "top_p": (0.0, 1.0),
    "max_tokens": (MAX_TOKENS_MIN, MAX_TOKENS_MAX),
    "frequency_penalty": (0.0, 2.0),
    "presence_penalty": (0.0, 2.0),
}


def sanitize_params(params, label: str = "模型 ") -> tuple[dict, list[str]]:
    """把用户填的生成参数按范围归一，返回 (归一后的 dict, 人话告警列表)。

    语义（2026-12-12 定案，防 400 复发）：
    - max_tokens 留空 / 0 / null = **自动**：摘掉该键，不下发，让服务方用它自己的默认；
    - MAX_TOKENS_MIN..MAX_TOKENS_MAX 合法；
    - > MAX_TOKENS_MAX 视为误填（"999999 当不限"），落到 MAX_TOKENS_SAFE 并告警；
    - 0 < 值 < MIN 抬到 MIN 并告警；
    - temperature / top_p / frequency_penalty / presence_penalty 超范围钳制并告警。
    非本表键（各家私有参数）原样保留——不认识的参数不擅自删。
    """
    if not isinstance(params, dict):
        return {}, []
    out = dict(params)
    warns: list[str] = []

    if "max_tokens" in out:
        raw = out["max_tokens"]
        if raw is None or raw == "" or raw is False:
            out.pop("max_tokens", None)          # 自动：不下发
        else:
            try:
                v = int(float(raw))
            except (TypeError, ValueError):
                out.pop("max_tokens", None)
                warns.append(f"{label}最大输出填的不是数字（{raw!r}），已改为自动")
            else:
                if v <= 0:
                    out.pop("max_tokens", None)   # 0/负数 同"自动"
                elif v > MAX_TOKENS_MAX:
                    out["max_tokens"] = MAX_TOKENS_SAFE
                    warns.append(
                        f"最大输出 {v} 超出模型上限，已按 {MAX_TOKENS_SAFE} 保存"
                        f"（{MAX_TOKENS_MIN}~{MAX_TOKENS_MAX} 之间才稳；留空=自动）")
                elif v < MAX_TOKENS_MIN:
                    out["max_tokens"] = MAX_TOKENS_MIN
                    warns.append(f"最大输出 {v} 太小，已按 {MAX_TOKENS_MIN} 保存")

    for key, (lo, hi) in PARAM_RANGES.items():
        if key == "max_tokens" or key not in out:
            continue
        raw = out[key]
        if raw is None or raw == "":
            out.pop(key, None)
            continue
        try:
            v = float(raw)
        except (TypeError, ValueError):
            out.pop(key, None)
            warns.append(f"{label}{key} 填的不是数字（{raw!r}），已清除")
            continue
        if v < lo or v > hi:
            fixed = min(hi, max(lo, v))
            out[key] = fixed
            warns.append(f"{label}{key}={v:g} 超出范围 {lo:g}~{hi:g}，已按 {fixed:g} 保存")
    return out, warns

# 错误码（对齐 §2.7.1，MVP 内置预设恒合法，接口留给导入扩展）
E_PRESET_NOT_FOUND = "E-P-101"
E_PRESET_INVALID = "E-P-104"


def validate(preset: dict) -> list[str]:
    """结构校验，返回错误码列表；空列表 = 通过（§2.1.5）。"""
    errs = []
    if not IDENT_RE.match(preset.get("id", "")):
        errs.append(E_PRESET_NOT_FOUND)
    for key, (lo, hi) in PARAM_RANGES.items():
        v = preset.get("params", {}).get(key)
        if v is not None and not (lo <= v <= hi):
            errs.append(E_PRESET_INVALID)
    ids = [s["id"] for s in preset.get("segments", [])]
    if len(ids) != len(set(ids)):
        errs.append(E_PRESET_INVALID)
    return errs


def get(pid: str):
    """返回内置预设的深拷贝（外部改动永不污染模板，§0 约束 3）。"""
    return copy.deepcopy(_PRESET_INDEX.get(pid))


def all_brief() -> list[dict]:
    """列表项：id / 名称 / 一句话描述 / 推荐参数（§1.3 列表展示）。"""
    return [{"id": p["id"], "name": p["name"], "description": p["description"],
             "params": dict(p["params"])} for p in BUILTIN_PRESETS]


def active_id(config) -> str:
    saved = config.get("preset.active_id")
    return saved if saved in _PRESET_INDEX else "daily_chat"


def active(config) -> dict:
    return get(active_id(config))


def set_active(config, pid: str) -> bool:
    """切换激活预设（幂等）；校验失败返回 False 不落盘（§1.5）。"""
    if pid not in _PRESET_INDEX or validate(_PRESET_INDEX[pid]):
        return False
    config.update({"preset": {"active_id": pid}})
    return True


def resolve_segments(config) -> list[dict]:
    """当前生效段 = 激活预设段 + 用户开关覆盖（§1.4 改动写覆盖层）。"""
    preset = active(config)
    overrides = config.get("preset.segment_overrides", {}) or {}
    segs = copy.deepcopy(preset["segments"])
    for s in segs:
        s["enabled"] = True if s.get("locked") else bool(overrides.get(s["id"], True))
    return segs


def resolve_params(config) -> dict:
    """参数合并：内置默认 < 预设 < config（§2.3），含范围钳制。"""
    preset = active(config)
    merged = dict(preset["params"])
    chat_params = (config.get("models.chat.params", {}) or {})
    for key in PARAM_RANGES:
        if key in chat_params and chat_params[key] is not None:
            merged[key] = chat_params[key]
    for key, (lo, hi) in PARAM_RANGES.items():
        if key in merged:
            if key == "max_tokens":
                merged[key] = int(min(hi, max(lo, merged[key])))
            else:
                merged[key] = min(hi, max(lo, float(merged[key])))
    return merged
