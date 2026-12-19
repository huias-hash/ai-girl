class_name RulesOverlay
extends Control
## 玩法教程浮层。2026-12-05 HIG 改版：
## · 暗幕统一 rgba(0,0,0,.40)（改版前 Color(0.008,0.004,0.03,0.55) 紫幕，与抽屉 0.4 不一致）
## · 面板 720 宽（改版前硬编码 800×636）、mat_sheet 材质底、r-xl 20
## · Esc 关闭 + 焦点捕获（改版前只能点暗幕/关闭钮）
## · 关闭钮 32×32 圆形图标钮（改版前 30×30 文字 "×"）
## 用法：add_child(RulesOverlay.new("blackjack"))；点背景/关闭钮/Esc 即销毁。
## 文案来自 GameRules（rules.js 原样搬运），【】行渲染为金色小节标题。

var game_type := "blackjack"
var _panel: Panel
## 正文/条目色：默认沿用 UIKit.COL_TEXT_2（其他桌不动）；钓鱼独钓传 Data.COL_SUB 加深（P1-10 对比度）。
var _body_col: Color = UIKit.COL_TEXT_2


func _init(game_type_ := "blackjack", body_col: Variant = null) -> void:
	game_type = game_type_
	if body_col != null:
		_body_col = body_col
	set_anchors_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP


func _ready() -> void:
	# 暗幕（点击关闭）
	var dim := ColorRect.new()
	dim.set_anchors_preset(Control.PRESET_FULL_RECT)
	dim.color = Color(0, 0, 0, 0.40)
	dim.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed:
			queue_free())
	add_child(dim)

	# 主面板（720 宽 × 内容自适应高，上限 640）
	var panel := Panel.new()
	panel.set_anchors_preset(Control.PRESET_CENTER)
	panel.grow_horizontal = Control.GROW_DIRECTION_BOTH
	panel.grow_vertical = Control.GROW_DIRECTION_BOTH
	panel.offset_left = -360
	panel.offset_right = 360
	panel.offset_top = -320
	panel.offset_bottom = 320
	panel.add_theme_stylebox_override("panel", UIKit.flat(UIKit.COL_MAT_SHEET,
			UIKit.COL_SEPARATOR, 20, 1))
	add_child(panel)
	_panel = panel

	var v := VBoxContainer.new()
	v.set_anchors_preset(Control.PRESET_FULL_RECT)
	v.offset_left = 24
	v.offset_right = -24
	v.offset_top = 20
	v.offset_bottom = -20
	v.add_theme_constant_override("separation", 12)
	panel.add_child(v)

	# 头部：标题 + 关闭
	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 10)
	v.add_child(head)
	head.add_child(GameIcon.new("book", 20, UIKit.COL_GOLD))
	head.add_child(UIKit.label("玩法教程", 17, UIKit.COL_TEXT, true))
	var npill: PanelContainer = UIKit.pill(GameRules.display_name(game_type), 11,
			UIKit.COL_HER, UIKit.COL_ACCENT_SOFT, Color(UIKit.COL_HER, 0.4))[0]
	head.add_child(npill)
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	var close := LuxButton.new("ghost_dark", "", "", "x", Vector2(32, 32), 13)
	close.capsule = true
	close.icon_px = 14
	close.pressed.connect(queue_free)
	head.add_child(close)

	# 正文
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	v.add_child(scroll)
	var body := VBoxContainer.new()
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.add_theme_constant_override("separation", 4)
	scroll.add_child(body)

	for line: String in GameRules.text_for(game_type).split("\n"):
		var t := line.strip_edges()
		if t.is_empty():
			var gap := Control.new()
			gap.custom_minimum_size = Vector2(0, 8)
			body.add_child(gap)
		elif t.begins_with("【"):
			var h := UIKit.label(t, 15, UIKit.COL_GOLD, true)
			body.add_child(h)
			body.add_child(_rule_sep())
		elif t.begins_with("·"):
			body.add_child(_rule_item(t))
		else:
			body.add_child(UIKit.label(t, 13, _body_col))

	# 焦点捕获：打开即抓焦点，Esc 关闭
	close.grab_focus()


## Esc 关闭（改版新增）。InputMap 动作由 main.gd _setup_input_map 注册。
func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel"):
		get_viewport().set_input_as_handled()
		queue_free()


func _rule_sep() -> Control:
	var s := ColorRect.new()
	s.color = UIKit.COL_SEPARATOR
	s.custom_minimum_size = Vector2(220, 1)
	s.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	return s


func _rule_item(t: String) -> Control:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	var dot := ColorRect.new()
	dot.color = UIKit.COL_GOLD
	dot.custom_minimum_size = Vector2(5, 5)
	dot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(dot)
	var l := UIKit.label(t.substr(1).strip_edges(), 13, _body_col)
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(l)
	return row
