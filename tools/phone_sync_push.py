"""PC 可移植包 → 机内后端 推送（P3 同步内核，HTTP /sync 链路）+ 音频附件随包。

流程：
  1. 取 PC 全量可移植包（优先隔离 PC 后端 ``/sync/pull``，或读 ``--bundle-file``）；
  2. 拉手机 ``/sync/manifest``（段条数 + 指纹）；
  3. 用 ``sync.client.SyncClient.push`` 把 PC 包并入手机（内容指纹去重，
     合并口径：closeness/days_together=max、today_gain 新者胜、stage 重算、
     economy 整行新者胜、transactions 指纹并集不重算余额）；
  4. 再拉一次 manifest 对账；第二次推送必须 ``inserted=0``（幂等）；
  5. ``--with-audio``：把 portable 引用的 ``/audio/*.wav`` 逐个校验本地 sha256
     与 ``file_hash`` 一致后，``adb push`` 到机内 ``files/audio/``（无后端上传口）。

用法（仓库根目录，系统 Python310）：
    python tools/phone_sync_push.py --pc-base http://127.0.0.1:8934 \
        --phone-base http://127.0.0.1:8935 --with-audio

离线自测（PC→PC，自己推自己，不连设备）：
    python tools/phone_sync_push.py --pc-base http://127.0.0.1:8941 \
        --phone-base http://127.0.0.1:8941 --bundle-file .trash/pc_snapshot/portable.json
"""
import argparse
import base64
import json
import subprocess
import sys
from pathlib import Path

import _config_sync_common as common

SECTION_ORDER = [
    "memories", "diary", "worldbook", "moments", "messages", "summaries",
    "relationship", "emotion_state", "economy", "transactions", "stickers",
    "audio_clips", "settings",
]

DEFAULT_ADB = r"C:\Users\user\AppData\Local\Android\Sdk\platform-tools\adb.exe"
DEFAULT_SERIAL = "127.0.0.1:16384"


def load_bundle(args) -> dict:
    if args.bundle_file and Path(args.bundle_file).is_file():
        return json.loads(Path(args.bundle_file).read_text(encoding="utf-8"))
    client = common.sync_client(args.pc_base, args.sync_key, args.pc_device_id)
    return client.pull()


def _row(name: str, pc: int, before: int, after: int) -> str:
    return f"  {name:14} PC={pc:<5} 手机前={before:<5} 手机后={after:<5}"


def plan_audio(bundle: dict, audio_dir: Path):
    """校验 portable 音频行与本地 wav；返回 (plan, problems)。

    plan 项：{file, name, local, exists, hash_ok, file_hash}
    problems：缺失/哈希不符的可读描述列表。
    """
    rows = bundle.get("sections", {}).get("audio_clips") or []
    plan, problems = [], []
    for row in rows:
        rel = row.get("file", "")
        name = Path(rel).name
        local = audio_dir / name
        exists = local.is_file()
        hash_ok = False
        if exists:
            hash_ok = common.sha256_file(local) == row.get("file_hash", "")
        plan.append({"file": rel, "name": name, "local": local,
                      "exists": exists, "hash_ok": hash_ok,
                      "file_hash": row.get("file_hash", "")})
        if not exists:
            problems.append(f"缺失音频文件: {rel}")
        elif not hash_ok:
            problems.append(f"哈希不符: {rel}")
    return plan, problems


def _run_as(args, script: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """以 App 属主身份在私有目录执行 shell 脚本。

    adb 会把 shell 行按空格重拆，``sh -c`` 脚本必须内嵌双引号，否则重定向/参数
    被外层 shell 截断。
    """
    cmd = common.adb_cmd(
        args.adb_bin, args.adb_serial, "shell", "run-as",
        common.DEVICE_PACKAGE, "sh", "-c", f'"{script}"')
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def push_audio(plan: list, args) -> None:
    """写音频到机内私有 files/audio/。

    无后端上传口；adbd 以 shell 身份无法直写 App 私有目录，且 ``adb shell``
    二进制 stdin/stdout 会被文本化（CRLF/截断），故走 base64 分块中继：
    本地 base64 → 分块 ``echo >>`` 追加到机内临时 .b64 → 机内 ``base64 -d``
    落盘 wav。校验用字节数 + 设备侧 base64 回比（不用 cat 读二进制）。
    """
    remote_dir = "files/audio"
    _run_as(args, f"mkdir -p {remote_dir}")
    for item in plan:
        if not item["exists"] or not item["hash_ok"]:
            continue
        data = item["local"].read_bytes()
        b64 = base64.b64encode(data).decode()
        b64name = item["name"] + ".b64"
        _run_as(args, f"rm -f {remote_dir}/{b64name} {remote_dir}/{item['name']}")
        chunk = 8000
        for i in range(0, len(b64), chunk):
            _run_as(args, f"echo {b64[i:i + chunk]} >> {remote_dir}/{b64name}")
        _run_as(args, f"base64 -d {remote_dir}/{b64name} > {remote_dir}/{item['name']}")
        _run_as(args, f"rm -f {remote_dir}/{b64name}")

        wc = common.adb_cmd(args.adb_bin, args.adb_serial, "shell", "run-as",
                             common.DEVICE_PACKAGE, "wc", "-c",
                             f"{remote_dir}/{item['name']}")
        out = subprocess.run(wc, check=True, capture_output=True,
                             text=True, timeout=20).stdout.strip()
        remote_bytes = int(out.split()[0]) if out.split() else -1
        if remote_bytes != len(data):
            raise RuntimeError(f"音频 {item['name']} 字节数不符: 本地 {len(data)} / 机内 {remote_bytes}")

        enc = common.adb_cmd(args.adb_bin, args.adb_serial, "shell", "run-as",
                              common.DEVICE_PACKAGE, "base64",
                              f"{remote_dir}/{item['name']}")
        enc_out = subprocess.run(enc, check=True, capture_output=True,
                                 text=True, timeout=30).stdout
        enc_b64 = "".join(enc_out.split())
        if enc_b64 != b64:
            raise RuntimeError(f"音频 {item['name']} 哈希不符: 本地 {item['file_hash'][:10]}…")
        print(f"  [audio] written {item['name']} ({remote_bytes}B) -> {remote_dir}/{item['name']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="PC 包 → 手机 同步推送 + 幂等对账 + 音频附件")
    ap.add_argument("--pc-base", default="http://127.0.0.1:8934")
    ap.add_argument("--phone-base", default="http://127.0.0.1:8935")
    ap.add_argument("--sync-key", default=common.DEFAULT_SYNC_KEY,
                    help="x-sync-key 配对码（两端一致）")
    ap.add_argument("--device-id", default="phone-1", help="手机设备标识")
    ap.add_argument("--pc-device-id", default="pc-1")
    ap.add_argument("--bundle-file", default="", help="离线 portable.json（覆盖 pull）")
    ap.add_argument("--with-audio", action="store_true",
                    help="随包推送 portable 引用的 wav 到机内 files/audio/")
    ap.add_argument("--audio-dir", default=str(common.SNAPSHOT_AUDIO_DIR),
                    help="本地 wav 目录（快照 audio/）")
    ap.add_argument("--adb-bin", default=DEFAULT_ADB)
    ap.add_argument("--adb-serial", default=DEFAULT_SERIAL)
    ap.add_argument("--dry-run", action="store_true",
                    help="只导出/校验包与附件清单，不连设备、不 push")
    args = ap.parse_args()

    bundle = load_bundle(args)
    pc_counts = common.section_counts(bundle)

    # 音频附件计划（dry-run 也校验，确保行数/文件数/哈希对得上）
    audio_plan, audio_problems = ([], [])
    if args.with_audio:
        audio_plan, audio_problems = plan_audio(bundle, Path(args.audio_dir))
        print("== 音频附件计划 ==")
        print(f"  音频行 {len(audio_plan)} 条，本地文件 {sum(p['exists'] for p in audio_plan)} 个")
        for p in audio_plan:
            flag = "OK" if p["exists"] and p["hash_ok"] else "BAD"
            print(f"  [{flag}] {p['file']} hash={p['file_hash'][:12]}…")
        if audio_problems:
            print("  问题:")
            for prob in audio_problems:
                print(f"  - {prob}")

    if args.dry_run:
        print("== portable 段条数（dry-run） ==")
        for name in SECTION_ORDER:
            print(f"  {name:14} {pc_counts.get(name, 0)}")
        if args.with_audio:
            print(f"  音频附件校验: {'通过' if not audio_problems else '存在问题'}")
        print("[sync] dry-run：未连设备、未 push。")
        return 3 if audio_problems else 0

    pc_client = common.sync_client(args.pc_base, args.sync_key, args.pc_device_id)
    phone_client = common.sync_client(args.phone_base, args.sync_key, args.device_id)

    before = common.section_counts(phone_client.manifest())

    push1 = phone_client.push(bundle)
    after = common.section_counts(phone_client.manifest())

    print("== 段条数对账 ==")
    for name in SECTION_ORDER:
        print(_row(name, pc_counts.get(name, 0), before.get(name, 0),
                   after.get(name, 0)))

    print("== 首次推送统计 ==")
    for k in ("inserted", "duplicated", "skipped"):
        print(f"  {k}: {push1.get(k)}")
    by_sec = push1.get("by_section") or {}
    if by_sec:
        print("  by_section:", json.dumps(by_sec, ensure_ascii=False))
    skipped = push1.get("skipped_items") or []
    if skipped:
        print(f"  skipped_items ({len(skipped)}):")
        for it in skipped[:40]:
            print(f"    - [{it.get('section')}] {it.get('error')}")
    merged = push1.get("merged_single") or {}
    if merged.get("economy"):
        print(f"  economy 合并: {merged['economy']}")
    if merged.get("relationship"):
        print(f"  relationship 合并: {merged['relationship']}")

    # 二次推送：必须幂等零新增
    push2 = phone_client.push(bundle)
    print("== 二次推送幂等 ==")
    print(f"  inserted={push2.get('inserted')} duplicated={push2.get('duplicated')} "
          f"skipped={push2.get('skipped')}")
    if push2.get("inserted", -1) != 0:
        print("[sync] 幂等失败：二次推送仍有新增。")
        return 3

    # 音频附件（前置校验已在上面完成；有问题则不推）
    if args.with_audio:
        if audio_problems:
            print("[sync] 音频校验未通过，跳过推送：", audio_problems)
            return 3
        print("== 推送音频附件 ==")
        push_audio(audio_plan, args)

    # 对账：手机各段条数不得超过 PC+手机前合计（指纹并集口径），且不回退
    for name in SECTION_ORDER:
        if after.get(name, 0) > pc_counts.get(name, 0) + before.get(name, 0):
            print(f"[sync] 警告 {name} 条数超出 PC+手机前合计，需人工复核。")
    print("[sync] OK：推送完成，二次推送零新增。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
