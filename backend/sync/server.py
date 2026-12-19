"""同步三端点纯逻辑（不依赖 FastAPI，可脱离 HTTP 直接单测）。

- ``build_manifest``：回带各段指纹清单 + ``server_time``（客户端据此判时钟差）；
- ``build_pull``：本机全量可移植包；
- ``apply_push``：把对端推来的包并入本机——追加型走 store 指纹并集，单行段走
  ``merge.py`` 合并后落库。

Store facade 所需接口：``reader`` / ``export_portable`` / ``import_portable`` /
``upsert_economy`` / ``upsert_emotion_state`` / ``upsert_relationship``，与生产
``Store`` 一致；测试可传内存双端 fake。
"""
import os
import socket
from datetime import datetime

from store import PORTABLE_FORMAT, PORTABLE_SCHEMA
from sync import merge


def default_device_id() -> str:
    """本机设备标识：优先环境变量 ``AIGIRL_DEVICE_ID``，回落主机名。

    仅用于同时窗口内的确定性 tie-break（字典序大者胜），不做身份鉴权。
    """
    return (os.environ.get("AIGIRL_DEVICE_ID", "").strip()
            or socket.gethostname())


def build_manifest(store, device_id: str) -> dict:
    """清单：各段条数 + 内容指纹（对端据此算差集，不用数据库 id）。"""
    bundle = store.export_portable()
    sections = {}
    for name, items in bundle["sections"].items():
        sections[name] = {
            "count": len(items),
            "fingerprints": [i.get("fingerprint") for i in items],
        }
    return {
        "format": PORTABLE_FORMAT,
        "schema": PORTABLE_SCHEMA,
        "device_id": device_id,
        "server_time": datetime.utcnow().isoformat(timespec="seconds"),
        "sections": sections,
    }


def build_pull(store, device_id: str) -> dict:
    """本机全量快照包（供对端拉取后本地合并）。"""
    bundle = store.export_portable()
    bundle["device_id"] = device_id
    return bundle


def apply_push(store, bundle: dict, other_device_id: str,
               levels=None, local_device_id: str = None) -> dict:
    """把对端包并入本机，返回统计。

    - 追加型段（messages/summaries/transactions/stickers/audio_clips/settings）：
      委托 ``store.import_portable`` 指纹并集 + 单条失败隔离；
    - 单行段（economy/emotion_state/relationship）：先经 ``merge.py`` 合并，再落库；
    - 幂等键 = 现有指纹 / ``source_event_id``：同一份包推两次，第二次零新增。
    """
    if not isinstance(bundle, dict):
        raise ValueError("同步包必须是对象")
    sections = bundle.get("sections") or {}
    local_device_id = local_device_id or default_device_id()

    # 1) 追加型 + settings 指纹并集（单行段不在导入侧落库，避免整行覆盖）
    stats = store.import_portable(bundle)
    merged: dict = {"economy": None, "emotion_state": None, "relationship": None}
    reader = store.reader

    # 2) economy：整行新者胜；balance 是唯一权威余额，流水不回算它
    remote_econ = (sections.get("economy") or [None])[0]
    if remote_econ:
        local_econ = reader.query_one("SELECT * FROM economy WHERE id=1")
        row = merge.merge_single_row(local_econ, remote_econ,
                                     local_device_id, other_device_id)
        if row:
            store.upsert_economy(row)
            merged["economy"] = {"balance": row.get("balance"),
                                  "updated_at": row.get("updated_at")}

    # 3) emotion_state：单行新者胜（按 persona_id 配对）
    emo_out = []
    for remote in sections.get("emotion_state") or []:
        pid = remote.get("persona_id")
        local = reader.query_one(
            "SELECT * FROM emotion_state WHERE persona_id=?", (pid,))
        row = merge.merge_single_row(local, remote,
                                     local_device_id, other_device_id)
        if row:
            store.upsert_emotion_state(row)
            emo_out.append({"persona_id": pid, "updated_at": row.get("updated_at")})
    merged["emotion_state"] = emo_out

    # 4) relationship：字段级合并（max / 新者胜 / stage 重算）
    rel_out = None
    for remote in sections.get("relationship") or []:
        pid = remote.get("persona_id")
        local = reader.query_one(
            "SELECT * FROM relationship WHERE persona_id=?", (pid,))
        row = merge.merge_relationship(local, remote, local_device_id,
                                        other_device_id, levels)
        if row:
            store.upsert_relationship(row)
            rel_out = {"persona_id": pid, "closeness": row.get("closeness"),
                       "stage": row.get("stage"),
                       "days_together": row.get("days_together"),
                       "today_gain": row.get("today_gain")}
    merged["relationship"] = rel_out

    # 5) 表情软删除传播：同名行按整行新者胜；is_deleted 胜出方覆盖本地
    sticker_out = []
    for remote in sections.get("stickers") or []:
        name = remote.get("name")
        if not name:
            continue
        local = reader.query_one("SELECT * FROM stickers WHERE name=?", (name,))
        if not local:
            continue  # 新行已由导入侧指纹并集落库
        row = merge.merge_single_row(local, remote, local_device_id, other_device_id)
        if int(row.get("is_deleted") or 0) != int(local.get("is_deleted") or 0):
            store.set_sticker_deleted(name, row.get("is_deleted"))
            sticker_out.append({"name": name,
                                 "is_deleted": int(row.get("is_deleted") or 0)})
    merged["stickers"] = sticker_out

    stats["merged_single"] = merged
    return stats
