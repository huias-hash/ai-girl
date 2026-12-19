/* ============================================================
   mobile/phone.js —— 手机专属行为装配（2026-12-09 第二套独立前端；2026-12-11 微信基准重构）
   引擎脚本（../chat.js / ../settings.js / ../bookmarks/drawer.js）之后装配。
   本文件只做引擎闭包外可独立接线的手机行为：
     - proactive_push 推送 → androidBridge.notifyProactive + 未读角标打点
     - Kotlin 回调 __aigirlUnread / __aigirlOpenMessage（前台打点 / 通知回跳定位）
     - 头像抽屉（#nav-drawer，Telegram 式；与收藏 #drawer 互斥）+ 路由
     - 长按菜单追加「转成语语音」（复用引擎隐藏按钮的 click 处理，不复制其逻辑）
     - 「…」菜单追加 主题 / 字号档（跳 appearance 面板）
     - 返回键分层覆写；时间戳 ≥5 分钟间隔重算显隐；关于页版本注入
   闭包绑定的行为（长按 450ms 菜单、设置 list↔detail drill-down、游戏桥 showGame）
   仍在共享引擎脚本按 window.__isPhone 分支生效；桌面端这些分支不进入。
   ============================================================ */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);

  // sprite 图标：必须用 SVG 命名空间创建。document.createElement('svg') 建出来的是
  // HTML 命名空间下的未知元素，图标位一片空白（真机回归 0.2.3：更多菜单三行左侧空栏）。
  // 与桌面 panels/registry.js icon() 同范式（类名带 ic，尺寸走 .menu-pop button svg 规则）。
  const SVG_NS = 'http://www.w3.org/2000/svg';
  function spriteIcon(symbol) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'ic');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS(SVG_NS, 'use');
    use.setAttribute('href', '#i-' + symbol);
    svg.appendChild(use);
    return svg;
  }

  // 主动消息推送：交 Kotlin 弹系统通知（前台只记未读角标）；桥缺席时不动作，气泡仍由
  // 引擎的 proactive_message 通道渲染，绝不静默丢消息。
  if (window.electronAPI && typeof window.electronAPI.onMessage === 'function') {
    window.electronAPI.onMessage((msg) => {
      if (!msg || msg.type !== 'proactive_push') return;
      const p = msg.payload || {};
      if (window.androidBridge?.notifyProactive) {
        window.androidBridge.notifyProactive(
          p.title || '', p.body || '', p.notif_key || '',
          p.action || '', p.message_id == null ? '' : String(p.message_id));
      }
      window.__mobileBumpUnread?.();
    });
  }

  // Kotlin 前台态回调：消息到达但 App 在前台 → 只闪角标，不弹系统通知
  window.__aigirlUnread = () => window.__mobileBumpUnread?.();

  // 通知点击回主界面后由 Kotlin 回调：清角标并定位到那条消息。
  // 仅在已加载消息里直查；未加载的深历史不补拉（与引擎 highlightInChat 同口径，闭包外实现）。
  window.__aigirlOpenMessage = (rawId) => {
    window.__mobileClearUnread?.();
    const id = Number(rawId);
    if (!Number.isFinite(id) || id <= 0) return;
    const el = document.querySelector(`[data-id="${id}"]`);
    if (!el) return;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    el.querySelectorAll('.bubble').forEach((b) => b.classList.add('highlight'));
  };

  // ============================================================
  // 连接状态细条：复用引擎既有 onStatus WS 状态通道（不新开连接）。
  // 冷启动「连接中…」；disconnected「已断开，正在重连…」；断线后首连「已恢复」2s 后隐去。
  // 既有 #banner（48dp 卡片，带重试/设置）保留给终态/崩溃/端口占用；本细条只做轻量在线态。
  // ============================================================
  const connStrip = (() => {
    let el = null;
    let recoverTimer = null;
    let prev = null;
    function ensure() {
      if (el) return el;
      el = document.createElement('div');
      el.id = 'phone-conn-strip';
      el.className = 'phone-conn-strip hidden';
      el.setAttribute('role', 'status');
      const msg = document.createElement('span');
      msg.id = 'phone-conn-strip-msg';
      el.appendChild(msg);
      const chat = $('chat-container');
      if (chat && chat.parentNode) chat.parentNode.insertBefore(el, chat);
      else document.body.prepend(el);
      return el;
    }
    function show(text, kind) {
      const e = ensure();
      e.classList.remove('hidden', 'ok', 'warn');
      e.classList.add(kind);
      e.querySelector('#phone-conn-strip-msg').textContent = text;
    }
    function hide() { if (el) el.classList.add('hidden'); }
    return {
      set(status) {
        if (status === 'connected') {
          if (prev === 'disconnected') {
            show('已恢复', 'ok');
            clearTimeout(recoverTimer);
            recoverTimer = setTimeout(hide, 2000);
          } else {
            hide();
          }
        } else if (status === 'disconnected') {
          clearTimeout(recoverTimer);
          show('已断开，正在重连…', 'warn');
        } else {
          show('连接中…', 'warn');
        }
        prev = status;
      },
      hide,
    };
  })();
  if (window.electronAPI && typeof window.electronAPI.onStatus === 'function') {
    window.electronAPI.onStatus((status) => connStrip.set(status));
  }
  connStrip.set('connecting');
  window.__mobileConnStrip = connStrip;  // 探针 / 调试钩子

  // ============================================================
  // 键盘弹起兜底：visualViewport 高度变化 → 按差值抬高 #input-area；
  // vv 收缩不到位时，取 Kotlin insets 通道写的 __kbInsetPx 兜底补齐。
  // 不新开连接、不改引擎发送逻辑。
  // ============================================================
  function applyKeyboardGuard() {
    const root = document.documentElement;
    const vv = window.visualViewport;
    let off = 0;
    if (vv) off = Math.max(0, Math.round(window.innerHeight - vv.height));
    // visualViewport 优先；insets 兜底只在 vv 报不到收缩时补齐。
    const inset = Math.max(0, Number(window.__kbInsetPx) || 0);
    if (inset > off) off = inset;
    root.style.setProperty('--kb-offset', off + 'px');
    root.classList.toggle('kb-open', off > 8);
  }
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', applyKeyboardGuard);
    window.visualViewport.addEventListener('scroll', applyKeyboardGuard);
  }
  applyKeyboardGuard();
  window.__mobileKeyboardGuard = applyKeyboardGuard;  // 探针 / 调试钩子

  // ============================================================
  // 头像抽屉（#nav-drawer）：与收藏 #drawer 互斥，同时只开一个
  // ============================================================
  const navDrawer = () => $('nav-drawer');
  const navMask = () => $('nav-drawer-mask');
  const bookmarksDrawer = () => $('drawer');

  const navDrawerOpen = () => {
    const d = navDrawer();
    return !!(d && !d.classList.contains('hidden'));
  };

  // 版本号来源优先级：Kotlin 注入 __aigirlAppVersion → 桥 appVersion() → 回落 'web'
  // 构建时间 / pck 时间：桥方法缺位时回落 '—'，不自造数据。
  // 注意：Android JS 桥方法必须挂在注入对象上调用（fn.call(obj)）；
  // 直接把方法引用摘出来裸调会抛 "non-injected object"，取值回落 '—'。
  function bridgeCall(obj, fn) {
    try { return typeof fn === 'function' ? fn.call(obj) : undefined; } catch (_) { return undefined; }
  }
  function resolveAppVersion() {
    if (typeof window.__aigirlAppVersion === 'string' && window.__aigirlAppVersion) {
      return window.__aigirlAppVersion;
    }
    const v = bridgeCall(window.androidBridge, window.androidBridge?.appVersion);
    return (typeof v === 'string' && v) || 'web';
  }
  function resolveBuildTime() {
    const v = bridgeCall(window.androidBridge, window.androidBridge?.appBuildTime);
    return v ? String(v) : '—';
  }
  function resolvePckTime() {
    const v = bridgeCall(window.androidBridge, window.androidBridge?.appPckTime);
    return v ? String(v) : '—';
  }

  function syncDrawerHeader() {
    const hero = $('hero-avatar');
    const av = $('nav-drawer-avatar');
    if (hero && av) {
      const dot = hero.querySelector('#status-dot');
      av.innerHTML = '';
      [...hero.childNodes].forEach((n) => { if (n !== dot) av.appendChild(n.cloneNode(true)); });
    }
    const name = $('character-name');
    const dn = $('nav-drawer-name');
    if (name && dn) dn.textContent = name.textContent;
    // 亲密度胶囊 #rel-chip 由引擎既有状态填充；抽屉头不另出一行重复小字（已删 #nav-drawer-rel）
    const ver = $('nav-drawer-version');
    if (ver) ver.textContent = `版本 ${resolveAppVersion()}`;
  }

  let navFocusReturn = null;

  function openNavDrawer() {
    const bm = bookmarksDrawer();
    if (bm && !bm.classList.contains('hidden')) bm.classList.add('hidden');
    navMask()?.classList.remove('hidden');
    navDrawer()?.classList.remove('hidden');
    syncDrawerHeader();
    navFocusReturn = document.activeElement;
  }

  function closeNavDrawer(restoreFocus = true) {
    navMask()?.classList.add('hidden');
    navDrawer()?.classList.add('hidden');
    // 抽屉关闭后焦点回到头像入口（微信/Telegram 惯例）；路由跳转不回焦（由目标页接管）
    if (restoreFocus) {
      const hero = $('hero-avatar');
      if (hero) hero.focus();
      else if (navFocusReturn && typeof navFocusReturn.focus === 'function') navFocusReturn.focus();
    }
    navFocusReturn = null;
  }

  // 路由：游戏走安卓桥；日记/说说/关于/设置进设置视图；收藏触发既有按钮
  function route(routeName) {
    closeNavDrawer(false);
    const vs = $('view-settings');
    switch (routeName) {
      case 'game':
        window.androidBridge?.showGame?.('');
        break;
      case 'diary':
      case 'moments':
      case 'about':
        window.__showView('settings');
        window.__activatePanel(routeName);
        if (vs) vs.dataset.stage = 'detail';
        break;
      case 'settings':
        window.__showView('settings');
        window.__activatePanel(null);
        if (vs) vs.dataset.stage = 'list';
        break;
      case 'bookmarks':
        $('btn-bookmarks')?.click();
        break;
      default:
        break;
    }
  }

  document.querySelectorAll('.nav-drawer-item[data-route]').forEach((btn) => {
    btn.addEventListener('click', () => route(btn.dataset.route));
  });

  const hero = $('hero-avatar');
  hero?.addEventListener('click', () => (navDrawerOpen() ? closeNavDrawer() : openNavDrawer()));
  hero?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openNavDrawer(); }
  });
  navMask()?.addEventListener('click', closeNavDrawer);

  // 未读角标：引擎 renderCharAvatar 会 textContent 重建头像把角标抹掉，观察器兜底补回
  function ensureBadge() {
    const h = $('hero-avatar');
    if (h && !h.querySelector('.nav-unread')) {
      const s = document.createElement('span');
      s.className = 'nav-unread';
      s.hidden = true;
      h.appendChild(s);
    }
  }
  ensureBadge();
  if (hero) new MutationObserver(ensureBadge).observe(hero, { childList: true });

  // 收藏抽屉一旦经既有链路打开，关掉导航抽屉（互斥）
  const bm = bookmarksDrawer();
  if (bm) {
    new MutationObserver(() => {
      if (!bm.classList.contains('hidden')) closeNavDrawer();
    }).observe(bm, { attributes: true, attributeFilter: ['class'] });
  }

  // 返回键分层：弹层（长按/表情/音频/附件/更多/sheet/搜索）→ 收藏抽屉 → 设置 drill-down
  // 先由引擎原实现逐层收；引擎交回 false 后再关导航抽屉（弹层 > 抽屉 > 页面 > 聊天）。
  const origAndroidBack = window.__androidBack;
  window.__androidBack = () => {
    if (typeof origAndroidBack === 'function' && origAndroidBack()) return true;
    if (navDrawerOpen()) { closeNavDrawer(); return true; }
    return false;
  };

  // 回到聊天视图时清未读角标（包裹引擎 __showView，内部直调 showView 的路径不经过这里）
  const origShowView = window.__showView;
  window.__showView = (name) => {
    if (name === 'chat') window.__mobileClearUnread?.();
    if (typeof origShowView === 'function') origShowView(name);
  };

  // ============================================================
  // 长按菜单追加「转成语语音」：引擎每次 openMsgMenu 重建 #ctx-menu，
  // 所以在菜单由 hidden 变可见时再追加；点击复用既有隐藏 .tts-make-voice 的 click 处理。
  // ============================================================
  const chatMessages = $('chat-messages');
  let ctxMessageId = null;

  chatMessages?.addEventListener('pointerdown', (e) => {
    const m = e.target.closest?.('.message');
    ctxMessageId = m && m.dataset.id ? m.dataset.id : null;
  }, true);

  let ctxBusy = false;
  function refreshCtxTtsItem() {
    if (ctxBusy) return;  // 重入闸：注入期间不再响应 mutation
    const menu = $('ctx-menu');
    if (!menu || menu.classList.contains('hidden')) return;
    if (!ctxMessageId) return;
    const sel = `.message[data-id="${CSS.escape(ctxMessageId)}"]`;
    const msg = document.querySelector(sel);
    const btn = msg?.querySelector('.tts-make-voice');
    if (!btn) return;  // 该条没有可转语音按钮（闸关 / 已成语音）→ 不插项
    const label = (btn.textContent || '').trim() || '转成语语音';
    const old = menu.querySelector('.phone-ctx-tts');
    if (old && old.querySelector('span').textContent === label) return;  // 查重：已存在则不动
    ctxBusy = true;
    try {
      menu.querySelectorAll('.phone-ctx-tts').forEach((n) => n.remove());
      const item = document.createElement('button');
      item.type = 'button';
      item.setAttribute('role', 'menuitem');
      item.className = 'phone-ctx-tts';
      const span = document.createElement('span');
      span.textContent = label;
      item.append(spriteIcon('speaker'), span);
      item.addEventListener('click', () => {
        document.querySelector(`${sel} .tts-make-voice`)?.click();
      });
      menu.append(item);
    } finally {
      ctxBusy = false;
    }
  }

  const ctxMenu = $('ctx-menu');
  if (ctxMenu) {
    // 只盯节点本身的 class 变化（hidden→可见），不看 subtree/childList，避免自触发循环
    new MutationObserver(refreshCtxTtsItem).observe(ctxMenu, {
      attributes: true, attributeFilter: ['class'],
    });
  }

  // ============================================================
  // 「…」菜单追加：主题 / 字号档（跳 appearance 面板）+ 重新加载聊天记录。
  // 注：库内无清空聊天记录能力，本项只重拉最近一屏历史（安全可逆），不做假删除；
  // 「清空会话」需后端能力，未实现（规格文档 §5 已记）。
  // ============================================================
  function openAppearancePanel() {
    window.__showView('settings');
    window.__activatePanel('appearance');
    const vs = $('view-settings');
    if (vs) vs.dataset.stage = 'detail';
  }

  function reloadHistory() {
    if (typeof window.electronAPI?.loadMessages === 'function') {
      window.electronAPI.loadMessages(null);
    }
    if (typeof toast === 'function') toast('已重新加载最近聊天记录（未删除消息）', 'info');
  }

  let moreBusy = false;
  function refreshMoreExtras() {
    if (moreBusy) return;  // 重入闸
    const menu = $('more-menu');
    if (!menu || menu.classList.contains('hidden')) return;
    const extras = [
      { label: '主题', href: '#i-sliders', run: openAppearancePanel },
      { label: '字号档', href: '#i-sliders', run: openAppearancePanel },
      { label: '重新加载聊天记录', href: '#i-history', run: reloadHistory },
    ];
    const existing = [...menu.querySelectorAll('.phone-more-extra span')].map((s) => s.textContent);
    if (existing.length === extras.length && existing.every((v, i) => v === extras[i].label)) return;  // 查重
    moreBusy = true;
    try {
      menu.querySelectorAll('.phone-more-extra').forEach((n) => n.remove());
      extras.forEach((x) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.setAttribute('role', 'menuitem');
        b.className = 'phone-more-extra';
        const span = document.createElement('span');
        span.textContent = x.label;
        b.append(spriteIcon(String(x.href).replace(/^#i-/, '')), span);
        b.addEventListener('click', () => {
          menu.classList.add('hidden');
          x.run();
        });
        menu.append(b);
      });
    } finally {
      moreBusy = false;
    }
  }

  const moreMenu = $('more-menu');
  if (moreMenu) {
    // 同上：只盯 class 变化，不看 subtree/childList
    new MutationObserver(refreshMoreExtras).observe(moreMenu, {
      attributes: true, attributeFilter: ['class'],
    });
  }

  // ============================================================
  // 时间戳 ≥5 分钟间隔：引擎只按「同发送者连发组末条」显隐；手机再按时间间隔重算。
  // 只能解析 DOM 里的时间文本（#chat-messages 不带原始时间戳属性）；解析失败的条目保持原样。
  // ============================================================
  const GAP_MS = 5 * 60 * 1000;

  function parseMsgTime(text) {
    if (!text) return null;
    const now = new Date();
    let m;
    if ((m = text.match(/^(\d{1,2}):(\d{2})$/))) {
      const d = new Date(now);
      d.setHours(+m[1], +m[2], 0, 0);
      if (d.getTime() < now.getTime() - 12 * 3600 * 1000) d.setDate(d.getDate() - 1);
      return d;
    }
    if ((m = text.match(/^昨天\s+(\d{1,2}):(\d{2})$/))) {
      const d = new Date(now);
      d.setDate(d.getDate() - 1);
      d.setHours(+m[1], +m[2], 0, 0);
      return d;
    }
    if ((m = text.match(/^(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})$/))) {
      return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
    }
    if ((m = text.match(/^(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})$/))) {
      return new Date(now.getFullYear(), +m[1] - 1, +m[2], +m[3], +m[4]);
    }
    return null;
  }

  function applyTimeGapRule() {
    if (!chatMessages) return;
    const items = [...chatMessages.children];
    let prevTime = null;
    for (const cur of items) {
      if (!cur.classList || !cur.classList.contains('message') || cur.classList.contains('system')) continue;
      const t = cur.querySelector('.msg-time');
      if (!t) continue;
      // 上提为该消息行上方的居中分隔行（脱离 msg-body），使头像与气泡顶对齐；重复执行幂等
      const body = cur.querySelector('.msg-body');
      if (body && t.parentNode === body) cur.parentNode.insertBefore(t, cur);
      const ts = parseMsgTime((t.textContent || '').trim());
      if (!ts) continue;  // 算不出：保持引擎原样
      const show = prevTime == null || (ts.getTime() - prevTime.getTime()) >= GAP_MS;
      t.classList.toggle('hidden', !show);
      prevTime = ts;
    }
  }

  let timeTimer = null;
  if (chatMessages) {
    new MutationObserver(() => {
      clearTimeout(timeTimer);
      timeTimer = setTimeout(applyTimeGapRule, 150);
    }).observe(chatMessages, { childList: true, subtree: true });
  }
  applyTimeGapRule();

  // ============================================================
  // 关于面板版本注入（about.js 桌面冻结，不改）：
  // #content-inner 渲染到 about 后，把写死的 0.1.0 换成版本串，并追加 构建时间 / pck 两行。
  // 打 data-phone-ver 标记幂等；注入完成后断开观察器，不再自触发。
  // ============================================================
  function injectAboutPanel() {
    const inner = $('content-inner');
    if (!inner) return;
    const fields = [...inner.querySelectorAll('.field')];
    const verField = fields.find(
      (f) => f.querySelector('.field-title')?.textContent.trim() === '版本');
    if (!verField) return;
    const ctrl = verField.querySelector('.field-control');
    if (ctrl && ctrl.dataset.phoneVer !== '1') {
      ctrl.innerHTML = '';
      const span = document.createElement('span');
      span.className = 'mono muted';
      span.textContent = resolveAppVersion();
      ctrl.appendChild(span);
      ctrl.dataset.phoneVer = '1';
    }
    const card = verField.closest('.card');
    if (card && !card.querySelector('.phone-about-build')) {
      const mk = (title, value) => {
        const f = document.createElement('div');
        f.className = 'field phone-about-build';
        const label = document.createElement('div');
        label.className = 'field-label';
        const t = document.createElement('div');
        t.className = 'field-title';
        t.textContent = title;
        label.appendChild(t);
        const c = document.createElement('div');
        c.className = 'field-control';
        const v = document.createElement('span');
        v.className = 'mono muted';
        v.textContent = value;
        c.appendChild(v);
        f.append(label, c);
        card.appendChild(f);
      };
      mk('构建时间', resolveBuildTime());
      mk('pck', resolvePckTime());
    }
  }

  // 面板顶部 phone-only 提示条：TTS/ASR 受限说明、Keystore 不可用说明。
  // 前端无 Keystore 实时状态通道，该说明为静态提示；真机 Keystore 异常以后端日志为准。
  const PHONE_PANEL_NOTES = {
    tts: '朗读（TTS）：走本机 IndexTTS 服务（手机经宿主 10.0.2.2:9880），引擎未启动时朗读不可用。语音输入（ASR）：自动选路——有 DeepSeek 语音密钥走 DeepSeek，否则复用「嵌入模型」槽的硅基流动密钥（默认机型 TeleAI/TeleSpeechASR）；两者都没有时才不可用。语音输入还需打开语音输入总闸。',
    system: '安全密钥库（Keystore）不可用时，API Key 无法安全保存；若保存失败，请重新安装或联系维护者。',
  };
  function currentPanelId() {
    const on = document.querySelector('#view-settings .nav-item.active');
    if (!on || !on.dataset) return null;
    const id = on.dataset.id;
    // 批B：面板收进 hub 后，导航项 id 是 hub（her_voice / app_diag…），
    // 提示条要按「当前 tab 真正挂的子面板」算（朗读=tts、系统信息=system）。
    const tabBtn = document.querySelector('.hub-tabs > button.active');
    if (tabBtn && typeof PanelRegistry !== 'undefined') {
      const hub = PanelRegistry.all().find((p) => p.id === id);
      const tab = hub && hub.tabs ? hub.tabs.find((t) => t.id === tabBtn.dataset.tab) : null;
      if (tab && tab.panelId) return tab.panelId;
    }
    return id;
  }
  function injectPanelNotes() {
    const inner = $('content-inner');
    if (!inner) return;
    const id = currentPanelId();
    const text = id ? PHONE_PANEL_NOTES[id] : null;
    const old = inner.querySelector('.phone-panel-note');
    if (!text) { old?.remove(); return; }
    if (old && old.dataset.noteFor === id) return;
    old?.remove();
    const note = document.createElement('div');
    note.className = 'phone-panel-note';
    note.dataset.noteFor = id;
    note.textContent = text;
    inner.prepend(note);
  }

  const contentInner = $('content-inner');
  if (contentInner) {
    let aboutBusy = false;
    new MutationObserver(() => {
      if (aboutBusy) return;  // 重入闸：注入期间不再响应 mutation
      aboutBusy = true;
      try { injectAboutPanel(); injectPanelNotes(); } finally { aboutBusy = false; }
    }).observe(contentInner, { childList: true, subtree: true });
  }
  injectAboutPanel();
  injectPanelNotes();

  // ============================================================
  // TTS 三级回落 · 前端最后一环（契约 §5）：
  //  - engine_tier 角标：本机 / 在线 / 系统，挂到对应气泡
  //  - system 级（后端指示 system，或前两级不可用）→ speechSynthesis 朗读
  //  - 失败 toast 明示原因，不静默、不无限转圈
  // 仅手机态装配；桌面不加载本文件。
  // ============================================================
  const TIER_LABEL = { local: '本机', online: '在线', system: '系统' };
  // §5d 在线供应商角标：在线(DeepSeek) / 在线(硅基流动) / 在线(火山)
  const VENDOR_SHORT = { deepseek: 'DeepSeek', siliconflow: '硅基流动', volcengine: '火山' };
  const ttsHook = { calls: [], errors: [] };
  window.__mobileSystemTts = ttsHook;

  function findMessageEl(messageId) {
    if (messageId == null) return null;
    const sel = `.message[data-id="${CSS.escape(String(messageId))}"]`;
    return document.querySelector(sel);
  }

  function tierTagText(tier, vendor) {
    if (tier === 'online') return vendor && VENDOR_SHORT[vendor] ? `在线(${VENDOR_SHORT[vendor]})` : '在线';
    return TIER_LABEL[tier] || tier;
  }

  function attachTierTag(messageId, tier, vendor) {
    const elMsg = findMessageEl(messageId);
    if (!elMsg) return null;
    const bubble = elMsg.querySelector('.bubble') || elMsg;
    let tag = bubble.querySelector('.tts-tier-tag');
    if (!tag) {
      tag = document.createElement('span');
      tag.className = 'tts-tier-tag';
      bubble.append(tag);
    }
    tag.className = `tts-tier-tag tier-${tier}`;
    tag.textContent = tierTagText(tier, vendor);
    return tag;
  }

  function pickZhVoice(synth) {
    const voices = (synth.getVoices && synth.getVoices()) || [];
    return voices.find((v) => /^zh([-_]|$)/i.test(v.lang || '')) || null;
  }

  function speakSystem(text, meta) {
    const rec = { text, meta: meta || null, status: 'pending', utterance: null, voice: null };
    ttsHook.calls.push(rec);
    if (!text || !text.trim()) {
      rec.status = 'empty';
      ttsHook.errors.push('无文本可朗读');
      return rec;
    }
    const synth = window.speechSynthesis;
    if (!synth || typeof window.SpeechSynthesisUtterance !== 'function') {
      rec.status = 'unsupported';
      ttsHook.errors.push('当前环境不支持系统朗读（缺少 speechSynthesis）');
      toast('当前环境不支持系统朗读，请检查系统语音引擎', 'warning');
      return rec;
    }
    try {
      synth.cancel(); // 打断上一条，避免队列堆积
      const utter = new SpeechSynthesisUtterance(text.trim());
      utter.rate = 1.0;
      utter.lang = 'zh-CN';
      const zh = pickZhVoice(synth);
      if (zh) utter.voice = zh;
      rec.utterance = utter;
      rec.voice = zh ? zh.name : null;
      utter.onend = () => { rec.status = 'ended'; };
      utter.onerror = (e) => {
        rec.status = 'error';
        const reason = e && e.error ? e.error : '未知错误';
        ttsHook.errors.push(reason);
        toast(`系统朗读失败：${reason}`, 'warning');
      };
      synth.speak(utter);
      rec.status = 'speaking';
    } catch (err) {
      rec.status = 'error';
      ttsHook.errors.push(String(err));
      toast(`系统朗读失败：${err}`, 'warning');
    }
    return rec;
  }

  function handleTtsMessage(msg) {
    if (!msg) return;
    const p = msg.payload || {};
    const tier = p.engine_tier;
    if (msg.type === 'tts_audio' || msg.type === 'tts_voice_ready') {
      if (tier && TIER_LABEL[tier]) attachTierTag(p.message_id, tier, p.vendor);
      if (tier === 'system') {
        const text = p.text || p.transcript || p.content || '';
        speakSystem(text, { message_id: p.message_id, source: msg.type });
      }
    } else if (msg.type === 'tts_skip' || msg.type === 'tts_voice_failed') {
      const reason = p.reason || '';
      if (reason) toast(`她说话未能朗读：${reason}`, 'warning');
    }
  }

  if (window.electronAPI && typeof window.electronAPI.onMessage === 'function') {
    window.electronAPI.onMessage(handleTtsMessage);
  }

  // 探针 / 调试钩子：桩测时可直接喂报文、读调用记录
  window.__mobileTtsHook = {
    handleTtsMessage,
    speakSystem,
    attachTierTag,
    calls: ttsHook.calls,
    errors: ttsHook.errors,
  };
})();
