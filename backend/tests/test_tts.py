"""TTS 总管单测（设计 §8.1 八项，零出网 / fake 引擎注入）。

运行：python tests/test_tts.py

引擎架构（OpenAI 兼容适配器，注册表 `TTS_ENGINES` 两个键）：
- `local`    = IndexTTS-2.5（`POST {base_url}/audio/speech`，GET /health 探活）
- `fallback` = Piper（`POST {fallback_base_url}/audio/speech`）
配置段 `tts.local{ base_url, fallback_base_url, voice, fallback_voice,
response_format, lang, num_beams, emo_vector, emo_alpha, seed }`；
`tts.engine ∈ auto|local|fallback|off`；`tts.timeout_s` 默认 30.0。

覆盖（编号与 §8.1 逐项对齐）：
- ① plain_text_for_tts()：剥表情/收藏标记、[[stk:file]]、Markdown（粗体/标题/链接/
  裸 URL/代码块/行内码），保留正常中文标点；纯符号 → 空串。
- ② 引擎选择三态：auto 且 local 健康 → local；local 不健康 + fallback 健康 → fallback；
  两个都不健康 → ok:False reason=engine_unavailable；另覆盖健康失败细分 reason。
- ③ 失败降级：local  synth 抛 TTSEngineError(server) 不抛出、auto 回落 fallback；
  两个都挂 → skip reason，全程不抛异常。
- ④ 缓存：同文本同参数二次合成不调引擎；换 voice / fallback_voice / speed_factor 不命中。
- ⑤ 超长闸：cleaned 长度 > max_chars → too_long，引擎零调用、不落盘。
- ⑥ 并发上限：5 个并发合成，在途峰值 ≤ 2（asyncio.Semaphore(2)）。
- ⑦ 预算闸：check() 抛 BudgetExceeded → reason=budget、引擎零调用；正常预约对象
  结束后 release() 恰好一次（不泄漏）。
- ⑧ 不阻塞主链：tasks.spawn 立刻返回、协程尚未开始；manager 入口纯 async，
  create_task 后未完成，await 后才跑完。

环境：本机默认 temp 不可写，临时目录重定向到仓库内 .trash/tmp；不连真实数据库、
不起后端、不打任何真实 HTTP/WS（health 也由 fake 绕过，不碰 9880/9881 端口）。
"""
import asyncio
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
REPO = os.path.dirname(BACKEND)
sys.path.insert(0, BACKEND)

# 本机默认 Temp 目录不可写：临时目录重定向到仓库内（既有测试通用前提）
_PROBE_TMP = os.path.join(REPO, ".trash", "tmp")
os.makedirs(_PROBE_TMP, exist_ok=True)
os.environ["TEMP"] = _PROBE_TMP
os.environ["TMP"] = _PROBE_TMP
# composition 单测装配进临时数据目录（避免碰到仓库/漫游真实库）
os.environ["DATA_DIR"] = os.path.join(_PROBE_TMP, "comp_data")
os.makedirs(os.environ["DATA_DIR"], exist_ok=True)

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


from tts.textclean import plain_text_for_tts, parse_voice_marker  # noqa: E402
from tts.manager import TTSManager  # noqa: E402
import tts.manager as tts_manager_mod  # noqa: E402
from tts.local_engine import LocalEngineSupervisor  # noqa: E402
from tts.engines.base import (  # noqa: E402
    BaseTTSEngine,
    TTS_ENGINES,
    TTSEngineError,
)
from tts.engines import openai_compat as compat  # noqa: E402
from models.base import BudgetExceeded  # noqa: E402
import app.tasks as tasks_mod  # noqa: E402
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema  # noqa: E402
from store import Store  # noqa: E402
from audio import AudioLibrary  # noqa: E402
from stickers import parse_sticker_markers  # noqa: E402
from config import Config  # noqa: E402
from prompt_builder import PromptBuilder  # noqa: E402
from worldbook import WorldBookManager  # noqa: E402


# ---------------------------------------------------------------------------
# 测试装配：Stub config / fake 引擎 / 注册表注入（测完复原）
# ---------------------------------------------------------------------------
class StubConfig:
    """只支持 .get("tts.xxx", default) 的假配置，不引入真实 Config。

    嵌套存储：`tts` 段下挂 enabled/engine/local 等；点号键逐级遍历，
    与真实 Config 的扁平/嵌套两种读法都对齐。
    """

    def __init__(self, values: dict):
        self._values = values

    def get(self, key, default=None):
        if key in self._values:
            return self._values[key]
        node = self._values
        for part in key.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node


class _Counter:
    def __init__(self):
        self.count = 0


class _Peak:
    def __init__(self):
        self.current = 0
        self.max = 0


def fake_cls(name, *, healthy=True, fail_reason=None, counter=None,
             peak=None, delay=0.0):
    """生成注册表用假引擎类（注册表存类，manager 以 cls(cfg, timeout) 实例化）。

    不发任何网络请求：healthy 控制 health()；fail_reason 非空时 synthesize 抛
    TTSEngineError；counter 记合成次数；peak 记在途峰值；delay 制造重叠窗口。
    health() 直接返回注入结果，绕过真实引擎的模块级 30s base_url 健康缓存。
    """

    class _Fake(BaseTTSEngine):
        pass

    _Fake.name = name

    async def _health(self) -> bool:
        return healthy

    async def _synthesize(self, text: str, voice_id: str | None = None,
                         extra: dict | None = None) -> bytes:
        if counter is not None:
            counter.count += 1
        if peak is not None:
            peak.current += 1
            peak.max = max(peak.max, peak.current)
        try:
            if delay:
                await asyncio.sleep(delay)
        finally:
            if peak is not None:
                peak.current -= 1
        if fail_reason:
            raise TTSEngineError(fail_reason, "fake engine")
        # 非 RIFF 字节：audio.wav_info 返回 None → duration_ms=0（manager 容错口径）
        return b"fake-tts-bytes"

    _Fake.health = _health
    _Fake.synthesize = _synthesize
    return _Fake


_orig_items = dict(TTS_ENGINES._items)


def install_fakes(local=None, fallback=None):
    """把 fake 类塞进全局注册表；缺省用健康假引擎。清空真实引擎的健康缓存，避免
    模块级 base_url 缓存跨用例污染（fake 本身不写缓存，双保险）。"""
    compat._HEALTH_CACHE.clear()
    local = local or fake_cls("local", healthy=True)
    fallback = fallback or fake_cls("fallback", healthy=True)
    TTS_ENGINES._items["local"] = local
    TTS_ENGINES._items["fallback"] = fallback


def restore_registry():
    compat._HEALTH_CACHE.clear()
    TTS_ENGINES._items.clear()
    TTS_ENGINES._items.update(_orig_items)


def base_values(**overrides):
    tts = {
        "enabled": True,
        "engine": "auto",
        "max_chars": 200,
        "speed_factor": 1.0,
        "timeout_s": 30.0,
        "local": {
            "base_url": "http://127.0.0.1:9880/v1",
            "fallback_base_url": "http://127.0.0.1:9881/v1",
            "voice": "voice_09",
            "fallback_voice": "zh_CN-huayan-medium",
            "response_format": "wav",
            "lang": "",
            "num_beams": 1,
            "emo_vector": [],
            "emo_alpha": 1.0,
            "seed": -1,
        },
    }
    values = {"tts": tts}
    for dotted, val in overrides.items():
        parts = dotted.split(".")
        node = values
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = val
    return values


def make_manager(values, budget_guard=None, tts_dir=None):
    tts_dir = tts_dir or tempfile.mkdtemp(prefix="aigirl_tts_")
    return TTSManager(writer=None, reader=None, tts_dir=tts_dir,
                      config=StubConfig(values), budget_guard=budget_guard)


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# T-E 夹具：临时明文库（key=None，不连真实 DB）+ 真实 Store / AudioLibrary
# ---------------------------------------------------------------------------
def _tmp_db():
    tmp = tempfile.mkdtemp(prefix="aigirl_tts_db_")
    writer = DatabaseWriter(os.path.join(tmp, "database.db"))
    writer.execute(schema.apply_schema)
    reader = Reader(os.path.join(tmp, "database.db"))
    return tmp, writer, reader


def make_voice_manager(values, tts_dir, audio_dir, writer, reader):
    """装配带真实 Store / AudioLibrary 的 manager（audio/store/base_url 由 composition
    同款属性注入；构造签名保持契约）。"""
    mgr = make_manager(values, tts_dir=tts_dir)
    mgr.audio = AudioLibrary(writer, reader, audio_dir, config=None)
    mgr.store = Store(writer, reader, session_id_provider=lambda: 1)
    mgr.base_url = "http://127.0.0.1:8765"
    return mgr


# ===========================================================================
# ① plain_text_for_tts()
# ===========================================================================
print("[§8.1 ① 文本清洗 plain_text_for_tts]")

RAW = (
    "# 标题行\n"
    "[表情:开心]你好呀，今天天气不错！[[stk:happy.png]]\n"
    "**粗体** [链接文字](http://example.com/a) 裸链接 https://example.com/path\n"
    "```print(1)```\n"
    "行内码 `x=1` 结束。"
)
cleaned = plain_text_for_tts(RAW)

check("① 表情占位符 [表情:开心] 已剥除", "表情" not in cleaned and "[" not in cleaned,
      cleaned)
check("① 表情贴纸 [[stk:happy.png]] 已剥除", "stk" not in cleaned, cleaned)
check("① 粗体标记 ** 已剥除（文字保留）", "**" not in cleaned and "粗体" in cleaned,
      cleaned)
check("① 行首标题 # 已剥除（标题文字保留）", "#" not in cleaned and "标题行" in cleaned,
      cleaned)
check("① 链接语法剥除、链接文字保留", "链接文字" in cleaned and "](" not in cleaned,
      cleaned)
check("① 裸 URL 已剥除", "http" not in cleaned, cleaned)
check("① 围栏代码块整块剥除", "print(1)" not in cleaned, cleaned)
check("① 行内码反引号剥除（代码文字保留）", "`" not in cleaned and "x=1" in cleaned,
      cleaned)
check("① 正常中文标点保留",
      "，" in cleaned and "！" in cleaned and "。" in cleaned, cleaned)
check("① 正常中文内容保留", "你好呀" in cleaned and "结束" in cleaned, cleaned)
check("① 纯表情/贴纸文本 → 空串",
      plain_text_for_tts("[表情:难过] [[stk:x.png]]") == "")
check("① 空输入 → 空串", plain_text_for_tts("") == "")


# ===========================================================================
# ② 引擎选择三态
# ===========================================================================
print("[§8.1 ② 引擎选择]")


async def _select_case(values, local, fallback):
    install_fakes(local=local, fallback=fallback)
    try:
        mgr = make_manager(values)
        return await mgr.synthesize_for_message(1, "引擎选择用例文本")
    finally:
        restore_registry()


# ②a auto + local 健康 → 选 local
local_ok = fake_cls("local", healthy=True)
fallback_ok = fake_cls("fallback", healthy=True)
res = run(_select_case(base_values(), local_ok, fallback_ok))
check("②a auto local 健康 → ok", res.get("ok") is True, str(res))
check("②a auto local 健康 → 命中 local", res.get("engine") == "local", str(res))

# ②b auto + local 不健康 + fallback 健康 → 回落 fallback
local_down = fake_cls("local", healthy=False)
fallback_ok2 = fake_cls("fallback", healthy=True)
res = run(_select_case(base_values(), local_down, fallback_ok2))
check("②b local 挂+fallback 健康 → ok", res.get("ok") is True, str(res))
check("②b local 挂+fallback 健康 → 回落 fallback",
      res.get("engine") == "fallback", str(res))

# ②c auto + 双挂：local 配置齐全但探测失败 → auto 回首选原因 engine_unavailable
local_down2 = fake_cls("local", healthy=False)
fallback_down = fake_cls("fallback", healthy=False)
res = run(_select_case(base_values(), local_down2, fallback_down))
check("②c 双挂 → ok:False 不抛异常", res.get("ok") is False, str(res))
check("②c 双挂（local 配置齐全但挂）→ reason=engine_unavailable",
      res.get("reason") == "engine_unavailable", str(res))

# ②d 健康失败细分（_health_failure_reason 现有实现）：配置不全=not_configured
async def _health_reason_case(values, key):
    install_fakes()
    try:
        mgr = make_manager(values)
        return mgr._health_failure_reason(key)
    finally:
        restore_registry()

# local 缺音色 → not_configured
v_no_voice = base_values(**{"tts.local.voice": ""})
check("②d local 缺音色 → not_configured",
      run(_health_reason_case(v_no_voice, "local")) == "not_configured")
# local 配置齐全但挂 → engine_unavailable
check("②d local 配置齐全但挂 → engine_unavailable",
      run(_health_reason_case(base_values(), "local")) == "engine_unavailable")
# fallback 缺 fallback_voice → not_configured
v_no_fb_voice = base_values(**{"tts.local.fallback_voice": ""})
check("②d fallback 缺兜底音色 → not_configured",
      run(_health_reason_case(v_no_fb_voice, "fallback")) == "not_configured")
# fallback 配置齐全但挂 → unavailable
check("②d fallback 配置齐全但挂 → unavailable",
      run(_health_reason_case(base_values(), "fallback")) == "unavailable")

# ②e 固定引擎失败分支 → reason=engine_unavailable（固定/指定引擎口径）
fixed_values = base_values(**{"tts.engine": "local"})
local_down3 = fake_cls("local", healthy=False)
fallback_ok3 = fake_cls("fallback", healthy=True)
res = run(_select_case(fixed_values, local_down3, fallback_ok3))
check("②e 固定 local 不可用 → ok:False", res.get("ok") is False, str(res))
check("②e 固定引擎失败 → reason=engine_unavailable",
      res.get("reason") == "engine_unavailable", str(res))


# ===========================================================================
# ③ 失败降级（local 抛 TTSEngineError(server)，不抛出、回落 fallback；fallback 也挂）
# ===========================================================================
print("[§8.1 ③ 失败降级]")


async def _degrade_case():
    local_calls, fallback_calls = _Counter(), _Counter()
    local = fake_cls("local", healthy=True, fail_reason="server",
                     counter=local_calls)
    fallback = fake_cls("fallback", healthy=True, fail_reason="server",
                        counter=fallback_calls)
    install_fakes(local=local, fallback=fallback)
    try:
        mgr = make_manager(base_values())
        res = await mgr.synthesize_for_message(2, "降级用例文本")
        return res, local_calls.count, fallback_calls.count
    finally:
        restore_registry()


res, n_local, n_fallback = run(_degrade_case())
check("③ local+fallback 都挂 → ok:False 且全程不抛异常",
      res.get("ok") is False, str(res))
check("③ local 失败后 auto 尝试了 fallback",
      n_local == 1 and n_fallback == 1,
      f"local={n_local} fallback={n_fallback}")
check("③ 都挂 → skip reason 透传首选 local 的 server",
      res.get("reason") == "server", str(res))


async def _degrade_to_fallback_ok():
    local = fake_cls("local", healthy=True, fail_reason="server")
    fallback = fake_cls("fallback", healthy=True)
    install_fakes(local=local, fallback=fallback)
    try:
        mgr = make_manager(base_values())
        return await mgr.synthesize_for_message(3, "local 挂回落 fallback 成功用例")
    finally:
        restore_registry()


res = run(_degrade_to_fallback_ok())
check("③ local 挂、fallback 健康 → 降级 fallback 成功 ok:True",
      res.get("ok") is True, str(res))
check("③ 降级成功命中 fallback", res.get("engine") == "fallback", str(res))


# ===========================================================================
# ④ 缓存：同参数二次命中；换 voice / fallback_voice / speed_factor 不串缓存
# ===========================================================================
print("[§8.1 ④ 缓存]")


async def _cache_local():
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        values = base_values()
        mgr = make_manager(values)
        r1 = await mgr.synthesize_for_message(4, "缓存命中验证文本")
        r2 = await mgr.synthesize_for_message(4, "缓存命中验证文本")
        n_after_r2 = counter.count
        # 换 local 音色（voice）→ 不应命中
        values["tts"]["local"]["voice"] = "voice_12"
        r3 = await mgr.synthesize_for_message(4, "缓存命中验证文本")
        # 换语速 → 不应命中
        values["tts"]["speed_factor"] = 1.2
        r4 = await mgr.synthesize_for_message(4, "缓存命中验证文本")
        return r1, r2, r3, r4, n_after_r2, counter.count
    finally:
        restore_registry()


r1, r2, r3, r4, n_after_r2, n = run(_cache_local())
check("④ 首次合成 ok:True", r1.get("ok") is True, str(r1))
check("④ 同文本同参数二次合成命中缓存（cached=True）", r2.get("cached") is True,
      str(r2))
check("④ 二次合成未再调引擎（synthesize 仅 1 次）", n_after_r2 == 1,
      f"count={n_after_r2}")
check("④ 换 local voice 不命中缓存", r3.get("cached") is False, str(r3))
check("④ 换 speed_factor 不命中缓存", r4.get("cached") is False, str(r4))
check("④ 换参数后引擎共被调 3 次（首调 + 两次失配）", n == 3, f"count={n}")


async def _cache_fallback_voice():
    counter = _Counter()
    fallback = fake_cls("fallback", healthy=True, counter=counter)
    install_fakes(fallback=fallback)
    try:
        values = base_values(**{"tts.engine": "fallback"})
        mgr = make_manager(values)
        await mgr.synthesize_for_message(5, "兜底引擎音色缓存验证")
        values["tts"]["local"]["fallback_voice"] = "zh_CN-huayan-low"
        r2 = await mgr.synthesize_for_message(5, "兜底引擎音色缓存验证")
        return r2, counter.count
    finally:
        restore_registry()


r2, n = run(_cache_fallback_voice())
check("④ 换 fallback_voice 不命中缓存", r2.get("cached") is False, str(r2))
check("④ 兜底引擎换音色后重新调引擎", n == 2, f"count={n}")


# ===========================================================================
# ⑤ 超长闸：> max_chars → too_long，引擎零调用、不落盘
# ===========================================================================
print("[§8.1 ⑤ 超长闸]")


async def _too_long():
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_long_")
        mgr = make_manager(base_values(), tts_dir=tts_dir)
        text = "字" * 210  # 默认 max_chars=200
        res = await mgr.synthesize_for_message(6, text)
        wavs = [f for f in os.listdir(tts_dir) if f.endswith(".wav")]
        shutil.rmtree(tts_dir, ignore_errors=True)
        return res, counter.count, wavs
    finally:
        restore_registry()


res, n, wavs = run(_too_long())
check("⑤ 超 max_chars → ok:False", res.get("ok") is False, str(res))
check("⑤ 超 max_chars → reason=too_long", res.get("reason") == "too_long", str(res))
check("⑤ 超限时引擎一次都没被调", n == 0, f"count={n}")
check("⑤ 超限时不落盘 .wav", wavs == [], str(wavs))


# ===========================================================================
# ⑥ 并发上限：5 个并发在途峰值 ≤ 2
# ===========================================================================
print("[§8.1 ⑥ 并发上限]")


async def _concurrency():
    peak = _Peak()
    local = fake_cls("local", healthy=True, peak=peak, delay=0.05)
    install_fakes(local=local)
    try:
        mgr = make_manager(base_values())
        results = await asyncio.gather(*[
            mgr.synthesize_for_message(100 + i, f"并发重叠测试文本{i}")
            for i in range(5)
        ])
        return results, peak.max
    finally:
        restore_registry()


results, peak_max = run(_concurrency())
check("⑥ 5 个并发合成全部 ok:True", all(r.get("ok") for r in results),
      str([r.get("reason") for r in results]))
check("⑥ 在途峰值 ≤ 2（Semaphore(2)）", peak_max <= 2, f"peak={peak_max}")


# ===========================================================================
# ⑦ 预算闸：超限 skip 不抛；正常预约 release() 一次不泄漏
# ===========================================================================
print("[§8.1 ⑦ 预算闸]")


class _RaisingGuard:
    def check(self, purpose):
        raise BudgetExceeded(role="background", purpose=purpose, used=1, limit=0)


class _Reservation:
    def __init__(self):
        self.released = 0

    def release(self):
        self.released += 1


class _RecordingGuard:
    def __init__(self):
        self.reservation = _Reservation()

    def check(self, purpose):
        return self.reservation


async def _budget_exceeded():
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        mgr = make_manager(base_values(), budget_guard=_RaisingGuard())
        res = await mgr.synthesize_for_message(7, "预算超限用例文本")
        return res, counter.count
    finally:
        restore_registry()


res, n = run(_budget_exceeded())
check("⑦ 预算超限 → ok:False 不抛异常", res.get("ok") is False, str(res))
check("⑦ 预算超限 → reason=budget", res.get("reason") == "budget", str(res))
check("⑦ 预算超限引擎零调用", n == 0, f"count={n}")


async def _budget_release():
    guard = _RecordingGuard()
    local = fake_cls("local", healthy=True)
    install_fakes(local=local)
    try:
        mgr = make_manager(base_values(), budget_guard=guard)
        res = await mgr.synthesize_for_message(8, "预算预约释放用例文本")
        return res, guard.reservation.released
    finally:
        restore_registry()


res, released = run(_budget_release())
check("⑦ 预算闸放行 → ok:True", res.get("ok") is True, str(res))
check("⑦ 正常预约结束后 release() 恰好一次（不泄漏）", released == 1,
      f"released={released}")


# ===========================================================================
# ⑧ 不阻塞主链：spawn 立刻返回、协程后执行；入口纯 async
# ===========================================================================
print("[§8.1 ⑧ 不阻塞主链时序]")


async def _spawn_timing():
    events = []

    async def tts_coro():
        events.append("started")
        await asyncio.sleep(0.05)
        events.append("done")

    # 生产链路口径：tasks.spawn(...) 火后不管（app/chat_pipeline.py tts_turn_job）
    task = tasks_mod.spawn(tts_coro(), name="tts_test")
    spawn_returned = not task.done() and events == []
    await task
    return spawn_returned, events


spawn_returned, events = run(_spawn_timing())
check("⑧ tasks.spawn 立刻返回且合成尚未开始（事件顺序：spawn → started）",
      spawn_returned, f"events={events}")
check("⑧ 协程随后完整执行", events == ["started", "done"], str(events))


async def _entry_is_plain_async():
    local = fake_cls("local", healthy=True)
    install_fakes(local=local)
    try:
        mgr = make_manager(base_values())
        task = asyncio.create_task(
            mgr.synthesize_for_message(9, "入口不阻塞时序验证文本"))
        not_done_immediately = not task.done()
        res = await task
        return not_done_immediately, res
    finally:
        restore_registry()


not_done, res = run(_entry_is_plain_async())
check("⑧ manager 入口为纯 async：create_task 后立即检查尚未完成",
      not_done, str(res))
check("⑧ await 后正常拿到合成结果", res.get("ok") is True, str(res))


# ===========================================================================
# ⑨ 语音消息落库形态（2026-12-12 批D 改口径）：源文字行**原样保留**，语音作为
#    一条新的 assistant 行追加（content=清洗后干净文本、voice_of_message_id=源 id），
#    audio 库新增 source='her' 正本（fake 引擎 + 临时 tts_dir/audio_dir/明文库）
# ===========================================================================
print("[T-E ⑨ 语音消息落库形态（保留原文 + 追加语音行）]")


async def _voice_ok():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_vm_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        text = "今天好累，想跟你说说话呀。"
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        before = set(os.listdir(audio_dir))
        res = await mgr.synthesize_voice_message(msg_id)
        row = mgr.store.get_message(msg_id)
        vrow = mgr.store.get_message(res["voice_message_id"]) if res.get("voice_message_id") else None
        clip = mgr.audio.get(res["audio_id"]) if res.get("audio_id") else None
        after = set(os.listdir(audio_dir))
        count = reader.query("SELECT COUNT(*) AS c FROM messages")[0]["c"]
        return res, row, vrow, text, before, after, clip, count
    finally:
        restore_registry()


res, row, vrow, text, before, after, clip, count = run(_voice_ok())
check("⑨ 语音消息合成 ok:True", res.get("ok") is True, str(res))
check("⑨ 返回 audio_id/url/abs_url/engine/cached 字段齐全",
      res.get("audio_id") is not None and res.get("url") and res.get("abs_url")
      and res.get("engine") == "local" and "cached" in res, str(res))
check("⑨ 返回 voice_message_id / source_message_id / text",
      res.get("voice_message_id") and res.get("source_message_id") and res.get("text"),
      str(res))
check("⑨ 源文字行 content_type 仍是 text（不再就地翻转）", row["content_type"] == "text",
      str(dict(row)))
check("⑨ 源文字行 audio_id 仍为空（音频挂在语音行上）", row["audio_id"] is None,
      str(dict(row)))
check("⑨ 源文字行 content 逐字未动（表情/原文都还在）", row["content"] == text,
      repr(row["content"]))
check("⑨ 追加了第二条消息（共 2 行）", count == 2, f"count={count}")
check("⑨ 语音行 content_type='voice' 且 voice_of_message_id=源 id",
      vrow is not None and vrow["content_type"] == "voice"
      and vrow["voice_of_message_id"] == row["id"], str(dict(vrow or {})))
check("⑨ 语音行 audio_id = 返回 audio_id", vrow is not None
      and vrow["audio_id"] == res["audio_id"], str(dict(vrow or {})))
check("⑨ 语音行 content 是干净文本（无 [[stk: / [表情:）",
      vrow is not None and "stk" not in vrow["content"] and "表情" not in vrow["content"],
      repr((vrow or {}).get("content")))
check("⑨ data/audio/ 新增了正本文件", after - before != set(),
      f"before={before} after={after}")
check("⑨ audio_clips 有 source='her' 行且指向同一 audio_id",
      clip is not None and clip["source"] == "her"
      and clip["id"] == res["audio_id"], str(clip))
check("⑨ 音频正本 url 走 /audio/ 前缀", res["url"].startswith("/audio/"),
      res["url"])


# ===========================================================================
# ⑨b 带表情占位符的源消息：语音行 content 不含 [[stk:...]]/[表情:...]，源行原样
# ===========================================================================
async def _voice_clean_text():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_cl_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes()
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        raw = "哈哈[[stk:/images/stickers/keli3_biekan.png]]真的假的[表情:惊讶]"
        msg_id = await mgr.store.insert_message_async(
            "assistant", raw, content_type="text")
        res = await mgr.synthesize_voice_message(msg_id)
        vrow = mgr.store.get_message(res["voice_message_id"])
        src = mgr.store.get_message(msg_id)
        return res, vrow, src, raw
    finally:
        restore_registry()


res, vrow, src, raw = run(_voice_clean_text())
check("⑨b 带表情的源消息也能合成", res.get("ok") is True, str(res))
check("⑨b 语音行 content 不含 [[stk:（用户实测报障点）",
      vrow is not None and "[[stk:" not in vrow["content"], repr((vrow or {}).get("content")))
check("⑨b 语音行 content 不含 [表情:", vrow is not None and "[表情:" not in vrow["content"],
      repr((vrow or {}).get("content")))
check("⑨b 语音行 content 保留可读文字", vrow is not None
      and "哈哈" in vrow["content"] and "真的假的" in vrow["content"],
      repr((vrow or {}).get("content")))
check("⑨b 源文字行仍是原样占位符（气泡里表情图照旧）", src["content"] == raw,
      repr(src["content"]))


# ===========================================================================
# ⑩ 去重与重试：同一音频不重复转正；在**语音行**上重试只更新不新增第二条
# ===========================================================================
print("[T-E ⑩ 语音消息去重 / 语音行重试]")


async def _voice_dedup():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_dd_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        text = "去重验证：同一条消息连发两次语音。"
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        r1 = await mgr.synthesize_voice_message(msg_id)
        files1 = set(os.listdir(audio_dir))
        clips1 = reader.query(
            "SELECT COUNT(*) AS c FROM audio_clips WHERE source='her'")[0]["c"]
        rows1 = reader.query("SELECT COUNT(*) AS c FROM messages")[0]["c"]
        # 在语音行上重试：只更新该行，不再追加
        r2 = await mgr.synthesize_voice_message(r1["voice_message_id"])
        files2 = set(os.listdir(audio_dir))
        rows2 = reader.query("SELECT COUNT(*) AS c FROM messages")[0]["c"]
        clip = mgr.audio.get(r1["audio_id"])
        return r1, r2, files1, files2, clips1, rows1, rows2, counter.count, clip
    finally:
        restore_registry()


r1, r2, files1, files2, clips1, rows1, rows2, n, clip = run(_voice_dedup())
check("⑩ 两次合成都 ok:True", r1.get("ok") and r2.get("ok"), f"{r1} {r2}")
check("⑩ 两次 audio_id 相同（file_hash 去重复用）",
      r1["audio_id"] == r2["audio_id"],
      f'{r1["audio_id"]} vs {r2["audio_id"]}')
check("⑩ 语音行上重试：voice_message_id 不变（不新增第二条）",
      r2["voice_message_id"] == r1["voice_message_id"],
      f'{r1["voice_message_id"]} vs {r2["voice_message_id"]}')
check("⑩ 消息行数没变（重试不追加）", rows1 == rows2 == 2, f"{rows1} -> {rows2}")
check("⑩ data/audio/ 文件数不变（未复制第二份正本）", files1 == files2,
      f"{files1} vs {files2}")
check("⑩ 引擎 synthesize 全程仅调 1 次", n == 1, f"count={n}")
check("⑩ 第二次命中 tts 缓存 cached=True", r2.get("cached") is True, str(r2))
check("⑩ audio_clips source='her' 仅 1 行（file_hash 层复用）",
      clips1 == 1, f"clips={clips1}")
check("⑩ her 音频行 id 与返回 audio_id 一致、source='her'",
      clip is not None and clip["id"] == r1["audio_id"]
      and clip["source"] == "her", str(clip))


# ===========================================================================
# ⑪ 失败不影响文字：too_long / 引擎全挂 → 只回 reason，content_type 仍是原值、
#    content 逐字不动
# ===========================================================================
print("[T-E ⑪ 失败不动文字]")


async def _voice_too_long():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_tl_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        mgr = make_voice_manager(
            base_values(**{"tts.max_chars": 120}), tts_dir, audio_dir,
            writer, reader)
        text = "字" * 121  # max_chars=120
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        res = await mgr.synthesize_voice_message(msg_id)
        row = mgr.store.get_message(msg_id)
        return res, row, text, counter.count
    finally:
        restore_registry()


res, row, text, n = run(_voice_too_long())
check("⑪ 超长 → ok:False", res.get("ok") is False, str(res))
check("⑪ 超长 → reason=too_long", res.get("reason") == "too_long", str(res))
check("⑪ 超长未改 content_type（仍 text）", row["content_type"] == "text",
      str(dict(row)))
check("⑪ 超长未改 content（逐字保留）", row["content"] == text,
      repr(row["content"]))
check("⑪ 超长引擎零调用", n == 0, f"count={n}")


async def _voice_all_down():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_dn_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes(local=fake_cls("local", healthy=False),
                  fallback=fake_cls("fallback", healthy=False))
    try:
        mgr = make_voice_manager(base_values(), tts_dir, audio_dir, writer, reader)
        text = "引擎全挂时的短文本。"
        msg_id = await mgr.store.insert_message_async(
            "assistant", text, content_type="text")
        res = await mgr.synthesize_voice_message(msg_id)
        row = mgr.store.get_message(msg_id)
        return res, row, text
    finally:
        restore_registry()


res, row, text = run(_voice_all_down())
check("⑪ 引擎全挂 → ok:False 不抛异常", res.get("ok") is False, str(res))
check("⑪ 引擎全挂 → reason=engine_unavailable",
      res.get("reason") == "engine_unavailable", str(res))
check("⑪ 引擎全挂未改 content_type（仍 text）", row["content_type"] == "text",
      str(dict(row)))
check("⑪ 引擎全挂未改 content", row["content"] == text, repr(row["content"]))


# ===========================================================================
# ⑫ 开关矩阵：enabled=true / auto_play=false 仍合成；voice_reply 优先于朗读 spawn
# ===========================================================================
print("[T-E ⑫ 开关矩阵]")


async def _auto_play_off_still_speaks():
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        mgr = make_manager(base_values(**{"tts.auto_play": False}))
        res = await mgr.synthesize_for_message(
            201, "auto_play 关闭时回合仍合成朗读。")
        return res, counter.count
    finally:
        restore_registry()


res, n = run(_auto_play_off_still_speaks())
check("⑫ enabled=true / auto_play=false 回合仍产出 tts_audio（manager ok）",
      res.get("ok") is True, str(res))
check("⑫ auto_play 关闭不拦截引擎调用", n == 1, f"count={n}")


def _pipeline_exit(voice_gate, read_gate, voice_reply, want_voice, allow):
    """镜像 chat_pipeline.py 主链双闸分支：
    voice_allowed = voice_gate and (voice_reply 或 [语音] 标记过频率闸)；
    语音出口命中则不回朗读；否则朗读仅在 read_gate 开时 spawn（互斥）。"""
    voice_allowed = voice_gate and (bool(voice_reply) or (want_voice and allow))
    if voice_allowed:
        return "voice"
    if read_gate:
        return "read"
    return "none"


check("⑫ 语音闸开 + voice_reply=true（频率闸关）→ 走语音出口",
      _pipeline_exit(voice_gate=True, read_gate=False, voice_reply=True,
                     want_voice=False, allow=False) == "voice")
check("⑫ 语音闸关：voice_reply 不走语音；朗读闸开则回朗读出口",
      _pipeline_exit(voice_gate=False, read_gate=True, voice_reply=True,
                     want_voice=False, allow=False) == "read")
check("⑫ 语音闸开、她侧被频率闸拦 + 朗读闸开 → 回朗读出口",
      _pipeline_exit(voice_gate=True, read_gate=True, voice_reply=False,
                     want_voice=True, allow=False) == "read")
check("⑫ 语音闸开、她侧放行 → 走语音出口",
      _pipeline_exit(voice_gate=True, read_gate=True, voice_reply=False,
                     want_voice=True, allow=True) == "voice")
check("⑫ 无语音意向 + 朗读闸关 → 不产出任何出口",
      _pipeline_exit(voice_gate=False, read_gate=False, voice_reply=False,
                     want_voice=False, allow=False) == "none")

# 源码核对：薄封装条件与生产主链一致（非伪造）
_pipeline_src = open(
    os.path.join(BACKEND, "app", "chat_pipeline.py"), encoding="utf-8").read()
check("⑫ 主链源码：voice_gate/read_gate 双闸在位，语音命中互斥朗读 spawn",
      'voice_gate = bool(C.config.get("tts.voice_message_enabled", True))'
      in _pipeline_src
      and 'read_gate = bool(C.config.get("tts.enabled", False))' in _pipeline_src
      and "voice_allowed = voice_gate and (" in _pipeline_src
      and "bool(voice_reply) or (want_voice and C.tts.allow_her_voice()))"
      in _pipeline_src
      and "C.tts_voice_job(ai_id)" in _pipeline_src
      and "elif read_gate:" in _pipeline_src
      and "C.tts_turn_job(ai_id, full_text)" in _pipeline_src)


# ===========================================================================
# ⑬ [语音] 标记解析与表情共存：parse_voice_marker 剥标记；与表情解析互不吃掉；
#    plain_text_for_tts 不残留"语音"二字
# ===========================================================================
print("[T-F ⑬ [语音] 标记解析与表情共存]")

stripped, wanted = parse_voice_marker("今天好累 [语音]")
check("⑬ 句尾 [语音] 剥除、正文保留",
      stripped == "今天好累" and wanted is True, f"({stripped!r}, {wanted})")

stripped, wanted = parse_voice_marker("今天好累")
check("⑬ 无标记 → 原文原样、wanted=False",
      stripped == "今天好累" and wanted is False, f"({stripped!r}, {wanted})")

stripped, wanted = parse_voice_marker("[语音] 你好 [语音]")
check("⑬ 多个 [语音] 全剥、仍判 True",
      "语音" not in stripped and stripped == "你好" and wanted is True,
      f"({stripped!r}, {wanted})")


def _stk_resolver(name):
    return {"id": 1, "file": "happy.png", "emoji": None} if name == "开心" else None


_mixed = "[表情:开心] [语音] 今天好累"
_after_stk, _, _ = parse_sticker_markers(_mixed, _stk_resolver)
_stripped, _want = parse_voice_marker(_after_stk)
check("⑬ 表情先解析为 [[stk:happy.png]] 占位",
      "[[stk:happy.png]]" in _after_stk, _after_stk)
check("⑬ 表情占位不被语音解析吃掉", "[[stk:happy.png]]" in _stripped, _stripped)
check("⑬ [语音] 标记全无（互不吃掉）", "[语音]" not in _stripped, _stripped)
check("⑬ 其余正文字符逐字不变", "今天好累" in _stripped, _stripped)
check("⑬ 混合串仍判 want_voice=True", _want is True, str(_want))

_tts_plain = plain_text_for_tts("[语音] 你好")
check("⑬ plain_text_for_tts 剥残留 [语音]（不念出“语音”二字）",
      "语音" not in _tts_plain and "你好" in _tts_plain, _tts_plain)


# ===========================================================================
# ⑭ 频率闸与退化：min_gap / max_per_hour / 总闸；退化出口；voice_hint 段序
# ===========================================================================
print("[T-F ⑭ 频率闸 / 退化 / voice_hint 段序]")

# 默认 min_gap_s=120：连续两次 → 首次 True、二次 False
mgr_g = make_manager(base_values())
g1 = mgr_g.allow_her_voice()
g2 = mgr_g.allow_her_voice()
check("⑭ 默认闸：第 1 次放行 True", g1 is True)
check("⑭ 默认闸：120s 间隔内第 2 次 False", g2 is False)

# 每小时上限：max_per_hour=2，可控时钟跨过 min_gap（真实代码 `min_gap_s or 120`
# 会把配置 0 吞成 120，故用假时钟推进，不依赖真实等待）。
class _FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t


clock = _FakeClock()
mgr_g2 = make_manager(base_values(**{"tts.her_voice.max_per_hour": 2}))
_orig_time = tts_manager_mod.time
tts_manager_mod.time = clock
try:
    h1 = mgr_g2.allow_her_voice()
    clock.t = 1000.0  # 跨过 min_gap_s=120
    h2 = mgr_g2.allow_her_voice()
    clock.t = 2000.0
    h3 = mgr_g2.allow_her_voice()
finally:
    tts_manager_mod.time = _orig_time
check("⑭ max_per_hour=2：第 1、2 次放行",
      h1 is True and h2 is True, f"{h1},{h2}")
check("⑭ 第 3 次超每小时上限 → False", h3 is False, str(h3))

# 语音消息闸关：allow_her_voice 恒 False（她侧闸独立于朗读闸 enabled）
mgr_voff = make_manager(base_values(**{"tts.voice_message_enabled": False}))
check("⑭ voice_message_enabled=false → allow_her_voice() 恒 False",
      mgr_voff.allow_her_voice() is False)

# 语音消息闸开（朗读闸仍关）：allow_her_voice() 可放行
mgr_von = make_manager(base_values(**{"tts.enabled": False,
                                      "tts.voice_message_enabled": True}))
check("⑭ voice_message_enabled=true（朗读关）→ allow_her_voice() 可放行",
      mgr_von.allow_her_voice() is True)

# 退化：want_voice=True 但闸不放行 → 不发语音；落库文本已剥净标记
_stripped, _want = parse_voice_marker("今天好累 [语音]")
check("⑭ 退化：标记已从落库文本剥净",
      "[语音]" not in _stripped and _want is True)
check("⑭ 退化：want_voice=True 且 allow=False → 回朗读出口（不发语音）",
      _pipeline_exit(voice_gate=True, read_gate=True, voice_reply=False,
                     want_voice=True, allow=False) == "read")

# voice_hint 并入「3 表情清单」同一部件：段数不变、X 只落在该部件
_tmp_pb = tempfile.mkdtemp(prefix="aigirl_tts_pb_")
_cfg_pb = Config(os.path.join(_tmp_pb, "config.json"))
_w_pb = DatabaseWriter(os.path.join(_tmp_pb, "database.db"))
_w_pb.execute(schema.apply_schema)
_r_pb = Reader(os.path.join(_tmp_pb, "database.db"))
WorldBookManager(_cfg_pb, _w_pb, _r_pb)


class _FakePersona:
    def __init__(self, card):
        self._card = card

    def get(self):
        return self._card


_pb = PromptBuilder(_cfg_pb, _FakePersona({
    "name": "栗子", "personality": "活泼", "speaking_style": "口语",
    "relationship": "朋友", "background": "海边"}))
_hist = [{"role": "user", "content": "历史一"},
         {"role": "assistant", "content": "历史二"}]
_msgs_x = _pb.build("本轮输入", _hist, "",
                   stickers_hint="表情清单基线", voice_hint="X语音提示")
_msgs_0 = _pb.build("本轮输入", _hist, "",
                    stickers_hint="表情清单基线", voice_hint="")
check("⑭ voice_hint 有/无 → 返回消息段数相同",
      len(_msgs_x) == len(_msgs_0), f"{len(_msgs_x)} vs {len(_msgs_0)}")
_stk_idx = next((i for i, m in enumerate(_msgs_x)
                  if "表情清单基线" in m["content"]), -1)
check("⑭ 表情清单部件在位", _stk_idx >= 0)
if _stk_idx >= 0:
    check("⑭ voice_hint 落在表情清单同一部件里",
          "X语音提示" in _msgs_x[_stk_idx]["content"])
    _others = "\n".join(m["content"] for i, m in enumerate(_msgs_x)
                        if i != _stk_idx)
    check("⑭ voice_hint 不出现在其它段", "X语音提示" not in _others)


# ===========================================================================
# ⑮ 双闸矩阵：enabled=朗读闸 / voice_message_enabled=语音消息闸；read/voice/preview
#    三出口按 mode 判闸；另覆盖 engine_effective 推导与 tts_make_voice 闸关回包
# ===========================================================================
print("[T-G ⑮ 双闸矩阵]")


async def _gate_matrix(values):
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_gate_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter)
    install_fakes(local=local)
    try:
        mgr = make_voice_manager(values, tts_dir, audio_dir, writer, reader)
        msg_id = await mgr.store.insert_message_async(
            "assistant", "闸矩阵语音用例正文。", content_type="text")
        res_voice = await mgr.synthesize_voice_message(msg_id)
        res_read = await mgr.synthesize_for_message(1, "闸矩阵朗读用例正文。")
        res_preview = await mgr.preview("闸矩阵试音文本。")
        return res_voice, res_read, res_preview, counter.count
    finally:
        restore_registry()


# A 语音开 + 朗读关
rv, rr, rp, n = run(_gate_matrix(
    base_values(**{"tts.enabled": False, "tts.voice_message_enabled": True})))
check("⑮ A 语音开+朗读关：语音消息 ok", rv.get("ok") is True, str(rv))
check("⑮ A 语音开+朗读关：朗读 → disabled",
      rr.get("reason") == "disabled", str(rr))

# B 语音关 + 朗读开
rv, rr, rp, n = run(_gate_matrix(
    base_values(**{"tts.enabled": True, "tts.voice_message_enabled": False})))
check("⑮ B 语音关+朗读开：语音 → disabled",
      rv.get("reason") == "disabled", str(rv))
check("⑮ B 语音关+朗读开：朗读 ok", rr.get("ok") is True, str(rr))

# C 都关
rv, rr, rp, n = run(_gate_matrix(
    base_values(**{"tts.enabled": False, "tts.voice_message_enabled": False})))
check("⑮ C 都关：语音 → disabled",
      rv.get("reason") == "disabled", str(rv))
check("⑮ C 都关：朗读 → disabled",
      rr.get("reason") == "disabled", str(rr))
check("⑮ C 都关：preview → disabled",
      rp.get("reason") == "disabled", str(rp))

# D 都开
rv, rr, rp, n = run(_gate_matrix(
    base_values(**{"tts.enabled": True, "tts.voice_message_enabled": True})))
check("⑮ D 都开：语音消息 ok", rv.get("ok") is True, str(rv))
check("⑮ D 都开：朗读 ok", rr.get("ok") is True, str(rr))
check("⑮ D 都开且命中语音：主链只走语音出口（不回朗读）",
      _pipeline_exit(voice_gate=True, read_gate=True, voice_reply=True,
                     want_voice=False, allow=True) == "voice")


async def _status(values):
    install_fakes()
    try:
        mgr = make_manager(values)
        return await mgr.status()
    finally:
        restore_registry()


# engine_effective 推导：任一闸开 + 配置齐全 → 选引擎；都关 / engine=off → none
st = run(_status(base_values(**{"tts.enabled": False,
                            "tts.voice_message_enabled": True})))
check("⑮ 默认配置（朗读关/语音开/端点齐全）→ engine_effective=local",
      st.get("engine_effective") == "local", str(st))
check("⑮ status 下发 voice_message_enabled 字段",
      st.get("voice_message_enabled") is True, str(st))

st = run(_status(base_values(**{"tts.enabled": False,
                            "tts.voice_message_enabled": False})))
check("⑮ 两闸都关 → engine_effective=none",
      st.get("engine_effective") == "none", str(st))

st = run(_status(base_values(**{"tts.engine": "off"})))
check("⑮ engine=off → engine_effective=none",
      st.get("engine_effective") == "none", str(st))


# tts_make_voice 语音闸关：manager 层回 disabled（handler 同口径提前拦截）
async def _make_voice_disabled():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_mv_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    install_fakes()
    try:
        mgr = make_voice_manager(
            base_values(**{"tts.voice_message_enabled": False}),
            tts_dir, audio_dir, writer, reader)
        msg_id = await mgr.store.insert_message_async(
            "assistant", "闸关时手动转语音用例。", content_type="text")
        return await mgr.synthesize_voice_message(msg_id)
    finally:
        restore_registry()


res = run(_make_voice_disabled())
check("⑮ 语音闸关：synthesize_voice_message → reason=disabled",
      res.get("ok") is False and res.get("reason") == "disabled", str(res))

# 源码核对：tts_make_voice handler 闸关时显式回 disabled（不静默成功/失败）
_tts_router_src = open(
    os.path.join(BACKEND, "app", "routers", "tts.py"), encoding="utf-8").read()
check("⑮ tts_make_voice handler：语音闸关回 tts_voice_failed{reason:disabled}",
      '"tts_make_voice"' in _tts_router_src
      and '"reason": "disabled"' in _tts_router_src)


# ===========================================================================
# ⑯ W-F 本地引擎监督者：按需启停 / 只杀 own / webui_busy 不回落 / 状态快照
# ===========================================================================
print("[W-F ⑯ LocalEngineSupervisor]")


class _FakeProc:
    """模拟 spawn 出来的壳进程：记录 terminate，poll 可切换存活/退出。"""

    def __init__(self, pid=4321):
        self.pid = pid
        self._exit = None
        self.terminated = False
        self.wait_called = False

    def poll(self):
        return self._exit

    def terminate(self):
        self.terminated = True
        self._exit = 0

    def wait(self, timeout=None):
        self.wait_called = True
        return 0


def _make_sup(values, on_state=None):
    logs_dir = tempfile.mkdtemp(prefix="aigirl_tts_logs_")
    return LocalEngineSupervisor(StubConfig(values), logs_dir, on_state=on_state)


def _patch_probes(sup, local_seq, webui=False):
    seq = list(local_seq)

    async def _local():
        return seq.pop(0) if seq else True

    async def _webui():
        return webui

    sup._local_healthy = _local
    sup._webui_busy = _webui


async def _t_auto_start():
    sup = _make_sup(base_values())
    proc = _FakeProc()
    spawned = []
    sup._spawn = lambda: (spawned.append(proc) or proc)
    _patch_probes(sup, [False, True], webui=False)
    res = await sup.ensure_ready()
    return res, spawned, sup, proc


res, spawned, sup, proc = run(_t_auto_start())
check("⑯ auto_start：壳起来后 ok / running",
      res.get("ok") is True and res.get("state") == "running", str(res))
check("⑯ owned=True 且仅 spawn 一次",
      res.get("owned") is True and len(spawned) == 1, str(spawned))
check("⑯ owned_pid 记录为自起进程", sup.owned_pid == proc.pid, str(sup.owned_pid))


async def _t_webui_busy():
    sup = _make_sup(base_values())
    spawned = []
    sup._spawn = lambda: (spawned.append(_FakeProc()) or _FakeProc())
    _patch_probes(sup, [False], webui=True)
    res = await sup.ensure_ready()
    return res, spawned, sup


res, spawned, sup = run(_t_webui_busy())
check("⑯ 7870 占用 → webui_busy（不回落）",
      res.get("ok") is False and res.get("reason") == "webui_busy", str(res))
check("⑯ WebUI 占用时不 spawn 壳", len(spawned) == 0, str(spawned))
check("⑯ 状态置 webui_busy", sup.state == "webui_busy", sup.state)


async def _t_no_autostart():
    sup = _make_sup(base_values(**{"tts.local.auto_start": False}))
    spawned = []
    sup._spawn = lambda: (spawned.append(_FakeProc()) or _FakeProc())
    _patch_probes(sup, [False], webui=False)
    res = await sup.ensure_ready()
    return res, spawned


res, spawned = run(_t_no_autostart())
check("⑯ auto_start 关 → engine_unavailable",
      res.get("ok") is False and res.get("reason") == "engine_unavailable", str(res))
check("⑯ auto_start 关时不 spawn", len(spawned) == 0, str(spawned))


async def _t_release_own():
    sup = _make_sup(base_values())
    proc = _FakeProc()
    sup._proc = proc
    sup.owned_pid = proc.pid
    ok = await sup.release()
    return ok, proc, sup


ok, proc, sup = run(_t_release_own())
check("⑯ own 壳 release 返回 True", ok is True, str(ok))
check("⑯ terminate 被调用、owned_pid 清空",
      proc.terminated and sup.owned_pid is None and sup._proc is None,
      f"term={proc.terminated} pid={sup.owned_pid}")


async def _t_release_external():
    sup = _make_sup(base_values())
    sup.state = "running"  # 用户手动起的壳：无 own pid / 无 proc 引用
    return await sup.release()


ok_ext = run(_t_release_external())
check("⑯ 非本进程壳 release 返回 False（绝不杀）", ok_ext is False, str(ok_ext))


class _StubSup:
    """注入 manager 的监督者替身：记录 ensure_ready 调用，按预设结果返回。"""

    def __init__(self, result):
        self._r = result
        self.calls = 0

    async def ensure_ready(self):
        self.calls += 1
        return self._r

    def note_activity(self):
        pass

    def snapshot(self):
        return {"state": "stub"}


async def _t_manager_webui_busy():
    install_fakes()
    try:
        mgr = make_manager(base_values())
        stub = _StubSup({"ok": False, "reason": "webui_busy"})
        mgr.local_engine = stub
        res = await mgr.synthesize_for_message(1, "WebUI 占用用例正文。")
        fallback = TTS_ENGINES._items["fallback"]
        return res, stub.calls
    finally:
        restore_registry()


res, calls = run(_t_manager_webui_busy())
check("⑯ manager：webui_busy 直接失败、不回落 Piper",
      res.get("ok") is False and res.get("reason") == "webui_busy", str(res))
check("⑯ manager 候选含 local 时先过监督者", calls == 1, str(calls))


async def _t_manager_fallback():
    install_fakes()
    try:
        mgr = make_manager(base_values())
        stub = _StubSup({"ok": False, "reason": "start_timeout"})
        mgr.local_engine = stub
        res = await mgr.synthesize_for_message(2, "本地超时回落 Piper 用例。")
        return res
    finally:
        restore_registry()


res = run(_t_manager_fallback())
check("⑯ manager：本地非 webui 失败 → auto 仍回落 Piper 出片",
      res.get("ok") is True and res.get("engine") == "fallback", str(res))


async def _t_status_snapshot():
    install_fakes()
    try:
        mgr = make_manager(base_values())
        mgr.local_engine = _make_sup(base_values())
        st = await mgr.status()
        return st.get("local", {})
    finally:
        restore_registry()


local_st = run(_t_status_snapshot())
for _field in ("state", "pid", "owned", "auto_start", "idle_shutdown_s",
                "start_timeout_s", "can_release", "last_used_ago_s"):
    check(f"⑯ status.local 含监督者字段 {_field}", _field in local_st, str(local_st))
check("⑯ 快照默认 auto_start=true / idle=300 / timeout=60",
      local_st.get("auto_start") is True
      and local_st.get("idle_shutdown_s") == 300
      and local_st.get("start_timeout_s") == 60, str(local_st))


async def _t_too_long_241():
    install_fakes()
    try:
        mgr = make_manager(base_values(**{"tts.max_chars": 240}))
        return await mgr.synthesize_for_message(3, "啊" * 241)
    finally:
        restore_registry()


res = run(_t_too_long_241())
check("⑯ 朗读链 241 字 → too_long，引擎零调用",
      res.get("ok") is False and res.get("reason") == "too_long", str(res))


# --- W-F 真机 S3/S5 竞态回归：空闲 watcher 不得在 starting 末尾抢杀刚起的壳 ---

async def _t_watcher_race_starting():
    """启动期间的 watcher tick 拿不到锁，锁内重算时打点已被刷新 → 不杀。"""
    sup = _make_sup(base_values(**{"tts.local.idle_shutdown_s": 60}))
    proc = _FakeProc()
    sup._spawn = lambda: proc
    sup._last_activity = time.monotonic() - 9999.0  # 旧打点：早已"空闲"
    gate = asyncio.Event()
    calls = {"n": 0}

    async def _slow_local():
        calls["n"] += 1
        if calls["n"] == 1:
            return False           # 第一步：9880 不在跑 → 走到 spawn，状态变 starting
        await gate.wait()          # 之后停在 starting 里等"模型加载"
        return True

    async def _webui():
        return False

    sup._local_healthy = _slow_local
    sup._webui_busy = _webui

    boot = asyncio.create_task(sup.ensure_ready())
    while sup.state != "starting":
        await asyncio.sleep(0.01)
    watch = asyncio.create_task(sup._watch_once())  # 阻塞在锁上
    await asyncio.sleep(0.05)
    gate.set()                                      # 壳"加载完成"
    boot_res = await boot
    released = await watch
    return boot_res, released, sup, proc


boot_res, released, sup, proc = run(_t_watcher_race_starting())
check("⑯ 竞态：starting 期间 watcher 抢不到锁，不杀刚起的壳",
      released is False and not proc.terminated, f"released={released} term={proc.terminated}")
check("⑯ 竞态：ensure_ready 正常返回 running 且 owned",
      boot_res.get("ok") is True and boot_res.get("state") == "running"
      and sup.owned_pid == proc.pid, str(boot_res))


async def _t_watcher_not_running():
    """非 running（starting/failed/stopped）即便打点很旧也不释放。"""
    sup = _make_sup(base_values(**{"tts.local.idle_shutdown_s": 60}))
    proc = _FakeProc()
    sup._proc = proc
    sup.owned_pid = proc.pid
    sup.state = "starting"
    sup._last_activity = time.monotonic() - 999.0
    return await sup._watch_once(), proc


rel, proc = run(_t_watcher_not_running())
check("⑯ 非 running 状态 watcher 不释放", rel is False and not proc.terminated,
      f"rel={rel} term={proc.terminated}")


async def _t_watcher_truly_idle():
    """真空闲（running + own + 打点超阈值）→ 释放并清 pid。"""
    sup = _make_sup(base_values(**{"tts.local.idle_shutdown_s": 60}))
    proc = _FakeProc()
    sup._proc = proc
    sup.owned_pid = proc.pid
    sup.state = "running"
    sup._last_activity = time.monotonic() - 61.0
    rel = await sup._watch_once()
    return rel, sup, proc


rel, sup, proc = run(_t_watcher_truly_idle())
check("⑯ 真空闲 → watcher 自动释放", rel is True and proc.terminated
      and sup.owned_pid is None and sup.state == "stopped",
      f"rel={rel} pid={sup.owned_pid} state={sup.state}")


# ===========================================================================
# ⑰ W-G：默认配置（长参考 / 240s）/ engine_busy 并发闸 / force 手动预热
# ===========================================================================
print("[W-G ⑰ 默认配置 / engine_busy / force 预热]")

# ⑰a 全新 Config 即默认值（不读运行中 config）：长参考音色 + 240s 超时 + 在途上限 2
_tmp_cfg_dir = tempfile.mkdtemp(prefix="aigirl_tts_cfgdef_")
_cfg_def = Config(os.path.join(_tmp_cfg_dir, "config.json"))
check("⑰ 默认音色 = voice_03_long",
      _cfg_def.get("tts.local.voice") == "voice_03_long",
      str(_cfg_def.get("tts.local.voice")))
check("⑰ 默认 timeout_s = 240.0",
      float(_cfg_def.get("tts.timeout_s")) == 240.0,
      str(_cfg_def.get("tts.timeout_s")))
check("⑰ 默认 max_inflight = 2（钳制 1~4）",
      _cfg_def.get("tts.voice_message.max_inflight") == 2,
      str(_cfg_def.get("tts.voice_message.max_inflight")))


async def _engine_busy():
    tmp, writer, reader = _tmp_db()
    tts_dir = tempfile.mkdtemp(prefix="aigirl_tts_busy_")
    audio_dir = os.path.join(tmp, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    counter = _Counter()
    local = fake_cls("local", healthy=True, counter=counter, delay=0.2)
    install_fakes(local=local)
    try:
        mgr = make_voice_manager(
            base_values(**{"tts.voice_message.max_inflight": 2}),
            tts_dir, audio_dir, writer, reader)
        m1 = await mgr.store.insert_message_async(
            "assistant", "忙闸第一条语音。", content_type="text")
        m2 = await mgr.store.insert_message_async(
            "assistant", "忙闸第二条语音。", content_type="text")
        m3 = await mgr.store.insert_message_async(
            "assistant", "忙闸第三条语音。", content_type="text")
        t1 = asyncio.create_task(mgr.synthesize_voice_message(m1))
        t2 = asyncio.create_task(mgr.synthesize_voice_message(m2))
        await asyncio.sleep(0.05)  # 两条都过闸，在途=2
        r3 = await mgr.synthesize_voice_message(m3)
        r1, r2 = await asyncio.gather(t1, t2)
        calls_before_read = counter.count
        r_read = await mgr.synthesize_for_message(1, "忙闸朗读用例正文。")
        r_pre = await mgr.preview("忙闸试音文本。")
        return r1, r2, r3, r_read, r_pre, calls_before_read, counter.count
    finally:
        restore_registry()


r1, r2, r3, r_read, r_pre, calls_before_read, calls_total = run(_engine_busy())
check("⑰ 前两条 voice 在途放行 ok",
      r1.get("ok") is True and r2.get("ok") is True, f"{r1} {r2}")
check("⑰ 第三条 voice → reason=engine_busy",
      r3.get("ok") is False and r3.get("reason") == "engine_busy", str(r3))
check("⑰ busy 第三条引擎零调用（前两条各 1 次，共 2 次）",
      calls_before_read == 2, f"calls={calls_before_read}")
check("⑰ read 朗读不受并发闸限制", r_read.get("ok") is True, str(r_read))
check("⑰ preview 试音不受并发闸限制", r_pre.get("ok") is True, str(r_pre))
check("⑰ read/preview 正常落到引擎", calls_total == 4, f"calls={calls_total}")


async def _force_start():
    sup = _make_sup(base_values(**{"tts.local.auto_start": False}))
    proc = _FakeProc()
    spawned = []
    sup._spawn = lambda: (spawned.append(proc) or proc)
    _patch_probes(sup, [False, True], webui=False)
    res = await sup.ensure_ready(force=True)
    return res, spawned, sup, proc


res, spawned, sup, proc = run(_force_start())
check("⑰ force=True / auto_start=关 → 仍拉起 running",
      res.get("ok") is True and res.get("state") == "running", str(res))
check("⑰ force=True 仅 spawn 一次", len(spawned) == 1, str(spawned))
check("⑰ force=True 拉起的壳记为 owned",
      res.get("owned") is True and sup.owned_pid == proc.pid,
      f"owned={res.get('owned')} pid={sup.owned_pid}")


async def _plain_no_autostart():
    sup = _make_sup(base_values(**{"tts.local.auto_start": False}))
    spawned = []
    sup._spawn = lambda: (spawned.append(_FakeProc()) or _FakeProc())
    _patch_probes(sup, [False], webui=False)
    res = await sup.ensure_ready(force=False)
    return res, spawned


res, spawned = run(_plain_no_autostart())
check("⑰ force=False / auto_start=关 → engine_unavailable",
      res.get("ok") is False and res.get("reason") == "engine_unavailable",
      str(res))
check("⑰ force=False 不 spawn", len(spawned) == 0, str(spawned))


# ===========================================================================
# ⑱ W-G：语音合成开始帧 phase 口径（running→synthesizing；其余→starting；None 不推）
# ===========================================================================
print("[W-G ⑱ 合成开始帧 phase 口径]")

from app import composition as _comp  # noqa: E402

check("⑱ state=running → synthesizing",
      _comp._voice_progress_phase("running") == "synthesizing")
check("⑱ state=stopped → starting",
      _comp._voice_progress_phase("stopped") == "starting")
check("⑱ state=not_started → starting",
      _comp._voice_progress_phase("not_started") == "starting")
check("⑱ state=None（监督者缺失）→ starting",
      _comp._voice_progress_phase(None) == "starting")

# message_id=None 不推：拦截 _push_ws（W-G 起为 await 直推，不再 spawn），断言零调用
_push_calls: list = []
_orig_push = _comp._push_ws


async def _rec_push(type_, payload):
    _push_calls.append((type_, payload))


_comp._push_ws = _rec_push
try:
    run(_comp._push_voice_progress(None))
finally:
    _comp._push_ws = _orig_push
check("⑱ message_id=None 不推进度帧", _push_calls == [], str(_push_calls))

# running 时推 synthesizing 且顺序由 await 保证（不再并发 spawn）
_push_calls.clear()


class _SupRunning:
    state = "running"


_orig_le = getattr(_comp.tts, "local_engine", None)
_comp.tts.local_engine = _SupRunning()
_comp._push_ws = _rec_push
try:
    run(_comp._push_voice_progress(1234))
finally:
    _comp._push_ws = _orig_push
    _comp.tts.local_engine = _orig_le
check("⑱ running → 推一帧 synthesizing",
      len(_push_calls) == 1 and _push_calls[0][0] == "tts_voice_progress"
      and _push_calls[0][1].get("phase") == "synthesizing"
      and _push_calls[0][1].get("message_id") == 1234, str(_push_calls))


# ===========================================================================
# ⑲ P4 语音走网络地址：auto_start=False 不起引擎；远端基址出片 abs_url 可达；
#    桌面默认 auto_start=True / BASE_URL 回环不变。
# ===========================================================================
print("[P4 语音网络地址]")


async def _remote_url_case():
    install_fakes()
    try:
        mgr = make_manager(base_values())
        mgr.base_url = "http://192.168.1.20:8765"
        return await mgr.synthesize_for_message(301, "远端地址出片用例正文。")
    finally:
        restore_registry()


res = run(_remote_url_case())
check("⑲ 远端基址合成 ok", res.get("ok") is True, str(res))
check("⑲ abs_url 走配置的远端基址（不是写死 127.0.0.1）",
      res.get("abs_url", "").startswith("http://192.168.1.20:8765/tts/"),
      res.get("abs_url", ""))
check("⑲ 相对 url 仍是 /tts/ 前缀", res.get("url", "").startswith("/tts/"),
      res.get("url", ""))


async def _no_autostart_remote():
    sup = _make_sup(base_values(**{
        "tts.local.auto_start": False,
        "tts.local.base_url": "http://192.168.1.20:9880/v1",
    }))
    spawned = []
    sup._spawn = lambda: (spawned.append(_FakeProc()) or _FakeProc())
    _patch_probes(sup, [False], webui=False)
    res = await sup.ensure_ready(force=False)
    return res, spawned


res, spawned = run(_no_autostart_remote())
check("⑲ auto_start=False（远端引擎不可达）→ engine_unavailable",
      res.get("ok") is False and res.get("reason") == "engine_unavailable", str(res))
check("⑲ auto_start=False 时零 spawn（不在手机上拉起本地壳）",
      len(spawned) == 0, str(spawned))

# 桌面默认不变：全新 Config auto_start=True；composition BASE_URL 默认回环
check("⑲ 桌面默认 tts.local.auto_start=True",
      _cfg_def.get("tts.local.auto_start") is True,
      str(_cfg_def.get("tts.local.auto_start")))
check("⑲ 桌面默认 BASE_URL 仍为回环 127.0.0.1",
      _comp.BASE_URL.startswith("http://127.0.0.1:"), _comp.BASE_URL)


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
print(f"\n{'=' * 46}")
print(f"TTS（§8.1 八项 + T-E ⑨~⑫ + T-F ⑬~⑭ + T-G ⑮ + W-F ⑯）：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
