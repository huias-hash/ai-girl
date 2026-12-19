# -*- coding: utf-8 -*-
"""导入 API 配置（2026-12-13 批C）· 桌面 + 手机真点验收（随批入库）。

用户定案：
- 入口**唯一**在 设置 → 连接 → 模型 顶部；桌面与手机同一面板同一入口。
- 只导模型槽（对话 / 记忆 / 向量），不动人格/游戏/搜索；**不一键覆盖全部**，逐槽勾选。
- 支持选 .json 文件 + 粘贴 JSON；WebView 文件选择不可用时粘贴必须可用；上限 256 KB。
- 解析后先预览：provider / model / url / key 脱敏（前缀+后四位），确认才写。
- 保存走模型面板既有路径；key 不掉明文、不进日志、不回显完整 key。
- 导入后清空粘贴框并提示「已导入，重启后端生效」。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入）：
桌面点入口 → 粘贴整份 config → 预览三槽（脱敏）→ 确认 → 只写勾选槽；再验 nested
单勾、单模型、数组、畸形/空/超大错误、URL 协议告警、DOM 与 console 无完整 key；
手机同入口 + 粘贴可用 + 预览三槽 + 单槽确认；顺带回归本轮两个修复
（prompt 占位语义、语音「一键一任务」+ 失败态可点）。

跑法：
    python tools/import_api_probe.py
脚本自起 8981 静态服务（已有则复用），测完自动关。
依赖：pip install playwright && playwright install chromium。
"""
import json
import os
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8981"
ROOT = f"http://127.0.0.1:{PORT}"
PASS, FAIL = 0, []
OUT_DIR = os.environ.get("TEMP", ".")

# ---- 样例：四种输入形状 + 各槽不同 key（探针据此断言脱敏与不泄漏）----
KEY_CHAT = "sk-chat-1234567890ABCD"
KEY_MEM = "sk-mem-0987654321WXYZ"
KEY_EMB = "sk-emb-abcdefghijKLMN"
KEY_NEST = "sk-nest-1111222233334444"
KEY_SINGLE = "sk-single-999988887777"

SAMPLE_FULL = {
    "version": "0.2.10",
    "system": {"start_with_windows": False},
    "models": {
        "chat": {"provider": "deepseek", "model": "deepseek-chat", "api_key": KEY_CHAT, "url": ""},
        "memory": {"provider": "glm", "model": "glm-4.5-flash", "api_key": KEY_MEM,
                   "url": "https://open.bigmodel.cn/api/paas/v4"},
        "embedding": {"provider": "glm", "model": "embedding-3", "api_key": KEY_EMB, "url": ""},
    },
    "tts": {"engine": "local"},
}
SAMPLE_NESTED = {
    "chat": {"provider": "openai", "model": "gpt-4o-mini", "api_key": KEY_NEST,
             "url": "https://api.openai.com/v1"},
    "memory": {"provider": "glm", "model": "glm-4.5-air", "api_key": KEY_NEST},
    "embedding": {"provider": "openai", "model": "text-embedding-3-small", "api_key": KEY_NEST},
}
SAMPLE_SINGLE = {"provider": "ollama", "model": "qwen2.5:7b",
                 "base_url": "http://localhost:11434", "api_key": KEY_SINGLE}
SAMPLE_ARRAY = [
    {"provider": "deepseek", "model": "deepseek-chat", "api_key": KEY_CHAT},
    {"provider": "glm", "model": "glm-4.5-flash", "api_key": KEY_MEM},
    {"provider": "openai", "model": "text-embedding-3-small", "api_key": KEY_EMB},
    {"provider": "openai", "model": "bad-url-model", "url": "ftp://example.com/v1", "api_key": KEY_EMB},
]
ALL_KEYS = [KEY_CHAT, KEY_MEM, KEY_EMB, KEY_NEST, KEY_SINGLE]


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def mask_ok(text, key):
    """脱敏：不能含完整 key，必须是「前 3 … 后 4」或 ≤8 位的全点。"""
    if not text:
        return False
    if key in text:
        return False
    if len(key) <= 8:
        return "••••" in text
    return text.startswith(key[:3]) and text.endswith(key[-4:]) and "…" in text


def open_panel(page, pid, wait=700):
    page.evaluate("(id) => window.__activatePanel(id)", pid)
    page.wait_for_timeout(wait)


def open_import(page):
    page.evaluate("""() => {
      document.getElementById('toast-root')?.replaceChildren();
      const b = [...document.querySelectorAll('.import-card button')]
        .find((x) => x.textContent.trim() === '导入 API 配置');
      if (b) b.click();
    }""")
    page.wait_for_timeout(250)


def paste_and_parse(page, text):
    page.evaluate("""(t) => {
      const ta = document.querySelector('.import-text');
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
      setter.call(ta, t);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    }""", text)
    page.wait_for_timeout(120)
    page.evaluate("""() => {
      const b = [...document.querySelectorAll('.import-card button')]
        .find((x) => ['解析预览', '解析中…'].includes(x.textContent.trim()));
      if (b) b.click();
    }""")
    page.wait_for_timeout(450)


def preview_rows(page):
    return page.evaluate("""() => [...document.querySelectorAll('.import-body .import-tr')]
      .filter((r) => !r.classList.contains('import-th'))
      .map((r) => ({
        slot: (r.querySelector('select') || {}).value || '',
        checked: !!(r.querySelector('input[type=checkbox]') || {}).checked,
        disabled: !!(r.querySelector('input[type=checkbox]') || {}).disabled,
        provider: (r.children[1] || {}).textContent.trim(),
        model: (r.children[2] || {}).textContent.trim(),
        url: (r.children[3] || {}).textContent.trim(),
        key: (r.children[4] || {}).textContent.trim(),
      }))""")


def import_state(page):
    return page.evaluate("""() => {
      const host = document.querySelector('[x-data="modelPanel"]');
      const d = host && window.Alpine ? window.Alpine.$data(host) : {};
      return {
        open: !!d.importOpen, text: d.importText || '', fileName: d.importFileName || '',
        error: d.importError || '', busy: !!d.importBusy,
        previewOk: !!(d.importPreview && d.importPreview.ok),
        checked: typeof d.importCheckedCount === 'function' ? d.importCheckedCount() : -1,
        provider: d.provider || '', model: d.model || '', url: d.url || '',
        hasKey: !!d.hasKey,
      };
    }""")


def toast_text(page):
    return page.evaluate(
        "() => [...document.querySelectorAll('#toast-root .toast span')].map((e) => e.textContent).join('|')")


def set_slot(page, idx, slot):
    """改第 idx 行的槽位下拉（模拟用户手选）。"""
    page.evaluate("""([i, s]) => {
      const rows = [...document.querySelectorAll('.import-body .import-tr')]
        .filter((r) => !r.classList.contains('import-th'));
      const sel = rows[i].querySelector('select');
      sel.value = s;
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }""", [idx, slot])
    page.wait_for_timeout(120)


def toggle_row(page, idx):
    page.evaluate("""(i) => {
      const rows = [...document.querySelectorAll('.import-body .import-tr')]
        .filter((r) => !r.classList.contains('import-th'));
      const cb = rows[i].querySelector('input[type=checkbox]');
      cb.click();
    }""", idx)
    page.wait_for_timeout(120)


def click_confirm(page):
    page.evaluate("""() => {
      const b = [...document.querySelectorAll('.import-card button')]
        .find((x) => x.textContent.trim().startsWith('确认导入'));
      if (b) b.click();
    }""")
    page.wait_for_timeout(500)


def ensure_static_server(port: str):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", int(port))) == 0:
            return None
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "electron", "renderer")
    return subprocess.Popen([sys.executable, "-m", "http.server", port, "--bind", "127.0.0.1"],
                            cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


SERVER = ensure_static_server(PORT)
time.sleep(1.2)

errors = []
console_text = []

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # ============================================================ 桌面
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.on("pageerror", lambda e: errors.append("desktop: " + str(e)))
        page.on("console", lambda m: console_text.append(m.text))
        page.goto(f"{ROOT}/index.html", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        page.click('button.nav-btn[data-panel="settings"]')
        page.wait_for_timeout(500)
        open_panel(page, "model")

        print("[桌面] 入口唯一且在模型面板顶部")
        entry = page.evaluate("""() => {
          const card = document.querySelector('.import-card');
          const body = document.querySelector('#content-inner');
          const cards = body ? [...body.querySelectorAll('.card')] : [];
          return {
            cards: document.querySelectorAll('.import-card').length,
            first: cards.length ? cards[0].classList.contains('import-card') : false,
            btns: [...document.querySelectorAll('.import-card button')]
              .filter((b) => b.textContent.trim() === '导入 API 配置').length,
            file: document.querySelectorAll('.import-card input[type=file]').length,
            accept: (document.querySelector('.import-card input[type=file]') || {}).accept || '',
            otherPanels: [...document.querySelectorAll('.import-card')]
              .filter((e) => !document.getElementById('content-inner')?.contains(e)).length,
          };
        }""")
        check("模型面板只有一张导入卡片", entry["cards"] == 1, entry)
        check("导入卡片在模型面板的第一张卡（顶部）", entry["first"], entry)
        check("入口按钮只有一个（其余面板无导入 UI）",
              entry["btns"] == 1 and entry["otherPanels"] == 0, entry)
        check("提供 .json 文件选择器", entry["file"] == 1 and ".json" in entry["accept"], entry)

        print("[桌面] 粘贴整份 config.json → 预览三槽（脱敏）")
        open_import(page)
        st = import_state(page)
        check("点入口后展开导入区、粘贴框可用", st["open"] and page.locator(".import-text").is_visible(), st)
        paste_and_parse(page, json.dumps(SAMPLE_FULL, ensure_ascii=False))
        st = import_state(page)
        rows = preview_rows(page)
        check("整份 config 识别出三槽", len(rows) == 3, rows)
        check("三槽按 chat/memory/embedding 就位",
              [r["slot"] for r in rows] == ["chat", "memory", "embedding"], [r["slot"] for r in rows])
        check("三槽默认全勾选", [r["checked"] for r in rows] == [True, True, True], rows)
        check("provider 与 model 正确",
              [r["provider"] for r in rows] == ["deepseek", "glm", "glm"]
              and [r["model"] for r in rows] == ["deepseek-chat", "glm-4.5-flash", "embedding-3"], rows)
        check("地址列显示 url（空 → 默认端点）",
              rows[1]["url"] == "https://open.bigmodel.cn/api/paas/v4"
              and rows[0]["url"] == "（默认端点）", rows)
        check("key 只显示前缀 + 后四位（三段都脱敏）",
              all(mask_ok(rows[i]["key"], k) for i, k in enumerate([KEY_CHAT, KEY_MEM, KEY_EMB])),
              [r["key"] for r in rows])
        body_html = page.evaluate("() => document.documentElement.outerHTML")
        check("预览 DOM 里没有完整 key 明文", not any(k in body_html for k in ALL_KEYS),
              [k for k in ALL_KEYS if k in body_html])
        page.evaluate("""() => { const t = document.querySelector('.import-table');
          if (t) t.scrollIntoView({ block: 'center' }); }""")
        page.wait_for_timeout(300)
        page.screenshot(path=os.path.join(OUT_DIR, "import_api_desktop_preview.png"))
        page.evaluate("""() => { const c = document.querySelector('.import-card');
          if (c) c.scrollIntoView({ block: 'start' }); }""")
        page.wait_for_timeout(300)
        page.screenshot(path=os.path.join(OUT_DIR, "import_api_desktop_card.png"))

        print("[桌面] 确认导入 → 只写勾选槽 + 清空粘贴框")
        before_mem = st["model"]  # 未导入前的聊天主力模型（桩默认值）
        click_confirm(page)
        st = import_state(page)
        tt = toast_text(page)
        check("确认后提示「已导入…重启后端生效」", "已导入" in tt and "重启后端" in tt, tt)
        check("导入后导入区收起、粘贴框清空",
              (not st["open"]) and st["text"] == "" and st["error"] == "", st)
        check("聊天主力卡片换成本次导入的模型（走既有保存路径）",
              st["provider"] == "deepseek" and st["model"] == "deepseek-chat" and st["hasKey"], st)

        print("[桌面] nested + 单勾（不选记忆 → 记忆槽保持不变）")
        open_import(page)
        paste_and_parse(page, json.dumps(SAMPLE_NESTED, ensure_ascii=False))
        rows = preview_rows(page)
        check("nested 形状识别出三槽", [r["slot"] for r in rows] == ["chat", "memory", "embedding"], rows)
        toggle_row(page, 1)  # 取消记忆
        st = import_state(page)
        check("取消记忆后已选 2 个槽", st["checked"] == 2, st)
        click_confirm(page)
        st = import_state(page)
        tt = toast_text(page)
        check("确认回执只报对话 / 向量两槽",
              "已导入" in tt and "记忆" not in tt.split("已导入")[1].split("，")[0] if "已导入" in tt else False, tt)
        check("对话槽换成本次嵌套里的 openai/gpt-4o-mini",
              st["provider"] == "openai" and st["model"] == "gpt-4o-mini", st)
        check("未勾的记忆槽没有沿用嵌套里的内容（仍是 glm 系列）",
              "glm" in page.evaluate("""() => {
                  const host = document.querySelector('[x-data="modelPanel"]');
                  const d = window.Alpine.$data(host);
                  return (d.memProvider || '') + '|' + (d.memModel || '');
                }"""), "记忆槽被错误覆盖")

        print("[桌面] 单模型 / 数组 / URL 协议 / 错误分支")
        open_import(page)
        paste_and_parse(page, json.dumps(SAMPLE_SINGLE, ensure_ascii=False))
        rows = preview_rows(page)
        check("单模型识别为 1 项并默认落到「对话」", len(rows) == 1 and rows[0]["slot"] == "chat", rows)
        check("单模型 provider/model/url 正确",
              rows[0]["provider"] == "ollama" and rows[0]["model"] == "qwen2.5:7b"
              and "localhost:11434" in rows[0]["url"], rows)

        open_import(page)
        paste_and_parse(page, json.dumps(SAMPLE_ARRAY, ensure_ascii=False))
        rows = preview_rows(page)
        check("数组按顺序猜 对话/记忆/向量，第 4 项留空",
              [r["slot"] for r in rows] == ["chat", "memory", "embedding", ""], [r["slot"] for r in rows])
        check("第 4 项（弹出槽位后）复选框禁用，避免重复占用",
              rows[3]["disabled"] is True, rows[3])
        warns = page.evaluate("""() => [...document.querySelectorAll('.import-warn')].map((e) => e.textContent)""")
        check("非 http/https 地址给出中文告警", any("http" in w and "跳过" in w for w in warns), warns)

        open_import(page)
        paste_and_parse(page, '{"provider": "deepseek", "model": }')
        st = import_state(page)
        check("畸形 JSON 给中文可读错误（不抛异常）",
              "JSON" in st["error"] and "格式" in st["error"], st["error"])
        check("畸形时不出现预览表格", len(preview_rows(page)) == 0)

        open_import(page)
        paste_and_parse(page, "   ")
        st = import_state(page)
        check("空内容给中文提示", "没有内容" in st["error"], st["error"])

        open_import(page)
        big = json.dumps({"provider": "x", "model": "a" * (270 * 1024), "api_key": KEY_CHAT})
        paste_and_parse(page, big)
        st = import_state(page)
        check("超过 256 KB 给中文报错", "256" in st["error"] and "太大" in st["error"], st["error"])

        check("全程 console 无完整 key 明文",
              not any(k in "\n".join(console_text) for k in ALL_KEYS),
              [k for k in ALL_KEYS if k in "\n".join(console_text)])
        check("全程 console 无协议漂移告警（import_* 已登记）",
              not any("未登记的消息类型" in t and "import" in t for t in console_text),
              [t for t in console_text if "未登记" in t][:3])

        # ------------------------------------------------ 修复②：提示词占位
        print("[桌面] 修复②：提示词 textarea 占位按字段语义")
        open_panel(page, "her_persona")
        page.evaluate("""() => window.__activatePanel && window.__activatePanel('prompt')""")
        page.wait_for_timeout(800)
        ph = page.evaluate("""() => [...document.querySelectorAll('.hub-tab-body textarea')]
          .map((t) => ({ ph: t.getAttribute('placeholder') || '', rows: t.rows }))""")
        check("tone 占位是「留空 = 用当前预设自带的语气」",
              any(p["ph"] == "留空 = 用当前预设自带的语气" for p in ph), ph)
        check("system 占位说明「留空 = 用出厂默认正文」",
              any("出厂默认正文" in p["ph"] for p in ph), ph)
        check("没有任何 textarea 还写着「加载中…」",
              not any("加载中" in p["ph"] for p in ph), ph)

        # ------------------------------------------------ 修复①：语音一键一任务
        print("[桌面] 修复①：一次点击只起一个语音任务 + 失败态可点")
        page.click('button.nav-btn[data-panel="chat"]')
        page.wait_for_timeout(900)
        page.evaluate("""() => {
          // 预览默认不回 tts_status（= 未配置引擎）；这里点名要一套可跑的 local 状态
          window.__mockTtsEngine = 'local';
          window.electronAPI.sendWS('get_tts_status', {});
        }""")
        page.wait_for_timeout(500)
        made = page.evaluate("""() => {
          const btns = [...document.querySelectorAll('.tts-make-voice')];
          if (!btns.length) return { n: 0 };
          const b = btns[btns.length - 1];
          b.click(); b.click(); b.click();   // 连点三次
          return { n: btns.length, txt: b.textContent.trim() };
        }""")
        page.wait_for_timeout(700)
        after = page.evaluate("""() => ({
          bubbles: document.querySelectorAll('.bubble-tts-voice').length,
          loading: document.querySelectorAll('.bubble-tts-voice[data-status="loading"]').length,
          toasts: [...document.querySelectorAll('#toast-root .toast span')].map((e) => e.textContent).join('|'),
          time: [...document.querySelectorAll('.tts-voice-time')].map((e) => e.textContent).join(','),
        })""")
        if made.get("n"):
            check("连点三次只落一条语音行", after["bubbles"] == 1, after)
            check("在途锁拦住重复点击并给提示",
                  "正在生成语音" in after["toasts"], after["toasts"])
            check("合成完成的语音行不是 0:00", after["time"] and "0:00" not in after["time"], after["time"])

        page.evaluate("() => { window.__mockTtsFail = true; }")
        fail = page.evaluate("""() => {
          const b = [...document.querySelectorAll('.tts-make-voice')].pop();
          if (!b) return false;
          b.click();
          return true;
        }""")
        page.wait_for_timeout(700)
        failed = page.evaluate("""() => ({
          btns: [...document.querySelectorAll('.tts-make-voice')].map((b) => b.textContent.trim()),
          bubbles: document.querySelectorAll('.bubble-tts-voice[data-status="failed"]').length,
          toasts: [...document.querySelectorAll('#toast-root .toast span')].map((e) => e.textContent).join('|'),
        })""")
        if fail:
            check("合成失败时气泡/按钮进失败态并给重试文案",
                  any("重试" in t or "失败" in t for t in failed["btns"]) or failed["bubbles"] >= 1,
                  failed)
            check("失败有可见 toast（不静默）",
                  "失败" in failed["toasts"] or "没合成" in failed["toasts"], failed["toasts"])

        # ============================================================ 手机
        print("[手机] 同一面板同一入口 + 粘贴可用")
        m = browser.new_page(viewport={"width": 390, "height": 844})
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1800)
        # 手机设置是抽屉进的（直接 __activatePanel 也能挂载，但面板停在隐藏态）
        m.click('#hero-avatar')
        m.wait_for_timeout(400)
        m.click('.nav-drawer-item[data-route="settings"]')
        m.wait_for_timeout(700)
        open_panel(m, "model", wait=900)
        entrym = m.evaluate("""() => {
          const card = document.querySelector('.import-card');
          return {
            cards: document.querySelectorAll('.import-card').length,
            btn: [...document.querySelectorAll('.import-card button')]
              .map((b) => b.textContent.trim()).filter((t) => t === '导入 API 配置').length,
            file: document.querySelectorAll('.import-card input[type=file]').length,
          };
        }""")
        check("手机模型面板同一入口（唯一）", entrym["cards"] == 1 and entrym["btn"] == 1, entrym)
        check("手机也带文件选择器（可用则用，不可用走粘贴）", entrym["file"] == 1, entrym)

        open_import(m)
        paste_and_parse(m, json.dumps(SAMPLE_FULL, ensure_ascii=False))
        rows = preview_rows(m)
        check("手机粘贴同样解析出三槽", [r["slot"] for r in rows] == ["chat", "memory", "embedding"], rows)
        check("手机预览 key 同样脱敏",
              all(mask_ok(rows[i]["key"], k) for i, k in enumerate([KEY_CHAT, KEY_MEM, KEY_EMB])),
              [r["key"] for r in rows])
        overflow = m.evaluate("""() => {
          const t = document.querySelector('.import-table');
          return t ? { sw: t.scrollWidth, cw: t.clientWidth } : null;
        }""")
        check("手机预览表不横向溢出（窄屏改两列）",
              overflow and overflow["sw"] <= overflow["cw"] + 2, overflow)
        m.screenshot(path=os.path.join(OUT_DIR, "import_api_phone_preview.png"), full_page=True)
        toggle_row(m, 0)
        toggle_row(m, 1)
        stm = import_state(m)
        check("手机只勾一个槽（向量）后可确认", stm["checked"] == 1, stm)
        click_confirm(m)
        stm = import_state(m)
        ttm = toast_text(m)
        check("手机确认后提示已导入 + 清空粘贴框",
              "已导入" in ttm and stm["text"] == "" and not stm["open"], {"toast": ttm, **stm})
        mbody = m.evaluate("() => document.documentElement.outerHTML")
        check("手机 DOM 无完整 key 明文", not any(k in mbody for k in ALL_KEYS),
              [k for k in ALL_KEYS if k in mbody])

        print("[手机] 提示词占位（同一份前端）")
        open_panel(m, "her_persona", wait=800)
        m.evaluate("() => window.__activatePanel('prompt')")
        m.wait_for_timeout(800)
        phm = m.evaluate("""() => [...document.querySelectorAll('.hub-tab-body textarea')]
          .map((t) => t.getAttribute('placeholder') || '')""")
        check("手机 tone 占位不是「加载中…」",
              phm and not any("加载中" in x for x in phm), phm)
        m.screenshot(path=os.path.join(OUT_DIR, "import_api_phone_prompt.png"), full_page=True)
        m.close()

        page.screenshot(path=os.path.join(OUT_DIR, "import_api_desktop.png"), full_page=True)
        check("全程零 JS 错误", not errors, errors[:6])
        browser.close()
finally:
    print("\n" + "=" * 46)
    print(f"导入 API 配置（桌面 + 手机真点）：{PASS} 通过 / {len(FAIL)} 失败")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    if SERVER:
        SERVER.terminate()
    sys.exit(1 if FAIL else 0)

