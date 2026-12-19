/* ============================================================
   面板：语音识别（ASR，听你说话）——2026-12-12 批C
   职责：把「她能不能听你说话、用哪个引擎、Key 从哪来、候选链怎么排」全摆到台面上，
   不让用户误以为 Key 是封装进安装包的。

   数据通路：
   - 读：`settings` 快照（voice.enabled / voice.engine / voice.asr.*）+ `get_asr_status`
     → `asr_status`（当前生效引擎/模型/Key 来源/本月用量，后端只读汇总）；
   - 写：`save_settings`（voice 段）。API Key 脱敏：留空 = 保持原值（后端
     _restore_secrets 同口径），placeholder 显示「已配置」；
   - 检查配置：`asr_check` → `asr_check_result`（后端只做本地解析，零网络调用、零费用）。

   Key 来源口径（后端 asr.key_source）：own / reuse_embedding / reuse_chat / env / nokey。
   复用是**明示开关** `voice.asr.reuse_embedding_key`（默认开，保持既有可用性）：
   关掉且没自备 Key 就是 nokey，界面直接引导去填。
   ============================================================ */

let _asrCtx = null;

// Key 来源人话（后端 asr.key_source 的五种值；未知值原样显示，不吞）
const KEY_SOURCE_TEXT = {
  own: '自有 Key（本页填写）',
  reuse_embedding: '复用 Embedding 的硅基密钥（只在本机复用你自己的 key）',
  reuse_chat: '复用对话模型的 DeepSeek Key（你自己的 key）',
  env: '环境变量',
  nokey: '未配置（识别会直接失败）',
};
const KEY_SOURCE_BADGE = {
  own: 'success',
  reuse_embedding: 'info',
  reuse_chat: 'info',
  env: 'info',
  nokey: 'danger',
};
const ENGINE_TEXT = { auto: '自动', deepseek: 'DeepSeek', siliconflow: '硅基流动' };

document.addEventListener('alpine:init', () => {
  Alpine.data('asrPanel', () => ({
    // ---- 配置（settings 快照）----
    enabled: false,
    engine: 'auto',              // auto | deepseek | siliconflow
    baseUrl: '',
    apiKey: '',
    apiKeyPlaceholder: 'ASR API Key（留空 = 保持不变）',
    hasKey: false,
    model: '',
    chain: [],
    newModel: '',
    timeoutS: 30,
    maxRetry: 2,
    reuseEmbeddingKey: true,
    // ---- 生效状态（asr_status 推送）----
    status: {
      engine: '', engineConfig: '', keySource: '', model: '', baseUrl: '',
      paid: false, pricePerSec: 0,
      monthlyCount: 0, monthlySeconds: 0, estimatedCost: 0, error: '',
    },
    // ---- 检查配置（asr_check_result）----
    checkBusy: false,
    check: { done: false, ok: null, problems: [], text: '' },

    init() {
      const v = _asrCtx.settings?.voice || {};
      const a = v.asr || {};
      this.enabled = v.enabled === true;
      const eng = String(v.engine || 'deepseek');
      this.engine = ['auto', 'deepseek', 'siliconflow'].includes(eng) ? eng : 'deepseek';
      this.baseUrl = String(a.base_url || '');
      this.hasKey = a.has_api_key === true;
      this.apiKeyPlaceholder = this.hasKey ? '已配置（留空 = 保持不变）' : 'sk- 开头的 API Key';
      this.model = String(a.model || '');
      this.chain = Array.isArray(a.model_chain) ? a.model_chain.slice() : [];
      this.timeoutS = Number(a.timeout_s) >= 5 && Number(a.timeout_s) <= 120 ? Number(a.timeout_s) : 30;
      this.maxRetry = Number(a.max_retry) >= 0 && Number(a.max_retry) <= 5 ? Number(a.max_retry) : 2;
      this.reuseEmbeddingKey = a.reuse_embedding_key !== false;

      _asrCtx.onMessage((msg) => {
        if (!msg) return;
        if (msg.type === 'asr_status') this.fillStatus(msg.payload);
        if (msg.type === 'settings_saved') _asrCtx.toast('语音识别设置已保存', 'success');
        if (msg.type === 'asr_check_result') {
          this.checkBusy = false;
          const p = msg.payload || {};
          this.check = {
            done: true,
            ok: p.ok === true,
            problems: Array.isArray(p.problems) ? p.problems : [],
            text: p.text || '',
          };
          _asrCtx.toast(p.ok ? '配置检查通过（只做本地解析，没有产生调用）'
            : `配置有问题：${(this.check.problems[0] || p.text || '请检查')}`,
            p.ok ? 'success' : 'warning');
        }
      });
      if (typeof _asrCtx.api.sendWS === 'function') _asrCtx.api.sendWS('get_asr_status', {});
    },

    fillStatus(p) {
      if (!p) return;
      const s = this.status;
      if (typeof p.engine === 'string') s.engine = p.engine;
      if (typeof p.engine_config === 'string') s.engineConfig = p.engine_config;
      if (typeof p.key_source === 'string') s.keySource = p.key_source;
      if (typeof p.model === 'string') s.model = p.model;
      if (typeof p.base_url === 'string') s.baseUrl = p.base_url;
      s.paid = p.paid === true || p.billed === true;
      s.pricePerSec = Number(p.price_per_sec) || 0;
      s.monthlyCount = Number(p.monthly_count) || 0;
      s.monthlySeconds = Number(p.monthly_seconds) || 0;
      s.estimatedCost = Number(p.estimated_cost) || 0;
      s.error = p.reason === 'realname_required' || String(p.detail || '').includes('realname_required')
        ? '去硅基流动完成实名认证后才能使用这个免费模型'
        : String(p.detail || p.error || '');
    },

    // ---- 展示口径 ----
    get keySourceText() { return KEY_SOURCE_TEXT[this.status.keySource] || '（后端未回报）'; },
    get keySourceBadge() { return KEY_SOURCE_BADGE[this.status.keySource] || 'neutral'; },
    get engineText() { return ENGINE_TEXT[this.status.engine] || (this.status.engine || '—'); },
    get modelText() { return this.status.model || '（按候选链第一条）'; },
    get addrText() { return this.status.baseUrl || this.baseUrl || '—'; },
    get monthlyText() {
      if (!this.status.monthlyCount) return '本月还没有识别记录';
      const cost = this.status.paid ? ` · 估算 ¥${Number(this.status.estimatedCost).toFixed(4)}` : ' · 免费额度';
      return `本月 ${this.status.monthlyCount} 次 · ${Math.round(this.status.monthlySeconds)} 秒${cost}`;
    },
    get chainHint() {
      return this.model
        ? `已指定单模型「${this.model}」：只用它，不再按候选链降级`
        : '按候选链从左到右尝试：上一个不可用（没权限 / 超时 / 空文本）才换下一个';
    },

    // ---- 保存（保存即生效；空 Key 不回写）----
    save() {
      const api = _asrCtx.api;
      if (!api || typeof api.saveSettings !== 'function') return;
      const asr = {
        base_url: String(this.baseUrl || '').trim(),
        model: String(this.model || '').trim(),
        model_chain: this.chain.slice(),
        timeout_s: Number(this.timeoutS) || 30,
        max_retry: Number(this.maxRetry) >= 0 ? Number(this.maxRetry) : 0,
        reuse_embedding_key: this.reuseEmbeddingKey === true,
      };
      // 空串 = 保持原 Key（后端 _restore_secrets 同口径，绝不把已存密钥清掉）
      if (String(this.apiKey || '').trim()) asr.api_key = String(this.apiKey).trim();
      api.saveSettings({ voice: { enabled: this.enabled === true, engine: this.engine, asr } });
      if (String(this.apiKey || '').trim()) {
        this.apiKey = '';
        this.hasKey = true;
        this.apiKeyPlaceholder = '已配置（留空 = 保持不变）';
      }
    },

    // ---- 候选链编辑 ----
    chainUp(i) {
      if (i <= 0) return;
      const arr = this.chain.slice();
      [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
      this.chain = arr;
      this.save();
    },
    chainDown(i) {
      if (i >= this.chain.length - 1) return;
      const arr = this.chain.slice();
      [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]];
      this.chain = arr;
      this.save();
    },
    chainRemove(i) {
      this.chain = this.chain.filter((_, idx) => idx !== i);
      this.save();
    },
    chainAdd() {
      const name = String(this.newModel || '').trim();
      if (!name) return;
      if (this.chain.includes(name)) { _asrCtx.toast('这个模型已经在候选链里了', 'warning'); return; }
      this.chain = this.chain.concat([name]);
      this.newModel = '';
      this.save();
    },

    // ---- 检查配置（后端只做本地解析：零网络、零费用）----
    checkConfig() {
      if (this.checkBusy) return;
      if (typeof _asrCtx.api.sendWS !== 'function') {
        _asrCtx.toast('当前应用是旧版本，请完全退出后重新启动', 'error');
        return;
      }
      this.checkBusy = true;
      this.check = { done: false, ok: null, problems: [], text: '解析中…' };
      _asrCtx.api.sendWS('asr_check', {});
      setTimeout(() => {
        if (!this.checkBusy) return;
        this.checkBusy = false;
        _asrCtx.toast('检查超时：后端没回包（可能未重启）', 'warning');
      }, 5000);
    },
  }));
});

PanelRegistry.register({
  id: 'asr',
  group: '常规',
  title: '语音识别',
  desc: '她听懂你说话用哪个引擎、哪条候选链、Key 从哪来（自有 / 复用 Embedding / 环境变量）；复用是明示开关，关掉就没有隐式借用。',
  icon: ICONS.proactive,
  layer: 'basic',
  keywords: ['ASR', '语音识别', '听你说话', '录音转文字', '硅基流动', 'SenseVoice',
             '模型链', 'Key', 'API Key', '复用', 'Embedding', '实测费用'],

  render(container, ctx) {
    _asrCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="asrPanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">启用语音输入</div>
              <div class="field-desc">开启后聊天输入框才有「按住说话」；识别只在你主动录音时发生，录完的音频按音频库设置保留。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: enabled }" role="switch"
                        aria-label="启用语音输入" :aria-checked="String(enabled)"
                        @click="enabled = !enabled; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">识别引擎</div>
              <div class="field-desc">自动 = 谁有可用 Key 就用谁（硅基流动的免费模型优先）；指定引擎但没 Key 时会明确报「未配置」，不会偷偷换。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width">
                <select class="select" x-model="engine" aria-label="语音识别引擎" @change="save()">
                  <option value="auto">自动（按 Key 可得性）</option>
                  <option value="siliconflow">硅基流动（免费模型优先）</option>
                  <option value="deepseek">DeepSeek</option>
                </select>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">Base URL</div>
              <div class="field-desc">硅基流动填 https://api.siliconflow.cn/v1（留空自动按引擎选）；填了就以你填的为准，不会被静默改写。</div>
            </div>
            <div class="field-control">
              <input class="input mono" type="text" x-model="baseUrl" aria-label="语音识别 Base URL"
                     placeholder="例如 https://api.siliconflow.cn/v1" @change="save()">
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">API Key</div>
              <div class="field-desc">只存在本机 %APPDATA% 的 config.json（DPAPI 加密），仓库与安装包都不含任何 Key；界面不回显明文，留空 = 保持不变。</div>
            </div>
            <div class="field-control">
              <input class="input" type="password" x-model="apiKey" aria-label="语音识别 API Key"
                     :placeholder="apiKeyPlaceholder" @change="save()">
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">模型（留空 = 按候选链）</div>
              <div class="field-desc">填了就用这一个模型、不再降级；留空按下面的候选链从左到右试。</div>
            </div>
            <div class="field-control">
              <input class="input mono" type="text" x-model="model" aria-label="语音识别模型"
                     placeholder="留空 = 按候选链" @change="save()">
            </div>
          </div>
        </div>

        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">候选链（免费优先，从上到下尝试）</div>
              <div class="field-desc" x-text="chainHint"></div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="src-order-list" id="asr-chain-list">
                  <template x-for="(name, i) in chain" :key="name">
                    <div class="src-order-row" :data-model="name">
                      <span class="src-order-rank" x-text="i + 1"></span>
                      <span class="src-order-name mono" x-text="name"></span>
                      <span class="svc-spacer"></span>
                      <button class="btn btn-sm" type="button" :disabled="i === 0"
                              :aria-label="'上移 ' + name" :data-act="'up:' + name"
                              @click="chainUp(i)">↑</button>
                      <button class="btn btn-sm" type="button" :disabled="i === chain.length - 1"
                              :aria-label="'下移 ' + name" :data-act="'down:' + name"
                              @click="chainDown(i)">↓</button>
                      <button class="btn btn-sm" type="button" :aria-label="'删除 ' + name"
                              :data-act="'del:' + name" @click="chainRemove(i)">删除</button>
                    </div>
                  </template>
                </div>
                <div class="mini-row">
                  <input class="input mono" type="text" x-model="newModel" id="asr-chain-input"
                         aria-label="新增候选模型" placeholder="新增模型，例如 FunAudioLLM/SenseVoiceSmall">
                  <button class="btn btn-sm" type="button" id="asr-chain-add"
                          aria-label="添加到候选链" @click="chainAdd()">添加</button>
                </div>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">超时 / 重试</div>
              <div class="field-desc">单次识别超时（5~120 秒）与失败重试次数（0~5）；超时/网络错误只重试本模型，再不行换下一个。</div>
            </div>
            <div class="field-control">
              <div class="field-inline">
                <div class="svc-num-wrap">
                  <label class="field-hint" for="asr-timeout">超时（秒）</label>
                  <input class="input mono" id="asr-timeout" type="number" min="5" max="120" step="1"
                         x-model.number="timeoutS" aria-label="识别超时秒数" @change="save()">
                </div>
                <div class="svc-num-wrap">
                  <label class="field-hint" for="asr-retry">重试次数</label>
                  <input class="input mono" id="asr-retry" type="number" min="0" max="5" step="1"
                         x-model.number="maxRetry" aria-label="识别重试次数" @change="save()">
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">复用 Embedding 的硅基密钥</div>
              <div class="field-desc">只在本机复用你自己的 key，不上传、不随安装包分发。关掉后语音识别只用本页填的 Key 或环境变量；都没有就明确报「未配置」，不会隐式借用。</div>
            </div>
            <div class="field-control">
              <div class="field-inline">
                <input type="checkbox" id="asr-reuse" x-model="reuseEmbeddingKey"
                       aria-label="复用 Embedding 的硅基密钥" @change="save()">
                <label for="asr-reuse" class="field-hint">允许复用（推荐，省得重复填一次）</label>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">当前生效</div>
              <div class="field-desc">后端本地解析的实时结果，只读。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="mini-row">
                  <span class="field-hint">引擎：</span>
                  <span class="field-hint" id="asr-eff-engine" x-text="engineText"></span>
                  <span class="svc-spacer"></span>
                  <span class="badge" :class="keySourceBadge" id="asr-key-source"
                        x-text="keySourceText"></span>
                </div>
                <div class="field-hint">模型：<span id="asr-eff-model" x-text="modelText"></span></div>
                <div class="field-hint">地址：<span class="mono" id="asr-eff-base" x-text="addrText"></span></div>
                <div class="field-hint" id="asr-monthly" x-text="monthlyText"></div>
                <div class="field-hint err" x-show="status.error" x-text="status.error"></div>
                <div class="mini-row">
                  <button class="btn btn-sm" type="button" id="asr-check"
                          :disabled="checkBusy" aria-label="检查语音识别配置"
                          @click="checkConfig()">检查配置</button>
                  <span class="field-hint">只做本地解析：不联网、不产生任何调用费用</span>
                </div>
                <div class="field-hint" id="asr-check-result" x-show="check.done"
                     :class="check.ok ? '' : 'err'"
                     x-text="check.ok ? (check.text || '配置解析通过') : (check.problems.join('；') || check.text)"></div>
              </div>
            </div>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
