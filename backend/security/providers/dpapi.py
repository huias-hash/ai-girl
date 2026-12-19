"""Windows DPAPI 提供方（桌面唯一实现；行为与 2026-10-18 旧版一字不动）。

两段既有调用约定分别保留，互不污染：
- **config.api_key**：entropy=None，描述 `"ai-girl api_key"`，flags=0；
- **db.key**：entropy=`b"ai-girl/db-key/v1"`，描述 `"ai-girl db key"`，flags=0x1
  （`CRYPTPROTECT_UI_FORBIDDEN`，不弹 UI）。

每个实例独立持有 crypt32 句柄与 argtypes（旧 `db_crypto.py` 注释记录的踩坑：
在共享的 `windll.crypt32` 上设 argtypes 会污染另一侧的 `_BLOB`，导致另一侧
DPAPI 报 "expected LP__Blob instance"）。
"""
import ctypes
import sys
from ctypes import wintypes

from .base import SecretError, SecretProvider, SecretProviderUnavailable

_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(data: bytes):
    """返回 (blob, buffer)；buffer 必须活到 API 调用结束。"""
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


class DPAPIProvider(SecretProvider):
    """DPAPI 提供方；entropy/description/flags 由工厂按既有调用约定注入。"""

    name = "dpapi"
    prefix = "dpapi:"
    cipher = "dpapi"

    def __init__(self, *, entropy: bytes | None, description: str, flags: int):
        self._entropy = entropy
        self._description = description
        self._flags = flags
        self._crypt32 = None

    def available(self) -> bool:
        return sys.platform == "win32"

    def _dll(self):
        if not self.available():
            raise SecretProviderUnavailable("DPAPI 仅 Windows 可用")
        if self._crypt32 is None:
            dll = ctypes.WinDLL("crypt32", use_last_error=True)
            dll.CryptProtectData.argtypes = [
                ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
                ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
            dll.CryptProtectData.restype = wintypes.BOOL
            dll.CryptUnprotectData.argtypes = [
                ctypes.POINTER(_Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_Blob),
                ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
            dll.CryptUnprotectData.restype = wintypes.BOOL
            self._crypt32 = dll
        return self._crypt32

    def protect(self, plaintext: bytes) -> bytes:
        crypt32 = self._dll()
        kernel32 = ctypes.windll.kernel32
        din, _buf_in = _make_blob(plaintext)
        if self._entropy is not None:
            entropy, _buf_entropy = _make_blob(self._entropy)
            entropy_arg = ctypes.byref(entropy)
        else:
            entropy_arg = None
        dout = _Blob()
        ok = crypt32.CryptProtectData(
            ctypes.byref(din), self._description, entropy_arg,
            None, None, self._flags, ctypes.byref(dout))
        if not ok:
            raise SecretError("CryptProtectData failed")
        try:
            return ctypes.string_at(dout.pbData, dout.cbData)
        finally:
            kernel32.LocalFree(dout.pbData)

    def unprotect(self, blob: bytes) -> bytes:
        crypt32 = self._dll()
        kernel32 = ctypes.windll.kernel32
        din, _buf_in = _make_blob(blob)
        if self._entropy is not None:
            entropy, _buf_entropy = _make_blob(self._entropy)
            entropy_arg = ctypes.byref(entropy)
        else:
            entropy_arg = None
        dout = _Blob()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(din), None, entropy_arg,
            None, None, self._flags, ctypes.byref(dout))
        if not ok:
            raise SecretError("CryptUnprotectData failed")
        try:
            return ctypes.string_at(dout.pbData, dout.cbData)
        finally:
            kernel32.LocalFree(dout.pbData)
