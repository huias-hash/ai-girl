const { app, BrowserWindow, Tray, Menu, ipcMain, Notification, shell, screen, dialog } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const WebSocket = require('ws');
const net = require('net');
const path = require('path');
const fs = require('fs');

// 数据目录钉死（2026-12-12 打包批）：打包后 app.getName() 取 build.productName
// 「AI桌面少女」，userData 会从 %APPDATA%\ai-desktop-companion 变成
// %APPDATA%\AI桌面少女——开发期攒下的聊天/记忆/加密数据库就"凭空消失"。
// 这里显式把 userData 固定回老路径，dev 与 exe 共用一份数据；AIGIRL_USER_DATA
// 可指向隔离目录（冒烟/多开测试用，不污染真身）。
const PINNED_USER_DATA = process.env.AIGIRL_USER_DATA
    || path.join(app.getPath('appData'), 'ai-desktop-companion');
try {
    fs.mkdirSync(PINNED_USER_DATA, { recursive: true });
    app.setPath('userData', PINNED_USER_DATA);
} catch (e) {
    // 极端情况（目录被占用/无权限）不阻断启动：退回 Electron 默认 userData，
    // 后端仍会按默认路径建库，用户最多是新开一份数据，而不是打不开应用
    console.error('[lifecycle] pin userData failed:', e.message);
}

// 一次性访问令牌（2026-09-09 体检整改）：每次启动随机生成，注入后端
// (AIGIRL_TOKEN) 并随 WS URL / 游戏窗 iframe 传递——本机其他进程无法
// 直连后端拖聊天记录/烧 token；手动起后端（不设该环境变量）则不校验。
const AUTH_TOKEN = crypto.randomBytes(32).toString('hex');
// 后端端口（backend main.py 同名环境变量惯例）：默认 8765。设 AIGIRL_PORT 可开
// 隔离实例（冒烟/联调）——WS 连接与拉起的后端用同一端口，不会撞真身 8765
const BACKEND_PORT = process.env.AIGIRL_PORT || '8765';

let mainWindow = null;
let gameWindow = null;
let tray = null;
let ws = null;
let pythonProcess = null;
let reconnectTimer = null;
let pythonStarting = false;
let restartAttempts = 0; // 后端崩溃重启指数退避（重构方案 0.10：配置类崩溃不再 3 秒死循环）
let nextRestartAt = 0;   // 下次重启到点时刻（N25 打回2）：退避窗口内 WS error 兜底不得提前拉起

// ============================================================
// Python 进程管理
// ============================================================

function getPythonPath() {
    // 显式覆盖：杀软拦截 .venv\Scripts\python.exe 时，用 AIGIRL_PYTHON 指向系统 Python。
    const envPython = process.env.AIGIRL_PYTHON;
    if (envPython && fs.existsSync(envPython)) return envPython;
    const embedded = path.join(process.resourcesPath, 'python', 'python.exe');
    if (fs.existsSync(embedded)) return embedded;
    // 优先使用仓库根虚拟环境（2026-10-18 起后端依赖含 sqlcipher3，根 .venv 是标准安装位）
    const rootVenv = path.join(__dirname, '..', '.venv', 'Scripts', 'python.exe');
    if (fs.existsSync(rootVenv)) return rootVenv;
    // 兼容旧的后端虚拟环境
    const venv = path.join(__dirname, '..', 'backend', '.venv', 'Scripts', 'python.exe');
    if (fs.existsSync(venv)) return venv;
    return 'python';
}

function getBackendPath() {
    const embedded = path.join(process.resourcesPath, 'backend', 'main.py');
    if (fs.existsSync(embedded)) return embedded;
    return path.join(__dirname, '..', 'backend', 'main.py');
}

// N26 端口占用识别：spawn 前按后端同款 bind 参数试绑探测（127.0.0.1:port，与
// backend/main.py 启动段 uvicorn host/port 一致）。绑上立即关——探测到 spawn 之间
// 端口被第三方抢走的竞态窗口仍由后端自身 bind 失败兜底（走既有退避通道）；任何
// bind 失败一律按"被占"处理（EACCES 等罕见错误下横幅文案方向也正确）
function probePortFree(port) {
    return new Promise((resolve) => {
        const probe = net.createServer();
        probe.once('error', () => resolve(false));
        probe.once('listening', () => probe.close(() => resolve(true)));
        probe.listen(port, '127.0.0.1');
    });
}

// N26 横幅：复用已登记的 error 协议消息（protocol.js s2c {code,message}）——chat.js
// 的 error 分支会把 payload.message 打进横幅，code 不在 GAME_PANEL_ERROR_CODES 清单
// 内故由主聊天消化。刻意不走 python-crashed 通道：那里渲染成"异常退出/正在重启"，
// 与"根本没拉起、也不应自动重试"的事实相反。探测毫秒级完成，可能早于渲染层注册
// ws-message 监听（首帧未加载完）→ 等 did-finish-load 再投递，横幅不丢
function notifyPortBusy(port) {
    const message = `端口 ${port} 被其他程序占用，请关闭占用程序或修改配置`;
    console.error(`[lifecycle] ${message}`);
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const send = () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.webContents.send('ws-message',
                { type: 'error', payload: { code: 'backend_port_in_use', message } });
        }
    };
    if (mainWindow.webContents.isLoading()) {
        mainWindow.webContents.once('did-finish-load', send);
    } else {
        send();
    }
}

async function startPython() {
    if (pythonProcess || pythonStarting) return;
    // 退避窗口闸门（N25 打回2）：handleBackendGone 已安排到点重启，窗口期内
    // WS 每 ~2s 重连失败的 error 兜底不得绕过退避提前 startPython——否则崩溃
    // 循环实际每 2~5s 疯狂重启，退避节奏/终态横幅文案/日志全被冲垮。首次启动
    // （nextRestartAt=0）与到点后的定时器调用不受影响
    if (Date.now() < nextRestartAt) return;
    pythonStarting = true;
    killOrphanBackend(); // 上次崩溃遗留的孤儿后端（占着 8765 会让新实例"假活"）

    // N26：端口被占不一定=其他程序——上面 killOrphanBackend 的 process.kill
    // （Windows 即 TerminateProcess）异步生效，孤儿端口释放有延迟，杀完立即试绑
    // 会把自家孤儿误判成外部占用（评审打回1 实测 10 轮 9 轮 EADDRINUSE）。
    // 故短轮询复测：250ms 间隔、3s 窗口，窗口内端口释放（快则首轮即过，零等待）
    // 就继续 spawn；窗口后仍被占才是真·外部占用（手动另起的后端/无关软件。此前
    // 零识别：uvicorn EADDRINUSE 退出 → handleBackendGone 进"崩溃→退避重启"
    // 无限循环，用户只看到"连接后端中"）→ 横幅明示 + 就地停下（不 spawn、不排
    // 重启、不增退避计数），用户关掉占用程序或改 AIGIRL_PORT 后重开应用即可。
    // 若占用发生在已起后端之后（崩溃后端口被顶），下次退避到点的重试与 WS error
    // 兜底（~2s）都会在这里被拦下并重发同一横幅（替换式单横幅，无堆叠），循环
    // 终止；轮询全程 pythonStarting=true，防 WS error 兜底重入并发探测
    const portFreeDeadline = Date.now() + 3000;
    let portFree = await probePortFree(BACKEND_PORT);
    while (!portFree && Date.now() < portFreeDeadline) {
        await new Promise((r) => setTimeout(r, 250));
        portFree = await probePortFree(BACKEND_PORT);
    }
    if (!portFree) {
        pythonStarting = false;
        notifyPortBusy(BACKEND_PORT);
        return;
    }

    const pythonPath = getPythonPath();
    const backendPath = getBackendPath();
    const dataDir = path.join(app.getPath('userData'), 'data');

    if (!fs.existsSync(dataDir)) {
        fs.mkdirSync(dataDir, { recursive: true });
    }

    console.log(`Starting Python: ${pythonPath} ${backendPath}`);

    pythonProcess = spawn(pythonPath, [backendPath], {
        cwd: path.dirname(backendPath),
        env: { ...process.env, DATA_DIR: dataDir, AIGIRL_TOKEN: AUTH_TOKEN, AIGIRL_PORT: BACKEND_PORT },
        windowsHide: true, // 不闪控制台窗口（重构方案 0.10）
    });
    try {
        fs.writeFileSync(path.join(app.getPath('userData'), 'backend.pid'),
            String(pythonProcess.pid));
    } catch { /* pidfile 仅用于孤儿清理，写失败不影响启动 */ }

    // 后端异常退出的统一收口：横幅 + 指数退避重启。error 与 close 共用，
    // gone 防双报（spawn 失败时 error 之后 close 仍可能补发一次，Node 文档
    // 明确要求同听两事件时防 handler 重复触发）
    let gone = false;
    const handleBackendGone = (code) => {
        if (gone) return;
        gone = true;
        console.log(`Python exited with code ${code}`);
        pythonProcess = null;
        pythonStarting = false;
        if (mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.webContents.send('python-crashed', code);
        }
        // 后端意外死亡 → 指数退避重启（3/6/12/24s 递增，连续第 5 次起直取 60s
        // 封顶并持续重试、无终态放弃——崩溃真相在日志里，排障入口由 N25 横幅给
        // 路径；60s 封顶与渲染层连溃 5 次的终态横幅在同一次崩溃生效，打回3 对齐。
        // READY 后归零。应用退出流程中 isQuitting 会跳过）
        if (!app.isQuitting && !pythonStarting) {
            restartAttempts++;
            const delay = restartAttempts >= 5 ? 60000 : 3000 * Math.pow(2, restartAttempts - 1);
            nextRestartAt = Date.now() + delay; // WS error 兜底在到点前会被 startPython 闸门挡住
            setTimeout(() => {
                if (!app.isQuitting && !pythonProcess) {
                    console.log(`[lifecycle] backend died, restarting (attempt ${restartAttempts}, in ${delay}ms)...`);
                    startPython();
                }
            }, delay);
        }
    };

    pythonProcess.stdout.on('data', (data) => {
        const text = data.toString().trim();
        console.log(`[Python] ${text}`);
        if (text.includes('READY')) {
            pythonStarting = false;
            restartAttempts = 0; // 起来了：重置退避计数
            nextRestartAt = 0;   // 退避闸门同步复位（N25 打回2）
            connectWS();
        }
    });

    pythonProcess.stderr.on('data', (data) => {
        console.error(`[Python Error] ${data.toString().trim()}`);
    });

    // 机器上没有 Python（embedded/venv/系统 PATH 全落空）时 spawn 抛 ENOENT：
    // 不挂 error 监听，Node 按"未捕获 error 事件"直接崩掉 Electron 主进程
    // （exit=1，连 python-crashed 横幅都出不来）。转上方统一收口，与 close 同口径
    pythonProcess.on('error', (err) => {
        console.error(`[lifecycle] backend spawn failed: ${err.message}`);
        handleBackendGone(null);
    });

    pythonProcess.on('close', (code) => handleBackendGone(code));
}

function stopPython() {
    if (pythonProcess) {
        pythonProcess.kill();
        pythonProcess = null;
    }
}

// 上次 Electron 被强杀/崩溃时后端进程会残留（stopPython 依赖 before-quit，
// 任务管理器杀主进程不触发）：按 pidfile 清理，且仅当该 PID 仍是 python 才杀。
function killOrphanBackend() {
    const pidFile = path.join(app.getPath('userData'), 'backend.pid');
    try {
        const pid = parseInt(fs.readFileSync(pidFile, 'utf8').trim(), 10);
        fs.unlinkSync(pidFile);
        if (!Number.isInteger(pid) || pid <= 0) return;
        const out = require('child_process')
            .execSync(`tasklist /FI "PID eq ${pid}" /FO CSV /NH`, { encoding: 'utf8' });
        if (/python/i.test(out)) {
            process.kill(pid);
            console.log(`[lifecycle] killed orphan backend pid=${pid}`);
        }
    } catch { /* 无 pidfile / 进程已退出 / 非 Windows：无事可做 */ }
}

// ============================================================
// WebSocket
// ============================================================

function connectWS() {
    // OPEN/CONNECTING 都算"在途"：后端重启窗口期 READY 先到、旧连接 close 后到时，
    // 只挡 OPEN 会再开第二条连接 → 双 OPEN、chat_chunk 双份投递（2026-09-10 修复）
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;

    // 替换旧 socket 前先解绑其全部事件处理并关闭：旧连接若之后才握手成功/超时关闭，
    // 也不会再触发 open 补发或 close 重连定时器，防止旧连接"复活"后双推（2026-09-10）
    if (ws) {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onclose = null;
        ws.onerror = null;
        try { ws.close(); } catch { /* 已死连接 */ }
    }

    ws = new WebSocket(`ws://localhost:${BACKEND_PORT}/ws?token=${AUTH_TOKEN}`);

    ws.on('open', () => {
        console.log('WebSocket connected');
        clearTimeout(reconnectTimer);
        notifyWindows('ws-status', 'connected');
        // 补发断线期间暂存的聊天/游戏消息（3.3.10；FIFO，上限内不淹没）
        while (wsQueue.length && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify(wsQueue.shift()));
        }
        // 开机自启接线：设置面板开关（system.start_with_windows）保存后主进程生效
        sendWS({ type: 'get_settings', payload: {} });
    });

    ws.on('message', (data) => {
        try {
            const msg = JSON.parse(data.toString());
            notifyWindows('ws-message', msg);
            // 主动通知（04 章/A 详设 PA-9）：主进程常驻收 WS，不依赖渲染进程存活
            if (msg.type === 'proactive_push') showProactiveNotification(msg.payload || {});
            if (msg.type === 'settings') syncAutoLaunch(msg.payload);
            // 邀约接受（2026-09-10 游戏批）：开/聚焦游戏窗直达她约的那桌
            if (msg.type === 'open_game') openGameWindow({ game: (msg.payload || {}).game });
        } catch (e) {
            console.error('Failed to parse WS message:', e);
        }
    });

    ws.on('close', () => {
        console.log('WebSocket disconnected');
        notifyWindows('ws-status', 'disconnected');
        reconnectTimer = setTimeout(connectWS, 2000);
    });

    ws.on('error', (err) => {
        console.error('WebSocket error:', err.message);
        // NO_SPAWN_BACKEND 时后端由启动脚本管理，不自行拉起，避免双开端口冲突；
        // isQuitting 与退避定时器同口径（退出流程不复活后端）；退避窗口内的提前
        // 拉起由 startPython 开头的 nextRestartAt 闸门统一拒绝（N25 打回2）
        if (!app.isQuitting && !process.env.NO_SPAWN_BACKEND && !pythonProcess && !pythonStarting) {
            startPython();
        }
    });
}

const wsQueue = []; // 断线暂存（重构方案 3.3.10）：聊天/游戏类出站消息恢复后补发
const WS_QUEUE_RE = /^(chat$|game_)/;

function sendWS(data) {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(data));
        return true;
    }
    // 断线期间的聊天/游戏动作进队列（上限 50 条），重连后 FIFO 补发；其余类型照旧丢弃
    if (data && WS_QUEUE_RE.test(data.type || '')) {
        if (wsQueue.length >= 50) wsQueue.shift();
        wsQueue.push(data);
    }
    return false;
}

// 开机自启（09 需求：此前开关只写配置未生效）——以后端 config 为准，随每次 settings 推送同步
function syncAutoLaunch(settings) {
    try {
        if (!app.isPackaged && !process.env.AI_GIRL_SET_LAUNCH) return; // 开发期不写登录项
        const want = !!(settings && settings.system && settings.system.start_with_windows);
        const current = app.getLoginItemSettings().openAtLogin;
        if (want !== current) {
            app.setLoginItemSettings({ openAtLogin: want, openAsHidden: true, args: ['--hidden'] });
            console.log('Login item updated:', want);
        }
    } catch (e) {
        console.error('syncAutoLaunch failed:', e);
    }
}

function notifyWindows(channel, data) {
    // 广播到所有窗口（主窗口 + 游戏窗口），各窗口按消息类型自行路由
    for (const win of BrowserWindow.getAllWindows()) {
        if (!win.isDestroyed()) {
            win.webContents.send(channel, data);
        }
    }
}

// ============================================================
// 系统通知（04 章 / A 详设 §2.6/§2.7）
// ============================================================
const shownNotifKeys = new Set(); // notif_key 幂等：同一条主动绝不弹两次

function showProactiveNotification(p) {
    const key = p.notif_key || '';
    if (key) {
        if (shownNotifKeys.has(key)) return;
        shownNotifKeys.add(key);
        if (shownNotifKeys.size > 200) {
            shownNotifKeys.delete(shownNotifKeys.values().next().value);
        }
    }
    // 主窗正聚焦时聊天区气泡已足够，不重复弹系统通知
    if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() && mainWindow.isFocused()) return;
    if (!Notification.isSupported()) return;
    const n = new Notification({
        title: p.title || '可栗',
        body: p.body || '',
        icon: path.join(__dirname, 'assets', 'icon.png'),
        silent: false,
    });
    n.on('click', () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
            mainWindow.show();
            mainWindow.focus();
        }
    });
    n.show();
}

// 心跳
setInterval(() => sendWS({ type: 'ping', payload: {} }), 10000);

// ============================================================
// 窗口管理
// ============================================================

// 渲染层上报主题 → 同步 Windows 标题栏覆盖色与窗口底色（§3.4 标题栏随主题）。
// 顶层注册一次：主窗在 mac 上可能被重建，重复 handle 会抛「second handler」。
ipcMain.handle('set-window-theme', (_e, payload) => {
    if (!mainWindow || mainWindow.isDestroyed()) return false;
    if (process.platform !== 'win32') return false;
    const p = payload || {};
    if (typeof p.symbolColor === 'string') {
        try { mainWindow.setTitleBarOverlay({ color: '#00000000', symbolColor: p.symbolColor, height: 44 }); } catch { /* 旧系统不支持 */ }
    }
    if (typeof p.backgroundColor === 'string') {
        try { mainWindow.setBackgroundColor(p.backgroundColor); } catch { /* 忽略 */ }
    }
    return true;
});

// ============================================================
// 主窗口尺寸记忆（2026-10-14 用户需求：记住前端窗口大小，下次打开不再是
// 默认大小）。落盘 userData/window-state.json（与 backend.pid 同目录，纯前端
// chrome，不进后端 config——走 WS 存后端是绕路）。resize/move 500ms 防抖写，
// close 即时刷一次；最大化只记旗标（还原时 maximize，bounds 以显示器为准）。
// 读档全校验：坏文件/无文件/换显示器后看不见→回默认 480×780；读写全
// try/catch，状态文件永不影响主流程。游戏窗不动（尺寸按屏自适应 G0 DG-8）。
// ============================================================
// 主窗尺寸（HIG §3.1：默认 1080×720，最小 820×560）
const MAIN_DEFAULT_SIZE = { width: 1080, height: 720 };
const MAIN_MIN_SIZE = { width: 820, height: 560 };
const WIN_STATE_FILE = 'window-state.json';
let winStateSaveTimer = null;

function getWinStatePath() {
    try {
        return path.join(app.getPath('userData'), WIN_STATE_FILE);
    } catch { return null; }
}

function clampInt(v, lo, hi, fallback) {
    const n = Number(v);
    if (!Number.isFinite(n)) return fallback;
    return Math.max(lo, Math.min(hi, Math.round(n)));
}

function boundsOnAnyDisplay(b) {
    try {
        return screen.getAllDisplays().some((d) => {
            const a = d.workArea;
            return b.x < a.x + a.width && b.x + b.width > a.x &&
                b.y < a.y + a.height && b.y + b.height > a.y;
        });
    } catch { return true; } // screen 不可用时不丢位置
}

function loadMainWindowState() {
    const p = getWinStatePath();
    if (!p) return null;
    try {
        const raw = JSON.parse(fs.readFileSync(p, 'utf8'));
        if (!raw || typeof raw !== 'object') return null;
        const wa = screen.getPrimaryDisplay().workAreaSize;
        const width = clampInt(raw.width, MAIN_MIN_SIZE.width, wa.width, MAIN_DEFAULT_SIZE.width);
        const height = clampInt(raw.height, MAIN_MIN_SIZE.height, wa.height, MAIN_DEFAULT_SIZE.height);
        const state = { width, height, isMaximized: raw.isMaximized === true };
        if (Number.isFinite(Number(raw.x)) && Number.isFinite(Number(raw.y))) {
            const b = { x: Math.round(Number(raw.x)), y: Math.round(Number(raw.y)), width, height };
            if (boundsOnAnyDisplay(b)) { state.x = b.x; state.y = b.y; }
        }
        // 2026-12-07：旧档是 480 宽的窄窗，min 820 把它顶宽后 x+width 会越出屏幕右缘，
        // 覆盖式标题栏的系统按钮（最小化/最大化/关闭）被裁掉——这里按当前显示器工作区
        // 把窗口整体拉回屏幕内（先保宽高，再挪 x/y）。
        if (Number.isInteger(state.x) && Number.isInteger(state.y)) {
            const area = screen.getDisplayMatching({
                x: state.x, y: state.y, width: state.width, height: state.height,
            }).workArea;
            if (state.x + state.width > area.x + area.width) {
                state.x = Math.max(area.x, area.x + area.width - state.width);
            }
            if (state.y + state.height > area.y + area.height) {
                state.y = Math.max(area.y, area.y + area.height - state.height);
            }
            if (state.x < area.x) state.x = area.x;
            if (state.y < area.y) state.y = area.y;
        }
        return state;
    } catch { return null; } // 无文件/坏文件/读屏失败一律默认尺寸
}

function writeMainWindowState(state) {
    const p = getWinStatePath();
    if (!p || !state) return;
    try {
        fs.writeFileSync(p, JSON.stringify(state));
    } catch { /* 状态文件写失败不影响主流程 */ }
}

function trackMainWindowState(win) {
    const snapshot = () => {
        if (win.isDestroyed()) return;
        if (win.isFullScreen()) return;
        if (win.isMaximized()) {
            writeMainWindowState({ isMaximized: true }); // 只记旗标
            return;
        }
        const b = win.getBounds();
        writeMainWindowState({ x: b.x, y: b.y, width: b.width, height: b.height, isMaximized: false });
    };
    const debounced = () => {
        clearTimeout(winStateSaveTimer);
        winStateSaveTimer = setTimeout(snapshot, 500);
    };
    win.on('resize', debounced);
    win.on('move', debounced);
    win.on('close', () => { clearTimeout(winStateSaveTimer); snapshot(); });
}

function createMainWindow() {
    const saved = loadMainWindowState();
    const isWin = process.platform === 'win32';
    // Windows 11 (build ≥ 22000) 支持 Mica 系统材质；其余回落与 --bg-window 同值纯色
    let winBuild = 0;
    try { winBuild = Number(String(process.getSystemVersion()).split('.')[2] || 0); } catch { /* 拿不到按纯色 */ }
    const useMica = isWin && winBuild >= 22000;
    const chrome = {
        // §3.1 窗口参数：无边框 + 44 高覆盖式标题栏（Win）/ 内嵌红绿灯（mac）
        titleBarStyle: 'hidden',
        backgroundColor: isWin ? '#ECECEC' : '#00000000',
        show: false,
    };
    if (isWin) {
        chrome.titleBarOverlay = { color: '#00000000', symbolColor: '#6E6E73', height: 44 };
        if (useMica) chrome.backgroundMaterial = 'mica';
    } else {
        chrome.trafficLightPosition = { x: 14, y: 14 };
        chrome.vibrancy = 'under-window';
        chrome.visualEffectState = 'active';
    }
    const opts = {
        width: (saved && saved.width) || MAIN_DEFAULT_SIZE.width,
        height: (saved && saved.height) || MAIN_DEFAULT_SIZE.height,
        minWidth: MAIN_MIN_SIZE.width,
        minHeight: MAIN_MIN_SIZE.height,
        title: '可栗',
        icon: path.join(__dirname, 'assets', 'icon.png'),
        ...chrome,
        webPreferences: {
            preload: path.join(__dirname, 'preload.js'),
            contextIsolation: true,
            nodeIntegration: false,
        }
    };
    if (saved && Number.isInteger(saved.x) && Number.isInteger(saved.y)) {
        opts.x = saved.x;
        opts.y = saved.y;
    }
    mainWindow = new BrowserWindow(opts);
    if (saved && saved.isMaximized) mainWindow.maximize();
    trackMainWindowState(mainWindow);

    // §3.1:show:false + ready-to-show 再亮，杜绝白屏闪烁
    mainWindow.once('ready-to-show', () => mainWindow && mainWindow.show());

    // 渲染层上报主题 → 主进程同步标题栏覆盖色与背景（§3.4 标题栏随主题）
    mainWindow.webContents.on('did-finish-load', () => {
        mainWindow.webContents.send('win-chrome', {
            platform: process.platform,
            material: useMica ? 'mica' : 'solid',
            controlsWidth: isWin ? 138 : 0,
        });
    });

    mainWindow.loadFile(path.join(__dirname, 'renderer', 'index.html'));

    // 关闭主窗口 = 退出整个应用（连后端一起停，不残留进程；2026-09-07 用户定案）
    mainWindow.on('closed', () => {
        if (mainWindow) mainWindow = null;
        app.quit();
    });
}

function openSettings(panelId) {
    // 设置内嵌于主窗口：显示主窗口并切到设置视图（可带面板定位）
    if (!mainWindow || mainWindow.isDestroyed()) {
        createMainWindow();
    }
    mainWindow.show();
    mainWindow.webContents.send('show-view', panelId || 'settings');
}

// ============================================================
// 游戏窗口（独立窗口，单例；关窗=离桌，对局在后端保留可恢复）
// ============================================================

function openGameWindow(opts) {
    const game = (opts && typeof opts === 'object' && opts.game) || null;
    if (gameWindow && !gameWindow.isDestroyed()) {
        gameWindow.show();
        gameWindow.focus();
        // 已开着：把邀约转发给游戏窗自行进桌（查询串只在新窗时生效）
        if (game) gameWindow.webContents.send('ws-message', { type: 'open_game', payload: { game } });
        return;
    }
    // G0 DG-8（2026-09-14 修订：屏幕自适应）：壳内容按 1440×900 设计，窗口按 16:10
    // 等比开到屏幕工作区的 90%（上限 1440×900，下限 960×600），让内容缩放尽量接近 1:1——
    // 此前固定 960×640 把内容压到 67%：1px 描边变 0.67px 出锯齿、13px 中文实际渲染不到
    // 9px 糊成泥，是"从大厅到游戏内全元素发脏"的根因（台账 P74）。
    // useContentSize 让内容区精确等于 16:10 → Godot aspect=keep 无黑边；最小 860×600 保留
    const wa = screen.getPrimaryDisplay().workAreaSize;
    const gwWidth = Math.max(960, Math.min(
        1440, Math.floor(wa.width * 0.9), Math.floor(wa.height * 0.9 * 1.6)));
    const gwHeight = Math.round(gwWidth / 1.6);
    gameWindow = new BrowserWindow({
        width: gwWidth,
        height: gwHeight,
        useContentSize: true,
        minWidth: 860,
        minHeight: 600,
        title: '游戏大厅 · 和她玩一把',
        icon: path.join(__dirname, 'assets', 'icon.png'),
        webPreferences: {
            preload: path.join(__dirname, 'preload.js'),
            contextIsolation: true,
            nodeIntegration: false,
            // 沙箱保持默认开启（2026-09-09 体检：preload 仅用 contextBridge/ipcRenderer，
            // 沙箱 preload 原生支持，旧注释"sandbox 仅因 preload 需要"已过期）。
            // webSecurity 也保持默认开启（重构方案 0.4）；
            // 媒体资源跨源读取由后端 /images、/godot 的 CORS 头放行
        }
    });
    // 批G（2026-09-24）：api=后端端口一并入查询串（宿主 godotIframeSrc 拼壳 iframe
    // 地址用）。默认 8765 与原硬编码默认一致零行为差；AIGIRL_PORT 隔离实例
    // （冒烟/联调）靠它把游戏窗壳 iframe 指向隔离后端。
    const query = { token: AUTH_TOKEN, api: BACKEND_PORT };
    if (game) query.game = game;         // 邀约直达牌桌（window.js/壳 main.gd 读）
    gameWindow.loadFile(path.join(__dirname, 'renderer', 'game', 'window.html'),
        { query });
    // 渲染进程错误转发到主进程 stdout（诊断 file:// 环境问题）
    gameWindow.webContents.on('console-message', (_e, level, message, line, sourceId) => {
        console.log(`[GameWin:${sourceId.split('/').pop()}:${line}]`, message);
    });
    gameWindow.on('closed', () => { gameWindow = null; });
}

// ============================================================
// 托盘
// ============================================================

function createTray() {
    const iconPath = path.join(__dirname, 'assets', 'icon.png');
    if (!fs.existsSync(iconPath)) return;

    tray = new Tray(iconPath);
    tray.setToolTip('可栗');
    tray.setContextMenu(Menu.buildFromTemplate([
        {
            label: '打开可栗',
            click: () => mainWindow ? mainWindow.show() : createMainWindow()
        },
        {
            // 硬约束 7：反思由这个按钮触发（M 详设 §1.7，非"立即反思一次"）
            label: '看看她在干嘛',
            click: () => {
                sendWS({ type: 'proactive_reflect', payload: {} });
                if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
                else createMainWindow();
            }
        },
        { type: 'separator' },
        {
            // 免打扰三态（A 详设 DA-2），实际状态在后端 settings 持久化
            label: '免打扰',
            submenu: [
                { label: '暂停 1 小时', click: () => sendWS({ type: 'proactive_dnd', payload: { mode: '1h' } }) },
                { label: '暂停到今天结束', click: () => sendWS({ type: 'proactive_dnd', payload: { mode: 'today' } }) },
                { label: '直到我恢复', click: () => sendWS({ type: 'proactive_dnd', payload: { mode: 'manual' } }) },
                { label: '恢复主动', click: () => sendWS({ type: 'proactive_dnd', payload: { mode: 'off' } }) },
            ]
        },
        { label: '设置', click: () => openSettings() },
        { type: 'separator' },
        {
            label: '退出',
            click: () => { stopPython(); app.quit(); }
        }
    ]));

    tray.on('click', () => {
        if (mainWindow && mainWindow.isVisible()) {
            mainWindow.hide();
        } else if (mainWindow) {
            mainWindow.show();
        }
    });
}

// ============================================================
// IPC（请求经 WS 转发后端；新增能力在此注册）
// ============================================================
// 通用透传：渲染层新消息类型可直接 sendWS(type, payload)，不必每类加 IPC 通道。
// 下面保留的具名通道是历史接口，渲染层仍在用；新代码统一走 sendWS。
ipcMain.handle('ws-send', (_e, type, payload) => sendWS({ type, payload }));

ipcMain.handle('send-chat', (_e, msg, images) => sendWS({ type: 'chat', payload: { message: msg, images: images || [] } }));
ipcMain.handle('get-settings', () => sendWS({ type: 'get_settings', payload: {} }));
ipcMain.handle('save-settings', (_e, s) => sendWS({ type: 'save_settings', payload: s }));
ipcMain.handle('save-config-key', (_e, path, value) => sendWS({ type: 'save_config_key', payload: { path, value } }));
ipcMain.handle('get-stats', () => sendWS({ type: 'get_stats', payload: {} }));
ipcMain.handle('get-usage', (_e, p) => sendWS({ type: 'get_usage', payload: p || {} }));
ipcMain.handle('search-messages', (_e, q) => sendWS({ type: 'search_messages', payload: { query: q } }));
ipcMain.handle('load-messages', (_e, beforeId, aroundId) => sendWS({ type: 'load_messages', payload: { before_id: beforeId, around_id: aroundId || null } }));

// 角色（单角色：读取/编辑/还原默认）
ipcMain.handle('get-persona', () => sendWS({ type: 'get_persona', payload: {} }));
ipcMain.handle('update-persona', (_e, fields) => sendWS({ type: 'update_persona', payload: fields }));
ipcMain.handle('reset-persona', () => sendWS({ type: 'reset_persona', payload: {} }));
ipcMain.handle('set-persona-default', () => sendWS({ type: 'set_persona_default', payload: {} }));

// 预设（她的性格）
ipcMain.handle('get-presets', () => sendWS({ type: 'get_presets', payload: {} }));
ipcMain.handle('apply-preset', (_e, id) => sendWS({ type: 'apply_preset', payload: { id } }));
ipcMain.handle('save-preset-params', (_e, params) => sendWS({ type: 'save_preset_params', payload: { params } }));
ipcMain.handle('save-preset-segments', (_e, overrides) => sendWS({ type: 'save_preset_segments', payload: { overrides } }));

// 记忆 / 事件
ipcMain.handle('get-memories', () => sendWS({ type: 'get_memories', payload: {} }));
ipcMain.handle('get-events', () => sendWS({ type: 'get_events', payload: {} }));

ipcMain.handle('open-settings', (_e, panelId) => openSettings(panelId));

// 目录选择（2026-12-12 批A）：设置页「选择文件夹」按钮的唯一入口。
// 只允许主窗口调用（e.sender 必须是 mainWindow.webContents；游戏窗/其它窗口一律 null）；
// 返回所选绝对路径，用户取消返回 null（调用方不覆盖已填值）
ipcMain.handle('pick-directory', async (e) => {
    if (!mainWindow || mainWindow.isDestroyed()) return null;
    if (!e || e.sender !== mainWindow.webContents) return null;
    const res = await dialog.showOpenDialog(mainWindow, {
        title: '选择文件夹',
        properties: ['openDirectory', 'createDirectory'],
    });
    if (!res || res.canceled) return null;
    const picked = Array.isArray(res.filePaths) ? res.filePaths[0] : null;
    return picked || null;
});

// 收藏与历史（需求 1.4/1.5）
ipcMain.handle('toggle-bookmark', (_e, messageId, bookmarked) => sendWS({ type: 'toggle_bookmark', payload: { message_id: messageId, bookmarked } }));
ipcMain.handle('get-bookmarks', (_e, query, source) => sendWS({ type: 'get_bookmarks', payload: { query: query || '', source: source || 'all' } }));

// 游戏（21点，需求 06）
ipcMain.handle('open-game-window', () => openGameWindow());
ipcMain.handle('game-start', (_e, gameType) => sendWS({ type: 'game_start', payload: { game_type: gameType } }));
ipcMain.handle('game-bet', (_e, amount) => sendWS({ type: 'game_bet', payload: { amount } }));
ipcMain.handle('game-action', (_e, action) => sendWS({ type: 'game_action', payload: { action } }));
ipcMain.handle('get-game-state', () => sendWS({ type: 'get_game_state', payload: {} }));
ipcMain.handle('game-abandon', () => sendWS({ type: 'game_abandon', payload: {} }));

// 模型面板（2026-09-10）：按卡连通测试 / 拉模型列表 / 模型设置预设
ipcMain.handle('test-model', (_e, payload) => sendWS({ type: 'test_model', payload: payload || {} }));
ipcMain.handle('list-models', (_e, payload) => sendWS({ type: 'list_models', payload: payload || {} }));
ipcMain.handle('save-model-preset', (_e, name) => sendWS({ type: 'save_model_preset', payload: { name } }));
ipcMain.handle('apply-model-preset', (_e, name) => sendWS({ type: 'apply_model_preset', payload: { name } }));
ipcMain.handle('delete-model-preset', (_e, name) => sendWS({ type: 'delete_model_preset', payload: { name } }));

// 界面缩放档位（批C5）：外观面板 90%/100%/115% 三档。e.sender 即发起窗口的 WebContents
// （设置视图内嵌主窗，实际只有主窗一个 webContents 在用）；因子钳制 0.6~1.8，
// 非法值返回 false 不动缩放
ipcMain.handle('set-zoom', (e, factor) => {
    const f = Number(factor); if (!f || f < 0.6 || f > 1.8) return false;
    e.sender.setZoomFactor(f); return true;
});

// ============================================================
// 生命周期
// ============================================================

// 单实例锁（2026-09-09 体检）：双开会双拉后端抢 8765 端口 + 双托盘
if (!app.requestSingleInstanceLock()) {
    app.quit();
} else {
    app.on('second-instance', () => {
        if (mainWindow) {
            if (mainWindow.isMinimized()) mainWindow.restore();
            mainWindow.focus();
        }
    });

    app.whenReady().then(() => {
        Menu.setApplicationMenu(null); // 去掉 File/Edit/View 等英文默认菜单
        createMainWindow();
        createTray();
        // 由启动脚本(启动.bat)单独拉起后端时，用 NO_SPAWN_BACKEND 跳过自启，避免双开后端端口冲突
        if (process.env.NO_SPAWN_BACKEND) {
            connectWS(); // 后端外部拉起时也要主动连接，否则 WS 永远不建立
        } else {
            startPython();
        }
    });
}

app.on('window-all-closed', () => {
    app.quit();   // 关掉全部窗口 = 退出服务（不残留后台进程）
});

// 聊天气泡里的链接（搜索来源/读原文等）一律走系统浏览器，不让窗口内跳转。
// 其余 scheme 默认拒绝（重构方案 0.4 收口）：仅放行图片点击查看用的 data:image
app.on('web-contents-created', (_e, contents) => {
    contents.setWindowOpenHandler(({ url }) => {
        if (/^https?:\/\//i.test(url)) {
            shell.openExternal(url);
            return { action: 'deny' };
        }
        if (/^data:image\//i.test(url)) {
            return { action: 'allow' }; // 消息图片点击放大（chat.js window.open(dataURL)）
        }
        return { action: 'deny' };
    });
    contents.on('will-navigate', (e, url) => {
        e.preventDefault(); // file:// 等窗口内跳转一律拦下；http(s) 交系统浏览器
        if (/^https?:\/\//i.test(url)) {
            shell.openExternal(url);
        }
    });
});

app.on('before-quit', () => {
    app.isQuitting = true;
    stopPython();
});

app.on('activate', () => {
    if (mainWindow) mainWindow.show();
    else createMainWindow();
});

// 导出纯逻辑供 node 单测（Electron 主入口行为不变）
try {
    module.exports = {
        loadMainWindowState, writeMainWindowState, trackMainWindowState,
        createMainWindow, clampInt, boundsOnAnyDisplay,
        MAIN_DEFAULT_SIZE, MAIN_MIN_SIZE,
    };
} catch { /* 非 CommonJS 环境忽略 */ }