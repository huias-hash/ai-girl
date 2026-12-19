/* ============================================================
   PanelRegistry —— 设置面板注册表（HIG 改版 P0-2）
   新模块接入方式：新建 panels/xxx.js，调用 PanelRegistry.register(...)，
   再在 index.html 追加一行 <script>。导航、搜索、高级过滤自动生效。
   组件工具全部按 HIG §6 输出：开关 = <button role="switch">、图标 = 24 viewBox
   线性 sprite（#i-*）、行 = .field（inset list 行）、卡片 = .card。
   ============================================================ */

const PanelRegistry = (() => {
  const panels = [];
  const aliases = new Map();   // 旧面板 id → { hub, tab }：旧深链 / 旧按钮不许失效（批B）
  const tabState = new Map();  // hub id → 当前 tab id（切走再回来还是那一页）
  let groupOrder = [];         // 导航分组顺序（由 hubs.js 声明，避免注册顺序决定分组序）

  /**
   * 注册一个设置面板
   * @param {object} def
   *   id        唯一标识，如 'model'
   *   group     分组名（批B：她 / 连接 / 应用）
   *   title     导航显示名
   *   desc      面板顶部描述
   *   icon      内联 SVG 字符串（可选，取 ICONS.xxx）
   *   layer     'basic' | 'advanced'（advanced 需打开"显示高级设置"才出现在导航）
   *   order     同组内排序（小在前，默认 100）
   *   hidden    true = 不进导航，只作为某个 hub 的 tab 挂载（批B）
   *   keywords  搜索关键词数组
   *   render(container, ctx, opts)  渲染函数；ctx = { settings, api, toast, refresh }
   */
  function register(def) {
    if (!def || !def.id || !def.title || typeof def.render !== 'function') {
      console.error('[PanelRegistry] 无效的面板定义', def);
      return;
    }
    panels.push({
      group: '常规',
      layer: 'basic',
      order: 100,
      hidden: false,
      keywords: [],
      ...def,
    });
  }

  /**
   * 注册「枢纽」：一个导航项里装多页 tab，每页复用既有面板的 render（不重写面板）。
   * @param {object} def
   *   tabs: [{ id, title, desc, panelId, section }]
   *         panelId 指向已注册的面板；section 透传给该面板 render 的第三参
   *         （同一个面板可被两个 hub 挂载，例如 services 的 SearXNG 段与本地引擎段）。
   */
  function registerHub(def) {
    // 只挂**已经加载**的面板：手机端不加载 services.js（本地服务只在桌面有意义），
    // 于是「声音/本地引擎」「搜索与联网/SearXNG」两页在手机上自然不出现。
    const tabs = (def.tabs || []).filter((t) => t && t.id && t.panelId
      && panels.some((p) => p.id === t.panelId));
    if (!tabs.length) {
      console.error('[PanelRegistry] hub 没有可用 tab', def);
      return;
    }
    const hubId = def.id;
    // 旧 id → 本 hub 的 tab（首个映射生效；重复映射时以先注册的 hub 为准，
    // 例如 services 面板同时挂在「声音/本地引擎」和「搜索与联网/SearXNG」，旧
    // services 深链落到先注册的「声音」）
    for (const t of tabs) {
      if (!aliases.has(t.panelId)) aliases.set(t.panelId, { hub: hubId, tab: t.id });
    }
    // 搜索能命中 tab 标题与子面板关键词（「语音识别」搜得到「声音」）
    const kw = [...(def.keywords || [])];
    for (const t of tabs) {
      kw.push(t.title);
      const p = panels.find((x) => x.id === t.panelId);
      if (p && p.keywords) kw.push(...p.keywords);
    }
    const panel = {
      group: '常规', layer: 'basic', order: 100, hidden: false,
      ...def,
      hub: true,
      tabs,
      keywords: kw,
      render: (container, ctx) => renderHub(panel, container, ctx),
    };
    panels.push(panel);
  }

  /** 批量下标 hidden：不进导航、只作 hub 的 tab（面板本身一行不动） */
  function hide(ids) {
    for (const id of ids) {
      const p = panels.find((x) => x.id === id);
      if (p) p.hidden = true;
      else console.warn('[PanelRegistry] hide 找不到面板', id);
    }
  }

  /** 改既有面板的导航元信息（分组/排序/标题），信息架构只在 hubs.js 一处声明 */
  function patch(id, props) {
    const p = panels.find((x) => x.id === id);
    if (!p) { console.warn('[PanelRegistry] patch 找不到面板', id); return; }
    Object.assign(p, props || {});
  }

  /** 显式别名（默认由 registerHub 按 panelId 自动建；此处给特例兜底） */
  function alias(from, hub, tab) { aliases.set(from, { hub, tab }); }

  /** 旧 id → { id: hubId, tab }；找不到返回 null */
  function resolve(id) {
    if (!id) return null;
    const a = aliases.get(id);
    if (a) return { id: a.hub, tab: a.tab };
    const p = panels.find((x) => x.id === id);
    return p ? { id: p.id, tab: null } : null;
  }

  function setTab(hubId, tabId) { if (tabId) tabState.set(hubId, tabId); }
  function tabOf(hubId) { return tabState.get(hubId) || null; }
  function setGroupOrder(list) { groupOrder = (list || []).slice(); }
  function groups() { return groupOrder.slice(); }

  function all() { return panels.slice(); }

  /**
   * hub 渲染：顶部一条 tab（复用 .segmented 规格），下面挂当前子面板。
   * 切 tab 只换下半部分，不清导航高亮、不动面包屑。
   */
  function renderHub(def, container, ctx) {
    const tabs = def.tabs;
    const wrap = el('div', 'hub');
    const bar = el('div', 'segmented hub-tabs', {
      role: 'tablist', 'aria-label': `${def.title}分页`,
    });
    const body = el('div', 'hub-body', { role: 'tabpanel' });
    const buttons = new Map();

    const mount = (tabId) => {
      const tab = tabs.find((t) => t.id === tabId) || tabs[0];
      tabState.set(def.id, tab.id);
      for (const [id, b] of buttons) {
        const on = id === tab.id;
        b.classList.toggle('active', on);
        b.setAttribute('aria-checked', String(on));
        b.setAttribute('aria-selected', String(on));
        b.tabIndex = on ? 0 : -1;
      }
      // 子面板会往工具栏塞保存/还原：换页先清干净，免得上一页的按钮留在原地
      const slot = document.getElementById('settings-actions');
      if (slot) slot.innerHTML = '';
      body.innerHTML = '';
      body.setAttribute('aria-labelledby', `tabbtn-${def.id}-${tab.id}`);

      const host = el('div', 'hub-tab-body');
      body.append(
        el('div', 'section-title', { text: tab.title }),
        tab.desc ? el('div', 'hub-tab-desc', { text: tab.desc }) : null,
        host,
      );
      const sub = panels.find((p) => p.id === tab.panelId);
      if (!sub) {
        host.append(el('div', 'empty', { text: '这一页还没准备好' }));
        return;
      }
      sub.render(host, ctx, { section: tab.section || '', hub: def.id, tab: tab.id });
      // Alpine 面板（声明式）注入后需手动初始化（同 settings.js 的 initTree）
      if (window.Alpine) {
        try { Alpine.initTree(host); } catch (e) { console.error('Alpine initTree failed:', e); }
      }
      // 切 tab 后通知壳：一级导航高亮要跟着 tab 走（日记 / 说说 / 游戏）
      window.dispatchEvent(new CustomEvent('settings:tab', {
        detail: { hub: def.id, tab: tab.id },
      }));
    };

    for (const t of tabs) {
      const b = el('button', '', {
        type: 'button',
        role: 'tab',
        id: `tabbtn-${def.id}-${t.id}`,
        'data-tab': t.id,
        'aria-checked': 'false',
        text: t.title,
      });
      b.addEventListener('click', () => mount(t.id));
      b.addEventListener('keydown', (e) => {
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
        e.preventDefault();
        const idx = tabs.findIndex((x) => x.id === (tabState.get(def.id) || tabs[0].id));
        const next = tabs[(idx + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
        mount(next.id);
        buttons.get(next.id)?.focus();
      });
      bar.append(b);
      buttons.set(t.id, b);
    }

    wrap.append(bar, body);
    container.append(wrap);
    mount(tabState.get(def.id) || tabs[0].id);
  }

  return {
    register, registerHub, hide, patch, alias, resolve, setTab, tabOf,
    setGroupOrder, groups, all,
  };
})();

/* ---------- 小组件工具：供各 panel 快速搭 field 结构 ---------- */

/** 创建元素：el('div', 'class-name', {attrs}, children...) */
function el(tag, className, attrs, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'text') node.textContent = v;
      else if (k === 'html') node.innerHTML = v;
      else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
  }
  for (const c of children.flat()) {
    if (c == null) continue;
    node.append(c.nodeType ? c : document.createTextNode(c));
  }
  return node;
}

/** 图标：取 index.html 里的 sprite 符号（24 viewBox / stroke 1.5） */
function icon(name, cls = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', ('ic ' + cls).trim());
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  return svg;
}

/** 设置行：label(标题+描述) 左，控件右（aria-labelledby 指回标题） */
let _fieldSeq = 0;
function fieldRow(title, desc, control, opts = {}) {
  const id = opts.id || `fld-${++_fieldSeq}`;
  const labelEl = el('div', 'field-label', null,
    el('div', 'field-title', { id: `${id}-t`, text: title }),
    desc ? el('div', 'field-desc', { text: desc }) : null,
  );
  const ctrl = el('div', 'field-control' + (opts.autoWidth ? ' auto-width' : ''), null, control);
  const row = el('div', 'field' + (opts.className ? ' ' + opts.className : ''), null, labelEl, ctrl);
  // 开关等控件用 aria-labelledby 指向行标题（§6.3）
  const focusable = control && control.nodeType === 1 ? control : null;
  const inner = focusable && focusable.matches('.switch, input, select, textarea') ? focusable
    : ctrl.querySelector('.switch, input, select, textarea');
  if (inner && !inner.getAttribute('aria-labelledby') && !inner.getAttribute('aria-label')) {
    inner.setAttribute('aria-labelledby', `${id}-t`);
  }
  return row;
}

/** 开关组件（§6.3）：<button role="switch" aria-checked>，38×22，可键盘 Space/Enter */
function makeSwitch(initial, onChange) {
  const sw = el('button', 'switch' + (initial ? ' on' : ''), {
    type: 'button',
    role: 'switch',
    'aria-checked': String(!!initial),
  });
  const api = {
    node: sw,
    get: () => sw.getAttribute('aria-checked') === 'true',
    set: (v) => {
      sw.classList.toggle('on', !!v);
      sw.setAttribute('aria-checked', String(!!v));
    },
  };
  sw.addEventListener('click', () => {
    api.set(!api.get());
    onChange && onChange(api.get());
  });
  return api;
}

/** 分段控件（§6.4）：单轨 + role=radiogroup，段按钮 role=radio + aria-checked */
function makeSegmented(items, initialValue, onChange, opts = {}) {
  const wrap = el('div', 'segmented', { role: 'radiogroup', 'aria-label': opts.label || '' });
  const buttons = items.map((it) => {
    const b = el('button', it.value === initialValue ? 'active' : '', {
      type: 'button',
      role: 'radio',
      'aria-checked': String(it.value === initialValue),
      'data-value': it.value,
      text: it.label,
    });
    b.addEventListener('click', () => {
      api.set(it.value);
      onChange && onChange(it.value);
    });
    // 左右方向键切换（§6.4）
    b.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      const idx = items.findIndex((x) => x.value === api.get());
      const next = items[(idx + (e.key === 'ArrowRight' ? 1 : items.length - 1)) % items.length];
      api.set(next.value);
      onChange && onChange(next.value);
      wrap.querySelector(`[data-value="${next.value}"]`)?.focus();
    });
    wrap.append(b);
    return b;
  });
  const api = {
    node: wrap,
    get: () => (wrap.querySelector('[aria-checked="true"]') || {}).dataset?.value,
    set: (v) => {
      buttons.forEach((b) => {
        const on = b.dataset.value === String(v);
        b.classList.toggle('active', on);
        b.setAttribute('aria-checked', String(on));
      });
    },
  };
  return api;
}

/** 卡片分组 */
function card(...rows) {
  return el('div', 'card', null, ...rows);
}

/** Toast（右上角，§4.6；aria-live 由 #toast-root 承担） */
function toast(msg, type = '') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const iconName = type === 'error' ? 'x-circle' : type === 'success' ? 'check-circle'
    : type === 'warning' ? 'warning' : 'info';
  const t = el('div', 'toast' + (type ? ' ' + type : ''), null, icon(iconName), el('span', null, null, msg));
  root.append(t);
  setTimeout(() => { t.style.opacity = '0'; t.style.transition = 'opacity .3s'; }, 2600);
  setTimeout(() => t.remove(), 3000);
}

/** Sheet 确认（§4.6/§5.3）：返回 Promise<boolean>；危险操作默认焦点在「取消」 */
function sheetConfirm(opts) {
  const o = typeof opts === 'string' ? { desc: opts } : (opts || {});
  return new Promise((resolve) => {
    const prevFocus = document.activeElement;
    const mask = el('div', 'sheet-mask');
    const box = el('div', 'sheet', { role: 'dialog', 'aria-modal': 'true' });
    const title = o.title || '确认操作';
    box.setAttribute('aria-label', title);
    const btnCancel = el('button', 'btn', { type: 'button', text: o.cancelText || '取消' });
    const btnOk = el('button', 'btn ' + (o.danger ? 'btn-danger' : 'btn-primary'), {
      type: 'button', text: o.okText || '确定',
    });
    box.append(
      el('div', 'sheet-title', { text: title }),
      o.desc ? el('div', 'sheet-desc', { text: o.desc }) : null,
      el('div', 'sheet-actions', null, btnCancel, btnOk),
    );
    mask.append(box);
    document.body.append(mask);
    const done = (v) => {
      mask.remove();
      document.removeEventListener('keydown', onKey, true);
      try { prevFocus && prevFocus.focus(); } catch { /* 已卸载 */ }
      resolve(v);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); done(false); }
      if (e.key === 'Tab') {
        e.preventDefault();
        (document.activeElement === btnCancel ? btnOk : btnCancel).focus();
      }
    };
    document.addEventListener('keydown', onKey, true);
    btnCancel.addEventListener('click', () => done(false));
    btnOk.addEventListener('click', () => done(true));
    mask.addEventListener('click', (e) => { if (e.target === mask) done(false); });
    // 危险确认默认焦点在「取消」（§4.6）
    (o.danger ? btnCancel : btnOk).focus();
  });
}

/** SVG 图标库（sprite 引用；24 viewBox / stroke 1.5，见 index.html #i-*） */
const ICONS = {
  preset: '<svg class="ic" aria-hidden="true"><use href="#i-chat"/></svg>',
  model: '<svg class="ic" aria-hidden="true"><use href="#i-speaker"/></svg>',
  persona: '<svg class="ic" aria-hidden="true"><use href="#i-face"/></svg>',
  appearance: '<svg class="ic" aria-hidden="true"><use href="#i-pencil"/></svg>',
  token: '<svg class="ic" aria-hidden="true"><use href="#i-history"/></svg>',
  memory: '<svg class="ic" aria-hidden="true"><use href="#i-note"/></svg>',
  system: '<svg class="ic" aria-hidden="true"><use href="#i-gear"/></svg>',
  advanced: '<svg class="ic" aria-hidden="true"><use href="#i-sliders"/></svg>',
  proactive: '<svg class="ic" aria-hidden="true"><use href="#i-speaker"/></svg>',
  search: '<svg class="ic" aria-hidden="true"><use href="#i-search"/></svg>',
  about: '<svg class="ic" aria-hidden="true"><use href="#i-info"/></svg>',
  moments: '<svg class="ic" aria-hidden="true"><use href="#i-moments"/></svg>',
  diary: '<svg class="ic" aria-hidden="true"><use href="#i-diary"/></svg>',
  data: '<svg class="ic" aria-hidden="true"><use href="#i-download"/></svg>',
  game: '<svg class="ic" aria-hidden="true"><use href="#i-game"/></svg>',
  shop: '<svg class="ic" aria-hidden="true"><use href="#i-star"/></svg>',
  lastprompt: '<svg class="ic" aria-hidden="true"><use href="#i-note"/></svg>',
};
