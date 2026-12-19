"""秘密值提供方选择器（桌面 DPAPI / 安卓 Keystore / 测试 plain）。

选择规则：
1. 环境变量 `AIGIRL_SECRET_PROVIDER`（或显式 override）优先：
   `dpapi` / `android_keystore` / `plain`；**override 只给测试/联调用**。
2. 未覆盖时按平台路由：
   - `win32` → DPAPI（桌面行为一字不动）；
   - `android` → Android Keystore（桥不可用即抛 `SecretProviderUnavailable`）；
   - 其他平台 → 无默认提供方，抛 `SecretProviderUnavailable`（除非显式 plain）。

域（domain）：`config`（api_key）/ `db_key`（db.key）；两段 DPAPI 调用约定
（entropy/描述/flags）与 Keystore 别名按域分别绑定。
"""
import os
import sys

from .android_keystore import (KEY_ALIAS_CONFIG, KEY_ALIAS_DBKEY,
                                AndroidKeystoreProvider, _bridge_class)
from .base import SecretError, SecretProvider, SecretProviderUnavailable
from .dpapi import DPAPIProvider
from .plain import PlainProvider

__all__ = [
    "SecretProvider", "SecretProviderUnavailable", "SecretError",
    "select_provider", "DPAPIProvider", "AndroidKeystoreProvider", "PlainProvider",
]

_DPAPI_CONFIG = DPAPIProvider(entropy=None, description="ai-girl api_key", flags=0)
_DPAPI_DBKEY = DPAPIProvider(entropy=b"ai-girl/db-key/v1",
                              description="ai-girl db key",
                              flags=0x1)


def running_on_android() -> bool:
    """判定安卓运行时。

    Chaquopy 上 ``sys.platform`` 实测为 ``"linux"``（CPython 不区分安卓），不能用
    platform 判定；以 JVM Keystore 桥类可导入为准。桌面 CPython 导入失败 → False。
    """
    return _bridge_class() is not None


def select_provider(domain: str, override: str | None = None) -> SecretProvider:
    """按域 + 平台（+ 环境变量覆盖）选提供方。

    :param domain: `config` 或 `db_key`。
    :param override: 显式覆盖名；缺省读 `AIGIRL_SECRET_PROVIDER`。
    :raises ValueError: 未知 domain。
    :raises SecretProviderUnavailable: 当前平台无可用提供方且未显式 plain。
    """
    if domain not in ("config", "db_key"):
        raise ValueError(f"未知 provider 域: {domain!r}")

    override = (override or os.environ.get("AIGIRL_SECRET_PROVIDER", "") or "").strip().lower()
    if override == "plain":
        return PlainProvider()
    if override == "dpapi":
        return _DPAPI_CONFIG if domain == "config" else _DPAPI_DBKEY
    if override == "android_keystore":
        alias = KEY_ALIAS_CONFIG if domain == "config" else KEY_ALIAS_DBKEY
        return AndroidKeystoreProvider(alias)

    if sys.platform == "win32":
        return _DPAPI_CONFIG if domain == "config" else _DPAPI_DBKEY
    if sys.platform == "android" or running_on_android():
        alias = KEY_ALIAS_CONFIG if domain == "config" else KEY_ALIAS_DBKEY
        return AndroidKeystoreProvider(alias)

    raise SecretProviderUnavailable(
        f"当前平台 {sys.platform!r} 无默认密钥保护提供方；测试可用 "
        "AIGIRL_SECRET_PROVIDER=plain，生产必须接 DPAPI/Keystore，拒绝落盘明文")
