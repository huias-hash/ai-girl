"""模型面板三件套（2026-09-10）：缓存 usage 归一 / token_stats 缓存列 / 模型预设 CRUD。

运行：python tests/test_model_panel.py
覆盖：
- models.deepseek._norm_usage：DeepSeek 形（prompt_cache_hit_tokens）与
  OpenAI/GLM 形（prompt_tokens_details.cached_tokens）双格式归一
- provider 派生：glm / openai 注册、默认端点、supports_tools
- _upsert_token_stats 缓存列累加 + _get_token_stats 返回 cache_hit/cache_miss
- _models_endpoint：chat/completions → /models 推导、ollama → /api/tags
- 模型预设 save/apply/delete（走 ws 派发，验证 config 落盘与密钥不搬）
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_mpanel_")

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


import main  # noqa: E402
from models.deepseek import GlmModel, OpenAICompatModel, _norm_usage  # noqa: E402
from app.composition import _get_token_stats, _upsert_token_stats  # noqa: E402
from app.routers.settings import _models_endpoint  # noqa: E402
from app.chat_pipeline import _extract_nickname  # noqa: E402

check("称呼提取·命中", _extract_nickname('{"happiness":0.1,"nickname":"老板"}') == "老板")
check("称呼提取·未提不猜", _extract_nickname('{"happiness":0.1}') == "")
check("称呼提取·超长截断", _extract_nickname('{"nickname":"' + "X" * 30 + '"}') == "X" * 12)

from moments import MomentsManager  # noqa: E402

_mm = MomentsManager(main.config, main.writer, main.reader, lambda: None)
_mid = _mm.add("今日战绩：2 胜 0 负，特此记录！", "game")
check("说说落库", isinstance(_mid, int) and _mid > 0)
check("说说事件化（event_summary kind=moment）",
      any('特此记录' in (r["payload"] or "") for r in
          main.reader.query("SELECT payload FROM events WHERE type='event_summary' ORDER BY id DESC LIMIT 3")),
      "events 未出现说说")
hits = _mm.search(main.reader, "特此记录")
check("search_moments 可翻旧说说", len(hits) == 1 and hits[0]["source"] == "game", str(hits))
check("配额判定：当日 0 分享 → 允许", _mm.today_share_count() == 0)

from persona import PersonaManager  # noqa: E402


class _FakeExtractModel:
    name = "fake"

    async def complete(self, messages, purpose=""):
        return '{"facts": ["用户喜欢重庆火锅", "用户养了一只橘猫"]}'


import main as _m2  # noqa: E402
main_batch_mm = _m2.memory
_pm_dir = tempfile.mkdtemp(prefix="aigirl_pdef_")
pm = PersonaManager(_pm_dir, "default-test")
pm.update({"name": "可栗", "appearance": "栗色双马尾"})
card = pm.set_default()
pm.reset_default()
after = pm.get()
check("set_default 后恢复默认回到当前设定", after.get("name") == "可栗" and after.get("appearance") == "栗色双马尾",
      str(after.get("name")))


_bmm = main_batch_mm
_bmm.chat = _FakeExtractModel()
main.writer.execute(lambda c: c.executemany(
    "INSERT INTO messages (session_id, role, content) VALUES (1, ?, ?)",
    [( 'user', '我超喜欢重庆火锅，以后每周都去'), ('assistant', '好耶，那约起来！')]))
_added = asyncio.run(_bmm.batch_extract())
check("批量抽取：fake 模型产出 2 条记忆", _added == 2, str(_added))
_wm = int(_bmm._kv_get(_bmm._WATERMARK_KEY) or 0)
_added2 = asyncio.run(_bmm.batch_extract())
check("水位推进：二次抽取零新增", _added2 == 0 and _wm > 0, str((_wm, _added2)))

# ---------- _norm_usage 双格式 ----------
u1 = _norm_usage({"prompt_tokens": 100, "completion_tokens": 20,
                  "prompt_cache_hit_tokens": 64, "prompt_cache_miss_tokens": 36})
check("DeepSeek 形归一", u1 == {"prompt": 100, "completion": 20, "cache_hit": 64, "cache_miss": 36}, str(u1))
u2 = _norm_usage({"prompt_tokens": 100, "completion_tokens": 20,
                  "prompt_tokens_details": {"cached_tokens": 80}})
check("OpenAI/GLM 归一（cached_tokens）", u2["cache_hit"] == 80 and u2["cache_miss"] == 0, str(u2))
u3 = _norm_usage({})
check("空 usage 不炸", u3["cache_hit"] == 0 and u3["prompt"] == 0, str(u3))

# ---------- provider 派生 ----------
g = GlmModel({"api_key": "k", "model": "glm-4.6"})
check("glm 默认端点", g.url == "https://open.bigmodel.cn/api/paas/v4/chat/completions", g.url)
check("glm 支持 function calling", g.supports_tools is True and g.last_usage is None)

from models.embedding import ApiEmbedding  # noqa: E402
e = ApiEmbedding({"provider": "api", "model": "m-x", "url": "https://api.siliconflow.cn/v1/"})
check("api 嵌入 url 自动补 /embeddings", e.url == "https://api.siliconflow.cn/v1/embeddings", e.url)
check("嵌入模型有 model_name 属性", e.model_name == "m-x", e.model_name)
e._post = lambda url, payload, local: [0.1, 0.2]  # 网络层 mock
check("嵌入 encode 走通", e.encode("t") == [0.1, 0.2])
o = OpenAICompatModel({"api_key": "k", "model": "m", "url": "http://127.0.0.1:9999/v1/chat/completions"})
check("openai 兼容 url 可覆盖", o.url.startswith("http://127.0.0.1:9999"), o.url)

# ---------- token_stats 缓存列 ----------
from main import writer, reader  # noqa: E402


def _seed(day, model):
    def op(c):
        _upsert_token_stats(c, model, 100, 10, cache_hit=60, cache_miss=40)
        _upsert_token_stats(c, model, 50, 5, cache_hit=30, cache_miss=20)
    writer.execute(op)


async def _stats_check():
    from datetime import datetime
    today = datetime.now().strftime("%Y-%m-%d")
    _seed(today, "cache-test-model")
    s = _get_token_stats()
    t = s["today"]
    check("cache_hit/miss 按日累加", t["cache_hit"] >= 90 and t["cache_miss"] >= 60, str(t))
    check("cache 字段随 input/output 一并下发", "cache_hit" in s["month"], str(list(s["month"].keys())))
    hist = s.get("history") or []
    check("按日 history 下发且含当天", any(h["date"] == today for h in hist), str(hist[:2]))
    check("history 行带缓存字段", all("cache_hit" in h and "date" in h for h in hist), str(hist[:1]))

asyncio.run(_stats_check())

# ---------- _models_endpoint 推导 ----------
check("deepseek 列表端点", _models_endpoint("deepseek", "") == "https://api.deepseek.com/v1/models")
check("glm 列表端点", _models_endpoint("glm", "") == "https://open.bigmodel.cn/api/paas/v4/models")
check("自定义 chat url → /models",
      _models_endpoint("openai", "http://127.0.0.1:9999/v1/chat/completions")
      == "http://127.0.0.1:9999/v1/models")
check("ollama → /api/tags",
      _models_endpoint("ollama", "http://localhost:11434") == "http://localhost:11434/api/tags")

# ---------- get_stats.planes：主回复 vs 杂务平面分组用量（2026-10-01 模型面板用量区） ----------
# 主回复=purpose「聊天」精确匹配；杂务=其余全部 purpose。窗口=今日/本月（本地日，
# created_at 为 UTC 存储——边界折算正确性靠"边界±一行"的种子行锁定）。
from app.routers.settings import _usage_planes  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

_planes_before = _usage_planes()


def _bound_utc(day):
    return datetime.strptime(day, "%Y-%m-%d").astimezone().astimezone(timezone.utc)


_today_bound = _bound_utc(datetime.now().strftime("%Y-%m-%d"))
_month_bound = _bound_utc(datetime.now().strftime("%Y-%m-01"))
_ts = lambda dt: dt.strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731  call_log.created_at 同款 UTC 文本


def _seed_planes(c):
    c.executemany(
        "INSERT INTO call_log (created_at, purpose, model, prompt_tokens, completion_tokens) "
        "VALUES (?,?,?,?,?)", [
            # 今日窗口内·主回复
            (_ts(_today_bound + timedelta(seconds=60)), "聊天", "planes-test", 111, 11),
            # 本月起点前一天=上月·主回复（今日/本月两窗都必须排除）
            (_ts(_month_bound - timedelta(seconds=86400)), "聊天", "planes-test", 222, 22),
            # 今日杂务两笔
            (_ts(_today_bound + timedelta(seconds=120)), "记忆精选", "planes-test", 50, 5),
            (_ts(_today_bound + timedelta(seconds=180)), "游戏决策", "planes-test", 70, 7),
            # 诱饵：前缀形近但非精确「聊天」→ 必须记杂务
            (_ts(_today_bound + timedelta(seconds=240)), "聊天记录", "planes-test", 999, 99),
        ])


writer.execute(_seed_planes)
_planes_after = _usage_planes()


def _planes_delta(after, before, win, plane):
    a, b = after[win][plane], before[win][plane]
    return {k: a[k] - b[k] for k in a}


_d_today_main = _planes_delta(_planes_after, _planes_before, "today", "main")
check("planes 今日主回复=「聊天」精确匹配",
      _d_today_main == {"input": 111, "output": 11, "cache_hit": 0, "cache_miss": 0, "calls": 1},
      str(_d_today_main))
_d_today_chores = _planes_delta(_planes_after, _planes_before, "today", "chores")
check("planes 今日杂务=其余全部 purpose（含「聊天记录」诱饵）",
      _d_today_chores == {"input": 50 + 70 + 999, "output": 5 + 7 + 99,
                          "cache_hit": 0, "cache_miss": 0, "calls": 3},
      str(_d_today_chores))
_d_month_main = _planes_delta(_planes_after, _planes_before, "month", "main")
check("planes 本月主回复排除上月行",
      _d_month_main["input"] == 111 and _d_month_main["calls"] == 1, str(_d_month_main))
_d_month_chores = _planes_delta(_planes_after, _planes_before, "month", "chores")
check("planes 本月杂务与今日一致（种子全在本月）",
      _d_month_chores == _d_today_chores, str(_d_month_chores))
check("planes 平面字段齐全",
      all(k in _planes_after["today"]["chores"]
          for k in ("input", "output", "cache_hit", "cache_miss", "calls")),
      str(_planes_after["today"]["chores"]))


# ---------- 模型预设 save/apply/delete（ws 派发） ----------
import faulthandler  # noqa: E402
faulthandler.dump_traceback_later(60, exit=True)
from fastapi.testclient import TestClient  # noqa: E402
import main as _main  # noqa: E402
from main import config as _cfg  # noqa: E402

client = TestClient(_main.app)
with client.websocket_connect("/ws", headers={"Host": "127.0.0.1:8765"}) as ws:
    ws.receive_json()  # 连接即推 game_state

    def send_expect(stype, payload, want):
        ws.send_json({"type": stype, "payload": payload})
        deadline = None
        import time
        deadline = time.time() + 10
        while time.time() < deadline:
            m = ws.receive_json()
            if m["type"] == want:
                return m["payload"]
        raise AssertionError(f"未等到 {want}")

    # 预先放一把当前卡配置（模拟用户已保存）
    _cfg.update({"models": {"chat": {"provider": "deepseek", "model": "deepseek-chat", "url": "",
                                     "api_key": "sk-live"},
                            "memory": {"provider": "deepseek", "model": "m1", "url": ""},
                            "embedding": {"provider": "keyword", "model": "", "url": ""}}})
    p = send_expect("save_model_preset", {"name": "测试档"}, "model_preset_saved")
    check("预设保存 ok", p.get("ok") is True, str(p))
    saved = _cfg.get("models.presets", [])
    check("预设落盘含三卡快照", len(saved) == 1 and set(saved[0]["targets"]) == {"chat", "memory", "embedding"},
          str(saved))
    check("预设不含 api_key", "api_key" not in saved[0]["targets"]["chat"], str(saved[0]))

    # 切走再应用：chat 换成别的，应用预设应切回（密钥留在卡上不动）
    _cfg.update({"models": {"chat": {"model": "other-model"}}})
    p = send_expect("apply_model_preset", {"name": "测试档"}, "model_preset_applied")
    check("预设应用 ok", p.get("ok") is True, str(p))
    check("应用后 model 切回", _cfg.get("models.chat.model") == "deepseek-chat",
          _cfg.get("models.chat.model"))
    check("应用不动已存密钥", _cfg.get("models.chat.api_key") == "sk-live")

    p = send_expect("delete_model_preset", {"name": "测试档"}, "model_preset_deleted")
    check("预设删除 ok", p.get("ok") is True and _cfg.get("models.presets", []) == [])

    # 用量明细查询（官网式筛选页的数据源）
    from datetime import datetime
    today = datetime.now().strftime("%Y-%m-%d")
    def _seed_usage(c):
        _upsert_token_stats(c, "usage-model-a", 100, 10, cache_hit=60, cache_miss=40)
        _upsert_token_stats(c, "usage-model-b", 30, 3, cache_hit=0, cache_miss=0)
    _main.writer.execute(_seed_usage)
    p = send_expect("get_usage", {"start": today, "end": today}, "usage")
    rows = p.get("rows") or []
    models = {r["model"] for r in rows}
    check("get_usage 返回范围内日期×模型行",
          {"usage-model-a", "usage-model-b"} <= models, str(rows))
    ra = next(r for r in rows if r["model"] == "usage-model-a")
    check("用量行字段齐全", all(k in ra for k in ("date", "input", "output", "cache_hit", "cache_miss")), str(ra))
    p2 = send_expect("get_usage", {"start": "2000-01-01", "end": "2000-01-02"}, "usage")
    check("空范围返回空行不炸", p2.get("rows") == [], str(p2))

    # 模型面板「用量构成」区（2026-10-01）：get_stats 响应带 planes（主回复 vs 杂务），旧字段保留
    p = send_expect("get_stats", {}, "stats")
    planes = p.get("planes") or {}
    check("get_stats 响应带 planes 且双窗双平面齐全",
          all(w in planes and set(planes[w]) == {"main", "chores"} for w in ("today", "month")),
          str(planes))
    check("get_stats 旧字段保留（主窗顶栏 applyStats 兼容）",
          all(k in p for k in ("today", "month", "history")), str(list(p)))
    check("planes WS 口径与路由内直算一致",
          planes == {"today": _planes_after["today"], "month": _planes_after["month"]}, str(planes))

    # 未知预设：ok=False 且带 message
    p = send_expect("apply_model_preset", {"name": "不存在"}, "model_preset_applied")
    check("未知预设报错不炸", p.get("ok") is False and p.get("message"), str(p))

print(f"===== 结果: {PASS} 通过, {FAIL} 失败 =====")
sys.exit(1 if FAIL else 0)
