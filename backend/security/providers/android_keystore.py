"""Android Keystore 提供方（Chaquopy 桥接 Java KeyStore + AES-GCM）。

blob 格式（落盘 `keystore:<base64>`）：
- 密钥本体留在 Android Keystore（不导出），每次包装生成随机 IV；
- 算法 `AES/GCM/NoPadding`，blob = IV(12) || GCM 密文（含 16 字节 tag）；
- 按域区分别名：`ai-girl-config`（api_key）/ `ai-girl-dbkey`（db.key）。

不可用语义（硬约束）：桥不在（桌面/纯 CPython/Chaquopy 缺失）→
`SecretProviderUnavailable`，**绝不退化为明文落盘**。

JVM 桥接类：`com.aigirl.shell.KeystoreBridge`（安卓 Kotlin 侧，AES/GCM/NoPadding）。
Chaquopy 把应用 DEX 内的 Kotlin 对象按包路径暴露为可导入模块；桌面 CPython 无此模块，
导入失败即判桥不可用。
"""
from .base import SecretError, SecretProvider, SecretProviderUnavailable

KEY_ALIAS_CONFIG = "ai-girl-config"
KEY_ALIAS_DBKEY = "ai-girl-dbkey"

_PREFIX = "keystore:"
_IV_LEN = 12


def _bridge_class():
    """Chaquopy JVM 桥：返回 KeystoreBridge Kotlin 对象；桥不在返回 None。"""
    try:
        from com.aigirl.shell import KeystoreBridge  # type: ignore  # Chaquopy 桥接
        return KeystoreBridge
    except ImportError:
        return None


class AndroidKeystoreProvider(SecretProvider):
    name = "android_keystore"
    prefix = _PREFIX
    cipher = "keystore"

    def __init__(self, alias: str):
        self._alias = alias

    def available(self) -> bool:
        # Chaquopy 上 sys.platform 实测为 "linux"（CPython 不区分安卓），
        # 不能用 platform 判定；以 JVM 桥类是否可导入为准。桌面 CPython 导入失败 → False。
        return _bridge_class() is not None

    def _ensure_bridge(self) -> None:
        if not self.available():
            raise SecretProviderUnavailable(
                "Android Keystore 桥不可用（非 Chaquopy 环境或 java 模块缺失）；"
                "拒绝落盘明文密钥")

    def protect(self, plaintext: bytes) -> bytes:
        self._ensure_bridge()
        bridge = _bridge_class()
        try:
            blob = bridge.protect(self._alias, plaintext)
        except Exception as e:  # noqa: BLE001  # JVM 侧 GCM/Keystore 异常归一
            raise SecretError(f"Android Keystore 包装失败: {e}") from e
        return bytes(blob)

    def unprotect(self, blob: bytes) -> bytes:
        self._ensure_bridge()
        bridge = _bridge_class()
        try:
            raw = bridge.unprotect(self._alias, blob)
        except Exception as e:  # noqa: BLE001
            raise SecretError(f"Android Keystore 解包失败: {e}") from e
        return bytes(raw)
