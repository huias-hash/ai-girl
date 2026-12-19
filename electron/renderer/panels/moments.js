/* 面板：说说（2026-09-10 用户定案：与日记同级，独立主导航入口；自 diary 面板拆出）——
   说说=碎片动态（游戏战报/网络分享/心情），无门槛（朋友圈公开性）。
   只读 + 点赞（点赞喂情绪系统并记事件，她会知道）。 */
let _momentsCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('momentsPanel', () => ({
    moments: [],
    loaded: false, // P63：首份应答前不亮空态文案（否则"她还没发过说说"先闪）

    init() {
      _momentsCtx.onMessage((msg) => {
        if (msg.type === 'moments') { this.loaded = true; this.moments = (msg.payload?.items || []).slice(); }
        if (msg.type === 'moment_liked' && msg.payload?.ok) {
          const it = this.moments.find(m => m.id === msg.payload.id);
          if (it) it.liked = msg.payload.liked ? 1 : 0;
          _momentsCtx.toast(msg.payload.liked ? '已点赞，她会知道的' : '已取消赞');
        }
        if (msg.type === 'moment_new') this.load();
        if (msg.type === 'error') _momentsCtx.toast(msg.payload?.message || '操作失败', 'error');
      });
      this.load();
    },

    load() {
      if (typeof _momentsCtx.api.sendWS === 'function') _momentsCtx.api.sendWS('get_moments', {});
    },
    toggleLike(m) {
      if (typeof _momentsCtx.api.sendWS === 'function') _momentsCtx.api.sendWS('like_moment', { id: m.id, liked: !m.liked });
    },
  }));
});

PanelRegistry.register({
  id: 'moments',
  group: '她的世界',
  title: '说说',
  desc: '她的空间动态：游戏战报、网络分享、心情碎片。点赞她会知道你来过。',
  icon: ICONS.moments,
  layer: 'basic',
  keywords: ['说说', '动态', '空间', '朋友圈', '点赞', '战报'],

  render(container, ctx) {
    _momentsCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="momentsPanel">
        <div class="card">
          <div class="field-desc" style="margin-bottom:8px">她发的空间动态：游戏战报、网络分享、心情碎片。点赞她会知道。</div>
          <div class="usage-list" style="max-height:480px">
            <template x-for="m in moments" :key="m.id">
              <div class="moment-card">
                <div class="moment-meta">
                  <span x-text="(m.created_at || '').slice(5, 16)"></span>
                  <span class="moment-src" x-text="m.source === 'game' ? '游戏战报' : (m.source === 'share' ? '分享' : '心情')"></span>
                </div>
                <div class="moment-content" x-text="m.content"></div>
                <button class="btn btn-sm like-btn" :class="{ liked: !!m.liked }" @click="toggleLike(m)">
                  <svg class="ic" aria-hidden="true"><use href="#i-heart"/></svg>
                  <span x-text="m.liked ? '已赞' : '点赞'"></span>
                </button>
              </div>
            </template>
            <div class="usage-empty" x-show="loaded && moments.length === 0">她还没有发过说说——打游戏赢了、逛网看到好玩的，她会来这里发。</div>
          </div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
