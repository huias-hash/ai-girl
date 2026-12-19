/* 面板：游戏（G2 §6.2）——她的决策解析策略，改即即存
   （Alpine 声明式范式迁移，三步模式同 model.js。行为等价说明：
   重发次数初始值读后端真值（config 声明 game.decision_retry=0，F3 2026-10-06
   三处对齐）：Number(decision_retry ?? 0) 仅与 0/1/2 逐项比对 option；
   无匹配时落 '0'（默认口径：出错走规则兜底）。保存 payload 不变。 */
let _gameCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('gamePanel', () => ({
    decisionRepair: true,
    decisionRetry: '0',

    init() {
      const game = _gameCtx.settings?.game || {};
      this.decisionRepair = game.decision_repair_agent !== false;
      const n = Number(game.decision_retry ?? 0);
      this.decisionRetry = [0, 1, 2].includes(n) ? String(n) : '0';

      _gameCtx.onMessage((msg) => {
        if (msg.type === 'settings_saved') _gameCtx.toast('游戏设置已保存', 'success');
      });
    },

    autoSave() {
      _gameCtx.api.saveSettings({
        game: {
          decision_repair_agent: this.decisionRepair,
          decision_retry: Number(this.decisionRetry) || 0,
        },
      });
    },
  }));
});

PanelRegistry.register({
  id: 'game',
  group: '她的世界',
  title: '游戏',
  desc: '和她玩游戏（21点/卡牌战斗/消除战斗/弹珠对决/钓鱼对决）时，她的 AI 决策行为。',
  icon: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><rect x="2" y="3" width="5" height="7" rx="1"/><rect x="9" y="6" width="5" height="7" rx="1"/><path d="M12 2.5l.9 1.8 1.9.3-1.4 1.4.3 1.9-1.7-.9-1.7.9.3-1.9L9.2 4.6l1.9-.3.9-1.8Z"/></svg>',
  layer: 'basic',
  keywords: ['游戏', '卡牌', '卡牌战斗', '21点', '消除', '消除战斗', '弹珠', '弹珠对决', '钓鱼', '钓鱼对决', '决策', '解析', '修复', '重试', '格式'],

  render(container, ctx) {
    _gameCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="gamePanel">
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">决策修复助手</div>
              <div class="field-desc">她的回话偶尔会不符合程序要求的 JSON 格式。开启后，格式出错时先让一次快速小调用把格式修好再执行（只修格式，不改她的决定）。关闭则跳过直接重发。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width align-center">
                <button type="button" class="switch" :class="{ on: decisionRepair }" role="switch"
                      aria-label="对局失败自动修模型"
                      :aria-checked="String(decisionRepair)"
                      @click="decisionRepair = !decisionRepair; autoSave()"></button>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">格式出错时重发次数</div>
              <div class="field-desc">修复仍失败时，把原请求重发给她的次数（每次都算进她的"思考时间"）。</div>
            </div>
            <div class="field-control">
              <div class="field-control auto-width">
                <select class="select" x-model="decisionRetry" @change="autoSave()">
                  <option value="0">重发 0 次（默认，出错走规则兜底）</option>
                  <option value="1">重发 1 次</option>
                  <option value="2">重发 2 次（最稳，最慢）</option>
                </select>
              </div>
            </div>
          </div>
          <div class="field-desc">无论怎么配，她卡住时程序都会替她出一手合法操作，游戏永远不会卡死。</div>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
