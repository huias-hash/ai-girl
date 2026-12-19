/* ============================================================
   mock-api.js —— 浏览器预览用假后端
   仅在 window.electronAPI 不存在（非 Electron 环境）时注入。
   让 settings.html / index.html 可以直接用浏览器打开预览。
   ============================================================ */

(function () {
  if (window.electronAPI) return; // Electron 环境，什么都不做

  console.info('[mock-api] 未检测到 Electron，注入假后端用于界面预览');
  window.__MOCK_API__ = true;   // window.js 借此区分真 Electron 与预览（Godot 大厅只在真环境默认开）

  const listeners = { message: [], status: [], crash: [] };
  const emit = (msg) => {
    if (window.Protocol) Protocol.guard(msg, 's2c');   // 3.3.9：预览环境即时暴露协议漂移
    listeners.message.forEach((cb) => cb(msg));
  };

  const settings = {
    models: {
      chat: {
        provider: 'deepseek',
        model: 'deepseek-chat',
        api_key: '',
        url: '',
        params: { temperature: 0.8, top_p: 0.9, max_tokens: 2048 },
      },
      memory: { provider: 'deepseek', model: '', url: '' },
      embedding: { provider: 'keyword', model: '', url: '' },
      presets: [],
    },
    system: { close_to_tray: true, start_with_windows: false, history_limit: 20 },
    moments: { enabled: true, game_moment: true, judge: true, share_daily_limit: 1 },
    // N5 搜索确认档（2026-10-06 面板冒烟补）：search.js init 读 settings.search.confirm_mode
    search: { enabled: true, confirm_mode: 'once', intent_timeout: 6.0, intent_history: 8,
              // 桌面默认链（config.py 同款；刻意不含 ddgs_news——面板要能把它追加到末尾）
              provider_order: ['deepseek', 'searxng', 'ddgs', 'ddg_html', 'bing_html',
                               'baidu_html', 'bing_api'],
              providers: {
                ddgs: { enabled: true, backend: 'yahoo,duckduckgo', proxy: '' },
                // 密钥脱敏样例（高级配置面板：api_key 叶只读展示「已配置」）
                bing_api: { enabled: false, api_key: '', has_api_key: true },
                // 2026-12-10 DeepSeek 搜索源（同样只给 has_api_key，不给明文）
                deepseek: { enabled: false, api_key: '', has_api_key: true,
                            count: 10, need_content: false, fetch_url: '' },
                // 2026-12-12 批A 本机托管卡：目录与端口/启动方式（真快照同结构）
                searxng: { enabled: false, url: '', dir: '', port: 8888,
                           start_mode: 'cold', idle_shutdown_s: 600 },
              } },
    // 分卡代理开关（2026-10-11）：model.js fill 读 settings.network.*_via_proxy
    network: { chat_via_proxy: false, memory_via_proxy: false, embedding_via_proxy: false },
    // 高级配置面板（2026-10-17）预览/冒烟样例：真快照为全量 config（与
    // config.json 同构脱敏）；这里挑代表性节覆盖五类控件（bool/int/float/str/
    // list/dict 递归/密钥只读）与拒收分支
    memory: { retrieve: { top_k: 5, alpha: 0.3, beta: 0.7 },
              decay: { enabled: true, step: 0.05 } },
    chat: { jailbreak: true },
    thought: { enabled: true },
    // 提示词模板（2026-12-12 批A3）：阈值/开关在 config 里，正文在 data/prompts/*.md
    prompt: { long_dialog: { enabled: true, threshold: 12 } },
    stickers: { auto_collect: true,
                dedup: { dhash_threshold: 10, dhash_gray: 16, phash_threshold: 8 } },
    economy: { daily_allowance: 20, her_daily_allowance: 10 },
    emotion: { judge_timeout_s: 20.0,
               drift: { enabled: true,
                        game_result: { win: { happiness: 0.10, playfulness: 0.05 } } } },
    proactive: { enabled: true, interval_min: 15, initial_delay_sec: 90,
                 invite_games: ['blackjack', 'cardbattle', 'match3', 'pachinko', 'fishing'],
                 invite_cooldown_s: 600 },
    // 2026-12-12 批C 语音识别面板：真快照同结构（api_key 已脱敏为 "" + has_api_key）
    voice: { enabled: true, engine: 'auto', max_input_s: 60, max_bytes: 2_500_000,
             asr: {
               base_url: 'https://api.siliconflow.cn/v1', api_key: '', has_api_key: true,
               api_key_env: 'DEEPSEEK_API_KEY', model: '',
               model_chain: ['FunAudioLLM/SenseVoiceSmall', 'TeleAI/TeleSpeechASR',
                             'XingChenAGI/XingChenASR-V3.2', 'Qwen/Qwen3-ASR-1.7B', 'deepseek_asr'],
               paid_models: { 'Qwen/Qwen3-ASR-1.7B': 0.00022, 'deepseek_asr': 0.00010833 },
               timeout_s: 30, max_retry: 2, reuse_embedding_key: true,
             } },
  };
  // N3 DPAPI 横幅演示开关（2026-10-06 面板冒烟补）：?dpapi=1 时快照带
  // dpapi_decrypt_failed=true（真后端由 routers/settings.py 附带；预览用 URL
  // 参数模拟「跨机还原后密钥解不开」现场），data.js 横幅分支可真点
  settings.dpapi_decrypt_failed = new URLSearchParams(location.search).get('dpapi') === '1';

  const persona = {
    name: '可栗',
    personality: '活泼可爱，接梗快、爱玩梗，偶尔嘴上不饶人但其实会关心人。',
    speaking_style: '情绪永远比道理先到。短句口语，爱玩梗，吐槽点到为止不刻薄。',
    relationship: '从陌生人开始发展',
    background: '大大咧咧，笑点低，打游戏赢了比谁都吵、输了会耍赖要求再来一把。',
    // N16 开窗欢迎语读开场白（2026-10-06 面板冒烟补）：chat.js applyPersona 优先
    // 取 first_message，空则回落「你好，我是{角色名}~」——预览给出非空值以真验读取链
    first_message: '（预览开场白）来啦？我刚好想找你打游戏呢。',
  };

  // D2 记忆管理迷你存储（预览可验搜索/筛选/编辑/软删/添加/分页；软删即刻从列表消失）
  let memSeq = 0;
  const memories = [
    { id: ++memSeq, kind: 'fact', content: '用户最近在学 Python，进度不错', importance: 4, decay: 0.12, hit_count: 2, updated_at: '2026-09-08 21:00:00' },
    { id: ++memSeq, kind: 'fact', content: '用户喜欢深夜聊天，讨厌被催睡觉', importance: 3, decay: 0.05, hit_count: 5, updated_at: '2026-09-08 12:30:00' },
    { id: ++memSeq, kind: 'todo', content: '用户说周末想一起玩游戏', importance: 3, decay: 0.3, hit_count: 1, due_at: '2026-09-13 12:00:00', updated_at: '2026-09-07 20:00:00' },
    { id: ++memSeq, kind: 'fact', content: '上周用户项目上线成功，很开心', importance: 5, decay: 0.2, hit_count: 3, updated_at: '2026-09-06 18:00:00' },
    { id: ++memSeq, kind: 'fact', content: '用户不吃香菜', importance: 2, decay: 0.02, hit_count: 0, updated_at: '2026-09-05 10:00:00' },
  ];
  function mockMemories(p) {
    p = p || {};
    const q = String(p.query || '').trim();
    const kind = String(p.kind || '');
    const rows = memories.filter((m) => !m._deleted)
      .filter((m) => !q || m.content.includes(q))
      .filter((m) => !kind || m.kind === kind);
    const offset = Math.max(0, Number(p.offset) || 0);
    const limit = Math.min(100, Math.max(1, Number(p.limit) || 20));
    return { items: rows.slice(offset, offset + limit), total: rows.length };
  }

  // 预设（她的性格）mock，结构与后端 get_presets 一致
  const presetDefs = [
    { id: 'deep_roleplay', name: '深度角色扮演', description: '沉浸感优先：她有完整的情绪和内心戏，回复细腻、有画面感。', params: { temperature: 1.0, top_p: 0.95, max_tokens: 1024 } },
    { id: 'daily_chat', name: '日常聊天', description: '像微信聊天一样自然简短，轻松日常，偶尔撒娇。', params: { temperature: 0.8, top_p: 0.9, max_tokens: 512 } },
    { id: 'assistant', name: '助手模式', description: '认真可靠：回答清晰准确，需要时列要点，仍保留她的性格底色。', params: { temperature: 0.5, top_p: 0.9, max_tokens: 1024 } },
  ];
  const segmentDefs = [
    { id: 'system', name: '系统框架', desc: '基本对话规则的程序提示，不可关闭', locked: true },
    { id: 'tone', name: '语气风格', desc: '预设自带的说话方式与氛围' },
    { id: 'time_context', name: '当前时间', desc: '由程序计算的实时时间' },
    { id: 'char_desc', name: '角色卡', desc: '她的名字、性格、背景（设置-角色）' },
    { id: 'memory', name: '记忆回忆', desc: '她记得的关于你的事' },
  ];
  const presetState = { active_id: 'daily_chat', segment_overrides: {} };

  const MOCK_REPLIES = [
    '嗯嗯，我在听呢～你继续说。',
    '欸？这个有意思！后来呢后来呢？',
    '哼，才、才不是特意在等你消息呢……只是刚好看到而已。',
    '今天辛苦啦。要不要休息一下，我陪你聊会儿？',
    '这个我记住了哦。下次你忘记的时候，我会提醒你的。',
  ];
  // 批2 思维链折叠演示（可栗口吻）：隔轮带 thought，前端默认收起、点「她心里在想 ▸」展开
  const MOCK_THOUGHTS = [
    '他今天好像有点累，说话轻一点，不催他早睡了。',
    '这题我会！先不说破，让他自己猜一下更有意思。',
  ];
  let replyIdx = 0;

  // D1 仪式感预览：熟悉度随聊天累计，跨 10/30/60 阈值推 stage_up（第 2 轮左右可看到晋级庆祝）
  const REL_LEVELS = [10, 30, 60];
  const STAGE_BY_LEVEL = ['stranger', 'stranger', 'acquaintance', 'friend', 'close'];
  const REL = { closeness: 8.4, days_together: 12 };
  function relLevel(c) { return REL_LEVELS.filter((t) => c >= t).length + 1; }
  function relPayload() {
    const level = relLevel(REL.closeness);
    const nextAt = REL_LEVELS.find((t) => REL.closeness < t) || null;
    const prevT = Math.max(0, ...REL_LEVELS.filter((t) => REL.closeness >= t));
    return { closeness: REL.closeness, level, stage: STAGE_BY_LEVEL[level],
      days_together: REL.days_together, next_at: nextAt,
      progress: nextAt ? Math.min(1, (REL.closeness - prevT) / (nextAt - prevT)) : 1 };
  }

  // N7 停止生成桩（2026-10-06 面板冒烟补）：提为模块级以便 chat_stop 桩打断分片
  let chatTimer = null;
  function fakeChat(scope) {
    emit({ type: 'chat_ack', payload: { user_message_id: Date.now(), scope: scope || null } });
    let text = MOCK_REPLIES[replyIdx % MOCK_REPLIES.length];
    // 每 3 轮演示一次 I2 表情协议：流式带 [表情:名]，chat_done 剥离换 asset_ids（同后端行为）
    const assets = (replyIdx % 3 === 2)
      ? ['/images/stickers/demo-kaixin.png'] : [];
    if (assets.length) text += '[表情:开心猫]';
    const doneText = assets.length ? text.replace('[表情:开心猫]', '') : text;
    // 批2：隔轮带思维链（同后端语义：守「想/说」格式才产 thought，可空）
    const thought = (replyIdx % 2 === 0)
      ? MOCK_THOUGHTS[Math.floor(replyIdx / 2) % MOCK_THOUGHTS.length] : null;
    replyIdx++;
    let i = 0;
    chatTimer = setInterval(() => {
      if (i < text.length) {
        emit({ type: 'chat_chunk', payload: { text: text.slice(i, i + 2), scope: scope || null } });
        i += 2;
      } else {
        clearInterval(chatTimer);
        chatTimer = null;
        // D3a 演示：带图轮次（每 3 轮）她"自发收藏"并轻提示
        const collected = assets.length ? '开心猫' : null;
        emit({ type: 'chat_done', payload: { full_text: doneText, message_id: 102, asset_ids: assets, collected_sticker: collected, thought, tokens: { total: 42 }, scope: scope || null } });
        const before = relLevel(REL.closeness);
        REL.closeness = Math.round((REL.closeness + 1.6) * 10) / 10;
        if (relLevel(REL.closeness) > before) {
          setTimeout(() => emit({ type: 'stage_up',
            payload: Object.assign(relPayload(), { prev_stage: STAGE_BY_LEVEL[before] }) }), 900);
        }
      }
    }, 40);
  }

  // ============================================================
  // 游戏（快照契约 v1 迷你状态机：浏览器可视化验收用，G 详设 §2.10）
  // ============================================================
  let gSnap = null;
  let gSeq = 1000;
  const MOCK_AVATARS = { her: null, me: null };

// ===== 消除战斗 v3.2（G4 双棋盘预览迷你版：与服务端同源规则的简化实现，团块消除语义） =====
  const M3_N = 8;
  const M3_FX = { atk: 9, heal: 10, shield: 7 };
  const M3_FOE_MULT = 1.4;   // 她的交换闸门倍率（与服务端 FOE_GATE_MULT 同步；乘在闸门上，非原始值）
  const M3_YOU_HP = 250, M3_FOE_HP = 460, M3_SHIELD_MAX = 30;
  const M3_CAP = { dmg: 45, heal: 10, shield: 15 };   // 单次交换闸门（与服务端 CONFIG 同步）
  let m3 = null;
  function m3Err(code, message) {
    emit({ type: 'error', payload: { code, message } });
  }
  // 团块判定（与服务端 find_groups 同构）：正交连通同色 ≥3 整团消除；
  // w 贴合格团块计入、同色邻 ≥2 自成团（a w a）；二连同色+贴 w 凑 3；
  // c 只与 c 成团。团块大小定特殊：4=3×3 炸弹、5+=该色全消。
  const M3_DIRS = [[0, 1], [0, -1], [1, 0], [-1, 0]];
  function m3Groups(bd) {
    const groups = [];
    const wilds = [];
    for (let k = 0; k < 64; k++) if (bd[k] === 'w') wilds.push(k);
    const seen = new Array(64).fill(false);
    const rc = (k) => [Math.floor(k / M3_N), k % M3_N];
    for (let s = 0; s < 64; s++) {
      if (seen[s]) continue;
      const t = bd[s];
      seen[s] = true;
      if (t !== 'a' && t !== 'h' && t !== 's' && t !== 'e' && t !== 'c') continue;
      const stack = [s], cells = [];
      while (stack.length) {
        const k = stack.pop();
        cells.push(k);
        const [r, c] = rc(k);
        for (const [dr, dc] of M3_DIRS) {
          const nr = r + dr, nc = c + dc;
          if (nr < 0 || nr >= M3_N || nc < 0 || nc >= M3_N) continue;
          const nk = nr * M3_N + nc;
          if (!seen[nk] && bd[nk] === t) { seen[nk] = true; stack.push(nk); }
        }
      }
      if (t === 'c') {
        if (cells.length >= 3) groups.push({ type: 'c', cells: cells.sort((x, y) => x - y).map(rc) });
        continue;
      }
      const touch = wilds.filter((wk) => cells.some((k) => {
        const [r, c] = rc(k), [wr, wc] = rc(wk);
        return Math.abs(wr - r) + Math.abs(wc - c) === 1;
      }));
      if (cells.length + touch.length >= 3) {
        groups.push({ type: t, cells: cells.concat(touch).sort((x, y) => x - y).map(rc) });
      }
    }
    for (const wk of wilds) {
      const byColor = {};
      const [wr, wc] = rc(wk);
      for (const [dr, dc] of M3_DIRS) {
        const nr = wr + dr, nc = wc + dc;
        if (nr < 0 || nr >= M3_N || nc < 0 || nc >= M3_N) continue;
        const t = bd[nr * M3_N + nc];
        if (t === 'a' || t === 'h' || t === 's' || t === 'e') (byColor[t] = byColor[t] || []).push(nr * M3_N + nc);
      }
      for (const t of Object.keys(byColor)) {
        if (byColor[t].length >= 2) {
          groups.push({ type: t, cells: [wk].concat(byColor[t]).sort((x, y) => x - y).map(rc) });
        }
      }
    }
    return groups;
  }
  // 放置检查（与服务端 _cluster_risk 同构）：生成/补充防自消（直线三连只是特例）
  function m3ClusterRisk(bd, r, c, t) {
    if (t === 'w') {
      const byColor = {};
      for (const [dr, dc] of M3_DIRS) {
        const nr = r + dr, nc = c + dc;
        if (nr < 0 || nr >= M3_N || nc < 0 || nc >= M3_N) continue;
        const t2 = bd[nr * M3_N + nc];
        if (t2 === 'a' || t2 === 'h' || t2 === 's' || t2 === 'e') (byColor[t2] = byColor[t2] || []).push([nr, nc]);
      }
      for (const t2 of Object.keys(byColor)) {
        if (byColor[t2].length >= 2) return true;
        // 唯一同色邻格向外延伸 ≥2 连（二连贴 w 凑 3）
        const [cr, cc] = byColor[t2][0];
        const seen = new Set([cr * M3_N + cc]);
        const stack = [[cr, cc]];
        let n = 0;
        while (stack.length) {
          const [cr2, cc2] = stack.pop();
          n++;
          for (const [dr, dc] of M3_DIRS) {
            const nr = cr2 + dr, nc = cc2 + dc;
            if (nr < 0 || nr >= M3_N || nc < 0 || nc >= M3_N) continue;
            const nk = nr * M3_N + nc;
            if (nk === r * M3_N + c || seen.has(nk) || bd[nk] !== t2) continue;
            seen.add(nk);
            stack.push([nr, nc]);
          }
        }
        if (n >= 2) return true;
      }
      return false;
    }
    const seen = new Set([r * M3_N + c]);
    const stack = [[r, c]];
    const comp = [];
    while (stack.length) {
      const [cr, cc] = stack.pop();
      comp.push([cr, cc]);
      for (const [dr, dc] of M3_DIRS) {
        const nr = cr + dr, nc = cc + dc;
        if (nr < 0 || nr >= M3_N || nc < 0 || nc >= M3_N) continue;
        const nk = nr * M3_N + nc;
        if (!seen.has(nk) && bd[nk] === t) { seen.add(nk); stack.push([nr, nc]); }
      }
    }
    if (comp.length >= 3) return true;
    for (let wk = 0; wk < 64; wk++) {
      if (bd[wk] !== 'w') continue;
      const wr = Math.floor(wk / M3_N), wc = wk % M3_N;
      const near = comp.filter(([cr, cc]) => Math.abs(wr - cr) + Math.abs(wc - cc) === 1);
      if (!near.length) continue;
      if (comp.length === 2) return true;
      for (const [dr, dc] of M3_DIRS) {
        const nr = wr + dr, nc = wc + dc;
        if (nr < 0 || nr >= M3_N || nc < 0 || nc >= M3_N) continue;
        if ((nr !== r || nc !== c) && bd[nr * M3_N + nc] === t) return true;
      }
    }
    return false;
  }
  function m3AnyMove(bd, skip) {
    skip = skip || [];
    for (let r = 0; r < M3_N; r++) for (let c = 0; c < M3_N; c++) {
      if (skip.includes(r * M3_N + c)) continue;
      for (const [dr, dc] of [[0, 1], [1, 0]]) {
        const r2 = r + dr, c2 = c + dc;
        if (r2 >= M3_N || c2 >= M3_N || skip.includes(r2 * M3_N + c2)) continue;
        const b = bd.slice();
        [b[r * M3_N + c], b[r2 * M3_N + c2]] = [b[r2 * M3_N + c2], b[r * M3_N + c]];
        if (m3Groups(b).length) return true;
      }
    }
    return false;
  }
  function m3Gen() {
    for (;;) {
      const b = [];
      for (let i = 0; i < 64; i++) {
        let t;
        do {
          t = ['a', 'a', 'a', 'h', 'h', 's', 's', 'e', 'e'][Math.floor(Math.random() * 9)];
        } while (m3ClusterRisk(b, Math.floor(i / M3_N), i % M3_N, t));   // b 只含已定格
        b.push(t);
      }
      if (m3AnyMove(b)) return b;
    }
  }
  function m3Gravity(side) {
    const bd = m3.boards[side];
    const missingByCol = [];
    // 两段式（与服务端 _remove_and_refill 同构）：先压实全部列，再统一补格——
    // 团块判定下补格检查读到的四向邻格必须全是终值，否则补充自消雪崩
    for (let c = 0; c < M3_N; c++) {
      const col = [];
      for (let r = 0; r < M3_N; r++) if (bd[r * M3_N + c] !== null) col.push(bd[r * M3_N + c]);
      const missing = M3_N - col.length;
      missingByCol[c] = missing;
      for (let r = 0; r < M3_N; r++) bd[r * M3_N + c] = r < missing ? null : col[r - missing];
    }
    for (let c = 0; c < M3_N; c++) {
      for (let r = 0; r < missingByCol[c]; r++) bd[r * M3_N + c] = m3Pick(bd, r, c);
    }
  }
  function m3Pick(bd, r, c) {
    // 防自消补充（与服务端 _pick_refill 同构）：团块判定下放置后连通 ≥3 即弃
    // （直线三连只是特例，L 形/二连贴 w 一并拦住），30 次后取兜底。
    let fallback = null;
    for (let attempt = 0; attempt < 30; attempt++) {
      const t = ['a', 'a', 'a', 'h', 'h', 's', 's', 'e', 'e'][Math.floor(Math.random() * 9)];
      if (!m3ClusterRisk(bd, r, c, t)) return t;
      if (!fallback) fallback = t;
    }
    return fallback || 'a';
  }
  function m3SeedClear(side, n) {
    const idxs = [...Array(64).keys()];
    for (let i = 0; i < n; i++) {
      const j = Math.floor(Math.random() * idxs.length);
      m3.boards[side][idxs.splice(j, 1)[0]] = null;
    }
    m3Gravity(side);
  }
  function m3Resolve(side) {
    const bd = m3.boards[side];
    let wave = 0;
    for (;;) {
      const gs = m3Groups(bd);
      if (!gs.length) break;
      wave++;
      const mult = Math.min(1 + 0.25 * (wave - 1), 2.0);
      const cellType = {}, cellMult = {}, specials = [];
      for (const g of gs) {
        const gm = g.cells.length === 4 ? 1.6 : (g.cells.length >= 5 ? 2.4 : 1);
        for (const [r, c] of g.cells) {
          const k = r * M3_N + c;
          if (!(k in cellType)) { cellType[k] = g.type; cellMult[k] = gm; }
        }
        if (g.cells.length === 4) specials.push(['bomb', g.cells[2], g.type, gm]);
        else if (g.cells.length >= 5) specials.push(['sweep', g.type, gm]);
      }
      for (const sp of specials) {
        if (sp[0] === 'bomb') {
          const [r, c] = sp[1];
          for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) {
            const rr = r + dr, cc = c + dc;
            if (rr < 0 || rr >= M3_N || cc < 0 || cc >= M3_N) continue;
            const k = rr * M3_N + cc;
            if (!(k in cellType)) { cellType[k] = sp[2]; cellMult[k] = sp[3]; }
          }
        } else {
          for (let k = 0; k < 64; k++)
            if (bd[k] === sp[1] && !(k in cellType)) { cellType[k] = sp[1]; cellMult[k] = sp[2]; }
        }
      }
      const fx = { atk: 0, heal: 0, shield: 0, energy: 0, curse: 0 };
      const cleared = [];
      for (const ks of Object.keys(cellType)) {
        const k = Number(ks);
        const t = bd[k];
        cleared.push([Math.floor(k / M3_N), k % M3_N]);
        if (t === 'c') { fx.curse++; continue; }
        const eff = t === 'w' ? cellType[k] : t;
        if (eff === 'e') { fx.energy++; continue; }
        let v = (M3_FX[eff] || M3_FX.atk) * cellMult[k] * mult;
        if (m3.env && m3.env.type === eff) v *= m3.env.factor;
        const dice = m3.debuff[side].dice;
        if (dice) v *= dice;
        fx[eff === 'a' ? 'atk' : eff === 'h' ? 'heal' : 'shield'] += Math.round(v);
      }
      for (const [r, c] of cleared) bd[r * M3_N + c] = null;
      m3Gravity(side);
      m3.waves.push({ cleared, board_after: bd.join(''), fx, mult: Math.round(mult * 100) / 100 });
      m3.totals.dmg += fx.atk; m3.totals.heal += fx.heal; m3.totals.shield += fx.shield;
      m3.totals.energy += fx.energy; m3.totals.curse_self += fx.curse * 15;
    }
    // 单次交换闸门（与服务端 v3.2 CONFIG 同步；她 ×M3_FOE_MULT；大招直接伤害在闸门后追加不受限）
    const gate = side === 'foe' ? M3_FOE_MULT : 1;
    m3.totals.dmg = Math.min(m3.totals.dmg, Math.floor(M3_CAP.dmg * gate));
    m3.totals.heal = Math.min(m3.totals.heal, Math.floor(M3_CAP.heal * gate));
    m3.totals.shield = Math.min(m3.totals.shield, Math.floor(M3_CAP.shield * gate));
  }
  function m3ApplyTotals(side) {
    const t = m3.totals;
    const me = m3.st[side];
    const opSide = side === 'you' ? 'foe' : 'you';
    const op = m3.st[opSide];
    const meMax = side === 'you' ? M3_YOU_HP : M3_FOE_HP;
    if (t.curse_self) {
      const use = Math.min(me.shield, t.curse_self);
      me.shield -= use;
      me.hp -= t.curse_self - use;
      cbSys(`☠️ 诅咒反噬：${side === 'you' ? '你' : '她'}受到 ${t.curse_self} 点伤害`);
    }
    if (me.hp <= 0) { m3Settle(side === 'you' ? 'lose' : 'win'); return; }
    if (t.dmg > 0) {
      let dmg = t.dmg;
      if (me.atkBonus > 0) {
        dmg += Math.floor(dmg * me.atkBonus / 100);
        me.atkBonus = 0;
        t.dmg = dmg;
      }
      const use = Math.min(op.shield, dmg);
      op.shield -= use;
      op.hp -= dmg - use;
      cbSys(`⚔️ ${side === 'you' ? '你' : '她'}造成 ${dmg} 伤害`);
      const mirror = m3.debuff[side].mirror;
      if (mirror && dmg > 0) {
        const back = Math.max(1, dmg * mirror / 100);
        me.hp -= back;
        cbSys(`🌫 混乱雾反弹 ${back} 伤害`);
      }
    }
    if (t.heal > 0) {
      const before = me.hp;
      me.hp = Math.min(meMax, before + t.heal);
      const over = t.heal - (me.hp - before);
      if (over >= 8) {
        me.atkBonus = Math.min(60, me.atkBonus + Math.floor(over / 8) * 6);
        cbSys(`💗 治疗溢出 → 攻势提升`);
      }
    }
    if (t.shield > 0) {
      const before = me.shield;
      me.shield = Math.min(M3_SHIELD_MAX, before + t.shield);
      const over = t.shield - (me.shield - before);
      if (over > 0) me.hp = Math.min(meMax, me.hp + over);
    }
    if (t.energy > 0) me.energy = Math.min(6, me.energy + t.energy);
    m3.debuff[side] = {};
    if (side === 'foe' && !me.rage && me.hp > 0 && me.hp < M3_FOE_HP * 0.45) {
      me.rage = true;
      m3.lastEvent = 'rage';
      cbSys('🔥 她进入狂暴状态！');
    }
    if (op.hp <= 0) m3Settle(side === 'you' ? 'win' : 'lose');
    else if (me.hp <= 0) m3Settle(side === 'you' ? 'lose' : 'win');
  }
  function m3ChainDrop(side, waves) {
    // 连击掉落（v3.1）：≥2 波且 25% 概率 → 随机道具（与服务端 CHAIN_ITEM_WAVES/PCT 同步）
    if (waves < 2 || Math.random() >= 0.25) return;
    const st = m3.st[side];
    const label = side === 'you' ? '你' : '她';
    if (!st.item) {
      st.item = ['recolor', 'clear8', 'echo', 'extra', 'lock', 'hammer', 'dice', 'fog'][Math.floor(Math.random() * 8)];
      cbSys(`🎁 ${label}的 ${waves} 波连击！获得道具`);
    } else {
      st.energy = Math.min(6, st.energy + 2);
      cbSys(`🎁 ${label}的 ${waves} 波连击！道具满手转能量`);
    }
  }
  function m3BestSwap(side) {
    const bd = m3.boards[side];
    const lock = m3.locked[side] || [];
    let best = null, bestScore = -1;
    for (let r = 0; r < M3_N; r++) for (let c = 0; c < M3_N; c++) {
      if (lock.includes(r * M3_N + c)) continue;
      for (const [dr, dc] of [[0, 1], [1, 0]]) {
        const r2 = r + dr, c2 = c + dc;
        if (r2 >= M3_N || c2 >= M3_N || lock.includes(r2 * M3_N + c2)) continue;
        const b = bd.slice();
        [b[r * M3_N + c], b[r2 * M3_N + c2]] = [b[r2 * M3_N + c2], b[r * M3_N + c]];
        const gs = m3Groups(b);
        let score = 0;
        for (const g of gs) {
          const base = g.type === 'a' ? 10 : g.type === 'h' ? 11 : g.type === 's' ? 8 : 3;
          score += base * g.cells.length;
        }
        if (score > bestScore) { bestScore = score; best = { a: [r, c], b: [r2, c2] }; }
      }
    }
    return best;
  }
  function m3Event() {
    m3.lastEvent = 'event';
    const roll = Math.random();
    if (roll < 0.45) {
      m3.env = { type: ['atk', 'heal', 'shield'][Math.floor(Math.random() * 3)],
        factor: Math.random() < 0.5 ? 2 : 0.5, turns: 3 };
      cbSys(`🌐 随机事件：某类图案效果 ×${m3.env.factor}，持续 3 回合`);
    } else if (roll < 0.75) {
      for (const side of ['you', 'foe']) {
        for (let k = 0; k < 50; k++) {
          const b = m3.boards[side].slice();
          for (let i = b.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [b[i], b[j]] = [b[j], b[i]];
          }
          if (!m3Groups(b).length && m3AnyMove(b)) { m3.boards[side] = b; break; }
        }
      }
      cbSys('🌀 随机事件：两块棋盘都被重新洗牌！');
    } else {
      const avail = [...Array(64).keys()].filter((k) => m3.boards.you[k] !== 'c');
      for (let i = 0; i < 2 && avail.length; i++) {
        const k = avail.splice(Math.floor(Math.random() * avail.length), 1)[0];
        m3.boards.you[k] = 'c';
      }
      cbSys('🌑 随机事件：你的棋盘 2 格被诅咒侵蚀！');
    }
  }
  function m3HerTurn() {
    m3.phase = 'her';
    m3Push(80);
    setTimeout(() => {
      if (!m3 || m3.phase !== 'her') return;
      const st = m3.st.foe;
      if (st.energy >= 6) {
        st.energy = 0;
        const item = st.item;
        st.item = null;
        if (item === 'fog') {
          m3.debuff.you.mirror = 50;
          cbSys('🌫 她的混乱雾：你下次伤害反弹 50%');
        } else if (item === 'dice') {
          m3.debuff.you.dice = 0.5 + Math.random();
          cbSys('🎲 她的戏命骰：你下次效果随机');
        } else if (item === 'lock') {
          const avail = [...Array(64).keys()];
          m3.locked.you = [...Array(6)].map(() => avail.splice(Math.floor(Math.random() * avail.length), 1)[0]);
          cbSys('🔒 她的禁锢锁：你的棋盘 6 格被锁！');
        } else {
          // 她的无道具保底大招：诅咒雨（4 格诅咒 + 30 直接伤害，v3.1 与服务端同步）
          const avail = [...Array(64).keys()].filter((k) => m3.boards.you[k] !== 'c');
          for (let i = 0; i < 4 && avail.length; i++) {
            const k = avail.splice(Math.floor(Math.random() * avail.length), 1)[0];
            m3.boards.you[k] = 'c';
          }
          m3.st.you.hp -= 30;
          cbSys('🌧 她的诅咒雨：你的棋盘 4 格被诅咒侵蚀，还被泼了 30 点冷水！');
          if (m3.st.you.hp <= 0) { m3.st.you.hp = 0; m3Settle('lose'); }
        }
      } else {
        const mv = m3BestSwap('foe');
        if (!mv) { m3ShuffleFoe(); }
        else {
          const bd = m3.boards.foe;
          const tmp = bd[mv.a[0] * M3_N + mv.a[1]];
          bd[mv.a[0] * M3_N + mv.a[1]] = bd[mv.b[0] * M3_N + mv.b[1]];
          bd[mv.b[0] * M3_N + mv.b[1]] = tmp;
          m3.lastEvent = 'enemy';
          m3.waves = [];
          m3.totals = { dmg: 0, heal: 0, shield: 0, energy: 0, curse_self: 0 };
          m3Resolve('foe');
          m3ApplyTotals('foe');
          m3ChainDrop('foe', m3.waves.length);
          if (m3.waves.length) {
            m3.lastResolve = { id: ++m3.rid, side: 'foe', swap: mv, ult: null,
              waves: m3.waves, totals: { ...m3.totals, bonus_gain: 0 } };
          }
          cbSay(`看我的棋盘！${m3.totals.dmg ? `${m3.totals.dmg} 伤害！` : '哼。'}`, 400);
        }
      }
      if (!m3 || m3.phase === 'settled') { m3Push(120); return; }
      m3.phase = 'you';
      m3.swaps = 2;
      m3.round++;
      m3.locked = { you: [], foe: [] };
      if ((m3.round - 1) % 4 === 0) m3Event();
      m3Push(200);
    }, 1100);
  }
  function m3ShuffleFoe() {
    for (let k = 0; k < 50; k++) {
      const b = m3.boards.foe.slice();
      for (let i = b.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [b[i], b[j]] = [b[j], b[i]];
      }
      if (!m3Groups(b).length && m3AnyMove(b)) { m3.boards.foe = b; return; }
    }
  }
  function m3Settle(outcome) {
    m3.phase = 'settled';
    m3.lastEvent = 'settle';
    const payout = outcome === 'win' ? m3.bet * 2 : 0;
    const delta = payout - m3.bet;
    m3.balance += payout;
    m3.result = outcome;
    m3.summary = `消除战斗 · ${outcome === 'win' ? '你赢了' : '你输了'}，净变动${delta >= 0 ? '+' : ''}${delta}`;
    cbSys(`🎮 ${m3.summary} 金币`);
    m3Push(300);
    setTimeout(() => cbSay(outcome === 'win' ? '行吧，这局算你赢。' : '嘿嘿，钱拿来~', 400), 750);
  }
  function m3Start() {
    m3 = { phase: 'betting', bet: 0, balance: 1000, seq: 0, rid: 0, lastEvent: 'start',
      round: 1, swaps: 2,
      boards: { you: m3Gen(), foe: m3Gen() }, locked: { you: [], foe: [] },
      debuff: { you: {}, foe: {} },
      waves: [], totals: null, lastResolve: null, lastTotals: null, hammerDmg: 0,
      st: { you: { hp: M3_YOU_HP, shield: 0, energy: 0, atkBonus: 0, item: null },
        foe: { hp: M3_FOE_HP, shield: 0, energy: 0, atkBonus: 0, item: null, rage: false } },
      env: null, lastEnemy: null, result: null, summary: '' };
    gSnap = { type: 'match3' };
    m3Push();
  }
  function m3Bet(amount) {
    if (!m3 || m3.phase !== 'betting') return;
    m3.bet = amount;
    m3.balance -= amount;
    m3.phase = 'you';
    m3.lastEvent = 'bet';
    setTimeout(() => cbSay('双棋盘对弈？我可想好了怎么赢你~', 400), 150);
    m3Push(120);
  }
  function m3Action(action, params) {
    if (!m3 || m3.phase !== 'you') { m3Err('invalid_state', '现在不是你的回合'); return; }
    const p = params || {};
    if (action === 'ult') {
      if (m3.st.you.energy < 6) { m3Err('energy_not_ready', '能量还没攒满（6 点）'); return; }
      const item = m3.st.you.item;
      m3.st.you.energy = 0;
      m3.st.you.item = null;
      m3.lastEvent = 'ult';
      m3.waves = [];
      m3.totals = { dmg: 0, heal: 0, shield: 0, energy: 0, curse_self: 0 };
      if (item === 'extra') m3.swaps += 1;
      else if (item === 'echo') {
        const L = m3.lastTotals || m3.totals;
        for (const k of Object.keys(L)) m3.totals[k] += Math.floor((L[k] || 0) / 2);
        cbSys('🔁 回响发动');
      } else if (item === 'lock') {
        const avail = [...Array(64).keys()];
        m3.locked.foe = [...Array(6)].map(() => avail.splice(Math.floor(Math.random() * avail.length), 1)[0]);
        cbSys('🔒 禁锢锁：她的棋盘 6 格被锁！');
      } else if (item === 'dice') {
        m3.debuff.foe.dice = 0.5 + Math.random();
        cbSys('🎲 戏命骰：她下次效果随机');
      } else if (item === 'fog') {
        m3.debuff.foe.mirror = 50;
        cbSys('🌫 混乱雾：她下次伤害反弹 50%');
      } else if (item === 'hammer') {
        const curses = [...Array(64).keys()].filter((k) => m3.boards.you[k] === 'c');
        for (const k of curses) m3.boards.you[k] = null;
        m3.hammerDmg = curses.length * 16;
        m3Gravity('you');
        cbSys(`🔨 拆咒锤：${curses.length} 枚诅咒净化反噬`);
      } else m3SeedClear('you', item === 'clear8' ? 8 : item === 'recolor' ? 6 : 4);
      m3Resolve('you');
      // 大招直接伤害不受交换闸门限制（与服务端口径一致），在闸门后追加
      if (m3.hammerDmg) { m3.totals.dmg += m3.hammerDmg; m3.hammerDmg = 0; }
      m3ApplyTotals('you');
      if (m3.phase === 'you') {
        m3.lastResolve = { id: ++m3.rid, side: 'you', swap: null, ult: item,
          waves: m3.waves, totals: { ...m3.totals, bonus_gain: 0 } };
      }
      m3Push(90);
      return;
    }
    if (action !== 'swap') { m3Err('unknown_action', `未知动作 ${action}`); return; }
    const [r1, c1, r2, c2] = [...(p.a || []), ...(p.b || [])];
    if ([r1, c1, r2, c2].some((v) => !Number.isInteger(v) || v < 0 || v > 7)
      || Math.abs(r1 - r2) + Math.abs(c1 - c2) !== 1) {
      m3Err('invalid_swap', '只能交换相邻的两枚图案');
      return;
    }
    if (m3.swaps <= 0) { m3Err('invalid_state', '本回合交换次数已用完'); return; }
    if ((m3.locked.you || []).includes(r1 * M3_N + c1)
      || (m3.locked.you || []).includes(r2 * M3_N + c2)) {
      m3Err('invalid_swap', '这两枚被禁锢锁锁住了');
      return;
    }
    const bd = m3.boards.you.slice();
    [bd[r1 * M3_N + c1], bd[r2 * M3_N + c2]] = [bd[r2 * M3_N + c2], bd[r1 * M3_N + c1]];
    if (!m3Groups(bd).length) { m3Err('invalid_swap', '这两枚交换消不掉，换一对试试'); return; }
    m3.boards.you = bd;
    m3.lastEvent = 'swap';
    m3.waves = [];
    m3.totals = { dmg: 0, heal: 0, shield: 0, energy: 0, curse_self: 0 };
    m3Resolve('you');
    m3ApplyTotals('you');
    if (m3.phase === 'you') {
      m3.swaps -= 1;
      m3ChainDrop('you', m3.waves.length);
      if (m3.waves.length) {
        m3.lastResolve = { id: ++m3.rid, side: 'you', swap: { a: p.a, b: p.b }, ult: null,
          waves: m3.waves, totals: { ...m3.totals, bonus_gain: 0 } };
        m3.lastTotals = { ...m3.totals };
      }
      if (m3.swaps <= 0) { m3.phase = 'her'; }
      m3Push(90);
      setTimeout(() => { if (m3 && m3.phase === 'her') m3HerTurn(); }, 700);
    } else {
      m3Push(90);
    }
  }
  function m3Abandon() {
    if (!m3 || m3.phase === 'settled' || m3.phase === 'abandoned') return;
    m3.balance += m3.bet;
    m3.phase = 'abandoned';
    m3.lastEvent = 'abandon';
    cbSys('对局已放弃，押注已退还');
    m3Push(120);
  }
  function m3State() {
    const counts = (bd) => {
      const c = {};
      for (const t of bd) c[t] = (c[t] || 0) + 1;
      return { atk: c.a || 0, heal: c.h || 0, shield: c.s || 0,
        energy: c.e || 0, wild: c.w || 0, curse: c.c || 0 };
    };
    return {
      active: m3.phase !== 'settled' && m3.phase !== 'abandoned',
      game_type: 'match3', display_name: '消除战斗',
      phase: m3.phase === 'you' ? 'player_turn' : m3.phase === 'her' ? 'dealer_turn' : m3.phase,
      seq: ++m3.seq, last_event: m3.lastEvent, round: m3.round, board_size: M3_N,
      boards: { you: m3.boards.you.join(''), foe: m3.boards.foe.join('') },
      board_counts: { you: counts(m3.boards.you), foe: counts(m3.boards.foe) },
      locked: { you: m3.locked.you, foe: m3.locked.foe },
      debuff: { you: m3.debuff.you, foe: m3.debuff.foe },
      you: { hp: Math.max(0, m3.st.you.hp), hp_max: M3_YOU_HP, shield: m3.st.you.shield,
        shield_max: M3_SHIELD_MAX, energy: m3.st.you.energy, energy_max: 6,
        atk_bonus: m3.st.you.atkBonus, item: m3.st.you.item, swaps_left: m3.swaps },
      foe: { hp: Math.max(0, m3.st.foe.hp), hp_max: M3_FOE_HP, shield: m3.st.foe.shield,
        shield_max: M3_SHIELD_MAX, energy: m3.st.foe.energy, energy_max: 6,
        atk_bonus: m3.st.foe.atkBonus, item: m3.st.foe.item, rage: m3.st.foe.rage,
        swaps_left: 1 },
      env: m3.env ? [m3.env] : [],
      last_resolve: m3.lastResolve, last_enemy: m3.lastEnemy,
      result: m3.phase === 'settled' ? m3.result : null, summary: m3.summary,
      balance: m3.balance, bet: m3.bet, bet_min: 10, bet_max: 1000,
      avatars: MOCK_AVATARS, session_id: 4321,
    };
  }
  const m3Push = (delay) => setTimeout(() => emit({ type: 'game_state', payload: m3State() }), delay || 90);

  // ---- 卡牌战斗 mock（G2 §5 快照契约 v1.3 迷你实现，浏览器预览用）----
  const CB_CARDS = [
    { kind: 'light', name: '轻击', cost: 0, desc: '造成 3~4 伤害' },
    { kind: 'heavy', name: '重击', cost: 2, desc: '造成 6~8 伤害' },
    { kind: 'shield', name: '护盾', cost: 1, desc: '获得 6 护盾量' },
    { kind: 'heal', name: '治疗', cost: 1, desc: '回复 5~7 HP' },
    { kind: 'disrupt', name: '干扰', cost: 1, desc: '随机弃她 1 张手牌' },
  ];
  const CB_FUSION_UNIT = { light: 4, heavy: 8, shield: 6, heal: 7 };
  const CB_SHIELD_POOL = 6;
  const cbPotency = (kind, n) => CB_FUSION_UNIT[kind] * n + (n - 1) * 2;
  const cbFused = (c, n) => {
    const val = c.kind === 'disrupt' ? `随机弃掉她 ${n} 张手牌`
      : c.kind === 'shield' ? `护盾量 ${cbPotency(c.kind, n)}`
        : c.kind === 'heal' ? `回复 ${cbPotency(c.kind, n)} HP`
          : `造成 ${cbPotency(c.kind, n)} 伤害`;
    return { kind: c.kind, cost: c.cost, tier: n,
      name: `${c.name}·精`, desc: val };
  };
  const CB_EVENTS = [
    { event: 'tax', type: 'instant', name: '庄家收税', desc: '双方各失 3 HP' },
    { event: 'coin', type: 'instant', name: '命运硬币', desc: '随机一方回复 5 HP' },
    { event: 'surge', type: 'instant', name: '能量涌动', desc: '本回合方 +2 能量' },
    { event: 'shield', type: 'instant', name: '圣光庇护', desc: '本回合方获得护盾' },
    { event: 'draw', type: 'instant', name: '命运抽牌', desc: '双方各抽 1 张' },
    { event: 'frenzy', type: 'aura', name: '狂热之风', desc: '双方攻击伤害 +2' },
    { event: 'weaken', type: 'aura', name: '虚弱迷雾', desc: '双方攻击伤害 -2' },
    { event: 'ban_shield', type: 'aura', name: '诅咒之地', desc: '无法使用护盾牌' },
    { event: 'ban_heal', type: 'aura', name: '枯竭之地', 'desc': '无法使用治疗牌' },
    { event: 'ban_attack', type: 'aura', name: '停战协定', desc: '无法使用攻击牌' },
    { event: 'chaos', type: 'aura', name: '混乱漩涡', desc: '任何牌额外 2~5 伤害' },
    { event: 'life_link', type: 'aura', name: '生命链接', desc: '攻击改为治疗对方' },
  ];
  const CB_BAN = { ban_shield: ['shield'], ban_heal: ['heal'], ban_attack: ['light', 'heavy'] };
  const cbCap = (g) => (g.ramped ? 6 : 4);
  const cbDraw = () => CB_CARDS[(Math.random() * CB_CARDS.length) | 0];

  function cbState() {
    const g = gSnap;
    return {
      active: g.phase !== 'settled',
      game_type: 'cardbattle',
      phase: g.phase,
      session_id: g.id,
      bet: g.bet,
      balance: g.balance,
      bet_min: 10,
      bet_max: 1000,
      you: {
        hp: g.youHp, max_hp: 30, energy: g.youEn, max_energy: cbCap(g),
        shield: g.youShield || 0, double_mark: !!g.youX2,
        desperate: !!g.youDesp, desperate_ready: g.youHp <= 10 && !g.youDesp,
        skills: { roulette: !!g.youRoulette, allin: !!g.youAllin, reroll: !!g.youReroll },
        hand: g.youHand.map((c, i) => ({ id: i, kind: c.kind, cost: c.cost,
          tier: c.tier || 0, name: c.name, desc: c.desc })),
        deck: 8, discard: 7, recent: g.recent,
        played: g.youPlayed || 0,
      },
      her: {
        hp: g.herHp, max_hp: 30, energy: g.herEn, max_energy: cbCap(g),
        shield: g.herShield || 0, double_mark: !!g.herX2,
        desperate: !!g.herDesp,
        skills: { roulette: !!g.herRoulette, allin: !!g.herAllin, reroll: !!g.herReroll },
        hand_count: g.herHand.length, deck: 9, discard: 7,
        played: g.herPlayed || 0,
      },
      fortune: g.fortune || null,
      aura: g.aura || null,
      wheel_in: 3 - ((g.turnCount || 0) % 3),
      announce: g.announce || null,
      result: g.phase === 'settled' ? g.outcome : null,
      result_info: g.phase === 'settled' ? g.resultInfo : null,
      seq: g.seq,
      last_event: g.lastEvent,
      avatars: MOCK_AVATARS,
    };
  }

  const cbPush = (delay = 90) => setTimeout(() => emit({ type: 'game_state', payload: cbState() }), delay);
  const cbSay = (text, delay = 500) => setTimeout(() =>
    emit({ type: 'game_comment', payload: { text: `（预览）${text}` } }), delay);
  const cbSys = (text) => emit({ type: 'chat_system', payload: { text: `🃏 ${text}` } });

  function cbFinish(outcome) {
    const g = gSnap;
    g.phase = 'settled';
    const payout = outcome === 'win' ? g.bet * 2 : outcome === 'push' ? g.bet : 0;
    g.balance += payout;
    g.outcome = outcome;
    g.lastEvent = 'settle';
    g.seq++;
    g.resultInfo = { payout, delta: payout - g.bet, balance: g.balance };
    cbSys(`${outcome === 'win' ? '你赢了' : outcome === 'push' ? '平局' : '你输了'}：${payout - g.bet >= 0 ? '+' : ''}${payout - g.bet} 金币`);
    cbPush(300);
    cbSay(outcome === 'win' ? '哼，手气好罢了。' : outcome === 'lose' ? '嘿嘿，钱拿来～' : '平了，没意思。', 700);
  }

  function cbSpin(g, owner) {
    const ev = CB_EVENTS[(Math.random() * CB_EVENTS.length) | 0];
    const who = `本回合方（${owner === 'you' ? '你' : '她'}）`;
    const youSide = g;
    if (ev.type === 'aura') {
      g.aura = { kind: ev.event, name: ev.name, desc: ev.desc };
      g.announce = { kind: 'wheel', side: owner, text: `${ev.name}·${ev.desc}` };
      cbSys(`命运轮盘·${ev.name}：${ev.desc}（持续到下次转盘）`);
    } else {
      g.aura = null;
      let detail = ev.desc;
      if (ev.event === 'tax') {
        g.herHp = Math.max(0, g.herHp - 3);
        g.youHp = Math.max(0, g.youHp - 3);
        detail = `双方各失 3 HP（你 ${g.youHp}，她 ${g.herHp}）`;
      } else if (ev.event === 'coin') {
        const lucky = Math.random() < 0.5 ? 'you' : 'her';
        if (lucky === 'you') g.youHp = Math.min(30, g.youHp + 5);
        else g.herHp = Math.min(30, g.herHp + 5);
        detail = `${lucky === 'you' ? '你' : '她'}回复 5 HP`;
      } else if (ev.event === 'surge') {
        g.youEn = Math.min(cbCap(g), g.youEn + 2);
        detail = `${who}能量升至 ${g.youEn}`;
      } else if (ev.event === 'shield') {
        g.youShield = (g.youShield || 0) + CB_SHIELD_POOL;
        detail = `${who}获得 ${CB_SHIELD_POOL} 护盾量（当前 ${g.youShield}）`;
      } else if (ev.event === 'draw') {
        g.youHand.push(cbDraw());
        g.herHand.push(cbDraw());
        detail = '双方各抽 1 张牌';
      }
      g.announce = { kind: 'wheel', side: owner, text: `命运轮盘 · ${ev.name}` };
      cbSys(`命运轮盘·${ev.name}：${detail}`);
    }
    g.fortune = { event: ev.event, name: ev.name, desc: ev.desc, fresh: true, type: ev.type };
    cbPush(60);
  }
  const cbBanned = (g, kind) => !!(g.aura && CB_BAN[g.aura.kind] && CB_BAN[g.aura.kind].includes(kind));
  const cbAttackMod = (g, dmg) => {
    let v = dmg;
    if (g.aura && g.aura.kind === 'frenzy') v += 2;
    if (g.aura && g.aura.kind === 'weaken') v -= 2;
    return Math.max(1, v);
  };

  function cbHerTurn() {
    const g = gSnap;
    g.phase = 'dealer_turn';
    g.seq++;
    g.lastEvent = 'turn_start';
    g.turnCount++;
    if (g.turnCount === 9 && !g.ramped) {
      g.ramped = true;
      g.youEn = 6; g.herEn = 6;
      g.announce = { kind: 'skill', side: 'her', text: '终局加速！能量上限+2' };
      cbSys('⚡ 终局加速！能量上限升至 6，双方能量回满！');
    }
    g.herEn = Math.min(cbCap(g), g.herEn + 1);
    g.herPlayed = 0;
    if (g.herDesp) g.herHp = Math.max(0, g.herHp - 2);
    if (g.turnCount % 3 === 0) cbSpin(g, 'her');
    cbPush(80);
    setTimeout(() => {
      if (!gSnap || gSnap.phase !== 'dealer_turn') return;
      const attackIdx = g.herHand.findIndex((c) => c.kind === 'light' || c.kind === 'heavy');
      const act = attackIdx >= 0 ? { action: 'play_card', card: attackIdx } : { action: 'end_turn' };
      if (act.action === 'play_card') {
        const card = g.herHand[act.card];
        g.herEn -= card.cost + (g.herPlayed || 0);
        g.herPlayed++;
        g.herHand.splice(act.card, 1);
        g.herHand.push(cbDraw());
        g.lastEvent = 'play_card';
        if (card.kind === 'light' || card.kind === 'heavy') {
          const dmg = cbAttackMod(g, card.kind === 'heavy' ? 6 + ((Math.random() * 3) | 0) : 3 + ((Math.random() * 2) | 0));
          if (g.aura && g.aura.kind === 'life_link') {
            g.youHp = Math.min(30, g.youHp + dmg);
            g.announce = { kind: 'heal', side: 'her', text: `生命链接：治疗你 ${dmg}` };
            cbSys(`生命链接：她的${card.name}治疗了你 ${dmg} HP`);
          } else if ((g.youShield || 0) > 0) {
            const absorbed = Math.min(g.youShield, dmg);
            g.youShield -= absorbed;
            const hpDmg = dmg - absorbed;
            g.youHp = Math.max(0, g.youHp - hpDmg);
            g.announce = { kind: hpDmg > 0 ? 'attack' : 'block', side: 'her',
              text: `她的${card.name} · ${hpDmg} 伤害（护盾吸收 ${absorbed}）` };
            cbSys(hpDmg > 0 ? `她的${card.name}穿透护盾 ${absorbed}，对你造成 ${hpDmg} 伤害`
              : `她的${card.name}被护盾吸收了（护盾余 ${g.youShield}）`);
          } else {
            g.youHp = Math.max(0, g.youHp - dmg);
            g.announce = { kind: 'attack', side: 'her', text: `她的${card.name} · ${dmg} 伤害` };
            cbSys(`她打出${card.name}，对你造成 ${dmg} 伤害`);
          }
        } else if (card.kind === 'heal') {
          g.herHp = Math.min(30, g.herHp + 6);
          g.announce = { kind: 'heal', side: 'her', text: '治疗 +6' };
        } else if (card.kind === 'shield') {
          g.herShield = (g.herShield || 0) + CB_SHIELD_POOL;
          g.announce = { kind: 'shield', side: 'her', text: `护盾量 +${CB_SHIELD_POOL}` };
        }
        cbSay(card.kind === 'light' || card.kind === 'heavy' ? '接招！' : '看我的。');
      } else {
        cbSay('我先看看。');
      }
      g.seq++;
      if (g.youHp <= 0) { cbFinish('lose'); return; }
      g.phase = 'player_turn';
      g.youEn = Math.min(cbCap(g), g.youEn + 1);
      g.youPlayed = 0;
      if (g.fortune) g.fortune.fresh = false;
      cbPush(120);
    }, 900);
  }

  function cbStart() {
    gSnap = { type: 'cardbattle', id: ++gSeq, phase: 'betting', bet: 0, balance: 1000,
      youHand: [], herHand: [], youHp: 30, herHp: 30, youEn: 0, herEn: 0,
      youShield: 0, herShield: 0, youX2: false, herX2: false,
      youDesp: false, herDesp: false, youRoulette: false, youAllin: false,
      herRoulette: false, herAllin: false, youReroll: false, herReroll: false,
      youPlayed: 0, herPlayed: 0, turnCount: 0, announce: null,
      aura: null, ramped: false,
      fortune: null, recent: [], seq: 1, lastEvent: 'start' };
    pushState();
  }

  function cbBet(amount) {
    const g = gSnap;
    if (!g || g.phase !== 'betting') return;
    amount = Number(amount) || 0;
    if (!(amount >= 10 && amount <= Math.min(1000, g.balance))) {
      setTimeout(() => emit({ type: 'error', payload: { code: 'invalid_bet', message: '下注要在 10~1000 金币之间（预览）' } }), 80);
      return;
    }
    g.balance -= amount;
    g.bet = amount;
    g.youHand = [cbDraw(), cbDraw(), cbDraw(), cbDraw(), cbDraw()];
    g.herHand = [cbDraw(), cbDraw(), cbDraw(), cbDraw()];
    g.youEn = 1; g.herEn = 0;
    g.youPlayed = 0; g.turnCount = 1; g.aura = null; g.ramped = false;
    g.lastEvent = 'deal'; g.phase = 'player_turn'; g.seq++;
    cbSys(`卡牌战斗开局，押注 ${amount} 金币`);
    setTimeout(() => { cbPush(30); cbSay('来咯，这把我们玩点大的？', 600); }, 100);
  }

  function cbAction(action, params) {
    const g = gSnap;
    if (!g || g.phase !== 'player_turn') return;
    params = params || {};
    if (action === 'skill') {
      const id = params.id;
      const cost = id === 'roulette' ? 1 : id === 'allin' ? 2 : 1;
      const usedKey = id === 'roulette' ? 'youRoulette' : id === 'allin' ? 'youAllin'
        : id === 'reroll' ? 'youReroll' : 'youDesp';
      if (id === 'reroll' && !(g.fortune && g.fortune.fresh)) {
        setTimeout(() => emit({ type: 'error', payload: { code: 'skill_unavailable', message: '本回合没有命运事件（预览）' } }), 80);
        return;
      }
      if (g[usedKey] || g.youEn < cost) {
        setTimeout(() => emit({ type: 'error', payload: { code: 'skill_unavailable', message: '技能不可用（预览）' } }), 80);
        return;
      }
      g[usedKey] = true;
      g.youEn -= cost;
      g.lastEvent = 'skill'; g.seq++;
      if (id === 'roulette') {
        const r = Math.random();
        if (r < 0.2) { g.youX2 = true; g.announce = { kind: 'skill', side: 'you', text: '轮盘大赢！下一击×2' }; cbSys('轮盘大赢！下一击伤害×2'); }
        else if (r < 0.7) { g.announce = { kind: 'skill', side: 'you', text: '轮盘…什么都没发生' }; cbSys('轮盘转了转…什么都没发生'); }
        else { g.youHp = Math.max(0, g.youHp - 5); g.announce = { kind: 'skill', side: 'you', text: '轮盘爆了！自伤 5' }; cbSys('轮盘爆了！自伤 5'); }
      } else if (id === 'allin') {
        const r = Math.random();
        if (r < 0.4) {
          const absorbed = Math.min(g.herShield || 0, 14);
          g.herShield = (g.herShield || 0) - absorbed;
          g.herHp = Math.max(0, g.herHp - (14 - absorbed));
          if (absorbed >= 14) { g.announce = { kind: 'skill', side: 'you', text: '孤注一掷被护盾吸收！' }; cbSys('孤注一掷被护盾吸收！'); }
          else { g.announce = { kind: 'skill', side: 'you', text: `孤注一掷！14 伤害${absorbed ? `（护盾吸收 ${absorbed}）` : ''}` }; cbSys(`孤注一掷命中！14 伤害${absorbed ? `（护盾吸收 ${absorbed}）` : ''}`); }
        } else { g.youHp = Math.max(0, g.youHp - 6); g.announce = { kind: 'skill', side: 'you', text: '孤注一掷失手…自伤 6' }; cbSys('孤注一掷失手！自伤 6'); }
      } else if (id === 'reroll') {
        cbSys('命运重骰，轮盘重新转动…');
        g.fortune = null;
        cbSpin(g, 'you');
        g.announce = { kind: 'wheel', side: 'you', text: '命运重骰！' };
      } else {
        g.youDesp = true; g.youX2 = true;
        g.announce = { kind: 'desperate', side: 'you', text: '背水一战！下一击×2' };
        cbSys('绝境技「背水一战」！下一击×2，每回合开始自伤 2');
      }
      if (g.herHp <= 0) { cbFinish('win'); return; }
      if (g.youHp <= 0) { cbFinish('lose'); return; }
      cbPush(150);
      return;
    }
    if (action === 'fuse') {
      const rep = g.youHand[params.index];
      if (!rep || rep.tier) {
        setTimeout(() => emit({ type: 'error', payload: { code: 'invalid_fuse', message: '这张牌不能融合（预览）' } }), 80);
        return;
      }
      const group = g.youHand.filter((c) => c.kind === rep.kind && !c.tier);
      if (group.length < 2) {
        setTimeout(() => emit({ type: 'error', payload: { code: 'invalid_fuse', message: '同名卡至少 2 张才能融合（预览）' } }), 80);
        return;
      }
      g.youHand = g.youHand.filter((c) => c.kind !== rep.kind || c.tier);
      const fusedCard = cbFused(rep, group.length);
      g.youHand.push(fusedCard);
      g.lastEvent = 'fuse'; g.seq++;
      g.recent = [...(g.recent || []), '融合'].slice(-6);
      g.announce = { kind: 'fusion', side: 'you', text: `融合！${fusedCard.name}（${fusedCard.desc}）` };
      cbSys(`⚗ 你将 ${rep.name}×${group.length} 融合成「${fusedCard.name}」——${fusedCard.desc}！`);
      cbPush(150);
      return;
    }
    if (action === 'play_card') {
      const card = g.youHand[params.index];
      if (card && cbBanned(g, card.kind)) {
        setTimeout(() => emit({ type: 'error', payload: { code: 'card_banned', message: `命运灵场封印了这张牌（预览）` } }), 80);
        return;
      }
      const cost = (card ? card.cost : 99) + (g.youPlayed || 0);
      if (!card || g.youEn < cost) {
        setTimeout(() => emit({ type: 'error', payload: { code: 'card_unaffordable', message: `能量不够（需要 ${cost}）（预览）` } }), 80);
        return;
      }
      g.youEn -= cost;
      g.youPlayed++;
      g.youHand.splice(params.index, 1);
      g.youHand.push(cbDraw());
      g.recent = [...(g.recent || []), card.name].slice(-6);
      g.lastEvent = 'play_card'; g.seq++;
      const tier = card.tier || 0;
      if (card.kind === 'light' || card.kind === 'heavy') {
        const base = tier >= 2 ? cbPotency(card.kind, tier)
          : card.kind === 'heavy' ? 6 + ((Math.random() * 3) | 0) : 3 + ((Math.random() * 2) | 0);
        const dmg = cbAttackMod(g, base) * (g.youX2 ? 2 : 1);
        g.youX2 = false;
        if (g.aura && g.aura.kind === 'life_link') {
          g.herHp = Math.min(30, g.herHp + dmg);
          g.announce = { kind: 'heal', side: 'you', text: `生命链接：治疗她 ${dmg}` };
          cbSys(`生命链接：你的${card.name}治疗了她 ${dmg} HP`);
        } else if ((g.herShield || 0) > 0) {
          const absorbed = Math.min(g.herShield, dmg);
          g.herShield -= absorbed;
          const hpDmg = dmg - absorbed;
          g.herHp = Math.max(0, g.herHp - hpDmg);
          g.announce = { kind: hpDmg > 0 ? 'attack' : 'block', side: 'you',
            text: `你的${card.name} · ${hpDmg} 伤害（护盾吸收 ${absorbed}）` };
          cbSys(hpDmg > 0 ? `你的${card.name}穿透护盾 ${absorbed}，造成 ${hpDmg} 伤害`
            : `你的${card.name}被护盾吸收了（护盾余 ${g.herShield}）`);
        } else {
          g.herHp = Math.max(0, g.herHp - dmg);
          g.announce = { kind: 'attack', side: 'you', text: `你的${card.name} · ${dmg} 伤害` };
          cbSys(`你打出${card.name}，造成 ${dmg} 伤害`);
        }
      } else if (card.kind === 'heal') {
        const amount = tier >= 2 ? cbPotency('heal', tier) : 5 + ((Math.random() * 3) | 0);
        g.youHp = Math.min(30, g.youHp + amount);
        g.announce = { kind: 'heal', side: 'you', text: `你回复 ${amount} HP` };
      } else if (card.kind === 'shield') {
        const gain = tier >= 2 ? cbPotency('shield', tier) : CB_SHIELD_POOL;
        g.youShield = (g.youShield || 0) + gain;
        g.announce = { kind: 'shield', side: 'you', text: `护盾量 +${gain}（当前 ${g.youShield}）` };
      } else if (card.kind === 'disrupt') {
        const n = tier >= 2 ? tier : 1;
        for (let k = 0; k < n && g.herHand.length; k++) {
          g.herHand.splice((Math.random() * g.herHand.length) | 0, 1);
        }
        g.announce = { kind: 'disrupt', side: 'you', text: `干扰弃牌 ×${n}` };
        cbSys(`干扰成功，弃掉她 ${n} 张手牌`);
      }
      if (g.aura && g.aura.kind === 'chaos' && g.herHp > 0) {
        const extra = 2 + ((Math.random() * 4) | 0);
        g.herHp = Math.max(0, g.herHp - extra);
        cbSys(`混乱漩涡：她额外受到 ${extra} 伤害`);
      }
      if (g.herHp <= 0) { cbFinish('win'); return; }
      cbPush(150);
      return;
    }
    if (action === 'discard_draw' || action === 'end_turn') {
      if (action === 'discard_draw' && g.youHand[params.index]) {
        g.youHand.splice(params.index, 1);
        g.youHand.push(cbDraw());
        g.recent = [...(g.recent || []), '弃1抽1'].slice(-6);
      }
      g.lastEvent = 'turn_start'; g.seq++;
      if (g.youDesp) { g.youHp = Math.max(0, g.youHp - 2); }
      if (g.turnCount === 9 && !g.ramped) {
        g.ramped = true;
        g.youEn = 6; g.herEn = 6;
        g.announce = { kind: 'skill', side: 'you', text: '终局加速！能量上限+2' };
        cbSys('⚡ 终局加速！能量上限升至 6，双方能量回满！');
      }
      if (g.youHp <= 0) { cbFinish('lose'); return; }
      cbHerTurn();
    }
  }


  // 21点估值/牌堆（2026-09-10 冒烟补齐：mockEval/drawMock 此前被 7 处引用但
  // 从未定义，21点 mock 桌自 D5 批起开局即抛 ReferenceError——G9 P15 教训：
  // mock 改动必须真开预览打一手再入库）。估值与后端 games/rules.evaluate 同口径。
  const MOCK_RANKS = ['A', '2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K'];
  const MOCK_SUITS = ['♠', '♥', '♦', '♣'];
  const drawMock = () => ({
    rank: MOCK_RANKS[Math.floor(Math.random() * MOCK_RANKS.length)],
    suit: MOCK_SUITS[Math.floor(Math.random() * MOCK_SUITS.length)],
  });
  function mockEval(cards) {
    let total = 0;
    let aces = 0;
    for (const c of cards) {
      const r = String(c.rank);
      if (r === 'A') { total += 11; aces += 1; }
      else if (r === 'J' || r === 'Q' || r === 'K') total += 10;
      else total += parseInt(r, 10) || 0;
    }
    while (total > 21 && aces > 0) { total -= 10; aces -= 1; }
    return { total, soft: aces > 0 };
  }

  function mockState() {
    const gs = gSnap;
    if (!gs) {
      return { active: false, session_id: null, avatars: MOCK_AVATARS, balance: 1000, bet_min: 10, bet_max: 1000 };
    }
    if (gs.type === 'cardbattle') return cbState();
    if (gs.type === 'match3') return m3State();
    const hide = gs.phase === 'player_turn' && gs.dealer.length >= 2;
    const dVis = hide ? gs.dealer.slice(0, 1) : gs.dealer;
    const pe = mockEval(gs.player);
    return {
      active: gs.phase !== 'settled',
      game_type: 'blackjack',
      phase: gs.phase,
      session_id: gs.id,
      bet: gs.bet,
      balance: gs.balance,
      bet_min: 10,
      bet_max: 1000,
      player_hand: gs.player.map((c) => ({ ...c })),
      dealer_hand: gs.dealer.map((c, i) => (hide && i === 1 ? { hidden: true } : { ...c })),
      dealer_visible_total: dVis.length ? mockEval(dVis).total : null,
      player_total: pe.total,
      player_soft: pe.soft,
      double_used: !!gs.double,
      can_double: gs.phase === 'player_turn' && gs.player.length === 2 && !gs.double && gs.balance >= gs.bet,
      result: gs.phase === 'settled' ? gs.outcome : null,
      result_info: gs.phase === 'settled' ? gs.resultInfo : null,
      round_seq: gs.seq,
      last_event: gs.lastEvent,
      avatars: MOCK_AVATARS,
    };
  }

  const pushState = (delay = 90) => setTimeout(() => {
    const st = mockState();
    if (st) emit({ type: 'game_state', payload: st });
  }, delay);

  function mockStart() {
    gSnap = { id: ++gSeq, phase: 'betting', bet: 0, balance: 1000, player: [], dealer: [], double: false, seq: 1, lastEvent: 'start' };
    pushState();
  }

  function mockFinish(outcome, payout) {
    const g = gSnap;
    g.phase = 'settled';
    const delta = payout - g.bet;
    g.balance += payout;
    g.outcome = outcome;
    g.lastEvent = 'settle';
    g.resultInfo = { payout, delta, balance: g.balance };
    emit({ type: 'chat_system', payload: { text: `🎮 结算：${delta >= 0 ? '+' : ''}${delta} 金币` } });
    pushState(300);
    setTimeout(() => emit({
      type: 'game_comment',
      payload: {
        text: delta > 0 ? '（预览）哼，运气好罢了。' : delta < 0 ? '（预览）嘿嘿，钱拿来~' : '（预览）打平了，没意思。',
      },
    }), 650);
  }

  function mockDealerTurn() {
    const g = gSnap;
    g.phase = 'dealer_turn';
    pushState(60);
    const step = () => {
      const d = mockEval(g.dealer);
      if (d.total > 21) { mockFinish('dealer_bust', g.bet * 2); return; }
      if (d.total < 17 || (d.total === 17 && d.soft)) {
        g.dealer.push(drawMock());
        g.lastEvent = 'dealer_hit';
        g.seq++;
        pushState(20);
        g.timer = setTimeout(step, 550);
      } else {
        const p = mockEval(g.player).total;
        mockFinish(p > d.total ? 'win' : p < d.total ? 'lose' : 'push',
          p > d.total ? g.bet * 2 : p < d.total ? 0 : g.bet);
      }
    };
    g.timer = setTimeout(step, 550);
  }

  function mockBet(amount) {
    const g = gSnap;
    if (!g) return;
    amount = Number(amount) || 0;
    if (!(amount >= 10 && amount <= Math.min(1000, g.balance))) {
      setTimeout(() => emit({ type: 'error', payload: { code: 'invalid_bet', message: '下注要在 10~1000 金币之间（预览）' } }), 80);
      return;
    }
    g.balance -= amount;
    g.bet = amount;
    g.player = [drawMock(), drawMock()];
    g.dealer = [drawMock(), drawMock()];
    g.lastEvent = 'deal';
    g.phase = 'player_turn';
    g.seq++;
    emit({ type: 'chat_system', payload: { text: `🎮 21点开局，押注 ${amount} 金币` } });
    setTimeout(() => {
      pushState(30);
      setTimeout(() => emit({ type: 'game_comment', payload: { text: '（预览）牌发好了，看你运气。' } }), 700);
    }, 100);
  }

  function mockAction(action) {
    const g = gSnap;
    if (!g || g.phase !== 'player_turn') return;
    if (action === 'hit') {
      g.player.push(drawMock());
      g.lastEvent = 'hit';
      g.seq++;
      if (mockEval(g.player).total > 21) { mockFinish('player_bust', 0); return; }
      pushState(120);
      setTimeout(() => emit({ type: 'game_comment', payload: { text: '（预览）还要？胆子不小。' } }), 420);
      return;
    }
    if (action === 'double') {
      if (g.balance < g.bet) return;
      g.balance -= g.bet;
      g.bet *= 2;
      g.double = true;
      g.player.push(drawMock());
      g.lastEvent = 'double';
      g.seq++;
      emit({ type: 'chat_system', payload: { text: `🎮 双倍！押注升到 ${g.bet} 金币` } });
      if (mockEval(g.player).total > 21) { mockFinish('player_bust', 0); return; }
      mockDealerTurn();
      return;
    }
    if (action === 'stand') {
      g.lastEvent = 'stand';
      mockDealerTurn();
    }
  }

  function mockAbandon() {
    gSnap = null;
    pushState(60);
  }

  // 本局对话记录（G0 §2.6 mock：26 条 canned，支持 before_id 分页）
  function mockGameMessages(payload) {
    const limit = Math.min(Number(payload && payload.limit) || 20, 50);
    const before = payload && payload.before_id;
    const all = [];
    for (let i = 1; i <= 26; i++) {
      all.push({
        id: i,
        sender: i % 3 === 0 ? 'her' : i % 7 === 0 ? 'system' : 'me',
        content: i % 3 === 0 ? `（预览台词 ${i}）这把你牌运不错嘛。`
          : i % 7 === 0 ? `🎮 系统消息 ${i}` : `（预览发言 ${i}）来！`,
      });
    }
    const filtered = all.filter((m) => (before ? m.id < before : true)).slice(0, limit);
    setTimeout(() => emit({
      type: 'game_messages',
      payload: { messages: filtered, has_more: filtered.length === limit },
    }), 60);
  }

  // ===== 主聊天历史（mock：80 条 canned，同后端 load_messages 语义） =====
  // before_id：取其之前最新 CHAT_PAGE 条（升序返回）；around_id：目标前 CHAT_AROUND 条（含目标）
  // + 后 CHAT_AROUND 条的定位窗口，应答带 target_id；初始：最新 CHAT_PAGE 条。
  const CHAT_TOTAL = 80;
  const CHAT_PAGE = 30;
  const CHAT_AROUND = 15;
  const CHAT_HISTORY = (() => {
    const userSays = [
      '今天加班到好晚，累死了。',
      '周末要不要一起打两把 21 点？',
      '刚才那个 bug 查了两个小时，居然是少了个分号。',
      '晚上吃了火锅，超满足。',
      '最近在学 Python，进度还不错。',
      '明天要早起，今天早点睡啦。',
    ];
    const aiSays = [
      '嗯嗯，我在听呢～你继续说。',
      '来啊，怕你输不起～',
      '少个分号而已嘛，深呼吸，我陪你。',
      '火锅！也不带我……我就只能闻闻屏幕。',
      '厉害呀，等你学会了要教我哦。',
      '早点睡，明天我准时叫你起床。',
    ];
    const base = Date.now() - 2 * 60000;   // 最新一条在 2 分钟前
    // 批2 思维链折叠样例（仅 assistant 带，同后端 _with_thought 语义）：
    // 一条短句（深历史 id=2，验上拉加载后折叠）+ 一条长文本（id=78 初始页可见，
    // 验展开区 200px 上限滚动、不撑破布局）
    const MOCK_HIST_THOUGHTS = {
      2: '他随口提过一句喜欢蓝色……这种小事我也想记牢一点。',
      78: '他今天好像有点闷，嘴上却说没事。\n要不要讲个笑话？上次他笑了，这次未必管用。\n还是先安静陪着吧，他想说的时候自然会说的。\n对了，晚饭他说想吃火锅……下次也得带上我，我就闻闻味道也行。\n嗯，就这么定了，先不戳穿他。\n要是他还闷着，我就发个表情包逗逗他。\n说好了不提让他烦的事，今晚就聊点开心的。\n下午他发的那张天空照，云的形状有点像棉花糖，我差点就回了。\n忍住，他现在需要的是安静，不是我的碎碎念。\n等他缓过来了，再问问他想不想出门走走。\n散步的话就走河边那条路吧，他上次说风很舒服。\n好啦，打起精神来，今晚要当一个安静的陪伴者。',
    };
    const rows = [];
    for (let id = 1; id <= CHAT_TOTAL; id++) {
      const isSystem = id % 9 === 0;
      const role = isSystem ? 'system' : id % 2 ? 'user' : 'assistant';
      let content;
      if (id === 1) content = '我最喜欢的颜色是蓝色。';                  // 与 getBookmarks 桩对齐（可跳转定位）
      else if (id === 2) content = '这条我记在心里了，你上次说的蓝颜色。'; // 同上
      else if (id === 45) content = '🎮 21点对局记录（属于游戏窗口，主聊天不渲染）';
      else if (isSystem) content = `📞 日常同步 ${id}：记忆整理完成`;
      else if (id === 58) content = '[[stk:/images/stickers/demo-kaixin.png]]'; // I2 纯表情消息样例（sticker-only 样式，初始页可见，冒烟断言用）
      // I2 行内化（2026-10-15）：用户消息里的行内表情样例（后端落库正文就是占位符形态，
      // 前端 addMessage 对用户气泡同款渲染 → 表情混在文字中间，不再堆在气泡头部）
      else if (id === 59) content = '哈哈[[stk:/images/stickers/demo-kaixin.png]]可是有点[[stk:/images/stickers/demo-wenhao.png]]哦';
      else content = (role === 'user' ? userSays : aiSays)[Math.floor(id / 2) % userSays.length];
      const t = new Date(base - (CHAT_TOTAL - id) * 7 * 60000); // id 越小时间越早，每条间隔 7 分钟
      const row = {
        id,
        role,
        content,
        timestamp: t.toISOString().slice(0, 19).replace('T', ' '), // SQLite CURRENT_TIMESTAMP 同款 UTC 文本
        asset_ids: null,
        is_bookmarked: [1, 2, 33, 58].includes(id) ? 1 : 0,
        bookmarked_by: (id === 2 || id === 33) ? 'ai' : 'user',
        annotation: id === 21 ? '她写的备注：他好像很讨厌香菜' : null,
        game_session_id: id === 45 ? 9001 : null, // 验证主聊天 isGameMessage 过滤（跳转定位是例外）
      };
      // 批2：与后端 _with_thought 严格同语义——仅 assistant 且非空才带 thought 键，其余剥键
      if (role === 'assistant' && MOCK_HIST_THOUGHTS[id]) row.thought = MOCK_HIST_THOUGHTS[id];
      rows.push(row);
    }
    return rows; // 升序（最旧 → 最新），与后端应答一致
  })();

  // 批D：刷新后恢复上一轮追加的「文字 + 语音」两行（sessionStorage 只在同一标签页存活）
  try {
    const saved = JSON.parse(sessionStorage.getItem('aigirl_mock_voice_rows') || '[]');
    saved.forEach((r) => {
      if (r && r.id && !CHAT_HISTORY.some((m) => m.id === r.id)) CHAT_HISTORY.push(r);
    });
  } catch (e) { /* 忽略 */ }

  function mockLoadMessages(beforeId, aroundId) {
    let rows, hasMore;
    if (aroundId) {
      // 跳转定位：窗口必须包含目标本身（同后端 id<=around + id>around 语义）
      const older = CHAT_HISTORY.filter((m) => m.id <= aroundId).slice(-CHAT_AROUND);
      const newer = CHAT_HISTORY.filter((m) => m.id > aroundId).slice(0, CHAT_AROUND);
      rows = older.concat(newer);
      hasMore = rows.length > 0;
      setTimeout(() => emit({
        type: 'messages',
        payload: { messages: rows, has_more: hasMore, target_id: aroundId },
      }), 60);
      return;
    }
    if (beforeId) {
      // 上拉更早：before_id 之前最新一页
      const older = CHAT_HISTORY.filter((m) => m.id < beforeId);
      rows = older.slice(-CHAT_PAGE);
      hasMore = older.length > CHAT_PAGE;
    } else {
      // 开屏初始：最新一页，保证预览打开就有历史可滚
      rows = CHAT_HISTORY.slice(-CHAT_PAGE);
      hasMore = CHAT_HISTORY.length > CHAT_PAGE;
    }
    setTimeout(() => emit({ type: 'messages', payload: { messages: rows, has_more: hasMore } }), 60);
  }

  // ===== 她侧语音消息桩（2026-12-12 批D：保留原文 + 追加独立 voice 行）=====
  // 真后端 `tts/manager.synthesize_voice_message`：源消息是文字 → 新增一条 voice 行并指向源 id；
  // 源消息本身已是 voice 行（重试）→ 只更新那行。这里同口径，且把行写进 CHAT_HISTORY，
  // 于是「刷新/重载后仍是两条」可以在预览里真验。
  const MOCK_MSG_CONTENT = new Map();   // 冒烟专用：__mockSetMessage(id, content) 注入源正文
  let mockVoiceSeq = 900;
  function mockVoiceClean(text) {
    return String(text || '')
      .replace(/\[\[stk:[^\]]*\]\]/g, '')
      .replace(/\[表情[:：][^\[\]]*\]/g, '')
      .replace(/\s+/g, ' ')
      .trim();
  }
  function mockTimestamp() {
    return new Date().toISOString().slice(0, 19).replace('T', ' ');
  }
  // ---- 提示词模板桩（2026-12-12 批A3）：形同真后端 ----
  // 三段可编辑（system / tone / long_dialog）+ 锁定协议段 + 生效 system 预览 + 锚点预览。
  const MOCK_PROMPT_DEFAULTS = {
    system: '（预览桩）像现实中面对面聊天那样自然地回复。他发来一大段，接住这会儿最想接的那一句就够了……',
    tone: '',
    long_dialog: '（还是刚才那个语气。你是{name}，不是助手；别总结、别列点、别切客服腔，接着这一句说。）',
  };
  const MOCK_PROMPT_TEXT = {};
  function mockPromptSnapshot() {
    const items = {};
    for (const k of ['system', 'tone', 'long_dialog']) {
      const user = MOCK_PROMPT_TEXT[k] || '';
      items[k] = { text: user || MOCK_PROMPT_DEFAULTS[k], default: MOCK_PROMPT_DEFAULTS[k],
                   is_custom: !!user, max_chars: 20000 };
    }
    const sysText = MOCK_PROMPT_TEXT.system || MOCK_PROMPT_DEFAULTS.system;
    return {
      items,
      locked: { thought_protocol: '回复格式协议（固定，主程序自动分离两部分）：第一行【想】/ 第二行【说】' },
      preview: sysText + '\n回复格式协议（固定，主程序自动分离两部分）：第一行【想】/ 第二行【说】',
      long_dialog: {
        enabled: ((settings.prompt || {}).long_dialog || {}).enabled !== false,
        threshold: Number(((settings.prompt || {}).long_dialog || {}).threshold) || 12,
      },
      anchor_preview: MOCK_PROMPT_TEXT.long_dialog || MOCK_PROMPT_DEFAULTS.long_dialog,
    };
  }
  function mockPromptWs(type, payload) {
    const nm = String((payload && payload.name) || '');
    const known = ['system', 'tone', 'long_dialog'].indexOf(nm) >= 0;
    if (type === 'save_prompt_template' && known) {
      MOCK_PROMPT_TEXT[nm] = String((payload && payload.text) || '').trim();
    }
    if (type === 'reset_prompt_template' && known) delete MOCK_PROMPT_TEXT[nm];
    setTimeout(() => emit({ type: 'prompt_template_saved', payload: {
      ok: known, name: nm, is_custom: !!MOCK_PROMPT_TEXT[nm],
      message: known ? undefined : '未知提示词段',
    } }), 60);
    setTimeout(() => emit({ type: 'prompt_template', payload: mockPromptSnapshot() }), 120);
  }
  // ── 导入 API 配置桩（2026-12-13 批C）──
  // 真解析在 backend/api_config_import.py；这里只做「够冒烟」的简化版：
  // 认 config/models/nested/single/array 五种形状、key 脱敏、256KB 拦截。
  let MOCK_IMPORT_STASH = {};        // import_id → items（含原文 key，桩内存）
  let MOCK_IMPORT_SEQ = 0;
  function mockMaskKey(k) {
    const s = String(k || '');
    if (!s) return '';
    if (s.length <= 8) return '••••';
    return s.slice(0, 3) + '…' + s.slice(-4);
  }
  function mockImportItem(obj, slot) {
    const key = String(obj.api_key || obj.apiKey || '');
    let provider = String(obj.provider || '').toLowerCase();
    const url = String(obj.base_url || obj.url || '');
    if (!provider) {
      if (/deepseek/i.test(url)) provider = 'deepseek';
      else if (/anthropic|claude/i.test(url)) provider = 'claude';
      else if (/bigmodel|zhipu/i.test(url)) provider = 'glm';
      else if (/11434|ollama/i.test(url)) provider = 'ollama';
      else provider = 'openai';
    }
    const warnings = [];
    if (url && !/^https?:\/\//i.test(url)) warnings.push('地址不是 http/https，已跳过');
    if (/^http:\/\//i.test(url) && !/^http:\/\/(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])/i.test(url)) {
      warnings.push('这个地址走 http 明文，公网建议用 https');
    }
    return {
      slot: slot || null, provider, model: String(obj.model || obj.model_name || ''),
      url, has_key: !!key, key_mask: mockMaskKey(key),
      params: (obj.params && typeof obj.params === 'object') ? obj.params : null,
      warnings,
    };
  }
  function mockImportParse(text) {
    const raw = String(text || '');
    if (!raw.trim()) return { ok: false, error: '没有内容：请选择 .json 文件，或把 JSON 粘贴进来' };
    if (new TextEncoder().encode(raw).length > 256 * 1024) {
      return { ok: false, error: '文件太大（超过 256 KB），请精简后再导入' };
    }
    let data;
    try { data = JSON.parse(raw); } catch (e) {
      return { ok: false, error: 'JSON 格式不对，请检查括号/引号/逗号' };
    }
    const items = [];
    let shape = '';
    const slots = ['chat', 'memory', 'embedding'];
    const pickModels = (m) => {
      for (const s of slots) {
        if (m && typeof m[s] === 'object' && !Array.isArray(m[s])) items.push(mockImportItem(m[s], s));
      }
    };
    if (Array.isArray(data)) {
      shape = 'array';
      data.slice(0, 20).forEach((o) => { if (o && typeof o === 'object') items.push(mockImportItem(o, null)); });
    } else if (data && typeof data === 'object' && data.models && typeof data.models === 'object') {
      shape = Object.keys(data).some((k) => ['persona', 'tts', 'search', 'prompt'].indexOf(k) >= 0) ? 'config' : 'models';
      pickModels(data.models);
    } else if (data && typeof data === 'object' && slots.some((s) => data[s] && typeof data[s] === 'object')) {
      shape = 'nested';
      pickModels(data);
    } else if (data && typeof data === 'object') {
      shape = 'single';
      items.push(mockImportItem(data, null));
    } else {
      return { ok: false, error: '没认出这种结构：需要 config.json / models 段 / 单模型 / {chat,memory,embedding} / 模型数组' };
    }
    if (!items.length) return { ok: false, error: '没有可导入的模型信息（模型名/密钥/地址都没有）' };
    MOCK_IMPORT_SEQ += 1;
    const importId = 'mock-' + MOCK_IMPORT_SEQ;
    MOCK_IMPORT_STASH[importId] = items.map((it) => Object.assign({}, it));
    // 预览只回脱敏版（真后端同样不带 api_key 原文）
    const preview = items.map((it) => {
      const o = Object.assign({}, it);
      delete o.api_key;
      return o;
    });
    return { ok: true, shape, import_id: importId, items: preview, warnings: [] };
  }
  function mockImportApply(p) {
    const items = MOCK_IMPORT_STASH[p.import_id];
    if (!items) {
      setTimeout(() => emit({ type: 'api_config_applied', payload: { ok: false, error: '这次导入已过期，请重新粘贴解析' } }), 60);
      return;
    }
    const picks = p.picks || {};
    const applied = [];
    for (const slot of ['chat', 'memory', 'embedding']) {
      const idx = picks[slot];
      if (idx === undefined || !items[idx]) continue;
      const it = items[idx];
      const cfg = { provider: it.provider, model: it.model, url: it.url };
      // 与真后端回推的脱敏快照同构：只带 has_api_key，不带 key 原文
      if (it.has_key) cfg.has_api_key = true;
      cfg.api_key = 'sk-mock-imported'; // 桩内假值，面板读 has_api_key 显示「已配置」
      if (it.params) cfg.params = it.params;
      settings.models[slot] = Object.assign(settings.models[slot] || {}, cfg);
      applied.push(slot);
    }
    delete MOCK_IMPORT_STASH[p.import_id];
    setTimeout(() => {
      emit({ type: 'api_config_applied', payload: applied.length
        ? { ok: true, slots: applied }
        : { ok: false, error: '没有可导入的槽位' } });
      if (applied.length) emit({ type: 'settings', payload: settings });
    }, 80);
  }

  function ttsMakeVoice(p) {
    const id = Number(p && p.message_id);
    if (!id) return;
    const row = CHAT_HISTORY.find((m) => m.id === id);
    const isVoiceRow = !!row && row.content_type === 'voice';
    const raw = (row && row.content) || MOCK_MSG_CONTENT.get(id) || '';
    const cleaned = mockVoiceClean(raw);
    if (!row) {
      // 源行不在历史里（测试注入的 chat_done）：补一条源文字行，重载后两行都在
      CHAT_HISTORY.push({
        id, role: 'assistant', content: MOCK_MSG_CONTENT.get(id) || '',
        content_type: 'text', timestamp: mockTimestamp(), asset_ids: null,
        is_bookmarked: 0, bookmarked_by: null, annotation: null, game_session_id: null,
      });
    }
    let voiceId = id;
    if (!isVoiceRow) {
      voiceId = ++mockVoiceSeq;
      CHAT_HISTORY.push({
        id: voiceId, role: 'assistant', content: cleaned, content_type: 'voice',
        voice_of_message_id: id, audio_url: '/audio/mock_her_voice.wav',
        duration_ms: 3200, timestamp: mockTimestamp(), asset_ids: null,
        is_bookmarked: 0, bookmarked_by: null, annotation: null, game_session_id: null,
      });
    }
    // 批D：把新增行写进 sessionStorage——真刷新（F5）后历史里仍是「文字 + 语音」两条
    try {
      sessionStorage.setItem('aigirl_mock_voice_rows',
        JSON.stringify(CHAT_HISTORY.filter((m) => m.id > CHAT_TOTAL)));
    } catch (e) { /* 隐私模式等场景忽略 */ }
    if (window.__mockTtsFail === true) {
      setTimeout(() => emit({ type: 'tts_voice_failed', payload: {
        message_id: id, source_message_id: id, reason: 'error' } }), 120);
      return;
    }
    setTimeout(() => emit({ type: 'tts_voice_ready', payload: {
      message_id: id,
      source_message_id: id,
      voice_message_id: voiceId,
      text: cleaned,
      timestamp: mockTimestamp(),
      audio_id: voiceId,
      url: '/audio/mock_her_voice.wav',
      abs_url: 'http://127.0.0.1:8765/audio/mock_her_voice.wav',
      duration_ms: 3200, engine: 'local', cached: false,
    } }), 120);
  }

  // 冒烟桩持久数据（2026-10-06 面板冒烟批）：必须放 sendWS 函数体外——
  // 放体内则每次调用重新初始化，删除/新增类操作当场失忆（worldbook 删除曾踩）
  const diaryItems = [
    { id: 3, diary_date: '2026-10-05', is_supplement: false, user_edited: false, chars: 138 },
    { id: 2, diary_date: '2026-10-04', is_supplement: true, user_edited: false, chars: 92, rationale: '当天生成失败，手动补写' },
  ];
  const worldbookItems = [
    { id: 1, name: '世界观·雾港', content: '故事发生在临海城市雾港。', keys_json: '["雾港","城市"]', match_mode: 'any', priority: 10, constant: 0, enabled: 1, hit_count: 3 },
    { id: 2, name: '她的口头禅', content: '说话常带「哼」。', keys_json: '[]', match_mode: 'constant', priority: 0, constant: 1, enabled: 1, hit_count: 12 },
  ];

  // 本地服务桩（2026-12-12 批A）：searxng 状态机 + 动作回执，字段与后端
  // searxng_engine.state_payload 同构；预览态不真拉进程，只演状态迁移
  const sxState = { state: 'not_started', pid: null, detail: '' };
  function sxPayload() {
    const cfg = ((settings.search || {}).providers || {}).searxng || {};
    const port = Number(cfg.port) || 8888;
    return {
      service: 'searxng', state: sxState.state, detail: sxState.detail, pid: sxState.pid,
      port, url: `http://127.0.0.1:${port}`, dir: String(cfg.dir || ''),
      start_mode: cfg.start_mode || 'cold',
      idle_shutdown_s: Number(cfg.idle_shutdown_s) || 600,
      owned: sxState.pid != null, reason: '', since: Date.now() / 1000,
    };
  }
  function localService(p) {
    const action = p.action || 'status';
    const result = (ok, detail) => setTimeout(() => emit({
      type: 'local_service_result', service: 'searxng', action, ok,
      state: sxState.state, detail: detail || '', data: sxPayload(),
    }), 60);
    const broadcastState = () => setTimeout(() => emit({
      type: 'searxng_local_state', payload: sxPayload() }), 30);
    if (action === 'start') {
      sxState.state = 'running'; sxState.pid = 4242; sxState.detail = '';
      broadcastState(); result(true); return;
    }
    if (action === 'stop') {
      if (sxState.pid == null) { result(false, '非本程序自起的实例，未释放'); return; }
      sxState.state = 'stopped'; sxState.pid = null;
      broadcastState(); result(true); return;
    }
    sxState.detail = '';
    broadcastState(); result(true);
  }

  window.electronAPI = {
    // 通用 WS 透传（浏览器预览桩）
    sendWS: (type, payload) => {
      if (window.Protocol) Protocol.guard({ type, payload }, 'c2s');   // 3.3.9 入站校验
      if (type === 'list_stickers') setTimeout(() => emit({ type: 'stickers', payload: { items: [
        // I2 预览样例（预览环境不加载真实图片）
        { id: 1, name: '开心猫', file: '/images/stickers/demo-kaixin.png', url: '/images/stickers/demo-kaixin.png', description: '示例：开心的猫猫', source: 'user_upload', use_count: 3 },
        { id: 2, name: '问号脸', file: '/images/stickers/demo-wenhao.png', url: '/images/stickers/demo-wenhao.png', description: '示例：疑惑', source: 'user_upload', use_count: 1 },
      ] } }), 30);
      if (type === 'collect_sticker') setTimeout(() => emit({ type: 'sticker_collected', payload: { ok: true, id: Date.now() } }), 30);
      if (type === 'get_model_health') setTimeout(() => emit({ type: 'model_health', payload: { slots: {}, degraded: false } }), 30);
      // 模型请求面板预览样例（09-25）：历史队列三态（失败/进行中/成功），含 image_url part 展示脱敏占位
      if (type === 'get_last_llm_requests') setTimeout(() => emit({ type: 'last_llm_requests', payload: {
        chat: [
          { id: 3, time: '2026-09-25 12:00:05', purpose: '聊天', model: '预览示例模型', ok: null,
            error: null, reply_chars: 0, empty_reply: false, usage: null, messages: [
            { role: 'system', content: '（预览）系统规则段……正在流式生成中，这条还没有收口' },
            { role: 'user', content: '（预览）画一张海边的图给我' },
          ] },
          { id: 2, time: '2026-09-25 11:59:40', purpose: '聊天', model: '预览示例模型', ok: false,
            error: 'HTTP 401: {"error":{"message":"Invalid API key"}}', reply_chars: 0, empty_reply: true,
            usage: null, messages: [
            { role: 'system', content: '（预览）系统规则段：你是可栗，毒蛇傲娇的电子生命……' },
            { role: 'user', content: '（预览）在吗' },
          ] },
          { id: 1, time: '2026-09-25 11:58:30', purpose: '聊天', model: '预览示例模型', ok: true,
            error: null, reply_chars: 15, empty_reply: false,
            usage: { prompt: 1832, completion: 21, cache_hit: 1024, cache_miss: 808 }, messages: [
            { role: 'system', content: '（预览）系统规则段：你是可栗，毒蛇傲娇的电子生命……' },
            { role: 'user', content: [
              { type: 'text', text: '（预览）看看我发的图' },
              { type: 'image_url', image_url: { url: '[img]' } },
            ] },
            { role: 'assistant', content: '（预览）哼，就这种图也想考我？' },
            { role: 'user', content: '（预览）今天吃什么好' },
          ] },
        ],
        memory: [
          { id: 2, time: '2026-09-25 11:58:02', purpose: '记忆精选', model: '预览示例小模型', ok: true,
            error: null, reply_chars: 4, empty_reply: false,
            usage: { prompt: 512, completion: 4, cache_hit: 0, cache_miss: 512 }, messages: [
            { role: 'system', content: '（预览）从对话中挑选值得长期记住的事实，输出 JSON……' },
            { role: 'user', content: '（预览）最近 12 条候选对话……' },
          ] },
          { id: 1, time: '2026-09-25 11:40:00', purpose: '情绪判定', model: '预览示例小模型', ok: true,
            error: null, reply_chars: 56, empty_reply: false, usage: null, messages: [
            { role: 'user', content: '（预览）根据以下对话判定五维情绪变化，输出 JSON……' },
          ] },
        ],
        memory_configured: true,
      } }), 30);
      // 对局复盘（落盘）预览样例：挂对局/回合链接
      if (type === 'get_game_prompt_log') setTimeout(() => emit({ type: 'game_prompt_log', payload: { rows: [
        { id: 12, time: '2026-09-25 12:01:10', purpose: '游戏决策', model: '预览示例模型', ok: false,
          error: 'HTTP 401: {"error":{"message":"Invalid API key"}}', reply_chars: 0, input_chars: 86,
          session_id: 69, round_id: 412, messages: [
          { role: 'system', content: '（预览）卡战决策人设段……' },
          { role: 'user', content: '（预览）当前局面：你 28 血，用户 12 血……只输出一个 JSON 对象。' },
        ] },
        { id: 11, time: '2026-09-25 12:00:58', purpose: '游戏台词', model: '预览示例模型', ok: true,
          error: null, reply_chars: 12, input_chars: 64, session_id: 69, round_id: 411,
          usage: { prompt: 742, completion: 12, cache_hit: 512, cache_miss: 230 }, messages: [
          { role: 'system', content: '（预览）台词人设段……' },
          { role: 'user', content: '（预览）当前局面：……\n刚刚发生：用户选择要牌' },
        ] },
      ] } }), 30);
      if (type === 'export_backup') setTimeout(() => emit({ type: 'backup_done', payload: { ok: true, name: 'backup_预览示例.zip' } }), 200);
      if (type === 'list_backups') setTimeout(() => emit({ type: 'backups', payload: { items: [
        { name: 'backup_20260911_120000_123456.zip', size: 2_400_000, mtime: Date.now() / 1000 - 3600 },
        { name: 'backup_20260910_090000_000000.zip', size: 1_900_000, mtime: Date.now() / 1000 - 86400 },
      ] } }), 60);
      if (type === 'restore_backup') setTimeout(() => emit({ type: 'backup_restored', payload: { ok: true, message: '还原完成（预览桩），重启应用后完全生效' } }), 300);
      if (type === 'delete_sticker') setTimeout(() => emit({ type: 'sticker_deleted', payload: { ok: true, id: payload && payload.id } }), 30);
      if (type === 'upload_sticker') setTimeout(() => emit({ type: 'sticker_uploaded', payload: { ok: true, name: payload && payload.name } }), 30);
      if (type === 'chat') setTimeout(() => fakeChat(payload && payload.scope), 300);
      if (type === 'get_moments') setTimeout(() => emit({ type: 'moments', payload: { items: [
        { id: 3, created_at: '2026-09-10 01:20', content: '今日战绩：2 胜 1 负，净赢 150 金币，特此记录！', source: 'game', liked: 0 },
        { id: 2, created_at: '2026-09-09 22:10', content: '深夜的网络冲浪发现一只猫猫图，分享！', source: 'share', liked: 1 },
      ] } }), 30);
      if (type === 'like_moment') setTimeout(() => emit({ type: 'moment_liked', payload: { ok: true, id: payload && payload.id, liked: payload && payload.liked } }), 30);
      if (type === 'game_start') (payload && payload.game_type === 'cardbattle' ? cbStart()
        : payload && payload.game_type === 'match3' ? m3Start()
        : mockStart());
      if (type === 'game_bet') (gSnap && gSnap.type === 'cardbattle' ? cbBet(payload && payload.amount)
        : gSnap && gSnap.type === 'match3' ? m3Bet(payload && payload.amount)
        : mockBet(payload && payload.amount));
      if (type === 'game_action') (gSnap && gSnap.type === 'cardbattle' ? cbAction(payload && payload.action, payload && payload.params)
        : gSnap && gSnap.type === 'match3' ? m3Action(payload && payload.action, payload && payload.params)
        : mockAction(payload && payload.action));
      if (type === 'game_abandon') (gSnap && gSnap.type === 'match3' ? m3Abandon() : mockAbandon());
      if (type === 'get_game_state') (gSnap && gSnap.type === 'match3' && m3 ? m3Push(40) : pushState(40));
      if (type === 'game_messages') mockGameMessages(payload);
      if (type === 'get_memories') setTimeout(() => emit({ type: 'memories', payload: mockMemories(payload) }), 30);
      if (type === 'save_memory') {
        const content = String((payload && payload.content) || '').trim();
        if (!content) { setTimeout(() => emit({ type: 'error', payload: { code: 'invalid_params', message: '记忆内容不能为空' } }), 30); }
        else {
          const imp = Math.min(5, Math.max(1, Number(payload.importance) || 3));
          if (payload.id) {
            const m = memories.find((x) => x.id === payload.id && !x._deleted);
            if (m) { m.content = content; m.importance = imp; }
          } else {
            memories.unshift({ id: ++memSeq, kind: 'fact', content, importance: imp, decay: 1.0, hit_count: 0,
              updated_at: new Date().toISOString().slice(0, 19).replace('T', ' ') });
          }
          setTimeout(() => emit({ type: 'memory_saved', payload: { ok: true, id: payload.id || memSeq } }), 30);
        }
      }
      if (type === 'delete_memory') {
        const m = memories.find((x) => x.id === payload.id && !x._deleted);
        if (m) m._deleted = true;
        setTimeout(() => emit({ type: 'memory_deleted', payload: { ok: !!m, id: payload.id } }), 30);
      }
      if (type === 'get_relationship') setTimeout(() => emit({ type: 'relationship', payload: relPayload() }), 30);
      if (type === 'shop_list') setTimeout(() => emit({ type: 'shop_items', payload: { enabled: true, balance: 850, her_purse: 120, items: [
        { id: 'flower', name: '送她一朵花', price: 30, desc: '小小的心意，她会记在心上' },
        { id: 'milk_tea', name: '请她喝一杯奶茶', price: 50, desc: '三分糖去冰，她最喜欢的' },
        { id: 'game_night', name: '约她晚上打游戏', price: 100, desc: '她最想要的约会' },
      ] } }), 30);
      if (type === 'shop_buy') setTimeout(() => emit({ type: 'shop_bought', payload: { ok: true, item_id: payload && payload.item_id, balance: 800 } }), 60);
      // 邀约回应（2026-09-10 游戏批）：假后端回一句 + 广播开桌（window.js 接）
      if (type === 'invite_accept') {
        setTimeout(() => emit({ type: 'proactive_message', payload: { message_id: Date.now(), content: '耶，你答应了！坐好坐好，我这就去拿牌——', action: 'invite_accept', urgency: 'low' } }), 50);
        setTimeout(() => emit({ type: 'open_game', payload: { game: (payload && payload.game) || 'blackjack' } }), 150);
      }
      if (type === 'invite_decline') {
        setTimeout(() => emit({ type: 'proactive_message', payload: { message_id: Date.now(), content: '哼，好吧。下次再约你，你可别嫌我烦。', action: 'invite_decline', urgency: 'low' } }), 50);
      }
      // ---- 以下为 2026-10-06 面板冒烟批补桩（mock 缺的 ws 类型，活文档合法补齐）----
      // N7 停止生成：停掉分片定时器，回 aborted 包（同后端 Task.cancel 语义：
      // 半截不落库 message_id=null、不带 full_text，前端以本地 streamingBuffer 兜底）
      if (type === 'chat_stop') {
        if (chatTimer) { clearInterval(chatTimer); chatTimer = null; }
        setTimeout(() => emit({ type: 'chat_done', payload: { aborted: true, message_id: null, full_text: '', scope: null } }), 60);
      }
      // N4/N22 日记：列表（allowed=true 供补写/导出卡出现）/补写回执/导出回执/详情
      if (type === 'get_diary_list') setTimeout(() => emit({ type: 'diary_list', payload: {
        allowed: true, relationship: { level: 4, days_together: 30, closeness: 260 }, items: diaryItems } }), 30);
      if (type === 'get_diary_detail') setTimeout(() => emit({ type: 'diary_detail', payload: { item: {
        id: payload && payload.id, diary_date: '2026-10-05', is_supplement: false,
        body_first_person: '（预览）今天他陪我打了一下午游戏，输了我还是要他再来一把。' } } }), 30);
      if (type === 'gen_diary_now') setTimeout(() => emit({ type: 'diary_now_done', payload: {
        ok: true, written: ['2026-10-06 日记', '2026-10-06 日总结'], missing: [] } }), 400);
      if (type === 'export_diary') setTimeout(() => emit({ type: 'diary_exported', payload: {
        ok: true, count: 2, path: 'data/exports/diary_预览示例.md' } }), 300);
      // N23 清空数据（恢复出厂）：预览桩只回执不碰真实数据目录
      if (type === 'wipe_data') setTimeout(() => emit({ type: 'data_wiped', payload: {
        ok: true, message: '已清空（预览桩，未触碰真实数据目录）' } }), 400);
      if (type === 'export_chat') setTimeout(() => emit({ type: 'chat_exported', payload: {
        count: 42, path: 'data/exports/chat_预览示例.md' } }), 300);
      if (type === 'clear_caches') setTimeout(() => emit({ type: 'caches_cleared', payload: {} }), 200);
      // P0-3 B 方案 2026-12-06：可移植导出/导入预览桩（不碰真实数据目录）
      if (type === 'export_portable') setTimeout(() => emit({ type: 'portable_exported', payload: {
        ok: true, path: 'data/exports/portable_预览示例.json',
        counts: { memories: 12, diary: 5, worldbook: 3, moments: 7 },
        json: JSON.stringify({ format: 'aigirl-portable-export', schema: 1, counts: { memories: 12, diary: 5, worldbook: 3, moments: 7 }, sections: { memories: [], diary: [], worldbook: [], moments: [] } }) } }), 300);
      if (type === 'import_portable') setTimeout(() => emit({ type: 'portable_imported', payload: {
        ok: true, inserted: 0, duplicated: 0, skipped: 0,
        message: '导入完成（预览桩，未触碰真实数据目录）' } }), 400);
      if (type === 'get_logs') setTimeout(() => emit({ type: 'logs', payload: { lines: '[预览] 2026-10-06 12:00:00 mock 日志行 1\n[预览] 2026-10-06 12:00:01 mock 日志行 2' } }), 200);
      // 世界书：可变数组真删，get_worldbook 回剩余条目（验证删除后列表刷新）
      if (type === 'get_worldbook') setTimeout(() => emit({ type: 'worldbook', payload: { items: worldbookItems.slice() } }), 30);
      if (type === 'delete_worldbook_entry') {
        const idx = worldbookItems.findIndex((w) => w.id === (payload && payload.id));
        if (idx >= 0) worldbookItems.splice(idx, 1);
        setTimeout(() => emit({ type: 'worldbook_deleted', payload: { ok: idx >= 0, id: payload && payload.id } }), 200);
      }
      if (type === 'save_worldbook_entry') setTimeout(() => emit({ type: 'worldbook_saved', payload: { ok: true } }), 200);
      if (type === 'export_worldbook') setTimeout(() => emit({ type: 'worldbook_export', payload: { json: JSON.stringify({ entries: worldbookItems }) } }), 200);
      // 主动行为：状态（含「她最近的动态」recent_log）/免打扰状态与设置回执
      if (type === 'get_proactive_status') setTimeout(() => emit({ type: 'proactive_status', payload: {
        enabled: true, interval_min: 15, sent_today: 2, last_sent_at: '2026-10-06 14:20:00',
        recent_log: [
          { time: '10-06 14:20', text: '主动找你聊天：想你了' },
          { time: '10-06 13:00', text: '被免打扰拦下（你的设置）' },
          { time: '10-06 11:45', text: '想说话但判定时机不合适' },
        ] } }), 30);
      if (type === 'get_proactive_dnd') setTimeout(() => emit({ type: 'proactive_dnd_state', payload: { active: false, mode: 'off' } }), 30);
      if (type === 'proactive_dnd') setTimeout(() => emit({ type: 'proactive_dnd_state', payload: { active: (payload && payload.mode) !== 'off', mode: (payload && payload.mode) || 'off' } }), 200);
      // 搜索源测试（search 面板「测试」按钮）
      if (type === 'search_test_source') setTimeout(() => emit({ type: 'search_source_tested', payload: {
        name: payload && payload.name, ok: true, message: '（预览桩）连通' } }), 300);
      // 生效链快照（批B）：与后端 manager._chain 同口径——按 provider_order 走、
      // 跳过停用源（未显式配置 enabled 的按默认启用集判定）
      if (type === 'chain_status' || type === 'get_chain_status') {
        const sp = settings.search || {};
        const order = Array.isArray(sp.provider_order) ? sp.provider_order : [];
        const providers = sp.providers || {};
        const defaultOn = ['ddgs', 'ddg_html', 'bing_html', 'baidu_html', 'deepseek'];
        const chain = order.filter((n) => {
          const pv = providers[n] || {};
          return pv.enabled != null ? pv.enabled === true : defaultOn.includes(n);
        });
        setTimeout(() => emit({ type: 'chain_status', payload: {
          search: { order: chain, active: '', hit: '', hit_index: null },
          tts: { tier: 'online', vendor: 'siliconflow' },
          asr: { model: '', billed: false }, voice: 'auto' } }), 30);
      }
      // 本地服务（2026-12-12 批A）：searxng 启停状态机 + 动作回执，供搜索页托管卡与
      // 本地服务面板共用同一套消息（预览态不真拉进程）
      if (type === 'local_service') localService(payload || {});
      // 语音识别状态（批C 面板用）：Key 来源按当前配置现算（own / reuse_embedding / nokey）
      if (type === 'get_asr_status') {
        const va = ((settings.voice || {}).asr) || {};
        const src = String(va.api_key || '').trim() ? 'own'
          : (va.reuse_embedding_key === false ? 'nokey' : 'reuse_embedding');
        setTimeout(() => emit({ type: 'asr_status', payload: {
          model: String(va.model || '') || (Array.isArray(va.model_chain) ? (va.model_chain[0] || '') : ''),
          paid: false, billed: false, price_per_sec: 0,
          engine: 'siliconflow', engine_config: String((settings.voice || {}).engine || 'auto'),
          key_source: src, base_url: String(va.base_url || ''),
          reuse_embedding_key: va.reuse_embedding_key !== false,
          monthly_count: 12, monthly_seconds: 96, estimated_cost: 0,
        } }), 60);
      }
      // 「检查配置」桩（批C）：只回本地解析结果，模拟后端零调用
      if (type === 'asr_check') {
        const va = ((settings.voice || {}).asr) || {};
        const nokey = String(va.api_key || '').trim() === '' && va.reuse_embedding_key === false;
        const problems = [];
        if (nokey) problems.push('没有可用的 Key：填一个 API Key，或打开「复用 Embedding 的硅基密钥」');
        if (!String(va.base_url || '').trim()) problems.push('Base URL 为空：硅基流动填 https://api.siliconflow.cn/v1');
        setTimeout(() => emit({ type: 'asr_check_result', payload: {
          ok: problems.length === 0, problems,
          engine: 'siliconflow', key_source: nokey ? 'nokey' : 'reuse_embedding',
          base_url: String(va.base_url || ''), model: String(va.model || ''),
          model_chain: Array.isArray(va.model_chain) ? va.model_chain.slice() : [],
          text: problems.length ? '' : '配置解析通过（预览桩）',
        } }), 60);
      }
      // 她侧语音消息（批D）：追加独立 voice 行并回 tts_voice_ready / tts_voice_failed
      if (type === 'tts_make_voice') ttsMakeVoice(payload || {});
      // 提示词模板（批A3）：读 / 存 / 恢复默认
      if (type === 'get_prompt_template') {
        setTimeout(() => emit({ type: 'prompt_template', payload: mockPromptSnapshot() }), 60);
      }
      if (type === 'save_prompt_template' || type === 'reset_prompt_template') {
        mockPromptWs(type, payload || {});
      }
      // 导入 API 配置（2026-12-13 批C）：解析预览 + 两段式应用，桩内简版（形状识别够冒烟）
      if (type === 'import_api_config') {
        setTimeout(() => emit({ type: 'api_config_import', payload: mockImportParse((payload || {}).text) }), 60);
      }
      if (type === 'import_api_apply') mockImportApply(payload || {});
      // TTS 状态（2026-12-13 批C）：预览默认不回（跟真机未配置一致）；
      // 探针设 window.__mockTtsEngine='local' 后再发一次，就能走完整语音链路
      if (type === 'get_tts_status' && window.__mockTtsEngine) {
        setTimeout(() => emit({ type: 'tts_status', payload: {
          enabled: true, volume: 1, rate: 1, engine: 'local',
          engine_effective: window.__mockTtsEngine, voice_message_enabled: true,
          has_local: true, has_fallback: false, preview_text: '',
        } }), 40);
      }
    },

    // 渲染 → 主进程
    sendChat: () => setTimeout(fakeChat, 300),
    // 目录选择桩（2026-12-12 批A）：预览/冒烟里返回固定样例目录；
    // 探针可覆盖 window.__pickDirNext 指定返回值，null = 用户取消
    pickDirectory: () => Promise.resolve(
      Object.prototype.hasOwnProperty.call(window, '__pickDirNext') ? window.__pickDirNext : 'D:\\tools\\searxng'),
    getSettings: () => setTimeout(() => emit({ type: 'settings', payload: settings }), 50),
    saveSettings: (s) => {
      const m = s.models || {};
      for (const t of ['chat', 'memory', 'embedding']) {
        if (m[t]) settings.models[t] = Object.assign(settings.models[t] || {}, m[t]);
      }
      Object.assign(settings.system, s.system || {});
      settings.proactive = Object.assign(settings.proactive || {}, s.proactive || {});
      settings.moments = Object.assign(settings.moments || {}, s.moments || {});
      // search 与真后端一样是深合并：providers.<源> 逐源合并，避免只回传一个
      // 源（如 searxng.dir）时把别的源整块清掉（批A 目录保存踩过同类坑）
      if (s.search && typeof s.search === 'object') {
        const searchRest = Object.assign({}, s.search);
        delete searchRest.providers;
        settings.search = Object.assign(settings.search || {}, searchRest);
        if (s.search.providers && typeof s.search.providers === 'object') {
          settings.search.providers = settings.search.providers || {};
          for (const name of Object.keys(s.search.providers)) {
            settings.search.providers[name] = Object.assign(
              settings.search.providers[name] || {}, s.search.providers[name] || {});
          }
        }
      }
      settings.network = Object.assign(settings.network || {}, s.network || {});
      // voice（批C）：与后端一样逐层合并，只回传 voice.asr 一部分时不丢其余键
      if (s.voice && typeof s.voice === 'object') {
        const voiceRest = Object.assign({}, s.voice);
        delete voiceRest.asr;
        settings.voice = Object.assign(settings.voice || {}, voiceRest);
        if (s.voice.asr && typeof s.voice.asr === 'object') {
          settings.voice.asr = Object.assign(settings.voice.asr || {}, s.voice.asr);
        }
      }
      setTimeout(() => {
        emit({ type: 'settings_saved', payload: {} });
        emit({ type: 'settings', payload: settings });  // 与真后端一致：保存后回推新快照
      }, 100);
    },
    // 高级配置面板（2026-10-17）：单键写入桩（拒收规则镜像后端：专门面板节/密钥/
    // 未知键；类型校验略——够冒烟即可，真校验在后端 settings.py）
    saveConfigKey: (path, value) => {
      if (window.Protocol) Protocol.guard({ type: 'save_config_key', payload: { path, value } }, 'c2s');
      const segs = String(path || '').split('.');
      const reject = ['version', 'character', 'models', 'network', 'preset'].includes(segs[0])
        || path === 'system.start_with_windows'
        || segs.includes('api_key');
      let found = true;
      let probe = settings;
      for (const sg of segs) {
        if (probe && typeof probe === 'object' && Object.prototype.hasOwnProperty.call(probe, sg)) {
          probe = probe[sg];
        } else { found = false; break; }
      }
      if (!path || reject || !found || value === undefined) {
        setTimeout(() => emit({ type: 'config_key_saved', payload: { ok: false, path,
          message: reject ? '该键由专门面板管理（预览桩同拒）' : '未知配置键（预览桩）' } }), 50);
        return;
      }
      let tgt = settings;
      for (const sg of segs.slice(0, -1)) tgt = tgt[sg];
      tgt[segs[segs.length - 1]] = value;
      setTimeout(() => {
        emit({ type: 'config_key_saved', payload: { ok: true, path, value } });
        emit({ type: 'settings', payload: settings });  // 同 save_settings：保存后回推快照
      }, 50);
    },
    listModels: (p) => setTimeout(() => {
      const pool = {
        deepseek: ['deepseek-chat', 'deepseek-reasoner'],
        glm: ['glm-4.6', 'glm-4.5-air', 'glm-4.5-flash', 'embedding-3'],
        openai: ['gpt-4o', 'gpt-4o-mini', 'text-embedding-3-small'],
        ollama: ['qwen2.5:7b', 'bge-m3'],
      }[p.provider] || [];
      emit({ type: 'models_list', payload: { ok: pool.length > 0, target: p.target, models: pool,
        message: pool.length ? '' : '该来源没有可用模型（预览）' } });
    }, 200),
    saveModelPreset: (name) => {
      // 与真后端一致：从"已保存"的三卡配置取快照（不含密钥）
      const snap = {};
      for (const t of ['chat', 'memory', 'embedding']) {
        const c = settings.models[t] || {};
        snap[t] = { provider: c.provider || '', model: c.model || '', url: c.url || '' };
      }
      settings.models.presets = (settings.models.presets || []).filter((x) => x.name !== name);
      settings.models.presets.push({ name, targets: snap });
      setTimeout(() => {
        emit({ type: 'model_preset_saved', payload: { ok: true, name } });
        emit({ type: 'settings', payload: settings });
      }, 100);
    },
    applyModelPreset: (name) => {
      const p = (settings.models.presets || []).find((x) => x.name === name);
      if (p) {
        for (const t of ['chat', 'memory', 'embedding']) {
          if (p.targets && p.targets[t]) Object.assign(settings.models[t], p.targets[t]);
        }
      }
      setTimeout(() => {
        emit({ type: 'model_preset_applied', payload: { ok: !!p, name, message: p ? '' : '预设不存在' } });
        emit({ type: 'settings', payload: settings });
      }, 100);
    },
    deleteModelPreset: (name) => {
      settings.models.presets = (settings.models.presets || []).filter((x) => x.name !== name);
      setTimeout(() => {
        emit({ type: 'model_preset_deleted', payload: { ok: true, name } });
        emit({ type: 'settings', payload: settings });
      }, 100);
    },
    openSettings: () => {
      // 设置已内嵌主窗口；浏览器预览下模拟切到设置视图
      document.getElementById('view-chat')?.classList.remove('active');
      document.getElementById('view-settings')?.classList.add('active');
    },
    getUsage: (p) => setTimeout(() => {
        const rows = [];
        const today = new Date();
        for (let i = 0; i < 7; i++) {
          const d = new Date(today.getTime() - i * 86400000);
          const ds = d.toISOString().slice(0, 10);
          rows.push({ date: ds, model: 'deepseek-v4-flash-vision-exp', input: 12000 - i * 800, output: 4200 - i * 200, cache_hit: 9100 - i * 500, cache_miss: 2900 - i * 300 });
          if (i % 2 === 0) rows.push({ date: ds, model: 'deepseek-chat', input: 3200, output: 1100, cache_hit: 1800, cache_miss: 1400 });
        }
        emit({ type: 'usage', payload: { start: p && p.start, end: p && p.end, rows } });
      }, 60),
    getStats: () => setTimeout(() => emit({
      type: 'stats',
      payload: {
        today: { input: 12340, output: 4521, cache_hit: 9800, cache_miss: 2540 },
        month: { input: 182300, output: 76120, cache_hit: 121000, cache_miss: 61300 },
        history: [
          { date: '2026-09-10', input: 12340, output: 4521, cache_hit: 9800, cache_miss: 2540 },
          { date: '2026-09-09', input: 22110, output: 6180, cache_hit: 15400, cache_miss: 6710 },
          { date: '2026-09-08', input: 18900, output: 5230, cache_hit: 11200, cache_miss: 7700 },
          { date: '2026-09-07', input: 9020, output: 2440, cache_hit: 0, cache_miss: 0 },
        ],
      },
    }), 80),
    searchMessages: () => setTimeout(() => emit({ type: 'search_results', payload: { query: '', results: [], total: 0 } }), 50),
    loadMessages: (beforeId, aroundId) => mockLoadMessages(beforeId, aroundId),
    getPersona: () => setTimeout(() => emit({ type: 'persona', payload: persona }), 50),
    updatePersona: (fields) => {
      Object.assign(persona, fields);
      setTimeout(() => {
        emit({ type: 'persona_saved', payload: {} });
        emit({ type: 'persona', payload: persona });
      }, 100);
    },
    setPersonaDefault: () => setTimeout(() => {
      Object.assign(persona, {});
      emit({ type: 'persona_default_saved', payload: { ok: true, name: persona.name } });
      emit({ type: 'persona', payload: persona });
    }, 80),
    resetPersona: () => setTimeout(() => {
      emit({ type: 'persona_reset', payload: { reset: true } });
      emit({ type: 'persona', payload: persona });
    }, 100),
    getMemories: () => setTimeout(() => emit({ type: 'memories', payload: memories }), 60),
    getEvents: () => {},

    // 收藏与历史（浏览器预览桩）
    toggleBookmark: (messageId, bookmarked) => setTimeout(() => emit({
      type: 'bookmark_changed',
      payload: { message_id: messageId, is_bookmarked: bookmarked ? 1 : 0, bookmarked_by: 'user' },
    }), 40),
    getBookmarks: () => setTimeout(() => emit({
      type: 'bookmarks',
      payload: {
        items: [
          { message_id: 2, bookmarked_by: 'ai', role: 'assistant', content: '这条我记在心里了，你上次说的蓝颜色。', timestamp: '2026-08-28 21:10' },
          { message_id: 1, bookmarked_by: 'user', role: 'user', content: '我最喜欢的颜色是蓝色。', timestamp: '2026-08-28 21:09' },
        ],
      },
    }), 60),

    // 游戏（快照契约 v1 迷你状态机，浏览器可视化验收）
    gameStart: (gt) => (gt === 'cardbattle' ? cbStart()
      : gt === 'match3' ? m3Start()
      : mockStart()),
    gameBet: (amount) => (gSnap && gSnap.type === 'cardbattle' ? cbBet(amount)
      : gSnap && gSnap.type === 'match3' ? m3Bet(amount)
      : mockBet(amount)),
    gameAction: (a, p) => (gSnap && gSnap.type === 'cardbattle' ? cbAction(a, p)
      : gSnap && gSnap.type === 'match3' ? m3Action(a, p)
      : mockAction(a)),
    gameState: () => (gSnap && gSnap.type === 'match3' && m3 ? m3Push(40) : pushState(40)),
    gameAbandon: () => (gSnap && gSnap.type === 'match3' ? m3Abandon() : mockAbandon()),

    // 模型连通性真测试（浏览器预览桩）
    testModel: (p) => setTimeout(() => emit({ type: 'model_test', payload: { ok: true, message: '连接成功 ✓（预览）', target: (p && p.target) || 'chat' } }), 300),

    // 预设（她的性格）
    getPresets: () => setTimeout(() => emit({
      type: 'presets',
      payload: {
        active_id: presetState.active_id,
        presets: presetDefs.map((p) => ({ ...p, active: p.id === presetState.active_id })),
        params: presetDefs.find((p) => p.id === presetState.active_id)?.params,
        segments: segmentDefs.map((s) => ({
          ...s,
          enabled: s.locked ? true : presetState.segment_overrides[s.id] !== false,
        })),
      },
    }), 60),
    applyPreset: (id) => {
      presetState.active_id = id;
      const p = presetDefs.find((x) => x.id === id);
      if (p) Object.assign(settings.models.chat, { params: { ...p.params } });
      setTimeout(() => emit({ type: 'preset_applied', payload: { ok: true } }), 80);
    },
    savePresetParams: (params) => {
      Object.assign(settings.models.chat, { params: { ...settings.models.chat.params, ...params } });
      setTimeout(() => emit({ type: 'preset_params_saved', payload: { ok: true } }), 80);
    },
    savePresetSegments: (overrides) => {
      Object.assign(presetState.segment_overrides, overrides);
      setTimeout(() => emit({ type: 'preset_segments_saved', payload: { ok: true } }), 80);
    },

    // 主进程 → 渲染
    onMessage: (cb) => listeners.message.push(cb),
    onStatus: (cb) => { listeners.status.push(cb); setTimeout(() => cb('connected'), 100); },
    onPythonCrashed: (cb) => listeners.crash.push(cb),
    __emitForTest: emit,   // 冒烟注入口（invitedemo 演示用，非功能通道）
    // 冒烟专用：断线/崩溃两条通道在预览态没有真实来源，给探针一个可触发的桩
    //（2026-12-12「回复失败」批：要真验"断线/后端崩溃也要挂重试红字"）
    __emitStatusForTest: (s) => listeners.status.forEach((cb) => cb(s)),
    __emitCrashForTest: (code) => listeners.crash.forEach((cb) => cb(code || 1)),
    // 冒烟专用（批D）：给"注入的 chat_done 消息"登记源正文，tts_make_voice 桩据此生成
    // 干净转写并补一条源文字行（这样"重载后仍是两条"也能真验）
    __mockSetMessage: (id, content) => { MOCK_MSG_CONTENT.set(Number(id), String(content || '')); },
  };
})();

// 邀约演示（冒烟用，G9 铁律"改面板必须真点按钮"的钩子）：index.html?invitedemo=1
// → 2s 后她主动发来一条带按钮的邀约，供人工/自动化点真实 DOM 按钮验证全链路。
if (new URLSearchParams(location.search).get('invitedemo') === '1') {
  setTimeout(() => window.electronAPI.__emitForTest({
    type: 'proactive_message',
    payload: { message_id: Date.now(), content: '今晚有空吗？来跟我玩一局21点，输的人请奶茶！',
               action: 'invite_game', urgency: 'low', game: 'blackjack' },
  }), 2000);
}

// 主动消息轻回应演示（冒烟用，批4 A5）：index.html?proactivedemo=1 → 2.5s 后
// 她发来一条普通主动消息（带轻回应按钮），供人工/自动化点真实 DOM 按钮验证
// 「点击→普通 chat 管线回复 + 按钮塌灰」全链路。
if (new URLSearchParams(location.search).get('proactivedemo') === '1') {
  setTimeout(() => window.electronAPI.__emitForTest({
    type: 'proactive_message',
    payload: { message_id: Date.now(), content: '在想你今天过得怎么样~ 忙完记得喝水哦。',
               action: 'ambient', urgency: 'low' },
  }), 2500);
}
