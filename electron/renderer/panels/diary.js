/* 面板：日记（05 章 / D 详设）——日记 L4 可见权限在后端。说说已拆为独立同级面板
   （panels/moments.js，2026-09-10 用户定案）。日记只读 + 编辑/删除。
   N4（2026-10-06）：加「补写今天/昨天」按钮——当天生成失败曾永久缺失且无手动入口；
   发 gen_diary_now → 后台补齐后回发 diary_now_done，展示补写条数或失败原因。
   N22（2026-10-06）：加「导出 Markdown」——全量日记+日/月总结拼一份 .md 写
   data/exports/（此前聊天有四格式导出、记忆可导 JSON，唯独日记无任何导出入口，
   D 详设台账 P7）；发 export_diary → 回 diary_exported，toast 展示路径与篇数。 */
let _diaryCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('diaryPanel', () => ({
    relText: '',
    listAllowed: false,
    notAllowedLevel: 0,
    items: [],
    viewerVisible: false,
    detail: null,      // 当前查看的日记（隐藏后保留，原实现不清 innerHTML）
    detailBody: '',
    backfilling: false,   // 补写进行中（按钮禁用；LLM 最长数分钟）
    backfillMsg: '',      // 补写结果文案（条数 / 失败原因 / 无需补写）

    init() {
      _diaryCtx.onMessage((msg) => {
        if (msg.type === 'diary_list') {
          const p = msg.payload || {};
          if (!p.allowed) {
            this.listAllowed = false;
            this.notAllowedLevel = p.level;
            this.items = [];
            return;
          }
          this.listAllowed = true;
          if (p.relationship) {
            this.relText = `熟悉度：Lv.${p.relationship.level} · ${p.relationship.days_together} 天 · 累计 ${p.relationship.closeness}`;
          }
          // 拷贝一份：消息方若复用同一 items 引用，等值赋值会被 Alpine 跳过（同 persona.js 说明）
          this.items = (p.items || []).slice();
        }
        if (msg.type === 'diary_detail') {
          const item = msg.payload?.item;
          if (!item) { _diaryCtx.toast('没找到这篇日记', 'error'); return; }
          this.detail = { ...item }; // 浅拷贝，理由同上
          this.detailBody = item.body_first_person || '';
          this.viewerVisible = true;
        }
        if (msg.type === 'diary_saved' && msg.payload?.ok) { _diaryCtx.toast('日记已保存', 'success'); this.load(); }
        if (msg.type === 'diary_deleted_ack' && msg.payload?.ok) { _diaryCtx.toast('已删除'); this.viewerVisible = false; this.load(); }
        // N22：导出回执——ok 带篇数与落盘路径；权限不够时后端回 ok=false+message
        if (msg.type === 'diary_exported') {
          const p = msg.payload || {};
          _diaryCtx.toast(p.ok ? `已导出 ${p.count} 篇 → ${p.path}` : (p.message || '导出失败'),
            p.ok ? 'success' : 'error');
        }
        if (msg.type === 'diary_now_done') {
          this.backfilling = false;
          const p = msg.payload || {};
          const w = p.written || [], m = p.missing || [];
          if (!p.ok) {
            this.backfillMsg = p.message || '补写失败';
            _diaryCtx.toast(this.backfillMsg, 'error');
          } else if (w.length) {
            this.backfillMsg = '已补写 ' + w.length + ' 篇：' + w.join('、');
            _diaryCtx.toast('已补写 ' + w.length + ' 篇', 'success');
          } else if (m.length) {
            this.backfillMsg = '这几篇没写成（多半是模型没配好或生成失败）：' + m.join('、');
            _diaryCtx.toast('补写未成功', 'error');
          } else {
            this.backfillMsg = '今天和昨天的日记、日总结都在，无需补写。';
            _diaryCtx.toast('无需补写');
          }
          this.load();
        }
        if (msg.type === 'error') _diaryCtx.toast(msg.payload?.message || '操作失败', 'error');
      });
      this.load();
    },

    load() {
      if (typeof _diaryCtx.api.sendWS === 'function') _diaryCtx.api.sendWS('get_diary_list', {});
    },

    // 原 renderList 行文案：`日期（补） · 已编辑 · N 字`
    rowText(it) {
      const badge = it.is_supplement ? '（补）' : '';
      const edited = it.user_edited ? ' · 已编辑' : '';
      return `${it.diary_date}${badge}${edited}${it.chars ? ' · ' + it.chars + ' 字' : ''}`;
    },
    openDetail(it) {
      if (_diaryCtx.api.sendWS) _diaryCtx.api.sendWS('get_diary_detail', { id: it.id });
    },
    // 原 showDetail 标题：日期 +（补写：理由）
    get detailTitle() {
      const item = this.detail;
      if (!item) return '';
      return item.diary_date + (item.is_supplement ? '（补写' + (item.rationale ? '：' + item.rationale : '') + '）' : '');
    },
    saveDetail() {
      if (_diaryCtx.api.sendWS) _diaryCtx.api.sendWS('update_diary', { id: this.detail.id, body: this.detailBody });
    },
    async deleteDetail() {
      const ok = await sheetConfirm({
        title: '删除这篇日记？', desc: '软删，可从数据库溯源。', okText: '删除', danger: true,
      });
      if (!ok) return;
      if (_diaryCtx.api.sendWS) _diaryCtx.api.sendWS('delete_diary', { id: this.detail.id });
    },
    // N4：补写今天与昨天缺失的日记/日总结（幂等在后端，已有不会被覆盖）
    genNow() {
      if (this.backfilling) return;
      this.backfilling = true;
      this.backfillMsg = '';
      if (_diaryCtx.api.sendWS) _diaryCtx.api.sendWS('gen_diary_now', {});
    },
    // N22：全量日记+日/月总结导出 Markdown（写 data/exports/，路径见回执 toast）
    exportDiary() {
      if (_diaryCtx.api.sendWS) _diaryCtx.api.sendWS('export_diary', {});
    },
  }));
});

PanelRegistry.register({
  id: 'diary',
  group: '她的世界',
  title: '日记',
  desc: '她每天自己写的小本子。聊天里问"昨天日记写了什么"也能听她讲。',
  icon: ICONS.memory,
  layer: 'basic',
  keywords: ['日记', '总结', '回忆', '亲密度', '熟悉度'],

  render(container, ctx) {
    _diaryCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="diaryPanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">熟悉度</div>
              <div class="field-desc">她跟你的熟悉程度由日常互动自然累计；日记在足够熟之后向你打开。</div>
            </div>
            <div class="field-control"><div class="field-desc" x-text="relText"></div></div>
          </div>
        </div>
        <div class="diary-list">
          <template x-if="!listAllowed">
            <div class="empty" x-text="'她还不想给你看日记（熟悉度 Lv.' + notAllowedLevel + '）——多陪她聊聊，到了时候自然会打开。'"></div>
          </template>
          <template x-if="listAllowed && items.length === 0">
            <div class="empty">还没有日记。她会在每天设定时刻自己写；聊天里聊得多写得越有内容。</div>
          </template>
          <template x-for="it in items" :key="it.id">
            <button class="diary-row" x-text="rowText(it)" @click="openDetail(it)"></button>
          </template>
        </div>
        <template x-if="listAllowed">
          <div class="card">
            <div class="field">
              <div class="field-label">
                <div class="field-title">补写缺失日</div>
                <div class="field-desc">当天自动生成失败会永久缺一篇；这里补写今天与昨天缺的日记和日总结，已有的不会被覆盖。</div>
              </div>
              <div class="field-control">
                <button class="btn btn-primary" :disabled="backfilling" @click="genNow()"
                        x-text="backfilling ? '她正在想…（要一小会儿）' : '补写今天/昨天'"></button>
                <div class="field-desc" x-show="backfillMsg" x-text="backfillMsg"></div>
              </div>
            </div>
          </div>
        </template>
        <template x-if="listAllowed">
          <div class="card">
            <div class="field">
              <div class="field-label">
                <div class="field-title">导出</div>
                <div class="field-desc">把全部日记和日/月总结拼成一份 Markdown 文件，存到 data/exports/（路径见提示）。</div>
              </div>
              <div class="field-control">
                <button class="btn btn-primary" @click="exportDiary()">导出 Markdown</button>
              </div>
            </div>
          </div>
        </template>
        <div class="diary-viewer" :class="{ hidden: !viewerVisible }">
          <div class="field-title" x-text="detailTitle"></div>
          <textarea class="textarea" rows="10" x-model="detailBody"></textarea>
          <div class="action-bar">
            <button class="btn btn-danger" @click="deleteDetail()">删除</button>
            <button class="btn btn-primary" @click="saveDetail()">保存修改</button>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
