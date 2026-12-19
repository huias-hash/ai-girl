extends Control
## 大厅 7 卡（4+3）真点 harness（临时验收用，不入库）。
##   godot --path godot-shell-src res://_smoke_lobby7.tscn --rendering-driver opengl3 --resolution 1440x900

const OUT_DIR := "./tools/output/fishing_solo"
var _pass := 0
var _fail := 0
var _fails: Array[String] = []
var main: Control


func _ready() -> void:
	DisplayServer.window_set_size(Vector2i(1440, 900))
	DirAccess.make_dir_recursive_absolute(OUT_DIR)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	await settle(20)
	main.call("show_lobby")
	await settle(20)
	_run()


func _run() -> void:
	var lobby: Control = null
	for c in main.get_children():
		if c.get_script() != null and str(c.get_script().resource_path).ends_with("lobby.gd"):
			lobby = c
	chk(lobby != null and lobby.visible, "大厅可见")
	var cards: Array = lobby.get("_cards")
	chk(cards.size() == 7, "大厅 7 张卡（实得 %d）" % cards.size())
	# 几何：与 layout 常量一致 + 互不重叠
	var overlap := 0
	for i in cards.size():
		for j in range(i + 1, cards.size()):
			var a: Rect2 = cards[i].get_global_rect()
			var b: Rect2 = cards[j].get_global_rect()
			if a.intersects(b):
				overlap += 1
	chk(overlap == 0, "七卡互不重叠")
	var solo_card: Button = null
	var names: Array = []
	for c in cards:
		var t := ""
		for l in c.find_children("*", "Label", true, false):
			if (l as Label).get_theme_font_size("font_size") == 17:
				t = (l as Label).text
		names.append(t)
		if t == "独自垂钓":
			solo_card = c
	print("  DIAG cards=", names)
	chk(solo_card != null, "第 7 张卡「独自垂钓」存在")
	await shot("20_lobby_7cards")
	if solo_card == null:
		_finish()
		return
	# 描述两行不溢出（卡宽 308 后核查）：描述盒高度 40、最多 2 行
	var dsl: Label = null
	for l in solo_card.find_children("*", "Label", true, false):
		if (l as Label).get_theme_font_size("font_size") == 13:
			dsl = l
	chk(dsl != null and dsl.get_line_count() <= 2, "独自垂钓描述 ≤2 行（实得 %d）" % (dsl.get_line_count() if dsl else -1))
	# 真点：点卡中心 → 进独自垂钓
	await click_at(solo_card.get_global_rect().get_center())
	await settle(24)
	var solo: Control = main.get("solo_table")
	chk(solo != null and solo.visible, "点卡进入独自垂钓（宿主可见）")
	if solo != null:
		chk(str(solo.get("_phase")) == "idle", "独自垂钓 phase=idle")
	await shot("21_lobby_to_solo")
	# 离桌回大厅
	if solo != null and solo.has_method("_leave"):
		solo.call("_leave")
		await settle(24)
		chk(lobby.visible, "独自垂钓离桌回大厅")
		await shot("22_back_to_lobby")
	_finish()


func _finish() -> void:
	print("==== lobby7 smoke: %d passed, %d failed ====" % [_pass, _fail])
	for f in _fails:
		print("  FAILED: ", f)
	get_tree().quit(1 if _fail > 0 else 0)


func settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


func _mouse(pos: Vector2, down: bool) -> void:
	var mv := InputEventMouseMotion.new()
	mv.position = pos
	mv.global_position = pos
	Input.parse_input_event(mv)
	var ev := InputEventMouseButton.new()
	ev.button_index = MOUSE_BUTTON_LEFT
	ev.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
	ev.pressed = down
	ev.position = pos
	ev.global_position = pos
	Input.parse_input_event(ev)


func click_at(pos: Vector2) -> void:
	await _mouse(pos, true)
	await settle(2)
	await _mouse(pos, false)


func chk(cond: bool, label: String) -> void:
	if cond:
		_pass += 1
		print("  PASS  ", label)
	else:
		_fail += 1
		_fails.append(label)
		print("  FAIL  ", label)


func shot(name: String) -> void:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	img.save_png("%s/%s.png" % [OUT_DIR, name])
