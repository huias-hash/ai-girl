class_name FishingSoloDex
extends Control
## 图鉴页（v1 §5）：三分类页签（现生/灭绝/幻想）+ 打捞物 + 稀有度筛选 + 解锁计数 + 详情。
##
## 档3 占位：详情右侧是 3D 转台（SubViewport + 自转），有 GLB 用 GLB、无则椭球剪影。
## 数据全部来自快照 dex.entries（权威在后端）；本节点只做筛选/展示，不自行推导解锁状态。
## 稀有度色只用于格子边框与徽章，文字本体一律 COL_TEXT（v1 §3.3）。
## 批 3（2026-12-17）：① 打开/换页签/换筛选后默认选中第一个已解锁项（详情区不留空）；
##   ② 5 列 × 4 行占满后改「按稀有度分节」（节头 13px 小字 + 5 列子网格，按 RARITY_ORDER）；
##   ③ 未解锁格的剪影按物种区分（FishingSoloThumb 用真模型渲剪影，缺模型的才用通用剪影）；
##   ④ 页头加「玩法」按钮（顶栏 10 → 8 控件，玩法入口挪到这里 → rules_pressed 信号）。

signal closed
signal share_pressed(species_id: String)
signal rules_pressed

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const World := preload("res://scripts/fishing_solo/solo_world3d.gd")
const Thumb := preload("res://scripts/fishing_solo/solo_thumb.gd")

const TABS := [["living", "现生种"], ["extinct", "灭绝种"], ["fantasy", "幻想种"], ["item", "打捞物"]]

var _dim: ColorRect
var _panel: Panel
var _title_lbl: Label
var _tab_row: HBoxContainer
var _filter_row: HBoxContainer
var _grid_box: VBoxContainer
var _grid: GridContainer
var _detail: VBoxContainer
var _turntable: Node3D
var _turntable_cam: Camera3D    # 转台机位（按鱼的包围盒算距离，批 3 尾巴·构图；供冒烟断言取景留白）
var _entries := {}
var _items_seen := {}
var _cat := "living"
var _rarity := "all"
var _selected := ""
var _visible_ids: Array[String] = []
var _first_unlocked := ""


func build(parent: Control, rects: Dictionary) -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	parent.add_child(self)

	_dim = ColorRect.new()
	_dim.color = Color(0, 0, 0, 0.35)
	_dim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(_dim)
	# 三种关闭方式之二：点遮罩空白（规范 §3.1-3）
	_dim.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and (ev as InputEventMouseButton).pressed:
			closed.emit())

	_panel = Panel.new()
	_panel.add_theme_stylebox_override("panel", UIKit.panel_sb(false, 16))
	UIKit.place(_panel, rects, "dex_overlay")
	add_child(_panel)

	var margin := MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for k in ["margin_left", "margin_right", "margin_top", "margin_bottom"]:
		margin.add_theme_constant_override(k, 20)
	_panel.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 10)
	margin.add_child(box)

	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	box.add_child(head)
	_title_lbl = UIKit.label("图鉴", 18, UIKit.COL_TEXT, true)
	head.add_child(_title_lbl)
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	# 批 3（1.10）：顶栏 10 → 8 控件，玩法入口挪到图鉴页头
	var b_rules := LuxButton.new("ghost_dark", "玩法", "", "flag", Vector2(0, 28), 13)
	b_rules.pressed.connect(func() -> void:
		Sfx.play("ui_click")
		rules_pressed.emit())
	head.add_child(b_rules)
	var b_close := LuxButton.new("ghost_dark", "关闭", "", "x", Vector2(0, 28), 13)
	b_close.pressed.connect(func() -> void: closed.emit())
	head.add_child(b_close)

	_tab_row = HBoxContainer.new()
	_tab_row.add_theme_constant_override("separation", 8)
	box.add_child(_tab_row)
	_filter_row = HBoxContainer.new()
	_filter_row.add_theme_constant_override("separation", 6)
	box.add_child(_filter_row)

	var body := HBoxContainer.new()
	body.add_theme_constant_override("separation", 14)
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(body)

	var scroll := ScrollContainer.new()
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	body.add_child(scroll)
	# 批 3（1.9）：格子区从「单个 5 列 GridContainer」改成 VBox —— 每个稀有度一节（节头 + 5 列子网格），
	# 子网格仍是 148×100 格子 × 5 列（772 ≤ 780）；_grid 指向最后建的那个子网格（兼容旧调试引用）。
	_grid_box = VBoxContainer.new()
	_grid_box.add_theme_constant_override("separation", 4)
	scroll.add_child(_grid_box)

	_detail = VBoxContainer.new()
	_detail.custom_minimum_size = Vector2(360, 0)
	_detail.add_theme_constant_override("separation", 6)
	body.add_child(_detail)


func open(snap: Dictionary) -> void:
	var dex: Dictionary = snap.get("dex", {})
	_entries = dex.get("entries", {})
	_items_seen = {}
	var inv: Dictionary = snap.get("inventory", {})
	for it in inv.get("items", []):
		_items_seen[str(it.get("id", ""))] = int(it.get("count", 0))
	_title_lbl.text = "图鉴 %d / %d" % [int(dex.get("unlocked", 0)), int(dex.get("total", 39))]
	visible = true
	_rebuild_tabs()
	_rebuild_filters()
	_rebuild_grid()
	_ensure_selection()          # 批 3（1.9）：打开即有默认选中（第一个已解锁项）
	_rebuild_detail()


func close() -> void:
	visible = false


func _rebuild_tabs() -> void:
	for c in _tab_row.get_children():
		c.queue_free()
	for t in TABS:
		var id := str(t[0])
		var n := _cat_count(id)
		var btn := LuxButton.new("blue", "%s %d" % [str(t[1]), n],
				"已选" if id == _cat else "", "", Vector2(150, 44), 14)
		btn.pressed.connect(_on_tab.bind(id))
		_tab_row.add_child(btn)


func _cat_count(cat: String) -> int:
	if cat == "item":
		return _items_seen.size()
	var n := 0
	for sp in Data.species_by_cat(cat):
		if _entries.has(str(sp["id"])):
			n += 1
	return n


func _rebuild_filters() -> void:
	for c in _filter_row.get_children():
		c.queue_free()
	_filter_row.add_child(UIKit.label("稀有度", 13, Data.COL_SUB))
	var opts: Array = [["all", "全部"]]
	for r in Data.RARITY_ORDER:
		opts.append([r, Data.rarity_zh(r)])
	for o in opts:
		var id := str(o[0])
		var btn := LuxButton.new("blue", str(o[1]), "已选" if id == _rarity else "",
				"", Vector2(74, 30), 12)
		btn.pressed.connect(_on_filter.bind(id))
		_filter_row.add_child(btn)


func _on_tab(cat: String) -> void:
	_cat = cat
	_selected = ""
	_rebuild_tabs()
	_rebuild_grid()
	_ensure_selection()
	_rebuild_detail()


func _on_filter(r: String) -> void:
	_rarity = r
	var prev := _selected
	_rebuild_filters()
	_rebuild_grid()
	_ensure_selection()
	if _selected != prev:
		_rebuild_detail()


## 批 3（1.9）：默认选中 —— 当前页签/筛选下若没有有效选中，就选第一个已解锁项（没有就第一个，或留空）。
func _ensure_selection() -> void:
	if _selected != "" and _visible_ids.has(_selected):
		return
	if _first_unlocked != "":
		_selected = _first_unlocked
	elif not _visible_ids.is_empty():
		_selected = _visible_ids[0]
	else:
		_selected = ""


func _new_grid() -> GridContainer:
	var g := GridContainer.new()
	g.columns = 5                     # P1-2 带缩略图的格子：148×100，5 列占 772 ≤ 格区 780
	g.add_theme_constant_override("h_separation", 8)
	g.add_theme_constant_override("v_separation", 8)
	return g


func _add_tile(grid: GridContainer, id: String, unlocked: bool, text: String, sub: String,
		border: Color, is_fish: bool) -> void:
	_visible_ids.append(id)
	if unlocked and _first_unlocked == "":
		_first_unlocked = id
	grid.add_child(_tile(id, text, sub, border, unlocked, is_fish))


## 批 3（1.9）：格子区按稀有度分节（RARITY_ORDER），每节 = 节头「稀有 · N 种」+ 5 列子网格；
## 打捞物页仍单网格（物品没有稀有度）。筛选到单一稀有度时不画节头（省一行）。
func _rebuild_grid() -> void:
	for c in _grid_box.get_children():
		_grid_box.remove_child(c)
		c.queue_free()
	_visible_ids.clear()
	_first_unlocked = ""
	_grid = null
	if _cat == "item":
		var g := _new_grid()
		_grid = g
		_grid_box.add_child(g)
		for it in Data.ITEMS:
			var iid := str(it["id"])
			var seen := _items_seen.has(iid)
			_add_tile(g, iid, seen, str(it["name"]) if seen else "？？？",
					Data.ITEM_CAT_ZH.get(str(it["cat"]), ""), Color(UIKit.COL_BORDER_STRONG), false)
		return
	var pool: Array = Data.species_by_cat(_cat)
	for r in Data.RARITY_ORDER:
		var group: Array = []
		for sp in pool:
			if str(sp["rarity"]) == r:
				group.append(sp)
		if group.is_empty():
			continue
		if _rarity != "all" and r != _rarity:
			continue
		if _rarity == "all":
			var head := UIKit.label("%s · %d 种" % [Data.rarity_zh(r), group.size()], 13, Data.COL_SUB, true)
			head.custom_minimum_size = Vector2(0, 20)
			_grid_box.add_child(head)
		var g2 := _new_grid()
		_grid = g2
		_grid_box.add_child(g2)
		for sp in group:
			var id := str(sp["id"])
			var unlocked := _entries.has(id)
			_add_tile(g2, id, unlocked, str(sp["name"]) if unlocked else "？？？",
					Data.rarity_zh(r), Data.rarity_color(r), true)


## 缩略图异步回调（FishingSoloThumb 队列）：绑成实例方法，宿主被 free 后 is_valid()=false 不调用
## target 不标类型：格子已被 free 时 Godot 传入的是 freed 对象，标 TextureRect 会在传参校验处直接 SCRIPT ERROR
func _set_thumb_tex(tex: Texture2D, target: Variant) -> void:
	if is_instance_valid(target) and target is TextureRect:
		(target as TextureRect).texture = tex


## 图鉴格子（P1-2）：上半是缩略图（已解锁=3D 鱼渲染缩略图，未解锁/打捞物=剪影），下半鱼名 + 稀有度。
## 格子 Button 自身 text 留空（文案在子 Label 里）；找格子用 meta "dex_tile"/"dex_id"/"unlocked"。
func _tile(id: String, text: String, sub: String, border: Color, unlocked: bool, is_fish: bool) -> Button:
	var b := Button.new()
	b.custom_minimum_size = Vector2(148, 100)
	b.focus_mode = Control.FOCUS_ALL
	b.clip_contents = true
	b.add_theme_stylebox_override("normal", UIKit.flat(UIKit.COL_PANEL, border, 10, 2))
	b.add_theme_stylebox_override("hover", UIKit.flat(UIKit.COL_SURFACE_HOVER, border, 10, 2))
	b.add_theme_stylebox_override("pressed", UIKit.flat(UIKit.COL_FILL_3, border, 10, 2))
	b.add_theme_stylebox_override("focus", UIKit.flat(UIKit.COL_SURFACE_HOVER, border, 10, 2))
	b.set_meta("dex_tile", true)
	b.set_meta("dex_id", id)
	b.set_meta("unlocked", unlocked)
	b.pressed.connect(_on_pick.bind(id))

	var thumb := TextureRect.new()
	thumb.name = "Thumb"
	thumb.position = Vector2(10, 6)
	thumb.size = Vector2(128, 56)
	thumb.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	thumb.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	thumb.mouse_filter = Control.MOUSE_FILTER_IGNORE
	thumb.texture = Thumb.silhouette()
	thumb.modulate = Color(1, 1, 1, 1.0 if (unlocked and is_fish) else 0.85)
	b.add_child(thumb)
	b.set_meta("thumb", thumb)
	if unlocked and is_fish:
		# 回调绑成「dex 上的方法」，宿主/格子先被 free 时 Callable.is_valid() 变 false（匿名 lambda 捕获已释放节点会报
		# 「Lambda capture was freed」ERROR —— 批 3 回归 anim 冒烟实测）
		if Thumb.cached(id) != null:
			thumb.texture = Thumb.cached(id)
		else:
			Thumb.request(self, id, _set_thumb_tex.bind(thumb))
	elif is_fish:
		# 批 3（1.9）：未解锁鱼种 = 该物种真模型渲出来的剪影（FishingSoloThumb），还没渲好先挂通用剪影并排队
		var st: Texture2D = Thumb.silhouette_for(id)
		thumb.texture = st
		if st == Thumb.silhouette():
			Thumb.request_sil(self, id, _set_thumb_tex.bind(thumb))

	var nm := UIKit.label(text, 13, UIKit.COL_TEXT if unlocked else Data.COL_SUB, true)
	nm.position = Vector2(0, 62)
	nm.size = Vector2(148, 18)
	nm.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	nm.mouse_filter = Control.MOUSE_FILTER_IGNORE
	b.add_child(nm)
	var rl := UIKit.label(sub, 11, Data.COL_SUB)
	rl.position = Vector2(0, 80)
	rl.size = Vector2(148, 16)
	rl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	rl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	b.add_child(rl)
	return b


func _on_pick(id: String) -> void:
	_selected = id
	_rebuild_detail()


func _rebuild_detail() -> void:
	for c in _detail.get_children():
		c.queue_free()
	if _selected == "":
		_detail.add_child(UIKit.label("点左侧格子看详情", 14, Data.COL_SUB))
		return
	if _cat == "item":
		var it: Dictionary = Data.item(_selected)
		_detail.add_child(UIKit.label(str(it.get("name", "")), 20, UIKit.COL_TEXT, true))
		_detail.add_child(UIKit.label("打捞物 · %s" % Data.ITEM_CAT_ZH.get(str(it.get("cat", "")), ""),
				13, Data.COL_SUB))
		_detail.add_child(UIKit.label("持有 %d 件" % int(_items_seen.get(_selected, 0)), 14, UIKit.COL_TEXT))
		return
	var sp: Dictionary = Data.species(_selected)
	var e: Dictionary = _entries.get(_selected, {})
	var unlocked := not e.is_empty()
	_detail.add_child(UIKit.label(str(sp.get("name", "")) if unlocked else "？？？", 20, UIKit.COL_TEXT, true))
	_detail.add_child(UIKit.label("%s · %s · %s" % [Data.cat_zh(str(sp.get("cat", ""))),
			Data.rarity_zh(str(sp.get("rarity", ""))), Data.SIZE_ZH.get(str(sp.get("size", "M")), "")],
			13, Data.COL_SUB))
	if not unlocked:
		_detail.add_child(UIKit.label("还没钓到过。", 14, Data.COL_SUB))
		return
	var spots: Array = []
	for s in sp.get("spots", []):
		spots.append(str(Data.spot(str(s)).get("name", s)))
	_detail.add_child(UIKit.label("出没：%s" % "、".join(spots), 14, UIKit.COL_TEXT))
	var baits: Array = []
	for b in sp.get("baits", []):
		baits.append(str(Data.bait(str(b)).get("name", b)))
	_detail.add_child(UIKit.label("爱吃的饵：%s" % "、".join(baits), 14, UIKit.COL_TEXT))
	_detail.add_child(UIKit.label("重量区间：%.2f ~ %.2f kg" % [float(sp["wmin"]), float(sp["wmax"])],
			14, UIKit.COL_TEXT))
	var desc := UIKit.label(str(sp.get("desc", "")), 13, Data.COL_SUB)
	desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_detail.add_child(desc)
	_detail.add_child(UIKit.label("钓到 %d 次 · 最重 %.2f kg · 最佳 %d 星" % [
			int(e.get("count", 0)), float(e.get("max_weight", 0.0)), int(e.get("best_stars", 1))],
			13, Data.COL_SUB))
	_detail.add_child(_make_turntable(_selected))
	var b_share := LuxButton.new("blue", "分享这条", "", "", Vector2(0, 40), 14)
	b_share.pressed.connect(func() -> void: share_pressed.emit(_selected))
	_detail.add_child(b_share)


## 档3 占位：3D 转台（SubViewport 自转），模型缺失时用剪影
func _make_turntable(id: String) -> Control:
	var svc := SubViewportContainer.new()
	svc.stretch = true
	svc.custom_minimum_size = Vector2(340, 170)
	var vp := SubViewport.new()
	vp.own_world_3d = true
	vp.transparent_bg = true
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS   # 只在详情页存在期间跑；读你/换条目即 queue_free 掉
	svc.add_child(vp)
	var root := Node3D.new()
	vp.add_child(root)
	var cam := Camera3D.new()
	cam.fov = 40.0
	root.add_child(cam)
	# 机位（批 3 尾巴·构图）：不再固定 (0,0.22,1.4) —— 高鳍鱼（背鳍/月亮鱼）纵向占满 170px 会顶到下方「分享这条」按钮。
	# 俯角沿用原机位（elev = atan(0.22/1.4)），距离改到拿到包围盒后按取景比例算（见 _make_turntable 尾部）。
	cam.current = true
	_turntable_cam = cam
	# 透明底 + 环境光：只给平行光的话低模背光面全黑，图鉴里像块石头
	var env := Environment.new()
	env.background_mode = Environment.BG_CLEAR_COLOR
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.94, 0.96, 1.0)
	env.ambient_light_energy = 0.55
	var we := WorldEnvironment.new()
	we.environment = env
	root.add_child(we)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-32.0, 24.0, 0.0)
	sun.light_energy = 1.35
	root.add_child(sun)
	var fill := DirectionalLight3D.new()
	fill.rotation_degrees = Vector3(-6.0, -118.0, 0.0)
	fill.light_energy = 0.5
	fill.light_color = Color(0.84, 0.91, 1.0)
	root.add_child(fill)
	var riml := DirectionalLight3D.new()
	riml.rotation_degrees = Vector3(14.0, 166.0, 0.0)
	riml.light_energy = 0.8
	riml.light_color = Color(1.0, 0.95, 0.88)
	root.add_child(riml)
	_turntable = World.make_fish(id)
	World.dress_fish_display(_turntable)
	_turntable.rotation.y = -PI * 0.5         # 起手侧身，转台自转再补全角度
	root.add_child(_turntable)
	# 按体长铺满画面 ~70%（不同鱼体长档差好几倍，别用固定倍率）
	var a: AABB = World._mesh_aabb(_turntable)
	var length := maxf(maxf(a.size.x, a.size.z), 0.05)
	var sc := 1.45 / length
	_turntable.scale = Vector3.ONE * sc
	# 批 3 尾巴·构图：按缩放后包围盒定机位 —— 横向占视口 ≤74%、纵向占高 ≤64%（上下各留 ~18% ≈ 30px，
	# 加上 _detail 的 6px separation → 鱼鳍/背鳍离「分享这条」按钮 ≥34px，高鳍鱼不再贴脸）。
	var vis_h := a.size.y * sc
	var cy := (a.position.y + a.size.y * 0.5) * sc
	var tan_h := tan(deg_to_rad(cam.fov * 0.5))        # fov 是竖向（KEEP_HEIGHT）
	var aspect := 340.0 / 170.0                        # 视口最小尺寸；实际更宽只会让画面更松
	var d_w := (1.45 * 0.5) / (0.74 * tan_h * aspect)
	var d_h := (vis_h * 0.5) / (0.64 * tan_h)
	var dist := maxf(maxf(d_w, d_h), 1.45)
	var elev := atan2(0.22, 1.4)
	var cam_pos := Vector3(0.0, cy + sin(elev) * dist, cos(elev) * dist)
	cam.transform = Transform3D(Basis.looking_at(Vector3(0.0, cy, 0.0) - cam_pos, Vector3.UP), cam_pos)
	World.play_fish_anim(_turntable, "Swimming_Normal", 1.0, 0.4)   # 详情页也真的在游
	return svc


func _process(delta: float) -> void:
	# 转台自转（不用 Tween：详情面板会重建，Tween 绑已释放节点会报错）
	if visible and is_instance_valid(_turntable) and _turntable.is_inside_tree():
		_turntable.rotation.y += delta * 0.8
