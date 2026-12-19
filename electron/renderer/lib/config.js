/* ============================================================
   lib/config.js —— 前端配置：后端基址单一来源（P0-6 第2小批）
   渲染层所有指向本地后端的 HTTP/WS URL 一律从这里取基址，业务脚本
   禁止再散落硬编码 127.0.0.1:8765；为后续安卓「web 直连」第三态
   预留覆盖口（后续计划 F3）。
   加载方式：普通 <script> 顺序加载（与 protocol.js / lib/util.js 一致），
   不引入 type="module"，不破坏现有加载顺序语义；无第三方依赖。
   ============================================================ */
(function (global) {
  'use strict';

  // 桌面模式默认基址：本地 FastAPI 后端（127.0.0.1:8765，见 代码地图 §1）
  const DEFAULT_BACKEND_BASE = 'http://127.0.0.1:8765';

  // 覆盖口：宿主页 / preload 可在本脚本加载前置入 window.__AIGIRL_BACKEND__，
  // 后续安卓 web 直连第三态即经此覆盖，无需改动各业务脚本。
  const BACKEND_BASE =
    (typeof global.__AIGIRL_BACKEND__ === 'string' && global.__AIGIRL_BACKEND__.trim()) ||
    DEFAULT_BACKEND_BASE;

  // 拼 HTTP 资源 URL（头像 / 表情图 / 聊天配图等）；path 形如 /avatar/her
  function httpUrl(path) {
    const p = String(path == null ? '' : path).replace(/^\//, '');
    return `${BACKEND_BASE}/${p}`;
  }

  // 拼 WS URL：http→ws、https→wss。主窗当前走 electronAPI.sendWS IPC，
  // 此工具供后续直连模式 / 游戏壳等需要直连 WebSocket 的场景使用。
  function wsUrl(path) {
    const scheme = BACKEND_BASE.replace(/^http:/, 'ws:').replace(/^https:/, 'wss:');
    const p = String(path == null ? '' : path).replace(/^\//, '');
    return `${scheme}/${p}`;
  }

  global.BackendConfig = { BACKEND_BASE, httpUrl, wsUrl };
})(window);
