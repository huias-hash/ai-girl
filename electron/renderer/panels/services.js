/* ============================================================
   面板：本地服务（SearXNG + TTS 统一托管区）——契约.md §4
   两套服务字段 / 交互对称：状态徽标 + PID、目录（选择 / 打开）、
   Python / 脚本路径、端口、启动方式三选一、空闲关闭秒、
   启动 / 停止 / 测试 / 查看日志。
   WS 口径（契约 §2）：
     上行 local_service{service, action, payload}
     下行 local_service_result{service, action, ok, state, detail, data}
     状态推送 searxng_local_state / tts_local_state
   保存前先 validate；目录不存在 / 不可写、端口被占用、Python 不可执行
   等错误显示在对应字段下方（field-hint.err），不静默、不只弹全局 toast。
   TTS 模式与在线档对齐《契约_手机端.md》§1：tts.mode 四档 + tts.online。
   ============================================================ */

let _svcCtx = null;
// 批B：同一个面板挂两个 hub（「声音/本地引擎」与「搜索与联网/SearXNG」），
// 由 render 的第三参 section 决定只显示哪一段、保存时只校验这一段。
let _svcSection = 'all';

// state → 中文徽标文案 / 配色（配色类复用 settings.css 既有 tts-local-badge 体系）
const STATE_TEXT = {
  not_started: '未启动', starting: '启动中', running: '运行中', stopped: '已关闭', failed: '启动失败',
};
const STATE_BADGE = {
  not_started: 'neutral', starting: 'starting', running: 'success', stopped: 'neutral', failed: 'danger',
};
const START_MODE_TEXT = { always: '随应用启动', cold: '首次使用冷启动', manual: '仅手动' };
const TTS_MODE_TEXT = { auto: '自动（在线优先）', local: '本机优先', online: '仅在线', system: '仅系统' };

// 在线 TTS 三家供应商（契约_手机端 §5/§5d；本轮按文档实现，probe 不实调）
const VENDOR_LIST = [
  { id: 'deepseek', label: 'DeepSeek', tag: '付费', price: '1.5 元/万字符（限时 5 折，刊例 3 元）≈ 30 字 5 厘' },
  { id: 'siliconflow', label: '硅基流动', tag: '付费', price: '¥0.05/千 UTF-8 字节' },
  { id: 'volcengine', label: '火山引擎', tag: '付费', price: '按火山账单' },
];
// 硅基预置音色（契约 §5d 列全 8 个；仅 alex/anna/diana 实测出音频）
const SILICON_VOICES = ['alex', 'anna', 'bella', 'benjamin', 'charles', 'claire', 'david', 'diana'];
const SILICON_TESTED = new Set(['alex', 'anna', 'diana']);
const SILICON_MODEL = 'FunAudioLLM/CosyVoice2-0.5B';

function defaultOnlineProviders() {
  return {
    deepseek: { api_key: '', key_slot: 'auto', voice_id: 'stella', format: 'wav', filter_markdown: true },
    siliconflow: {
      api_key: '', key_slot: 'auto', model: SILICON_MODEL,
      voice: `${SILICON_MODEL}:anna`, response_format: 'mp3', speed: 1.0, gain: 0, sample_rate: 44100,
    },
    volcengine: {
      enabled: false, auth: 'api_key', api_key: '', appid: '', access_token: '',
      cluster: '', voice_type: '', model_id: 'doubao-seed-tts-3.0', encoding: 'mp3',
    },
  };
}

function normalizeStartMode(v) {
  return ['always', 'cold', 'manual'].includes(v) ? v : 'cold';
}
function toPort(v, fallback) {
  const n = Number(v);
  return Number.isFinite(n) && n >= 1024 && n <= 65535 ? Math.round(n) : fallback;
}
function toIdle(v, fallback) {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? Math.min(3600, Math.max(60, Math.round(n))) : fallback;
}

document.addEventListener('alpine:init', () => {
  Alpine.data('servicesPanel', () => ({
    // ---- SearXNG 本机实例 ----
    sx: {
      state: 'not_started', pid: null, detail: '', url: '',
      startMode: 'cold', dir: '', python: '', port: 8888, idleShutdown: 600,
      err: { dir: '', python: '', port: '' },
    },
    // ---- TTS 本机壳（IndexTTS） ----
    tts: {
      state: 'not_started', pid: null, detail: '',
      startMode: 'cold', shellDir: '', shellPython: '', shellScript: '', baseUrl: '', idleShutdown: 300,
      err: { dir: '', python: '', script: '' },
    },
    // ---- TTS 合成模式（手机端契约 §1：auto|local|online|system） ----
    ttsMode: 'auto',
    // ---- TTS 在线档：三家供应商链（契约 §5/§5d）----
    online: {
      enabled: true,
      activeVendor: 'siliconflow',
      providers: defaultOnlineProviders(),
    },
    // 她说话当前链状态：tier ∈ online|local|system；vendor ∈ deepseek|siliconflow|volcengine|''
    ttsChain: { tier: '', vendor: '' },
    probeBusy: {},
    // ---- ASR（听你说话）：当前生效模型 / 免费付费标签 / 本月用量；前端不算账 ----
    asr: {
      model: '', paid: false, pricePerSec: 0,
      monthlyCount: 0, monthlySeconds: 0, estimatedCost: 0,
      error: '',
    },
    busy: { searxng: {}, tts: {} },
    asrChain: [],
    asrPaidMap: {},
    _pending: {},
    _last: null,

    init() {
      const s = _svcCtx.settings || {};
      const sx = (s.search && s.search.providers && s.search.providers.searxng) || {};
      const ttsRoot = s.tts || {};
      const t = ttsRoot.local || {};
      const o = ttsRoot.online || {};
      this.sx = {
        state: 'not_started', pid: null, detail: '', url: sx.url || '',
        startMode: normalizeStartMode(sx.start_mode),
        dir: sx.dir || '', python: sx.python || '',
        port: toPort(sx.port, 8888), idleShutdown: toIdle(sx.idle_shutdown_s, 600),
        err: { dir: '', python: '', port: '' },
      };
      this.tts = {
        state: 'not_started', pid: null, detail: '',
        startMode: normalizeStartMode(t.start_mode ?? (t.auto_start === false ? 'manual' : 'cold')),
        shellDir: t.shell_dir || '', shellPython: t.shell_python || '',
        shellScript: t.shell_script || '', baseUrl: t.base_url || '',
        idleShutdown: toIdle(t.idle_shutdown_s, 300),
        err: { dir: '', python: '', script: '' },
      };
      this.ttsMode = ['auto', 'local', 'online', 'system'].includes(ttsRoot.mode) ? ttsRoot.mode : 'auto';
      // 在线供应商配置：新 providers 形态优先；旧单端点形态迁移进 siliconflow（老配置不失效）
      const providers = defaultOnlineProviders();
      if (o.providers && typeof o.providers === 'object') {
        for (const vid of Object.keys(providers)) {
          Object.assign(providers[vid], o.providers[vid] || {});
        }
      } else {
        const sf = providers.siliconflow;
        if (o.base_url) sf.base_url = o.base_url;
        if (o.api_key) sf.api_key = o.api_key;
        if (o.model) sf.model = o.model;
        if (o.voice) sf.voice = o.voice;
        if (o.response_format) sf.response_format = o.response_format;
      }
      this.online = {
        enabled: o.enabled !== false,
        activeVendor: ['deepseek', 'siliconflow', 'volcengine'].includes(o.active_vendor) ? o.active_vendor : 'siliconflow',
        providers,
      };
      // ASR 配置链（只读参考；当前生效模型与用量由 asr_status 推送）
      const asrCfg = (s.voice && s.voice.asr) || {};
      this.asrChain = Array.isArray(asrCfg.model_chain) ? asrCfg.model_chain.slice() : [];
      this.asrPaidMap = asrCfg.paid_models && typeof asrCfg.paid_models === 'object' ? asrCfg.paid_models : {};

      this._last = JSON.parse(JSON.stringify({ sx: this.sx, tts: this.tts, ttsMode: this.ttsMode, online: this.online, asr: this.asr }));

      _svcCtx.onMessage((msg) => this.onMessage(msg));
      if (typeof _svcCtx.api.sendWS === 'function') {
        this.send('searxng', 'status', {});
        this.send('tts', 'status', {});
        _svcCtx.api.sendWS('get_asr_status', {});
      }
    },

    onMessage(msg) {
      if (!msg) return;
      if (msg.type === 'searxng_local_state') this.fillSnapshot('sx', msg.payload);
      else if (msg.type === 'tts_local_state') this.fillTtsState(msg.payload);
      else if (msg.type === 'asr_status') this.fillAsr(msg.payload);
      else if (msg.type === 'chain_status') this.fillChainStatus(msg.payload);
      // local_service_result 是扁平下发（{type, service, action, ok, ...}，没有 payload 包），
      // 只取 msg.payload 会让回执永远收不到（「启动/停止」无 toast、open_dir 无反馈）；
      // 批A 起两者都兼容
      else if (msg.type === 'local_service_result') this.handleResult(msg.payload || msg);
    },

    send(service, action, payload) {
      if (typeof _svcCtx.api.sendWS !== 'function') return;
      _svcCtx.api.sendWS('local_service', { service, action, payload: payload || {} });
    },

    // 状态推送 / status 快照合并：出现的字段才覆盖，缺字段不炸
    fillSnapshot(key, p) {
      if (!p) return;
      const s = this[key];
      if (typeof p.state === 'string' && p.state) s.state = p.state;
      if ('pid' in p) s.pid = p.pid ?? null;
      if (typeof p.detail === 'string') s.detail = p.detail;
      if (typeof p.url === 'string' && p.url) s.url = p.url;
      if (typeof p.dir === 'string' && p.dir) s.dir = p.dir;
      if (typeof p.python === 'string' && p.python) s.python = p.python;
      if (typeof p.start_mode === 'string' && p.start_mode) s.startMode = normalizeStartMode(p.start_mode);
      if ('port' in p && p.port != null) s.port = toPort(p.port, s.port);
      if ('idle_shutdown_s' in p && p.idle_shutdown_s != null) s.idleShutdown = toIdle(p.idle_shutdown_s, s.idleShutdown);
    },

    fillTtsState(p) {
      if (!p) return;
      const t = this.tts;
      if (typeof p.state === 'string' && p.state) t.state = p.state;
      if ('pid' in p) t.pid = p.pid ?? null;
      if (typeof p.detail === 'string') t.detail = p.detail;
      if ('idle_shutdown_s' in p && p.idle_shutdown_s != null) t.idleShutdown = toIdle(p.idle_shutdown_s, t.idleShutdown);
      if (typeof p.start_mode === 'string' && p.start_mode) t.startMode = normalizeStartMode(p.start_mode);
      this.ttsChain.tier = 'local';
    },

    // chain_status 推送：tts{tier, vendor}（契约 §6）
    fillChainStatus(p) {
      if (!p) return;
      const c = p.tts || {};
      if (typeof c.tier === 'string' && c.tier) this.ttsChain.tier = c.tier;
      if (typeof c.vendor === 'string' && c.vendor) this.ttsChain.vendor = c.vendor;
    },

    // ASR 状态快照：当前生效模型 / 免费付费标签 / 本月用量；前端不算账
    fillAsr(p) {
      if (!p) return;
      const a = this.asr;
      if (typeof p.model === 'string' && p.model) a.model = p.model;
      a.paid = p.paid === true;
      const price = Number(p.price_per_sec) || Number(this.asrPaidMap[a.model]) || 0;
      a.pricePerSec = price;
      a.monthlyCount = Number(p.monthly_count) || 0;
      a.monthlySeconds = Number(p.monthly_seconds) || 0;
      a.estimatedCost = Number(p.estimated_cost) || 0;
      a.error = this.asrErrorText(p);
    },

    // realname_required（403 未实名）：必须落实名引导文案，不许只写"鉴权失败"
    asrErrorText(p) {
      if (!p) return '';
      const reason = p.reason || p.code || '';
      if (reason === 'realname_required' || String(p.detail || '').includes('realname_required')) {
        return '去硅基流动完成实名认证后才能使用这个免费模型';
      }
      return p.detail || '';
    },

    get asrTagText() {
      return this.asr.paid ? `付费 ¥${this.asr.pricePerSec}/秒` : '免费';
    },
    get asrModelText() {
      return this.asr.model ? `当前生效：${this.asr.model}` : '当前生效：—';
    },
    get asrMonthlyText() {
      if (this.asr.monthlyCount <= 0) return '';
      return `本月 ${this.asr.monthlyCount} 次 · ${this.asr.monthlySeconds} 秒 · 估算 ¥${Number(this.asr.estimatedCost).toFixed(4)}`;
    },

    // ---- 徽标 / PID 展示 ----
    badgeText(state) { return STATE_TEXT[state] || STATE_TEXT.not_started; },
    badgeClass(state) { return STATE_BADGE[state] || STATE_BADGE.not_started; },
    get sxBadgeText() { return this.badgeText(this.sx.state); },
    get sxBadgeClass() { return this.badgeClass(this.sx.state); },
    get ttsBadgeText() { return this.badgeText(this.tts.state); },
    get ttsBadgeClass() { return this.badgeClass(this.tts.state); },
    get sxPidText() { return this.sx.pid != null ? `pid ${this.sx.pid}` : ''; },
    get ttsPidText() { return this.tts.pid != null ? `pid ${this.tts.pid}` : ''; },

    get sxStartBtnText() {
      if (this.sx.state === 'starting') return '启动中…';
      if (this.sx.state === 'running') return '已就绪';
      return '启动';
    },
    get ttsStartBtnText() {
      if (this.tts.state === 'starting') return '启动中…';
      if (this.tts.state === 'running') return '已就绪';
      return '启动';
    },

    // TTS 端口：从 base_url 解析（只读展示，改动走 base_url）
    get ttsPortText() {
      const m = /^https?:\/\/[^/]+:(\d+)/i.exec(this.tts.baseUrl || '');
      return m ? m[1] : '—';
    },

    // ---- 动作按钮 ----
    busyService(service, action) { return !!this.busy[service][action]; },

    act(service, action) {
      if (this.busyService(service, action)) return;
      this.busy[service][action] = true;
      this.send(service, action, {});
      setTimeout(() => { this.busy[service][action] = false; }, 800);
    },

    // 选择文件夹：优先走 Electron 目录对话框；浏览器 / 无头环境无此 API 时退化为手填提示
    async pickDir(service) {
      const api = _svcCtx.api;
      if (api && typeof api.pickDirectory === 'function') {
        try {
          const p = await api.pickDirectory();
          if (p) {
            if (service === 'tts') this.tts.shellDir = String(p);
            else this.sx.dir = String(p);
          }
        } catch { /* 用户取消对话框 */ }
      } else {
        _svcCtx.toast('当前环境无法弹出目录选择框，请直接手动填写路径', 'warning');
      }
    },

    // ---- 校验 ----
    candidate(service) {
      if (service === 'tts') {
        const t = this.tts;
        return {
          shell_dir: t.shellDir.trim(), shell_python: t.shellPython.trim(),
          shell_script: t.shellScript.trim(), base_url: t.baseUrl.trim(),
          idle_shutdown_s: Number(t.idleShutdown), start_mode: t.startMode,
        };
      }
      const sx = this.sx;
      return {
        dir: sx.dir.trim(), python: sx.python.trim(),
        port: Number(sx.port), idle_shutdown_s: Number(sx.idleShutdown), start_mode: sx.startMode,
      };
    },

    validate(service) {
      return new Promise((resolve) => {
        const key = `${service}:validate`;
        this._pending[key] = (p) => resolve(Boolean(p && p.ok));
        this.send(service, 'validate', this.candidate(service));
        // 兜底超时：后端未回包按失败处理，避免保存按钮悬死
        setTimeout(() => {
          if (this._pending[key]) { delete this._pending[key]; resolve(false); }
        }, 5000);
      });
    },

    applyValidateErrors(service, p) {
      const s = service === 'tts' ? this.tts : this.sx;
      const errs = { dir: '', python: '', port: '' };
      if (service === 'tts') errs.script = '';
      const data = (p && p.data) || {};
      const fieldErrors = data.fieldErrors && typeof data.fieldErrors === 'object' ? data.fieldErrors : null;
      if (fieldErrors) {
        for (const k of Object.keys(errs)) {
          if (fieldErrors[k]) errs[k] = String(fieldErrors[k]);
        }
      } else {
        const field = data.field && data.field in errs ? data.field : 'dir';
        errs[field] = data.message || this.asrErrorText(p) || (p && p.detail) || '配置有误，请检查';
      }
      s.err = errs;
    },

    clearErrors(service) {
      const s = service === 'tts' ? this.tts : this.sx;
      s.err = service === 'tts'
        ? { dir: '', python: '', script: '' }
        : { dir: '', python: '', port: '' };
    },

    handleResult(p) {
      if (!p) return;
      const service = p.service === 'tts' ? 'tts' : 'searxng';
      const key = `${service}:${p.action}`;
      const pend = this._pending[key];
      if (pend) { delete this._pending[key]; pend(p); }

      if (p.action === 'validate') {
        if (p.ok) this.clearErrors(service);
        else this.applyValidateErrors(service, p);
        return;
      }

      const s = service === 'tts' ? this.tts : this.sx;
      if (typeof p.state === 'string' && p.state) s.state = p.state;
      if ('pid' in p) s.pid = p.pid ?? null;

      // 链状态：tier（online/local/system）+ vendor（deepseek/siliconflow/volcengine）
      if (typeof p.engine_tier === 'string' && p.engine_tier) this.ttsChain.tier = p.engine_tier;
      if (typeof p.vendor === 'string' && p.vendor) this.ttsChain.vendor = p.vendor;

      // 403 未实名：落 ASR 行实名引导，不只弹"鉴权失败"
      const realname = this.asrErrorText(p);
      if (realname) this.asr.error = realname;

      const ok = p.ok === true;
      const detail = realname || p.detail || '';
      switch (p.action) {
        case 'start':
          _svcCtx.toast(ok ? '已启动' : (detail || '启动失败'), ok ? 'success' : 'error');
          break;
        case 'stop':
          _svcCtx.toast(ok ? '已停止' : (detail || '停止失败'), ok ? 'success' : 'error');
          break;
        case 'test': {
          const elapsed = p.data && p.data.elapsed_ms != null ? `（${p.data.elapsed_ms}ms）` : '';
          _svcCtx.toast(ok ? `测试通过${elapsed}` : (detail || '测试失败'), ok ? 'success' : 'error');
          break;
        }
        case 'open_log':
          _svcCtx.toast(ok ? '已打开日志' : (detail || '打开日志失败'), ok ? 'success' : 'error');
          break;
        case 'open_dir':
          _svcCtx.toast(ok ? '已打开目录' : (detail || '打开目录失败'), ok ? 'success' : 'error');
          break;
        case 'probe':
          // 本轮不实调：后端返回「按文档实现，未实调」就照实显示，不假装成功
          _svcCtx.toast(detail || '按文档实现，未实调', ok ? 'success' : 'warning');
          break;
        default:
          break;
      }
    },

    // ---- 自启清单：按 start_mode 汇总（保存后随快照 / 状态推送刷新） ----
    get autoStartItems() {
      return [
        { service: 'searxng', label: 'SearXNG（联网查资料）', mode: this.sx.startMode, modeText: START_MODE_TEXT[this.sx.startMode] || this.sx.startMode },
        { service: 'tts', label: 'IndexTTS（她说话）', mode: this.tts.startMode, modeText: START_MODE_TEXT[this.tts.startMode] || this.tts.startMode },
      ];
    },
    modeBadge(mode) {
      return mode === 'always' ? 'success' : mode === 'cold' ? 'info' : 'neutral';
    },

    // ---- 在线 TTS 三家供应商（契约 §5/§5d） ----
    get vendorList() { return VENDOR_LIST; },
    // 未配置的供应商灰显（仍可选中展开看要求）；硅基自动复用 embedding 槽，不算未配置
    get vendorOptions() {
      return VENDOR_LIST.map((v) => {
        const pv = this.online.providers[v.id] || {};
        let empty = !String(pv.api_key || '').trim();
        if (v.id === 'volcengine') {
          empty = pv.auth === 'legacy'
            ? !(pv.appid && pv.access_token && pv.cluster && pv.voice_type)
            : empty;
        }
        if (v.id === 'siliconflow') empty = false;
        return { id: v.id, label: empty ? `${v.label}（未配置）` : v.label, empty };
      });
    },
    get activeVendorConf() { return this.online.providers[this.online.activeVendor] || {}; },
    get activeVendorMeta() { return VENDOR_LIST.find(v => v.id === this.online.activeVendor) || VENDOR_LIST[1]; },
    get activeVendorPrice() { return this.activeVendorMeta.price; },
    get activeVendorTag() { return this.activeVendorMeta.tag; },
    get siliconVoices() {
      return SILICON_VOICES.map(n => ({
        value: `${SILICON_MODEL}:${n}`,
        label: `${n}${SILICON_TESTED.has(n) ? ' · 已实测' : ' · 未验证'}`,
        tested: SILICON_TESTED.has(n),
      }));
    },
    // 火山缺字段：auth 二选一，缺哪个红字说哪个
    get volcMissing() {
      const v = this.activeVendorConf;
      if (this.online.activeVendor !== 'volcengine') return [];
      if (v.auth === 'api_key') return String(v.api_key).trim() ? [] : ['api_key'];
      const miss = [];
      if (!String(v.appid).trim()) miss.push('appid');
      if (!String(v.access_token).trim()) miss.push('access_token');
      if (!String(v.cluster).trim()) miss.push('cluster');
      if (!String(v.voice_type).trim()) miss.push('voice_type');
      return miss;
    },
    get volcMissingText() { return this.volcMissing.length ? `缺少：${this.volcMissing.join('、')}` : ''; },
    // 她说话链状态条：在线(供应商) / 本机 / 系统
    get ttsChainText() {
      const t = this.ttsChain.tier, v = this.ttsChain.vendor;
      if (t === 'online') {
        if (v === 'deepseek') return '在线(DeepSeek)';
        if (v === 'volcengine') return '在线(火山引擎)';
        return '在线(硅基流动)';
      }
      if (t === 'system') return '系统';
      if (t === 'local') return '本机';
      return '';
    },
    // 自检：本轮不实调，只发 probe 报文；后端回什么就照实显示
    probeVendor(vid) {
      if (this.probeBusy[vid]) return;
      this.probeBusy[vid] = true;
      this.send('tts', 'probe', { vendor: vid });
      setTimeout(() => { this.probeBusy[vid] = false; }, 800);
    },

    // ---- 保存：先校验（批B：按当前挂载的 section 只校验看得见的那一段），全过才落盘 ----
    async save() {
      const need = _svcSection === 'searxng' ? ['searxng']
        : _svcSection === 'tts' ? ['tts']
          : ['searxng', 'tts'];
      // 并发发起 validate，任一失败即不落盘（避免串行等待把第二套 validate 憋住）
      const results = await Promise.all(need.map((s) => this.validate(s)));
      if (results.some((ok) => !ok)) {
        _svcCtx.toast('配置有误，请检查标红的字段', 'error');
        return;
      }
      const sx = this.sx, t = this.tts, o = this.online;
      const onlineProviders = JSON.parse(JSON.stringify(o.providers));
      // 空密钥不落盘；非空才带入（各供应商独立）
      for (const vid of Object.keys(onlineProviders)) {
        const pv = onlineProviders[vid];
        if (pv.api_key != null && !String(pv.api_key).trim()) delete pv.api_key;
      }
      const payload = {
        search: {
          providers: {
            searxng: {
              start_mode: sx.startMode, dir: sx.dir.trim(), python: sx.python.trim(),
              port: Number(sx.port), idle_shutdown_s: Number(sx.idleShutdown),
            },
          },
        },
        tts: {
          mode: this.ttsMode,
          local: {
            shell_dir: t.shellDir.trim(), shell_python: t.shellPython.trim(),
            shell_script: t.shellScript.trim(), base_url: t.baseUrl.trim(),
            start_mode: t.startMode, idle_shutdown_s: Number(t.idleShutdown),
            auto_start: t.startMode !== 'manual',
          },
          online: {
            enabled: o.enabled,
            chain: ['deepseek', 'siliconflow', 'volcengine'],
            providers: onlineProviders,
          },
        },
      };
      _svcCtx.api.saveSettings(payload);
    },

    revert() {
      if (!this._last) return;
      const last = JSON.parse(JSON.stringify(this._last));
      this.sx = last.sx;
      this.tts = last.tts;
      this.ttsMode = last.ttsMode;
      this.online = last.online;
      _svcCtx.toast('已还原为上次保存的设置');
    },
  }));
});

PanelRegistry.register({
  id: 'services',
  group: '系统',
  title: '本地服务',
  desc: '本机 SearXNG 搜索与 IndexTTS 语音的托管状态、目录与启停方式；只在应用内拉起/关闭进程，不写系统服务或计划任务。',
  icon: ICONS.system,
  layer: 'basic',
  keywords: ['本地服务', 'SearXNG', '搜索', '联网查资料', 'TTS', '语音', '她说话', 'IndexTTS', '引擎', '进程', '启动方式', '端口'],

  render(container, ctx, opts) {
    _svcCtx = ctx;
    // 批B：section 由挂载位置决定（'tts' 本地引擎 / 'searxng' 搜索与联网 / 'all' 全量）
    _svcSection = (opts && opts.section) || 'all';
    const wrap = el('div', 'svc-scope svc-focus-' + _svcSection);
    wrap.innerHTML = `
      <div x-data="servicesPanel">
        <!-- 自启清单：按启动方式汇总 -->
        <div class="card svc-card svc-autostart">
          <div class="field">
            <div class="field-label">
              <div class="field-title">当前会自启的服务</div>
              <div class="field-desc">按启动方式汇总：随应用启动 = 应用拉起即启动；首次使用冷启动 = 用到时再拉起；仅手动 = 只能从本页启动。保存后实时刷新。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <template x-for="item in autoStartItems" :key="item.service">
                  <div class="svc-auto-row">
                    <span class="svc-auto-name" x-text="item.label"></span>
                    <span class="badge svc-mode-badge" :class="modeBadge(item.mode)" x-text="item.modeText"></span>
                  </div>
                </template>
              </div>
            </div>
          </div>
        </div>

        <!-- SearXNG 卡：联网查资料 -->
        <div class="card svc-card svc-searxng">
          <div class="field">
            <div class="field-label">
              <div class="field-title">SearXNG · 联网查资料</div>
              <div class="field-desc">本机自托管的隐私搜索实例；需要查资料时由后端按需拉起，空闲一段时间自动关闭。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="mini-row ttl-local-row">
                  <span class="badge tts-local-badge" :class="sxBadgeClass" x-text="sxBadgeText"></span>
                  <span class="field-hint" x-show="sx.pid != null" x-text="sxPidText"></span>
                  <span class="svc-spacer"></span>
                  <button class="btn btn-sm" type="button" :disabled="busyService('searxng','start')"
                          :class="sx.state === 'running' ? 'is-ready' : ''"
                          aria-label="启动 SearXNG" @click="act('searxng','start')" x-text="sxStartBtnText"></button>
                  <button class="btn btn-sm" type="button" :disabled="busyService('searxng','stop')"
                          aria-label="停止 SearXNG" @click="act('searxng','stop')">停止</button>
                  <button class="btn btn-sm" type="button" :disabled="busyService('searxng','test')"
                          aria-label="测试 SearXNG" @click="act('searxng','test')">测试</button>
                  <button class="btn btn-sm" type="button" :disabled="busyService('searxng','open_log')"
                          aria-label="查看 SearXNG 日志" @click="act('searxng','open_log')">查看日志</button>
                </div>

                <div class="field-hint err" x-show="sx.err.dir" x-text="sx.err.dir"></div>
                <div class="mini-row">
                  <input class="input mono" type="text" x-model="sx.dir"
                         placeholder="安装目录（留空用默认目录）" aria-label="SearXNG 安装目录">
                  <button class="btn btn-sm" type="button" aria-label="选择 SearXNG 目录" @click="pickDir('searxng')">选择文件夹</button>
                  <button class="btn btn-sm" type="button" aria-label="打开 SearXNG 目录" @click="act('searxng','open_dir')">打开</button>
                </div>

                <div class="field-hint err" x-show="sx.err.python" x-text="sx.err.python"></div>
                <input class="input mono" type="text" x-model="sx.python"
                       placeholder="Python 路径（留空自动探测）" aria-label="SearXNG Python 路径">

                <div class="field-inline">
                  <div class="svc-num-wrap">
                    <label class="field-hint" for="sx-port">端口</label>
                    <input class="input mono" id="sx-port" type="number" min="1024" max="65535" step="1"
                           x-model.number="sx.port" aria-label="SearXNG 端口">
                  </div>
                  <div class="svc-num-wrap">
                    <label class="field-hint" for="sx-idle">空闲关闭（秒）</label>
                    <input class="input mono" id="sx-idle" type="number" min="60" max="3600" step="60"
                           x-model.number="sx.idleShutdown" aria-label="SearXNG 空闲关闭秒数">
                  </div>
                </div>
                <div class="field-hint err" x-show="sx.err.port" x-text="sx.err.port"></div>

                <div class="svc-mode-row">
                  <span class="field-hint">启动方式</span>
                  <div class="segmented" role="radiogroup" aria-label="SearXNG 启动方式">
                    <button type="button" role="radio" data-value="always"
                            :aria-checked="String(sx.startMode === 'always')" :class="{ active: sx.startMode === 'always' }"
                            @click="sx.startMode = 'always'">随应用启动</button>
                    <button type="button" role="radio" data-value="cold"
                            :aria-checked="String(sx.startMode === 'cold')" :class="{ active: sx.startMode === 'cold' }"
                            @click="sx.startMode = 'cold'">首次使用冷启动</button>
                    <button type="button" role="radio" data-value="manual"
                            :aria-checked="String(sx.startMode === 'manual')" :class="{ active: sx.startMode === 'manual' }"
                            @click="sx.startMode = 'manual'">仅手动</button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- TTS 卡：她说话（文字转语音） -->
        <div class="card svc-card svc-tts">
          <div class="field">
            <div class="field-label">
              <div class="field-title">她说话（文字转语音）</div>
              <div class="field-desc">本地 IndexTTS 薄壳与在线语音；按下面的模式选择合成来源，本机壳按需拉起、空闲自动关闭。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="svc-mode-row">
                  <span class="field-hint">合成模式</span>
                  <div class="segmented" role="radiogroup" aria-label="TTS 合成模式">
                    <button type="button" role="radio" data-value="auto"
                            :aria-checked="String(ttsMode === 'auto')" :class="{ active: ttsMode === 'auto' }"
                            @click="ttsMode = 'auto'">自动（在线优先）</button>
                    <button type="button" role="radio" data-value="local"
                            :aria-checked="String(ttsMode === 'local')" :class="{ active: ttsMode === 'local' }"
                            @click="ttsMode = 'local'">本机优先</button>
                    <button type="button" role="radio" data-value="online"
                            :aria-checked="String(ttsMode === 'online')" :class="{ active: ttsMode === 'online' }"
                            @click="ttsMode = 'online'">仅在线</button>
                    <button type="button" role="radio" data-value="system"
                            :aria-checked="String(ttsMode === 'system')" :class="{ active: ttsMode === 'system' }"
                            @click="ttsMode = 'system'">仅系统</button>
                  </div>
                </div>

                <div class="mini-row ttl-local-row">
                  <span class="badge tts-local-badge" :class="ttsBadgeClass" x-text="ttsBadgeText"></span>
                  <span class="field-hint" x-show="tts.pid != null" x-text="ttsPidText"></span>
                  <span class="field-hint svc-chain" x-show="ttsChainText" x-text="ttsChainText"></span>
                  <span class="svc-spacer"></span>
                  <button class="btn btn-sm" type="button" :disabled="busyService('tts','start')"
                          :class="tts.state === 'running' ? 'is-ready' : ''"
                          aria-label="启动 TTS 本机壳" @click="act('tts','start')" x-text="ttsStartBtnText"></button>
                  <button class="btn btn-sm" type="button" :disabled="busyService('tts','stop')"
                          aria-label="停止 TTS 本机壳" @click="act('tts','stop')">停止</button>
                  <button class="btn btn-sm" type="button" :disabled="busyService('tts','test')"
                          aria-label="测试 TTS" @click="act('tts','test')">测试</button>
                  <button class="btn btn-sm" type="button" :disabled="busyService('tts','open_log')"
                          aria-label="查看 TTS 日志" @click="act('tts','open_log')">查看日志</button>
                </div>

                <div class="field-hint err" x-show="tts.err.dir" x-text="tts.err.dir"></div>
                <div class="mini-row">
                  <input class="input mono" type="text" x-model="tts.shellDir"
                         placeholder="IndexTTS 安装目录" aria-label="TTS 安装目录">
                  <button class="btn btn-sm" type="button" aria-label="选择 TTS 目录" @click="pickDir('tts')">选择文件夹</button>
                  <button class="btn btn-sm" type="button" aria-label="打开 TTS 目录" @click="act('tts','open_dir')">打开</button>
                </div>

                <div class="field-hint err" x-show="tts.err.python" x-text="tts.err.python"></div>
                <input class="input mono" type="text" x-model="tts.shellPython"
                       placeholder="Python 路径" aria-label="TTS Python 路径">

                <div class="field-hint err" x-show="tts.err.script" x-text="tts.err.script"></div>
                <input class="input mono" type="text" x-model="tts.shellScript"
                       placeholder="启动脚本（tts_http_shell.py）" aria-label="TTS 启动脚本">

                <input class="input mono" type="text" x-model="tts.baseUrl"
                       placeholder="本机地址 http://127.0.0.1:9880/v1" aria-label="TTS 本机地址">

                <div class="field-inline">
                  <div class="svc-num-wrap">
                    <label class="field-hint">端口（来自地址）</label>
                    <input class="input mono" type="text" :value="ttsPortText" readonly aria-label="TTS 端口">
                  </div>
                  <div class="svc-num-wrap">
                    <label class="field-hint" for="tts-idle">空闲关闭（秒）</label>
                    <input class="input mono" id="tts-idle" type="number" min="60" max="3600" step="60"
                           x-model.number="tts.idleShutdown" aria-label="TTS 空闲关闭秒数">
                  </div>
                </div>

                <div class="svc-mode-row">
                  <span class="field-hint">本机壳启动方式</span>
                  <div class="segmented" role="radiogroup" aria-label="TTS 本机壳启动方式">
                    <button type="button" role="radio" data-value="always"
                            :aria-checked="String(tts.startMode === 'always')" :class="{ active: tts.startMode === 'always' }"
                            @click="tts.startMode = 'always'">随应用启动</button>
                    <button type="button" role="radio" data-value="cold"
                            :aria-checked="String(tts.startMode === 'cold')" :class="{ active: tts.startMode === 'cold' }"
                            @click="tts.startMode = 'cold'">首次使用冷启动</button>
                    <button type="button" role="radio" data-value="manual"
                            :aria-checked="String(tts.startMode === 'manual')" :class="{ active: tts.startMode === 'manual' }"
                            @click="tts.startMode = 'manual'">仅手动</button>
                  </div>
                </div>

                <!-- 在线小节：三家供应商链（契约 §5/§5d） -->
                <div class="svc-online">
                  <div class="svc-online-title-row">
                    <span class="svc-online-title">在线语音</span>
                    <span class="field-hint svc-price" x-text="activeVendorPrice"></span>
                  </div>

                  <div class="svc-vendor-row">
                    <label class="field-hint" for="tts-vendor">供应商</label>
                    <select id="tts-vendor" class="input" x-model="online.activeVendor" aria-label="在线语音供应商">
                      <template x-for="v in vendorOptions" :key="v.id">
                        <option :value="v.id" :class="{ 'svc-option-empty': v.empty }" x-text="v.label"></option>
                      </template>
                    </select>
                    <span class="badge svc-vendor-tag" :class="activeVendorTag === '付费' ? 'warning' : 'success'" x-text="activeVendorTag"></span>
                  </div>

                  <!-- DeepSeek -->
                  <template x-if="online.activeVendor === 'deepseek'">
                    <div class="svc-vendor-body">
                      <input class="input mono" type="password" x-model="activeVendorConf.api_key"
                             placeholder="api_key（留空 = 自动复用同 host 槽）" aria-label="DeepSeek 密钥">
                      <div class="svc-num-wrap">
                        <label class="field-hint" for="ds-voice">音色 voice_id</label>
                        <select id="ds-voice" class="input" x-model="activeVendorConf.voice_id" aria-label="DeepSeek 音色">
                          <option value="stella">stella</option>
                          <option value="tide">tide</option>
                        </select>
                      </div>
                      <div class="svc-num-wrap">
                        <label class="field-hint" for="ds-format">格式 format</label>
                        <select id="ds-format" class="input" x-model="activeVendorConf.format" aria-label="DeepSeek 音频格式">
                          <option value="wav">wav</option>
                          <option value="pcm">pcm</option>
                        </select>
                      </div>
                      <label class="svc-check">
                        <input type="checkbox" x-model="activeVendorConf.filter_markdown"> 过滤 Markdown（filter_markdown）
                      </label>
                      <div class="field-hint">按文档填写；本机当前 chat/memory 槽是 commandcode 密钥，对 api.deepseek.com 无效（401），这一级会显示未配置并自动落到硅基流动。</div>
                      <button class="btn btn-sm" type="button" :disabled="probeBusy['deepseek']"
                              aria-label="自检 DeepSeek" @click="probeVendor('deepseek')">自检</button>
                    </div>
                  </template>

                  <!-- 硅基流动 -->
                  <template x-if="online.activeVendor === 'siliconflow'">
                    <div class="svc-vendor-body">
                      <div class="svc-num-wrap">
                        <label class="field-hint" for="sf-model">模型</label>
                        <select id="sf-model" class="input" x-model="activeVendorConf.model" aria-label="硅基流动模型">
                          <option value="FunAudioLLM/CosyVoice2-0.5B">FunAudioLLM/CosyVoice2-0.5B（可用）</option>
                          <option value="fishaudio/fish-speech-1.5" disabled>fishaudio/fish-speech-1.5（403 私有，不可用）</option>
                        </select>
                      </div>
                      <div class="svc-num-wrap">
                        <label class="field-hint" for="sf-voice">音色</label>
                        <select id="sf-voice" class="input" x-model="activeVendorConf.voice" aria-label="硅基流动音色">
                          <template x-for="v in siliconVoices" :key="v.value">
                            <option :value="v.value" x-text="v.label"></option>
                          </template>
                        </select>
                      </div>
                      <div class="svc-num-wrap">
                        <label class="field-hint" for="sf-format">response_format</label>
                        <select id="sf-format" class="input" x-model="activeVendorConf.response_format" aria-label="硅基流动音频格式">
                          <option value="mp3">mp3</option>
                          <option value="wav">wav</option>
                        </select>
                      </div>
                      <div class="svc-inline-fields">
                        <div class="svc-num-wrap">
                          <label class="field-hint">speed</label>
                          <input class="input mono" type="number" step="0.1" min="0.5" max="2" x-model.number="activeVendorConf.speed" aria-label="语速 speed">
                        </div>
                        <div class="svc-num-wrap">
                          <label class="field-hint">gain</label>
                          <input class="input mono" type="number" step="1" min="0" max="10" x-model.number="activeVendorConf.gain" aria-label="增益 gain">
                        </div>
                        <div class="svc-num-wrap">
                          <label class="field-hint">sample_rate</label>
                          <input class="input mono" type="number" step="1000" min="8000" max="48000" x-model.number="activeVendorConf.sample_rate" aria-label="采样率 sample_rate">
                        </div>
                      </div>
                      <div class="field-hint">按文档填写；音色带模型前缀。</div>
                      <button class="btn btn-sm" type="button" :disabled="probeBusy['siliconflow']"
                              aria-label="自检 硅基流动" @click="probeVendor('siliconflow')">自检</button>
                    </div>
                  </template>

                  <!-- 火山引擎 -->
                  <template x-if="online.activeVendor === 'volcengine'">
                    <div class="svc-vendor-body">
                      <div class="svc-mode-row">
                        <span class="field-hint">鉴权方式</span>
                        <div class="segmented" role="radiogroup" aria-label="火山鉴权方式">
                          <button type="button" role="radio" data-value="api_key"
                                  :aria-checked="String(activeVendorConf.auth === 'api_key')" :class="{ active: activeVendorConf.auth === 'api_key' }"
                                  @click="activeVendorConf.auth = 'api_key'">api_key 单头</button>
                          <button type="button" role="radio" data-value="legacy"
                                  :aria-checked="String(activeVendorConf.auth === 'legacy')" :class="{ active: activeVendorConf.auth === 'legacy' }"
                                  @click="activeVendorConf.auth = 'legacy'">旧版 appid 套餐</button>
                        </div>
                      </div>
                      <template x-if="activeVendorConf.auth === 'api_key'">
                        <input class="input mono" type="password" x-model="activeVendorConf.api_key"
                               placeholder="X-Api-Key" aria-label="火山引擎 api_key">
                      </template>
                      <template x-if="activeVendorConf.auth === 'legacy'">
                        <div class="svc-inline-fields">
                          <div class="svc-num-wrap"><label class="field-hint">appid</label><input class="input mono" x-model="activeVendorConf.appid" aria-label="火山 appid"></div>
                          <div class="svc-num-wrap"><label class="field-hint">access_token</label><input class="input mono" type="password" x-model="activeVendorConf.access_token" aria-label="火山 access_token"></div>
                          <div class="svc-num-wrap"><label class="field-hint">cluster</label><input class="input mono" x-model="activeVendorConf.cluster" aria-label="火山 cluster"></div>
                          <div class="svc-num-wrap"><label class="field-hint">voice_type</label><input class="input mono" x-model="activeVendorConf.voice_type" aria-label="火山 voice_type"></div>
                        </div>
                      </template>
                      <div class="field-hint err" x-show="volcMissing.length" x-text="volcMissingText"></div>
                      <div class="field-hint">v3 只认 3.0 音色，v1 老音色只能走旧接口。</div>
                      <button class="btn btn-sm" type="button" :disabled="probeBusy['volcengine']"
                              aria-label="自检 火山引擎" @click="probeVendor('volcengine')">自检</button>
                    </div>
                  </template>
                </div>

                <!-- ASR 小节：听你说话（语音转文字） -->
                <div class="svc-asr">
                  <div class="svc-mode-row">
                    <span class="field-hint">听你说话（语音转文字）</span>
                    <span class="badge svc-asr-tag" :class="asr.paid ? 'warning' : 'success'" x-text="asrTagText"></span>
                  </div>
                  <div class="field-hint" x-text="asrModelText"></div>
                  <div class="field-hint" x-show="asrMonthlyText" x-text="asrMonthlyText"></div>
                  <div class="field-hint">免费优先，失败自动换下一个</div>
                  <div class="field-hint err" x-show="asr.error" x-text="asr.error"></div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>`;
    container.append(wrap);

    // 工具栏动作槽：保存（先 validate）+ 还原
    const slot = document.getElementById('settings-actions');
    if (!slot) return;
    const withData = (fn) => () => {
      const root = container.querySelector('[x-data="servicesPanel"]');
      const data = root && window.Alpine && Alpine.$data(root);
      if (!data) { _svcCtx.toast('面板还没准备好，稍后再试', 'error'); return; }
      fn(data);
    };
    const btnRevert = el('button', 'btn', { type: 'button', text: '还原' });
    const btnSave = el('button', 'btn btn-primary', { type: 'button', text: '保存' });
    btnRevert.addEventListener('click', withData((d) => d.revert()));
    btnSave.addEventListener('click', withData((d) => d.save()));
    slot.append(btnRevert, btnSave);
  },
});
