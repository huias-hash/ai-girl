/* 面板：数据与日志（09 需求）——聊天导出 / 运行日志 / 缓存清理
   ── Alpine 声明式范式迁移（三步模式同 model.js）──
   ① alpine:init 里 Alpine.data 注册 dataPanel ② render() 注入 x-data 模板
   ③ settings.js activate() 统一 initTree。
   行为等价说明（对照原命令式实现，逐项保持）：
   · 三个动作按钮通道与参数不变：export_chat / clear_caches / get_logs { lines: 200 }；
   · 日志框只读（readonly），内容仅由 'logs' 消息回填（x-model 绑定，仍不可手输）；
   · toast 语义不变：chat_exported / caches_cleared / error（payload.message || '操作失败'）；
   · 原实现激活时无初始请求，迁移后同样不发。
   N3（2026-10-06）：settings 快照附 dpapi_decrypt_failed（跨机还原后密钥
   解不开，此前只有后端日志可见）时，面板顶部显示横幅引导去模型面板重填
   API Key。消失主链路 = 用户重填密钥并保存：save_settings 回推快照，后端
   dpapi_broken_now 动态扫描清零 → 快照无标记。「知道了」置模块级
   _dpapiDismissed（跨面板切换存活——activate() 每次清 DOM 重建组件，
   组件级状态必丢；设置窗整页重载才归零，届时后端标记若仍在会再提示一次）。
   不监听 model_test：该消息只由模型面板的测试按钮触发，本面板的监听器
   彼时必已注销（settings.js activate() 开头清空 panelListeners），监了
   也收不到——横幅消停不依赖连通测试，只认保存后的快照。
   N23（2026-10-06）：清空数据/恢复出厂（09 需求 9.4 P1 挂账）。双确认
   不可绕过：第一次 window.confirm 讲清范围（保留角色卡与模型设置、自动
   快照可反悔），确认后才展开第二段输入区——最终按钮 :disabled 绑定
   wipeWord === '清空'，确认词不等于「清空」时按钮物理不可点（Electron
   无 window.prompt，输词确认只能内联输入框）。后端守卫顺序=先快照后清空
   （快照失败即中止），本端只管发 wipe_data {confirm:true} 与收 data_wiped；
   wiping 挂 15s 兜底（P62/P73 惯例，mock 预览无 wipe_data 桩不至永久卡）。
   P0-3 B 方案（2026-12-06）：跨机迁移兜底——export_portable 把记忆/日记/
   世界书/说说导成明文 JSON（落 exports/ 并回带 json 供浏览器下载），
   import_portable 读本地 JSON 导回当前库；portable_exported/portable_imported
   回执刷新按钮与 toast。DPAPI 横幅从「只有一句不可跨机」改为两条出路：
   先导出内容带走重建、再去模型面板重填 API Key（window.__activatePanel('model')）。 */
let _dataCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）
let _dpapiDismissed = false; // N3 横幅「知道了」：模块级，跨面板切换存活（本会话一次性）

document.addEventListener('alpine:init', () => {
  Alpine.data('dataPanel', () => ({
    logs: '',
    exportFormat: 'md',
    backups: [],        // 一键打包列表（09-11）：{name, size, mtime}
    packing: false,
    restoring: '',      // 正在还原的备份名（按钮转圈）
    dpapiBannerOn: false,   // N3 横幅可见性（响应式；init 与 settings 消息时按快照重算）
    wipeArmed: false,   // N23 双确认第一步已过（展开输词区）
    wipeWord: '',       // N23 第二步输入的确认词（须 === '清空' 才可点）
    wiping: false,      // N23 清空中（按钮转圈 + 15s 应答兜底）
    porting: false,     // 可移植导出中（P0-3 B 方案 2026-12-06）
    importing: false,   // 可移植导入中（按钮转圈 + 15s 应答兜底）

    // N3：横幅可见性 = 后端快照带 dpapi_decrypt_failed && 本会话未点过「知道了」。
    // 快照键由 app/routers/settings.py 附带；mock 预览/旧后端无此键 → 不显示。
    _dpapiSync() {
      const s = _dataCtx && _dataCtx.settings;
      this.dpapiBannerOn = !!(s && s.dpapi_decrypt_failed) && !_dpapiDismissed;
    },

    dismissDpapi() {
      _dpapiDismissed = true;  // 本会话一次性：切面板往返/重开本面板不再弹
      this.dpapiBannerOn = false;
    },

    init() {
      this._dpapiSync();
      _dataCtx.onMessage((msg) => {
        if (msg.type === 'chat_exported') {
          _dataCtx.toast(`已导出 ${msg.payload.count} 条 → ${msg.payload.path}`, 'success');
        }
        // N3：保存后后端回推新快照——重填清零则横幅就地消失；仍带标记且未
        // dismissed 则保持/重现（如实反映后端现状）
        if (msg.type === 'settings') this._dpapiSync();
        if (msg.type === 'logs') this.logs = msg.payload.lines || '';
        if (msg.type === 'caches_cleared') _dataCtx.toast('搜索/网页缓存已清空', 'success');
        if (msg.type === 'backup_done') {
          this.packing = false;
          _dataCtx.toast(`打包完成 → data/exports/${msg.payload.name}`, 'success');
          this.refreshBackups();
        }
        if (msg.type === 'backups') this.backups = msg.payload.items || [];
        if (msg.type === 'backup_restored') {
          this.restoring = '';
          _dataCtx.toast(msg.payload.message || (msg.payload.ok ? '还原完成' : '还原失败'),
            msg.payload.ok ? 'success' : 'error');
          if (msg.payload.ok) this.refreshBackups();
        }
        // N23：清空数据回执——ok 收起双确认区并刷新备份列表（新快照立即可见）；
        // 失败（快照失败中止/事务回滚）同样收起，错误详情由后端 message 带回
        if (msg.type === 'data_wiped') {
          this.wiping = false;
          this.wipeArmed = false;
          this.wipeWord = '';
          _dataCtx.toast(msg.payload.message || (msg.payload.ok ? '已清空' : '清空失败'),
            msg.payload.ok ? 'success' : 'error');
          if (msg.payload.ok) this.refreshBackups();
        }
        // P0-3 B 方案 2026-12-06：可移植导出/导入回执
        if (msg.type === 'portable_exported') {
          this.porting = false;
          const p = msg.payload || {};
          if (p.json) this._downloadJson(p.json, this._portableName(p.path));
          const c = p.counts || {};
          _dataCtx.toast(`已导出全部内容：记忆 ${c.memories || 0}、日记 ${c.diary || 0}、` +
            `世界书 ${c.worldbook || 0}、说说 ${c.moments || 0}（${p.path || 'exports/'}）`, 'success');
        }
        if (msg.type === 'portable_imported') {
          this.importing = false;
          _dataCtx.toast(msg.payload?.message || (msg.payload?.ok ? '导入完成' : '导入失败'),
            msg.payload?.ok ? 'success' : 'error');
        }
        if (msg.type === 'error') _dataCtx.toast(msg.payload?.message || '操作失败', 'error');
      });
      this.refreshBackups();   // 打开面板即见备份列表
    },

    exportChat() {
      _dataCtx.api.sendWS && _dataCtx.api.sendWS('export_chat', { format: this.exportFormat });
    },
    // 2026-09-09 补确认：破坏性操作（原实现直接清，代理按"零增减"未动，此处补上）
    // §6.5：确认走 Sheet（不用系统 confirm）
    async clearCaches() {
      const ok = await sheetConfirm({
        title: '清空搜索缓存？',
        desc: '清掉后下次查询会重新联网。',
        okText: '清空', danger: true,
      });
      if (!ok) return;
      _dataCtx.api.sendWS && _dataCtx.api.sendWS('clear_caches', {});
    },
    refreshLogs() { _dataCtx.api.sendWS && _dataCtx.api.sendWS('get_logs', { lines: 200 }); },
    // ---- 一键打包/还原（09-11）----
    packBackup() {
      if (this.packing) return;
      this.packing = true;
      _dataCtx.api.sendWS && _dataCtx.api.sendWS('export_backup', {});
    },
    refreshBackups() { _dataCtx.api.sendWS && _dataCtx.api.sendWS('list_backups', {}); },
    async restoreBackup(name) {
      if (this.restoring) return;
      const ok = await sheetConfirm({
        title: `用「${name}」还原整个数据？`,
        desc: '当前聊天/记忆/模型设置会被备份包内容覆盖（还原前会自动先打包一份当前状态）。还原后需要重启应用完全生效。',
        okText: '还原', danger: true,
      });
      if (!ok) return;
      this.restoring = name;
      _dataCtx.api.sendWS && _dataCtx.api.sendWS('restore_backup', { name, confirm: true });
    },
    // ---- 可移植导出/导入（P0-3 B 方案，2026-12-06）：换机后在新库重建内容 ----
    exportPortable() {
      if (this.porting) return;
      this.porting = true;
      _dataCtx.api.sendWS && _dataCtx.api.sendWS('export_portable', {});
    },
    importPortable() {
      if (this.importing) return;
      const fi = document.createElement('input');
      fi.type = 'file';
      fi.accept = 'application/json,.json';
      fi.onchange = () => {
        const f = fi.files && fi.files[0];
        if (!f) return;
        const r = new FileReader();
        r.onload = () => {
          this.importing = true;
          // 15s 兜底（同 doWipe 惯例）：应答丢失只解锁不谎报，迟到回执仍照常处理
          setTimeout(() => {
            if (this.importing) {
              this.importing = false;
              _dataCtx.toast('导入请求没有收到回执，请稍后查看内容条数确认', 'error');
            }
          }, 15000);
          _dataCtx.api.sendWS && _dataCtx.api.sendWS('import_portable', { json_text: String(r.result || '') });
        };
        r.onerror = () => { this.importing = false; _dataCtx.toast('文件读取失败', 'error'); };
        r.readAsText(f, 'utf-8');
      };
      fi.click();
    },
    jumpToModel() {
      if (typeof window.__activatePanel === 'function') window.__activatePanel('model');
    },
    _portableName(path) {
      const parts = String(path || '').split(/[\\/]/);
      return parts[parts.length - 1] || 'portable_export.json';
    },
    _downloadJson(text, name) {
      const blob = new Blob([text || ''], { type: 'application/json;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = name || 'portable_export.json';
      a.click();
      URL.revokeObjectURL(a.href);
    },
    // ---- 清空数据/恢复出厂（N23）----
    // 双确认第一步：讲清范围与反悔路径的确认框；过闸才展开输词区
    async startWipe() {
      if (this.wiping) return;
      const ok = await sheetConfirm({
        title: '清空全部数据？',
        desc: '将清空：聊天记录、她的记忆与印象、日记/总结/说说、亲密度与情感、金币与流水、对局、各类日志；将保留：角色卡与模型设置。清空前会自动打包一份完整快照到 data/exports/（随时可从备份还原，可反悔）。',
        okText: '继续', danger: true,
      });
      if (!ok) return;
      this.wipeWord = '';
      this.wipeArmed = true;
    },
    cancelWipe() {
      this.wipeArmed = false;
      this.wipeWord = '';
    },
    // 双确认第二步：确认词校验在 send 前再守一道（与按钮 :disabled 双保险，
    // 绕过 UI 直调方法也过不去）；后端另有 confirm 硬校验
    doWipe() {
      if (this.wiping || !this.wipeArmed || this.wipeWord !== '清空') return;
      this.wiping = true;
      // P62/P73 惯例：应答丢失 15s 兜底（mock 预览无 wipe_data 桩），只解锁
      // 不谎报结果——迟到的 data_wiped 若赶上仍会照常处理
      setTimeout(() => {
        if (this.wiping) {
          this.wiping = false;
          _dataCtx.toast('清空请求没有收到回执，请刷新备份列表确认或稍后重启应用查看', 'error');
        }
      }, 15000);
      _dataCtx.api.sendWS && _dataCtx.api.sendWS('wipe_data', { confirm: true });
    },
    fmtSize(n) {
      return n > 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : Math.round(n / 1024) + ' KB';
    },
  }));
});

PanelRegistry.register({
  id: 'data',
  group: '系统',
  title: '数据与日志',
  desc: '聊天记录导出、跨机迁移（内容导出/导入重建）、运行日志查看、搜索缓存清理。',
  icon: ICONS.about,
  layer: 'basic',
  keywords: ['导出', '导入', '迁移', '换机', '日志', '缓存', '备份', '数据'],

  render(container, ctx) {
    _dataCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="dataPanel">
        <div class="banner" x-show="dpapiBannerOn" style="margin-bottom: var(--sp-4); border: 1px solid var(--border); border-radius: var(--r-md);">
          <div style="display: flex; flex-direction: column; gap: var(--sp-2);">
            <span>检测到无法解密的已保存密钥：这份备份来自另一台电脑 / 另一个 Windows 用户，数据库密文与本机绑定，无法直接还原。可以走下面两条路：</span>
            <span>① 先用下方「导出全部内容」把记忆、日记、世界书、说说带走，在新机器起好新库后导入重建；</span>
            <span>② API Key 是机器绑定密文，换机后需要在 模型 面板重新填写一次。</span>
            <div class="mini-row">
              <button class="btn btn-sm" @click="jumpToModel()">去模型面板重填 API Key</button>
              <button class="btn btn-sm" @click="dismissDpapi()">知道了</button>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">导出聊天记录</div>
              <div class="field-desc">主窗口聊天导出为文件（data/exports/，不含游戏对话）。</div>
            </div>
            <div class="field-control mini-row">
              <select class="input" x-model="exportFormat">
                <option value="md">Markdown</option>
                <option value="txt">纯文本</option>
                <option value="json">JSON</option>
                <option value="html">网页</option>
              </select>
              <button class="input" @click="exportChat()">导出</button>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">清空缓存</div>
              <div class="field-desc">清掉搜索结果与网页正文缓存（下次查询重新联网）。</div>
            </div>
            <div class="field-control"><button class="input" @click="clearCaches()">清空</button></div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">跨机迁移（导出全部内容 / 导入重建）</div>
              <div class="field-desc">把记忆、日记、世界书、说说导出为一个明文 JSON；换机或换 Windows 用户后，在新机器起好新库，用「从 JSON 导入」把内容重建回来。导出不含数据库密文与 API Key；换机后 API Key 需在模型面板重填一次。重复导入不会产生重复条目。</div>
            </div>
            <div class="field-control mini-row">
              <button class="input" :disabled="porting" @click="exportPortable()" x-text="porting ? '导出中…' : '导出全部内容'"></button>
              <button class="input" :disabled="importing" @click="importPortable()" x-text="importing ? '导入中…' : '从 JSON 导入'"></button>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">备份与还原（整个她）</div>
              <div class="field-desc">一键打包全部数据：数据库（聊天/记忆/金币）+ 模型设置 + 头像表情 → data/exports/。换机或出问题时选一个包还原；跨机还原后需重填 API Key（密文与机器绑定）。还原前会自动先打包当前状态。</div>
            </div>
            <div class="field-control"><button class="input" :disabled="packing" @click="packBackup()" x-text="packing ? '打包中…' : '立即打包'"></button></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">备份包</div>
              <div class="field-control"><button class="input" @click="refreshBackups()">刷新列表</button></div>
            </div>
            <div class="field-col" x-show="backups.length === 0">
              <div class="field-desc">还没有备份包——点上面「立即打包」或「刷新列表」。</div>
            </div>
            <template x-for="b in backups" :key="b.name">
              <div class="mini-row" style="justify-content: space-between; align-items: center;">
                <span class="field-desc" x-text="b.name + '（' + fmtSize(b.size) + '）'"></span>
                <button class="btn btn-sm" :disabled="restoring === b.name"
                        @click="restoreBackup(b.name)"
                        x-text="restoring === b.name ? '还原中…' : '还原'"></button>
              </div>
            </template>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">清空数据（恢复出厂）</div>
              <div class="field-desc">清空聊天记录、她的记忆/印象/日记/说说、亲密度情感、金币流水、对局与各类日志；保留角色卡与模型设置。清空前自动打包完整快照（上方列表可见，随时可还原，可反悔）。</div>
            </div>
            <div class="field-control"><button class="btn btn-danger" :disabled="wiping" @click="startWipe()" x-text="wiping ? '清空中…' : '清空数据…'"></button></div>
          </div>
          <!-- N23 双确认第二步：只在第一步确认后展开，确认词≠「清空」时按钮不可点 -->
          <div class="field-col" x-show="wipeArmed && !wiping">
            <div class="field-desc" style="color: var(--danger); font-weight: 600;">第二次确认：此操作破坏性最大且不可撤销（只能从快照还原）。输入「清空」解锁确认按钮。</div>
            <div class="mini-row">
              <input class="input" type="text" placeholder="在此输入：清空" x-model="wipeWord">
              <button class="btn btn-danger" :disabled="wiping || wipeWord !== '清空'" @click="doWipe()">确认清空</button>
              <button class="btn btn-sm" @click="cancelWipe()">取消</button>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">运行日志</div>
              <div class="field-desc">排障用：最近 200 行后端日志。</div>
            </div>
            <div class="field-control"><button class="input" @click="refreshLogs()">刷新日志</button></div>
          </div>
          <textarea class="textarea" rows="12" readonly placeholder='点击"刷新日志"查看后端运行日志（末尾 200 行）…' x-model="logs"></textarea>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
