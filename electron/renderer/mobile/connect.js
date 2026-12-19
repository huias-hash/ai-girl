/* ============================================================
   mobile/connect.js —— 手机端「连接与服务」设置页（契约 §5/§5b/§5c/§6）
   仅被 mobile/index.html 引用；桌面端不加载本文件，零桌面影响。
   三块：联网查资料 / 她说话（文字转语音）/ 听你说话（语音转文字）。
   术语人话：TTS→她说话（文字转语音）；ASR→听你说话（语音转文字）；搜索→联网查资料。
   ============================================================ */
(function () {
  'use strict';

  // ---------- 静态常量 ----------
  const DEFAULT_ORDER = ['deepseek', 'searxng', 'bing_html', 'baidu_html'];

  const SOURCE_META = {
    deepseek: { label: 'DeepSeek 官方检索', desc: '纯 HTTPS POST，结果带相关度排序' },
    searxng: { label: 'SearXNG 自托管', desc: '局域网内的私密实例（电脑 8888）' },
    bing_html: { label: 'Bing 网页版', desc: '直连 cn.bing.com，无需密钥' },
    baidu_html: { label: '百度网页版', desc: '直连 baidu.com，无需密钥' },
  };

  const TTS_MODES = [
    { value: 'auto', label: '自动（在线优先）' },
    { value: 'local', label: '本机优先' },
    { value: 'online', label: '仅在线' },
    { value: 'system', label: '仅系统' },
  ];

  // §5d 在线 TTS 三家供应商链：deepseek → siliconflow → volcengine
  const TTS_VENDORS = ['deepseek', 'siliconflow', 'volcengine'];
  const VENDOR_LABEL = { deepseek: 'DeepSeek', siliconflow: '硅基流动', volcengine: '火山引擎' };
  const VENDOR_SHORT = { deepseek: 'DeepSeek', siliconflow: '硅基流动', volcengine: '火山' };

  // 硅基流动预置音色（契约 §5d：仅 alex/anna/diana 实测出音频，其余标「未验证」）
  const SILICONFLOW_VOICES = [
    { name: 'alex', tested: true },
    { name: 'anna', tested: true },
    { name: 'bella', tested: false },
    { name: 'benjamin', tested: false },
    { name: 'charles', tested: false },
    { name: 'claire', tested: false },
    { name: 'david', tested: false },
    { name: 'diana', tested: true },
  ];

  const ASR_ENGINES = [
    { value: 'siliconflow', label: '硅基流动' },
    { value: 'deepseek', label: 'DeepSeek' },
  ];

  // §5c 默认候选链（后端 voice.asr.model_chain 覆盖；空时用本表）
  const DEFAULT_ASR_CHAIN = [
    { model: 'FunAudioLLM/SenseVoiceSmall', billed: false, price: '' },
    { model: 'TeleAI/TeleSpeechASR', billed: false, price: '' },
    { model: 'XingChenAGI/XingChenASR-V3.2', billed: false, price: '' },
    { model: 'Qwen/Qwen3-ASR-1.7B', billed: true, price: '¥0.00022/秒' },
  ];

  const KEY_SOURCE_LABEL = { manual: '手填', env: '环境变量', none: '未配置' };

  // ---------- 小工具 ----------
  function keySourceLabel(from) {
    if (!from || from === 'none') return KEY_SOURCE_LABEL.none;
    if (from === 'manual' || from === 'env') return KEY_SOURCE_LABEL[from];
    if (from.startsWith('models.')) return from; // models.embedding
    return from;
  }

  function fmtSeconds(sec) {
    const n = Math.max(0, Math.round(Number(sec) || 0));
    if (n < 60) return `${n} 秒`;
    const m = Math.floor(n / 60), s = n % 60;
    return `${m} 分 ${String(s).padStart(2, '0')} 秒`;
  }

  function fmtMonthUsage(month) {
    if (!month || !(Number(month.count) > 0)) return '本月还没有记录';
    const cost = month.est_cost != null ? ` · 估算 ¥${Number(month.est_cost).toFixed(2)}` : '';
    return `本月 ${month.count} 次 · ${fmtSeconds(month.seconds)}${cost}`;
  }

  function pick(obj, path) {
    return path.split('.').reduce((o, k) => (o == null ? o : o[k]), obj);
  }

  function deepMerge(target, patch) {
    if (patch == null) return target;
    for (const [k, v] of Object.entries(patch)) {
      if (v && typeof v === 'object' && !Array.isArray(v) && target[k] && typeof target[k] === 'object') {
        deepMerge(target[k], v);
      } else {
        target[k] = Array.isArray(v) ? v.slice() : v;
      }
    }
    return target;
  }

  // ---------- 快照读取（缺字段全部走默认，不抛错） ----------
  function readState(settings) {
    const s = settings || {};
    const connect = s.connect || {};
    const search = s.search || {};
    const tts = s.tts || {};
    const voice = s.voice || {};
    const providers = search.providers || {};
    const online = tts.online || {};
    const local = tts.local || {};
    const asr = voice.asr || {};

    let order = Array.isArray(search.provider_order_android) && search.provider_order_android.length
      ? search.provider_order_android.filter((id) => SOURCE_META[id])
      : DEFAULT_ORDER.slice();
    for (const id of Object.keys(SOURCE_META)) if (!order.includes(id)) order.push(id);

    const enabled = {};
    for (const id of Object.keys(SOURCE_META)) enabled[id] = (providers[id] || {}).enabled !== false;

    return {
      host: connect.pc_host || '',
      hostSource: deriveSource(connect),
      search: {
        order,
        enabled,
        deepseek: {
          api_key: (providers.deepseek || {}).api_key || '',
          key_slot: (providers.deepseek || {}).key_slot || 'auto',
          key_from: (providers.deepseek || {}).key_from || 'none',
        },
      },
      tts: {
        enabled: !!tts.enabled,
        mode: tts.mode || 'auto',
        online: readOnline(tts, online),
        local: {
          base_url: local.base_url || 'http://127.0.0.1:9880/v1',
          voice: local.voice || 'voice_03_long',
        },
      },
      voice: {
        enabled: !!voice.enabled,
        engine: voice.engine || 'siliconflow',
        asr: {
          base_url: asr.base_url || '',
          api_key: asr.api_key || '',
          model_chain: Array.isArray(asr.model_chain) && asr.model_chain.length ? asr.model_chain : DEFAULT_ASR_CHAIN,
          usage: asr.usage || voice.usage || { last: null, month: null },
        },
      },
      chain: {
        search: pick(s, 'search.last_hit') || null,
        tts: pick(s, 'tts.effective') || null,
        voice: voice.engine || null,
      },
    };
  }

  function deriveSource(connect) {
    if (connect.pc_host) return '手填';
    if (connect.last_ok_host) return '上次成功';
    return '10.0.2.2';
  }

  // §5d 在线三家供应商快照读取：旧单端点键（base_url/api_key/model/voice）回填到 siliconflow，不让老配置失效
  function readOnline(tts, online) {
    const op = online.providers || {};
    const ds = op.deepseek || {};
    const sf = op.siliconflow || {};
    const vc = op.volcengine || {};
    return {
      chain: Array.isArray(online.chain) && online.chain.length
        ? online.chain.filter((v) => TTS_VENDORS.includes(v))
        : TTS_VENDORS.slice(),
      active: TTS_VENDORS.includes(online.active) ? online.active : 'siliconflow',
      providers: {
        deepseek: {
          enabled: ds.enabled !== false,
          api_key: ds.api_key || '',
          key_slot: ds.key_slot || 'auto',
          voice_id: ['stella', 'tide'].includes(ds.voice_id) ? ds.voice_id : 'stella',
          format: ['wav', 'pcm'].includes(ds.format) ? ds.format : 'wav',
          filter_markdown: ds.filter_markdown !== false,
        },
        siliconflow: {
          enabled: sf.enabled !== false,
          api_key: sf.api_key || online.api_key || '',
          key_slot: sf.key_slot || 'auto',
          model: sf.model || online.model || 'FunAudioLLM/CosyVoice2-0.5B',
          voice: sf.voice || online.voice || 'FunAudioLLM/CosyVoice2-0.5B:anna',
          response_format: sf.response_format || 'mp3',
          speed: sf.speed != null ? Number(sf.speed) : 1.0,
          gain: sf.gain != null ? Number(sf.gain) : 0,
          sample_rate: sf.sample_rate || 44100,
        },
        volcengine: {
          enabled: vc.enabled === true,
          auth: vc.auth === 'legacy' ? 'legacy' : 'api_key',
          api_key: vc.api_key || '',
          appid: vc.appid || '',
          access_token: vc.access_token || '',
          cluster: vc.cluster || '',
          voice_type: vc.voice_type || '',
          model_id: vc.model_id || 'doubao-seed-tts-3.0',
          encoding: vc.encoding || 'mp3',
        },
      },
    };
  }

  // 火山引擎缺字段清单（按所选鉴权模板）
  function volcMissing(vc) {
    if (vc.auth === 'api_key') return vc.api_key ? [] : ['api_key'];
    return ['appid', 'access_token', 'cluster', 'voice_type'].filter((k) => !vc[k]);
  }

  // 链状态行展示文案
  function chainTextSearch(chain, state) {
    if (chain && chain.search && chain.search.hit) {
      const hit = chain.search.hit;
      const seq = chain.search.active || state.search.order[0] || '';
      return `${seq} → 命中第 ${chain.search.hit_index} 源(${hit})`;
    }
    const first = state.search.order.find((id) => state.search.enabled[id]);
    return first ? SOURCE_META[first].label : '未配置';
  }

  function chainTextTts(chain) {
    if (chain && chain.tts) {
      const tier = chain.tts.tier;
      if (tier === 'online') return `在线(${VENDOR_SHORT[chain.tts.vendor] || '在线'})`;
      if (tier === 'local') return '本机';
      if (tier === 'system') return '系统';
    }
    return '未配置';
  }

  function chainTextVoice(chain) {
    if (!chain || !chain.voice) return '未配置';
    return chain.voice === 'siliconflow' ? '硅基流动' : chain.voice === 'deepseek' ? 'DeepSeek' : chain.voice;
  }

  // ---------- 面板注册 ----------
  // 探针 / 调试种子：渲染时合并到快照之上（真实使用为空，不影响后端配置）
  let pendingPatch = {};

  const connectPanelDef = {
    id: 'connect',
    group: '系统',
    title: '连接与服务',
    desc: '联网查资料、她说话、听你说话三条链的连接与测试',
    keywords: ['tts', 'asr', 'searxng', 'voice', 'speech', '搜索', '语音'],
    render(container, ctx) {
      const state = readState(ctx.settings);
      deepMerge(state, pendingPatch);
      const root = el('div', 'connect-page');
      container.append(root);

      // 服务状态徽标（local_service_result 回写）
      const badges = {};
      const markBadge = (service, ok, message) => {
        const b = badges[service];
        if (!b) return;
        b.className = 'badge ' + (ok ? 'success' : 'danger');
        b.textContent = ok ? '正常' : '异常';
        b.title = message || '';
      };

      // ========== ① 链状态条 ==========
      const chainCard = el('section', 'card connect-chain');
      const chainRowEls = {};
      const chainDefs = [
        ['search', '联网查资料：', () => chainTextSearch(state.chain, state)],
        ['tts', '她说话：', () => chainTextTts(state.chain)],
        ['voice', '听你说话：', () => chainTextVoice(state.chain)],
      ];
      for (const [key, label, fn] of chainDefs) {
        const val = el('span', 'chain-val', { text: fn() });
        chainRowEls[key] = val;
        chainCard.append(el('div', 'chain-row', null, el('span', 'chain-label', { text: label }), val));
      }
      const chainTest = el('button', 'btn btn-sm chain-test', { type: 'button', text: '测试' });
      chainTest.addEventListener('click', () => {
        ctx.api.sendWS('local_service', { action: 'test', service: 'chain' });
      });
      chainCard.append(chainTest);

      // ========== ② 电脑地址 ==========
      const hostInput = el('input', 'input', {
        type: 'text', id: 'connect-host', placeholder: '如 192.168.1.5 或 http://192.168.1.5', value: state.host,
      });
      const hostTest = el('button', 'btn btn-sm', { type: 'button', id: 'connect-host-test', text: '测试' });
      const hostSource = el('div', 'field-hint', { text: `当前生效：${state.hostSource}` });
      const hostResult = el('div', 'field-hint', { id: 'connect-result', text: '尚未测试' });
      const hostErr = el('div', 'field-hint err', { id: 'connect-host-err' });

      hostInput.addEventListener('input', () => { state.host = hostInput.value.trim(); hostErr.textContent = ''; });
      hostTest.addEventListener('click', () => {
        ctx.api.sendWS('connect_test', { host: state.host });
        hostResult.textContent = '测试中…';
      });

      const hostCard = el('section', 'card', null,
        el('div', 'card-title', { text: '电脑地址（局域网本机服务）' }),
        el('div', 'field', null,
          el('div', 'field-label', null, el('div', 'field-title', { text: 'PC 地址' })),
          el('div', 'field-control auto-width', null, hostInput, hostTest),
          hostSource, hostResult, hostErr,
        ),
      );

      // ========== ③ 联网查资料 ==========
      const srcList = el('div', 'src-list', { id: 'connect-src-list' });

      function renderSrcList() {
        srcList.innerHTML = '';
        state.search.order.forEach((id, idx) => {
          const meta = SOURCE_META[id];
          const row = el('div', 'src-row', { 'data-id': id });

          const up = el('button', 'src-move src-up', { type: 'button', 'aria-label': '上移', text: '▲' });
          const down = el('button', 'src-move src-down', { type: 'button', 'aria-label': '下移', text: '▼' });
          up.disabled = idx === 0;
          down.disabled = idx === state.search.order.length - 1;
          up.addEventListener('click', () => moveSource(idx, -1));
          down.addEventListener('click', () => moveSource(idx, 1));

          const sw = makeSwitch(state.search.enabled[id], (v) => { state.search.enabled[id] = v; });

          const main = el('div', 'src-main', null,
            el('div', 'src-name', null, meta.label, el('span', 'badge badge-on', { 'data-badge': id, text: '待测试' })),
            el('div', 'src-desc', { text: meta.desc }),
          );
          if (id === 'deepseek') {
            const ds = state.search.deepseek;
            const fromLabel = keySourceLabel(ds.key_from);
            const extra = el('div', 'src-extra', null,
              el('span', '', { text: `密钥来源：${fromLabel}` }),
              ds.key_from === 'none'
                ? el('div', 'src-extra-note', { text: '未配置密钥：当前聊天/记忆槽不是 DeepSeek 官方密钥，可在此填写' })
                : null,
              el('span', 'src-cost', { text: '5 元/1000 次成功请求；空结果不计费' }),
            );
            main.append(extra);
          }

          const test = el('button', 'btn btn-sm src-test', { type: 'button', text: '测试' });
          test.addEventListener('click', () => {
            ctx.api.sendWS('local_service', { action: 'test', service: id });
          });
          badges[id] = row.querySelector('[data-badge]');

          row.append(up, down, sw.node, main, test);
          srcList.append(row);
        });
      }

      function moveSource(idx, delta) {
        const next = idx + delta;
        if (next < 0 || next >= state.search.order.length) return;
        const [item] = state.search.order.splice(idx, 1);
        state.search.order.splice(next, 0, item);
        renderSrcList();
      }

      renderSrcList();

      const searchCard = el('section', 'card', null,
        el('div', 'card-title', { text: '联网查资料（搜索源顺序）' }),
        el('div', 'field-desc', { text: '免费网页源直连即可用；DeepSeek 需官方密钥。顺序即探测顺序，未勾选的源跳过。' }),
        srcList,
        el('div', 'field-hint err', { id: 'connect-src-err' }),
      );

      // ========== ④ 她说话（文字转语音） ==========
      const ttsSwitch = makeSwitch(state.tts.enabled, (v) => { state.tts.enabled = v; });
      const ttsMode = makeSegmented(TTS_MODES, state.tts.mode, (v) => { state.tts.mode = v; }, { label: '她说话方式' });

      // ========== 在线小节（§5d：三家供应商链，下拉切换） ==========
      const onlineState = state.tts.online;

      const onlineSub = el('details', 'connect-sub', null,
        el('summary', null,
          el('span', '', { text: '在线语音（网络模型）' }),
          el('span', 'sub-price', { id: 'tts-online-price' }),
        ),
      );
      const priceEl = onlineSub.querySelector('#tts-online-price');

      const vendorSelect = el('select', 'select', { id: 'tts-online-vendor', 'aria-label': '在线供应商' });
      for (const v of TTS_VENDORS) {
        vendorSelect.append(el('option', '', { value: v, text: VENDOR_LABEL[v] }));
      }
      vendorSelect.value = onlineState.active;
      const vendorBody = el('div', 'vendor-body', { id: 'tts-online-body' });

      function configuredVendor(v) {
        const p = onlineState.providers[v];
        if (v === 'volcengine') return volcMissing(p).length === 0;
        return !!p.api_key;
      }

      function renderVendorBody() {
        const v = onlineState.active;
        const p = onlineState.providers[v];
        vendorBody.innerHTML = '';

        // 未配置的家在下拉里灰显，但仍可选中展开看要求
        [...vendorSelect.options].forEach((opt) => {
          opt.classList.toggle('vendor-option-empty', !configuredVendor(opt.value));
        });

        if (v === 'deepseek') {
          priceEl.textContent = '1.5 元/万字符（限时 5 折）≈ 30 字 5 厘';
          const voiceSel = el('select', 'select', { id: 'tts-ds-voice' },
            el('option', '', { value: 'stella', text: 'stella' }),
            el('option', '', { value: 'tide', text: 'tide' }));
          voiceSel.value = p.voice_id;
          voiceSel.addEventListener('change', () => { p.voice_id = voiceSel.value; });

          const fmtSel = el('select', 'select', { id: 'tts-ds-format' },
            el('option', '', { value: 'wav', text: 'wav' }),
            el('option', '', { value: 'pcm', text: 'pcm' }));
          fmtSel.value = p.format;
          fmtSel.addEventListener('change', () => { p.format = fmtSel.value; });

          const mdSwitch = makeSwitch(p.filter_markdown, (nv) => { p.filter_markdown = nv; });

          vendorBody.append(
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'voice_id' })), voiceSel),
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'format' })), fmtSel),
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '过滤 Markdown' })), el('div', 'field-control', null, mdSwitch.node)),
            el('div', 'field-desc honest-note', { text: '当前 chat/memory 密钥对 api.deepseek.com 无效，这一级会自动落到硅基流动' }),
          );
        } else if (v === 'siliconflow') {
          priceEl.textContent = '¥0.05/千字节';
          const modelSel = el('select', 'select', { id: 'tts-sf-model' });
          modelSel.append(el('option', '', { value: 'FunAudioLLM/CosyVoice2-0.5B', text: 'CosyVoice2-0.5B' }));
          const fishOpt = el('option', '', { value: 'fishaudio/fish-speech-1.5', text: 'fish-speech-1.5（403 私有，不可用）' });
          fishOpt.disabled = true;
          modelSel.append(fishOpt);
          modelSel.value = p.model;
          modelSel.addEventListener('change', () => { p.model = modelSel.value; });

          const voiceSel = el('select', 'select', { id: 'tts-sf-voice' });
          for (const vs of SILICONFLOW_VOICES) {
            const val = `FunAudioLLM/CosyVoice2-0.5B:${vs.name}`;
            voiceSel.append(el('option', '', { value: val, text: `${vs.name}（${vs.tested ? '已实测' : '未验证'}）` }));
          }
          voiceSel.value = p.voice;
          voiceSel.addEventListener('change', () => { p.voice = voiceSel.value; });

          const speedIn = el('input', 'input', { type: 'number', id: 'tts-sf-speed', min: '0.5', max: '2', step: '0.1', value: p.speed });
          const gainIn = el('input', 'input', { type: 'number', id: 'tts-sf-gain', min: '0', max: '20', step: '1', value: p.gain });
          const rateIn = el('input', 'input', { type: 'number', id: 'tts-sf-rate', min: '8000', max: '48000', step: '1000', value: p.sample_rate });
          speedIn.addEventListener('input', () => { p.speed = Number(speedIn.value); });
          gainIn.addEventListener('input', () => { p.gain = Number(gainIn.value); });
          rateIn.addEventListener('input', () => { p.sample_rate = Number(rateIn.value); });

          vendorBody.append(
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '模型' })), modelSel),
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '音色' })), voiceSel),
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'speed' })), speedIn),
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'gain' })), gainIn),
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'sample_rate' })), rateIn),
          );
        } else {
          // volcengine：单头 api_key / 旧版模板二选一，缺哪个字段红字说哪个
          priceEl.textContent = '按火山账单';
          const authSeg = makeSegmented(
            [{ value: 'api_key', label: '单头 api_key' }, { value: 'legacy', label: '旧版模板' }],
            p.auth, (nv) => { p.auth = nv; renderVendorBody(); }, { label: '鉴权方式' });

          const missLine = el('div', 'field-hint err', { id: 'tts-volc-missing' });
          const MISS_LABEL = { appid: 'appid', access_token: 'access_token', cluster: 'cluster', voice_type: 'voice_type', api_key: 'api_key' };
          const refreshMiss = () => {
            const m = volcMissing(p);
            missLine.textContent = m.length ? `缺少：${m.map((k) => MISS_LABEL[k]).join('、')}` : '';
          };
          refreshMiss();

          const bodyRows = [];
          if (p.auth === 'api_key') {
            const keyIn = el('input', 'input', { type: 'password', id: 'tts-volc-key', placeholder: 'X-Api-Key', value: p.api_key });
            keyIn.addEventListener('input', () => { p.api_key = keyIn.value; refreshMiss(); });
            bodyRows.push(el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'api_key' })), keyIn));
          } else {
            const appidIn = el('input', 'input', { type: 'text', id: 'tts-volc-appid', placeholder: 'appid', value: p.appid });
            const tokIn = el('input', 'input', { type: 'password', id: 'tts-volc-token', placeholder: 'access_token', value: p.access_token });
            const clusterIn = el('input', 'input', { type: 'text', id: 'tts-volc-cluster', placeholder: 'cluster', value: p.cluster });
            const vtIn = el('input', 'input', { type: 'text', id: 'tts-volc-voice-type', placeholder: 'voice_type', value: p.voice_type });
            appidIn.addEventListener('input', () => { p.appid = appidIn.value; refreshMiss(); });
            tokIn.addEventListener('input', () => { p.access_token = tokIn.value; refreshMiss(); });
            clusterIn.addEventListener('input', () => { p.cluster = clusterIn.value; refreshMiss(); });
            vtIn.addEventListener('input', () => { p.voice_type = vtIn.value; refreshMiss(); });
            bodyRows.push(
              el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'appid' })), appidIn),
              el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'access_token' })), tokIn),
              el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'cluster' })), clusterIn),
              el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'voice_type' })), vtIn),
            );
          }
          const modelSel = el('select', 'select', { id: 'tts-volc-model' },
            el('option', '', { value: 'doubao-seed-tts-3.0', text: 'doubao-seed-tts-3.0' }));
          modelSel.value = p.model_id;
          modelSel.addEventListener('change', () => { p.model_id = modelSel.value; });

          vendorBody.append(
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '鉴权方式' })), authSeg.node),
            ...bodyRows,
            el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: 'model_id' })), modelSel),
            missLine,
            el('div', 'field-desc honest-note', { text: '3.0 音色只走 v3，老音色只走 v1，别混用' }),
          );
        }

        // 每家一个「自检」：发 local_service{service:'tts',action:'probe',payload:{vendor}}；本轮不实调，回什么显什么
        const badge = el('span', 'badge', { text: '待自检' });
        badges['tts_' + v] = badge;
        const probeBtn = el('button', 'btn btn-sm', { type: 'button', text: '自检' });
        probeBtn.addEventListener('click', () => {
          badge.textContent = '自检中…';
          ctx.api.sendWS('local_service', { service: 'tts', action: 'probe', payload: { vendor: v } });
        });
        vendorBody.append(el('div', 'vendor-probe', null, badge, probeBtn));
      }

      vendorSelect.addEventListener('change', () => {
        onlineState.active = vendorSelect.value;
        renderVendorBody();
      });
      renderVendorBody();

      onlineSub.append(
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '供应商' })), vendorSelect),
        vendorBody,
      );

      // 本机小节（折叠）
      const localBase = el('input', 'input', { type: 'text', id: 'tts-local-base', value: state.tts.local.base_url });
      const localVoice = el('input', 'input', { type: 'text', id: 'tts-local-voice', value: state.tts.local.voice });
      localBase.addEventListener('input', () => { state.tts.local.base_url = localBase.value.trim(); });
      localVoice.addEventListener('input', () => { state.tts.local.voice = localVoice.value.trim(); });
      const localSub = el('details', 'connect-sub', null,
        el('summary', null,
          el('span', '', { text: '本机语音（电脑 9880）' }),
          el('div', 'sub-actions', null,
            (badges.tts_local = el('span', 'badge', { text: '待测试' })),
            (() => {
              const b = el('button', 'btn btn-sm', { type: 'button', text: '测试' });
              b.addEventListener('click', () => { ctx.api.sendWS('local_service', { action: 'test', service: 'tts_local' }); });
              return b;
            })(),
          ),
        ),
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '接口地址' })), localBase),
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '音色' })), localVoice),
      );

      const ttsCard = el('section', 'card', null,
        el('div', 'card-title', { text: '她说话（文字转语音）' }),
        el('div', 'field', null,
          el('div', 'field-label', null, el('div', 'field-title', { text: '朗读总闸' }), el('div', 'field-desc', { text: '关闭后她不再把文字念出来' })),
          el('div', 'field-control', null, ttsSwitch.node),
        ),
        el('div', 'field', null,
          el('div', 'field-label', null, el('div', 'field-title', { text: '说话方式' }), el('div', 'field-desc', { text: '在线优先：在线 → 本机 → 系统朗读' })),
          el('div', 'field-control', null, ttsMode.node),
        ),
        onlineSub, localSub,
      );

      // ========== ⑤ 听你说话（语音转文字） ==========
      const voiceSwitch = makeSwitch(state.voice.enabled, (v) => { state.voice.enabled = v; });
      const asrEngine = el('select', 'select', { id: 'asr-engine' });
      for (const e of ASR_ENGINES) asrEngine.append(el('option', '', { value: e.value, text: e.label }));
      asrEngine.value = state.voice.engine;
      asrEngine.addEventListener('change', () => { state.voice.engine = asrEngine.value; });
      const asrBase = el('input', 'input', { type: 'text', id: 'asr-base', value: state.voice.asr.base_url });
      const asrKey = el('input', 'input', { type: 'password', id: 'asr-key', value: state.voice.asr.api_key });
      asrBase.addEventListener('input', () => { state.voice.asr.base_url = asrBase.value.trim(); });
      asrKey.addEventListener('input', () => { state.voice.asr.api_key = asrKey.value; });

      // 模型候选链（§5c：免费优先，失败自动换下一个）
      const chainList = el('div', 'asr-chain');
      for (const c of state.voice.asr.model_chain) {
        const tag = c.billed
          ? el('span', 'model-tag paid', { text: `付费 ${c.price || ''}` })
          : el('span', 'model-tag free', { text: '免费' });
        chainList.append(el('div', 'asr-chain-row', null,
          el('span', 'asr-model', { text: c.model }), tag,
        ));
      }
      const chainNote = el('div', 'field-desc', { text: '免费优先，失败自动换下一个（各级失败原因可在日志看）' });

      // 用量：本次 / 本月
      const usage = state.voice.asr.usage;
      const lastLine = el('div', 'asr-usage-line', { id: 'asr-usage-last' });
      const monthLine = el('div', 'asr-usage-line', { id: 'asr-usage-month', text: fmtMonthUsage(usage.month) });
      function renderUsage() {
        if (usage.last && Number(usage.last.seconds) > 0) {
          const m = usage.last.model ? ` · ${usage.last.model}` : '';
          lastLine.textContent = `本次 ${Number(usage.last.seconds).toFixed(1)} 秒${m}`;
        } else {
          lastLine.textContent = '本次暂无记录';
        }
        monthLine.textContent = fmtMonthUsage(usage.month);
      }
      renderUsage();

      const voiceCard = el('section', 'card', null,
        el('div', 'card-title', { text: '听你说话（语音转文字）' }),
        el('div', 'field', null,
          el('div', 'field-label', null, el('div', 'field-title', { text: '语音输入总闸' }), el('div', 'field-desc', { text: '与她说话开关互相独立，关闭后不接收你的语音消息' })),
          el('div', 'field-control', null, voiceSwitch.node),
        ),
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '候选模型' })), chainList, chainNote),
        el('div', 'asr-usage', null, lastLine, monthLine),
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '引擎' })), asrEngine),
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '接口地址' })), asrBase),
        el('div', 'field', null, el('div', 'field-label', null, el('div', 'field-title', { text: '密钥' })), asrKey),
      );

      root.append(chainCard, hostCard, searchCard, ttsCard, voiceCard);

      // ========== 工具栏：保存 / 还原 ==========
      const actions = document.getElementById('settings-actions');
      if (actions) {
        actions.innerHTML = '';
        const btnReset = el('button', 'btn', { type: 'button', text: '还原' });
        const btnSave = el('button', 'btn btn-primary', { type: 'button', text: '保存' });
        btnReset.addEventListener('click', () => ctx.refresh());
        btnSave.addEventListener('click', save);
        actions.append(btnReset, btnSave);
      }

      // ========== 校验（字段级红色小字） ==========
      function validate() {
        const errors = {};
        const hostRe = /^(https?:\/\/)?[a-zA-Z0-9.-]+(:\d+)?(\/[^\s]*)?$/;
        if (state.host && !hostRe.test(state.host)) errors.host = '地址格式不正确（域名/IP 或 http(s):// 开头）';
        if (!Object.values(state.search.enabled).some(Boolean)) {
          errors.source = '至少勾选一个联网查资料来源';
        }
        const vc = state.tts.online.providers.volcengine;
        if (vc.enabled) {
          const missing = volcMissing(vc);
          if (missing.length) errors.volc = `火山引擎缺少：${missing.join('、')}`;
        }
        hostErr.textContent = errors.host || '';
        const volcMiss = document.getElementById('tts-volc-missing');
        if (volcMiss) volcMiss.textContent = errors.volc || '';
        const srcErr = document.getElementById('connect-src-err');
        if (srcErr) srcErr.textContent = errors.source || '';
        return Object.keys(errors).length === 0;
      }

      function save() {
        if (!validate()) { ctx.toast('请先修正标红的字段', 'warning'); return; }
        const providers = {};
        for (const id of state.search.order) providers[id] = { enabled: state.search.enabled[id] };
        providers.deepseek = Object.assign(providers.deepseek || {}, {
          api_key: state.search.deepseek.api_key,
          key_slot: state.search.deepseek.key_slot,
          count: 5, need_content: false, fetch_url: '',
        });
        const online = state.tts.online;
        const sf = online.providers.siliconflow;
        const payload = {
          search: { provider_order_android: state.search.order.filter((id) => state.search.enabled[id]), providers },
          tts: {
            enabled: state.tts.enabled, mode: state.tts.mode,
            online: {
              chain: online.chain,
              active: online.active,
              providers: online.providers,
              // 旧单端点键兼容回填（契约 §5d）：从 siliconflow 取值，不让老配置失效
              base_url: 'https://api.siliconflow.cn/v1',
              api_key: sf.api_key,
              model: sf.model,
              voice: sf.voice,
            },
            local: state.tts.local,
          },
          voice: {
            enabled: state.voice.enabled, engine: state.voice.engine,
            asr: { base_url: state.voice.asr.base_url, api_key: state.voice.asr.api_key },
          },
          connect: { pc_host: state.host },
        };
        ctx.api.saveSettings(payload);
        ctx.toast('已保存', 'success');
      }

      // ========== 下行消息 ==========
      ctx.onMessage((msg) => {
        const p = msg.payload || {};
        if (msg.type === 'connect_result') {
          const parts = [];
          parts.push(`联网查资料：${p.searxng_ok ? '✓' : '✗'}`, `她说话：${p.tts_ok ? '✓' : '✗'}`);
          if (Number(p.elapsed_ms) >= 0) parts.push(`耗时 ${p.elapsed_ms} ms`);
          hostResult.textContent = parts.join(' · ') + (p.detail ? ` · ${p.detail}` : '');
          hostResult.className = 'field-hint ' + (p.ok ? 'ok' : 'err');
          hostSource.textContent = `当前生效：${deriveSource({ pc_host: state.host, last_ok_host: p.host || '' })}`;
        } else if (msg.type === 'local_service_result') {
          if (p.service === 'tts' && p.payload && p.payload.vendor) {
            markBadge('tts_' + p.payload.vendor, p.ok, p.message);
          } else {
            markBadge(p.service, p.ok, p.message);
          }
        } else if (msg.type === 'chain_status') {
          if (p.search) state.chain.search = p.search;
          if (p.tts) state.chain.tts = p.tts;
          if (p.voice) state.chain.voice = p.voice;
          chainRowEls.search.textContent = chainTextSearch(state.chain, state);
          chainRowEls.tts.textContent = chainTextTts(state.chain);
          chainRowEls.voice.textContent = chainTextVoice(state.chain);
        } else if (msg.type === 'voice_done') {
          usage.last = { seconds: p.seconds, model: p.model, tier: p.tier };
          renderUsage();
        } else if (msg.type === 'voice_failed' || msg.type === 'error') {
          const reason = String(p.reason || p.message || '');
          if (/实名|real name|certification/i.test(reason)) {
            ctx.toast('去硅基流动完成实名认证后才能使用这个免费模型', 'warning');
          }
        }
      });

      // ========== 探针 / 调试钩子 ==========
      window.__connectPanel = {
        state,
        root,
        save,
        validate,
        rerender: () => { container.innerHTML = ''; connectPanelDef.render(container, ctx); },
        seed: (patch) => {
          deepMerge(pendingPatch, patch);
          container.innerHTML = ''; connectPanelDef.render(container, ctx);
        },
      };
    },
  };
  PanelRegistry.register(connectPanelDef);
})();
