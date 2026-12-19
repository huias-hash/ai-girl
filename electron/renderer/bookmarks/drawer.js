/* ============================================================
   bookmarks/drawer.js —— 收藏与历史右侧 Inspector（需求 1.4/1.5；HIG §4.4）
   自包含模块：来源筛选（分段控件）/ 关键词搜索 / 结果列表 / 点击跳回会话定位。
   跳转动作委托给 chat.js 提供的 window.__jumpToMessage(messageId)。
   对外：BookmarkDrawer.open() / BookmarkDrawer.handleMessage(msg)
   ============================================================ */

const BookmarkDrawer = (() => {
    const drawer = document.getElementById('drawer');
    const drawerMask = document.getElementById('drawer-mask');
    const drawerSearch = document.getElementById('drawer-search');
    const drawerList = document.getElementById('drawer-list');
    const segButtons = [...document.querySelectorAll('#drawer-seg button')];
    let source = 'all';
    let lastFocus = null;

    document.getElementById('btn-bookmarks').addEventListener('click', openDrawer);
    document.getElementById('btn-drawer-close').addEventListener('click', closeDrawer);
    drawerMask.addEventListener('click', closeDrawer);
    drawerSearch.addEventListener('input', debounce(() => refresh(), 250));
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') closeDrawer();
        // 焦点捕获：Tab 只在 Inspector 内循环（§4.6 role=dialog）
        if (e.key === 'Tab' && !drawer.classList.contains('hidden')) {
            const focusables = [...drawer.querySelectorAll('button, input, [tabindex="0"]')]
                .filter((n) => n.offsetParent !== null);
            if (!focusables.length) return;
            const first = focusables[0];
            const last = focusables[focusables.length - 1];
            if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        }
    });
    segButtons.forEach((b) => {
        b.addEventListener('click', () => {
            source = b.dataset.source;
            segButtons.forEach((x) => {
                const on = x === b;
                x.classList.toggle('active', on);
                x.setAttribute('aria-checked', String(on));
            });
            refresh();
        });
    });

    function openDrawer() {
        lastFocus = document.activeElement;
        drawer.classList.remove('hidden');
        drawerMask.classList.remove('hidden');
        refresh();
        drawerSearch.focus();
    }

    function closeDrawer() {
        if (drawer.classList.contains('hidden')) return;
        drawer.classList.add('hidden');
        drawerMask.classList.add('hidden');
        try { lastFocus && lastFocus.focus(); } catch { /* 已卸载 */ }
    }

    function refresh() {
        window.electronAPI.getBookmarks(drawerSearch.value.trim(), source);
    }

    function handleMessage(msg) {
        if (msg.type === 'bookmarks') renderList(msg.payload.items || []);
    }

    function renderList(items) {
        drawerList.innerHTML = '';
        if (!items.length) {
            const empty = el('div', 'drawer-empty', null,
                icon('bookmark'),
                el('div', null, null, drawerSearch.value
                    ? '没搜到相关收藏'
                    : '还没有收藏。右键聊天气泡即可收藏，她也会收藏她觉得重要的瞬间。'));
            drawerList.appendChild(empty);
            return;
        }
        for (const it of items) {
            const row = document.createElement('button');
            row.type = 'button';
            row.className = 'drawer-item';
            row.setAttribute('role', 'listitem');
            const who = document.createElement('span');
            const byAi = it.bookmarked_by === 'ai';
            who.className = `drawer-item-badge ${byAi ? 'by-ai' : 'by-user'}`;
            who.title = byAi ? '她收藏的' : '我收藏的';
            who.setAttribute('aria-label', who.title);
            who.append(icon(byAi ? 'heart' : 'star'));
            const main = document.createElement('span');
            main.className = 'drawer-item-main';
            const text = document.createElement('span');
            text.className = 'drawer-item-text';
            // 行内表情占位符还原成人读的 [表情:名字]（与 chat.js plainStickerText / 后端同口径）
            text.textContent = (it.content || '')
                .replace(/\[\[stk:\/images\/stickers\/([^\]]+?)\.\w+\]\]/g, '[表情:$1]')
                .slice(0, 120) || '（图片消息）';
            const time = document.createElement('span');
            time.className = 'drawer-item-time';
            time.textContent = formatMsgTime(it.timestamp);
            main.append(text, time);
            row.append(who, main);
            row.addEventListener('click', () => {
                closeDrawer();
                if (typeof window.__jumpToMessage === 'function') {
                    window.__jumpToMessage(it.message_id);
                }
            });
            drawerList.appendChild(row);
        }
    }

    return { open: openDrawer, handleMessage, close: closeDrawer };
})();
