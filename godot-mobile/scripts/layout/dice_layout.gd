class_name DiceLayoutMobile
## 手机工程竖屏画板（720×1280）。由 tools/dice_rects_port.json 提取，勿手改。
## 桌面工程 godot-shell-src/scripts/layout/dice_layout.gd 保持原样，本文件为手机副本。
## 几何变更 = 改视觉稿 → 重跑提取 → 重新生成，场景代码零魔数。
const RECTS := {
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
	"chatline": [0, 1232, 720, 48],
}

## 手机只有竖屏一套表；保留 pick() 签名以复用桌体调用，入参忽略。
static func pick(_landscape: bool) -> Dictionary:
	return RECTS
