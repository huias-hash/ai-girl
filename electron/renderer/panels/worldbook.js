/* 面板：世界书（02·2.4 / W 详设）——关键词→知识，触发才注入
   ── Alpine 声明式范式迁移（三步模式同 model.js）──
   ① alpine:init 里 Alpine.data 注册 worldbookPanel ② render() 注入 x-data 模板
   ③ settings.js activate() 统一 initTree。
   行为等价说明（对照原命令式实现，逐项保持）：
   · WS 通道与时机不变：激活即 get_worldbook；worldbook_saved / worldbook_deleted /
     worldbook_imported 后重拉 get_worldbook；导出 export_worldbook；导入 import_worldbook
     { json_text }；保存 save_worldbook_entry（payload 字段、keys 按 /[,，]/ 原样切分、
     priority Number()||0 全部照旧）。2026-10-06 接通删除：编辑器加「删除」按钮（仅编辑
     已有条目时显示），confirm 后发 delete_worldbook_entry { id }，worldbook_deleted
     后 toast + 关编辑器 + 重拉列表。
   · 列表/标题等用户文本一律 x-text（textContent 语义，与原 el({text}) 转义等价，不引入 XSS 面）。
   · 编辑器显隐沿用原实现口径：hidden 只 toggle 在 diary-viewer 空壳 div 上，表单本身常驻
     可见（原实现即如此，零功能增减，未"顺手修复"）。
   · 已知原实现 bug（保留未修，仅报告）：openEditor 读 keys_json 未包 try/catch，
     脏数据会抛错中断打开编辑器（列表渲染处同一解析却有 try/catch，两处不一致）。 */
let _worldbookCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('worldbookPanel', () => ({
    items: [],
    editorOpen: false, // 仅控制 diary-viewer 空壳 div 的 hidden（同原实现）
    editingId: null,
    title: '',
    importText: '',
    form: {
      name: '', content: '', keys: '', match_mode: 'any', regex_source: '',
      priority: 0, constant: false, enabled: true,
      case_sensitive: false, exclude_recursion: false,
    },

    init() {
      _worldbookCtx.onMessage((msg) => {
        if (msg.type === 'worldbook') this.items = msg.payload?.items || [];
        if (msg.type === 'worldbook_saved') {
          _worldbookCtx.toast('已保存，下轮对话生效', 'success');
          this.editorOpen = false;
          _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('get_worldbook', {});
        }
        if (msg.type === 'worldbook_deleted') {
          _worldbookCtx.toast('已删除', 'success');
          this.editorOpen = false;
          _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('get_worldbook', {});
        }
        if (msg.type === 'worldbook_imported') {
          _worldbookCtx.toast(`导入 ${msg.payload.imported} 条，跳过 ${msg.payload.skipped} 条`, 'success');
          _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('get_worldbook', {});
        }
        if (msg.type === 'worldbook_export') this.download(msg.payload?.json);
        if (msg.type === 'error' && String(msg.payload?.code || '').startsWith('worldbook')) {
          _worldbookCtx.toast(msg.payload.message, 'error');
        }
      });
      _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('get_worldbook', {});
    },

    // 列表行副文案的 keys 解析：与原实现一致，带 try/catch 回退 ''
    listKeys(it) {
      try { return JSON.parse(it.keys_json || '[]').join('、'); } catch { return ''; }
    },
    rowLabel(it) {
      const keys = this.listKeys(it);
      // 她自助记的条目标记（source='assistant'，工具 add_worldbook_entry 落库）
      const her = it.source === 'assistant' ? '［她记的］' : '';
      return `${it.enabled === 0 ? '［停用］' : ''}${her}${it.name} · ${keys || (it.constant ? '常驻' : '无关键词')} · 命中 ${it.hit_count} 次`;
    },

    // 2026-09-09 修复：keys_json 解析包 try/catch（原实现脏数据会抛错中断打开编辑器）
    openEditor(it) {
      this.editingId = it ? it.id : null;
      this.form.name = it?.name || '';
      this.form.content = it?.content || '';
      this.form.keys = it ? this.listKeys(it).replace(/、/g, ', ') : '';
      this.form.match_mode = it?.match_mode || 'any';
      this.form.regex_source = it?.regex_source || '';
      this.form.priority = it?.priority ?? 0;
      this.form.constant = !!(it?.constant);
      this.form.enabled = it ? !!it.enabled : true;
      this.form.case_sensitive = !!(it?.case_sensitive);
      this.form.exclude_recursion = !!(it?.exclude_recursion);
      this.title = it ? `编辑：${it.name}（命中 ${it.hit_count} 次）` : '新增条目';
      this.editorOpen = true;
    },

    save() {
      _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('save_worldbook_entry', {
        id: this.editingId,
        name: this.form.name, content: this.form.content,
        keys: this.form.keys.split(/[,，]/),
        match_mode: this.form.match_mode, regex_source: this.form.regex_source,
        priority: Number(this.form.priority) || 0,
        constant: this.form.constant, enabled: this.form.enabled,
        case_sensitive: this.form.case_sensitive,
        exclude_recursion: this.form.exclude_recursion,
      });
    },
    doImport() {
      _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('import_worldbook', { json_text: this.importText });
    },
    // 2026-10-06 新增：删除入口（协议 delete_worldbook_entry 登记已久但前端零调用）
    async remove() {
      if (!this.editingId) return;
      const ok = await sheetConfirm({
        title: `删除条目「${this.form.name || '未命名'}」？`,
        desc: '删除后不可恢复。', okText: '删除', danger: true,
      });
      if (!ok) return;
      _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('delete_worldbook_entry', { id: this.editingId });
    },
    exportJson() {
      _worldbookCtx.api.sendWS && _worldbookCtx.api.sendWS('export_worldbook', {});
    },
    download(jsonText) {
      const blob = new Blob([jsonText || ''], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'worldbook.json';
      a.click();
      URL.revokeObjectURL(a.href);
    },
  }));
});

PanelRegistry.register({
  id: 'worldbook',
  group: '她的世界',
  title: '世界书',
  desc: '她懂的设定知识：命中关键词才注入，不占日常 token。支持导入 SillyTavern Lorebook；她也可以自己记（你说"记住…"时），会标「她记的」。',
  icon: ICONS.memory,
  layer: 'basic',
  keywords: ['世界书', '知识库', 'lorebook', '设定', '世界观', '导入'],

  render(container, ctx) {
    _worldbookCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="worldbookPanel">
        <div class="card">
          <div class="field-inline">
            <button class="input" @click="openEditor(null)">＋ 新增条目</button>
            <button class="input" @click="exportJson()">导出 JSON</button>
          </div>
          <div class="diary-list">
            <template x-if="!items.length">
              <div class="empty">还没有条目。新增一条，比如：关键词「生日」→ 内容「用户的生日是 5 月 20 日」。</div>
            </template>
            <template x-for="it in items" :key="it.id">
              <button class="diary-row" @click="openEditor(it)"><span x-text="rowLabel(it)"></span></button>
            </template>
          </div>
          <!-- 2026-09-09 修复：原实现表单是壳外常驻节点，「收起」只隐藏空壳 div，
               编辑器从面板打开起就一直可见——表单已挪进 diary-viewer 壳内，显隐真正生效 -->
          <div class="diary-viewer" :class="editorOpen ? '' : 'hidden'">
            <div class="field-col">
              <div class="field-title" x-text="title"></div>
              <div class="field-col">
                <input class="input" type="text" placeholder="名称（展示用）" x-model="form.name">
                <textarea class="textarea" rows="4" placeholder="知识/设定内容，命中后注入给她的正文" x-model="form.content"></textarea>
                <input class="input" type="text" placeholder="关键词，逗号分隔（常驻条目可留空）" x-model="form.keys">
                <div class="field-inline">
                  <select class="input" x-model="form.match_mode">
                    <option value="any">任一命中</option>
                    <option value="all">全部命中</option>
                    <option value="regex">正则</option>
                  </select>
                  <input class="input" type="text" placeholder="正则源（正则模式用）" x-model="form.regex_source">
                  <input class="input" type="number" placeholder="优先级" min="-100" max="100" x-model="form.priority">
                </div>
                <div class="field-inline">
                  <span class="field-desc" style="display:flex; align-items:center; gap:6px;">
                    <button type="button" class="switch" role="switch" aria-label="常驻注入"
                            :aria-checked="String(!!form.constant)" :class="{ on: form.constant }"
                            @click="form.constant = !form.constant"></button>常驻注入
                  </span>
                  <span class="field-desc" style="display:flex; align-items:center; gap:6px;">
                    <button type="button" class="switch" role="switch" aria-label="启用"
                            :aria-checked="String(!!form.enabled)" :class="{ on: form.enabled }"
                            @click="form.enabled = !form.enabled"></button>启用
                  </span>
                  <span class="field-desc" style="display:flex; align-items:center; gap:6px;">
                    <button type="button" class="switch" role="switch" aria-label="区分大小写"
                            :aria-checked="String(!!form.case_sensitive)" :class="{ on: form.case_sensitive }"
                            @click="form.case_sensitive = !form.case_sensitive"></button>区分大小写
                  </span>
                  <span class="field-desc" style="display:flex; align-items:center; gap:6px;">
                    <button type="button" class="switch" role="switch" aria-label="防递归"
                            :aria-checked="String(!!form.exclude_recursion)" :class="{ on: form.exclude_recursion }"
                            @click="form.exclude_recursion = !form.exclude_recursion"></button>防递归
                  </span>
                </div>
              </div>
              <div class="field-inline">
                <button class="btn btn-primary" @click="save()">保存</button>
                <button class="input" @click="editorOpen = false">取消</button>
                <button class="input" x-show="editingId" @click="remove()">删除</button>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">导入 ST Lorebook</div>
              <div class="field-desc">支持顶层 entries 或角色卡内嵌 character_book；非法条目自动跳过。</div>
            </div>
            <div class="field-control">
              <textarea class="textarea" rows="3" placeholder="粘贴 SillyTavern Lorebook JSON…" x-model="importText"></textarea>
            </div>
          </div>
          <div class="field-inline">
            <button class="input" @click="doImport()">导入</button>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
