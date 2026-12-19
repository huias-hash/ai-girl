/* ============================================================
   lib/third-state.js —— 第三态（Web 直连）桥接 shim（2026-12-09 P1）
   三态判定唯一实现（结果写 window.__AIGIRL_MODE__）：
     electron：window.electronAPI 已存在（Electron preload）→ 原样不动
     live：    无 electronAPI，且 ?api=live，或（手机态 + localStorage 存了后端地址）
     mock：    其余 → 交 mock-api.js 注入假后端（浏览器预览）
   live 态把 Electron IPC 通道按同名语义落到直连 WebSocket（BackendConfig.wsUrl）；
   原生窗口能力（setZoom / onWinChrome / setWindowTheme / onShowView / openSettings /
   openGameWindow）在 WebView 无对应物 → 优雅降级 no-op，不抛错。
   连不上后端只报 disconnected 状态，绝不向真链路串 mock 数据。
   ============================================================ */
(function (global) {
  'use strict';

  if (global.electronAPI) { global.__AIGIRL_MODE__ = 'electron'; return; }

  const params = new URLSearchParams(location.search);
  const phone = document.documentElement.dataset.form === 'phone';
  const savedUrl = (localStorage.getItem('backend-url') || '').trim();
  const wantLive = params.get('api') === 'live';
  // 一次性令牌：?token= 优先，落 localStorage aigirl-token（壳侧注入同口径；桌面 Electron 态不走本脚本）。
  const authToken = (params.get('token') || localStorage.getItem('aigirl-token') || '').trim();
  if (params.get('token')) localStorage.setItem('aigirl-token', authToken);

  if (!(wantLive || (phone && savedUrl))) {
    global.__AIGIRL_MODE__ = 'mock';
    return;
  }

  // 第三态：后端基址覆盖传给 config.js（本脚本先于 config.js 加载，后者读 __AIGIRL_BACKEND__）
  if (savedUrl) global.__AIGIRL_BACKEND__ = savedUrl;
  global.__AIGIRL_MODE__ = 'live';

  const listeners = { message: [], status: [], crashed: [], saveFail: [] };
  let ws = null;
  let reconnectTimer = null;
  const queue = [];
  // 断线暂存：与 Electron 主进程 sendWS 同口径（聊天/游戏动作恢复后补发）
  const QUEUE_RE = /^(chat$|game_)/;

  const emitStatus = (s) => listeners.status.forEach((cb) => cb(s));

  function connect() {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    let url = BackendConfig.wsUrl('/ws');
    if (authToken) url += (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(authToken);
    ws = new WebSocket(url);
    ws.onopen = () => { emitStatus('connected'); flushQueue(); };
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (global.Protocol) global.Protocol.guard(msg, 's2c');
      listeners.message.forEach((cb) => cb(msg));
    };
    ws.onclose = () => {
      emitStatus('disconnected');
      reconnectTimer = setTimeout(connect, 2000);
    };
    ws.onerror = () => { /* onclose 兜底；不静默 mock */ };
  }

  function flushQueue() {
    while (queue.length && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(queue.shift()));
  }

  function sendRaw(type, payload) {
    const data = { type, payload: payload || {} };
    if (ws && ws.readyState === WebSocket.OPEN) { ws.send(JSON.stringify(data)); return true; }
    if (QUEUE_RE.test(type)) { if (queue.length >= 50) queue.shift(); queue.push(data); }
    return false;
  }

  function unsubscribe(list, cb) {
    return () => { const i = list.indexOf(cb); if (i >= 0) list.splice(i, 1); };
  }

  function notifySaveFail() { listeners.saveFail.forEach((cb) => cb()); }
  // 写通道：离线时回调保存失败钩子（与 Electron 主进程 guardSave 同口径）
  function guarded(fn) { return (...args) => { const ok = fn(...args); if (!ok) notifySaveFail(); return ok; }; }

  const api = {
    sendWS: (type, payload) => sendRaw(type, payload),
    sendChat: (message, images) => sendRaw('chat', { message, images: images || [] }),
    getSettings: () => sendRaw('get_settings', {}),
    saveSettings: guarded((s) => sendRaw('save_settings', s)),
    saveConfigKey: guarded((path, value) => sendRaw('save_config_key', { path, value })),
    getStats: () => sendRaw('get_stats', {}),
    getUsage: (p) => sendRaw('get_usage', p || {}),
    searchMessages: (q) => sendRaw('search_messages', { query: q }),
    loadMessages: (beforeId, aroundId) => sendRaw('load_messages', { before_id: beforeId, around_id: aroundId || null }),
    getPersona: () => sendRaw('get_persona', {}),
    updatePersona: guarded((f) => sendRaw('update_persona', f)),
    resetPersona: guarded(() => sendRaw('reset_persona', {})),
    setPersonaDefault: () => sendRaw('set_persona_default', {}),
    getMemories: () => sendRaw('get_memories', {}),
    getEvents: () => sendRaw('get_events', {}),
    toggleBookmark: (id, bookmarked) => sendRaw('toggle_bookmark', { message_id: id, bookmarked }),
    getBookmarks: (q, s) => sendRaw('get_bookmarks', { query: q || '', source: s || 'all' }),
    gameStart: (gt) => sendRaw('game_start', { game_type: gt || 'blackjack' }),
    gameBet: (amount) => sendRaw('game_bet', { amount }),
    gameAction: (action) => sendRaw('game_action', { action }),
    gameState: () => sendRaw('get_game_state', {}),
    gameAbandon: () => sendRaw('game_abandon', {}),
    testModel: (p) => sendRaw('test_model', p || {}),
    listModels: (p) => sendRaw('list_models', p || {}),
    saveModelPreset: (n) => sendRaw('save_model_preset', { name: n }),
    applyModelPreset: (n) => sendRaw('apply_model_preset', { name: n }),
    deleteModelPreset: (n) => sendRaw('delete_model_preset', { name: n }),
    getPresets: () => sendRaw('get_presets', {}),
    applyPreset: guarded((id) => sendRaw('apply_preset', { id })),
    savePresetParams: guarded((params) => sendRaw('save_preset_params', { params })),
    savePresetSegments: guarded((o) => sendRaw('save_preset_segments', { overrides: o })),

    // —— 原生窗口能力：WebView 无对应物，可选链降级 no-op（界面文档 §14-10） ——
    setZoom: () => false,
    onWinChrome: () => () => {},
    setWindowTheme: () => {},
    onShowView: () => () => {},
    openSettings: () => {},
    openGameWindow: () => {},

    onSaveFail: (cb) => { listeners.saveFail.push(cb); },
    onMessage: (cb) => { listeners.message.push(cb); return unsubscribe(listeners.message, cb); },
    onStatus: (cb) => { listeners.status.push(cb); return unsubscribe(listeners.status, cb); },
    onPythonCrashed: (cb) => { listeners.crashed.push(cb); return unsubscribe(listeners.crashed, cb); },
  };

  global.electronAPI = api;

  // BackendConfig 在后续脚本加载完成后再建连
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', connect);
  } else {
    connect();
  }
})(window);
