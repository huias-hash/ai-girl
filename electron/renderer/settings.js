/* ============================================================
   设置窗口壳逻辑：导航渲染 / 搜索 / 面板切换
   面板由 panels/*.js 通过 PanelRegistry.register 注册。
   ============================================================ */

const navList = document.getElementById('nav-list');
const contentInner = document.getElementById('content-inner');
const searchInput = document.getElementById('nav-search');

let currentSettings = null;      // 最近一次 settings 推送
let activePanelId = null;
let panelListeners = [];         // 当前面板注册的消息监听
let searchText = '';

// ============================================================
// 上下文：传给每个面板的 render(container, ctx)
// ============================================================

function makeCtx() {
  return {
    get settings() { return currentSettings; },
    api: window.electronAPI,
    toast,
    onMessage(fn) { panelListeners.push(fn); },
    refresh() { activate(activePanelId); },
  };
}

// ============================================================
// 面板激活
// ============================================================

function activate(id) {
  // 批B：旧 id / 别名先归一（preset→人格/性格预设、services→声音/本地引擎…），
  // 再到 hub 的 tab 状态里定位——旧深链与旧按钮不许失效。
  const hit = PanelRegistry.resolve(id);
  if (hit) {
    if (hit.tab) PanelRegistry.setTab(hit.id, hit.tab);
    id = hit.id;
  }
  const panel = PanelRegistry.all().find((p) => p.id === id);
  if (!panel) return;
  activePanelId = id;
  panelListeners = [];

  contentInner.innerHTML = '';
  contentInner.classList.remove('fade-in');
  void contentInner.offsetWidth; // 重启动画
  contentInner.classList.add('fade-in');

  // §3.1 面包屑「设置 / 当前面板」+ 清空上一面板注入的工具栏动作（必须早于 render，
  // 面板 render 里会往 #settings-actions 塞保存/还原等按钮）
  const crumb = document.getElementById('settings-crumb');
  if (crumb) crumb.textContent = panel.title;
  const actions = document.getElementById('settings-actions');
  if (actions) actions.innerHTML = '';

  contentInner.append(
    el('header', 'content-header', null,
      el('h1', 'content-title', { text: panel.title }),
      panel.desc ? el('p', 'content-desc', { text: panel.desc }) : null,
    ),
  );
  panel.render(contentInner, makeCtx());
  // Alpine 面板范式（重构方案 3.3.3）：声明式面板注入 DOM 后需手动初始化
  if (window.Alpine) {
    try { Alpine.initTree(contentInner); } catch (e) { console.error('Alpine initTree failed:', e); }
  }

  // 导航高亮（+ aria-current，§9：选中态不只靠颜色）
  navList.querySelectorAll('.nav-item').forEach((n) => {
    const on = n.dataset.id === id;
    n.classList.toggle('active', on);
    if (on) n.setAttribute('aria-current', 'page');
    else n.removeAttribute('aria-current');
  });
  // §3.1 面包屑「设置 / 当前面板」+ 清空上一面板注入的动作
  // 批B：hub 里的面包屑带 tab（「生活 · 日记」），否则从抽屉点「日记」进来
  // 只显示 hub 名会让人以为跳错了页。
  syncCrumb();
  document.getElementById('content').scrollTop = 0;
  // §7.4 ①：手机态激活面板即进 detail 态（list 导航隐藏内容区）
  if (window.__isPhone) document.getElementById('view-settings').dataset.stage = 'detail';
}

// ============================================================
// 面包屑：普通面板 = 面板名；hub = 「hub · 当前 tab」
// ============================================================

function syncCrumb() {
  const node = document.getElementById('settings-crumb');
  if (!node || !activePanelId) return;
  const panel = PanelRegistry.all().find((p) => p.id === activePanelId);
  if (!panel) return;
  const tabId = panel.hub ? PanelRegistry.tabOf(panel.id) : null;
  const tab = tabId && panel.tabs ? panel.tabs.find((t) => t.id === tabId) : null;
  node.textContent = tab ? `${panel.title} · ${tab.title}` : panel.title;
}

// ============================================================
// 设置工具栏（§3.1）：‹ 返回聊天 / 面包屑根节点
// ============================================================

document.getElementById('btn-settings-back')?.addEventListener('click', () => {
  // §7.4 ②：手机态 detail → 回 list（不切视图）；list → 回聊天
  if (window.__isPhone) {
    const vs = document.getElementById('view-settings');
    if (vs && vs.dataset.stage === 'detail') { vs.dataset.stage = 'list'; return; }
  }
  // 视图切换由 chat.js 的 syncMainNav 负责；这里走同一入口保证 aria 同步
  if (typeof window.__showView === 'function') window.__showView('chat');
  else {
    document.getElementById('view-settings')?.classList.remove('active');
    document.getElementById('view-chat')?.classList.add('active');
    window.__syncMainNav?.('chat');
  }
});
document.getElementById('crumb-root')?.addEventListener('click', () => {
  // §7.4 ③：手机态面包屑根只回 list，不跳面板；桌面行为不变（activate 第一个）
  if (window.__isPhone) { document.getElementById('view-settings').dataset.stage = 'list'; return; }
  const first = PanelRegistry.all()[0];
  if (first) activate(first.id);
});

// ============================================================
// 导航渲染（分组 + 搜索过滤）
// ============================================================

function visiblePanels() {
  return PanelRegistry.all().filter((p) => {
    if (p.hidden) return false;   // 批B：被收进 hub 的子面板不进导航
    if (searchText) {
      const q = searchText.toLowerCase();
      const hay = [p.title, p.group, ...(p.keywords || [])].join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderNav() {
  navList.innerHTML = '';
  const panels = visiblePanels();

  if (panels.length === 0) {
    navList.append(el('div', 'empty', { text: '没有匹配的设置项' }));
    return;
  }

  // 按 group 分组（批B：分组顺序由 hubs.js 声明——她 / 连接 / 应用，
  // 组内按 order 排，别让 script 加载顺序决定导航长相）
  const groups = new Map();
  for (const p of panels) {
    if (!groups.has(p.group)) groups.set(p.group, []);
    groups.get(p.group).push(p);
  }
  const order = PanelRegistry.groups();
  const rank = (g) => {
    const i = order.indexOf(g);
    return i < 0 ? order.length : i;
  };
  const groupEntries = [...groups.entries()]
    .sort((a, b) => rank(a[0]) - rank(b[0]));
  for (const [, items] of groupEntries) {
    items.sort((a, b) => (a.order || 100) - (b.order || 100));
  }

  for (const [group, items] of groupEntries) {
    const groupEl = el('div', 'nav-group', null,
      el('div', 'nav-group-title', { text: group }),
    );
    for (const p of items) {
      const item = el('button', 'nav-item', { 'data-id': p.id },
        p.icon ? el('span', 'nav-icon', { html: p.icon }) : null,
        el('span', 'truncate', { text: p.title }),
      );
      item.addEventListener('click', () => activate(p.id));
      groupEl.append(item);
    }
    navList.append(groupEl);
  }

  // 当前激活面板被过滤掉时，切到第一个可见面板
  if (!panels.some((p) => p.id === activePanelId)) {
    activate(panels[0].id);
  } else {
    navList.querySelectorAll('.nav-item').forEach((n) => {
      const on = n.dataset.id === activePanelId;
      n.classList.toggle('active', on);
      if (on) n.setAttribute('aria-current', 'page');
      else n.removeAttribute('aria-current');
    });
  }
}

// ============================================================
// 搜索
// ============================================================

searchInput.addEventListener('input', () => {
  searchText = searchInput.value.trim();
  renderNav();
});

// ============================================================
// 后端消息：更新 settings 快照 + 分发给当前面板
// ============================================================

window.electronAPI.onMessage((msg) => {
  if (msg.type === 'settings') {
    const firstArrival = currentSettings === null;
    currentSettings = msg.payload;
    // 首个面板可能先于 settings 渲染，数据到达后重渲染一次
    if (firstArrival && activePanelId) activate(activePanelId);
  }
  // 参数被归一/清除时的提示（2026-12-12 线上 400 故障）：后端 save_settings /
  // preset_params_saved 带 warnings[]，统一在这里弹 warning——绝不静默改用户填的值
  if (msg.type === 'settings_saved' || msg.type === 'preset_params_saved') {
    const warns = msg.payload?.warnings;
    if (Array.isArray(warns) && warns.length) {
      warns.forEach((w) => toast(w, 'warning'));
    }
  }
  for (const fn of panelListeners) {
    try { fn(msg); } catch (e) { console.error('[settings] 面板消息处理出错', e); }
  }
});

window.electronAPI.getSettings();

// 供主窗口导航调用：激活指定面板（null = 第一个可见面板）并同步主导航高亮
// 批B：走 resolve 而不是只查现成面板——旧 id 与 'services.searxng' 这类别名
// 本身不是面板 id，只查 all() 会静默什么都不做。
window.__activatePanel = (panelId) => {
  if (panelId) {
    if (PanelRegistry.resolve(panelId)) activate(panelId);
    else console.warn('[settings] 未知面板 id：', panelId);
    return;
  }
  const first = visiblePanels()[0];
  if (first) activate(first.id);
};

// 设置内部切换面板时，同步主窗口左侧导航高亮
// 批B：面板收成 hub 后，「日记 / 说说 / 游戏」这三个原来有一级导航按钮的入口
// 变成了「生活」hub 的 tab —— 停在对应 tab 上时一级导航也要亮对，不然点日记
// 亮的是「设置」。
const MAIN_NAV_TABS = {
  her_life: { diary: 'diary', moments: 'moments', game: 'game' },
};
function mainNavIdFor(hubId) {
  const tab = PanelRegistry.tabOf(hubId);
  const map = MAIN_NAV_TABS[hubId];
  if (map && tab && map[tab]) return map[tab];
  return 'settings';
}

const _origActivate = activate;
activate = function (id) {
  const hit = PanelRegistry.resolve(id);
  _origActivate(id);
  if (typeof window.__syncMainNav === 'function') {
    window.__syncMainNav(hit ? mainNavIdFor(hit.id) : 'settings');
  }
};

// hub 内部切 tab（点 tab / 方向键）不会走 activate，这里补一次一级导航同步 + 面包屑
window.addEventListener('settings:tab', (e) => {
  const hub = e.detail && e.detail.hub;
  if (!hub || hub !== activePanelId) return;
  syncCrumb();
  if (typeof window.__syncMainNav === 'function') window.__syncMainNav(mainNavIdFor(hub));
});

// 面板深度定位：?panel=xxx（兼容旧链接）
function navigateFromRequest(panel) {
  if (!panel) return;
  const target = PanelRegistry.all().find((p) => p.id === panel);
  if (target) activate(target.id);
}
navigateFromRequest(new URLSearchParams(location.search).get('panel'));

// 初始渲染
renderNav();
if (!activePanelId) {
  const first = visiblePanels()[0];
  if (first) activate(first.id);
}

// ============================================================
// 保存失败可见（批A3）：写 API 由 preload guardSave 统一包装
// （contextBridge 暴露对象在渲染层不可改写，旧死包装已删），
// 后端未连接（WS 断开，main 返回 false）时回调此处弹提示
// ============================================================

// 存在性守卫：mock 预览模式（非 Electron，mock-api.js 注入）无此钩子
if (typeof window.electronAPI.onSaveFail === 'function') {
  window.electronAPI.onSaveFail(() => toast('后端未连接，保存失败。请确认已启动可栗后端', 'error'));
}

// ============================================================
// 界面缩放档位恢复（批C5）：外观面板三档存 localStorage('ui-zoom')。
// 设置视图内嵌主窗（无独立窗口），与 chat.js 同窗同 localStorage，
// 两处恢复调用幂等（同一 webContents 设同一因子）；存在性守卫同上（mock 预览无 setZoom）。
// 裸块包裹：与 chat.js 同 document 加载，顶层 const 共享全局词法作用域会重名报错
// ============================================================
{
  const z = parseFloat(localStorage.getItem('ui-zoom') || '1');
  if (z && z !== 1 && typeof window.electronAPI.setZoom === 'function') {
    window.electronAPI.setZoom(z);
  }
}
