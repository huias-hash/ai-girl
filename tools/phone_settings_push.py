"""把桌面配置对齐到机内后端（WS save_settings 链路）。

流程：
  1. 读隔离快照目录里的桌面 Config（provider 解密，内存明文）；
  2. 连机内 WS 拉当前 settings（get_settings，脱敏副本）；
  3. 逐字段比对：模型槽位（provider/model/url/api_key）+ 非敏感偏好；
  4. save_settings 写入——api_key 以明文经 WS 上行，落盘由手机 provider
     （Keystore）加密为 ``keystore:`` 前缀；
  5. 再读一次校验：槽位 provider/model/url 与桌面一致、has_api_key=True。

纪律：
  - 不发起 LLM/联网调用；明文 key 不落本机仓库；
  - TTS/ASR 受限项不在此对齐（见报告）：只推音色/开关，不推本机绝对路径与引擎地址；
  - 阶段二才连设备；本脚本可对隔离 PC 后端（8934）做 dry-run 比对。

用法（仓库根目录，系统 Python310）：
    python tools/phone_settings_push.py --ws-url ws://127.0.0.1:8935 \
        --token <机内令牌> [--dry-run] [--verify-persisted]
"""
import argparse
import json
import sys
from pathlib import Path

import _config_sync_common as common


def _nested(path: str, value) -> dict:
    node = value
    for seg in reversed(path.split(".")):
        node = {seg: node}
    return node


def _deep_merge(base: dict, override: dict) -> None:
    for k, v in override.items():
        if k in base and isinstance(base[k], dict) and isinstance(v, dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


def build_target(cfg) -> dict:
    """从桌面配置构造待下发 payload（模型槽位 + 非敏感偏好）。"""
    payload: dict = {"models": {}}
    for slot in common.MODEL_SLOTS:
        payload["models"][slot] = {
            "provider": cfg.get(f"models.{slot}.provider", "") or "",
            "model": cfg.get(f"models.{slot}.model", "") or "",
            "url": cfg.get(f"models.{slot}.url", "") or "",
            "api_key": cfg.get(f"models.{slot}.api_key", "") or "",
        }
    for path in common.NON_SENSITIVE_PATHS:
        value = common.get(cfg, path)
        if value is not None:
            _deep_merge(payload, _nested(path, value))
    return payload


def diff_fields(target: dict, current: dict) -> list:
    """逐字段返回差异；api_key 叶子不参与比对（机内回包为脱敏空串）。"""
    changes = []

    def walk(tnode, cnode, prefix):
        if isinstance(tnode, dict):
            for k, tv in tnode.items():
                walk(tv, (cnode or {}).get(k), f"{prefix}.{k}" if prefix else k)
        elif prefix.endswith(".api_key"):
            return  # 密钥走 has_api_key 校验，不与脱敏空串比
        else:
            cv = cnode
            if tnode != cv:
                changes.append({"path": prefix, "desktop": tnode, "device": cv,
                                "changed": True})

    walk(target, current, "")
    return changes


def _mask(v):
    if isinstance(v, str) and len(v) > 0:
        return f"<str len={len(v)}>"
    return v


def main() -> int:
    ap = argparse.ArgumentParser(description="桌面配置 → 机内后端 settings 对齐")
    ap.add_argument("--ws-url", default="ws://127.0.0.1:8935")
    ap.add_argument("--token", default="", help="机内 AIGIRL_TOKEN；空则不校验")
    ap.add_argument("--adb-token", action="store_true",
                    help="经 adb run-as 读机内 .device_token（bootstrap 落盘）")
    ap.add_argument("--adb-bin", default=r"C:\Users\user\AppData\Local\Android\Sdk\platform-tools\adb.exe")
    ap.add_argument("--adb-serial", default="127.0.0.1:16384")
    ap.add_argument("--source", default=str(common.SNAPSHOT_DIR),
                    help="桌面快照目录（只读）")
    ap.add_argument("--dry-run", action="store_true", help="只比对，不写入")
    ap.add_argument("--verify-persisted", action="store_true",
                    help="写后复读校验 has_api_key；keystore: 前缀由阶段二读落盘文件核对")
    args = ap.parse_args()

    common.bootstrap_env(Path(args.source))
    cfg = common.load_config(Path(args.source))
    target = build_target(cfg)

    token = args.token
    if not token and args.adb_token:
        token = common.read_device_token(args.adb_bin, args.adb_serial)

    print(f"[settings] 桌面快照: {args.source}")
    print("[settings] 待下发模型槽位:")
    for slot in common.MODEL_SLOTS:
        m = target["models"][slot]
        print(f"  - {slot}: provider={m['provider']} model={m['model']} "
              f"url={m['url']} api_key={_mask(m['api_key'])}")

    # 拉机内当前配置
    try:
        current = common.__dict__.get("get_settings")
        import asyncio
        current = asyncio.run(common.get_settings(args.ws_url, token))
    except Exception as e:  # noqa: BLE001
        print(f"[settings] 拉取机内 settings 失败: {e!r}")
        return 2

    changes = diff_fields(target, current)
    if not changes:
        print("[settings] 机内配置与桌面一致，无需写入。")
        return 0

    print(f"[settings] 差异 {len(changes)} 项:")
    for c in changes:
        print(f"  * {c['path']}: 桌面={_mask(c['desktop'])} "
              f"机内={_mask(c['device'])}")

    if args.dry_run:
        print("[settings] dry-run：未写入。")
        return 0

    import asyncio
    result = asyncio.run(common.save_settings(args.ws_url, token, target))
    latest = result["latest"]
    print("[settings] save_settings 完成，回包:", result["ack"])

    # 复读校验：槽位 provider/model/url 对齐、密钥已存在（脱敏副本只给 has_api_key）
    ok = True
    for slot in common.MODEL_SLOTS:
        lt = (latest.get("models") or {}).get(slot) or {}
        tt = target["models"][slot]
        for k in ("provider", "model", "url"):
            if str(lt.get(k, "")) != str(tt[k]):
                ok = False
                print(f"[settings] 校验不一致 {slot}.{k}: 机内={lt.get(k)!r} 桌面={tt[k]!r}")
        if slot in ("chat", "memory", "embedding"):
            if not lt.get("has_api_key"):
                ok = False
                print(f"[settings] 校验提示 {slot}: 机内 has_api_key=False")

    if args.verify_persisted:
        print("[settings] 落盘 keystore: 前缀需阶段二读机内 config.json 核对"
              "（本通道回包为脱敏副本，不回显前缀）。")

    print("[settings] 校验结果:", "通过" if ok else "存在不一致")
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
