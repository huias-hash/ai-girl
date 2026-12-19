class_name BlackjackActions
extends Control
## 操作层（21点牌桌）：下注筹码行 / 确认发牌 / 行动按钮组（要牌 / 停牌 / 加倍）/
## 庄家回合提示 / 结算组（同注 / 换注 / 回大厅）/ 弃局组。
##
## 只负责"长什么样、点了发什么信号"，不取快照、不发 WS：
##   - chip_picked(value, chip)  点了某档筹码
##   - clear_pressed           清零
##   - deal_pressed            确认发牌
##   - action_pressed(action)   要牌 / 停牌 / 加倍
##   - same_bet_pressed        再来一局 · 同注
##   - change_pressed          换注再来
##   - lobby_pressed           回大厅
## 宿主 blackjack.gd 接线到 Net / Sfx。

signal chip_picked(value: int, chip: ChipView)
signal clear_pressed
signal deal_pressed
signal action_pressed(action: String)
signal same_bet_pressed
signal change_pressed
signal lobby_pressed

const Assets := preload("res://scripts/blackjack/blackjack_assets.gd")
const Board := preload("res://scripts/blackjack/blackjack_board.gd")

var action_bar: GradientPanel
var bet_group: VBoxContainer
var act_group: VBoxContainer
var div_bet: ColorRect
var div_act: ColorRect
var mid_hint: Label
var settled_group: HBoxContainer
var abandoned_group: HBoxContainer
var deal_btn: LuxButton
var hit_btn: LuxButton
var stand_btn: LuxButton
var dbl_btn: LuxButton
var change_btn: LuxButton
var same_btn: LuxButton
var chip_wrappers: Array = []

var _rects: Dictionary = {}
var _board: Board
var _chip_tw: Dictionary = {}


func setup(stage: Control, rects: Dictionary, board: Board) -> void:
	_rects = rects
	_board = board
	action_bar = GradientPanel.new([], 14, Vector2(0, 0))
	var cr := UIKit.rect(rects, "controls")
	stage.add_child(action_bar)
	action_bar.position = cr.position
	action_bar.size = cr.size

	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", 22)
	action_bar.add_child(row)

	_build_bet_group(row)
	div_bet = _vsep()
	row.add_child(div_bet)

	deal_btn = LuxButton.new("gold", "确认发牌", "点选筹码下注", "spade",
			Vector2(220, 48), 15)
	deal_btn.radius = 14
	deal_btn.sub_size = 11
	deal_btn.icon_px = 22
	deal_btn.pressed.connect(func() -> void: deal_pressed.emit())
	row.add_child(deal_btn)

	div_act = _vsep()
	row.add_child(div_act)

	_build_act_group(row)

	mid_hint = UIKit.label("她在想要不要拿牌…", 14, UIKit.COL_GOLD, true)
	mid_hint.visible = false
	row.add_child(mid_hint)

	_build_settled_group(row)
	_build_abandoned_group(row)

	# 首条快照到达前全部隐藏，防操作条闪现全组
	bet_group.visible = false
	div_bet.visible = false
	deal_btn.visible = false
	div_act.visible = false
	act_group.visible = false
	mid_hint.visible = false
	settled_group.visible = false
	abandoned_group.visible = false


# ============================================================
# 静态构建
# ============================================================
func _build_bet_group(row: HBoxContainer) -> void:
	bet_group = VBoxContainer.new()
	bet_group.add_theme_constant_override("separation", 5)
	row.add_child(bet_group)
	bet_group.add_child(UIKit.label("押注 · 点选筹码", 11, UIKit.COL_TEXT_3, true))
	var rack := HBoxContainer.new()
	rack.alignment = BoxContainer.ALIGNMENT_CENTER
	rack.add_theme_constant_override("separation", 10)
	bet_group.add_child(rack)
	for i: int in Assets.BET_DENOMS.size():
		var v: int = Assets.BET_DENOMS[i]
		var wrap := Control.new()
		wrap.custom_minimum_size = Vector2(48, 58)
		var chip := ChipView.new(v)
		chip.position = Vector2(0, 12)
		chip.pressed.connect(_on_chip.bind(v, chip))
		wrap.add_child(chip)
		rack.add_child(wrap)
		chip_wrappers.append({"wrap": wrap, "chip": chip, "value": v})
	var clear := LuxButton.new("ghost_red", "清零", "", "", Vector2(88, 48), 13)
	clear.pressed.connect(func() -> void: clear_pressed.emit())
	rack.add_child(clear)


func _build_act_group(row: HBoxContainer) -> void:
	act_group = VBoxContainer.new()
	act_group.add_theme_constant_override("separation", 5)
	row.add_child(act_group)
	# 顶部占位：提示字下压，脱离「我」身份卡下边框，留 ≥14px 留白（脚本不可写 margin_top，用 spacer 撑高）。
	var gap := Control.new()
	gap.custom_minimum_size = Vector2(0, 14)
	gap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	act_group.add_child(gap)
	act_group.add_child(UIKit.label("行动 · 你的回合", 11, UIKit.COL_TEXT, true))
	var arow := HBoxContainer.new()
	arow.add_theme_constant_override("separation", 14)
	act_group.add_child(arow)
	hit_btn = LuxButton.new("blue", "要牌", "", "hit", Vector2(132, 48), 14)
	hit_btn.icon_px = 20
	hit_btn.pressed.connect(func() -> void: action_pressed.emit("hit"))
	arow.add_child(hit_btn)
	stand_btn = LuxButton.new("on_felt", "停牌", "", "stand", Vector2(132, 48), 14)
	stand_btn.icon_px = 20
	stand_btn.pressed.connect(func() -> void: action_pressed.emit("stand"))
	arow.add_child(stand_btn)
	dbl_btn = LuxButton.new("gold2", "加倍", "", "dbl", Vector2(132, 48), 14)
	dbl_btn.icon_px = 20
	dbl_btn.pressed.connect(func() -> void: action_pressed.emit("double"))
	arow.add_child(dbl_btn)


func _build_settled_group(row: HBoxContainer) -> void:
	settled_group = HBoxContainer.new()
	settled_group.add_theme_constant_override("separation", 14)
	settled_group.visible = false
	row.add_child(settled_group)
	same_btn = LuxButton.new("gold2", "再来一局 · 同注", "", "", Vector2(200, 48), 15)
	same_btn.pressed.connect(func() -> void: same_bet_pressed.emit())
	settled_group.add_child(same_btn)
	change_btn = LuxButton.new("on_felt", "换注再来", "", "", Vector2(132, 48), 14)
	change_btn.pressed.connect(func() -> void: change_pressed.emit())
	settled_group.add_child(change_btn)
	settled_group.add_child(_lobby_btn())


func _build_abandoned_group(row: HBoxContainer) -> void:
	abandoned_group = HBoxContainer.new()
	abandoned_group.add_theme_constant_override("separation", 14)
	abandoned_group.visible = false
	row.add_child(abandoned_group)
	abandoned_group.add_child(UIKit.label("对局已放弃 · 押注已退还", 14, UIKit.COL_TEXT_2))
	abandoned_group.add_child(_lobby_btn())


func _lobby_btn() -> LuxButton:
	var b := LuxButton.new("on_felt", "回大厅", "", "", Vector2(132, 48), 14)
	b.pressed.connect(func() -> void: lobby_pressed.emit())
	return b


func _vsep() -> ColorRect:
	var s := ColorRect.new()
	s.color = UIKit.COL_BORDER
	s.custom_minimum_size = Vector2(1, 54)
	s.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	return s


# ============================================================
# 供宿主调用
# ============================================================
## 刷新下注区：底池文案 / 发牌钮可用态 / 押注区迷你筹码堆。
func refresh_bet_ui(pending: int, min_bet: int, cap: int, busy: bool) -> void:
	_board.set_pot(str(pending) if pending > 0 else "-")
	deal_btn.disabled = busy or pending < min_bet or pending > cap
	deal_btn.set_sub(("押注 %d · 点击开局" % pending) if pending > 0 else "点选筹码下注")
	_board.refresh_betspot(pending)


func set_chip_enabled(busy: bool, cap: int) -> void:
	for w: Dictionary in chip_wrappers:
		w["chip"].disabled = busy or int(w["value"]) > cap


## 按 phase 切换各组可见性与按钮可用态（镜像旧 `_render_controls`）。
func set_controls(s: Dictionary, busy: bool, pending: int) -> void:
	var phase := str(s.get("phase", ""))
	var active := bool(s.get("active", false))
	deal_btn.set_pad(phase == "betting" and active)
	hit_btn.set_pad(phase == "player_turn" and active)
	same_btn.set_pad(phase == "settled")

	bet_group.visible = false
	deal_btn.visible = false
	div_bet.visible = false
	act_group.visible = false
	div_act.visible = false
	mid_hint.visible = false
	settled_group.visible = false
	abandoned_group.visible = false

	if phase == "betting" and active:
		bet_group.visible = true
		deal_btn.visible = true
		div_bet.visible = true
		var balance := Assets.int_or(s.get("balance"), 0)
		var cap := mini(Assets.int_or(s.get("bet_max", 1000), 1000), balance)
		set_chip_enabled(busy, cap)
		refresh_bet_ui(pending, Assets.int_or(s.get("bet_min", 10), 10), cap, busy)
	elif phase == "player_turn" and active:
		act_group.visible = true
		div_act.visible = true
		hit_btn.disabled = busy
		stand_btn.disabled = busy
		dbl_btn.disabled = busy or not bool(s.get("can_double", false))
	elif phase == "dealer_turn" and active:
		mid_hint.visible = true
		mid_hint.text = "她在想要不要拿牌…"
	elif phase == "settled":
		settled_group.visible = true
		var bet := Assets.int_or(s.get("bet", 0), 0)
		var balance := Assets.int_or(s.get("balance", 0), 0)
		same_btn.visible = bet > 0 and bet <= balance
		same_btn.disabled = busy
		change_btn.disabled = busy
	elif phase == "abandoned":
		abandoned_group.visible = true


## 筹码抬升 / 回落：micro 级 .12 QUAD OUT，无过冲；打断先 kill 旧 tween。
func animate_chip_y(chip: ChipView, ty: float) -> void:
	var old: Tween = _chip_tw.get(chip)
	if old != null and old.is_valid():
		old.kill()
	var tw := create_tween()
	_chip_tw[chip] = tw
	tw.tween_property(chip, "position:y", ty, 0.12) \
			.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)


func _on_chip(v: int, chip: ChipView) -> void:
	chip_picked.emit(v, chip)
