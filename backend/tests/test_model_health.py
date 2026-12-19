"""模型健康巡检单测（09-11，P69 教训）：空输出算失败、连续阈值判降级、恢复广播。

零出网：假模型/假嵌入注入；广播用列表捕获。直接调 probe_all()（run() 的常驻
循环不在单测范围——TestClient 环境本就不触发 lifespan）。
"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="aigirl_mh_")

from config import Config                    # noqa: E402
from model_health import ModelHealthMonitor  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")


class FakeLLM:
    """out 为 str 时正常返回；为 Exception 实例时抛出；空串模拟 P69 空输出。"""

    name = "fake-llm"

    def __init__(self):
        self.out = "OK"

    @property
    def model_name(self):
        return "fake-llm"

    async def complete(self, messages, purpose=""):
        out = self.out
        if isinstance(out, Exception):
            raise out
        return out


class FakeEmbed:
    def __init__(self):
        self.vec = [0.1, 0.2]

    def encode(self, text):
        if not self.vec:
            raise RuntimeError("空向量")
        return self.vec


def make_monitor(chat_out="OK", pushes=None):
    chat = FakeLLM()
    chat.out = chat_out
    mem = FakeLLM()   # 与 chat 槽位独立实例：单槽位降级不能连坐另一个
    mem.out = "OK"
    emb = FakeEmbed()
    cfg = Config(os.path.join(tempfile.mkdtemp(prefix="aigirl_mh_c_"), "config.json"))
    cfg.update({"model_health": {"enabled": True, "interval_min": 180, "fail_threshold": 2}})
    mon = ModelHealthMonitor(cfg, lambda: chat, lambda: mem, lambda: emb,
                             push_fn=lambda t, p: pushes.append(p))
    return mon, chat, emb


def main():
    print("[model_health]")

    # ---- 全健康：零推送 ----
    pushes = []
    mon, chat, emb = make_monitor("OK", pushes)
    asyncio.run(mon.probe_all())
    st = mon.status()
    check("全健康：三槽位 ok", all(v["ok"] for v in st["slots"].values())
          and not st["degraded"], str(st))
    check("全健康：零告警推送", len(pushes) == 0, str(len(pushes)))

    # ---- 空输出算失败（P69 核心）：第 1 次不告警 ----
    chat.out = ""   # 空输出
    asyncio.run(mon.probe_all())
    st = mon.status()
    check("空输出第 1 次：记失败但不降级",
          st["slots"]["chat"]["fails"] == 1 and not st["slots"]["chat"]["degraded"],
          str(st["slots"]["chat"]))

    # ---- 连续第 2 次 → 降级 + 告警广播 ----
    asyncio.run(mon.probe_all())
    st = mon.status()
    pushes_now = len(pushes)
    check("连续 2 次空输出 → 降级",
          st["slots"]["chat"]["degraded"] and st["degraded"], str(st["slots"]["chat"]))
    check("降级边界推送一次 model_health", pushes_now == 1
          and pushes[-1].get("degraded") is True, str(len(pushes)))
    check("降级事件里带空输出原因",
          "空输出" in st["slots"]["chat"]["last_error"], st["slots"]["chat"]["last_error"])

    # ---- 已降级状态下继续失败：不重复广播（只在边界推） ----
    asyncio.run(mon.probe_all())
    check("降级期间重复失败不重复广播", len(pushes) == pushes_now, str(len(pushes)))

    # ---- 恢复：成功一次即复位 + 恢复广播 ----
    chat.out = "OK"
    asyncio.run(mon.probe_all())
    st = mon.status()
    check("恢复：复位不再降级", not st["slots"]["chat"]["degraded"]
          and st["slots"]["chat"]["fails"] == 0, str(st["slots"]["chat"]))
    check("恢复边界推送一次", len(pushes) == pushes_now + 1
          and pushes[-1].get("degraded") is False, str(len(pushes)))

    # ---- 抛异常路径（网络错/超时）：同空输出计数 ----
    chat.out = RuntimeError("connect timeout")
    asyncio.run(mon.probe_all())
    st = mon.status()
    check("异常路径：记失败且错误体留存",
          st["slots"]["chat"]["fails"] == 1
          and "connect timeout" in st["slots"]["chat"]["last_error"],
          str(st["slots"]["chat"]))

    # ---- 嵌入槽：空向量算失败 ----
    mon2, _, emb2 = make_monitor("OK", [])
    emb2.vec = []
    asyncio.run(mon2.probe_all())
    st2 = mon2.status()
    check("嵌入空向量记失败",
          st2["slots"]["embedding"]["fails"] == 1, str(st2["slots"]["embedding"]))

    print(f"===== model_health: {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
