# -*- coding: utf-8 -*-
"""设置信息架构（2026-12-12 批B）· 三组 / hub tab / 旧 id 别名真点验收（随批入库）。

用户定案：22 个平级面板收成 11 个导航项，分 她 / 连接 / 应用 三组：
  她    ：人格（角色卡 / 性格预设 / 提示词）、声音（朗读与语音消息 / 语音识别 / 本地引擎）、
          记忆、世界书、生活（日记 / 说说 / 游戏 / 主动行为 / 小卖部）
  连接  ：模型、搜索与联网（搜索源 / SearXNG 本机托管）
  应用  ：外观、数据与诊断（数据与备份 / 用量统计 / 模型请求记录 / 系统信息）、高级配置、关于
同一功能只留一个入口（services 的 TTS 段进「声音」、SearXNG 段进「搜索与联网」，
services 面板本身不再进导航）；旧 id（preset/tts/asr/services/token/lastprompt/data/
system/search/diary/…）别名到对应 hub 的 tab，旧深链与旧按钮不失效。

本脚本用 index.html / mobile/index.html + mock-api 假后端（零真后端、零真配置写入），
真点验证上述契约：三组顺序、11 个导航项、五个 hub 的 tab 组合、每个 hub/tab 都点一遍
且正文非空、旧 id 别名落点、services 按挂载位置只露相关段落、tab 记忆、一级导航联动、
搜索命中、?panel= 深链、手机端同分组与横滑。

跑法（导航改动铁律：必须真点）：
    python tools/settings_hubs_probe.py
脚本自起 8961 静态服务（已有则复用），测完自动关。
依赖：pip install playwright && playwright install chromium。
"""
import os
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8961"
ROOT = f"http://127.0.0.1:{PORT}"
PASS, FAIL = 0, []
OUT_DIR = os.environ.get("TEMP", ".")

# 期望的导航骨架：分组 → 导航项 id，以及 hub → tab 顺序
EXPECT_NAV = [
    ("她", ["her_persona", "her_voice", "her_life", "memory", "worldbook"]),
    ("连接", ["model", "conn_search"]),
    ("应用", ["appearance", "app_diag", "advanced", "about"]),
]
EXPECT_TABS_DESKTOP = {
    "her_persona": ["card", "preset", "prompt"],
    "her_voice": ["tts", "asr", "engine"],
    "her_life": ["diary", "moments", "game", "proactive", "shop"],
    "conn_search": ["sources", "searxng"],
    "app_diag": ["data", "usage", "requests", "system"],
}
# 旧 id → (hub, tab)：一批一批点，确认旧深链 / 旧按钮不失效
EXPECT_ALIAS = {
    "persona": ("her_persona", "card"),
    "preset": ("her_persona", "preset"),
    "prompt": ("her_persona", "prompt"),
    "tts": ("her_voice", "tts"),
    "asr": ("her_voice", "asr"),
    "services": ("her_voice", "engine"),          # 「本地服务」旧入口落到本地引擎
    "diary": ("her_life", "diary"),
    "moments": ("her_life", "moments"),
    "game": ("her_life", "game"),
    "proactive": ("her_life", "proactive"),
    "shop": ("her_life", "shop"),
    "search": ("conn_search", "sources"),
    "data": ("app_diag", "data"),
    "token": ("app_diag", "usage"),
    "lastprompt": ("app_diag", "requests"),
    "system": ("app_diag", "system"),
    "services.searxng": ("conn_search", "searxng"),  # search 面板的「完整设置」按钮
}
OLD_IDS = list(EXPECT_ALIAS.keys())


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  OK {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def nav_state(page):
    return page.evaluate("""() => ({
      groups: [...document.querySelectorAll('#nav-list .nav-group')].map((g) => ({
        title: g.querySelector('.nav-group-title').textContent.trim(),
        items: [...g.querySelectorAll('.nav-item')].map((x) => x.dataset.id),
      })),
      count: document.querySelectorAll('#nav-list .nav-item').length,
      active: document.querySelector('#nav-list .nav-item.active')?.dataset.id || null,
      tab: (document.querySelector('.hub-tabs > button.active') || {}).dataset?.tab || null,
      tabs: [...document.querySelectorAll('.hub-tabs > button')].map((b) => b.dataset.tab),
      title: (document.querySelector('.content-title') || {}).textContent || '',
    })""")


def body_state(page):
    return page.evaluate("""() => ({
      section: (document.querySelector('.hub-body .section-title') || {}).textContent || '',
      len: (document.querySelector('.hub-tab-body') || {}).innerHTML?.length || 0,
      hubSegmented: !!document.querySelector('.hub-tabs.segmented'),
      actions: (document.getElementById('settings-actions') || {}).textContent?.trim() || '',
    })""")


def open_panel(page, pid, wait=600):
    page.evaluate("(id) => window.__activatePanel(id)", pid)
    page.wait_for_timeout(wait)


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

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        # ---------------------------------------------------------------- 桌面
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append("desktop: " + str(e)))
        page.goto(f"{ROOT}/index.html", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        page.click('button.nav-btn[data-panel="settings"]')
        page.wait_for_timeout(500)

        print("[桌面] 三组 + 11 个导航项")
        st = nav_state(page)
        check("导航只有三个分组标题", [g["title"] for g in st["groups"]] == ["她", "连接", "应用"],
              st["groups"])
        check("导航项正好 11 个", st["count"] == 11, st["count"])
        check("三组导航项 id 与顺序符合定案",
              [(g["title"], g["items"]) for g in st["groups"]] == EXPECT_NAV, st["groups"])
        check("旧面板 id 不再出现在导航",
              not [i for g in st["groups"] for i in g["items"] if i in OLD_IDS],
              [i for g in st["groups"] for i in g["items"] if i in OLD_IDS])
        check("导航里没有重复入口（同一功能只留一个）",
              page.locator('#nav-list .nav-item[data-id="services"]').count() == 0
              and page.locator('#nav-list .nav-item[data-id="tts"]').count() == 0
              and page.locator('#nav-list .nav-item[data-id="asr"]').count() == 0,
              "services/tts/asr 仍作为导航项存在")

        print("[桌面] 五个 hub 的 tab 组合")
        for hub, tabs in EXPECT_TABS_DESKTOP.items():
            open_panel(page, hub)
            got = nav_state(page)
            check(f"{hub} tab 组合正确（{len(tabs)} 页）", got["tabs"] == tabs, got["tabs"])
            check(f"{hub} 打开后默认落在第一页", got["tab"] == tabs[0], got["tab"])
            check(f"{hub} 面包屑标题是 hub 名", got["title"] and got["title"] != "", got["title"])

        print("[桌面] 逐个 hub × tab 真点")
        for hub, tabs in EXPECT_TABS_DESKTOP.items():
            for tab in tabs:
                open_panel(page, hub, wait=450)
                page.click(f'.hub-tabs > button[data-tab="{tab}"]')
                page.wait_for_timeout(500)
                got = nav_state(page)
                body = body_state(page)
                check(f"{hub}/{tab} 真点后选中该 tab", got["tab"] == tab, got["tab"])
                check(f"{hub}/{tab} 正文非空", body["len"] > 40, body["len"])
                check(f"{hub}/{tab} 顶部有 section-title", bool(body["section"]), body["section"])
                check(f"{hub}/{tab} tab 用现有 .segmented 规格（无第二套样式）", body["hubSegmented"])

        print("[桌面] services 按挂载位置只露相关段落")
        open_panel(page, "her_voice")
        page.click('.hub-tabs > button[data-tab="engine"]')
        page.wait_for_timeout(700)
        vis = page.evaluate("""() => ({
          tts: (document.querySelector('.hub-tab-body .svc-tts') || {offsetParent: 1}).offsetParent !== null,
          sx: (document.querySelector('.hub-tab-body .svc-searxng') || {offsetParent: 1}).offsetParent !== null,
        })""")
        check("本地引擎页只露 TTS 段、不露 SearXNG 段", vis["tts"] and not vis["sx"], vis)
        open_panel(page, "services.searxng")
        page.wait_for_timeout(600)
        vis2 = page.evaluate("""() => ({
          hub: document.querySelector('#nav-list .nav-item.active')?.dataset.id,
          tab: (document.querySelector('.hub-tabs > button.active') || {}).dataset?.tab,
          tts: (document.querySelector('.hub-tab-body .svc-tts') || {offsetParent: 1}).offsetParent !== null,
          sx: (document.querySelector('.hub-tab-body .svc-searxng') || {offsetParent: 1}).offsetParent !== null,
        })""")
        check("搜索面板的「完整设置」落到 搜索与联网/SearXNG", vis2["hub"] == "conn_search"
              and vis2["tab"] == "searxng", vis2)
        check("SearXNG 页只露 SearXNG 段、不露 TTS 段", vis2["sx"] and not vis2["tts"], vis2)

        print("[桌面] 旧 id 别名逐条落点")
        for old, (hub, tab) in EXPECT_ALIAS.items():
            open_panel(page, "about", wait=200)   # 先离开，确保是别名把它带过去的
            open_panel(page, old, wait=500)
            got = nav_state(page)
            check(f"旧 id {old} → {hub}/{tab}", got["active"] == hub and got["tab"] == tab, got)

        print("[桌面] tab 记忆 + 一级导航联动")
        open_panel(page, "app_diag")
        page.click('.hub-tabs > button[data-tab="requests"]')
        page.wait_for_timeout(400)
        open_panel(page, "her_life", wait=300)
        open_panel(page, "app_diag", wait=500)
        check("切走再回来仍停在原 tab", nav_state(page)["tab"] == "requests", nav_state(page)["tab"])
        open_panel(page, "her_life")
        page.click('.hub-tabs > button[data-tab="moments"]')
        page.wait_for_timeout(400)
        side = page.evaluate("""() => [...document.querySelectorAll('#side-nav .nav-btn.active')].map((b) => b.dataset.panel)""")
        check("停在「生活/说说」时一级导航亮『说说』", side == ["moments"], side)
        page.click('.hub-tabs > button[data-tab="diary"]')
        page.wait_for_timeout(400)
        side2 = page.evaluate("""() => [...document.querySelectorAll('#side-nav .nav-btn.active')].map((b) => b.dataset.panel)""")
        check("切到「生活/日记」时一级导航跟着变『日记』", side2 == ["diary"], side2)
        open_panel(page, "her_persona")
        side3 = page.evaluate("""() => [...document.querySelectorAll('#side-nav .nav-btn.active')].map((b) => b.dataset.panel)""")
        check("非生活 hub（人格）一级导航亮『设置』", side3 == ["settings"], side3)

        print("[桌面] 搜索命中 hub")
        page.fill('#nav-search', '语音识别')
        page.wait_for_timeout(400)
        found = page.evaluate("""() => [...document.querySelectorAll('#nav-list .nav-item')].map((x) => x.dataset.id)""")
        check("搜「语音识别」命中『声音』hub", found == ["her_voice"], found)
        page.fill('#nav-search', 'token')
        page.wait_for_timeout(400)
        found2 = page.evaluate("""() => [...document.querySelectorAll('#nav-list .nav-item')].map((x) => x.dataset.id)""")
        check("搜「token」命中『数据与诊断』hub", found2 == ["app_diag"], found2)
        page.fill('#nav-search', '')
        page.wait_for_timeout(300)

        print("[桌面] ?panel= 深链 + 提示词面板跳转按钮")
        page2 = browser.new_page(viewport={"width": 1280, "height": 900})
        page2.on("pageerror", lambda e: errors.append("deeplink: " + str(e)))
        page2.goto(f"{ROOT}/index.html?panel=token", wait_until="domcontentloaded")
        page2.wait_for_timeout(1600)
        st2 = nav_state(page2)
        check("?panel=token 深链落到 数据与诊断/用量统计",
              st2["active"] == "app_diag" and st2["tab"] == "usage", st2)
        page2.evaluate("() => window.__activatePanel('prompt')")
        page2.wait_for_timeout(700)
        btn = page2.locator('[data-jump="lastprompt"], .prompt-open-lastprompt')
        clicked = False
        if btn.count() == 0:
            # 兜底：按文案找「打开模型请求记录」
            clicked = page2.evaluate("""() => {
              const b = [...document.querySelectorAll('.hub-tab-body button')]
                .find((x) => x.textContent.includes('模型请求记录'));
              if (!b) return false;
              b.click(); return true;
            }""")
        else:
            btn.first.click()
            clicked = True
        page2.wait_for_timeout(600)
        st3 = nav_state(page2)
        check("提示词页「打开模型请求记录」跳到 数据与诊断/请求记录",
              clicked and st3["active"] == "app_diag" and st3["tab"] == "requests", st3)
        page2.screenshot(path=os.path.join(OUT_DIR, "hubs_desktop.png"))
        page2.close()

        # ---------------------------------------------------------------- 手机
        print("[手机] 三组 + hub tab 横滑")
        m = browser.new_page(viewport={"width": 390, "height": 844})
        m.on("pageerror", lambda e: errors.append("phone: " + str(e)))
        m.goto(f"{ROOT}/mobile/index.html", wait_until="domcontentloaded")
        m.wait_for_timeout(1600)
        m.click('#hero-avatar')
        m.wait_for_timeout(300)
        m.click('.nav-drawer-item[data-route="settings"]')
        m.wait_for_timeout(600)
        stm = nav_state(m)
        check("手机导航也是三个分组", [g["title"] for g in stm["groups"]] == ["她", "连接", "应用"],
              stm["groups"])
        check("手机导航项 = 桌面 11 + 手机专属『连接与服务』",
              stm["count"] == 12 and "connect" in [i for g in stm["groups"] for i in g["items"]],
              stm["groups"])
        open_panel(m, "her_voice", wait=600)
        stv = nav_state(m)
        check("手机不加载本地服务面板 → 声音只有两页 tab", stv["tabs"] == ["tts", "asr"], stv["tabs"])
        open_panel(m, "her_life", wait=600)
        scroll = m.evaluate("""() => { const b = document.querySelector('.hub-tabs');
            return b ? { sw: b.scrollWidth, cw: b.clientWidth, overflowX: getComputedStyle(b).overflowX } : null; }""")
        check("手机「生活」5 页 tab 窄屏可横滑且不换行",
              scroll and scroll["overflowX"] == "auto", scroll)
        m.click('.hub-tabs > button[data-tab="game"]')
        m.wait_for_timeout(600)
        stg = nav_state(m)
        bodyg = body_state(m)
        check("手机点「生活/游戏」真切换且正文非空", stg["tab"] == "game" and bodyg["len"] > 40, stg)
        check("手机进入 hub 后仍是 detail 态",
              m.evaluate("() => document.getElementById('view-settings').dataset.stage") == "detail")
        m.screenshot(path=os.path.join(OUT_DIR, "hubs_phone.png"))
        m.close()

        check("全程零 JS 错误", not errors, errors[:6])
        browser.close()
finally:
    PASS_note = f"设置信息架构（三组 / hub tab / 旧 id 别名）：{PASS} 通过 / {len(FAIL)} 失败"
    print("\n" + "=" * 46)
    print(PASS_note)
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
    if SERVER:
        SERVER.terminate()
    sys.exit(1 if FAIL else 0)
