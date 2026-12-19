"""本地用量统计（契约 §5c）：纯展示、不算钱、不做扣费。

- ASR：``DATA_DIR/usage/asr.jsonl``，每行 ``{ts, model, seconds, billed, est_cost, ok}``；
- TTS：``DATA_DIR/usage/tts.jsonl``，每行 ``{ts, chars, est_cost, ok}``；
- 汇总只读：近 24h + 本月的次数 / 时长（秒）或字数 / 估算金额（元）。

文件损坏/缺行一律容错跳过，绝不抛到聊天主链。
"""
import json
import logging
import os
import time

logger = logging.getLogger(__name__)


def _usage_dir() -> str:
    data_dir = os.environ.get("DATA_DIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    return os.path.join(data_dir, "usage")


def _path(kind: str) -> str:
    return os.path.join(_usage_dir(), f"{kind}.jsonl")


def _append(kind: str, record: dict) -> None:
    try:
        os.makedirs(_usage_dir(), exist_ok=True)
        record = {"ts": round(time.time(), 3), **record}
        with open(_path(kind), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as e:  # noqa: BLE001  用量账写失败不阻断主流程
        logger.warning("用量记录写入失败（%s）: %s", kind, e)


def record_asr(model: str, seconds: float, billed: bool, est_cost: float,
               ok: bool) -> None:
    _append("asr", {"model": model, "seconds": round(float(seconds or 0), 3),
                     "billed": bool(billed), "est_cost": round(float(est_cost or 0), 6),
                     "ok": bool(ok)})


def record_tts(chars: int, est_cost: float, ok: bool) -> None:
    _append("tts", {"chars": int(chars or 0),
                    "est_cost": round(float(est_cost or 0), 6), "ok": bool(ok)})


def _read(kind: str) -> list[dict]:
    path = _path(kind)
    if not os.path.exists(path):
        return []
    rows: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as e:  # noqa: BLE001
        logger.warning("用量读取失败（%s）: %s", kind, e)
    return rows


def _bucket(rows: list[dict], *, seconds_key: str, since: float) -> dict:
    items = [r for r in rows if isinstance(r.get("ts"), (int, float)) and r["ts"] >= since]
    count = len(items)
    seconds = round(sum(float(r.get(seconds_key) or 0) for r in items), 3)
    est_cost = round(sum(float(r.get("est_cost") or 0) for r in items), 6)
    out: dict[str, object] = {"count": count, "est_cost": est_cost}
    out[seconds_key] = seconds
    return out


def summary(kind: str, *, seconds_key: str) -> dict:
    """近 24h + 本月汇总。``seconds_key``：asr=``seconds``，tts=``chars``。"""
    rows = _read(kind)
    now = time.time()
    month_start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, 0))
    return {
        "last_24h": _bucket(rows, seconds_key=seconds_key, since=now - 86400),
        "month": _bucket(rows, seconds_key=seconds_key, since=month_start),
    }


def asr_summary() -> dict:
    return summary("asr", seconds_key="seconds")


def tts_summary() -> dict:
    return summary("tts", seconds_key="chars")
