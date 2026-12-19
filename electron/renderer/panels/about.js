/* 面板：关于（Alpine 声明式范式迁移：纯静态内容、无状态无事件，
   无需 Alpine.data 组件，仅以声明式 HTML 模板取代命令式 el() 拼装） */
PanelRegistry.register({
  id: 'about',
  group: '系统',
  title: '关于',
  desc: '',
  icon: ICONS.about,
  layer: 'basic',
  keywords: ['关于', '版本', 'about'],

  render(container, ctx) {
    // 数据目录（N25，需求 09 P1「系统：数据目录路径」挂账）：get_settings 脱敏
    // 快照（settings.py _masked_settings）与 preload 既有 IPC 通道均不回传主进程
    // userData 真值 → 取不到时显示默认路径文案。Electron 自启后端注入
    // DATA_DIR=<userData>/data（main.js startPython），打包/开发同径；后端日志
    // 在其 logs/app.log（composition.py RotatingFileHandler）。settings 快照日后
    // 若带 data_dir 则优先显示真值（settings.js 首次收到推送会重渲染本面板）
    const dataDir = (ctx && ctx.settings && ctx.settings.data_dir)
      || '%APPDATA%\\ai-desktop-companion\\data';
    const wrap = el('div');
    wrap.innerHTML = `
      <div class="card">
        <div class="about-block">
          <div class="about-avatar">樱</div>
          <div class="about-name">AI 桌面少女</div>
          <div class="muted">一个会想你、记得你、陪你玩的桌面 AI 伴侣</div>
        </div>
      </div>
      <div class="card">
        <div class="field">
          <div class="field-label">
            <div class="field-title">版本</div>
          </div>
          <div class="field-control"><span class="mono muted">0.1.0</span></div>
        </div>
        <div class="field">
          <div class="field-label">
            <div class="field-title">技术栈</div>
          </div>
          <div class="field-control"><span class="muted">Electron + FastAPI + SQLite</span></div>
        </div>
        <div class="field">
          <div class="field-label">
            <div class="field-title">数据目录</div>
            <div class="field-desc">聊天记录/记忆/日志都在这里；后端异常时先看其中的 logs\\app.log</div>
          </div>
          <div class="field-control"><span class="mono muted js-data-dir" style="word-break: break-all;"></span></div>
        </div>
      </div>`;
    // 路径走 textContent 注入：来源可能是后端 settings 快照，不走 innerHTML 防注入
    wrap.querySelector('.js-data-dir').textContent = dataDir;
    container.append(wrap);
  },
});
