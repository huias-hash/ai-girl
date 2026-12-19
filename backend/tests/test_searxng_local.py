"""本机 SearXNG 监督者 + 搜索链集成 + 配置迁移单测（契约 §5.5）。

运行：python tests/test_searxng_local.py
零出网：spawn / 健康探测 / 端口占用全部 mock，不发真实请求。

覆盖：
- 状态机 five state（not_started/starting/running/stopped/failed）；
- 并发 ensure_ready 幂等（只 spawn 一次）；
- 超时失败 → failed + 清孤儿（owned_pid 归位）；
- manual 档不自动起，force 可绕过；非本机地址不托管；
- 空闲超时自动释放（只放本进程所有）；
- validate 目录/端口占用/Python 校验；
- 搜索链：searxng 起不来只记日志跳过，不阻断后续源；
- 默认配置与幂等迁移（老链缺 searxng 插入、缺 bing_html/baidu_html 补尾）。
"""
import asyncio
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config                    # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
from core.event_bus import EventBus          # noqa: E402
import db as schema                          # noqa: E402
import search.manager as sm                 # noqa: E402
from search.manager import SearchManager      # noqa: E402
from search.providers import SearchUnavailable  # noqa: E402
from search.searxng_engine import SearxngLocalSupervisor  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class FakeProc:
    """替身子进程：poll 存活态可拨；terminate 后置死；记录是否被强杀。"""

    def __init__(self, pid=9999):
        self.pid = pid
        self._alive = True
        self.killed = False

    def poll(self):
        return None if self._alive else 1

    def terminate(self):
        self._alive = False

    def wait(self, timeout=3):
        return None

    def kill_tree(self):
        self.killed = True
        self._alive = False


def make_cfg(overrides=None):
    tmp = tempfile.mkdtemp(prefix="aigirl_searxng_")
    cfg = Config(os.path.join(tmp, "config.json"))
    if overrides:
        cfg.update(overrides)
    return cfg, tmp


def make_supervisor(cfg, logs_dir, healthy=None):
    sup = SearxngLocalSupervisor(cfg, logs_dir)
    if healthy is not None:
        async def _healthy():
            return healthy
        sup._local_healthy = _healthy  # type: ignore[attr-defined]
    return sup


# ----------------------------------------------------------------------
# 1. 状态机：not_started → running；spawn 分支；失败 → failed；释放 → stopped
# ----------------------------------------------------------------------
def test_state_machine():
    print("[state-machine]")
    cfg, _ = make_cfg()
    logs_dir = tempfile.mkdtemp(prefix="aigirl_sx_log_")

    # 全新实例：not_started
    sup = make_supervisor(cfg, logs_dir, healthy=True)
    check("初始状态 not_started", sup.state == "not_started", sup.state)

    # 已在线 → running（非本进程所有）
    res = asyncio.run(sup.ensure_ready())
    check("已探活在线 → ok/running", res["ok"] and res["state"] == "running", str(res))
    check("外部在线 owned=False", res["owned"] is False)

    # 不在线 → spawn 替身进程 → 轮询后在线（spawn 后探活转 True）
    proc = FakeProc()
    sup2 = make_supervisor(cfg, logs_dir, healthy=False)
    spawned2 = {"v": False}

    def _spawn():
        spawned2["v"] = True
        return proc
    sup2._spawn = _spawn  # type: ignore[attr-defined]

    async def _healthy2():
        return spawned2["v"]
    sup2._local_healthy = _healthy2  # type: ignore[attr-defined]

    transitions = []
    _orig_set = sup2._set_state

    def _set_state(s, d="", p=None):
        transitions.append(s)
        _orig_set(s, d, p)
    sup2._set_state = _set_state  # type: ignore[attr-defined]

    res2 = asyncio.run(sup2.ensure_ready())
    check("迁移经过 starting 态", "starting" in transitions, str(transitions))
    check("spawn 后探活通过 → ok/running", res2["ok"] and res2["state"] == "running", str(res2))
    check("本进程所有 owned=True", res2["owned"] is True and sup2.owned_pid == proc.pid)

    # 释放 → stopped，只杀自己起的
    released = asyncio.run(sup2.release())
    check("release 释放自起实例", released is True)
    check("释放后 state=stopped", sup2.state == "stopped", sup2.state)
    check("释放后 owned_pid 归位", sup2.owned_pid is None and sup2._proc is None)


# ----------------------------------------------------------------------
# 2. 并发 ensure_ready 幂等：5 路并发只 spawn 一次
# ----------------------------------------------------------------------
def test_concurrent_idempotent():
    print("[concurrent-idempotent]")
    cfg, _ = make_cfg()
    logs_dir = tempfile.mkdtemp(prefix="aigirl_sx_log_")
    sup = make_supervisor(cfg, logs_dir, healthy=False)
    spawn_calls = {"n": 0}
    proc = FakeProc()

    online = {"v": False}

    def _spawn():
        spawn_calls["n"] += 1
        online["v"] = True
        return proc
    sup._spawn = _spawn  # type: ignore[attr-defined]

    async def _healthy():
        return online["v"]
    sup._local_healthy = _healthy  # type: ignore[attr-defined]

    async def _run():
        tasks = [asyncio.ensure_future(sup.ensure_ready()) for _ in range(5)]
        return await asyncio.gather(*tasks)

    results = asyncio.run(_run())
    check("5 路并发全部 ok", all(r["ok"] for r in results), str(results))
    check("并发只 spawn 一次（幂等）", spawn_calls["n"] == 1, f"calls={spawn_calls['n']}")


# ----------------------------------------------------------------------
# 3. 超时失败：failed + 清理孤儿，不留僵尸
# ----------------------------------------------------------------------
def test_timeout_failure():
    print("[timeout-failure]")
    cfg, _ = make_cfg({"search": {"providers": {"searxng": {"start_timeout_s": 1}}}})
    logs_dir = tempfile.mkdtemp(prefix="aigirl_sx_log_")
    proc = FakeProc()
    sup = make_supervisor(cfg, logs_dir, healthy=False)  # 永远探活失败
    killed = {"n": 0}

    def _kill():
        killed["n"] += 1
        proc.kill_tree()
        sup._proc = None
        sup.owned_pid = None
    sup._kill_owned = _kill  # type: ignore[attr-defined]
    sup._spawn = lambda: proc  # type: ignore[attr-defined]

    res = asyncio.run(sup.ensure_ready())
    check("超时 → ok=False", res["ok"] is False)
    check("失败 reason=start_timeout", res["reason"] == "start_timeout", str(res))
    check("state=failed", sup.state == "failed", sup.state)
    check("孤儿进程已清理（kill_owned 被调）", killed["n"] == 1, f"killed={killed['n']}")
    check("owned_pid 归位", sup.owned_pid is None)


# ----------------------------------------------------------------------
# 4. manual 档不自动起；force 绕过；非本机地址不托管
# ----------------------------------------------------------------------
def test_mode_and_target():
    print("[mode-target]")
    logs_dir = tempfile.mkdtemp(prefix="aigirl_sx_log_")

    # manual 档：非强制 → 不 spawn
    cfg, _ = make_cfg({"search": {"providers": {"searxng": {"start_mode": "manual"}}}})
    sup = make_supervisor(cfg, logs_dir, healthy=False)
    spawned = {"n": 0}
    sup._spawn = lambda: (spawned.__setitem__("n", spawned["n"] + 1) or FakeProc())  # type: ignore[attr-defined]
    res = asyncio.run(sup.ensure_ready())
    check("manual 档自动起 → engine_unavailable", res["reason"] == "engine_unavailable", str(res))
    check("manual 档未 spawn", spawned["n"] == 0, f"spawn={spawned['n']}")

    # force=True 绕过 manual 闸：探活先 False，spawn 后转 True
    online = {"v": False}
    proc_m = FakeProc()

    def _spawn_m():
        online["v"] = True
        return proc_m
    sup._spawn = _spawn_m  # type: ignore[attr-defined]

    async def _healthy():
        return online["v"]
    sup._local_healthy = _healthy  # type: ignore[attr-defined]
    res = asyncio.run(sup.ensure_ready(force=True))
    check("force=True 可拉起 manual 档", res["ok"] and res["owned"] is True, str(res))

    # 非本机地址：不托管
    cfg2, _ = make_cfg({"search": {"providers": {"searxng": {
        "url": "http://10.0.2.2:8888", "manage_local": True}}}})
    sup2 = make_supervisor(cfg2, logs_dir, healthy=False)
    spawned2 = {"n": 0}
    sup2._spawn = lambda: (spawned2.__setitem__("n", spawned2["n"] + 1) or FakeProc())  # type: ignore[attr-defined]
    res2 = asyncio.run(sup2.ensure_ready())
    check("非本机地址 → not_local", res2["reason"] == "not_local", str(res2))
    check("非本机未 spawn", spawned2["n"] == 0, f"spawn={spawned2['n']}")


# ----------------------------------------------------------------------
# 5. 空闲超时自动释放（只放本进程所有）
# ----------------------------------------------------------------------
def test_idle_release():
    print("[idle-release]")
    cfg, _ = make_cfg({"search": {"providers": {"searxng": {"idle_shutdown_s": 1}}}})
    logs_dir = tempfile.mkdtemp(prefix="aigirl_sx_log_")
    sup = make_supervisor(cfg, logs_dir, healthy=True)
    proc = FakeProc()
    sup._proc = proc
    sup.owned_pid = proc.pid
    sup.state = "running"
    sup.note_activity()
    # 把打点拨到 2s 前（超过 idle_shutdown_s=1）
    sup._last_activity = time.monotonic() - 2

    released = asyncio.run(sup._watch_once())
    check("空闲超时触发释放", released is True)
    check("释放后 stopped", sup.state == "stopped", sup.state)
    check("owned 归位", sup.owned_pid is None and sup._proc is None)

    # 非本进程所有（外部实例）→ 不释放
    cfg2, _ = make_cfg({"search": {"providers": {"searxng": {"idle_shutdown_s": 1}}}})
    sup2 = make_supervisor(cfg2, logs_dir, healthy=True)
    sup2.state = "running"
    sup2.note_activity()
    sup2._last_activity = time.monotonic() - 2
    released2 = asyncio.run(sup2._watch_once())
    check("外部实例不被释放", released2 is False)


# ----------------------------------------------------------------------
# 6. validate：目录 / 端口区间 / 端口占用 / Python 存在性
# ----------------------------------------------------------------------
def test_validate():
    print("[validate]")
    tmp = tempfile.mkdtemp(prefix="aigirl_sx_validate_")
    good_dir = os.path.join(tmp, "svc")
    os.makedirs(good_dir)
    py_good = sys.executable

    cfg, _ = make_cfg({"search": {"providers": {"searxng": {
        "dir": good_dir, "port": 8899, "python": py_good}}}})
    sup = make_supervisor(cfg, tmp)

    # 目录不存在
    ok, detail = sup.validate({"dir": os.path.join(tmp, "nope"), "port": 8899,
                               "python": py_good})
    check("目录不存在 → false", not ok and "目录不存在" in detail, detail)

    # 端口越界
    ok, detail = sup.validate({"dir": good_dir, "port": 70000, "python": py_good})
    check("端口越界 → false", not ok and "1024~65535" in detail, detail)

    # Python 不存在（用空闲端口，避免撞上别的占用判定）
    ok, detail = sup.validate({"dir": good_dir, "port": 8911,
                               "python": os.path.join(tmp, "no-python.exe")})
    check("Python 不存在 → false", not ok and "Python" in detail, detail)

    # 端口占用：起一个监听 socket 占住临时端口
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    occupied_port = sock.getsockname()[1]
    sock.listen(1)
    try:
        ok, detail = sup.validate({"dir": good_dir, "port": occupied_port, "python": py_good})
        check("端口被占用 → false 且文案明确", not ok and "端口被占用，请换端口" in detail, detail)
    finally:
        sock.close()

    # 合法配置
    ok, detail = sup.validate({"dir": good_dir, "port": 8901, "python": py_good})
    check("合法配置 → true", ok and detail == "配置可用", detail)


# ----------------------------------------------------------------------
# 7. 搜索链：searxng 起不来只记日志跳过，不阻断后续源
# ----------------------------------------------------------------------
class FakeSupervisor:
    def __init__(self, ok: bool, reason: str = ""):
        self.ok = ok
        self.reason = reason
        self.activity = 0

    async def ensure_ready(self):
        self.activity += 1
        return {"ok": self.ok, "reason": self.reason,
                "state": "failed" if not self.ok else "running"}

    def note_activity(self):
        self.activity += 1


class FakeProvider:
    def __init__(self, name, script):
        self.name = name
        self.display_name = name
        self.script = list(script)
        self.calls = []

    async def search(self, cfg, query, *, num, timeout):
        self.calls.append(query)
        r = self.script.pop(0) if self.script else SearchUnavailable("script空")
        if isinstance(r, Exception):
            raise r
        return r[:num]

    async def ping(self, cfg):
        return True, "可用"


def test_manager_failover():
    print("[manager-failover]")
    tmp = tempfile.mkdtemp(prefix="aigirl_sx_chain_")
    cfg = Config(os.path.join(tmp, "config.json"))
    cfg.update({"search": {"enabled": True, "provider_order": ["searxng", "ddg_html"],
                           "max_results": 3, "cache_ttl_sec": 60,
                           "providers": {"searxng": {"enabled": True},
                                         "ddg_html": {"enabled": True}}}})
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    events = EventBus(writer, reader)

    p_sx = FakeProvider("searxng", [SearchUnavailable("searxng 未就绪: start_timeout")])
    p_html = FakeProvider("ddg_html", [[{"title": "兜底结果", "url": "https://x.com/1",
                                        "snippet": "兜底摘要"}]])
    orig = dict(sm._providers.PROVIDERS)
    sm._providers.PROVIDERS = {"searxng": p_sx, "ddg_html": p_html}
    try:
        mgr = SearchManager(cfg, writer, reader, events, lambda: None)
        sup = FakeSupervisor(ok=False, reason="start_timeout")
        mgr.searxng_supervisor = sup
        items, meta = asyncio.run(mgr.run_search("重庆 天气"))
        check("searxng 失败后落到 ddg_html", meta["source_chain"] == ["ddg_html"], str(meta))
        check("兜底结果拿到", len(items) == 1 and items[0]["title"] == "兜底结果")
        check("searxng 失败有可观测日志/errors",
              any("searxng" in e for e in meta.get("errors", [])), str(meta.get("errors")))
        check("监督者被调用过", sup.activity >= 1)

        # 监督者在线：searxng 直取
        sup2 = FakeSupervisor(ok=True)
        p_sx2 = FakeProvider("searxng", [[{"title": "本机结果", "url": "https://x.com/2",
                                           "snippet": "本机摘要"}]])
        sm._providers.PROVIDERS = {"searxng": p_sx2, "ddg_html": p_html}
        mgr.searxng_supervisor = sup2
        items2, meta2 = asyncio.run(mgr.run_search("另一个查询"))
        check("监督者在线时 searxng 直取", meta2["source_chain"] == ["searxng"], str(meta2))
        check("在线后打点刷新", sup2.activity >= 1)
    finally:
        sm._providers.PROVIDERS = orig


# ----------------------------------------------------------------------
# 8. 默认配置与幂等迁移
# ----------------------------------------------------------------------
def test_config_migration():
    print("[config-migration]")
    tmp = tempfile.mkdtemp(prefix="aigirl_sx_cfg_")
    c = Config(os.path.join(tmp, "config.json"))
    order = c.get("search.provider_order")
    check("出厂链首 deepseek、searxng 次之",
          order[0] == "deepseek" and order[1] == "searxng", str(order))
    check("出厂链含 bing_html/baidu_html",
          "bing_html" in order and "baidu_html" in order, str(order))
    sx = c.get("search.providers.searxng")
    check("searxng 默认键齐全",
          sx["enabled"] is True and sx["manage_local"] is True
          and sx["start_mode"] == "cold" and sx["port"] == 8888
          and sx["start_timeout_s"] == 30 and sx["idle_shutdown_s"] == 600, str(sx))

    # 老链：缺 searxng / bing_html / baidu_html
    import json as _json
    old = {"search": {"provider_order": ["deepseek", "ddgs", "ddg_html", "bing_api"],
                      "providers": {"deepseek": {"enabled": False}}}}
    p = os.path.join(tmp, "legacy.json")
    _json.dump(old, open(p, "w", encoding="utf-8"))
    c2 = Config(p)
    order2 = c2.get("search.provider_order")
    check("迁移插入 searxng（deepseek 之后）",
          order2[0] == "deepseek" and order2[1] == "searxng", str(order2))
    check("迁移补 bing_html/baidu_html 到链尾",
          order2[-2:] == ["bing_html", "baidu_html"], str(order2))
    check("用户显式 deepseek.enabled=False 不被覆盖",
          c2.get("search.providers.deepseek.enabled") is False)

    # 幂等：再读一次链不变
    c3 = Config(p)
    check("迁移幂等（二次加载链不变）",
          c3.get("search.provider_order") == order2, str(c3.get("search.provider_order")))


def main():
    test_state_machine()
    test_concurrent_idempotent()
    test_timeout_failure()
    test_mode_and_target()
    test_idle_release()
    test_validate()
    test_manager_failover()
    test_config_migration()
    print(f"\n===== searxng_local: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
