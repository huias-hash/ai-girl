/* 面板：记忆管理（她记住了什么）—— D2 记忆管理最小闭环（M 详设 §1.4/§1.5）
   2026-09-09 按 Alpine 声明式范式重写（三步模式同 model.js），并从"只读最近
   10 条"升级为纠错核心体验：关键词搜索 / 类型筛选(fact/todo) / 行内编辑 /
   软删除(二次确认+事件溯源) / 手动添加 / 导出 JSON / 加载更多。
   后端：get_memories 扩参 + save_memory/delete_memory（app/routers/content.py，
   SQL 唯一处 store.py list_memories/update_memory/soft_delete_memory）。 */
let _memoryCtx = null;

document.addEventListener('alpine:init', () => {
  Alpine.data('memoryPanel', () => ({
    items: [],
    total: 0,
    query: '',
    kind: '',            // '' 全部 | 'fact' 事实 | 'todo' 待办
    limit: 20,
    loading: false,
    editing: null,       // {id, content, importance}；id=0 新增
    confirmId: null,     // 待二次确认删除的行 id
    exporting: false,
    extractBusy: false,
    showSuperseded: false,   // M-B：默认折叠已被取代的失效记忆
    supersedeTarget: null,  // 手动取代：选中的新记忆 {id, content}
    confirmSupersede: null, // 待二次确认被取代的旧记忆 id

    init() {
      this.reload();
      _memoryCtx.onMessage((msg) => {
        if (msg.type === 'memories') {
          if (this.exporting) { this.exporting = false; this.exportJson(msg.payload.items || []); return; }
          this.items = msg.payload.items || [];
          this.total = msg.payload.total || 0;
          this.loading = false;
        } else if (msg.type === 'memory_saved') {
          if (msg.payload.ok) { _memoryCtx.toast('记忆已保存', 'success'); this.editing = null; }
          else _memoryCtx.toast('保存没有完成，可以再试一次');
          this.reload();
        } else if (msg.type === 'memory_extracted') {
          this.extractBusy = false;
          if (msg.payload.ok) {
            _memoryCtx.toast(msg.payload.added > 0 ? `整理完成，新增 ${msg.payload.added} 条记忆` : '整理完成，没有值得新记的', 'success');
            this.reload();
          } else _memoryCtx.toast(msg.payload.message || '整理没有完成', 'error');
        } else if (msg.type === 'error' && msg.payload?.code === 'unknown_type' && this.extractBusy) {
          // 旧后端不认识 run_memory_extract：别让按钮干等 60s 兜底（同 model.js 口径）
          this.extractBusy = false;
          _memoryCtx.toast('后端不认识这个操作——请完全退出并重新启动（后端有更新）', 'error');
        } else if (msg.type === 'memory_deleted') {
          if (msg.payload.ok) { _memoryCtx.toast('已删除——她不再"记得"这条了', 'success'); this.confirmId = null; }
          else _memoryCtx.toast('删除没有完成，可以再试一次');
          this.reload();
        } else if (msg.type === 'memory_superseded') {
          if (msg.payload.ok) {
            _memoryCtx.toast('已建立取代关系，旧记忆标记失效', 'success');
            this.supersedeTarget = null; this.confirmSupersede = null;
          } else _memoryCtx.toast('取代没有完成，可以再试一次');
          this.reload();
        }
      });
    },

    send(type, payload) {
      if (typeof _memoryCtx.api.sendWS === 'function') _memoryCtx.api.sendWS(type, payload);
    },
    runExtract() {
      if (this.extractBusy) return;
      this.extractBusy = true;
      this.send('run_memory_extract', {});
      setTimeout(() => { this.extractBusy = false; }, 60000);
    },
    reload() {
      this.loading = true;
      this.send('get_memories', { query: this.query, kind: this.kind, offset: 0,
        limit: this.limit, status: this.showSuperseded ? 'all' : 'active' });
    },
    toggleSuperseded() { this.showSuperseded = !this.showSuperseded; this.reload(); },
    pickTarget(r) { this.supersedeTarget = { id: r.id, content: r.content }; },
    clearTarget() { this.supersedeTarget = null; },
    doMarkSuperseded() {
      if (this.confirmSupersede == null || !this.supersedeTarget) return;
      this.send('apply_supersede', {
        new_id: this.supersedeTarget.id,
        old_ids: [this.confirmSupersede],
        reason: '手动取代'
      });
    },
    more() {
      this.limit = Math.min(100, this.limit + 20);
      this.reload();
    },
    startAdd() { this.editing = { id: 0, content: '', importance: 3 }; },
    startEdit(r) { this.editing = { id: r.id, content: r.content, importance: r.importance }; },
    cancelEdit() { this.editing = null; },
    saveEdit() {
      const content = (this.editing?.content || '').trim();
      if (!content) { _memoryCtx.toast('内容不能为空'); return; }
      this.send('save_memory', { id: this.editing.id, content, importance: Number(this.editing.importance) || 3 });
    },
    doDelete() {
      if (this.confirmId == null) return;
      this.send('delete_memory', { id: this.confirmId });
    },
    exportAll() {
      this.exporting = true;
      // P62：应答丢失兜底（同 runExtract 惯例）——否则下一份 memories 应答会误触"意外下载"
      setTimeout(() => { this.exporting = false; }, 10000);
      this.send('get_memories', { query: this.query, kind: this.kind, offset: 0,
        limit: 100, status: this.showSuperseded ? 'all' : 'active' });
    },
    exportJson(rows) {
      const blob = new Blob([JSON.stringify(rows, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `memories-export-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
    },
    // DB 时间戳为 UTC（全库约定）：补 Z 转本地显示（同 proactive 面板）
    fmtTs(ts) {
      if (!ts) return '';
      const d = new Date(String(ts).replace(' ', 'T') + 'Z');
      if (isNaN(d.getTime())) return String(ts).slice(0, 10);
      const p2 = (n) => String(n).padStart(2, '0');
      return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
    },
    kindLabel(k) { return k === 'todo' ? '待办' : k === 'fact' ? '事实' : (k || '事实'); },
  }));
});

PanelRegistry.register({
  id: 'memory',
  group: '她的世界',
  title: '记忆',
  desc: '她从对话中提取并长期保存的记忆。可以搜索、编辑、删除（她即刻"忘记"）和手动添加；重要度 1-5，衰减越接近 0 越牢固。',
  icon: ICONS.memory,
  layer: 'basic',
  keywords: ['记忆', 'memory', '重要度', '衰减', '回忆', '搜索', '删除', '添加', '导出'],

  render(container, ctx) {
    _memoryCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="memoryPanel">
        <div class="card">
          <div class="mem-toolbar">
            <input class="input" type="text" placeholder="搜索记忆内容…"
                   x-model="query" @change="reload()"
                   @keydown.enter="reload()" style="flex:1; min-width: 140px;">
            <select class="input" x-model="kind" @change="reload()">
              <option value="">全部</option>
              <option value="fact">事实</option>
              <option value="todo">待办</option>
            </select>
            <!-- §6.4：开关一律 button role=switch（原生 checkbox 不参与五态） -->
            <span class="field-desc" style="white-space:nowrap; display:flex; align-items:center; gap:6px;">
              <button type="button" class="switch" role="switch" aria-label="显示已失效记忆"
                      :aria-checked="String(showSuperseded)" :class="{ on: showSuperseded }"
                      title="显示已被取代的旧记忆"
                      @click="showSuperseded = !showSuperseded; reload()"></button>
              显示已失效记忆
            </span>
            <button class="btn btn-sm" @click="reload()">搜索</button>
            <button class="btn btn-sm" @click="startAdd()">＋手动添加</button>
            <button class="btn btn-sm" :disabled="extractBusy" @click="runExtract()"
                    title="让她把最近的聊天深读一遍，抽出值得长期记住的事"
                    x-text="extractBusy ? '整理中…' : '整理记忆'"></button>
            <button class="btn btn-sm" @click="exportAll()" title="按当前搜索/筛选导出最多 100 条为 JSON">导出</button>
            <span class="badge" x-text="loading ? '…' : (total + ' 条')"></span>
          </div>

          <div class="mem-list">
            <template x-if="!loading && items.length === 0">
              <div class="empty">没有匹配的记忆。多和她聊聊，或者点「＋手动添加」教她一件事。</div>
            </template>
            <template x-for="r in items" :key="r.id">
              <div class="mem-item" :style="r.superseded_by ? 'opacity:.55;' : ''">
                <template x-if="editing && editing.id === r.id">
                  <div style="display:flex; flex-direction:column; gap:6px; width:100%;">
                    <input class="input" type="text" x-model="editing.content"
                           @keydown.enter="saveEdit()" style="width:100%;">
                    <div style="display:flex; gap:6px; align-items:center;">
                      <select class="input" x-model.number="editing.importance" style="width:auto;">
                        <template x-for="v in [1,2,3,4,5]" :key="v">
                          <option :value="v" x-text="'重要度 ' + v"></option>
                        </template>
                      </select>
                      <button class="btn btn-sm btn-primary" @click="saveEdit()">保存</button>
                      <button class="btn btn-sm" @click="cancelEdit()">取消</button>
                    </div>
                  </div>
                </template>
                <template x-if="!editing || editing.id !== r.id">
                  <div style="display:flex; align-items:flex-start; gap:8px; width:100%;">
                    <div style="flex:1; min-width:0;">
                      <div class="mem-content" x-text="r.content"></div>
                      <div class="mem-meta">
                        <span class="badge" x-text="kindLabel(r.kind)"></span>
                        <span class="badge accent" x-text="'重要度 ' + r.importance"></span>
                        <span class="badge" x-text="'衰减 ' + Number(r.decay || 0).toFixed(2)"></span>
                        <span class="badge" x-text="fmtTs(r.updated_at)"></span>
                        <template x-if="r.superseded_by">
                          <span class="badge" style="opacity:.7;" x-text="'已被取代 → #' + r.superseded_by"></span>
                        </template>
                        <template x-if="supersedeTarget && supersedeTarget.id === r.id">
                          <span class="badge accent">取代目标（新记忆）</span>
                        </template>
                      </div>
                    </div>
                    <template x-if="confirmId === r.id">
                      <div style="display:flex; gap:6px; flex:none; align-items:center;">
                        <span class="field-desc">她将不再记得这条，确定？</span>
                        <button class="btn btn-sm btn-primary" @click="doDelete()">确定</button>
                        <button class="btn btn-sm" @click="confirmId = null">取消</button>
                      </div>
                    </template>
                    <template x-if="confirmSupersede === r.id">
                      <div style="display:flex; gap:6px; flex:none; align-items:center;">
                        <span class="field-desc">将被取代目标标记失效，确定？</span>
                        <button class="btn btn-sm btn-primary" @click="doMarkSuperseded()">确定</button>
                        <button class="btn btn-sm" @click="confirmSupersede = null">取消</button>
                      </div>
                    </template>
                    <template x-if="confirmId !== r.id && confirmSupersede !== r.id">
                      <div style="display:flex; gap:6px; flex:none; flex-wrap:wrap; justify-content:flex-end;">
                        <button class="btn btn-sm" @click="startEdit(r)">编辑</button>
                        <template x-if="!r.superseded_by">
                          <button class="btn btn-sm" @click="confirmId = r.id">删除</button>
                        </template>
                        <template x-if="!r.superseded_by && (!supersedeTarget || supersedeTarget.id !== r.id)">
                          <button class="btn btn-sm" @click="pickTarget(r)">设为新记忆</button>
                        </template>
                        <template x-if="supersedeTarget && supersedeTarget.id === r.id">
                          <button class="btn btn-sm" @click="clearTarget()">取消目标</button>
                        </template>
                        <template x-if="supersedeTarget && supersedeTarget.id !== r.id && !r.superseded_by">
                          <button class="btn btn-sm" @click="confirmSupersede = r.id">被取代</button>
                        </template>
                      </div>
                    </template>
                  </div>
                </template>
              </div>
            </template>
          </div>

          <div style="display:flex; justify-content:center; margin-top:10px;"
               x-show="items.length < total">
            <button class="btn btn-sm" @click="more()">加载更多（共 <span x-text="total"></span> 条）</button>
          </div>
        </div>
      </div>`;
    container.append(wrap);
  },
});
