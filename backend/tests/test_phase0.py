"""阶段 0 止血回归（重构方案 2026-09-07）：安全护栏 + 数据层 + bug 修复。

运行：python tests/test_phase0.py
覆盖：
- 0.2 WS/HTTP Origin/Host 护栏（恶意网页拒；Electron 主进程无 Origin、file://"null" 放行）
- 0.2 get_settings 脱敏（api_key 不回传明文，改 has_api_key）；save_settings 空串不清键
- 0.3 SQLite PRAGMA（WAL / busy_timeout 落库）
- 0.6 日记窗口本地日期 → UTC 区间换算（UTC+8 凌晨事件不丢）
- 0.7 prompt_builder memory 段开关对尾部注入生效
- 0.9 set_avatar kind 入口先校验（目录穿越不落盘）
"""
import asyncio
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须先于 import main：把后端整个装配进临时数据目录（同 test_integration 手法）
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_p0_")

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


# ---------- 0.3 SQLite PRAGMA ----------
from core.db_writer import DatabaseWriter, Reader  # noqa: E402
import db as schema  # noqa: E402

_tmp_db = os.path.join(os.environ["DATA_DIR"], "pragma.db")
_w = DatabaseWriter(_tmp_db)
_w.execute(schema.apply_schema)
_r = Reader(_tmp_db)
check("0.3 写连接 WAL 生效", _r.query_one("PRAGMA journal_mode")["journal_mode"] == "wal")
check("0.3 busy_timeout 生效", _r.query_one("PRAGMA busy_timeout")["timeout"] == 5000)
_w.shutdown()
_r.close()

# ---------- 0.6 日记 UTC 窗口换算 ----------
from diary.manager import _utc_range_for_local_date  # noqa: E402

# 模拟 UTC+8：本地 2026-09-07 10:00 = UTC 02:00 → 本地"今天"的窗口应为
# UTC 2026-09-06 16:00 ~ 2026-09-07 16:00（覆盖本地 0~8 点，修复前会丢）
start, end = _utc_range_for_local_date("2026-09-07",
                                       now=datetime(2026, 9, 7, 10, 0, 0),
                                       utcnow=datetime(2026, 9, 7, 2, 0, 0))
check("0.6 本地日期起点换算 UTC", start == "2026-09-06 16:00:00", start)
check("0.6 本地日期终点换算 UTC", end == "2026-09-07 16:00:00", end)
start0, end0 = _utc_range_for_local_date("2026-09-07",
                                         now=datetime(2026, 9, 7, 5, 0, 0),
                                         utcnow=datetime(2026, 9, 7, 5, 0, 0))
check("0.6 零时区窗口不变", (start0, end0) == ("2026-09-07 00:00:00", "2026-09-08 00:00:00"),
      f"{start0}~{end0}")

# ---------- 0.7 memory 段开关 ----------
import presets  # noqa: E402
from prompt_builder import PromptBuilder  # noqa: E402


class _Cfg:
    def get(self, key, default=None):
        return {"system.history_limit": 20}.get(key, default)


class _Persona:
    def get(self):
        return {"first_meeting": ""}  # 不触发"第一次见面"分支，聚焦段开关


_SEGS_ON = [{"id": s, "enabled": True, "content": s}
            for s in ("system", "tone", "char_desc", "time_context")]
_SEGS_ON.append({"id": "memory", "enabled": True, "content": ""})
_SEGS_OFF = [dict(s, enabled=False) if s["id"] == "memory" else s for s in _SEGS_ON]

_pb = PromptBuilder(_Cfg(), _Persona())
_orig_resolve = presets.resolve_segments
presets.resolve_segments = lambda cfg: _SEGS_ON
_built_on = _pb.build("hi", [], memories_injection="她喜欢草莓")
presets.resolve_segments = lambda cfg: _SEGS_OFF
_built_off = _pb.build("hi", [], memories_injection="她喜欢草莓")
presets.resolve_segments = _orig_resolve
check("0.7 memory 段开 → 尾部注入",
      any("她喜欢草莓" in m["content"] for m in _built_on))
check("0.7 memory 段关 → 不注入",
      not any("她喜欢草莓" in m["content"] for m in _built_off))

# ---------- 以下用例需要完整装配（import main） ----------
import main  # noqa: E402


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


async def _call(name, ws, payload):
    await main.HANDLERS[name](ws, payload)


# ---------- 0.2 settings 脱敏 ----------
_ws = FakeWS()
main.config.update({"models": {"chat": {"api_key": "sk-secret-123"}}})
asyncio.run(_call("get_settings", _ws, {}))
_payload = _ws.sent[0]["payload"]
_chat = _payload["models"]["chat"]
check("0.2 settings 不回传明文 key", _chat.get("api_key") == "", str(_chat.get("api_key")))
check("0.2 has_api_key 标记", _chat.get("has_api_key") is True)

_ws = FakeWS()
asyncio.run(_call("save_settings", _ws, {
    "models": {"chat": {"api_key": "", "model": "deepseek-chat"}}}))
check("0.2 空串回写保持原 key",
      main.config.data["models"]["chat"]["api_key"] == "sk-secret-123")
check("0.2 其他字段照常更新",
      main.config.data["models"]["chat"]["model"] == "deepseek-chat")
asyncio.run(_call("save_settings", _ws, {"models": {"chat": {"api_key": "sk-new-456"}}}))
check("0.2 显式新 key 正常覆盖",
      main.config.data["models"]["chat"]["api_key"] == "sk-new-456")

# ---------- 0.9 set_avatar kind 先校验 ----------
_ws = FakeWS()
_evil_path = os.path.normpath(os.path.join(main.IMAGES_DIR, "..", "evil.png"))
asyncio.run(_call("set_avatar", _ws, {
    "kind": "../evil", "data_url": "data:image/png;base64,AAAA"}))
check("0.9 非法 kind 返回 error", _ws.sent and _ws.sent[0].get("type") == "error")
check("0.9 目录穿越不落盘", not os.path.exists(_evil_path))
_ws = FakeWS()
asyncio.run(_call("set_avatar", _ws, {
    "kind": "me", "data_url": "data:image/png;base64,AAAA"}))
check("0.9 合法 kind 正常保存",
      _ws.sent and _ws.sent[0].get("type") == "avatar_saved")

# ---------- 头像任意读封堵（读侧围栏 + 写侧白名单） ----------
from app.media import _avatar_path as _avatar_path  # noqa: E402

_orig_persona_get = main.persona.get
try:
    main.persona.get = lambda: {"avatar": "/images/../../database.db"}
    check("头像读侧：../ 穿越 → None", _avatar_path("her") is None)
    _abs_avatar = os.path.join(os.environ["DATA_DIR"], "database.db")
    main.persona.get = lambda _a=_abs_avatar: {"avatar": _a}
    check("头像读侧：绝对路径 → None", _avatar_path("her") is None)
    main.persona.get = lambda: {"avatar": "/images/avatar_me.png"}
    # 合法相对路径不断言存在性，仅断言围栏不误杀格式（存在才返路径，不存在返 None）
    _ok = _avatar_path("her") in (None, os.path.join(main.IMAGES_DIR, "avatar_me.png"))
    check("头像读侧：合法格式不误杀", _ok)
    main.persona.get = _orig_persona_get
    main.persona.update({"avatar": "/images/../../database.db"})
    check("头像写侧：../ 白名单拒绝",
          ".." not in str(main.persona.get().get("avatar") or ""))
    main.persona.update({"avatar": _abs_avatar})
    check("头像写侧：绝对路径白名单拒绝",
          main.persona.get().get("avatar") != _abs_avatar)
finally:
    main.persona.get = _orig_persona_get

# ---------- 0.2 WS/HTTP 护栏（TestClient 走真实中间件） ----------
from fastapi.testclient import TestClient  # noqa: E402

client = TestClient(main.app, base_url="http://127.0.0.1:8765")
# starlette 1.6 TestClient 的 WS 握手 Host 恒为 testserver，与 base_url 无关，显式带上
_LOCAL_HOST = {"Host": "127.0.0.1:8765"}


def _ws_first(headers=None):
    with client.websocket_connect("/ws", headers={**_LOCAL_HOST, **(headers or {})}) as cw:
        return cw.receive_json()


# 头像读侧 HTTP 层面：恶意值 → 404 而非文件内容
_orig_get2 = main.persona.get
try:
    main.persona.get = lambda: {"avatar": "/images/../../database.db"}
    check("头像读侧：../ 穿越 HTTP 404", client.get("/avatar/her").status_code == 404)
    _abs2 = os.path.join(os.environ["DATA_DIR"], "database.db")
    main.persona.get = lambda _a=_abs2: {"avatar": _a}
    check("头像读侧：绝对路径 HTTP 404", client.get("/avatar/her").status_code == 404)
finally:
    main.persona.get = _orig_get2


check("0.2 无 Origin（Electron 主进程）可连", _ws_first().get("type") == "game_state")
check("0.2 file://（Origin=null）可连",
      _ws_first({"Origin": "null"}).get("type") == "game_state")
_rejected = False
try:
    _ws_first({"Origin": "https://evil.com"})
except Exception:
    _rejected = True
check("0.2 恶意 Origin 的 WS 被拒", _rejected)
check("0.2 纯函数：恶意 Host 拒", not main._local_origin_ok(None, "evil.com:8765"))
check("0.2 纯函数：恶意 Origin 拒", not main._local_origin_ok("https://evil.com", None))
check("0.2 纯函数：本机 Origin 放行",
      main._local_origin_ok("http://127.0.0.1:8765", "127.0.0.1:8765"))
# 2026-09-09 体检：startswith 前缀匹配可被回环前缀域名绕过，须精确比对主机名
check("0.2 前缀绕过拦截", not main._local_origin_ok("http://localhost.evil.com", None)
      and not main._local_origin_ok("http://127.0.0.1.evil.com", None))
check("0.2 本机其他端口 Origin 放行（预览联调）",
      main._local_origin_ok("http://localhost:5500", "127.0.0.1:8765"))

# 一次性令牌（2026-09-09 体检整改）：设置后 API 必须带头/查询串，媒体 GET 豁免
import app.composition as _comp

class _TokReq:
    def __init__(self, headers=None, q=None):
        self.headers = headers or {}
        self.query_params = q or {}

_saved_token = _comp.AUTH_TOKEN
_comp.AUTH_TOKEN = "t-test-123"
check("令牌：无 token 拒", not _comp._token_ok(_TokReq()))
check("令牌：请求头放行", _comp._token_ok(_TokReq(headers={"x-aigirl-token": "t-test-123"})))
check("令牌：查询串放行", _comp._token_ok(_TokReq(q={"token": "t-test-123"})))
check("令牌：错 token 拒", not _comp._token_ok(_TokReq(headers={"x-aigirl-token": "bad"})))
_r = client.get("/health")  # 豁免路径不受令牌影响（启动.bat 探活 / <img> 无法带头）
check("令牌：/health 豁免", _r.status_code == 200)
_r = client.get("/nonexistent-api")  # 非豁免路径：无令牌 401
check("令牌：无令牌 API 401", _r.status_code == 401)
_comp.AUTH_TOKEN = _saved_token

_r = client.get("/health")
check("0.2 /health 本机放行", _r.status_code == 200 and _r.json().get("ok") is True)
_r = client.get("/health", headers={"Origin": "https://evil.com"})
check("0.2 /health 恶意 Origin 403", _r.status_code == 403)

# ---------- 0.11 日志截尾（超大日志不整读） ----------
_big = os.path.join(os.environ["DATA_DIR"], "logs", "app.log")
with open(_big, "w", encoding="utf-8") as f:
    f.write(("x" * 200 + "\n") * 2000)  # ~400KB > 256KB 截尾阈值
_ws = FakeWS()
asyncio.run(_call("get_logs", _ws, {"lines": 50}))
_logs = _ws.sent[0]["payload"]["lines"]
check("0.11 get_logs 返回且按行数截取",
      _ws.sent[0]["type"] == "logs" and len(_logs.splitlines()) == 50)

# 收藏双写一致性（2026-09-09 体检整改）：annotations 唯一事实源 + messages 派生重算
_bm_id = main.store.insert_message("user", "双写测试消息")


def _bm_rows():
    return main.reader.query(
        "SELECT value FROM annotations WHERE message_id=? AND kind='bookmark' ORDER BY value",
        (_bm_id,))


def _bm_flag():
    row = main.reader.query_one(
        "SELECT is_bookmarked, bookmarked_by FROM messages WHERE id=?", (_bm_id,))
    return (row["is_bookmarked"], row["bookmarked_by"])


main.store.set_bookmark(_bm_id, True, by="user")
main.store.set_bookmark(_bm_id, True, by="user")   # 重复收藏（双击/重试）不产生重复行
check("收藏：重复收藏幂等单行", [r["value"] for r in _bm_rows()] == ["user"]
      and _bm_flag() == (1, "user"))
main.store.set_bookmark(_bm_id, True, by="ai")     # 双侧收藏：标记位 ai 优先
check("收藏：双侧收藏标记 ai 优先", [r["value"] for r in _bm_rows()] == ["ai", "user"]
      and _bm_flag() == (1, "ai"))
main.store.set_bookmark(_bm_id, False, by="user")  # user 取消不灭 ai 的收藏与标记
check("收藏：user 取消后 ai 侧仍在", [r["value"] for r in _bm_rows()] == ["ai"]
      and _bm_flag() == (1, "ai"))
main.store.set_bookmark(_bm_id, False, by="ai")    # 最后一侧取消才清零
check("收藏：末侧取消清零", _bm_rows() == [] and _bm_flag() == (0, None))
_bk_list = main.store.list_bookmarks()
check("收藏：列表与标记位一致（本条不在列表）",
      all(b["message_id"] != _bm_id for b in _bk_list))

print(f"\n{'=' * 46}\n阶段 0 回归：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
