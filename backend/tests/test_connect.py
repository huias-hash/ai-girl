"""PC 地址发现单测（契约 §4，零出网）。

覆盖：
 #1 候选顺序：手填 > 上次成功 > 候选（10.0.2.2）
 #2 手填优先：手填可达即返回，忽略上次/候选
 #3 60s 缓存：缓存窗口内直接返回上次结论，不重新探测
 #4 全不通 → (None, "none")，不抛异常
 #5 超时口径：单次探测 1.5s（配置可改）
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import connect  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


class FakeCfg:
    def __init__(self, data: dict):
        self.data = data

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def _base_cfg(**overrides) -> FakeCfg:
    data = {
        "connect": {
            "pc_host": "", "last_ok_host": "",
            "candidates": ["10.0.2.2"],
            "probe_timeout_s": 1.5, "cache_s": 60,
            "searxng_port": 8888, "tts_port": 9880,
        }
    }
    data["connect"].update(overrides)
    return FakeCfg(data)


def make_stub(ok_map: dict):
    calls: list[tuple] = []

    async def stub(host: str, port: int, timeout: float) -> bool:
        calls.append((host, port, timeout))
        return ok_map.get(host, False)

    return stub, calls


def main() -> int:
    print("[#1 候选顺序：上次成功优先于候选]")
    connect.reset_cache()
    stub, calls = make_stub({"10.0.2.2": True})
    connect._port_open = stub
    cfg = _base_cfg(last_ok_host="10.0.2.2")
    host, source = asyncio.run(connect.resolve_pc_host(cfg))
    check("返回 10.0.2.2", host == "10.0.2.2", host)
    check("来源=上次", source == "上次", source)

    print("[#2 手填优先]")
    connect.reset_cache()
    stub, calls = make_stub({"192.168.1.5": True, "10.0.2.2": False})
    connect._port_open = stub
    cfg = _base_cfg(pc_host="192.168.1.5", last_ok_host="10.0.2.2")
    host, source = asyncio.run(connect.resolve_pc_host(cfg))
    check("返回手填地址", host == "192.168.1.5", host)
    check("来源=手填", source == "手填", source)
    check("先探手填", calls[0][0] == "192.168.1.5", str(calls[0]))

    print("[#3 60s 缓存：二次解析不重探]")
    connect.reset_cache()
    stub, calls = make_stub({"10.0.2.2": True})
    connect._port_open = stub
    cfg = _base_cfg()
    asyncio.run(connect.resolve_pc_host(cfg))
    first = len(calls)
    asyncio.run(connect.resolve_pc_host(cfg))
    check("缓存命中不再探测", len(calls) == first, f"{len(calls)} vs {first}")

    print("[#4 全不通 → none]")
    connect.reset_cache()
    stub, calls = make_stub({})
    connect._port_open = stub
    cfg = _base_cfg(last_ok_host="10.0.2.2")
    host, source = asyncio.run(connect.resolve_pc_host(cfg))
    check("host=None", host is None, str(host))
    check("来源=none", source == "none", source)

    print("[#5 超时口径 1.5s]")
    connect.reset_cache()
    stub, calls = make_stub({"10.0.2.2": True})
    connect._port_open = stub
    cfg = _base_cfg(probe_timeout_s=1.5)
    asyncio.run(connect.resolve_pc_host(cfg))
    check("超时透传 1.5", abs(calls[0][2] - 1.5) < 1e-6, str(calls[0]))

    print(f"\nPC 地址发现单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
