class_name FishingSoloTrackView
extends Control
## 追带竖柱 UI（2D overlay，画面右侧；裁决 6 竖柱 / v2 §2）。
##
## 只读 track.view() 自绘，不持业务状态（判定全在 FishingSoloTrack）。
## 可读性（v1 §3）：正文 ≥14px、辅助 ≥12px；不靠颜色单独表意——脱带同时有文字 + 计时环；
## 提示文字落宿主 HUD 条，不落水面。几何全部来自 FishingSoloLayout（零魔数）。

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const Track := preload("res://scripts/fishing_solo/solo_track.gd")

## 批 3（1.7，用户裁决）：追带面板改「深色半透明底 + 亮字」。
## 取值说明：交底原文写「用现有 UIKit.COL_BG_SUNKEN 系深色 + COL_TEXT 亮字」，但 light 主题里
## COL_BG_SUNKEN=#ececee（浅）、COL_TEXT=#1d1d1f（深）—— 实际值是反的。这里不新造颜色、不改主题，
## 改用现有深色系令牌 COL_BOARD_BG(#1c1c1e) / COL_BOARD_DEEP(#161618) 作底，亮字用 COL_NIGHT(#f5f5f7)，
## 深底上的亮强调色用装饰档 COL_WIN_FILL / COL_DANGER_FILL / COL_FX_GOLD（COL_WIN / COL_TEXT_3 在深底
## 对比不足，不用）。稀有度色只描边（面板边框），不进文字。
## 对比度：COL_NIGHT 对 COL_BOARD_BG 0.86 叠在白底上的最坏合成色(#3c3c3e) ≈ 10.6:1（≥4.5:1）。
const PANEL_BG_ALPHA := 0.86

var _track: Track = null
var _panel: Panel
var _col: Column
var _box: VBoxContainer
var _title_lbl: Label
var _beh_lbl: Label
var _state_lbl: Label
var _prog_lbl: Label
var _prog_hint_lbl: Label
var _prog_bar: ProgressBar
var _tension_lbl: Label
var _tension_bar: ProgressBar
var _time_lbl: Label
var _chest_lbl: Label
var _view := {}
var _title_base := "追带"


func _panel_style(rarity_col := Color.TRANSPARENT) -> StyleBoxFlat:
	var edge := Color(UIKit.COL_NIGHT, 0.16) if rarity_col.a <= 0.0 else rarity_col
	return UIKit.flat(Color(UIKit.COL_BOARD_BG, PANEL_BG_ALPHA), edge, 14, 2 if rarity_col.a > 0.0 else 1)


## 竖柱自绘件（只画，不含文字；文字全在右侧 readout，保证对比度可控）
class Column extends Control:
	var view := {}

	func _y(v: float) -> float:
		return clampf(1.0 - v, 0.0, 1.0) * size.y

	func _draw() -> void:
		var full := Rect2(Vector2.ZERO, size)
		# 批 3（1.7）：深色半透明底（COL_BOARD_DEEP 0.90）+ 亮描边（COL_NIGHT 0.20）
		draw_style_box(UIKit.flat(Color(UIKit.COL_BOARD_DEEP, 0.90), Color(UIKit.COL_NIGHT, 0.20), 10, 1), full)
		if view.is_empty():
			return
		var inset := 8.0
		var w := float(view.get("band_w", 0.3))
		var c := float(view.get("band_c", 0.5))
		var h := float(view.get("h", 0.5))
		var in_band := bool(view.get("in_band", true))
		# —— 绿带（带内高亮 / 脱带降透明，另有文字与计时环，不靠颜色单独表意）——
		var band := Rect2(Vector2(inset, _y(c + w * 0.5)),
				Vector2(size.x - inset * 2.0, maxf(4.0, _y(c - w * 0.5) - _y(c + w * 0.5))))
		var fill := Color(UIKit.COL_WIN_FILL, 0.34 if in_band else 0.16)
		draw_style_box(UIKit.flat(fill, Color(UIKit.COL_WIN_FILL, 0.95 if in_band else 0.45), 8, 2), band)
		# —— 预告：目标虚影 + 方向箭头（v2 §2.2 给反应时间）——
		if str(view.get("band_state", "")) == "telegraph":
			var tg := float(view.get("band_target", c))
			var ghost := Rect2(Vector2(inset, _y(tg + w * 0.5)),
					Vector2(size.x - inset * 2.0, maxf(4.0, _y(tg - w * 0.5) - _y(tg + w * 0.5))))
			draw_style_box(UIKit.flat(Color(UIKit.COL_WIN_FILL, 0.10), Color(UIKit.COL_WIN_FILL, 0.55), 8, 1), ghost)
			var from := Vector2(size.x * 0.5, _y(c))
			var to := Vector2(size.x * 0.5, _y(tg))
			if absf(to.y - from.y) > 6.0:
				draw_dashed_line(from, to, UIKit.COL_WIN_FILL, 2.0, 6.0)
				var d := (to - from).normalized()
				var n := Vector2(-d.y, d.x)
				draw_colored_polygon(PackedVector2Array([
					to, to - d * 10.0 + n * 6.0, to - d * 10.0 - n * 6.0]), UIKit.COL_WIN_FILL)
		# —— 鱼发力（节奏调优）：绿带正在快速下移，右侧亮橙边条；文案走 readout 的
		#    _state_lbl（竖柱太窄，画在柱子里会被面板裁掉，实测 48_track_fill 就割了半句）——
		if bool(view.get("surge", false)):
			var sbox := Rect2(Vector2(size.x - 6.0, band.position.y),
					Vector2(6.0, band.size.y))
			draw_style_box(UIKit.flat(Color(UIKit.COL_FX_GOLD, 0.85), UIKit.COL_FX_GOLD, 3, 0), sbox)
		# —— 宝箱副目标（带外固定偏移，要够它得短暂离开绿带）——
		if bool(view.get("chest", false)):
			var cp := float(view.get("chest_pos", 0.5))
			var half := float(view.get("chest_need", 1.2))
			var ch := maxf(14.0, size.y * 0.10)
			var cr := Rect2(Vector2(size.x - inset - 26.0, _y(cp) - ch * 0.5), Vector2(26.0, ch))
			var got := clampf(float(view.get("chest_progress", 0.0)) / maxf(half, 0.01), 0.0, 1.0)
			draw_style_box(UIKit.flat(Color(UIKit.COL_FX_GOLD, 0.22 + 0.5 * got),
					UIKit.COL_FX_GOLD, 6, 2), cr)
		# —— 钩子 ——
		var hy := _y(h)
		var hook := Rect2(Vector2(inset - 4.0, hy - 6.0), Vector2(size.x - inset * 2.0 + 8.0, 12.0))
		draw_style_box(UIKit.flat(UIKit.COL_HER_SOLID, Color.WHITE, 6, 2), hook)
		# —— 脱带计时环（连续脱带 / 容忍时长，涨满即脱钩）——
		if not in_band:
			var fill_s := maxf(float(view.get("tension_fill_s", 3.0)), 0.1)
			var k := clampf(float(view.get("out_t", 0.0)) / fill_s, 0.0, 1.0)
			var ctr := Vector2(size.x - 20.0, hy)
			draw_arc(ctr, 11.0, 0.0, TAU, 24, Color(UIKit.COL_DANGER_FILL, 0.25), 3.0, true)
			draw_arc(ctr, 11.0, -PI * 0.5, -PI * 0.5 + TAU * k, 24, UIKit.COL_DANGER_FILL, 3.0, true)


func build(parent: Control, rects: Dictionary) -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	# 自己进树并铺满舞台，面板挂在自己下面（见 catch_card 同款注释）
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	parent.add_child(self)
	_panel = Panel.new()
	_panel.add_theme_stylebox_override("panel", _panel_style())
	UIKit.place(_panel, rects, "track_panel")
	add_child(_panel)

	_col = Column.new()
	_col.mouse_filter = Control.MOUSE_FILTER_IGNORE
	UIKit.place_in(_col, rects, "track_col", "track_panel")
	_panel.add_child(_col)

	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 6)
	UIKit.place_in(box, rects, "track_readout", "track_panel")
	_box = box
	_panel.add_child(box)

	# P1-1（2026-12-16 实测）：读数栏原 150px 放不下整句 → 几何改宽到 182px（视觉稿重提），
	# 文案拆短：标题「追带 · 普通 · 中型」/ 鱼性单独一行 / 进度只报百分比 + 独立小字说明；
	# 所有 Label 允许按词换行（极端长文案也不压到右边竖柱上）。
	_title_lbl = _wrap(UIKit.label("追带", 15, UIKit.COL_NIGHT, true))
	box.add_child(_title_lbl)
	_beh_lbl = _wrap(UIKit.label("", 13, Color(UIKit.COL_NIGHT, 0.80)))
	box.add_child(_beh_lbl)
	_state_lbl = _wrap(UIKit.label("在带内", 14, UIKit.COL_WIN_FILL, true))
	box.add_child(_state_lbl)
	_prog_lbl = _wrap(UIKit.label("进度 0%", 14, UIKit.COL_NIGHT, true))
	box.add_child(_prog_lbl)
	_prog_bar = _bar(UIKit.COL_WIN_FILL)
	box.add_child(_prog_bar)
	_prog_hint_lbl = _wrap(UIKit.label("满 100% 上鱼", 12, Color(UIKit.COL_NIGHT, 0.78)))
	box.add_child(_prog_hint_lbl)
	_tension_lbl = _wrap(UIKit.label("张力 0%", 14, UIKit.COL_NIGHT))
	box.add_child(_tension_lbl)
	_tension_bar = _bar(UIKit.COL_DANGER_FILL)
	box.add_child(_tension_bar)
	_time_lbl = _wrap(UIKit.label("起鱼进度 0%", 14, Color(UIKit.COL_NIGHT, 0.78)))
	box.add_child(_time_lbl)
	_time_lbl.visible = false              # 进度制后与 _prog_lbl 重复，留节点不显示
	_chest_lbl = _wrap(UIKit.label("宝箱 0.0 / 1.2 秒", 14, UIKit.COL_FX_GOLD, true))
	_chest_lbl.visible = false
	box.add_child(_chest_lbl)
	visible = false


func _wrap(l: Label) -> Label:
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return l


func _bar(fill_col: Color) -> ProgressBar:
	var b := ProgressBar.new()
	b.show_percentage = false
	b.min_value = 0.0
	b.max_value = 1.0
	b.custom_minimum_size = Vector2(0, 8)
	b.add_theme_stylebox_override("background",
			UIKit.flat(Color(UIKit.COL_BOARD_DEEP, 0.92), Color(UIKit.COL_NIGHT, 0.22), 4, 1))
	b.add_theme_stylebox_override("fill", UIKit.flat(fill_col, Color.TRANSPARENT, 4, 0))
	b.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return b


func start(track: Track) -> void:
	_track = track
	_view = track.view()
	_col.view = _view
	var p: Dictionary = track.params
	_title_base = "%s · %s" % [Data.rarity_zh(str(p.get("rarity", ""))),
			Data.SIZE_ZH.get(str(p.get("size", "M")), "")]
	# 批 3（1.7）：稀有度色只描边（面板边框 2px），不进文字
	_panel.add_theme_stylebox_override("panel",
			_panel_style(Color(Data.rarity_color(str(p.get("rarity", "common"))), 0.85)))
	_chest_lbl.visible = false
	visible = true
	refresh()


func stop() -> void:
	_track = null
	_view = {}
	_col.view = {}
	_col.queue_redraw()
	visible = false


func refresh() -> void:
	if _track == null:
		return
	_view = _track.view()
	_col.view = _view
	_col.queue_redraw()
	var in_band := bool(_view["in_band"])
	var surge := bool(_view.get("surge", false))
	if surge:
		_state_lbl.text = "鱼发力 · 松一下"
	else:
		_state_lbl.text = "在带内" if in_band else "脱带 %.1f 秒" % float(_view["out_t"])
	# 批 3（1.7）：深底亮字 —— COL_WIN_FILL(≈5.0:1) / COL_FX_GOLD(≈6.9:1) 可作文字；
	# 脱带态文字用 COL_DANGER_SOFT 浅色警示字（COL_DANGER_FILL #ff3b30 在深底上只有 ≈3.1:1，只配做条/环的填充色）
	_state_lbl.add_theme_color_override("font_color",
			UIKit.COL_FX_GOLD if surge else (UIKit.COL_WIN_FILL if in_band else UIKit.COL_DANGER_SOFT))
	var need := maxf(float(_view["need"]), 0.01)
	_prog_lbl.text = "进度 %d%%" % int(round(float(_view["progress"]) / need * 100.0))
	_prog_bar.value = clampf(float(_view["progress"]) / need, 0.0, 1.0)
	var tension := float(_view["tension"])
	_tension_lbl.text = "张力 %d%%" % int(round(tension * 100.0))
	_tension_bar.value = tension
	_time_lbl.text = "起鱼进度 %d%%" % int(round(float(_view["progress"]) / need * 100.0))
	var beh_zh := str(Data.BEHAVIOR_ZH.get(str(_view.get("behavior", "")), ""))
	_title_lbl.text = "追带 · %s" % _title_base
	_beh_lbl.text = "鱼性：%s" % beh_zh if beh_zh != "" else ""
	_beh_lbl.visible = beh_zh != ""
	var chest := bool(_view["chest"])
	_chest_lbl.visible = chest or bool(_view["chest_done"])
	if chest:
		_chest_lbl.text = "宝箱 %.1f / %.1f 秒" % [float(_view["chest_progress"]),
				float(_view["chest_need"])]
	elif bool(_view["chest_done"]):
		_chest_lbl.text = "宝箱已到手"
