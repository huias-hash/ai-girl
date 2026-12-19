"""跨槽密钥解析（契约 §2b / §5）：手填 > 同 host 模型槽 > 环境变量 > 未配置。

两套同源规则，供 DeepSeek 搜索源与在线 TTS 复用：

1. 提供方配置段里的 ``api_key`` 非空 → 手填，直接用；
2. ``key_slot=auto``（默认）→ 扫 ``models.<slot>``，**仅当该槽 ``url`` 的 host 落在
   ``slot_hosts`` 白名单内**才复用其 ``api_key``，并记 ``key_from="models.<slot>"``；
3. 再兜环境变量 ``env_name``；
4. 都没有 → 返回空串 + ``key_from="未配置"``，调用方自报不可用、链自动跳下一源。

``config`` 既可是 :class:`config.Config`（有 ``.data``），也可是普通 dict。
"""
import logging
import os
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# 参与自动复用的模型槽（契约 §2b：chat/memory/embedding/vision/image）
DEFAULT_SLOT_NAMES = ("chat", "memory", "embedding", "vision", "image")

# 各提供方允许复用的 host 白名单（host 小写，不含端口）
DEEPSEEK_HOSTS = {"api.deepseek.com"}
SILICONFLOW_HOSTS = {"api.siliconflow.cn"}


def _data(config) -> dict:
    if config is None:
        return {}
    if hasattr(config, "data") and isinstance(config.data, dict):
        return config.data
    return config if isinstance(config, dict) else {}


def _host_of(url) -> str:
    try:
        return (urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def resolve_key(config, provider_conf: dict, *, slot_hosts: set[str],
                env_name: str = "", slot_names=DEFAULT_SLOT_NAMES):
    """返回 ``(key, key_from)``；``key_from ∈ 手填 / models.<slot> / 环境变量 / 未配置``。"""
    conf = provider_conf or {}
    direct = str(conf.get("api_key") or "").strip()
    if direct:
        return direct, "手填"

    slot = str(conf.get("key_slot") or "auto").strip().lower()
    models = (_data(config).get("models") or {}) if isinstance(_data(config), dict) else {}
    if slot in ("auto", ""):
        for name in slot_names:
            slot_conf = models.get(name)
            if not isinstance(slot_conf, dict):
                continue
            if _host_of(slot_conf.get("url")) in slot_hosts:
                key = str(slot_conf.get("api_key") or "").strip()
                if key:
                    return key, f"models.{name}"

    env = os.environ.get(env_name, "").strip() if env_name else ""
    if env:
        return env, "环境变量"
    return "", "未配置"


def describe_key_from(key_from: str) -> str:
    """面板人话口径（契约 §2b）：手填 / models.<slot> / 环境变量 / 未配置。"""
    return key_from or "未配置"
