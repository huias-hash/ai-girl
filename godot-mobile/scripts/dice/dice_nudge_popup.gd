class_name DiceNudgePopup
extends PanelContainer
## 拨骰小弹窗（重投这颗 / 翻转点数）。
##
## 整局只建一个实例反复复用（open/close 切 visible），不再每次 queue_free 重建。
## 宿主收到 nudged(kind, idx) 后负责上行 WS 与音效。
## 竖屏触摸口径：按钮命中区 ≥48px 高。

signal nudged(kind: String, idx: int)

var _idx := -1


func _init() -> void:
	visible = false
	mouse_filter = Control.MOUSE_FILTER_STOP
	var psb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG, 10, 1.5)
	psb.shadow_color = Color(0, 0, 0, 0.4)
	psb.shadow_size = 8
	psb.content_margin_left = 8
	psb.content_margin_right = 8
	psb.content_margin_top = 8
	psb.content_margin_bottom = 8
	add_theme_stylebox_override("panel", psb)
	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 8)
	add_child(v)
	var rr := LuxButton.new("plank", "重投这颗", "", "", Vector2(140, 48), 13)
	rr.pressed.connect(_emit.bind("reroll"))
	v.add_child(rr)
	var fl := LuxButton.new("plank", "翻转点数", "", "", Vector2(140, 48), 13)
	fl.pressed.connect(_emit.bind("flip"))
	v.add_child(fl)


func open(p_idx: int, at: Vector2) -> void:
	_idx = p_idx
	position = at
	visible = true
	move_to_front()


func close() -> void:
	visible = false
	_idx = -1


func is_open() -> bool:
	return visible


func current_idx() -> int:
	return _idx


func _emit(kind: String) -> void:
	var i := _idx
	close()
	nudged.emit(kind, i)
