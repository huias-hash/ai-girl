"""配置/数据跨端推送共享助手（P3 配置与数据回归，2026-12-09）。

被 ``phone_settings_push.py`` / ``phone_sync_push.py`` 复用：
- 后端 sys.path 引导、隔离 DATA_DIR 装配；
- 以只读 Reader 打开快照库，导出可移植包（不碰真实 DATA_DIR）；
- WS 客户端：get_settings / save_settings 信封对齐后端 ``app/ws.py``；
- 同步客户端复用 ``sync.client.SyncClient``（manifest/pull/push + x-sync-key）。

纪律：本模块不主动发起任何 LLM/联网请求；密钥明文只在内存与经 WS 上行，
落盘由对端 provider 加密（桌面 DPAPI / 安卓 Keystore）。
"""
import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BACKEND_DIR = ROOT / "backend"
SNAPSHOT_DIR = ROOT / ".trash" / "pc_snapshot"
PORTABLE_JSON = SNAPSHOT_DIR / "portable.json"
SNAPSHOT_AUDIO_DIR = SNAPSHOT_DIR / "audio"

# 与 backend/android_bootstrap.py 的 DEVICE_SYNC_KEY 保持一致（本地单端配对码）。
DEFAULT_SYNC_KEY = "aigirl-offline-pair"

# 机内 App 私有目录（filesDir），音频相对路径 /audio/<file>.wav 落在其下。
DEVICE_PACKAGE = "com.aigirl.shell"
DEVICE_DATA_DIR = f"/data/data/{DEVICE_PACKAGE}/files"
DEVICE_TOKEN_FILE = ".device_token"

# 后端模块导入路径（与 tests/run_all、android_p2_build 一致）
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def bootstrap_env(data_dir: Path = SNAPSHOT_DIR) -> None:
    """隔离后端环境变量：DATA_DIR 指快照副本；不设 8765/真实目录。"""
    os.environ["DATA_DIR"] = str(data_dir)
    os.environ.setdefault("AIGIRL_SEARCH_CUT", "1")
    # 只读探针不要求加密开关；导出路径不写密文库（见 open_store）


def get(cfg, path: str):
    """按点路径取配置值；中途节点非 dict 返回 None。"""
    node = cfg.data
    for seg in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(seg)
    return node


def load_config(data_dir: Path = SNAPSHOT_DIR):
    """加载配置；内存中 api_key 已由 provider 解密为明文（同用户桌面 DPAPI）。"""
    from config import Config
    return Config(str(data_dir / "config.json"))


def open_store(data_dir: Path = SNAPSHOT_DIR):
    """以只读 Reader 装配 Store（writer=None），仅供导出/计数，不写库。"""
    from security import db_crypto
    from core.db_writer import Reader
    from store import Store

    key = db_crypto.load_or_create_key(str(data_dir))
    reader = Reader(str(data_dir / "database.db"), key)
    return Store(None, reader, lambda: 0)


def export_portable(store) -> dict:
    """Store 可移植包（13 段），带内容指纹。"""
    return store.export_portable()


def section_counts(bundle: dict) -> dict:
    """manifest 或 portable 包的各段条数（兼容 sections 内嵌 dict 清单）。"""
    sections = bundle.get("sections") or {}
    out = {}
    for name, items in sections.items():
        if isinstance(items, dict):
            out[name] = int(items.get("count", len(items.get("fingerprints") or [])))
        else:
            out[name] = len(items or [])
    return out


# ---------------------------------------------------------------------------
# WS 客户端（信封：{"type": ..., "payload": ...}）
# ---------------------------------------------------------------------------

async def _ws_connect(ws_url: str, token: str = "", timeout: float = 10.0):
    import websockets
    url = ws_url.rstrip("/") + "/ws"
    if token:
        sep = "&" if "?" in url else "?"
        url += f"{sep}token={token}"
    # 不带 Origin：后端 _local_origin_ok 对空 Origin 放行回环。
    return await websockets.connect(url, max_size=None, open_timeout=timeout)


async def ws_call(ws, msg_type: str, payload: dict, expect_type: str,
                  timeout: float = 10.0) -> dict:
    """发一条 WS 消息，等到指定类型回包并返回其 payload。"""
    await ws.send(json.dumps({"type": msg_type, "payload": payload}))
    deadline = asyncio.get_event_loop().time() + timeout
    while True:
        remain = deadline - asyncio.get_event_loop().time()
        if remain <= 0:
            raise TimeoutError(f"等待 WS 回包 {expect_type} 超时")
        raw = await asyncio.wait_for(ws.recv(), timeout=remain)
        data = json.loads(raw)
        if data.get("type") == expect_type:
            return data.get("payload") or {}


async def get_settings(ws_url: str, token: str = "", timeout: float = 10.0) -> dict:
    ws = await _ws_connect(ws_url, token, timeout)
    try:
        return await ws_call(ws, "get_settings", {}, "settings", timeout)
    finally:
        await ws.close()


async def save_settings(ws_url: str, token: str, payload: dict,
                        timeout: float = 10.0) -> dict:
    """save_settings：回包 settings_saved 后再跟一条最新 settings（已脱敏）。"""
    ws = await _ws_connect(ws_url, token, timeout)
    try:
        ack = await ws_call(ws, "save_settings", payload, "settings_saved", timeout)
        latest = await ws_call(ws, "get_settings", {}, "settings", timeout)
        return {"ack": ack, "latest": latest}
    finally:
        await ws.close()


# ---------------------------------------------------------------------------
# 同步客户端（复用 P3 内核）
# ---------------------------------------------------------------------------

def sync_client(base_url: str, sync_key: str, device_id: str,
                timeout: float = 10.0):
    from sync.client import SyncClient
    return SyncClient(base_url.rstrip("/"), sync_key, device_id, timeout=timeout)


# 模型槽位与要对齐的非敏感键（桌面 → 手机）。
# 密钥键只在上行明文；落盘前缀由对端 provider 决定。
MODEL_SLOTS = ("chat", "memory", "embedding")

# 逐键对齐的非敏感设置（不含 api_key / 本机绝对路径 / 运行态水位）。
# 键路径对齐 config.DEFAULT_CONFIG；值类型由后端 save_config_key 强校验。
NON_SENSITIVE_PATHS = [
    "character.active_persona",
    "character.session_name",
    "economy.daily_allowance",
    "economy.her_daily_allowance",
    "proactive.enabled",
    "proactive.interval_min",
    "proactive.cooldown_min",
    "proactive.invite_games",
    "tts.enabled",
    "tts.voice_message_enabled",
    "tts.engine",
    "tts.local.voice",
    "game.wager.enabled",
]


# ---------------------------------------------------------------------------
# 设备 adb 助手（阶段二连设备用；离线自测不触发 adb）
# ---------------------------------------------------------------------------

def adb_cmd(adb_bin: str, serial: str, *args: str) -> list:
    cmd = [adb_bin]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    return cmd


def read_device_token(adb_bin: str, serial: str) -> str:
    """经 `adb shell run-as` 读机内私有目录令牌（bootstrap 落盘的 .device_token）。"""
    import subprocess
    cmd = adb_cmd(adb_bin, serial, "shell", "run-as", DEVICE_PACKAGE,
                  "cat", f"files/{DEVICE_TOKEN_FILE}")
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    return (out.stdout or "").strip()


def sha256_file(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
