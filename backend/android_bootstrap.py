"""安卓机内后端引导（P2 上机，仅 Chaquopy/安卓环境由 Kotlin 侧调用）。

桌面 CPython 不触发本模块。职责：

- 注入机内环境：私有 DATA_DIR、端口、一次性令牌、联网搜索裁剪、DB 加密开关；
- 尝试导入并启动完整后端（`main` → FastAPI/uvicorn 常驻线程）；
- 若 FastAPI 栈因缺原生 wheel（pydantic-core / sqlcipher3）不可用，退化为
  stdlib `http.server` 健康桩，证明机内 Python 进程与回环链路可用；不抛异常拖崩 App。

阻塞项解除后（pydantic-core / sqlcipher3 Android 轮子落地），完整后端会在 `try`
内直接起来，无需改本文件结构。
"""
import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

logger = logging.getLogger("android_bootstrap")

DEFAULT_PORT = 8765

# 机内本地同步配对码：与 PC 端工具 `tools/_config_sync_common.py` 的默认配对码一致。
# 仅本机回环/局域网单端配对，不用于对外鉴权；改码需两端同步改。
DEVICE_SYNC_KEY = "aigirl-offline-pair"

# 令牌落盘文件名（App 私有目录内，PC 端推送经 `adb shell run-as` 读取）。
DEVICE_TOKEN_FILE = ".device_token"

# 幂等闸：Kotlin 侧可能因 onCreate/重试/配置变更多次调用 `start()`，重复绑定
# 同一回环端口会抛 `OSError: [Errno 98] Address already in use`（日志里表现为
# 一次 EADDRINUSE 噪声，服务本身仍正常）。首次启动结果缓存，后续调用直接返回。
_START_LOCK = threading.Lock()
_STARTED: dict | None = None


def _setup_env(data_dir: str, token: str, port: int) -> None:
    os.environ.setdefault("DATA_DIR", data_dir)
    os.environ["AIGIRL_PORT"] = str(port)
    if token:
        os.environ["AIGIRL_TOKEN"] = token
    # 联网搜索能力裁剪（契约 §2）：只裁安卓编不过的重依赖（ddgs/ddgs_news，依赖 Rust
    # primp 原生库）；纯 HTTPS/HTML 源（deepseek/searxng/ddg_html/bing_html/baidu_html）
    # 保留可用，不再整链禁搜。
    os.environ.setdefault("AIGIRL_SEARCH_CUT", "1")
    os.environ.setdefault("AIGIRL_PLATFORM", "android")
    # 机内暂无 sqlcipher3 Android wheel：DB 走 stdlib sqlite3（私有目录隔离的本地库）。
    # 解除 sqlcipher3 阻塞后删除本行，恢复整库加密默认。
    os.environ.setdefault("AIGIRL_DB_ENCRYPT", "0")
    # 同步配对码注入（未配置时机内 /sync/* 回 503）。
    os.environ.setdefault("AIGIRL_SYNC_KEY", DEVICE_SYNC_KEY)


def _persist_token_file(data_dir: str, token: str) -> None:
    """令牌落一份到私有目录，便于 PC 端经 `adb shell run-as` 读取鉴权。

    文件在 App 私有目录内，不落明文到仓库；token 为空时写空文件（机内后端不挂令牌闸）。
    """
    try:
        with open(os.path.join(data_dir, DEVICE_TOKEN_FILE), "w", encoding="utf-8") as f:
            f.write(token or "")
    except OSError:
        pass


class _HealthHandler(BaseHTTPRequestHandler):
    """健康桩：仅回 200 JSON；不实现聊天/游戏业务。"""

    def do_GET(self):  # noqa: N802
        body = json.dumps({
            "status": "ok",
            "mode": "stub",
            "platform": sys.platform,
            "port": int(os.environ.get("AIGIRL_PORT", str(DEFAULT_PORT))),
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401 - 静默访问日志
        pass


def _run_stub(port: int) -> None:
    srv = HTTPServer(("127.0.0.1", port), _HealthHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    logger.info("机内健康桩已起：127.0.0.1:%d (stub)", port)


def _keystore_selftest() -> None:
    """Python→JVM 桥回环自检：Keystore 包装/解包一轮，结果直写 stderr（[p2] 标记）。"""
    import sys
    try:
        from security.providers.android_keystore import AndroidKeystoreProvider
        provider = AndroidKeystoreProvider("ai-girl-config")
        sys.stderr.write(f"[p2] keystore available={provider.available()}\n")
        if not provider.available():
            return
        secret = b"aigirl-p2-keystore-selftest"
        blob = provider.protect(secret)
        back = provider.unprotect(blob)
        sys.stderr.write(f"[p2] keystore roundtrip ok={back == secret} blob={len(blob)}B\n")
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"[p2] keystore selftest error: {e!r}\n")


def start(data_dir: str, token: str, port: int = DEFAULT_PORT) -> dict:
    """机内后端入口（Kotlin 侧经 `callAttr("start", ...)` 调用）。幂等：重复调用返回首启结果。"""
    global _STARTED
    with _START_LOCK:
        if _STARTED is not None:
            logger.info("机内后端已启动（mode=%s port=%s），忽略重复调用", _STARTED.get("mode"), _STARTED.get("port"))
            return dict(_STARTED)
    _setup_env(data_dir, token, port)
    os.makedirs(data_dir, exist_ok=True)
    _persist_token_file(data_dir, token)
    _keystore_selftest()

    result: dict
    try:
        import main  # noqa: F401  # FastAPI 装配在导入期完成
        import uvicorn

        def _serve():
            uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")

        threading.Thread(target=_serve, daemon=True).start()
        logger.info("机内完整后端已起：127.0.0.1:%d", port)
        result = {"mode": "full", "port": port}
    except Exception as e:  # noqa: BLE001 - 退化桩，不许拖崩 App
        logger.warning("完整后端启动失败，退化健康桩：%r", e)
        _run_stub(port)
        result = {"mode": "stub", "port": port}

    with _START_LOCK:
        _STARTED = dict(result)
    return dict(result)
