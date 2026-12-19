class_name ChipView
extends Button
## 稿 .chip 筹码（批二v2换肤）：46px（迷你 34=稿 .chip.sm）圆片 · 面额色平涂 ·
## 白 4px 虚线圈（稿 border 4px dashed white .88）+ 1px 黑 .20 外描边 + 白字面值
## + 上下内嵌受光弧（稿 inset 双影近似）。
## 面额 → 主题语义色（稿 .chip.c10=info / c25=success / c50=warning / c100=accent，
## 壳面额阶梯 10/50/100/500 按序映射 info→success→warning→accent）。
## 选中金环 + 上浮箭头（壳交互语义保留，金=--fx-gold）。

var value := 100
var mini := false
var selected := false


func _init(value_ := 100, mini_ := false) -> void:
	value = value_
	mini = mini_
	focus_mode = Control.FOCUS_ALL   # 筹码键盘可达（规范 §7.1）；焦点环在 _draw 末尾自绘
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	var d := 34.0 if mini else 46.0
	custom_minimum_size = Vector2(d, d)
	size = Vector2(d, d)
	pivot_offset = Vector2(d, d) * 0.5
	for st in ["normal", "hover", "pressed", "disabled", "focus"]:
		add_theme_stylebox_override(st, StyleBoxEmpty.new())


## 面额 → 稿四色阶梯（info/success/warning/accent）
func _denom_col() -> Color:
	if value >= 500:
		return UIKit.COL_HER
	if value >= 100:
		return UIKit.COL_GOLD
	if value >= 50:
		return UIKit.COL_WIN
	return UIKit.COL_ME


func _draw() -> void:
	modulate = Color(1, 1, 1, 0.4) if disabled else Color.WHITE
	var base := _denom_col()
	var d := size.x
	var r := d * 0.5
	var c := Vector2(r, r)
	var thick := 2.0 if mini else 3.0
	# 落影 + 底缘厚度（稿 0 3px 0 black .24）
	if not mini:
		draw_circle(c + Vector2(0, 6), r, Color(0, 0, 0, 0.18))
	draw_circle(c + Vector2(0, thick), r, base.darkened(0.3))
	# 本体
	draw_circle(c, r, base)
	# 外描边（稿 outline 1px rgba(0,0,0,.20)）
	draw_arc(c, r - 0.5, 0, TAU, 48, Color(0, 0, 0, 0.20), 1.0)
	# 白虚线圈（稿 border 4px dashed white .88；mini 3px）
	var ring_r := r - (3.0 if mini else 4.5)
	var ring_w := 3.0 if mini else 4.0
	var n := 10 if mini else 14
	var dash := TAU / float(n) * 0.5
	for i in n:
		var a0 := TAU * float(i) / float(n)
		draw_arc(c, ring_r, a0, a0 + dash, 6, Color(1, 1, 1, 0.88), ring_w)
	# 内嵌受光（稿 inset 0 2px 3px white .30 / inset 0 -3px 4px black .22 的弧近似）
	draw_arc(c, r - 2.0, PI, TAU, 24, Color(1, 1, 1, 0.28), 2.0)
	draw_arc(c, r - 2.5, 0.0, PI, 24, Color(0, 0, 0, 0.20), 2.5)
	# 面值（稿 13px 800 白字 + 微影）
	var fs := 11 if mini else 13
	draw_string(UIKit.font_bold(), Vector2(0, r + fs * 0.36), str(value),
			HORIZONTAL_ALIGNMENT_CENTER, d, fs, Color.WHITE)
	# 选中金环 + 指示箭头（壳交互语义；金=--fx-gold）
	if selected:
		var gold := UIKit.COL_FX_GOLD
		draw_arc(c, r + 3.0, 0, TAU, 48, Color(gold, 0.35), 7.0)
		draw_arc(c, r + 3.0, 0, TAU, 48, gold, 3.0)
		var tip := Vector2(c.x, d + thick + 4.0)
		draw_colored_polygon(PackedVector2Array([
			tip + Vector2(-5, 4), tip + Vector2(5, 4), tip]), gold)
	# 键盘焦点环：3px focus_ring 外扩（规范 §7.1；禁用态不画）
	if has_focus() and not disabled:
		draw_arc(c, r + 3.0, 0, TAU, 48, UIKit.COL_FOCUS_RING, 3.0)
