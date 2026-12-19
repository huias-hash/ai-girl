/* ============================================================
   lib/util.js —— 渲染层公共工具（全局函数，供各视图脚本复用）
   ============================================================ */

// HTML 转义（用户内容一律先转义再插入；引号必须转义，否则 markdown 链接的
// URL 段可借 " 逃出 href 属性注入事件处理器，重构方案 0.5）
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// 防抖
function debounce(fn, delay) {
    let timer;
    return (...args) => {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), delay);
    };
}

/* Markdown 渲染（重构方案 3.3.1）：marked 解析 + DOMPurify 消毒双保险，替换自研实现。
   - marked 默认转义内嵌 HTML（LLM 输出里的 <script> 之类按纯文本展示）
   - DOMPurify 兜底消毒后再进 innerHTML；链接强制新窗口打开
   - 表格/代码块沿用原有 .md-table / .md-code 类名，chat.css 样式不变
   仅对助手消息使用；用户消息保持纯文本转义（escapeHtml）。 */
DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (node.tagName === 'A' && node.getAttribute('href')) {
        node.setAttribute('target', '_blank');
        node.setAttribute('rel', 'noopener noreferrer');
    }
});

function mdToHtml(text) {
    let html;
    try {
        html = marked.parse(String(text ?? ''), { async: false, gfm: true });
    } catch (e) {
        return escapeHtml(String(text ?? ''));
    }
    const clean = DOMPurify.sanitize(html, {
        FORBID_TAGS: ['style', 'form', 'input', 'iframe'],
        FORBID_ATTR: ['style'],
    });
    // marked 输出 <table>/<pre><code>，补回 chat.css 既有类名
    return clean
        .replaceAll('<table>', '<table class="md-table">')
        .replaceAll('<pre><code', '<pre class="md-code"><code');
}

/* 消息时间显示：今天→HH:MM；昨天→昨天 HH:MM；更早→MM-DD HH:MM（跨年带年份）。
   后端 SQLite 存的是 UTC（CURRENT_TIMESTAMP），按 UTC 解析转本地时区。 */
function formatMsgTime(ts) {
    if (!ts) return '';
    let d = new Date(String(ts).replace(' ', 'T') + (/[Zz]|[+-]\d{2}:?\d{2}$/.test(String(ts)) ? '' : 'Z'));
    if (isNaN(d.getTime())) return String(ts).slice(5, 16); // 兜底：原文截取
    const now = new Date();
    const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    const dayStart = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const dayDiff = Math.round((dayStart(now) - dayStart(d)) / 86400000);
    if (dayDiff === 0) return hm;
    if (dayDiff === 1) return `昨天 ${hm}`;
    const md = `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${hm}`;
    return d.getFullYear() === now.getFullYear() ? md : `${d.getFullYear()}-${md}`;
}

// 当前时刻的消息时间文本（刚发送的消息用）
function nowMsgTime() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
