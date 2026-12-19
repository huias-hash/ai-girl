"""本地 IndexTTS 薄壳按需启停监督者（W-F 契约 §5；显存：薄壳不常驻）。

状态机：`not_started | starting | running | webui_busy | stopped | failed`。

- `ensure_ready()`：先探 9880（在跑 → running）；不在则探 7870 WebUI（在跑 →
  `webui_busy`，**不 spawn 壳、不回落 Piper**，绝不抢显存）；未开 `auto_start` →
  `engine_unavailable`；否则隐藏窗口 spawn `tts_http_shell.py`，日志落
  `data/logs/tts_shell.log`，轮询 `/health` 到 `start_timeout_s`。
- `release()`：只终止**本进程 spawn 的**壳（先 `terminate()`，3s 未退再
  `taskkill /PID <pid> /T /F`）；用户手动起的 9880 进程一个都不杀。
- `note_activity()`：合成开始/结束打点，供空闲 watcher 判定。
- `run_idle_watcher()`：每 10s 检查，空闲超过 `idle_shutdown_s` 且壳为本进程所有 →
  自动 release。
- 状态变化经 `on_state(state, detail, payload)` 回调上抛（composition 推 WS
  `tts_local_state`）。

本模块零 LLM、零付费 API；进程/spawn 与健康探测在单测里全部 mock，不出网。
"""
import asyncio
import logging
import os
import subprocess
import time

import httpx

logger = logging.getLogger(__name__)

# Windows 创建标志：隐藏窗口 + 新进程组（不随父控制台一起被 Ctrl+C 带走）
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

_PROBE_TIMEOUT_S = 2.0
_WATCHER_INTERVAL_S = 10.0
# 模型加载 / 故障期：health 回 200 也不算可用（同 openai_compat 口径）
_DOWN_STATUSES = {"loading", "error", "starting"}

_STATES = ("not_started", "starting", "running", "webui_busy", "stopped", "failed")


class LocalEngineSupervisor:
    """装配由 composition 完成：属性注入 manager；构造不改 manager 签名。

    `cfg_obj` 支持 `.get("tts.local.<key>", default)`（同 TTSManager 口径）；
    `logs_dir` 为数据目录下的 `logs/`；`on_state(state, detail, payload)` 状态回调。
    """

    def __init__(self, cfg_obj, logs_dir: str, on_state=None):
        self._cfg = cfg_obj
        self._logs_dir = logs_dir
        self._on_state = on_state

        self.state: str = "not_started"
        self.detail: str = ""
        self.reason: str | None = None
        self.owned_pid: int | None = None
        self._proc: subprocess.Popen | None = None
        self._owned_started_at: float | None = None
        self._last_activity: float | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # 配置读取
    # ------------------------------------------------------------------
    def _get(self, key: str, default=None):
        if self._cfg is None:
            return default
        return self._cfg.get(f"tts.local.{key}", default)

    def _auto_start(self) -> bool:
        """start_mode 优先（契约 §1/§4）：always/cold=允许自起，manual=不自起；
        老配置无 start_mode 时回落 auto_start（兼容）。"""
        mode = str(self._get("start_mode", "") or "").strip()
        if mode in ("always", "cold", "manual"):
            return mode != "manual"
        return bool(self._get("auto_start", True))

    @property
    def can_release(self) -> bool:
        """只有本进程 spawn 的壳才可释放（用户手动起的壳不杀）。"""
        return self.owned_pid is not None and self._proc_alive()

    # ------------------------------------------------------------------
    # 状态回调
    # ------------------------------------------------------------------
    def _set_state(self, state: str, detail: str = "", reason: str | None = None):
        self.state = state
        self.detail = detail
        self.reason = reason
        if self._on_state is not None:
            try:
                self._on_state(state, detail, self.state_payload())
            except Exception as e:  # noqa: BLE001
                logger.warning("tts_local_state 回调失败: %s", e)

    def state_payload(self) -> dict:
        return {
            "state": self.state,
            "detail": self.detail,
            "pid": self.owned_pid,
            "owned": self.owned_pid is not None,
            "reason": self.reason,
        }

    def snapshot(self) -> dict:
        """manager.status() 的 local 子对象追加字段。"""
        last_used = None
        if self._last_activity is not None:
            last_used = round(time.monotonic() - self._last_activity, 1)
        return {
            "state": self.state,
            "pid": self.owned_pid,
            "owned": self.owned_pid is not None,
            "auto_start": self._auto_start(),
            "idle_shutdown_s": int(self._get("idle_shutdown_s", 300) or 300),
            "start_timeout_s": int(self._get("start_timeout_s", 60) or 60),
            "can_release": self.can_release,
            "last_used_ago_s": last_used,
        }

    # ------------------------------------------------------------------
    # 活动打点
    # ------------------------------------------------------------------
    def note_activity(self) -> None:
        self._last_activity = time.monotonic()

    # ------------------------------------------------------------------
    # 健康 / 占用探测
    # ------------------------------------------------------------------
    @staticmethod
    def _origin(base_url: str) -> str:
        parsed = httpx.URL(base_url)
        return f"{parsed.scheme}://{parsed.host}:{parsed.port}"

    async def _local_healthy(self) -> bool:
        """探 9880 /health：200 且 body.status 不在下载/故障集合内。"""
        base = (self._get("base_url", "") or "").strip()
        if not base:
            return False
        try:
            async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as client:
                resp = await client.get(f"{self._origin(base)}/health")
            if resp.status_code != 200:
                return False
            try:
                body = resp.json()
            except ValueError:
                return True
            if isinstance(body, dict) and "status" in body:
                if str(body["status"]).lower() in _DOWN_STATUSES:
                    return False
            return True
        except Exception:  # noqa: BLE001 探测失败不抛
            return False

    async def _webui_busy(self) -> bool:
        """探 7870 WebUI：任一 HTTP 响应即视为占用；连接失败/拒绝 = 空闲。"""
        url = (self._get("webui_url", "") or "").strip()
        if not url:
            return False
        try:
            async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as client:
                resp = await client.get(url)
            return resp.status_code < 500
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------
    # spawn / 终止
    # ------------------------------------------------------------------
    def _proc_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_argv(self) -> list[str]:
        python = self._get("shell_python", "") or ""
        script = self._get("shell_script", "tts_http_shell.py")
        args = list(self._get("shell_args", []) or [])
        # shell_host 非空才追加 --host（空 = 不传，走壳默认 127.0.0.1；桌面 argv 不变）
        host = str(self._get("shell_host", "") or "").strip()
        if host:
            args += ["--host", host]
        return [python, script, *args]

    def _spawn(self) -> subprocess.Popen:
        shell_dir = self._get("shell_dir", "") or None
        os.makedirs(self._logs_dir, exist_ok=True)
        log_path = os.path.join(self._logs_dir, "tts_shell.log")
        log_fh = open(log_path, "ab")  # noqa: SIM115 常驻句柄随进程生命周期
        argv = self._build_argv()
        logger.info("spawn TTS 薄壳: %s cwd=%s", argv, shell_dir)
        return subprocess.Popen(
            argv,
            cwd=shell_dir,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )

    async def _poll_until_ready(self, timeout_s: int) -> bool:
        deadline = time.monotonic() + max(1, timeout_s)
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                return False  # 壳提前退出
            if await self._local_healthy():
                return True
            await asyncio.sleep(1.0)
        return False

    async def ensure_ready(self, force: bool = False) -> dict:
        """确保本地引擎可用。返回 `{"ok": True, "state": "running", "owned": bool}`
        或 `{"ok": False, "reason": ...}`。并发调用串行化（同一把锁）。

        `force=True`：跳过 auto_start 检查（手动预热按钮在 auto_start 关闭时也能拉起）；
        9880 已在线 / 7870 占用 / spawn+轮询分支不变；webui_busy 仍不 spawn。
        """
        async with self._lock:
            # 0) 请求一到就算一次活动：空闲 watcher 立刻看到"刚用过"，不会在
            #    启动过程中拿上一次的旧打点判空闲（W-F 真机 S3/S5 就是被这个竞态
            #    在 starting 末尾抢杀掉刚拉起的壳）。
            self.note_activity()
            # 1) 9880 已在跑（本进程或用户手动起的都算）
            if await self._local_healthy():
                owned = self.owned_pid is not None
                self._set_state("running", "本地引擎在线", None)
                self.note_activity()
                return {"ok": True, "state": "running", "owned": owned}

            # 2) 7870 WebUI 占用 → 不抢显存，直接失败，不回落 Piper
            if await self._webui_busy():
                self._set_state("webui_busy", "IndexTTS WebUI 正在占用显存",
                                "webui_busy")
                return {"ok": False, "reason": "webui_busy"}

            # 3) 未开自起（manual / auto_start=False）→ 不替用户起进程；force 跳过此闸
            if not force and not self._auto_start():
                self._set_state("stopped", "auto_start 关闭，未启动本地引擎",
                                "engine_unavailable")
                return {"ok": False, "reason": "engine_unavailable"}

            # 4) spawn 隐藏窗口壳 + 轮询 health
            self._set_state("starting", "正在启动本地引擎", None)
            try:
                self._proc = self._spawn()
                self.owned_pid = self._proc.pid
                self._owned_started_at = time.monotonic()
            except Exception as e:  # noqa: BLE001
                logger.warning("spawn TTS 薄壳失败: %s", e)
                self._proc = None
                self.owned_pid = None
                self._set_state("failed", f"壳启动失败: {e}", "engine_unavailable")
                return {"ok": False, "reason": "engine_unavailable"}

            timeout_s = int(self._get("start_timeout_s", 60) or 60)
            ready = await self._poll_until_ready(timeout_s)
            if ready:
                self.note_activity()
                self._set_state("running", "本地引擎已启动", None)
                return {"ok": True, "state": "running", "owned": True}

            # 启动超时 / 壳早退：清理本进程刚起的进程，不留孤儿
            self._kill_owned()
            self._set_state("failed", "本地引擎启动超时", "start_timeout")
            return {"ok": False, "reason": "start_timeout"}

    async def release(self) -> bool:
        """释放本进程自起的壳；用户手动起的壳返回 False，绝不杀。"""
        async with self._lock:
            return self._release_locked()

    def _release_locked(self) -> bool:
        """已持锁时的释放（watcher 复用，避免 asyncio.Lock 不可重入）。"""
        if not self.can_release:
            return False
        self._kill_owned()
        self._set_state("stopped", "本地引擎已释放")
        return True

    def _kill_owned(self) -> None:
        """终止 owned 进程：先 terminate，3s 未退再 taskkill /T /F。"""
        proc = self._proc
        pid = self.owned_pid
        if proc is None and pid is None:
            return
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    if pid is not None:
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/T", "/F"],
                            creationflags=_CREATE_NO_WINDOW,
                            capture_output=True, check=False)
        except Exception as e:  # noqa: BLE001
            logger.warning("释放 TTS 薄壳失败 pid=%s: %s", pid, e)
        finally:
            self._proc = None
            self.owned_pid = None
            self._owned_started_at = None

    # ------------------------------------------------------------------
    # 空闲监视
    # ------------------------------------------------------------------
    async def run_idle_watcher(self) -> None:
        """composition 启动时 spawn：空闲超 `idle_shutdown_s` 且壳为本进程所有 → 释放。

        判定与释放全程持有同一把锁：`ensure_ready()` 正在 spawn/轮询 health 时
        拿不到锁，只能等它结束；锁内重算一次状态与打点，绝不会用"判空闲时"
        的旧快照去杀"刚起来"的壳（W-F 真机 S3/S5 竞态回归）。
        """
        while True:
            await asyncio.sleep(_WATCHER_INTERVAL_S)
            try:
                await self._watch_once()
            except Exception as e:  # noqa: BLE001
                logger.warning("TTS 空闲监视循环异常: %s", e)

    async def _watch_once(self) -> bool:
        """单次空闲判定（真机循环与单测共用）；返回是否发生了自动释放。"""
        idle_s = int(self._get("idle_shutdown_s", 300) or 300)
        if idle_s <= 0:
            return False
        async with self._lock:
            # 只在"确实在跑、且确实是本进程所有"时才考虑释放
            if self.state != "running" or not self.can_release:
                return False
            if self._last_activity is None:
                return False
            if time.monotonic() - self._last_activity <= idle_s:
                return False
            logger.info("TTS 薄壳空闲 %ss，自动释放", idle_s)
            return self._release_locked()
