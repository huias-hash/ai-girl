/* ============================================================
   设置信息架构（2026-12-12 批B，用户定案）
   三组收口：她 / 连接 / 应用。原 22 个平级面板收成 11 个导航项：
   - 她：人格（角色卡 / 性格预设 / 提示词）、声音（朗读与语音消息 / 语音识别 /
     本地引擎）、记忆、世界书、生活（日记 / 说说 / 游戏 / 主动行为 / 小卖部）
   - 连接：模型、搜索与联网（搜索源 / SearXNG 本机托管）
   - 应用：外观、数据与诊断（数据与备份 / 用量统计 / 模型请求记录 / 系统信息）、
     高级配置、关于
   同一功能只留一个入口：services 面板不再进导航，它的「本地引擎」段落进
   「声音」、SearXNG 段落进「搜索与联网」（同一个面板按 section 挂两次，
   面板实现一行没抄）。旧 id（preset / tts / asr / services / token / lastprompt /
   data / system / search / …）由 PanelRegistry 自动别名到对应 hub 的 tab，
   旧深链 ?panel=tts 与旧按钮 __activatePanel('token') 都不失效。
   本文件是全套导航的唯一声明处：加面板仍然只写 panels/xxx.js，改导航只改这里。
   ============================================================ */

(function applySettingsIA() {
  // ---- 已经过时的平级面板：收进 hub 做 tab（面板文件不动，只是不进导航）----
  PanelRegistry.hide([
    'persona', 'preset', 'prompt',          // → 人格
    'tts', 'asr', 'services',               // → 声音（services 也挂「搜索与联网」）
    'diary', 'moments', 'game', 'proactive', 'shop',  // → 生活
    'search',                               // → 搜索与联网
    'data', 'token', 'lastprompt', 'system', // → 数据与诊断
  ]);

  // ---- 单页导航项：只改分组与排序（标题保持面板自己的叫法）----
  PanelRegistry.patch('memory', { group: '她', order: 40 });
  PanelRegistry.patch('worldbook', { group: '她', order: 50 });
  PanelRegistry.patch('model', { group: '连接', order: 10 });
  PanelRegistry.patch('appearance', { group: '应用', order: 10 });
  PanelRegistry.patch('advanced', { group: '应用', order: 30 });
  PanelRegistry.patch('about', { group: '应用', order: 40 });
  // 手机端专属的「连接与服务」（配对地址 / 在线语音 / 语音识别），桌面不加载
  PanelRegistry.patch('connect', {
    group: '连接', order: 30,
    keywords: ['连接', '配对', '地址', '局域网', '在线语音', '语音识别', '搜索源'],
  });

  PanelRegistry.setGroupOrder(['她', '连接', '应用']);

  // ---- 她 ----
  PanelRegistry.registerHub({
    id: 'her_persona',
    group: '她',
    order: 10,
    title: '人格',
    desc: '她是谁：角色卡、说话的性格、以及真正拼进请求的提示词正文。改完下一轮就生效。',
    icon: ICONS.persona,
    keywords: ['人格', '角色', '人设', '性格', '提示词', '语气'],
    tabs: [
      { id: 'card', title: '角色卡', desc: '名字、来历、脾气、示例对话——她本人是谁。', panelId: 'persona' },
      { id: 'preset', title: '性格预设', desc: '表达偏好与她会参考哪些信息。', panelId: 'preset' },
      { id: 'prompt', title: '提示词', desc: '可编辑正文 + 锁定协议的最终系统提示词。', panelId: 'prompt' },
    ],
  });

  PanelRegistry.registerHub({
    id: 'her_voice',
    group: '她',
    order: 20,
    title: '声音',
    desc: '她怎么出声、怎么听你说话、本机引擎怎么起停。',
    icon: ICONS.model,
    keywords: ['声音', '语音', '朗读', '语音消息', '识别', '引擎', 'TTS', 'ASR'],
    tabs: [
      { id: 'tts', title: '朗读与语音消息', desc: '总闸、音色、语速、试音。', panelId: 'tts' },
      { id: 'asr', title: '语音识别', desc: '你说话转文字：引擎、Key、候选链。', panelId: 'asr' },
      { id: 'engine', title: '本地引擎', desc: '本机 IndexTTS 壳、在线语音供应商链、启动方式。', panelId: 'services', section: 'tts' },
    ],
  });

  PanelRegistry.registerHub({
    id: 'her_life',
    group: '她',
    order: 30,
    title: '生活',
    desc: '她自己过日子那摊：日记、说说、游戏、主动找你、以及她的小卖部。',
    icon: ICONS.game,
    keywords: ['生活', '日常', '日记', '说说', '游戏', '主动', '小卖部'],
    tabs: [
      { id: 'diary', title: '日记', desc: '她每天写的日记与亲密度。', panelId: 'diary' },
      { id: 'moments', title: '说说', desc: '她随手发的动态。', panelId: 'moments' },
      { id: 'game', title: '游戏', desc: '牌桌决策、解析修复与重试。', panelId: 'game' },
      { id: 'proactive', title: '主动行为', desc: '她主动发消息的周期与免打扰。', panelId: 'proactive' },
      { id: 'shop', title: '小卖部', desc: '金币、余额与她能买的礼物。', panelId: 'shop' },
    ],
  });

  // ---- 连接 ----
  PanelRegistry.registerHub({
    id: 'conn_search',
    group: '连接',
    order: 20,
    title: '搜索与联网',
    desc: '她上网查东西走哪条链：搜索源顺序与各自的 Key，以及本机 SearXNG 托管。',
    icon: ICONS.search,
    keywords: ['搜索', '联网', '搜索源', 'SearXNG', 'Key', 'DDGS', 'Bing'],
    tabs: [
      { id: 'sources', title: '搜索源', desc: '启用哪些源、按什么顺序试、各自的 Key。', panelId: 'search' },
      { id: 'searxng', title: 'SearXNG 本机托管', desc: '本机实例的目录、端口、启动方式与日志。', panelId: 'services', section: 'searxng' },
    ],
  });
  // 「搜索源」页里的「端口 / 启动方式 → 完整设置」按钮跳这里（不是旧的「本地服务」平级面板）
  PanelRegistry.alias('services.searxng', 'conn_search', 'searxng');

  // ---- 应用 ----
  PanelRegistry.registerHub({
    id: 'app_diag',
    group: '应用',
    order: 20,
    title: '数据与诊断',
    desc: '数据与备份、用量统计、发给模型的原始请求、以及系统信息。',
    icon: ICONS.data,
    keywords: ['数据', '备份', '导出', '用量', 'token', '请求', '诊断', '系统'],
    tabs: [
      { id: 'data', title: '数据与备份', desc: '导出、导入、换机迁移、日志与缓存。', panelId: 'data' },
      { id: 'usage', title: '用量统计', desc: '本月 token 用量与花费。', panelId: 'token' },
      { id: 'requests', title: '模型请求记录', desc: '上一轮真正发出去的请求长什么样。', panelId: 'lastprompt' },
      { id: 'system', title: '系统信息', desc: '开机自启、启动方式、窗口行为。', panelId: 'system' },
    ],
  });
})();
