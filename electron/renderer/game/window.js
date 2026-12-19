/* ============================================================
   game/window.js —— 游戏窗口 = 纯 Godot 壳宿主（批G 2026-09-24 用户定案）
   HTML 大厅/五区外壳/四游戏渲染器/抽屉/聊天条/BGM 已整体删除（git 历史
   即备份），本文件只保留壳宿主四件事：
   1. 常驻 iframe（#gw-godot）加载后端 /godot/shell/——壳自带顶栏/大厅/
      牌桌/聊天条并自连后端 WS，宿主不做任何游戏逻辑；
   2. 查询串契约（main.js 开窗注入）：token（一次性访问令牌，转发壳 WS）/
      api（隔离后端端口，AIGIRL_PORT 隔离冒烟用）/ game（邀约直达牌桌）；
   3. 壳加载探测（2026-09-10；批C2 2026-09-30 快速失败）：iframe 加载期先盖
      loading 层（转圈+"加载游戏壳…"），arm 后立即 fetch 探后端存活——连接被拒
      或 800ms 无响应（后端没起）秒出错误层不等 8s；HTTP 有响应但壳 8s 仍未
      ready → 错误层只给"重试"（原"回退 HTML 大厅"随 HTML 层删除）；壳后来自己
      加载好则错误层经 iframe load 事件（fetch 复核）自动收起；
   4. 邀约直达：收 open_game（后端广播 → main.js 转发给已开的游戏窗；
      窗没开时 main.js 直接带 ?game= 开窗，走 INVITE_GAME_BOOT 不经此路）
      → 带 ?game= 重载壳（壳 main.gd 启动读 ?game= 直达牌桌）。
   ============================================================ */

const $ = (id) => document.getElementById(id);

function h(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
}

// 查询串契约（main.js↔window.html）：token/api/game；原 ?godot=1 显式开关
// 已随 HTML 层失去意义——本页现在只有壳宿主一种模式，该参数不再被读取
const GODOT_QUERY = new URLSearchParams(location.search);
const GODOT_API_PORT = GODOT_QUERY.get('api') || '8765';
// 一次性访问令牌（真 Electron 由 main.js 注入本页查询串）：转发给 Godot 壳 iframe，
// 壳内 net.gd 原样拼进自己的 WS URL；预览/手动后端无 token 时为 null 不携带
const AUTH_TOKEN = GODOT_QUERY.get('token');
const INVITE_GAME_BOOT = GODOT_QUERY.get('game');

// 主题与主窗口一致（appearance 面板同一 localStorage 键，批3 主色层）：
// 宿主的 HTML UI 只有壳加载期 loading 层与加载失败错误层，取色走 tokens.css 语义变量（--bg/--text）
document.documentElement.dataset.theme = localStorage.getItem('theme') || 'light';
(() => {
    const p = localStorage.getItem('primary');
    if (p && p !== 'chestnut') document.documentElement.dataset.primary = p;
})();

const els = { godot: $('gw-godot') };

// 主题/主色/减弱动效 → 壳 iframe 实时桥接（§3.11-20）。
// 来源与上方 dataset 初始化同源：localStorage('theme'/'primary'/'motion')；
// 跨窗口变化由 storage 事件广播（主窗外观面板 pick/pickPrimary 写库后触发），
// 壳侧接收端在 main.gd _setup_theme_bridge。消息契约：
// {type:'aigirl-theme', theme, primary, motion}；motion 仅减弱动效时带 'reduced'，否则省略。
function readThemeState() {
    return {
        theme: localStorage.getItem('theme') || 'light',
        primary: localStorage.getItem('primary') || 'peach',
        motion: localStorage.getItem('motion') === 'reduced' ? 'reduced' : '',
    };
}

function postThemeToShell() {
    if (!els.godot || !els.godot.contentWindow) return;
    const s = readThemeState();
    const msg = { type: 'aigirl-theme', theme: s.theme, primary: s.primary };
    if (s.motion === 'reduced') msg.motion = 'reduced';
    els.godot.contentWindow.postMessage(msg, '*');
}

window.addEventListener('storage', (ev) => {
    if (ev.key !== 'theme' && ev.key !== 'primary' && ev.key !== 'motion') return;
    document.documentElement.dataset.theme = localStorage.getItem('theme') || 'light';
    const p = localStorage.getItem('primary');
    if (p && p !== 'chestnut') document.documentElement.dataset.primary = p;
    else delete document.documentElement.dataset.primary;
    postThemeToShell();
});

// ============================================================
// Godot 壳大厅（2026-09-09 定案）
// iframe 常驻不销毁：壳自己的 WS/大厅状态一直活着，切回免重载 wasm。
// ============================================================
function godotIframeSrc(gameType) {
    const base = `http://127.0.0.1:${GODOT_API_PORT}/godot/shell/index.html`;
    const qs = [];
    if (AUTH_TOKEN) qs.push(`token=${AUTH_TOKEN}`);
    // A3：把 DOM 侧持久化的音量（localStorage 'game_vol'，0..1）传给壳——
    // 壳 sfx.gd 按它缩放音效；滑条后续改动对壳生效要等下次 iframe 重载
    const vol = Math.round(Math.min(1, Math.max(0,
        parseFloat(localStorage.getItem('game_vol')) || 0.9)) * 100);
    qs.push(`vol=${vol}`);
    // 步3 主题通道（P76 可选路①，晨报标注待追认）：主窗主题/主色透传给壳——
    // 壳 main.gd 启动读 ?theme=light|dark|dusk（缺省 light）与 ?primary=peach|chestnut
    // （缺省 peach），三主题+主色双套在壳内 ThemeTokens 落地。读取与上方
    // dataset 初始化同源（localStorage 'theme'/'primary'，chestnut=缺省不写 attribute）。
    // P76 已知局限：主窗切主题不会热更壳——需重开游戏窗/壳 iframe 重载才生效。
    qs.push(`theme=${localStorage.getItem('theme') || 'light'}`);
    qs.push(`primary=${localStorage.getItem('primary') || 'peach'}`);
    // 减弱动效（?motion=reduced）：主窗设置后透传给壳；运行中变化走 postMessage
    if (localStorage.getItem('motion') === 'reduced') qs.push('motion=reduced');
    // 邀约进桌（2026-09-10 游戏批）：壳 main.gd 启动读 ?game= 直达牌桌
    if (gameType) qs.push(`game=${encodeURIComponent(gameType)}`);
    return `${base}?${qs.join('&')}`;
}

function showGodotLobby(gameType) {
    const want = godotIframeSrc(gameType);
    if (!els.godot.src || !els.godot.src.startsWith(want)) {
        els.godot.src = want;
        showGodotLoadingLayer();   // iframe（重）加载期盖 loading 层，load 后收起
    }
    els.godot.hidden = false;
    armGodotProbe();   // 白屏兜底：后端没起秒出错误层，壳 8s 未 ready 走兜底（2026-09-10/批C2）
}

// ---- 壳加载探测与白屏兜底（2026-09-10；批C2 2026-09-30 快速失败）：后端没起/
// 壳资源 404 时 iframe 纯白屏且无任何提示。arm 后立刻 fetch 探后端存活：连接被拒
// 或 800ms 无响应（后端没起）→ 不等 8s 直接出错误层；HTTP 有响应则后端活着，
// 保留原 8s 兜底探测（壳资源丢失/后端中途挂掉 → 出错误层，只给"重试"一条路）；
// 壳后来自己加载好则错误层经 iframe load 事件（fetch 复核）自动收起。 ----
let godotProbeTimer = null;
let godotProbeSeq = 0;   // 每次 arm 递增：作废在途 fetch/旧兜底的迟到回调
let godotErrorLayer = null;

function godotShellEntryUrl() {
    return `http://127.0.0.1:${GODOT_API_PORT}/godot/shell/index.html`;
}

function armGodotProbe() {
    clearTimeout(godotProbeTimer);
    const seq = ++godotProbeSeq;
    // 原 8s 兜底原样保留：HTTP 有响应但壳 8s 仍未 ready（资源丢失/后端中途挂掉）
    godotProbeTimer = setTimeout(async () => {
        let ok = false;
        try {
            const res = await fetch(godotShellEntryUrl());
            ok = res.ok;   // 后端起着但壳资源丢了（404 等）也算失败
        } catch { ok = false; }   // 后端没起：连接直接被拒
        if (seq !== godotProbeSeq) return;
        if (!ok) showGodotErrorLayer();
    }, 8000);
    // 批C2 快速失败：不等 8s，立刻探后端存活——连接被拒或 800ms 内无任何响应
    // 都直接出错误层。加截止的本机实据：对已关闭端口"拒连"实测 ~2s 才回（SYN 被
    // 静默丢弃，python 裸 socket 同样 2s），等拒连到不了"1 秒内"；后端活着时毫秒
    // 级应答，超时按没起处理。误杀慢后端也不会卡死：壳 iframe 一旦真加载好，load
    // 事件 fetch 复核 ok 自动收错误层；有 HTTP 响应则静默，交上面 8s 兜底按壳资源裁决
    (async () => {
        let alive = false;
        const ctrl = new AbortController();
        const kill = setTimeout(() => ctrl.abort(), 800);
        try {
            await fetch(godotShellEntryUrl(), { signal: ctrl.signal });
            alive = true;
        } catch { alive = false; }   // 连接被拒/超时：都按后端没起算
        finally { clearTimeout(kill); }
        if (seq !== godotProbeSeq || alive) return;
        showGodotErrorLayer();
    })();
}

// ---- 宿主 loading 层（批C2）：iframe 加载期盖住空窗，转圈+提示；壳/错误页
// load 后收起（后端起 → 一闪即走；后端没起 → 立刻被错误层顶替）。取色同错误层
// 走 tokens.css 语义变量。 ----
let godotLoadingLayer = null;

function showGodotLoadingLayer() {
    if (godotLoadingLayer) return;
    const layer = h('div');
    layer.style.cssText = 'position:fixed;inset:0;z-index:98;display:flex;flex-direction:column;'
        + 'align-items:center;justify-content:center;gap:14px;'
        + 'background:var(--bg,#F7F6F4);color:var(--text,#2C2A29);';
    const spinner = h('div');
    spinner.style.cssText = 'width:26px;height:26px;border-radius:50%;'
        + 'border:3px solid var(--border,#E8E5E1);border-top-color:var(--primary,#E8746A);';
    spinner.animate(   // WAAPI 转圈，免注入 @keyframes
        [{ transform: 'rotate(0deg)' }, { transform: 'rotate(360deg)' }],
        { duration: 800, iterations: Infinity, easing: 'linear' });
    layer.append(spinner, h('div', null, '加载游戏壳…'));
    document.body.appendChild(layer);
    godotLoadingLayer = layer;
}

function hideGodotLoadingLayer() {
    if (godotLoadingLayer) { godotLoadingLayer.remove(); godotLoadingLayer = null; }
}

function showGodotErrorLayer() {
    hideGodotLoadingLayer();   // 出错就不再转圈（快速失败路径两层可能同屏）
    if (godotErrorLayer) return;
    const layer = h('div');
    layer.style.cssText = 'position:fixed;inset:0;z-index:99;display:flex;flex-direction:column;'
        + 'align-items:center;justify-content:center;gap:14px;text-align:center;padding:24px;'
        + 'background:var(--bg,#F7F6F4);color:var(--text,#2C2A29);';
    layer.appendChild(h('div', null, '游戏大厅没能加载出来（后端没启动，或壳资源丢失）'));
    const row = h('div');
    row.style.cssText = 'display:flex;gap:10px;';
    const retry = h('button', 'btn btn-primary', '重试');
    retry.addEventListener('click', () => retryGodotLobby());
    row.append(retry);
    layer.appendChild(row);
    document.body.appendChild(layer);
    godotErrorLayer = layer;
}

function hideGodotErrorLayer() {
    if (godotErrorLayer) { godotErrorLayer.remove(); godotErrorLayer = null; }
}

// iframe 无论加载的是壳还是错误页，load 只负责收 loading 层；错误层是否顺带收起
// 改由 fetch 复核裁决（批C2）：快速失败后错误层可能先于后端没起的错误页 load 出现，
// 该 load 只是错误页不是壳，不能把刚弹的错误层又收掉——复核 ok（壳资源真在）才收
els.godot.addEventListener('load', () => {
    hideGodotLoadingLayer();
    postThemeToShell();   // 壳加载完成后同步一次当前主题/主色/动效（URL 参数之外的兜底）
    if (!godotErrorLayer) return;
    fetch(godotShellEntryUrl())
        .then((res) => { if (res.ok) hideGodotErrorLayer(); })
        .catch(() => {});   // 仍连不上/资源仍缺：错误层留着
});

function retryGodotLobby() {
    hideGodotErrorLayer();
    els.godot.hidden = false;
    // 游戏修复 D5（2026-10-04）：邀约直达加载失败点「重试」不得丢 ?game= 落大厅——
    // 当前邀约 gameType 非空则带参重载（与 enterFromInvite 同口径）：运行期邀约
    // lastInvite.game 优先（更新），回落开窗邀约 INVITE_GAME_BOOT（main.js 窗未开时
    // 带 ?game= 开窗那路）；两者皆空才是普通大厅重试，不带 game 参数
    const inviteGame = lastInvite.game || INVITE_GAME_BOOT || undefined;
    els.godot.src = godotIframeSrc(inviteGame);   // 同址赋值也会触发 iframe 重新导航
    showGodotLoadingLayer();
    armGodotProbe();
}

// ============================================================
// 邀约进桌（2026-09-10 游戏批）：接受邀约后端广播 open_game，已开的游戏窗
// 经 main.js 转发收到（未开窗时 main.js 带 ?game= 开窗，走 INVITE_GAME_BOOT）。
// 双到用 4s 去重；带 ?game= 重载壳，壳启动直达牌桌。
// ============================================================
let lastInvite = { game: '', at: 0 };
function enterFromInvite(gameType) {
    const now = Date.now();
    if (gameType === lastInvite.game && now - lastInvite.at < 4000) return;
    lastInvite = { game: gameType, at: now };
    els.godot.src = godotIframeSrc(gameType);
    els.godot.hidden = false;
    showGodotLoadingLayer();
    hideGodotErrorLayer();
    armGodotProbe();   // 重载后仍要兜底：后端没起秒出错误层，壳资源丢失走 8s 兜底
}

// 消息路由：宿主只认 open_game（快照/台词/聊天等一切消息归壳自己收——壳自连 WS）。
// 浏览器预览（无 preload，electronAPI 缺席）守卫跳过；mock-api 桩已不再进宿主脚本链
if (window.electronAPI) {
    window.electronAPI.onMessage((msg) => {
        if (msg.type === 'open_game') enterFromInvite((msg.payload || {}).game || '');
    });
}

// ---- 启动：常驻壳大厅（壳内三游戏原生）；查询串带 ?game=（邀约开窗）直达牌桌
showGodotLobby(INVITE_GAME_BOOT || undefined);
