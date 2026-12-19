// ============================================================
// 聊天核心（WS：流式对话 / 分页 / 收藏徽标 / 右键菜单 / 系统消息）
// 模块化：Markdown/工具 → lib/util.js；游戏面板 → game/panel.js；
// 收藏与历史抽屉 → bookmarks/drawer.js；游戏在独立窗口（game/window.html）。
// ============================================================

// 手机竖屏形态门控（2026-12-09）：boot.js 先于本脚本写 dataset.form；
// 桌面 Electron 不写该属性 → 所有手机态分支永不命中。
const isPhone = window.__isPhone;

const chatMessages = document.getElementById('chat-messages');
const chatContainer = document.getElementById('chat-container');
const input = document.getElementById('input');
const btnSend = document.getElementById('btn-send');
const btnStop = document.getElementById('btn-stop'); // N7 停止生成（仅流式期间可见）
const btnAttach = document.getElementById('btn-attach');
const fileInput = document.getElementById('file-input');
const attachPreview = document.getElementById('attach-preview');
const statusDot = document.getElementById('status-dot');
const tokenInfo = document.getElementById('token-info');
const relChip = document.getElementById('rel-chip');
const banner = document.getElementById('banner');
const bannerMsg = document.getElementById('banner-msg');
const btnRetry = document.getElementById('btn-retry');
const btnBannerSettings = document.getElementById('btn-banner-settings');
const typingBar = document.getElementById('typing-bar');

// V-C 语音输入 / 音频库（契约 voice_contract.md §3/§6）
const btnVoice = document.getElementById('btn-voice');
const audioPop = document.getElementById('audio-pop');
const audioList = document.getElementById('audio-list');
const recordBar = document.getElementById('record-bar');
const recordTime = document.getElementById('record-time');
const recordHint = document.getElementById('record-hint');

const searchBar = document.getElementById('search-bar');
const searchField = document.getElementById('search-field');
const btnSearch = document.getElementById('btn-search');
const chatSearchInput = document.getElementById('search-input');
const searchCount = document.getElementById('search-count');
let searchResults = [];
let searchIndex = -1;

let streamingBubble = null;
let streamingBuffer = '';
let streamingTime = ''; // 流式开始时刻，收尾前保持不变
let rafId = null;
let lastStreamPaint = 0; // 流式重渲限频（重构方案 3.3.1）：~80ms 一帧足够顺滑

let dailyTokens = 0;
let currentPersona = 'xiaoying'; // MVP 单角色，只读快照+覆盖层
let characterName = '可栗';
let characterAvatarUrl = ''; // 后端 /avatar/her 解析链 URL（含缓存破坏参数）
let lastSent = null; // 刚发送、等待 chat_ack 登记的用户消息
let lastMsgDate = ''; // C6:最近一条上屏消息所属日期(YYYY-MM-DD),跨天在其前插日期分隔条;历史整包重渲时重置

// ---- 消息索引：id → DOM 与数据（收藏徽标/搜索定位/分页用） ----
const messageIndex = new Map();
let oldestMessageId = null;
let historyFloorId = null;   // 已渲染历史的水位（最大消息 id）：初载/补拉双拉竞态守卫用
let hasMoreHistory = false;
let loadingOlder = false;
// load_messages 响应模式：initial(替换) / older(上插) / around(替换+定位)
let loadMode = 'initial';

// ---- 「回复失败」内联状态（2026-12-12 用户定案：失败要落到消息上，横幅只当通知）----
// 旧口径的坑：重试入口只挂在临时横幅 + 隐藏的右键菜单上，横幅一消失（connected
// 即 hideBanner）就没有可发现的重试路径，用户只能重打一条新消息，多出一条重复。
// 现在失败挂到"触发这一轮的用户消息"气泡下方（.reply-fail），一直留到这条消息真
// 收到回复/被删/重发成功；刷新/切会话由后端 load_messages 的 pending_reply 恢复。
const REPLY_FAIL_TEXT = '回复失败 · 点击重试';
let pendingTurnUserId = null;  // 这一轮在等她回复的那条用户消息 id（chat_ack / 重发时置）

// ---- 思考状态（需求 1.1 状态点：🟢 在线 / 🟡 思考中） ----
let lastConnStatus = 'disconnected';
let thinking = false;
function updateStatusDot() {
    const state = thinking ? 'thinking' : lastConnStatus;
    statusDot.className = `dot ${state}`;
    // §9：状态点有语义（不只用颜色），同步 aria-label
    const label = { thinking: '她正在思考', connected: '已连接', connecting: '连接中', disconnected: '未连接' }[state] || '未连接';
    statusDot.setAttribute('aria-label', `连接状态：${label}`);
}

// ============================================================
// 服务端消息分发（聊天自有类型 + 委托给自包含模块）
// ============================================================

// 游戏/商店类错误码（scope=game 双向隔离的一部分）：这些错误由独立游戏窗口
// 或小卖部面板就地提示，主聊天不弹横幅、不触发 failStreaming（避免误锁输入）。
// 清单以后端实发为准（2026-09-10 全量核对 + 2026-09-11 融合 v1.3 补 invalid_fuse）：
// - backend/games/{blackjack,cardbattle,match3,service}.py 的 GameError（16 个）
// - backend/app/routers/shop.py：shop_buy 的 shop_disabled / invalid_params /
//   insufficient_funds（invalid_params 另见于 content.py，同样由对应面板就地提示）
const GAME_PANEL_ERROR_CODES = [
    // 游戏引擎（21点/卡牌战斗/消除战斗共用，16 个）
    'game_conflict', 'no_game', 'unknown_game', 'invalid_state', 'invalid_bet',
    'insufficient_balance', 'double_unavailable', 'unknown_action', 'invalid_card',
    'card_banned', 'card_unaffordable', 'skill_unavailable', 'invalid_swap',
    'energy_not_ready', 'invalid_item', 'invalid_fuse',
    // 商店
    'shop_disabled', 'insufficient_funds', 'invalid_params',
];

// ============================================================
// N27 系统异常转她的口吻（需求 00 §0.8 硬约束②「系统异常应转化为角色的
// 情绪反应，不要破坏沉浸感」，2026-10-06）：主聊天报错不再直接怼系统文案——
// 按错误码/类型选可栗口吻短句（本地随机，零 LLM、零新配置），系统原始报错
// 降级为横幅小字（setBannerDetail）+ 气泡角注悬停 title（failStreaming）。
// 横幅本体与「重试/设置」按钮保留（排障需要）。口吻对齐出厂卡 speaking_style
//（backend/persona.py：短句口语/省略号收尾/傲娇不刻薄/爱玩梗）。
// ============================================================
const HER_ERROR_LINES = {
    // 模型未配置/不可用（chat_pipeline.py:125 model_unavailable 硬校验）
    no_model: [
        '呜…我嘴上的线被拔了，说不出话——快去「设置 → 模型」把我接回去嘛',
        '喂，API Key 还没配啦！现在是有心无力……配好我就来',
        '不是装高冷，是真发不出声…去「设置 → 模型」看一眼嘛',
    ],
    // 连接/网络类失败（model_call_failed / internal 的报错文本命中连接关键词）
    network: [
        '咦？话说到一半线松了…不是我躲你哦，等我接回来',
        '那边好像断网了，我的话堵在半路…等一下再试嘛',
        '断、断线了？！不是我要玩失踪啦——恢复了就继续聊',
    ],
    // 超时类（model_call_failed / internal 的报错文本命中 timeout/超时，
    // 以及前端看门狗 120s 断流兜底）
    timeout: [
        '我的回复好像堵车了…再喊我一次嘛',
        '等好久了…先给你解锁输入，等下重新发一遍好不好',
        '呜，刚才那句卡在半路了…再来一次！',
    ],
    // 其余聊天生成类失败兜底（model_empty_response / invalid_resend / internal
    // 及未识别码；这两种 code 的正确动作恰好就是重新说话，重试语义不错位）
    generic: [
        '哎呀…刚刚卡壳了，再说一遍好不好？',
        '唔，突然断片了…不是故意不理你啦，再发一次嘛',
        '呃，刚那句噎住了…重来重来！',
    ],
    // 后端端口被占（main.js notifyPortBusy 一次性发送，N26）：此场景后端根本
    // 没起来，「再说一遍」只会撞「发送失败：后端未连接」——评审打回1：指引必须
    // 是请走占屋程序/改配置（N26 定案指引以她的口吻升回主位，系统原文仍在小字）
    port_busy: [
        '咦？我要住的房子（8765）被人先占了…去把占屋的程序请走嘛',
        '呜，房间 8765 被别的程序住进去了…请它搬走，或去配置里给我换个房间',
        '喂！8765 是我的地盘啦…关掉占用它的程序，或者改个端口嘛',
    ],
    // 操作/配置类失败（评审打回2：头像上传/世界书保存与导入/表情库/日志面板/
    // WS 协议层，真实原因已由对应面板就地 toast）：中性口吻不指认原因，
    // 更不带「重发」引导——横幅再喊"再说一遍"纯属语义错位+噪音
    neutral: [
        '咦，这里好像出了点小状况…先别管它啦',
        '唔，刚才那步没走通…不是你的问题啦',
        '哎呀，绊了一下…小事，不影响我们聊天',
    ],
};

// 操作/配置类 code（评审打回2）：真实原因由对应面板就地 toast（如 panels/persona.js
// 头像上传），主聊天横幅只补中性口吻、不引导重发。清单=后端实发非聊天生成类
//（content.py avatar_failed/worldbook_invalid/worldbook_import_failed/sticker_failed、
// data.py logs_unavailable）+ WS 协议层（ws.py unauthorized/forbidden/unknown_type/
// invalid_message）
const OP_ERROR_CODES = new Set([
    'avatar_failed', 'worldbook_invalid', 'worldbook_import_failed',
    'sticker_failed', 'logs_unavailable',
    'unauthorized', 'forbidden', 'unknown_type', 'invalid_message',
]);

// 错误码/报错文本 → 口吻文案池类别（纯字符串规则，零 LLM）。code 先行
//（后端语义最准），model_call_failed 与 internal 再按报错文本细分网络/超时
//（模型 provider 的异常串在 message 里，如 "timed out" / "Connection error"）
function classifyChatError(code, detail) {
    // 基建类：端口被占=后端没起来（main.js notifyPortBusy 一次性发送），
    // 重试语义必然落空——专池给正确指引（评审打回1）
    if (code === 'backend_port_in_use') return 'port_busy';
    // 操作/配置类：面板已就地提示真实原因，主聊天只补中性一句（评审打回2）
    if (OP_ERROR_CODES.has(code)) return 'neutral';
    if (code === 'model_unavailable') return 'no_model';
    if (code === 'model_call_failed' || code === 'internal') {
        const s = String(detail || '');
        if (/timed?[\s_-]?out|超时/i.test(s)) return 'timeout';
        if (/connect|network|socket|refused|unreachable|econn|getaddr|ssl|断开|网络|连接/i.test(s)) return 'network';
    }
    return 'generic';
}

function herErrorLine(category) {
    const pool = HER_ERROR_LINES[category] || HER_ERROR_LINES.generic;
    return pool[Math.floor(Math.random() * pool.length)];
}

// ============================================================
// N28 首次使用引导（2026-10-06）：未配模型 Key 时聊天区顶部一次性引导条
// 「先去配置模型吧，填好 API Key 就能开聊」+「去配置」（openSettingsPanel
// ('model')，复用 N8 修正后的直达）。检测双源：get_settings 快照
//（routers/settings.py _masked_settings 脱敏下发 models.chat.has_api_key，
// 只在配了 Key 时存在）或 model_unavailable 错误（chat_pipeline.py:126
// 入口硬校验）。localStorage('model-guide-done') 记已引导，展示即记、终身
// 只打扰一次；配好 Key（save_settings 回推快照）或点 × / 去配置 即收。
// ollama 本地 provider 无需 Key，不引导（panels/model.js:187 同款豁免口径）。
// 独立元素不共用 #banner：共享横幅归 N25/N26/N27 的生命周期管（connected
// 即 hideBanner），引导条不能被顺手带走；样式 inline（styles/ 不在本片
// 允许清单，setBannerDetail 同款先例），色板走 tokens 变量与 .banner 同族。
// ============================================================
const MODEL_GUIDE_STORAGE_KEY = 'model-guide-done';
let modelGuideEl = null;

function dismissModelGuide() {
    modelGuideEl?.remove();
    modelGuideEl = null;
}

function maybeShowModelGuide() {
    if (modelGuideEl) return;
    if (localStorage.getItem(MODEL_GUIDE_STORAGE_KEY)) return;
    // 一次性：展示即记已引导（防重复打扰；× / 去配置 / 配好 Key 只是收起本条）
    localStorage.setItem(MODEL_GUIDE_STORAGE_KEY, '1');
    const bar = el('div', 'banner', { id: 'model-guide-banner', role: 'status' });
    bar.append(
        icon('warning'),
        el('span', null, null, '先去配置模型吧，填好 API Key 就能开聊'),
        el('button', '', { type: 'button', text: '去配置', onclick: () => openSettingsPanel('model') }),
        el('button', 'icon-btn', { type: 'button', 'aria-label': '不再提示', title: '不再提示',
            onclick: dismissModelGuide }, icon('x')),
    );
    banner.after(bar); // 聊天区顶部：#banner 与 #chat-container 之间（index.html 布局）
    modelGuideEl = bar;
}

// get_settings 快照 → 引导判定（save_settings 回推同走此处：配好即收不重复打扰）
function handleSettingsForGuide(payload) {
    const chat = payload && payload.models && payload.models.chat;
    if (!chat) return;
    if (chat.has_api_key || chat.provider === 'ollama') dismissModelGuide();
    else maybeShowModelGuide();
}

window.electronAPI.onMessage((msg) => {
    switch (msg.type) {
        case 'chat_chunk':
            // 游戏窗口的对话流（scope=game）不进主聊天
            if ((msg.payload.scope || null) === 'game') break;
            handleChunk(msg.payload.text);
            break;
        case 'chat_done':
            if ((msg.payload.scope || null) === 'game') break;
            handleDone(msg.payload);
            break;
        case 'chat_ack':
            if ((msg.payload.scope || null) === 'game') break;
            handleChatAck(msg.payload);
            break;
        // ---- V-C 语音输入 / 音频库 ----
        case 'voice_status': handleVoiceStatus(msg.payload); break;
        case 'voice_accepted': handleVoiceAccepted(msg.payload); break;
        case 'voice_done': handleVoiceDone(msg.payload); break;
        case 'voice_failed': handleVoiceFailed(msg.payload); break;
        case 'audio_list': handleAudioList(msg.payload); break;
        case 'audio_collected': handleAudioCollected(msg.payload); break;
        case 'audio_favorited': handleAudioFavorited(msg.payload); break;
        case 'audio_deleted': handleAudioDeleted(msg.payload); break;
        case 'audio_sent': handleAudioSent(msg.payload); break;
        // ---- TTS 语音合成（T-C，契约 tts_contract.md §3）----
        case 'tts_status': handleTtsStatus(msg.payload); break;
        case 'tts_audio': handleTtsAudio(msg.payload); break;
        case 'tts_skip': handleTtsSkip(msg.payload); break;
        // ---- T-E：她侧语音消息 ----
        case 'tts_voice_ready': handleTtsVoiceReady(msg.payload); break;
        case 'tts_voice_failed': handleTtsVoiceFailed(msg.payload); break;
        // ---- W-F：本地引擎 Supervisor 状态 / 引擎启动进度 ----
        case 'tts_local_state': handleTtsLocalState(msg.payload); break;
        case 'tts_voice_progress': handleTtsVoiceProgress(msg.payload); break;
        case 'proactive_message':
            // 她主动发来的消息（后端已落库，含反思/提醒/问候）
            handleProactiveMessage(msg.payload, { reactions: true });
            break;
        case 'search_status':
            // 搜索/网页阅读进行态（S 详设 §1.1.3：可感知、不阻塞输入）
            handleSearchStatus(msg.payload);
            break;
        case 'search_done':
            // 搜索/读网页的结果气泡（后端已落库；含失败时的口语兜底）
            handleProactiveMessage(msg.payload);
            break;
        case 'search_confirm':
            // every 档：每次联网前确认（S 详设 §2.6 档 B）
            handleSearchConfirm(msg.payload);
            break;
        // 游戏系统消息只在游戏窗口展示，主聊天保持干净
        case 'chat_system': break;
        case 'search_results': handleSearchResults(msg.payload); break;
        case 'messages': handleMessages(msg.payload); break;
        case 'persona': applyPersona(msg.payload); break;
        case 'moments': applyMomentsForSignature(msg.payload?.items); break;
        case 'moment_new': latestMoment = msg.payload?.content || ''; renderSignature(); break;
        case 'stats': applyStats(msg.payload); break;
        case 'settings':
            // N28：设置快照顺路做首次使用引导判定（settings.js 的面板分发不受影响）
            handleSettingsForGuide(msg.payload);
            break;
        case 'model_health': handleModelHealth(msg.payload); break;
        case 'relationship': applyRelationship(msg.payload); break;
        case 'stage_up':
            applyRelationship(msg.payload);
            showStageUpToast(msg.payload);
            break;
        case 'bookmark_changed': applyBookmarkChanged(msg.payload); break;
        case 'bookmarks': BookmarkDrawer.handleMessage(msg); break;
        case 'open_game': {
            // 邀约直达：桌面由 main.js 主进程拦截开窗（此分支 Electron 态不会走到）；
            // 手机态无独立窗口，走安卓桥打开壳内游戏页
            const game = msg.payload?.game || '';
            if (window.__isPhone) {
                syncMainNav('game');
                window.androidBridge?.showGame?.(game);
            } else {
                window.electronAPI?.openGameWindow?.();
            }
            break;
        }
        // 游戏消息全部由独立游戏窗口路由，主聊天不渲染、不弹错
        case 'game_state':
        case 'game_comment':
        case 'game_error':
        case 'game_chat_reset':
            break;
        case 'error': {
            hideThinking();
            const code = msg.payload.code || '';
            // 游戏类错误由游戏窗口自己消化；商店类错误由小卖部面板 toast；
            // 主聊天只处理聊天错误（清单见 GAME_PANEL_ERROR_CODES 注释）
            if (GAME_PANEL_ERROR_CODES.includes(code)) break;
            // N26 打回2：端口占用横幅进场，置防降级标记（断连守卫见 onStatus）
            if (code === 'backend_port_in_use') portBusyBanner = true;
            // N28：model_unavailable（chat_pipeline.py:126 未配模型硬校验）是
            // 引导条检测源②——拉起一次性引导（已引导/已在场则静默返回）
            const goSettings = code === 'model_unavailable'
                ? { label: '去配置', onClick: () => openSettingsPanel('model') }
                : null;
            if (goSettings) maybeShowModelGuide();
            // N27（00 §0.8 硬约束②）：横幅主文案换她的口吻（按错误码/类型随机），
            // 系统原始报错降级为横幅小字 + 气泡角注悬停 title——横幅与
            // 「重试/设置」按钮保留（排障需要，见 showBanner/failStreaming）
            const line = herErrorLine(classifyChatError(code, msg.payload.message));
            // N28：失败气泡尾部挂同款「去配置」（有失败气泡才渲染；此错误是
            // 入口硬校验、首个 chunk 前就返回，典型路径无气泡，引导由横幅兜底）
            failStreaming(line, msg.payload.message, goSettings);
            showBanner(line, 'error', msg.payload.message);
            // 2026-12-12：除操作/配置类（面板已就地提示、与聊天轮次无关）外，
            // 一律把失败落到这条用户消息上——横幅可能被 connected 收掉，红字不会
            if (classifyChatError(code, msg.payload.message) !== 'neutral') markTurnFailed();
            break;
        }
        case 'pong': break;
    }
});

// N25 崩溃排障通道：连续崩溃次数渲染层自维护（preload 的 python-crashed 只转发
// code，主进程 restartAttempts 传不过来），连上即归零——与 main.js READY 归零
// 同口径。连溃 5 次=退避已封顶（main.js 转每 60s 持续重试），横幅升级终态提示
let crashCount = 0;

// N26 打回2：端口被顶横幅在场标记。占用后不再 spawn → python-crashed 不再来 →
// crashCount 冻结在 <5，N25 打回1 只护 crashCount>=5 的终态横幅罩不住它——
// WS 每 ~2s 重连失败的 close→disconnected 广播会把占用横幅打回「正在连接后端...」
// （error 先于 close 到达，横幅每轮闪现即被压回，用户感知仍是"无指向"）。
// error 分支见 code=backend_port_in_use 置位；disconnected 不覆盖；真连上
// （connected 分支）才收横幅并解除
let portBusyBanner = false;

window.electronAPI.onStatus((status) => {
    lastConnStatus = status;
    updateStatusDot();
    if (status === 'connected') {
        hideBanner();
        crashCount = 0; // 后端活过来了：连溃计数归零（N25，同 main.js READY 归零）
        portBusyBanner = false; // 真连上才解除占用横幅防降级（N26 打回2）
        // 断线兜底（2026-09-10）：后端重启会让本轮 chat_done 永不到达。重连成功
        // 时若还挂着生成中状态，就地收尾，发送按钮不再永久禁用（另有看门狗兜底）
        // P1（2026-09-12）：reset 留下的半截正文由 handleMessages 补拉保留
        //（无 id 气泡摘出重挂），迟到的 chat_done 由 handleDone 无 bubble 兜底
        // 就地落泡——重连不再丢正文；水位守卫见 handleMessages
        // N27：气泡失败角注用她的口吻（network 池），系统口径收进角注 title
        if (btnSend.disabled || streamingBubble) {
            resetStreaming(herErrorLine('network'), '连接中断，这条没有生成完');
        }
        // 启动竞态兜底（2026-09-10）：首屏请求若在 WS 连上之前发出会丢，
        // 每次连上就补拉一轮（角色名/签名/今日 token/熟悉度/说说）
        window.electronAPI.getPersona();
        window.electronAPI.getStats();
        window.electronAPI.loadMessages(null);
        if (typeof window.electronAPI.sendWS === 'function') {
            window.electronAPI.sendWS('get_relationship', {});
            window.electronAPI.sendWS('get_moments', {});
            window.electronAPI.sendWS('get_model_health', {});   // 重连后同步巡检状态
            window.electronAPI.sendWS('get_settings', {});       // N28：自查模型配置（引导条检测源①）
            window.electronAPI.sendWS('get_voice_status', {});   // V-C：麦克风入口显隐 / 秒数额度
            window.electronAPI.sendWS('get_tts_status', {});     // T-C：朗读开关/音量/调速能力缓存
        }
    }
    if (status === 'disconnected') {
        // N25 打回1：连溃 ≥5 的终态横幅在场时，disconnected 不得降级覆盖——
        // 崩溃循环里 WS 重连每 ~2s 失败一轮就广播一次 disconnected，无条件
        // showBanner 会把含日志路径的终态文案在 2s 内打回"正在连接后端..."，
        // 终态提示整个崩溃周期（48~60s）几乎不可见。终态横幅保持到真连上
        // （connected 分支 hideBanner+归零）。
        // N26 打回2：端口占用横幅同款防降级（portBusyBanner 在场时不覆盖）——
        // 占用后不再 spawn、crashCount 冻结 <5，上面那条保护罩不住它，且每轮
        // error（重发占用横幅）先到、close（disconnected 广播）后到，不守卫的
        // 话占用提示每 2s 闪现即被压回
        if (crashCount < 5 && !portBusyBanner) showBanner('正在连接后端...', 'warning');
    }
});

window.electronAPI.onPythonCrashed((code) => {
    crashCount++;
    // 连溃 ≥5 次（退避封顶后仍在崩）：不再许"正在重启"的愿，升级终态提示并给
    // 日志路径（N25；日志=数据目录/logs/app.log，composition.py RotatingFileHandler）
    showBanner(crashCount >= 5
        ? `后端已连续崩溃 ${crashCount} 次，仍在每分钟自动重试。日志：%APPDATA%\\ai-desktop-companion\\data\\logs\\app.log`
        : `后端进程异常退出 (code: ${code})，正在重启...`, 'error');
    // 2026-12-12：崩在生成中 = 这轮必然没有回复，重试入口立刻挂到那条用户消息上
    //（不等重连后的 resetStreaming，用户当场就能点；重试会走 resend_message_id）
    if (btnSend.disabled || streamingBubble) markTurnFailed();
});

// 冷启动「正在连接」横幅（批C3）：ws-status 只在 WS open/close 时才发事件，
// 冷启动到首次连接结果之间界面毫无提示（看着像已就绪）。这里主动显示一次，
// 后端就绪后由 onStatus('connected') 分支的 hideBanner() 收起（chat.js 上方）；
// 后端不在则与 disconnected 路径同文案常驻，直至连上
showBanner('正在连接后端…', 'warning');

// 界面缩放档位恢复（批C5）：外观面板三档存 localStorage('ui-zoom')，启动即恢复。
// 设置视图内嵌本窗（settings.js 同窗同 localStorage），两处恢复幂等；
// 存在性守卫：mock 预览（浏览器）无 setZoom 不抛错（与 settings.js onSaveFail 守卫同款）。
// 裸块包裹：本文件与 settings.js 同 document 加载（index.html），顶层 const 共享全局
// 词法作用域会重名报错，块级作用域各自隔离
{
    const z = parseFloat(localStorage.getItem('ui-zoom') || '1');
    if (z && z !== 1 && typeof window.electronAPI.setZoom === 'function') {
        window.electronAPI.setZoom(z);
    }
}

btnSend.addEventListener('click', sendMessage);
input.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return; // IME 组合态(拼音上屏 Enter)不触发
    // 手机竖屏：软键盘 Enter = 换行，发送只走按钮（§4.5）；桌面 Enter 仍发送
    if (isPhone) return;
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
    }
});
input.addEventListener('input', autoResize);

// HTML 零 autofocus（§9.1 推荐方案）：桌面由 JS 回焦输入框；手机不主动聚焦，避免进 App 就弹软键盘
if (!isPhone) input.focus();

// ---- N7 停止生成（2026-10-06）----
// 主聊天流式期间输入栏出现停止键（显隐跟随三处上锁点/两处解锁点，与
// btnSend.disabled 同步），点击发 chat_stop：后端 Task.cancel 当前 handle_chat
// 任务并回 chat_done{aborted:true}，handleDone 收到后保留半截文本并解锁。
// 后端没有在跑任务时（竞态：正常收尾已在路上）也回空 aborted 包兜底解锁。
function showStopBtn() {
    btnStop.disabled = false; // 复位上一次点击的防双击锁
    btnStop.classList.remove('hidden');
}
function hideStopBtn() {
    btnStop.classList.add('hidden');
    btnStop.disabled = false;
}
btnStop.addEventListener('click', () => {
    if (btnStop.disabled) return;
    btnStop.disabled = true; // 防双击：一次生成只发一个 stop，解锁点统一切回
    window.electronAPI.sendWS('chat_stop', {});
});

// ---- 发图：选择 / 粘贴 / 预览（缩略图） ----
let pendingImages = []; // data URL

btnAttach.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => {
    filesToDataUrls(fileInput.files).then((urls) => {
        addPendingImages(urls);
        fileInput.value = '';
    });
});
input.addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith('image/'));
    if (files.length) {
        e.preventDefault();
        filesToDataUrls(files).then(addPendingImages);
    }
});

function filesToDataUrls(files) {
    // N11（2026-10-06）：超 4 张不再静默丢弃，toast 明示（toast 为 panels/registry.js
    // 顶层全局函数，index.html 先于本文件加载，settings.js:201 同款裸调用）
    if (files.length > 4) toast('一次最多发 4 张图片');
    return Promise.all([...files].slice(0, 4).map((f) => new Promise((resolve) => {
        const r = new FileReader();
        r.onload = () => resolve(r.result);
        r.onerror = () => resolve(null);
        r.readAsDataURL(f);
    }))).then((urls) => urls.filter(Boolean));
}

function addPendingImages(urls) {
    const merged = [...pendingImages, ...urls];
    // N11（2026-10-06）：追加超出 4 张上限的截断同样 toast 明示（如已有 3 张再贴 2 张）
    if (merged.length > 4) toast('一次最多发 4 张图片');
    pendingImages = merged.slice(0, 4);
    renderAttachPreview();
}

function renderAttachPreview() {
    attachPreview.innerHTML = '';
    attachPreview.classList.toggle('hidden', pendingImages.length === 0);
    pendingImages.forEach((url, i) => {
        const wrap = document.createElement('div');
        wrap.className = 'attach-thumb';
        const img = document.createElement('img');
        img.src = url;
        const del = document.createElement('button');
        del.className = 'attach-del';
        del.type = 'button';
        del.setAttribute('aria-label', '移除这张图片');
        del.title = '移除';
        del.append(icon('x'));
        del.addEventListener('click', () => {
            pendingImages.splice(i, 1);
            renderAttachPreview();
        });
        wrap.append(img, del);
        attachPreview.append(wrap);
    });
}

// ---- 页内快速搜索（收藏与历史在独立抽屉，见 bookmarks/drawer.js） ----
document.getElementById('btn-search').addEventListener('click', toggleSearch);
document.getElementById('btn-search-close').addEventListener('click', closeSearch);
document.getElementById('btn-search-prev').addEventListener('click', prevSearchResult);
document.getElementById('btn-search-next').addEventListener('click', nextSearchResult);
chatSearchInput.addEventListener('input', debounce(doSearch, 300));
chatSearchInput.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return; // IME 组合态(拼音上屏 Enter)不触发
    if (e.key === 'Enter') nextSearchResult();
    if (e.key === 'Escape') closeSearch();
});

// §3.1/§3.4 窗口材质：主进程回报平台与系统按钮宽度（Win 用覆盖式标题栏，
// 右侧 138px 归系统控制按钮，工具栏要让位）；主题切换时回传标题栏配色。
(function initWindowChrome() {
    const root = document.documentElement;
    const applyThemeChrome = () => {
        if (!window.electronAPI?.setWindowTheme) return;
        const cs = getComputedStyle(root);
        const symbolColor = (cs.getPropertyValue('--label-2') || '').trim();
        const backgroundColor = (cs.getPropertyValue('--bg-window') || '').trim();
        const rgb = (v) => {
            // var() 里是 rgba 文本，主进程只吃 #hex；用 canvas 折算
            const c = document.createElement('canvas');
            c.width = c.height = 1;
            const ctx = c.getContext('2d');
            ctx.fillStyle = v;
            ctx.fillRect(0, 0, 1, 1);
            const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
            return `#${[r, g, b].map((n) => n.toString(16).padStart(2, '0')).join('')}`;
        };
        window.electronAPI.setWindowTheme({
            symbolColor: symbolColor ? rgb(symbolColor) : '#6E6E73',
            backgroundColor: backgroundColor ? rgb(backgroundColor) : '#ECECEC',
        });
    };
    if (window.electronAPI?.onWinChrome) {
        window.electronAPI.onWinChrome((info) => {
            root.dataset.platform = info.platform || '';
            root.dataset.material = info.material || 'solid';
            root.style.setProperty('--win-controls-w', `${info.controlsWidth || 0}px`);
            applyThemeChrome();
        });
    }
    new MutationObserver(applyThemeChrome).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
})();

// 左侧导航：聊天 ↔ 内嵌设置视图切换
const PANEL_BUTTONS = ['preset', 'persona', 'memory', 'diary', 'moments'];  // 主栏入口的面板，其余归设置高亮

function showView(name) {
    document.getElementById('view-chat').classList.toggle('active', name === 'chat');
    document.getElementById('view-settings').classList.toggle('active', name === 'settings');
}

function syncMainNav(panelId) {
    document.querySelectorAll('#side-nav .nav-btn').forEach((btn) => {
        const p = btn.dataset.panel;
        const on = (panelId === 'chat' && p === 'chat')
            || (panelId === 'game' && p === 'game')
            || (panelId !== 'chat' && panelId !== 'game' && p === panelId)
            || (panelId !== 'chat' && panelId !== 'game' && p === 'settings'
                && !PANEL_BUTTONS.includes(panelId));
        btn.classList.toggle('active', on);
        // §9：aria-selected 跟随选中态（tablist 语义）
        btn.setAttribute('aria-selected', String(on));
        if (on) btn.setAttribute('aria-current', 'page');
        else btn.removeAttribute('aria-current');
    });
}

// §4.4：窗口失焦 → 一级导航落到禁用水位（主色实底改中性）
function syncWindowFocus() {
    if (isPhone) return;   // 手机无窗口失焦概念（§3.3 ②）
    document.body.classList.toggle('win-blurred', !document.hasFocus());
}
window.addEventListener('focus', syncWindowFocus);
window.addEventListener('blur', syncWindowFocus);
document.addEventListener('visibilitychange', syncWindowFocus);
syncWindowFocus();

function openSettingsPanel(panelId) {
    showView('settings');
    if (typeof window.__activatePanel === 'function') {
        // 批B：面板收成 hub 后，面板 id 与一级导航 id 不再一一对应（日记/说说/游戏
        // 成了「生活」hub 的 tab），高亮由 settings.js 激活时统一同步，这里不再重复
        // syncMainNav(panelId)——否则 'persona'/'memory' 这类 id 会把高亮清空。
        window.__activatePanel(panelId);
    } else {
        syncMainNav(panelId || 'settings');
    }
    // §7.4 ④：带具体 panelId 是深链直达 detail；null 进 list 导航
    const vs = document.getElementById('view-settings');
    if (vs) vs.dataset.stage = panelId ? 'detail' : 'list';
}
window.__syncMainNav = syncMainNav;

// 设置工具栏「‹ 返回」与文外面板入口共用同一视图切换（settings.js 调用）
window.__showView = (name) => {
    showView(name);
    syncMainNav(name === 'settings' ? 'settings' : 'chat');
    if (name === 'chat') document.getElementById('input')?.focus();
};

// §3.1 侧栏宽度：180~280 拖拽 + 记忆（localStorage 'nav-w'）；键盘 ←/→ 也可调
(function initNavResize() {
    // 手机态整段跳过（§3.3 ①）：必须在读 localStorage('nav-w') 之前 return，
    // 否则手机会读到桌面存的值并写进 --nav-w-cur，与 tab bar 的 width:auto 打架
    if (document.documentElement.dataset.form === 'phone') return;
    const nav = document.getElementById('side-nav');
    const handle = document.getElementById('side-nav-resizer');
    if (!nav || !handle) return;
    const MIN = 180, MAX = 280;
    const clamp = (w) => Math.max(MIN, Math.min(MAX, Math.round(w)));
    const apply = (w, save) => {
        const v = clamp(w);
        nav.style.setProperty('--nav-w-cur', v + 'px');
        if (save) { try { localStorage.setItem('nav-w', String(v)); } catch { /* 忽略 */ } }
    };
    let saved = 0;
    try { saved = Number(localStorage.getItem('nav-w')) || 0; } catch { /* 忽略 */ }
    if (saved) apply(saved, false);

    let dragging = false;
    handle.addEventListener('pointerdown', (e) => {
        dragging = true;
        handle.setPointerCapture(e.pointerId);
        document.body.classList.add('nav-resizing');
        e.preventDefault();
    });
    handle.addEventListener('pointermove', (e) => {
        if (!dragging) return;
        apply(e.clientX - nav.getBoundingClientRect().left, false);
    });
    const end = (e) => {
        if (!dragging) return;
        dragging = false;
        document.body.classList.remove('nav-resizing');
        apply(nav.getBoundingClientRect().width, true);
        try { handle.releasePointerCapture(e.pointerId); } catch { /* 忽略 */ }
    };
    handle.addEventListener('pointerup', end);
    handle.addEventListener('pointercancel', end);
    handle.addEventListener('keydown', (e) => {
        const cur = nav.getBoundingClientRect().width;
        if (e.key === 'ArrowLeft') { e.preventDefault(); apply(cur - 8, true); }
        else if (e.key === 'ArrowRight') { e.preventDefault(); apply(cur + 8, true); }
    });
})();

document.querySelectorAll('#side-nav .nav-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
        const panel = btn.dataset.panel;
        stickerPop?.classList.add('hidden');  // 弹层是 fixed 悬浮，切视图不收会盖住设置区
        audioPop?.classList.add('hidden');
        if (panel === 'chat') {
            showView('chat');
            syncMainNav('chat');
            window.__mobileClearUnread?.();
        } else if (panel === 'game') {
            // 游戏入口：手机态走安卓桥开壳内游戏页；桌面开独立游戏窗口（主视图保持在聊天）
            if (window.__isPhone) {
                syncMainNav('game');
                window.androidBridge?.showGame?.('');
                return;
            }
            syncMainNav('chat');
            window.electronAPI?.openGameWindow?.();
        } else {
            openSettingsPanel(panel === 'settings' ? null : panel);
        }
    });
});

if (window.electronAPI.onShowView) {
    window.electronAPI.onShowView((panel) => openSettingsPanel(panel === 'settings' ? null : panel));
}

// N8：报错横幅最常见来源是模型未配/请求失败（健康横幅同款口径「设置 → 模型」），直达模型面板
btnBannerSettings.addEventListener('click', () => openSettingsPanel('model'));

// 启动时拉取角色、历史与真实 Token 统计
window.electronAPI.getPersona();
loadMode = 'initial';
window.electronAPI.loadMessages(null);
window.electronAPI.getStats();
// D1 仪式感：熟悉度徽章初值（晋级由 stage_up 推送实时庆祝）
if (typeof window.electronAPI.sendWS === 'function') {
    window.electronAPI.sendWS('get_relationship', {});
    window.electronAPI.sendWS('get_moments', {});   // 签名兜底数据源（最新说说）
    window.electronAPI.sendWS('get_voice_status', {});  // V-C：首次连接拉语音状态（入口显隐/额度）
    window.electronAPI.sendWS('get_tts_status', {});    // T-C：首次连接拉 TTS 状态（角标显隐依据）
    // N28 模型配置自查不在此处发：settings.js:144 加载时已 getSettings() 一次，
    // 冷启动 WS 未连上时由 onStatus('connected') 块补拉（chat.js 上方）
}

// ============================================================
// 亲密度仪式感（D1）：常驻徽章 + 晋级全屏庆祝
// ============================================================
const STAGE_CN = { stranger: '初识', acquaintance: '熟识', friend: '朋友', close: '亲密' };

function applyRelationship(p) {
    if (!p || !relChip) return;
    relChip.hidden = false;
    relChip.querySelector('.rel-lv').textContent = `熟悉度 Lv.${p.level}`;
    const bar = relChip.querySelector('.rel-bar i');
    bar.style.width = `${Math.round((p.progress ?? 0) * 100)}%`;
    const name = STAGE_CN[p.stage] || '';
    const days = p.days_together != null ? ` · ${p.days_together} 天` : '';
    const next = p.next_at ? ` · 距下一级 ${Math.max(0, p.next_at - (p.closeness || 0)).toFixed(1)}` : '';
    relChip.title = `熟悉度 Lv.${p.level} · ${name}${days}${next}`;
}

function showStageUpToast(p) {
    document.getElementById('stageup-toast')?.remove();
    const el = document.createElement('div');
    el.id = 'stageup-toast';
    const name = STAGE_CN[p.stage] || '';
    el.innerHTML =
        `<div class="su-kicker">你们的关系升级了</div>` +
        `<div class="su-title">Lv.${p.level} · ${escapeHtml(name)}</div>` +
        `<div class="su-sub">她好像更离不开你了（累计 ${Number(p.closeness || 0).toFixed(1)}）</div>`;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3500);
}

// 后端基址统一取自 lib/config.js（P0-6 第2小批）；本地别名保留以复用下方既有拼接
const BACKEND_BASE = BackendConfig.BACKEND_BASE;

// 模型健康横幅（09-11，P69 巡检）：任一槽位降级常驻提醒，恢复自动撤。
// 只在降级/恢复的边界推送，不会反复弹
let healthBannerUp = false;
function handleModelHealth(payload) {
    const names = { chat: '聊天主力', memory: '杂务小模型（摘要/记忆）', embedding: '向量嵌入' };
    const bad = Object.entries(payload.slots || {}).filter(([, v]) => v.degraded);
    if (bad.length) {
        showBanner('模型健康异常：' + bad.map(([k, v]) =>
            `${names[k] || k}（${String(v.last_error || '连续失败').slice(0, 70)}）`).join('；')
            + ' —— 摘要/记忆等功能可能受影响，建议到「设置 → 模型」更换', 'error');
        healthBannerUp = true;
    } else if (healthBannerUp) {
        hideBanner();
        healthBannerUp = false;
    }
}

// ============================================================
// 消息加载：初始 / 上拉更早（before_id）/ 跳转定位（around_id）
// ============================================================

function handleMessages(payload) {
    const msgs = payload.messages || [];
    const mode = loadMode;
    loadMode = 'initial';

    if (mode === 'older') {
        prependHistory(msgs);
    } else {
        const incomingMax = msgs.length ? msgs[msgs.length - 1].id : null;
        // 竞态守卫（P58）：脚本载入与 connected 各拉一次，两份应答乱序到达时，
        // 旧的那份若整体替换会抹掉刚上屏的新消息（启动问候/用户抢发）。
        // 已有渲染水位且来件不超过水位 → 这份是旧快照，直接丢弃
        // P1 核对：historyFloorId 只在 initial/around 整包替换成功后前进一步；
        // older 上插不碰水位（prependHistory 只动 oldestMessageId），避免水位回退
        // 导致旧快照反复覆盖新消息；incomingMax 为空（空库）同样按旧快照丢弃
        if (mode === 'initial' && historyFloorId !== null
            && (incomingMax === null || incomingMax <= historyFloorId)) {
            hasMoreHistory = !!payload.has_more;
            document.getElementById('history-loading').classList.add('hidden');
            loadingOlder = false;
            return;
        }
        // P1 补拉保留正文：renderHistory 会清空容器，先把未落库的气泡
        //（流式中 / 刚发送待 ack / 断线失败态，无 data-id）摘出来，渲染完再挂回
        // 底部——重连补拉不再吃掉正在生成的正文；welcome 不是 .message，不受影响
        const pendingUnacked = [...chatMessages.querySelectorAll('.message:not([data-id]):not(.date-chip)')];
        for (const n of pendingUnacked) n.remove();
        // 跳转定位时目标即使是游戏消息也要渲染（例外）
        renderHistory(msgs, mode === 'around' ? payload.target_id : null);
        for (const n of pendingUnacked) chatMessages.appendChild(n);
        if (stickToBottom && pendingUnacked.length) scrollToBottom();
        if (incomingMax !== null) historyFloorId = incomingMax;
    }
    hasMoreHistory = !!payload.has_more;
    if (mode === 'around' && payload.target_id) {
        const el = messageIndex.get(payload.target_id)?.el;
        if (el) {
            el.classList.add('jump-target');
            setTimeout(() => el.classList.remove('jump-target'), 3000);
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
            // P61：搜索跳转的高亮在应答落地时补（不再赌 300ms 定时）
            if (pendingHighlightId === payload.target_id) {
                el.querySelectorAll('.bubble').forEach((b) => b.classList.add('highlight'));
            }
        }
        pendingHighlightId = null;
    }
    document.getElementById('history-loading').classList.add('hidden');
    loadingOlder = false;
}

function renderHistory(messages, forceId = null) {
    chatMessages.innerHTML = '';
    lastMsgDate = ''; // C6:容器清空,日期水位作废,重渲后首条消息必带日期条
    messageIndex.clear();
    resetTtsPending();
    oldestMessageId = null;
    if (!messages.length) return;
    for (const m of messages) {
        if (isGameMessage(m) && m.id !== forceId) continue; // 游戏消息属于游戏窗口
        addLoadedMessage(m);
    }
    refreshGroupTimes();
    // P60：around 跳转由调用方 scrollIntoView 定位，不再先拽底（避免先闪底再跳目标）
    if (!(forceId && messageIndex.get(forceId))) scrollToBottom();
}

function prependHistory(messages) {
    if (!messages.length) return;
    const marker = chatMessages.firstChild;
    const prevHeight = chatContainer.scrollHeight;
    for (const m of messages) {
        if (isGameMessage(m)) continue;
        // C6:上插路径不插日期条(plan 首版从简,只在追加路径插;且 chip 在 addMessage 里
        // 先于 el 挂底,insertBefore(el, marker) 单挪 el 会把 chip 丢在容器底)
        const el = buildMessageEl(m, { dateChip: false });
        chatMessages.insertBefore(el, marker);
        messageIndex.set(m.id, { el, data: m });
    }
    if (messages.length) {
        const first = messages.find((m) => !isGameMessage(m));
        if (first) oldestMessageId = first.id;
        else oldestMessageId = messages[0].id;
    }
    // 保持视口稳定：内容上方增高多少，就往下滚多少
    chatContainer.scrollTop += chatContainer.scrollHeight - prevHeight;
}

function addLoadedMessage(m) {
    const el = buildMessageEl(m);
    chatMessages.appendChild(el);
    messageIndex.set(m.id, { el, data: m });
    if (oldestMessageId === null || m.id < oldestMessageId) oldestMessageId = m.id;
}

// 主聊天不渲染游戏消息（它们属于独立游戏窗口）；跳转定位到游戏消息时作为例外
function isGameMessage(m) {
    return !!m.game_session_id;
}

// 行内小表情（I2 行内化）：把后端占位符 [[stk:/images/stickers/x.png]] 渲染成跟文字
// 混排的小图；流式期间未闭合的占位符尾巴先隐藏，done 后完整渲染。
function renderStickers(html) {
    return String(html).replace(/\[\[stk:([^\]]+)\]\]/g, (_, p) =>
        `<img class="sticker-inline" src="${escapeHtml(BACKEND_BASE + p)}" alt="表情" loading="lazy">`);
}
function hideOpenStickerPlaceholder(html) {
    return String(html).replace(/\[\[stk:[^\]]*$/, '');
}
// 用户侧行内表情（2026-10-15 用户定案：表情要能插在文字中间，像正常聊天软件）：
// 点表情面板 → 往光标处插 [表情:名字]（她的输出协议同款），后端落库时解析成
// [[stk:<file>]] 占位符。本地即时气泡尚无后端落库正文，用面板回执攒的名字→文件表
// 把标记当场画成小图；历史/重载一律走后端占位符（不依赖这张表）。
const stickerPathByName = new Map();
function renderUserStickers(html) {
    return String(html).replace(/\[表情[:：]\s*([^\[\]]{1,24}?)\s*\]/g, (m, name) => {
        const p = stickerPathByName.get(name.trim());
        return p ? `<img class="sticker-inline" src="${escapeHtml(BACKEND_BASE + p)}" alt="表情" loading="lazy">` : m;
    });
}
// 用户气泡正文：先画 [表情:名字]（本地即时），再画后端占位符（历史/重载），两者互不重叠
function renderUserHtml(text) {
    return renderStickers(renderUserStickers(escapeHtml(text)));
}
// 人读纯文本（复制/展示用）：占位符 → [表情:名字]（与后端 _deinline_stickers 同口径）
function plainStickerText(text) {
    return String(text).replace(/\[\[stk:\/images\/stickers\/([^\]]+?)\.\w+\]\]/g, '[表情:$1]');
}
// 纯表情消息（无文字）→ 中等大小、去气泡底框，接近微信表情观感（发送方同理）
function applyStickerOnly(bubble, text) {
    const only = String(text).replace(/\[\[stk:[^\]]*\]\]/g, '')
        .replace(/\[表情[:：][^\[\]]*\]/g, '').trim() === '';
    bubble.classList.toggle('sticker-only', only && bubble.querySelector('.sticker-inline') !== null);
}

// 占位符生成的 img 是字符串插值，事件走委托（点击看原图）
chatMessages.addEventListener('click', (e) => {
    if (e.target.classList?.contains('sticker-inline')) openLightbox(e.target.src);
});
// C7 破图兜底：计划原文是给插值 img 加行内 onerror 属性，但 index.html:10 的 CSP 为
// script-src 'self' 'unsafe-eval'（无 'unsafe-inline'），行内事件处理器被 Chromium 拦
// （已 Playwright 实证报 "Executing inline event handler violates ..."），故改走捕获
// 阶段委托——error 事件不冒泡，捕获才能在容器上收到。只藏行内小表情；.bubble-img
// 资产大图破链保留浏览器默认破图呈现（静默隐藏会掩盖真实问题）。本段与上面的点击
// 委托同为顶层经典脚本代码，每次页面加载恰好执行一次，无重入路径，无需重复注册守卫。
chatMessages.addEventListener('error', (e) => {
    if (e.target.classList?.contains('sticker-inline')) e.target.style.display = 'none';
}, true);

// 思维链折叠（批2）：她的消息尾部「她心里在想 ▸」，默认收起；点击展开全文，再点收起。
// 挂在气泡内尾部（.message 是 flex 行，气泡外追加会横排挤坏布局）；chat_done 到达时
// 一次性渲染、不做流式展开；长文本 max-height 滚动（.thought-body）；游戏消息永不调用。
function attachThoughtFold(bubble, thought) {
    const text = String(thought || '').trim();
    if (!text || !bubble) return;
    const fold = document.createElement('div');
    fold.className = 'thought-fold';
    fold.setAttribute('role', 'button');
    fold.tabIndex = 0;
    const body = document.createElement('div');
    body.className = 'thought-body';
    body.hidden = true;
    body.textContent = text;
    const setLabel = (open) => { fold.textContent = `她心里在想 ${open ? '▾' : '▸'}`; };
    setLabel(false);
    const toggle = () => {
        const open = body.hidden;
        body.hidden = !open;
        fold.classList.toggle('open', open);
        setLabel(open);
    };
    fold.addEventListener('click', toggle);
    fold.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); }
    });
    bubble.appendChild(fold);
    bubble.appendChild(body);
}

function buildMessageEl(m, opts = {}) {
    let imgs = [];
    if (m.asset_ids) {
        try { imgs = JSON.parse(m.asset_ids).map((p) => BACKEND_BASE + p); } catch { /* 忽略坏数据 */ }
    }
    if (m.role === 'system') return buildSystemEl(m.content);
    // 语音消息按 role 分流：user = V-C 录音气泡；assistant = T-E 她侧语音气泡；
    // 旧数据无 content_type，落回普通文本渲染，完全不受影响
    if (m.content_type === 'voice') {
        if (m.role === 'assistant') return buildTtsVoiceEl(m);
        return buildVoiceElFromMessage(m);
    }
    // C6:带上消息时间戳(UTC 文本,addMessage 内按 formatMsgTime 同款约定解析归属日期);
    // opts(dateChip:false 上插标记)后铺开不被覆盖
    const el = addMessage(m.role, m.content, imgs, formatMsgTime(m.timestamp), { timestamp: m.timestamp, ...opts });
    applyBadge(el, m);
    if (m.annotation) {
        const badge = document.createElement('span');
        badge.className = 'note-badge';
        badge.append(icon('note'));
        badge.title = m.annotation;
        lastBubbleOf(el).appendChild(badge);
    }
    // 批2：历史消息同款折叠（load_messages 三种模式都经此处，与 chat_done 复用同一函数）
    if (m.role === 'assistant' && m.thought && !isGameMessage(m)) {
        attachThoughtFold(lastBubbleOf(el), m.thought);
    }
    // T-E：她的纯文字回复尾部挂「转成语音」按钮（已是语音气泡的不挂）
    if (m.role === 'assistant' && m.content_type !== 'voice' && m.id != null) {
        attachMakeVoiceButton({ el, data: m });
    }
    el.dataset.id = m.id;
    // 2026-12-12：后端判定"这条之后没有她的回复"（刷新/切会话/重启后仍要能重试）
    if (m.role === 'user' && m.pending_reply) attachReplyFail(el, m.id);
    return el;
}

// 上拉加载更早消息
chatContainer.addEventListener('scroll', () => {
    stickToBottom = isNearBottom();
    if (chatContainer.scrollTop > 60 || !hasMoreHistory || loadingOlder) return;
    loadingOlder = true;
    document.getElementById('history-loading').classList.remove('hidden');
    loadMode = 'older';
    window.electronAPI.loadMessages(oldestMessageId);
    // 应答丢失兜底（断线/后端重启）：5s 后自动解锁，避免分页永久锁死
    setTimeout(() => {
        if (loadingOlder && loadMode === 'older') {
            loadingOlder = false;
            document.getElementById('history-loading').classList.add('hidden');
        }
    }, 5000);
});

// 收藏抽屉/页内搜索的跳转入口（定位窗口 + 高亮）
window.__jumpToMessage = (messageId) => {
    loadMode = 'around';
    window.electronAPI.loadMessages(null, messageId);
};

function applyStats(payload) {
    const t = (payload.today?.input || 0) + (payload.today?.output || 0);
    dailyTokens = t;
    tokenInfo.textContent = `今日: ${t.toLocaleString()}`;
}

// ============================================================
// 收藏徽标 + 右键菜单（需求 1.4；收藏列表在 bookmarks/drawer.js）
// ============================================================

function applyBadge(el, m) {
    if (!el || !el.querySelector) return;
    const old = el.querySelector('.msg-badge');
    if (old) old.remove();
    if (!m.is_bookmarked) return;
    const badge = document.createElement('span');
    const byAi = m.bookmarked_by === 'ai';
    badge.className = `msg-badge ${byAi ? 'by-ai' : 'by-user'}`;
    badge.title = byAi ? '她收藏的' : '我收藏的';
    badge.setAttribute('aria-label', badge.title);
    badge.append(icon(byAi ? 'heart' : 'star'));
    lastBubbleOf(el).appendChild(badge);
}

function applyBookmarkChanged(payload) {
    const entry = messageIndex.get(payload.message_id);
    if (!entry) return;
    entry.data.is_bookmarked = payload.is_bookmarked;
    entry.data.bookmarked_by = payload.bookmarked_by;
    applyBadge(entry.el, entry.data);
}

const ctxMenu = document.getElementById('ctx-menu');
let ctxTargetId = null;

// 消息菜单（§4.7）：桌面走 contextmenu；手机走自定义 long-press（450ms + 10px 阈值）
function openMsgMenu(clientX, clientY, target) {
    const bubble = target.closest?.('.message');
    if (!bubble || !bubble.dataset.id) return;
    ctxTargetId = Number(bubble.dataset.id);
    const data = messageIndex.get(ctxTargetId)?.data;
    const bookmarked = data?.is_bookmarked && data?.bookmarked_by === 'user';
    ctxMenu.innerHTML = '';
    ctxMenu.append(
        menuItem('复制', () => {
            // 落库正文里的行内表情占位符还原成人读的 [表情:名字]（与后端 _deinline_stickers 同口径）
            navigator.clipboard.writeText(plainStickerText(data?.content || '')).catch(() => {});
        }, 'copy', 'Ctrl+C'),
        menuItem(bookmarked ? '取消收藏' : '收藏', () => {
            window.electronAPI.toggleBookmark(ctxTargetId, !bookmarked);
        }, 'bookmark'),
        menuItem(data?.annotation ? '修改标注' : '添加标注', () => editNote(ctxTargetId, data?.annotation || ''), 'pencil'),
    );
    // I2：聊天图片收进表情库（她和你之后都能用 [表情:名字] 引用）
    let collectPaths = [];
    try { collectPaths = JSON.parse(data?.asset_ids || '[]') || []; } catch { /* 忽略坏数据 */ }
    if (collectPaths.length) {
        ctxMenu.append(menuItem('收进表情库', () => {
            for (const p of collectPaths) {
                window.electronAPI.sendWS('collect_sticker', { path: p });
            }
            const note = buildSystemEl(`已收进表情库（${collectPaths.length} 张）`);
            chatMessages.append(note);
            scrollToBottom();
            setTimeout(() => note.remove(), 2500);
        }, 'photo'));
    }
    // V-C：用户语音消息（content_type='voice' 且有 audio_id）收进音频库
    if (data?.role === 'user' && data?.content_type === 'voice' && data?.audio_id != null) {
        ctxMenu.append(menuItem('收进音频库', () => {
            sendWS('collect_audio', { message_id: ctxTargetId });
        }, 'speaker'));
    }
    // 重新发送：仅用户消息。复用原文重生成回复，不产生重复消息
    if (data?.role === 'user') {
        ctxMenu.append(el('div', 'menu-sep', { role: 'separator' }),
            menuItem('重新发送', () => resendMessage(ctxTargetId), 'reply'));
    }
    // 重新生成回复：仅助手消息。找它前一条用户消息走 resend_message_id（原文复用，
    // 旧的这条回复留在原位）。2026-12-12：让"对这条回复不满意"也有入口，不再只能重打
    if (data?.role === 'assistant') {
        const prevUserId = precedingUserId(ctxTargetId);
        if (prevUserId != null) {
            ctxMenu.append(el('div', 'menu-sep', { role: 'separator' }),
                menuItem('重新生成回复', () => {
                    clearReplyFail();      // 旧红字（若还在）随新一轮一起收
                    resendMessage(prevUserId);
                }, 'retry'));
        }
    }
    ctxMenu.classList.remove('hidden');
    // 手机态菜单改底部 sheet（§6.2），跳过坐标定位；桌面按 clientX/Y 定位
    if (!isPhone) {
        const mh = ctxMenu.children.length * 32 + 8;
        ctxMenu.style.left = Math.min(clientX, window.innerWidth - 200) + 'px';
        ctxMenu.style.top = Math.min(clientY, window.innerHeight - mh) + 'px';
    }
    // §4.6：role=menu，打开即把焦点交给第一项，方向键/Enter/Esc 可走
    const first = ctxMenu.querySelector('[role="menuitem"]');
    if (first) first.focus();
}

chatMessages.addEventListener('contextmenu', (e) => {
    if (isPhone) { e.preventDefault(); return; }   // 手机不依赖系统 contextmenu
    openMsgMenu(e.clientX, e.clientY, e.target);
});

// 手机长按手势：450ms 命中；手指移动 >10px 取消；命中后自己开菜单
if (isPhone) {
    let lpTimer = null, lpX = 0, lpY = 0;
    const LP_MS = 450, LP_SLOP = 10;
    chatMessages.addEventListener('pointerdown', (e) => {
        if (e.pointerType === 'mouse') return;              // 鼠标走原 contextmenu
        const bubble = e.target.closest?.('.message');
        if (!bubble || !bubble.dataset.id) return;
        lpX = e.clientX; lpY = e.clientY;
        lpTimer = setTimeout(() => { lpTimer = null; openMsgMenu(lpX, lpY, e.target); }, LP_MS);
    });
    const lpCancel = () => { if (lpTimer) { clearTimeout(lpTimer); lpTimer = null; } };
    chatMessages.addEventListener('pointerup', lpCancel);
    chatMessages.addEventListener('pointercancel', lpCancel);
    chatMessages.addEventListener('pointermove', (e) => {
        if (lpTimer && Math.hypot(e.clientX - lpX, e.clientY - lpY) > LP_SLOP) lpCancel();
    });
}

// 右键菜单键盘导航（§4.6）
ctxMenu.addEventListener('keydown', (e) => {
    const items = [...ctxMenu.querySelectorAll('[role="menuitem"]')];
    if (!items.length) return;
    const idx = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); items[(idx + 1) % items.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); items[(idx - 1 + items.length) % items.length].focus(); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); hideCtxMenu(); }
});

// 重新发送：按消息 id 复用已落盘的文本与图片，重新生成回复（不新增重复消息）
function resendMessage(messageId) {
    if (btnSend.disabled) return; // 上一轮还在生成
    const welcome = chatMessages.querySelector('.welcome');
    if (welcome) welcome.remove();
    pendingTurnUserId = messageId;   // 这一轮等回复的就是这条（失败时红字还挂它）
    btnSend.disabled = true;
    thinking = true;
    updateStatusDot();
    armStreamWatchdog();
    showStopBtn(); // N7：重发轮同样可停止
    if (typeof window.electronAPI.sendWS === 'function') {
        window.electronAPI.sendWS('chat', { resend_message_id: messageId });
    } else {
        // 兜底（如浏览器预览无通用通道）：退化为重发文本
        const text = messageIndex.get(messageId)?.data?.content || '';
        window.electronAPI.sendChat(text, []);
    }
}

// ---- 「回复失败 · 点击重试」内联状态（2026-12-12）----
// 挂在用户消息的 .msg-body 里（气泡下方，随 .message 一起参与右键/定位/搜索高亮）；
// 点击 = resendMessage(同一条 id)，复用原文重生成，不新增消息。
function attachReplyFail(msgEl, msgId) {
    if (!msgEl || msgId == null) return;
    const body = msgEl.querySelector('.msg-body') || msgEl;
    if (body.querySelector('.reply-fail')) return;
    const wrap = document.createElement('div');
    wrap.className = 'reply-fail';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'reply-fail-btn';
    btn.title = '重新生成这条消息的回复（不会重复发送消息）';
    btn.append(icon('warning'), el('span', null, { text: REPLY_FAIL_TEXT }));
    btn.addEventListener('click', () => {
        clearReplyFail(msgId);   // 点即收（重试失败会由 markTurnFailed 再挂回来）
        resendMessage(msgId);
    });
    wrap.append(btn);
    body.append(wrap);
    if (stickToBottom) scrollToBottom();
}

// 清失败态：传 id 只清这条；不传 = 全清（成功收尾一律全清，防旧轮残留红字）
function clearReplyFail(msgId) {
    if (msgId != null) {
        messageIndex.get(msgId)?.el?.querySelector('.reply-fail')?.remove();
        return;
    }
    chatMessages.querySelectorAll('.reply-fail').forEach((n) => n.remove());
}

// 失败落到"触发这一轮的用户消息"上（400/网络断/空回复/后端重启/看门狗超时都走这里）
function markTurnFailed() {
    // 还没拿到 ack（消息 id 未落库）时跳过：此时没有可挂的持久目标，重载也不会
    // 出现 pending_reply，硬挂到上一条老用户消息上只会误导
    if (lastSent && lastSent.el && !lastSent.el.dataset.id) return;
    let id = pendingTurnUserId;
    if (id == null) {
        const lastUser = [...messageIndex.values()]
            .filter((v) => v.data && v.data.role === 'user')
            .sort((a, b) => b.data.id - a.data.id)[0];
        id = lastUser ? lastUser.data.id : null;
    }
    if (id == null) return;
    const entry = messageIndex.get(id);
    if (entry) attachReplyFail(entry.el, id);
}

// 助手消息菜单用：找它前面最近的一条用户消息 id（"重新生成回复"复用那条原文）
function precedingUserId(assistantId) {
    let best = null;
    for (const [id, v] of messageIndex) {
        if (!v.data || v.data.role !== 'user') continue;
        if (id < assistantId && (best === null || id > best)) best = id;
    }
    return best;
}

// 报错横幅的"重试" = 一键重发最后一条用户消息（回复失败最常见动作）
btnRetry.addEventListener('click', () => {
    hideBanner();
    const lastUser = [...messageIndex.values()]
        .filter((v) => v.data.role === 'user')
        .sort((a, b) => b.data.id - a.data.id)[0];
    if (lastUser) resendMessage(lastUser.data.id);
});

function menuItem(text, fn, iconName, kbd) {
    const b = document.createElement('button');
    b.type = 'button';
    b.setAttribute('role', 'menuitem');
    if (iconName) b.append(icon(iconName));
    b.append(el('span', null, null, text));
    if (kbd) b.append(el('span', 'menu-kbd', { text: kbd }));
    b.addEventListener('click', () => { fn(); hideCtxMenu(); });
    return b;
}

// ============================================================
// 工具栏「更多」菜单（§3.2）：今日 token 从顶栏移出 → 菜单只读项 + 今日回顾 / 她的说说 / 关于
// ============================================================
const btnMore = document.getElementById('btn-more');
const moreMenu = document.getElementById('more-menu');

function hideMoreMenu() {
    if (!moreMenu || moreMenu.classList.contains('hidden')) return;
    moreMenu.classList.add('hidden');
    btnMore?.setAttribute('aria-expanded', 'false');
}
function moreItem(text, fn, iconName) {
    const b = document.createElement('button');
    b.type = 'button';
    b.setAttribute('role', 'menuitem');
    b.append(icon(iconName));
    b.append(el('span', null, null, text));
    b.addEventListener('click', () => { hideMoreMenu(); fn(); });
    return b;
}
function openMoreMenu() {
    moreMenu.innerHTML = '';
    const usage = el('div', 'menu-info', { role: 'presentation' });
    usage.append(el('span', 'menu-info-label', { text: '今日用量' }),
        el('span', 'menu-info-value', { text: tokenInfo.textContent.replace(/^今日:\s*/, '') }));
    moreMenu.append(
        usage,
        el('div', 'menu-sep', { role: 'separator' }),
        moreItem('今日回顾', () => openSettingsPanel('diary'), 'diary'),
        moreItem('她的说说', () => openSettingsPanel('moments'), 'moments'),
        moreItem('设置…', () => openSettingsPanel(null), 'gear'),
        moreItem('关于', () => openSettingsPanel('about'), 'info'),
    );
    moreMenu.classList.remove('hidden');
    btnMore.setAttribute('aria-expanded', 'true');
    // 手机态菜单改底部 sheet（§6.2），跳过坐标定位，避免 inline left/top 覆盖 CSS 定位
    if (!isPhone) {
        const r = btnMore.getBoundingClientRect();
        const w = moreMenu.offsetWidth;
        moreMenu.style.left = Math.max(8, Math.min(r.right - w - 4, window.innerWidth - w - 8)) + 'px';
        moreMenu.style.top = r.bottom + 6 + 'px';
    }
    const first = moreMenu.querySelector('[role="menuitem"]');
    if (first) first.focus();
}
if (btnMore) {
    btnMore.addEventListener('click', (e) => {
        e.stopPropagation();
        if (moreMenu.classList.contains('hidden')) openMoreMenu(); else hideMoreMenu();
    });
    moreMenu.addEventListener('keydown', (e) => {
        const items = [...moreMenu.querySelectorAll('[role="menuitem"]')];
        const idx = items.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); items[(idx + 1) % items.length].focus(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); items[(idx - 1 + items.length) % items.length].focus(); }
        else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); hideMoreMenu(); btnMore.focus(); }
    });
    document.addEventListener('click', (e) => {
        if (!moreMenu.classList.contains('hidden') && !moreMenu.contains(e.target) && e.target !== btnMore) hideMoreMenu();
    });
}

// 消息标注（01 需求）：右键菜单内联输入，回车保存，空=移除
function editNote(messageId, current) {
    hideCtxMenu();
    const input = document.createElement('input');
    input.className = 'note-editor';
    input.value = current;
    input.placeholder = '写点备注，回车保存，清空=移除';
    input.addEventListener('keydown', (e) => {
        if (e.isComposing || e.keyCode === 229) return; // IME 组合态(拼音上屏 Enter)不触发
        if (e.key === 'Enter') {
            window.electronAPI.sendWS('set_note', { message_id: messageId, note: input.value });
            input.remove();
        }
        if (e.key === 'Escape') input.remove();
    });
    chatContainer.appendChild(input);
    input.focus();
}

window.electronAPI && window.electronAPI.onMessage((msg) => {
    if (msg.type !== 'note_saved' || !msg.payload?.ok) return;
    const entry = messageIndex.get(msg.payload.message_id);
    if (!entry) return;
    entry.data.annotation = msg.payload.note;
    let badge = entry.el.querySelector('.note-badge');
    if (msg.payload.note) {
        if (!badge) {
            badge = document.createElement('span');
            badge.className = 'note-badge';
            lastBubbleOf(entry.el).appendChild(badge);
        }
        badge.textContent = '';
        badge.append(icon('note'));
        badge.title = msg.payload.note;
    } else if (badge) badge.remove();
});

function hideCtxMenu() { ctxMenu.classList.add('hidden'); }
window.addEventListener('click', hideCtxMenu);
window.addEventListener('blur', hideCtxMenu);

// ============================================================
// 发送消息
// ============================================================

function sendMessage() {
    const text = input.value.trim();
    if (!text && pendingImages.length === 0) return;
    const images = pendingImages.slice();
    if (!sendUserText(text, images, () => {
        // T-E：「语音回复」粘住开启后，每条 chat 带 voice_reply: true；关闭则不带
        if (voiceReplyOn) {
            // 前置预判：engine_effective==='none'（未配置引擎/偏好 off/两闸都关，与朗读闸 enabled 无关）；
            // 不阻断聊天，先给可见提示，别等失败才说
            if (ttsStatus.engine_effective === 'none') toast('本地引擎未启动，语音消息会失败', 'error');
            sendWS('chat', { message: text, images, voice_reply: true });
        } else {
            window.electronAPI.sendChat(text, images);
        }
    })) return;
    input.value = '';
    pendingImages = [];
    renderAttachPreview();
    autoResize();
    scrollToBottom(); // 用户动作即意图：发送后必到底部
}

// 发送用户正文的共用状态机（sendMessage 与主动消息轻反应批4 A5 共用）：
// 本地气泡 + chat_ack 登记占位（右键/重发/收藏按 id 操作）+ 锁输入/思考点/看门狗。
// transport 由调用方注入（带图走 sendChat IPC，纯文本走 sendWS chat 透传）；
// 输入框清空等 UI 语义留在调用方。返回 false = 上一轮还在生成，未发出。
function sendUserText(text, images, send) {
    if (btnSend.disabled) return false;
    const welcome = chatMessages.querySelector('.welcome');
    if (welcome) welcome.remove();
    const bubble = addMessage('user', text, images || []);
    lastSent = { el: bubble, text, role: 'user' };
    btnSend.disabled = true;
    thinking = true;
    updateStatusDot();
    armStreamWatchdog();
    showStopBtn(); // N7：流式期间可停止（收 chat_done 前一直显示，含纯 ack 等待期）
    send();
    return true;
}

// chat_ack：用户消息落库回执 → 给刚发的气泡补 id 并登记索引；「她正在输入…」条亮起（批C4）
function handleChatAck(payload) {
    if (lastSent && lastSent.role === 'user' && !lastSent.el.dataset.id) {
        registerSentBubble(lastSent.el, payload.user_message_id, lastSent.text);
    }
    lastSent = null;
    // 2026-12-12：这一轮在等它的回复（失败时红字挂它）；重发开始即收掉旧红字
    pendingTurnUserId = payload.user_message_id;
    clearReplyFail(payload.user_message_id);
    typingBar.hidden = false;
}

// 她主动发来的消息（主动循环/反思按钮）：直接进气泡并登记索引（右键/收藏可用）
function handleProactiveMessage(payload, opts = {}) {
    const welcome = chatMessages.querySelector('.welcome');
    if (welcome) welcome.remove();
    const content = payload.content || '';
    const el = addMessage('assistant', content, [], null, { stagger: true });
    if (payload.message_id) {
        el.dataset.id = payload.message_id;
        messageIndex.set(payload.message_id, {
            el,
            data: { id: payload.message_id, role: 'assistant', content },
        });
        attachMakeVoiceButton(messageIndex.get(payload.message_id));
    }
    // 邀约（2026-09-10 游戏批）：气泡下挂「来一局 / 改天吧」，点击即回
    if (payload.action === 'invite_game' && payload.game) {
        attachInviteActions(el, payload.game);
    } else if (opts.reactions
               && !REACTION_EXCLUDED_ACTIONS.includes(payload.action || '')) {
        // 主动消息轻回应（批4 A5）：抱抱/哈哈/在忙，点击即回
        attachProactiveReactions(el);
    }
    if (stickToBottom) scrollToBottom();
}

// 邀约按钮（同 search-confirm 范式）：接受 → invite_accept（后端广播开游戏窗）；
// 婉拒 → invite_decline。10 分钟没理她自动收按钮，免得消息流里挂着僵尸按钮。
function attachInviteActions(msgEl, game) {
    const wrap = document.createElement('div');
    wrap.className = 'search-confirm';
    const mk = (label, accept) => {
        const b = document.createElement('button');
        b.textContent = label;
        b.addEventListener('click', () => {
            window.electronAPI.sendWS(accept ? 'invite_accept' : 'invite_decline', { game });
            wrap.remove();
        });
        return b;
    };
    wrap.append(mk('来一局！', true), mk('改天吧', false));
    msgEl.appendChild(wrap);
    setTimeout(() => {
        if (!wrap.isConnected) return;
        wrap.querySelectorAll('button').forEach((b) => b.remove());
        const tip = el('span', 'search-confirm-text', { text: '（没有回应，这次邀约过期了）' });
        tip.style.opacity = '.55';
        wrap.append(tip);
    }, 10 * 60 * 1000);
    if (stickToBottom) scrollToBottom(); // P59：上翻看历史时新邀约不强拽回底
}

// ---- 主动消息轻回应（批4 A5，同 search-confirm 按钮范式）----
// 点击 = 正文走普通 chat 管线（她的回复由 LLM 正常生成，管线自带兜底）+
// proactive_reaction 情绪修正（纯规则，增量在后端 config emotion.drift.reactions.*，
// 批5 自 proactive.reactions 迁入）。
// 按钮文案 = 前端常量（同 search_confirm「同意/取消」文案放法）。
const PROACTIVE_REACTIONS = [
    { kind: 'hug', label: '抱抱', text: '（轻轻抱了她一下）' },
    { kind: 'laugh', label: '哈哈', text: '哈哈哈' },
    { kind: 'busy', label: '在忙', text: '在忙，稍等我一下' },
];
// 这些主动消息不挂轻回应：邀约有自己的一对按钮；商店反应是刚买完的即时回应；
// 邀约应答是牌桌流程里的一来一回——都轮不到"轻回应"
const REACTION_EXCLUDED_ACTIONS = ['invite_game', 'shop', 'invite_accept', 'invite_decline'];

function attachProactiveReactions(msgEl) {
    const wrap = document.createElement('div');
    wrap.className = 'search-confirm';
    for (const r of PROACTIVE_REACTIONS) {
        const b = document.createElement('button');
        b.textContent = r.label;
        b.addEventListener('click', () => {
            if (b.disabled) return;
            // 正文按普通用户消息发送（sendUserText 共用状态机），她的回复由 LLM 正常生成
            if (!sendUserText(r.text, [],
                () => window.electronAPI.sendWS('chat', { message: r.text }))) return;
            window.electronAPI.sendWS('proactive_reaction', { kind: r.kind });
            setReactionsDisabled(wrap, '（已回应）');
            if (stickToBottom) scrollToBottom(); // P59：上翻点按钮不拽回底
        });
        wrap.appendChild(b);
    }
    msgEl.appendChild(wrap);
    // 10 分钟没点塌灰：视觉置灰但不删按钮（区别于邀约的过期塌字）
    setTimeout(() => {
        if (wrap.isConnected && !wrap.querySelector('button:disabled')) {
            setReactionsDisabled(wrap, '（这次没回应，按钮已过期）');
        }
    }, 10 * 60 * 1000);
    if (stickToBottom) scrollToBottom(); // P59 复核追记收口（2026-10-17）：渲染路径裸拽补守卫，
    // 与点击路径/邀约/搜索状态条/系统条同款——上翻看历史时她新来的轻回应条不强拽回底
}

// 塌灰：全部按钮禁用置灰（inline 样式，不动 styles/），尾部补一句状态小字
function setReactionsDisabled(wrap, tip) {
    wrap.querySelectorAll('button').forEach((b) => {
        b.disabled = true;
        b.style.opacity = '.45';
        b.style.cursor = 'default';
    });
    if (tip) {
        const t = el('span', 'search-confirm-text', { text: tip });
        t.style.opacity = '.55';
        wrap.appendChild(t);
    }
}

// 搜索进行态：一条临时状态条，完成后移除（结果走 search_done 气泡）
let searchStatusEl = null;

function handleSearchStatus(payload) {
    if (payload.done) {
        searchStatusEl?.remove();
        searchStatusEl = null;
        return;
    }
    const welcome = chatMessages.querySelector('.welcome');
    if (welcome) welcome.remove();
    if (!searchStatusEl) {
        searchStatusEl = document.createElement('div');
        searchStatusEl.className = 'search-status';
        chatMessages.appendChild(searchStatusEl);
    }
    searchStatusEl.textContent = payload.text || '正在查…';
    if (stickToBottom) scrollToBottom(); // P59：搜索进行态不抢滚动
}

// every 档联网确认：聊天内按钮问询（S 详设 §2.6）
function handleSearchConfirm(payload) {
    const wrap = document.createElement('div');
    wrap.className = 'search-confirm';
    wrap.append(el('span', 'search-confirm-text', { text: payload.description || '要联网查询，同意吗？' }));
    const mk = (label, ok) => {
        const b = document.createElement('button');
        b.textContent = label;
        b.addEventListener('click', () => {
            window.electronAPI.sendWS('search_confirm_ack', { token: payload.token, ok });
            wrap.remove();
        });
        return b;
    };
    wrap.append(mk('同意', true), mk('取消', false));
    chatMessages.appendChild(wrap);
    // 忽略超时回收（重构方案 3.3.7）：5 分钟没回应塌成一行灰字，不再常驻消息流
    setTimeout(() => {
        if (!wrap.isConnected) return;
        wrap.querySelectorAll('button').forEach((b) => b.remove());
        const tip = el('span', 'search-confirm-text', { text: '（未回应，这次联网已忽略）' });
        tip.style.opacity = '.55';
        wrap.append(tip);
    }, 5 * 60 * 1000);
    scrollToBottom();
}

// 表情包：输入栏按钮 → 表情网格 → 点选把 [表情:名字] 插到光标处，随文字混排发出（2026-10-15 定案）
const stickerPop = document.getElementById('sticker-pop');

// 输入栏"游戏"按钮（重构方案 3.3.6：此前无监听是死控件）→ 手机态走安卓桥；桌面开独立游戏窗口
document.getElementById('btn-game').addEventListener('click', () => {
    if (window.__isPhone) {
        syncMainNav('game');
        window.androidBridge?.showGame?.('');
        return;
    }
    if (window.electronAPI?.openGameWindow) window.electronAPI.openGameWindow();
});

document.getElementById('btn-sticker').addEventListener('click', () => {
    stickerPop.classList.toggle('hidden');
    if (!stickerPop.classList.contains('hidden')) loadStickers();
});

// ＋ 浮层（§4.1）：图片 / 表情包 / 邀她玩一局
const attachMenu = document.getElementById('attach-menu');
const btnPlus = document.getElementById('btn-plus');
function closeAttachMenu() {
    attachMenu.classList.add('hidden');
    btnPlus.setAttribute('aria-expanded', 'false');
}
btnPlus.addEventListener('click', (e) => {
    e.stopPropagation();
    const open = attachMenu.classList.contains('hidden');
    attachMenu.classList.toggle('hidden', !open);
    btnPlus.setAttribute('aria-expanded', String(open));
});
attachMenu.querySelectorAll('button').forEach((b) => b.addEventListener('click', closeAttachMenu));
document.addEventListener('click', (e) => {
    if (attachMenu.classList.contains('hidden')) return;
    if (attachMenu.contains(e.target) || e.target.closest?.('#btn-plus')) return;
    closeAttachMenu();
});

// 2026-10-15：面板不再"选一张就收"（留给连点插多张），改为点面板外收起
document.addEventListener('click', (e) => {
    if (stickerPop.classList.contains('hidden')) return;
    if (stickerPop.contains(e.target) || e.target.closest?.('#btn-sticker')) return;
    stickerPop.classList.add('hidden');
});

// 往输入框光标处插表情标记（插完光标落在标记之后 → 可连点连插、接着打字）
function insertStickerToken(name) {
    const token = `[表情:${name}]`;
    const start = input.selectionStart ?? input.value.length;
    const end = input.selectionEnd ?? start;
    input.value = input.value.slice(0, start) + token + input.value.slice(end);
    const pos = start + token.length;
    input.setSelectionRange(pos, pos);
    autoResize();
    input.focus();
}

function loadStickers() {
    stickerPop.innerHTML = '';
    const add = document.createElement('button');
    add.className = 'sticker-add';
    add.type = 'button';
    add.setAttribute('aria-label', '添加表情');
    add.append(icon('plus'), el('span', null, null, '添加'));
    add.addEventListener('click', () => {
        const fi = document.createElement('input');
        fi.type = 'file';
        fi.accept = 'image/png,image/jpeg,image/webp,image/gif';
        fi.onchange = () => {
            const f = fi.files && fi.files[0];
            if (!f) return;
            const r = new FileReader();
            r.onload = () => window.electronAPI.sendWS('upload_sticker',
                { name: f.name.replace(/\.[^.]+$/, ''), data_url: r.result });
            r.readAsDataURL(f);
        };
        fi.click();
    });
    stickerPop.append(add);
    window.electronAPI.sendWS('list_stickers', {});
}

window.electronAPI && window.electronAPI.onMessage((msg) => {
    // 同图去重命中：这张已经在库里，报实际名（本地"已收进"条照发，动作已受理）
    if (msg.type === 'sticker_collected' && msg.payload?.duplicate) {
        toast(`这张已经在库里了【${msg.payload.name || ''}】`);
        return;
    }
    if (msg.type !== 'stickers') return;
    stickerPop.innerHTML = '';
    const add = document.createElement('button');
    add.className = 'sticker-add';
    add.type = 'button';
    add.setAttribute('aria-label', '添加表情');
    add.append(icon('plus'), el('span', null, null, '添加'));
    add.addEventListener('click', loadStickers);
    stickerPop.append(add);
    for (const it of msg.payload?.items || []) {
        // 名字→文件表：本地即时气泡把 [表情:名字] 当场画成小图（历史走后端占位符）
        if (it.name && (it.file || it.url)) stickerPathByName.set(it.name, it.file || it.url);
        const holder = document.createElement('span');
        holder.className = 'sticker-holder';
        const img = document.createElement('img');
        img.className = 'sticker-item';
        img.src = BACKEND_BASE + (it.url || it.file);
        // I2：解释提示（她按这个理解表情，鼠标悬停可见）
        img.title = it.description ? `${it.name}｜${it.description}` : it.name;
        img.addEventListener('click', () => {
            // 2026-10-15 用户定案：表情要能像正常聊天软件一样插在文字中间——
            // 点选即把 [表情:名字] 插到光标处（后端落库时解析成行内小表情），
            // 不再走"待发送图片"链路（那条链只能把图堆在气泡头部）
            if (!it.name) return;
            insertStickerToken(it.name);
        });
        // I2：软删除入口（物理保留，只是从库里下架）
        const del = document.createElement('button');
        del.className = 'sticker-del';
        del.type = 'button';
        del.setAttribute('aria-label', '从表情库移除');
        del.title = '从表情库移除（软删除）';
        del.append(icon('x'));
        del.addEventListener('click', (ev) => {
            ev.stopPropagation();
            window.electronAPI.sendWS('delete_sticker', { id: it.id });
            holder.remove();
        });
        holder.append(del, img);
        stickerPop.append(holder);
    }
});

// ============================================================
// V-C 语音输入 / 音频库（契约 voice_contract.md §3/§6）
// 采集：Web Audio（AudioContext 16kHz）AudioWorklet，不支持退化 ScriptProcessorNode；
// Float32 → 单声道 → 16bit 小端 → 手写 44 字节 RIFF/WAVE → base64 data URL。
// 严禁 MediaRecorder（Chromium 出 WebM，ASR 不认）。
// ============================================================

// §1.4 占位正文（逐字，前后端共用）
const VOICE_RECOGNIZING_PLACEHOLDER = '［语音识别中…］';
const VOICE_FAILED_PLACEHOLDER = '［语音识别失败］';

let voiceStatus = {
    enabled: false, max_input_s: 60, max_bytes: 2500000,
    daily_max_seconds: 0, used_seconds: 0, remaining_seconds: -1,
};
let pendingVoiceBubble = null;   // 刚发出、等待 voice_accepted 登记 id 的语音气泡
let pendingVoiceData = null;     // 与气泡同挂的语音数据对象（三态渲染用）
let rec = null;                   // 现场录音器状态（见 startRecording）
let recStarting = false;          // 权限请求在途守卫，防重复 getUserMedia
let audioItems = [];              // 音频库列表（audio_list 回执）
let sharedAudio = null;           // 面板共用的播放元素

// 本地 WS 透传小助手（与既有直调 sendWS 同语义，集中守卫通道缺失）
function sendWS(type, payload) {
    if (typeof window.electronAPI.sendWS === 'function') {
        window.electronAPI.sendWS(type, payload || {});
    }
}

// ============================================================
// TTS 语音合成（T-C，契约 tts_contract.md §3/§5）
// 全局唯一播放器实例：新音频到达先 stop 上一条，不叠音；有声必有角标。
// 角标三态：idle（静态灰喇叭）/ playing（三根竖条声波动画）/ skipped（斜线喇叭）。
// enabled=false 时任何气泡上都不渲染角标（不是灰显）；历史消息无 tts 字段完全不受影响。
// ============================================================
let ttsStatus = {
    enabled: false, engine: 'auto', engine_effective: 'none',
    // 双闸：enabled=朗读角标（默认 false）；voice_message_enabled=语音消息气泡（默认 true），互相独立
    voice_message_enabled: true,
    has_local: false, has_fallback: false,
    volume: 0.8, speed_factor: 1.0, speed_supported: true, preview_text: '',
    auto_play: true,
};
let ttsPlayer = null;                      // 全局唯一 <Audio> 实例
const ttsUrlByMessage = new Map();        // message_id → 已缓存音频 url（重听用，不发新请求）

// W-F/W-G：本地引擎 Supervisor 状态（tts_local_state 推送）与 pending 消息集合
let localEngineState = '';
const ttsPendingIds = new Set();
const ttsPendingSince = new Map();        // message_id → 进入 pending 的时间戳（算「已等待 Ns」）
const ttsPendingPhase = new Map();        // message_id → progress 阶段：starting | synthesizing（文案按此取，不依赖全局快照）
let ttsPendingTimer = null;               // pending 文案 5s 刷新计时器
let ttsLocalBar = null;                    // 输入区上方轻提示条（懒建，隐藏态不占视觉）

// 契约 §3.3 reason → 角标文案；disabled/empty 两种不渲染角标（空串占位，调用方据此跳过）
const TTS_REASON_TEXT = {
    disabled: '',
    engine_unavailable: '引擎未启动',
    not_configured: 'base_url 未填',
    too_long: '文本过长',
    budget: '预算已用完',
    empty: '',
    timeout: '合成超时',
    content_risk: '内容未通过审核',
    server: '服务繁忙',
    error: '合成失败',
    webui_busy: 'IndexTTS WebUI 正在占用显存，关掉它或稍后重试',
    playback: '语音加载失败，请检查网络',
};

// 语音消息失败 reason → 气泡/提示文案（与朗读角标映射独立；engine_unavailable/not_configured 合并为引擎未启动）
const TTS_VOICE_REASON_TEXT = {
    engine_unavailable: '本地引擎未启动',
    not_configured: '本地引擎未启动',
    disabled: '语音消息已关闭',
    too_long: '太长了，这条就不做成语音了',
    budget: '预算已用完',
    timeout: '合成超时，已保留文字',
    engine_busy: '引擎还在忙，这条先发文字',
    content_risk: '内容未通过审核',
    server: '服务繁忙',
    error: '语音生成失败',
    webui_busy: 'IndexTTS WebUI 正在占用显存，关掉它或稍后重试',
    playback: '语音加载失败，请检查网络',
    // 前端看门狗：超过 2 分钟没有任何回执（后端/引擎都不吭声）→ 本地判失败，可重试
    stale: '这条语音没合成出来，点一下重试',
};

function handleTtsStatus(p) {
    if (!p) return;
    ttsStatus = Object.assign({}, ttsStatus, p);
    if (!ttsStatus.enabled) {
        // 朗读总闸关：撤掉在场角标、停掉播放、清缓存 url（契约 §3.4：静默口径）；不影响语音消息链路
        ttsStopCurrent();
        ttsUrlByMessage.clear();
        chatMessages.querySelectorAll('.tts-badge').forEach((b) => b.remove());
    }
    syncVoiceReplyUi();
}

// W-F：输入区上方轻提示条（仿 typingBar 轻提示；懒建节点，隐藏时不占视觉）
function showTtsLocalHint(text, warn) {
    if (!ttsLocalBar) {
        ttsLocalBar = document.createElement('div');
        ttsLocalBar.className = 'tts-local-bar';
        ttsLocalBar.setAttribute('role', 'status');
        ttsLocalBar.setAttribute('aria-live', 'polite');
        const inputArea = document.getElementById('input-area');
        const anchor = inputArea ? inputArea.parentNode : chatMessages.parentNode;
        if (anchor) anchor.insertBefore(ttsLocalBar, inputArea || null);
    }
    ttsLocalBar.textContent = text;
    ttsLocalBar.classList.toggle('warn', !!warn);
    ttsLocalBar.hidden = false;
}

function hideTtsLocalHint() {
    if (ttsLocalBar) ttsLocalBar.hidden = true;
}

// W-F：tts_local_state{state, detail, pid, owned, reason?}：状态迁移推送
// starting → 提示「正在启动本地引擎…」；webui_busy → 占用警示短提示；running/stopped/failed 撤掉；
// 引擎启动阶段切合成文案时，在场 pending 消息一并刷新标签
function handleTtsLocalState(p) {
    if (!p) return;
    localEngineState = typeof p.state === 'string' ? p.state : '';
    if (localEngineState === 'starting') {
        showTtsLocalHint('正在启动本地引擎…', false);
    } else if (localEngineState === 'webui_busy') {
        showTtsLocalHint(TTS_VOICE_REASON_TEXT.webui_busy, true);
    } else {
        hideTtsLocalHint();
    }
    refreshAllTtsPendingLabels();
}

// pending 标签：starting 阶段「正在启动本地引擎…」；其余「正在合成…（长语音可能要一两分钟）」；
// 阶段取自已记录的 progress 帧（不依赖全局 localEngineState 快照，避免串态）；
// 同一 pending 超 30s 追加「已等待 Ns」（5s 刷新）。只挂在角标/转语音按钮上，不新建空泡、不挡文字
function pendingLabelFor(messageId) {
    const phase = ttsPendingPhase.get(messageId);
    const base = phase === 'starting'
        ? '正在启动本地引擎…'
        : '正在合成…（长语音可能要一两分钟）';
    const since = ttsPendingSince.get(messageId);
    if (!since) return base;
    const s = Math.floor((Date.now() - since) / 1000);
    return s >= 30 ? `${base} 已等待 ${s}s` : base;
}

function refreshTtsPendingLabel(messageId) {
    const entry = messageIndex.get(messageId);
    if (!entry || !entry.el) return;
    const label = pendingLabelFor(messageId);
    const badge = entry.el.querySelector('.tts-badge');
    if (badge) {
        badge.title = label;
        badge.setAttribute('aria-label', label);
    }
    const makeBtn = entry.el.querySelector('.tts-make-voice');
    if (makeBtn) makeBtn.textContent = label;
}

function refreshAllTtsPendingLabels() {
    for (const id of ttsPendingIds) refreshTtsPendingLabel(id);
}

function ensureTtsPendingTimer() {
    if (ttsPendingTimer || ttsPendingIds.size === 0) return;
    ttsPendingTimer = setInterval(() => {
        refreshAllTtsPendingLabels();
        if (ttsPendingIds.size === 0) stopTtsPendingTimer();
    }, 5000);
}

function stopTtsPendingTimer() {
    if (ttsPendingTimer) { clearInterval(ttsPendingTimer); ttsPendingTimer = null; }
}

// 把单条消息的朗读角标 / 转语音按钮置为 pending 态；不新建气泡，只切类与文案
function markTtsPending(messageId, pending) {
    const entry = messageIndex.get(messageId);
    if (!entry || !entry.el) return;
    const badge = entry.el.querySelector('.tts-badge');
    const makeBtn = entry.el.querySelector('.tts-make-voice');
    if (pending) {
        if (!ttsPendingSince.has(messageId)) ttsPendingSince.set(messageId, Date.now());
        if (badge) badge.classList.add('pending');
        if (makeBtn) {
            makeBtn.disabled = true;
            makeBtn.classList.add('pending');
        }
        refreshTtsPendingLabel(messageId);
        ensureTtsPendingTimer();
    } else {
        ttsPendingSince.delete(messageId);
        ttsPendingPhase.delete(messageId);
        if (badge) badge.classList.remove('pending');
        if (makeBtn) {
            makeBtn.classList.remove('pending');
            attachMakeVoiceButton(entry); // 回落到正常 / 失败重试态
        }
        if (ttsPendingIds.size === 0) stopTtsPendingTimer();
    }
}

// 历史重载 / 搜索重渲：清空全部 pending 登记与计时器（messageIndex 已重建，旧 id 全部失效）
function resetTtsPending() {
    ttsPendingIds.clear();
    ttsPendingSince.clear();
    ttsPendingPhase.clear();
    for (const t of ttsWatchdogs.values()) clearTimeout(t);
    ttsWatchdogs.clear();
    stopTtsPendingTimer();
}

function clearTtsPending(messageId) {
    if (!ttsPendingIds.has(messageId)) return;
    ttsPendingIds.delete(messageId);
    clearTtsWatchdog(messageId);
    markTtsPending(messageId, false);
}

// ============================================================
// 语音消息看门狗（2026-12-13）：一键一任务 + 绝不能无声卡在「0:00」
// 真机现象：点一次「转成语音」后端起两个任务（在途 1/2、2/2）、落了两条 0:00 空气泡；
// 引擎不可达时又永远没有失败帧，气泡就静默停在那儿。这里两条都收掉。
// ============================================================
const TTS_VOICE_WATCHDOG_MS = 120000;
const ttsWatchdogs = new Map(); // message_id → setTimeout id

function clearTtsWatchdog(messageId) {
    const t = ttsWatchdogs.get(messageId);
    if (t) { clearTimeout(t); ttsWatchdogs.delete(messageId); }
}

function armTtsWatchdog(messageId) {
    clearTtsWatchdog(messageId);
    const t = setTimeout(() => {
        ttsWatchdogs.delete(messageId);
        if (!ttsPendingIds.has(messageId)) return; // 已经有回执
        ttsPendingIds.delete(messageId);
        markTtsPending(messageId, false);
        const entry = messageIndex.get(messageId);
        if (entry) {
            entry.data.voice = Object.assign({}, entry.data.voice,
                { status: 'failed', reason: 'stale', missing: false });
            if (entry.data.content_type === 'voice') {
                const bubble = entry.el.querySelector('.bubble-tts-voice');
                if (bubble) renderTtsVoiceBubble(bubble, entry.data.voice, entry.data.id);
                else attachMakeVoiceButton(entry);
            } else {
                attachMakeVoiceButton(entry);
            }
        }
        toast(TTS_VOICE_REASON_TEXT.stale, 'error');
    }, TTS_VOICE_WATCHDOG_MS);
    ttsWatchdogs.set(messageId, t);
}

// W-F/W-G：tts_voice_progress{message_id, phase}：每次合成开始推一帧；
// phase ∈ starting（引擎待拉起）| synthesizing（引擎已在跑，直接合成）；ready/failed 后前端自清
function handleTtsVoiceProgress(p) {
    if (!p || p.message_id == null) return;
    const phase = p.phase === 'starting' ? 'starting' : 'synthesizing';
    const id = p.message_id;
    const prevPhase = ttsPendingPhase.get(id);
    ttsPendingPhase.set(id, phase);
    if (prevPhase !== undefined && prevPhase !== phase) {
        // starting→synthesizing 阶段切换：合成起点重算，避免等待秒数跨段累加混淆
        ttsPendingSince.set(id, Date.now());
    }
    ttsPendingIds.add(id);
    markTtsPending(id, true);
    refreshTtsPendingLabel(id);
}

// 语音消息闸（voice_message_enabled）：开关显隐 + 复位粘住状态 + 剥离在场转语音按钮
function syncVoiceReplyUi() {
    const on = ttsStatus.voice_message_enabled === true;
    if (btnVoiceReply) {
        btnVoiceReply.hidden = !on;
        if (!on) {
            voiceReplyOn = false;
            btnVoiceReply.classList.remove('on');
            btnVoiceReply.setAttribute('aria-pressed', 'false');
        }
    }
    if (!on) {
        chatMessages.querySelectorAll('.tts-make-voice').forEach((b) => b.remove());
    }
}

// 角标内 SVG（NS 创建，同 registry.icon 范式；el() 只建 HTML 元素，不能建 svg/use）
function ttsIcon(symbol, cls) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-' + symbol);
    svg.append(use);
    return svg;
}

// 在助手气泡尾部挂角标；总闸关或找不到气泡时返回 null（不渲染）
function ensureTtsBadge(messageDiv) {
    if (!ttsStatus.enabled || !messageDiv) return null;
    let badge = messageDiv.querySelector('.tts-badge');
    if (badge) return badge;
    const bubble = lastBubbleOf(messageDiv);
    if (!bubble) return null;
    badge = document.createElement('button');
    badge.type = 'button';
    badge.className = 'tts-badge idle';
    badge.title = '朗读这一句';
    badge.setAttribute('aria-label', '朗读这一句');
    const waves = el('span', 'tts-waves', { 'aria-hidden': 'true' }, el('i'), el('i'), el('i'));
    badge.append(
        ttsIcon('speaker', 'tts-ic tts-ic-speaker'),
        waves,
        ttsIcon('speaker-off', 'tts-ic tts-ic-off'),
    );
    bubble.appendChild(badge);
    return badge;
}

function setTtsBadgeState(badge, state, title) {
    if (!badge) return;
    badge.classList.remove('idle', 'playing', 'skipped');
    badge.classList.add(state);
    const label = title || (state === 'skipped' ? '未朗读' : '朗读这一句');
    badge.title = label;
    badge.setAttribute('aria-label', label);
}

// 停掉当前播放器并把在场 playing 角标回 idle；不碰 skipped 角标
function ttsStopCurrent() {
    if (ttsPlayer) {
        ttsPlayer.onended = null;
        ttsPlayer.onpause = null;
        try { ttsPlayer.pause(); } catch { /* 已释放 */ }
        ttsPlayer.src = '';
        ttsPlayer = null;
    }
    chatMessages.querySelectorAll('.tts-badge.playing').forEach((b) => setTtsBadgeState(b, 'idle'));
}

function ttsPlayUrl(url, badge) {
    ttsStopCurrent();
    const resolved = resolveAudioUrl(url);
    if (!resolved) return;
    ttsPlayer = new Audio(resolved); // 统一过 resolveAudioUrl：绝对地址直通，相对路径拼 BACKEND_BASE
    ttsPlayer.volume = typeof ttsStatus.volume === 'number' ? ttsStatus.volume : 0.8;
    const settle = () => { if (badge) setTtsBadgeState(badge, 'idle'); ttsPlayer = null; };
    ttsPlayer.onended = settle;
    ttsPlayer.onpause = settle;
    // P4：断网/取不到音频不许静默失败——角标落 skipped 态 + toast 提示，文字气泡原样保留
    ttsPlayer.onerror = () => {
        settle();
        if (badge) setTtsBadgeState(badge, 'skipped', TTS_REASON_TEXT.playback);
        toast(TTS_REASON_TEXT.playback, 'error');
    };
    if (badge) setTtsBadgeState(badge, 'playing', '正在朗读');
    ttsPlayer.play().catch(() => settle());
}

function handleTtsAudio(p) {
    if (!p || p.preview) return; // 试音由设置面板自管播放器
    if (!p.url) return;
    const id = p.message_id ?? null;
    if (id != null) ttsUrlByMessage.set(id, p.url);
    const entry = id != null ? messageIndex.get(id) : null;
    const badge = entry ? ensureTtsBadge(entry.el) : null;
    // T-E：auto_play=false 不自动播，角标回 idle、仅缓存 url，用户点角标才重听
    if (ttsStatus.enabled === false || ttsStatus.auto_play === false) {
        if (badge) setTtsBadgeState(badge, 'idle');
        return;
    }
    ttsPlayUrl(p.url, badge);
}

function handleTtsSkip(p) {
    if (!p || p.preview) return;
    const reason = p.reason || 'error';
    // disabled/empty：契约 §3.3 不显示角标
    if (reason === 'disabled' || reason === 'empty') return;
    const id = p.message_id ?? null;
    const entry = id != null ? messageIndex.get(id) : null;
    if (!entry) return;
    const badge = ensureTtsBadge(entry.el);
    if (!badge) return;
    setTtsBadgeState(badge, 'skipped', TTS_REASON_TEXT[reason] || TTS_REASON_TEXT.error);
}

// 重听：用已缓存的 url 重播；没有缓存就什么也不做（不发新请求）
function replayTts(messageId) {
    const url = ttsUrlByMessage.get(messageId);
    if (!url) return;
    const entry = messageIndex.get(messageId);
    const badge = entry ? entry.el.querySelector('.tts-badge') : null;
    ttsPlayUrl(url, badge);
}

// 角标点击委托（同表情图片点击委托范式；created 时不再逐个绑监听）
chatMessages.addEventListener('click', (e) => {
    const badge = e.target.closest?.('.tts-badge');
    if (!badge) return;
    const msgEl = badge.closest('.message');
    const id = msgEl ? Number(msgEl.dataset.id) : NaN;
    if (!Number.isNaN(id)) replayTts(id);
});

// ============================================================
// T-E：她侧语音消息（微信式语音气泡）
// 与朗读角标是两套独立心智：语音气泡绝不自动播；文字气泡收到 tts_voice_ready
// 后就地翻成语音气泡（不追加、不 reload、不拽滚动）；失败保持文字气泡，尾部内联重试。
// 分流硬规则：content_type='voice' 必须按 role 区分——user 走录音气泡（V-C），
// assistant 才走本节 TTS 语音气泡。
// ============================================================
let voiceReplyOn = false;                 // 输入区「语音回复」粘住开关
let ttsVoicePlayer = null;                // 语音气泡全局唯一播放器（不叠音）
const btnVoiceReply = document.getElementById('btn-voice-reply');

if (btnVoiceReply) {
    btnVoiceReply.addEventListener('click', () => {
        voiceReplyOn = !voiceReplyOn;
        btnVoiceReply.classList.toggle('on', voiceReplyOn);
        btnVoiceReply.setAttribute('aria-pressed', String(voiceReplyOn));
    });
}

function formatVoiceDuration(ms) {
    const s = Math.max(0, Math.round(Number(ms || 0) / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// 语音转写用的干净文本（2026-12-12 批D）：语音行 content 必须是纯文本，不能带
// [[stk:/images/stickers/x.png]] 或 [表情:名字]。新 payload 的 text 已由后端清洗，
// 这个函数用于老 payload / 历史行 / 兜底路径，口径与后端 plain_text_for_tts 对齐（保留标点）。
function voiceTranscriptText(text) {
    return String(text || '')
        .replace(/\[\[stk:[^\]]*\]\]/g, '')
        .replace(/\[表情[:：][^\[\]]*\]/g, '')
        .replace(/\s+/g, ' ')
        .trim();
}

// 历史 assistant 语音消息上屏（load_messages / search_messages 回包）
function buildTtsVoiceEl(m) {
    const div = document.createElement('div');
    div.className = 'message assistant';
    const avatar = document.createElement('div');
    avatar.className = `avatar ${currentPersona}`;
    renderCharAvatar(avatar);
    const body = document.createElement('div');
    body.className = 'msg-body';
    const bubble = document.createElement('div');
    bubble.className = 'bubble bubble-tts-voice';
    // 历史行：audio_url 已是后端绝对地址，abs_url 兜底，相对 /audio/... 最后拼 BACKEND_BASE
    const url = resolveAudioUrl(m.audio_url || m.abs_url || m.url || '');
    const voice = {
        status: url ? 'ready' : 'failed', // audio_url 为 null（极端缺音频）→ 失败/缺失态，不挂空播放器
        missing: !url,
        url,
        audioId: m.audio_id ?? null,
        durationMs: m.duration_ms || 0,
        engine: m.engine || '',
        cached: !!m.cached,
        transcript: voiceTranscriptText(m.content), // 转写永远用干净文本（批D）
        expanded: false,
        playing: false,
    };
    renderTtsVoiceBubble(bubble, voice, m.id);
    body.appendChild(bubble);
    const time = formatMsgTime(m.timestamp);
    if (time) {
        const timeEl = document.createElement('span');
        timeEl.className = 'msg-time';
        timeEl.textContent = time;
        body.appendChild(timeEl);
    }
    div.appendChild(avatar);
    div.appendChild(body);
    div.dataset.id = m.id;
    chatMessages.appendChild(div);
    refreshGroupTimes();
    m.voice = voice; // 随历史消息对象留存，history 注册覆盖 data 时不丢语音状态
    messageIndex.set(m.id, { el: div, data: {
        id: m.id, role: 'assistant', content: m.content, content_type: 'voice', voice,
        voice_of_message_id: m.voice_of_message_id ?? null,
    } });
    return div;
}

// 按 voice 状态重绘气泡内部（ready 语音条 / failed 内联重试；转写默认收起）
function renderTtsVoiceBubble(bubble, voice, messageId) {
    bubble.innerHTML = '';
    bubble.dataset.status = voice.status || 'ready';

    if (voice.status === 'failed' || voice.status === 'loading') {
        const btn = el('button', 'tts-voice-failed', { type: 'button' });
        if (voice.status === 'loading') {
            btn.disabled = true;
            btn.append(icon('retry'), el('span', null, { text: '生成中…' }));
        } else {
            btn.append(icon('retry'), el('span', null, {
                text: voice.missing ? '语音缺失 · 重新生成' : '语音生成失败 · 重试' }));
        }
        bubble.appendChild(btn);
        return;
    }

    const row = el('div', 'tts-voice-row');
    const play = el('button', 'tts-voice-play', { type: 'button', 'aria-label': voice.playing ? '暂停' : '播放' });
    play.append(icon(voice.playing ? 'pause' : 'play'));
    const bars = el('span', 'tts-voice-bars', { 'aria-hidden': 'true' }, el('i'), el('i'), el('i'), el('i'));
    const time = el('span', 'tts-voice-time', { text: formatVoiceDuration(voice.durationMs) });
    const fold = el('button', 'tts-voice-fold', { type: 'button', 'aria-expanded': 'false' });
    fold.append(el('span', 'tts-voice-fold-label', { text: '转写' }), icon('chevron-down'));
    fold.addEventListener('click', () => {
        voice.expanded = !voice.expanded;
        const body = bubble.querySelector('.tts-voice-transcript');
        if (body) body.hidden = !voice.expanded;
        fold.setAttribute('aria-expanded', String(voice.expanded));
        fold.classList.toggle('open', voice.expanded);
    });
    row.append(play, bars, time, fold);
    bubble.appendChild(row);

    const transcript = el('div', 'tts-voice-transcript');
    transcript.hidden = true;
    transcript.textContent = voice.transcript || '';
    bubble.appendChild(transcript);

    syncVoicePlayUi(bubble, voice);
}

function syncVoicePlayUi(bubble, voice) {
    if (!bubble) return;
    bubble.classList.toggle('playing', !!voice.playing);
    const btn = bubble.querySelector('.tts-voice-play');
    if (!btn) return;
    btn.innerHTML = '';
    btn.append(icon(voice.playing ? 'pause' : 'play'));
    btn.setAttribute('aria-label', voice.playing ? '暂停' : '播放');
}

function stopTtsVoicePlayer() {
    if (ttsVoicePlayer) {
        ttsVoicePlayer.onended = null;
        ttsVoicePlayer.onerror = null;
        try { ttsVoicePlayer.pause(); } catch { /* 已释放 */ }
        ttsVoicePlayer.src = '';
        ttsVoicePlayer = null;
    }
    for (const entry of messageIndex.values()) {
        if (entry.data && entry.data.voice && entry.data.voice.playing) {
            entry.data.voice.playing = false;
            const b = entry.el && entry.el.querySelector('.bubble-tts-voice');
            if (b) syncVoicePlayUi(b, entry.data.voice);
        }
    }
}

function playTtsVoice(entry, bubble, voice) {
    stopTtsVoicePlayer();
    const resolved = resolveAudioUrl(voice.url);
    if (!resolved) return;
    const audio = new Audio(resolved); // 统一过 resolveAudioUrl：相对路径拼 BACKEND_BASE，绝不裸传
    audio.volume = Number(ttsStatus.volume) || 0.8;
    ttsVoicePlayer = audio;
    voice.playing = true;
    syncVoicePlayUi(bubble, voice);
    const settle = () => {
        voice.playing = false;
        ttsVoicePlayer = null;
        syncVoicePlayUi(bubble, voice);
    };
    audio.onended = settle;
    // P4：断网/音频取不到 → 回退转写文字 + toast 提示，不静默停在播放态
    audio.onerror = () => {
        settle();
        const tr = bubble?.querySelector('.tts-voice-transcript');
        if (tr) tr.hidden = false;
        toast(TTS_VOICE_REASON_TEXT.playback, 'error');
    };
    audio.play().catch(settle);
}

function toggleVoicePlay(entry, bubble, voice) {
    if (!voice || voice.status !== 'ready' || !voice.url) return;
    if (voice.playing) { stopTtsVoicePlayer(); return; }
    playTtsVoice(entry, bubble, voice);
}

// 文字气泡尾部的「转成语音」按钮（三态：idle 转成语音 / loading 生成中… / failed 重试）
// 显隐只看语音消息闸 voice_message_enabled；朗读总闸 enabled 不影响本按钮
function attachMakeVoiceButton(entry) {
    if (!entry || !entry.el) return;
    const old = entry.el.querySelector('.tts-make-voice');
    if (old) old.remove();
    if (ttsStatus.voice_message_enabled !== true) return; // 闸关：历史/在场气泡都不挂
    const voice = entry.data && entry.data.voice;
    if (entry.data.content_type === 'voice' && voice && voice.status === 'ready') return; // 已成语音气泡
    // 批D：文字气泡的语音已作为独立消息追加在后面 → 源气泡不再挂「转成语音」
    if (voice && voice.status === 'appended') return;
    const bubble = lastBubbleOf(entry.el);
    if (!bubble) return;
    const btn = el('button', 'tts-make-voice', { type: 'button' });
    if (voice && voice.status === 'loading') {
        btn.disabled = true;
        btn.append(el('span', null, { text: '生成中…' }));
    } else if (voice && voice.status === 'failed') {
        const failText = voice.missing
            ? '语音缺失 · 重新生成'
            : `${TTS_VOICE_REASON_TEXT[voice.reason] || TTS_VOICE_REASON_TEXT.error} · 重试`;
        btn.append(icon('retry'), el('span', null, { text: failText }));
    } else {
        btn.append(icon('speaker'), el('span', null, { text: '转成语音' }));
    }
    btn.addEventListener('click', () => requestMakeVoice(entry.data.id, btn));
    bubble.appendChild(btn);
}

function requestMakeVoice(messageId, btn) {
    if (messageId == null) { toast('消息未落库，暂不能转语音'); return; }
    // 一键一任务（2026-12-13）：同一条消息在途时再点不重发，否则后端会起第二个合成任务
    if (ttsPendingIds.has(messageId)) { toast('这条正在生成语音，等它出来再点'); return; }
    // 前置预判：engine_effective==='none' 表示没配置任何引擎 / 偏好为 off / 两闸都关（不读朗读闸 enabled）；
    // 直接提示，不发空跑请求。默认配置下后端推导为 local，不会误判
    if (ttsStatus.engine_effective === 'none') {
        toast('本地引擎未启动，语音消息会失败', 'error');
        return;
    }
    const entry = messageIndex.get(messageId);
    if (entry) {
        entry.data.voice = Object.assign({}, entry.data.voice, { status: 'loading' });
        // 语音气泡内重试：立刻把气泡切到「生成中…」，别让用户以为点了没反应
        if (entry.data.content_type === 'voice') {
            const bubble = entry.el.querySelector('.bubble-tts-voice');
            if (bubble) renderTtsVoiceBubble(bubble, entry.data.voice, entry.data.id);
        }
    }
    ttsPendingIds.add(messageId);
    markTtsPending(messageId, true); // 点「转语音」立即进入 pending：合成文案/启动中文案按引擎状态切换
    armTtsWatchdog(messageId);
    sendWS('tts_make_voice', { message_id: messageId });
}

// 就地把文字气泡翻成语音气泡：保留头像/时间/滚动位置；撤掉该条朗读角标（语音气泡优先）
function convertTextBubbleToVoice(entry, voice) {
    const body = entry.el.querySelector('.msg-body');
    if (!body) return;
    const prevScroll = chatContainer.scrollTop; // 替换期间锁滚动，不拽用户回底部
    entry.el.querySelectorAll('.tts-badge').forEach((b) => b.remove());
    body.querySelectorAll('.bubble').forEach((b) => b.remove());
    const bubble = document.createElement('div');
    bubble.className = 'bubble bubble-tts-voice';
    const timeEl = body.querySelector('.msg-time');
    body.insertBefore(bubble, timeEl);
    renderTtsVoiceBubble(bubble, voice, entry.data.id);
    chatContainer.scrollTop = prevScroll;
}

// 批D（2026-12-12 用户定案）：她说话时**保留原文字/表情气泡不动**，语音作为一条独立消息
// 追加在后面。此前是把文字气泡整个替换成语音气泡——文字和表情包凭空消失、转写还带
// [[stk:...]] 占位符（用户实测截图报障）。
// payload：message_id（=源 id，兼容旧前端）/ source_message_id / voice_message_id / text（干净转写）
function handleTtsVoiceReady(p) {
    if (!p || p.message_id == null) return;
    const sourceId = p.source_message_id ?? p.message_id;
    const voiceId = p.voice_message_id ?? null;
    clearTtsPending(sourceId);
    // abs_url（绝对）优先，audio_url 次之，相对 url 最后过 resolveAudioUrl 拼基址；
    // 直接用相对路径在 Electron 里会被解析成 file:///audio/...，fetch 失败
    const url = resolveAudioUrl(p.abs_url || p.audio_url || p.url || '');

    // ---- 追加式（新后端）：语音是独立一条消息 ----
    if (voiceId != null && voiceId !== sourceId) {
        const source = messageIndex.get(sourceId);
        if (source) {
            // 源文字气泡保持原内容/原类型，只清掉 pending 与「转成语音」按钮
            source.data.voice = { status: url ? 'appended' : 'failed', reason: null, voiceId };
            const btn = source.el.querySelector('.tts-make-voice');
            if (btn) btn.remove();
        }
        const existing = messageIndex.get(voiceId);
        if (!url) {
            if (existing) {
                existing.data.voice = Object.assign({}, existing.data.voice,
                    { status: 'failed', missing: true, reason: 'missing' });
                const bubble = existing.el.querySelector('.bubble-tts-voice');
                if (bubble) renderTtsVoiceBubble(bubble, existing.data.voice, voiceId);
            }
            return;
        }
        const voice = {
            status: 'ready',
            missing: false,
            url,
            audioId: p.audio_id ?? null,
            durationMs: p.duration_ms || 0,
            engine: p.engine || '',
            cached: !!p.cached,
            transcript: voiceTranscriptText(p.text || ''),
            expanded: false,
            playing: false,
        };
        if (existing) {
            // 重试/重复推送：更新那条语音气泡本身，绝不追加第二条
            existing.data.voice = voice;
            existing.data.content = voice.transcript;
            const bubble = existing.el.querySelector('.bubble-tts-voice');
            if (bubble) renderTtsVoiceBubble(bubble, voice, voiceId);
            return;
        }
        const wasBottom = stickToBottom;
        buildTtsVoiceEl({
            id: voiceId,
            role: 'assistant',
            content: voice.transcript,
            content_type: 'voice',
            voice_of_message_id: sourceId,
            audio_url: url,
            audio_id: p.audio_id ?? null,
            duration_ms: p.duration_ms || 0,
            engine: p.engine || '',
            cached: !!p.cached,
            timestamp: p.timestamp || null,
        });
        if (wasBottom) scrollToBottom(); // 只有用户本来就在底部才跟随，上翻看历史不拽人
        return;
    }

    // ---- 就地翻转型（旧后端 / 旧 payload，无 voice_message_id）：兼容路径 ----
    const entry = messageIndex.get(sourceId) || messageIndex.get(p.message_id);
    if (!entry) return; // 本地无气泡：等历史重载，不补建
    if (!url) {
        // 回执缺音频地址：走缺失重试态，不构造 new Audio(undefined)
        entry.data.voice = Object.assign({}, entry.data.voice, { status: 'failed', missing: true, reason: 'missing' });
        attachMakeVoiceButton(entry);
        return;
    }
    const voice = {
        status: 'ready',
        missing: false,
        url,
        audioId: p.audio_id ?? null,
        durationMs: p.duration_ms || 0,
        engine: p.engine || '',
        cached: !!p.cached,
        // 转写只给干净文本：payload.text 优先，其次本地清洗（旧 payload 没有 text）
        transcript: voiceTranscriptText(p.text || entry.data.content || ''),
        expanded: false, // 被替换时转写默认收起
        playing: false,
    };
    entry.data.content_type = 'voice';
    entry.data.voice = voice;
    convertTextBubbleToVoice(entry, voice);
}

function handleTtsVoiceFailed(p) {
    if (!p || p.message_id == null) return;
    const sourceId = p.source_message_id ?? p.message_id;
    clearTtsPending(p.message_id);
    clearTtsPending(sourceId);
    const entry = messageIndex.get(p.message_id) || messageIndex.get(sourceId);
    if (!entry) return;
    const reason = p.reason || 'error';
    const label = TTS_VOICE_REASON_TEXT[reason] || TTS_VOICE_REASON_TEXT.error;
    entry.data.voice = Object.assign({}, entry.data.voice, { status: 'failed', reason, missing: false });
    if (entry.data.content_type === 'voice') {
        // 失败对象本身就是语音气泡（在语音气泡上重试/补生成）→ 气泡内显示失败+重试，不新增
        const bubble = entry.el.querySelector('.bubble-tts-voice');
        if (bubble) renderTtsVoiceBubble(bubble, entry.data.voice, entry.data.id);
        else attachMakeVoiceButton(entry);
    } else {
        // 文字气泡保持原样不动；只在尾部挂内联失败提示 + 重试（复用转语音按钮逻辑，不造第二套）
        attachMakeVoiceButton(entry);
    }
    // 明确提示：不能无声无息；disabled 只 toast，其余气泡内文案与 toast 同句
    toast(label, reason === 'disabled' ? undefined : 'error');
}

// 语音气泡点击委托（播放/暂停、转写折叠、转语音/失败重试）
chatMessages.addEventListener('click', (e) => {
    const msgEl = e.target.closest('.message');
    if (!msgEl || !msgEl.dataset.id) return;
    const id = Number(msgEl.dataset.id);
    const entry = messageIndex.get(id);
    if (!entry) return;
    if (e.target.closest?.('.tts-voice-play')) {
        const bubble = msgEl.querySelector('.bubble-tts-voice');
        toggleVoicePlay(entry, bubble, entry.data.voice);
    } else if (e.target.closest?.('.tts-make-voice, .tts-voice-failed')) {
        requestMakeVoice(id, e.target.closest('.tts-make-voice, .tts-voice-failed'));
    }
});

// ---- 语音状态（入口显隐 / 秒数额度）----
function handleVoiceStatus(p) {
    if (!p) return;
    voiceStatus = Object.assign({}, voiceStatus, p);
    if (!btnVoice) return;
    btnVoice.hidden = !voiceStatus.enabled;
    // remaining_seconds=-1 表示不限；daily_max_seconds=0 也不限。额度用完才置灰
    const quotaExhausted = voiceStatus.daily_max_seconds > 0 && voiceStatus.remaining_seconds === 0;
    btnVoice.disabled = quotaExhausted;
    btnVoice.title = quotaExhausted ? '今天的语音额度用完了' : '语音输入（点击开始 / 再点发送，或按住说话）';
}

// ---- 录音：采集 / 封装 / 发送 ----
async function startRecording() {
    if (rec || recStarting) return;
    if (!voiceStatus.enabled) { toast('语音输入未开启'); return; }
    if (btnSend.disabled) { toast('等她说完再录语音哦'); return; }
    recStarting = true;
    let stream;
    try {
        stream = await navigator.mediaDevices.getUserMedia({
            audio: {
                channelCount: 1, sampleRate: 16000,
                echoCancellation: true, noiseSuppression: true, autoGainControl: true,
            },
        });
    } catch (err) {
        recStarting = false;
        toast('麦克风不可用，请检查系统权限');
        return;
    }
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) {
        recStarting = false;
        toast('当前环境不支持录音');
        stream.getTracks().forEach((t) => t.stop());
        return;
    }
    const ctx = new Ctx({ sampleRate: 16000 });
    const source = ctx.createMediaStreamSource(stream);
    const chunks = [];
    let node = null;

    // 优先 AudioWorklet；模块不可用或加载失败时退化 ScriptProcessorNode
    const useWorklet = !!(ctx.audioWorklet && typeof AudioWorkletNode !== 'undefined');
    if (useWorklet) {
        try {
            const workletSrc = 'class P extends AudioWorkletProcessor {'
                + ' process(inputs) { const ch = inputs[0]; if (ch && ch[0]) this.port.postMessage(ch[0].slice()); return true; } }'
                + ' registerProcessor("pcm-capture", P);';
            const blob = new Blob([workletSrc], { type: 'application/javascript' });
            await ctx.audioWorklet.addModule(URL.createObjectURL(blob));
            node = new AudioWorkletNode(ctx, 'pcm-capture');
            node.port.onmessage = (e) => { if (e.data && e.data.length) chunks.push(e.data); };
        } catch (err) { node = null; }
    }
    if (!node) {
        node = ctx.createScriptProcessor(4096, 1, 1);
        node.onaudioprocess = (e) => {
            chunks.push(e.inputBuffer.getChannelData(0).slice());
            // 静音回写输出缓冲：避免麦克风原声经处理器直通扬声器造成自监听回声
            const out = e.outputBuffer;
            for (let c = 0; c < out.numberOfChannels; c++) out.getChannelData(c).fill(0);
        };
    }
    source.connect(node);
    node.connect(ctx.destination);

    const maxSec = Math.max(1, voiceStatus.max_input_s || 60);
    const sampleRate = ctx.sampleRate || 16000; // 请求 16000；头/时长按上下文实际采样率封
    rec = { ctx, source, node, stream, chunks, startTs: Date.now(), maxSec, sampleRate, timer: null, autoTimer: null };
    recStarting = false;
    closeAttachMenu();
    showRecordBar(maxSec);
    rec.timer = setInterval(updateRecordBar, 200);
    rec.autoTimer = setTimeout(() => {
        toast(`一条最多 ${maxSec} 秒`);
        stopRecordingAndSend();
    }, maxSec * 1000);
}

function stopRecordingAndSend() {
    if (!rec) return;
    const r = rec;
    rec = null;
    recStarting = false;
    clearInterval(r.timer);
    clearTimeout(r.autoTimer);
    try { r.source.disconnect(); r.node.disconnect(); } catch { /* 忽略已断开 */ }
    r.stream.getTracks().forEach((t) => t.stop());
    r.ctx.close().catch(() => {});
    hideRecordBar();

    const pcm16 = floatChunksToPcm16(r.chunks);
    if (!pcm16.length) { toast('没有录到声音，再试一次吧'); return; }
    const durationMs = Math.round((pcm16.length / 2) / r.sampleRate * 1000);
    if (durationMs < 800) { toast('说话太短了，再录一次吧'); return; }
    const wavBuffer = encodeWavPcm16(pcm16, r.sampleRate);
    const dataUrl = 'data:audio/wav;base64,' + arrayBufferToBase64(wavBuffer);
    sendVoiceAudio(dataUrl, durationMs);
}

function cancelRecording() {
    if (!rec) return;
    const r = rec;
    rec = null;
    recStarting = false;
    clearInterval(r.timer);
    clearTimeout(r.autoTimer);
    try { r.source.disconnect(); r.node.disconnect(); } catch { /* 忽略已断开 */ }
    r.stream.getTracks().forEach((t) => t.stop());
    r.ctx.close().catch(() => {});
    hideRecordBar();
}

// Float32 PCM 混单声道后量化为 16bit 小端（Int16Array 即小端序，落 WAV 时按 LE 写）
function floatChunksToPcm16(chunks) {
    const total = chunks.reduce((n, c) => n + c.length, 0);
    const out = new Int16Array(total);
    let o = 0;
    for (const c of chunks) {
        for (let i = 0; i < c.length; i++) {
            const s = Math.max(-1, Math.min(1, c[i]));
            out[o++] = s < 0 ? s * 0x8000 : s * 0x7FFF;
        }
    }
    return out;
}

// 手写 44 字节标准 RIFF/WAVE 头：16kHz / 16bit / 单声道 PCM（契约 §3.3）
function encodeWavPcm16(pcm16, sampleRate) {
    const dataBytes = pcm16.length * 2;
    const buf = new ArrayBuffer(44 + dataBytes);
    const v = new DataView(buf);
    const writeStr = (off, s) => {
        for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i));
    };
    writeStr(0, 'RIFF');
    v.setUint32(4, 36 + dataBytes, true);          // RIFF 长度 = 36 + data 字节数
    writeStr(8, 'WAVE');
    writeStr(12, 'fmt ');
    v.setUint32(16, 16, true);                     // PCM fmt 块长 16
    v.setUint16(20, 1, true);                       // AudioFormat = 1 (PCM)
    v.setUint16(22, 1, true);                       // NumChannels = 1（单声道）
    v.setUint32(24, sampleRate, true);              // SampleRate = 16000
    v.setUint32(28, sampleRate * 1 * 2, true);     // ByteRate = 采样率×声道×位深/8
    v.setUint16(32, 1 * 2, true);                   // BlockAlign = 声道×位深/8 = 2
    v.setUint16(34, 16, true);                     // BitsPerSample = 16
    writeStr(36, 'data');
    v.setUint32(40, dataBytes, true);               // data 块长度
    for (let i = 0; i < pcm16.length; i++) v.setInt16(44 + i * 2, pcm16[i], true);
    return buf;
}

// 大数组分块转 base64（避免一次 fromCharCode 撑爆调用栈）
function arrayBufferToBase64(buf) {
    const bytes = new Uint8Array(buf);
    let bin = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
}

// ---- 录音状态条（可见红点 + 计时，绝不静默录音）----
function showRecordBar(maxSec) {
    recordBar.classList.remove('hidden');
    recordHint.textContent = '点击麦克风结束并发送';
    updateRecordBar();
}
function hideRecordBar() { recordBar.classList.add('hidden'); }
function updateRecordBar() {
    if (!rec) return;
    const sec = Math.floor((Date.now() - rec.startTs) / 1000);
    recordTime.textContent = `${fmtClock(sec)} / ${fmtClock(rec.maxSec)}`;
}
function fmtClock(totalSec) {
    const m = Math.floor(totalSec / 60);
    const s = totalSec % 60;
    return `${m}:${String(s).padStart(2, '0')}`;
}

// 发送前统一上锁：锁输入 + 思考点 + 看门狗 + 停止键 + 输入中条。
// 仅新链路（语音 / 音频库拉取再发送）使用；sendUserText / resendMessage 既有行为不动。
function armSendingState() {
    btnSend.disabled = true;
    thinking = true;
    updateStatusDot();
    armStreamWatchdog();
    showStopBtn();
    typingBar.hidden = false;
}

// ---- 语音发送：复用既有发送状态机（锁输入 / 思考点 / 看门狗 / 停止键），气泡为语音形态 ----
function sendVoiceAudio(dataUrl, durationMs) {
    if (btnSend.disabled) { toast('等她说完再发语音哦'); return false; }
    const welcome = chatMessages.querySelector('.welcome');
    if (welcome) welcome.remove();
    const data = {
        role: 'user', content_type: 'voice', status: 'recognizing',
        transcript: '', audio_url: '', duration_ms: durationMs, audio_id: null,
    };
    const el = buildVoiceMessageEl('user', data);
    pendingVoiceBubble = el;
    pendingVoiceData = data;
    lastSent = { el, text: VOICE_RECOGNIZING_PLACEHOLDER, role: 'user' };
    armSendingState();
    sendWS('voice_input', { data_url: dataUrl, duration_ms: durationMs });
    if (stickToBottom) scrollToBottom();
    return true;
}

// ---- 语音气泡：三态（识别中 / 成功带播放器与转写 / 失败可重试）----
function buildVoiceMessageEl(role, data) {
    const div = document.createElement('div');
    div.className = `message ${role}`;
    const avatar = document.createElement('div');
    avatar.className = `avatar ${role === 'user' ? 'user' : currentPersona}`;
    if (role === 'user') avatar.textContent = '我';
    else renderCharAvatar(avatar);
    const body = document.createElement('div');
    body.className = 'msg-body';
    const bubble = document.createElement('div');
    bubble.className = 'bubble bubble-voice';
    renderVoiceBubble(bubble, data);
    body.appendChild(bubble);
    const time = data.timeText || nowMsgTime();
    if (time) {
        const timeEl = document.createElement('span');
        timeEl.className = 'msg-time';
        timeEl.textContent = time;
        body.appendChild(timeEl);
    }
    div.appendChild(avatar);
    div.appendChild(body);
    chatMessages.appendChild(div);
    refreshGroupTimes();
    return div;
}

// 按 data 重绘气泡内部（状态切换 / 回执落地统一走这里，避免半成品残留）
function renderVoiceBubble(bubble, d) {
    bubble.innerHTML = '';
    bubble.dataset.status = d.status || 'recognizing';
    const messageId = d.id ?? d.message_id ?? null;
    const audioUrl = d.audioUrl || d.audio_url || '';

    if (audioUrl) {
        const audio = document.createElement('audio');
        audio.className = 'voice-player';
        audio.controls = true;
        audio.preload = 'metadata';
        audio.src = resolveAudioUrl(audioUrl);
        bubble.appendChild(audio);
    }

    if (d.status === 'recognizing') {
        bubble.appendChild(el('div', 'voice-status voice-recognizing', null,
            el('span', null, { text: '正在识别…' })));
        return;
    }
    if (d.status === 'failed') {
        const btn = el('button', 'voice-status voice-failed', { type: 'button' });
        btn.append(icon('retry'), el('span', null, { text: '识别失败 · 点击重试' }));
        if (messageId == null) {
            btn.disabled = true;
        } else {
            btn.addEventListener('click', () => {
                sendWS('retry_audio', { message_id: messageId });
                d.status = 'recognizing'; // 回执到达前先回识别中态
                renderVoiceBubble(bubble, d);
            });
        }
        bubble.appendChild(btn);
        return;
    }
    // done：转写文本（可折叠，默认展开）
    if (d.transcript) {
        const fold = el('div', 'voice-fold-wrap');
        const head = el('button', 'voice-fold', { type: 'button', 'aria-expanded': 'true' });
        head.append(el('span', 'voice-fold-label', { text: '转写' }), icon('chevron-down'));
        const body = el('div', 'voice-transcript', null, escapeHtml(d.transcript));
        head.addEventListener('click', () => {
            const open = body.hidden;
            body.hidden = !open;
            head.setAttribute('aria-expanded', String(open));
            head.classList.toggle('open', open);
        });
        fold.append(head, body);
        bubble.appendChild(fold);
    }
}

// 历史消息里的语音消息（load_messages / search_messages 回包）
function buildVoiceElFromMessage(m) {
    const isRecognizing = m.content === VOICE_RECOGNIZING_PLACEHOLDER;
    const isFailed = m.content === VOICE_FAILED_PLACEHOLDER;
    const status = isFailed ? 'failed' : isRecognizing ? 'recognizing' : 'done';
    const data = {
        id: m.id, role: m.role, content: m.content,
        content_type: 'voice',
        audio_id: m.audio_id ?? null,
        audio_url: m.audio_url || '',
        transcript: status === 'done' ? m.content : '',
        duration_ms: m.duration_ms || 0,
        status,
        timeText: formatMsgTime(m.timestamp),
    };
    const div = buildVoiceMessageEl(m.role, data);
    applyBadge(div, m);
    if (m.role === 'assistant' && m.thought && !isGameMessage(m)) {
        attachThoughtFold(lastBubbleOf(div), m.thought);
    }
    div.dataset.id = m.id;
    messageIndex.set(m.id, { el: div, data });
    return div;
}

// ---- 语音回执分发 ----
function handleVoiceAccepted(p) {
    if (!p) return;
    const el = pendingVoiceBubble;
    if (el && !el.dataset.id) {
        registerSentBubble(el, p.message_id, VOICE_RECOGNIZING_PLACEHOLDER);
        const entry = messageIndex.get(p.message_id);
        if (entry) {
            entry.data.content_type = 'voice';
            entry.data.audio_id = p.audio_id ?? null;
            entry.data.duration_ms = p.duration_ms ?? entry.data.duration_ms;
            entry.data.status = 'recognizing';
            entry.data.message_id = p.message_id;
        }
    }
    pendingVoiceBubble = null;
    pendingVoiceData = null;
    lastSent = null;
    typingBar.hidden = false;
}

function handleVoiceDone(p) {
    if (!p) return;
    let entry = messageIndex.get(p.message_id);
    if (!entry && pendingVoiceBubble) {
        entry = { el: pendingVoiceBubble, data: pendingVoiceData || {} };
    }
    if (!entry) {
        // 裁定1：send_audio 拉取再发送——后端插入新 messages 行并回这条 voice_done（即新消息），
        // 前端据此新建用户语音气泡并登记索引（右键收库/重发/搜索跳转自动可用）；不再动输入框锁，
        // 她随后的 chat_chunk/chat_done 自行收尾。
        if (p.message_id == null) return;
        const welcome = chatMessages.querySelector('.welcome');
        if (welcome) welcome.remove();
        const data = {
            id: p.message_id, role: 'user', content_type: 'voice', status: 'done',
            transcript: p.text || '', audio_url: p.audio_url || '',
            duration_ms: p.duration_ms || 0, audio_id: null,
        };
        const el = buildVoiceMessageEl('user', data);
        registerSentBubble(el, p.message_id, p.text || '');
        entry = messageIndex.get(p.message_id) || { el, data };
        entry.data.content_type = 'voice';
        entry.data.audio_url = data.audio_url;
        entry.data.duration_ms = data.duration_ms;
        entry.data.transcript = data.transcript;
        entry.data.status = 'done';
        if (stickToBottom) scrollToBottom();
        pendingVoiceBubble = null;
        pendingVoiceData = null;
        return;
    }
    Object.assign(entry.data, {
        content_type: 'voice',
        transcript: p.text || '',
        audio_url: p.audio_url || entry.data.audio_url || '',
        duration_ms: p.duration_ms ?? entry.data.duration_ms,
        status: 'done',
    });
    if (p.message_id != null) {
        entry.el.dataset.id = p.message_id;
        entry.data.id = p.message_id;
        entry.data.message_id = p.message_id;
        messageIndex.set(p.message_id, entry);
    }
    const bubble = entry.el.querySelector('.bubble-voice');
    if (bubble) renderVoiceBubble(bubble, entry.data);
    pendingVoiceBubble = null;
    pendingVoiceData = null;
}

function handleVoiceFailed(p) {
    if (!p) return;
    let entry = messageIndex.get(p.message_id);
    if (!entry && pendingVoiceBubble) {
        entry = { el: pendingVoiceBubble, data: pendingVoiceData || {} };
    }
    if (!entry) return;
    Object.assign(entry.data, {
        content_type: 'voice',
        status: 'failed',
        reason: p.reason || 'unknown',
    });
    if (p.audio_id != null) entry.data.audio_id = p.audio_id;
    if (p.message_id != null) {
        entry.el.dataset.id = p.message_id;
        entry.data.id = p.message_id;
        messageIndex.set(p.message_id, entry);
    }
    const bubble = entry.el.querySelector('.bubble-voice');
    if (bubble) renderVoiceBubble(bubble, entry.data);
    pendingVoiceBubble = null;
    pendingVoiceData = null;
}

// ---- 音频库面板（与表情面板同级）----
const btnAudioLib = document.getElementById('btn-audio-lib');

function loadAudioLibrary() { sendWS('list_audio', {}); }

function handleAudioList(p) {
    audioItems = Array.isArray(p?.items) ? p.items : [];
    renderAudioList();
}

// P4：后端 abs_url 默认拼 127.0.0.1，手机/跨机直连时该回环 origin 对端打不开；
// 绝对地址若是回环主机，改写为前端配置的后端基址 origin；其余 http(s) 原样直通。
function _rewriteLoopbackOrigin(url) {
    const m = /^(https?:\/\/)([^/]+)(\/.*)?$/i.exec(url);
    if (!m) return url;
    const host = m[2].toLowerCase().split(':')[0];
    if (host !== '127.0.0.1' && host !== 'localhost') return url;
    const base = BACKEND_BASE.replace(/\/$/, '');
    return base + (m[3] || '/');
}

// 契约：后端 url 一律绝对地址，直接用；仅空/相对路径兜底拼基址
function resolveAudioUrl(url) {
    if (!url) return '';
    if (/^https?:\/\//i.test(url)) return _rewriteLoopbackOrigin(url);
    return BACKEND_BASE + (url.startsWith('/') ? url : '/' + url);
}

function renderAudioList() {
    audioList.innerHTML = '';
    if (!audioItems.length) {
        audioList.appendChild(el('div', 'audio-empty', { text: '还没有音频' }));
        return;
    }
    for (const it of audioItems) {
        const row = el('div', 'audio-item', { role: 'listitem', 'data-id': String(it.id) });
        const play = el('button', 'audio-play', { type: 'button', 'aria-label': '播放', title: '播放' }, icon('speaker'));
        play.addEventListener('click', () => playAudioItem(it));
        const meta = el('div', 'audio-meta');
        meta.append(
            el('div', 'audio-name', { text: it.name || it.transcript || '未命名音频' }),
            el('div', 'audio-sub', { text: `${it.source === 'her' ? '她' : '我'} · ${fmtDuration(it.duration_ms)}` }),
        );
        if (it.name && it.transcript) meta.appendChild(el('div', 'audio-transcript', { text: it.transcript }));
        const fav = el('button', 'audio-fav' + (it.is_favorite ? ' on' : ''), {
            type: 'button', 'aria-label': it.is_favorite ? '取消收藏' : '收藏', title: '收藏 / 取消收藏',
        }, icon('star'));
        fav.addEventListener('click', () => sendWS('favorite_audio', { id: it.id, favorite: !it.is_favorite }));
        const send = el('button', 'audio-send', { type: 'button', 'aria-label': '拉取再发送', title: '拉取再发送' }, icon('reply'));
        send.addEventListener('click', () => {
            // 裁定2：拉取再发送会触发聊天主链（她的回复是流式的），必须走发送状态机上锁，
            // 否则生成中还能再发一条。先收起面板，上一轮生成中则直接返回。
            audioPop.classList.add('hidden');
            if (btnSend.disabled) return;
            armSendingState();
            sendWS('send_audio', { id: it.id });
        });
        const del = el('button', 'audio-del', { type: 'button', 'aria-label': '删除', title: '删除（软删除）' }, icon('trash'));
        del.addEventListener('click', () => sendWS('delete_audio', { id: it.id }));
        row.append(play, meta, fav, send, del);
        audioList.appendChild(row);
    }
}

function fmtDuration(ms) {
    const total = Math.max(0, Math.round((ms || 0) / 1000));
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}

function playAudioItem(it) {
    const url = resolveAudioUrl(it.url);
    if (!url) { toast('这条音频暂时打不开'); return; }
    if (!sharedAudio) sharedAudio = new Audio();
    if (sharedAudio.dataset.audioId === String(it.id) && !sharedAudio.paused) {
        sharedAudio.pause();
        return;
    }
    sharedAudio.dataset.audioId = String(it.id);
    sharedAudio.src = url;
    sharedAudio.play().catch(() => toast('音频播放失败'));
}

function handleAudioCollected(p) {
    if (!p?.ok) return;
    toast(p.duplicate ? '这条已经在音频库里了' : '已收进音频库');
}
function handleAudioFavorited(p) {
    if (!p?.ok) return;
    const it = audioItems.find((x) => x.id === p.id);
    if (it) { it.is_favorite = p.is_favorite ? 1 : 0; renderAudioList(); }
}
function handleAudioDeleted(p) {
    if (!p?.ok) return;
    audioItems = audioItems.filter((x) => x.id !== p.id);
    renderAudioList();
}
function handleAudioSent(p) {
    if (p?.ok) toast('已发送这条语音');
}

// 面板开关：点按钮 toggle，点面板外收起（同表情面板范式）
if (btnAudioLib) {
    btnAudioLib.addEventListener('click', () => {
        const open = audioPop.classList.contains('hidden');
        audioPop.classList.toggle('hidden', !open);
        if (open) loadAudioLibrary();
    });
}
document.addEventListener('click', (e) => {
    if (audioPop.classList.contains('hidden')) return;
    if (audioPop.contains(e.target) || e.target.closest?.('#btn-audio-lib')) return;
    audioPop.classList.add('hidden');
});

// 麦克风入口：点按切换开始/停止；按住说话（pointer 按下录、松开发）
let holdPointer = false;
let holdEnded = false;
if (btnVoice) {
    btnVoice.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        holdPointer = true;
        if (!rec) startRecording();
    });
    btnVoice.addEventListener('pointerup', () => {
        if (holdPointer && rec) stopRecordingAndSend();
        holdPointer = false;
        holdEnded = true;
    });
    btnVoice.addEventListener('pointercancel', () => {
        if (holdPointer && rec) cancelRecording();
        holdPointer = false;
    });
    btnVoice.addEventListener('click', () => {
        if (holdEnded) { holdEnded = false; return; }
        if (rec) stopRecordingAndSend(); else startRecording();
    });
    btnVoice.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && rec) { cancelRecording(); e.stopPropagation(); }
    });
}

function registerSentBubble(el, id, text) {
    el.dataset.id = id;
    messageIndex.set(id, { el, data: { id, role: 'user', content: text } });
}

function hideThinking() {
    thinking = false;
    updateStatusDot();
}

// 生成失败收尾：解锁发送按钮、清理流式现场（否则一次报错就把输入锁死）。
// N27（00 §0.8 硬约束②）：气泡内的失败文本用她的口吻（herLine，调用方已按
// 错误类别随机选好），系统原始报错收进角注悬停 title（detail）——
// 沉浸感归她，排障信息也不丢。
// N28：action（可选 {label, onClick}）= 失败气泡尾部的行动按钮，现用于
// model_unavailable 的「去配置」；有失败气泡才渲染（无 streamingBubble 的
// 即时错误不渲染，引导由顶部引导条/横幅负责）。样式 inline（styles/ 不在
// 本片允许清单），与横幅按钮同族观感。
function failStreaming(herLine, detail, action) {
    disarmStreamWatchdog();
    typingBar.hidden = true; // error/看门狗/断线兜底（resetStreaming 经此）统一收「她正在输入…」（批C4）
    if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
    if (streamingBubble) {
        const bubble = streamingBubble.querySelector('.bubble');
        bubble.classList.remove('streaming');
        bubble.innerHTML = streamingBuffer ? escapeHtml(streamingBuffer) + '<br>' : '';
        const note = document.createElement('span');
        note.className = 'fail-note';
        note.textContent = `（${herLine || '这条没生成完'}）`;
        if (detail) note.title = `系统：${detail}`;
        bubble.appendChild(note);
        if (action && action.label) {
            const act = document.createElement('button');
            act.type = 'button';
            act.textContent = action.label;
            act.style.cssText = 'margin:6px 8px 0 0;padding:3px 12px;border-radius:6px;'
                + 'font-size:.9em;background:var(--surface);border:1px solid var(--border);'
                + 'color:var(--text);cursor:pointer;';
            act.addEventListener('click', action.onClick);
            bubble.appendChild(act);
        }
        const time = document.createElement('span');
        time.className = 'time';
        time.textContent = streamingTime || nowMsgTime();
        bubble.appendChild(time);
        streamingBubble = null;
        streamingBuffer = '';
        streamingTime = '';
    }
    btnSend.disabled = false;
    hideStopBtn(); // N7：失败/断线/看门狗收尾同样收停止键
}

// 生成中态复位（断线重连 / 看门狗兜底共用）：结束流式现场 + 解锁输入 + 灭思考点
// 2026-12-12：同时把「回复失败 · 点击重试」挂回触发这一轮的用户消息（断线/崩溃
// 重启/看门狗超时都不是 400，但一样是"这轮没落到回复"，重试入口必须同样可见）。
function resetStreaming(herLine, detail) {
    hideThinking();
    failStreaming(herLine, detail);
    markTurnFailed();
}

// 生成看门狗（2026-09-10，与 load_messages 的应答丢失兜底同款套路）：每次发起
// 生成挂一个宽松定时器，到点若仍在生成态就复位。完成/失败路径必须 clearTimeout
// ——否则慢模型 100s 收尾后立刻再发下一条，上一轮的旧定时器会把新流就地误杀。
// P1（2026-09-12）：长流误杀修复——handleChunk 每包续命（重 arm），有 chunk
// 到达就满血复活，长流不误杀；断流（120s 无 chunk、无 done）仍兜底复位。
// disarm 配对：handleDone / failStreaming（resetStreaming 经此）必调 disarm。
const STREAM_WATCHDOG_MS = 120000;
let streamWatchdogTimer = null;
function armStreamWatchdog() {
    clearTimeout(streamWatchdogTimer);
    streamWatchdogTimer = setTimeout(() => {
        // N27：超时兜底同样用她的口吻（timeout 池），系统口径收进角注 title
        if (btnSend.disabled) resetStreaming(herErrorLine('timeout'), '等了 120 秒没有回应（看门狗兜底解锁）');
    }, STREAM_WATCHDOG_MS);
}
function disarmStreamWatchdog() {
    clearTimeout(streamWatchdogTimer);
    streamWatchdogTimer = null;
}

// ============================================================
// 接收消息（流式渲染，rAF 每帧批量更新）
// ============================================================

function handleChunk(text) {
    if (!streamingBubble) {
        streamingBubble = addMessage('assistant', '');
        streamingBubble.querySelector('.bubble').classList.add('streaming');
        streamingBuffer = '';
        streamingTime = nowMsgTime();
        typingBar.hidden = true; // 首个 chunk 即隐「她正在输入…」（批C4），此后每轮由 ack 重新亮起
    }

    streamingBuffer += text;
    armStreamWatchdog(); // P1：按 chunk 续命——长流不断包就不杀，仅断流 120s 兜底

    // 流式限频（重构方案 3.3.1）：整泡 markdown 重解析 + innerHTML 替换 + 强制 reflow
    // 都很贵，60fps 连跑长回复越写越卡；~80ms 一帧肉眼无差，收尾另有终渲兜底
    const now = performance.now();
    if (!rafId && now - lastStreamPaint >= 80) {
        lastStreamPaint = now;
        rafId = requestAnimationFrame(() => {
            const bubble = streamingBubble.querySelector('.bubble');
            bubble.innerHTML = renderStickers(hideOpenStickerPlaceholder(mdToHtml(streamingBuffer)));
            if (stickToBottom) scrollToBottom();
            rafId = null;
        });
    }
}

function handleDone(payload) {
    if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
    disarmStreamWatchdog();
    typingBar.hidden = true; // 无 chunk 直接收尾的轮次也要收「她正在输入…」（批C4）

    // N7 停止生成：aborted 包不带正文（后端任务被打断，半截不落库）——
    // 用本地已流式上屏的 streamingBuffer 充当正文，保住半截气泡不被空串清屏；
    // 消息 id 仍为 null（未落库），本次会话可见、重载历史后消失（与失败路径同口径）
    const aborted = !!payload.aborted;
    // 失败解锁包（chat_pipeline 失败路径与 error 事件同形：full_text 空 + error 字段）
    // ——它进来时 error 事件可能已被前面的分支消化，这里兜底再挂一次红字，绝不清
    const failedTurn = !!payload.error;
    if (aborted && streamingBubble && streamingBuffer && !payload.full_text) {
        payload = Object.assign({}, payload, { full_text: streamingBuffer });
    }

    if (streamingBubble) {
        const oldBubble = streamingBubble.querySelector('.bubble');
        oldBubble.classList.remove('streaming');
        // 多气泡分段（定稿时拆，流式期间保持单泡）：末泡引用供图片/思维链折叠继续挂
        const bubble = applyMultiBubble(streamingBubble, payload.full_text, streamingTime,
                                        { stagger: true });
        if (aborted && bubble) {
            // 用户主动停（区别于失败红字）：中性灰角注；inline 样式，不动 styles/
            const note = document.createElement('span');
            note.style.cssText = 'color:var(--text-3);font-size:.9em';
            note.textContent = '（已停止生成）';
            bubble.appendChild(note);
        }
        // I2：她本轮发表情的图片实时上屏（此前只在重载历史时可见）
        const imgs = Array.isArray(payload.asset_ids)
            ? payload.asset_ids.map((p) => BACKEND_BASE + p) : [];
        for (const src of imgs) {
            const img = document.createElement('img');
            img.className = 'bubble-img';
            img.src = src;
            img.addEventListener('click', () => openLightbox(src));
            // P60：load/error 都要补偿——图挂了高度同样会塌，只听 load 底部补偿会漏
            // P1：破图隐藏（同 addMessage 气泡图）
            const onImgSettle = () => { if (stickToBottom) scrollToBottom(); };
            img.addEventListener('load', onImgSettle);
            img.addEventListener('error', () => { img.style.display = 'none'; onImgSettle(); });
            bubble.insertBefore(img, bubble.firstChild);
        }
        // 批2：思维链折叠（chat_done 到达一次性渲染，默认收起；scope=game 在分发处已拦截）
        if (payload.thought) attachThoughtFold(bubble, payload.thought);
        // 登记回复消息 id（右键复制/收藏/收进表情库按 id 操作；
        // asset_ids 存 JSON 串与重载历史同构，右键"收进表情库"即时可用）
        if (payload.message_id && !streamingBubble.dataset.id) {
            streamingBubble.dataset.id = payload.message_id;
            messageIndex.set(payload.message_id, {
                el: streamingBubble,
                data: { id: payload.message_id, role: 'assistant', content: payload.full_text,
                        asset_ids: imgs.length ? JSON.stringify(payload.asset_ids) : null,
                        thought: payload.thought || null },
            });
            attachMakeVoiceButton(messageIndex.get(payload.message_id));
        }
        // D3a：她本轮主动收藏了用户的图 → 轻提示（表情库列表在设置-表情可看）
        if (payload.collected_sticker && streamingBubble) {
            const note = document.createElement('div');
            note.className = 'lore-trace';
            note.textContent = `她把这张图收进了表情库：【${payload.collected_sticker}】`;
            streamingBubble.appendChild(note);
        }
        // 世界书"知识来源"角标（W 详设 §1.5：让用户知道她为什么懂这个设定）
        const trace = payload.lore_trace || [];
        const hit = trace.filter((t) => t.injected);
        if (hit.length && streamingBubble) {
            const tip = document.createElement('div');
            tip.className = 'lore-trace';
            tip.append(icon('book'), el('span', null, null,
                `知识来源 (${hit.length})：` + hit.map((t) => t.name).join('、')));
            streamingBubble.appendChild(tip);
        }
        streamingBubble = null;
        streamingBuffer = '';
        streamingTime = '';
    } else if (payload && payload.full_text && payload.message_id
               && !messageIndex.has(payload.message_id)) {
        // P1 重连丢正文兜底（对 151 行重连 reset）：重连时 reset 把流式现场清掉，
        // 迟到的 chat_done 若无 bubble 可填就会静默丢正文。此处把 full_text 就地
        // 落成新气泡（同 handleProactiveMessage 登记口径），迟到正文不再丢失；
        // 若重连补拉已先把这条渲染进历史（messageIndex 命中），则跳过防重。
        // reset 留下的失败态气泡（无 id + fail-note）是过早的半截，直接移除免重影
        const failed = [...chatMessages.querySelectorAll('.message:not([data-id]) .fail-note')].pop()
            ?.closest('.message');
        if (failed) failed.remove();
        else {
            // 无失败气泡时也可能残留半截流式 DOM（补拉保留下来的无 id 节点），同理清理
            const dangling = [...chatMessages.querySelectorAll('.message.assistant:not([data-id])')].pop();
            if (dangling) dangling.remove();
        }
        const welcome = chatMessages.querySelector('.welcome');
        if (welcome) welcome.remove();
        const el = addMessage('assistant', payload.full_text, [], null, { stagger: true });
        el.dataset.id = payload.message_id;
        // 批2：迟到 chat_done 落泡同样带折叠
        if (payload.thought) attachThoughtFold(lastBubbleOf(el), payload.thought);
        messageIndex.set(payload.message_id, {
            el,
            data: { id: payload.message_id, role: 'assistant', content: payload.full_text,
                    thought: payload.thought || null },
        });
        attachMakeVoiceButton(messageIndex.get(payload.message_id));
        if (historyFloorId === null || payload.message_id > historyFloorId) {
            historyFloorId = payload.message_id;
        }
    }

    dailyTokens += (payload.tokens && payload.tokens.total) || 0;
    tokenInfo.textContent = `今日: ${dailyTokens.toLocaleString()}`;
    // 2026-12-12：「回复失败 · 点击重试」的生命周期收尾——成功才清（含更早轮残留），
    // 失败/用户停止则补挂（停止也不该判成功：重载后后端同样会给 pending_reply）
    if (failedTurn || aborted) markTurnFailed();
    else clearReplyFail();
    pendingTurnUserId = null;
    btnSend.disabled = false;
    hideStopBtn(); // N7：正常/停止收尾统一切回发送态
    hideThinking();
    if (stickToBottom) scrollToBottom();
}

// ============================================================
// 消息渲染
// ============================================================

// 多气泡分段（2026-09-28 夜间批）：她的回复按空行拆成最多 3 个气泡错峰显示，
// 模拟真人连发节奏。.message 容器/data-id/右键登记/搜索定位全部不动，
// 时间戳只在末泡；历史消息（stagger=false）直接全显。
const BUBBLE_SPLIT_MAX = 3;
const BUBBLE_STAGGER_MS = 600;

function lastBubbleOf(messageDiv) {
    const all = messageDiv.querySelectorAll('.bubble');
    return all.length ? all[all.length - 1] : null;
}

function splitBubbleSegments(text) {
    const segs = String(text || '').split(/\n{2,}/).map((s) => s.trim()).filter(Boolean);
    if (segs.length <= 1) return null;
    if (segs.length > BUBBLE_SPLIT_MAX) {
        // 超出上限的段并回末段，正文一个字不丢
        const head = segs.slice(0, BUBBLE_SPLIT_MAX - 1);
        head.push(segs.slice(BUBBLE_SPLIT_MAX - 1).join('\n\n'));
        return head;
    }
    return segs;
}

// 把 .message 里的单泡重排成 .bubbles 列（≤3 泡）；返回末泡引用供后续
// 图片/思维链折叠/徽章继续挂（单段时不拆 wrapper，重渲终稿后返回原泡）。
function applyMultiBubble(messageDiv, rawText, time, { stagger = false } = {}) {
    const segs = splitBubbleSegments(rawText);
    const old = messageDiv.querySelector('.bubble');
    if (!old) return old;
    if (!segs) {
        // 单段：done 终渲补齐（2026-10-16 用户报障修复）。流式帧画的是原始文本
        // （她的 [表情:名字] 还没被后端解析成图）且带 80ms 节流，done 又会取消
        // 挂起的 rAF——不在这里重渲，气泡就永久停在半成品：表情只显示标记原文、
        // 节流窗口内的尾部 chunk 缺字（两症状同源）。资产大图先摘后插（事件监听
        // 随节点保留，与多段路径同口径），行内小表情由重渲生成，不平移。
        const imgs = old.querySelectorAll('img.bubble-img');
        old.innerHTML = renderStickers(mdToHtml(rawText));
        for (const img of imgs) old.insertBefore(img, old.firstChild);
        applyStickerOnly(old, rawText);
        return old;
    }
    const wrap = document.createElement('div');
    wrap.className = 'bubbles';
    let last = null;
    segs.forEach((seg, i) => {
        const b = document.createElement('div');
        b.className = 'bubble';
        b.innerHTML = renderStickers(mdToHtml(seg));
        applyStickerOnly(b, seg);
        if (stagger && i > 0) {
            b.classList.add('bubble-pending');
            setTimeout(() => {
                b.classList.add('bubble-in');
                if (stickToBottom) scrollToBottom();
            }, i * BUBBLE_STAGGER_MS);
        }
        wrap.appendChild(b);
        last = b;
    });
    // 老泡里已挂的资产图(bubble-img)平移进首泡;行内表情由分段重渲,不平移
    const imgs = old.querySelectorAll('img.bubble-img');
    if (imgs.length) {
        for (const img of imgs) wrap.firstChild.insertBefore(img, wrap.firstChild.firstChild);
    }
    old.replaceWith(wrap);
    return last;
}

// C6 日期分隔条:消息归属日期(本地时区)。解析约定与 util.js formatMsgTime 一致
// (后端 SQLite 存 UTC CURRENT_TIMESTAMP,无时区后缀按 UTC 解析转本地);util.js 不在
// 本片允许清单,解析式在此复刻。无 ts(实时发送/她正在回)取此刻。
function msgDay(ts) {
    if (ts) {
        const s = String(ts);
        const d = new Date(s.replace(' ', 'T') + (/[Zz]|[+-]\d{2}:?\d{2}$/.test(s) ? '' : 'Z'));
        if (!isNaN(d.getTime())) return d;
    }
    return new Date();
}

function isToday(d) {
    const now = new Date();
    return d.getFullYear() === now.getFullYear()
        && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
}

function addMessage(role, text, images = [], timeText = null, opts = {}) {
    const div = document.createElement('div');
    div.className = `message ${role}`;

    const avatar = document.createElement('div');
    avatar.className = `avatar ${role === 'user' ? 'user' : currentPersona}`;
    if (role === 'user') avatar.textContent = '我';
    else renderCharAvatar(avatar);

    // §4.1：气泡 + 外置时间戳装在同一列（.msg-body），头像在列外侧
    const body = document.createElement('div');
    body.className = 'msg-body';

    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    const time = timeText || nowMsgTime();
    if (text) {
        // 用户气泡也要能画行内表情（[表情:名字] 本地即时 + [[stk:path]] 历史落库正文）
        const html = role === 'user' ? renderUserHtml(text) : renderStickers(mdToHtml(text));
        bubble.innerHTML = html;
        applyStickerOnly(bubble, text);
    }
    for (const src of images) {
        const img = document.createElement('img');
        // 贴纸目录的图渲染成行内小表情（老消息剥离式兼容），其余仍是大图
        img.className = src.includes('/images/stickers/') ? 'sticker-inline' : 'bubble-img';
        img.src = src;
        img.addEventListener('click', () => openLightbox(src));
        // P60：load/error 都要补偿（同 handleDone）
        // P1：破图隐藏（后端图片被删/后端未起时不挂破图图标）
        const onImgSettle = () => { if (stickToBottom) scrollToBottom(); };
        img.addEventListener('load', onImgSettle);
        img.addEventListener('error', () => { img.style.display = 'none'; onImgSettle(); });
        bubble.insertBefore(img, bubble.firstChild);
    }

    body.appendChild(bubble);
    if (time) {
        const timeEl = document.createElement('span');
        timeEl.className = 'msg-time';
        timeEl.textContent = time;
        body.appendChild(timeEl);
    }

    div.appendChild(avatar);
    div.appendChild(body);
    // C6 日期分隔条:与上一条上屏消息跨天(或首条)时,先插一条系统消息样式的日期条再挂消息。
    if (opts.dateChip !== false) {
        const d = msgDay(opts.timestamp);
        const ymd = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
        if (ymd !== lastMsgDate) {
            lastMsgDate = ymd;
            const chip = buildSystemEl(isToday(d) ? '今天' : `${d.getMonth() + 1}月${d.getDate()}日`);
            chip.classList.add('date-chip');
            chatMessages.appendChild(chip);
        }
    }
    chatMessages.appendChild(div);
    refreshGroupTimes();

    // 她的文本消息按空行拆泡（历史全显、live 错峰）；返回值语义不变（.message）
    if (role === 'assistant' && text) {
        applyMultiBubble(div, text, time, { stagger: !!opts.stagger });
    }

    return div;
}

// 时间戳只在「同发送者连发的组末条」出现（§4.1）：新消息上屏后统一刷一遍
function refreshGroupTimes() {
    const items = [...chatMessages.children];
    for (let i = 0; i < items.length; i++) {
        const cur = items[i];
        if (!cur.classList.contains('message') || cur.classList.contains('system')) continue;
        const t = cur.querySelector('.msg-time');
        if (!t) continue;
        const role = cur.classList.contains('user') ? 'user' : 'assistant';
        const nxt = items[i + 1];
        const sameNext = !!(nxt && nxt.classList.contains('message') && nxt.classList.contains(role));
        t.classList.toggle('hidden', sameNext);
    }
}

function buildSystemEl(text) {
    const div = document.createElement('div');
    div.className = 'message system';
    const chip = document.createElement('span');
    chip.className = 'system-chip';
    chip.textContent = text;
    div.appendChild(chip);
    return div;
}

function addSystemMessage(text) {
    const welcome = chatMessages.querySelector('.welcome');
    if (welcome) welcome.remove();
    chatMessages.appendChild(buildSystemEl(text));
    refreshGroupTimes();
    if (stickToBottom) scrollToBottom(); // P59：系统条不抢滚动
}

// 她的头像渲染：persona.avatar 配了图就走后端 /avatar/her 解析链，否则名字首字兜底
// P1：img 加 onerror 回退首字（头像文件被删/后端未起 404 时不挂破图）
function renderCharAvatar(el) {
    // 头像内容靠 textContent 重建：状态点（§3.2 挂在头像右下角）必须先摘出来再放回去，
    // 否则每次应用角色卡都会把 #status-dot 一起清掉（连接状态就永久不可见了）。
    const dot = el.querySelector('#status-dot');
    const initial = characterName.trim().charAt(0) || '樱';
    const apply = (node, text) => {
        el.textContent = '';
        if (text) el.append(document.createTextNode(text));
        if (node) el.append(node);
        if (dot) el.append(dot);
    };
    if (characterAvatarUrl) {
        const img = document.createElement('img');
        img.className = 'avatar-img';
        img.src = characterAvatarUrl;
        img.alt = initial;
        img.onerror = () => apply(null, initial);
        apply(img);
    } else {
        apply(null, initial);
    }
}

function applyPersona(card) {
    if (!card) return;
    characterName = card.name || '可栗';
    characterAvatarUrl = (card.avatar || '').trim()
        ? `${BACKEND_BASE}/avatar/her?v=${Date.now()}` : '';
    document.getElementById('character-name').textContent = characterName;
    document.title = characterName;  // 窗口标题跟随角色名
    // N16 开窗欢迎语优先读角色卡开场白（first_message，角色面板可编辑；get_persona
    // 回传全卡 settings.py h_get_persona），为空回落模板句。此前固定「你好，我是{角色名}~」，
    // 用户改了开场白开窗永远看不到；index.html 出厂文案本就是默认卡的开场白
    const firstMsg = (card.first_message || '').trim();
    const welcome = document.getElementById('welcome-text');
    if (welcome) welcome.textContent = firstMsg || `你好，我是${characterName}~`;
    const hero = document.getElementById('hero-avatar');
    if (hero) renderCharAvatar(hero);
    // 已上屏气泡的头像同步刷新（角色面板换头像即时生效）
    document.querySelectorAll('#chat-messages .avatar').forEach((el) => {
        if (!el.classList.contains('user')) renderCharAvatar(el);
    });
    personaSignature = (card.signature || '').trim();
    renderSignature();
}

// 签名（2026-09-10 定案）：手填优先；没填就显示她最新一条说说（说说功能数据源）
let personaSignature = '';
let latestMoment = '';

function renderSignature() {
    const el = document.getElementById('her-signature');
    if (!el) return;
    const text = personaSignature || latestMoment;
    el.textContent = text || '';
    el.style.display = text ? '' : 'none';
}

document.getElementById('her-signature')?.addEventListener('click', () => openSettingsPanel('moments'));

function applyMomentsForSignature(items) {
    latestMoment = (items && items[0] && items[0].content) || '';
    renderSignature();
}

// ============================================================
// 页内搜索
// ============================================================

function toggleSearch() {
    const opening = searchBar.classList.contains('hidden');
    searchBar.classList.toggle('hidden', !opening);
    searchField.classList.toggle('hidden', !opening);
    btnSearch.setAttribute('aria-expanded', String(opening));
    if (opening) {
        chatSearchInput.focus();
        chatSearchInput.select();
    } else {
        closeSearch();
    }
}

function closeSearch() {
    searchBar.classList.add('hidden');
    searchField.classList.add('hidden');
    btnSearch.setAttribute('aria-expanded', 'false');
    chatSearchInput.value = '';
    searchResults = [];
    searchIndex = -1;
    pendingHighlightId = null;
    clearHighlights();
}

function doSearch() {
    const query = chatSearchInput.value.trim();
    if (!query) {
        searchResults = [];
        searchCount.textContent = '';
        clearHighlights();
        return;
    }
    window.electronAPI.searchMessages(query);
}

function handleSearchResults(payload) {
    searchResults = payload.results;
    searchIndex = -1;
    searchCount.textContent = `${payload.total} 条结果`;
    if (payload.total > 0) nextSearchResult();
}

function nextSearchResult() {
    if (searchResults.length === 0) return;
    searchIndex = (searchIndex + 1) % searchResults.length;
    searchCount.textContent = `${searchIndex + 1}/${searchResults.length}`;
    highlightInChat(searchResults[searchIndex]);
}

function prevSearchResult() {
    if (searchResults.length === 0) return;
    searchIndex = (searchIndex - 1 + searchResults.length) % searchResults.length;
    searchCount.textContent = `${searchIndex + 1}/${searchResults.length}`;
    highlightInChat(searchResults[searchIndex]);
}

let pendingHighlightId = null; // P61：搜索跳转待高亮的消息 id，随 around 应答上屏（原 300ms 定时赌应答，慢了高亮静默丢失）

function highlightInChat(result) {
    clearHighlights();
    // 已加载的消息里直接定位；没加载的（历史较深）跳转定位窗口
    const entry = messageIndex.get(result.id);
    if (entry) {
        entry.el.querySelectorAll('.bubble').forEach((b) => b.classList.add('highlight'));
        entry.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        return;
    }
    pendingHighlightId = result.id;
    window.__jumpToMessage(result.id);
}

function clearHighlights() {
    chatMessages.querySelectorAll('.highlight').forEach(el => el.classList.remove('highlight'));
}

// ============================================================
// 横幅
// ============================================================

function showBanner(msg, type, detail) {
    banner.classList.remove('hidden');
    banner.className = `banner ${type}`;
    bannerMsg.textContent = msg;
    setBannerDetail(detail); // N27：系统原始报错降级为横幅小字（仅 error 通道传）
    if (type === 'error') {
        btnRetry.classList.remove('hidden');
        btnBannerSettings.classList.remove('hidden');
    }
}

// N27：横幅小字 = 系统原始报错（排障通道保留，主文案已换她的口吻）。
// 不传/传空时清掉旧小字（其余 showBanner 调用点不传，横幅自然回到单行）；
// 文本截 200 字防超长异常串撑爆横幅（全文在气泡角注 title 与后端日志里）。
// 布局由 chat.css .banner-detail 负责（独占第二行 + 自适应高度），这里不再写 inline 样式
function setBannerDetail(detail) {
    banner.querySelector('.banner-detail')?.remove();
    if (!detail) return;
    const text = String(detail);
    const small = document.createElement('span');
    small.className = 'banner-detail';
    small.textContent = `［系统］${text.length > 200 ? text.slice(0, 200) + '…' : text}`;
    small.title = text;
    banner.insertBefore(small, btnRetry);
}

function hideBanner() {
    banner.classList.add('hidden');
    btnRetry.classList.add('hidden');
    btnBannerSettings.classList.add('hidden');
}

// ============================================================
// 工具
// ============================================================

let stickToBottom = true; // 用户滚离底部即停止自动跟随（上翻看历史不拽人）
function isNearBottom() {
    return chatContainer.scrollHeight - chatContainer.scrollTop - chatContainer.clientHeight < 80;
}
function scrollToBottom() { chatContainer.scrollTop = chatContainer.scrollHeight; }

function autoResize() {
    input.style.height = 'auto';
    const cap = isPhone ? 140 : 120;   // §4.6：手机上限 140
    input.style.height = Math.min(input.scrollHeight, cap) + 'px';
}

// ---- 图片灯箱:应用内放大,替代跳浏览器/裸窗 ----
let lbEl = null;
function openLightbox(src) {
    if (!lbEl) {
        lbEl = document.createElement('div');
        lbEl.className = 'lightbox';
        const img = document.createElement('img');
        img.alt = '';
        lbEl.appendChild(img);
        lbEl.addEventListener('click', () => lbEl.classList.remove('show'));
        document.body.appendChild(lbEl);
    }
    lbEl.querySelector('img').src = src;
    lbEl.classList.add('show');
}
// 全局 Esc:灯箱开着则先关灯箱。现有全局 Esc 在 bookmarks/drawer.js(document 级 bubble
// 监听,注册更早,本文件无法后发抢占),故用 capture 监听 + 仅灯箱开着时 stopPropagation:
// 此时 Esc 只关灯箱(抽屉等其他 Esc 行为本轮不触发),灯箱关掉后一切照旧。
document.addEventListener('keydown', (e) => {
    // C6:Ctrl+F / Cmd+F 打开页内搜索条(Electron 无浏览器查找栏可借,替代之);
    // 已开则不关(计划语义是"打开"),仅回焦输入框
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        if (searchBar.classList.contains('hidden')) toggleSearch();
        else chatSearchInput.focus();
        return;
    }
    // §9 键盘路径：⌘B 收藏、⌘1..4 切视图、⌘, 设置
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey) {
        const k = e.key.toLowerCase();
        if (k === 'b') {
            e.preventDefault();
            // BookmarkDrawer 是脚本顶层 const（不在 window 上），只能按标识符取
            if (typeof BookmarkDrawer === 'undefined') return;
            const hidden = document.getElementById('drawer').classList.contains('hidden');
            if (hidden) BookmarkDrawer.open(); else BookmarkDrawer.close();
            return;
        }
        if (k === ',') { e.preventDefault(); openSettingsPanel(null); return; }
        if (['1', '2', '3', '4'].includes(k)) {
            e.preventDefault();
            const target = { 1: 'chat', 2: 'game', 3: 'diary', 4: 'moments' }[k];
            document.querySelector(`#side-nav .nav-btn[data-panel="${target}"]`)?.click();
            return;
        }
    }
    if (e.key === 'Escape') {
        // 浮层优先：菜单 → 表情 → ＋ 浮层 → 搜索条
        if (!ctxMenu.classList.contains('hidden')) { hideCtxMenu(); e.stopPropagation(); return; }
        if (!document.getElementById('sticker-pop').classList.contains('hidden')) {
            document.getElementById('sticker-pop').classList.add('hidden');
            e.stopPropagation();
            return;
        }
        if (!audioPop.classList.contains('hidden')) {
            audioPop.classList.add('hidden');
            e.stopPropagation();
            return;
        }
        if (!document.getElementById('attach-menu').classList.contains('hidden')) {
            document.getElementById('attach-menu').classList.add('hidden');
            document.getElementById('btn-plus').setAttribute('aria-expanded', 'false');
            e.stopPropagation();
            return;
        }
        if (!searchBar.classList.contains('hidden')) { closeSearch(); e.stopPropagation(); return; }
    }
    if (e.key === 'Escape' && lbEl && lbEl.classList.contains('show')) {
        lbEl.classList.remove('show');
        e.stopPropagation();
    }
}, true);

// §9.2 安卓返回键栈：最内层优先；全部关完返回 false，交 Kotlin 决定是否 finish()。
// 顺序与上方 Esc 链一致：灯箱 → ctx → 表情 → 音频 → ＋ → 更多 → 抽屉 → sheet → 搜索条 → 设置 drill-down
window.__androidBack = () => {
    const vis = (id) => { const e = document.getElementById(id); return e && !e.classList.contains('hidden'); };
    if (lbEl?.classList.contains('show')) { lbEl.classList.remove('show'); return true; }
    if (vis('ctx-menu')) { hideCtxMenu(); return true; }
    if (vis('sticker-pop')) { stickerPop.classList.add('hidden'); return true; }
    if (vis('audio-pop')) { audioPop.classList.add('hidden'); return true; }
    if (vis('attach-menu')) { attachMenu.classList.add('hidden'); btnPlus.setAttribute('aria-expanded', 'false'); return true; }
    if (vis('more-menu')) { hideMoreMenu(); return true; }
    if (vis('drawer')) { BookmarkDrawer.close(); return true; }
    if (document.querySelector('.sheet-mask')) {
        // sheetConfirm 自带 Esc 捕获监听；派发一次 Escape 走它的取消逻辑
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        return true;
    }
    if (vis('search-bar')) { closeSearch(); return true; }
    const vs = document.getElementById('view-settings');
    if (vs && vs.classList.contains('active')) {
        if (vs.dataset.stage === 'detail') { vs.dataset.stage = 'list'; return true; }
        window.__showView('chat'); return true;
    }
    return false;
};
