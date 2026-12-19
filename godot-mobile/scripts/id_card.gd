class_name IdCard
extends Control
## ID 卡（批二v2步3a-3，final-v2 视觉稿 §4c .idcard）：双人角本体
## （02 DDG YOU/THE MANAGER + 09 Wildfrost 单位牌）。色框卡：surface 面 +
## 2px 身份色边（她=--idc-her/--accent · 我=--idc-me/--info 钢青）+ radius 14 +
## 厚度底边（0 3px 0 black .22）；内容 = 46px 圆角方头像框 + 名字 13/800 +
## 状态词 11 + 数据行（稿 .idc-rows，add_row 挂入）。
## 火漆状态徽章（WaxBadge 内件）扣卡角：右上转 8°（她）/ 左上转 -8°（我，稿无
## badge_me，仅她侧启用）。头像本步仍用 AvatarView 占位贴图（步3b 接后端动态图）。
## 用法：UIKit.place(card, spec, "idcard_her") 摆到 layout 块（稿给出定稿尺寸）。

const AV := 46.0   # 稿 .idc-av 46×46


func _init(who_ := "her") -> void:
	who = who_
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	var card := PanelContainer.new()
	card.set_anchors_preset(Control.PRESET_FULL_RECT)
	var idc: Color = UIKit.COL_HER if who == "her" else UIKit.COL_ME
	var sb := UIKit.flat(UIKit.COL_PANEL, idc, 14, 2)
	sb.content_margin_left = 8
	sb.content_margin_right = 12
	sb.content_margin_top = 8
	sb.content_margin_bottom = 10
	card.add_theme_stylebox_override("panel", sb)
	add_child(card)
	# 厚度底边（稿 box-shadow 0 3px 0 black .22）：画在卡面之下沿底边 3px
	card.draw.connect(func() -> void:
		var r := Rect2(Vector2.ZERO, card.size)
		var lo := UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.22), 14, 3)
		lo.border_width_left = 0
		lo.border_width_right = 0
		lo.border_width_top = 0
		card.draw_style_box(lo, r.grow(1.5)))

	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 6)
	card.add_child(v)

	# idc-top：头像框 + 名字/状态词（我侧行序镜像 + 右对齐，稿 .corner.me）
	var top := HBoxContainer.new()
	top.add_theme_constant_override("separation", 9)
	v.add_child(top)
	var frame := Panel.new()
	var fsb := UIKit.flat(UIKit.COL_BG_SUNKEN, idc, 12, 2)
	frame.add_theme_stylebox_override("panel", fsb)
	frame.custom_minimum_size = Vector2(AV, AV)
	frame.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	frame.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(AvatarView.new(who, AV - 8.0, false))
	top.add_child(frame)

	var meta := VBoxContainer.new()
	meta.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	meta.alignment = BoxContainer.ALIGNMENT_CENTER
	meta.add_theme_constant_override("separation", 0)
	top.add_child(meta)
	if who == "me":
		meta.alignment = BoxContainer.ALIGNMENT_END
		top.move_child(meta, 0)   # 稿 .corner.me .idc-top flex-direction: row-reverse
	name_label = UIKit.label("她" if who == "her" else "我", 13, UIKit.COL_TEXT, true)
	meta.add_child(name_label)
	state_label = UIKit.label("", 11, UIKit.COL_TEXT_2)
	meta.add_child(state_label)

	rows_box = VBoxContainer.new()
	rows_box.add_theme_constant_override("separation", 5)
	v.add_child(rows_box)


var who := "her"
var name_label: Label
var state_label: Label
var rows_box: VBoxContainer
var badge: WaxBadge = null


## 挂状态徽章（稿 .badge-state 扣卡角：她右上转 8°；only her 侧）
func make_badge() -> WaxBadge:
	badge = WaxBadge.new()
	# 徽章落卡右下角内侧：与上方金字招牌 / 规则文案完全错开水平带，不压任何字。
	badge.position = Vector2(size.x - 56.0 - 10.0, size.y - 56.0 - 8.0) if who == "her" \
			else Vector2(-13.0, size.y - 56.0 - 8.0)
	add_child(badge)
	return badge


## 按内容累加高度：头像行 + 各数据行 + 边距。调用方挂完行后调用，
## 禁止用固定卡高 clip 裁掉真实内容（clip 只允许裁装饰描边）。
func _fit_height() -> void:
	var rows_min := rows_box.get_combined_minimum_size().y
	var need := 46.0 + 6.0 + rows_min + 18.0
	size.y = maxf(size.y, need)


## 数据行（稿 .idc-row：可选 lab 11px + 内容；调用方自己追加 idc-num/count pill）
func add_row(lab := "") -> HBoxContainer:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 7)
	if lab != "":
		row.add_child(UIKit.label(lab, 11, UIKit.COL_TEXT_2))
	rows_box.add_child(row)
	return row


## 筹码计数 pill（稿 .idc-count：warning-soft 底 + warning 30% 边 + warning 11/800）
static func count_pill(text := "--") -> Array:
	var r := UIKit.pill(text, 11, UIKit.COL_GOLD, UIKit.COL_WARNING_SOFT,
			Color(UIKit.COL_GOLD, 0.30), Vector2(9, 2))
	# 对局数/连胜数是纯数字：走等宽数字字体（P1-2），数值变化不跳宽
	for c in r:
		if c is Label:
			c.add_theme_font_override("font", UIKit.num_font())
	return r


## 火漆封印状态徽章（02 DDG "HAS STOOD" 式）：56px 圆 + warning 蜡面 +
## 3px surface 边 + 1px 黑 .22 外圈 + 内白环 2.5px + 白字（小字拉字距）。
## 摆位由 IdCard.make_badge 扣卡角（-16/-13 出血），转 8°。
class WaxBadge extends Panel:
	var main_l: Label
	var sub_l: Label
	var _t := randf() * 10.0

	func _init() -> void:
		custom_minimum_size = Vector2(56, 56)
		size = Vector2(56, 56)
		pivot_offset = Vector2(28, 28)
		rotation_degrees = 8.0   # 稿 transform rotate(8deg)
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		var col := VBoxContainer.new()
		col.set_anchors_preset(Control.PRESET_FULL_RECT)
		col.alignment = BoxContainer.ALIGNMENT_CENTER
		col.add_theme_constant_override("separation", 0)
		add_child(col)
		main_l = UIKit.label("", 12, Color.WHITE, true)
		main_l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		col.add_child(main_l)
		sub_l = UIKit.label("", 11, Color(1, 1, 1, 0.92), true)
		sub_l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		col.add_child(sub_l)

	## 状态词 + 小字（如 "占上风"/"LEADING"）
	func set_state(zh: String, en := "") -> void:
		main_l.text = zh
		sub_l.text = en
		sub_l.visible = en != ""

	func _draw() -> void:
		var c := size * 0.5
		var r := 28.0
		# 1px 黑 .22 外圈（稿 outline）+ 3px surface 边（稿 border）
		draw_arc(c, r - 0.5, 0, TAU, 40, Color(0, 0, 0, 0.22), 1.0)
		draw_arc(c, r - 2.0, 0, TAU, 40, UIKit.COL_PANEL, 3.0)
		# 蜡面（稿 background var(--warning)）
		draw_circle(c, r - 3.5, UIKit.COL_GOLD)
		# 内白环 2.5px（稿 inset 0 0 0 2.5px white .38）
		var n := 18
		for i in n:
			var a0 := TAU * float(i) / float(n)
			draw_arc(c, r - 7.0, a0, a0 + TAU / float(n) * 0.62, 5,
					Color(1, 1, 1, 0.38), 2.5)
		# 火漆厚度（稿 0 3px 0 black .26）
		draw_arc(c + Vector2(0, 3), r - 3.5, PI * 0.15, PI * 0.85, 24,
				Color(0, 0, 0, 0.26), 2.0)
