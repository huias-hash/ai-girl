extends Control
## 真窗口（非 headless，gl_compatibility/opengl3）720×1280 三态帧捕获。
## 用法：godot --path godot-mobile res://_shot_cb.tscn -- --phase=bet|play|settled
## 产物：tools/output/mobile_ui/cardbattle_<phase>.png（OpenGL3 真窗口，非 headless）。

const CB := preload("res://scripts/cardbattle.gd")

var cb: Control


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	call_deferred("_run")


func _run() -> void:
	var phase := "play"
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--phase="):
			phase = a.trim_prefix("--phase=")
	var win := get_window()
	win.size = Vector2(720, 1280)
	cb = CB.new()
	add_child(cb)
	await get_tree().process_frame
	await get_tree().process_frame

	cb._on_state(_snap(phase))
	for i in 6:
		await get_tree().process_frame
	for n in [cb.action_bar, cb.act_group, cb.roulette_btn, cb.main_group, cb.play_btn, cb.end_btn]:
		if n != null:
			print("SHOTDBG ", n.name, " vis=", n.visible, " g=", n.global_position, " size=", n.size)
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
	var out := "./tools/output/mobile_ui/cardbattle_%s.png" % phase
	if ruler:
		out = "./tools/output/mobile_ui/cardbattle_ruler.png"
	elif safe:
		out = "./tools/output/mobile_ui/cardbattle_safezone.png"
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
	var hand := []
	var kinds := ["light", "heavy", "shield", "heal", "disrupt"]
	for i in 7:
		hand.append({"kind": kinds[i % kinds.size()], "cost": 1 + (i % 2), "name": "牌%d" % i})
	var s := {
		"game_type": "cardbattle", "phase": phase_key, "session_id": 1, "active": true,
		"balance": 1240, "bet": 100, "bet_min": 10, "bet_max": 500,
		"you": {"hp": 30, "hp_max": 30, "energy": 3, "shield": 0, "skills": {}, "hand": hand},
		"her": {"hp": 22, "hp_max": 30, "hand_count": 5}, "fortune": {}, "result": "",
	}
	if phase == "bet":
		s["bet"] = 0
		s["you"]["hand"] = []
		s["her"]["hand_count"] = 5
	if phase == "settled":
		s["you"]["hand"] = []
		s["her"]["hand_count"] = 0
		s["result"] = "win"
	return s
