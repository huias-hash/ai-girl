"""P0-1 预算闸单测（2026-12-06）。

覆盖：① 未配预算时 check 恒通过（零行为变化）② 超限抛 BudgetExceeded
③ 在途预扣生效（并发两份不会双花）④ 后台站点捕获后不抛
⑤ reserve_chat_ratio 时后台先被拦、聊天仍有额度 ⑥ daily_cost_cny 配了
price_table 才生效。全程 fake 模型、临时 DATA_DIR、严禁出网、严禁真实 LLM。
"""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_budget_")

from app import composition as C  # noqa: E402
from models.base import BudgetExceeded, BaseChatModel  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}")


def reset_budget():
    """回到默认全关预算，清空在途预扣。"""
    C.config.data["budget"] = {
        "daily_tokens": 0,
        "daily_cost_cny": 0,
        "warn_ratio": 0.8,
        "hard_stop": True,
        "reserve_chat_ratio": 0.3,
        "price_table": {},
    }
    C.budget_guard._reserved = 0

    def _clear(c):
        c.execute("DELETE FROM token_stats")
        c.execute("DELETE FROM call_log")
    C.writer.execute(_clear)


def seed_usage(model: str, pt: int, ct: int):
    def _do(c):
        C._upsert_token_stats(c, model, pt, ct)
    C.writer.execute(_do)


class FakeChat(BaseChatModel):
    """不发任何网络请求的假聊天模型：_chat_stream 只回一句本地文本。"""
    name = "fake"

    def __init__(self):
        super().__init__({"provider": "fake", "model": "fake-model",
                          "url": "", "api_key": ""})

    async def _chat_stream(self, messages, **kwargs):
        yield "回复"


def test_disabled_check_passes():
    """① 未配预算（默认 0/关）：check 恒放行，零行为变化，也不写跳过日志。"""
    reset_budget()
    msgs = [{"role": "user", "content": "你好"}]
    reservation = C.budget_guard.check("聊天", messages=msgs, model=FakeChat())
    check("默认全关时 check 放行", reservation is not None)
    reservation.release()
    check("释放后在途预扣归零", C.budget_guard._reserved == 0)
    rows = C.reader.query("SELECT COUNT(*) n FROM call_log WHERE marker LIKE 'budget_skip%'")
    check("未拦截时不写 budget_skip 标记", (rows[0]["n"] if rows else 0) == 0)


def test_token_limit_raises():
    """② 当日 token 超限：入口抛 BudgetExceeded，并写 budget_skip 标记。"""
    reset_budget()
    C.config.data["budget"]["daily_tokens"] = 10
    seed_usage("fake-model", pt=10, ct=0)  # 已用 10，达到上限
    raised = False
    try:
        C.budget_guard.check("聊天", messages=[{"role": "user", "content": "hi"}],
                              model=FakeChat())
    except BudgetExceeded as e:
        raised = True
        check("角色判定为 chat", e.role == "chat")
        check("携带已用/上限", e.used == 10 and e.limit == 10)
    check("超限抛 BudgetExceeded", raised)
    rows = C.reader.query(
        "SELECT marker FROM call_log WHERE marker LIKE 'budget_skip%' ORDER BY id DESC LIMIT 1")
    check("跳过标记落库（budget_skip:token）",
          bool(rows) and rows[0]["marker"].startswith("budget_skip:token"))


def test_inflight_reserve_blocks_concurrent():
    """③ 在途预扣：第一份占用预扣后，第二份不能纯读表双花；释放后额度回归。"""
    reset_budget()
    msgs = [{"role": "user", "content": "测试在途预扣是否真实存在"}]
    est = C.budget_guard._estimate_prompt(msgs)
    check("prompt 估算量 > 0", est > 0)
    # 额度只够一份：第一份过，第二份必须被在途预扣拦下（DB 入账此时仍是 0）
    C.config.data["budget"]["daily_tokens"] = est

    r1 = C.budget_guard.check("聊天", messages=msgs)
    check("第一份在途请求放行", r1 is not None)

    second_blocked = False
    try:
        C.budget_guard.check("聊天", messages=msgs)
    except BudgetExceeded:
        second_blocked = True
    check("第二份被在途预扣拦下（未双花）", second_blocked)

    r1.release()
    check("释放后预扣归零", C.budget_guard._reserved == 0)
    r2 = C.budget_guard.check("聊天", messages=msgs)
    check("释放后额度回归、再次放行", r2 is not None)
    r2.release()


def test_background_site_captures():
    """④ 后台站点（moments.on_settle）捕获 BudgetExceeded 后静默跳过，不抛出。"""
    reset_budget()
    C.config.data["budget"]["daily_tokens"] = 10
    seed_usage("fake-model", pt=10, ct=0)

    def _seed_event(c):
        c.execute(
            "INSERT INTO events (type, importance, payload, actor) VALUES (?,?,?,?)",
            ("game_end", 2, json.dumps({"outcome": "win", "delta": 10}), "system"))
    C.writer.execute(_seed_event)

    from moments import MomentsManager
    mm = MomentsManager(C.config, C.writer, C.reader, lambda: FakeChat())

    raised = None
    try:
        asyncio.run(mm.on_settle("测试战报"))
    except Exception as e:  # noqa: BLE001
        raised = e
    check("后台站点不把 BudgetExceeded 抛到主链", raised is None)
    rows = C.reader.query("SELECT COUNT(*) n FROM moments")
    check("被拦时不落说说", (rows[0]["n"] if rows else 0) == 0)


def test_reserve_chat_ratio():
    """⑤ reserve_chat_ratio：额度被后台用掉一部分时，后台先被拦、聊天仍可用。"""
    reset_budget()
    C.config.data["budget"]["daily_tokens"] = 100
    C.config.data["budget"]["reserve_chat_ratio"] = 0.5  # 后台额度 = 50
    seed_usage("fake-model", pt=55, ct=0)  # 已用 55：后台限 50 已超，聊天限 100 未超

    chat_ok = True
    try:
        C.budget_guard.check("聊天", messages=[{"role": "user", "content": "你好"}])
    except BudgetExceeded:
        chat_ok = False
    check("聊天主链仍有额度", chat_ok)

    bg_blocked = False
    try:
        C.budget_guard.check("日记", messages=[{"role": "user", "content": "后台任务"}])
    except BudgetExceeded as e:
        bg_blocked = True
        check("后台角色判定为 background", e.role == "background")
    check("后台任务先被让位规则拦下", bg_blocked)


def test_cost_requires_price_table():
    """⑥ daily_cost_cny：未配 price_table 时金额闸不生效；配表后按价计价超限才拦。"""
    reset_budget()
    C.config.data["budget"]["daily_cost_cny"] = 1.0
    seed_usage("expensive-model", pt=1_000_000, ct=0)  # 100 万输入 token

    # 未配价格表：无法计价 → 金额闸不生效，放行
    ok_without_table = True
    try:
        C.budget_guard.check("聊天", messages=[{"role": "user", "content": "hi"}])
    except BudgetExceeded:
        ok_without_table = False
    check("未配 price_table 时金额闸不拦", ok_without_table)

    # 配表：in=2 元/1M → 100 万 token 计 2 元 > 1 元上限，应拦
    C.config.data["budget"]["price_table"] = {
        "expensive-model": {"in": 2.0, "out": 0.0}}
    blocked_with_table = False
    try:
        C.budget_guard.check("聊天", messages=[{"role": "user", "content": "hi"}])
    except BudgetExceeded:
        blocked_with_table = True
    check("配 price_table 后按金额超限拦截", blocked_with_table)

    snap = C.budget_guard.snapshot()
    check("快照回读当日用量与配置",
          snap["daily_cost_cny"] == 1.0 and snap["used_tokens"] == 1_000_000)


def main():
    test_disabled_check_passes()
    test_token_limit_raises()
    test_inflight_reserve_blocks_concurrent()
    test_background_site_captures()
    test_reserve_chat_ratio()
    test_cost_requires_price_table()
    print(f"\n===== budget: {PASS} passed, {FAIL} failed =====")
    return FAIL


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
