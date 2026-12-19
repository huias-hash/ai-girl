"""TTS 总管：剥文本 / 引擎选择 / 缓存 / 并发 / 落盘 / 每日清理（契约 §1.3 / §6）。

聊天主链只经 `tasks.spawn` 调本模块（铁律 1）；任何失败只回 skip 结果，绝不抛出
打断聊天（铁律 2）。阈值全进 config（铁律 3）；音频落 data/tts/（铁律 5）；
URL 由 BASE_URL 拼绝对地址（铁律 6）；云/本地调用前过预算闸，超限 skip 不抛
（铁律 7）；清理一律移 _trash/ 软删除（铁律 8）。messages 的 SQL 仍只在 store.py。
"""
import asyncio
import hashlib
import logging
import os
import shutil
import time
from collections import deque

from audio import wav_info
from models.base import BudgetExceeded
from tts.engines.base import TTS_ENGINES, TTSEngineError
from tts.textclean import plain_text_for_tts
import usage as usage_mod

logger = logging.getLogger(__name__)

# 并发闸按引擎分开：local（IndexTTS 单卡推理，8GB 显存已占约 3.2GB）只允许 1 在途，
# 避免双推理 OOM；fallback（Piper 低延迟 CPU）保留 2。
_SEM_LIMITS = {"local": 1, "fallback": 2}

# 她侧语音消息提示（仅 voice_message_enabled 为真时拼进「3 表情清单」同一部件，不新增段）
VOICE_HINT = (
    "【语音消息】你偶尔可以发一条语音消息代替打字：直接调 send_voice_message 工具"
    "（拿不准音色/情绪就先调 voice_options）；也可以在回复最前或最后单独写 [语音] 标记，"
    "这句话就会被做成一条语音发出去（文字仍会作为转写保留给对方看）。"
    "都不用就是普通文字回复。语气短、口语、亲昵时发语音最合适；"
    "数字、英文、代码、链接、列表和长段落念起来别扭，打字更好。"
)


class TTSManager:
    """装配由 composition 完成：TTSManager(writer, reader, tts_dir, config, budget_guard)。

    `audio`（AudioLibrary）与 `store`（Store）、`base_url` 由 composition 属性注入
    （照 aftercare.emotion / diary_manager.emotion 先例），构造签名保持契约逐字。
    """

    def __init__(self, writer, reader, tts_dir, config, budget_guard=None):
        self.writer = writer
        self.reader = reader
        self.dir = tts_dir
        self._cfg = config
        self._budget = budget_guard
        self.audio = None
        self.store = None
        self.base_url = ""
        # W-F 本地引擎按需启停监督者（composition 属性注入，不改构造签名）；
        # 未注入时退化为既有直连口径（单测直构 manager 走这条）。
        self.local_engine = None
        os.makedirs(self.dir, exist_ok=True)
        os.makedirs(os.path.join(self.dir, "_trash"), exist_ok=True)
        self._sems: dict[str, asyncio.Semaphore] = {}
        # 她侧语音消息在途并发计数（W-G §2.2）：read/preview 不计入
        self._vm_inflight = 0
        # 她侧语音发起时间戳（进程内 deque；重启清零可接受）
        self._voice_stamps: deque[float] = deque()

    # ------------------------------------------------------------------
    # 配置读取
    # ------------------------------------------------------------------
    def _get(self, key, default=None):
        if self._cfg is None:
            return default
        return self._cfg.get(f"tts.{key}", default)

    def _max_inflight(self) -> int:
        """她侧语音消息在途并发上限（钳制 1~4，默认 2）。"""
        cfg = self._cfg.get("tts.voice_message", {}) if self._cfg else {}
        try:
            val = int(cfg.get("max_inflight", 2))
        except (TypeError, ValueError):
            val = 2
        return min(4, max(1, val))

    def _gate_open(self, mode: str) -> bool:
        """双闸拆分：mode ∈ read | voice | preview。

        - read  朗读出口：只看 enabled（朗读总闸，默认关）；
        - voice 她侧语音消息：只看 voice_message_enabled（默认开）；
        - preview 试音是用户显式点按钮，两闸任一开就算可用。
        其余闸（空文本/超长/预算/引擎选择/缓存/并发/频率）共享不变。
        """
        if mode == "voice":
            return bool(self._get("voice_message_enabled", True))
        if mode == "read":
            return bool(self._get("enabled", False))
        return bool(self._get("enabled", False)) \
            or bool(self._get("voice_message_enabled", True))

    def _build_engine(self, key: str):
        timeout_s = float(self._get("timeout_s", 60.0) or 60.0)
        if key not in ("local", "fallback"):
            return None
        # 两个 OpenAI 兼容引擎共用 tts.local 段；fallback 取 fallback_* 字段
        cfg = dict(self._cfg.get("tts.local", {}) or {})
        cfg["speed_factor"] = float(self._get("speed_factor", 1.0) or 1.0)
        return TTS_ENGINES.create(key, cfg, timeout_s)

    # ---- 在线级（契约 §5d：三供应商链 deepseek → siliconflow → volcengine）----
    def _online_conf(self) -> dict:
        return dict(self._cfg.get("tts.online", {}) or {})

    def _online_providers(self) -> dict:
        return self._online_conf().get("providers") or {}

    def _online_chain(self) -> list:
        return list(self._online_conf().get("chain") or [])

    def _provider_conf(self, vendor: str) -> dict:
        return dict(self._online_providers().get(vendor) or {})

    def _online_configured(self) -> bool:
        oc = self._online_conf()
        if not oc.get("enabled", True):
            return False
        for vendor in self._online_chain():
            conf = self._provider_conf(vendor)
            if not conf.get("enabled", True):
                continue
            engine = self._build_online_engine(vendor)
            if engine.describe().get("available"):
                return True
        return False

    def _build_online_engine(self, vendor: str):
        from key_slot import DEEPSEEK_HOSTS, SILICONFLOW_HOSTS, resolve_key
        conf = self._provider_conf(vendor)
        if vendor == "deepseek":
            key, _ = resolve_key(self._cfg, conf, slot_hosts=DEEPSEEK_HOSTS,
                                 env_name="DEEPSEEK_API_KEY")
        elif vendor == "siliconflow":
            key, _ = resolve_key(self._cfg, conf, slot_hosts=SILICONFLOW_HOSTS,
                                 env_name="SILICONFLOW_API_KEY", slot_names=("embedding",))
        else:
            key = str(conf.get("api_key") or "")
        conf["api_key"] = key
        timeout_s = float(conf.get("timeout_s") or self._get("timeout_s", 30.0) or 30.0)
        eng = TTS_ENGINES.create(vendor, conf, timeout_s)
        # 在线类只声明 vendor、未覆写基类 name；回填注册键，供结果引擎标签/计费分支识别。
        eng.name = vendor
        # 落盘扩展名随响应格式：否则 mp3 字节被存成 .wav，静态挂载 MIME 也错成 audio/x-wav。
        eng.response_format = str(conf.get("response_format") or conf.get("format") or "mp3").lower()
        return eng

    def _preference(self) -> str:
        """四档决策口径（契约 §5）：``tts.mode`` 优先；留空回落 legacy ``tts.engine``。

        legacy ``local``/``fallback`` 视为固定单引擎（不跨引擎回落）；``auto`` 走新回落表。
        """
        mode = str(self._get("mode", "") or "").strip().lower()
        if mode in ("auto", "local", "online", "system", "off"):
            return mode
        legacy = str(self._get("engine", "auto") or "auto").strip().lower()
        return {"fallback": "fallback"}.get(legacy, legacy)

    # 档位回落表：auto 在线优先；local 本机优先；online 仅在线；system 仅系统接管
    _TIER_ORDER = {
        "auto": ["online", "local", "system"],
        "local": ["local", "online", "system"],
        "online": ["online", "system"],
        "system": ["system"],
    }

    def _voice_id(self, engine_name: str) -> str:
        if engine_name == "fallback":
            return self._cfg.get("tts.local.fallback_voice", "") or ""
        return self._cfg.get("tts.local.voice", "") or ""

    def _get_semaphore(self, engine_name: str) -> asyncio.Semaphore:
        # 懒创建：第一次用时按当前 running loop 建，不在 import 期建（契约 §1.3）；
        # 按引擎分闸，同 loop 内复用
        sem = self._sems.get(engine_name)
        if sem is None:
            sem = asyncio.Semaphore(_SEM_LIMITS.get(engine_name, 2))
            self._sems[engine_name] = sem
        return sem

    @staticmethod
    def _cache_key(cleaned: str, engine: str, voice_id: str, speed_factor: float,
                   emo_vector: list | None = None) -> str:
        emo = ",".join(str(x) for x in (emo_vector or []))
        raw = f"{cleaned}|{engine}|{voice_id}|{speed_factor}|{emo}".encode("utf-8")
        return hashlib.sha1(raw).hexdigest()[:16]

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    async def synthesize_for_message(self, message_id: int, text: str) -> dict:
        """聊天回合朗读：成功回填消息行 audio_id；失败/跳过回 ok:False 结果。"""
        return await self._run(message_id, text, preview=False, mode="read")

    async def preview(self, text: str, engine: str | None = None) -> dict:
        """试音合成：不落 messages，audio_id 恒 None。

        engine 传入 = 强制只用该引擎（不回落、不自动降级）；None = 走正常 auto 选择。
        """
        return await self._run(None, text, preview=True, force_engine=engine,
                               mode="preview")

    async def synthesize_voice_message(self, message_id: int,
                                       spec: dict | None = None) -> dict:
        """她侧语音消息：**保留原文 + 追加一条独立语音消息**（2026-12-12 批D 改口径）。

        旧口径（2026-12-07~12-11）是把同一条 assistant 文字消息就地翻成 content_type='voice'，
        前端再把文字气泡整个替换成语音气泡 → 用户看到的文字和表情包凭空消失、转写里还带
        `[[stk:...]]`。新口径（用户 2026-12-12 定案）：

        - 源消息是普通文字：合成成功后 **新增** 一条 assistant 行（content=清洗后的干净文本、
          content_type='voice'、audio_id、voice_of_message_id=源 id），**不动源消息**；
        - 源消息本身已是 voice 行（在语音气泡上重试/补生成）：只更新该行的 audio_id，
          不再追加第二条；
        - 失败：什么都不写，源文字保持原样（由前端在源气泡上挂「语音生成失败 · 重试」）。

        老的就地翻转语音行（voice_of_message_id IS NULL 的 voice 行）照旧原样保留，
        不迁移、不改写。文本默认取消息行 content；spec.text 显式给定时用它。
        spec（W-C）：voice / emotion_vector / intensity / speed 按每条语音透传引擎，
        并纳入缓存键（不同情绪/音色/语速不命中同一份音频）。
        """
        if self.store is None:
            return {"ok": False, "reason": "error"}
        try:
            msg = self.store.get_message(message_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("语音消息取行失败 msg=%s: %s", message_id, e)
            return {"ok": False, "reason": "error"}
        if not msg or msg.get("role") != "assistant":
            return {"ok": False, "reason": "error"}
        text = (spec.get("text") if spec else None) or msg.get("content") or ""
        is_voice_source = (msg.get("content_type") or "text") == "voice"
        result = await self._run(message_id, text, preview=False, mode="voice", spec=spec)
        if not result.get("ok"):
            out = dict(result)
            out["source_message_id"] = message_id
            return out

        cleaned = plain_text_for_tts(text or "")
        audio_id = result.get("audio_id")
        if audio_id is None:
            return {"ok": False, "reason": "error", "source_message_id": message_id}
        try:
            if is_voice_source:
                # 语音气泡上重试：只换音频，不新增第二行
                await self.store.update_message_voice_async(message_id, audio_id)
                voice_id = message_id
            else:
                # 文字气泡 → 追加独立语音行；正文用清洗后的干净文本（不含 [[stk:]]/[表情:]）
                voice_id = await self.store.insert_message_async(
                    "assistant", cleaned, content_type="voice", audio_id=audio_id,
                    voice_of_message_id=message_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("语音消息落库失败 msg=%s: %s", message_id, e)
            return {"ok": False, "reason": "error", "source_message_id": message_id}

        out = dict(result)
        out.update({"text": cleaned, "voice_message_id": voice_id,
                    "source_message_id": message_id})
        return out

    async def status(self) -> dict:
        """tts_status 推送快照（契约补丁 3）。

        has_local/has_fallback = 端点与音色都非空（配置齐全），**不做端口探测**——
        健康探测留在 synthesize 时带 30s TTL 模块级缓存。明细字段直接下发面板，前端
        不从 get_settings 读；engine_effective 同样不探测端口，只按配置推导。
        """
        enabled = bool(self._get("enabled", False))
        voice_enabled = bool(self._get("voice_message_enabled", True))
        preference = self._preference()
        l_cfg = self._cfg.get("tts.local", {}) or {}
        oc = self._online_conf()
        has_local = bool((l_cfg.get("base_url") or "").strip())
        has_fallback = bool((l_cfg.get("fallback_base_url") or "").strip())
        has_online = self._online_configured()
        # 引擎可用性只取决于「偏好 + 配置齐全 + 是否有任一出口开」，不再只绑朗读闸：
        # 默认配置（朗读关、语音开、端点齐全）下也要选出生效引擎，否则前端会误判掐死语音消息。
        any_gate = enabled or voice_enabled
        if not any_gate or preference == "off":
            effective = "none"
        elif preference == "system":
            effective = "system"
        elif preference == "local":
            effective = "local" if has_local else (
                "fallback" if has_fallback else ("online" if has_online else "none"))
        elif preference == "online":
            effective = "online" if has_online else "none"
        else:  # auto：在线优先
            effective = "online" if has_online else (
                "local" if has_local else ("fallback" if has_fallback else "none"))
        local_status = {
            "base_url": l_cfg.get("base_url") or "",
            "fallback_base_url": l_cfg.get("fallback_base_url") or "",
            "voice": l_cfg.get("voice") or "",
            "fallback_voice": l_cfg.get("fallback_voice") or "",
            "response_format": l_cfg.get("response_format") or "wav",
            "emo_vector": l_cfg.get("emo_vector") or [],
        }
        if self.local_engine is not None:
            local_status.update(self.local_engine.snapshot())
        sf = self._provider_conf("siliconflow")
        online_status = {
            "enabled": bool(oc.get("enabled", True)),
            "chain": self._online_chain(),
            "model": sf.get("model") or "",
            "voice": sf.get("voice") or "",
            "response_format": sf.get("response_format") or "mp3",
            "providers": {
                vendor: self._build_online_engine(vendor).describe()
                for vendor in self._online_chain()
            },
        }
        return {
            "enabled": enabled,
            "voice_message_enabled": voice_enabled,
            "auto_play": bool(self._get("auto_play", False)),
            "engine": preference,
            "mode": preference,
            "engine_effective": effective,
            "has_local": has_local,
            "has_fallback": has_fallback,
            "has_online": has_online,
            "volume": float(self._get("volume", 0.8) or 0.8),
            "speed_factor": float(self._get("speed_factor", 1.0) or 1.0),
            "speed_supported": effective != "none",
            "preview_text": self._get("preview_text", "") or "",
            "local": local_status,
            "online": online_status,
        }

    def allow_her_voice(self) -> bool:
        """她自己想发语音时的本地闸：滑动 3600s 窗口内上限 + 距上次成功发起的最小间隔。

        返回 False 只代表"这次不发语音"，绝不报错、绝不抛；时间戳在判定放行时记录，
        防连续两个回合都过闸。记录在进程内 deque，重启清零（可接受）。
        """
        if not self._get("voice_message_enabled", True):
            return False
        cfg = self._cfg.get("tts.her_voice", {}) or {}
        max_per_hour = int(cfg.get("max_per_hour", 4) or 4)
        min_gap_s = float(cfg.get("min_gap_s", 120) or 120)
        now = time.monotonic()
        while self._voice_stamps and now - self._voice_stamps[0] > 3600:
            self._voice_stamps.popleft()
        if self._voice_stamps and now - self._voice_stamps[-1] < min_gap_s:
            return False
        if len(self._voice_stamps) >= max_per_hour:
            return False
        self._voice_stamps.append(now)
        return True

    def cleanup_daily(self) -> None:
        """挂 proactive.bind_daily：超龄 + 超容量缓存文件移 _trash/（铁律 8，不 os.remove）。"""
        try:
            keep_days = int(self._get("cache_keep_days", 7) or 0)
            max_files = int(self._get("cache_max_files", 200) or 0)
            trash_dir = os.path.join(self.dir, "_trash")
            os.makedirs(trash_dir, exist_ok=True)
            files = [
                os.path.join(self.dir, name)
                for name in os.listdir(self.dir)
                if os.path.isfile(os.path.join(self.dir, name))
                and name.lower().endswith(".wav")
            ]
            if keep_days > 0:
                import time as _time
                cutoff = _time.time() - keep_days * 86400
                for path in list(files):
                    try:
                        if os.path.getmtime(path) < cutoff:
                            self._move_to_trash(path, trash_dir)
                            files.remove(path)
                    except OSError:
                        pass
            if max_files > 0 and len(files) > max_files:
                files.sort(key=os.path.getmtime)
                for path in files[:len(files) - max_files]:
                    self._move_to_trash(path, trash_dir)
        except Exception as e:  # noqa: BLE001
            logger.warning("TTS 缓存清理失败: %s", e)

    async def close(self) -> None:
        """释放资源（引擎各自建短时 client，无长连接需释放；预留扩展点）。"""

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    async def _run(self, message_id, text: str, preview: bool,
                   force_engine: str | None = None, mode: str = "read",
                   spec: dict | None = None) -> dict:
        voice_mode = mode == "voice"
        if not self._gate_open(mode):
            return {"ok": False, "reason": "disabled"}
        cleaned = plain_text_for_tts(text or "")
        if not cleaned:
            return {"ok": False, "reason": "empty"}
        max_chars = int(self._get("max_chars", 240) or 240)
        if len(cleaned) > max_chars:
            # 超限不拼接、不发起合成（分段由 IndexTTS 内部完成，应用层不再切段）
            return {"ok": False, "reason": "too_long"}

        # W-G §2.2 并发闸：voice 模式在途达上限 → 退化文字 engine_busy，引擎零调用；
        # read/preview 不计入、不受限。计数在 finally 释放（异常也减）。
        if voice_mode and self._vm_inflight >= self._max_inflight():
            logger.info("语音消息在途 %s/%s 已满，msg=%s 退化文字 engine_busy",
                        self._vm_inflight, self._max_inflight(), message_id)
            return {"ok": False, "reason": "engine_busy"}
        if voice_mode:
            self._vm_inflight += 1
            logger.info("语音消息开始合成 msg=%s（在途 %s/%s）",
                        message_id, self._vm_inflight, self._max_inflight())
        try:
            reservation = None
            if self._budget is not None:
                try:
                    reservation = self._budget.check("语音合成")
                except BudgetExceeded:
                    return {"ok": False, "reason": "budget"}
            try:
                return await self._select_and_synthesize(
                    cleaned, message_id, preview, force_engine, voice_mode,
                    spec=spec)
            finally:
                if reservation is not None:
                    reservation.release()
        finally:
            if voice_mode:
                self._vm_inflight -= 1

    async def _select_and_synthesize(self, cleaned: str, message_id, preview: bool,
                                     force_engine: str | None = None,
                                     voice_mode: bool = False,
                                     spec: dict | None = None) -> dict:
        preference = self._preference()

        if force_engine:
            # 试音指定引擎：强制只用该引擎，不回落、不自动降级（补丁 2）
            return await self._try_fixed_local(
                force_engine, cleaned, message_id, preview, voice_mode, spec)
        if preference == "off":
            return {"ok": False, "reason": "disabled"}
        if preference in ("local", "fallback"):
            # legacy 固定单引擎：不跨引擎回落（旧口径回归）
            return await self._try_fixed_local(
                preference, cleaned, message_id, preview, voice_mode, spec)

        reasons: list[str] = []
        online_configured = self._online_configured()

        async def run_local_family() -> dict | None:
            nonlocal reasons
            candidates = ["local", "fallback"]
            # W-F：候选含本地引擎时先经监督者按需启停；webui_busy 绝不回落 Piper。
            if self.local_engine is not None and "local" in candidates:
                ready = await self.local_engine.ensure_ready()
                if not ready.get("ok"):
                    reason = ready.get("reason") or "engine_unavailable"
                    if reason == "webui_busy":
                        return {"ok": False, "reason": "webui_busy"}
                    reasons.append(reason)
                    candidates = [c for c in candidates if c != "local"]
                else:
                    self.local_engine.note_activity()
            for engine_key in candidates:
                engine = self._build_engine(engine_key)
                if engine is None:
                    continue
                try:
                    healthy = await engine.health()
                except Exception:  # noqa: BLE001
                    healthy = False
                if not healthy:
                    reasons.append(self._health_failure_reason(engine_key))
                    continue
                result = await self._try_engine(engine, cleaned, message_id, preview,
                                                 voice_mode, spec=spec)
                if result.get("ok"):
                    result["engine_tier"] = "local"
                    result["fallback_reason"] = "; ".join(reasons)
                    return result
                reasons.append(result.get("reason") or "engine_unavailable")
            return None

        async def run_online() -> dict | None:
            nonlocal reasons
            if not online_configured:
                return None
            for vendor in self._online_chain():
                vconf = self._provider_conf(vendor)
                if not vconf.get("enabled", True):
                    reasons.append(f"{vendor} 已关闭")
                    continue
                try:
                    engine = self._build_online_engine(vendor)
                    desc = engine.describe()
                    if not desc.get("available"):
                        reasons.append(f"{vendor}: {desc.get('reason') or '未配置'}")
                        continue
                    healthy = await engine.health()
                except Exception as e:  # noqa: BLE001
                    reasons.append(f"{vendor} 装配失败: {e}")
                    continue
                if not healthy:
                    reasons.append(f"{vendor} 健康探测失败")
                    continue
                result = await self._try_engine(engine, cleaned, message_id, preview,
                                                 voice_mode, spec=spec)
                if result.get("ok"):
                    result["engine_tier"] = "online"
                    result["vendor"] = vendor
                    result["fallback_reason"] = "; ".join(reasons)
                    return result
                reasons.append(result.get("reason") or f"{vendor} 合成失败")
            return None

        tiers = self._TIER_ORDER.get(preference, ["online", "local", "system"])
        online_used = False
        for tier in tiers:
            if tier == "online":
                online_used = online_configured
                res = await run_online()
                if res:
                    return res
            elif tier == "local":
                res = await run_local_family()
                if res:
                    return res
            elif tier == "system":
                # 仅在线级被真正配置并尝试过、或显式 system 档时交前端接管；
                # 旧桌面口径（在线未配置）保持失败 skip，原因落 reasons。
                if preference == "system" or online_used:
                    return self._system_result(cleaned, reasons)
                break

        if preference in ("local", "online"):
            return {"ok": False, "reason": "engine_unavailable",
                    "fallback_reason": "; ".join(reasons)}
        return {"ok": False, "reason": reasons[0] if reasons else "engine_unavailable",
                "fallback_reason": "; ".join(reasons)}

    async def _try_fixed_local(self, engine_key: str, cleaned: str, message_id,
                               preview: bool, voice_mode: bool, spec: dict | None) -> dict:
        """固定/指定本地引擎：不回落；失败按契约回 engine_unavailable。"""
        if self.local_engine is not None and engine_key == "local":
            ready = await self.local_engine.ensure_ready()
            if not ready.get("ok"):
                reason = ready.get("reason") or "engine_unavailable"
                if reason == "webui_busy":
                    return {"ok": False, "reason": "webui_busy"}
                return {"ok": False, "reason": reason}
            self.local_engine.note_activity()
        engine = self._build_engine(engine_key)
        if engine is None:
            return {"ok": False, "reason": "engine_unavailable"}
        try:
            healthy = await engine.health()
        except Exception:  # noqa: BLE001
            healthy = False
        if not healthy:
            return {"ok": False, "reason": self._health_failure_reason(engine_key)}
        result = await self._try_engine(engine, cleaned, message_id, preview,
                                         voice_mode, spec=spec)
        if result.get("ok"):
            result["engine_tier"] = "local"
            result["fallback_reason"] = ""
        return result

    def _system_result(self, cleaned: str, reasons: list[str]) -> dict:
        """系统级接管（契约 §5）：后端不算失败，engine_tier=system 交前端 speechSynthesis。"""
        chars = len(cleaned or "")
        return {
            "ok": True,
            "engine_tier": "system",
            "engine": "system",
            "fallback_reason": "; ".join(reasons) or "前两级不可用，交由系统语音接管",
            "url": None,
            "abs_url": None,
            "text_hash": "",
            "duration_ms": 0,
            "audio_id": None,
            "cached": False,
            "est_cost_chars": chars,
            "est_cost": 0.0,
        }

    def _health_failure_reason(self, engine_key: str) -> str:
        """健康探测失败的细分原因：配置不全=not_configured；配置齐全但连不上=挂了。

        local（首选主引擎）连不上 → engine_unavailable；fallback 连不上 → unavailable。
        """
        l = self._cfg.get("tts.local", {}) or {}
        if engine_key == "fallback":
            if not (l.get("fallback_base_url") or "").strip() \
                    or not (l.get("fallback_voice") or "").strip():
                return "not_configured"
            return "unavailable"
        if not (l.get("base_url") or "").strip() or not (l.get("voice") or "").strip():
            return "not_configured"
        return "engine_unavailable"

    async def _try_engine(self, engine, cleaned: str, message_id, preview: bool,
                          voice_mode: bool = False, spec: dict | None = None) -> dict:
        spec = spec or {}
        if self.local_engine is not None:
            self.local_engine.note_activity()
        # 语速：spec.speed（每条语音）优先，否则配置 speed_factor；fallback 也吃 speed。
        spec_speed = spec.get("speed")
        if spec_speed is not None:
            speed_factor = float(spec_speed)
        else:
            speed_factor = float(self._get("speed_factor", 1.0) or 1.0)
        # 音色：fallback(Piper) 只认 fallback_voice，忽略 spec 音色；local 用 spec 音色。
        if engine.name == "fallback":
            voice_id = self._cfg.get("tts.local.fallback_voice", "") or ""
        elif engine.name == "local":
            voice_id = spec.get("voice") or self._voice_id(engine.name)
        else:
            # 在线供应商（deepseek/siliconflow/volcengine）：用各自配置音色，
            # 不吃本机 IndexTTS 音色——否则会把 voice_03_long 当在线音色发出，400 Invalid voice。
            voice_id = spec.get("voice") or None
        emo_vector = spec.get("emotion_vector") if spec else None
        extra = None
        if spec:
            extra = {"voice_id": voice_id, "emo_vector": emo_vector,
                     "emo_alpha": 1.0, "speed": speed_factor}
        hash16 = self._cache_key(cleaned, engine.name, voice_id, speed_factor,
                                 emo_vector)
        ext = getattr(engine, "response_format", "wav") or "wav"
        fname = f"{hash16}.{ext}"
        fpath = os.path.join(self.dir, fname)

        cached = os.path.isfile(fpath)
        data: bytes | None = None
        if cached:
            try:
                with open(fpath, "rb") as f:
                    data = f.read()
            except OSError:
                cached = False
                data = None

        if not cached:
            sem = self._get_semaphore(engine.name)
            async with sem:
                try:
                    data = await engine.synthesize(cleaned, voice_id=voice_id,
                                                   extra=extra)
                except TTSEngineError as e:
                    logger.warning("TTS 引擎 %s 失败 reason=%s: %s", engine.name, e.reason, e.detail)
                    return {"ok": False, "reason": e.reason}
                except Exception as e:  # noqa: BLE001
                    logger.warning("TTS 引擎 %s 异常: %s", engine.name, e)
                    return {"ok": False, "reason": "error"}
            if not data:
                return {"ok": False, "reason": "error"}
            try:
                with open(fpath, "wb") as f:
                    f.write(data)
            except OSError as e:
                logger.warning("TTS 落盘失败: %s", e)
                return {"ok": False, "reason": "error"}

        # 只有语音消息（voice_mode）才转正进音频库；朗读/试音产物只留 data/tts 缓存，
        # 不污染 data/audio/、不写 source='her' 库行。
        audio_id = await self._promote(fpath, cleaned, engine.name) if voice_mode else None
        clip_file: str | None = None
        if audio_id is not None and self.audio is not None:
            try:
                clip = self.audio.get(audio_id)
                if clip:
                    clip_file = clip["file"]
            except Exception as e:  # noqa: BLE001
                logger.warning("取音频库行失败 id=%s: %s", audio_id, e)

        if voice_mode:
            # 语音消息：audio_id 必须指向 audio 库那份。**落库不在这里做**（2026-12-12 批D）：
            # 是追加新 voice 行还是更新已有 voice 行，由 synthesize_voice_message 统一决定，
            # 引擎层只负责出音频。
            if audio_id is None or not clip_file:
                return {"ok": False, "reason": "error"}
            url, abs_url = clip_file, f"{self.base_url}{clip_file}"
        else:
            if not preview and message_id is not None and audio_id is not None \
                    and self.store is not None:
                try:
                    await self.store.update_message_audio_id_async(message_id, audio_id)
                except Exception as e:  # noqa: BLE001
                    logger.warning("回填消息 audio_id 失败 msg=%s: %s", message_id, e)
            url, abs_url = f"/tts/{fname}", f"{self.base_url}/tts/{fname}"

        info = wav_info(data) or {}
        chars = len(cleaned or "")
        # 只记估算账、不做扣费（契约 §5c/§5d）：硅基 ¥0.05/千字符；DeepSeek 1.5 元/万字符；
        # 火山按账单记 0；本地引擎记 0。
        if engine.name == "siliconflow":
            est_cost = round(chars / 1000 * 0.05, 6)
        elif engine.name == "deepseek":
            est_cost = round(chars / 10000 * 1.5, 6)
        else:
            est_cost = 0.0
        usage_mod.record_tts(chars, est_cost, True)
        return {
            "ok": True,
            "url": url,
            "abs_url": abs_url,
            "engine": engine.name,
            "vendor": getattr(engine, "vendor", engine.name),
            "text_hash": hash16,
            "duration_ms": int(info.get("duration_ms") or 0),
            "audio_id": audio_id,
            "cached": cached,
            "est_cost_chars": chars,
            "est_cost": est_cost,
        }

    async def _promote(self, fpath: str, cleaned: str, engine_name: str) -> int | None:
        """转正进音频库（promote_from_tts 内部按 sha256 去重，缓存命中复算幂等）。"""
        if self.audio is None:
            return None
        try:
            return await asyncio.to_thread(
                self.audio.promote_from_tts, fpath, cleaned, engine_name, "她")
        except Exception as e:  # noqa: BLE001
            logger.warning("TTS 转正音频库失败: %s", e)
            return None

    @staticmethod
    def _move_to_trash(path: str, trash_dir: str) -> None:
        os.makedirs(trash_dir, exist_ok=True)
        shutil.move(path, os.path.join(trash_dir, os.path.basename(path)))
