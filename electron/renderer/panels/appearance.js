/* 面板：外观（界面缩放 + 主题 + 主色）——设置存 localStorage，即选即用（Alpine 声明式范式迁移）
   界面缩放（批C5）：pickZoom() 调 window.electronAPI.setZoom(factor)（主进程
   e.sender.setZoomFactor，因子钳制 0.6~1.8）+ 写 localStorage('ui-zoom')；
   chat.js / settings.js 初始化段各自恢复（设置视图内嵌主窗，同窗同 localStorage，
   两处恢复幂等）。存守卫 typeof setZoom === 'function'：mock 预览（浏览器）
   无此 API 不抛错（与 settings.js onSaveFail 守卫同款）。
   主题：点整行（label 包裹 radio）即触发原生 radio change → pick()：写 localStorage('theme')、
   立即切换 documentElement.dataset.theme、弹 toast；点已选项不触发 change，无副作用。
   主色（批3 T1，浅色主题消费；2026-09-23 用户定案默认蜜桃）：pickPrimary() 写 localStorage('primary')、切
   documentElement.dataset.primary（peach=默认不落属性，chestnut 落属性），并 dispatch
   'themechange' 自定义事件（同窗口监听方）；跨窗口（游戏窗宿主 data-theme 同步）
   由 storage 事件天然广播，游戏窗 window.js 消费（原 game/shared/theme.js 已随
   2026-09-24 批G HTML 层删除）。 */
let _appearanceCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('appearancePanel', () => ({
    zoom: '1',
    theme: 'light',
    primary: 'peach',
    fontSize: 'standard',
    material: true,
    reduceMotion: false,

    init() {
      this.zoom = localStorage.getItem('ui-zoom') || '1';
      this.theme = localStorage.getItem('theme') || 'light';
      this.primary = localStorage.getItem('primary') || 'peach';
      this.fontSize = localStorage.getItem('font-size') === 'large' ? 'large' : 'standard';
      this.material = localStorage.getItem('material') !== 'off';
      this.reduceMotion = localStorage.getItem('reduce-motion') === '1';
    },

    // §3.1/§6：材质开关（关 = 不透明实底，去掉毛玻璃）
    toggleMaterial() {
      this.material = !this.material;
      localStorage.setItem('material', this.material ? 'on' : 'off');
      if (this.material) delete document.documentElement.dataset.matOff;
      else document.documentElement.dataset.matOff = '';
      _appearanceCtx.toast(this.material ? '界面材质已开启' : '界面材质已关闭（不透明底）');
    },

    // §3.4/§6.7：减弱动效
    toggleReduceMotion() {
      this.reduceMotion = !this.reduceMotion;
      localStorage.setItem('reduce-motion', this.reduceMotion ? '1' : '0');
      if (this.reduceMotion) document.documentElement.dataset.reduceMotion = '';
      else delete document.documentElement.dataset.reduceMotion;
      _appearanceCtx.toast(this.reduceMotion ? '已减弱动效' : '动效已恢复');
    },

    pickZoom(factor) {
      this.zoom = String(factor);
      // 存在性守卫：mock 预览（浏览器，mock-api.js 注入的桩无 setZoom）不抛错
      if (typeof window.electronAPI.setZoom === 'function') {
        window.electronAPI.setZoom(factor);
      }
      localStorage.setItem('ui-zoom', String(factor));
      _appearanceCtx.toast(`界面缩放已切换（${Math.round(factor * 100)}%，立即生效）`);
    },

    // §3.4 字号档：只改 --fs-scale（文字 ×1.15），控件高度与骨架不动
    pickFontSize(v) {
      this.fontSize = v;
      localStorage.setItem('font-size', v);
      if (v === 'large') document.documentElement.dataset.fontSize = 'large';
      else delete document.documentElement.dataset.fontSize;
      document.dispatchEvent(new CustomEvent('fontsizechange'));
      _appearanceCtx.toast(v === 'large' ? '字号已调大' : '字号已恢复标准');
    },

    pick(value) {
      this.theme = value;
      localStorage.setItem('theme', value);
      document.documentElement.dataset.theme = value;
      document.dispatchEvent(new CustomEvent('themechange'));
      _appearanceCtx.toast('主题已切换');
    },

    pickPrimary(value) {
      this.primary = value;
      localStorage.setItem('primary', value);
      if (value === 'peach') delete document.documentElement.dataset.primary;
      else document.documentElement.dataset.primary = value;
      document.dispatchEvent(new CustomEvent('themechange'));
      _appearanceCtx.toast('主色已切换（浅色主题生效）');
    },
  }));
});

PanelRegistry.register({
  id: 'appearance',
  group: '常规',
  title: '外观',
  desc: '界面主题与观感。选择后立即生效。',
  icon: ICONS.appearance,
  layer: 'basic',
  keywords: ['外观', '主题', '深色', '浅色', '黄昏', '暮色', '主色', '蜜桃', '缩放', '界面缩放', 'zoom', 'theme', 'dark', 'dusk', 'primary'],

  render(container, ctx) {
    _appearanceCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="appearancePanel">
        <div class="card">
          <div class="field-title" style="margin-bottom: 8px;">界面缩放</div>
          <div class="segmented" role="radiogroup" aria-label="界面缩放">
            <button type="button" role="radio" :aria-checked="zoom === '0.9'" :class="{ active: zoom === '0.9' }" @click="pickZoom(0.9)">90%</button>
            <button type="button" role="radio" :aria-checked="zoom === '1'" :class="{ active: zoom === '1' }" @click="pickZoom(1)">100%</button>
            <button type="button" role="radio" :aria-checked="zoom === '1.15'" :class="{ active: zoom === '1.15' }" @click="pickZoom(1.15)">115%</button>
          </div>
        </div>
        <div class="card">
          <div class="field-title" style="margin-bottom: 8px;">字号</div>
          <div class="segmented" role="radiogroup" aria-label="字号">
            <button type="button" role="radio" :aria-checked="fontSize === 'standard'" :class="{ active: fontSize === 'standard' }" @click="pickFontSize('standard')">标准</button>
            <button type="button" role="radio" :aria-checked="fontSize === 'large'" :class="{ active: fontSize === 'large' }" @click="pickFontSize('large')">大</button>
          </div>
          <p class="field-desc" style="margin-top: 6px;">只放大文字，按钮与行高不变。</p>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">界面材质</div>
              <div class="field-desc">工具栏与侧栏用系统毛玻璃材质；关掉则改为不透明实底。</div>
            </div>
            <button type="button" class="switch" role="switch" aria-label="界面材质"
                    :aria-checked="String(material)" :class="{ on: material }"
                    @click="toggleMaterial()"></button>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">减弱动效</div>
              <div class="field-desc">关闭过渡与动画，界面切换瞬时完成（系统「减少动态效果」开启时自动生效）。</div>
            </div>
            <button type="button" class="switch" role="switch" aria-label="减弱动效"
                    :aria-checked="String(reduceMotion)" :class="{ on: reduceMotion }"
                    @click="toggleReduceMotion()"></button>
          </div>
        </div>
        <div class="card">
          <div class="theme-grid">
            <label class="theme-option" :class="{ selected: theme === 'light' }">
              <input type="radio" name="theme" value="light" :checked="theme === 'light'" @change="pick('light')">
              <span class="theme-swatch light"><span class="sw-bar"></span><span class="sw-side"></span><span class="sw-bub b1"></span><span class="sw-bub b2"></span></span>
              <span>
                <span class="field-title">浅色</span>
                <span class="field-desc">暖白底色，白天使用。</span>
              </span>
            </label>
            <label class="theme-option" :class="{ selected: theme === 'dark' }">
              <input type="radio" name="theme" value="dark" :checked="theme === 'dark'" @change="pick('dark')">
              <span class="theme-swatch dark"><span class="sw-bar"></span><span class="sw-side"></span><span class="sw-bub b1"></span><span class="sw-bub b2"></span></span>
              <span>
                <span class="field-title">深色</span>
                <span class="field-desc">柔和暗色，夜间使用。</span>
              </span>
            </label>
            <label class="theme-option" :class="{ selected: theme === 'dusk' }">
              <input type="radio" name="theme" value="dusk" :checked="theme === 'dusk'" @change="pick('dusk')">
              <span class="theme-swatch dusk"><span class="sw-bar"></span><span class="sw-side"></span><span class="sw-bub b1"></span><span class="sw-bub b2"></span></span>
              <span>
                <span class="field-title">黄昏</span>
                <span class="field-desc">暮蓝紫的低饱和暗色，配一盏琥珀暖光，安静陪她到天黑。</span>
              </span>
            </label>
          </div>
        </div>
        <div class="card">
          <div class="field-title" style="margin-bottom: 8px;">主色（浅色主题的强调色）</div>
          <div class="theme-grid">
            <label class="theme-option" :class="{ selected: primary === 'chestnut' }">
              <input type="radio" name="primary" value="chestnut" :checked="primary === 'chestnut'" @change="pickPrimary('chestnut')">
              <span class="theme-swatch chestnut"></span>
              <span>
                <span class="field-title">栗色</span>
                <span class="field-desc">栗棕暖调，备选。</span>
              </span>
            </label>
            <label class="theme-option" :class="{ selected: primary === 'peach' }">
              <input type="radio" name="primary" value="peach" :checked="primary === 'peach'" @change="pickPrimary('peach')">
              <span class="theme-swatch peach"></span>
              <span>
                <span class="field-title">蜜桃</span>
                <span class="field-desc">暖粉橙，默认。</span>
              </span>
            </label>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
