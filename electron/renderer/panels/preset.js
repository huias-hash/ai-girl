/* 面板：她的性格（预设选择 / 推理参数 / 提示词段开关）
   对齐 P 详设 §1.3/§1.4：列表选择→应用；参数仅映射 config 覆盖；
   段开关写用户覆盖层，不修改内置预设。全部文案面向用户（中文）。
   （Alpine 声明式范式迁移，三步模式同 model.js。行为等价说明：
   应用按钮沿用「hidden 类显隐 + 应用期间 disabled、preset_applied 复位」；
   滑杆数值文本沿用 input.value 字符串直显（原 fmt=(v)=>v）；恢复预设推荐
   只回填控件不落盘；锁定段保留 disabled 类 + pointer-events:none 双保险。 */
let _presetCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('presetPanel', () => ({
    activeId: null,     // 后端当前生效
    selectedId: null,   // 界面勾选（未应用）
    presetList: [],
    segments: [],
    temperature: 0.8,
    topP: 0.9,
    maxTokens: '',      // '' = 自动（不下发 max_tokens，由服务端用自己的默认）
    applying: false,    // 原实现：点击应用后 disabled，收到 preset_applied 复位

    init() {
      _presetCtx.onMessage((msg) => {
        if (msg.type === 'presets') this.fill(msg.payload);
        if (msg.type === 'preset_applied') {
          this.applying = false;
          if (msg.payload?.ok) {
            _presetCtx.toast('已切换，下一轮对话生效', 'success');
            _presetCtx.api.getPresets();
          } else {
            _presetCtx.toast('切换失败：该预设不可用', 'error');
          }
        }
        if (msg.type === 'preset_params_saved') {
          // 归一告警（如 999999 → 8192）由 settings.js 中央 onMessage 统一弹 warning
          // （那里覆盖 save_settings 与 preset_params_saved 两类，避免两处重复 toast）；
          // 这里只在"没有任何告警"时给成功反馈
          if (!(msg.payload?.warnings || []).length) _presetCtx.toast('参数已保存', 'success');
        }
        if (msg.type === 'preset_segments_saved') _presetCtx.toast('提示词开关已保存', 'success');
      });
      _presetCtx.api.getPresets();
    },

    // 原 fill(payload)
    fill(payload) {
      this.activeId = payload.active_id;
      this.selectedId = payload.active_id;
      this.presetList = payload.presets || [];
      this.segments = (payload.segments || []).map((s) => ({ ...s })); // 拷贝一份承载开关状态
      const params = payload.params || {};
      this.temperature = params.temperature ?? 0.8;
      this.topP = params.top_p ?? 0.9;
      // 缺失 = 自动（后端不下发该字段），显示为空而不是编一个数字
      this.maxTokens = params.max_tokens ?? '';
    },

    get applyChanged() { return !!(this.selectedId && this.selectedId !== this.activeId); },
    get applyLabel() {
      if (!this.applyChanged) return '应用';
      const p = this.presetList.find((x) => x.id === this.selectedId);
      return `切换到「${p.name}」`;
    },

    selectPreset(id) { this.selectedId = id; },

    applyPreset() {
      if (!this.selectedId || this.selectedId === this.activeId) return;
      this.applying = true;
      _presetCtx.api.applyPreset(this.selectedId);
    },

    saveParams() {
      // 留空 = 自动：发 null，后端 sanitize 时摘掉该键（不下发，服务端用自己的默认）
      const mt = String(this.maxTokens ?? '').trim();
      _presetCtx.api.savePresetParams({
        temperature: parseFloat(this.temperature),
        top_p: parseFloat(this.topP),
        max_tokens: mt === '' ? null : parseInt(mt, 10),
      });
    },

    // 只回填控件（与原实现一致，不落盘）
    resetParams() {
      const rec = (this.presetList.find((x) => x.id === this.activeId) || {}).params;
      if (!rec) return;
      this.temperature = rec.temperature;
      this.topP = rec.top_p;
      this.maxTokens = rec.max_tokens ?? '';
    },

    saveSegments() {
      const overrides = {};
      for (const s of this.segments) overrides[s.id] = !!s.enabled;
      _presetCtx.api.savePresetSegments(overrides);
    },
  }));
});

PanelRegistry.register({
  id: 'preset',
  group: '常规',
  title: '她的性格',
  desc: '她此刻的性格模式。切换后即时生效，下一轮对话开始使用。',
  icon: ICONS.preset || ICONS.persona,
  layer: 'basic',
  keywords: ['性格', '预设', '模式', '温度', '参数', '提示词', '语气', 'preset'],

  render(container, ctx) {
    _presetCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="presetPanel">
        <div class="section-title">性格模式</div>
        <div class="preset-grid">
          <template x-for="p in presetList" :key="p.id">
            <div class="preset-item" :class="{ selected: p.id === selectedId }" @click="selectPreset(p.id)">
              <div class="preset-item-head">
                <span class="preset-item-name" x-text="p.name"></span>
                <span class="badge badge-on" x-show="p.id === activeId">使用中</span>
              </div>
              <div class="preset-item-desc" x-text="p.description"></div>
            </div>
          </template>
        </div>
        <div class="action-bar">
          <button class="btn btn-primary" :class="{ hidden: !applyChanged }" x-text="applyLabel"
                  :disabled="applying" @click="applyPreset()"></button>
        </div>
        <div class="section-title">表达偏好</div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">温度</div>
              <div class="field-desc">越高越放飞，越低越沉稳。范围 0~2（默认 0.8；越界会被归一并提示）。</div>
            </div>
            <div class="field-control">
              <div class="range-wrap">
                <input class="range" type="range" min="0" max="2" step="0.05" x-model="temperature">
                <span class="range-value mono" x-text="temperature"></span>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">Top P</div>
              <div class="field-desc">用词的多样程度，一般不用动。范围 0~1（默认 0.9）。</div>
            </div>
            <div class="field-control">
              <div class="range-wrap">
                <input class="range" type="range" min="0" max="1" step="0.05" x-model="topP">
                <span class="range-value mono" x-text="topP"></span>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">单次回复长度</div>
              <div class="field-desc">她一次最多说多少（token）。<b>留空 = 自动</b>，由服务端用它自己的默认；不是越大越好——填得过大（如 999999）会被服务方直接拒绝（HTTP 400）。可用范围 256~32768，日常 1024~8192 足够。</div>
            </div>
            <div class="field-control"><input class="input" type="number" min="256" max="32768" step="128" placeholder="自动" x-model="maxTokens"></div>
          </div>
        </div>
        <div class="action-bar">
          <button class="btn btn-sm" @click="resetParams()">恢复预设推荐</button>
          <button class="btn" @click="saveParams()">保存参数</button>
        </div>
        <div class="section-title">她会参考的信息</div>
        <div class="card">
          <div class="seg-list">
            <template x-for="s in segments" :key="s.id">
              <div class="field">
                <div class="field-label">
                  <div class="field-title" x-text="s.name"></div>
                  <div class="field-desc" x-text="s.desc" x-show="s.desc"></div>
                </div>
                <div class="field-control">
                  <button type="button" class="switch" :class="{ on: s.enabled, disabled: !!s.locked }"
                        :style="s.locked ? 'pointer-events:none' : ''"
                        aria-label="启用这个提示词段"
                        role="switch" :aria-checked="String(!!s.enabled)"
                        @click="!s.locked && (s.enabled = !s.enabled)"></button>
                </div>
              </div>
            </template>
          </div>
        </div>
        <div class="action-bar">
          <button class="btn" @click="saveSegments()">保存开关</button>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
