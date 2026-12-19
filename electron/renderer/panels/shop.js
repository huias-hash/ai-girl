/* 面板：小卖部（金币商店，06 §6.6 金币出口 / D5，2026-09-09）
   Alpine 声明式范式（三步模式同 model.js）。条目来自后端 config（shop.items，
   可自由增删）；购买 = economy.spend 原子扣款，余额不足报错提示去游戏赢币；
   P66 购买幂等（2026-10-06）：每单带随机唯一 client_order_id（pendingOrder，
   超时重试沿用同单号），后端按号去重不双扣；
   shop_items 另带 her_purse（她的零花钱，批4 A2-1，头部只读展示）；
   她的反应经后台生成后走 proactive_message 气泡进聊天窗（本面板只 toast）。 */
let _shopCtx = null;

// shop_buy 可能回的错误码（backend/app/routers/shop.py h_shop_buy 实发清单）
const SHOP_BUY_ERROR_CODES = ['shop_disabled', 'invalid_params', 'insufficient_funds'];

// P66 购买幂等（2026-10-06）：随机唯一购买单号。带 buy- 前缀保证非纯数字，
// 后端原样落 transactions.source_event_id（INTEGER 亲和列）不发生数字转换，
// 直接吃其唯一索引的重放拦截
function _shopOrderId() {
  return 'buy-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
}

document.addEventListener('alpine:init', () => {
  Alpine.data('shopPanel', () => ({
    balance: null,
    herPurse: null,
    items: [],
    enabled: true,
    buyingId: null,
    // P66：在途购买单 { itemId, orderId }。shop_bought/白名单 error 到达即清
    // （成交/真失败=本轮结束）；15s 超时兜底复位 buyingId 时保留——同一商品
    // 重试沿用同一单号，后端按号去重不双扣（换商品则开新单，见 buy/buyCustom）
    pendingOrder: null,

    init() {
      this.reload();
      _shopCtx.onMessage((msg) => {
        if (msg.type === 'shop_items') {
          this.enabled = msg.payload.enabled !== false;
          this.balance = msg.payload.balance;
          this.herPurse = msg.payload.her_purse;
          this.items = msg.payload.items || [];
        } else if (msg.type === 'shop_bought') {
          this.buyingId = null;
          this.pendingOrder = null;
          if (msg.payload.ok) {
            this.balance = msg.payload.balance;
            // 随口送一个：成功后清空输入（列表不变，余额就地更新 + reload 兜底）
            if (msg.payload.item_id === 'custom') {
              this.customName = '';
              this.customPrice = '';
              this.reload();
            }
            _shopCtx.toast('买好啦，她一会儿就来找你', 'success');
          } else {
            // 真后端失败走 error 类型；ok=false 属防御分支，不做静默
            _shopCtx.toast(msg.payload.message || '没买成，稍后再试试', 'error');
          }
        } else if (msg.type === 'error'
                   && SHOP_BUY_ERROR_CODES.includes(msg.payload.code || '')) {
          // 购买在途的失败（shop_disabled/invalid_params/insufficient_funds）：
          // P1：去掉 buyingId 前置——以 code 白名单为准（慢应答/竞态下 buyingId
          // 可能已超时清零，原前置会漏 toast 只剩主聊天横幅）；就地 toast 并解锁
          this.buyingId = null;
          this.pendingOrder = null;
          _shopCtx.toast(msg.payload.message || '没买成，去看看余额够不够？', 'error');
        }
      });
    },

    reload() {
      if (typeof _shopCtx.api.sendWS === 'function') _shopCtx.api.sendWS('shop_list', {});
    },

    customName: '',
    customPrice: '',

    async buy(it) {
      if (this.buyingId) return;
      const ok = await sheetConfirm({
        title: `花 ${it.price} 金币买「${it.name}」？`,
        desc: '确认后立即扣款下单。', okText: '购买',
      });
      if (!ok) return;
      // P66 幂等：同一商品在途单未决（含 15s 超时兜底复位后重试）沿用同一
      // client_order_id，后端按号去重；换商品/已成交再买则开新单（合法二次购买）
      if (!(this.pendingOrder && this.pendingOrder.itemId === it.id)) {
        this.pendingOrder = { itemId: it.id, orderId: _shopOrderId() };
      }
      this.buyingId = it.id;
      if (typeof _shopCtx.api.sendWS === 'function') {
        _shopCtx.api.sendWS('shop_buy',
          { item_id: it.id, client_order_id: this.pendingOrder.orderId });
      }
      // 错误由上面 onMessage 的 error 分支就地 toast；超时兜底复位（P1：与 model.js 对齐 15s）
      setTimeout(() => { this.buyingId = null; }, 15000);
    },

    // 随口送一个（2026-09-10 补实现，此前模板调用了未定义方法点击必抛错）。
    // 契约见 backend/app/routers/shop.py h_shop_buy：item_id='custom' 时
    // custom_name 必填（≤30 字），custom_price 为正整数（后端钳制到 10~999，
    // 默认 30）；成功回 shop_bought{ok,balance}，失败回 error 三码之一；
    // client_order_id 幂等语义同 buy（P66：超时重试沿用同单号不双扣）
    buyCustom() {
      if (this.buyingId) return;
      const name = String(this.customName || '').trim();
      const price = Number(this.customPrice);
      if (!name) { _shopCtx.toast('先写想送她什么，再送出吧', 'error'); return; }
      if (!Number.isInteger(price) || price <= 0) {
        _shopCtx.toast('价格要填正整数金币（建议 10~999）', 'error');
        return;
      }
      if (!(this.pendingOrder && this.pendingOrder.itemId === 'custom')) {
        this.pendingOrder = { itemId: 'custom', orderId: _shopOrderId() };
      }
      this.buyingId = 'custom';
      if (typeof _shopCtx.api.sendWS === 'function') {
        _shopCtx.api.sendWS('shop_buy', {
          item_id: 'custom', custom_name: name, custom_price: price,
          client_order_id: this.pendingOrder.orderId });
      }
      // 错误由 onMessage 的 error 分支就地 toast；超时兜底复位（P1：与 model.js 对齐 15s）
      setTimeout(() => { this.buyingId = null; }, 15000);
    },
  }));
});

PanelRegistry.register({
  id: 'shop',
  group: '她的世界',
  title: '小卖部',
  desc: '游戏赢来的金币在这里花掉：送她小礼物，她会开心，也会记得这些事。',
  icon: ICONS.persona,
  layer: 'basic',
  keywords: ['金币', '商店', '余额', '消费', '礼物', '奶茶', '花钱', 'shop'],

  render(container, ctx) {
    _shopCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="shopPanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">我的金币</div>
              <div class="field-desc">金币从游戏里赢来（21点/卡牌战斗/消除战斗/弹珠对决/钓鱼对决），在这里花掉。</div>
            </div>
            <div class="field-control">
              <span class="badge accent" style="font-size: var(--fs-md);"
                    x-text="balance == null ? '…' : balance + ' 枚'"></span>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">她的钱包</div>
              <div class="field-desc">她自己的零花钱（对局彩头赢来的）。她偶尔会拿去买点小东西，偶尔还会分你一份——只可围观，不可支配。</div>
            </div>
            <div class="field-control">
              <span class="badge accent" style="font-size: var(--fs-md);"
                    x-text="herPurse == null ? '…' : herPurse + ' 枚'"></span>
            </div>
          </div>
        </div>
        <div class="card">
          <template x-if="!enabled">
            <div class="empty">商店没有开门。</div>
          </template>
          <template x-for="it in items" :key="it.id">
            <div class="field" style="align-items:center;">
              <div class="field-label">
                <div class="field-title" x-text="it.name"></div>
                <div class="field-desc" x-text="it.desc"></div>
              </div>
              <div class="field-control">
                <button class="btn btn-sm btn-primary" @click="buy(it)"
                        :disabled="buyingId === it.id"
                        x-text="buyingId === it.id ? '…' : it.price + ' 金币'"></button>
              </div>
            </div>
          </template>
          <div class="empty" x-show="enabled && items.length === 0" style="display:none;">货架还空着呢——去 config 的 shop.items 上点货吧。</div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">随口送一个</div>
              <div class="field-desc">想要什么直接写（奶茶换成她爱的、一场电影、一句道歉…），价格你说了算。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="mini-row">
                  <input class="input" type="text" x-model="customName" placeholder="如：请她喝秋天第一杯奶茶 / 一张电影票">
                  <input class="input" type="number" style="max-width:90px" min="10" max="999" x-model="customPrice" placeholder="30">
                </div>
                <button class="btn btn-sm btn-primary" style="align-self:flex-start" :disabled="buyingId === 'custom'"
                        @click="buyCustom()" x-text="buyingId === 'custom' ? '…' : '送出'"></button>
              </div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="field-desc">买下之后她会马上在聊天窗口里回应你。想调整商品和价格？改 backend/config.json 的 shop 段。</div>
        </div>
      </div>`;
    container.append(wrap);
  },
});
