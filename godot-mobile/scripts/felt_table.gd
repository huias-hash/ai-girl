class_name FeltTable
extends Control
## 暖木牌桌（批二v2换肤，final-v2 视觉稿 .table + .felt 结构）：
## 外层 10px 窄木沿（radius 20，竖木纹条带 91° 4/3/2/4px 周期 + 噪点 + 顶部受光/
## 底部落影 + 内嵌高光/木缘暗边）+ 内衬毛毡（radius 14，径向三层 --felt-inner/mid/
## outer 压暗分档 + 2px 深色毡缘 + 内阴影 vignette + 噪点 + 2px 虚线缝线跑道桌沿）。
## v2 废除 v1 宽木画框：木只作桌沿（稿 2b），毡面自带缝线跑道（稿 .felt::before）。
## 场景把本控件摆到 layout "table" 块 [20,60,1400,680]，子件坐标一律经
## UIKit.rect_in(spec, key, "table") 换算——禁止魔数。

const WOOD_PAD := 10.0     # 稿 .table padding 10（窄木沿，v2 由 14 收窄）
const ARC_TEXT := "BLACKJACK · 黑杰克赔 3 : 2 · 保险赔 2 : 1 · 庄家 17 点停牌"


class Weave extends Control:
	## 毡面 ±45° 交叉织纹（极低对比，材质颗粒；沿旧稿配方，主题无关）
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		UIKit.draw_diag_bands(self, r, 4.0, 2.0, -PI / 4.0, Color(1, 1, 1, 0.013))
		UIKit.draw_diag_bands(self, r, 4.0, 2.0, PI / 4.0, Color(0, 0, 0, 0.022))


class WoodGrain extends Control:
	## 木框竖纹（稿 repeating-linear-gradient 91deg：hi 0-4 / mid 4-7 / lo 7-9 / mid 9-13）
	## + 噪点 + 上亮下暗纵向受光（blend 近似：低 alpha 叠加）
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)
		clip_contents = true
		texture_repeat = CanvasItem.TEXTURE_REPEAT_ENABLED   # 噪点 140×140 平铺

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var x := 0.0
		while x < size.x:
			draw_rect(Rect2(x, 0, 4.0, size.y), UIKit.COL_WOOD_HI)
			draw_rect(Rect2(x + 7.0, 0, 2.0, size.y), UIKit.COL_WOOD_LO)
			x += 13.0
		# 噪点颗粒（稿 --noise，overlay blend 的低 alpha 近似）
		draw_texture_rect(UIKit.noise_tex(), r, true, Color(0.5, 0.5, 0.5, 0.10))
		# 纵向受光（稿 linear-gradient 180deg：白 .10 → 40% 归零 → 底黑 .22）
		UIKit.draw_gradient_v(self, r, [[0.0, Color(1, 1, 1, 0.10)],
				[0.40, Color(1, 1, 1, 0.0)], [1.0, Color(0, 0, 0, 0.22)]])


class Felt extends Control:
	## 毛毡本体：径向三层 + 毡缘 2px + 内阴影 vignette + 缝线 + 噪点
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)
		clip_contents = true
		texture_repeat = CanvasItem.TEXTURE_REPEAT_ENABLED   # 噪点 140×140 平铺

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var rr := 14
		# 毡缘（稿 inset 0 0 0 2px color-mix(felt-outer 60%, black)）
		draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_FELT_LO.darkened(0.4), rr, 2), r)
		# 底缘白高光（稿 0 1px 0 white .10）
		var lo := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.10), rr, 1)
		lo.border_width_left = 0
		lo.border_width_right = 0
		lo.border_width_top = 0
		draw_style_box(lo, r)
		# 顶部内阴影（稿 inset 0 2px 10px rgba(0,0,0,.30)）
		var hi := UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.30), rr, 6)
		hi.border_width_left = 0
		hi.border_width_right = 0
		hi.border_width_bottom = 0
		draw_style_box(hi, r)
		# 缝线跑道桌沿（稿 .felt::before：inset 11，radius 10，2px 虚线 --stitch）
		_dashed_rrect(Rect2(11, 11, size.x - 22, size.y - 22), 10.0,
				7.0, 5.0, UIKit.COL_STITCH, 2.0)
		# 噪点颗粒
		draw_texture_rect(UIKit.noise_tex(), r, true, Color(0.5, 0.5, 0.5, 0.07))

	## 圆角矩形虚线描边：四直边走线段，四圆角走弧段（稿缝线工艺细节）
	func _dashed_rrect(r: Rect2, radius: float, dash: float, gap: float,
			col: Color, w: float) -> void:
		var segs := [
			[r.position, r.position + Vector2(r.size.x - radius, 0)],
			[r.position + Vector2(radius, r.size.y),
				r.position + Vector2(r.size.x - radius, r.size.y)],
			[r.position, r.position + Vector2(0, r.size.y - radius)],
			[r.position + Vector2(r.size.x, radius), r.position + r.size],
		]
		for s: Array in segs:
			_dashed_line(s[0], s[1], dash, gap, col, w)
		var cs := [
			[r.position + Vector2(radius, radius), PI, PI * 1.5],
			[r.position + Vector2(r.size.x - radius, radius), PI * 1.5, TAU],
			[r.position + Vector2(radius, r.size.y - radius), PI * 0.5, PI],
			[r.position + Vector2(r.size.x - radius, r.size.y - radius), 0.0, PI * 0.5],
		]
		for c: Array in cs:
			var a: float = c[1]
			while a < float(c[2]):
				var a1 := minf(a + dash / radius, float(c[2]))
				draw_arc(c[0], radius, a, a1, 6, col, w)
				a = a1 + gap / radius

	func _dashed_line(a: Vector2, b: Vector2, dash: float, gap: float,
			col: Color, w: float) -> void:
		var dir := (b - a).normalized()
		var t := 0.0
		var total := a.distance_to(b)
		while t < total:
			var t1 := minf(t + dash, total)
			draw_line(a + dir * t, a + dir * t1, col, w)
			t = t1 + gap


class Decor extends Control:
	## 台呢弧形印字（壳规则提示，稿无对应块——功能保留、配色按毡面白字降透明）
	var arc_text := ""

	func _init(txt: String = "") -> void:
		arc_text = txt
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)

	func _draw() -> void:
		if size.x > 900.0 and arc_text != "":
			var cx := size.x * 0.5
			# 台呢印字（壳规则提示）：白 .38 在 light 浅毡上只有 ~1.6:1、读不出来，
			# 改走随主题翻转的 COL_TEXT（light 深字 / dark·dusk 浅字），.85 处实测 ≥4.5:1。
			UIKit.draw_arc_text(self, arc_text,
					Vector2(cx - 370, 134), Vector2(cx, 36), Vector2(cx + 370, 134),
					14, Color(UIKit.COL_TEXT, 0.85), 4.0)


var _decor: Decor


func _init(arc_text: String = "") -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	# 木框纹理层（裁剪圆角）
	var wood := WoodGrain.new()
	add_child(wood)
	# 毛毡层（木框内衬 14px）
	var felt := Felt.new()
	felt.set_anchors_preset(Control.PRESET_FULL_RECT)
	felt.offset_left = WOOD_PAD
	felt.offset_right = -WOOD_PAD
	felt.offset_top = WOOD_PAD
	felt.offset_bottom = -WOOD_PAD
	add_child(felt)
	# 毡面径向底（稿 radial-gradient ellipse 78% 68% at 50% 42%：
	# inner 0% → mid 52% → outer 84% → outer 混黑 100%）
	felt.add_child(UIKit.tex_rect(UIKit.radial_tex(
			[[0.0, UIKit.COL_FELT_HI], [0.52, UIKit.COL_FELT],
			[0.84, UIKit.COL_FELT_LO], [1.0, UIKit.COL_FELT_LO.darkened(0.28)]],
			Vector2(0.5, 0.42), Vector2(0.5, 1.02), 256)))
	# 内缘暗角（稿 inset 0 0 90px --felt-shade）
	var vig := UIKit.tex_rect(UIKit.radial_tex(
			[[0.0, Color(0, 0, 0, 0.0)], [0.55, Color(0, 0, 0, 0.0)],
				[1.0, UIKit.COL_FELT_SHADE]],
			Vector2(0.5, 0.45), Vector2(0.5, 1.0), 256))
	felt.add_child(vig)
	# 顶部灯光晕（壳保留：毡面顶部受光，低透明白）
	var glow := UIKit.tex_rect(UIKit.radial_tex(
			[[0.0, Color(1, 1, 1, 0.06)], [1.0, Color(1, 1, 1, 0.0)]],
			Vector2(0.5, 0.5), Vector2(1.0, 0.5), 256))
	glow.anchor_left = 0.19
	glow.anchor_right = 0.81
	glow.anchor_top = 0.0
	glow.anchor_bottom = 0.52
	felt.add_child(glow)
	# 交叉织纹
	felt.add_child(Weave.new())
	# 弧形印字（不裁剪，画在木框层级之上）
	_decor = Decor.new(arc_text)
	add_child(_decor)


func _draw() -> void:
	var r := Rect2(Vector2.ZERO, size)
	# 落影（稿 --shadow-3 近似；半径随外沿 20 + 外扩 6）
	draw_style_box(UIKit.flat(Color(0, 0, 0, 0.13), Color.TRANSPARENT, 26), r.grow(6.0))
	# 窄木沿本体（radius 20）
	draw_style_box(UIKit.flat(UIKit.COL_WOOD_MID, Color.TRANSPARENT, 20), r)
	# 内嵌顶高光 / 底木缘暗边（稿 inset 0 1px 0 white .10 / inset 0 -2px 0 --wood-edge）
	var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.10), 20, 1)
	hi.border_width_left = 0
	hi.border_width_right = 0
	hi.border_width_bottom = 0
	draw_style_box(hi, r)
	var lo := UIKit.flat(Color.TRANSPARENT, UIKit.COL_WOOD_EDGE, 20, 2)
	lo.border_width_left = 0
	lo.border_width_right = 0
	lo.border_width_top = 0
	draw_style_box(lo, r)
