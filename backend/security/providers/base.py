"""秘密值加密提供方抽象（安卓 P2 抽层，2026-12-09）。

背景：桌面 Windows 走 DPAPI（当前用户作用域）；安卓没有 crypt32，经 Chaquopy 桥接
Java Keystore（AES-GCM）。两处既有调用（`config.py` 的 api_key、`db_crypto.py` 的
db.key）统一走本抽象，**桌面 DPAPI 行为/前缀/异常/调用参数/失败降级路径一字不动**。

不可用语义（硬约束）：
- 提供方在当前平台不可用（非 Chaquopy 环境、java 桥缺失等）→ 抛
  `SecretProviderUnavailable`；**绝不允许静默退化为明文落盘**。
- 包装/解包过程中的密码学失败 → 抛 `SecretError`，由调用方映射到各自既有异常。
"""
from abc import ABC, abstractmethod


class SecretProviderUnavailable(RuntimeError):
    """当前平台没有可用的秘密提供方。

    调用方必须把本异常上抛到用户可读的恢复路径；禁止捕获后改存明文。
    """


class SecretError(RuntimeError):
    """提供方包装/解包失败（DPAPI 返回失败、Keystore 桥异常等）。"""


class SecretProvider(ABC):
    """秘密值提供方接口。

    - `name`：选择器标识（dpapi / android_keystore / plain）。
    - `prefix`：落盘密文前缀（历史格式：`dpapi:` / `plain:` / `keystore:`）。
    - `cipher`：落盘文档里的 cipher 名（db.key 的 cipher 字段）。
    """

    name: str = ""
    prefix: str = ""
    cipher: str = ""

    @abstractmethod
    def available(self) -> bool:
        """本提供方在当前运行环境是否可操作。"""

    @abstractmethod
    def protect(self, plaintext: bytes) -> bytes:
        """明文 → 包装后的原始 blob（不含前缀）。失败抛 SecretError/Unavailable。"""

    @abstractmethod
    def unprotect(self, blob: bytes) -> bytes:
        """包装 blob → 明文。失败抛 SecretError/Unavailable。"""
