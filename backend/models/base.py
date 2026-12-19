"""模型抽象层：混合能力接口 + 实例化注册。

基类与接口定义（需求 08 / T 详设）：
- BaseChatModel：对话/流式，各 provider 实现。
- BaseEmbeddingModel：文本嵌入 + 相似度，缺省用关键词嵌入兜底。

LLM 入账唯一出口（2026-09-10 体检定案）：chat_stream/complete 在基类收口，
流结束/完成时通知 add_usage_listener 注册的监听者（装配层注册一次，
写 token_stats + call_log）。此前只有聊天与游戏路径入账，curator/情绪/
摘要/主动决策/日记等便宜模型调用全部漏记，用量页长期低估。

最后请求快照（2026-09-25「模型请求」面板）：chat_stream/complete 在基类
把每次调用收进 model.history（deque 上限 HISTORY_MAX，新在后；含请求
messages、成败、错误、用量、空输出标记——失败/中断的调用也留档）。
设置面板经 get_last_llm_requests 读取；base64 图片摘占位。

usage 并发隔离（2026-10-01 批2）：last_usage 曾是实例属性，同一模型实例
并发调用（聊天与游戏决策/杂务并行是常态）互相覆盖 → token 记账张冠李戴。
改 contextvars.ContextVar 存储：每次调用在各自 asyncio Task 的上下文里
独立持有 usage（Task 边界天然隔离），provider 读写一律走 _set_usage/
_get_usage 辅助方法（last_usage 属性保留为同义转发，兼容外部读者）。
跨 Task 读取拿不到调用内部值是本设计的必然——对账一律走监听者入参或
history 条目，两者都在调用上下文内收口。
"""
import asyncio
import contextvars
import inspect
import logging
import time
from abc import ABC, abstractmethod
from collections import deque
from typing import AsyncIterator

from token_counter import strip_data_urls

logger = logging.getLogger(__name__)


class ProviderHTTPError(RuntimeError):
    """provider 收到服务端 4xx/5xx HTTP 状态应答（批2 错误分类）。

    message 文本与旧 RuntimeError 完全一致（"HTTP {status}: {detail}"），
    现有按文本断言的测试不受影响；新增类型 + .status 便于上层区分
    "服务端明确应答"与传输层故障（超时/断连，修复阶梯据此决定重发策略）。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class BudgetExceeded(RuntimeError):
    """当日 token/金额预算已达上限，调用在 LLM 请求发出前被闸住（2026-12-06 P0-1）。

    由装配层注册的 BudgetGuard 在 chat_stream/complete 入口抛出；后台任务捕获后
    静默跳过本次，聊天主链捕获后转成她的口语回复，不弹红色报错。"""

    def __init__(self, role: str, purpose: str, used: int, limit: int, reason: str = ""):
        self.role = role          # chat | background
        self.purpose = purpose
        self.used = used
        self.limit = limit
        self.reason = reason
        super().__init__(reason or f"预算上限已达（{role}/{purpose}）")


# 每次调用的 usage 存在当前上下文（ContextVar）：asyncio Task 创建时拷贝
# 上下文，Task 内的 set 只影响自己的副本 → 同实例并发调用天然隔离。
_usage_var: contextvars.ContextVar = contextvars.ContextVar("model_last_usage",
                                                            default=None)


def _sanitize_for_view(value, _depth: int = 0):
    """递归拷贝请求体供面板查看：所有字符串里的 base64 data URL 摘成 [img]
    （口径同 token_counter），防止多 MB 图片原样搬过 WS 与面板。深度封顶防自引用。"""
    if _depth > 6:
        return "…"
    if isinstance(value, str):
        return strip_data_urls(value)
    if isinstance(value, dict):
        return {k: _sanitize_for_view(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_for_view(v, _depth + 1) for v in value]
    return value

_usage_listeners: list = []

# 预算闸（P0-1）：装配层在 init 后注入一个实现 check(purpose, messages, model)
# -> Reservation 的守卫对象；未注入（旧装配/单测直构模型）时恒不拦截。
_budget_guard = None


def set_budget_guard(guard) -> None:
    """注册预算守卫（装配层调用一次）；None=关闭预算闸（默认零行为变化）。"""
    global _budget_guard
    _budget_guard = guard


def _acquire_budget(model, purpose: str, messages: list):
    """入口预检：返回守卫发的预留凭证（用完须 release）；未注册守卫返回 None。"""
    if _budget_guard is None:
        return None
    return _budget_guard.check(purpose, messages=messages, model=model)


def add_usage_listener(fn) -> None:
    """注册入账监听者：fn(model, usage|None, messages, reply, purpose)。
    usage 为 provider 上报的官方用量（None=未上报，监听者自行估算）。
    同步/异步监听者均可：异步由 _emit_usage_async await，同步由装配层自行
    spawn/execute_async 非阻塞落库（P1：禁止在 async 内同步 writer.execute 堵 loop）。"""
    if fn not in _usage_listeners:
        _usage_listeners.append(fn)


def _emit_usage(model, messages: list, reply: str, purpose: str) -> None:
    usage = getattr(model, "last_usage", None)
    for fn in _usage_listeners:
        try:
            fn(model, usage, messages, reply, purpose)
        except Exception:  # noqa: BLE001
            logger.exception("usage listener failed")


async def _emit_usage_async(model, messages: list, reply: str, purpose: str) -> None:
    """async 内记账唯一出口（P1）：同步监听者必须自身非阻塞（装配层 spawn），
    异步监听者在此 await；绝不在事件循环线程上同步等待 writer.execute。"""
    usage = getattr(model, "last_usage", None)
    for fn in list(_usage_listeners):
        try:
            res = fn(model, usage, messages, reply, purpose)
            if inspect.isawaitable(res):
                await res
        except Exception:  # noqa: BLE001
            logger.exception("usage listener failed")


class BaseChatModel(ABC):
    name = "base"
    # function calling 能力开关：agent 工具环据此自动降级（不支持=纯文本单向流式）
    supports_tools = False
    # 每实例保留的调用快照条数（「模型请求」面板历史队列）
    HISTORY_MAX = 20

    def __init__(self, config: dict):
        self.config = config or {}
        # 代理槽位（2026-10-11 分卡代理）：chat/memory，决定取哪个模型 API 池；
        # factory.create_chat_model 按槽位回填，直构实例（单测）默认 chat。
        self._proxy_slot = (config or {}).get("proxy_slot", "chat")
        # 最近一次请求的真实 usage 由 provider 在流结束时经 _set_usage 写入
        # 当前调用上下文（None=该 provider 不上报）。形如 {prompt, completion,
        # cache_hit, cache_miss}，供缓存命中统计读取。批2 前是实例属性，
        # 并发调用互相覆盖 → 改 ContextVar（见模块头）。
        # 调用快照环形队列（新在后；面板取反序展示）。条目结构见 _open_entry
        self.history = deque(maxlen=self.HISTORY_MAX)
        self._entry_seq = 0
        # params 越界兜底（2026-12-12 线上 400）：config 侧已在落库/加载期归一，但
        # 手改 config.json 后热重启、或将来新入口绕过校验，仍可能把 999999 递到这里。
        # 这层只做最后一道钳制并留日志：> 32768 落 8192、< 256 抬 256、0/负数/非数字
        # = 摘掉（自动，下发时用服务端默认）。不动其它键，不写回 config。
        p = self.config.get("params")
        if isinstance(p, dict) and "max_tokens" in p:
            try:
                mt = int(float(p["max_tokens"]))
            except (TypeError, ValueError):
                mt = None
            fixed = None
            if mt is None or mt <= 0:
                fixed = {k: v for k, v in p.items() if k != "max_tokens"}
            elif mt > 32768:
                fixed = dict(p, max_tokens=8192)
            elif mt < 256:
                fixed = dict(p, max_tokens=256)
            if fixed is not None:
                if mt is not None and mt > 0:
                    logger.warning("params.max_tokens=%s out of range → %s",
                                   mt, fixed.get("max_tokens", "自动(不下发)"))
                # 就地改传入的 dict：各 provider 构造尾部常再读一次 config["params"]
                # （DeepSeekModel 的 self.config/self.params、claude 的必填 max_tokens），
                # 就地写才不会出现"base 钳了、provider 还用原值"的两份真相
                config["params"] = fixed

    # ---- usage 并发隔离（批2）：读写唯一入口 ----
    def _set_usage(self, u: dict | None) -> None:
        """provider 上报官方用量：写入当前调用上下文（同 Task 内后续可读）。"""
        _usage_var.set(u)

    def _get_usage(self) -> dict | None:
        """读当前调用上下文的 usage（None=未上报/不在调用上下文）。"""
        return _usage_var.get()

    @property
    def last_usage(self):
        """兼容转发：等价 _get_usage()（外部读者保留属性形态）。"""
        return _usage_var.get()

    @last_usage.setter
    def last_usage(self, value):
        _usage_var.set(value)

    def _open_entry(self, messages: list, purpose: str) -> dict:
        """调用开始：留档请求（失败的调用也留——排查"到底发了什么"正是本功能的存在理由）。
        ok 三态：None=进行中/未完成，True=成功，False=异常收口。"""
        self._entry_seq += 1
        entry = {
            "id": self._entry_seq,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "purpose": purpose,
            "model": self.model_name,
            "ok": None,
            "error": None,
            "reply_chars": 0,
            "empty_reply": False,
            "usage": None,
            "messages": _sanitize_for_view(list(messages or [])),
        }
        self.history.append(entry)
        return entry

    def _close_entry(self, entry: dict, reply: str, error: BaseException | None = None) -> None:
        """调用收口：成败/错误/回复长度/用量写回同一条目。"""
        entry["ok"] = error is None
        if error is not None:
            entry["error"] = str(error)[:200] or error.__class__.__name__
        entry["reply_chars"] = len(reply or "")
        entry["empty_reply"] = not (reply or "").strip()
        u = self._get_usage()
        if isinstance(u, dict) and u:
            entry["usage"] = {k: u.get(k)
                              for k in ("prompt", "completion", "cache_hit", "cache_miss")}

    @property
    def model_name(self) -> str:
        return self.config.get("model") or self.name

    async def chat_stream(self, messages: list[dict], on_reasoning=None,
                          tools=None, tool_calls_acc=None, purpose: str = "聊天") -> AsyncIterator[str]:
        """yield 分块文本；流结束发一次 usage 事件（记账唯一出口）。

        Provider 只实现 _chat_stream()；本包装聚合全文并通知监听器。
        未传的可选参数不转发，兼容只收 (messages, on_reasoning) 的实现。
        purpose：用途标注（call_log 与调用快照同源，默认"聊天"；游戏台词等
        流式调用方可显式传入以在面板区分来源）。
        """
        chunks = []
        kwargs = {}
        if on_reasoning is not None:
            kwargs["on_reasoning"] = on_reasoning
        if tools is not None:
            kwargs["tools"] = tools
        if tool_calls_acc is not None:
            kwargs["tool_calls_acc"] = tool_calls_acc
        # P0-1：预算预检必须在 provider 发请求之前（_set_usage 之前）——唯一能事前拦的位置
        reservation = _acquire_budget(self, purpose, messages)
        self._set_usage(None)  # 防跨请求污染：上一次的 usage 残留会把旧数全额再记一遍
        entry = self._open_entry(messages, purpose)
        try:
            try:
                async for c in self._chat_stream(messages, **kwargs):
                    chunks.append(c)
                    yield c
            except GeneratorExit:
                # 调用方弃流（aclose/GC）：不算成功也不算异常，如实标中断
                self._close_entry(entry, "".join(chunks), error=RuntimeError("调用方中断（未消费完整流）"))
                raise
            except Exception as e:  # noqa: BLE001
                self._close_entry(entry, "".join(chunks), error=e)
                raise
            reply = "".join(chunks)
            self._close_entry(entry, reply)
        finally:
            if reservation is not None:
                reservation.release()
        # P1：async 内禁止同步 writer.execute 堵 loop，记账走异步出口
        # （装配层监听者内部 spawn/execute_async 非阻塞落库）
        await _emit_usage_async(self, messages, reply, purpose)

    @abstractmethod
    async def _chat_stream(self, messages: list[dict], on_reasoning=None,
                           tools=None, tool_calls_acc=None) -> AsyncIterator[str]:
        """provider 实现：yield 分块文本（参数子集按需声明）。"""

    async def complete(self, messages: list[dict], purpose: str = "杂务") -> str:
        """非流式完整返回（结构化任务用）。聚合 _chat_stream 并入账。

        purpose：调用用途标注，落 call_log 与调用快照（"记忆精选"/"日记"/
        "游戏决策"等）。
        """
        chunks = []
        # P0-1：预算预检在入口（_set_usage 之前），事前拦截
        reservation = _acquire_budget(self, purpose, messages)
        self._set_usage(None)  # 同 chat_stream：防上次残留污染本次入账
        entry = self._open_entry(messages, purpose)
        try:
            try:
                async for c in self._chat_stream(messages):
                    chunks.append(c)
            except Exception as e:  # noqa: BLE001
                self._close_entry(entry, "".join(chunks), error=e)
                raise
            reply = "".join(chunks)
            self._close_entry(entry, reply)
            self._warn_capped_empty(reply, purpose)
        finally:
            if reservation is not None:
                reservation.release()
        # P1：同 chat_stream，记账走异步出口，不堵 loop
        await _emit_usage_async(self, messages, reply, purpose)
        return reply

    def _warn_capped_empty(self, reply: str, purpose: str) -> None:
        """空输出且 completion 撞满 params.max_tokens → 思考模型把输出预算全部
        花在思考上、正文 0 token 的典型症状（P75：杂务槽出厂 256 曾让事件摘要/
        记忆精选等整条杂务平面静默空转数日）。只喊话不擅自改预算——params 属
        用户/出厂配置，代码不越权扩。"""
        if reply.strip():
            return
        cap = int((self.config.get("params") or {}).get("max_tokens") or 0)
        done = int((self._get_usage() or {}).get("completion") or 0)
        if cap and done >= cap:
            logger.warning(
                "complete()[%s] 空输出且 completion tokens=%d 撞满 max_tokens=%d："
                "思考模型的思考吃光了输出预算，正文一个 token 都没剩——"
                "调大该槽位 params.max_tokens（杂务槽新出厂默认 4096）",
                purpose, done, cap)


class BaseEmbeddingModel(ABC):
    name = "base"

    def __init__(self, config: dict):
        self.config = config or {}

    @property
    def model_name(self) -> str:
        return self.config.get("model") or self.name

    @abstractmethod
    def encode(self, text: str) -> list[float]:
        ...

    def similarity(self, a: str, b: str) -> float:
        """返回 0~1。默认由 encode 向量余弦。"""
        import math
        va = self.encode(a)
        vb = self.encode(b)

        def norm(v):
            return math.sqrt(sum(x * x for x in v)) or 1.0
        def dot(u, v):
            return sum(x * y for x, y in zip(u, v))
        return max(0.0, min(1.0, dot(va, vb) / (norm(va) * norm(vb))))