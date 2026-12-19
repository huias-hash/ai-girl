"""ASR 引擎注册层：注册式扩展（同 models/factory.chat_registry 范式，无 switch-case）。

约束（契约 §4 / 铁律 1）：禁止在 WS 处理器内联 await ASR，识别一律 tasks.spawn 后台；
引擎可被 monkeypatch/注入——路由层每次经 get_engine(config) 取实例，不在模块级
写死 httpx 调用。错误码处置：400/413 不重试；408/429/503/504 按 max_retry 退避
重试；无 key 直接失败 reason='nokey'，不抛异常打断消息落库。
"""
import asyncio
import logging
import os
import re

import httpx

from core.registry import Registry
from models.http_client import get_client, is_local_url
import usage as usage_mod

logger = logging.getLogger(__name__)

ASR_REGISTRY = Registry("asr")

# 可重试的传输/服务端状态码（其余 4xx 不改请求不重试）
_RETRYABLE_STATUS = {408, 429, 503, 504}


class ASRError(Exception):
    """识别失败：reason ∈ timeout/network/format/too_long/server/nokey/unknown。"""

    def __init__(self, reason: str, retryable: bool = False, detail: str = "",
                 realname_required: bool = False):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail  # 2026-12-12：面板/单测要拿人话文案（此前只能 str(e)）
        self.retryable = retryable
        self.realname_required = bool(realname_required)


class BaseASR:
    """ASR 引擎基类。构造入参 asr_cfg：base_url/api_key/timeout_s/max_retry。"""

    def __init__(self, config: dict):
        self.cfg = config or {}
        self.api_key = self.cfg.get("api_key", "") or ""
        self.base_url = (self.cfg.get("base_url") or "").rstrip("/")
        self.timeout_s = float(self.cfg.get("timeout_s", 30) or 30)
        self.max_retry = int(self.cfg.get("max_retry", 2) or 0)

    async def transcribe(self, file_path: str) -> dict:
        """返回 {"text": str, "duration_ms": int}；失败抛 ASRError。"""
        raise NotImplementedError


def _reason_for_status(status: int) -> tuple[str, bool]:
    """HTTP 状态码 → (reason, retryable)。口径见契约 §4 错误码表。"""
    if status == 400:
        return "format", False
    if status == 413:
        return "too_long", False
    if status == 408:
        return "timeout", True
    if status == 504:
        return "timeout", True
    if status in (429, 503):
        return "server", True
    return "server", False


@ASR_REGISTRY.register("deepseek")
class DeepSeekASR(BaseASR):
    """DeepSeek 语音识别：multipart/form-data 字段名 file，POST /v1/tools/asr。

    响应 {request_id, text, duration_ms}；无流式、整段上传整段返回。
    """

    async def transcribe(self, file_path: str) -> dict:
        if not self.api_key:
            raise ASRError("nokey", retryable=False,
                           detail="ASR 未配置 API Key（请到 设置 → 声音 → 语音识别 填自己的 Key）")
        url = f"{self.base_url}/v1/tools/asr"
        filename = os.path.basename(file_path)
        try:
            with open(file_path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise ASRError("unknown", retryable=False, detail=f"读音频失败: {e}")

        headers = {"Authorization": f"Bearer {self.api_key}"}
        client = get_client(local=is_local_url(url), slot="chat")
        last_reason = "unknown"
        last_detail = ""
        attempts = 1 + self.max_retry
        for attempt in range(attempts):
            try:
                resp = await client.post(
                    url, files={"file": (filename, data, "audio/wav")},
                    headers=headers, timeout=self.timeout_s)
            except (httpx.TimeoutException, asyncio.TimeoutError):
                last_reason, last_detail = "timeout", "请求超时"
                retryable = True
            except (httpx.TransportError, ConnectionError, OSError) as e:
                last_reason, last_detail = "network", f"网络错误: {e}"
                retryable = True
            else:
                if resp.status_code < 400:
                    body = resp.json() if resp.content else {}
                    return {"text": str(body.get("text") or "").strip(),
                            "duration_ms": int(body.get("duration_ms") or 0)}
                reason, retryable = _reason_for_status(resp.status_code)
                last_reason, last_detail = reason, f"HTTP {resp.status_code}"
                detail_body = (await resp.aread()).decode("utf-8", "replace")
                if detail_body:
                    last_detail = f"{last_detail}: {detail_body[:300]}"

            if not retryable or attempt >= attempts - 1:
                raise ASRError(last_reason, retryable=False, detail=last_detail)
            delay = 0.5 * (attempt + 1)
            logger.warning("ASR 第 %d/%d 次失败（%s），%.1fs 后重试",
                           attempt + 1, attempts, last_reason, delay)
            await asyncio.sleep(delay)

        raise ASRError(last_reason, retryable=False, detail=last_detail)


@ASR_REGISTRY.register("siliconflow")
class SiliconFlowASR(BaseASR):
    """硅基流动语音识别：multipart/form-data，POST /v1/audio/transcriptions。

    OpenAI 兼容口径。免费优先、付费兜底（契约 §5c）：``voice.asr.model_chain`` 左→右
    降级；显式 ``voice.asr.model`` 只认那一个。模型不存在 / 无权限 / 403 / 5xx /
    空文本（非静音）都换下一个，四个都不行才报错，错误文案带每级失败原因。
    复用 models.embedding 槽的硅基流动密钥（见 resolve_api_key 的投递顺序）。
    """

    DEFAULT_MODEL = "TeleAI/TeleSpeechASR"
    _REAL_NAME_RE = re.compile(r"real name|实名|certification", re.I)
    DS_ENDPOINT = "https://api.deepseek.com/v1/tools/asr"

    def __init__(self, config: dict):
        super().__init__(config)
        self.model_chain = [str(m) for m in (self.cfg.get("model_chain") or []) if str(m).strip()]
        explicit = str(self.cfg.get("model") or "").strip()
        self.model = explicit or (self.model_chain[0] if self.model_chain else self.DEFAULT_MODEL)
        self.paid_models = self.cfg.get("paid_models") or {}
        # DeepSeek ASR 兜底（第 5 级，契约 §5c 末条）：独立端点/密钥，复用硅基链上其余级
        self.ds_key = str(self.cfg.get("ds_api_key") or "").strip()

    def _candidates(self) -> list[str]:
        explicit = str(self.cfg.get("model") or "").strip()
        if explicit:
            return [explicit]
        return self.model_chain or [self.DEFAULT_MODEL]

    def _status_detail(self, model: str, status: int, body: str) -> tuple[str, bool]:
        """返回 (失败文案, 是否 403 未实名)。实名文案固定，不许只报鉴权失败。"""
        realname = bool(status == 403 and self._REAL_NAME_RE.search(body or ""))
        if realname:
            return f"{model}: 去硅基流动完成实名认证后才能使用该免费模型", True
        return f"{model}: HTTP {status} {(body or '')[:120]}", False

    async def transcribe(self, file_path: str) -> dict:
        if not self.api_key and not self.ds_key:
            # nokey 必须是人话（批C 2026-12-12）：关掉「复用 Embedding 密钥」后不能只说
            # 「未配置」，要直接告诉用户去哪填
            reuse = self.cfg.get("reuse_embedding_key", True) is not False
            detail = "ASR 未配置 API Key" if reuse else (
                "ASR 未配置 API Key（「复用 Embedding 的硅基密钥」已关闭，"
                "请到 设置 → 声音 → 语音识别 填自己的 Key）")
            raise ASRError("nokey", retryable=False, detail=detail)
        url = f"{self.base_url}/audio/transcriptions"
        filename = os.path.basename(file_path)
        try:
            with open(file_path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise ASRError("unknown", retryable=False, detail=f"读音频失败: {e}")

        client = get_client(local=is_local_url(url), slot="chat")
        reasons: list[str] = []
        realname_required = False

        for model in self._candidates():
            billed = model in self.paid_models
            is_ds = model == "deepseek_asr"
            if is_ds:
                if not self.ds_key:
                    reasons.append(f"{model}: 未配置 DeepSeek 密钥")
                    usage_mod.record_asr(model, 0.0, billed, 0.0, False)
                    continue
                req_url, req_key, body_fields = self.DS_ENDPOINT, self.ds_key, {}
            else:
                if not self.api_key:
                    reasons.append(f"{model}: 未配置硅基流动密钥")
                    usage_mod.record_asr(model, 0.0, billed, 0.0, False)
                    continue
                req_url, req_key, body_fields = url, self.api_key, {"model": model}
            headers = {"Authorization": f"Bearer {req_key}"}
            try:
                resp = await client.post(
                    req_url, files={"file": (filename, data, "audio/wav")},
                    data=body_fields, headers=headers, timeout=self.timeout_s)
            except (httpx.TimeoutException, asyncio.TimeoutError):
                reasons.append(f"{model}: 请求超时")
                usage_mod.record_asr(model, 0.0, billed, 0.0, False)
                continue
            except (httpx.TransportError, ConnectionError, OSError) as e:
                reasons.append(f"{model}: 网络错误 {e}")
                usage_mod.record_asr(model, 0.0, billed, 0.0, False)
                continue

            if resp.status_code < 400:
                body = resp.json() if resp.content else {}
                dur_ms = 0
                if body.get("duration_ms") is not None:
                    dur_ms = int(body.get("duration_ms") or 0)
                elif body.get("duration") is not None:
                    dur_ms = int(float(body.get("duration") or 0) * 1000)
                text = str(body.get("text") or "").strip()
                if text:
                    seconds = dur_ms / 1000.0
                    est_cost = round(seconds * float(self.paid_models.get(model, 0) or 0), 6)
                    usage_mod.record_asr(model, seconds, billed, est_cost, True)
                    return {"text": text, "duration_ms": dur_ms, "model": model,
                            "seconds": seconds, "tier": "paid" if billed else "free",
                            "realname_required": False}
                reasons.append(f"{model}: 空文本")
                usage_mod.record_asr(model, 0.0, billed, 0.0, False)
                continue

            detail_body = (await resp.aread()).decode("utf-8", "replace")
            detail, is_realname = self._status_detail(model, resp.status_code, detail_body)
            reasons.append(detail)
            realname_required = realname_required or is_realname
            usage_mod.record_asr(model, 0.0, billed, 0.0, False)

        raise ASRError("all_models_failed", retryable=False,
                       detail=" → ".join(reasons) or "全部模型识别失败",
                       realname_required=realname_required)


_EMBEDDING_KEY = "models.embedding.api_key"
_EMBEDDING_URL = "models.embedding.url"
_EMBEDDING_URL_ALT = "models.embedding.base_url"


def _reuse_embedding_key_enabled(config) -> bool:
    """是否允许借用 Embedding 槽的硅基密钥（`voice.asr.reuse_embedding_key`）。

    默认 True（老配置不炸，保持"装了就能用"），但界面上必须是明示的复选框；
    关掉后 ASR 只用自己填的 key / 环境变量，没有就明确 `nokey`。
    """
    val = config.get("voice.asr.reuse_embedding_key", True)
    return val is not False


def _siliconflow_key(config) -> str:
    """硅基流动密钥：先看 voice.asr 自己配的，**开关允许时**再借 embedding 槽。"""
    key = str(config.get("voice.asr.api_key", "") or "").strip()
    if key:
        return key
    if not _reuse_embedding_key_enabled(config):
        return ""
    base = str(config.get(_EMBEDDING_URL, "") or config.get(_EMBEDDING_URL_ALT, "") or "").lower()
    provider = str(config.get("models.embedding.provider", "") or "").lower()
    if "siliconflow" in base or "siliconflow" in provider:
        return str(config.get(_EMBEDDING_KEY, "") or "").strip()
    return ""


def key_source(config, engine_name: str | None = None) -> str:
    """当前 ASR 密钥来源（供「设置 → 声音 → 语音识别」直接显示，不泄明文）：

    ``own``              —— 自己填的 `voice.asr.api_key`
    ``reuse_embedding``  —— 复用 Embedding 槽的硅基密钥（只在 `reuse_embedding_key` 打开时）
    ``reuse_chat``       —— deepseek 引擎复用 chat 槽的 DeepSeek key（同厂商，历史口径）
    ``env``              —— 环境变量（SILICONFLOW_API_KEY / DEEPSEEK_API_KEY / 自定义）
    ``nokey``            —— 都没有：识别会以 `nokey` 快速失败，界面要引导去填

    契约口径是四态（own / reuse_embedding / env / nokey）；`reuse_chat` 是另一种
    **隐式借用**，同样不许藏着——界面按"复用对话模型的 Key"明示。
    """
    engine = engine_name or resolve_engine(config)
    if str(config.get("voice.asr.api_key", "") or "").strip():
        return "own"
    if engine == "siliconflow":
        if _reuse_embedding_key_enabled(config):
            base = str(config.get(_EMBEDDING_URL, "") or config.get(_EMBEDDING_URL_ALT, "") or "").lower()
            provider = str(config.get("models.embedding.provider", "") or "").lower()
            if ("siliconflow" in base or "siliconflow" in provider) \
                    and str(config.get(_EMBEDDING_KEY, "") or "").strip():
                return "reuse_embedding"
        for env_name in ("SILICONFLOW_API_KEY", "DEEPSEEK_API_KEY"):
            if (os.environ.get(env_name) or "").strip():
                return "env"
        return "nokey"
    env_name = str(config.get("voice.asr.api_key_env", "DEEPSEEK_API_KEY")
                   or "DEEPSEEK_API_KEY")
    if (os.environ.get(env_name) or "").strip():
        return "env"
    provider = str(config.get("models.chat.provider", "deepseek") or "deepseek")
    if provider == "deepseek" and str(config.get("models.chat.api_key", "") or "").strip():
        return "reuse_chat"
    return "nokey"


def resolve_api_key(config, engine_name: str = "deepseek") -> str:
    """API Key 解析（契约 §2 四级顺序 + siliconflow 引擎附加口径）：
    deepseek：1. voice.asr.api_key；2. 环境变量（voice.asr.api_key_env，缺省 DEEPSEEK_API_KEY）；
              3. chat provider 为 deepseek 时复用 models.chat.api_key；4. 空串。
    siliconflow：1. voice.asr.api_key；2. 环境变量；3. embedding 槽为硅基流动时复用其 key；4. 空串。
    """
    if engine_name == "siliconflow":
        key = _siliconflow_key(config)
        if key:
            return key
        for env_name in ("SILICONFLOW_API_KEY", "DEEPSEEK_API_KEY"):
            key = (os.environ.get(env_name) or "").strip()
            if key:
                return key
        return ""

    key = str(config.get("voice.asr.api_key", "") or "").strip()
    if key:
        return key
    env_name = str(config.get("voice.asr.api_key_env", "DEEPSEEK_API_KEY")
                   or "DEEPSEEK_API_KEY")
    key = (os.environ.get(env_name) or "").strip()
    if key:
        return key
    provider = str(config.get("models.chat.provider", "deepseek") or "deepseek")
    if provider == "deepseek":
        key = str(config.get("models.chat.api_key", "") or "").strip()
        if key:
            return key
    return ""


def resolve_engine(config) -> str:
    """引擎选路：voice.engine 显式指定优先（但必须真有 key 才认），否则按密钥可得性选。

    - voice.engine 指定且该引擎有可用 key → 用它；
    - 否则按 deepseek → siliconflow 顺序挑第一个有 key 的；
    - 都没有 → 回到 voice.engine（缺省 deepseek），transcribe 时以 'nokey' 快速失败。
    这样机内只配了硅基流动密钥（embedding 槽）时，ASR 自动走 siliconflow，无需用户另配。
    """
    name = str(config.get("voice.engine", "") or "").strip()
    preferred = name or "deepseek"
    if name and name != "auto" and resolve_api_key(config, name):
        return name
    for cand in ("deepseek", "siliconflow"):
        if resolve_api_key(config, cand):
            return cand
    return preferred


def get_engine(config) -> BaseASR:
    """按 resolve_engine 取注册引擎实例；asr_cfg 内联解析后的明文 key。"""
    engine_name = resolve_engine(config)
    asr_cfg = dict(config.get("voice.asr", {}) or {})
    asr_cfg["api_key"] = resolve_api_key(config, engine_name)
    if engine_name == "siliconflow":
        # base_url 口径（2026-12-12 批C）：**用户填了就照用**，不再无声覆盖；
        # 只有"没填"或"还是 DeepSeek 默认值"（切引擎时留下的旧值）才换成硅基基址
        base = str(asr_cfg.get("base_url", "") or "").strip()
        if not base or "deepseek.com" in base.lower():
            emb = str(config.get(_EMBEDDING_URL, "") or config.get(_EMBEDDING_URL_ALT, "") or "")
            asr_cfg["base_url"] = emb.rstrip("/") if "siliconflow" in emb.lower() \
                else "https://api.siliconflow.cn/v1"
        model = asr_cfg.get("model") or config.get("voice.asr.model") or ""
        if model:
            asr_cfg["model"] = str(model)
        # 免费优先、付费兜底候选链 + 付费单价（契约 §5c）
        asr_cfg["model_chain"] = config.get("voice.asr.model_chain") or []
        asr_cfg["paid_models"] = config.get("voice.asr.paid_models") or {}
        # DeepSeek ASR 第 5 级兜底：独立密钥（复用 deepseek 槽解析）
        asr_cfg["ds_api_key"] = resolve_api_key(config, "deepseek")
    return ASR_REGISTRY.create(engine_name, asr_cfg)
