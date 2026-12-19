extends Control
## 卡牌战斗牌桌（G2 详设）—— 表现层照《21点》同族范式：呢绒牌桌 / HUD 双面板 /
## 中央命运轮 + 灵场指示 / 打字机台词条 / 结算横幅 / 筹码架行动条 / 牌桌聊天 /
## 记录抽屉 / 玩法教程 / 两段式放弃。音效沿用壳内 Kenney 套件（21点 组 + Sci-Fi 组）。
##
## 快照契约（games/cardbattle.py state_payload，G2 §5 字段冻结）：
##   phase: betting|player_turn|dealer_turn|settled|abandoned
##   you/her: hp/energy/shield/double_mark/desperate/skills/hand(you)/hand_count(her)…
##   fortune/aura/announce/seq/last_event 为演出键：seq 变化才播增量。
##   她的手牌物理不出后端。v1.3：同名≥2 可融合·精版；护盾为护盾量池。
## 协议：game_start{game_type}/game_bet{amount}/game_action{action,params}，状态全靠推送。
## 演出契约：命运轮新转盘（seq+event 去重）先转 2.2s 再统一揭示（期间快照/台词扣住）。

const HAND_MAX := 7
const CARD_W := 150.0    # 稿 .cb-card 150×196（代码尺寸为准）
const CARD_H := 196.0
const CARD_STEP := 164.0  # 稿 .cb-handrow gap 14（150 + 14）
const BACK_STEP := 72.0   # 稿 .cb-herhand .row gap 10（62 宽 + 10）
const BACK_SCALE := 0.7209  # 稿 .cb-mini 62×88 = CardView 86×122 × 0.7209

# 展示口径 = 后端 games/cardbattle.py FUSION_UNIT 每张基准（轻4/重8/盾6/治7）
const CARD_UNIT := {"light": 4, "heavy": 8, "shield": 6, "heal": 7}
const CARD_STAT_WORD := {"light": "攻", "heavy": "攻", "shield": "盾", "heal": "治",
		"disrupt": "弃"}

const AURA_BANS := {
	"ban_shield": ["shield"],
	"ban_heal": ["heal"],
	"ban_attack": ["light", "heavy"],
}

const PHASE_CHIP := {
	"betting": "等待下注",
	"player_turn": "行动中",
	"dealer_turn": "她回合",
	"settled": "结算",
	"abandoned": "已弃局",
}

# 火漆状态徽章词（稿 .badge-state；cb 稿样例=「等待中 WAITING」）
const CB_BADGE := {
	"betting": ["押注中", "BETTING"],
	"player_turn": ["等待中", "WAITING"],
	"dealer_turn": ["行动中", "ACTING"],
	"settled": ["结算", "SETTLED"],
	"abandoned": ["已弃局", "FOLDED"],
}

# 演出语义色（B9 收编到 UIKit.COL_CARD_*；静态 var 运行时取色，故 _ready 装填）
var ANN_COLORS: Dictionary = {}

var snap: Dictionary = {}
var prev_snap: Dictionary = {}
var busy := false
var _entered := false
var _auto_start_pending := true
# 下注共享态（多牌回合后结算：同注/翻倍走 _auto_mode 自动下注）
var pending_bet := 0
var _bet_min := 10
var _bet_cap := 1000
var _last_bet := 0
var _auto_mode := ""          # 'same' | 'double' | ''
# 卡牌选择（player_turn）
var _selected := -1
# 命运轮悬念（P14 同款：转盘期间扣快照/台词，转完统一揭示；(seq,event) 去重防重放）
var _spin_lock := false
var _held_snap: Dictionary = {}
var _pending_comments: Array = []
var _last_spin_key := ""
var _last_announce_key := ""
# 结算表现
var _banner_tw: Tween
var _last_delta := 0
var _has_delta := false

# 节点引用
var balance_label: Label
var my_count_label: Label          # 我的 ID 卡余额计数 pill（稿 .idc-count）
var fachip_me: Label
# 她 ID 卡（v2：状态浮岛并入 ID 卡）
var her_card: IdCard
var her_hp_bar: HPBar
var her_hp_num: Label
var her_pips: EnergyPips
var her_buffs: HBoxContainer
var her_skills_label: Label
var her_deck_label: Label
var her_hand_area: Control
# 我 ID 卡
var my_card: IdCard
var my_hp_bar: HPBar
var my_hp_num: Label
var my_pips: EnergyPips
var my_buffs: HBoxContainer
var my_deck_label: Label
var my_recent_label: Label
# 中央
var pill_bet: Label
var duo: DuoCard                   # 出牌预估双色结算牌（稿 .duo：攻×倍率=伤害）
var wheel: Control
var fortune_label: Label
var fortune_pill: PanelContainer
var aura_label: Label
var aura_pill: PanelContainer
var chat_stack: ChatStack   # 她头像角区对话气泡组（回合台词+聊天回复统一，09-26 定案）
var sys_label: Label
var sys_pill: PanelContainer
var announce_panel: PanelContainer
var announce_label: Label
var _announce_tw: Tween
var banner: GradientPanel
var banner_dim: ColorRect
var banner_star: Control
var banner_main: Label
var banner_amt: Label
var banner_sub: Label
# 手牌
var you_hand_area: Control
var card_views: Array = []
# 行动条
var action_bar: GradientPanel
var main_bar: GradientPanel
var bet_group: VBoxContainer
var deal_btn: LuxButton
var div_bet: Control
var act_group: VBoxContainer
var main_group: VBoxContainer
var div_act: Control
var div_act2: Control
var sel_info: Label
var roulette_btn: LuxButton
var allin_btn: LuxButton
var reroll_btn: LuxButton
var desp_btn: LuxButton
var fuse_btn: LuxButton
var play_btn: LuxButton
var swap_btn: LuxButton
var end_btn: LuxButton
var mid_hint: Label
var rule_label: Label
var settled_group: HBoxContainer
var same_btn: LuxButton
var double_btn: LuxButton
var change_btn: LuxButton
var abandoned_group: HBoxContainer
var chip_wrappers: Array = []
# 表现层
var felt: FeltTable
var fx_layer: Control
var rules_overlay: Control = null
# 外壳：聊天条 / 记录抽屉 / 放弃
var chat_input: LineEdit
var chat_send: LuxButton
var _chat_waiting := false
var records_btn: LuxButton
var abandon_btn: LuxButton
var abandon_armed := false
var rules_btn: LuxButton
var records_drawer: RecordsDrawer   # 2026-12-05 改版：换共享组件

# 竖屏 1:1 容器：子件直接落 layout 矩形；不再做横版整幅等比缩放（杜绝中段横条+上下留白）。
var _stage: Control
var _ambient: Control


## 全屏环境毡面：stage 之外的上下波段画径向三层毡面 + 暗角，避免纯灰画布观感。
class AmbientFelt extends Control:
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_TOP_LEFT)
		var tex := UIKit.radial_tex(
				[[0.0, UIKit.COL_FELT_HI], [0.52, UIKit.COL_FELT],
				 [0.84, UIKit.COL_FELT_LO], [1.0, UIKit.COL_FELT_LO.darkened(0.28)]],
				Vector2(0.5, 0.42), Vector2(0.5, 1.0), 256)
		add_child(UIKit.tex_rect(tex))
		var vig := UIKit.radial_tex(
				[[0.0, Color(0, 0, 0, 0.0)], [0.55, Color(0, 0, 0, 0.0)],
				 [1.0, UIKit.COL_FELT_SHADE]],
				Vector2(0.5, 0.45), Vector2(0.5, 1.0), 256)
		add_child(UIKit.tex_rect(vig))

	func _draw() -> void:
		pass


# ============================================================
# 内件：战斗卡牌 / HP 条 / 能量 pips / 命运轮盘
# ============================================================
class BattleCardView extends Control:
	## 卡战斗卡面（150×196）：费用角标 + 程序化图标 + 名称；选中描边上浮、灵场封印、能量不足置灰。
	signal picked(index: int)

	static func kind_tint(kind: String) -> Color:
		match kind:
			"light": return UIKit.COL_CARD_LIGHT
			"heavy": return UIKit.COL_CARD_HEAVY
			"shield": return UIKit.COL_CARD_KIND_SHIELD
			"heal": return UIKit.COL_CARD_KIND_HEAL
			"disrupt": return UIKit.COL_CARD_KIND_DISRUPT
		return UIKit.COL_GOLD

	var card := {}
	var index := -1
	var selected := false
	var banned := false
	var poor := false

	func _init(c: Dictionary, i: int) -> void:
		card = c
		index = i
		custom_minimum_size = Vector2(CARD_W, CARD_H)   # 稿 .cb-card 150×196（代码尺寸为准）
		size = Vector2(CARD_W, CARD_H)
		pivot_offset = size * 0.5
		focus_mode = Control.FOCUS_NONE   # 焦点归手牌组统一游标，单牌不独立聚焦
		mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND

	func _gui_input(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed \
				and ev.button_index == MOUSE_BUTTON_LEFT:
			picked.emit(index)

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var kind := str(card.get("kind", ""))
		var tint: Color = kind_tint(kind)
		# 厚度落影 + 白面（稿 .cb-card：radius 14 + 1.5px var(--card-ink) 墨线
		# + 0 4px 0 black .18 厚度底边）
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.18), Color.TRANSPARENT, 14),
				Rect2(Vector2(0, 4), size))
		draw_style_box(UIKit.flat(UIKit.COL_CARD_FACE,
				UIKit.COL_INK if not banned else UIKit.COL_CARD_WHEEL,
				14, 2.0 if banned else 1.5), r)
		if fused() and not banned:
			draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_FX_GOLD, 14, 2.0), r)
		# 费用角标块（稿 .cost：30px accent 方块 r-xs 4 挂卡左上角外缘，
		# 2px 白边 + 1.5px 墨线外圈 + 白字）
		var cost := str(int(card.get("cost", 0)))
		draw_style_box(UIKit.flat(UIKit.COL_INK, Color.TRANSPARENT, 4),
				Rect2(-10, -10, 32, 32))
		draw_style_box(UIKit.flat(UIKit.COL_HER, Color.WHITE, 4, 2),
				Rect2(-9, -9, 30, 30))
		draw_string(UIKit.font_bold(), Vector2(0, 12), cost,
				HORIZONTAL_ALIGNMENT_CENTER, 12, 15, Color.WHITE)
		# 墨色名牌条（稿 .plate：margin 26px 10px 0，墨底白字 12/500，条高 24）
		draw_style_box(UIKit.flat(ThemeTokens.CARD_INK, Color.TRANSPARENT, 6),
				Rect2(10, 26, size.x - 20, 24))
		draw_string(UIKit.font_bold(), Vector2(0, 42), str(card.get("name", "")),
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 12, Color.WHITE)
		# 大图标（稿 .icon 42px 居中）
		draw_kind_icon(self, kind, Vector2(size.x * 0.5, 112.0), 44.0, tint.darkened(0.1))
		# mono 数值行（稿 .stats：上虚线分隔 + 两端数值；说明文字不上牌面；数值 14/600）
		var ly := size.y - 44.0
		var t := 0.0
		while t < size.x - 24.0:
			draw_line(Vector2(12 + t, ly), Vector2(12 + minf(t + 4.0, size.x - 24.0), ly),
					UIKit.COL_BORDER_STRONG, 1.5)
			t += 7.0
		draw_string(UIKit.font_bold(), Vector2(14, size.y - 22), _stat_text(),
				HORIZONTAL_ALIGNMENT_LEFT, -1, 14, ThemeTokens.CARD_INK)
		draw_string(UIKit.font_bold(), Vector2(size.x - 14, size.y - 22),
				"费 %d" % int(card.get("cost", 0)),
				HORIZONTAL_ALIGNMENT_RIGHT, -1, 14, ThemeTokens.CARD_INK)
		# 灵场封印：暗紫罩 + 禁止斜杠
		if banned:
			draw_style_box(UIKit.flat(Color(0.2, 0.1, 0.3, 0.55), Color.TRANSPARENT, 14), r)
			draw_arc(Vector2(size.x * 0.5, size.y * 0.5), 26.0, 0, TAU, 32,
					UIKit.COL_CARD_WHEEL, 3.0)
			draw_line(Vector2(size.x * 0.5 - 18.0, size.y * 0.5 + 18.0),
					Vector2(size.x * 0.5 + 18.0, size.y * 0.5 - 18.0),
					UIKit.COL_CARD_WHEEL, 3.0)
		# 选中态（§7.4：整卡 3px 主色描边 + 上浮 6px；弃旧半径圆弧）
		if selected:
			draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_HER, 14, 3), r)

	## 数值行左值（展示口径 = 后端 FUSION_UNIT 基准；融合按 UNIT*n+(n-1)*2）
	func _stat_text() -> String:
		var kind := str(card.get("kind", ""))
		var word := str(CARD_STAT_WORD.get(kind, ""))
		if word == "":
			return ""
		var tier := int(card.get("tier", 0))
		if tier >= 2:
			var v := int(CARD_UNIT.get(kind, 0)) * tier + (tier - 1) * 2
			return "%s %d" % [word, v]
		return "%s %d" % [word, int(CARD_UNIT.get(kind, 0))]

	func fused() -> bool:
		return int(card.get("tier", 0)) >= 2

	static func draw_kind_icon(ci: CanvasItem, kind: String, c: Vector2, s: float,
			col: Color) -> void:
		## 程序化卡牌图标（对齐 renderers/cardbattle.js 的 SVG 语义）。
		var k := s / 48.0
		match kind:
			"light":
				# 直剑：刃 + 护手 + 柄
				ci.draw_line(c + Vector2(0, -20) * k, c + Vector2(0, 8) * k, col, 4.0 * k)
				ci.draw_colored_polygon(PackedVector2Array([
					c + Vector2(0, -24) * k, c + Vector2(4, -14) * k, c + Vector2(-4, -14) * k]), col)
				ci.draw_line(c + Vector2(-9, 10) * k, c + Vector2(9, 10) * k, col, 3.0 * k)
				ci.draw_line(c + Vector2(0, 10) * k, c + Vector2(0, 20) * k, col, 3.5 * k)
				ci.draw_circle(c + Vector2(0, 22) * k, 2.6 * k, col)
			"heavy":
				# 斜重剑
				ci.draw_line(c + Vector2(-14, 14) * k, c + Vector2(13, -13) * k, col, 5.5 * k)
				ci.draw_colored_polygon(PackedVector2Array([
					c + Vector2(13, -13) * k, c + Vector2(20, -20) * k, c + Vector2(15, -21) * k,
					c + Vector2(11, -15) * k]), col)
				ci.draw_line(c + Vector2(-16, 6) * k, c + Vector2(-6, 16) * k, col, 3.4 * k)
				ci.draw_circle(c + Vector2(-16, 16) * k, 3.0 * k, col)
			"shield":
				# 盾形：平顶圆肩收尖底
				var pts := PackedVector2Array([
					c + Vector2(-13, -16) * k, c + Vector2(13, -16) * k,
					c + Vector2(13, 2) * k, c + Vector2(0, 20) * k,
					c + Vector2(-13, 2) * k])
				var outline := pts.duplicate()
				outline.append(pts[0])
				ci.draw_colored_polygon(pts, Color(col, 0.22))
				ci.draw_polyline(outline, col, 3.0 * k)
				ci.draw_line(c + Vector2(0, -9) * k, c + Vector2(0, 6) * k, col, 2.4 * k)
			"heal":
				UIKit.draw_suit(ci, "♥", c, 30.0 * k, col)
			"disrupt":
				# 剪刀：双圆 + 交叉刃
				ci.draw_arc(c + Vector2(-11, -10) * k, 5.6 * k, 0, TAU, 20, col, 2.4 * k)
				ci.draw_arc(c + Vector2(-11, 10) * k, 5.6 * k, 0, TAU, 20, col, 2.4 * k)
				ci.draw_line(c + Vector2(-6, -7) * k, c + Vector2(16, 14) * k, col, 2.8 * k)
				ci.draw_line(c + Vector2(-6, 7) * k, c + Vector2(16, -14) * k, col, 2.8 * k)


class HerBackCard extends Control:
	## 她的手牌背面（§7.4 视觉语言：COL_FILL_1 底 + 保留 ±45° 菱纹；
	## 不共用扑克桌砖红牌背 CardView）。尺寸同 CardView 86×122，缩放由外层处理。
	func _init() -> void:
		custom_minimum_size = Vector2(CardView.W, CardView.H)
		size = Vector2(CardView.W, CardView.H)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		draw_style_box(UIKit.flat(UIKit.COL_FILL_1, UIKit.COL_BORDER_STRONG, 10, 1.5), r)
		var band := r.grow(-6.0)
		var pat := Color(UIKit.COL_TEXT_3, 0.22)
		UIKit.draw_diag_bands(self, band, 10.0, 2.0, PI / 4.0, pat)
		UIKit.draw_diag_bands(self, band, 10.0, 2.0, -PI / 4.0, pat)


class HandRack extends Control:
	## 手牌组（D 批键盘可达）：整组单一焦点，左右方向键移动选中游标、
	## Enter/Space 出牌；单牌不独立聚焦。焦点态画 3px focus_ring 外环。
	func _draw() -> void:
		if has_focus():
			var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 14, 3)
			draw_style_box(ring, Rect2(Vector2.ZERO, size).grow(3.0))


class HPBar extends Control:
	## 分段血条（批二v2步3a-3，稿 §5h .hpseg / 04 Cobalt Core：弃连续条，10 段格；
	## 当前段=--seg-fill 绿，低血 ≤1/3=--seg-low 红，空段=--seg-empty 内凹）。
	var hp := 30
	var max_hp := 30

	func _init() -> void:
		custom_minimum_size = Vector2(150, 14)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func set_hp(h: int, m: int) -> void:
		hp = h
		max_hp = maxi(m, 1)
		queue_redraw()

	func _draw() -> void:
		var n := 10
		var gap := 2.0
		var seg_w := (size.x - gap * float(n - 1)) / float(n)
		var pct := clampf(float(hp) / float(max_hp), 0.0, 1.0)
		var fill := pct * float(n)
		var col := UIKit.COL_WIN if pct > 0.33 else UIKit.COL_LOSE
		for i in n:
			var rc := Rect2(Vector2(float(i) * (seg_w + gap), 0), Vector2(seg_w, size.y))
			if float(i) + 1.0 <= fill:
				draw_style_box(UIKit.flat(col, Color.TRANSPARENT, 4), rc)
				var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.35), 4, 1)
				hi.border_width_left = 0
				hi.border_width_right = 0
				hi.border_width_bottom = 0
				draw_style_box(hi, rc)
			elif float(i) < fill:
				# 尾段部分填充
				var frac := fill - float(i)
				draw_style_box(UIKit.flat(col, Color.TRANSPARENT, 4),
						Rect2(rc.position, Vector2(maxf(seg_w * frac, 2.0), size.y)))
			else:
				draw_style_box(UIKit.flat(UIKit.COL_SEG_EMPTY, Color.TRANSPARENT, 4), rc)


class EnergyPips extends Control:
	## 能量格（批二v2步3a-3，稿 §5h .pips/.pip：11px 圆角方 r4；
	## 亮=--gold + 内亮面，空=--seg-empty）
	var value := 0
	var cap := 4

	func _init() -> void:
		custom_minimum_size = Vector2(96, 14)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func set_en(v: int, m: int) -> void:
		value = v
		cap = m
		queue_redraw()

	func _draw() -> void:
		var d := 11.0
		for i in cap:
			var rc := Rect2(Vector2(float(i) * (d + 4.0), (size.y - d) * 0.5), Vector2(d, d))
			if i < value:
				var halo := UIKit.flat(Color(UIKit.COL_PRIZE, 0.35), Color.TRANSPARENT, 6)
				draw_style_box(halo, rc.grow(2.0))
				draw_style_box(UIKit.flat(UIKit.COL_PRIZE, Color.TRANSPARENT, 4), rc)
				draw_style_box(UIKit.flat(UIKit.COL_PRIZE.lightened(0.30), Color.TRANSPARENT, 4),
						rc.grow(-2.5))
			else:
				draw_style_box(UIKit.flat(UIKit.COL_SEG_EMPTY, Color.TRANSPARENT, 4), rc)


class WheelDisc extends Control:
	## 命运轮盘（稿 .cb-turn .wheel：64px surface 盘 + 5px --idc-me 钢青粗环；
	## 旋转由 tween 驱动）
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		custom_minimum_size = Vector2(64, 64)

	func _draw() -> void:
		var r := size.x * 0.5 - 3.0
		var c := size * 0.5
		draw_circle(c, r + 3.0, UIKit.COL_ME)   # 钢青粗环（稿 border 5px var(--idc-me)）
		draw_circle(c, r - 2.0, UIKit.COL_PANEL)
		for i in 6:
			var a := TAU * float(i) / 6.0
			draw_line(c, c + Vector2(cos(a), sin(a)) * (r - 4.0), UIKit.COL_BORDER, 2.0)
		draw_circle(c, 6.0, UIKit.COL_TEXT_2)
		draw_circle(c + Vector2(0, -r + 8.0), 2.6, UIKit.COL_FX_GOLD)


# ============================================================
# 构建
# ============================================================
func _ready() -> void:
	ANN_COLORS = {
		"attack": UIKit.COL_CARD_ATTACK, "block": UIKit.COL_CARD_BLOCK,
		"shield": UIKit.COL_CARD_SHIELD, "heal": UIKit.COL_CARD_HEAL,
		"fusion": UIKit.COL_CARD_FUSION, "disrupt": UIKit.COL_CARD_DISRUPT,
		"skill": UIKit.COL_CARD_SKILL, "wheel": UIKit.COL_CARD_WHEEL,
		"desperate": UIKit.COL_CARD_DESPERATE,
	}
	FLY_KIND_TINT = {
		"attack": UIKit.COL_CARD_ATTACK, "heal": UIKit.COL_CARD_KIND_HEAL,
		"block": UIKit.COL_CARD_BLOCK, "disrupt": UIKit.COL_CARD_KIND_DISRUPT,
	}
	# 全屏环境毡面：竖屏下 stage 之外的上下波段是毡面/暖木延伸，不是纯灰画布。
	_ambient = AmbientFelt.new()
	add_child(_ambient)
	_build_stage()
	_build_topbar()

	felt = FeltTable.new("CARDBATTLE · 命运轮每 3 回合转动 · 连出每张 +1⚡ · 赢家通吃")
	UIKit.place(felt, CardbattleLayout.RECTS, "table")
	_stage.add_child(felt)

	_build_her_hud()
	_build_her_hand()
	_build_center()
	_build_banner()
	_build_my_hand()
	_build_my_hud()
	_build_action_bar()
	_build_chat_bar()
	_build_records_drawer()

	fx_layer = Control.new()
	fx_layer.set_anchors_preset(Control.PRESET_FULL_RECT)
	fx_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.add_child(fx_layer)
	get_viewport().size_changed.connect(_on_resize)


## layout 语义块 → FeltTable（"table" 块）本地坐标
func _ly(key: String) -> Rect2:
	return UIKit.rect_in(CardbattleLayout.RECTS, key, "table")


func _build_stage() -> void:
	_stage = Control.new()
	_stage.name = "Stage"
	_stage.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(_stage)
	_apply_stage_scale()


func _apply_stage_scale() -> void:
	var vp := get_viewport_rect().size
	# 背景显式铺满视口（根节点锚点不一定撑满，避免波段落默认清屏灰）。
	if is_instance_valid(_ambient):
		_ambient.position = Vector2.ZERO
		_ambient.size = vp
	# 竖屏：1:1 不缩放、不平移；几何全部来自 CardbattleLayout.RECTS。
	_stage.scale = Vector2.ONE
	_stage.position = Vector2.ZERO


func _on_resize() -> void:
	pass


func _build_topbar() -> void:
	var tb := UIKit.topbar("卡牌战斗 · 与她对局", GameIcon.new("dot", 10))
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	_stage.add_child(top)
	UIKit.place(top, CardbattleLayout.RECTS, "topbar")
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])
	row.add_child(UIKit.volume_control())
	rules_btn = LuxButton.new("ghost_dark", "玩法", "", "book", Vector2(0, 28), 13)
	rules_btn.icon_px = 16
	rules_btn.pressed.connect(_toggle_rules)
	row.add_child(rules_btn)
	records_btn = LuxButton.new("ghost_dark", "记录", "", "chat", Vector2(0, 28), 13)
	records_btn.icon_px = 16
	records_btn.pressed.connect(_toggle_records)
	row.add_child(records_btn)
	abandon_btn = LuxButton.new("ghost_red", "放弃", "", "", Vector2(0, 28), 13)
	abandon_btn.visible = false
	abandon_btn.pressed.connect(_on_abandon_pressed)
	row.add_child(abandon_btn)
	var leave := LuxButton.new("ghost_dark", "离桌", "", "", Vector2(0, 28), 13)
	leave.pressed.connect(_go_lobby)
	row.add_child(leave)


func _build_her_hud() -> void:
	# v2 稿 §8：ID 卡 = 双人角本体（弃独立状态浮岛 + 角区头像牌）
	her_card = IdCard.new("her")
	# 挂 felt 内 → table 本地坐标；position+size 双赋值（稿块 258×133）——只锚位置
	# 会塌成内容最小宽且徽章按 size.x 定位错位（批二v2修复卡2，同 match3/lobby 的 place）
	UIKit.place_in(her_card, CardbattleLayout.RECTS, "idcard_her", "table")
	felt.add_child(her_card)
	her_card.name_label.text = AvatarView.display_name()   # persona 真名（步3b）
	her_card.state_label.text = "嘴上不服输"
	her_card.make_badge()

	# HP 行（稿 .idc-row：❤ + 分段血条 + 数值）
	var hprow := her_card.add_row("HP")
	her_hp_bar = HPBar.new()
	her_hp_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hprow.add_child(her_hp_bar)
	her_hp_num = UIKit.label("30", 12, UIKit.COL_TEXT_2, true)
	hprow.add_child(her_hp_num)

	# 能量行（稿 ⚡ + 方形能量格）
	var erow := her_card.add_row("能量")
	her_pips = EnergyPips.new()
	erow.add_child(her_pips)
	her_skills_label = UIKit.label("", 11, UIKit.COL_TEXT_3)
	erow.add_child(her_skills_label)

	# 状态徽标行（稿 .buffs：护盾/×2/绝境）
	var buffrow := her_card.add_row()
	her_buffs = HBoxContainer.new()
	her_buffs.add_theme_constant_override("separation", 6)
	buffrow.add_child(her_buffs)
	her_card._fit_height()


func _build_her_hand() -> void:
	# 稿 hand_her 块：她的背面手牌（cb-mini 62×88）挂右上
	her_hand_area = Control.new()
	her_hand_area.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.add_child(her_hand_area)
	UIKit.place(her_hand_area, CardbattleLayout.RECTS, "hand_her")
	var dr := UIKit.rect(CardbattleLayout.RECTS, "deck_her")
	var tr := UIKit.rect(CardbattleLayout.RECTS, "table")
	# 牌库计数（稿 deck_her 块：她手牌下方小 pill；scrim 衬底 + 白字 ≥.92）
	var deckp: PanelContainer = UIKit.pill("牌堆 - · 手牌 -", 11, Color(1, 1, 1, 0.92),
			UIKit.COL_SCRIM, Color(1, 1, 1, 0.18), Vector2(10, 3))[0]
	deckp.position = dr.position - tr.position
	felt.add_child(deckp)
	her_deck_label = deckp.get_child(0)


func _build_center() -> void:
	var band := VBoxContainer.new()
	band.add_theme_constant_override("separation", 7)
	felt.add_child(band)
	# 稿 center_field 块锚位（轮盘 + 奖池行 = 稿 .cb-turn + .bj-pot，gap 22 居中）
	var cf := _ly("center_field")
	band.position = cf.position
	band.size.x = cf.size.x

	# 轮盘 + 押注胶囊 + 出牌预估双色结算牌行（稿 .cb-midrow：wheel 64 + pot + duo，gap 20）
	var hp := HBoxContainer.new()
	hp.alignment = BoxContainer.ALIGNMENT_CENTER
	hp.add_theme_constant_override("separation", 20)
	band.add_child(hp)
	wheel = WheelDisc.new()
	wheel.pivot_offset = Vector2(32, 32)
	hp.add_child(wheel)
	var potp: PanelContainer = UIKit.pill("本局押注 -", 12, Color(1, 1, 1, 0.92),
			UIKit.COL_SCRIM, Color(1, 1, 1, 0.18))[0]
	pill_bet = potp.get_child(0)
	hp.add_child(potp)
	duo = DuoCard.new()
	duo.visible = false
	hp.add_child(duo)

	# 白字一律走 scrim 衬底（规范 §9：白字直落毡面 light 主题只有 2.73:1，未达标）。
	# 标签可见性由调用点 `.visible` 控制，胶囊跟随同步，避免"空胶囊"残留。
	var fp := UIKit.pill("", 12, Color.WHITE, UIKit.COL_SCRIM, Color(1, 1, 1, 0.18),
			Vector2(12, 4))
	fortune_pill = fp[0]
	fortune_pill.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	fortune_pill.visible = false
	fortune_label = fp[1]
	fortune_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	band.add_child(fortune_pill)
	var ap := UIKit.pill("", 12, Color.WHITE, UIKit.COL_SCRIM, Color(1, 1, 1, 0.18),
			Vector2(12, 4))
	aura_pill = ap[0]
	aura_pill.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	aura_pill.visible = false
	aura_label = ap[1]
	aura_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	aura_label.visible = false
	aura_label.visibility_changed.connect(func() -> void: aura_pill.visible = aura_label.visible)
	band.add_child(aura_pill)

	# 舞台大横幅（announce，pop 后 2.4s 自动退场）
	announce_panel = PanelContainer.new()
	announce_panel.visible = false
	announce_panel.add_theme_stylebox_override("panel",
			UIKit.scrim_sb(999, 1))
	var arow := MarginContainer.new()
	arow.add_theme_constant_override("margin_left", 16)
	arow.add_theme_constant_override("margin_right", 16)
	arow.add_theme_constant_override("margin_top", 5)
	arow.add_theme_constant_override("margin_bottom", 5)
	announce_panel.add_child(arow)
	announce_label = UIKit.label("", 15, UIKit.COL_TEXT, true)
	arow.add_child(announce_label)
	var acenter := CenterContainer.new()
	acenter.add_child(announce_panel)
	band.add_child(acenter)

	# 她头像角区对话气泡组（09-26 定案：回合台词+聊天回复统一在此堆叠；
	# 原毡面白字胶囊居中台词条退役。转盘悬念期的台词仍先扣住再放出）
	chat_stack = ChatStack.new()
	chat_stack.http_base = Net.http_base   # 表情贴图根（P77：实例注入，类不依赖 autoload）
	chat_stack.position = _ly("bubble_her").position
	chat_stack.custom_minimum_size.x = _ly("bubble_her").size.x
	felt.add_child(chat_stack)

	var sp := UIKit.pill("", 12, Color(1, 1, 1, 0.92), UIKit.COL_SCRIM,
			Color(1, 1, 1, 0.18), Vector2(12, 4))
	sys_pill = sp[0]
	sys_label = sp[1]
	sys_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	sys_label.visible = false
	sys_pill.visible = false
	sys_label.visibility_changed.connect(func() -> void: sys_pill.visible = sys_label.visible)
	var scenter := CenterContainer.new()
	scenter.add_child(sys_pill)
	band.add_child(scenter)


func _build_my_hand() -> void:
	# 稿 hand_me 块：我的手牌（cb-card 150×196，代码尺寸为准）
	you_hand_area = HandRack.new()
	you_hand_area.focus_mode = Control.FOCUS_ALL
	_stage.add_child(you_hand_area)
	UIKit.place(you_hand_area, CardbattleLayout.RECTS, "hand_me")


func _build_my_hud() -> void:
	# v2 稿 §8：我的 ID 卡（钢青框，行序/对齐镜像；弃独立状态浮岛）
	my_card = IdCard.new("me")
	# 同她侧：position+size 双赋值（稿块 258×136），防内容最小宽塌缩（卡2）
	UIKit.place_in(my_card, CardbattleLayout.RECTS, "idcard_me", "table")
	felt.add_child(my_card)
	my_card.state_label.text = "挑战者"
	# 余额计数 pill（稿 .idc-count；_on_state 随余额刷新）
	var cnt := IdCard.count_pill("--")
	my_count_label = cnt[1]
	var crow := my_card.add_row()
	crow.add_child(cnt[0])

	# HP 行（镜像：数值在左）
	var hprow := my_card.add_row("HP")
	my_hp_num = UIKit.label("30", 12, UIKit.COL_TEXT_2, true)
	hprow.add_child(my_hp_num)
	my_hp_bar = HPBar.new()
	my_hp_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hprow.add_child(my_hp_bar)

	# 能量 + 牌堆行（壳信息并入能量行）
	var erow := my_card.add_row("能量")
	my_recent_label = UIKit.label("", 11, UIKit.COL_TEXT_3)
	erow.add_child(my_recent_label)
	my_pips = EnergyPips.new()
	erow.add_child(my_pips)
	my_deck_label = UIKit.label("牌堆 - · 弃牌 -", 11, UIKit.COL_GOLD)
	erow.add_child(my_deck_label)

	# 状态徽标行（护盾/×2/绝境）
	var buffrow := my_card.add_row()
	my_buffs = HBoxContainer.new()
	my_buffs.add_theme_constant_override("separation", 6)
	buffrow.add_child(my_buffs)
	my_card._fit_height()
	# 阶段词（fachip_me）不压卡片：改挂到技能区顶部独立一行（_build_action_bar）。


## 技能钮：2 列网格单元内横向拉伸，标题/描述纵向堆叠，命中高 48。
func _skill_btn(accent: String, main: String, sub: String) -> LuxButton:
	var b := LuxButton.new(accent, main, sub, "", Vector2(0, 48), 13)
	b.sub_size = 11
	b.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return b


func _build_action_bar() -> void:
	# 稿 .controls：透明操作区（桌下 bg 上，无底板），按钮自带稿 .btn 面
	action_bar = GradientPanel.new([], 14, Vector2(0, 0))
	var cr := UIKit.rect(CardbattleLayout.RECTS, "controls")
	_stage.add_child(action_bar)
	action_bar.position = cr.position
	action_bar.size = cr.size

	# 竖屏操作区：纵向堆叠（押注组 / 技能组 / 主行动组 / 结算组），不再横版单行横排。
	var col := VBoxContainer.new()
	col.set_anchors_preset(Control.PRESET_FULL_RECT)
	col.alignment = BoxContainer.ALIGNMENT_BEGIN
	col.add_theme_constant_override("separation", 10)
	action_bar.add_child(col)

	# 阶段词独立一行（从身份卡移出，避免与卡内行文字叠压）
	fachip_me = UIKit.label("等待下注", 11, UIKit.COL_ME, true)
	fachip_me.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	col.add_child(fachip_me)

	# ---- 押注组（同 21点）----
	bet_group = VBoxContainer.new()
	bet_group.add_theme_constant_override("separation", 5)
	col.add_child(bet_group)
	bet_group.add_child(UIKit.label("押注 · 点选筹码", 11, UIKit.COL_TEXT_3, true))
	var rack := HBoxContainer.new()
	rack.alignment = BoxContainer.ALIGNMENT_CENTER
	rack.add_theme_constant_override("separation", 10)
	bet_group.add_child(rack)
	for i in 4:
		var v: int = [10, 50, 100, 500][i]
		var wrap := Control.new()
		wrap.custom_minimum_size = Vector2(48, 58)
		var chip := ChipView.new(v)
		chip.position = Vector2(0, 12)
		chip.pressed.connect(_on_chip.bind(v, chip))
		wrap.add_child(chip)
		rack.add_child(wrap)
		chip_wrappers.append({"wrap": wrap, "chip": chip, "value": v})
	var clear := LuxButton.new("ghost_red", "清零", "", "", Vector2(88, 44), 13)
	clear.pressed.connect(_on_clear)
	rack.add_child(clear)

	div_bet = _vsep()

	deal_btn = LuxButton.new("gold", "确认开局", "点选筹码下注", "spade", Vector2(220, 48), 15)
	deal_btn.radius = 14
	deal_btn.sub_size = 11
	deal_btn.icon_px = 22
	deal_btn.pressed.connect(_on_deal)
	col.add_child(deal_btn)

	div_act = _vsep()

	# ---- 技能组（不占出牌名额）：2 列网格，标题/描述纵向堆叠不挤压 ----
	act_group = VBoxContainer.new()
	act_group.add_theme_constant_override("separation", 5)
	col.add_child(act_group)
	var sk_cap := HBoxContainer.new()
	sk_cap.add_theme_constant_override("separation", 10)
	act_group.add_child(sk_cap)
	sk_cap.add_child(UIKit.label("技能 · 每局限一次", 11, UIKit.COL_TEXT_2, true))
	sel_info = UIKit.label("", 11, UIKit.COL_GOLD)
	sk_cap.add_child(sel_info)
	var skgrid := GridContainer.new()
	skgrid.columns = 2
	skgrid.add_theme_constant_override("hgap", 10)
	skgrid.add_theme_constant_override("vgap", 10)
	skgrid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	act_group.add_child(skgrid)
	roulette_btn = _skill_btn("on_felt", "轮盘 ·1⚡", "20%×2 / 50%无 / 30%自伤5")
	roulette_btn.pressed.connect(_send_skill.bind("roulette"))
	skgrid.add_child(roulette_btn)
	allin_btn = _skill_btn("on_felt", "孤注一掷 ·2⚡", "40% 重创 / 60% 自伤")
	allin_btn.pressed.connect(_send_skill.bind("allin"))
	skgrid.add_child(allin_btn)
	reroll_btn = _skill_btn("on_felt", "重骰 ·1⚡", "重转本回合命运轮")
	reroll_btn.pressed.connect(_send_skill.bind("reroll"))
	skgrid.add_child(reroll_btn)
	desp_btn = _skill_btn("on_felt", "背水一战", "下一击×2 · 每回合自伤2")
	desp_btn.pressed.connect(_send_desperate)
	skgrid.add_child(desp_btn)
	fuse_btn = _skill_btn("gold_solid", "融合", "选中同名≥2张的牌")
	fuse_btn.pressed.connect(_send_fuse)
	skgrid.add_child(fuse_btn)

	div_act2 = _vsep()

	# ---- 主行动组（独立主操作行，贴底拇指区）----
	main_bar = GradientPanel.new([], 14, Vector2.ZERO)
	var mr := UIKit.rect(CardbattleLayout.RECTS, "main_row")
	_stage.add_child(main_bar)
	main_bar.position = mr.position
	main_bar.size = mr.size
	var main_col := VBoxContainer.new()
	main_col.set_anchors_preset(Control.PRESET_FULL_RECT)
	main_col.alignment = BoxContainer.ALIGNMENT_CENTER
	main_bar.add_child(main_col)
	main_group = VBoxContainer.new()
	main_group.add_theme_constant_override("separation", 5)
	main_col.add_child(main_group)
	main_group.add_child(UIKit.label("行动 · 你的回合", 11, UIKit.COL_TEXT, true))
	var arow := HBoxContainer.new()
	arow.add_theme_constant_override("separation", 10)
	main_group.add_child(arow)
	play_btn = LuxButton.new("gold_solid", "出牌", "先点选一张手牌", "play", Vector2(0, 48), 15)
	play_btn.icon_px = 18
	play_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	play_btn.pressed.connect(_send_main.bind("play_card"))
	arow.add_child(play_btn)
	swap_btn = LuxButton.new("on_felt", "弃1抽1", "", "", Vector2(0, 44), 14)
	swap_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	swap_btn.pressed.connect(_send_main.bind("discard_draw"))
	arow.add_child(swap_btn)
	end_btn = LuxButton.new("on_felt", "结束回合", "", "", Vector2(0, 44), 14)
	end_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	end_btn.pressed.connect(_send_main.bind("end_turn"))
	arow.add_child(end_btn)

	# ---- 她回合提示 ----
	mid_hint = UIKit.label("她在想出什么招…", 14, UIKit.COL_GOLD, true)
	mid_hint.visible = false
	var hb := UIKit.rect(CardbattleLayout.RECTS, "hint_band")
	mid_hint.position = hb.position
	mid_hint.size = hb.size
	_stage.add_child(mid_hint)

	# 规则说明常驻提示带（填掉技能区与主行之间的空毡）
	rule_label = UIKit.label("技能每局限一次 · 先点选手牌再出牌；弃1抽1 每回合一次",
		12, Color(1, 1, 1, 0.55), true)
	rule_label.position = hb.position
	rule_label.size = hb.size
	_stage.add_child(rule_label)

	# ---- 结算组 ----
	settled_group = HBoxContainer.new()
	settled_group.add_theme_constant_override("separation", 12)
	settled_group.visible = false
	main_col.add_child(settled_group)
	same_btn = LuxButton.new("gold2", "再来一局 · 同注", "", "", Vector2(200, 48), 15)
	same_btn.pressed.connect(_start_new.bind("same"))
	settled_group.add_child(same_btn)
	double_btn = LuxButton.new("gold", "翻倍再战", "", "dbl", Vector2(132, 44), 14)
	double_btn.icon_px = 20
	double_btn.pressed.connect(_start_new.bind("double"))
	settled_group.add_child(double_btn)
	change_btn = LuxButton.new("on_felt", "换注再来", "", "", Vector2(132, 44), 14)
	change_btn.pressed.connect(_start_new.bind(""))
	settled_group.add_child(change_btn)
	settled_group.add_child(_lobby_btn())

	# ---- 弃局组 ----
	abandoned_group = HBoxContainer.new()
	abandoned_group.add_theme_constant_override("separation", 14)
	abandoned_group.visible = false
	main_col.add_child(abandoned_group)
	abandoned_group.add_child(UIKit.label("对局已放弃 · 押注已退还", 14, UIKit.COL_TEXT_2))
	abandoned_group.add_child(_lobby_btn())

	# 首条快照到达前全部隐藏（同 21点）
	bet_group.visible = false
	deal_btn.visible = false
	div_bet.visible = false
	act_group.visible = false
	div_act.visible = false
	div_act2.visible = false
	main_group.visible = false
	mid_hint.visible = false
	rule_label.visible = false
	settled_group.visible = false
	abandoned_group.visible = false


func _vsep() -> Control:
	var s := ColorRect.new()
	s.color = UIKit.COL_SEPARATOR
	s.custom_minimum_size = Vector2(1, 54)
	s.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	return s


func _lobby_btn() -> LuxButton:
	var b := LuxButton.new("on_felt", "回大厅", "", "", Vector2(132, 44), 14)
	b.pressed.connect(_go_lobby)
	return b


func _go_lobby() -> void:
	get_parent().call("show_lobby")


func _fmt(v: int) -> String:
	var neg := v < 0
	var s := str(absi(v))
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return ("-" if neg else "") + s + out


## 系统消息里的装饰符号在 Noto CJK 里可能缺字形：剥掉开头的 emoji/符号再上屏。
func _strip_deco(s: String) -> String:
	var out := s
	while out.length() > 0:
		var cp := out.unicode_at(0)
		if (cp >= 0x2190 and cp <= 0x27BF) or (cp >= 0x1F000 and cp <= 0x1FAFF) \
				or cp == 0xFE0F or cp == 0x200D:
			out = out.substr(1)
		else:
			break
	return out


# ============================================================
# 外壳追加 1：牌桌聊天（scope=game；与 21点 同款）
# 09-26 定案：对话不再走右侧列——我方乐观上屏 + 她的回复统一进
# 她头像角区气泡堆叠（ChatStack），全部对话看「记录」抽屉。
# ============================================================
func _build_chat_bar() -> void:
	# 稿 .chatline：贴底通栏 surface 条 + 1px 上边（h=48）
	var bar := Panel.new()
	var cr := UIKit.rect(CardbattleLayout.RECTS, "chatline")
	_stage.add_child(bar)
	bar.position = cr.position
	bar.size = cr.size
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, 0, 1)
	sb.border_width_left = 0
	sb.border_width_right = 0
	sb.border_width_bottom = 0
	bar.add_theme_stylebox_override("panel", sb)
	var row := HBoxContainer.new()
	row.set_anchors_preset(Control.PRESET_FULL_RECT)
	row.offset_left = 16
	row.offset_right = -16
	row.offset_top = 8
	row.offset_bottom = -8
	row.add_theme_constant_override("separation", 10)
	bar.add_child(row)
	chat_input = LineEdit.new()
	chat_input.placeholder_text = "随时和她说句话…"
	chat_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	chat_input.add_theme_font_override("font", UIKit.font())
	chat_input.add_theme_font_size_override("font_size", 13)
	chat_input.add_theme_color_override("font_color", UIKit.COL_TEXT)
	chat_input.add_theme_color_override("font_placeholder_color", UIKit.COL_TEXT_3)
	chat_input.add_theme_color_override("caret_color", UIKit.COL_HER)
	var isb := UIKit.flat(UIKit.COL_NIGHT, UIKit.COL_BORDER_STRONG, 999, 1)
	isb.content_margin_left = 14
	isb.content_margin_right = 14
	chat_input.add_theme_stylebox_override("normal", isb)
	chat_input.add_theme_stylebox_override("focus",
			UIKit.flat(UIKit.COL_NIGHT, Color(UIKit.COL_HER, 0.35), 999, 1))
	chat_input.text_submitted.connect(func(_t: String) -> void: _send_chat_text())
	chat_input.text_changed.connect(func(_t: String) -> void: _disarm_abandon())
	row.add_child(chat_input)
	chat_send = LuxButton.new("pink", "", "", "play", Vector2(32, 32), 12)
	chat_send.capsule = true   # 实色圆钮（改版统一 32×32）
	chat_send.radius = 16
	chat_send.icon_px = 14
	chat_send.pressed.connect(_send_chat_text)
	row.add_child(chat_send)


func _send_chat_text() -> void:
	if chat_input == null:
		return
	var t := chat_input.text.strip_edges()
	if t.is_empty() or _chat_waiting:
		return
	chat_stack.push(t, "me")   # 我的话：她头像角区右对齐泡
	chat_input.text = ""
	_chat_waiting = true
	chat_send.disabled = true
	chat_stack.show_typing()
	Net.send("chat", {"message": t, "scope": "game"})


func _on_chat_ack(_payload: Dictionary) -> void:
	pass


func _on_chat_chunk(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	if str(payload.get("text", "")).is_empty():
		return
	chat_stack.show_typing()   # 流式期间保持"…"指示泡，done 收口整条上屏


func _on_chat_done(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	var full := str(payload.get("full_text", ""))
	_chat_waiting = false
	chat_send.disabled = false
	if not full.strip_edges().is_empty():
		chat_stack.push(full, "her")
	else:
		chat_stack.stop_typing()   # 她选择沉默：只收指示泡


# ============================================================
# 外壳追加 2：本局对话记录抽屉（2026-12-05 改版：换共享 RecordsDrawer 组件）
# ============================================================
func _build_records_drawer() -> void:
	records_drawer = RecordsDrawer.new()
	add_child(records_drawer)
	records_drawer.load_more_requested.connect(func(sid: int, before: int) -> void:
		if before > 0:
			Net.send("game_messages", {"game_session_id": sid, "before_id": before, "limit": 20})
		else:
			Net.send("game_messages", {"game_session_id": sid, "limit": 20}))


func _toggle_records() -> void:
	records_drawer.toggle(int(snap.get("session_id") or 0))


func _on_game_messages(payload: Dictionary) -> void:
	records_drawer.on_messages(payload)


# ============================================================
# 玩法教程 / 放弃
# ============================================================
func _toggle_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return
	rules_overlay = RulesOverlay.new("cardbattle")
	add_child(rules_overlay)


## 键盘可达（D 批）：Esc 先关浮层再回大厅；Enter/Space 按阶段确认；
## 1..5 技能槽；左右键移动手牌游标。焦点在聊天框时不截快捷键。
func _unhandled_input(event: InputEvent) -> void:
	var fo := get_viewport().gui_get_focus_owner()
	var typing := fo != null and fo == chat_input
	# 1) Esc：规则教程 → 记录抽屉 → 回大厅
	if event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel"):
		if rules_overlay != null and is_instance_valid(rules_overlay) and rules_overlay.visible:
			rules_overlay.queue_free()
			rules_overlay = null
			get_viewport().set_input_as_handled()
			return
		if UIKit.esc_close(event, [records_drawer]):
			get_viewport().set_input_as_handled()
			return
		_go_lobby()
		get_viewport().set_input_as_handled()
		return
	if typing:
		return
	# 2) 方向键：手牌游标
	if event.is_action_pressed("ui_left"):
		_move_cursor(-1)
		get_viewport().set_input_as_handled()
		return
	if event.is_action_pressed("ui_right"):
		_move_cursor(1)
		get_viewport().set_input_as_handled()
		return
	# 3) 确认：出牌 / 结束回合 / 开局（按当前阶段）
	if event.is_action_pressed("ui_confirm_shell"):
		_on_confirm()
		get_viewport().set_input_as_handled()
		return
	# 4) 槽位 1..5：技能钮（轮盘/孤注/重骰/背水/融合）
	for i in 5:
		if event.is_action_pressed("slot_%d" % (i + 1)):
			_on_slot(i)
			get_viewport().set_input_as_handled()
			return


## 手牌游标左右移动（player_turn 有效；空手不动作）。
func _move_cursor(dir: int) -> void:
	if busy or _spin_lock or str(snap.get("phase", "")) != "player_turn":
		return
	var hand := _hand_list()
	if hand.is_empty():
		return
	if _selected < 0:
		_selected = 0 if dir > 0 else hand.size() - 1
	else:
		_selected = clampi(_selected + dir, 0, hand.size() - 1)
	Sfx.play("flip")
	_render_you_hand(snap)
	_render_controls(snap)


## 确认键按阶段落到主行动：下注期=确认开局；行动期=出牌（不可出则结束回合）；
## 结算期=同注再来。
func _on_confirm() -> void:
	if busy or _spin_lock:
		return
	match str(snap.get("phase", "")):
		"betting":
			if not deal_btn.disabled:
				_on_deal()
		"player_turn":
			if not play_btn.disabled:
				_send_main("play_card")
			elif not end_btn.disabled:
				_send_main("end_turn")
		"settled":
			if same_btn.visible and not same_btn.disabled:
				_start_new("same")


## 技能槽 1..5 → 技能钮（disabled/不可见不触发；发送门控在各 _send_* 内）。
func _on_slot(i: int) -> void:
	if busy or _spin_lock:
		return
	match i:
		0:
			if not roulette_btn.disabled:
				_send_skill("roulette")
		1:
			if not allin_btn.disabled:
				_send_skill("allin")
		2:
			if not reroll_btn.disabled:
				_send_skill("reroll")
		3:
			if desp_btn.visible and not desp_btn.disabled:
				_send_desperate()
		4:
			if not fuse_btn.disabled:
				_send_fuse()


func _on_abandon_pressed() -> void:
	if not abandon_armed:
		abandon_armed = true
		abandon_btn.main_text = "确认放弃？"
		abandon_btn._rebuild_content()
		sys_label.text = "放弃 = 退还押注 · 再点一次确认"
		sys_label.visible = true
		var tw := create_tween()
		tw.tween_interval(4.0)
		tw.tween_callback(_disarm_abandon)
		return
	_disarm_abandon()
	busy = true
	Net.send("game_abandon", {})


## 别桌残局占单例（StaleGate 定案 2026-10-01）：桌内直接给放弃，替代旧"回大厅
## 处理"提示（顺带不再消耗本桌的一次性自动开局资格——放弃残局后本桌自动接续）。
## 复用既有横幅与放弃按钮（零新几何）；横幅常驻不自动退场，真实快照到达时
## _on_state 的 _hide_banner 与 _render_controls 自然收掉。
func _show_stale_gate(s: Dictionary) -> void:
	busy = false
	var bal := int(s.get("balance", -1))
	if bal >= 0:
		balance_label.text = _fmt(bal)
	if _announce_tw != null:
		_announce_tw.kill()
		_announce_tw = null
	banner_main.text = StaleGate.describe(s)
	banner_amt.text = ""
	banner_sub.text = StaleGate.hint()
	banner.visible = true
	banner.scale = Vector2.ONE
	abandon_btn.visible = true


func _disarm_abandon() -> void:
	if abandon_btn != null and abandon_btn.main_text != "放弃":
		abandon_btn.main_text = "放弃"
		abandon_btn._rebuild_content()
	abandon_armed = false


# ============================================================
# 进桌 / 快照 → 界面
# ============================================================
var bgm: AudioStreamPlayer


## 桌曲（2026-09-10 游戏批）：紧张循环，进桌响起、离桌即停。
## 音色为仓库自合成（tools/gen_bgm.py，CC0），非第三方素材。
func _build_bgm() -> void:
	bgm = AudioStreamPlayer.new()
	var stream: AudioStream = load("res://bgm/bgm-cardbattle.ogg")
	if stream != null and (stream is AudioStreamMP3 or stream is AudioStreamOggVorbis):
		stream.loop = true
	bgm.stream = stream
	bgm.volume_db = -12.0
	add_child(bgm)


func on_enter() -> void:
	if bgm == null:
		_build_bgm()
	if not _entered:
		_entered = true
		Net.state_received.connect(_on_state)
		Net.comment_received.connect(_on_comment)
		Net.system_received.connect(_on_system)
		Net.error_received.connect(_on_error)
		Net.chat_ack_received.connect(_on_chat_ack)
		Net.chat_chunk_received.connect(_on_chat_chunk)
		Net.chat_done_received.connect(_on_chat_done)
		Net.game_messages_received.connect(_on_game_messages)
		Net.persona_received.connect(_on_persona)   # 名签跟真名（头像 AvatarView 组刷新）
	busy = false
	_auto_start_pending = true
	if bgm.stream != null and not bgm.playing:
		bgm.play()
	Net.send("get_game_state")
	# D 批：进桌把手牌组设为键盘焦点起点（主 CTA 随快照渲染后可由 Tab 到达）
	if you_hand_area != null:
		you_hand_area.grab_focus()


## persona 下发（步3b 展示接线）：她侧 ID 卡名字对齐主窗配置
func _on_persona(_card: Dictionary) -> void:
	her_card.name_label.text = AvatarView.display_name()


func on_leave() -> void:
	if bgm.stream != null:
		bgm.stop()


func _side(s: Dictionary, key: String) -> Dictionary:
	var v = s.get(key, {})
	return v if v is Dictionary else {}


func _on_state(s: Dictionary) -> void:
	if s.is_empty():
		return
	# 单例 Gate：别的游戏还有残局时，它的快照也会广播到本桌——桌内直接给放弃
	var gt := str(s.get("game_type", ""))
	if gt != "" and gt != "cardbattle":
		_show_stale_gate(s)
		return
	# 命运轮悬念期：后端已算完，扣住快照不播（P14：揭示重入靠 _last_spin_key 去重）
	if _spin_lock:
		_held_snap = s
		return
	var spin_key := _spin_key_of(s)
	if spin_key != "" and spin_key != _last_spin_key and _is_new_spin(s):
		_last_spin_key = spin_key
		_start_spin(s)
		_held_snap = s
		return

	var prev: Dictionary = prev_snap
	snap = s
	prev_snap = s
	busy = false
	_hide_banner()

	balance_label.text = _fmt(int(s.get("balance", 0)))
	my_count_label.text = _fmt(int(s.get("balance", 0)))

	var phase := str(s.get("phase", ""))
	if s.has("phase"):
		_auto_start_pending = false   # 见过真实对局后不再自动开局
	else:
		# 无对局空外壳 → 自动开一局（仅进桌后第一次）
		_disarm_abandon()
		abandon_btn.visible = false   # 残局 Gate 出口随空外壳收回（本分支不到 _render_controls）
		if _auto_start_pending:
			_auto_start_pending = false
			fachip_me.text = "开局中…"
			Net.send("game_start", {"game_type": "cardbattle"})
		return

	var sid_p: Variant = prev.get("session_id", -1)
	var sid_s: Variant = s.get("session_id", -1)
	sid_p = -1 if sid_p == null else int(sid_p)
	sid_s = -1 if sid_s == null else int(sid_s)
	var fresh: bool = prev.is_empty() or sid_p != sid_s or phase == "betting"
	if fresh:
		_clear_hand()
		_selected = -1
		chat_stack.clear()   # 换局：对话气泡组清空（原台词条隐藏行为）
		sys_label.visible = false
		_last_announce_key = ""

	fachip_me.text = str(PHASE_CHIP.get(phase, ""))
	pill_bet.text = "本局押注 %s" % (_fmt(int(s.get("bet", 0))) if int(s.get("bet", 0)) > 0 else "-")

	_render_side("you", _side(s, "you"), _side(prev, "you"))
	_render_side("her", _side(s, "her"), _side(prev, "her"))
	_render_her_hand(s)
	_render_you_hand(s)
	_render_fortune(s)
	_render_announce(prev, s)
	_update_last_bet(s)
	_update_banner(s)
	_maybe_auto_bet(s)
	_render_controls(s)


func _update_last_bet(s: Dictionary) -> void:
	var bet := int(s.get("bet", 0))
	if bet > 0:
		_last_bet = bet


func _clear_hand() -> void:
	for v: Control in card_views:
		v.queue_free()
	card_views.clear()
	for c in you_hand_area.get_children():
		c.queue_free()
	for c in her_hand_area.get_children():
		c.queue_free()


func _banned_kinds(s: Dictionary) -> Array:
	var aura: Dictionary = s.get("aura", {}) if s.get("aura", {}) is Dictionary else {}
	if aura.is_empty():
		return []
	return AURA_BANS.get(str(aura.get("kind", "")), [])


func _is_banned(s: Dictionary, kind: String) -> bool:
	return kind in _banned_kinds(s)


# ---- 双方面板 ----
func _render_side(key: String, now: Dictionary, before: Dictionary) -> void:
	if now.is_empty():
		return
	var hp := int(now.get("hp", 30))
	var max_hp := maxi(int(now.get("max_hp", 30)), 1)
	var bar := my_hp_bar if key == "you" else her_hp_bar
	var num := my_hp_num if key == "you" else her_hp_num
	var pips := my_pips if key == "you" else her_pips
	var buffs := my_buffs if key == "you" else her_buffs
	bar.set_hp(hp, max_hp)
	num.text = str(hp)
	pips.set_en(int(now.get("energy", 0)), int(now.get("max_energy", 4)))

	# 状态徽标（护盾 / ×2 / 绝境）
	for c in buffs.get_children():
		c.queue_free()
	if int(now.get("shield", 0)) > 0:
		buffs.add_child(UIKit.pill("护盾 %d" % int(now.get("shield", 0)), 11, UIKit.COL_ME,
				UIKit.COL_INFO_SOFT, UIKit.COL_ME)[0])
	if bool(now.get("double_mark", false)):
		buffs.add_child(UIKit.pill("×2", 11, UIKit.COL_GOLD,
				UIKit.COL_WARNING_SOFT, UIKit.COL_GOLD)[0])
	if bool(now.get("desperate", false)):
		buffs.add_child(UIKit.pill("绝境", 11, UIKit.COL_DANGER,
				UIKit.COL_DANGER_SOFT, UIKit.COL_DANGER)[0])

	var skills: Dictionary = now.get("skills", {}) if now.get("skills", {}) is Dictionary else {}
	if key == "her":
		var marks := PackedStringArray()
		marks.append("轮盘%s" % ("✓" if bool(skills.get("roulette", false)) else "·"))
		marks.append("孤注%s" % ("✓" if bool(skills.get("allin", false)) else "·"))
		marks.append("重骰%s" % ("✓" if bool(skills.get("reroll", false)) else "·"))
		if bool(now.get("desperate", false)):
			marks.append("绝境✓")
		her_skills_label.text = " ".join(marks)
		her_deck_label.text = "牌堆 %d · 弃牌 %d · 手牌 %d" % [
			int(now.get("deck", 0)), int(now.get("discard", 0)), int(now.get("hand_count", 0))]
	else:
		my_deck_label.text = "牌堆 %d · 弃牌 %d" % [
			int(now.get("deck", 0)), int(now.get("discard", 0))]
		var recent: Array = now.get("recent", []) if now.get("recent", []) is Array else []
		my_recent_label.text = ("近期：%s" % " → ".join(PackedStringArray(recent))) \
				if not recent.is_empty() else ""

	# 伤害/治疗表现（前后快照 HP 差）：飘字 + 音效
	if not before.is_empty():
		var delta := hp - int(before.get("hp", hp))
		if delta != 0:
			_float_delta(key, delta)


func _float_delta(key: String, delta: int) -> void:
	Sfx.play("m3_hurt" if delta < 0 else "m3_heal")
	var num := my_hp_num if key == "you" else her_hp_num
	# 快闪字（稿 .flash：mono 大字 + 硬影 + num-pop；伤害/治疗保留语义色）
	var f := FlashText.new("%+d" % delta, false,
			UIKit.COL_CARD_ATTACK if delta < 0 else UIKit.COL_CARD_HEAL)
	f.position = num.global_position + Vector2(0, -34) - felt.global_position
	felt.add_child(f)


# ---- 手牌 ----
func _render_her_hand(s: Dictionary) -> void:
	for c in her_hand_area.get_children():
		c.queue_free()
	var her := _side(s, "her")
	var n := int(her.get("hand_count", 0))
	var avail := her_hand_area.size.x - 16.0
	var nat := float(maxi(n - 1, 0)) * BACK_STEP + CardView.W * BACK_SCALE
	var back_sc := minf(1.0, avail / nat) if nat > 0 else 1.0
	var bstep := BACK_STEP * back_sc
	var total_w := float(maxi(n - 1, 0)) * bstep + CardView.W * BACK_SCALE * back_sc
	var x0 := (her_hand_area.size.x - total_w) * 0.5
	for i in n:
		var cw := HerBackCard.new()
		cw.scale = Vector2(BACK_SCALE * back_sc, BACK_SCALE * back_sc)
		cw.position = Vector2(x0 + float(i) * bstep, 8.0)
		cw.rotation_degrees = -2.0 + 4.0 * float(i % 3)
		her_hand_area.add_child(cw)


func _render_you_hand(s: Dictionary) -> void:
	for v: Control in card_views:
		v.queue_free()
	card_views.clear()
	for c in you_hand_area.get_children():
		c.queue_free()
	var you := _side(s, "you")
	var hand: Array = you.get("hand", []) if you.get("hand", []) is Array else []
	if _selected >= hand.size():
		_selected = -1
	var n := hand.size()
	if n == 0:
		return
	# 竖屏手牌适配：整排按可用宽等比收缩；外层命中盒 = 缩放后热区（不残留 150 原尺寸重叠），
	# 内层牌负责视觉缩放并把事件让给外层。
	var avail := you_hand_area.size.x - 24.0
	var nat := float(n - 1) * CARD_STEP + CARD_W
	var hand_sc := minf(1.0, avail / nat)
	var step := CARD_STEP * hand_sc
	var eff_w := CARD_W * hand_sc
	var eff_h := CARD_H * hand_sc
	var total_w := float(n - 1) * step + eff_w
	var x0 := (you_hand_area.size.x - total_w) * 0.5
	for i in n:
		var card: Dictionary = hand[i]
		var view := BattleCardView.new(card, i)
		view.selected = i == _selected
		view.banned = _is_banned(s, str(card.get("kind", "")))
		var cost := int(card.get("cost", 0)) + int(you.get("played", 0))
		view.poor = int(you.get("energy", 0)) < cost
		view.mouse_filter = Control.MOUSE_FILTER_IGNORE
		view.scale = Vector2(hand_sc, hand_sc)
		view.modulate = Color(1, 1, 1, 0.72) if view.poor else Color.WHITE
		var hit := Control.new()
		hit.custom_minimum_size = Vector2(eff_w, eff_h)
		hit.size = Vector2(eff_w, eff_h)
		hit.mouse_filter = Control.MOUSE_FILTER_STOP
		hit.add_child(view)
		view.picked.connect(_on_card_picked)
		hit.position = Vector2(x0 + float(i) * step, 8.0 - (6.0 if view.selected else 0.0))
		you_hand_area.add_child(hit)
		card_views.append(hit)


func _on_card_picked(index: int) -> void:
	if busy or _spin_lock or str(snap.get("phase", "")) != "player_turn":
		return
	Sfx.play("flip")
	_selected = index if _selected != index else -1
	_render_you_hand(snap)
	_render_controls(snap)


func _hand_list() -> Array:
	var you := _side(snap, "you")
	return you.get("hand", []) if you.get("hand", []) is Array else []


func _selected_card() -> Dictionary:
	var hand := _hand_list()
	if _selected < 0 or _selected >= hand.size():
		return {}
	return hand[_selected]


# ---- 命运轮 / 灵场 ----
func _spin_key_of(s: Dictionary) -> String:
	var f: Dictionary = s.get("fortune", {}) if s.get("fortune", {}) is Dictionary else {}
	if f.is_empty():
		return ""
	return "%d:%s" % [int(s.get("seq", 0)), str(f.get("event", f.get("name", "")))]


func _is_new_spin(s: Dictionary) -> bool:
	var f: Dictionary = s.get("fortune", {}) if s.get("fortune", {}) is Dictionary else {}
	if f.is_empty() or not bool(f.get("fresh", false)) or prev_snap.is_empty():
		return false
	if int(s.get("seq", 0)) == int(prev_snap.get("seq", 0)):
		return false
	var pf: Dictionary = prev_snap.get("fortune", {}) \
			if prev_snap.get("fortune", {}) is Dictionary else {}
	if not pf.is_empty() and bool(pf.get("fresh", false)) \
			and str(pf.get("event", "")) == str(f.get("event", "")):
		return false
	return true


func _start_spin(_s: Dictionary) -> void:
	_spin_lock = true
	_set_fortune("命运轮盘转动中……")
	Sfx.play("flip")
	var tw := create_tween()
	tw.tween_property(wheel, "rotation_degrees",
			wheel.rotation_degrees + 1080.0 + randf_range(120.0, 360.0), 2.2) \
			.set_trans(Tween.TRANS_QUINT).set_ease(Tween.EASE_OUT)
	tw.tween_callback(_finish_spin)


func _finish_spin() -> void:
	_spin_lock = false
	Sfx.play("m3_skill")
	if not _held_snap.is_empty():
		_render_fortune(_held_snap)
	for p in _pending_comments:
		_on_comment(p)
	_pending_comments.clear()
	var held := _held_snap
	_held_snap = {}
	if not held.is_empty():
		_on_state(held)


## 命运/灵场文案写入：胶囊衬底随文本有无显隐（scrim 是白字的可读性前提，见 _build_center）
func _set_fortune(text: String) -> void:
	fortune_label.text = text
	fortune_pill.visible = text != ""


func _render_fortune(s: Dictionary) -> void:
	var f: Dictionary = s.get("fortune", {}) if s.get("fortune", {}) is Dictionary else {}
	if f.is_empty():
		_set_fortune("")
	else:
		_set_fortune("%s：%s" % [str(f.get("name", "")), str(f.get("desc", ""))])
	var aura: Dictionary = s.get("aura", {}) if s.get("aura", {}) is Dictionary else {}
	if aura.is_empty():
		aura_label.visible = false
	else:
		aura_label.text = "灵场 · %s —— %s（持续到下次转盘）" % [
			str(aura.get("name", "")), str(aura.get("desc", ""))]
		aura_label.visible = true


# ---- B2 出牌动作（2026-09-09）：幽灵卡从出牌方飞向桌面中央并缓缓消散 ----
# Godot 自带 Tween 即可（位移/缩放/旋转/淡出四轨并行），无需外部库。
# 飞行 = emphasis 级：.34 CUBIC/EXPO OUT（C 动效分级）。
var FLY_KIND_TINT: Dictionary = {}


func _play_card_fly(ann: Dictionary) -> void:
	var kind := str(ann.get("kind", ""))
	if not FLY_KIND_TINT.has(kind):
		return   # wheel/skill/desperate 等非出牌演出不走卡牌飞出
	var col: Color = FLY_KIND_TINT[kind]
	var ghost := PanelContainer.new()
	ghost.custom_minimum_size = Vector2(96, 134)
	ghost.mouse_filter = Control.MOUSE_FILTER_IGNORE
	ghost.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_SCRIM, col, 10, 2.0))
	var lb := UIKit.label(str(ann.get("text", "")), 12, col.lightened(0.35), true)
	lb.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	lb.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	lb.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	lb.custom_minimum_size = Vector2(84, 110)
	ghost.add_child(lb)
	add_child(ghost)
	ghost.reset_size()
	var side := str(ann.get("side", "you"))
	var sy := size.y * 0.80 if side == "you" else size.y * 0.16
	ghost.position = Vector2(size.x * 0.5 - ghost.size.x * 0.5, sy)
	ghost.pivot_offset = ghost.size * 0.5
	ghost.scale = Vector2(0.7, 0.7)
	ghost.rotation_degrees = -7.0 if side == "you" else 7.0
	var endp := Vector2(size.x * 0.5 - ghost.size.x * 0.5, size.y * 0.40)
	var tw := create_tween()
	tw.set_parallel(true)
	tw.tween_property(ghost, "position", endp, 0.34) 			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.tween_property(ghost, "scale", Vector2(1.06, 1.06), 0.34) 			.set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
	tw.tween_property(ghost, "rotation_degrees", 2.0, 0.34)
	tw.chain().tween_interval(0.35)
	tw.chain().tween_property(ghost, "modulate:a", 0.0, 0.7).set_ease(Tween.EASE_IN)
	tw.chain().tween_callback(ghost.queue_free)


func _render_announce(prev: Dictionary, s: Dictionary) -> void:
	var ann: Dictionary = s.get("announce", {}) if s.get("announce", {}) is Dictionary else {}
	if ann.is_empty():
		return
	# 引擎不每回合清空 announce：只有内容相对上一条快照变化才播（seq 变化 + 文本/侧不同）
	var prev_ann: Dictionary = prev.get("announce", {}) if prev.get("announce", {}) is Dictionary else {}
	if not prev.is_empty() and ann == prev_ann:
		return
	var key := "%d|%s|%s" % [int(s.get("seq", 0)), str(ann.get("text", "")), str(ann.get("side", ""))]
	if key == _last_announce_key:
		return
	_last_announce_key = key
	_play_card_fly(ann)   # B2：出牌类演出附带幽灵卡飞出+消散
	var col: Color = ANN_COLORS.get(str(ann.get("kind", "skill")), UIKit.COL_CARD_SKILL)
	announce_label.text = str(ann.get("text", ""))
	announce_panel.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_SCRIM, col, 999, 1.5))
	announce_label.add_theme_color_override("font_color", col.lightened(0.35))
	announce_panel.visible = true
	announce_panel.reset_size()
	announce_panel.pivot_offset = announce_panel.size * 0.5
	announce_panel.scale = Vector2(0.7, 0.7)
	if _announce_tw != null:
		_announce_tw.kill()
	_announce_tw = create_tween()
	# 信息性弹入：standard .22 CUBIC OUT（C 动效分级；去 TRANS_BACK 过冲）
	_announce_tw.tween_property(announce_panel, "scale", Vector2.ONE, 0.22) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	_announce_tw.tween_interval(2.2)
	_announce_tw.tween_callback(func() -> void: announce_panel.visible = false)


# ---- 结算横幅（同 21点）----
func _update_banner(s: Dictionary) -> void:
	if str(s.get("phase", "")) != "settled":
		_hide_banner()
		return
	var outcome := str(s.get("result", ""))
	var info: Dictionary = s.get("result_info", {}) if s.get("result_info", {}) is Dictionary else {}
	var delta := int(info.get("delta", 0))
	_last_delta = delta
	_has_delta = true
	var main := ""
	var sub := ""
	match outcome:
		"win":
			main = "你赢了"
			sub = "她不服气地把牌扣在桌上"
		"push":
			main = "同归于尽"
			sub = "押注退还 · 她撇撇嘴：「算你走运」"
		"lose":
			main = "你倒下了"
			sub = "「就这胆子还敢来？」她笑得狡黠"
		_:
			main = outcome
	banner_main.text = main
	banner_amt.text = ("+%d" % delta) if delta >= 0 else str(delta)
	banner_sub.text = sub
	if delta > 0:
		banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
		banner.set_border(UIKit.COL_PRIZE_DEEP)
		banner_amt.add_theme_color_override("font_color", UIKit.COL_WIN)
		banner_sub.add_theme_color_override("font_color", UIKit.COL_TEXT_2)
		Sfx.play("win")
	elif delta < 0:
		banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
		banner.set_border(UIKit.COL_BORDER)
		banner_amt.add_theme_color_override("font_color", UIKit.COL_LOSE)
		banner_sub.add_theme_color_override("font_color", UIKit.COL_TEXT_2)
		Sfx.play("lose")
	else:
		banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
		banner.set_border(UIKit.COL_BORDER)
		banner_amt.add_theme_color_override("font_color", UIKit.COL_PUSH)
		banner_sub.add_theme_color_override("font_color", UIKit.COL_TEXT_2)
		Sfx.play("push")
	banner_star.visible = delta > 0
	banner.visible = true
	banner_dim.visible = true
	await get_tree().process_frame
	banner.pivot_offset = banner.size / 2.0
	banner.scale = Vector2(0.6, 0.6)
	var tw := create_tween()
	# 结算大奖横幅：唯一保留 TRANS_BACK 过冲，.42（C 动效分级奖励档）
	tw.tween_property(banner, "scale", Vector2.ONE, 0.42) \
			.set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	_banner_tw = create_tween()
	_banner_tw.tween_interval(3.2)
	_banner_tw.tween_callback(_hide_banner)


func _hide_banner() -> void:
	if _banner_tw != null:
		_banner_tw.kill()
		_banner_tw = null
	banner.visible = false
	if banner_dim != null:
		banner_dim.visible = false


func _build_banner() -> void:
	# 全屏半透明遮罩：盖板出现时把手牌 / 毡面整体压暗（同 21点口径）。
	banner_dim = ColorRect.new()
	banner_dim.set_anchors_preset(Control.PRESET_FULL_RECT)
	banner_dim.color = Color(0.04, 0.07, 0.05, 0.55)
	banner_dim.mouse_filter = Control.MOUSE_FILTER_STOP
	banner_dim.visible = false
	felt.add_child(banner_dim)

	# 稿 .banner：surface 白卡 + 深金描边（胜负语义在字色，见 _update_banner）。
	# 竖屏 felt 内居中盖板 640×260（±320 / ±130），落在 688×1176 毡面内。
	banner = GradientPanel.new([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]],
			18, Vector2(40, 30), UIKit.COL_PRIZE_DEEP, 3)
	banner.set_anchors_preset(Control.PRESET_CENTER)
	banner.grow_horizontal = Control.GROW_DIRECTION_BOTH
	banner.grow_vertical = Control.GROW_DIRECTION_BOTH
	banner.offset_left = -320
	banner.offset_right = 320
	banner.offset_top = -130
	banner.offset_bottom = 130
	banner.visible = false
	felt.add_child(banner)

	var v := VBoxContainer.new()
	v.alignment = BoxContainer.ALIGNMENT_CENTER
	banner.add_child(v)
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", 10)
	v.add_child(row)
	banner_star = GameIcon.new("star", 19)
	row.add_child(banner_star)
	banner_main = UIKit.label("你赢了", 22, UIKit.COL_TEXT, true)
	row.add_child(banner_main)
	banner_amt = UIKit.label("+0", 26, UIKit.COL_WIN, true)
	row.add_child(banner_amt)
	banner_sub = UIKit.label("", 12, UIKit.COL_TEXT_2)
	banner_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	v.add_child(banner_sub)


# ============================================================
# 操作区（按 phase 切换；发送后 busy 锁到下一条快照）
# ============================================================
func _render_controls(s: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	var active := bool(s.get("active", false))

	# 每屏唯一软垫 CTA（要点3：cb = 结束回合；下注期=确认开局/结算期=同注）
	deal_btn.set_pad(phase == "betting" and active)
	end_btn.set_pad(phase == "player_turn" and active)
	same_btn.set_pad(phase == "settled")
	# 她的火漆状态徽章随阶段换词（稿 .badge-state 扣 ID 卡角）
	if her_card != null and her_card.badge != null:
		var b: Array = CB_BADGE.get(phase, ["", ""])
		her_card.badge.set_state(str(b[0]), str(b[1]))
		her_card.badge.visible = str(b[0]) != ""

	bet_group.visible = false
	deal_btn.visible = false
	div_bet.visible = false
	act_group.visible = false
	div_act.visible = false
	div_act2.visible = false
	main_group.visible = false
	mid_hint.visible = false
	rule_label.visible = false
	settled_group.visible = false
	abandoned_group.visible = false
	_disarm_abandon()
	abandon_btn.visible = active and (phase == "betting" or phase == "player_turn"
			or phase == "dealer_turn")

	if phase == "betting" and active:
		bet_group.visible = true
		deal_btn.visible = true
		div_bet.visible = true
		var balance := int(s.get("balance", 0))
		_bet_min = int(s.get("bet_min", 10))
		_bet_cap = mini(int(s.get("bet_max", 1000)), balance)
		pending_bet = clampi(pending_bet, 0, _bet_cap)
		for i in chip_wrappers.size():
			var chip: ChipView = chip_wrappers[i]["chip"]
			chip.disabled = busy or int(chip_wrappers[i]["value"]) > _bet_cap
		_refresh_bet_ui()

	elif phase == "player_turn" and active:
		act_group.visible = true
		div_act.visible = true
		div_act2.visible = true
		main_group.visible = true
		rule_label.visible = true
		_refresh_act_ui(s)

	elif phase == "dealer_turn" and active:
		mid_hint.visible = true

	elif phase == "settled":
		settled_group.visible = true
		var bet := int(s.get("bet", 0))
		var balance := int(s.get("balance", 0))
		same_btn.visible = _last_bet > 0 and _last_bet <= balance
		same_btn.disabled = busy
		# 翻倍再战：仅胜利后（G2 §2.7）；封顶 bet_max/余额
		var dbl := mini(_last_bet * 2, mini(int(s.get("bet_max", 1000)), balance))
		double_btn.visible = str(s.get("result", "")) == "win" and _last_bet > 0 \
				and dbl >= _bet_min
		double_btn.set_main("翻倍再战 · %d" % dbl)
		double_btn.disabled = busy
		change_btn.disabled = busy

	elif phase == "abandoned":
		abandoned_group.visible = true


func _refresh_act_ui(s: Dictionary) -> void:
	var you := _side(s, "you")
	var energy := int(you.get("energy", 0))
	var played := int(you.get("played", 0))
	var skills: Dictionary = you.get("skills", {}) if you.get("skills", {}) is Dictionary else {}
	var fortune: Dictionary = s.get("fortune", {}) if s.get("fortune", {}) is Dictionary else {}
	var fortune_fresh := bool(fortune.get("fresh", false))
	var locked := busy or _spin_lock

	# 选中卡信息行
	var selc := _selected_card()
	if selc.is_empty():
		sel_info.text = "点选手牌后出牌" if played == 0 else "本回合已出 %d 张，续出每张 +%d⚡" % [played, played]
	else:
		var banned := _is_banned(s, str(selc.get("kind", "")))
		var cost := int(selc.get("cost", 0)) + played
		if banned:
			sel_info.text = "「%s」被灵场封印了" % str(selc.get("name", ""))
		else:
			sel_info.text = "选中：%s · %d⚡（%s）" % [str(selc.get("name", "")), cost,
					str(selc.get("desc", ""))]
		# 融合提示（v1.3）：选中的是未精版同名组 ≥2 张
		if int(selc.get("tier", 0)) == 0:
			var you2 := _side(s, "you")
			var hand2: Array = you2.get("hand", []) if you2.get("hand", []) is Array else []
			var same := 0
			for c: Dictionary in hand2:
				if str(c.get("kind", "")) == str(selc.get("kind", "")) and int(c.get("tier", 0)) == 0:
					same += 1
			if same >= 2:
				sel_info.text += " · 可融合 %s×%d" % [str(selc.get("name", "")), same]

	var roulette_used := bool(skills.get("roulette", false))
	var allin_used := bool(skills.get("allin", false))
	var reroll_used := bool(skills.get("reroll", false))
	roulette_btn.disabled = locked or roulette_used or energy < 1
	roulette_btn.set_sub("已用" if roulette_used else ("能量不足" if energy < 1 else "20%×2 / 50%无 / 30%自伤5"))
	allin_btn.disabled = locked or allin_used or energy < 2
	allin_btn.set_sub("已用" if allin_used else ("能量不足" if energy < 2 else "40% 重创 / 60% 自伤"))
	reroll_btn.disabled = locked or reroll_used or energy < 1 or not fortune_fresh
	reroll_btn.set_sub("已用" if reroll_used
			else ("本回合没有命运事件" if not fortune_fresh else "重转本回合命运轮"))
	var desp_ready := bool(you.get("desperate_ready", false)) and not bool(you.get("desperate", false))
	desp_btn.visible = desp_ready
	desp_btn.disabled = locked

	# 融合（v1.3）：选中未精版牌且同名组 ≥2 张
	var fuse_same := 0
	if not selc.is_empty() and int(selc.get("tier", 0)) == 0:
		var hand3: Array = you.get("hand", []) if you.get("hand", []) is Array else []
		for c: Dictionary in hand3:
			if str(c.get("kind", "")) == str(selc.get("kind", "")) and int(c.get("tier", 0)) == 0:
				fuse_same += 1
	fuse_btn.disabled = locked or selc.is_empty() 			or int(selc.get("tier", 0)) != 0 or fuse_same < 2
	if selc.is_empty():
		fuse_btn.set_sub("选中同名≥2张的牌")
	elif int(selc.get("tier", 0)) != 0:
		fuse_btn.set_sub("精版不能再融")
	elif fuse_same < 2:
		fuse_btn.set_sub("同名不足 2 张")
	else:
		fuse_btn.set_sub("%s×%d → ·精" % [str(selc.get("name", "")), fuse_same])

	var play_ok := not selc.is_empty() \
			and not _is_banned(s, str(selc.get("kind", ""))) \
			and energy >= int(selc.get("cost", 0)) + played
	play_btn.set_main("再出一张 · +%d⚡" % played if played > 0 else "出牌")
	play_btn.disabled = locked or not play_ok
	swap_btn.disabled = locked or selc.is_empty()
	end_btn.disabled = locked
	_update_duo(s, selc)


## 出牌预估双色结算牌（稿 §5e .duo）：选中攻击牌时显示「攻 N × 倍率 M = 伤害」。
## 倍率口径 = 快照 double_mark/desperate（×2），无则 1；底值 = CARD_UNIT 展示口径
## （融合牌按 UNIT*n+(n-1)*2，与后端 fused_potency 同式，仅展示）。
func _update_duo(s: Dictionary, selc: Dictionary) -> void:
	var kind := str(selc.get("kind", ""))
	if not (kind == "light" or kind == "heavy"):
		duo.visible = false
		return
	var base := int(CARD_UNIT.get(kind, 0))
	var tier := int(selc.get("tier", 0))
	if tier >= 2:
		base = base * tier + (tier - 1) * 2
	var you := _side(s, "you")
	var mult := 2 if (bool(you.get("double_mark", false))
			or bool(you.get("desperate", false))) else 1
	duo.set_blocks(["攻击", base], ["倍率", "×%d" % mult], ["伤害", base * mult])
	duo.visible = true


# ---- 下注（同 21点）----
func _on_chip(v: int, chip: ChipView) -> void:
	if busy or v > _bet_cap:
		return
	Sfx.play("chip")
	pending_bet = mini(pending_bet + v, _bet_cap)
	for i in chip_wrappers.size():
		var w: Dictionary = chip_wrappers[i]
		var sel: bool = w["chip"] == chip
		w["chip"].selected = sel
		var ty := 6.0 if sel else 12.0
		# micro .12 CUBIC OUT（C 分级；去 TRANS_BACK 过冲）
		create_tween().tween_property(w["chip"], "position:y", ty, 0.12) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	_refresh_bet_ui()


func _on_clear() -> void:
	if busy:
		return
	Sfx.play("flip")
	pending_bet = 0
	for w: Dictionary in chip_wrappers:
		w["chip"].selected = false
		create_tween().tween_property(w["chip"], "position:y", 12.0, 0.12) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	_refresh_bet_ui()


func _on_deal() -> void:
	if busy or pending_bet < _bet_min or pending_bet > _bet_cap:
		return
	Sfx.play("chip")
	deal_btn.disabled = true
	busy = true
	Net.send("game_bet", {"amount": pending_bet})


func _refresh_bet_ui() -> void:
	pill_bet.text = "本局押注 %s" % (str(pending_bet) if pending_bet > 0 else "-")
	deal_btn.disabled = busy or pending_bet < _bet_min or pending_bet > _bet_cap
	deal_btn.set_sub(("押注 %d · 点击开局" % pending_bet) if pending_bet > 0 else "点选筹码下注")


# ---- 行动发送 ----
func _send_main(action: String) -> void:
	if busy or _spin_lock:
		return
	if action != "end_turn" and _selected < 0:
		return
	Sfx.play("deal")
	busy = true
	if action == "end_turn":
		Net.send("game_action", {"action": "end_turn"})
	else:
		Net.send("game_action", {"action": action, "params": {"index": _selected}})
		_selected = -1
	_render_controls(snap)


func _send_skill(id: String) -> void:
	if busy or _spin_lock:
		return
	Sfx.play("m3_skill")
	busy = true
	Net.send("game_action", {"action": "skill", "params": {"id": id}})
	_render_controls(snap)


func _send_fuse() -> void:
	if busy or _spin_lock or _selected < 0:
		return
	Sfx.play("m3_skill")
	busy = true
	Net.send("game_action", {"action": "fuse", "params": {"index": _selected}})
	_selected = -1
	_render_controls(snap)


func _send_desperate() -> void:
	if busy or _spin_lock:
		return
	Sfx.play("m3_skill")
	busy = true
	Net.send("game_action", {"action": "desperate"})
	_render_controls(snap)


# ---- 结算后再来（纯前端组合：开局 → 自动下注）----
func _start_new(mode: String) -> void:
	if busy:
		return
	busy = true
	_auto_mode = mode
	same_btn.disabled = true
	double_btn.disabled = true
	change_btn.disabled = true
	Net.send("game_start", {"game_type": "cardbattle"})


func _maybe_auto_bet(s: Dictionary) -> void:
	if _auto_mode.is_empty():
		return
	if not (str(s.get("phase", "")) == "betting" and str(s.get("last_event", "")) == "start"):
		return
	var mode := _auto_mode
	_auto_mode = ""
	var max_allowed := mini(int(s.get("bet_max", 1000)), int(s.get("balance", 0)))
	var amount := _last_bet
	if mode == "double":
		amount = _last_bet * 2
	amount = mini(amount, max_allowed)
	if amount >= int(s.get("bet_min", 10)):
		pending_bet = 0
		busy = true
		Sfx.play("chip")
		Net.send("game_bet", {"amount": amount})


# ============================================================
# 她的台词（game_comment，打字机；命运轮悬念期先扣住）
# ============================================================
func _on_comment(payload: Dictionary) -> void:
	var text := str(payload.get("text", ""))
	if text.is_empty():
		return
	if _spin_lock:
		_pending_comments.append(payload)
		return
	chat_stack.push(text, "her", true)   # 打字机浮现（转盘结束按序放出）


func _on_system(text: String) -> void:
	sys_label.text = _strip_deco(text)
	sys_label.visible = true
	var tw := create_tween()
	tw.tween_interval(5.0)
	tw.tween_callback(func() -> void: sys_label.visible = false)


func _on_error(payload: Dictionary) -> void:
	busy = false
	if _chat_waiting:
		_chat_waiting = false
		chat_send.disabled = false
		chat_stack.stop_typing()
	sys_label.text = "！%s" % str(payload.get("message", "操作失败"))
	sys_label.visible = true
	var tw := create_tween()
	tw.tween_interval(4.0)
	tw.tween_callback(func() -> void: sys_label.visible = false)
	_render_controls(snap)
