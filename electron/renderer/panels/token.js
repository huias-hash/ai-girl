/* 面板：用量统计（2026-09-10 重写为"官网式"筛选页，参照 DeepSeek 用量页）
   - 快捷筛选（今天/近7天/近30天/本月）+ 自定义起止日期
   - 模型汇总表：范围内按模型聚合（输入/输出/缓存命中/未命中/命中率）
   - 每日明细表：日期 × 模型 一行一条（token_stats 本就按日攒行，查询即得）
   缓存命中为 provider 真实上报（DeepSeek / GLM 等支持前缀缓存的来源），按约 1/10 价计费。 */
let _tokenCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('tokenPanel', () => ({
    start: '',
    end: '',
    rows: [],
    calls: [],
    budget: {}, // P0-1：当日预算快照（get_usage 应答 budget 段；未配预算=空对象，模板表达式才不会踩 null）
    budgetNotified: false, // 超限系统通知每会话只弹一次
    loaded: false, // P63：首份应答前不亮空态文案（三处"还没有用量记录"先闪）

    init() {
      _tokenCtx.onMessage((msg) => {
        if (msg.type === 'usage') {
          this.loaded = true;
          this.rows = msg.payload?.rows || [];
          this.calls = msg.payload?.calls || [];
          this.budget = msg.payload?.budget || {};
          this._checkBudgetNotify();
        }
        if (msg.type === 'error' && msg.payload?.code === 'unknown_type') {
          _tokenCtx.toast('后端不认识这个操作——请完全退出可栗并重新启动（后端有更新）', 'error');
        }
      });
      this.preset('7d');
    },

    // 本地日（token_stats 口径=本地日；toISOString 是 UTC，凌晨会把"今天"算成昨天）
    _fmt(d) {
      const p = (n) => String(n).padStart(2, '0');
      return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
    },
    preset(kind) {
      const now = new Date();
      const today = this._fmt(now);
      this.end = today;
      if (kind === 'today') this.start = today;
      if (kind === '7d') this.start = this._fmt(new Date(now.getTime() - 6 * 86400000));
      if (kind === '30d') this.start = this._fmt(new Date(now.getTime() - 29 * 86400000));
      if (kind === 'month') this.start = today.slice(0, 8) + '01';
      this.query();
    },

    query() {
      if (!this.start || !this.end || this.start > this.end) return;
      const api = this._api('getUsage');
      if (api) api({ start: this.start, end: this.end });
    },

    // 旧主进程（未完全重启）preload 里没有新 API——直接说明，别静默
    _api(name) {
      if (typeof _tokenCtx.api[name] !== 'function') {
        _tokenCtx.toast('当前应用是旧版本，请完全退出可栗（含托盘/后台进程）后重新启动', 'error');
        return null;
      }
      return _tokenCtx.api[name];
    },

    num(v) { return (v || 0).toLocaleString(); },
    rate(h, m) {
      const a = +(h || 0), b = +(m || 0);
      return a + b === 0 ? '—' : Math.round(a / (a + b) * 100) + '%';
    },
    dayShort(d) { return (d || '').slice(5); },
    tsShort(t) { return (t || '').slice(5, 16); },

    // 范围内按模型聚合（官网"模型用量"视角）
    get byModel() {
      const acc = new Map();
      for (const r of this.rows) {
        const cur = acc.get(r.model) || { model: r.model, input: 0, output: 0, cache_hit: 0, cache_miss: 0 };
        cur.input += +r.input || 0; cur.output += +r.output || 0;
        cur.cache_hit += +r.cache_hit || 0; cur.cache_miss += +r.cache_miss || 0;
        acc.set(r.model, cur);
      }
      return [...acc.values()].sort((a, b) => (b.input + b.output) - (a.input + a.output));
    },
    // 范围内合计
    get total() {
      const t = { input: 0, output: 0, cache_hit: 0, cache_miss: 0 };
      for (const r of this.rows) {
        t.input += +r.input || 0; t.output += +r.output || 0;
        t.cache_hit += +r.cache_hit || 0; t.cache_miss += +r.cache_miss || 0;
      }
      return t;
    },

    // ---- P0-1 今日预算进度条 ----
    get budgetRatio() {
      const b = this.budget;
      if (!b || !b.daily_tokens) return 0;
      return Math.min(1, ((+b.used_tokens || 0) + (+b.reserved || 0)) / (+b.daily_tokens || 1));
    },
    get budgetState() {
      const b = this.budget;
      if (!b || !b.enabled || !b.daily_tokens) return 'off';
      if (this.budgetRatio >= 1) return 'over';
      if (this.budgetRatio >= (+b.warn_ratio || 0.8)) return 'warn';
      return 'ok';
    },
    _checkBudgetNotify() {
      if (this.budgetState === 'over' && !this.budgetNotified) {
        this.budgetNotified = true;
        _tokenCtx.toast('今日 Token 预算已用尽，新的模型请求已被拦下', 'warning');
      }
    },
  }));
});

PanelRegistry.register({
  id: 'token',
  group: '常规',
  title: '用量统计',
  desc: '按日期和模型查看 token 用量与缓存命中（命中部分按约 1/10 价计费；数据按本地日累积存储）。',
  icon: ICONS.token,
  layer: 'basic',
  keywords: ['token', '用量', '统计', '花费', '额度', '缓存', '命中', '日历'],

  render(container, ctx) {
    _tokenCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="tokenPanel">
        <div class="card" x-show="budget && budget.enabled">
          <div class="stat-title">今日预算</div>
          <div class="stat-label">
            <span x-text="num(budget.used_tokens)"></span> / <span x-text="num(budget.daily_tokens)"></span> tokens
            <span x-show="budget.daily_cost_cny > 0">· 约 <span x-text="Number(budget.used_cost_cny).toFixed(2)"></span> 元</span>
          </div>
          <div class="bar-row">
            <div class="bar-track">
              <div class="bar-fill" :class="budgetState" :style="'width:' + Math.round(budgetRatio * 100) + '%'"></div>
            </div>
          </div>
          <div class="stat-label" x-show="budgetState === 'warn'">已达提醒比例，后台任务可能会先让位聊天</div>
          <div class="stat-label" x-show="budgetState === 'over'">预算已用尽：新调用被拦下，后台任务静默跳过，聊天保留预留额度</div>
        </div>
        <div class="card">
          <div class="usage-filter">
            <div class="chip-row">
              <button class="chip" @click="preset('today')">今天</button>
              <button class="chip" @click="preset('7d')">近 7 天</button>
              <button class="chip" @click="preset('30d')">近 30 天</button>
              <button class="chip" @click="preset('month')">本月</button>
            </div>
            <div class="mini-row">
              <input class="input" type="date" x-model="start" @change="query()">
              <span class="usage-tilde">→</span>
              <input class="input" type="date" x-model="end" @change="query()">
              <button class="btn btn-sm" @click="query()">查询</button>
            </div>
          </div>
          <div class="stat-label" style="margin-top:10px" x-show="rows.length > 0">
            <span x-text="start"></span> ~ <span x-text="end"></span> 合计：
            输入 <span x-text="num(total.input)"></span> · 输出 <span x-text="num(total.output)"></span>
            · 缓存命中 <span x-text="num(total.cache_hit)"></span>（命中率 <span x-text="rate(total.cache_hit, total.cache_miss)"></span>）
          </div>
        </div>
        <div class="card">
          <div class="stat-title">模型用量</div>
          <div class="usage-head">
            <span class="m">模型</span><span class="n">输入</span><span class="n">输出</span><span class="n">缓存命中</span><span class="n">命中率</span>
          </div>
          <div class="usage-list">
            <template x-for="r in byModel" :key="r.model">
              <div class="usage-line">
                <span class="m" x-text="r.model"></span>
                <span class="n" x-text="num(r.input)"></span>
                <span class="n" x-text="num(r.output)"></span>
                <span class="n" x-text="num(r.cache_hit)"></span>
                <span class="n" x-text="rate(r.cache_hit, r.cache_miss)"></span>
              </div>
            </template>
            <div class="usage-empty" x-show="loaded && byModel.length === 0">这个时间段还没有用量记录</div>
          </div>
        </div>
        <div class="card">
          <div class="stat-title">每日明细</div>
          <div class="usage-head">
            <span class="d">日期</span><span class="m">模型</span><span class="n">输入</span><span class="n">输出</span><span class="n">缓存命中</span><span class="n">命中率</span>
          </div>
          <div class="usage-list">
            <template x-for="r in rows" :key="r.date + r.model">
              <div class="usage-line">
                <span class="d" x-text="dayShort(r.date)"></span>
                <span class="m" x-text="r.model"></span>
                <span class="n" x-text="num(r.input)"></span>
                <span class="n" x-text="num(r.output)"></span>
                <span class="n" x-text="num(r.cache_hit)"></span>
                <span class="n" x-text="rate(r.cache_hit, r.cache_miss)"></span>
              </div>
            </template>
            <div class="usage-empty" x-show="loaded && rows.length === 0">这个时间段还没有用量记录</div>
          </div>
        </div>
        <div class="card">
          <div class="stat-title">调用流水</div>
          <div class="stat-label" style="margin-bottom:8px">每一次模型调用的用途明细（最多显示最近 80 条；输入/输出为该次调用的 token 数）。</div>
          <div class="usage-head">
            <span class="d">时间</span><span class="m">用途</span><span class="m">模型</span><span class="n">输入</span><span class="n">输出</span>
          </div>
          <div class="usage-list">
            <template x-for="(c, i) in calls" :key="i">
              <div class="usage-line">
                <span class="d" x-text="tsShort(c.ts)"></span>
                <span class="m" x-text="c.purpose"></span>
                <span class="m" x-text="c.model"></span>
                <span class="n" x-text="num(c.input)"></span>
                <span class="n" x-text="num(c.output)"></span>
              </div>
            </template>
            <div class="usage-empty" x-show="loaded && calls.length === 0">这个时间段还没有调用记录</div>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
