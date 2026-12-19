"""明文提供方 —— **仅测试/开发专用**。

必须显式开关：只有环境变量 `AIGIRL_SECRET_PROVIDER=plain`（或 select_provider
显式 override="plain"）才允许选出本提供方；生产路径（Windows DPAPI / 安卓
Keystore）不可达。落盘前缀 `plain:`，每次使用打告警日志。
"""
import logging

from .base import SecretProvider

logger = logging.getLogger(__name__)


class PlainProvider(SecretProvider):
    name = "plain"
    prefix = "plain:"
    cipher = "plain"

    def available(self) -> bool:
        return True

    def protect(self, plaintext: bytes) -> bytes:
        logger.warning("plain provider：秘密值明文落盘（仅测试/开发，生产禁用）")
        return plaintext

    def unprotect(self, blob: bytes) -> bytes:
        return blob
