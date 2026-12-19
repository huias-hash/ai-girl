class_name FishingSoloCatchCard
extends Control
## 鱼卡 + 处置按钮组（v1 §2.6 捕获后 / v2 §3.4 处置四选一 + 分享）。
##
## 规则落点：保护种/幻想种/灭绝种不可售（只能放生或送她）；入侵种强制上报（放生禁用）；
## 送她每日上限由快照 gifts_left 门控；分享必带本卡（v1 §12）。
## 可读性：稀有度色只用于顶部色带与徽章边，文字本体一律用 COL_TEXT（v1 §3.3 对比度硬规则）。

signal dispose(how: String)      # sell | release | report | gift | keep
signal share_pressed

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const World := preload("res://scripts/fishing_solo/solo_world3d.gd")

var _panel: Panel
var _ribbon: Panel
var _preview_box: SubViewportContainer
var _pvp: SubViewport
var _pworld: Node3D
var _pivot: Node3D
var _rarity_lbl: Label
var _name_lbl: Label
var _stars_lbl: Label
var _weight_lbl: Label
var _badges: HBoxContainer
var _desc_lbl: Label
var _value_lbl: Label
var _grid: GridContainer


func build(parent: Control, rects: Dictionary) -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	# 自己进树并铺满舞台，面板挂在自己下面 —— 否则 visible=false 只隐藏空壳、面板照旧显示
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	parent.add_child(self)
	_panel = Panel.new()
	_panel.add_theme_stylebox_override("panel", UIKit.panel_sb(false, 16))
	UIKit.place(_panel, rects, "catch_card")
	add_child(_panel)

	_ribbon = Panel.new()
	_ribbon.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_panel.add_child(_ribbon)
	_ribbon.set_anchors_preset(Control.PRESET_TOP_WIDE)
	_ribbon.offset_bottom = 8

	var margin := MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	margin.add_theme_constant_override("margin_left", 22)
	margin.add_theme_constant_override("margin_right", 22)
	margin.add_theme_constant_override("margin_top", 22)
	margin.add_theme_constant_override("margin_bottom", 18)
	_panel.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 6)
	margin.add_child(box)

	# 顶部 3D 预览（P8）：不新增 RECTS 键，卡内 VBox 顺排，下方文字/按钮自然顺延
	_build_preview(box)

	_rarity_lbl = UIKit.label("", 13, Data.COL_SUB, true)
	box.add_child(_rarity_lbl)
	_name_lbl = UIKit.label("", 24, UIKit.COL_TEXT, true)
	box.add_child(_name_lbl)
	_stars_lbl = UIKit.label("", 18, UIKit.COL_GOLD, true)
	box.add_child(_stars_lbl)
	_weight_lbl = UIKit.label("", 16, UIKit.COL_TEXT)
	box.add_child(_weight_lbl)
	_badges = HBoxContainer.new()
	_badges.add_theme_constant_override("separation", 6)
	box.add_child(_badges)
	_desc_lbl = UIKit.label("", 13, Data.COL_SUB)
	_desc_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_desc_lbl.custom_minimum_size = Vector2(0, 42)
	box.add_child(_desc_lbl)
	_value_lbl = UIKit.label("", 14, UIKit.COL_TEXT)
	box.add_child(_value_lbl)
	var spacer := Control.new()
	spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(spacer)
	_grid = GridContainer.new()
	_grid.columns = 2
	_grid.add_theme_constant_override("h_separation", 8)
	_grid.add_theme_constant_override("v_separation", 8)
	box.add_child(_grid)
	visible = false


func show_catch(c: Dictionary, gifts_left: int) -> void:
	var rarity := str(c.get("rarity", "common"))
	_ribbon.add_theme_stylebox_override("panel",
			UIKit.flat(Data.rarity_color(rarity), Color.TRANSPARENT, 0, 0))
	var is_fish := str(c.get("kind", "fish")) == "fish"
	_show_preview(str(c.get("species_id", "")), is_fish)
	if is_fish:
		_rarity_lbl.text = "%s · %s · %s" % [Data.rarity_zh(rarity),
				Data.cat_zh(str(c.get("cat", "living"))),
				Data.SIZE_ZH.get(str(c.get("size", "M")), "")]
		var stars := clampi(int(c.get("stars", 1)), 1, 3)
		_stars_lbl.text = "★".repeat(stars) + "☆".repeat(3 - stars)
		_stars_lbl.visible = true
		_weight_lbl.text = "%.2f kg" % float(c.get("weight", 0.0))
		_weight_lbl.visible = true
	else:
		_rarity_lbl.text = "打捞物 · %s" % str(Data.ITEM_CAT_ZH.get(str(c.get("cat", "")), ""))
		_stars_lbl.visible = false
		_weight_lbl.visible = false
	_name_lbl.text = str(c.get("name", ""))
	_desc_lbl.text = str(c.get("desc", ""))

	for ch in _badges.get_children():
		ch.queue_free()
	if bool(c.get("is_new", false)):
		_badges.add_child(_badge("新种", UIKit.COL_WIN))
	if bool(c.get("perfect", false)):
		_badges.add_child(_badge("完美捕获", UIKit.COL_GOLD))
	if bool(c.get("protected", false)):
		_badges.add_child(_badge("保护种 · 只能放生", UIKit.COL_DANGER))
	if bool(c.get("report_only", false)):
		_badges.add_child(_badge("入侵种 · 必须上报", UIKit.COL_DANGER))
	if bool(c.get("chest", false)):
		_badges.add_child(_badge("宝箱 +%d" % int(c.get("chest_coins", 0)), UIKit.COL_GOLD))

	var btns: Array = []
	if is_fish:
		var price := int(c.get("price", 0))
		var pts := int(c.get("points", 0))
		if bool(c.get("sellable", false)):
			btns.append({"t": "出售 +%d 金币" % price, "how": "sell", "on": true})
		btns.append({"t": "放生 +%d 鱼拓" % pts, "how": "release",
				"on": not bool(c.get("report_only", false))})
		if bool(c.get("report_only", false)):
			btns.append({"t": "上报 +%d 鱼拓" % pts, "how": "report", "on": true})
		btns.append({"t": "送她（余 %d）" % gifts_left, "how": "gift", "on": gifts_left > 0})
		btns.append({"t": "收进物品栏", "how": "keep", "on": true})
	else:
		var coins := int(c.get("coins", 0))
		var pts2 := int(c.get("points", 0))
		if coins > 0:
			btns.append({"t": "卖出 +%d 金币" % coins, "how": "sell", "on": true})
		if pts2 > 0:
			btns.append({"t": "上交 +%d 鱼拓" % pts2, "how": "release", "on": true})
		btns.append({"t": "收进物品栏", "how": "keep", "on": true})
		if bool(c.get("giftable", false)):
			btns.append({"t": "送她（余 %d）" % gifts_left, "how": "gift", "on": gifts_left > 0})
	btns.append({"t": "分享", "how": "share", "on": true})

	_value_lbl.text = ""
	if is_fish and bool(c.get("sellable", false)):
		_value_lbl.text = "售价 %d 金币 · 放生 %d 鱼拓" % [int(c.get("price", 0)), int(c.get("points", 0))]
	elif is_fish:
		_value_lbl.text = "不可出售 · 放生 %d 鱼拓" % int(c.get("points", 0))

	for ch in _grid.get_children():
		ch.queue_free()
	for b in btns:
		var btn := LuxButton.new("blue", str(b["t"]), "", "", Vector2(0, 40), 14)
		btn.disabled = not bool(b["on"])
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		var how := str(b["how"])
		if how == "share":
			btn.pressed.connect(func() -> void: share_pressed.emit())
		else:
			btn.pressed.connect(_on_dispose.bind(how))
		_grid.add_child(btn)
	visible = true


func _badge(text: String, color: Color) -> PanelContainer:
	var p: Array = UIKit.pill(text, 12, UIKit.COL_TEXT, Color(color, 0.12), Color(color, 0.45))
	return p[0]


## 鱼卡 3D 预览（P8）：卡顶 158px 的 SubViewport，鱼按体长归一化后慢速自转 + 播泳姿。
## 打捞物/无模型种类自动收起预览（不占版面），不新增 RECTS 键。
func _build_preview(box: VBoxContainer) -> void:
	_preview_box = SubViewportContainer.new()
	_preview_box.custom_minimum_size = Vector2(0, 140)
	_preview_box.stretch = true
	_preview_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	box.add_child(_preview_box)
	_pvp = SubViewport.new()
	_pvp.own_world_3d = true
	_pvp.transparent_bg = true          # 透出白色卡片面，不做第二种底色
	# 性能：默认只渲染一次，展开鱼卡时才切 ALWAYS（godot-web-perf §5）
	_pvp.render_target_update_mode = SubViewport.UPDATE_ONCE
	_pvp.msaa_3d = Viewport.MSAA_2X
	_pvp.size = Vector2i(396, 140)
	_preview_box.add_child(_pvp)
	_pworld = Node3D.new()
	_pvp.add_child(_pworld)
	var env := Environment.new()
	env.background_mode = Environment.BG_CLEAR_COLOR
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.90, 0.94, 0.99)
	env.ambient_light_energy = 0.55
	var we := WorldEnvironment.new()
	we.environment = env
	_pworld.add_child(we)
	# 主光 + 冷色补光 + 背后轮廓光：低模鱼只有一个平行光会一半发黑
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-34.0, 26.0, 0.0)
	sun.light_energy = 1.35
	_pworld.add_child(sun)
	var fill := DirectionalLight3D.new()
	fill.rotation_degrees = Vector3(-8.0, -120.0, 0.0)
	fill.light_energy = 0.55
	fill.light_color = Color(0.82, 0.90, 1.0)
	_pworld.add_child(fill)
	var riml := DirectionalLight3D.new()
	riml.rotation_degrees = Vector3(12.0, 168.0, 0.0)
	riml.light_energy = 0.85
	riml.light_color = Color(1.0, 0.94, 0.86)
	_pworld.add_child(riml)
	var cam := Camera3D.new()
	cam.fov = 34.0
	_pworld.add_child(cam)
	cam.look_at_from_position(Vector3(0.0, 0.46, 1.95), Vector3(0.0, -0.02, 0.0), Vector3.UP)
	cam.current = true
	_pivot = Node3D.new()
	_pworld.add_child(_pivot)


func _show_preview(species_id: String, is_fish: bool) -> void:
	var ok := is_fish and species_id != ""
	_preview_box.visible = ok
	_pvp.render_target_update_mode = SubViewport.UPDATE_ALWAYS if ok else SubViewport.UPDATE_ONCE
	if not ok:
		return
	for c in _pivot.get_children():
		_pivot.remove_child(c)
		c.queue_free()
	var fish := World.make_fish(species_id)
	_pivot.add_child(fish)
	World.dress_fish_display(fish)
	_pivot.rotation = Vector3.ZERO
	# 按体长归一化：卡片预览框很宽很矮（396×140），鱼长要占满 60% 宽才看得清
	var a: AABB = World._mesh_aabb(_pivot)
	var length := maxf(maxf(a.size.x, a.size.z), 0.05)
	_pivot.scale = Vector3.ONE * (2.0 / length)
	_pivot.rotation.y = -PI * 0.5
	World.play_fish_anim(_pivot, "Swimming_Normal", 0.9, 0.25)


func _process(delta: float) -> void:
	if visible and _pivot != null and is_instance_valid(_pivot):
		_pivot.rotation.y += delta * 0.55


func _on_dispose(how: String) -> void:
	visible = false
	dispose.emit(how)


func hide_card() -> void:
	visible = false
	# 性能：卡关掉立刻停止 3D 渲染，别让它在后台继续跑一条完整管线
	if _pvp != null:
		_pvp.render_target_update_mode = SubViewport.UPDATE_ONCE
