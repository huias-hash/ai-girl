extends Control
## 真窗口（非 headless，gl_compatibility）720×1280 钓鱼三态帧捕获。
## 用法：godot --path godot-mobile res://_shot_fs.tscn -- --phase=entry|mid|settle [--ruler=1] [--safe=1]
## 产物：tools/output/mobile_ui/fishing_<entry|mid|settle|ruler|safezone>.png（OpenGL3 真窗口）。

const Fish := preload("res://scripts/fishing.gd")

var fish: Control


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	call_deferred("_run")


func _run() -> void:
	var phase := "entry"
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--phase="):
			phase = a.trim_prefix("--phase=")
	var win := get_window()
	win.size = Vector2(720, 1280)
	fish = Fish.new()
	add_child(fish)
	await get_tree().process_frame
	await get_tree().process_frame

	fish._on_state(_snap(phase))
	for i in 8:
		await get_tree().process_frame
	await RenderingServer.frame_post_draw

	var ruler := false
	var safe := false
	for a in OS.get_cmdline_user_args():
		if a == "--ruler=1":
			ruler = true
		if a == "--safe=1":
			safe = true
	if ruler:
		add_child(RulerLayer.new())
		await RenderingServer.frame_post_draw
	if safe:
		add_child(SafeLayer.new())
		await RenderingServer.frame_post_draw

	var img := get_viewport().get_texture().get_image()
	var out := "./tools/output/mobile_ui/fishing_%s.png" % phase
	if ruler:
		out = "./tools/output/mobile_ui/fishing_ruler.png"
	elif safe:
		out = "./tools/output/mobile_ui/fishing_safezone.png"
	var err := img.save_png(out)
	print("SHOT phase=", phase, " saved=", out, " err=", err, " size=", img.get_size())
	get_tree().quit(0 if err == OK else 1)


class RulerLayer:
	extends Control
	func _draw() -> void:
		for y in range(0, 1281, 100):
			draw_line(Vector2(0, y), Vector2(720, y), Color(1, 1, 1, 0.25), 1.0)
			draw_string(ThemeDB.fallback_font, Vector2(8, y + 12), str(y),
				HORIZONTAL_ALIGNMENT_LEFT, -1, 12, Color(1, 1, 1, 0.85))
		for x in range(0, 721, 100):
			draw_line(Vector2(x, 0), Vector2(x, 1280), Color(1, 1, 1, 0.12), 1.0)


class SafeLayer:
	extends Control
	func _draw() -> void:
		var c := Color(1, 0.2, 0.2, 0.8)
		draw_line(Vector2(16, 0), Vector2(16, 1280), c, 2.0)
		draw_line(Vector2(704, 0), Vector2(704, 1280), c, 2.0)
		draw_line(Vector2(0, 48), Vector2(720, 48), c, 2.0)
		draw_line(Vector2(0, 1232), Vector2(720, 1232), c, 2.0)
		draw_string(ThemeDB.fallback_font, Vector2(20, 28), "安全区 16..704 / 48..1232",
			HORIZONTAL_ALIGNMENT_LEFT, -1, 12, Color(1, 0.4, 0.4, 0.9))


func _snap(phase: String) -> Dictionary:
	var phase_key: String = {"entry": "betting", "mid": "reeling", "settle": "settled"}.get(phase, phase)
	var s := {
		"game_type": "fishing", "phase": phase_key, "session_id": 1, "active": true,
		"balance": 1240, "bet": 0, "bet_min": 10, "bet_max": 500, "her_total": 0,
		"round_no": 1, "history": [], "her_zone": "", "zone": "", "my_total": 0,
		"wish": {"name": "锦鲤"},
	}
	if phase == "mid":
		s["zone"] = "b"
	if phase == "settle":
		s["bet"] = 100
		s["my_total"] = 320
		s["result"] = "win"
	return s
