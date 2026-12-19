"""离线导出桌面快照可移植包 + 打印对齐清单（只读快照，零 LLM）。

用法：
    python tools/_export_portable.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _config_sync_common as common


def main() -> int:
    common.bootstrap_env()
    cfg = common.load_config()

    print("== 桌面模型槽位（内存明文；只打印 key 长度） ==")
    for slot in common.MODEL_SLOTS:
        m = cfg.get(f"models.{slot}") or {}
        k = m.get("api_key", "") or ""
        print(f"  {slot:11} provider={m.get('provider')} model={m.get('model')} "
              f"url={m.get('url')} key_len={len(k)} "
              f"dpapi_broken={cfg.dpapi_decrypt_failed}")

    print("== 非敏感偏好 ==")
    for path in common.NON_SENSITIVE_PATHS:
        print(f"  {path} = {common.get(cfg, path)}")

    store = common.open_store()
    bundle = common.export_portable(store)
    common.PORTABLE_JSON.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    store.reader.close()

    print("== 可移植包段条数 ==")
    print(json.dumps(bundle["counts"], ensure_ascii=False))
    print(f"portable -> {common.PORTABLE_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
