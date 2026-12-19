# -*- coding: utf-8 -*-
"""桌面「本地服务」面板机器化验收探针（SearXNG + TTS 对称托管区）。

2026-12-12 批B：services 面板按 section 挂在 声音/本地引擎 与 搜索与联网/SearXNG 两页，本脚本改为分页断言。

用途：
  静态托管 electron/renderer/，用本机 Edge（Playwright）真加载 index.html，
  桩 window.electronAPI + 桩 WS 记录上行报文；逐按钮点击并断言：
    - 进入面板自动拉 status（searxng / tts）与 get_asr_status
    - 启动 / 停止 / 测试 / 查看日志 / 选择文件夹 / 打开目录 各触发对应 action
    - 保存先 validate（两套服务），全过才 save_settings；字段级错误显示在对应字段下方
    - 三档启动方式切换后保存值正确；徽标 启动中 / 运行中；ASR 快照与未实名文案
  截图落 tools/output/searxng_local/ui/，报告落同目录 services_panel_report.json。

跑法：python tools/services_panel_probe.py
（本机已装 playwright；Edge 在 C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe）
"""

import functools
import hashlib
import http.server
import json
import os
import socketserver
import sys
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RENDERER = ROOT / "electron" / "renderer"
OUT = ROOT / "tools" / "output" / "searxng_local" / "ui"
REPORT = OUT / "services_panel_report.json"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8813
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
BASELINE_FILE = ROOT / "tools" / "output" / "baseline_hashes.json"

# 五份基线桌面 CSS（硬约束：逐字节 MATCH）
BASELINE_CSS = [
    "electron/renderer/styles/tokens.css",
    "electron/renderer/styles/base.css",
    "electron/renderer/styles/components.css",
    "electron/renderer/styles/chat.css",
    "electron/renderer/styles/settings.css",
]

# 探针环境临时目录指到仓库内已放行的 mobile_ui/tmp（防杀软拦 mkdtemp / EPERM）
_TMP = ROOT / "tools" / "output" / "mobile_ui" / "tmp"
_TMP.mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = str(_TMP)
os.environ["TMP"] = str(_TMP)
OUT.mkdir(parents=True, exist_ok=True)

SETTINGS_SNAPSHOT = {
    "search": {
        "enabled": True,
        "confirm_mode": "once",
        "provider_order": ["deepseek", "searxng", "ddgs", "ddg_html", "bing_html", "baidu_html", "bing_api"],
        "providers": {
            "searxng": {
                "enabled": False, "url": "", "start_mode": "cold", "dir": "",
                "python": "", "port": 8888, "idle_shutdown_s": 600,
            }
        },
    },
    "tts": {
        "mode": "auto",
        "local": {
            "shell_dir": "D:\\code\\IndexTTS2.5",
            "shell_python": "D:\\code\\IndexTTS2.5\\.venv\\Scripts\\python.exe",
            "shell_script": "tts_http_shell.py",
            "base_url": "http://127.0.0.1:9880/v1",
            "start_mode": "cold", "idle_shutdown_s": 300, "auto_start": True,
        },
        "online": {
            "enabled": True,
            "chain": ["deepseek", "siliconflow", "volcengine"],
            "providers": {
                "deepseek": {"enabled": True, "api_key": "", "key_slot": "auto",
                             "voice_id": "stella", "format": "wav", "filter_markdown": True},
                "siliconflow": {"enabled": True, "api_key": "", "key_slot": "auto",
                                "model": "FunAudioLLM/CosyVoice2-0.5B",
                                "voice": "FunAudioLLM/CosyVoice2-0.5B:anna",
                                "response_format": "mp3", "speed": 1.0, "gain": 0, "sample_rate": 44100},
                "volcengine": {"enabled": False, "auth": "api_key", "api_key": "",
                               "appid": "", "access_token": "", "cluster": "", "voice_type": "",
                               "model_id": "doubao-seed-tts-3.0", "encoding": "mp3"},
            },
        },
    },
    "voice": {
        "asr": {
            "model_chain": ["FunAudioLLM/SenseVoiceSmall", "TeleAI/TeleSpeechASR",
                             "XingChenAGI/XingChenASR-V3.2", "Qwen/Qwen3-ASR-1.7B"],
            "paid_models": {"Qwen/Qwen3-ASR-1.7B": 0.00022},
        }
    },
    "models": {"embedding": {"api_key": "sk-test-embedding"}},
}

# 桩 electronAPI：记录上行报文，收集 onMessage 监听；未显式覆盖的方法返回空退避函数
STUB_JS = r"""
window.__ws = [];
window.__picks = [];
window.__listeners = [];
window.__settings = SETTINGS;
const base = {
  sendWS: (type, payload) => window.__ws.push({ type, payload: payload || {} }),
  saveSettings: (s) => window.__ws.push({ type: 'save_settings', payload: s }),
  onMessage: (cb) => window.__listeners.push(cb),
  getSettings: () => Promise.resolve(window.__settings),
  pickDirectory: () => { window.__picks.push(1); return 'D:\\services\\searxng'; },
  onSaveFail: () => {},
  onStatus: () => () => {},
  onPythonCrashed: () => {},
  onWinChrome: () => () => {},
  onShowView: () => () => {},
};
window.electronAPI = new Proxy(base, {
  get(t, k) { if (k in t) return t[k]; return () => () => {}; },
});
window.__emit = (msg) => window.__listeners.forEach(cb => {
  try { cb(msg); } catch (e) { console.error('stub emit', e); }
});
""".replace("SETTINGS", json.dumps(SETTINGS_SNAPSHOT, ensure_ascii=False))

# 页面内辅助：找按钮 / 读 Alpine 数据 / 点分段控件
HELPER_JS = r"""
() => {
  const root = document.getElementById('content-inner');
  window.__root = root;
  window.__findBtn = (aria) =>
    [...root.querySelectorAll('button')].find(b => b.getAttribute('aria-label') === aria) || null;
  window.__clickBtn = (aria) => { const b = window.__findBtn(aria); if (b) { b.click(); return true; } return false; };
  window.__data = () => {
    const r = root.querySelector('[x-data="servicesPanel"]');
    return r && window.Alpine ? window.Alpine.$data(r) : null;
  };
  window.__clickSeg = (groupLabel, value) => {
    const g = [...root.querySelectorAll('.segmented')]
      .find(x => x.getAttribute('aria-label') === groupLabel);
    const b = g && [...g.querySelectorAll('button')].find(x => x.dataset.value === value);
    if (b) { b.click(); return true; }
    return false;
  };
  window.__setVendor = (v) => {
    const sel = document.getElementById('tts-vendor');
    if (!sel) return false;
    sel.value = v;
    sel.dispatchEvent(new Event('change'));
    return true;
  };
  window.__localSvc = () => window.__ws.filter(x => x.type === 'local_service').map(x => x.payload);
  window.__lastSave = () => {
    const s = window.__ws.filter(x => x.type === 'save_settings').pop();
    return s ? s.payload : null;
  };
  // 批B：分页挂载后清上行报文 / 目录选择记录，便于按页统计增量
  window.__reset = () => { window.__ws = []; window.__picks = []; };
  // offsetParent === null = 被 CSS display:none 藏住（section 收编）
  window.__visible = (sel) => { const e = document.querySelector(sel); return !!e && e.offsetParent !== null; };
  window.__hidden = (sel) => { const e = document.querySelector(sel); return !e || e.offsetParent === null; };
  window.__tabTitle = () => document.querySelector('.hub-body > .section-title')?.textContent?.trim() || '';
}
"""


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(RENDERER))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    from playwright.sync_api import sync_playwright

    httpd = serve()
    assertions = []
    screenshots = []
    console_errors = []

    def check(aid, desc, ok, detail=""):
        assertions.append({"id": aid, "desc": desc, "pass": bool(ok), "detail": detail})

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=EDGE, headless=True,
                                         args=["--use-gl=angle", "--enable-unsafe-swiftshader"])
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.set_default_timeout(5000)
            page.on("dialog", lambda d: d.dismiss())
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.add_init_script(STUB_JS)

            page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_timeout(400)
            # 下发设置快照（settings.js 同时监听 onMessage 的 settings 类型）
            page.evaluate("() => window.__emit({ type: 'settings', payload: window.__settings })")
            page.wait_for_timeout(200)

            # ============ A. 声音 / 本地引擎（旧别名 services → her_voice/engine，section=tts） ============
            page.evaluate("() => openSettingsPanel('services')")
            page.wait_for_selector(".svc-tts", state="visible", timeout=10000)
            page.wait_for_timeout(300)
            page.evaluate(HELPER_JS)

            # ---------- A01 挂载：自启清单 + TTS 卡可见；SearXNG 卡被 CSS 收编隐藏 ----------
            mount_eng = page.evaluate(r"""
              () => ({
                auto: window.__visible('.svc-autostart'),
                tts: window.__visible('.svc-tts'),
                sx: window.__visible('.svc-searxng'),
                rows: document.querySelectorAll('.svc-auto-row').length,
                title: window.__tabTitle(),
              })""")
            check("S01-engine-mount", "本地引擎页：自启清单 + TTS 卡可见、SearXNG 卡隐藏；清单 2 行；tab 标题「本地引擎」",
                  mount_eng["auto"] and mount_eng["tts"] and not mount_eng["sx"]
                  and mount_eng["rows"] == 2 and mount_eng["title"] == "本地引擎",
                  json.dumps(mount_eng, ensure_ascii=False))

            # ---------- A02 初始上行：status ×2 + get_asr_status ----------
            page.wait_for_timeout(200)
            init_eng = page.evaluate("() => ({ local: window.__localSvc(), asr: window.__ws.filter(x => x.type === 'get_asr_status').length })")
            init_status_eng = [m for m in init_eng["local"] if m.get("action") == "status"]
            check("S02-engine-init-queries", "进入引擎页自动拉 local_service status（searxng/tts）+ get_asr_status",
                  len(init_status_eng) == 2 and {m.get("service") for m in init_status_eng} == {"searxng", "tts"}
                  and init_eng["asr"] == 1,
                  json.dumps(init_eng, ensure_ascii=False))

            page.screenshot(path=str(OUT / "01-engine-overview.png"))
            screenshots.append("01-engine-overview.png")

            # ---------- A04 TTS 动作按钮报文 ----------
            for action, aria in [("start", "启动 TTS 本机壳"), ("stop", "停止 TTS 本机壳"),
                                 ("test", "测试 TTS"), ("open_log", "查看 TTS 日志")]:
                page.evaluate(f"() => window.__clickBtn('{aria}')")
                page.wait_for_timeout(120)
            tts_actions = page.evaluate(
                "() => window.__localSvc().filter(m => m.service === 'tts').map(m => m.action)")
            check("S04-tts-actions", "TTS：启动/停止/测试/查看日志各触发对应 action",
                  all(a in tts_actions for a in ("start", "stop", "test", "open_log")),
                  json.dumps(tts_actions, ensure_ascii=False))

            # ---------- A06 TTS 目录选择 / 打开目录 ----------
            picks_before_tts = page.evaluate("() => window.__picks.length")
            page.evaluate("() => window.__clickBtn('选择 TTS 目录')")
            page.wait_for_timeout(120)
            tts_pick = page.evaluate(
                "() => ({ picks: window.__picks.length - %d, dir: window.__data().tts.shellDir })" % picks_before_tts)
            page.evaluate("() => window.__clickBtn('打开 TTS 目录')")
            page.wait_for_timeout(120)
            tts_open = page.evaluate(
                "() => window.__localSvc().filter(m => m.service === 'tts' && m.action === 'open_dir').length")
            check("S06-tts-dir", "TTS：选择文件夹走 pickDirectory 且回填目录；打开目录发 open_dir",
                  tts_pick["picks"] == 1 and tts_pick["dir"] == "D:\\services\\searxng" and tts_open == 1,
                  json.dumps({"pick": tts_pick, "open_dir": tts_open}, ensure_ascii=False))

            # TTS 卡截图（本机壳 + 在线小节 + ASR 小节）
            page.evaluate("() => document.querySelector('.svc-asr')?.scrollIntoView({ block: 'center' })")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "02-tts-card.png"))
            screenshots.append("02-tts-card.png")

            # ---------- A07 保存先 validate（引擎页只校验 tts），未回包前不落盘 ----------
            page.evaluate("() => { window.__ws = []; }")
            save_before = page.evaluate("() => window.__ws.filter(x => x.type === 'save_settings').length")
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(250)
            validate_msgs = page.evaluate(
                "() => window.__localSvc().filter(m => m.action === 'validate').map(m => ({service: m.service, payload: m.payload}))")
            save_after = page.evaluate("() => window.__ws.filter(x => x.type === 'save_settings').length")
            check("S07-engine-validate-first", "引擎页保存只校验 tts；validate 未回包前不发 save_settings",
                  {m["service"] for m in validate_msgs} == {"tts"} and save_after == save_before,
                  json.dumps(validate_msgs, ensure_ascii=False))

            # 回包：tts validate 通过 → save_settings 落盘
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: { service: 'tts', action: 'validate', ok: true, state: 'not_started', detail: '', data: {} } });
              }""")
            page.wait_for_timeout(300)
            saved = page.evaluate("() => window.__lastSave()")
            tts_saved = (saved or {}).get("tts", {})
            tts_local = tts_saved.get("local", {})
            tts_online = tts_saved.get("online", {})
            tts_prov = tts_online.get("providers", {})
            sf = tts_prov.get("siliconflow", {})
            ds = tts_prov.get("deepseek", {})
            save_ok = bool(saved) and tts_saved.get("mode") == "auto" and tts_local.get("start_mode") == "cold" and \
                tts_online.get("chain") == ["deepseek", "siliconflow", "volcengine"] and \
                sf.get("model") == "FunAudioLLM/CosyVoice2-0.5B" and \
                sf.get("voice") == "FunAudioLLM/CosyVoice2-0.5B:anna" and \
                sf.get("response_format") == "mp3" and ds.get("voice_id") == "stella"
            check("S07-engine-save-payload", "validate 通过后 save_settings：tts.local/online.providers 字段齐全、在线默认值正确",
                  save_ok, json.dumps({"tts": tts_saved}, ensure_ascii=False))

            # ---------- A08 TTS 本机壳启动方式：manual / always ----------
            page.evaluate("() => window.__clickSeg('TTS 本机壳启动方式', 'manual')")
            page.wait_for_timeout(100)
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(200)
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: { service: 'tts', action: 'validate', ok: true, state: 'not_started', detail: '', data: {} } });
              }""")
            page.wait_for_timeout(250)
            manual_save = page.evaluate("() => window.__lastSave()")
            manual_tts_local = (manual_save or {}).get("tts", {}).get("local", {})
            check("S08-tts-manual", "TTS 本机壳切「仅手动」后保存：start_mode=manual、auto_start=false",
                  manual_tts_local.get("start_mode") == "manual" and manual_tts_local.get("auto_start") is False,
                  json.dumps({"tts_local": manual_tts_local}, ensure_ascii=False))

            page.evaluate("() => window.__clickSeg('TTS 本机壳启动方式', 'always')")
            page.wait_for_timeout(100)
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(200)
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: { service: 'tts', action: 'validate', ok: true, state: 'not_started', detail: '', data: {} } });
              }""")
            page.wait_for_timeout(250)
            always_save = page.evaluate("() => window.__lastSave()")
            check("S08-tts-always", "TTS 本机壳切「随应用启动」后保存：auto_start=true",
                  (always_save or {}).get("tts", {}).get("local", {}).get("auto_start") is True,
                  json.dumps((always_save or {}).get("tts", {}).get("local", {}), ensure_ascii=False))

            # ---------- A11 ASR 快照 + 未实名文案（ASR 小节挂在 TTS 卡内） ----------
            page.evaluate(r"""
              () => window.__emit({ type: 'asr_status', payload: {
                model: 'FunAudioLLM/SenseVoiceSmall', paid: false, price_per_sec: 0,
                monthly_count: 12, monthly_seconds: 45, estimated_cost: 0 } })""")
            page.wait_for_timeout(150)
            asr_ok = page.evaluate(r"""
              () => {
                const d = window.__data();
                const row = document.querySelector('.svc-asr');
                const texts = [...row.querySelectorAll('.field-hint, .badge')].map(x => x.textContent.trim());
                return { model: d.asr.model, tag: d.asrTagText, monthly: d.asrMonthlyText, texts };
              }""")
            check("S11-asr-snapshot", "ASR：当前生效模型 + 免费标签 + 本月 N 次 · X 秒 · 估算 ¥Y",
                  asr_ok["model"] == "FunAudioLLM/SenseVoiceSmall" and asr_ok["tag"] == "免费" and
                  "12 次" in asr_ok["monthly"] and "45 秒" in asr_ok["monthly"],
                  json.dumps(asr_ok, ensure_ascii=False))

            page.evaluate(r"""
              () => window.__emit({ type: 'asr_status', payload: {
                model: 'Qwen/Qwen3-ASR-1.7B', paid: true, price_per_sec: 0.00022,
                monthly_count: 3, monthly_seconds: 12, estimated_cost: 0.00264,
                reason: 'realname_required', detail: 'realname_required' } })""")
            page.wait_for_timeout(150)
            asr_realname = page.evaluate("() => window.__data().asr.error")
            check("S11-asr-realname", "403 未实名：提示「去硅基流动完成实名认证后才能使用这个免费模型」，不写裸鉴权失败",
                  asr_realname == "去硅基流动完成实名认证后才能使用这个免费模型",
                  json.dumps({"error": asr_realname}, ensure_ascii=False))
            page.evaluate("() => document.querySelector('.svc-asr')?.scrollIntoView({ block: 'center' })")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "06-asr-realname.png"))
            screenshots.append("06-asr-realname.png")

            # ---------- A12 术语文案：TTS 卡内「她说话 / 听你说话」 ----------
            terms_eng = page.evaluate(r"""
              () => {
                const body = document.querySelector('.svc-tts').innerText || '';
                return {
                  hasTts: body.includes('她说话（文字转语音）'),
                  hasAsr: body.includes('听你说话（语音转文字）'),
                };
              }""")
            check("S12-engine-terms", "引擎页 TTS 卡文案用「她说话 / 听你说话」人话标题",
                  terms_eng["hasTts"] and terms_eng["hasAsr"],
                  json.dumps(terms_eng, ensure_ascii=False))

            # ---------- A13 三供应商切换渲染各自模板 ----------
            page.evaluate("() => window.__setVendor('deepseek')")
            page.wait_for_timeout(120)
            ds_view = page.evaluate(r"""
              () => {
                const body = document.querySelector('.svc-vendor-body');
                return {
                  voice: !!document.getElementById('ds-voice'),
                  format: !!document.getElementById('ds-format'),
                  filter: !!body.querySelector('input[type=checkbox]'),
                  note: body.innerText.includes('commandcode'),
                };
              }""")
            page.evaluate("() => window.__setVendor('siliconflow')")
            page.wait_for_timeout(120)
            sf_view = page.evaluate(r"""
              () => ({
                model: !!document.getElementById('sf-model'),
                voice: !!document.getElementById('sf-voice'),
                voiceCount: document.querySelectorAll('#sf-voice option').length,
              })""")
            page.evaluate("() => window.__setVendor('volcengine')")
            page.wait_for_timeout(120)
            vc_view = page.evaluate(r"""
              () => ({
                auth: !!document.querySelector('.segmented[aria-label="火山鉴权方式"]'),
                legacyInputs: document.querySelectorAll('.svc-vendor-body input[aria-label^="火山"]').length,
              })""")
            vendor_opts = page.evaluate(r"""
              () => [...document.querySelectorAll('#tts-vendor option')].map(o => ({
                v: o.value, t: o.textContent.trim(),
                empty: o.classList.contains('svc-option-empty'), disabled: o.disabled,
              }))""")
            opt_map = {o["v"]: o for o in vendor_opts}
            check("S13-vendor-switch", "三供应商切换渲染；未配置供应商灰显但不禁用（DeepSeek/火山未配置，硅基自动复用）",
                  ds_view["voice"] and ds_view["format"] and ds_view["filter"] and ds_view["note"] and
                  sf_view["model"] and sf_view["voice"] and sf_view["voiceCount"] == 8 and
                  vc_view["auth"] and opt_map["deepseek"]["empty"] and not opt_map["deepseek"]["disabled"] and
                  opt_map["volcengine"]["empty"] and not opt_map["volcengine"]["disabled"] and
                  not opt_map["siliconflow"]["empty"],
                  json.dumps({"deepseek": ds_view, "siliconflow": sf_view, "volcengine": vc_view, "options": vendor_opts}, ensure_ascii=False))

            # ---------- A14 火山缺字段红字说缺哪个 ----------
            page.evaluate(r"""
              () => {
                const d = window.__data();
                d.activeVendorConf.auth = 'legacy';
              }""")
            page.wait_for_timeout(120)
            volc_missing = page.evaluate(r"""
              () => {
                const d = window.__data();
                const row = document.querySelector('.svc-vendor-body .field-hint.err');
                return { missing: d.volcMissing, text: row ? row.textContent.trim() : '' };
              }""")
            check("S14-volc-missing", "火山 legacy 缺字段：红字逐一说缺 appid/access_token/cluster/voice_type",
                  set(volc_missing["missing"]) == {"appid", "access_token", "cluster", "voice_type"} and
                  all(k in volc_missing["text"] for k in ("appid", "access_token", "cluster", "voice_type")),
                  json.dumps(volc_missing, ensure_ascii=False))
            page.evaluate("() => document.querySelector('.svc-online')?.scrollIntoView({ block: 'center' })")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "08-volc-missing.png"))
            screenshots.append("08-volc-missing.png")

            # ---------- A15 灰显不可用项：fishaudio 禁用；音色标已实测/未验证 ----------
            page.evaluate("() => window.__setVendor('siliconflow')")
            page.wait_for_timeout(120)
            unavailable = page.evaluate(r"""
              () => {
                const fish = document.querySelector('#sf-model option[value="fishaudio/fish-speech-1.5"]');
                const opts = [...document.querySelectorAll('#sf-voice option')].map(o => o.textContent.trim());
                return {
                  fishDisabled: fish ? fish.disabled : false,
                  fishLabel: fish ? fish.textContent.trim() : '',
                  tested: opts.filter(t => t.includes('已实测')).length,
                  unverified: opts.filter(t => t.includes('未验证')).length,
                };
              }""")
            check("S15-unavailable-options", "硅基：fishaudio 灰显禁用并注 403 私有；8 音色仅 alex/anna/diana 标已实测，其余未验证",
                  unavailable["fishDisabled"] and "403 私有" in unavailable["fishLabel"] and
                  unavailable["tested"] == 3 and unavailable["unverified"] == 5,
                  json.dumps(unavailable, ensure_ascii=False))
            page.evaluate("() => document.querySelector('.svc-online')?.scrollIntoView({ block: 'center' })")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "07-online-vendors.png"))
            screenshots.append("07-online-vendors.png")

            # ---------- A16 自检按钮发 probe 报文（本轮不实调） ----------
            probe_before = page.evaluate("() => window.__localSvc().filter(m => m.action === 'probe').length")
            page.evaluate("() => window.__clickBtn('自检 硅基流动')")
            page.wait_for_timeout(150)
            probe_msgs = page.evaluate(
                "() => window.__localSvc().filter(m => m.action === 'probe').map(m => ({service: m.service, payload: m.payload}))")
            check("S16-probe-ws", "自检按钮发 local_service{service:tts,action:probe,payload:{vendor}}；本轮不实调",
                  len(probe_msgs) == probe_before + 1 and probe_msgs[-1]["service"] == "tts" and
                  probe_msgs[-1]["payload"].get("vendor") == "siliconflow",
                  json.dumps(probe_msgs, ensure_ascii=False))

            # ---------- A17 链状态条供应商文案 ----------
            chain_cases = []
            for tier, vendor, expect in [
                ("online", "siliconflow", "在线(硅基流动)"),
                ("online", "deepseek", "在线(DeepSeek)"),
                ("local", "", "本机"),
                ("system", "", "系统"),
            ]:
                page.evaluate(r"""
                  ([tier, vendor]) => window.__emit({ type: 'local_service_result', payload: {
                    service: 'tts', action: 'status', ok: true, engine_tier: tier, vendor: vendor } })""",
                    [tier, vendor])
                page.wait_for_timeout(100)
                if tier == "local":
                    page.evaluate(r"""
                      () => window.__emit({ type: 'tts_local_state', payload: { state: 'running', pid: 22222 } })""")
                    page.wait_for_timeout(100)
                text = page.evaluate("() => window.__data().ttsChainText")
                chain_cases.append({"tier": tier, "vendor": vendor, "expect": expect, "text": text})
            check("S17-chain-text", "链状态条：在线(硅基流动)/在线(DeepSeek)/本机/系统 文案正确",
                  all(c["text"] == c["expect"] for c in chain_cases),
                  json.dumps(chain_cases, ensure_ascii=False))

            # A10 TTS 本机壳运行徽标（tts_local_state）
            page.evaluate(r"""
              () => window.__emit({ type: 'tts_local_state', payload: { state: 'running', pid: 22222, owned: true } })""")
            page.wait_for_timeout(150)
            badge_tts = page.evaluate(r"""
              () => { const b = document.querySelector('.svc-tts .tts-local-badge');
                      return { text: b?.textContent?.trim(), cls: b?.className }; }""")
            check("S10-tts-running", "tts_local_state=running → TTS 卡徽标「运行中」",
                  badge_tts["text"] == "运行中", json.dumps(badge_tts, ensure_ascii=False))

            # ============ B. 搜索与联网 / SearXNG 本机托管（显式别名 services.searxng，section=searxng） ============
            page.evaluate("() => window.__reset()")
            page.evaluate("() => openSettingsPanel('services.searxng')")
            page.wait_for_selector(".svc-searxng", state="visible", timeout=10000)
            page.wait_for_timeout(300)
            page.evaluate(HELPER_JS)

            # ---------- B01 挂载：SearXNG 卡可见；TTS 卡 + 自启清单隐藏 ----------
            mount_sx = page.evaluate(r"""
              () => ({
                auto: window.__visible('.svc-autostart'),
                tts: window.__visible('.svc-tts'),
                sx: window.__visible('.svc-searxng'),
                title: window.__tabTitle(),
              })""")
            check("S01-searxng-mount", "SearXNG 页：SearXNG 卡可见、TTS 卡与自启清单隐藏；tab 标题「SearXNG 本机托管」",
                  mount_sx["sx"] and not mount_sx["tts"] and not mount_sx["auto"]
                  and mount_sx["title"] == "SearXNG 本机托管",
                  json.dumps(mount_sx, ensure_ascii=False))

            # ---------- B02 初始上行：status ×2 + get_asr_status ----------
            page.wait_for_timeout(200)
            init_sx = page.evaluate("() => ({ local: window.__localSvc(), asr: window.__ws.filter(x => x.type === 'get_asr_status').length })")
            init_status_sx = [m for m in init_sx["local"] if m.get("action") == "status"]
            check("S02-sx-init-queries", "进入 SearXNG 页自动拉 local_service status（searxng/tts）+ get_asr_status",
                  len(init_status_sx) == 2 and {m.get("service") for m in init_status_sx} == {"searxng", "tts"}
                  and init_sx["asr"] == 1,
                  json.dumps(init_sx, ensure_ascii=False))

            # ---------- B03 SearXNG 动作按钮报文 ----------
            for action, aria in [("start", "启动 SearXNG"), ("stop", "停止 SearXNG"),
                                 ("test", "测试 SearXNG"), ("open_log", "查看 SearXNG 日志")]:
                page.evaluate(f"() => window.__clickBtn('{aria}')")
                page.wait_for_timeout(120)
            sx_actions = page.evaluate(
                "() => window.__localSvc().filter(m => m.service === 'searxng').map(m => m.action)")
            check("S03-searx-actions", "SearXNG：启动/停止/测试/查看日志各触发对应 action",
                  all(a in sx_actions for a in ("start", "stop", "test", "open_log")),
                  json.dumps(sx_actions, ensure_ascii=False))

            # ---------- B05 SearXNG 目录选择 / 打开目录 ----------
            page.evaluate("() => window.__clickBtn('选择 SearXNG 目录')")
            page.wait_for_timeout(120)
            sx_pick = page.evaluate("() => ({ picks: window.__picks.length, dir: window.__data().sx.dir })")
            page.evaluate("() => window.__clickBtn('打开 SearXNG 目录')")
            page.wait_for_timeout(120)
            sx_open = page.evaluate(
                "() => window.__localSvc().filter(m => m.service === 'searxng' && m.action === 'open_dir').length")
            check("S05-searx-dir", "SearXNG：选择文件夹走 pickDirectory 且回填目录；打开目录发 open_dir",
                  sx_pick["picks"] == 1 and sx_pick["dir"] == "D:\\services\\searxng" and sx_open == 1,
                  json.dumps({"pick": sx_pick, "open_dir": sx_open}, ensure_ascii=False))
            page.screenshot(path=str(OUT / "09-searxng-card.png"))
            screenshots.append("09-searxng-card.png")

            # ---------- B07 保存先 validate（SearXNG 页只校验 searxng），未回包前不落盘 ----------
            page.evaluate("() => { window.__ws = []; }")
            save_before = page.evaluate("() => window.__ws.filter(x => x.type === 'save_settings').length")
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(250)
            validate_msgs = page.evaluate(
                "() => window.__localSvc().filter(m => m.action === 'validate').map(m => ({service: m.service, payload: m.payload}))")
            save_after = page.evaluate("() => window.__ws.filter(x => x.type === 'save_settings').length")
            check("S07-sx-validate-first", "SearXNG 页保存只校验 searxng；validate 未回包前不发 save_settings",
                  {m["service"] for m in validate_msgs} == {"searxng"} and save_after == save_before,
                  json.dumps(validate_msgs, ensure_ascii=False))

            # 回包：searxng validate 通过 → save_settings 落盘
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: { service: 'searxng', action: 'validate', ok: true, state: 'not_started', detail: '', data: {} } });
              }""")
            page.wait_for_timeout(300)
            saved_sx = page.evaluate("() => window.__lastSave()")
            sx_saved = (saved_sx or {}).get("search", {}).get("providers", {}).get("searxng", {})
            check("S07-sx-save-payload", "validate 通过后 save_settings：search.providers.searxng 字段齐全、start_mode=cold",
                  bool(saved_sx) and sx_saved.get("start_mode") == "cold" and
                  all(k in sx_saved for k in ("dir", "python", "port", "idle_shutdown_s")),
                  json.dumps({"searxng": sx_saved}, ensure_ascii=False))

            # ---------- B08 SearXNG 启动方式：manual / always ----------
            page.evaluate("() => window.__clickSeg('SearXNG 启动方式', 'manual')")
            page.wait_for_timeout(100)
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(200)
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: { service: 'searxng', action: 'validate', ok: true, state: 'not_started', detail: '', data: {} } });
              }""")
            page.wait_for_timeout(250)
            manual_save = page.evaluate("() => window.__lastSave()")
            manual_sx = (manual_save or {}).get("search", {}).get("providers", {}).get("searxng", {})
            check("S08-sx-manual", "SearXNG 切「仅手动」后保存：start_mode=manual",
                  manual_sx.get("start_mode") == "manual",
                  json.dumps({"searxng": manual_sx}, ensure_ascii=False))

            page.evaluate("() => window.__clickSeg('SearXNG 启动方式', 'always')")
            page.wait_for_timeout(100)
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(200)
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: { service: 'searxng', action: 'validate', ok: true, state: 'not_started', detail: '', data: {} } });
              }""")
            page.wait_for_timeout(250)
            always_save = page.evaluate("() => window.__lastSave()")
            always_sx = (always_save or {}).get("search", {}).get("providers", {}).get("searxng", {})
            check("S08-sx-always", "SearXNG 切「随应用启动」后保存：start_mode=always",
                  always_sx.get("start_mode") == "always",
                  json.dumps({"searxng": always_sx}, ensure_ascii=False))

            # ---------- B09 字段级错误：端口被占用，错误落在端口字段下方 ----------
            save_count_before_err = page.evaluate("() => window.__ws.filter(x => x.type === 'save_settings').length")
            page.evaluate("() => [...document.querySelectorAll('#settings-actions button.btn-primary')][0]?.click()")
            page.wait_for_timeout(200)
            page.evaluate(r"""
              () => {
                window.__emit({ type: 'local_service_result', payload: {
                  service: 'searxng', action: 'validate', ok: false, state: 'failed',
                  detail: '端口被占用，请换端口', data: { field: 'port', message: '端口被占用，请换端口' } } });
              }""")
            page.wait_for_timeout(250)
            err_dom = page.evaluate(r"""
              () => {
                const data = window.__data();
                const portInput = document.getElementById('sx-port');
                const col = portInput?.closest('.field-col');
                const hints = [...(col?.querySelectorAll('.field-hint.err') || [])].map(h => h.textContent.trim());
                return { err: data.sx.err.port, hints, visible: hints.some(t => t.includes('端口被占用')) };
              }""")
            save_count_after_err = page.evaluate("() => window.__ws.filter(x => x.type === 'save_settings').length")
            err_dom["save_before"] = save_count_before_err
            err_dom["save_after"] = save_count_after_err
            check("S09-field-error", "端口被占用：错误显示在端口字段下方（含「端口被占用，请换端口」），且不落盘",
                  err_dom["visible"] and "端口被占用，请换端口" in err_dom["err"] and
                  save_count_after_err == save_count_before_err,
                  json.dumps(err_dom, ensure_ascii=False))
            page.screenshot(path=str(OUT / "03-port-busy-error.png"))
            screenshots.append("03-port-busy-error.png")

            # ---------- B10 徽标：启动中 / 运行中（SearXNG 卡） ----------
            page.evaluate(r"""
              () => window.__emit({ type: 'searxng_local_state', payload: {
                service: 'searxng', state: 'starting', pid: 12345, port: 8888, dir: '', start_mode: 'always' } })""")
            page.wait_for_timeout(150)
            badge_start = page.evaluate(r"""
              () => {
                const b = document.querySelector('.svc-searxng .tts-local-badge');
                return { text: b?.textContent?.trim(), cls: b?.className };
              }""")
            check("S10-sx-starting", "searxng_local_state=starting → SearXNG 卡徽标「启动中」",
                  badge_start["text"] == "启动中", json.dumps(badge_start, ensure_ascii=False))
            page.screenshot(path=str(OUT / "04-badge-starting.png"))
            screenshots.append("04-badge-starting.png")

            page.evaluate(r"""
              () => window.__emit({ type: 'searxng_local_state', payload: {
                service: 'searxng', state: 'running', pid: 12345, port: 8888 } })""")
            page.wait_for_timeout(150)
            badge_run = page.evaluate(r"""
              () => { const b = document.querySelector('.svc-searxng .tts-local-badge');
                      return b ? b.textContent.trim() : ''; }""")
            check("S10-sx-running", "searxng_local_state=running → SearXNG 卡徽标「运行中」，PID 可见",
                  badge_run == "运行中", json.dumps({"badge": badge_run}, ensure_ascii=False))
            page.screenshot(path=str(OUT / "05-badge-running.png"))
            screenshots.append("05-badge-running.png")

            # ---------- B12 术语文案：SearXNG 卡「联网查资料」 ----------
            terms_sx = page.evaluate(r"""
              () => {
                const body = document.querySelector('.svc-searxng').innerText || '';
                return { hasSearch: body.includes('联网查资料') };
              }""")
            check("S12-sx-terms", "SearXNG 卡文案用「联网查资料」人话标题",
                  terms_sx["hasSearch"], json.dumps(terms_sx, ensure_ascii=False))

            ws_log = page.evaluate("() => window.__ws")
            browser.close()
    finally:
        httpd.shutdown()

    # ---------- 五份基线 CSS 逐字节比对（硬约束） ----------
    baseline = {}
    css_rows = []
    css_unchanged = True
    if BASELINE_FILE.exists():
        baseline = {e["path"]: e["hash"]
                    for e in json.loads(BASELINE_FILE.read_text(encoding="utf-8"))}
    for rel in BASELINE_CSS:
        fp = ROOT / rel
        cur = sha256_file(fp) if fp.exists() else "(deleted)"
        base = baseline.get(rel.replace("/", "\\"))
        unchanged = (base or "").upper() == cur.upper()
        if not unchanged:
            css_unchanged = False
        css_rows.append({"file": rel, "baseline": base, "current": cur, "unchanged": unchanged})
    check("P1-css-baseline", "五份基线 CSS 逐字节 MATCH（零回归）", css_unchanged,
          json.dumps(css_rows, ensure_ascii=False))

    real_errors = [e for e in console_errors if "WebSocket" not in e and "ws?" not in e]
    report = {
        "port": PORT,
        "assertions": assertions,
        "passed": sum(1 for a in assertions if a["pass"]),
        "failed": sum(1 for a in assertions if not a["pass"]),
        "screenshots": screenshots,
        "css_baseline": css_rows,
        "ws_log": ws_log,
        "console_errors": real_errors[:20],
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"PASS {report['passed']} / FAIL {report['failed']}")
    for a in assertions:
        print(f"  [{'OK' if a['pass'] else 'FAIL'}] {a['id']} {a['desc']}")
    if real_errors:
        print("console errors:", real_errors[:5])
    print(f"report: {REPORT}")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
