const { contextBridge, ipcRenderer } = require('electron');

// 保存失败可见（批A3）：contextBridge 暴露对象在渲染层不可改写（settings.js 旧包装静默无效的根因），
// 写 API 统一在桥内包装：结果为 false（WS 未连接，main.js sendWS 返回 false）时回调渲染层注册的提示钩子
let saveFailNotify = null;
const guardSave = (invoke) => (...args) =>
    invoke(...args).then((r) => { if (r === false && saveFailNotify) saveFailNotify(); return r; });

contextBridge.exposeInMainWorld('electronAPI', {
    // 通用 WS 透传：新消息类型零改动接入（渲染层自行在 onMessage 里收应答）
    sendWS: (type, payload) => ipcRenderer.invoke('ws-send', type, payload),

    // 聊天
    sendChat: (message, images) => ipcRenderer.invoke('send-chat', message, images),

    // 设置
    getSettings: () => ipcRenderer.invoke('get-settings'),
    saveSettings: guardSave((settings) => ipcRenderer.invoke('save-settings', settings)),
    // 高级配置面板（2026-10-17）：config.json 单键写入（后端按默认类型强校验）
    saveConfigKey: guardSave((path, value) => ipcRenderer.invoke('save-config-key', path, value)),
    openSettings: (panel) => ipcRenderer.invoke('open-settings', panel),

    // 界面缩放（批C5）：外观面板三档按钮写入；两处初始化段按 localStorage('ui-zoom') 恢复
    setZoom: (factor) => ipcRenderer.invoke('set-zoom', factor),

    // 目录选择（2026-12-12 批A）：本地服务 / 搜索页的「选择文件夹」按钮。
    // 只允许主窗口调用；用户取消或非主窗一律回 null（调用方按「没选」处理）
    pickDirectory: () => ipcRenderer.invoke('pick-directory'),

    // 窗口材质（HIG §3.1/§3.4）：主进程回报平台/材质/系统按钮宽度；
    // 主题切换时把标题栏符号色与窗口底色回传给主进程
    onWinChrome: (callback) => {
        const handler = (_event, info) => callback(info);
        ipcRenderer.on('win-chrome', handler);
        return () => ipcRenderer.removeListener('win-chrome', handler);
    },
    setWindowTheme: (payload) => ipcRenderer.invoke('set-window-theme', payload),

    // 主进程 → 主窗口：显示某个视图（托盘“设置”等入口）
    onShowView: (callback) => {
        const handler = (_event, panel) => callback(panel);
        ipcRenderer.on('show-view', handler);
        return () => ipcRenderer.removeListener('show-view', handler);
    },

    // 统计
    getStats: () => ipcRenderer.invoke('get-stats'),
    getUsage: (payload) => ipcRenderer.invoke('get-usage', payload || {}),

    // 历史与搜索
    searchMessages: (query) => ipcRenderer.invoke('search-messages', query),
    loadMessages: (beforeId, aroundId) => ipcRenderer.invoke('load-messages', beforeId, aroundId),

    // 角色（单角色，只读快照+覆盖层）
    getPersona: () => ipcRenderer.invoke('get-persona'),
    updatePersona: guardSave((fields) => ipcRenderer.invoke('update-persona', fields)),
    resetPersona: guardSave(() => ipcRenderer.invoke('reset-persona')),
    setPersonaDefault: () => ipcRenderer.invoke('set-persona-default'),

    // 记忆 / 事件
    getMemories: () => ipcRenderer.invoke('get-memories'),
    getEvents: () => ipcRenderer.invoke('get-events'),

    // 收藏与历史（独立视图，需求 1.4/1.5）
    toggleBookmark: (messageId, bookmarked) => ipcRenderer.invoke('toggle-bookmark', messageId, bookmarked),
    getBookmarks: (query, source) => ipcRenderer.invoke('get-bookmarks', query, source),

    // 游戏（21点，需求 06）：独立窗口
    openGameWindow: () => ipcRenderer.invoke('open-game-window'),
    gameStart: (gameType) => ipcRenderer.invoke('game-start', gameType || 'blackjack'),
    gameBet: (amount) => ipcRenderer.invoke('game-bet', amount),
    gameAction: (action) => ipcRenderer.invoke('game-action', action),
    gameState: () => ipcRenderer.invoke('get-game-state'),
    gameAbandon: () => ipcRenderer.invoke('game-abandon'),

    // 模型面板：连通测试（可带 target）/ 拉模型列表 / 模型设置预设
    testModel: (payload) => ipcRenderer.invoke('test-model', payload || {}),
    listModels: (payload) => ipcRenderer.invoke('list-models', payload || {}),
    saveModelPreset: (name) => ipcRenderer.invoke('save-model-preset', name),
    applyModelPreset: (name) => ipcRenderer.invoke('apply-model-preset', name),
    deleteModelPreset: (name) => ipcRenderer.invoke('delete-model-preset', name),

    // 预设（她的性格）
    getPresets: () => ipcRenderer.invoke('get-presets'),
    applyPreset: guardSave((id) => ipcRenderer.invoke('apply-preset', id)),
    savePresetParams: guardSave((params) => ipcRenderer.invoke('save-preset-params', params)),
    savePresetSegments: guardSave((overrides) => ipcRenderer.invoke('save-preset-segments', overrides)),

    // 事件监听（返回取消订阅函数）
    // 保存失败钩子（批A3）：上面 guardSave 包装的写 API 结果为 false（后端未连接）时回调
    onSaveFail: (cb) => { saveFailNotify = cb; },
    onMessage: (callback) => {
        const handler = (_event, msg) => callback(msg);
        ipcRenderer.on('ws-message', handler);
        return () => ipcRenderer.removeListener('ws-message', handler);
    },
    onStatus: (callback) => {
        const handler = (_event, status) => callback(status);
        ipcRenderer.on('ws-status', handler);
        return () => ipcRenderer.removeListener('ws-status', handler);
    },
    onPythonCrashed: (callback) => {
        const handler = (_event, code) => callback(code);
        ipcRenderer.on('python-crashed', handler);
        return () => ipcRenderer.removeListener('python-crashed', handler);
    },
});