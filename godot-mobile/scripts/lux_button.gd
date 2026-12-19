class_name LuxButton
extends Button
## 按钮体系 —— 2026-12-05 Apple HIG 改版（需求/归档/HIG改版_20261205/界面设计规范_AppleHIG改版_20261205.md §6.1）。
##
## 形态（对照改版前）：
## · pad     = 主 CTA：primary_solid 实底 + on_primary 字 + 1px 顶高光；radius 14。
##             改版删除：4px 厚度底边 / inset 虚线内缝 / 外投影 / 双层 glow / 无限呼吸发光
##             （拟物语言，与 HIG 材质层级相反）。按下改为 scale .96 + pressed 色。
## · plank   = 次操作：fill_3 底 + label 字 + 无描边；radius 14。
##             改版删除：1.5px border-strong 描边 + 透明面（改为填充式次按钮）。
## · tinted  = 与她相关的次要操作：primary_soft 底 + primary_text 字。
## · capsule = 实色圆钮（聊天发送），radius = h/2。
## · ghost_dark / ghost_red = 顶栏工具钮：静置无面，hover 出 fill_4。
## · danger  = 破坏性操作：danger_fill 实底白字（必须配确认浮层）。
## · gold_solid = 彩头/续局实底：prize 金底 + gold_ink 深字（替代桌内 MiniBtn 金面）。
##
## 五态齐备：rest / hover / pressed / focus-visible / disabled。
## focus：3px focus_ring 外环（改版前 FOCUS_NONE + 全局 StyleBoxEmpty = 键盘完全不可达）。
## disabled：fill_4 底 + text_4 字（改版前 surface+border+text_2，旧实现曾整钮压暗到 1.12:1）。
##
## accent 参数语义已修正：blue/ink/gold/gold2/pink 全部落到对应形态，不再互相吞并
## （改版前 _pal() 只认 pad 与 capsule+blue，其余一律 plank —— 误导 API）。

var accent := "blue"
var main_text := ""
var sub_text := ""
var icon_kind := ""
var pulse := false        # 呼吸发光：默认关，且仅 pad 生效；"减弱动效"下不启动
var radius := 14          # 兼容旧调用点；实际圆角见 _rr()
var main_size := 15
var sub_size := 10
var icon_px := 22.0
var pad := false          # 主 CTA（每屏唯一）
var capsule := false      # 实色圆钮（聊天发送）
var tinted := false       # primary_soft 底 + primary_text 字

## 减弱动效（main.gd 按 ?motion=reduced 或主窗设置注入；默认 false）
static var reduce_motion := false

var _content: Control
var _sub_label: Label
var _t := randf() * 10.0
var _press_shift := false
var _disabled_seen := false
var _focus_seen := false
var _hover_seen := false
var _frozen_w := 0.0      # >0 = 调用方冻结宽（见 freeze_width），_sync_min_width 不再上抬


func _init(accent_ := "blue", main := "", sub := "", icon := "",
		min_size := Vector2(126, 58), main_size_ := 15) -> void:
	accent = accent_
	main_text = main
	sub_text = sub
	icon_kind = icon
	main_size = main_size_
	custom_minimum_size = min_size
	focus_mode = Control.FOCUS_ALL


## 冻结宽度（2026-12-05 串行收口）：默认行为是 `_sync_min_width` 只上抬不下调，
## 于是"稿上量好的窄钮"会被内部留白顶大。调用本方法后，当前 custom_minimum_size.x
## 成为权威值，不再被文字宽度改写 —— 桌面里 24px 高小钮（换注/回大厅/清零等）用它
## 绑定 H 批冻结尺寸。文字居中、贴边但不裁字由内容 CenterContainer 保证。
func freeze_width() -> void:
	_frozen_w = custom_minimum_size.x
	custom_minimum_size.x = _frozen_w


## 切换主 CTA 形态（按阶段唯一高亮；重绘 + 内容字色随 _pal 刷新）
func set_pad(v: bool) -> void:
	if pad == v:
		return
	pad = v
	_rebuild_content()
	queue_redraw()


## 形态判定：accent 显式优先，其次 pad/capsule/tinted 旗标。
func _kind() -> String:
	if accent == "ghost_red" or accent == "ghost_dark":
		return accent
	if accent == "danger":
		return "danger"
	if accent == "gold_solid":
		return "gold_solid"
	if accent == "on_felt":
		return "on_felt"
	if pad:
		return "pad"
	if capsule:
		return "capsule"
	if tinted or accent == "tinted":
		return "tinted"
	return "plank"


## 形态 → {bg, bg_hover, bg_pressed, txt, sub, border}
func _pal() -> Dictionary:
	var k := _kind()
	if disabled:
		# 禁用态：on_felt 半透明黑底 + 55% 白字（旧 fill_4 近黑底 text_4 灰字对比度不足，几乎不可读）。
		return {bg = Color(0, 0, 0, 0.35), bg_hover = Color(0, 0, 0, 0.35),
			bg_pressed = Color(0, 0, 0, 0.35), txt = Color(1, 1, 1, 0.55),
			sub = Color(1, 1, 1, 0.55), border = Color(1, 1, 1, 0.12)}
	match k:
		"ghost_red":
			return {bg = Color.TRANSPARENT, bg_hover = Color(UIKit.COL_DANGER, 0.12),
				bg_pressed = Color(UIKit.COL_DANGER, 0.20), txt = UIKit.COL_DANGER,
				sub = UIKit.COL_DANGER, border = Color.TRANSPARENT}
		"ghost_dark":
			return {bg = Color.TRANSPARENT, bg_hover = UIKit.COL_FILL_4,
				bg_pressed = UIKit.COL_FILL_3, txt = UIKit.COL_TEXT_2,
				sub = UIKit.COL_TEXT_2, border = Color.TRANSPARENT}
		"pad":
			# 红实底主 CTA：文字固定高对比象牙白（不随主题 on_primary 漂移），保证红底上读得清。
			return {bg = UIKit.COL_HER_SOLID, bg_hover = UIKit.COL_ACCENT_HOVER,
				bg_pressed = UIKit.COL_HER_PRESSED, txt = Color("FDF6E8"),
				sub = Color(Color("FDF6E8"), 0.92), border = Color.TRANSPARENT}
		"capsule":
			var c := UIKit.COL_ME_FILL if accent == "blue" else UIKit.COL_HER_SOLID
			return {bg = c, bg_hover = c.lightened(0.08), bg_pressed = c.darkened(0.12),
				txt = Color.WHITE, sub = Color(1, 1, 1, 0.85), border = Color.TRANSPARENT}
		"tinted":
			return {bg = UIKit.COL_ACCENT_SOFT, bg_hover = UIKit.COL_ACCENT_SOFT.lightened(0.04),
				bg_pressed = UIKit.COL_ACCENT_SOFT.darkened(0.06), txt = UIKit.COL_HER,
				sub = UIKit.COL_HER, border = Color.TRANSPARENT}
		"danger":
			return {bg = UIKit.COL_DANGER_FILL, bg_hover = UIKit.COL_DANGER_FILL.lightened(0.08),
				bg_pressed = UIKit.COL_DANGER_FILL.darkened(0.12), txt = Color.WHITE,
				sub = Color(1, 1, 1, 0.85), border = Color.TRANSPARENT}
		"gold_solid":
			# 彩头/续局实底（改版前是 emissive 金面 + 2px 厚度底；HIG 去厚度，只留实底）。
			return {bg = UIKit.COL_PRIZE, bg_hover = UIKit.COL_PRIZE.lightened(0.06),
				bg_pressed = UIKit.COL_PRIZE.darkened(0.08), txt = UIKit.COL_GOLD_INK,
				sub = Color(UIKit.COL_GOLD_INK, 0.8), border = Color.TRANSPARENT}
		"on_felt":
			# 毡面/深底上的次按钮（on-media）：半透明黑底 + 白字，三个主题下都压得住底
			# ——light 的浅毡与 dark/dusk 的深毡用同一个填色，不会出现"灰底深字陷进毡里"。
			return {bg = Color(0, 0, 0, 0.38), bg_hover = Color(0, 0, 0, 0.50),
				bg_pressed = Color(0, 0, 0, 0.60), txt = Color(1, 1, 1, 0.95),
				sub = Color(1, 1, 1, 0.78), border = Color.TRANSPARENT}
	return {bg = UIKit.COL_FILL_3, bg_hover = UIKit.COL_FILL_2,
		bg_pressed = UIKit.COL_FILL_1, txt = UIKit.COL_TEXT,
		sub = UIKit.COL_TEXT_2, border = Color.TRANSPARENT}


func _rr() -> float:
	if capsule:
		return size.y * 0.5
	return float(radius)


func _ready() -> void:
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	for st in ["normal", "hover", "pressed", "disabled", "focus"]:
		add_theme_stylebox_override(st, StyleBoxEmpty.new())
	_disabled_seen = disabled
	_rebuild_content()
	focus_entered.connect(queue_redraw)
	focus_exited.connect(queue_redraw)
	mouse_entered.connect(queue_redraw)
	mouse_exited.connect(queue_redraw)


func set_sub(s: String) -> void:
	sub_text = s
	if _sub_label != null:
		_sub_label.text = s


func set_main(t: String) -> void:
	main_text = t
	_rebuild_content()


func _rebuild_content() -> void:
	if _content != null:
		_content.queue_free()
	var a: Dictionary = _pal()
	var center := CenterContainer.new()
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var row := HBoxContainer.new()
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_theme_constant_override("separation", 9)
	if icon_kind != "":
		row.add_child(GameIcon.new(icon_kind, icon_px, a.txt))
	var col := VBoxContainer.new()
	col.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_theme_constant_override("separation", 1)
	var main_l := UIKit.label(main_text, main_size, a.txt, true)
	main_l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col.add_child(main_l)
	if sub_text != "":
		_sub_label = UIKit.label(sub_text, sub_size, a.sub, true)
		col.add_child(_sub_label)
	row.add_child(col)
	center.add_child(row)
	add_child(center)
	_content = center
	_sync_min_width(main_l)


## Button 不是容器：子节点不贡献最小尺寸。内容最小宽度须自算，
## 否则 HBox 里 custom_minimum_size.x=0 的按钮全部塌成 0 宽叠在一起。
## 例外：调用方 `freeze_width()` 过的按钮以冻结宽为准（窄钮不被内部留白顶大）。
func _sync_min_width(main_l: Label) -> void:
	if _frozen_w > 0.0:
		custom_minimum_size.x = _frozen_w
		return
	var text_w := 0.0
	if main_text != "" and main_l != null:
		text_w = main_l.get_minimum_size().x
	if sub_text != "" and _sub_label != null:
		text_w = maxf(text_w, _sub_label.get_minimum_size().x)
	var pad_x := 48.0 if pad else 28.0
	var w := text_w + (14.0 if main_text == "" and sub_text == "" else pad_x)
	if icon_kind != "":
		w += icon_px + 9.0
	custom_minimum_size.x = maxf(custom_minimum_size.x, ceilf(w))


func _process(delta: float) -> void:
	if disabled != _disabled_seen:
		_disabled_seen = disabled
		_rebuild_content()
		queue_redraw()
	# 按下：整钮 scale .96（HIG 按压反馈；改版前是内容下移 2px + 厚度底边压回）
	var prs := button_pressed and not disabled
	if prs != _press_shift:
		_press_shift = prs
		queue_redraw()
	var hov := is_hovered() and not disabled
	var foc := has_focus()
	if hov != _hover_seen or foc != _focus_seen:
		_hover_seen = hov
		_focus_seen = foc
		queue_redraw()
	# 呼吸发光：仅 pad + 显式开启 + 未减弱动效（改版前默认无限呼吸 = 持续视觉噪音）
	if pulse and pad and not disabled and not reduce_motion:
		_t += delta
		queue_redraw()


func _draw() -> void:
	var a: Dictionary = _pal()
	var r := Rect2(Vector2.ZERO, size)
	var rr := _rr()
	var hov := is_hovered() and not disabled
	var prs := button_pressed and not disabled
	var bg: Color = a.bg
	if hov:
		bg = a.bg_hover
	if prs:
		bg = a.bg_pressed
	# 按压 scale .96（以中心为锚）
	if prs:
		var inset := size * 0.02
		r = Rect2(inset, size - inset * 2.0)
	# 主体
	if bg.a > 0.0:
		draw_style_box(UIKit.flat(bg, Color.TRANSPARENT, int(rr)), r)
	# 主 CTA 顶高光 1px（材质感，非厚度边）
	if _kind() == "pad" and not disabled:
		var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.18), int(rr), 1)
		hi.border_width_left = 0
		hi.border_width_right = 0
		hi.border_width_bottom = 0
		draw_style_box(hi, r.grow(-1.0))
	# 呼吸发光（默认关；仅 pad + pulse + 未减弱动效；幅度 0.85~1.0）
	if pulse and pad and not disabled and not reduce_motion:
		var ga := 0.20 * (0.85 + 0.15 * sin(_t * 3.0))
		draw_style_box(UIKit.flat(Color(UIKit.COL_HER, ga), Color.TRANSPARENT, int(rr) + 4),
				Rect2(Vector2.ZERO, size).grow(4.0))
	# 焦点环：3px focus_ring 外扩（键盘可达的核心）
	if has_focus() and not disabled:
		var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, int(rr) + 3, 3)
		draw_style_box(ring, Rect2(Vector2.ZERO, size).grow(3.0))
