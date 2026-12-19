"""字段级合并规则（P3 同步唯一集中处）。

策略对齐《需求/归档/安卓App_20261209/安卓App设计_定案与同步_20261209.md》§2.6 + 本轮追加定案：

- 追加型（messages/transactions/moments/audio_clips/stickers/summaries）：
  指纹去重并集，不在此模块合并（store 导入侧按指纹判重）。
- 单行累计型：
  - ``economy``：整行 ``updated_at`` 新者胜；
  - ``emotion_state``：整行 ``updated_at`` 新者胜；
  - ``relationship``：**字段级**合并——``closeness``/``days_together`` 取 max，
    ``today_gain`` 新者胜，``trust``/``last_active_date`` 新者胜，``first_met_at``
    取更早，``stage`` 不取任一端，由合并后的 ``closeness`` 经 ``relationship.stage_of``
    复用现有阈值重算（禁止在本模块另写魔法数）。
- 时钟：两端 ``updated_at`` 差 < ``TIE_SECONDS`` 视为同时，按 ``device_id``
  字典序**大者胜**（确定性，避免来回翻转）；差 >= 阈值按时间新者胜。
"""
from datetime import datetime
from typing import Optional

from relationship import stage_of

# 同时判定窗口（秒）：两端 updated_at 差在此内视为同时，走 device_id tie-break
TIE_SECONDS = 2.0
# 时钟差告警阈值（秒）：> 5 分钟由客户端 UI 层提示，服务端不改行为
CLOCK_DRIFT_SECONDS = 300.0


def parse_ts(value) -> Optional[float]:
    """把库内/传输里的时间串解析成 epoch 秒；解析失败返回 None（不猜）。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    txt = str(value).strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(txt[:26], fmt).timestamp()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(txt.replace("Z", "")).timestamp()
    except ValueError:
        return None


def _row_ts(row, ts_key: str):
    """时间戳取值：优先 updated_at，缺省回落 created_at（表情/消息等无 updated_at）。"""
    if not row:
        return None
    return row.get(ts_key) or row.get("created_at")


def _pick_newer(local, remote, dev_local: str, dev_remote: str,
                ts_key: str = "updated_at") -> str:
    """返回胜出方标识：'local' 或 'remote'。

    时间都缺失 → local 胜（保守不动本地）；只有一端缺失 → 有时间的一端胜；
    同时窗口内 → device_id 字典序大者胜。
    """
    a = parse_ts(_row_ts(local, ts_key))
    b = parse_ts(_row_ts(remote, ts_key))
    if a is None and b is None:
        return "local"
    if a is None:
        return "remote"
    if b is None:
        return "local"
    if abs(a - b) <= TIE_SECONDS:
        return "local" if str(dev_local) >= str(dev_remote) else "remote"
    return "local" if a >= b else "remote"


def _as_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def merge_single_row(local: Optional[dict], remote: Optional[dict],
                     dev_local: str, dev_remote: str) -> dict:
    """单行整行新者胜（economy / emotion_state 用）。

    任一端缺行 → 用另一端；都缺 → 空 dict（调用方落库前自行判空）。
    """
    if not local:
        return dict(remote or {})
    if not remote:
        return dict(local)
    winner = local if _pick_newer(local, remote, dev_local, dev_remote) == "local" else remote
    return dict(winner)


def merge_relationship(local: Optional[dict], remote: Optional[dict],
                      dev_local: str, dev_remote: str,
                      levels=None) -> dict:
    """relationship 字段级合并（详见模块 docstring）。

    返回合并后的单行 dict；调用方负责落库。``stage`` 由合并后的 closeness 重算。
    """
    if not local:
        base = dict(remote or {})
    elif not remote:
        base = dict(local)
    else:
        base = {}

    if not local or not remote:
        if base:
            base["stage"] = stage_of(_as_float(base.get("closeness")), levels)
        return base

    newer = _pick_newer(local, remote, dev_local, dev_remote)
    new_rec = local if newer == "local" else remote
    old_rec = remote if newer == "local" else local

    closeness = max(_as_float(local.get("closeness")), _as_float(remote.get("closeness")))
    days_together = max(_as_int(local.get("days_together")),
                        _as_int(remote.get("days_together")))

    # first_met_at：取更早的非空日期（认识时间不该被新一端抹掉）
    met_a, met_b = local.get("first_met_at"), remote.get("first_met_at")
    first_met = met_a
    if met_a and met_b:
        first_met = met_a if str(met_a) <= str(met_b) else met_b
    elif met_b:
        first_met = met_b

    merged = {
        "persona_id": local.get("persona_id") or remote.get("persona_id"),
        "closeness": round(closeness, 2),
        # trust / today_gain / last_active_date：新者胜
        "trust": new_rec.get("trust", old_rec.get("trust")),
        "first_met_at": first_met,
        "last_active_date": new_rec.get("last_active_date", old_rec.get("last_active_date")),
        "today_gain": new_rec.get("today_gain", old_rec.get("today_gain")),
        "days_together": days_together,
        "updated_at": new_rec.get("updated_at", old_rec.get("updated_at")),
    }
    # stage 不取任一端：按合并后的 closeness 复用现有阈值函数重算
    merged["stage"] = stage_of(merged["closeness"], levels)
    return merged


def union_by_fingerprint(items: list) -> list:
    """追加型段指纹去重保序（指纹缺失时按整条 JSON 兜底）。"""
    seen = set()
    out = []
    for item in items or []:
        fp = item.get("fingerprint") if isinstance(item, dict) else None
        if fp is None:
            import json as _json
            fp = "raw|" + _json.dumps(item, ensure_ascii=False, sort_keys=True,
                                       default=str)
        if fp in seen:
            continue
        seen.add(fp)
        out.append(item)
    return out


def merge_settings(local_items: list, remote_items: list) -> dict:
    """settings 非敏感键合并：本地已有键本地胜（不被远端覆盖），远端补缺。

    返回 {key: value} 映射；敏感/水位键在 store 导出侧已滤掉，这里只做补缺。
    """
    local_map = {str(i["key"]): i["value"] for i in local_items or [] if i.get("key")}
    for i in remote_items or []:
        key = str(i.get("key") or "")
        if key and key not in local_map:
            local_map[key] = i.get("value")
    return local_map
