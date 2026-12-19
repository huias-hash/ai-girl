"""配对密钥校验（P3）。

独立于 ``AIGIRL_TOKEN`` 一次性令牌：同步端点用长期配对码（环境变量
``AIGIRL_SYNC_KEY``），常量时间比较防时序侧信道。纯函数，便于单测，不装配后端。
"""
import hmac
import os


def configured_key() -> str:
    return os.environ.get("AIGIRL_SYNC_KEY", "").strip()


def verify(expected: str, provided: str) -> tuple[bool, int, str]:
    """返回 (ok, http_status, message)。"""
    if not expected:
        return False, 503, "本机同步配对未配置"
    if not provided:
        return False, 401, "缺少同步配对密钥"
    if not hmac.compare_digest(expected, provided):
        return False, 403, "同步配对密钥无效"
    return True, 200, "ok"
