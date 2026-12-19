/* ============================================================
   面板：高级配置（config.json 全量配置的可视编辑）——2026-10-17
   需求 08 设置可达性：设置面板此前只覆盖一部分 config 键，其余约四十个键
   （记忆检索权重 / 情绪漂移 / 游戏手感参数 / 搜索超时 / 日记预算 / 工具环
   预算 / 表情去重阈值 / 重试与巡检……）只能手改 config.json。本面板是它们的
   兜底可视入口，同时兼做全量配置的对照表。

   数据源：ctx.settings —— 后端 config.data 的脱敏深拷贝（与 config.json
   同构；api_key 恒空串 + has_api_key 标记；附带 dpapi_* 动态标记）。
   写入：后端单键通道 save_config_key（settings.py「高级配置面板」节）：
   - 只受理 DEFAULT_CONFIG 存在的叶子键，类型按默认值强校验；
   - 整节拒收：models/network/preset/character/version 与
     system.start_with_windows（专属面板/内部管理，前端同口径不渲染编辑框）；
   - api_key 叶只读展示；dict 递归成子行（后端拒整节替换）；
     list 走 JSON 文本域（解析通过才提交）；空对象只读展示。
   - 失败：后端回 config_key_saved{ok:false,message} → 就地 toast + 回滚控件。
   生效口径：绝大多数键读取点在运行期（改即生效）；restartPaths 里的键在
   后端启动时读取，行内标「需重启」提示。
   ============================================================ */

const ADV = {
  // 与后端 _CONFIG_KEY_REJECT_ROOTS / _CONFIG_KEY_REJECT_PATHS 同口径
  skipRoots: ['version', 'character', 'models', 'network', 'preset'],
  skipPaths: ['system.start_with_windows'],
  // 快照附带的动态标记键（非 config 数据，不渲染）
  markers: ['has_api_key', 'dpapi_decrypt_failed', 'dpapi_broken_count'],
  // 读点在启动时、改后需重启后端才生效的键（其余键运行期读取，即改即生效）
  restartPaths: ['proactive.initial_delay_sec'],
  // 节标题的中文名（未知节回退原始键名）
  sectionNames: {
    memory: '记忆', chat: '聊天', thought: '内心想法', stickers: '表情',
    economy: '金币', shop: '商店', emotion: '情绪', game: '游戏',
    aftercare: '赛后闲聊', search: '搜索与联网', web_reading: '网页阅读',
    diary: '日记', moments: '说说', agent: '工具环', worldbook: '世界书',
    relationship: '亲密度', proactive: '主动行为', model_health: '模型巡检',
    failover: '重试', system: '系统',
  },
};

PanelRegistry.register({
  id: 'advanced',
  group: '系统',
  title: '高级配置',
  desc: 'config.json 全量配置的可视编辑，兜底那些暂无专属界面的键。改动即改即存；标注「需重启」的项需重启后端生效。',
  icon: ICONS.advanced,
  layer: 'basic',
  keywords: ['高级', '配置', 'config', '参数', '阈值', '调参', 'json'],

  render(container, ctx) {
    const snap = ctx.settings;
    if (!snap) {
      container.append(el('div', 'adv-empty', { text: '等待设置快照…' }));
      return;
    }

    // path → {revert, row}：保存失败回滚控件；成功行闪一下
    const pending = new Map();

    ctx.onMessage((msg) => {
      if (msg.type !== 'config_key_saved') return;
      const p = msg.payload || {};
      const ent = pending.get(p.path);
      pending.delete(p.path);
      if (p.ok) {
        if (ADV.restartPaths.includes(p.path)) ctx.toast('已保存，重启后端后生效', 'success');
        if (ent && ent.row) {
          ent.row.classList.remove('adv-flash');
          void ent.row.offsetWidth;   // 重启动画
          ent.row.classList.add('adv-flash');
        }
        return;
      }
      ctx.toast(p.message || '保存失败', 'error');
      if (ent && typeof ent.revert === 'function') ent.revert();
    });

    function commit(path, value, revert, row) {
      pending.set(path, { revert, row });
      ctx.api.saveConfigKey(path, value);
    }

    function restartMark(path) {
      if (!ADV.restartPaths.includes(path)) return null;
      const w = el('span', 'adv-warn', { title: '该键在后端启动时读取' });
      w.append(icon('warning'), el('span', null, null, '重启后端生效'));
      return w;
    }

    function rowShell(path, key, control, block) {
      const row = el('div', 'field adv-row' + (block ? ' adv-row-block' : ''), { 'data-path': path });
      row.append(
        el('div', 'field-label', null,
          el('div', 'field-title', { text: key }),
          el('div', 'field-desc', null,
            el('code', 'adv-path', { text: path }),
            restartMark(path),
          ),
        ),
        el('div', 'field-control', null, control),
      );
      return row;
    }

    // ---- 五类控件（均：本地 lastGood 记账 → 失败回滚 / 重试） ----

    function textRow(path, key, value) {
      const lastGood = { v: value };
      const inp = el('input', 'input adv-input', { type: 'text' });
      inp.value = String(value);
      inp.addEventListener('change', () => {
        const nv = inp.value;
        if (nv === String(lastGood.v)) return;
        const row = inp.closest('.adv-row');
        commit(path, nv, () => { inp.value = String(lastGood.v); }, row);
        lastGood.v = nv;
      });
      return rowShell(path, key, inp);
    }

    function numRow(path, key, value) {
      const isInt = Number.isInteger(value);
      const lastGood = { v: value };
      const inp = el('input', 'input adv-input adv-num', { type: 'number', step: isInt ? '1' : 'any' });
      inp.value = String(value);
      inp.addEventListener('change', () => {
        const raw = inp.value.trim();
        const num = raw === '' ? NaN : Number(raw);
        if (!Number.isFinite(num) || (isInt && !Number.isInteger(num))) {
          ctx.toast(isInt ? '该键需要整数' : '该键需要数字', 'error');
          inp.value = String(lastGood.v);
          return;
        }
        if (num === lastGood.v) return;
        const row = inp.closest('.adv-row');
        commit(path, num, () => { inp.value = String(lastGood.v); }, row);
        lastGood.v = num;
      });
      return rowShell(path, key, inp);
    }

    function boolRow(path, key, value) {
      const lastGood = { v: value };
      const sw = makeSwitch(value, (nv) => {
        const row = sw.node.closest('.adv-row');
        commit(path, nv, () => sw.set(lastGood.v), row);
        lastGood.v = nv;
      });
      return rowShell(path, key, sw.node);
    }

    function listRow(path, key, value) {
      const lastGood = { v: value };
      const pretty = () => JSON.stringify(lastGood.v, null, 1);
      const ta = el('textarea', 'input adv-json');
      ta.value = JSON.stringify(value, null, 1);
      ta.rows = Math.min(10, Math.max(3, ta.value.split('\n').length));
      ta.addEventListener('change', () => {
        let parsed;
        try {
          parsed = JSON.parse(ta.value);
        } catch (e) {
          ctx.toast('JSON 解析失败，已还原', 'error');
          ta.value = pretty();
          return;
        }
        if (!Array.isArray(parsed)) {
          ctx.toast('该键需要 JSON 数组', 'error');
          ta.value = pretty();
          return;
        }
        if (JSON.stringify(parsed) === JSON.stringify(lastGood.v)) return;
        const row = ta.closest('.adv-row');
        commit(path, parsed, () => { ta.value = pretty(); }, row);
        lastGood.v = parsed;
      });
      return rowShell(path, key, ta, true);
    }

    // ---- 递归构建（dict → 缩进子组；叶子按类型选控件） ----

    function buildRows(node, prefix, host) {
      for (const [key, val] of Object.entries(node)) {
        if (ADV.markers.includes(key)) continue;
        const path = prefix ? `${prefix}.${key}` : key;
        if (ADV.skipPaths.includes(path)) continue;
        if (key === 'api_key') {
          host.append(rowShell(path, key,
            el('span', 'adv-ro', { text: node.has_api_key === true ? '已配置（不回显）' : '未配置' })));
        } else if (val && typeof val === 'object' && !Array.isArray(val)) {
          if (Object.keys(val).length === 0) {
            host.append(rowShell(path, key, el('span', 'adv-ro', { text: '{ } 空对象（暂无可编辑子键）' })));
            continue;
          }
          const group = el('div', 'adv-group');
          group.append(el('div', 'adv-group-title', { text: key }));
          const inner = el('div', 'adv-group-body');
          buildRows(val, path, inner);
          group.append(inner);
          host.append(group);
        } else if (Array.isArray(val)) {
          host.append(listRow(path, key, val));
        } else if (typeof val === 'boolean') {
          host.append(boolRow(path, key, val));
        } else if (typeof val === 'number') {
          host.append(numRow(path, key, val));
        } else if (val === null) {
          host.append(rowShell(path, key, el('span', 'adv-ro', { text: 'null（不支持在线编辑）' })));
        } else {
          host.append(textRow(path, key, String(val)));
        }
      }
    }

    function countItems(node) {
      let n = 0;
      for (const [key, val] of Object.entries(node)) {
        if (ADV.markers.includes(key)) continue;
        if (val && typeof val === 'object' && !Array.isArray(val)) n += countItems(val);
        else n += 1;
      }
      return n;
    }

    // ---- 组装 ----

    const wrap = el('div', 'adv-panel');
    container.append(wrap);

    const roots = Object.keys(snap).filter((k) =>
      !ADV.skipRoots.includes(k) && !ADV.markers.includes(k)
      && snap[k] && typeof snap[k] === 'object' && !Array.isArray(snap[k]));

    const btnOpen = el('button', 'adv-btn', { text: '全部展开' });
    const btnClose = el('button', 'adv-btn', { text: '全部收起' });
    wrap.append(el('div', 'adv-bar', null,
      el('span', 'adv-bar-hint', { text: `共 ${roots.length} 节 · 改一个键存一个键；对象逐键展开，数组用 JSON 编辑` }),
      btnOpen, btnClose,
    ));

    const secs = [];
    for (const root of roots) {
      const node = snap[root];
      const det = el('details', 'adv-sec', { 'data-sec': root });
      const title = ADV.sectionNames[root] ? `${ADV.sectionNames[root]} · ${root}` : root;
      det.append(el('summary', 'adv-summary', null,
        el('span', 'adv-sec-title', { text: title }),
        el('span', 'adv-sec-count', { text: `${countItems(node)} 项` }),
      ));
      const body = el('div', 'adv-body');
      let built = false;
      const build = () => {
        if (built) return;
        built = true;
        buildRows(node, root, body);
      };
      det.addEventListener('toggle', () => { if (det.open) build(); });
      det.append(body);
      wrap.append(det);
      secs.push({ det, build });
    }

    btnOpen.addEventListener('click', () => secs.forEach((x) => { x.det.open = true; x.build(); }));
    btnClose.addEventListener('click', () => secs.forEach((x) => { x.det.open = false; }));
  },
});
