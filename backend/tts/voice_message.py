"""语音消息工作流：音色/情绪目录读取、参数校验、本轮待发暂存（契约 W-B/W-D）。

主链只经 TTSManager 后台合成；本模块零 LLM、零网络、零合成，只做：
- 读 `data/voices/index.json`（缺失/损坏回退内建条目，不抛异常、不列全量素材）；
- 校验 voice / emotion / intensity / speed（白名单 + 枚举 + 数值钳制 + 文本清洗/切分）；
- 登记「本轮待发语音」spec，主链落库后取出交给后台合成链（W-C）。

错误码：`unknown_voice / unknown_emotion / bad_number / empty_text /
rate_limited / disabled / too_long`。失败回包自带 `voice_options` 同款有效值，下一轮自纠。
"""
import json
import logging
import os

from tts.textclean import plain_text_for_tts

logger = logging.getLogger(__name__)

# 内建回退条目：索引缺失/读坏时用这一条；第一期只列 voice_03。
# `voice_03_long.wav` 试听分支预留（二期），不进可选列表。
_FALLBACK_VOICES = [
    {
        "id": "voice_03",
        "label": "可栗",
        "path": "C:/Users/user/IndexTTS2.5/examples/voice_03.wav",
        "source": "内置",
        "duration_s": 2.11,
    },
]

_FALLBACK_EMOTIONS = [
    {"id": "gentle_calm", "label": "温柔平静",
     "vector": [0, 0, 0, 0, 0, 0, 0, 0.6]},
    {"id": "cheerful", "label": "轻快",
     "vector": [0.5, 0, 0, 0, 0, 0, 0, 0.3]},
    {"id": "down", "label": "低落",
     "vector": [0, 0, 0.4, 0, 0, 0.3, 0, 0.3]},
    {"id": "surprised", "label": "惊讶",
     "vector": [0, 0, 0, 0, 0, 0, 0.5, 0.4]},
    {"id": "angry", "label": "生气",
     "vector": [0.1, 0.4, 0, 0, 0.1, 0, 0, 0.4]},
]

DEFAULT_VOICE = "voice_03"
DEFAULT_EMOTION = "gentle_calm"
DEFAULT_INTENSITY = 0.6
DEFAULT_SPEED = 1.0

# 情绪向量总和上限（引擎 CLI 口径；Python 推理路径不校验，客户端自己钳制）
_VECTOR_SUM_CAP = 0.8

# 本轮待发语音（单槽：一回合一条）。工具环登记，落库后由主链取出交后台合成。
_pending: dict | None = None


def reset() -> None:
    """新回合开始清空暂存（chat_pipeline.begin_turn 接线；测试可直调）。"""
    global _pending
    _pending = None


def stage(spec: dict) -> None:
    """登记本轮待发语音 spec（不合成、不 await）。"""
    global _pending
    _pending = spec


def take_spec(ai_id: int) -> dict | None:
    """主链落库后取出待发 spec 并清空槽位；无登记返回 None。"""
    global _pending
    spec = _pending
    _pending = None
    return spec


# ---------------------------------------------------------------------------
# 目录读取
# ---------------------------------------------------------------------------
def _resolve_data_dir(data_dir: str | None) -> str:
    if data_dir:
        return data_dir
    env = os.environ.get("DATA_DIR")
    if env:
        return env
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(backend, "data")


def list_voices(data_dir: str | None = None) -> list[dict]:
    """读音色索引；缺失/损坏/空列表 → 内建回退条目（不抛异常）。"""
    path = os.path.join(_resolve_data_dir(data_dir), "voices", "index.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        voices = data.get("voices") or []
        if voices:
            return voices
    except Exception as e:  # noqa: BLE001
        logger.debug("音色索引读取失败，回退内建条目: %s", e)
    return [dict(v) for v in _FALLBACK_VOICES]


def _emotions(config) -> list[dict]:
    raw = config.get("tts.voice_message.emotions", []) if config is not None else []
    return raw or list(_FALLBACK_EMOTIONS)


def _ranges(config) -> tuple[list[float], list[float], int]:
    intensity = config.get("tts.voice_message.intensity_range", [0.2, 1.0]) \
        if config is not None else [0.2, 1.0]
    speed = config.get("tts.voice_message.speed_range", [0.7, 1.3]) \
        if config is not None else [0.7, 1.3]
    max_chars = int(config.get("tts.voice_message.max_chars", 240) or 240) \
        if config is not None else 240
    return list(intensity), list(speed), max_chars


def voice_options(config=None, data_dir: str | None = None) -> dict:
    """工具一 `voice_options` 的固定结构清单（模型侧不发 8 维向量）。"""
    voices = list_voices(data_dir)
    emotions = _emotions(config)
    intensity_range, speed_range, max_chars = _ranges(config)
    return {
        "voices": [
            {"id": v.get("id"), "label": v.get("label", ""),
             "duration_s": v.get("duration_s")}
            for v in voices
        ],
        "emotions": [{"id": e["id"], "label": e["label"]} for e in emotions],
        "intensity_range": intensity_range,
        "speed_range": speed_range,
        "max_chars": max_chars,
        "delivery": "语音消息，用户点击才播放，不自动出声",
    }


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def _find_emotion(emotions: list[dict], key: str) -> dict | None:
    key = str(key or "").strip()
    for e in emotions:
        if e["id"] == key or e["label"] == key:
            return e
    return None


def _clamp_num(value, lo: float, hi: float, warnings: list[str], field: str):
    """返回 (ok, clamped)；bool 视为非法类型（True/False 不是数字）。"""
    if isinstance(value, bool):
        return False, None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False, None
    if v < lo:
        warnings.append(f"{field}={value} 低于下限，已钳到 {lo}")
        v = lo
    elif v > hi:
        warnings.append(f"{field}={value} 高于上限，已钳到 {hi}")
        v = hi
    return True, v


def _scaled_vector(emotion: dict, intensity: float) -> list[float]:
    """情绪向量 × 强度；总和超 0.8 按比例缩到上限（引擎 CLI 口径）。"""
    base = [float(x) for x in (emotion.get("vector") or [0] * 8)]
    vec = [round(x * intensity, 4) for x in base]
    total = sum(vec)
    if total > _VECTOR_SUM_CAP and total > 0:
        vec = [round(x * _VECTOR_SUM_CAP / total, 4) for x in vec]
    return vec


def _error(code: str, message: str, config=None, data_dir=None) -> dict:
    return {"ok": False, "error": code, "message": message,
            "voice_options": voice_options(config, data_dir)}


def validate(args: dict, *, config=None, data_dir: str | None = None,
             full_text: str | None = None, allow_voice=None) -> dict:
    """校验工具/标记两路入参；成功返回 `{ok, spec, warnings}`，失败返回错误包。

    - `allow_voice`：频率闸回调（manager.allow_her_voice）；不传则跳过频率闸。
    - `full_text`：本条回复全文；args.text 省略时由主链回填（此处可为 None）。
    """
    args = args or {}
    warnings: list[str] = []

    # 闸：语音消息总闸关 → disabled
    if config is not None \
            and not bool(config.get("tts.voice_message_enabled", True)):
        return _error("disabled", "语音消息功能未开启", config, data_dir)

    # 频率闸：超限不排队（不占额度以外的资源；回调内部只在放行时记时间戳）
    if allow_voice is not None and not allow_voice():
        return _error("rate_limited", "发言间隔/次数受限，这条按文字发",
                      config, data_dir)

    voices = list_voices(data_dir)
    voice_ids = [v["id"] for v in voices]
    voice = str(args.get("voice") or DEFAULT_VOICE).strip()
    if voice not in voice_ids:
        return _error("unknown_voice",
                      f"未知音色 {voice or '(空)'}，可选：{', '.join(voice_ids)}",
                      config, data_dir)

    emotions = _emotions(config)
    emotion_key = str(args.get("emotion") or DEFAULT_EMOTION).strip()
    emotion = _find_emotion(emotions, emotion_key)
    if emotion is None:
        return _error("unknown_emotion",
                       f"未知情绪 {emotion_key or '(空)'}，可选："
                       f"{', '.join(e['id'] for e in emotions)}",
                       config, data_dir)

    intensity_range, speed_range, max_chars = _ranges(config)
    ok, intensity = _clamp_num(args.get("intensity", DEFAULT_INTENSITY),
                              intensity_range[0], intensity_range[1],
                              warnings, "intensity")
    if not ok:
        return _error("bad_number", "intensity 必须是数字", config, data_dir)
    ok, speed = _clamp_num(args.get("speed", DEFAULT_SPEED),
                            speed_range[0], speed_range[1], warnings, "speed")
    if not ok:
        return _error("bad_number", "speed 必须是数字", config, data_dir)

    # 情绪来源：第一期只实现 rule；配置写 delegate 静默回落 rule（二期，不报错）。
    emotion_source = (config.get("tts.voice_message.emotion_source", "rule")
                      if config is not None else "rule")
    if emotion_source == "delegate":
        logger.debug("emotion_source=delegate 未实现，回落 rule")

    # 文本：args.text 优先；省略 → None，由主链回填回复全文
    raw_text = args.get("text")
    if raw_text is None or str(raw_text).strip() == "":
        text = None if full_text is None else plain_text_for_tts(full_text)
    else:
        text = plain_text_for_tts(str(raw_text))

    if text is not None:
        if not text:
            return _error("empty_text", "剥除表情/标记/链接后没有可读内容",
                          config, data_dir)
        # W-F：取消应用层切段；≤ max_chars 全文交引擎（分段由 IndexTTS 内部完成），
        # 超限回 too_long，不拼接、不发第一段。
        if len(text) > max_chars:
            return _error("too_long",
                          f"文本超 {max_chars} 字，这条就不做成语音了",
                          config, data_dir)

    spec = {
        "voice": voice,
        "emotion": emotion["id"],
        "emotion_vector": _scaled_vector(emotion, intensity),
        "intensity": intensity,
        "speed": speed,
        "text": text,
    }
    return {"ok": True, "spec": spec, "warnings": warnings}
