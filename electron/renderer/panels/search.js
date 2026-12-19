/* 面板：搜索与联网（07 章 / S 详设）——总闸默认关，隐私先导
   （Alpine 声明式范式迁移，三步模式同 model.js。行为等价说明：
   四个开关初始值沿用原判定（总闸 ===true、ddg !==false、bing/searx ===true），
   任意开关/输入 change 即全量 autoSave；Bing Key 脱敏（重构方案 0.2）：
   不回传明文只给 has_api_key，留空 = 保持不变；placeholder 为静态快照
   （原实现也只在构造时取一次）。 */
let _searchCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

// SearXNG 本机托管状态徽标（批A 2026-12-12）：与「本地服务」面板同一套 state 口径
const SX_STATE_TEXT = {
  not_started: '未启动', starting: '启动中', running: '运行中', stopped: '已关闭', failed: '启动失败',
};
const SX_STATE_BADGE = {
  not_started: 'neutral', starting: 'starting', running: 'success', stopped: 'neutral', failed: 'danger',
};

// 搜索源顺序（批B 2026-12-12）：中文名 + 默认顺序。
// 默认顺序 = config.py 桌面默认链（deepseek 首位）+ ddgs_news（新闻源默认停用，排 ddgs 后）；
// 未知/新源不在表里也能排（原样显示 raw name，不丢名字）。
const SRC_LABELS = {
  deepseek: 'DeepSeek 官方搜索',
  searxng: 'SearXNG（自托管）',
  ddgs: 'DDGS（DuckDuckGo 聚合）',
  ddgs_news: 'DDGS 新闻检索',
  ddg_html: 'DuckDuckGo HTML',
  bing_api: 'Bing API',
  bing_html: 'Bing 网页',
  baidu_html: '百度 网页',
};
const SRC_DEFAULT_ORDER = ['deepseek', 'searxng', 'ddgs', 'ddgs_news', 'ddg_html',
                           'bing_html', 'baidu_html', 'bing_api'];

document.addEventListener('alpine:init', () => {
  Alpine.data('searchPanel', () => ({
    master: false,
    confirmMode: 'once',
    ddgs: true,
    ddgsNews: false,
    ddgsBackend: '',
    ddgsProxy: '',
    ddg: true,
    bing: false,
    searx: false,
    bingKey: '',
    searxUrl: '',
    bingKeyPlaceholder: 'Bing API Key（选填）',
    // 2026-12-10 DeepSeek 官方搜索源 + 首源一键切换
    ds: false,
    dsKey: '',
    dsKeyPlaceholder: 'DeepSeek API Key（sk- 开头）',
    dsCount: 10,
    dsNeedContent: false,
    // 搜索源顺序（批B）：完整顺序（含停用源，保留位置）；替换原「首选搜索源」下拉
    order: [],
    miscEnabled: {},        // 没做开关的源（bing_html / baidu_html / 未知源）的启用态快照
    chain: [],              // 后端 chain_status 回报的生效链（search.order）
    dragIndex: null,
    dragOverIndex: null,
    // SearXNG 本机托管（2026-12-12 批A）：状态来自 local_service / searxng_local_state，
    // 与「本地服务」面板共用同一套后端动作，不另造一套
    sxHost: { state: 'not_started', pid: null, url: '', port: null, detail: '', startMode: '', idleShutdown: 0 },
    sxDir: '',
    sxBusy: {},

    init() {
      const s = _searchCtx.settings?.search || {};
      const providers = s.providers || {};
      const ddgsP = providers.ddgs || {};
      const ddgsN = providers.ddgs_news || {};
      const ddg = providers.ddg_html || {};
      const bing = providers.bing_api || {};
      const searx = providers.searxng || {};
      const dsP = providers.deepseek || {};
      this.master = s.enabled === true;
      // N5（2026-10-06）：确认档读 settings 真值（once=开启即授权 / every=每次联网前
      // 弹窗确认，语义以 config.py 与 S 详设 §2.6 为准）；缺省/坏值一律回落 once
      this.confirmMode = s.confirm_mode === 'every' ? 'every' : 'once';
      this.ddgs = ddgsP.enabled !== false;
      this.ddgsNews = ddgsN.enabled === true;
      this.ddgsBackend = ddgsP.backend || '';
      this.ddgsProxy = ddgsP.proxy || '';
      this.ddg = ddg.enabled !== false;
      this.bing = bing.enabled === true;
      this.searx = searx.enabled === true;
      this.searxUrl = searx.url || '';
      // Bing Key 脱敏（重构方案 0.2）：不回传明文，只给 has_api_key；留空 = 保持不变
      this.bingKeyPlaceholder = bing.has_api_key ? '已配置（留空 = 保持不变）' : 'Bing API Key（选填）';
      // DeepSeek 源（同样走脱敏副本：只知有没有 key，不拿明文）
      this.ds = dsP.enabled === true;
      this.dsKeyPlaceholder = dsP.has_api_key
        ? '已配置（留空 = 保持不变）' : 'DeepSeek API Key（sk- 开头）';
      this.dsCount = Number(dsP.count) >= 1 && Number(dsP.count) <= 50
        ? Number(dsP.count) : 10;
      this.dsNeedContent = dsP.need_content === true;
      // 搜索源顺序（批B）：按库里 provider_order 原序，缺的已知源按默认顺序追加到末尾
      // （不丢停用源、不改用户已有位置），用户配置过的未知源也原样保留 → 不丢名字
      const rawOrder = Array.isArray(s.provider_order)
        ? s.provider_order.filter((n) => typeof n === 'string' && n.trim())
        : [];
      const merged = [];
      for (const n of rawOrder) if (!merged.includes(n)) merged.push(n);
      for (const n of SRC_DEFAULT_ORDER) if (!merged.includes(n)) merged.push(n);
      this.order = merged;
      // 没有开关可点的源（bing_html / baidu_html / 未知新源）：启用态取快照
      const misc = {};
      for (const n of merged) {
        if (['deepseek', 'searxng', 'ddgs', 'ddgs_news', 'ddg_html', 'bing_api'].includes(n)) continue;
        misc[n] = (providers[n] || {}).enabled !== false;
      }
      this.miscEnabled = misc;
      // 本机托管卡：目录与实际地址都以后端为准（状态帧回来再覆盖地址/端口）
      this.sxDir = String(searx.dir || '');

      _searchCtx.onMessage((msg) => {
        if (!msg) return;
        if (msg.type === 'settings_saved') {
          _searchCtx.toast('搜索设置已保存', 'success');
          // 保存后让后端按新顺序重算生效链（停用源、裁剪模式都由后端说了算）
          if (typeof _searchCtx.api.sendWS === 'function') _searchCtx.api.sendWS('get_chain_status', {});
        }
        if (msg.type === 'search_source_tested') {
          const p = msg.payload || {};
          _searchCtx.toast(`${p.name}：${p.message || ''}`, p.ok ? 'success' : 'error');
        }
        // 生效链回报：只读展示，前端不自己算（真正跑的是后端 _chain）
        if (msg.type === 'chain_status') {
          const order = ((msg.payload || {}).search || {}).order;
          if (Array.isArray(order)) this.chain = order.slice();
        }
        // 状态广播（监督者回调推送）与动作回执：两者都可能带 state/url/port
        if (msg.type === 'searxng_local_state') this.fillSx(msg.payload);
        if (msg.type === 'local_service_result') {
          const p = msg.payload || msg;   // 兼容两种下发布局：{payload:{...}} 或扁平
          if (!p || p.service !== 'searxng') return;
          this.fillSx(p);
          this.sxToast(p);
        }
      });
      // 进面板即拉一次真实状态（徽标/地址/端口不用等用户点按钮）+ 当前生效链
      if (typeof _searchCtx.api.sendWS === 'function') {
        _searchCtx.api.sendWS('local_service', { service: 'searxng', action: 'status', payload: {} });
        _searchCtx.api.sendWS('get_chain_status', {});
      }
    },

    // ---- 搜索源顺序（批B）：显示名 / 启用态 / 拖动 + 上下移 / 恢复默认 ----
    srcLabel(name) { return SRC_LABELS[name] || name; },

    // 启用态：有开关的源读实时开关值（和上面卡片永远一致），没开关的读快照
    srcEnabled(name) {
      if (name === 'deepseek') return this.ds === true;
      if (name === 'searxng') return this.searx === true;
      if (name === 'ddgs') return this.ddgs !== false;
      if (name === 'ddgs_news') return this.ddgsNews === true;
      if (name === 'ddg_html') return this.ddg !== false;
      if (name === 'bing_api') return this.bing === true;
      return this.miscEnabled[name] === true;
    },

    // 生效链预览：以后端回报为准；还没回报时按「顺序 + 启用态」本地预演（含裁剪不确定项不猜）
    get chainPreviewNames() {
      if (this.chain.length) return this.chain;
      return this.order.filter((n) => this.srcEnabled(n) && SRC_LABELS[n]);
    },
    get chainPreviewText() {
      const names = this.chainPreviewNames;
      return names.length ? names.join(' → ') : '（当前没有启用的搜索源）';
    },

    moveTo(from, to) {
      if (from === to || from < 0 || to < 0 || from >= this.order.length || to >= this.order.length) return;
      const arr = this.order.slice();
      const [item] = arr.splice(from, 1);
      arr.splice(to, 0, item);
      this.order = arr;
      this.autoSave();
    },
    moveUp(i) { this.moveTo(i, i - 1); },
    moveDown(i) { this.moveTo(i, i + 1); },
    restoreOrder() {
      this.order = SRC_DEFAULT_ORDER.slice();
      this.autoSave();
      _searchCtx.toast('已恢复默认顺序', 'success');
    },
    dragStart(i, ev) {
      this.dragIndex = i;
      try {
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', String(i));
      } catch { /* 老环境没有 dataTransfer */ }
    },
    dragOver(i) { this.dragOverIndex = i; },
    dropAt(i) {
      const from = this.dragIndex;
      this.dragIndex = null;
      this.dragOverIndex = null;
      if (from == null) return;
      this.moveTo(from, i);
    },
    dragEnd() { this.dragIndex = null; this.dragOverIndex = null; },

    autoSave() {
      const bingEntry = { enabled: this.bing };
      if (String(this.bingKey).trim()) bingEntry.api_key = String(this.bingKey).trim(); // 留空=保持原值
      const ddgsEntry = { enabled: this.ddgs };
      if (String(this.ddgsBackend).trim()) ddgsEntry.backend = String(this.ddgsBackend).trim(); // 留空=默认 yahoo,duckduckgo
      // proxy 与 backend 不同：必须每次都回写（含空串），否则用户清空输入后
      // 旧代理值清不掉、切不回直连（_restore_secrets 只处理密钥字段）。
      ddgsEntry.proxy = String(this.ddgsProxy).trim();
      const dsEntry = {
        enabled: this.ds,
        count: Number(this.dsCount) >= 1 && Number(this.dsCount) <= 50 ? Number(this.dsCount) : 10,
        need_content: this.dsNeedContent === true,
      };
      // 空串 = 保持原 Key（后端 _restore_secrets 按同一口径处理）
      if (String(this.dsKey).trim()) dsEntry.api_key = String(this.dsKey).trim();
      _searchCtx.api.saveSettings({ search: {
        enabled: this.master,
        confirm_mode: this.confirmMode,
        provider_order: this.order.slice(),   // 完整顺序（含停用源，保留位置）
        providers: {
          ddgs: ddgsEntry,
          ddgs_news: { enabled: this.ddgsNews },
          ddg_html: { enabled: this.ddg },
          bing_api: bingEntry,
          searxng: { enabled: this.searx, url: String(this.searxUrl).trim() },
          deepseek: dsEntry,
        },
      }});
    },

    testSource(name) {
      if (typeof _searchCtx.api.sendWS !== 'function') return;
      _searchCtx.toast(`正在测试 ${name}…`);
      _searchCtx.api.sendWS('search_test_source', { name });
    },

    // ---- SearXNG 本机托管卡（批A）：状态合并 / 启停 / 目录 ----
    get sxBadgeText() { return SX_STATE_TEXT[this.sxHost.state] || SX_STATE_TEXT.not_started; },
    get sxBadgeClass() { return SX_STATE_BADGE[this.sxHost.state] || SX_STATE_BADGE.not_started; },
    // 实际地址/端口：以后端 state_payload 为准（未启动也给出配置里的地址）
    get sxAddr() {
      const url = String(this.sxHost.url || '').trim();
      if (url) return url;
      const port = Number(this.sxHost.port);
      return port >= 1024 && port <= 65535 ? `http://127.0.0.1:${port}` : '';
    },
    get sxStartText() {
      if (this.sxHost.state === 'starting') return '启动中…';
      if (this.sxHost.state === 'running') return '已就绪';
      return '启动';
    },
    get sxBusyStart() { return !!this.sxBusy.start; },
    get sxBusyStop() { return !!this.sxBusy.stop; },
    get sxBusyTest() { return !!this.sxBusy.test; },
    get sxBusyLog() { return !!this.sxBusy.open_log; },

    // 状态合并：出现的字段才覆盖（缺字段不炸），与 services.js 的 fillSnapshot 同口径
    fillSx(p) {
      if (!p) return;
      const s = this.sxHost;
      if (typeof p.state === 'string' && p.state) s.state = p.state;
      if ('pid' in p) s.pid = p.pid == null ? null : Number(p.pid);
      if (typeof p.url === 'string') s.url = p.url;
      if ('port' in p && p.port != null) s.port = Number(p.port) || null;
      if (typeof p.detail === 'string') s.detail = p.detail;
      if (typeof p.start_mode === 'string' && p.start_mode) s.startMode = p.start_mode;
      if ('idle_shutdown_s' in p && p.idle_shutdown_s != null) s.idleShutdown = Number(p.idle_shutdown_s) || 0;
      // 用户正在输入的目录不被状态帧覆盖（只有输入框空着才回填后端生效目录）
      if (typeof p.dir === 'string' && p.dir && !String(this.sxDir || '').trim()) this.sxDir = p.dir;
      // 本机实例跑起来且用户没填地址 → 自动填实际地址（127.0.0.1:8888 之类），无需手抄端口
      if (s.state === 'running' && typeof p.url === 'string' && p.url
          && !String(this.searxUrl || '').trim()) {
        this.searxUrl = p.url;
        if (_searchCtx.api && typeof _searchCtx.api.saveSettings === 'function') {
          _searchCtx.api.saveSettings({ search: { providers: { searxng: { url: p.url } } } });
        }
      }
    },

    sxToast(p) {
      const ok = p.ok === true;
      const detail = p.detail || '';
      const text = {
        start: ok ? 'SearXNG 已启动' : `启动失败${detail ? '：' + detail : ''}`,
        stop: ok ? 'SearXNG 已停止' : `停止失败${detail ? '：' + detail : ''}`,
        test: ok ? 'SearXNG 测试通过' : `测试失败${detail ? '：' + detail : ''}`,
        open_log: ok ? '已打开日志' : `打开日志失败${detail ? '：' + detail : ''}`,
        open_dir: ok ? '已打开目录' : `打开目录失败${detail ? '：' + detail : ''}`,
      }[p.action];
      if (!text) return;
      _searchCtx.toast(text, ok ? 'success' : 'error');
    },

    sxAct(action) {
      if (this.sxBusy[action]) return;
      if (typeof _searchCtx.api.sendWS !== 'function') return;
      this.sxBusy[action] = true;
      _searchCtx.api.sendWS('local_service', { service: 'searxng', action, payload: {} });
      setTimeout(() => { this.sxBusy[action] = false; }, 800);
    },

    // 选择文件夹：走 main 进程目录对话框（pick-directory IPC）；取消 = 不改动
    async pickSxDir() {
      const api = _searchCtx.api;
      if (!api || typeof api.pickDirectory !== 'function') {
        _searchCtx.toast('当前环境无法弹出目录选择框，请直接手动填写路径', 'warning');
        return;
      }
      let picked = null;
      try { picked = await api.pickDirectory(); } catch { picked = null; }
      if (!picked) return;
      this.sxDir = String(picked);
      this.saveSxDir();   // 选完即落库，不留「选了但没保存」的坑
    },

    saveSxDir() {
      const api = _searchCtx.api;
      if (!api || typeof api.saveSettings !== 'function') return;
      api.saveSettings({ search: { providers: { searxng: { dir: String(this.sxDir || '').trim() } } } });
    },

    // 「端口 / 启动方式 / 空闲关闭 → 完整设置」：跳「搜索与联网 → SearXNG 本机托管」
    // （批B：services 面板不再进导航，它按 section 挂在两个 hub 里；同一套状态，不复制表单）
    get hasServicePanel() {
      return typeof PanelRegistry !== 'undefined' && PanelRegistry.all().some((p) => p.id === 'services');
    },

    openServicePanel() {
      if (typeof window.__activatePanel === 'function') window.__activatePanel('services.searxng');
    },
  }));
});

PanelRegistry.register({
  id: 'search',
  group: '系统',
  title: '搜索与联网',
  desc: '让她能查资料、读网页正文。开启后，搜索词和要读的网址会发往对应服务；关闭时她不会发起任何联网请求。',
  icon: ICONS.search,
  layer: 'basic',
  keywords: ['搜索', '联网', '网页', '查资料', '引擎', '隐私', '确认', '授权', 'DDGS', 'DuckDuckGo', 'Bing', 'SearXNG'],

  render(container, ctx) {
    _searchCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="searchPanel">
        <!-- SearXNG 本机托管（2026-12-12 批A）：不用自己装，这里一键拉起/停止；
             状态与「本地服务」面板共用 local_service + searxng_local_state -->
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">SearXNG 本机托管（可选，隐私搜索）</div>
              <div class="field-desc">一键拉起装在本机的 SearXNG，搜索词不经过第三方；需要时才启动，空闲自动关。启动后地址自动是 127.0.0.1:8888，下面「SearXNG」源打开开关即可用。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="mini-row">
                  <span class="badge tts-local-badge" :class="sxBadgeClass" x-text="sxBadgeText" id="search-sx-badge"></span>
                  <span class="field-hint mono" x-show="sxAddr" x-text="sxAddr" id="search-sx-addr"></span>
                  <span class="field-hint" x-show="sxHost.pid != null" x-text="'pid ' + sxHost.pid"></span>
                  <span class="svc-spacer"></span>
                  <button class="btn btn-sm" type="button" :disabled="sxBusyStart || sxHost.state === 'running'"
                          :class="sxHost.state === 'running' ? 'is-ready' : ''"
                          aria-label="启动本机 SearXNG" @click="sxAct('start')" x-text="sxStartText"></button>
                  <button class="btn btn-sm" type="button" :disabled="sxBusyStop || sxHost.state === 'not_started'"
                          aria-label="停止本机 SearXNG" @click="sxAct('stop')">停止</button>
                  <button class="btn btn-sm" type="button" :disabled="sxBusyTest"
                          aria-label="测试本机 SearXNG" @click="sxAct('test')">测试</button>
                  <button class="btn btn-sm" type="button" :disabled="sxBusyLog"
                          aria-label="查看 SearXNG 日志" @click="sxAct('open_log')">查看日志</button>
                </div>
                <div class="field-hint err" x-show="sxHost.detail" x-text="sxHost.detail"></div>
                <div class="mini-row">
                  <input class="input mono" type="text" x-model="sxDir"
                         placeholder="安装目录（留空用默认目录）" aria-label="SearXNG 安装目录"
                         id="search-sx-dir" @change="saveSxDir()">
                  <button class="btn btn-sm" type="button" aria-label="选择 SearXNG 安装目录"
                          id="search-sx-pick" @click="pickSxDir()">选择文件夹</button>
                  <button class="btn btn-sm" type="button" aria-label="打开 SearXNG 安装目录"
                          @click="sxAct('open_dir')">打开目录</button>
                </div>
                <div class="mini-row" x-show="hasServicePanel">
                  <span class="field-hint" x-show="sxHost.startMode"
                        x-text="'启动方式：' + ({always:'随应用启动', cold:'首次使用冷启动', manual:'仅手动'}[sxHost.startMode] || sxHost.startMode) + (sxHost.idleShutdown ? ' · 空闲 ' + sxHost.idleShutdown + ' 秒关闭' : '')"></span>
                  <span class="svc-spacer"></span>
                  <button class="btn btn-sm" type="button" aria-label="打开本地服务完整设置"
                          id="search-sx-full" @click="openServicePanel()">端口 / 启动方式 / 空闲关闭 → 完整设置</button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">联网总闸</div>
              <div class="field-desc">关闭时她不会发起任何搜索或抓取；开启即视为授权联网（可在设置里随时关闭）。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: master }" role="switch"
                        aria-label="联网总闸"
                        :aria-checked="String(master)" @click="master = !master; autoSave()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">联网确认档</div>
              <div class="field-desc">每次联网（搜索/读网页）前要不要再问过你：开启总闸即视为授权，后续免问；或每次联网都弹窗确认，你点了同意才查。她自己主动查资料时同样遵守。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width">
                <select class="select" x-model="confirmMode" @change="autoSave()">
                  <option value="once">once · 开启总闸即授权（后续免问）</option>
                  <option value="every">every · 每次联网前弹窗确认</option>
                </select>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">数据去向说明</div>
              <div class="field-desc">搜索词发给搜索源（默认 Yahoo/DuckDuckGo，经 ddgs 库聚合）；网页正文经 r.jina.ai 转成文本。抓到的正文只在内存里短暂缓存，不落盘。</div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">搜索源顺序（从上到下优先）</div>
              <div class="field-desc">先问谁、后问谁由你排：上一个源失败/没配 Key 才换下一个。拖动行或点 ↑/↓ 即可，改完立刻生效（无需重启）。停用的源也留在原位，重新打开开关还在原来的次序上。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="src-order-list" id="src-order-list">
                  <template x-for="(name, i) in order" :key="name">
                    <div class="src-order-row" :data-src="name" draggable="true"
                         :class="{ dragging: dragIndex === i, 'drag-over': dragOverIndex === i }"
                         @dragstart="dragStart(i, $event)" @dragover.prevent="dragOver(i, $event)"
                         @drop.prevent="dropAt(i)" @dragend="dragEnd()">
                      <span class="src-order-handle" aria-hidden="true">≡</span>
                      <span class="src-order-rank" x-text="i + 1"></span>
                      <span class="src-order-name" x-text="srcLabel(name)"></span>
                      <span class="badge" :class="srcEnabled(name) ? 'success' : 'neutral'"
                            x-text="srcEnabled(name) ? '启用' : '停用'"></span>
                      <span class="svc-spacer"></span>
                      <button class="btn btn-sm" type="button" :disabled="i === 0"
                              :aria-label="'上移 ' + srcLabel(name)" :data-act="'up:' + name"
                              @click="moveUp(i)">↑</button>
                      <button class="btn btn-sm" type="button" :disabled="i === order.length - 1"
                              :aria-label="'下移 ' + srcLabel(name)" :data-act="'down:' + name"
                              @click="moveDown(i)">↓</button>
                    </div>
                  </template>
                </div>
                <div class="mini-row">
                  <span class="field-hint">生效链（后端回报）：</span>
                  <span class="field-hint mono" id="src-chain-preview" x-text="chainPreviewText"></span>
                  <span class="svc-spacer"></span>
                  <button class="btn btn-sm" type="button" id="src-order-reset"
                          aria-label="恢复默认搜索源顺序" @click="restoreOrder()">恢复默认顺序</button>
                </div>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">DeepSeek 搜索（官方 API，需 Key）</div>
              <div class="field-desc">走 api.deepseek.com 的检索接口，返回按相关度重排的结果，可一次拿到摘要或正文。计费按成功请求算（Search 约 5 元/1000 次）。Key 存本地且只在本机可解，界面上不回显明文。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="field-inline">
                  <div class="field-control auto-width align-center">
                    <button type="button" class="switch" :class="{ on: ds }" role="switch"
                            aria-label="DeepSeek 搜索源"
                            :aria-checked="String(ds)" @click="ds = !ds; autoSave()"></button>
                  </div>
                  <button class="input" @click="testSource('deepseek')">测试</button>
                  <span class="field-desc" x-text="'取回条数 ' + dsCount + ' 条'"></span>
                </div>
                <input class="input" type="password" x-model="dsKey" aria-label="DeepSeek API Key" :placeholder="dsKeyPlaceholder" @change="autoSave()">
                <div class="field-inline">
                  <input class="input" type="number" min="1" max="50" step="1" x-model="dsCount" aria-label="DeepSeek 取回条数" style="max-width:120px" @change="autoSave()">
                  <div class="field-control auto-width align-center">
                    <button type="button" class="switch" :class="{ on: dsNeedContent }" role="switch"
                            aria-label="搜索结果取正文"
                            :aria-checked="String(dsNeedContent)" @click="dsNeedContent = !dsNeedContent; autoSave()"></button>
                  </div>
                  <span class="field-desc">同时取正文（更准也更慢，按 Fetch 计费另算）</span>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">DDGS（默认源，无需 Key）</div>
              <div class="field-desc">聚合 Yahoo/DuckDuckGo 多引擎，失败自动换引擎；"最新/新闻"类问题自动只看一周内。ddgs 库不读系统代理，直连不通或总被限流时在下面填本机代理地址。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="field-inline">
                  <div class="field-control auto-width align-center">
                    <button type="button" class="switch" :class="{ on: ddgs }" role="switch"
                            aria-label="DDGS 搜索源"
                            :aria-checked="String(ddgs)" @click="ddgs = !ddgs; autoSave()"></button>
                  </div>
                  <button class="input" @click="testSource('ddgs')">测试</button>
                </div>
                <input class="input" type="text" x-model="ddgsBackend" placeholder="检索引擎，默认 yahoo,duckduckgo" @change="autoSave()">
                <input class="input" type="text" x-model="ddgsProxy" placeholder="代理（选填），例如 http://127.0.0.1:7897，留空=直连" @change="autoSave()">
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">DDGS 新闻检索（可选）</div>
              <div class="field-desc">只搜新闻站并按时间过滤（默认一周内）；想让她查时事更快，可在 config 里把它排到 DDGS 前面。</div>
            </div>
            <div class="field-control">
              <div class="field-inline">
                <div class="field-control auto-width align-center">
                  <button type="button" class="switch" :class="{ on: ddgsNews }" role="switch"
                          aria-label="DDGS 新闻检索"
                          :aria-checked="String(ddgsNews)" @click="ddgsNews = !ddgsNews; autoSave()"></button>
                </div>
                <button class="input" @click="testSource('ddgs_news')">测试</button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">DuckDuckGo HTML（后备源，无需 Key）</div>
            </div>
            <div class="field-control">
              <div class="field-inline">
                <div class="field-control auto-width align-center">
                  <button type="button" class="switch" :class="{ on: ddg }" role="switch"
                          aria-label="DuckDuckGo HTML 后备源"
                          :aria-checked="String(ddg)" @click="ddg = !ddg; autoSave()"></button>
                </div>
                <button class="input" @click="testSource('ddg_html')">测试</button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">SearXNG（自托管，隐私友好）</div>
              <div class="field-desc">使用 SearXNG：本机托管时地址自动填 127.0.0.1:8888（上方卡片一键启停，不用自己装）；也可以填局域网 / 远程实例地址（如 http://192.168.1.10:8888）。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="field-inline">
                  <div class="field-control auto-width align-center">
                    <button type="button" class="switch" :class="{ on: searx }" role="switch"
                            aria-label="SearXNG 搜索源"
                            :aria-checked="String(searx)" @click="searx = !searx; autoSave()"></button>
                  </div>
                  <button class="input" @click="testSource('searxng')">测试</button>
                </div>
                <input class="input" type="text" x-model="searxUrl" placeholder="例如 http://127.0.0.1:8888" @change="autoSave()">
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">Bing API（需单独申请 Key）</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="field-inline">
                  <div class="field-control auto-width align-center">
                    <button type="button" class="switch" :class="{ on: bing }" role="switch"
                            aria-label="Bing API 搜索源"
                            :aria-checked="String(bing)" @click="bing = !bing; autoSave()"></button>
                  </div>
                  <button class="input" @click="testSource('bing_api')">测试</button>
                </div>
                <input class="input" type="password" x-model="bingKey" :placeholder="bingKeyPlaceholder" @change="autoSave()">
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">搜索规则</div>
              <div class="field-desc">源失败会自动换下一个源；同一句话 1 小时内重复查走缓存不再联网；每分钟最多查 10 次。</div>
            </div>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});

