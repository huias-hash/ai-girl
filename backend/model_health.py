"""模型健康巡检（09-11，P69 事故的直接教训）。

三个模型槽位（chat/memory/embedding）低频探针：每 interval_min 各发一次极短
调用，**空输出也算失败**（vision-exp 空内容事件就是这类"不抛异常的坏"，只有
主动探针能看见）。连续 fail_threshold 次异常 → 判降级并广播 model_health
告警；恢复时同样广播。探针成本可忽略（1 token 补全，默认 3 小时一次）。

广播经注入的 push 回调（composition 里接 _push_ws），模块本身不 import app.ws，
避免环。TestClient 环境 lifespan 不触发，单测直接喂假模型调 probe_all()。
"""
import asyncio
import logging

from app import tasks

logger = logging.getLogger(__name__)

_PROBE_PROMPT = [{"role": "user", "content": "健康检查：只回复两个字母 OK"}]


class ModelHealthMonitor:
    def __init__(self, config, chat_getter, memory_getter, embedding_getter,
                 push_fn=None):
        self.cfg = config
        self._chat_getter = chat_getter
        self._memory_getter = memory_getter
        self._embedding_getter = embedding_getter
        self._push = push_fn or (lambda *_: None)
        # slot → {"ok": bool, "fails": int, "degraded": bool, "last_error": str, "checked_at": iso}
        self._state: dict = {}

    # ---- 探针 ----
    async def _probe_llm(self, model) -> None:
        """LLM 槽位探针：非空回复才算过（空输出=坏，P69）。"""
        text = await asyncio.wait_for(
            model.complete(_PROBE_PROMPT, purpose="健康巡检"), 20.0)
        if not (text or "").strip():
            raise RuntimeError("空输出（模型对纯文本提示返回空 content）")

    @staticmethod
    async def _probe_embedding(model) -> None:
        vec = await asyncio.wait_for(asyncio.to_thread(model.encode, "健康检查"), 20.0)
        if not vec:
            raise RuntimeError("空向量")

    def _record(self, slot: str, ok: bool, error: str = "") -> None:
        st = self._state.setdefault(slot, {"ok": True, "fails": 0,
                                           "degraded": False, "last_error": "",
                                           "checked_at": ""})
        from datetime import datetime
        st["checked_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if ok:
            st["fails"] = 0
            st["last_error"] = ""
            if st["degraded"]:
                st["degraded"] = False
                st["ok"] = True
                logger.info("model health RECOVERED: %s", slot)
                self._push("model_health", self.status())
            st["ok"] = True
            return
        st["fails"] = int(st.get("fails", 0)) + 1
        st["last_error"] = error[:160]
        threshold = int(self.cfg.get("model_health.fail_threshold", 2))
        st["ok"] = False
        if st["fails"] >= threshold and not st["degraded"]:
            st["degraded"] = True
            logger.warning("model health DEGRADED: %s (%s)", slot, st["last_error"])
            self._push("model_health", self.status())

    async def _probe_slot(self, slot: str):
        try:
            if slot == "chat":
                model = self._chat_getter()
                if model is None:
                    raise RuntimeError("未配置")
                await self._probe_llm(model)
            elif slot == "memory":
                model = self._memory_getter()
                if model is None:
                    raise RuntimeError("未配置")
                await self._probe_llm(model)
            else:
                model = self._embedding_getter()
                if model is None:
                    raise RuntimeError("未配置")
                await self._probe_embedding(model)
        except Exception as e:  # noqa: BLE001  探针任何异常都算失败
            self._record(slot, False, str(e))
        else:
            self._record(slot, True)

    async def probe_all(self):
        for slot in ("chat", "memory", "embedding"):
            await self._probe_slot(slot)

    def status(self) -> dict:
        return {"slots": {k: dict(v) for k, v in self._state.items()},
                "degraded": any(v.get("degraded") for v in self._state.values())}

    # ---- 常驻循环 ----
    async def run(self):
        if not bool(self.cfg.get("model_health.enabled", True)):
            return
        interval = max(30, int(self.cfg.get("model_health.interval_min", 180))) * 60
        await asyncio.sleep(90)   # 启动缓冲：让位给真正的初始化与首聊
        while True:
            try:
                await self.probe_all()
            except Exception as e:  # noqa: BLE001
                logger.warning("model health probe error: %s", e)
            await asyncio.sleep(interval)
