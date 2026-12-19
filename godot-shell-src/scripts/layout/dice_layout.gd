class_name DiceLayout
## 由视觉稿自动提取（tools/mockup_rects.js + tools/rects_to_gd.py），勿手改。
## 来源稿：tools/dice_mockup_land.html（横屏 1440×900，v2 重做）/ tools/dice_mockup_port.html（竖屏 720×1280，未改）。
## 提取时间：2026-12-10 01:00 (+08:00)。几何变更 = 改视觉稿 → 重跑提取 → 重新生成，场景代码零魔数。
## 画板：横屏 [1440, 900] / 竖屏 [720, 1280]。
## 契约键 16 个：topbar / table / felt / idcard_her / badge_her / bubble_her / slots_her /
## red_die_her / center_band / slots_me / red_die_me / hand_me / action / reroll_count /
## btn_ready / chatline。hallmark / band_marker 为可选新增键，渲染器缺键时兜底，不参与既有契约。
const RECTS_LAND := {
	"topbar": [0, 0, 1440, 48],
	"table": [20, 60, 1400, 780],
	"felt": [30, 70, 1380, 760],
	"idcard_her": [44, 84, 280, 104],
	"badge_her": [304, 76, 60, 60],
	"bubble_her": [44, 200, 280, 56],
	"slots_her": [44, 284, 280, 220],
	"red_die_her": [52, 292, 64, 64],
	"center_band": [610, 92, 220, 668],
	"slots_me": [1116, 284, 280, 220],
	"red_die_me": [1124, 292, 64, 64],
	"hand_me": [1116, 528, 280, 120],
	"action": [30, 756, 1380, 66],
	"reroll_count": [47, 767, 930, 44],
	"btn_ready": [993, 766, 400, 46],
	"chatline": [0, 852, 1440, 48],
	"hallmark": [500, 66, 440, 26],
	"band_marker": [687, 409.6, 68, 30]
}
const RECTS_PORT := {
	"topbar": [0, 0, 720, 48],
	"table": [16, 56, 688, 1176],
	"felt": [24, 64, 672, 1160],
	"idcard_her": [28, 76, 250, 96],
	"badge_her": [258, 68, 64, 64],
	"bubble_her": [292, 82, 400, 56],
	"slots_her": [28, 188, 664, 132],
	"red_die_her": [604, 208, 72, 72],
	"center_band": [3, 348, 714, 120],
	"slots_me": [28, 500, 664, 132],
	"red_die_me": [28, 520, 72, 72],
	"hand_me": [116, 660, 576, 112],
	"action": [28, 1000, 664, 110],
	"reroll_count": [28, 1020, 280, 70],
	"btn_ready": [412, 1020, 280, 70],
	"chatline": [0, 1232, 720, 48]
}

## 按当前画板取表：landscape=true 横屏，false 竖屏。
static func pick(landscape: bool) -> Dictionary:
	return RECTS_LAND if landscape else RECTS_PORT
