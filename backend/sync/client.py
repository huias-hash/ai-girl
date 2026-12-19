"""同步客户端编排（P3）。

- ``clock_drift``：比对本地 now 与 manifest 回带的 ``server_time``，超过 5 分钟
  置 ``needs_confirm``（服务端不改行为，提示与选择留给 UI 层）；
- ``SyncClient``：HTTP 薄封装（manifest/pull/push），真正合并逻辑复用
  ``server.apply_push``，双端同构；
- ``receive_remote_bundle``：把拉到的远端包并入本地库（离线/单测可直接调，不走网）。
"""
from datetime import datetime

import httpx

from sync import merge, server


def clock_drift(local_now, server_time) -> dict:
    """时钟差判定。返回 {drift_sec, needs_confirm}；任一侧时间解析失败 → 不告警。"""
    a = merge.parse_ts(local_now)
    b = merge.parse_ts(server_time)
    if a is None or b is None:
        return {"drift_sec": None, "needs_confirm": False}
    drift = abs(a - b)
    return {"drift_sec": round(drift, 1),
            "needs_confirm": drift > merge.CLOCK_DRIFT_SECONDS}


def receive_remote_bundle(store, bundle: dict, remote_device_id: str,
                         levels=None, local_device_id: str = None) -> dict:
    """把远端包并入本机（与服务端 apply_push 同构，双端对称合并）。"""
    return server.apply_push(store, bundle, remote_device_id,
                             levels=levels, local_device_id=local_device_id)


class SyncClient:
    """出站客户端：手机/一端主动连电脑。配对密钥走 ``x-sync-key`` 头。"""

    def __init__(self, base_url: str, sync_key: str, device_id: str,
                 timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.sync_key = sync_key
        self.device_id = device_id
        self.timeout = timeout

    def _headers(self) -> dict:
        return {"x-sync-key": self.sync_key, "x-sync-device": self.device_id}

    def manifest(self) -> dict:
        r = httpx.get(f"{self.base_url}/sync/manifest",
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def pull(self) -> dict:
        r = httpx.get(f"{self.base_url}/sync/pull",
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def push(self, bundle: dict) -> dict:
        r = httpx.post(f"{self.base_url}/sync/push",
                       headers=self._headers(), json=bundle, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def sync_once(self, store, levels=None) -> dict:
        """一次完整双向：拉远端包并入本机 → 把本机包推给远端。返回双侧统计。"""
        remote = self.pull()
        pulled = receive_remote_bundle(store, remote, remote.get("device_id", "remote"),
                                       levels=levels, local_device_id=self.device_id)
        local_bundle = server.build_pull(store, self.device_id)
        pushed = self.push(local_bundle)
        return {"pulled": pulled, "pushed": pushed,
                "server_time": remote.get("server_time"),
                "clock": clock_drift(datetime.utcnow(), remote.get("server_time"))}
