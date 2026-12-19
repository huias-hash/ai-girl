class_name DiceModals
extends Control
## 骰子桌模态层：下注盖板 / 终局盖板 / 提示条。
##
## 只负责"长什么样、点了发什么信号"，不取快照、不发 WS：
##   - chip_picked(value)  玩家点了某档筹码
##   - bet_confirmed       玩家点了「确认开局」
##   - again_pressed       终局盖板「再来一局」
##   - lobby_pressed       终局盖板「回大厅」
## 宿主 dice.gd 接线到 Net / Sfx。

signal chip_picked(value: int)
signal bet_confirmed
signal again_pressed
signal lobby_pressed

const BET_VALUES: Array[int] = [10, 50, 100, 500]

var bet_group: PanelContainer
var settle_plate: PanelContainer
var hint_label: Label
var bet_amount := 0
var bet_chips: Array = []          # [{"chip": ChipView, "value": int}]，宿主与冒烟 harness 可读
var confirm_btn: LuxButton

var _settle_main: Label
var _settle_sub: Label
var _hint_tw: Tween = null


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	set_anchors_preset(Control.PRESET_FULL_RECT)
	_build_bet()
	_build_settle()
	hint_label = UIKit.label("", 13, Color(1, 1, 1, 0.95), true)
	hint_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hint_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	hint_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hint_label.z_index = 20
	add_child(hint_label)


## 提示条落位：横跨桌面上沿居中（几何取视觉稿 table 块，不手写坐标）。
func setup(rects: Dictionary) -> void:
	var t := UIKit.rect(rects, "table")
	hint_label.position = Vector2(t.position.x + t.size.x * 0.2, t.position.y + 10.0)
	hint_label.size = Vector2(t.size.x * 0.6, 28.0)


func _build_bet() -> void:
	bet_group = PanelContainer.new()
	var bsb := _modal_sb()
	bsb.content_margin_left = 16
	bsb.content_margin_right = 16
	bsb.content_margin_top = 12
	bsb.content_margin_bottom = 12
	bet_group.add_theme_stylebox_override("panel", bsb)
	bet_group.set_anchors_preset(Control.PRESET_CENTER)
	bet_group.offset_left = -190
	bet_group.offset_right = 190
	bet_group.offset_top = -96
	bet_group.offset_bottom = 96
	bet_group.visible = false
	add_child(bet_group)
	var bv := VBoxContainer.new()
	bv.alignment = BoxContainer.ALIGNMENT_CENTER
	bv.add_theme_constant_override("separation", 12)
	bet_group.add_child(bv)
	var lab := UIKit.label("下注开局", 14, UIKit.COL_TEXT, true)
	lab.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	bv.add_child(lab)
	var grid := HBoxContainer.new()
	grid.alignment = BoxContainer.ALIGNMENT_CENTER
	grid.add_theme_constant_override("separation", 12)
	bv.add_child(grid)
	for v: int in BET_VALUES:
		var chip := ChipView.new(v, true)
		chip.scale = Vector2(0.72, 0.72)
		chip.pressed.connect(func() -> void: chip_picked.emit(v))
		grid.add_child(chip)
		bet_chips.append({"chip": chip, "value": v})
	confirm_btn = LuxButton.new("gold", "确认开局", "", "", Vector2(128, 32), 13)
	confirm_btn.set_pad(true)
	confirm_btn.pressed.connect(func() -> void: bet_confirmed.emit())
	bv.add_child(confirm_btn)


func _build_settle() -> void:
	settle_plate = PanelContainer.new()
	var ssb := UIKit.flat(Color(0.055, 0.039, 0.11, 0.92), Color(UIKit.COL_PRIZE, 0.5), 12, 1)
	ssb.content_margin_left = 18
	ssb.content_margin_right = 18
	ssb.content_margin_top = 12
	ssb.content_margin_bottom = 12
	ssb.shadow_color = Color(0, 0, 0, 0.45)
	ssb.shadow_size = 12
	ssb.shadow_offset = Vector2(0, 4)
	settle_plate.add_theme_stylebox_override("panel", ssb)
	settle_plate.set_anchors_preset(Control.PRESET_CENTER)
	settle_plate.offset_left = -210
	settle_plate.offset_right = 210
	settle_plate.offset_top = -84
	settle_plate.offset_bottom = 84
	settle_plate.visible = false
	add_child(settle_plate)
	var sv := VBoxContainer.new()
	sv.alignment = BoxContainer.ALIGNMENT_CENTER
	sv.add_theme_constant_override("separation", 8)
	settle_plate.add_child(sv)
	_settle_main = UIKit.label("", 22, UIKit.COL_PRIZE, true)
	_settle_main.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	sv.add_child(_settle_main)
	_settle_sub = UIKit.label("", 12, Color(1, 1, 1, 0.92))
	_settle_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	sv.add_child(_settle_sub)
	var srow := HBoxContainer.new()
	srow.alignment = BoxContainer.ALIGNMENT_CENTER
	srow.add_theme_constant_override("separation", 10)
	sv.add_child(srow)
	var again := LuxButton.new("plank", "再来一局", "", "", Vector2(96, 30), 12)
	again.set_pad(true)
	again.pressed.connect(func() -> void: again_pressed.emit())
	srow.add_child(again)
	var lobby_btn := LuxButton.new("plank", "回大厅", "", "", Vector2(80, 30), 12)
	lobby_btn.set_pad(true)
	lobby_btn.pressed.connect(func() -> void: lobby_pressed.emit())
	srow.add_child(lobby_btn)


func _modal_sb() -> StyleBoxFlat:
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG, 12, 1.5)
	sb.shadow_color = Color(0, 0, 0, 0.40)
	sb.shadow_size = 10
	sb.shadow_offset = Vector2(0, 4)
	return sb


# ============================================================
# 供宿主调用
# ============================================================

## 点选筹码：只改本地选中态并记下面额，真假由宿主决定要不要上行。
func pick_chip(v: int) -> void:
	bet_amount = v
	for w: Dictionary in bet_chips:
		w["chip"].selected = (int(w["value"]) == v)


func set_bet_visible(b: bool) -> void:
	bet_group.visible = b


func reset_bet() -> void:
	bet_amount = 0
	for w: Dictionary in bet_chips:
		w["chip"].selected = false


func show_settle(main_text: String, sub_text: String) -> void:
	_settle_main.text = main_text
	_settle_sub.text = sub_text
	settle_plate.visible = true


func hide_settle() -> void:
	settle_plate.visible = false


## 常驻提示（不自动清）。
func set_hint(text: String) -> void:
	if _hint_tw != null:
		_hint_tw.kill()
		_hint_tw = null
	hint_label.text = text


## 临时提示：seconds 秒后自动清空（重复调用会重置计时）。
func flash_hint(text: String, seconds: float = 5.0) -> void:
	set_hint(text)
	if text == "" or not is_inside_tree():
		return
	_hint_tw = create_tween()
	_hint_tw.tween_interval(seconds)
	_hint_tw.tween_callback(func() -> void:
		if hint_label != null:
			hint_label.text = "")
