# -*- coding: utf-8 -*-
"""安卓 0.2.10 真机冒烟：导入 API 配置（MuMu + 机内真后端，CDP 直连 WebView）。

为什么要自己写 CDP 小客户端：Playwright 的 connect_over_cdp 会先调
Browser.setDownloadBehavior，WebView 不支持 browser 级 context 管理 → 直接报
「Browser context management is not supported」。这里只连 page target 的
ws 端点，用 Runtime.evaluate / Page.captureScreenshot 两件事。

前置（脚本外做）：
    adb forward tcp:9333 localabstract:webview_devtools_remote_<pid>
    应用已启动、WebView 已加载 mobile/index.html?api=live

做四件事（都不改用户已配的模型）：
  A 入口真点：设置 → 连接 → 模型，导入卡片在顶部、入口唯一。
  B 粘贴样例（假 key）→ 解析预览：三槽 + provider/model/url + key 脱敏；不确认、不落盘。
  B2 畸形 JSON → 中文错误。
  C 应用路径真跑：粘贴与设备当前「对话」槽一致的 provider/model/url（不带 key）→ 确认；
    断言 toast「已导入…重启后端生效」、粘贴框清空、config.json 三槽都在、chat 仍是原模型、
    api_key 因「留空=保持」没被动且仍是 keystore 封装；logcat / 配置文件里没有完整 key。
  E 手机提示词占位（修复②）不再是「加载中…」。

截图落 tools/output/android_p1/（WebView 截图 + adb 整屏截图各一份）。
退出码非 0 = 有失败项。
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

from websockets.sync.client import connect

CDP_LIST = "http://127.0.0.1:9333/json/list"
ADB = r"C:\Users\user\AppData\Local\Android\Sdk\platform-tools\adb.exe"
SERIAL = "127.0.0.1:16384"
PKG = "com.aigirl.shell"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output", "android_p1")

FAKE_KEY = "sk-import-smoke-AAAABBBBCCCC"
SAMPLE = {
    "models": {
        "chat": {"provider": "deepseek", "model": "deepseek-chat", "api_key": FAKE_KEY},
        "memory": {"provider": "glm", "model": "glm-4.5-flash", "api_key": FAKE_KEY + "2"},
        "embedding": {"provider": "glm", "model": "embedding-3", "api_key": FAKE_KEY + "3"},
    }
}

PASS, FAIL = 0, []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def adb(*args):
    return subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


class CDP:
    """最小 CDP 客户端：只发 Runtime/Page 两个域的方法。"""

    def __init__(self, ws_url):
        self.ws = connect(ws_url, max_size=None, open_timeout=20)
        self.seq = 0

    def call(self, method, **params):
        self.seq += 1
        mid = self.seq
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result") or {}

    def js(self, expr, timeout=10000):
        res = self.call("Runtime.evaluate", expression=expr, returnByValue=True,
                        awaitPromise=True, timeout=timeout)
        if res.get("exceptionDetails"):
            raise RuntimeError(f"JS 异常：{res['exceptionDetails']}")
        return (res.get("result") or {}).get("value")

    def png(self, path):
        res = self.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)
        with open(path, "wb") as f:
            f.write(base64.b64decode(res["data"]))
        return path

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


def adb_frame(name):
    path = os.path.join(OUT, name)
    with open(path, "wb") as f:
        subprocess.run([ADB, "-s", SERIAL, "exec-out", "screencap", "-p"], stdout=f, check=False)
    return path


def device_config():
    return adb("shell", "run-as", PKG, "cat", "files/config.json")


def set_text(cdp, text):
    """把文本塞进粘贴框（走原生 setter + input 事件，和用户手打等价）。"""
    expr = ("((t) => {"
            "const ta = document.querySelector('.import-text');"
            "const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;"
            "setter.call(ta, t);"
            "ta.dispatchEvent(new Event('input', { bubbles: true }));"
            "return ta.value.length;})(" + json.dumps(text) + ")")
    return cdp.js(expr)


def click_text(cdp, texts, starts_with=False):
    """按按钮文案点击（模拟用户真点；不用坐标，WebView 里坐标不可靠）。"""
    payload = json.dumps(texts)
    expr = f"""(() => {{
      const want = {payload};
      const btns = [...document.querySelectorAll('button')];
      const hit = btns.find((b) => {{
        const t = b.textContent.trim();
        return {'want.some((w) => t.startsWith(w))' if starts_with else 'want.includes(t)'};
      }});
      if (!hit) return false;
      hit.click();
      return true;
    }})()"""
    return cdp.js(expr)


def rows(cdp):
    return cdp.js("""(() => [...document.querySelectorAll('.import-body .import-tr')]
      .filter((r) => !r.classList.contains('import-th'))
      .map((r) => ({
        slot: (r.querySelector('select') || {}).value || '',
        checked: !!(r.querySelector('input[type=checkbox]') || {}).checked,
        provider: (r.children[1] || {}).textContent.trim(),
        model: (r.children[2] || {}).textContent.trim(),
        url: (r.children[3] || {}).textContent.trim(),
        key: (r.children[4] || {}).textContent.trim(),
      })))()""")


def panel_state(cdp):
    return cdp.js("""(() => {
      const d = window.Alpine.$data(document.querySelector('[x-data="modelPanel"]'));
      return { open: d.importOpen, text: d.importText, err: d.importError,
               n: (d.importPreview && d.importPreview.items || []).length,
               checked: d.importCheckedCount(),
               provider: d.provider, model: d.model };
    })()""")


def toasts(cdp):
    return cdp.js("""(() => [...document.querySelectorAll('#toast-root .toast span')]
      .map((e) => e.textContent).join('|'))()""")


def wait_toast(cdp, needle, timeout=10.0):
    """轮询 toast（真后端 + Chaquopy 冷启动时回执可能晚到几秒）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        t = toasts(cdp)
        if needle in t:
            return t
        time.sleep(0.4)
    return toasts(cdp)


def wait_panel_ready(cdp, timeout=20.0):
    """等后端 settings 快照到位（provider 有值），否则确认按钮点了也没人接。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            st = panel_state(cdp)
            if st.get("provider"):
                return True
        except Exception:  # noqa: BLE001  面板还没渲染出来
            pass
        time.sleep(0.5)
    return False


def main():
    os.makedirs(OUT, exist_ok=True)
    targets = json.load(urllib.request.urlopen(CDP_LIST, timeout=10))
    page = [t for t in targets if t.get("type") == "page"][0]
    print("PAGE:", page["url"])
    cdp = CDP(page["webSocketDebuggerUrl"])
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    time.sleep(1.0)
    adb_frame("030_launch.png")

    print("[A] 入口在「连接 → 模型」顶部且唯一")
    cdp.js("(() => { document.getElementById('hero-avatar').click(); return true; })()")
    time.sleep(0.4)
    cdp.js("""(() => { const it = document.querySelector('.nav-drawer-item[data-route="settings"]');
      if (it) it.click(); return !!it; })()""")
    time.sleep(0.9)
    cdp.js("(() => { window.__activatePanel('model'); return true; })()")
    time.sleep(1.4)
    entry = cdp.js("""(() => {
      const inner = document.getElementById('content-inner');
      const cards = inner ? [...inner.querySelectorAll('.card')] : [];
      return {
        cards: document.querySelectorAll('.import-card').length,
        first: cards.length ? cards[0].classList.contains('import-card') : false,
        btns: [...document.querySelectorAll('.import-card button')]
          .filter((b) => b.textContent.trim() === '导入 API 配置').length,
        file: document.querySelectorAll('.import-card input[type=file]').length,
        title: (document.querySelector('.content-title') || {}).textContent || '',
      };
    })()""")
    check("设置 → 连接 → 模型 面板已打开", entry["title"].strip() == "模型", entry["title"])
    check("导入卡片唯一且在面板顶部", entry["cards"] == 1 and entry["first"], entry)
    check("入口按钮唯一 + 带 .json 文件选择器", entry["btns"] == 1 and entry["file"] == 1, entry)
    check("面板等到后端 settings 快照（真后端已就绪）", wait_panel_ready(cdp), "20s 内没拿到 provider" )
    cdp.png(os.path.join(OUT, "031_model_top_webview.png"))
    adb_frame("031_model_top.png")

    print("[B] 粘贴样例 → 预览三槽（预览不写盘）")
    before = device_config()
    click_text(cdp, ["导入 API 配置"])
    time.sleep(0.5)
    set_text(cdp, json.dumps(SAMPLE, ensure_ascii=False))
    time.sleep(0.2)
    click_text(cdp, ["解析预览", "解析中…"], starts_with=True)
    time.sleep(1.6)
    rr = rows(cdp)
    check("真后端解析出三槽", [r["slot"] for r in rr] == ["chat", "memory", "embedding"], rr)
    check("三槽 provider / model 正确",
          [r["provider"] for r in rr] == ["deepseek", "glm", "glm"]
          and [r["model"] for r in rr] == ["deepseek-chat", "glm-4.5-flash", "embedding-3"], rr)
    keys = [FAKE_KEY, FAKE_KEY + "2", FAKE_KEY + "3"]
    check("key 只显示前缀 + 后四位（三项各自脱敏）",
          all(r["key"].startswith(k[:3]) and r["key"].endswith(k[-4:]) and "…" in r["key"]
              for r, k in zip(rr, keys)),
          [r["key"] for r in rr])
    html = cdp.js("(() => document.documentElement.outerHTML)()")
    check("WebView DOM 无完整 key 明文",
          FAKE_KEY not in html and (FAKE_KEY + "2") not in html and (FAKE_KEY + "3") not in html, "命中")
    check("预览不落盘（config.json 未变）", before.strip() == device_config().strip(), "预览阶段配置就变了")
    # 预览表在首屏之外：滚到表格再截（WebView 的 captureBeyondViewport 不跨滚动区）
    cdp.js("""(() => { const t = document.querySelector('.import-table');
      if (t) t.scrollIntoView({ block: 'center' }); return !!t; })()""")
    time.sleep(0.6)
    cdp.png(os.path.join(OUT, "032_preview.png"))
    adb_frame("032_preview_frame.png")

    print("[B2] 畸形 JSON → 中文错误")
    set_text(cdp, '{"provider": "x", }')
    time.sleep(0.15)
    click_text(cdp, ["解析预览", "解析中…"], starts_with=True)
    time.sleep(1.2)
    err = cdp.js("(() => (document.querySelector('.import-error') || {}).textContent || '')()")
    check("畸形 JSON 给中文可读错误（界面不崩）", "JSON" in err and "格式" in err, err)
    cdp.png(os.path.join(OUT, "033_error.png"))

    print("[C] 应用路径：对话槽写回同值（api_key 留空=保持）")
    cfg_before = json.loads(before)
    chat_now = (cfg_before.get("models") or {}).get("chat") or {}
    same = {"chat": {"provider": chat_now.get("provider", "openai"),
                     "model": chat_now.get("model", ""),
                     "url": chat_now.get("url", "")}}
    cdp.js("(() => { document.getElementById('toast-root')?.replaceChildren(); return true; })()")
    set_text(cdp, json.dumps(same, ensure_ascii=False))
    time.sleep(0.15)
    click_text(cdp, ["解析预览", "解析中…"], starts_with=True)
    time.sleep(1.5)
    st = panel_state(cdp)
    check("同值样例识别为 1 项并默认落「对话」", st["n"] == 1 and st["checked"] == 1, st)
    click_text(cdp, ["确认导入"], starts_with=True)
    tt = wait_toast(cdp, "已导入", timeout=12)
    done = panel_state(cdp)
    check("真后端确认后提示「已导入 … 重启后端生效」", "已导入" in tt and "重启后端" in tt, tt)
    check("导入区收起 + 粘贴框清空", (not done["open"]) and done["text"] == "" and done["err"] == "", done)
    check("对话槽仍是原模型（写回同值）",
          done["provider"] == chat_now.get("provider") and done["model"] == chat_now.get("model"), done)
    cdp.png(os.path.join(OUT, "034_applied.png"))
    adb_frame("034_applied_frame.png")

    after = json.loads(device_config())
    m_after = after.get("models") or {}
    m_before = cfg_before.get("models") or {}
    check("config.json 三槽都在（没被整段覆盖）",
          all(t in m_after for t in ("chat", "memory", "embedding")), list(m_after.keys()))
    check("chat.api_key 仍在（留空=保持，没被清空）",
          bool((m_after.get("chat") or {}).get("api_key")), "chat.api_key 丢了")
    check("未选槽 memory / embedding 原值未变",
          (m_after.get("memory") or {}).get("model") == (m_before.get("memory") or {}).get("model")
          and (m_after.get("embedding") or {}).get("model") == (m_before.get("embedding") or {}).get("model"),
          "未选槽被改")

    print("[D] 无明文泄漏")
    log = adb("logcat", "-d", "-t", "3000")
    check("logcat 里没有样例完整 key", FAKE_KEY not in log, "日志泄了 key")
    raw_cfg = device_config()
    check("config.json 里没有样例完整 key", FAKE_KEY not in raw_cfg, "配置落了明文")
    check("chat.api_key 仍是 keystore 封装（非明文）",
          "keystore:" in ((m_after.get("chat") or {}).get("api_key") or ""), "不是 keystore 封装")

    print("[E] 修复②：手机提示词占位")
    cdp.js("(() => { window.__activatePanel('her_persona'); return true; })()")
    time.sleep(0.7)
    cdp.js("(() => { window.__activatePanel('prompt'); return true; })()")
    time.sleep(1.2)
    ph = cdp.js("""(() => [...document.querySelectorAll('#content-inner textarea')]
      .map((t) => t.getAttribute('placeholder') || ''))()""")
    check("手机 tone 占位 =「留空 = 用当前预设自带的语气」",
          any("用当前预设自带的语气" in x for x in ph), ph)
    check("没有任何 textarea 还写「加载中…」", not any("加载中" in x for x in ph), ph)
    cdp.png(os.path.join(OUT, "035_prompt_phone_webview.png"))
    adb_frame("035_prompt_phone_frame.png")
    cdp.close()


try:
    main()
except Exception:  # noqa: BLE001  冒烟：异常也算失败项，别被 finally 吞掉
    import traceback
    traceback.print_exc()
    FAIL.append("脚本异常中断（见上方 traceback）")
finally:
    print("\n" + "=" * 46)
    print(f"安卓 0.2.10 导入 API 配置真机冒烟：{PASS} 通过 / {len(FAIL)} 失败")
    for f in FAIL:
        print("  -", f)
    sys.exit(1 if FAIL else 0)


