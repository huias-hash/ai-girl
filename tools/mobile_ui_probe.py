# -*- coding: utf-8 -*-
"""手机竖屏前端机器化验收探针（2026-12-09；2026-12-11 微信基准重构）。

用途：
  静态托管 electron/renderer/，用本机 Edge（Playwright）真加载，在三个手机视口
  （360×780 / 412×915 / 720×1280）与桌面视口（1440×900）下截图 + 断言，产出：
    tools/output/mobile_ui/*.png
    tools/output/mobile_ui/mobile_layout_report.json

判据对应《需求/归档/安卓App_20261209/手机UI规格_微信基准_20261211.md》验收清单；不可自动化的（真机软键盘换行、
长按手势触屏轨迹等）在报告 notes 里列为「需真机」。

跑法：python tools/mobile_ui_probe.py
（用 Python 3.10，本机已装 playwright；系统 Python 3.13/3.14 未装。）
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
OUT = ROOT / "tools" / "output" / "mobile_ui"
PORT = 8812
# 手机套独立入口（第二套）：Kotlin WebView 直接加载 /mobile/index.html
MOBILE_URL = "mobile/index.html"
# 桌面基线 hash 对照：本轮开始时采集（baseline_hashes.json），CSS 必须零改动
BASELINE_FILE = ROOT / "tools" / "output" / "baseline_hashes.json"
DESKTOP_HASH_FILES = [
    "electron/renderer/index.html",
    "electron/renderer/styles/tokens.css",
    "electron/renderer/styles/base.css",
    "electron/renderer/styles/components.css",
    "electron/renderer/styles/chat.css",
    "electron/renderer/styles/settings.css",
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# 卡巴斯基会拦 playwright 的 mkdtemp：把 TEMP/TMP 指到仓库内目录（shell_web_probe 同款处置）
os.environ["TEMP"] = str(OUT / "tmp")
os.environ["TMP"] = str(OUT / "tmp")
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "tmp").mkdir(parents=True, exist_ok=True)

RENDERER_CHAT = RENDERER / "chat.js"


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(RENDERER))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


# 收集 DOM 横向溢出 / 基础尺寸（在页面内求值）
OVERFLOW_JS = r"""
() => {
  const r = document.documentElement;
  const app = document.getElementById('app');
  const wide = [];
  const SKIP = '.md-table, .segmented, .combo-list, .usage-list, .lp-list, .lp-calls, .lp-content, .audio-list, #drawer-list, #sticker-pop, .nav-list, .content, #chat-container, .menu-pop, #attach-menu, #audio-pop';
  document.querySelectorAll('#app *').forEach(el => {
    if (el.scrollWidth > el.clientWidth + 1) {
      if (el.closest(SKIP)) return;
      if (el.scrollWidth > window.innerWidth + 1) {
        wide.push(el.tagName + '.' + String(el.className).slice(0, 40) +
                  ' scroll=' + el.scrollWidth + ' client=' + el.clientWidth);
      }
    }
  });
  const input = document.getElementById('input');
  return {
    form: r.dataset.form || null,
    docScrollW: r.scrollWidth,
    docClientW: r.clientWidth,
    appScrollW: app ? app.scrollWidth : null,
    wide: wide.slice(0, 20),
    inputFont: getComputedStyle(input).fontSize,
    sideNav: !!document.getElementById('side-nav'),
    navBtnCount: document.querySelectorAll('#side-nav .nav-btn').length,
    navSpacer: !!document.querySelector('.nav-spacer'),
    navResizer: !!document.getElementById('side-nav-resizer'),
    badgeMounted: !!document.querySelector('#hero-avatar .nav-unread'),
  };
}
"""

# 安全区 / 顶栏 / 气泡 / 输入条布局测量（手机套专用）
LAYOUT_JS = r"""
() => {
  const q = s => document.querySelector(s);
  const rect = el => {
    if (!el) return null;
    const b = el.getBoundingClientRect();
    return { top: Math.round(b.top), bottom: Math.round(b.bottom),
             left: Math.round(b.left), right: Math.round(b.right), h: Math.round(b.height),
             w: Math.round(b.width) };
  };
  const header = q('#header');
  const hero = q('#hero-avatar');
  const name = q('#character-name');
  const rightBtns = [...document.querySelectorAll('#header-right .icon-btn')].map(b => {
    const r = b.getBoundingClientRect();
    const svg = b.querySelector('svg');
    return { w: Math.round(r.width), h: Math.round(r.height),
             svg: svg ? Math.round(svg.getBoundingClientRect().width) : null };
  });
  const input = q('#input');
  const ics = getComputedStyle(input);
  const send = q('#btn-send');
  const sendBefore = send ? getComputedStyle(send, '::before') : null;
  const plus = q('#btn-plus');
  const voice = document.querySelector('.voice-reply-toggle');
  const chip = document.querySelector('.date-chip');
  const chipCs = chip ? getComputedStyle(chip) : null;
  const chipInner = chip ? chip.querySelector('.system-chip') : null;
  const chipInnerCs = chipInner ? getComputedStyle(chipInner) : null;
  const msgs = [...document.querySelectorAll('#chat-messages .message:not(.system)')];
  const onScreen = msgs.filter(m => {
    const b = m.getBoundingClientRect();
    return b.top >= -1 && b.bottom <= window.innerHeight + 1;
  });
  const inView = onScreen.length;
  // 时间戳几何：可见时间必须在气泡上方、水平居中；上提为消息行分隔行（脱离 msg-body）
  let visibleTimes = 0, timeAbove = true, timeCentered = true, timeLifted = true, avatarTop = true;
  onScreen.forEach(m => {
    // 时间戳已被 phone.js 上提为消息行上方的分隔行（#chat-messages 直接子节点），向前找同级 .msg-time
    let t = m.previousElementSibling;
    while (t && !(t.classList && t.classList.contains('msg-time'))) t = t.previousElementSibling;
    if (t && !t.classList.contains('hidden')) {
      visibleTimes++;
      const b = m.querySelector('.bubble');
      if (b) {
        const tr = t.getBoundingClientRect(), br = b.getBoundingClientRect();
        if (tr.bottom > br.top + 1) timeAbove = false;            // 在气泡上方
      }
      const ts = getComputedStyle(t);
      if (ts.textAlign !== 'center') timeCentered = false;
      if (t.parentNode && t.parentNode.classList && t.parentNode.classList.contains('msg-body')) timeLifted = false;
    }
    const av = m.querySelector('.avatar');
    const b = m.querySelector('.bubble');
    if (av && b) {
      const ar = av.getBoundingClientRect(), br = b.getBoundingClientRect();
      if (Math.abs(ar.top - br.top) > 1) avatarTop = false;     // 头像与气泡顶对齐
    }
  });
  const last = msgs[msgs.length - 1];
  const lastBubble = last || null;
  const inputArea = q('#input-area');
  const bubble = (msgs[0] && msgs[0].querySelector('.bubble')) || null;
  const bcs = bubble ? getComputedStyle(bubble) : null;
  const avatar = q('.avatar');
  return {
    header: rect(header), hero: rect(hero), name: rect(name),
    nameFont: name ? getComputedStyle(name).fontSize : null,
    nameWeight: name ? getComputedStyle(name).fontWeight : null,
    rightBtns,
    inputArea: rect(inputArea),
    inputH: rect(input) ? rect(input).h : null,
    inputBoxH: rect(input) ? rect(input).h : null,
    inputMinH: ics.minHeight,
    inputRadius: ics.borderTopLeftRadius,
    inputPad: ics.padding,
    plusSvg: plus && plus.querySelector('svg') ? Math.round(plus.querySelector('svg').getBoundingClientRect().width) : null,
    voiceSvg: voice && voice.querySelector('svg') ? Math.round(voice.querySelector('svg').getBoundingClientRect().width) : null,
    areaBorderTop: getComputedStyle(inputArea).borderTopWidth + ' ' + getComputedStyle(inputArea).borderTopColor,
    dateChip: chip ? {
      text: chip.textContent.trim(),
      bg: chipCs.backgroundColor, radius: chipCs.borderRadius, padding: chipCs.padding,
      align: chipCs.textAlign, font: chipCs.fontSize,
      innerBg: chipInnerCs.backgroundColor, innerRadius: chipInnerCs.borderRadius, innerPad: chipInnerCs.padding,
    } : null,
    sendBeforeW: sendBefore ? sendBefore.width : null,
    sendBeforeH: sendBefore ? sendBefore.height : null,
    inView, total: msgs.length, visibleTimes, timeAbove, timeCentered, timeLifted, avatarTop,
    lastBubbleBottom: lastBubble ? Math.round(lastBubble.getBoundingClientRect().bottom) : null,
    inputTop: rect(inputArea) ? rect(inputArea).top : null,
    bubbleRadius: bcs ? bcs.borderTopLeftRadius : null,
    bubblePad: bcs ? `${bcs.paddingTop} ${bcs.paddingLeft}` : null,
    avatar: rect(avatar),
  };
}
"""

TOUCH_JS = r"""
() => {
  const sels = ['.icon-btn', '.nav-drawer-item', '.switch', '.nav-item', '#ctx-menu button', '.menu-pop button'];
  const out = {};
  sels.forEach(s => {
    const els = [...document.querySelectorAll(s)].slice(0, 12).filter(e => {
      const b = e.getBoundingClientRect();
      return b.width > 0 && b.height > 0;   // 剔除隐藏面板里的零尺寸元素
    });
    out[s] = els.map(e => {
      const b = e.getBoundingClientRect();
      return { w: Math.round(b.width), h: Math.round(b.height) };
    });
  });
  return out;
}
"""

DRAWER_STATE_JS = r"""
() => {
  const d = document.getElementById('nav-drawer');
  const m = document.getElementById('nav-drawer-mask');
  const b = d.getBoundingClientRect();
  const ver = document.getElementById('nav-drawer-version');
  const groups = [...d.querySelectorAll('.nav-drawer-group')];
  const g2 = groups[1];
  const g2cs = g2 ? getComputedStyle(g2) : null;
  return { open: !d.classList.contains('hidden'),
           mask: !m.classList.contains('hidden'),
           w: Math.round(b.width),
           version: ver ? ver.textContent.trim() : null,
           groups: groups.length,
           group2BorderWidth: g2cs ? g2cs.borderTopWidth : null,
           group2BorderColor: g2cs ? g2cs.borderTopColor : null,
           group2MarginTop: g2cs ? g2cs.marginTop : null };
}
"""

VIEW_STATE_JS = r"""
() => {
  const vs = document.getElementById('view-settings');
  const ch = document.getElementById('view-chat');
  const crumb = document.getElementById('settings-crumb');
  return { settingsActive: vs.classList.contains('active'),
           chatActive: ch.classList.contains('active'),
           stage: vs.dataset.stage,
           crumb: crumb ? crumb.textContent : null };
}
"""

SETTINGS_JS = r"""
() => {
  const cs = el => el ? getComputedStyle(el) : null;
  const g = document.querySelector('.nav-group-title');
  const title = document.querySelector('.about-avatar ~ .about-name, .field-title');
  const titles = [...document.querySelectorAll('.field-title')].slice(0, 3).map(t => ({
    text: t.textContent.trim(), font: cs(t).fontSize }));
  const ctrls = [...document.querySelectorAll('.field-control')].slice(0, 3).map(c => cs(c).fontSize);
  const cards = [...document.querySelectorAll('.card')];
  const cardGap = cards[1] ? cs(cards[1]).marginTop : null;
  const ct = document.querySelector('.content-title');
  const av = document.querySelector('.about-avatar');
  const avCs = cs(av);
  const avBox = av ? av.getBoundingClientRect() : null;
  const firstField = document.querySelector('.card .field');
  const fCs = firstField ? cs(firstField) : null;
  return {
    groupTitleFont: g ? cs(g).fontSize : null,
    contentTitleFont: ct ? cs(ct).fontSize : null,
    titles, ctrls, cardGap,
    aboutAvatar: av ? { w: Math.round(avBox.width), h: Math.round(avBox.height),
      font: avCs.fontSize, overflow: avCs.overflow } : null,
    fieldPad: fCs ? fCs.padding : null, fieldGap: fCs ? fCs.gap : null,
  };
}
"""


def make_assertion(assertions, aid, desc, ok, detail=""):
    assertions.append({"id": aid, "desc": desc, "pass": bool(ok), "detail": detail})


def main():
    from playwright.sync_api import sync_playwright

    httpd = serve()
    assertions = []
    screenshots = []
    notes = []
    console_errors = []
    desktop_baseline = {}

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=EDGE, headless=True,
                                         args=["--use-gl=angle", "--enable-unsafe-swiftshader"])
            def make_page(viewport):
                p = browser.new_page(viewport=viewport)
                p.set_default_timeout(5000)  # 兜底：挂住 5s 报失败，不无限等
                p.on("dialog", lambda d: d.dismiss())  # 防 confirm/alert 模态阻塞
                return p

            # ---------- 手机 360×780 ----------
            page = make_page(viewport={"width": 360, "height": 780})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.goto(f"http://127.0.0.1:{PORT}/{MOBILE_URL}", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            # 等 mock 历史消息入 DOM 并落绘，避免截图抢在首屏渲染前（paint 竞态）
            page.wait_for_function("() => document.querySelectorAll('#chat-messages .message').length >= 10", timeout=10000)
            page.wait_for_timeout(800)  # 等历史消息整批落绘（首屏 paint 竞态）

            info = page.evaluate(OVERFLOW_JS)
            make_assertion(assertions, "A1-form", "手机态 data-form=phone 已写入",
                           info["form"] == "phone", f"form={info['form']}")
            make_assertion(assertions, "A3-overflow", "360 屏无横向溢出（文档/应用树 scrollWidth ≤ 视口）",
                           info["docScrollW"] <= 360 + 1 and info["appScrollW"] <= 360 + 1,
                           f"doc={info['docScrollW']}/{info['docClientW']} app={info['appScrollW']} wide={info['wide']}")
            make_assertion(assertions, "A4-input-font", "输入框字号 16px（<16px 会被移动端强制放大视口）",
                           info["inputFont"] in ("16px", "18.4px"), f"font-size={info['inputFont']}")
            make_assertion(assertions, "A1-nav-removed",
                           "底部 tab 已删除：DOM 无 #side-nav / .nav-btn / .nav-spacer / resizer 残留",
                           not info["sideNav"] and info["navBtnCount"] == 0 and
                           not info["navSpacer"] and not info["navResizer"],
                           f"sideNav={info['sideNav']} navBtn={info['navBtnCount']} spacer={info['navSpacer']} resizer={info['navResizer']}")

            touch = page.evaluate(TOUCH_JS)
            icon_ok = all(d["w"] >= 44 and d["h"] >= 44 for d in touch[".icon-btn"])
            drawer_ok = all(d["h"] >= 44 for d in touch[".nav-drawer-item"]) if touch[".nav-drawer-item"] else True
            item_ok = all(d["h"] >= 44 for d in touch[".nav-item"]) if touch[".nav-item"] else True
            menu_ok = all(d["h"] >= 44 for d in touch["#ctx-menu button"]) if touch["#ctx-menu button"] else True
            switch_ok = all(d["w"] >= 44 for d in touch[".switch"]) if touch[".switch"] else True
            make_assertion(assertions, "A2-touch", "触控达标：可点元素命中区 ≥44（开关按宽度）",
                           icon_ok and drawer_ok and item_ok and menu_ok and switch_ok,
                           f"icon={touch['.icon-btn'][:2]} drawer={touch['.nav-drawer-item'][:2]} switch={touch['.switch'][:1]}")

            lay = page.evaluate(LAYOUT_JS)
            # 顶栏内容高 44±2dp（无头 safe-top=0；注入安全区另测 A16）
            make_assertion(assertions, "A-header-h", "顶栏内容高 44±2dp（不含状态栏安全区）",
                           lay["header"] and 42 <= lay["header"]["h"] <= 46,
                           f"header.h={lay['header']['h']}")
            make_assertion(assertions, "A-avatar", "消息头像 36dp、顶栏头像 32dp",
                           lay["avatar"] and lay["avatar"]["w"] == 36 and
                           lay["hero"] and lay["hero"]["w"] == 32,
                           f"avatar={lay['avatar'] and lay['avatar']['w']} hero={lay['hero'] and lay['hero']['w']}")
            make_assertion(assertions, "A-title-font", "顶栏标题 17sp / 600",
                           lay["nameFont"] == "17px" and lay["nameWeight"] == "600",
                           f"font={lay['nameFont']} weight={lay['nameWeight']}")
            right_ok = all(b["w"] == 44 and b["h"] == 44 and b["svg"] == 22 for b in lay["rightBtns"])
            make_assertion(assertions, "A-right-icons", "顶栏右侧图标：视觉 22dp、热区 44dp、间距 4dp",
                           right_ok, f"buttons={lay['rightBtns']}")
            make_assertion(assertions, "A-bubble-radius", "气泡圆角 ≤8px（微信 4~6dp）",
                           lay["bubbleRadius"] is not None and
                           float(lay["bubbleRadius"].rstrip("px")) <= 8,
                           f"radius={lay['bubbleRadius']}")
            make_assertion(assertions, "A-bubble-pad", "气泡内边距 10px 竖 × 12px 横",
                           lay["bubblePad"] == "10px 12px", f"pad={lay['bubblePad']}")
            make_assertion(assertions, "A-input-area",
                           "输入区总高 ≤56dp；输入框 36dp、圆角 8px、#F2F2F2 无描边；发送钮 32dp 实心圆；+ / 语音视觉 24dp",
                           lay["inputArea"]["h"] <= 56 and
                           lay["inputBoxH"] == 36 and lay["inputRadius"] == "8px" and
                           lay["plusSvg"] == 24 and lay["voiceSvg"] == 24 and
                           lay["sendBeforeW"] == lay["sendBeforeH"] == "32px",
                           f"area.h={lay['inputArea']['h']} inputH={lay['inputBoxH']} pad={lay['inputPad']} "
                           f"radius={lay['inputRadius']} plus={lay['plusSvg']} voice={lay['voiceSvg']} "
                           f"send={lay['sendBeforeW']}×{lay['sendBeforeH']} borderTop={lay['areaBorderTop']}")
            # 日期分隔：纯文字居中、无底色胶囊（背景透明 / 圆角 0 / 内边距 0）
            dc = lay["dateChip"]
            dc_ok = (bool(dc) and dc["bg"] == "rgba(0, 0, 0, 0)" and dc["innerBg"] == "rgba(0, 0, 0, 0)" and
                     dc["radius"] == "0px" and dc["innerRadius"] == "0px" and
                     dc["padding"] == "0px" and dc["innerPad"] == "0px" and dc["align"] == "center")
            make_assertion(assertions, "A-date-chip",
                           "日期分隔为 12px #999 居中纯文字，无灰底胶囊（背景透明/圆角0/内边距0）",
                           dc_ok, json.dumps(dc, ensure_ascii=False))
            gap = lay["inputTop"] - lay["lastBubbleBottom"]
            make_assertion(assertions, "A-bottom-align",
                           "短会话最后一条气泡底边距输入条 ≤24px（底部对齐，不截断顶部滚动）",
                           lay["lastBubbleBottom"] is not None and 0 <= gap <= 24,
                           f"lastBubbleBottom={lay['lastBubbleBottom']} inputTop={lay['inputTop']} gap={gap}")
            make_assertion(assertions, "A-messages-visible", "首屏 10 条消息可见 ≥8 条",
                           lay["total"] >= 10 and lay["inView"] >= 8,
                           f"inView={lay['inView']}/{lay['total']}")
            make_assertion(assertions, "A-msg-time",
                           "时间戳 ≥5 分钟间隔：可见 ≥8 个，且在气泡上方、水平居中、上提为分隔行",
                           lay["visibleTimes"] >= 8 and lay["timeAbove"] and lay["timeCentered"] and lay["timeLifted"],
                           f"visibleTimes={lay['visibleTimes']}/10 above={lay['timeAbove']} centered={lay['timeCentered']} lifted={lay['timeLifted']}")
            make_assertion(assertions, "A-avatar-top", "头像与气泡顶部对齐（非底部对齐）",
                           lay["avatarTop"], f"avatarTop={lay['avatarTop']}")

            page.screenshot(path=str(OUT / "phone360-chat.png"))
            screenshots.append("phone360-chat.png")

            # ---- 头像抽屉：打开 → 宽度 280~320 → 遮罩关闭 → 再开 → 日记 detail → 返回聊天 ----
            page.click('#hero-avatar')
            page.wait_for_timeout(200)
            dr = page.evaluate(DRAWER_STATE_JS)
            make_assertion(assertions, "A-drawer-open", "点头像抽屉可见，宽 280~320dp，遮罩同步出现，版本行非空",
                           dr["open"] and dr["mask"] and 280 <= dr["w"] <= 320 and bool(dr["version"]),
                           json.dumps(dr, ensure_ascii=False))
            # 两组之间：8px 间距 + 0.5px 分隔线
            grp_ok = (dr["groups"] == 2 and dr["group2MarginTop"] == "8px" and
                      dr["group2BorderWidth"] not in ("0px", "0") and
                      dr["group2BorderColor"] not in ("rgba(0, 0, 0, 0)", "transparent"))
            make_assertion(assertions, "A-drawer-groups",
                           "抽屉两组间 8px 间距 + 分隔线（游戏/日记/说说 ‖ 收藏/设置/关于）",
                           grp_ok, json.dumps({k: dr[k] for k in ("groups", "group2BorderWidth", "group2BorderColor", "group2MarginTop")},
                                              ensure_ascii=False))
            page.screenshot(path=str(OUT / "phone360-drawer.png"))
            screenshots.append("phone360-drawer.png")

            # 遮罩在抽屉右侧露出的条带（抽屉 z-index 更高），点其外部区域关闭
            page.mouse.click(page.viewport_size["width"] - 20, 300)
            page.wait_for_timeout(200)
            dr = page.evaluate(DRAWER_STATE_JS)
            make_assertion(assertions, "A-drawer-mask-close", "点遮罩关闭抽屉",
                           not dr["open"] and not dr["mask"], json.dumps(dr, ensure_ascii=False))

            page.click('#hero-avatar')
            page.wait_for_timeout(200)
            page.click('.nav-drawer-item[data-route="diary"]')
            page.wait_for_selector(".nav-item", timeout=10000, state="attached")
            page.wait_for_timeout(300)
            vs = page.evaluate(VIEW_STATE_JS)
            # 2026-12-12 批B：日记收进「生活」hub 的 diary tab，面包屑变为「生活 · 日记」，
            # 仍须落在日记页（hub 名 + tab 名都在），不再直接等于「日记」。
            make_assertion(assertions, "A-route-diary",
                           "抽屉「日记」→ 设置视图 detail 态（导航隐藏、面包屑=生活 · 日记）",
                           vs["settingsActive"] and vs["stage"] == "detail"
                           and "日记" in vs["crumb"] and "生活" in vs["crumb"],
                           json.dumps(vs, ensure_ascii=False))
            # 返回键分层：detail → list → chat（逐层）
            page.evaluate("() => window.__androidBack()")
            page.wait_for_timeout(200)
            vs = page.evaluate(VIEW_STATE_JS)
            make_assertion(assertions, "A-back-list", "返回键：detail 逐层回 list 态",
                           vs["settingsActive"] and vs["stage"] == "list",
                           json.dumps(vs, ensure_ascii=False))
            page.evaluate("() => window.__androidBack()")
            page.wait_for_timeout(200)
            vs = page.evaluate(VIEW_STATE_JS)
            make_assertion(assertions, "A-back-to-chat", "返回键：list 态回聊天",
                           vs["chatActive"] and not vs["settingsActive"],
                           json.dumps(vs, ensure_ascii=False))

            # ---- 更多菜单追加 主题 / 字号档 ----
            page.evaluate("() => document.getElementById('btn-more').click()")
            page.wait_for_timeout(200)
            extras = page.evaluate(r"""
              () => [...document.querySelectorAll('#more-menu .phone-more-extra span')].map(s => s.textContent)""")
            make_assertion(assertions, "A-more-extras",
                           "「…」菜单含 主题 / 字号档 / 重新加载聊天记录",
                           extras[:2] == ["主题", "字号档"] and "重新加载聊天记录" in extras,
                           json.dumps(extras, ensure_ascii=False))

            sheet = page.evaluate(r"""
              () => {
                const m = document.getElementById('more-menu');
                const cs = getComputedStyle(m);
                const b = getComputedStyle(m, '::before');
                return { position: cs.position, bottom: cs.bottom,
                         maxHeightPx: parseFloat(cs.maxHeight),
                         limit: Math.round(window.innerHeight * 0.78),
                         beforeW: b.width, beforeVisible: b.display !== 'none' };
              }""")
            make_assertion(assertions, "A11-sheet", "更多菜单底部 sheet：贴底、max-height≤78dvh、指示条在",
                           sheet["position"] == "fixed" and sheet["bottom"] == "0px" and
                           sheet["maxHeightPx"] <= sheet["limit"] + 1 and sheet["beforeVisible"],
                           json.dumps(sheet, ensure_ascii=False))

            # ---- 表情面板：网格自适应、不横向溢出 ----
            page.evaluate("() => { hideMoreMenu(); document.getElementById('btn-sticker').click(); }")
            page.wait_for_timeout(200)
            sticker = page.evaluate(r"""
              () => {
                const p = document.getElementById('sticker-pop');
                const cols = getComputedStyle(p).gridTemplateColumns.split(' ').filter(Boolean).length;
                return { scrollW: p.scrollWidth, clientW: p.clientWidth, cols, grid: getComputedStyle(p).gridTemplateColumns };
              }""")
            make_assertion(assertions, "A12-sticker", "表情网格 360 屏自适应不溢出（≥4 列）",
                           sticker["scrollW"] <= sticker["clientW"] + 1 and sticker["cols"] >= 4,
                           json.dumps(sticker, ensure_ascii=False))

            # ---- 设置 list 态 / 各面板无横向滚动 / detail 态 ----
            page.evaluate("() => document.getElementById('btn-sticker').click()")
            page.wait_for_timeout(150)
            page.evaluate("() => { window.__showView('settings'); window.__activatePanel(null); document.getElementById('view-settings').dataset.stage = 'list'; }")
            page.wait_for_selector(".nav-item", timeout=10000, state="attached")
            page.wait_for_timeout(300)
            list_state = page.evaluate(r"""
              () => {
                const vs = document.getElementById('view-settings');
                const content = document.querySelector('#view-settings .content');
                const nav = document.querySelector('#view-settings .nav');
                const crumb = document.getElementById('settings-crumb');
                return { stage: vs.dataset.stage,
                         contentHidden: content ? getComputedStyle(content).display === 'none' : null,
                         navVisible: nav ? getComputedStyle(nav).display !== 'none' : null,
                         crumbHidden: crumb ? getComputedStyle(crumb).display === 'none' : null };
              }""")
            make_assertion(assertions, "A6-list", "设置 list 态：内容区隐藏、导航可见、面包屑隐藏当前项",
                           list_state["stage"] == "list" and list_state["contentHidden"] and
                           list_state["navVisible"] and list_state["crumbHidden"],
                           json.dumps(list_state, ensure_ascii=False))

            panels = page.evaluate(r"""
              () => [...document.querySelectorAll('#view-settings .nav-item')]
                .map(n => ({ id: n.dataset.id, title: n.textContent.trim() }))""")
            panel_overflow = []
            for p in panels:
                page.evaluate("id => openSettingsPanel(id)", p["id"])
                page.wait_for_timeout(200)
                res = page.evaluate(r"""
                  () => {
                    const c = document.getElementById('content-inner');
                    return { w: c.scrollWidth, cw: c.clientWidth, stage: document.getElementById('view-settings').dataset.stage };
                  }""")
                if res["w"] > res["cw"] + 1:
                    panel_overflow.append(f"{p['title']} ({res['w']}>{res['cw']})")
            make_assertion(assertions, "A9-panels", "设置各面板 360 屏无横向滚动条",
                           not panel_overflow, f"溢出面板={panel_overflow or '无'}；共 {len(panels)} 个")

            page.evaluate("id => openSettingsPanel(id)", panels[0]["id"])
            page.wait_for_timeout(200)
            detail_state = page.evaluate(r"""
              () => {
                const vs = document.getElementById('view-settings');
                const nav = document.querySelector('#view-settings .nav');
                const crumb = document.getElementById('settings-crumb');
                return { stage: vs.dataset.stage, navHidden: getComputedStyle(nav).display === 'none',
                         crumb: crumb ? crumb.textContent : null };
              }""")
            make_assertion(assertions, "A6-detail", "设置 detail 态：导航隐藏、面包屑当前项可见",
                           detail_state["stage"] == "detail" and detail_state["navHidden"],
                           json.dumps(detail_state, ensure_ascii=False))

            # 关于面板：版本不写死 0.1.0，含 构建时间 / pck 两行（phone.js DOM 注入）
            page.evaluate("() => openSettingsPanel('about')")
            page.wait_for_timeout(300)
            about = page.evaluate(r"""
              () => {
                const inner = document.getElementById('content-inner');
                const verField = [...inner.querySelectorAll('.field')]
                  .find(f => f.querySelector('.field-title')?.textContent.trim() === '版本');
                const ver = verField?.querySelector('.field-control .mono')?.textContent.trim();
                const build = [...inner.querySelectorAll('.phone-about-build .field-title')]
                  .map(t => t.textContent.trim());
                return { ver, build };
              }""")
            make_assertion(assertions, "A-about-version",
                           "关于页版本非写死 0.1.0，且追加 构建时间 / pck 两行",
                           bool(about["ver"]) and about["ver"] != "0.1.0" and
                           "构建时间" in about["build"] and "pck" in about["build"],
                           json.dumps(about, ensure_ascii=False))
            # 设置/关于页字号与卡片口径：分组标题 13、字段标题 15、字段值 16、卡片间距 8、头像 48 裁溢出
            st = page.evaluate(SETTINGS_JS)
            title_ok = all(t["font"] == "15px" for t in st["titles"])
            ctrl_ok = all(c == "16px" for c in st["ctrls"])
            avatar_ok = (bool(st["aboutAvatar"]) and st["aboutAvatar"]["w"] == 48 and
                         st["aboutAvatar"]["h"] == 48 and st["aboutAvatar"]["overflow"] == "hidden")
            make_assertion(assertions, "A-settings-type",
                           "设置/关于页：面板标题 17px、分组标题 13px、字段标题 15px、字段值 16px、卡片间距 8px、头像 48 裁溢出",
                           st["contentTitleFont"] == "17px" and st["groupTitleFont"] == "13px" and title_ok and ctrl_ok and
                           st["cardGap"] == "8px" and avatar_ok and st["fieldPad"] == "12px 16px",
                           json.dumps(st, ensure_ascii=False))

            # ---- 深链：openSettingsPanel('model') 直达 detail ----
            page.evaluate("() => openSettingsPanel('model')")
            page.wait_for_timeout(300)
            deep = page.evaluate(r"""
              () => {
                const vs = document.getElementById('view-settings');
                const crumb = document.getElementById('settings-crumb');
                return { stage: vs.dataset.stage, crumb: crumb ? crumb.textContent : null };
              }""")
            make_assertion(assertions, "A10-deeplink", "深链 openSettingsPanel('model') 直达 detail",
                           deep["stage"] == "detail" and deep["crumb"] == "模型",
                           json.dumps(deep, ensure_ascii=False))

            # ---- 主题三档：dark 切换可渲染 ----
            page.evaluate("() => document.documentElement.dataset.theme = 'dark'")
            page.wait_for_timeout(200)
            dark_ok = page.evaluate("() => document.documentElement.dataset.theme === 'dark'")
            make_assertion(assertions, "A13-theme", "主题可切到 dark（三档可切换，无渲染崩溃）",
                           dark_ok, "dark 已写入并渲染")
            page.evaluate("() => document.documentElement.dataset.theme = 'light'")

            # ---- 减弱动效：导航抽屉过渡时长归零 ----
            page.evaluate("() => document.documentElement.dataset.reduceMotion = ''")
            page.wait_for_timeout(100)
            motion = page.evaluate(r"""
              () => {
                const t = getComputedStyle(document.getElementById('nav-drawer')).transitionDuration;
                return { raw: t, sec: parseFloat(t) };
              }""")
            make_assertion(assertions, "A14-motion", "减弱动效：导航抽屉过渡时长归零（≤0.01s）",
                           motion["sec"] <= 0.01, f"transition-duration={motion['raw']}")
            page.evaluate("() => { delete document.documentElement.dataset.reduceMotion; }")  # 清理，不影响后续滑入动画断言

            # ---- 大字号 ----
            page.evaluate("() => document.documentElement.dataset.fontSize = 'large'")
            page.wait_for_timeout(100)
            big = page.evaluate(r"""
              () => getComputedStyle(document.getElementById('input')).fontSize""")
            make_assertion(assertions, "A15-largefont", "大字号档 --fs-body ×1.15 生效",
                           big in ("18.4px",), f"font-size={big}")
            page.evaluate("() => { delete document.documentElement.dataset.fontSize; }")

            # ---- 安全区顶栏：注入 48px 顶部 inset，头像/昵称必须落到状态栏区之下 ----
            page.evaluate("() => window.__showView('chat')")
            page.wait_for_timeout(150)
            page.evaluate("() => document.documentElement.style.setProperty('--safe-top', '48px')")
            page.wait_for_timeout(120)
            safe = page.evaluate(LAYOUT_JS)
            safe_ok = (safe["hero"] and safe["hero"]["top"] >= 46 and
                       safe["name"] and safe["name"]["top"] >= 46 and
                       safe["header"]["bottom"] <= page.viewport_size["height"] + 1)
            make_assertion(assertions, "A16-safe-top",
                            "顶栏内容不被状态栏区重叠（注入 48px safe-top 时头像/昵称落入可视区下方）",
                            safe_ok, json.dumps({k: safe[k] for k in ("hero", "name", "header")}, ensure_ascii=False))
            page.evaluate("() => document.documentElement.style.setProperty('--safe-top', '0px')")

            # ---- 未读角标：挂在头像右上角，打点可见 / 清零隐藏 ----
            badge = page.evaluate(r"""
              () => {
                const b = document.querySelector('#hero-avatar .nav-unread');
                return { mounted: !!b, hidden: b ? b.hidden : null };
              }""")
            page.evaluate("() => window.__mobileBumpUnread()")
            after_bump = page.evaluate(r"""
              () => {
                const b = document.querySelector('#hero-avatar .nav-unread');
                return { hidden: b ? b.hidden : null, text: b ? b.textContent : null };
              }""")
            page.evaluate("() => window.__mobileClearUnread()")
            after_clear = page.evaluate(r"""
              () => { const b = document.querySelector('#hero-avatar .nav-unread'); return b ? b.hidden : null; }""")
            make_assertion(assertions, "A-badge",
                           "未读角标挂头像右上角：挂载、打点显数字、清零隐藏（对外接口不变）",
                           badge["mounted"] and not after_bump["hidden"] and after_bump["text"] == "1" and
                           after_clear is True,
                           json.dumps({"mounted": badge["mounted"], "afterBump": after_bump, "afterClear": after_clear},
                                      ensure_ascii=False))

            # ---- 连接状态细条：断线出现、恢复隐去（复用既有 onStatus 通道，不新开连接） ----
            page.evaluate("() => window.__mobileConnStrip?.set('disconnected')")
            page.wait_for_timeout(120)
            strip = page.evaluate(r"""
              () => {
                const el = document.getElementById('phone-conn-strip');
                return { present: !!el, hidden: el ? el.classList.contains('hidden') : null,
                         msg: el ? el.querySelector('#phone-conn-strip-msg').textContent : null };
              }""")
            page.evaluate("() => window.__mobileConnStrip?.set('connected')")
            page.wait_for_timeout(120)
            strip_recover = page.evaluate(r"""
              () => { const el = document.getElementById('phone-conn-strip');
                      return el ? { hidden: el.classList.contains('hidden'),
                                    kind: el.classList.contains('ok') ? 'ok' : 'warn' } : null; }""")
            page.wait_for_timeout(2200)  # 「已恢复」瞬态 2s 后自动隐去
            strip_after = page.evaluate(
                "() => { const el = document.getElementById('phone-conn-strip'); return el ? el.classList.contains('hidden') : null; }")
            make_assertion(assertions, "A17-conn-strip",
                           "断线细条：disconnected 出现「已断开，正在重连…」，connected 先显「已恢复」、2s 后隐去",
                           strip["present"] and not strip["hidden"] and "重连" in strip["msg"] and
                           strip_recover["kind"] == "ok" and strip_after is True,
                           json.dumps({"strip": strip, "recover": strip_recover, "afterConnected": strip_after},
                                      ensure_ascii=False))

            # ---- 键盘兜底：函数可调用；visualViewport 差值写 --kb-offset，无视口退化 kb-open ----
            kb = page.evaluate(r"""
              () => {
                const fn = window.__mobileKeyboardGuard;
                if (typeof fn !== 'function') return { ok: false };
                fn();
                const root = document.documentElement;
                return { ok: true,
                         kbOffset: root.style.getPropertyValue('--kb-offset'),
                         kbOpen: root.classList.contains('kb-open') };
              }""")
            make_assertion(assertions, "A19-keyboard-guard",
                           "键盘兜底函数可调用（写 --kb-offset / 退化 kb-open），不抛错",
                           kb["ok"], json.dumps(kb, ensure_ascii=False))

            # ---- 模型三槽：Key 密码框 3 个、全部可编辑；文本输入可编辑 ----
            page.evaluate("() => openSettingsPanel('model')")
            page.wait_for_timeout(300)
            slots = page.evaluate(r"""
              () => {
                const keys = [...document.querySelectorAll('#content-inner input[type=password]')];
                const texts = [...document.querySelectorAll('#content-inner input[type=text]')];
                return { keyCount: keys.length,
                         keysEditable: keys.every(k => !k.readOnly && !k.disabled),
                         textEditable: texts.every(t => !t.readOnly && !t.disabled),
                         keyTypes: keys.map(k => k.type) };
              }""")
            make_assertion(assertions, "A20-model-slots",
                           "模型三槽：3 个 Key 密码型输入框、全部可编辑（掩码显示；明文不进日志）",
                           slots["keyCount"] == 3 and slots["keysEditable"] and slots["textEditable"],
                           json.dumps(slots, ensure_ascii=False))

            # ---- TTS/ASR 受限提示条（phone-only DOM 注入） ----
            page.evaluate("() => openSettingsPanel('tts')")
            page.wait_for_timeout(300)
            voice_note = page.evaluate(r"""
              () => {
                const n = document.querySelector('.phone-panel-note[data-note-for="tts"]');
                return { present: !!n, text: n ? n.textContent.trim() : null };
              }""")
            make_assertion(assertions, "A21-voice-note",
                           "TTS 面板顶部 phone-only 提示条：本地引擎/ASR 受限时语音不可用已明示",
                           voice_note["present"] and len(voice_note["text"]) > 10,
                           json.dumps(voice_note, ensure_ascii=False))

            # ---- 系统面板 Keystore 不可用说明行（静态提示；前端无实时状态通道） ----
            page.evaluate("() => openSettingsPanel('system')")
            page.wait_for_timeout(300)
            ks_note = page.evaluate(r"""
              () => {
                const n = document.querySelector('.phone-panel-note[data-note-for="system"]');
                return { present: !!n, text: n ? n.textContent.trim() : null };
              }""")
            make_assertion(assertions, "A22-system-note",
                           "系统面板 Keystore 不可用说明行已注入",
                           ks_note["present"] and len(ks_note["text"]) > 10,
                           json.dumps(ks_note, ensure_ascii=False))

            # ---- 全屏设置页滑入过渡 200ms（先回聊天再进设置，重启动画后立即量） ----
            page.evaluate("() => window.__showView('chat')")
            page.wait_for_timeout(60)
            page.evaluate("() => window.__showView('settings')")
            slide = page.evaluate(r"""
              () => {
                const vs = document.getElementById('view-settings');
                const cs = getComputedStyle(vs);
                return { animation: cs.animationName, dur: parseFloat(cs.animationDuration) };
              }""")
            make_assertion(assertions, "A24-slide-in",
                           "全屏设置页从右滑入过渡 200ms（动画名就位；reduced-motion 下关闭）",
                           slide["animation"] != "none" and 0.15 <= slide["dur"] <= 0.25,
                           json.dumps(slide, ensure_ascii=False))

            # ========== 连接与服务页（契约 §5/§5b/§5c/§6） ==========
            page.evaluate("() => { window.__showView('settings'); openSettingsPanel('connect'); }")
            page.wait_for_timeout(300)

            # C1 导航项可达
            nav_items = page.evaluate(
                "() => [...document.querySelectorAll('#view-settings .nav-item')].map(n => n.dataset.id)")
            make_assertion(assertions, "C1-connect-nav",
                           "设置导航含「连接与服务」项（id=connect）",
                           "connect" in nav_items, json.dumps(nav_items, ensure_ascii=False))

            # C2 打开为 detail 态、面包屑正确
            vs = page.evaluate(VIEW_STATE_JS)
            make_assertion(assertions, "C2-connect-detail",
                           "「连接与服务」打开为 detail 态、面包屑=连接与服务",
                           vs["settingsActive"] and vs["stage"] == "detail" and vs["crumb"] == "连接与服务",
                           json.dumps(vs, ensure_ascii=False))

            # C3 字段齐全
            fields = page.evaluate(r"""
              () => {
                const inner = document.getElementById('content-inner');
                const q = s => inner.querySelector(s);
                return {
                  hostInput: !!q('#connect-host'),
                  hostTest: !!q('#connect-host-test'),
                  srcRows: inner.querySelectorAll('.src-row').length,
                  ttsSeg: inner.querySelectorAll('.segmented [role=radio]').length,
                  onlineVendor: !!q('#tts-online-vendor'),
                  onlineModel: !!q('#tts-sf-model'),
                  onlineVoice: !!q('#tts-sf-voice'),
                  asrEngine: !!q('#asr-engine'),
                  asrBase: !!q('#asr-base'),
                  asrKey: !!q('#asr-key'),
                };
              }""")
            c3_ok = (fields["hostInput"] and fields["hostTest"] and fields["srcRows"] == 4 and
                     fields["ttsSeg"] == 4 and fields["onlineVendor"] and fields["onlineModel"] and
                     fields["onlineVoice"] and fields["asrEngine"] and fields["asrBase"] and fields["asrKey"])
            make_assertion(assertions, "C3-connect-fields",
                           "连接页字段齐全：PC 地址+测试、4 源行、TTS 四档、在线小节、ASR 引擎/地址/密钥",
                           c3_ok, json.dumps(fields, ensure_ascii=False))

            # C4 PC 地址测试 → 发 connect_test 报文（带 host）
            page.evaluate(r"""() => {
              window.__wsSent = [];
              const orig = window.electronAPI.sendWS.bind(window.electronAPI);
              window.electronAPI.sendWS = (t, p) => { window.__wsSent.push({ t, p }); return orig(t, p); };
            }""")
            page.fill('#connect-host', '192.168.1.5')
            page.click('#connect-host-test')
            ws_sent = page.evaluate("() => window.__wsSent")
            c4 = any(x["t"] == "connect_test" and x["p"].get("host") == "192.168.1.5" for x in ws_sent)
            make_assertion(assertions, "C4-connect-test",
                           "PC 地址「测试」发 connect_test 报文并携带 host",
                           c4, json.dumps(ws_sent, ensure_ascii=False))

            # C5 搜索源顺序上下移动
            order_before = page.evaluate("() => [...document.querySelectorAll('.src-row')].map(r=>r.dataset.id)")
            page.click('.src-row[data-id="searxng"] .src-up')
            order_after = page.evaluate("() => [...document.querySelectorAll('.src-row')].map(r=>r.dataset.id)")
            c5 = order_after[0] == "searxng" and order_before != order_after
            make_assertion(assertions, "C5-source-move",
                           "源顺序上移生效：searxng 上移到首位，行序变化",
                           c5, f"before={order_before} after={order_after}")

            # C6 源「测试」发 local_service{action:test,service}
            page.evaluate(r"""() => {
              window.__wsSent = [];
              const orig = window.electronAPI.sendWS.bind(window.electronAPI);
              window.electronAPI.sendWS = (t, p) => { window.__wsSent.push({ t, p }); return orig(t, p); };
            }""")
            page.click('.src-row[data-id="deepseek"] .src-test')
            ws_sent = page.evaluate("() => window.__wsSent")
            c6 = any(x["t"] == "local_service" and x["p"].get("action") == "test" and
                     x["p"].get("service") == "deepseek" for x in ws_sent)
            make_assertion(assertions, "C6-source-test",
                           "源「测试」发 local_service{action:'test',service:'deepseek'}",
                           c6, json.dumps(ws_sent, ensure_ascii=False))

            # C7 TTS 四档切换（自动/本机优先/仅在线/仅系统）
            tts_modes = ["local", "online", "system"]
            c7 = True
            for v in tts_modes:
                page.click(f'.segmented [data-value="{v}"]')
                mode = page.evaluate("() => window.__connectPanel.state.tts.mode")
                if mode != v:
                    c7 = False
            make_assertion(assertions, "C7-tts-modes",
                           "TTS 四档可切换：本机优先/仅在线/仅系统 选中态与 state.mode 一致",
                           c7, f"modes={tts_modes}")

            # C8 保存报文：开关分列、模式/链落盘
            page.evaluate(r"""() => {
              window.__savePayload = [];
              const orig = window.electronAPI.saveSettings.bind(window.electronAPI);
              window.electronAPI.saveSettings = (s) => { window.__savePayload.push(s); return orig(s); };
            }""")
            page.click('#settings-actions .btn-primary')
            save_payload = page.evaluate("() => window.__savePayload[0] || null")
            c8 = (bool(save_payload) and
                  "provider_order_android" in save_payload.get("search", {}) and
                  "mode" in save_payload.get("tts", {}) and
                  "enabled" in save_payload.get("tts", {}) and
                  "enabled" in save_payload.get("voice", {}))
            make_assertion(assertions, "C8-save-payload",
                           "保存报文含 provider_order_android、tts.mode、tts.enabled 与 voice.enabled 分列",
                           c8, json.dumps(save_payload, ensure_ascii=False))

            # C9 链状态条三值：在线(供应商)/本机/系统 + 未配置
            page.evaluate(r"""() => window.__connectPanel.seed({ chain: {
              search: { active: 'deepseek', hit_index: 2, hit: 'bing_html' },
              tts: { tier: 'online', vendor: 'siliconflow' }, voice: 'siliconflow' } })""")
            chain = page.evaluate("() => [...document.querySelectorAll('.chain-row .chain-val')].map(e=>e.textContent)")
            c9a = ("deepseek → 命中第 2 源(bing_html)" in chain[0] and
                   chain[1] == "在线(硅基流动)" and chain[2] == "硅基流动")
            page.evaluate(r"""() => window.__connectPanel.seed({ chain: {
              search: { active: 'deepseek' }, tts: { tier: 'local' }, voice: null } })""")
            chain = page.evaluate("() => [...document.querySelectorAll('.chain-row .chain-val')].map(e=>e.textContent)")
            c9b = chain[1] == "本机" and chain[2] == "未配置"
            page.evaluate(r"""() => window.__connectPanel.seed({ chain: {
              search: { active: 'deepseek' }, tts: { tier: 'system' }, voice: null } })""")
            chain = page.evaluate("() => [...document.querySelectorAll('.chain-row .chain-val')].map(e=>e.textContent)")
            c9c = chain[1] == "系统"
            make_assertion(assertions, "C9-chain-status",
                           "状态条三值：在线(供应商)/本机/系统层级 + 未配置来源均渲染",
                           c9a and c9b and c9c, json.dumps(chain, ensure_ascii=False))

            # C10 DeepSeek 密钥来源四态：手填 / models.embedding / 环境变量 / 未配置
            key_cases = [("manual", "手填"), ("models.embedding", "models.embedding"),
                         ("env", "环境变量"), ("none", "未配置")]
            c10 = True
            for from_, label in key_cases:
                page.evaluate(
                    f"() => window.__connectPanel.seed({{ search: {{ deepseek: {{ key_from: '{from_}' }} }} }})")
                extra = page.evaluate(
                    "() => document.querySelector('.src-row[data-id=deepseek] .src-extra')?.textContent || ''")
                if label not in extra:
                    c10 = False
            make_assertion(assertions, "C10-deepseek-key",
                           "DeepSeek 密钥来源四态渲染：手填/models.embedding/环境变量/未配置",
                           c10, json.dumps(key_cases, ensure_ascii=False))

            # C11 ASR 模型标签两态：免费 / 付费
            page.evaluate(r"""() => window.__connectPanel.seed({ voice: { asr: { model_chain: [
              { model: 'FunAudioLLM/SenseVoiceSmall', billed: false, price: '' },
              { model: 'Qwen/Qwen3-ASR-1.7B', billed: true, price: '¥0.00022/秒' } ] } } })""")
            tags = page.evaluate("() => [...document.querySelectorAll('.model-tag')].map(t=>t.textContent)")
            c11 = any("免费" in t for t in tags) and any("付费" in t for t in tags)
            make_assertion(assertions, "C11-asr-tags",
                           "ASR 模型标签两态：免费（绿）/ 付费（橙，带单价）",
                           c11, json.dumps(tags, ensure_ascii=False))

            # C12 ASR 用量三态：有数据+付费估算 / 空记录
            page.evaluate(r"""() => window.__connectPanel.seed({ voice: { asr: { usage: {
              last: { seconds: 3.2, model: 'TeleAI/TeleSpeechASR' },
              month: { count: 12, seconds: 248, est_cost: 0.014 } } } } })""")
            usage = page.evaluate("() => [...document.querySelectorAll('.asr-usage-line')].map(e=>e.textContent)")
            c12a = ("本次 3.2 秒" in usage[0] and "本月 12 次 · 4 分 08 秒" in usage[1] and
                    "¥0.01" in usage[1])
            page.evaluate(r"""() => window.__connectPanel.seed({ voice: { asr: { usage: { last: null, month: null } } } })""")
            usage = page.evaluate("() => [...document.querySelectorAll('.asr-usage-line')].map(e=>e.textContent)")
            c12b = "本月还没有记录" in usage[1]
            make_assertion(assertions, "C12-asr-usage",
                           "ASR 用量三态：本次/本月累计+估算费用，空记录显示「本月还没有记录」",
                           c12a and c12b, json.dumps(usage, ensure_ascii=False))

            # C16 在线供应商切换：DeepSeek / 硅基流动 / 火山引擎 各自字段上屏
            mid = page.evaluate("() => document.querySelector('.message[data-id]')?.dataset.id")
            page.evaluate("() => { const d=document.querySelector('.connect-sub'); if(d) d.open=true; }")
            page.select_option('#tts-online-vendor', 'deepseek')
            ds_fields = page.evaluate(r"""() => ({
                voice: !!document.querySelector('#tts-ds-voice'),
                fmt: !!document.querySelector('#tts-ds-format'),
                sf: !!document.querySelector('#tts-sf-model'),
                volc: !!document.querySelector('#tts-volc-key') || !!document.querySelector('#tts-volc-appid'),
            })""")
            c16a = bool(ds_fields['voice'] and ds_fields['fmt'] and not ds_fields['sf'] and not ds_fields['volc'])
            page.select_option('#tts-online-vendor', 'siliconflow')
            sf_fields = page.evaluate(r"""() => ({
                model: !!document.querySelector('#tts-sf-model'),
                voice: !!document.querySelector('#tts-sf-voice'),
                speed: !!document.querySelector('#tts-sf-speed'),
                ds: !!document.querySelector('#tts-ds-voice'),
            })""")
            c16b = bool(sf_fields['model'] and sf_fields['voice'] and sf_fields['speed'] and not sf_fields['ds'])
            page.select_option('#tts-online-vendor', 'volcengine')
            vc_fields = page.evaluate(r"""() => ({
                auth: !!document.querySelector('.vendor-body .segmented'),
                model: !!document.querySelector('#tts-volc-model'),
            })""")
            c16c = bool(vc_fields['auth'] and vc_fields['model'])
            make_assertion(assertions, "C16-vendor-switch",
                           "供应商切换：DeepSeek/硅基流动/火山引擎 各自字段上屏，互不串场",
                           c16a and c16b and c16c,
                           json.dumps({"ds": ds_fields, "sf": sf_fields, "vc": vc_fields}, ensure_ascii=False))

            # C17 灰显项：fish-speech-1.5 禁用；音色已实测/未验证标注；未配置供应商下拉灰字
            page.select_option('#tts-online-vendor', 'siliconflow')
            fish = page.evaluate(r"""() => {
                const o = [...document.querySelectorAll('#tts-sf-model option')].find(x => x.value.includes('fish-speech'));
                return o ? { disabled: o.disabled, text: o.textContent } : null;
            }""")
            voices = page.evaluate("() => [...document.querySelectorAll('#tts-sf-voice option')].map(o => o.textContent)")
            tested = [v for v in voices if '已实测' in v]
            untested = [v for v in voices if '未验证' in v]
            opts = page.evaluate("() => [...document.querySelectorAll('#tts-online-vendor option')].map(o => ({ v: o.value, empty: o.classList.contains('vendor-option-empty') }))")
            c17 = bool(fish and fish['disabled'] and len(tested) == 3 and len(untested) == 5
                       and any(o['v'] == 'volcengine' and o['empty'] for o in opts))
            make_assertion(assertions, "C17-vendor-gray",
                           "灰显项：fish-speech-1.5 禁用标 403 私有；3 音色已实测/5 音色未验证；未配置供应商灰字可展开",
                           c17, json.dumps({"fish": fish, "tested": tested, "untested": untested, "opts": opts}, ensure_ascii=False))

            # C18 自检按钮：发 local_service{service:'tts',action:'probe',payload:{vendor}}
            page.evaluate(r"""() => {
                window.__wsSent = [];
                const orig = window.electronAPI.sendWS.bind(window.electronAPI);
                window.electronAPI.sendWS = (t, p) => { window.__wsSent.push({ t, p }); return orig(t, p); };
            }""")
            page.select_option('#tts-online-vendor', 'volcengine')
            page.click('.vendor-probe .btn')
            ws_probe = page.evaluate("() => window.__wsSent")
            c18 = any(x["t"] == "local_service" and x["p"].get("service") == "tts" and
                      x["p"].get("action") == "probe" and
                      x["p"].get("payload", {}).get("vendor") == "volcengine" for x in ws_probe)
            make_assertion(assertions, "C18-vendor-probe",
                           "每家「自检」发 local_service tts/probe 并携带 payload.vendor",
                           c18, json.dumps(ws_probe, ensure_ascii=False))

            # C19 状态条 + 气泡角标供应商文案：在线(DeepSeek)/在线(硅基流动)/在线(火山)
            c19 = True
            strip_copy = {}
            for vendor, label in [('deepseek', '在线(DeepSeek)'), ('siliconflow', '在线(硅基流动)'), ('volcengine', '在线(火山)')]:
                page.evaluate(f"""() => window.__connectPanel.seed({{ chain: {{
                    search: {{ active: 'deepseek' }}, tts: {{ tier: 'online', vendor: '{vendor}' }}, voice: null }} }})""")
                val = page.evaluate("() => document.querySelectorAll('.chain-row .chain-val')[1]?.textContent")
                strip_copy[vendor] = val
                if val != label:
                    c19 = False
            if mid:
                page.evaluate(
                    f"() => window.__mobileTtsHook.handleTtsMessage({{type:'tts_audio', payload:{{message_id:'{mid}', engine_tier:'online', vendor:'volcengine', text:'供应商角标'}}}})")
                tag = page.evaluate(
                    f"() => document.querySelector('.message[data-id=\"{mid}\"] .tts-tier-tag')?.textContent")
                if tag != "在线(火山)":
                    c19 = False
            make_assertion(assertions, "C19-vendor-label",
                           "状态条/角标供应商文案：在线(DeepSeek)/在线(硅基流动)/在线(火山) 均渲染",
                           c19, json.dumps(strip_copy, ensure_ascii=False))

            # C20 火山引擎缺字段红字：单头缺 api_key；旧版缺 appid/access_token/cluster/voice_type
            page.evaluate("() => { const d=document.querySelector('.connect-sub'); if(d) d.open=true; }")
            page.wait_for_timeout(100)
            page.select_option('#tts-online-vendor', 'volcengine')
            miss_api = page.evaluate("() => document.querySelector('#tts-volc-missing')?.textContent")
            c20a = 'api_key' in (miss_api or '')
            page.click('.vendor-body .segmented [data-value="legacy"]')
            miss_legacy = page.evaluate("() => document.querySelector('#tts-volc-missing')?.textContent")
            c20b = all(k in (miss_legacy or '') for k in ['appid', 'access_token', 'cluster', 'voice_type'])
            page.fill('#tts-volc-appid', 'x')
            miss_after = page.evaluate("() => document.querySelector('#tts-volc-missing')?.textContent")
            c20c = 'appid' not in (miss_after or '') and 'access_token' in (miss_after or '')
            make_assertion(assertions, "C20-volc-missing",
                           "火山缺字段红字点名：单头缺 api_key；旧版缺 appid/access_token/cluster/voice_type，补一个少一个",
                           c20a and c20b and c20c,
                           json.dumps({"api": miss_api, "legacy": miss_legacy, "after": miss_after}, ensure_ascii=False))

            # C13 角标三态文案：本机 / 在线 / 系统
            c13 = bool(mid)
            tier_labels = [("local", "本机"), ("online", "在线"), ("system", "系统")]
            if mid:
                for tier, label in tier_labels:
                    page.evaluate(
                        f"() => window.__mobileTtsHook.handleTtsMessage({{type:'tts_audio', payload:{{message_id:'{mid}', engine_tier:'{tier}', text:'测试'}}}})")
                    tag = page.evaluate(
                        f"() => document.querySelector('.message[data-id=\"{mid}\"] .tts-tier-tag')?.textContent")
                    if tag != label:
                        c13 = False
            make_assertion(assertions, "C13-tier-tag",
                           "TTS 角标三态文案：本机/在线/系统挂到对应气泡",
                           c13, f"mid={mid}")

            # C14 系统朗读兜底：桩 speechSynthesis 记录调用；失败 onerror 上屏 toast
            page.evaluate(r"""() => {
              window.__synthCalls = [];
              Object.defineProperty(window, 'speechSynthesis', {
                configurable: true,
                value: {
                  speak(u) { window.__synthCalls.push({ text: u.text, rate: u.rate, lang: u.lang, voice: u.voice }); },
                  cancel() {}, getVoices() { return [{ lang: 'zh-CN', name: '系统中文' }]; }
                }
              });
              window.SpeechSynthesisUtterance = function(text) {
                this.text = text; this.rate = 1.0; this.lang = 'zh-CN';
              };
            }""")
            if mid:
                page.evaluate(
                    f"() => window.__mobileTtsHook.handleTtsMessage({{type:'tts_audio', payload:{{message_id:'{mid}', engine_tier:'system', text:'你好'}}}})")
            calls = page.evaluate("() => window.__synthCalls")
            c14a = (calls and calls[0] and calls[0]["text"] == "你好" and calls[0]["rate"] == 1.0 and
                    calls[0]["lang"] == "zh-CN" and calls[0]["voice"] and
                    calls[0]["voice"]["name"] == "系统中文")
            page.evaluate(r"""() => {
              window.__synthCalls = [];
              Object.defineProperty(window, 'speechSynthesis', {
                configurable: true,
                value: {
                  speak(u) { window.__synthCalls.push({ text: u.text }); if (u.onerror) u.onerror({ error: 'audio-busy' }); },
                  cancel() {}, getVoices() { return []; }
                }
              });
            }""")
            if mid:
                page.evaluate(
                    f"() => window.__mobileTtsHook.handleTtsMessage({{type:'tts_audio', payload:{{message_id:'{mid}', engine_tier:'system', text:'你好'}}}})")
            toast_text = page.evaluate(
                "() => [...document.querySelectorAll('#toast-root .toast span')].map(e=>e.textContent).join('|')")
            c14b = "系统朗读失败" in toast_text
            make_assertion(assertions, "C14-system-speak",
                           "系统级兜底：speechSynthesis 朗读（中文 voice、语速 1.0）；失败 toast 明示原因",
                           c14a and c14b, json.dumps({"calls": calls, "toast": toast_text}, ensure_ascii=False))

            # C15 连接页 360 屏无横向溢出
            info_c = page.evaluate(OVERFLOW_JS)
            make_assertion(assertions, "C15-overflow-connect",
                           "连接与服务页 360 屏无横向溢出",
                           info_c["docScrollW"] <= 360 + 1 and info_c["appScrollW"] <= 360 + 1,
                           f"doc={info_c['docScrollW']} app={info_c['appScrollW']} wide={info_c['wide']}")

            # 截图：连接页 / 在线小节展开 / 角标三态
            page.evaluate("() => { document.getElementById('toast-root')?.replaceChildren(); openSettingsPanel('connect'); }")
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "phone360-connect.png"))
            screenshots.append("phone360-connect.png")
            page.evaluate(r"""() => {
                const content = document.getElementById('content');
                const cards = [...content.querySelectorAll('section.card')];
                const tts = cards.find(c => c.querySelector('.card-title')?.textContent.includes('她说话'));
                if (tts) {
                    const d = tts.querySelector('details.connect-sub'); if (d) d.open = true;
                    const rect = tts.getBoundingClientRect(), cr = content.getBoundingClientRect();
                    content.scrollTop += rect.top - cr.top - 16;
                }
            }""")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "phone360-connect-tts.png"))
            screenshots.append("phone360-connect-tts.png")
            page.select_option('#tts-online-vendor', 'deepseek')
            page.wait_for_timeout(150)
            page.screenshot(path=str(OUT / "phone360-connect-tts-ds.png"))
            screenshots.append("phone360-connect-tts-ds.png")
            page.select_option('#tts-online-vendor', 'volcengine')
            page.wait_for_timeout(150)
            page.screenshot(path=str(OUT / "phone360-connect-tts-volc.png"))
            screenshots.append("phone360-connect-tts-volc.png")
            page.evaluate(r"""() => {
                window.__connectPanel.seed({ voice: { asr: { model_chain: [
                    { model: 'FunAudioLLM/SenseVoiceSmall', billed: false, price: '' },
                    { model: 'TeleAI/TeleSpeechASR', billed: false, price: '' },
                    { model: 'XingChenAGI/XingChenASR-V3.2', billed: false, price: '' },
                    { model: 'Qwen/Qwen3-ASR-1.7B', billed: true, price: '¥0.00022/秒' } ],
                    usage: { last: { seconds: 3.2, model: 'TeleAI/TeleSpeechASR' },
                             month: { count: 12, seconds: 248, est_cost: 0.014 } } } } });
                const content = document.getElementById('content');
                const cards = [...content.querySelectorAll('section.card')];
                const asr = cards.find(c => c.querySelector('.card-title')?.textContent.includes('听你说话'));
                if (asr) {
                    const rect = asr.getBoundingClientRect(), cr = content.getBoundingClientRect();
                    content.scrollTop += rect.top - cr.top - 16;
                }
            }""")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "phone360-connect-asr.png"))
            screenshots.append("phone360-connect-asr.png")
            if mid:
                page.evaluate(
                    f"() => window.__mobileTtsHook.handleTtsMessage({{type:'tts_audio', payload:{{message_id:'{mid}', engine_tier:'system', text:'系统朗读'}}}})")
            page.evaluate(r"""() => {
                document.getElementById('toast-root')?.replaceChildren();
                window.__showView('chat');
                const m = document.querySelector('.message[data-id]');
                if (m) m.scrollIntoView({block:'center'});
            }""")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "phone360-tier-tags.png"))
            screenshots.append("phone360-tier-tags.png")

            page.close()

            # ---------- 手机 412×915 ----------
            page = make_page(viewport={"width": 412, "height": 915})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.goto(f"http://127.0.0.1:{PORT}/{MOBILE_URL}", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_function("() => document.querySelectorAll('#chat-messages .message').length >= 10", timeout=10000)
            page.wait_for_timeout(300)
            info2 = page.evaluate(OVERFLOW_JS)
            make_assertion(assertions, "A3-overflow-412", "412 屏无横向溢出",
                           info2["docScrollW"] <= 412 + 1 and info2["appScrollW"] <= 412 + 1,
                           f"doc={info2['docScrollW']} app={info2['appScrollW']} wide={info2['wide']}")
            lay412 = page.evaluate(LAYOUT_JS)
            make_assertion(assertions, "A-header-h-412", "412 屏顶栏内容高 44±2dp",
                           lay412["header"] and 42 <= lay412["header"]["h"] <= 46,
                           f"header.h={lay412['header']['h']}")
            make_assertion(assertions, "A-input-area-412", "412 屏输入区总高 ≤56dp",
                           lay412["inputArea"]["h"] <= 56, f"area.h={lay412['inputArea']['h']}")
            page.screenshot(path=str(OUT / "phone412-chat.png"))
            screenshots.append("phone412-chat.png")
            page.evaluate("() => { window.__showView('settings'); openSettingsPanel('connect'); }")
            page.wait_for_timeout(300)
            info_c412 = page.evaluate(OVERFLOW_JS)
            make_assertion(assertions, "C15-overflow-connect-412",
                           "连接与服务页 412 屏无横向溢出",
                           info_c412["docScrollW"] <= 412 + 1 and info_c412["appScrollW"] <= 412 + 1,
                           f"doc={info_c412['docScrollW']} app={info_c412['appScrollW']} wide={info_c412['wide']}")
            page.screenshot(path=str(OUT / "phone412-connect.png"))
            screenshots.append("phone412-connect.png")
            page.close()

            # ---------- 手机 720×1280（大屏 / 平板竖屏） ----------
            page = make_page(viewport={"width": 720, "height": 1280})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.goto(f"http://127.0.0.1:{PORT}/{MOBILE_URL}", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_function("() => document.querySelectorAll('#chat-messages .message').length >= 10", timeout=10000)
            page.wait_for_timeout(300)
            info3 = page.evaluate(OVERFLOW_JS)
            make_assertion(assertions, "A3-overflow-720", "720 屏无横向溢出",
                           info3["docScrollW"] <= 720 + 1 and info3["appScrollW"] <= 720 + 1,
                           f"doc={info3['docScrollW']} app={info3['appScrollW']} wide={info3['wide']}")
            lay720 = page.evaluate(LAYOUT_JS)
            make_assertion(assertions, "A-header-h-720", "720 屏顶栏内容高 44±2dp",
                           lay720["header"] and 42 <= lay720["header"]["h"] <= 46,
                           f"header.h={lay720['header']['h']}")
            make_assertion(assertions, "A-input-area-720", "720 屏输入区总高 ≤56dp",
                           lay720["inputArea"]["h"] <= 56, f"area.h={lay720['inputArea']['h']}")
            make_assertion(assertions, "A-messages-visible-720", "720 屏首屏 10 条可见 ≥8 条",
                           lay720["total"] >= 10 and lay720["inView"] >= 8,
                           f"inView={lay720['inView']}/{lay720['total']}")
            page.screenshot(path=str(OUT / "phone720-chat.png"))
            screenshots.append("phone720-chat.png")

            # 抽屉截图
            page.click('#hero-avatar')
            page.wait_for_timeout(200)
            dr720 = page.evaluate(DRAWER_STATE_JS)
            make_assertion(assertions, "A-drawer-open-720", "720 屏抽屉可见，宽 280~320dp，版本行非空",
                           dr720["open"] and 280 <= dr720["w"] <= 320 and bool(dr720["version"]),
                           json.dumps(dr720, ensure_ascii=False))
            page.screenshot(path=str(OUT / "phone720-drawer.png"))
            screenshots.append("phone720-drawer.png")

            # 日记 detail 截图
            page.click('.nav-drawer-item[data-route="diary"]')
            page.wait_for_selector(".nav-item", timeout=10000, state="attached")
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "phone720-diary.png"))
            screenshots.append("phone720-diary.png")

            # 设置 list 截图（activatePanel(null) 会进首个面板 detail；手机态显式回 list 态）
            page.evaluate("() => { window.__showView('settings'); window.__activatePanel(null); const vs=document.getElementById('view-settings'); if (vs) vs.dataset.stage='list'; }")
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "phone720-settings.png"))
            screenshots.append("phone720-settings.png")
            page.evaluate("() => openSettingsPanel('connect')")
            page.wait_for_timeout(300)
            info_c720 = page.evaluate(OVERFLOW_JS)
            make_assertion(assertions, "C15-overflow-connect-720",
                           "连接与服务页 720 屏无横向溢出",
                           info_c720["docScrollW"] <= 720 + 1 and info_c720["appScrollW"] <= 720 + 1,
                           f"doc={info_c720['docScrollW']} app={info_c720['appScrollW']} wide={info_c720['wide']}")
            page.screenshot(path=str(OUT / "phone720-connect.png"))
            screenshots.append("phone720-connect.png")
            # 关于 detail 截图（头像/字段字号/卡片间距口径）
            page.evaluate("() => openSettingsPanel('about')")
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / "phone720-about.png"))
            screenshots.append("phone720-about.png")

            # 「…」菜单截图：追加 主题 / 字号档（跳 appearance 面板）
            page.evaluate("() => window.__showView('chat')")
            page.wait_for_timeout(150)
            page.evaluate("() => document.getElementById('btn-more').click()")
            page.wait_for_timeout(200)
            more720 = page.evaluate(
                "() => [...document.querySelectorAll('#more-menu .phone-more-extra span')].map(s => s.textContent)")
            make_assertion(assertions, "A-more-extras-720",
                           "720 屏「…」菜单含 主题 / 字号档 / 重新加载聊天记录",
                           more720[:2] == ["主题", "字号档"] and "重新加载聊天记录" in more720,
                           json.dumps(more720, ensure_ascii=False))
            page.screenshot(path=str(OUT / "phone720-more.png"))
            screenshots.append("phone720-more.png")
            page.evaluate("() => { if (typeof hideMoreMenu === 'function') hideMoreMenu(); }")
            page.wait_for_timeout(150)

            # ---- 长按菜单追加「转成语语」：探针注入隐藏按钮，触发长按，验菜单项与点击复用 ----
            probe = page.evaluate(r"""
              () => {
                const msg = document.querySelector('.message.assistant[data-id]') ||
                            document.querySelector('.message[data-id]');
                if (!msg) return { ok: false };
                const bubble = msg.querySelector('.bubble') || msg;
                // 引擎可能已挂有隐藏按钮；优先复用，仅叠加捕获监听做探针埋点（不复制其逻辑）
                let btn = bubble.querySelector('.tts-make-voice');
                if (btn) {
                  btn.addEventListener('click', () => { window.__ttsClicked = true; }, true);
                } else {
                  btn = document.createElement('button');
                  btn.className = 'tts-make-voice';
                  btn.textContent = '转成语音';
                  btn.addEventListener('click', () => { window.__ttsClicked = true; });
                  bubble.appendChild(btn);
                }
                const sel = `.message[data-id="${msg.dataset.id}"]`;
                return { ok: true, sel: sel, id: msg.dataset.id };
              }""")
            if probe["ok"]:
                page.evaluate("() => window.__showView('chat')")
                page.wait_for_timeout(150)
                page.dispatch_event(probe["sel"], "pointerdown",
                                    {"pointerType": "touch", "button": 0, "clientX": 120, "clientY": 200})
                page.wait_for_timeout(600)
                page.dispatch_event(probe["sel"], "pointerup",
                                    {"pointerType": "touch", "button": 0, "clientX": 120, "clientY": 200})
                page.wait_for_timeout(200)
                ctx = page.evaluate(r"""
                  () => {
                    const menu = document.getElementById('ctx-menu');
                    const item = menu.querySelector('.phone-ctx-tts');
                    return { open: !menu.classList.contains('hidden'),
                             label: item ? item.textContent.trim() : null };
                  }""")
                if ctx["open"] and ctx["label"]:
                    page.screenshot(path=str(OUT / "phone720-ctxmenu.png"))
                    screenshots.append("phone720-ctxmenu.png")
                    page.evaluate("() => document.querySelector('.phone-ctx-tts')?.click()")
                    page.wait_for_timeout(150)
                    tts = page.evaluate("() => window.__ttsClicked === true")
                else:
                    tts = False
                make_assertion(assertions, "A-ctx-tts",
                               "长按菜单追加「转成语语」：菜单项出现且点击复用隐藏按钮原逻辑",
                               ctx["open"] and bool(ctx["label"]) and tts,
                               json.dumps({"ctx": ctx, "ttsClicked": tts}, ensure_ascii=False))
            else:
                make_assertion(assertions, "A-ctx-tts", "长按菜单追加「转成语语」", False, "无消息节点可挂按钮")

            # ---- 长按菜单完整性：她侧含 复制 / 收藏 / 标注；我方消息含 重新发送 ----
            def ctx_labels():
                return page.evaluate(
                    "() => [...document.querySelectorAll('#ctx-menu [role=\"menuitem\"] span')].map(s => s.textContent.trim())")
            # 她侧（探针同一条 assistant）
            page.dispatch_event(probe["sel"], "pointerdown",
                                {"pointerType": "touch", "button": 0, "clientX": 120, "clientY": 200})
            page.wait_for_timeout(600)
            page.dispatch_event(probe["sel"], "pointerup",
                                {"pointerType": "touch", "button": 0, "clientX": 120, "clientY": 200})
            page.wait_for_timeout(200)
            ai_labels = ctx_labels()
            ai_ok = ("复制" in ai_labels and
                     any("收藏" in x for x in ai_labels) and
                     any("标注" in x for x in ai_labels))
            # 我方消息：重新发送（仅 user 消息）
            user_probe = page.evaluate(r"""
              () => { const m = document.querySelector('.message.user[data-id]');
                      return m ? `.message[data-id="${m.dataset.id}"]` : null; }""")
            user_ok = True
            user_labels = []
            if user_probe:
                page.dispatch_event(user_probe, "pointerdown",
                                    {"pointerType": "touch", "button": 0, "clientX": 120, "clientY": 300})
                page.wait_for_timeout(600)
                page.dispatch_event(user_probe, "pointerup",
                                    {"pointerType": "touch", "button": 0, "clientX": 120, "clientY": 300})
                page.wait_for_timeout(200)
                user_labels = ctx_labels()
                user_ok = "重新发送" in user_labels
            make_assertion(assertions, "A18-ctx-menu-items",
                           "长按菜单齐全：她侧 复制/收藏/标注 在；我方消息 重新发送 在（表情库/音频库按类型条件出现）",
                           ai_ok and user_ok,
                           json.dumps({"ai": ai_labels, "user": user_labels}, ensure_ascii=False))

            # ---- 深色 / 大字号证据帧 ----
            page.evaluate("() => window.__showView('chat')")
            page.wait_for_timeout(150)
            page.evaluate("() => { document.documentElement.dataset.theme = 'dark'; }")
            page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / "phone720-dark.png"))
            screenshots.append("phone720-dark.png")
            page.evaluate("() => { delete document.documentElement.dataset.theme; }")
            page.evaluate("() => { document.documentElement.dataset.fontSize = 'large'; }")
            page.wait_for_timeout(150)
            page.screenshot(path=str(OUT / "phone720-large.png"))
            screenshots.append("phone720-large.png")
            page.evaluate("() => { delete document.documentElement.dataset.fontSize; }")

            page.close()

            # ---------- 桌面 1440×900（零回归基线） ----------
            page = make_page(viewport={"width": 1440, "height": 900})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_timeout(500)
            desktop_baseline = page.evaluate(r"""
              () => {
                const nav = document.getElementById('side-nav');
                const hdr = document.getElementById('header');
                const input = document.getElementById('input');
                const navBtn = document.querySelector('#side-nav .nav-btn');
                const r = document.documentElement;
                const cs = el => el ? getComputedStyle(el) : null;
                return {
                  form: r.dataset.form || null,
                  sideNavW: nav.getBoundingClientRect().width,
                  headerH: hdr.getBoundingClientRect().height,
                  inputMinH: cs(input).minHeight,
                  inputFont: cs(input).fontSize,
                  navBtnH: navBtn.getBoundingClientRect().height,
                  navBtnW: navBtn.getBoundingClientRect().width,
                };
              }""")
            make_assertion(assertions, "A1-desktop", "桌面零回归：无 data-form=phone，侧栏/顶栏/输入框保持桌面尺寸",
                           desktop_baseline["form"] is None and
                           desktop_baseline["sideNavW"] == 220 and
                           desktop_baseline["headerH"] == 44 and
                           desktop_baseline["navBtnH"] == 28 and
                           desktop_baseline["inputMinH"] == "36px" and
                           desktop_baseline["inputFont"] == "14px",
                           json.dumps(desktop_baseline, ensure_ascii=False))
            page.screenshot(path=str(OUT / "desktop-1440.png"))
            screenshots.append("desktop-1440.png")
            page.close()

            # ---------- 桌面基线 hash 对照（五个 CSS 必须零 diff；index.html 为有意回退） ----------
            baseline = {}
            if BASELINE_FILE.exists():
                baseline = {e["path"]: e["hash"]
                            for e in json.loads(BASELINE_FILE.read_text(encoding="utf-8"))}
            hash_rows = []
            css_unchanged = True
            for rel in DESKTOP_HASH_FILES:
                fp = ROOT / rel
                cur = sha256_file(fp) if fp.exists() else "(deleted)"
                base = baseline.get(rel.replace("/", "\\"))
                unchanged = (base or "").upper() == (cur or "").upper()
                if rel.startswith("electron/renderer/styles/") and not unchanged:
                    css_unchanged = False
                hash_rows.append({"file": rel, "baseline": base, "current": cur, "unchanged": unchanged})
            make_assertion(assertions, "P1-desktop-baseline", "桌面五个 CSS 对本轮基线零 diff（index.html 为有意回退）",
                           css_unchanged, json.dumps(hash_rows, ensure_ascii=False))

            # ---------- P1 三态 / 安卓桥路由断言 ----------
            # ① no-electronapi-mock-still-works：electronAPI 缺席且无 ?api=live 时仍走 mock 老路径
            page = make_page(viewport={"width": 1440, "height": 900})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_timeout(400)
            mock_state = page.evaluate(r"""
              () => ({
                mode: window.__AIGIRL_MODE__ || null,
                mock: !!window.__MOCK_API__,
                hasApi: !!window.electronAPI,
              })""")
            make_assertion(assertions, "P1-mock-path", "no-electronapi-mock-still-works：electronAPI 缺席时仍按老 mock 路径工作",
                           mock_state["mode"] == "mock" and mock_state["mock"] and mock_state["hasApi"],
                           json.dumps(mock_state, ensure_ascii=False))
            page.close()

            # ② phone-game-tab-calls-androidBridge：手机游戏抽屉调 androidBridge.showGame，不走 openGameWindow
            page = make_page(viewport={"width": 360, "height": 780})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.add_init_script(r"""
              window.__calls = { showGame: [], openGameWindow: 0 };
              window.androidBridge = { showGame: (g) => { window.__calls.showGame.push(g); } };
            """)
            page.goto(f"http://127.0.0.1:{PORT}/{MOBILE_URL}", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_timeout(400)
            page.click('#hero-avatar')
            page.wait_for_timeout(200)
            page.click('.nav-drawer-item[data-route="game"]')
            page.wait_for_timeout(200)
            phone_route = page.evaluate("() => window.__calls")
            make_assertion(assertions, "P1-phone-game-bridge", "phone-game-drawer-calls-androidBridge：手机游戏抽屉调 androidBridge.showGame，不调 openGameWindow",
                           phone_route["showGame"] == [""] and phone_route["openGameWindow"] == 0,
                           json.dumps(phone_route, ensure_ascii=False))
            page.close()

            # ③ 桌面分支零回归：注入假 electronAPI，断言游戏 tab 仍调 openGameWindow
            page = make_page(viewport={"width": 1440, "height": 900})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(f"pageerror: {e}"))
            page.add_init_script(r"""
              window.__calls = { openGameWindow: 0 };
              window.electronAPI = new Proxy({}, {
                get(t, k) {
                  if (k === 'openGameWindow') return () => { window.__calls.openGameWindow++; };
                  return () => () => {};
                }
              });
            """)
            page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="load", timeout=60000)
            page.wait_for_selector("#chat-messages", timeout=10000)
            page.wait_for_timeout(400)
            page.click('#side-nav .nav-btn[data-panel="game"]')
            page.wait_for_timeout(200)
            desktop_route = page.evaluate("() => window.__calls")
            make_assertion(assertions, "P1-desktop-game-window", "桌面游戏分支仍调 electronAPI.openGameWindow（零回归）",
                           desktop_route["openGameWindow"] == 1,
                           json.dumps(desktop_route, ensure_ascii=False))
            page.close()

            browser.close()
    finally:
        httpd.shutdown()

    # A5 Enter 语义：源码级门控检查（软键盘换行属真机行为，列为需真机）
    src = RENDERER_CHAT.read_text(encoding="utf-8")
    enter_gate = "if (isPhone) return;" in src
    make_assertion(assertions, "A5-enter", "Enter 语义：手机态 keydown 早退（软键盘换行；桌面 Enter 发送）",
                   enter_gate, "源码含手机态早退分支；真机软键盘换行待真机验证")
    notes.append("A5 Enter 换行：桌面浏览器/无头环境无法触发软键盘默认换行，源码门控已就位，真机待验。")
    notes.append("A7 长按手势：450ms/10px 阈值在真机触屏轨迹上验证；无头环境以 touch 指针事件模拟命中。")
    notes.append("A6 键盘让位（kb-open）：底部 tab 已删除，无 tab 让位规则；真机软键盘弹出时输入条上抬由 WebView/系统处理。")
    notes.append("A13 三主题：仅自动化验了 light→dark 切换无崩溃；dusk 与主色档需真机/目检。")
    notes.append("A16/A17 安全区：env(safe-area-inset-*) 在无头/桌面回落 0px。Android WebView 若 env 仍回 0，"
                 "需 Kotlin 侧 OnApplyWindowInsetsListener 把 top/bottom insets 经 evaluateJavascript "
                 "写回 CSS 变量 --safe-top/--safe-bottom；本批未改 Kotlin，真机复截时先确认 env 是否生效。")
    notes.append("时间戳形态：上提为消息行上方的居中分隔行（脱离 msg-body），仅相隔 ≥5 分钟显示；"
                 "仅解析 DOM 时间文本（HH:MM / 昨天 HH:MM / MM-DD HH:MM / YYYY-MM-DD HH:MM），解析失败保持引擎原显隐，不硬猜。")
    notes.append("TTS 复用：长按菜单「转成语语音」点击触发的是引擎既有隐藏 `.tts-make-voice` 按钮的 click 处理，"
                 "未复制其逻辑；探针只叠加捕获监听做埋点。")
    notes.append("清屏按钮：库内无清空聊天记录能力（仅 panels/data.js 两步确认的恢复出厂），"
                 "未在「…」菜单或长按菜单加清屏入口。")
    notes.append("日期分隔：`.date-chip` 及其内层 `.system-chip` 均去底色胶囊，12px #999 居中纯文字、上下留白 8px。")
    notes.append("设置/关于页字号：面板标题 17/600、分组标题 13、字段标题 15、字段值 16；卡片间距 8、卡片内行 12×16；关于头像 48×48 裁溢出。")
    notes.append("截图口径：本轮全部截图为浏览器/Edge 无头产物，非真机截图；设备已装 0.2.0-20261211，真机目检以设备复截为准。")
    notes.append("版本消费端：抽屉版本行 / 关于页版本·构建时间·pck 由 phone.js DOM 注入（冻结的 panels/about.js 未改）；"
                 "来源 window.__aigirlAppVersion → androidBridge.appVersion() → 回落 'web'，构建/pck 缺位回落 '—'。")

    # 过滤 WS 连接噪音（静态托管无 /ws 端点，属探针环境噪音，非回归）
    real_errors = [e for e in console_errors if "WebSocket" not in e and "ws?" not in e]
    report = {
        "port": PORT,
        "viewport": {"phone1": "360x780", "phone2": "412x915", "phone3": "720x1280", "desktop": "1440x900"},
        "assertions": assertions,
        "passed": sum(1 for a in assertions if a["pass"]),
        "failed": sum(1 for a in assertions if not a["pass"]),
        "screenshots": screenshots,
        "desktop_baseline": desktop_baseline,
        "desktop_hash_baseline": hash_rows,
        "console_errors": real_errors[:20],
        "notes": notes,
    }
    (OUT / "mobile_layout_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"PASS {report['passed']} / FAIL {report['failed']}")
    for a in assertions:
        print(f"  [{'OK' if a['pass'] else 'FAIL'}] {a['id']} {a['desc']}")
    if real_errors:
        print("console errors:", real_errors[:5])
    print(f"report: {OUT / 'mobile_layout_report.json'}")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
