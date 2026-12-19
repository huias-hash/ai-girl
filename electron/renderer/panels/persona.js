/* 面板：角色（名字 / 性格 / 说话风格 / 关系 / 背景 / 第一次见面 / 头像）
   （Alpine 声明式范式迁移，三步模式同 model.js：① alpine:init 注册组件
   ② render() 注入 x-data 模板 ③ settings.js activate() 统一 initTree。）
   行为等价说明：顶部预览卡跟随「最近一次后端 persona 快照」(current) 而非
   输入框实时值（原 fill() 语义）；应用更改仍只提交有改动的字段，无改动只
   toast；恢复默认走 confirm()；头像走 set_avatar/clear_avatar 通路，
   预览刷新仍带时间戳防缓存。 */
let _personaCtx = null; // Alpine 工厂闭包引用当前面板 ctx（activate 时刷新）

document.addEventListener('alpine:init', () => {
  Alpine.data('personaPanel', () => ({
    current: {},      // 最近一次后端 persona 快照（预览卡数据源，原 fill() 语义）
    name: '',
    personality: '',
    speaking_style: '',
    relationship: '',
    background: '',
    likes: '',
    dislikes: '',
    examples: '',
    appearance: '',
    user_nickname: '',
    nickname_history: [],
    signature: '',
    first_meeting: '',
    herAvatarSrc: '', // '' = 尚未刷新（不设 src 属性，同原实现 img 无 src）
    myAvatarSrc: '',

    init() {
      _personaCtx.onMessage((msg) => {
        if (msg.type === 'persona') this.applyPersona(msg.payload);
        if (msg.type === 'persona_saved') { _personaCtx.toast('角色已更新', 'success'); _personaCtx.api.getPersona(); }
        if (msg.type === 'persona_reset') {
          _personaCtx.toast(msg.payload?.reset ? '已恢复默认' : '无可用覆盖层', msg.payload?.reset ? 'success' : 'error');
          _personaCtx.api.getPersona();
        }
        if (msg.type === 'persona_default_saved') {
          _personaCtx.toast(`当前设定已设为默认（${msg.payload?.name || ''}），恢复默认将回到这套`, 'success');
        }
        if (msg.type === 'avatar_saved') { _personaCtx.toast('头像已更新', 'success'); this.refreshAvatarPreviews(); }
        if (msg.type === 'error' && msg.payload?.code === 'avatar_failed') _personaCtx.toast(msg.payload.message, 'error');
      });
      // 多行输入随内容自动撑高（2026-12-07）：两栏后框更宽，高度仍按内容给足，
      // 长文本不再只露一小截；超过 360px 改为框内滚动。
      this.$el.addEventListener('input', (e) => {
        if (e.target && e.target.tagName === 'TEXTAREA') this.autosize(e.target);
      });
      _personaCtx.api.getPersona();
    },

    autosize(el) {
      if (!el || el.tagName !== 'TEXTAREA') return;
      const max = 360;
      // 先压到 0 再量：去掉 rows 固有高度的影响，按真实内容给高度
      el.style.height = '0px';
      const full = el.scrollHeight + 2;
      el.style.height = Math.max(56, Math.min(full, max)) + 'px';
      el.style.overflowY = full > max ? 'auto' : 'hidden';
    },
    autosizeAll() {
      if (!this.$el) return;
      this.$el.querySelectorAll('textarea').forEach((t) => this.autosize(t));
    },

    // 原 fill()：快照与表单同填，并刷新头像预览。
    // current 做浅拷贝：若消息方复用同一对象引用，Alpine 会跳过等值赋值导致
    // 预览不刷新（原命令式实现无条件重写 DOM，语义上每次消息都应刷新）
    applyPersona(cardData) {
      this.current = { ...(cardData || {}) };
      this.name = this.current.name || '';
      this.personality = this.current.personality || '';
      this.speaking_style = this.current.speaking_style || '';
      this.relationship = this.current.relationship || '';
      this.background = this.current.background || '';
      const arr = (v) => Array.isArray(v) ? v.join('、') : (v || '');
      this.likes = arr(this.current.likes);
      this.dislikes = arr(this.current.dislikes);
      this.examples = this.current.examples || '';
      this.appearance = this.current.appearance || '';
      this.user_nickname = this.current.user_nickname || '';
      this.signature = this.current.signature || '';
      this.nickname_history = this.current.nickname_history || [];
      this.first_meeting = this.current.first_meeting || '';
      this.refreshAvatarPreviews();
      // 早填进来的长文本也要按实际内容撑高（等 Alpine 把值刷进 DOM 之后量）
      this.$nextTick(() => this.autosizeAll());
    },

    // ---- 头像（硬约束 4：自定义头像，走后端 /avatar/{her|me} 解析链） ----
    refreshAvatarPreviews() {
      const bust = '?v=' + Date.now();
      this.herAvatarSrc = BackendConfig.httpUrl('/avatar/her') + bust;
      this.myAvatarSrc = BackendConfig.httpUrl('/avatar/me') + bust;
    },
    pickAvatar(kind) {
      const fi = document.createElement('input');
      fi.type = 'file';
      fi.accept = 'image/png,image/jpeg,image/webp';
      fi.onchange = () => {
        const f = fi.files && fi.files[0];
        if (!f) return;
        const r = new FileReader();
        r.onload = () => {
          if (typeof _personaCtx.api.sendWS === 'function') {
            _personaCtx.api.sendWS('set_avatar', { kind, data_url: r.result });
          }
        };
        r.readAsDataURL(f);
      };
      fi.click();
    },
    clearAvatar(kind) {
      if (_personaCtx.api.sendWS) _personaCtx.api.sendWS('clear_avatar', { kind });
    },

    // 预览卡：跟随后端快照，不随输入框实时变
    get previewName() { return this.current.name || '可栗'; },
    get previewDesc() { return this.current.personality || ''; },
    get previewInitial() { return (this.current.name || '可栗').trim().charAt(0) || '栗'; },

    apply() {
      const sent = {};
      const map = {
        name: this.name, personality: this.personality,
        speaking_style: this.speaking_style, relationship: this.relationship,
        background: this.background, first_meeting: this.first_meeting,
        likes: this.likes, dislikes: this.dislikes, examples: this.examples,
        appearance: this.appearance, user_nickname: this.user_nickname,
        signature: this.signature,
      };
      for (const [k, v] of Object.entries(map)) {
        if (v !== (this.current[k] || '')) sent[k] = v;
      }
      if (Object.keys(sent).length === 0) { _personaCtx.toast('没有改动'); return; }
      _personaCtx.api.updatePersona(sent);
    },

    async reset() {
      const ok = await sheetConfirm({
        title: '恢复为默认角色设定？',
        desc: '你的个性化修改（名字/头像/开场白/签名）将被丢弃。', okText: '恢复默认', danger: true,
      });
      if (ok) _personaCtx.api.resetPersona();
    },

    setDefault() {
      const api = _personaCtx.api;
      if (typeof api.setPersonaDefault !== 'function') {
        _personaCtx.toast('当前应用是旧版本，请完全退出可栗后重新启动', 'error');
        return;
      }
      api.setPersonaDefault();
    },
  }));
});

PanelRegistry.register({
  id: 'persona',
  group: '常规',
  title: '角色',
  desc: '她是谁。修改后即时生效，只保存有改动的字段。',
  icon: ICONS.persona,
  layer: 'basic',
  keywords: ['角色', '人设', '性格', '名字', '背景', '关系', 'persona', '头像', '第一次见面', '外貌', '称呼', '默认'],

  render(container, ctx) {
    _personaCtx = ctx;
    const wrap = el('div');
    wrap.innerHTML = `
      <div x-data="personaPanel">
        <div class="card persona-preview">
          <div class="persona-avatar" x-text="previewInitial"></div>
          <div>
            <div class="persona-name" x-text="previewName"></div>
            <div class="persona-desc muted" x-text="previewDesc"></div>
          </div>
        </div>
        <div class="card persona-form">
          <div class="field">
            <div class="field-label"><div class="field-title">名字</div></div>
            <div class="field-control"><input class="input" type="text" x-model="name" placeholder="可栗"></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">性格</div>
              <div class="field-desc">她是什么样的「人」。</div>
            </div>
            <div class="field-control"><textarea class="textarea" rows="3" x-model="personality" placeholder="活泼、温柔、有点小傲娇…"></textarea></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">说话风格</div>
              <div class="field-desc">语气、口癖、长短句偏好。</div>
            </div>
            <div class="field-control"><textarea class="textarea" rows="2" x-model="speaking_style" placeholder="说话简短，喜欢用语气词…"></textarea></div>
          </div>
          <div class="field">
            <div class="field-label"><div class="field-title">与你的关系</div></div>
            <div class="field-control"><input class="input" type="text" x-model="relationship" placeholder="你的同桌 / 青梅竹马…"></div>
          </div>
          <div class="field">
            <div class="field-label"><div class="field-title">背景故事</div></div>
            <div class="field-control"><textarea class="textarea" rows="3" x-model="background" placeholder="她的来历、你们之间的故事…"></textarea></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">外貌</div>
              <div class="field-desc">她的长相特征（发色/瞳色/穿搭风格…），供文字描写与画面想象。</div>
            </div>
            <div class="field-control"><textarea class="textarea" rows="2" x-model="appearance" placeholder="栗色双马尾、爱穿连帽衫…"></textarea></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">个性签名</div>
              <div class="field-desc">显示在对话窗口顶部她的名字下；留空则自动显示她最新一条说说。</div>
            </div>
            <div class="field-control"><input class="input" type="text" x-model="signature" placeholder="今天也要元气满满！"></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">对用户的称呼</div>
              <div class="field-desc">她会用这个称呼你。留空时，第一次聊天她会亲自问你要。</div>
            </div>
            <div class="field-control"><input class="input" type="text" x-model="user_nickname" placeholder="老板 / 小某 / 直接叫名字…"></div>
            <div class="field-desc" x-show="nickname_history.length > 0">
              称呼记录：<span x-text="(nickname_history || []).map(h => '「' + h.name + '」' + (h.until ? ('（用到 ' + h.until + '）') : '')).join('、')"></span>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">喜欢</div>
              <div class="field-desc">爱好与喜好，顿号分隔。会注入她的角色卡。</div>
            </div>
            <div class="field-control"><input class="input" type="text" x-model="likes" placeholder="猫、甜食、打游戏…"></div>
          </div>
          <div class="field">
            <div class="field-label"><div class="field-title">讨厌</div></div>
            <div class="field-control"><input class="input" type="text" x-model="dislikes" placeholder="被忽视、太严肃的话题…"></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">对话示例</div>
              <div class="field-desc">3~5 轮「用户：…／她：…」示范，她学这种说话方式（比形容词管用）。</div>
            </div>
            <div class="field-control"><textarea class="textarea" rows="5" x-model="examples" placeholder="用户：今天好累啊
她：辛苦啦~要不要跟我吐槽一下，我洗耳恭听"></textarea></div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">第一次见面</div>
              <div class="field-desc">记忆全空时她"怎么认识你"的事实；有记忆后不再注入。</div>
            </div>
            <div class="field-control"><textarea class="textarea" rows="2" x-model="first_meeting" placeholder='记忆全空时注入的"第一次见面"事实…'></textarea></div>
          </div>
        </div>
        <div class="card">
          <div class="field">
            <div class="field-label">
              <div class="field-title">她的头像</div>
              <div class="field-desc">PNG/JPG/WebP，未设置时用首字头像。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="field-inline">
                  <img class="avatar-preview" alt="她" :src="herAvatarSrc || null" @error="$el.style.display='none'" @load="$el.style.display=''" title="她（加载失败自动隐藏，未设置时用首字头像）">
                  <button class="input" @click="pickAvatar('her')">选择图片</button>
                  <button class="input" @click="clearAvatar('her')">移除</button>
                </div>
              </div>
            </div>
          </div>
          <div class="field">
            <div class="field-label">
              <div class="field-title">你的头像</div>
              <div class="field-desc">显示给她的"你"。</div>
            </div>
            <div class="field-control">
              <div class="field-col">
                <div class="field-inline">
                  <img class="avatar-preview" alt="我" :src="myAvatarSrc || null" @error="$el.style.display='none'" @load="$el.style.display=''" title="我（加载失败自动隐藏）">
                  <button class="input" @click="pickAvatar('me')">选择图片</button>
                  <button class="input" @click="clearAvatar('me')">移除</button>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="action-bar">
          <button class="btn btn-danger" @click="reset()">恢复默认</button>
          <button class="btn" @click="setDefault()">把当前设定设为默认</button>
          <button class="btn btn-primary" @click="apply()">应用更改</button>
        </div>
      </div>`;
    container.append(wrap);
    // settings.js activate() 统一 initTree（本面板注入后由其初始化 x-data）
  },
});
