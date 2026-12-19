"""本机 SearXNG 实例按需启停监督者（契约 §2/§3，2026-12-11）。

状态机：`not_started | starting | running | stopped | failed`（无 TTS 侧的
`webui_busy` 态——SearXNG 无显存占用冲突场景）。

- `ensure_ready(force=False)`：先探活（`GET /search?q=test&format=json`，200 且
  能解析 JSON 才算在线）；在线 → running；不在则按启动方式决定是否 spawn：
  - `always`：装配期拉起（composition  lifespan 调一次）；
  - `cold`：首次使用冷启动；
  - `manual`：仅手动（WS `local_service{action:"start"}` 以 `force=True` 绕过）。
  非本机地址 / `manage_local=False` 不托管进程，只记状态返回失败原因。
- `release()`：只终止**本进程 spawn 的** PID 树（先 terminate，3s 未退再
  `taskkill /T /F`）；用户手动起的实例一个都不杀。
- `note_activity()`：每次搜索/探活打点，供空闲 watcher 判定。
- `run_idle_watcher()`：每 10s 检查，空闲超过 `idle_shutdown_s` 且实例为本进程
  所有 → 自动释放。
- 状态变化经 `on_state(state, detail, payload)` 回调上抛（composition 推 WS
  `searxng_local_state`）；回调内只 spawn，禁止内联 await。

本模块零 LLM、零付费 API；进程/spawn 与健康探测在单测里全部 mock，不出网。
范式照 `tts/local_engine.py` 的 `LocalEngineSupervisor`。
"""
import asyncio
import logging
import os
import socket
import subprocess
import time

import httpx

logger = logging.getLogger(__name__)

# Windows 创建标志：隐藏窗口 + 新进程组（不随父控制台一起被 Ctrl+C 带走）
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

_PROBE_TIMEOUT_S = 2.0
_WATCHER_INTERVAL_S = 10.0
_LOG_MAX_BYTES = 5 * 1024 * 1024  # 契约 §3：日志按大小轮转，最大 5MB

_STATES = ("not_started", "starting", "running", "stopped", "failed")


def _default_service_dir() -> str:
    return os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "ai-desktop-companion", "services", "searxng")


def _is_local_host(url: str) -> bool:
    """url 是否指向本机回环（与 providers._is_local 同口径）。"""
    if not url:
        return False
    return any(h in url for h in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0"))


class SearxngLocalSupervisor:
    """装配由 composition 完成：属性注入 manager；构造不改 manager 签名。

    `cfg_obj` 支持 `.get("search.providers.searxng.<key>", default)`；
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
        self._state_since: float = time.time()
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # 配置读取
    # ------------------------------------------------------------------
    def _get(self, key: str, default=None):
        if self._cfg is None:
            return default
        return self._cfg.get(f"search.providers.searxng.{key}", default)

    def _service_dir(self) -> str:
        return (self._get("dir", "") or "").strip() or _default_service_dir()

    def _settings_path(self) -> str:
        """settings.yml 路径；空=`<dir>/settings.yml`（隔离端口实例可覆盖）。"""
        p = (self._get("settings_path", "") or "").strip()
        if p:
            return p
        return os.path.join(self._service_dir(), "settings.yml")

    def _port(self) -> int:
        try:
            return int(self._get("port", 8888) or 8888)
        except (TypeError, ValueError):
            return 8888

    def _start_mode(self) -> str:
        mode = str(self._get("start_mode", "cold") or "cold")
        return mode if mode in ("always", "cold", "manual") else "cold"

    def _base_url(self) -> str:
        url = (self._get("url", "") or "").strip().rstrip("/")
        if url:
            return url
        return f"http://127.0.0.1:{self._port()}"

    def _is_local_target(self) -> bool:
        return _is_local_host(self._base_url())

    def _resolve_python(self) -> str:
        cfg_py = (self._get("python", "") or "").strip()
        if cfg_py and os.path.isfile(cfg_py):
            return cfg_py
        venv_py = os.path.join(self._service_dir(), "venv", "Scripts", "python.exe")
        if os.path.isfile(venv_py):
            return venv_py
        # 回退系统 3.11 / 3.13（契约 §1：python 空=自动探测）
        program_dir = os.environ.get("LOCALAPPDATA", "")
        for ver in ("Python311", "Python313", "Python310"):
            cand = os.path.join(program_dir, "Programs", ver, "python.exe")
            if os.path.isfile(cand):
                return cand
        return cfg_py  # 交回配置原值，由 spawn/validate 报错

    @property
    def can_release(self) -> bool:
        """只有本进程 spawn 的实例才可释放（用户手动起的不杀）。"""
        return self.owned_pid is not None and self._proc_alive()

    # ------------------------------------------------------------------
    # 状态回调
    # ------------------------------------------------------------------
    def _set_state(self, state: str, detail: str = "", reason: str | None = None):
        self.state = state
        self.detail = detail
        self.reason = reason
        self._state_since = time.time()
        if self._on_state is not None:
            try:
                self._on_state(state, detail, self.state_payload())
            except Exception as e:  # noqa: BLE001
                logger.warning("searxng_local_state 回调失败: %s", e)

    def state_payload(self) -> dict:
        """契约 §2.1 下行推送字段（额外带 owned/reason，供面板判定）。"""
        return {
            "service": "searxng",
            "state": self.state,
            "detail": self.detail,
            "pid": self.owned_pid,
            "port": self._port(),
            "url": self._base_url(),
            "dir": self._service_dir(),
            "start_mode": self._start_mode(),
            "idle_shutdown_s": int(self._get("idle_shutdown_s", 600) or 600),
            "owned": self.owned_pid is not None,
            "reason": self.reason,
            "since": self._state_since,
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
            "manage_local": bool(self._get("manage_local", True)),
            "start_mode": self._start_mode(),
            "idle_shutdown_s": int(self._get("idle_shutdown_s", 600) or 600),
            "start_timeout_s": int(self._get("start_timeout_s", 30) or 30),
            "can_release": self.can_release,
            "url": self._base_url(),
            "dir": self._service_dir(),
            "port": self._port(),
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
    async def _local_healthy(self) -> bool:
        """探 `/search?q=test&format=json`：200 且 body 能解析 JSON（不是 HTML）。"""
        base = self._base_url()
        if not base:
            return False
        try:
            async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as client:
                resp = await client.get(f"{base}/search",
                                        params={"q": "test", "format": "json"})
            if resp.status_code != 200:
                return False
            resp.json()
            return True
        except Exception:  # noqa: BLE001 探测失败不抛
            return False

    @staticmethod
    def _port_in_use(port: int) -> bool:
        """回环端口是否已被监听（connect 成功 = 占用）。"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        try:
            return sock.connect_ex(("127.0.0.1", port)) == 0
        except OSError:
            return False
        finally:
            sock.close()

    # ------------------------------------------------------------------
    # spawn / 终止
    # ------------------------------------------------------------------
    def _proc_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _build_argv(self) -> list[str]:
        return [self._resolve_python(), "-m", "searx.webapp"]

    def _build_env(self) -> dict:
        env = dict(os.environ)
        src_dir = os.path.join(self._service_dir(), "src")
        env["PYTHONPATH"] = os.pathsep.join(
            x for x in (src_dir, env.get("PYTHONPATH", "")) if x)
        env["SEARXNG_SETTINGS_PATH"] = self._settings_path()
        return env

    def _apply_settings_port(self, port: int) -> tuple[bool, str]:
        """把 `settings.yml` 的 `server.port` 改成配置端口（幂等）。

        SearXNG 只从 settings 读端口（`python -m searx.webapp` 不吃 `--port`），
        所以「用户在面板换端口」必须落到文件，否则实例永远绑 settings 里的旧端口，
        探活按新端口必然失败（2026-12-11 实测踩到）。只改 `server:` 段内的首个
        `port:` 行，保留注释与其余内容；写临时文件再原子替换。
        """
        path = self._settings_path()
        if not os.path.isfile(path):
            return False, f"settings.yml 不存在：{path}"
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError as e:
            return False, f"settings.yml 读不了：{e}"

        in_server = False
        changed = False
        for i, line in enumerate(lines):
            if not in_server:
                if line.rstrip() == "server:":
                    in_server = True
                continue
            stripped = line.strip()
            if stripped and not line[:1].isspace() and not stripped.startswith("#"):
                break  # 出了 server 段
            if stripped.startswith("port:"):
                if stripped.replace(" ", "") == f"port:{port}":
                    return True, "端口已是目标值"
                indent = line[: len(line) - len(line.lstrip())]
                newline = "\n" if line.endswith("\n") else ""
                lines[i] = f"{indent}port: {port}{newline}"
                changed = True
                break
        if not changed:
            return False, "settings.yml 里没找到 server.port，请在 settings.yml 手动加一行"

        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(lines)
            os.replace(tmp, path)
        except OSError as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False, f"settings.yml 不可写（安全软件拦截？）：{e}"
        logger.info("SearXNG settings 端口已对齐为 %s", port)
        return True, "已写入端口"

    def _open_log(self):
        os.makedirs(self._logs_dir, exist_ok=True)
        log_path = os.path.join(self._logs_dir, "searxng.log")
        try:
            if os.path.isfile(log_path) and os.path.getsize(log_path) >= _LOG_MAX_BYTES:
                rot = log_path + ".1"
                if os.path.exists(rot):
                    os.remove(rot)
                os.rename(log_path, rot)
        except OSError as e:  # noqa: BLE001
            logger.warning("searxng 日志轮转失败: %s", e)
        return open(log_path, "ab")  # noqa: SIM115 常驻句柄随进程生命周期

    def _spawn(self) -> subprocess.Popen:
        log_fh = self._open_log()
        argv = self._build_argv()
        env = self._build_env()
        logger.info("spawn SearXNG: %s cwd=%s", argv, self._service_dir())
        return subprocess.Popen(
            argv,
            cwd=self._service_dir(),
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )

    async def _poll_until_ready(self, timeout_s: int) -> bool:
        deadline = time.monotonic() + max(1, timeout_s)
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                return False  # 实例提前退出
            if await self._local_healthy():
                return True
            await asyncio.sleep(1.0)
        return False

    async def ensure_ready(self, force: bool = False) -> dict:
        """确保本机实例可用。返回 `{"ok": True, "state": "running", "owned": bool}`
        或 `{"ok": False, "reason": ...}`。并发调用串行化（同一把锁）。

        `force=True`：绕过 `manual` 启动方式闸（手动预热按钮在手动档也能拉起）；
        非本机地址 / `manage_local=False` 不 spawn，直接返回对应原因。
        """
        async with self._lock:
            # 请求一到就算一次活动：空闲 watcher 立刻看到"刚用过"，不会在
            # 启动过程中拿旧打点判空闲（同 TTS 真机竞态教训）。
            self.note_activity()

            # 1) 已在跑（本进程或用户手动起的都算）
            if await self._local_healthy():
                owned = self.owned_pid is not None
                self._set_state("running", "本机实例在线", None)
                self.note_activity()
                return {"ok": True, "state": "running", "owned": owned}

            # 2) 非本机地址：后端不托管进程
            if not self._is_local_target():
                self._set_state("stopped", "实例地址非本机，后端不托管", "not_local")
                return {"ok": False, "reason": "not_local"}

            # 3) 显式交外部维护：不替用户起进程
            if not bool(self._get("manage_local", True)):
                self._set_state("stopped", "manage_local=False，由外部维护实例",
                                "managed_external")
                return {"ok": False, "reason": "managed_external"}

            # 4) manual 档且非强制 → 不自动拉起
            if self._start_mode() == "manual" and not force:
                self._set_state("stopped", "启动方式=仅手动，未自动拉起",
                                "engine_unavailable")
                return {"ok": False, "reason": "engine_unavailable"}

            # 5) spawn 隐藏窗口实例 + 轮询健康
            self._set_state("starting", "正在启动本机 SearXNG", None)
            ok_port, why_port = self._apply_settings_port(self._port())
            if not ok_port:
                self._set_state("failed", f"实例启动失败：{why_port}", "port_not_applied")
                return {"ok": False, "reason": "port_not_applied", "detail": why_port}
            try:
                self._proc = self._spawn()
                self.owned_pid = self._proc.pid
                self._owned_started_at = time.monotonic()
            except Exception as e:  # noqa: BLE001
                logger.warning("spawn SearXNG 失败: %s", e)
                self._proc = None
                self.owned_pid = None
                self._set_state("failed", f"实例启动失败: {e}", "spawn_failed")
                return {"ok": False, "reason": "spawn_failed"}

            timeout_s = int(self._get("start_timeout_s", 30) or 30)
            ready = await self._poll_until_ready(timeout_s)
            if ready:
                self.note_activity()
                self._set_state("running", "本机实例已启动", None)
                return {"ok": True, "state": "running", "owned": True}

            # 启动超时 / 早退：清理本进程刚起的进程，不留孤儿
            self._kill_owned()
            self._set_state("failed", "本机实例启动超时", "start_timeout")
            return {"ok": False, "reason": "start_timeout"}

    async def release(self) -> bool:
        """释放本进程自起的实例；用户手动起的返回 False，绝不杀。"""
        async with self._lock:
            return self._release_locked()

    def _release_locked(self) -> bool:
        """已持锁时的释放（watcher 复用，避免 asyncio.Lock 不可重入）。"""
        if not self.can_release:
            return False
        self._kill_owned()
        self._set_state("stopped", "本机实例已释放")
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
            logger.warning("释放 SearXNG 实例失败 pid=%s: %s", pid, e)
        finally:
            self._proc = None
            self.owned_pid = None
            self._owned_started_at = None

    # ------------------------------------------------------------------
    # 空闲监视
    # ------------------------------------------------------------------
    async def run_idle_watcher(self) -> None:
        """composition 启动时 spawn：空闲超 `idle_shutdown_s` 且实例为本进程
        所有 → 释放。判定与释放全程持有同一把锁：ensure_ready 正在 spawn/轮询
        时拿不到锁，只能等它结束，绝不会用旧快照杀掉刚起来的实例。
        """
        while True:
            await asyncio.sleep(_WATCHER_INTERVAL_S)
            try:
                await self._watch_once()
            except Exception as e:  # noqa: BLE001
                logger.warning("SearXNG 空闲监视循环异常: %s", e)

    async def _watch_once(self) -> bool:
        """单次空闲判定（真机循环与单测共用）；返回是否发生了自动释放。"""
        idle_s = int(self._get("idle_shutdown_s", 600) or 600)
        if idle_s <= 0:
            return False
        async with self._lock:
            if self.state != "running" or not self.can_release:
                return False
            if self._last_activity is None:
                return False
            if time.monotonic() - self._last_activity <= idle_s:
                return False
            logger.info("SearXNG 实例空闲 %ss，自动释放", idle_s)
            return self._release_locked()

    # ------------------------------------------------------------------
    # 设置面板 validate（契约 §2.2）
    # ------------------------------------------------------------------
    def validate(self, candidate: dict | None = None) -> tuple[bool, str]:
        """校验候选配置片段（dir/port/python）；任一不过 → (False, 明确 detail)。

        端口占用时 detail 必须包含「端口被占用，请换端口」字样（契约 §2.2）。
        """
        cand = candidate or {}
        dir_ = str(cand.get("dir") or self._service_dir())
        try:
            port = int(cand.get("port") or self._port())
        except (TypeError, ValueError):
            return False, "端口必须是 1024~65535 的数字"

        if not os.path.isdir(dir_):
            return False, f"目录不存在：{dir_}"
        if not os.access(dir_, os.W_OK):
            return False, f"目录不可写：{dir_}"
        if not (1024 <= port <= 65535):
            return False, "端口必须在 1024~65535 之间"
        if self._port_in_use(port):
            return False, "端口被占用，请换端口"

        py_path = str(cand.get("python") or "").strip() or self._resolve_python()
        if not py_path or not os.path.isfile(py_path):
            return False, f"Python 可执行文件不存在：{py_path or '未配置'}"
        return True, "配置可用"
