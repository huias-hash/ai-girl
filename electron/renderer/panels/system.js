/* 面板：系统（窗口行为）——开关即改即存（Alpine 声明式范式迁移）
   三步模式同 model.js：① alpine:init 注册组件 ② render() 注入 x-data 模板
   ③ settings.js activate() 统一 initTree。
   2026-09-09：删除"关闭时最小化到托盘"死开关——后端从未读取该键，且
   2026-09-07 用户定案"关闭主窗口=退出整个应用"，托盘驻留与定案冲突。 */
let _systemCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('systemPanel', () => ({
    startWithWindows: false,

    init() {
      const sys = _systemCtx.settings?.system || {};
      this.startWithWindows = sys.start_with_windows === true;
      _systemCtx.onMessage((msg) => {
        if (msg.type === 'settings_saved') _systemCtx.toast('系统设置已保存', 'success');
      });
    },

    save() {
      _systemCtx.api.saveSettings({
        system: {
          start_with_windows: this.startWithWindows,
        },
      });
    },
  }));
});

PanelRegistry.register({
  id: 'system',
  group: '系统',
  title: '系统',
  desc: '应用与操作系统的交互行为。',
  icon: ICONS.system,
  layer: 'basic',
  keywords: ['系统', '开机', '启动', '窗口'],

  render(container, ctx) {
    _systemCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="systemPanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">开机自启动</div>
              <div class="field-desc">Windows 登录后自动启动。开发（未打包）模式下不生效。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: startWithWindows }" role="switch"
                      aria-label="开机自动启动"
                      :aria-checked="String(startWithWindows)"
                      @click="startWithWindows = !startWithWindows; save()"></button>
              </div>
            </div>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
