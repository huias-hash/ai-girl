/* 面板：提示词（2026-12-12 批A3，用户定案「提示词可由用户修改」）
   三块可编辑正文 + 只读协议段 + 生效 system 预览 + 跳模型请求记录。

   分工（改这段前先读 backend/prompts_defaults.py 头注）：
   - 可编辑：系统正文（人格/说话方式/长内容规则）、语气 tone 覆盖、长对话锚点文案。
     存 data/prompts/{system,tone,long_dialog}.md，**不进 config.json**；
     空文本保存 = 恢复默认（后端删文件回落到出厂常量）。
   - 锁定只读：【想】【说】格式协议 + 破限三段式身份锚定（用户改坏会破坏解析），
     这里只展示，并在标题上写明"协议段不可编辑"。
   - 长对话锚点的阈值 / 开关是 config 小数值，走 saveConfigKey('prompt.long_dialog.*')。
   B 批（2026-12-12 设置 IA）会把本面板并入「她 → 人格」hub 的第一个 tab。 */
let _promptCtx = null;
const PROMPT_FIELDS = [
  {
    key: 'system', title: '系统正文', section: '可编辑正文',
    desc: '她的说话方式、长内容规则、事实边界。默认文案是出厂值，改动只存你自己的副本。',
    // 2026-12-13：占位按字段给真实语义（原来所有 textarea 共用一个「（加载中…）」，
    // tone 默认空文本时永远显示「加载中」，看着像没拉到数据）
    placeholder: '留空 = 用出厂默认正文（保存即恢复默认）',
  },
  {
    key: 'tone', title: '语气风格（覆盖预设）', section: '可编辑正文',
    desc: '留空 = 用当前预设自带的语气；保存后这一段替换预设 tone，不影响预设其它参数。',
    placeholder: '留空 = 用当前预设自带的语气',
  },
  {
    key: 'long_dialog', title: '长对话锚点文案', section: '可编辑正文',
    desc: '历史条数到阈值时，插在历史之后、你这句话之前的一条短提示。{name} 会换成她的名字。',
    placeholder: '留空 = 用默认锚点文案（{name} 会换成她的名字）',
  },
];

PanelRegistry.register({
  id: 'prompt',
  group: '她',
  title: '提示词',
  desc: '她怎么说话由这套提示词决定。正文可改，协议段锁定；保存后下一轮立即生效。',
  icon: ICONS.lastprompt,
  layer: 'basic',
  keywords: ['提示词', 'prompt', '系统', '人设', '语气', 'tone', '锚点', '长对话'],

  render(container, ctx) {
    _promptCtx = ctx;
    const wrap = el('div');

    const snap = { items: {}, locked: {}, long_dialog: {}, preview: '' };
    const state = { loaded: false };

    // ---- 顶部说明 ----
    wrap.append(el('div', 'section-title', { text: '可编辑正文' }));
    wrap.append(el('p', 'content-desc', {
      text: '保存后写入 data/prompts/，不进 config.json；清空文本框再保存 = 恢复默认。',
    }));

    const cards = {};
    for (const f of PROMPT_FIELDS) {
      const ta = el('textarea', 'input prompt-textarea', {
        rows: '8', spellcheck: 'false', placeholder: f.placeholder || '',
        'aria-label': f.title,
      });
      const count = el('span', 'prompt-count', { text: '0 字' });
      const badge = el('span', 'badge', { text: '默认' });
      const btnSave = el('button', 'btn btn-primary', { type: 'button', text: '保存' });
      const btnReset = el('button', 'btn', { type: 'button', text: '恢复默认' });
      // 长对话锚点：额外的开关 + 阈值（config 小数值）
      let extra = null;
      if (f.key === 'long_dialog') {
        const thr = el('input', 'input', {
          type: 'number', min: '1', max: '200', step: '1', style: 'width:84px',
          'aria-label': '长对话锚点阈值',
        });
        const sw = makeSwitch(true, (v) => {
          _promptCtx.api.saveConfigKey('prompt.long_dialog.enabled', v);
        });
        const apply = el('button', 'btn', { type: 'button', text: '应用' });
        apply.addEventListener('click', () => {
          const v = Math.max(1, Math.min(200, parseInt(thr.value, 10) || 12));
          thr.value = String(v);
          _promptCtx.api.saveConfigKey('prompt.long_dialog.threshold', v);
          _promptCtx.toast(`长对话锚点阈值已设为 ${v} 条`, 'success');
        });
        extra = { thr, sw, apply };
      }

      const card = el('div', 'card prompt-card', { 'data-prompt': f.key }, null,
        el('div', 'field', null,
          el('div', 'field-label', null,
            el('div', 'field-title', null, f.title, ' ', badge),
            el('div', 'field-desc', { text: f.desc })),
          null),
        ta,
        el('div', 'prompt-row', null,
          count,
          extra ? el('span', 'prompt-extra', null,
            el('span', 'field-desc', { text: '历史 ≥' }),
            extra.thr,
            el('span', 'field-desc', { text: '条时插入' }),
            extra.sw.node,
            extra.apply) : null,
          el('span', 'prompt-spacer'),
          btnReset,
          btnSave),
      );
      if (f.key === 'long_dialog') {
        card.append(el('div', 'prompt-anchor-preview', { 'data-anchor': '1' }));
      }

      const syncCount = () => {
        const n = ta.value.trim().length;
        count.textContent = `${n} 字`;
        count.classList.toggle('over', n > 20000);
      };
      ta.addEventListener('input', syncCount);

      btnSave.addEventListener('click', () => {
        const text = ta.value.trim();
        // 空文本 = 恢复默认（后端删覆盖文件）
        _promptCtx.api.sendWS('save_prompt_template', { name: f.key, text });
      });
      btnReset.addEventListener('click', () => {
        _promptCtx.api.sendWS('reset_prompt_template', { name: f.key });
      });

      cards[f.key] = { ta, count, badge, syncCount, extra };
      wrap.append(card);
    }

    // ---- 锁定协议（只读）----
    wrap.append(el('div', 'section-title', { text: '协议段 · 不可编辑' }));
    const lockedBox = el('div', 'card', { 'data-locked': '1' });
    lockedBox.append(el('div', 'field', null,
      el('div', 'field-label', null,
        el('div', 'field-title', { text: '格式协议与身份锚定（程序锁定）' }),
        el('div', 'field-desc', {
          text: '【想】【说】两行格式由主程序裁切分存，破限三段式的身份锚定也在这里。改了会破坏解析，所以只读；上面改正文不影响它们。',
        }))));
    const lockedPre = el('pre', 'prompt-preview', { 'data-locked-pre': '1' });
    lockedBox.append(lockedPre);
    wrap.append(lockedBox);

    // ---- 生效预览（可折叠）----
    wrap.append(el('div', 'section-title', { text: '最终系统提示词（只读预览）' }));
    const details = el('details', 'card prompt-details');
    details.append(el('summary', null, null, '展开当前生效的 system 段'));
    const preview = el('pre', 'prompt-preview', { 'data-preview': '1' });
    details.append(preview);
    wrap.append(details);

    const foot = el('div', 'prompt-row');
    const btnLast = el('button', 'btn', { type: 'button', text: '打开模型请求记录' });
    btnLast.addEventListener('click', () => {
      if (typeof window.__activatePanel === 'function') window.__activatePanel('lastprompt');
    });
    foot.append(btnLast);
    wrap.append(foot);

    container.append(wrap);

    // ---- 数据：拉快照 + 回填 ----
    function fill(p) {
      if (!p || !p.items) return;
      snap.items = p.items;
      snap.locked = p.locked || {};
      snap.long_dialog = p.long_dialog || {};
      snap.preview = p.preview || '';
      state.loaded = true;
      for (const f of PROMPT_FIELDS) {
        const it = p.items[f.key] || {};
        const c = cards[f.key];
        c.ta.value = it.text || '';
        c.syncCount();
        c.badge.textContent = it.is_custom ? '已自定义' : '默认';
        c.badge.classList.toggle('on', !!it.is_custom);
      }
      if (cards.long_dialog.extra) {
        cards.long_dialog.extra.thr.value = String(snap.long_dialog.threshold || 12);
        cards.long_dialog.extra.sw.set(snap.long_dialog.enabled !== false);
        cards.long_dialog.extra.apply.disabled = snap.long_dialog.enabled === false;
      }
      const ax = document.querySelector('[data-anchor="1"]');
      if (ax) ax.textContent = `历史够长时插入：${p.anchor_preview || ''}`;
      lockedPre.textContent = (p.locked && p.locked.thought_protocol) || '';
      preview.textContent = p.preview || '';
    }

    ctx.onMessage((msg) => {
      if (msg.type === 'prompt_template') fill(msg.payload);
      if (msg.type === 'prompt_template_saved') {
        const pl = msg.payload || {};
        if (pl.ok) {
          const label = (PROMPT_FIELDS.find((f) => f.key === pl.name) || {}).title || pl.name;
          ctx.toast(pl.is_custom ? `${label} 已保存，下一轮生效` : `${label} 已恢复默认`, 'success');
        } else if (pl.message) {
          ctx.toast(pl.message, 'error');
        }
      }
      if (msg.type === 'config_key_saved') {
        const pl = msg.payload || {};
        if (!pl.ok) ctx.toast(pl.message || '保存失败', 'error');
        else if (String(pl.path || '').startsWith('prompt.long_dialog')) {
          ctx.api.sendWS('get_prompt_template');
        }
      }
    });

    ctx.api.sendWS('get_prompt_template');

    // 面板重新渲染时（切走再回来）不留旧值：ctx.refresh() 会重建
    return () => { _promptCtx = null; };
  },
});
