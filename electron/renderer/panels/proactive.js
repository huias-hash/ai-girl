/* 面板：主动行为（04 章 / A 详设）——她的自检周期、免打扰、各类开关
   （Alpine 声明式范式迁移，三步模式同 model.js）
   2026-09-09 修复原实现渲染缺陷：旧代码 fieldRow('免打扰', dndEl) 把状态元素
   误传进 desc 槽被字符串化为 '[object HTMLDivElement]'，免打扰状态文本从未上屏；
   现改为 x-text="dndText" 直接绑定（proactive_dnd_state 消息通路本就完好）。 */
let _proactiveCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('proactivePanel', () => ({
    enabled: true,
    intervalMin: '15',
    todoExemptDnd: true,
    actions: {
      todo_remind: true,
      greet: true,
      thinking_about: true,
      comfort: true,
      ambient: true,
    },
    statusText: '—',
    dndText: '—', // 因上述渲染缺陷未上屏，仅保持数据通路（见文件头注释）
    // 「她为什么没说话」（N21）：后端 get_proactive_status 回传的最近动态
    // （[{time:'MM-DD HH:MM', text:'已中文化的原因'}]，最多 10 条），纯展示零换算
    recentLog: [],

    // 说说（空间动态，2026-09-10 定案）
    momentEnabled: true,
    momentGame: true,
    momentJudge: true,
    momentLimit: '1',

    init() {
      const p = _proactiveCtx.settings?.proactive || {};
      const a = p.actions || {};
      this.enabled = p.enabled !== false;
      this.todoExemptDnd = p.todo_exempt_dnd !== false;
      this.actions.todo_remind = a.todo_remind !== false;
      this.actions.greet = a.greet !== false;
      this.actions.thinking_about = a.thinking_about !== false;
      this.actions.comfort = a.comfort !== false;
      this.actions.ambient = a.ambient !== false;
      // 原实现：不在选项内的 interval 回退 '15'
      const v = String(Number(p.interval_min) || 15);
      this.intervalMin = ['5', '10', '15', '30', '60', '120', '240'].includes(v) ? v : '15';

      const m = _proactiveCtx.settings?.moments || {};
      this.momentEnabled = m.enabled !== false;
      this.momentGame = m.game_moment !== false;
      this.momentJudge = m.judge !== false;
      this.momentLimit = String(m.share_daily_limit ?? 1);

      _proactiveCtx.onMessage((msg) => {
        if (msg.type === 'settings_saved') _proactiveCtx.toast('主动行为设置已保存', 'success');
        if (msg.type === 'proactive_dnd_state') this.dndText = this.describeDnd(msg.payload);
        if (msg.type === 'proactive_status') {
          this.statusText = this.describeStatus(msg.payload);
          this.recentLog = (msg.payload && msg.payload.recent_log) || [];
        }
      });
      if (typeof _proactiveCtx.api.sendWS === 'function') {
        _proactiveCtx.api.sendWS('get_proactive_status', {});
        _proactiveCtx.api.sendWS('get_proactive_dnd', {});
      }
    },

    save() {
      _proactiveCtx.api.saveSettings({ moments: {
        enabled: this.momentEnabled,
        game_moment: this.momentGame,
        judge: this.momentJudge,
        share_daily_limit: Number(this.momentLimit) || 0,
      }});
      _proactiveCtx.api.saveSettings({ proactive: {
        enabled: this.enabled,
        interval_min: Number(this.intervalMin) || 15,
        todo_exempt_dnd: this.todoExemptDnd,
        actions: {
          todo_remind: this.actions.todo_remind, greet: this.actions.greet,
          thinking_about: this.actions.thinking_about, comfort: this.actions.comfort,
          ambient: this.actions.ambient,
        },
      }});
    },

    askDnd(mode) {
      if (typeof _proactiveCtx.api.sendWS === 'function') _proactiveCtx.api.sendWS('proactive_dnd', { mode });
    },

    describeDnd(d) {
      if (!d || !d.active) return '当前主动';
      if (d.mode === 'manual') return '已暂停（直到我恢复）';
      if (d.mode === 'temp') return `已暂停（至 ${d.until || ''}）`;
      return '当前主动';
    },
    // DB 时间戳为 UTC（全库约定，同 chat 的 formatMsgTime）：补 Z 转本地显示
    fmtTs(ts) {
      if (!ts) return '还没有';
      const d = new Date(String(ts).replace(' ', 'T') + 'Z');
      if (isNaN(d.getTime())) return String(ts).slice(5, 16);
      const p2 = (n) => String(n).padStart(2, '0');
      return `${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
    },
    describeStatus(s) {
      if (!s) return '—';
      return `${s.enabled ? '运行中' : '已关闭'} · 周期 ${s.interval_min} 分钟 · 今日主动 ${s.sent_today} 条 · 上次：${this.fmtTs(s.last_sent_at)}`;
    },
  }));
});

PanelRegistry.register({
  id: 'proactive',
  group: '系统',
  title: '主动行为',
  desc: '让她偶尔自己来找你：到点提醒、早上问候、久未见面的想念。系统通知也从这里控制。',
  icon: ICONS.proactive,
  layer: 'basic',
  keywords: ['主动', '通知', '免打扰', '提醒', '问候', '打扰', '周期'],

  render(container, ctx) {
    _proactiveCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="proactivePanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">开启主动行为</div>
              <div class="field-desc">关掉后她只在你发消息时回应。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: enabled }" role="switch"
                        aria-label="开启主动行为"
                        :aria-checked="String(enabled)" @click="enabled = !enabled; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">自检周期</div>
              <div class="field-desc">每隔多久想一次要不要找你（免打扰/游戏中不会打扰）。</div>
            </div>
            <div class="field-control">
              <select class="input" x-model="intervalMin" @change="save()">
                <option value="5">5 分钟</option>
                <option value="10">10 分钟</option>
                <option value="15">15 分钟</option>
                <option value="30">30 分钟</option>
                <option value="60">60 分钟</option>
                <option value="120">120 分钟</option>
                <option value="240">240 分钟</option>
              </select>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">当前状态</div>
            </div>
            <div class="field-control"><div class="field-desc" x-text="statusText"></div></div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">她最近的动态</div>
              <div class="field-desc">每个自检周期她想没想找你、为什么没说话（最近 10 条）。</div>
            </div>
          </div>
          <div class="plog-list" x-show="recentLog.length > 0">
            <template x-for="(it, i) in recentLog" :key="'plog-' + i">
              <div class="plog-item">
                <span class="plog-time" x-text="it.time"></span>
                <span class="plog-text" x-text="it.text"></span>
              </div>
            </template>
          </div>
          <div class="plog-list" x-show="recentLog.length === 0">
            <div class="plog-empty">还没有记录——等下一个自检周期。</div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">免打扰</div>
              <!-- 2026-09-09 修复体检代理发现的原实现 bug：状态元素曾被误传进
                   desc 槽字符串化，状态文本从未上屏；此处改为直接绑定 dndText -->
              <div class="field-desc" x-text="dndText"></div>
            </div>
            <div class="field-control"></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">暂停/恢复</div>
              <div class="field-desc">免打扰期间她照常想事情、记笔记，但不弹通知不发消息；到期待办可例外。</div>
            </div>
            <div class="field-control">
              <div class="seg">
                <button @click="askDnd('1h')">暂停 1 小时</button>
                <button @click="askDnd('today')">到今天结束</button>
                <button @click="askDnd('manual')">直到我恢复</button>
                <button @click="askDnd('off')">恢复主动</button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">到期待办可穿透免打扰</div>
              <div class="field-desc">关掉后免打扰期间连提醒也不发。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: todoExemptDnd }" role="switch"
                        aria-label="到期待办可穿透免打扰"
                        :aria-checked="String(todoExemptDnd)" @click="todoExemptDnd = !todoExemptDnd; save()"></button>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">到点提醒</div>
              <div class="field-desc">你让她提醒的事，时间一到她会主动说。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: actions.todo_remind }" role="switch"
                        aria-label="到点提醒"
                        :aria-checked="String(actions.todo_remind)" @click="actions.todo_remind = !actions.todo_remind; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">早上问候</div>
              <div class="field-desc">早上还没说话时打个招呼。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: actions.greet }" role="switch"
                        aria-label="早上问候"
                        :aria-checked="String(actions.greet)" @click="actions.greet = !actions.greet; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">久未见面想你</div>
              <div class="field-desc">超过半天没说话会来找你。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: actions.thinking_about }" role="switch"
                        aria-label="久未见面想你"
                        :aria-checked="String(actions.thinking_about)" @click="actions.thinking_about = !actions.thinking_about; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">关心烦恼</div>
              <div class="field-desc">她记着你在烦心的事时会问问。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: actions.comfort }" role="switch"
                        aria-label="关心烦恼"
                        :aria-checked="String(actions.comfort)" @click="actions.comfort = !actions.comfort; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">生活感闲聊</div>
              <div class="field-desc">偶尔随机说点小事（概率随周期）。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: actions.ambient }" role="switch"
                        aria-label="生活感闲聊"
                        :aria-checked="String(actions.ambient)" @click="actions.ambient = !actions.ambient; save()"></button>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">说说（她的空间动态）</div>
              <div class="field-desc">她会在左侧「说说」面板发动态：游戏战报、网络分享、心情。点赞她会知道。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: momentEnabled }" role="switch"
                        aria-label="说说"
                        :aria-checked="String(momentEnabled)" @click="momentEnabled = !momentEnabled; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">游戏结算战报</div>
              <div class="field-desc">打完牌/消除战斗，她可能发一条今日战绩记录。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: momentGame }" role="switch"
                        aria-label="游戏结算战报"
                        :aria-checked="String(momentGame)" @click="momentGame = !momentGame; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">她自己判断要不要发</div>
              <div class="field-desc">根据最近发生的事（事件总结）由小模型判断值不值得发一条。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: momentJudge }" role="switch"
                        aria-label="她自己判断要不要发"
                        :aria-checked="String(momentJudge)" @click="momentJudge = !momentJudge; save()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">分享类每日上限</div>
              <div class="field-desc">判断流发的说说每天最多几条；0 = 不限制。</div>
            </div>
            <div class="field-control"><input class="input" type="number" min="0" max="20" x-model="momentLimit" @change="save()"></div>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
