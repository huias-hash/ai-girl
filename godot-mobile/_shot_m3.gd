extends Control
## 真窗口（非 headless，gl_compatibility/opengl3）720×1280 三态帧捕获。
## 用法：godot --path godot-mobile res://_shot_m3.tscn -- --phase=bet|play|settled

const M3 := preload("res://scripts/match3.gd")

var m3: Control


func _ready() -> void:
	call_deferred("_run")


func _run() -> void:
	var phase := "play"
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--phase="):
			phase = a.trim_prefix("--phase=")
	var win := get_window()
	win.size = Vector2(720, 1280)
	m3 = M3.new()
	add_child(m3)
	await get_tree().process_frame
	await get_tree().process_frame

	m3._on_state(_snap(phase))
	for i in 6:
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
		var rl := RulerLayer.new()
		add_child(rl)
		await RenderingServer.frame_post_draw
	if safe:
		var sl := SafeLayer.new()
		add_child(sl)
		await RenderingServer.frame_post_draw

	var img := get_viewport().get_texture().get_image()
	var out_name: String = {"bet": "match3_bet", "play": "match3_play", "settled": "match3_settle"}.get(phase, "match3_" + phase)
	var out := "./tools/output/mobile_ui/%s.png" % out_name
	if ruler:
		out = "./tools/output/mobile_ui/match3_ruler.png"
	elif safe:
		out = "./tools/output/mobile_ui/match3_safezone.png"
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
	var phase_key: String = {"bet": "betting", "play": "player_turn", "settled": "settled"}.get(phase, phase)
	var board := "a".repeat(64)
	var s := {
		"game_type": "match3", "phase": phase_key, "round": 1, "session_id": 1,
		"balance": 1240, "bet": 0, "bet_min": 10, "bet_max": 500, "active": true,
		"boards": {"you": board, "foe": board},
		"locked": {"you": [], "foe": []},
		"you": {"hp": 250, "hp_max": 250, "shield": 30, "shield_max": 30,
			"energy": 1, "energy_max": 6, "atk_bonus": 0, "item": "", "swaps_left": 2},
		"foe": {"hp": 460, "hp_max": 460, "shield": 0, "shield_max": 30,
			"energy": 0, "energy_max": 6, "atk_bonus": 0, "item": "", "swaps_left": 1},
		"env": [{"type": "heal", "factor": 2.0, "turns": 3}],
		"last_resolve": null, "result": null, "summary": "",
	}
	if phase == "settled":
		s["bet"] = 100
		s["result"] = "win"
		s["summary"] = "你以 HP 优势获胜"
	return s
