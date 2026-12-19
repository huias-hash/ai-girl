/* ============================================================
   mobile/app.js —— 手机套入口初始化（2026-12-09 第二套独立前端）
   职责：
   - 恒置手机态（window.__isPhone = true）；本页 <html data-form="phone"> 写死
   - 主题 / 主色 / 字号档 / 材质 / 减弱动效 尽早应用（与桌面 boot.js 同口径，避免闪烁）
   - 创建头像右上角未读角标节点，暴露打点 / 清零给 phone.js
   引擎脚本（../chat.js 等）在本文件之后加载。
   2026-12-11：底部 tab bar 删除，未读角标改挂 #hero-avatar（头像右上角）。
   ============================================================ */
(function () {
  'use strict';

  // 手机套恒为手机态
  window.__isPhone = true;

  const root = document.documentElement;
  root.dataset.theme = localStorage.getItem('theme') || 'light';
  const primary = localStorage.getItem('primary');
  if (primary && primary !== 'peach') root.dataset.primary = primary;
  const fontSize = localStorage.getItem('font-size');
  // 字号档默认必须 1.0（微信标准）；仅 localStorage 显式存了 large 才放大
  if (fontSize === 'large') root.dataset.fontSize = 'large';
  if (localStorage.getItem('material') === 'off') root.dataset.matOff = '';
  if (localStorage.getItem('reduce-motion') === '1') root.dataset.reduceMotion = '';

  // ---- 未读角标（头像右上角红点/数字） ----
  let unreadCount = 0;
  function badgeEl() {
    return document.querySelector('#hero-avatar .nav-unread');
  }
  function bumpUnread() {
    unreadCount += 1;
    const badge = badgeEl();
    if (badge) {
      badge.hidden = false;
      badge.textContent = unreadCount > 99 ? '99+' : String(unreadCount);
    }
  }
  function clearUnread() {
    unreadCount = 0;
    const badge = badgeEl();
    if (badge) badge.hidden = true;
  }
  window.__mobileBumpUnread = bumpUnread;
  window.__mobileClearUnread = clearUnread;

  // DOM 就绪后挂载角标节点（app.js 在 head 加载，此时 body 尚未解析）
  document.addEventListener('DOMContentLoaded', () => {
    const hero = document.getElementById('hero-avatar');
    if (hero && !hero.querySelector('.nav-unread')) {
      const span = document.createElement('span');
      span.className = 'nav-unread';
      span.hidden = true;
      hero.appendChild(span);
    }
  });
})();
