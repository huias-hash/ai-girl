class_name BlackjackLayoutMobile
## 手机工程竖屏画板（720×1280）。由 tools/blackjack_rects_port.json 提取，勿手改。
## 桌面工程 godot-shell-src/scripts/layout/blackjack_layout.gd 保持原样，本文件为手机副本。
## 几何变更 = 改视觉稿 → 重跑提取 → 重新生成，场景代码零魔数。
const RECTS := {
	"topbar": [0, 0, 720, 48],
	"table": [16, 56, 688, 1176],
	"felt": [24, 64, 672, 1160],
	"corner_her": [28, 134, 300, 92],
	"idcard_her": [28, 134, 300, 92],
	"badge_her": [336, 126, 64, 64],
	"bubble_her": [412, 134, 280, 96],
	"hallmark": [64, 68, 592, 46],
	"seat_dealer": [28, 236, 664, 120],
	"cards_dealer": [287, 246, 146, 122],
	"score_dealer": [447, 282, 64, 34],
	"center_pot": [250, 376, 220, 50],
	"phase_text": [300, 434, 120, 16],
	"deck": [484, 372, 182, 128],
	"seat_player": [28, 484, 664, 120],
	"cards_player": [287, 494, 146, 122],
	"score_player": [447, 530, 64, 34],
	"flash_player": [370, 468, 30, 30],
	"corner_me": [28, 698, 300, 92],
	"idcard_me": [28, 698, 300, 92],
	"controls": [16, 806, 688, 110],
	"chips_row": [267, 839, 220, 46],
	"chatline": [0, 1232, 720, 48],
}

## 手机只有竖屏一套表；保留 pick() 签名以复用桌体调用，入参忽略。
static func pick(_landscape: bool) -> Dictionary:
	return RECTS
