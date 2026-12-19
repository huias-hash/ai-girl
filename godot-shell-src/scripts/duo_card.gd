class_name DuoCard
extends PanelContainer
## 双色结算牌（批二v2步3a-3，final-v2 稿 §5e .duo / 01 Balatro chips × mult）：
## 加法蓝 × 倍率红 = 金。毡面暗牌底（black .30 + stitch 边 + radius 14）上挂
## 三块 d-num（min-w 56 · h46 · radius 10 · mono 17/800 · 上小字 11px），
## 块间 ×/= 白色 17/800。数值两色 = --num-add/--num-mult，结果 = --gold（深字）。
## 用途：卡战中央出牌预估（攻 × 加倍 = 伤害），详见 cardbattle.gd。

var add_val: Label
var mult_val: Label
var gold_val: Label
var add_cap: Label
var mult_cap: Label
var gold_cap: Label


func _init() -> void:
	var sb := UIKit.flat(Color(0, 0, 0, 0.30), UIKit.COL_STITCH, 14, 1)
	sb.content_margin_left = 13
	sb.content_margin_right = 13
	sb.content_margin_top = 9
	sb.content_margin_bottom = 9
	add_theme_stylebox_override("panel", sb)
	mouse_filter = Control.MOUSE_FILTER_IGNORE

	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 9)
	add_child(row)

	var a := _num_block(UIKit.COL_ME)
	add_val = a[1]
	add_cap = a[2]
	row.add_child(a[0])
	row.add_child(_x_label("×"))
	var m := _num_block(UIKit.COL_DANGER)
	mult_val = m[1]
	mult_cap = m[2]
	row.add_child(m[0])
	row.add_child(_x_label("="))
	var g := _num_block(UIKit.COL_PRIZE)
	gold_val = g[1]
	gold_cap = g[2]
	(g[1] as Label).add_theme_color_override("font_color", UIKit.COL_GOLD_INK)
	(g[2] as Label).add_theme_color_override("font_color", Color(UIKit.COL_GOLD_INK, 0.8))
	row.add_child(g[0])


func _x_label(t: String) -> Label:
	var l := UIKit.label(t, 17, Color.WHITE, true)
	l.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	return l


## d-num 块：色底 radius 10 + 顶高光/厚度（自绘线近似稿 inset 双影）+ 上小字 + 值
func _num_block(bg: Color) -> Array:
	var p := PanelContainer.new()
	var sb := UIKit.flat(bg, Color.TRANSPARENT, 10, 0)
	sb.content_margin_left = 8
	sb.content_margin_right = 8
	sb.content_margin_top = 5
	sb.content_margin_bottom = 6
	p.add_theme_stylebox_override("panel", sb)
	p.custom_minimum_size = Vector2(56, 46)
	# 稿 box-shadow inset 0 1px 0 white .30 / 0 2px 0 black .25 → 顶/底细线
	p.draw.connect(func() -> void:
		p.draw_rect(Rect2(3, 0, p.size.x - 6, 1), Color(1, 1, 1, 0.30))
		p.draw_rect(Rect2(3, p.size.y - 2, p.size.x - 6, 2), Color(0, 0, 0, 0.25)))
	var v := VBoxContainer.new()
	v.alignment = BoxContainer.ALIGNMENT_CENTER
	v.add_theme_constant_override("separation", 0)
	p.add_child(v)
	var cap := UIKit.label("", 11, Color(1, 1, 1, 0.88), true)
	cap.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	v.add_child(cap)
	var val := UIKit.label("0", 17, Color.WHITE, true)
	val.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	v.add_child(val)
	return [p, val, cap]


## 三块一次更新：[[小字, 值], [小字, 值], [小字, 值]] = 加法/倍率/结果
func set_blocks(adds: Array, mult: Array, gold: Array) -> void:
	add_cap.text = str(adds[0])
	add_val.text = str(adds[1])
	mult_cap.text = str(mult[0])
	mult_val.text = str(mult[1])
	gold_cap.text = str(gold[0])
	gold_val.text = str(gold[1])
