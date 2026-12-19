/* 面板：模型请求（2026-09-25）——发给「聊天主力（扮演模型）」与「后台杂务
   小模型（杂物模型）」的调用快照历史，排查提示词/注入/占位符/调用死活用。
   数据链：models/base 基类包装在每次调用时收进 model.history（环形队列
   最近 20 次，含成败/错误/用量/空输出标记，失败与中断的调用也留档）→
   WS get_last_llm_requests → 本面板。
   ── Alpine 声明式范式（同 panels/model.js）：① alpine:init 注册组件
   ② render() 注入 x-data 模板 ③ settings.js activate() 统一 initTree。
   面板打开期间每 3s 自动拉取（组件随面板 DOM 移除自清理，见 autopoll）。 */
let _lpCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('lastPromptPanel', () => ({
    chat: [],               // 主力槽位快照数组（新→旧）：{id,time,purpose,model,ok,error,reply_chars,empty_reply,usage,messages}
    memory: [],             // 杂务小模型槽位快照数组（同形）
    gameLog: [],            // 游戏对局提示词（llm_prompt_log 落盘，新→旧，≤50，另带 session_id/round_id/input_chars）
    memoryConfigured: true, // 后端 memory_chat 是否实际承接杂务（未配=跟随主力代跑）
    loading: false,
    hint: '',
    copiedId: '',           // 刚复制成功的条目 key（'chat-12'）
    openCall: {},           // 'chat:12' → bool 调用级展开态
    openMsg: {},            // 'chat:12:3' → bool 消息级展开态
    _root: null,
    _timer: null,

    init() {
      this._root = this.$el;
      this.refresh();
      this._timer = setInterval(() => this.autopoll(), 3000);
      _lpCtx.onMessage((msg) => {
        if (msg.type === 'last_llm_requests') {
          this.loading = false;
          this.hint = '';
          this.chat = Array.isArray(msg.payload.chat) ? msg.payload.chat : [];
          this.memory = Array.isArray(msg.payload.memory) ? msg.payload.memory : [];
          this.memoryConfigured = msg.payload.memory_configured !== false;
        }
        if (msg.type === 'game_prompt_log') {
          this.loading = false;
          this.hint = '';
          this.gameLog = Array.isArray(msg.payload.rows) ? msg.payload.rows : [];
        }
        // 旧后端不认识新消息类型：别让按钮装死（同 model.js 惯例）
        if (msg.type === 'error' && msg.payload && msg.payload.code === 'unknown_type') {
          this.loading = false;
          this.hint = '后端不认识这个操作——请完全退出可栗并重新启动（后端有更新）';
        }
      });
    },

    // 面板被切走（activate 换面板=DOM 移除）后自清定时器；不可见时白跑也省了：
    // visibilityState 管窗口级隐藏（最小化/遮挡，原 document.hidden 同义、按计划措辞改写），
    // offsetParent 管视图级隐藏——切回聊天视图只是收起 .view（display:none，chat.css:20），
    // 面板 DOM 仍在文档里，上面那道 contains 守卫拦不住，靠 offsetParent===null 识别。
    autopoll() {
      if (!this._root || !document.body.contains(this._root)) {
        if (this._timer) { clearInterval(this._timer); this._timer = null; }
        return;
      }
      if (document.visibilityState !== 'visible') return;
      if (!this._root.offsetParent) return; // 设置视图不可见（如用户已切回聊天）
      if (this.loading) return;
      this.refresh(true);
    },

    refresh(silent = false) {
      const api = _lpCtx.api;
      if (!api || typeof api.sendWS !== 'function') {
        if (!silent) this.hint = '当前环境没有 WS 通道（预览环境请确认 mock-api 已挂）';
        return;
      }
      if (this.loading) return;
      this.loading = true;
      if (!silent) this.hint = '';
      Promise.resolve(api.sendWS('get_last_llm_requests', {})).then((sent) => {
        if (sent === false) {
          this.loading = false;
          if (!silent) this.hint = '后端连接没建立，消息没有发出去——请确认后端在运行（托盘图标/启动.bat）';
        }
      });
      api.sendWS('get_game_prompt_log', {});
      // 15s 兜底（同 model/memory 面板惯例）：应答丢失不再让按钮永久"刷新中…"
      setTimeout(() => {
        if (this.loading) {
          this.loading = false;
          if (!silent) this.hint = '等了 15 秒没有回音——后端可能中途退出过，请再试一次';
        }
      }, 15000);
    },

    keyOfCall(slot, e) { return slot + ':' + e.id; },
    keyOfMsg(slot, e, i) { return slot + ':' + e.id + ':' + i; },
    toggleCall(slot, e) {
      const k = this.keyOfCall(slot, e);
      this.openCall[k] = !this.openCall[k];
    },
    toggleMsg(slot, e, i) {
      const k = this.keyOfMsg(slot, e, i);
      this.openMsg[k] = !this.openMsg[k];
    },

    // ok 三态：true 成功 / false 失败 / null 未收口（进行中或被中断）
    okClass(e) { return e.ok === true ? 'ok' : (e.ok === false ? 'err' : 'run'); },
    okLabel(e) { return e.ok === true ? '成功' : (e.ok === false ? '失败' : '进行中'); },

    entryStat(e) {
      return `${e.time || '时间未知'} · ${(e.messages || []).length} 条 · 回 ${(e.reply_chars || 0).toLocaleString()} 字`;
    },
    entryDetail(e) {
      let t = `模型：${e.model || '-'} · ${this.okLabel(e)}`;
      if (e.session_id != null) t += ` · 对局 #${e.session_id}`;
      if (e.round_id != null) t += ` · 回合 #${e.round_id}`;
      if (e.input_chars) t += ` · 输入 ${Number(e.input_chars).toLocaleString()} 字`;
      const u = e.usage;
      if (u && (u.prompt || u.completion)) {
        t += ` · tokens 进 ${(u.prompt || 0).toLocaleString()} / 出 ${(u.completion || 0).toLocaleString()}`;
        if (u.cache_hit) t += `（缓存命中 ${(u.cache_hit || 0).toLocaleString()}）`;
      }
      if (e.empty_reply && e.ok === true) t += ' · 注意：本次空输出（思考吃满输出预算的典型症状）';
      return t;
    },

    // 消息正文归一为可读文本：字符串原样 / parts 拼 text、图片摘占位 / 空 content
    // 但带 tool_calls 时展开工具调用（agent 工具环消息形态）
    contentText(m) {
      const c = m && m.content;
      let text = '';
      if (typeof c === 'string') text = c;
      else if (Array.isArray(c)) {
        text = c.map((p) => {
          if (typeof p === 'string') return p;
          if (p && p.type === 'text') return p.text || '';
          if (p && p.type === 'image_url') return '[图片]';
          try { return JSON.stringify(p); } catch (e) { return String(p); }
        }).join('\n');
      } else if (c != null) text = String(c);
      if (!text && m && m.tool_calls) {
        try { text = '[工具调用] ' + JSON.stringify(m.tool_calls, null, 2); }
        catch (e) { text = '[工具调用]'; }
      }
      return text;
    },

    preview(m) {
      const t = (this.contentText(m).split('\n')[0] || '').trim();
      if (!t) return '（空）';
      return t.length > 60 ? t.slice(0, 60) + '…' : t;
    },

    flatLen(m) { return this.contentText(m).length; },

    metaOf(slot) {
      const list = this[slot] || [];
      if (slot === 'gameLog') {
        return `共 ${list.length} 条（落盘，最近 50，新→旧；保留期随系统设置）`
          + (list.length ? ` · 最近一条 ${list[0].time || ''}` : '');
      }
      return `共 ${list.length} 次调用（容量 20，新→旧）`
        + (list.length ? ` · 最近一次 ${list[0].time || ''}` : '');
    },

    roleLabel(r) {
      return ({ system: '系统', user: '用户', assistant: '她', tool: '工具' })[r] || (r || '?');
    },
    roleClass(r) { return r || 'unknown'; },

    async copyEntry(slot, e) {
      let text;
      try { text = JSON.stringify(e, null, 2); } catch (err) { text = String(e); }
      let ok = false;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
          ok = true;
        }
      } catch (err) { /* file:// 或权限拒绝 → 走兜底 */ }
      if (!ok) {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.append(ta);
        ta.select();
        try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
        ta.remove();
      }
      const key = slot + '-' + e.id;
      if (ok) {
        this.copiedId = key;
        _lpCtx.toast('已复制这次调用的完整快照 JSON', 'success');
        setTimeout(() => { if (this.copiedId === key) this.copiedId = ''; }, 2000);
      } else {
        _lpCtx.toast('复制失败——请展开消息后手动选择复制', 'error');
      }
    },
  }));
});

// 两张槽位卡共用模板：path=Alpine 数据路径（chat/memory/gameLog）
function _lpSlotCard(path, title, desc, emptyText) {
  return `
    <div class="card">
      <div class="field">
        <div class="field-label">
          <div class="field-title">${title}</div>
          <div class="field-desc">${desc}</div>
        </div>
      </div>
      <template x-if="${path}.length">
        <div class="lp-slot">
          <div class="lp-meta" x-text="metaOf('${path}')"></div>
          <div class="lp-calls">
            <template x-for="e in ${path}" :key="'${path}-' + e.id">
              <div class="lp-call">
                <button class="lp-call-head" @click="toggleCall('${path}', e)">
                  <span class="lp-dot" :class="okClass(e)" :title="okLabel(e)"></span>
                  <span class="lp-purpose" x-text="e.purpose"></span>
                  <span class="lp-call-meta" x-text="entryStat(e)"></span>
                  <span class="lp-caret" x-text="openCall[keyOfCall('${path}', e)] ? '▾' : '▸'"></span>
                </button>
                <div class="lp-call-err" x-show="e.error" x-text="e.error"></div>
                <div class="lp-call-body" x-show="openCall[keyOfCall('${path}', e)]">
                  <div class="mini-row">
                    <span class="field-hint" x-text="entryDetail(e)"></span>
                    <button class="btn btn-sm" @click="copyEntry('${path}', e)">复制这次 JSON</button>
                    <span class="field-hint ok" x-show="copiedId === '${path}-' + e.id" x-text="'已复制到剪贴板'"></span>
                  </div>
                  <div class="lp-list">
                    <template x-for="(m, i) in e.messages || []" :key="'${path}-' + e.id + '-' + i">
                      <div class="lp-msg">
                        <button class="lp-msg-head" @click="toggleMsg('${path}', e, i)">
                          <span class="lp-role" :class="roleClass(m.role)" x-text="roleLabel(m.role)"></span>
                          <span class="lp-preview" x-text="preview(m)"></span>
                          <span class="lp-chars" x-text="flatLen(m).toLocaleString() + ' 字'"></span>
                          <span class="lp-caret" x-text="openMsg[keyOfMsg('${path}', e, i)] ? '▾' : '▸'"></span>
                        </button>
                        <pre class="lp-content" x-show="openMsg[keyOfMsg('${path}', e, i)]" x-text="contentText(m)"></pre>
                      </div>
                    </template>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </div>
      </template>
      <template x-if="!${path}.length && ${path === 'memory' ? 'memoryConfigured' : 'true'}">
        <div class="lp-empty">${emptyText}</div>
      </template>
      ${path === 'memory' ? `
      <template x-if="!memory.length && !memoryConfigured">
        <div class="lp-empty">没有单独配置杂务小模型——事件摘要 / 记忆精选 / 情绪判定等目前由聊天主力代跑，
          其调用显示在上方「聊天主力」卡（用途列会标出实际用途）。想分开看请到「模型」面板给杂务小模型配一个模型名。</div>
      </template>` : ''}
    </div>`;
}

PanelRegistry.register({
  id: 'lastprompt',
  group: '常规',
  title: '模型请求',
  desc: '发给扮演模型与杂物模型的调用快照历史（最近 20 次，新→旧）+ 游戏对局提示词落盘（复盘任意一局她当时看到了什么）。谁在什么时候、为了什么用途、发了哪几条、成功还是失败——排查提示词、注入内容与调用死活。',
  icon: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M4 1.5h5.5L13 5v9.5H4V1.5Z"/><path d="M9 1.5V5h4"/><path d="M6 8.5h4M6 11h3"/></svg>',
  layer: 'basic',
  keywords: ['模型请求', '请求', 'prompt', '提示词', '上下文', '注入', '消息', '发给模型', '扮演', '杂物', '调试', 'system', '对局', '复盘', '落盘', 'last request'],

  render(container, ctx) {
    _lpCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="lastPromptPanel">
        <div class="action-bar">
          <span class="field-hint" x-text="hint"></span>
          <span class="field-hint">打开期间每 3 秒自动拉取</span>
          <button class="btn btn-primary" :disabled="!!loading" @click="refresh()"
                  x-text="loading ? '刷新中…' : '刷新'"></button>
        </div>
        ${_lpSlotCard('chat', '聊天主力（扮演模型）',
          '聊天回复、工具调用等走这张卡；游戏台词/决策等用途会在条目上标出。快照在请求真正发出时写入——失败的调用也会留下（排查"到底发了什么"正是本功能的存在理由）。',
          '还没有记录——该模型还没被调用过：发一条消息（或等游戏台词等后台调用跑过）后再来看')}
        ${_lpSlotCard('memory', '后台杂务小模型（杂物模型）',
          '事件摘要、记忆精选、情绪判定等后台任务走这张卡；用途列会标出具体是哪类任务。',
          '配置了杂务小模型但还没跑过杂务任务：事件摘要 / 记忆精选 / 情绪判定等触发后会有记录')}
        ${_lpSlotCard('gameLog', '游戏对局提示词（落盘·对局复盘）',
          '游戏台词 / 决策 / 修复 / 重发每次调用落一行（挂对局#与回合#链路），关掉应用也在——复盘"她当时看到了什么才那么打"。随系统保留期物理清理。',
          '还没有落盘记录——打一局游戏（她的台词与决策会自动落盘）之后随时可回查')}
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
