/* ============================================================
   面板：语音合成（TTS）——T-C 批次（OpenAI 兼容适配器口径，12-08 定案）
   职责：朗读总闸 / 引擎选择 / 音量 / 语速 / 主引擎与兜底引擎参数 / 试音。
   两个本地服务：local = IndexTTS-2.5（慢，RTF≈0.9），fallback = Piper（快，RTF≈0.05）。
   数据通路：面板唯一写通道 `tts_set`（主设置 + local 嵌套明细），回包由 `tts_status` 刷新；
   明细字段直接读 `tts_status.local` 块；试音走 `tts_preview`（带 engine 指定单引擎、不降级），
   成功播返回 url，失败 toast §3.3 reason 文案。
   约束：emo_vector / response_format 后端已支持但本轮不进 UI；朗读范围后两项为二期，置灰不发写入。
   ============================================================ */

let _ttsCtx = null;          // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）
let _previewAudio = null;     // 试音播放器（与聊天消息播放器互不干扰）

// 与 chat.js 同口径：绝对 http(s) 直通，相对路径拼后端基址（Electron 下裸相对路径会解析成 file://）
// P4：后端 abs_url 默认回环 origin，手机/跨机直连时打不开；回环主机改写为配置基址，其余原样直通。
function resolvePreviewUrl(url) {
  if (!url) return '';
  const base = (typeof BackendConfig !== 'undefined' && BackendConfig.BACKEND_BASE) || 'http://127.0.0.1:8765';
  if (/^https?:\/\//i.test(url)) {
    const m = /^(https?:\/\/)([^/]+)(\/.*)?$/i.exec(url);
    if (m) {
      const host = m[2].toLowerCase().split(':')[0];
      if (host === '127.0.0.1' || host === 'localhost') {
        return base.replace(/\/$/, '') + (m[3] || '/');
      }
    }
    return url;
  }
  return base + (url.startsWith('/') ? url : '/' + url);
}

// 契约 §3.3 reason → 文案（试音失败 toast 用；disabled/empty 不会出现在试音回执）
const TTS_PREVIEW_REASON = {
  engine_unavailable: '引擎未启动',
  not_configured: 'base_url 未填',
  too_long: '文本过长',
  budget: '预算已用完',
  timeout: '合成超时',
  content_risk: '内容未通过审核',
  server: '服务繁忙',
  error: '合成失败',
};

// W-G：预热失败 reason → toast/按钮下文案（webui_busy / start_timeout / engine_unavailable）
const LOCAL_START_REASON = {
  webui_busy: 'IndexTTS WebUI 正在占用显存，关掉它再启动',
  start_timeout: '本地引擎启动超时，再点一次试试',
  engine_unavailable: '启动本地引擎失败，请检查 IndexTTS 安装路径',
};

document.addEventListener('alpine:init', () => {
  Alpine.data('ttsPanel', () => ({
    // ---- tts_status 快照（WS 回包刷新）----
    enabled: false,
    voiceMessageEnabled: true,   // 语音消息闸（与朗读闸 enabled 互相独立，默认开）
    engine: 'auto',
    engineEffective: 'none',
    hasLocal: false,
    hasFallback: false,
    volume: 0.8,
    speedFactor: 1.0,
    speedSupported: true,
    previewText: '',
    // ---- local 块明细（tts_status.local 下发）----
    baseUrl: '',
    voice: '',
    fallbackBaseUrl: '',
    fallbackVoice: '',
    // ---- 本地引擎 Supervisor 状态（W-F 契约：tts_status.local / tts_local_state 下发，缺字段全容错）----
    localState: '',            // not_started | starting | running | webui_busy | stopped | failed；缺省按未启动
    localPid: null,            // 壳进程 pid（仅本程序 spawn 的才记）
    localOwned: false,          // 当前 9880 壳是否本程序启动
    localAutoStart: true,       // 按需自动拉起（缺省 true）
    localIdleShutdownS: 300,    // 空闲关闭秒数（60~3600，缺省 300）
    localCanRelease: false,    // 仅本程序启动的壳为真，释放按钮才可点
    localLastUsedAgoS: null,
    // ---- W-G：预热（手动启动）本地计时与失败原因 ----
    localStartedAt: null,      // 进入 starting 的时间戳（点击 / tts_local_state 推送时重置）
    localStartWaitS: 0,        // 已等待秒数（1s 刷新）
    localStartTimer: null,     // 预热计时器句柄（ready/失败/离开面板时清掉）
    localFailReason: '',       // failed 态失败 reason 码（按钮下展示对应文案）
    // ---- 交互态（布尔键显式初始化 false，Alpine :disabled=undefined 会误置灰）----
    previewing: false,
    previewEngine: '',
    hint: '',
    hintOk: null,
    // 最近一次 tts_status 快照（还原用）
    _lastStatus: null,

    init() {
      _ttsCtx.onMessage((msg) => {
        if (msg.type === 'tts_status') {
          this.fillStatus(msg.payload);
        } else if (msg.type === 'tts_local_state') {
          this.fillLocalState(msg.payload);
        } else if (msg.type === 'tts_local_engine_result') {
          this.handleLocalEngineResult(msg.payload);
        } else if (msg.type === 'tts_audio' && msg.payload && msg.payload.preview) {
          this.playPreview(msg.payload);
        } else if (msg.type === 'tts_skip' && msg.payload && msg.payload.preview) {
          this.onPreviewSkip(msg.payload.reason);
        }
      });
      if (typeof _ttsCtx.api.sendWS === 'function') {
        _ttsCtx.api.sendWS('get_tts_status', {});
      }
    },

    fillStatus(p) {
      if (!p) return;
      this._lastStatus = p;
      this.enabled = !!p.enabled;
      this.voiceMessageEnabled = p.voice_message_enabled !== false;
      this.engine = p.engine || 'auto';
      this.engineEffective = p.engine_effective || 'none';
      this.hasLocal = !!p.has_local;
      this.hasFallback = !!p.has_fallback;
      this.volume = Number(p.volume ?? 0.8);
      this.speedFactor = Number(p.speed_factor ?? 1);
      this.speedSupported = p.speed_supported !== false;
      this.previewText = p.preview_text || '';
      // 明细块键名逐字对齐后端下发的 tts.local
      const l = p.local || {};
      this.baseUrl = l.base_url || '';
      this.voice = l.voice || '';
      this.fallbackBaseUrl = l.fallback_base_url || '';
      this.fallbackVoice = l.fallback_voice || '';
      this.fillLocalEngine(l);
    },

    // W-F：本地引擎 Supervisor 状态快照（tts_status.local 与 tts_local_state 两路都进这里）；
    // 老后端缺字段时逐键兜底，徽标不炸
    fillLocalEngine(l) {
      if (!l) return;
      this.localState = typeof l.state === 'string' && l.state ? l.state : '';
      this.localPid = l.pid ?? null;
      this.localOwned = !!l.owned;
      this.localAutoStart = l.auto_start !== false;
      const idle = Number(l.idle_shutdown_s);
      this.localIdleShutdownS = Number.isFinite(idle) && idle > 0 ? Math.round(idle) : 300;
      this.localCanRelease = !!l.can_release;
      this.localLastUsedAgoS = l.last_used_ago_s ?? null;
      this.syncStartTiming();
    },

    // tts_local_state{state, detail, pid, owned, reason?}：状态迁移推送，只增量覆盖出现的字段；
    // 推送不带 auto_start/idle_shutdown_s 时保留 tts_status 快照值，不在此重置
    fillLocalState(payload) {
      if (!payload) return;
      if (typeof payload.state === 'string' && payload.state) this.localState = payload.state;
      if ('pid' in payload) this.localPid = payload.pid ?? null;
      if ('owned' in payload) this.localOwned = !!payload.owned;
      if ('auto_start' in payload) this.localAutoStart = payload.auto_start !== false;
      if ('idle_shutdown_s' in payload) {
        const idle = Number(payload.idle_shutdown_s);
        this.localIdleShutdownS = Number.isFinite(idle) && idle > 0 ? Math.round(idle) : 300;
      }
      if ('can_release' in payload) this.localCanRelease = !!payload.can_release;
      if ('last_used_ago_s' in payload) this.localLastUsedAgoS = payload.last_used_ago_s ?? null;
      this.syncStartTiming(true);
    },

    get engineEffectiveText() {
      return ({ local: 'IndexTTS（本地）', fallback: 'Piper（兜底）', none: '未启用' })[this.engineEffective] || '—';
    },
    get volumeText() { return `${Math.round(this.volume * 100)}%`; },
    get speedText() { return `${Number(this.speedFactor).toFixed(2)}×`; },

    // W-F 徽标：四态为主，stopped/failed 归到灰/红；state 缺省（老后端）按未启动灰徽标，不炸
    get localBadgeText() {
      const map = {
        not_started: '未启动', starting: '启动中', running: '运行中',
        webui_busy: 'WebUI 占用', stopped: '已关闭', failed: '启动失败',
      };
      return map[this.localState] || '未启动';
    },
    get localBadgeClass() {
      const map = {
        not_started: 'neutral', starting: 'starting', running: 'success',
        webui_busy: 'warning', stopped: 'neutral', failed: 'danger',
      };
      return map[this.localState] || 'neutral';
    },
    get showLocalBusyHint() { return this.localState === 'webui_busy'; },
    get canRelease() { return this.localCanRelease === true; },

    // W-G 预热按钮五态文案：未启动/已关闭/占用 → 启动本地引擎；启动中 → 计时；已就绪 → 已就绪；失败 → 重试启动
    get localStartBtnText() {
      switch (this.localState) {
        case 'starting': return `启动中…（约 45 秒）已等待 ${this.localStartWaitS}s`;
        case 'running': return '已就绪';
        case 'failed': return '重试启动';
        default: return '启动本地引擎';
      }
    },
    get localStartBtnDisabled() {
      return this.localState === 'starting' || this.localState === 'running';
    },
    get localStartBtnClass() {
      return this.localState === 'running' ? 'is-ready' : '';
    },
    get localPidText() {
      return this.localPid != null ? `pid ${this.localPid}` : '';
    },
    get showLocalFailHint() {
      return this.localState === 'failed' && !!this.localFailReason;
    },
    get localFailText() {
      return LOCAL_START_REASON[this.localFailReason] || '启动本地引擎失败，请检查 IndexTTS 安装路径';
    },
    // auto_start 关时提示只能手动预热；开关本身照常用（后端 force=True 兜住）
    get autoStartHintText() {
      return this.localAutoStart ? '按需自动启动（无合成请求时不常驻）' : '自动启动已关：只能从这里手动预热';
    },

    // 面板唯一写通道：tts_set（主设置 + local 嵌套明细，增量字段；回包 tts_status 刷新）
    commitMain() {
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      _ttsCtx.api.sendWS('tts_set', {
        enabled: this.enabled,
        voice_message_enabled: this.voiceMessageEnabled,
        engine: this.engine,
        volume: Number(this.volume),
        speed_factor: Number(this.speedFactor),
      });
    },

    // 语音消息闸独立开关：即时单字段写入，不联动朗读闸
    commitVoiceMessage() {
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      _ttsCtx.api.sendWS('tts_set', { voice_message_enabled: this.voiceMessageEnabled });
    },

    commitDetails() {
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      _ttsCtx.api.sendWS('tts_set', {
        local: {
          base_url: this.baseUrl.trim(),
          fallback_base_url: this.fallbackBaseUrl.trim(),
          voice: this.voice.trim(),
          fallback_voice: this.fallbackVoice.trim(),
        },
      });
    },

    // W-F：按需自动启动开关（即时单字段写入；回包 tts_status / tts_local_state 刷新）
    commitLocalAutoStart() {
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      _ttsCtx.api.sendWS('tts_set', { local: { auto_start: this.localAutoStart } });
    },

    // W-F：空闲关闭秒数，钳制 60~3600；非法输入回退 300 再提交
    commitIdleShutdown() {
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      let n = Number(this.localIdleShutdownS);
      if (!Number.isFinite(n)) n = 300;
      n = Math.min(3600, Math.max(60, Math.round(n)));
      this.localIdleShutdownS = n;
      _ttsCtx.api.sendWS('tts_set', { local: { idle_shutdown_s: n } });
    },

    // W-F：释放显存（仅本程序启动的壳可点；后端二次校验）。发送后按 tts_status / tts_local_state 回包刷新
    releaseLocalEngine() {
      if (!this.canRelease) return;
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      _ttsCtx.api.sendWS('tts_local_engine', { action: 'release' });
    },

    // W-G：手动预热拉起本地引擎；auto_start 关也可点（后端 force=True 跳过自动启动检查）
    startLocalEngine() {
      if (this.localState === 'starting' || this.localState === 'running') return;
      if (this.localState === 'webui_busy') {
        // WebUI 占用：前端拦截，不发请求、不 spawn
        _ttsCtx.toast('IndexTTS WebUI 正在占用显存，关掉它再启动', 'error');
        return;
      }
      this.localFailReason = '';
      this.syncStartTiming(true);
      if (typeof _ttsCtx.api.sendWS !== 'function') return;
      _ttsCtx.api.sendWS('tts_local_engine', { action: 'start' });
    },

    // 预热计时：starting 态起 1s 刷新已等待秒数；进入其它态即停。离开已卸载面板时定时器自停
    syncStartTiming(reset) {
      if (this.localState === 'starting') {
        if (reset || this.localStartedAt == null) this.localStartedAt = Date.now();
        if (!this.localStartTimer) {
          this.localStartTimer = setInterval(() => {
            if (this.$el && !this.$el.isConnected) { this.stopLocalStartTimer(); return; }
            this.localStartWaitS = Math.floor((Date.now() - this.localStartedAt) / 1000);
          }, 1000);
        }
      } else {
        this.stopLocalStartTimer();
      }
    },

    stopLocalStartTimer() {
      if (this.localStartTimer) {
        clearInterval(this.localStartTimer);
        this.localStartTimer = null;
      }
    },

    // W-G：tts_local_engine_result{action,ok,state,reason,elapsed_ms}：预热回执，明示 toast，不许 silent
    handleLocalEngineResult(payload) {
      if (!payload || payload.action !== 'start') return; // release 回执面板不处理
      this.stopLocalStartTimer();
      if (payload.ok) {
        _ttsCtx.toast('本地引擎已就绪，可以发语音了', 'success');
        return;
      }
      const reason = payload.reason || 'error';
      this.localFailReason = reason;
      _ttsCtx.toast(LOCAL_START_REASON[reason] || '启动本地引擎失败，请检查 IndexTTS 安装路径', 'error');
    },

    save() {
      this.commitMain();
      this.commitDetails();
    },

    revert() {
      this.fillStatus(this._lastStatus);
      _ttsCtx.toast('已还原为上次保存的设置');
    },

    // 试音：强制指定单引擎（local / fallback），不自动降级；text 空 → 后端用 preview_text
    preview(engine) {
      if (this.previewing) return;
      if (typeof _ttsCtx.api.sendWS !== 'function') {
        _ttsCtx.toast('当前应用是旧版本，请完全退出后重新启动', 'error');
        return;
      }
      this.previewing = true;
      this.previewEngine = engine;
      this.hint = '合成中…';
      this.hintOk = null;
      _ttsCtx.api.sendWS('tts_preview', { text: '', engine });
    },

    playPreview(payload) {
      this.previewing = false;
      const url = resolvePreviewUrl(payload && (payload.abs_url || payload.url));
      if (!url) { this.hint = '试音失败：没有返回音频'; this.hintOk = false; return; }
      if (_previewAudio) {
        _previewAudio.onended = null;
        _previewAudio.onpause = null;
        try { _previewAudio.pause(); } catch { /* 已释放 */ }
        _previewAudio = null;
      }
      _previewAudio = new Audio(url); // 契约 §3.2：url 绝对地址，直接赋值
      _previewAudio.volume = Number(this.volume) || 0.8;
      _previewAudio.onended = () => { _previewAudio = null; };
      // P4：音频解码/加载失败（断网等）落失败提示，不留无声播放器
      _previewAudio.onerror = () => {
        _previewAudio = null;
        this.hint = '音频加载失败，请检查网络';
        this.hintOk = false;
      };
      _previewAudio.play().catch(() => {
        _previewAudio = null;
        this.hint = '音频播放失败';
        this.hintOk = false;
      });
      const used = payload.engine === 'local' ? 'IndexTTS（本地）' : payload.engine === 'fallback' ? 'Piper（兜底）' : '';
      this.hint = used ? `已用${used}试音播放中…` : '试音播放中…';
      this.hintOk = true;
    },

    onPreviewSkip(reason) {
      this.previewing = false;
      const text = TTS_PREVIEW_REASON[reason] || TTS_PREVIEW_REASON.error;
      this.hint = text;
      this.hintOk = false;
      _ttsCtx.toast(text, 'error');
    },
  }));
});

PanelRegistry.register({
  id: 'tts',
  group: '常规',
  title: '语音朗读',
  desc: '让她把回复念出来：IndexTTS 本地主引擎优先，Piper 兜底。关掉总闸后聊天照常出字，只是不朗读。',
  icon: ICONS.proactive,
  layer: 'basic',
  keywords: ['TTS', '语音', '朗读', '音色', '引擎', '本地', '兜底', '音量', '语速', '试音', 'IndexTTS', 'Piper'],

  render(container, ctx) {
    _ttsCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="ttsPanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">开启朗读</div>
              <div class="field-desc">关掉后她的回复不再出声；聊天文字照常出现，气泡上也不会有朗读角标。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: enabled }" role="switch"
                        aria-label="开启朗读" :aria-checked="String(enabled)"
                        @click="enabled = !enabled; commitMain()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">语音消息（她发语音，点了才播）</div>
              <div class="field-desc">独立于朗读闸：她的回复可变成语音气泡，不自动播放；关闭后「语音回复」开关与「转成语音」按钮会隐藏。</div>
              <div class="field-hint" x-show="!voiceMessageEnabled">关闭后「语音回复」开关与「转成语音」按钮会隐藏。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: voiceMessageEnabled }" role="switch"
                        aria-label="语音消息" :aria-checked="String(voiceMessageEnabled)"
                        @click="voiceMessageEnabled = !voiceMessageEnabled; commitVoiceMessage()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">引擎</div>
              <div class="field-desc">自动：本地可用优先 IndexTTS，否则 Piper 兜底；当前生效：<span x-text="engineEffectiveText"></span>。</div>
            </div>
            <div class="field-control">
              <div class="segmented" role="radiogroup" aria-label="语音引擎">
                <button type="button" role="radio" data-value="auto" :aria-checked="String(engine === 'auto')"
                        :class="{ active: engine === 'auto' }" @click="engine = 'auto'; commitMain()">自动</button>
                <button type="button" role="radio" data-value="local" :aria-checked="String(engine === 'local')"
                        :class="{ active: engine === 'local' }" @click="engine = 'local'; commitMain()">IndexTTS（本地）</button>
                <button type="button" role="radio" data-value="fallback" :aria-checked="String(engine === 'fallback')"
                        :class="{ active: engine === 'fallback' }" @click="engine = 'fallback'; commitMain()">Piper（兜底）</button>
                <button type="button" role="radio" data-value="off" :aria-checked="String(engine === 'off')"
                        :class="{ active: engine === 'off' }" @click="engine = 'off'; commitMain()">关闭</button>
              </div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">音量</div>
              <div class="field-desc">播放音量，仅影响窗口内朗读。</div>
            </div>
            <div class="field-control">
              <div class="range-wrap">
                <input class="range" type="range" min="0" max="1" step="0.05" x-model.number="volume"
                       :disabled="!enabled" @change="commitMain()">
                <span class="range-value mono" x-text="volumeText"></span>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">语速</div>
              <div class="field-desc">两个本地引擎都支持调速；当前：<span x-text="speedSupported ? '可调速' : '不可调速'"></span>。</div>
            </div>
            <div class="field-control">
              <div class="range-wrap">
                <input class="range" type="range" min="0.5" max="2.0" step="0.05" x-model.number="speedFactor"
                       :disabled="!enabled || !speedSupported" @change="commitMain()">
                <span class="range-value mono" x-text="speedText"></span>
              </div>
            </div>
          </div>
        </div>

        <div class="card combo-card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">主引擎（IndexTTS-2.5）</div>
              <div class="field-desc">独立本地进程，音色质量优先；合成较慢（RTF≈0.9）。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <input class="input mono" type="text" x-model="baseUrl" placeholder="http://127.0.0.1:9880/v1"
                       :disabled="!enabled" aria-label="主引擎 base_url">
                <input class="input mono" type="text" x-model="voice" placeholder="voice_09"
                       :disabled="!enabled" aria-label="主引擎音色">
                <div class="field-hint">音色 = voices 目录下文件名（voice_01 ~ voice_12，默认 voice_09）。</div>
                <div class="mini-row">
                  <button class="btn btn-sm" :disabled="!enabled || previewing" @click="preview('local')"
                          x-text="previewing && previewEngine === 'local' ? '合成中…' : 'IndexTTS 试音'"></button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="card combo-card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">兜底引擎（Piper）</div>
              <div class="field-desc">轻量本地进程，合成快（RTF≈0.05）；主引擎不可用时自动接上。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <input class="input mono" type="text" x-model="fallbackBaseUrl" placeholder="http://127.0.0.1:9881/v1"
                       :disabled="!enabled" aria-label="兜底引擎 base_url">
                <input class="input mono" type="text" x-model="fallbackVoice" placeholder="zh_CN-huayan-medium"
                       :disabled="!enabled" aria-label="兜底引擎音色">
                <div class="mini-row">
                  <button class="btn btn-sm" :disabled="!enabled || previewing" @click="preview('fallback')"
                          x-text="previewing && previewEngine === 'fallback' ? '合成中…' : 'Piper 试音'"></button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">本地引擎（IndexTTS）常驻策略</div>
              <div class="field-desc">薄壳不常驻：需要合成时按需拉起，空闲一段时间自动关闭；只有本程序启动的壳可以被释放。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="mini-row ttl-local-row">
                  <span class="badge tts-local-badge" :class="localBadgeClass" x-text="localBadgeText"></span>
                  <button class="btn btn-sm" type="button" :class="localStartBtnClass"
                          :disabled="localStartBtnDisabled" aria-label="启动本地引擎"
                          @click="startLocalEngine()" x-text="localStartBtnText"></button>
                  <button class="btn btn-sm" type="button" :disabled="!canRelease"
                          aria-label="立即释放显存" @click="releaseLocalEngine()">立即释放显存</button>
                </div>
                <div class="field-hint" x-show="localState === 'running'" x-text="localPidText"></div>
                <div class="field-hint" :class="showLocalFailHint ? 'err' : ''" x-show="showLocalFailHint" x-text="localFailText"></div>
                <div class="field-hint" :class="showLocalBusyHint ? 'warn' : ''" x-show="showLocalBusyHint">IndexTTS WebUI 正在占用显存，关掉它或稍后重试</div>
                <div class="mini-row" style="justify-content: space-between;">
                  <span class="field-hint" style="margin: 0;" x-text="autoStartHintText"></span>
                  <button type="button" class="switch" :class="{ on: localAutoStart }" role="switch"
                          aria-label="按需自动启动本地引擎" :aria-checked="String(localAutoStart)"
                          @click="localAutoStart = !localAutoStart; commitLocalAutoStart()"></button>
                </div>
                <div class="mini-row">
                  <span class="field-hint" style="margin: 0;">空闲关闭（秒，60~3600）</span>
                  <input class="input mono" type="number" min="60" max="3600" step="60"
                         x-model.number="localIdleShutdownS" @change="commitIdleShutdown()"
                         aria-label="空闲关闭秒数">
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">朗读范围</div>
              <div class="field-desc">第一版只朗读聊天主链；主动消息与游戏台词为二期。</div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">仅聊天回复</div>
              <div class="field-desc">她在聊天主链里的回复朗读。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch on" role="switch" aria-checked="true" disabled
                        aria-label="仅聊天回复朗读"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">含主动消息 <span class="tts-comingsoon">二期</span></div>
              <div class="field-desc">她主动发来的提醒、问候也朗读。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" role="switch" aria-checked="false" disabled
                        aria-label="含主动消息朗读（二期）"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">含游戏台词 <span class="tts-comingsoon">二期</span></div>
              <div class="field-desc">对局中的随口话与决策台词朗读（需游戏壳配合）。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" role="switch" aria-checked="false" disabled
                        aria-label="含游戏台词朗读（二期）"></button>
              </div>
            </div>
          </div>
          <span class="field-hint" :class="hintOk === true ? 'ok' : (hintOk === false ? 'err' : '')" x-text="hint"></span>
        </div>
      </div>`;
    container.append(wrap);

    // 工具栏动作槽：保存明细 + 还原（主开关/滑条已即时提交 tts_set）
    const slot = document.getElementById('settings-actions');
    if (!slot) return;
    const withData = (fn) => () => {
      const root = container.querySelector('[x-data="ttsPanel"]');
      const data = root && window.Alpine && Alpine.$data(root);
      if (!data) { _ttsCtx.toast('面板还没准备好，稍后再试', 'error'); return; }
      fn(data);
    };
    const btnRevert = el('button', 'btn', { type: 'button', text: '还原' });
    const btnSave = el('button', 'btn btn-primary', { type: 'button', text: '保存' });
    btnRevert.addEventListener('click', withData((d) => d.revert()));
    btnSave.addEventListener('click', withData((d) => d.save()));
    slot.append(btnRevert, btnSave);
  },
});
