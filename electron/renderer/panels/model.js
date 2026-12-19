/* 面板：模型（分工说明 / 聊天主力 / 后台杂务小模型 / 嵌入模型 / 模型设置预设）。
   生成参数（温度等）在「她的性格」面板维护，避免两处打架。
   ── Alpine 声明式范式（重构方案 3.3.3）──
   ① alpine:init 里 Alpine.data() 注册组件 ② render() 注入 x-data 模板
   ③ settings.js activate() 已统一 initTree。
   密钥脱敏（重构方案 0.2）：后端只回 has_api_key，留空 = 保持不变。
   模型分工（2026-09-09 定案）：主力=聊天回复；杂务小模型=事件摘要/记忆精选/
   情绪判定（建议配便宜模型，未配则用主力执行——面板明示，不再无声回落）。
   2026-09-10 增补：每卡「获取模型」（/models、/api/tags 拉名字进 datalist）/
   每卡独立「测试连接」（chat|memory|embedding）/ 模型设置预设（存当前三卡
   provider/model/url，不含密钥）/ GLM（智谱）来源。后端保存后回推 settings，
   本面板监听 settings 消息回填（settings.js 只在首帧重渲染）。
   2026-10-01 增补：①顶部未配提示条——models.memory.model 为空（杂务跟随
   主力代跑）时明示，呼应后端 memory_configured 同口径；②「用量构成」区——
   主回复 vs 杂务平面分组汇总，数据源 get_stats → stats.planes（后端就地聚合
   call_log 按 purpose 折两平面，窗口沿用今日/本月本地日口径），纯展示零新
   控件，planes 缺失（旧后端/预览环境）出空态文案。
    2026-10-11 增补：每卡「走系统代理」开关——network.chat/memory/embedding_via_proxy，
    默认直连（绕开 Clash MITM 自签证书问题），保存即生效（后端丢旧连接池重建，无需重启）。 */
let _modelCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

// 模型候选下拉（2026-12-07）：原生 datalist 在模型多时只能看到弹层里那一截、
// 拉取后的 showPicker 又常因用户手势过期打不开——改成自绘下拉：显式开合、
// 列表可滚动、支持关键词筛选，输入框仍可手填任意模型名。
// target = chat|memory|embedding；modelExpr = Alpine 模型字段；phExpr = 占位符表达式。
function _modelCombo(target, modelExpr, phExpr) {
  return `
    <div class="combo" @click.outside="picking.${target} = false">
      <div class="combo-input">
        <input class="input" type="text" id="mi-${target}" x-model="${modelExpr}" :placeholder="${phExpr}">
        <button type="button" class="combo-toggle" @click="togglePick('${target}')"
                :aria-expanded="String(picking.${target})" aria-label="选择已拉取的模型"
                title="选择已拉取的模型"><svg viewBox="0 0 10 6" width="10" height="6" fill="none"
                stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M1 1l4 4 4-4"/></svg></button>
      </div>
      <div class="combo-pop" x-show="picking.${target}" style="display:none;">
        <input class="input combo-filter" type="text" x-model="filterQ.${target}" placeholder="输入关键词筛选模型">
        <div class="combo-list">
          <template x-for="m in filteredModels('${target}')" :key="m">
            <button type="button" class="combo-item" :class="{ active: m === ${modelExpr} }"
                    @click="chooseModel('${target}', m)" x-text="m"></button>
          </template>
          <div class="combo-empty" x-show="modelsOf('${target}').length === 0">还没有拉取到模型——先点「获取模型」</div>
          <div class="combo-empty"
               x-show="modelsOf('${target}').length > 0 && filteredModels('${target}').length === 0">没有匹配的模型名</div>
        </div>
      </div>
    </div>`;
}

document.addEventListener('alpine:init', () => {
  Alpine.data('modelPanel', () => ({
    provider: 'deepseek',
    model: '',
    url: '',
    keyInput: '',
    hasKey: false,

    memProvider: 'deepseek',
    memModel: '',
    memUrl: '',
    memKeyInput: '',
    memHasKey: false,

    embProvider: 'keyword',
    embModel: '',
    embUrl: '',
    embKeyInput: '',
    embHasKey: false,

    // 分卡代理开关（2026-10-11）：每卡模型请求是否走系统代理，默认直连；
    // 本地端点恒直连、搜索/抓取恒走代理，均不受这三个开关影响。
    chatProxy: false,
    memProxy: false,
    embProxy: false,

    // 每卡交互状态（target = chat | memory | embedding）。
    // 布尔键必须显式初始化为 false：Alpine 3.17 对 :disabled="obj.key"（undefined）
    // 会设置 disabled 属性 → 按钮出生即禁用且永远点不了（2026-09-10 实测教训）
    chatModels: [], memModels: [], embModels: [], // 获取模型 → 下拉候选
    fetching: { chat: false, memory: false, embedding: false },
    testing: { chat: false, memory: false, embedding: false },
    hints: {},      // target → 结果文案
    hintOk: {},     // target → true/false/null
    // 自绘模型下拉（2026-12-07）：开合态 + 每张卡独立的筛选词
    picking: { chat: false, memory: false, embedding: false },
    filterQ: { chat: '', memory: '', embedding: '' },

    // 模型设置预设
    presetName: '',
    presets: [],
    health: null,   // 健康巡检快照（get_model_health / model_health 推送）
    planes: null,   // 用量分组（get_stats → stats.planes）：今日/本月 × 主回复/杂务

    // ── 导入 API 配置（2026-12-13 批C）──
    // 只导模型三槽；解析在后台做（后端 api_config_import.parse_api_config），
    // 前端只拿脱敏预览（key_mask），确认后走本面板既有 saveSettings 保存。
    importOpen: false,
    importText: '',
    importFileName: '',
    importError: '',
    importBusy: false,
    importPreview: null,   // {ok, shape, items, warnings}
    importPick: {},        // index → { slot: 'chat'|'memory'|'embedding'|'', checked: bool }
    importPendingLabel: '', // 确认导入时选了哪些槽（回执前用于文案，可选）

    init() {
      this.fill(_modelCtx.settings);
      // 健康巡检状态（09-11，P69）：打开面板即拉一次；降级推送由 chat.js 全局处理
      // 用量构成（2026-10-01）：同一时机拉一次全局统计（应答带 planes 分组）
      if (typeof _modelCtx.api.sendWS === 'function') {
        _modelCtx.api.sendWS('get_model_health', {});
        _modelCtx.api.sendWS('get_stats', {});
      }
      _modelCtx.onMessage((msg) => {
        if (msg.type === 'model_test') {
          const t = msg.payload.target || 'chat';
          this.testing[t] = false;
          this.hints[t] = msg.payload.message;
          this.hintOk[t] = !!msg.payload.ok;
        }
        if (msg.type === 'model_health') this.health = msg.payload;
        if (msg.type === 'stats') this.planes = (msg.payload && msg.payload.planes) || null;
        if (msg.type === 'settings_saved') _modelCtx.toast('模型设置已保存', 'success');
        // 保存/应用预设后后端回推新快照，原地回填（不整体重渲染，免打断输入）
        if (msg.type === 'settings') this.fill(msg.payload);
        if (msg.type === 'models_list') {
          const t = msg.payload.target;
          this.fetching[t] = false;
          const list = msg.payload.models || [];
          if (t === 'chat') this.chatModels = list;
          if (t === 'memory') this.memModels = list;
          if (t === 'embedding') this.embModels = list;
          if (!msg.payload.ok) {
            this.hints[t] = msg.payload.message || '获取模型列表失败';
            this.hintOk[t] = false;
          } else {
            // P73：成功也要可见——原实现静默填 datalist，用户视角就是"点了没反应"
            this.hints[t] = `已拉到 ${list.length} 个模型——点输入框右侧 ▾ 选择（可筛选）`;
            this.hintOk[t] = true;
            // 顺手把自绘下拉弹开（自家 DOM，不再依赖浏览器手势时限）
            this.filterQ[t] = '';
            this.picking[t] = true;
          }
        }
        // 旧后端不认识 list_models/test_model 等新消息时回 error(unknown_type)：
        // 别让按钮装死，把原因写出来
        if (msg.type === 'error' && msg.payload?.code === 'unknown_type') {
          for (const t of ['chat', 'memory', 'embedding']) {
            if (this.fetching[t] || this.testing[t]) {
              this.fetching[t] = false;
              this.testing[t] = false;
              this.hints[t] = '后端不认识这个操作——请完全退出可栗并重新启动（后端有更新）';
              this.hintOk[t] = false;
            }
          }
        }
        if (msg.type === 'model_preset_saved') {
          _modelCtx.toast(msg.payload.ok ? `预设「${msg.payload.name}」已保存` : (msg.payload.message || '保存失败'),
            msg.payload.ok ? 'success' : 'error');
        }
        if (msg.type === 'model_preset_applied') {
          _modelCtx.toast(msg.payload.ok ? `已切换到预设「${msg.payload.name}」` : (msg.payload.message || '应用失败'),
            msg.payload.ok ? 'success' : 'error');
        }
        if (msg.type === 'model_preset_deleted') {
          _modelCtx.toast(`预设「${msg.payload.name}」已删除`, 'success');
        }
        if (msg.type === 'api_config_import') {
          this.importBusy = false;
          this.applyImportPreview(msg.payload || {});
        }
        if (msg.type === 'api_config_applied') {
          this.importBusy = false;
          const pl = msg.payload || {};
          if (pl.ok) {
            const label = (pl.slots || []).map((s) => this.importSlotLabel(s)).join(' / ');
            _modelCtx.toast(`已导入 ${label}，重启后端生效`, 'success');
            // 导入后清空粘贴框与预览，下次进来是干净的
            this.importText = '';
            this.importFileName = '';
            this.importPreview = null;
            this.importPick = {};
            this.importOpen = false;
          } else {
            this.importError = pl.error || '导入失败';
          }
        }
      });
    },

    // ── 导入 API 配置（2026-12-13）────────────────────────────────
    // 只做 UI：解析/校验都在后端，前端只负责把文本发过去、把脱敏预览摆出来、
    // 把用户勾选的槽位交回既有 saveSettings 路径。
    openImport() {
      this.importOpen = true;
      this.importText = '';
      this.importFileName = '';
      this.importError = '';
      this.importPreview = null;
      this.importPick = {};
    },

    closeImport() {
      this.importOpen = false;
      this.importBusy = false;
    },

    onImportFile(ev) {
      const file = ev && ev.target && ev.target.files && ev.target.files[0];
      if (!file) return;
      // 256KB 与后端同口径（后端还会再拦一次，这里先给快反馈）
      if (file.size > 256 * 1024) {
        this.importError = '文件太大（超过 256 KB），请精简后再导入';
        this.importFileName = '';
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        this.importText = String(reader.result || '');
        this.importFileName = file.name || '';
        this.importError = '';
        this.importPreview = null;
        this.parseImport();
      };
      reader.onerror = () => { this.importError = '读不了这个文件，请改用手工粘贴'; };
      reader.readAsText(file);
      ev.target.value = ''; // 允许再次选同一个文件
    },

    parseImport() {
      const text = (this.importText || '').trim();
      if (!text) { this.importError = '没有内容：请选择 .json 文件，或把 JSON 粘贴进来'; return; }
      this.importBusy = true;
      this.importError = '';
      const sent = _modelCtx.api.sendWS('import_api_config', { text });
      if (sent === false) {
        this.importBusy = false;
        this.importError = '后端连接没建立，解析没发出去——请确认后端在运行';
      }
    },

    applyImportPreview(p) {
      this.importPreview = null;
      this.importPick = {};
      if (!p.ok) {
        this.importError = p.error || '解析失败';
        return;
      }
      this.importError = '';
      this.importPreview = p;
      const items = p.items || [];
      const order = ['chat', 'memory', 'embedding'];
      const picked = {};
      let nextFree = 0;
      items.forEach((it, i) => {
        let slot = it.slot || '';
        if (!slot) {
          // 数组形状：按顺序先猜「对话→记忆→向量」，剩下的默认不导入，用户可改
          while (nextFree < order.length && Object.values(picked).some((v) => v.slot === order[nextFree])) nextFree += 1;
          slot = order[nextFree] || '';
          if (slot) nextFree += 1;
        }
        const dup = slot && Object.values(picked).some((v) => v.slot === slot);
        picked[i] = { slot: dup ? '' : slot, checked: !dup && !!slot };
      });
      this.importPick = picked;
    },

    importSlotLabel(slot) {
      return ({ chat: '对话', memory: '记忆', embedding: '向量' })[slot] || '';
    },

    importCheckedCount() {
      return Object.values(this.importPick || {}).filter((v) => v.checked && v.slot).length;
    },

    confirmImport() {
      const p = this.importPreview;
      if (!p || !p.ok) return;
      const items = p.items || [];
      // picks: 槽位 → 该槽用第几项（key 原文始终留在后端，前端只回 index）
      const picks = {};
      items.forEach((it, i) => {
        const pick = this.importPick[i];
        if (!pick || !pick.checked || !pick.slot) return;
        if (picks[pick.slot] === undefined) picks[pick.slot] = i;
      });
      const names = Object.keys(picks);
      if (!names.length) { _modelCtx.toast('先勾选要导入的槽位', 'error'); return; }
      if (!p.import_id) { this.importError = '这次解析没有拿到导入凭证，请重新解析一次'; return; }
      this.importBusy = true;
      const sent = _modelCtx.api.sendWS('import_api_apply', { import_id: p.import_id, picks });
      if (sent === false) {
        this.importBusy = false;
        this.importError = '后端连接没建立，导入没发出去——请确认后端在运行';
      }
      // 成功/失败回执在 api_config_applied 里处理（见 init 的消息分支）
      this.importPendingLabel = names.map((n) => this.importSlotLabel(n)).join(' / ');
    },


    fill(s) {
      const m = (s && s.models) || {};
      const chat = m.chat || {};
      this.provider = chat.provider || 'deepseek';
      this.model = chat.model || 'deepseek-chat';
      this.hasKey = !!chat.has_api_key;
      this.url = chat.url || '';
      const mem = m.memory || {};
      this.memProvider = mem.provider || 'deepseek';
      this.memModel = mem.model || '';
      this.memUrl = mem.url || '';
      this.memHasKey = !!mem.has_api_key;
      const emb = m.embedding || {};
      this.embProvider = emb.provider || 'keyword';
      this.embModel = emb.model || '';
      this.embUrl = emb.url || '';
      this.embHasKey = !!emb.has_api_key;
      this.presets = m.presets || [];
      const net = (s && s.network) || {};
      this.chatProxy = net.chat_via_proxy === true;
      this.memProxy = net.memory_via_proxy === true;
      this.embProxy = net.embedding_via_proxy === true;
    },

    get keyPlaceholder() { return this.hasKey ? '已配置（留空 = 保持不变）' : 'sk-...'; },
    get memKeyPlaceholder() { return this.memHasKey ? '已配置（留空 = 保持不变）' : 'sk-...'; },
    get embKeyPlaceholder() { return this.embHasKey ? '已配置（留空 = 保持不变）' : 'sk-...'; },

    num(v) { return (v || 0).toLocaleString(); },
    // 用量构成行集：今日/本月 × 主回复/杂务（stats.planes 缺失 = 旧后端或预览环境 → 空态文案）
    get planeRows() {
      const p = this.planes;
      if (!p) return [];
      const rows = [];
      for (const [win, label] of [['today', '今日'], ['month', '本月']]) {
        const g = p[win] || {};
        for (const [key, name] of [['main', '主回复'], ['chores', '杂务']]) {
          const v = g[key] || {};
          rows.push({ key: win + ':' + key, win: label, plane: name,
            input: v.input, output: v.output, cache_hit: v.cache_hit, calls: v.calls });
        }
      }
      return rows;
    },

    modelPlaceholder(p) {
      return p === 'glm' ? '如 glm-4.6'
        : (p === 'openai' ? '如 gpt-4o / 兼容端点的模型名'
        : (p === 'claude' ? '如 claude-sonnet-4-5'
        : (p === 'gemini' ? '如 gemini-2.5-flash' : '如 deepseek-chat')));
    },

    cfgOf(t) {
      if (t === 'memory') return { provider: this.memProvider, model: this.memModel, url: this.memUrl, key: this.memKeyInput, hasKey: this.memHasKey };
      if (t === 'embedding') return { provider: this.embProvider, model: this.embModel, url: this.embUrl, key: this.embKeyInput, hasKey: this.embHasKey };
      return { provider: this.provider, model: this.model, url: this.url, key: this.keyInput, hasKey: this.hasKey };
    },

    // ---- 自绘模型下拉（2026-12-07）----
    modelsOf(t) {
      if (t === 'memory') return this.memModels;
      if (t === 'embedding') return this.embModels;
      return this.chatModels;
    },
    filteredModels(t) {
      const list = this.modelsOf(t) || [];
      const q = (this.filterQ[t] || '').trim().toLowerCase();
      return q ? list.filter((m) => String(m).toLowerCase().includes(q)) : list;
    },
    togglePick(t) {
      const open = !this.picking[t];
      for (const k of ['chat', 'memory', 'embedding']) this.picking[k] = false;
      if (open) {
        this.picking[t] = true;
        this.filterQ[t] = '';
      }
    },
    chooseModel(t, m) {
      if (t === 'memory') this.memModel = m;
      else if (t === 'embedding') this.embModel = m;
      else this.model = m;
      this.picking[t] = false;
    },

    // 旧主进程（未完全重启）preload 里没有这些新 API——点了没反应最迷惑，直接说明
    _api(name) {
      if (typeof _modelCtx.api[name] !== 'function') {
        _modelCtx.toast('当前应用是旧版本，请完全退出可栗（含托盘/后台进程）后重新启动', 'error');
        return null;
      }
      return _modelCtx.api[name];
    },

    async fetchModels(t) {
      const c = this.cfgOf(t);
      if (c.provider !== 'ollama' && c.provider !== 'keyword' && !c.key && !c.hasKey) {
        this.hints[t] = '请先填写并保存 API Key，再获取模型列表';
        this.hintOk[t] = false;
        return;
      }
      const api = this._api('listModels');
      if (!api) return;
      this.fetching[t] = true;
      this.hints[t] = '';
      // ipc 通道会把主进程 sendWS 的返回值（true=已发 / false=WS 断线被丢）resolve 回来
      Promise.resolve(api({ target: t, provider: c.provider, url: c.url, api_key: c.key }))
        .then((sent) => {
          if (sent === false) {
            this.fetching[t] = false;
            this.hints[t] = '后端连接没建立，消息没有发出去——请确认后端在运行（托盘图标/启动.bat）';
            this.hintOk[t] = false;
          }
        });
      // 15s 兜底（同 memory 面板 P62 惯例）：应答丢失不再让按钮永久"获取中…"
      setTimeout(() => {
        if (this.fetching[t]) {
          this.fetching[t] = false;
          this.hints[t] = '等了 15 秒没有回音——后端可能中途退出过，请再试一次';
          this.hintOk[t] = false;
        }
      }, 15000);
    },

    test(t) {
      const c = this.cfgOf(t);
      // 嵌入卡 keyword 模式无需测试；api 来源需要 key，ollama 不需要
      if (t === 'embedding' && c.provider === 'keyword') {
        this.hints[t] = '关键词兜底模式不调用外部服务，无需测试';
        this.hintOk[t] = true;
        return;
      }
      if (c.provider !== 'ollama' && !c.key && !c.hasKey) {
        this.hints[t] = '请填写 API Key';
        this.hintOk[t] = false;
        return;
      }
      // 未保存的改动先落盘再测，保证测的就是所填的（后端回执稍慢，多留点余量）
      this.save();
      const api = this._api('testModel');
      if (!api) return;
      this.testing[t] = true;
      this.hints[t] = '连接中…';
      this.hintOk[t] = null;
      setTimeout(() => {
        // sent=false = WS 断线消息被丢（P73 同款静默洞）
        Promise.resolve(api({ target: t })).then((sent) => {
          if (sent === false) {
            this.testing[t] = false;
            this.hints[t] = '后端连接没建立，测试没有发出去——请确认后端在运行';
            this.hintOk[t] = false;
          }
        });
        setTimeout(() => {
          if (this.testing[t]) {
            this.testing[t] = false;
            this.hints[t] = '等了 15 秒没有回音——后端可能中途退出过，请再试一次';
            this.hintOk[t] = false;
          }
        }, 15000);
      }, 600);
    },

    save() {
      const prev = _modelCtx.settings?.models?.chat?.params || {};
      const chat = {
        provider: this.provider,
        model: this.model.trim(),
        // deepseek/claude/gemini 固定官方端点存空串（后端自行回退，历史坑见下）；
        // ollama/openai/glm 的自定义地址必须存——输入框对这三家可见，存丢=死输入
        // （历史上此处曾把隐藏的 Ollama 默认地址存进 DeepSeek 配置导致连不上）
        url: ['deepseek', 'claude', 'gemini'].includes(this.provider) ? '' : this.url.trim(),
        params: prev, // 生成参数由「她的性格」面板维护，原样保留
      };
      const key = this.keyInput.trim();
      if (key) chat.api_key = key;   // 留空 = 保持已配置 Key（脱敏回写约定）

      // 杂务小模型：模型名留空 = 未配置（后端明示回落主力，不再无声）
      // url 口径对齐主力卡：deepseek/claude/gemini 固定官方端点存空串（后端自行
      // 回退）；ollama/openai/glm 的自定义地址必须存——此前仅 ollama 存，选
      // OpenAI 兼容中转站配杂务模型时地址存丢=死输入（2026-10-06）
      const memory = {
        provider: this.memProvider,
        model: this.memModel.trim(),
        url: ['deepseek', 'claude', 'gemini'].includes(this.memProvider) ? '' : this.memUrl.trim(),
      };
      const memKey = this.memKeyInput.trim();
      if (memKey) memory.api_key = memKey;

      // 嵌入：keyword=不启用向量（关键词兜底）；api 需填完整 /v1/embeddings 端点
      const embedding = {
        provider: this.embProvider,
        model: this.embModel.trim(),
        url: this.embUrl.trim(),
      };
      const embKey = this.embKeyInput.trim();
      if (embKey) embedding.api_key = embKey;

      _modelCtx.api.saveSettings({
        models: { chat, memory, embedding },
        network: {
          chat_via_proxy: this.chatProxy,
          memory_via_proxy: this.memProxy,
          embedding_via_proxy: this.embProxy,
        },
      });
    },

    saveModelPreset() {
      const name = this.presetName.trim();
      if (!name) {
        _modelCtx.toast('先给预设起个名字', 'error');
        return;
      }
      this.save(); // 存的是已保存的三卡配置（后端从 config 取快照，不含密钥）
      const api = this._api('saveModelPreset');
      if (!api) return;
      setTimeout(() => {
        api(name);
        this.presetName = '';
      }, 300);
    },

    applyModelPreset(name) {
      const api = this._api('applyModelPreset');
      if (api) api(name);
    },

    deleteModelPreset(name) {
      const api = this._api('deleteModelPreset');
      if (api) api(name);
    },
  }));
});

PanelRegistry.register({
  id: 'model',
  group: '常规',
  title: '模型',
  desc: '配置她的大脑与分工：聊天主力、后台杂务小模型、嵌入模型。',
  icon: ICONS.model,
  layer: 'basic',
  keywords: ['模型', 'api', 'key', 'deepseek', 'openai', 'glm', 'claude', 'gemini', 'ollama', '密钥', '地址', '分工', '嵌入', '预设', '用量', '杂务', '代理', 'proxy', '网络'],

  render(container, ctx) {
    _modelCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="modelPanel">
        <p class="field-hint" style="margin: 0 0 10px;">改动需保存后生效（每张卡的「测试连接」会先自动保存）；保存与还原在右上角工具栏。</p>
        <!-- ── 导入 API 配置（2026-12-13 批C）：唯一入口，只导模型三槽 ── -->
        <div class="card import-card">
          <div class="import-head">
            <div class="import-head-text">
              <div class="import-step-title">导入 API 配置</div>
              <div class="import-step-desc">从别的机器或别的工具搬模型配置：选 .json 文件，或直接把 JSON 粘进来。只导入模型槽（对话 / 记忆 / 向量），人格、游戏、搜索等设置一律不动。</div>
            </div>
            <button type="button" class="btn" x-show="!importOpen" @click="openImport()">导入 API 配置</button>
          </div>

          <div class="import-body" x-show="importOpen" style="display: none;">
            <div class="import-step">
              <div class="import-step-title">① 选文件或粘贴 JSON</div>
              <div class="import-step-desc">认这些形状：本应用 config.json 整份 / 其中的 models 段 / 单个模型对象 / {chat,memory,embedding} / 模型数组。单次上限 256 KB。</div>
              <div class="import-row">
                <label class="btn import-file">选 .json 文件
                  <input type="file" accept=".json,application/json" @change="onImportFile($event)">
                </label>
                <span class="import-file-name" x-text="importFileName"></span>
              </div>
              <textarea class="input import-text" rows="6" spellcheck="false" x-model="importText"
                placeholder='粘贴 JSON，例如 {"provider":"deepseek","api_key":"sk-...","model":"deepseek-chat"}'></textarea>
              <div class="import-row">
                <button type="button" class="btn btn-primary" @click="parseImport()"
                        :disabled="importBusy" x-text="importBusy ? '解析中…' : '解析预览'"></button>
                <button type="button" class="btn" @click="closeImport()">关闭</button>
              </div>
              <div class="import-error" x-show="importError" x-text="importError"></div>
            </div>

            <template x-if="importPreview && importPreview.ok">
              <div class="import-step">
                <div class="import-step-title">② 勾选要导入的槽位</div>
                <div class="import-step-desc">只写勾选的槽，没勾的原样保留；密钥落盘仍走 DPAPI/Keystore，这里只显示脱敏。</div>
                <template x-for="w in (importPreview.warnings || [])" :key="'gw-' + w">
                  <div class="import-warn" x-text="w"></div>
                </template>
                <div class="import-table">
                  <div class="import-tr import-th">
                    <span>导入到</span><span>来源</span><span>模型</span><span>地址</span><span>密钥</span>
                  </div>
                  <template x-for="(it, i) in (importPreview.items || [])" :key="'it-' + i">
                    <div class="import-tr">
                      <span class="import-slot">
                        <input type="checkbox" x-model="importPick[i].checked" :disabled="!importPick[i].slot"
                               :aria-label="'导入第 ' + (i + 1) + ' 项'">
                        <select class="input import-select" x-model="importPick[i].slot"
                                @change="importPick[i].checked = !!importPick[i].slot">
                          <option value="">不导入</option>
                          <option value="chat">对话</option>
                          <option value="memory">记忆</option>
                          <option value="embedding">向量</option>
                        </select>
                      </span>
                      <span x-text="it.provider || '—'" data-label="来源"></span>
                      <span x-text="it.model || '（未填）'" data-label="模型"></span>
                      <span class="import-url" x-text="it.url || '（默认端点）'" data-label="地址"></span>
                      <span x-text="it.key_mask || '（无 key）'" data-label="密钥"></span>
                    </div>
                  </template>
                </div>
                <template x-for="(it, i) in (importPreview.items || [])" :key="'iw-' + i">
                  <template x-for="w in (it.warnings || [])" :key="'iw-' + i + w">
                    <div class="import-warn" x-text="w"></div>
                  </template>
                </template>
                <div class="import-row">
                  <button type="button" class="btn btn-primary" @click="confirmImport()"
                          :disabled="importBusy || importCheckedCount() === 0"
                          x-text="importBusy ? '导入中…' : '确认导入（只写勾选槽）'"></button>
                  <span class="import-file-name"
                        x-text="importCheckedCount() ? '已选 ' + importCheckedCount() + ' 个槽' : '先勾选要导入的槽'"></span>
                </div>
              </div>
            </template>
          </div>
        </div>
        <template x-if="!memModel">
          <div class="card" style="border-color: var(--warning);">
            <div class="field">
              <div class="field-label">
                <div class="field-title">杂务平面未单独配置</div>
                <div class="field-desc">杂务平面（精选记忆/情绪判定/摘要/日记/说说等）正在使用主聊天模型，建议配置便宜小模型</div>
              </div>
            </div>
          </div>
        </template>
        <template x-if="health && health.degraded">
          <div class="card" style="border-color: var(--danger, #d64545);">
            <div class="field">
              <div class="field-label">
                <div class="field-title">模型健康异常（后台巡检发现）</div>
                <div class="field-desc">
                  <template x-for="[slot, st] in Object.entries(health.slots || {})" :key="slot">
                    <div x-show="st.degraded">
                      <span x-text="({chat: '聊天主力', memory: '杂务小模型', embedding: '嵌入模型'})[slot] || slot"></span>：
                      <span x-text="st.last_error || '连续失败'"></span>（连续失败
                      <span x-text="st.fails"></span> 次）——摘要/记忆等功能可能静默失效，建议更换该槽位模型
                    </div>
                  </template>
                </div>
              </div>
            </div>
          </div>
        </template>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">模型分工</div>
              <div class="field-desc">聊天主力：聊天回复与工具调用。后台杂务小模型：事件摘要、记忆精选、情绪判定（建议配便宜模型，留空跟随主力）。嵌入模型：记忆向量检索。</div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">用量构成（主回复 vs 杂务平面）</div>
              <div class="field-desc">聊天回复记「主回复」，其余用途（记忆精选/情绪判定/摘要/日记/游戏/搜索/说说等）记「杂务」。窗口与用量统计一致：本地日的今日/本月，打开本面板时取数。</div>
            </div>
          </div>
          <template x-if="planes">
            <div class="usage-list">
              <div class="usage-head">
                <span class="d"></span><span class="m">平面</span><span class="n">输入</span><span class="n">输出</span><span class="n">缓存命中</span><span class="n">调用</span>
              </div>
              <template x-for="row in planeRows" :key="row.key">
                <div class="usage-line">
                  <span class="d" x-text="row.win"></span>
                  <span class="m" x-text="row.plane"></span>
                  <span class="n" x-text="num(row.input)"></span>
                  <span class="n" x-text="num(row.output)"></span>
                  <span class="n" x-text="num(row.cache_hit)"></span>
                  <span class="n" x-text="num(row.calls)"></span>
                </div>
              </template>
            </div>
          </template>
          <div class="usage-empty" x-show="!planes">还没有分组用量数据——打开本面板时自动向后端取数（旧版后端或预览环境没有这份聚合）</div>
        </div>
        <div class="card combo-card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">聊天主力</div>
              <div class="field-desc">在线 API（DeepSeek / 智谱 GLM / 任意 OpenAI 兼容端点 / Claude / Gemini）或本地 Ollama。支持深度思考与多模态模型；function calling 仅在线来源支持（Claude / Gemini 走纯文本流）。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <select class="select" x-model="provider">
                  <option value="deepseek">DeepSeek</option>
                  <option value="glm">智谱 GLM</option>
                  <option value="openai">OpenAI 兼容</option>
                  <option value="claude">Claude（Anthropic）</option>
                  <option value="gemini">Gemini（Google）</option>
                  <option value="ollama">Ollama（本地）</option>
                </select>
                <div class="mini-row">
                  ${_modelCombo('chat', 'model', 'modelPlaceholder(provider)')}
                  <button class="btn btn-sm" :disabled="!!fetching.chat" @click="fetchModels('chat')" x-text="fetching.chat ? '获取中…' : '获取模型'"></button>
                </div>
                <input class="input mono" type="password" x-model="keyInput" :placeholder="keyPlaceholder" :class="provider === 'ollama' ? 'hidden' : ''">
                <input class="input mono" type="text" x-model="url" placeholder="服务地址，如 http://localhost:11434" :class="provider === 'ollama' ? '' : 'hidden'">
                <input class="input mono" type="text" x-model="url" placeholder="自定义端点（留空 = 官方地址）" :class="['deepseek', 'claude', 'gemini'].includes(provider) ? 'hidden' : (provider === 'ollama' ? 'hidden' : '')">
                <div class="mini-row" style="align-items: center; justify-content: space-between;">
                  <span class="field-hint" style="margin: 0;">走系统代理（关 = 直连）</span>
                  <button type="button" class="switch" :class="{ on: chatProxy }" role="switch"
                        aria-label="聊天主力走系统代理"
                        :aria-checked="String(chatProxy)" title="聊天主力是否走系统代理"
                        @click="chatProxy = !chatProxy; save()"></button>
                </div>
                <div class="field-hint">默认直连（绕开 Clash 证书问题）；Gemini 等需代理的端点才打开。本地地址恒直连，保存即生效。</div>
                <span class="field-hint" :class="hintOk.chat === true ? 'ok' : (hintOk.chat === false ? 'err' : '')" x-text="hints.chat || ''"></span>
                <div class="mini-row">
                  <button class="btn btn-sm" :disabled="!!testing.chat" @click="test('chat')" x-text="testing.chat ? '测试中…' : '测试连接'"></button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="card combo-card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">后台杂务小模型（可选）</div>
              <div class="field-desc">事件摘要、记忆精选、情绪判定用。模型名留空 = 跟随主力执行。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <select class="select" x-model="memProvider">
                  <option value="deepseek">DeepSeek</option>
                  <option value="glm">智谱 GLM</option>
                  <option value="openai">OpenAI 兼容</option>
                  <option value="claude">Claude（Anthropic）</option>
                  <option value="gemini">Gemini（Google）</option>
                  <option value="ollama">Ollama（本地）</option>
                </select>
                <div class="mini-row">
                  ${_modelCombo('memory', 'memModel', "modelPlaceholder(memProvider) + '（留空 = 跟随主力）'")}
                  <button class="btn btn-sm" :disabled="!!fetching.memory" @click="fetchModels('memory')" x-text="fetching.memory ? '获取中…' : '获取模型'"></button>
                </div>
                <input class="input mono" type="password" x-model="memKeyInput" :placeholder="memKeyPlaceholder" :class="memProvider === 'ollama' ? 'hidden' : ''">
                <input class="input mono" type="text" x-model="memUrl" placeholder="http://localhost:11434" :class="memProvider === 'ollama' ? '' : 'hidden'">
                <input class="input mono" type="text" x-model="memUrl" placeholder="自定义端点（留空 = 官方地址）" :class="['deepseek', 'claude', 'gemini'].includes(memProvider) ? 'hidden' : (memProvider === 'ollama' ? 'hidden' : '')">
                <div class="mini-row" style="align-items: center; justify-content: space-between;">
                  <span class="field-hint" style="margin: 0;">走系统代理（关 = 直连）</span>
                  <button type="button" class="switch" :class="{ on: memProxy }" role="switch"
                        aria-label="杂务小模型走系统代理"
                        :aria-checked="String(memProxy)" title="杂务小模型是否走系统代理"
                        @click="memProxy = !memProxy; save()"></button>
                </div>
                <div class="field-hint">默认直连；与主力卡独立，保存即生效。</div>
                <span class="field-hint" :class="hintOk.memory === true ? 'ok' : (hintOk.memory === false ? 'err' : '')" x-text="hints.memory || ''"></span>
                <div class="mini-row">
                  <button class="btn btn-sm" :disabled="!!testing.memory" @click="test('memory')" x-text="testing.memory ? '测试中…' : '测试连接'"></button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="card combo-card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">嵌入模型（记忆向量检索）</div>
              <div class="field-desc">keyword=不启用向量；ollama=本地嵌入（如 bge-m3）；api=OpenAI 兼容端点（DeepSeek 无 embedding 服务，智谱/GLM 可用其 embedding-3）。切换后后台自动补嵌存量记忆。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <select class="select" x-model="embProvider">
                  <option value="keyword">关键词兜底（不用向量）</option>
                  <option value="ollama">Ollama（本地）</option>
                  <option value="api">OpenAI 兼容 API</option>
                </select>
                <div class="mini-row" :class="embProvider === 'keyword' ? 'hidden' : ''">
                  ${_modelCombo('embedding', 'embModel', "'如 bge-m3 / text-embedding-3-small'")}
                  <button class="btn btn-sm" :disabled="!!fetching.embedding" @click="fetchModels('embedding')" x-text="fetching.embedding ? '获取中…' : '获取模型'"></button>
                </div>
                <input class="input mono" type="text" x-model="embUrl" placeholder="http://localhost:11434 或完整 /v1/embeddings 地址" :class="embProvider === 'keyword' ? 'hidden' : ''">
                <input class="input mono" type="password" x-model="embKeyInput" :placeholder="embKeyPlaceholder" :class="embProvider === 'api' ? '' : 'hidden'">
                <div class="mini-row" style="align-items: center; justify-content: space-between;" :class="embProvider === 'keyword' ? 'hidden' : ''">
                  <span class="field-hint" style="margin: 0;">走系统代理（关 = 直连）</span>
                  <button type="button" class="switch" :class="{ on: embProxy }" role="switch"
                        aria-label="嵌入模型走系统代理"
                        :aria-checked="String(embProxy)" title="嵌入模型是否走系统代理"
                        @click="embProxy = !embProxy; save()"></button>
                </div>
                <div class="field-hint" :class="embProvider === 'keyword' ? 'hidden' : ''">默认直连；关键词兜底/本地 Ollama 不走网络，开关对它们无影响，保存即生效。</div>
                <span class="field-hint" :class="hintOk.embedding === true ? 'ok' : (hintOk.embedding === false ? 'err' : '')" x-text="hints.embedding || ''"></span>
                <div class="mini-row" :class="embProvider === 'keyword' ? 'hidden' : ''">
                  <button class="btn btn-sm" :disabled="!!testing.embedding" @click="test('embedding')" x-text="testing.embedding ? '测试中…' : '测试连接'"></button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">模型设置预设</div>
              <div class="field-desc">把当前三张卡的来源/模型/地址存成预设，一键切换（不包含 API Key，密钥始终跟卡）。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="mini-row">
                  <input class="input" type="text" x-model="presetName" placeholder="预设名，如：DeepSeek 日常 / GLM 省钱档">
                  <button class="btn btn-sm" @click="saveModelPreset()">存当前配置</button>
                </div>
                <template x-if="presets.length > 0">
                  <div class="field-col">
                    <template x-for="p in presets" :key="p.name">
                      <div class="mini-row">
                        <span class="preset-name" x-text="p.name"></span>
                        <button class="btn btn-sm" @click="applyModelPreset(p.name)">应用</button>
                        <button class="btn btn-sm" @click="deleteModelPreset(p.name)">删除</button>
                      </div>
                    </template>
                  </div>
                </template>
              </div>
            </div>
          </div>
        </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）

    // §5 保存模型：底部 action-bar 撤掉，保存/还原进设置工具栏右侧动作槽。
    // 工具栏在 x-data 作用域外，点击时再取 Alpine 组件数据（initTree 已完成）。
    const slot = document.getElementById('settings-actions');
    if (!slot) return;
    const withData = (fn) => () => {
      const root = container.querySelector('[x-data="modelPanel"]');
      const data = root && window.Alpine && Alpine.$data(root);
      if (!data) { _modelCtx.toast('面板还没准备好，稍后再试', 'error'); return; }
      fn(data);
    };
    const btnRevert = el('button', 'btn', { type: 'button', text: '还原' });
    const btnSave = el('button', 'btn btn-primary', { type: 'button', text: '保存' });
    btnRevert.addEventListener('click', withData((d) => {
      d.fill(_modelCtx.settings);
      _modelCtx.toast('已还原为上次保存的设置');
    }));
    btnSave.addEventListener('click', withData((d) => d.save()));
    slot.append(btnRevert, btnSave);
  },
});

