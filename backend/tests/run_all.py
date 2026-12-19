"""一键全量快测（重构方案 2.1 的聚合入口；约 1~3 分钟）。

运行：python tests/run_all.py
逐套件执行并汇总退出码；任何一套失败整体退出 1。
出网例外：test_image_chat.py 走真实 vision 模型（唯一出网套件）——模型/网络
不可用时它以 **77** 退出（环境失败），本聚合按 ⚠ 跳过、不计入回归。
离线模式：`RUN_ALL_OFFLINE=1` 时显式跳过出网套件（不打真实请求、不计入通过/失败），
回归口径报「非出网 N 套通过 + 出网套件未执行」。
（pytest 框架化评估后搁置：脚本式断言已稳定、覆盖完整，重写收益仅收集器；
将来新增测试若用 pytest 风格，可与此入口并存。）
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)

# 唯一出网套件（真实 vision/chat 模型）；离线开关打开时显式跳过，不打真实请求。
OUTBOUND_SUITES = {"test_image_chat.py"}
OFFLINE = os.environ.get("RUN_ALL_OFFLINE", "") == "1"

# 2026-10-17 编码修复（P 批）：①父进程自身输出钉死 UTF-8+replace——此前在 GBK
# 控制台下打 ✓/✗ 直接抛 UnicodeEncodeError，须外部 PYTHONIOENCODING=utf-8 才能跑；
# ②子进程经 env 钉死 PYTHONIOENCODING=utf-8 并按 utf-8 解码——此前 reader 线程
# 按 GBK 解子进程的 UTF-8 输出，抛 UnicodeDecodeError 刷屏且摘要有损（尾行丢失）。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

_CHILD_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}

SUITES = [
    "test_phase0.py",
    "test_phase1_net.py",
    "test_games.py",
    "test_match3.py",
    "test_pachinko.py",
    "test_fishing.py",
    "test_dice.py",               # G7 骰子对决引擎（§11 九项硬验收，零出网）
    "test_rivalry.py",
    "test_diary.py",
    "test_proactive.py",
    "test_search.py",
    "test_searxng_local.py",
    "test_search_html_sources.py",  # bing/baidu HTML 源解析（固定样本，零出网）
    "test_deepseek_key.py",         # DeepSeek 密钥四分支（手填/槽/环境/未配置）
    "test_connect.py",              # PC 地址发现（候选顺序/超时/60s 缓存/手填优先）
    "test_worldbook.py",
    "test_prompt_builder.py",
    "test_curator.py",
    "test_stickers.py",
    "test_audio.py",              # V-D 语音输入/音频库单测（零出网，假 ASR 引擎）
    "test_tts.py",                # T-D TTS 总管单测（§8.1 八项，零出网/fake 引擎注入）
    "test_tts_tiers.py",          # TTS 三级回落决策矩阵（auto/local/online/system）
    "test_usage.py",              # ASR/TTS 本地用量 jsonl 汇总（近 24h + 本月）
    "test_asr_engine.py",         # ASR 链式降级/实名文案/单模型不降级/用量累加（零出网）
    "test_chain_status.py",       # chain_status 三段快照 + asr_status/usage_status 字段（零出网）
    "test_online_vendors.py",     # 在线 TTS 三供应商：wav/pcm/JSONL/base64/错误映射/迁移（零出网）
    "test_voice_message.py",      # W-B/W-C/W-D 语音消息工具/校验器/合成链单测（零出网）
    "test_image_chat.py",
    "test_economy.py",
    "test_ws_dispatch.py",
    "test_settings_mask.py",
    "test_advanced_config.py",
    "test_relationship.py",
    "test_memory_admin.py",
    "test_intimate_memory.py",
    "test_emotion.py",
    "test_shop.py",
    "test_agent.py",
    "test_model_panel.py",
    "test_last_request.py",
    "test_providers.py",
    "test_thoughts.py",
    "test_model_health.py",
    "test_backup.py",
    "test_schema.py",
    "test_db_crypto.py",
    "test_memory_layers.py",
    # 2026-12-06 后端治理与记忆改造批次新增（总控统一注册）
    "test_budget.py",              # P0-1 预算闸（在途预扣/分档处置/让位聊天）
    "test_db_writer.py",           # L 写队列 per-item Event 精确等待
    "test_data_portability.py",    # P0-3-B 明文内容导出/导入（去重与逐条隔离）
    "test_proactive_cycle.py",     # P1-2 proactive 周期链路 fake-LLM 回归网
    "test_memory_fts.py",          # M-A FTS5 混合检索（含 2 字词命中/降级等价）
    "test_memory_supersede.py",    # M-B 取代链（含幂等守卫/self 豁免）
    "test_memory_correction.py",   # M-C 反馈纠错旁路
    "test_memory_shared_scan.py",  # M-E retrieve/candidates 共用打分
    # 2026-12-09 安卓批新增（P2 加密抽象 + P3 同步内核）
    "test_secret_provider.py",     # DPAPI→provider 抽象（桌面零回归/禁退明文）
    "test_android_cut.py",         # 安卓裁剪模式（搜索闸降级 reason）
    "test_sync.py",                # 内容级双向同步（指纹并集/字段级合并/幂等/鉴权）
]


def main() -> int:
    os.chdir(BACKEND)
    failed = []
    env_skipped = []
    offline_skipped = []
    for suite in SUITES:
        if OFFLINE and suite in OUTBOUND_SUITES:
            offline_skipped.append(suite)
            print(f"⏭ {suite:<22}  离线跳过（RUN_ALL_OFFLINE=1，出网套件未执行）")
            continue
        path = os.path.join(HERE, suite)
        if not os.path.isfile(path):
            failed.append((suite, "missing"))
            continue
        t0 = time.time()
        proc = subprocess.run([sys.executable, path], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=_CHILD_ENV)
        dt = time.time() - t0
        lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]
        tail = lines[-1:] or [""]
        if proc.returncode == 77:
            env_skipped.append(suite)
            mark = "⚠"
        elif proc.returncode == 0:
            mark = "✓"
        else:
            mark = "✗"
        print(f"{mark} {suite:<22} {dt:5.1f}s  {tail[0][:80]}")
        if proc.returncode not in (0, 77):
            failed.append((suite, proc.stdout or proc.stderr or ""))
            print("\n".join((proc.stdout or "").splitlines()[-25:]))
            print("\n".join((proc.stderr or "").splitlines()[-10:]))
    print(f"\n{'=' * 46}")
    if offline_skipped:
        print(f"离线跳过（出网套件，未执行）{len(offline_skipped)} 套："
              f"{', '.join(offline_skipped)}")
    if env_skipped:
        print(f"环境失败（非回归，已跳过）{len(env_skipped)} 套：{', '.join(env_skipped)}")
    if failed:
        print(f"失败 {len(failed)} 套：{', '.join(n for n, _ in failed)}")
        return 1
    passed = len(SUITES) - len(env_skipped) - len(offline_skipped)
    print(f"非出网 {passed} 套通过"
          + (f"（另 {len(env_skipped)} 套环境跳过）" if env_skipped else "")
          + (f"，{len(offline_skipped)} 套出网未执行" if offline_skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
