extends Control
## 骰子桌 v2 手机竖屏实机渲染截图（非 headless，opengl3 真窗口）：喂假快照 → 逐态落图 → 退出。
## 跑法：godot --path godot-mobile --rendering-driver opengl3 --resolution 720x1280 res://_shot_dice_mobile.tscn
## 产物：tools/output/dice_v2/骰子桌_手机_实机_*.png

const Dice := preload("res://scripts/dice.gd")
const OUT := "./tools/output/dice_v2"


func _snap(phase: String, extra: Dictionary = {}) -> Dictionary:
	var s := {
		"game_type": "dice", "phase": phase, "round_no": 6, "bet": 50,
		"rope": -1, "mult": 1, "balance": 1240, "session_id": 1,
		"bet_min": 10, "bet_max": 500,
		"red": {"mine": 4, "hers": 3},
		"mine": {"dice": [5, 3, 6, 2, 1], "atk": [0], "def": [2], "art": [],
			"nudges_left": 2, "placed": false},
		"hers": {"atk": null, "def": null, "art": null, "dice": null,
			"nudges_left": 3, "nudged": false},
		"last_result": null, "cand": null, "outcome": null, "fallback_used": false,
	}
	for k in extra:
		s[k] = extra[k]
	return s


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	DirAccess.make_dir_recursive_absolute(OUT)
	call_deferred("_run")


func _shot(name: String) -> void:
	await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	var path := "%s/%s.png" % [OUT, name]
	img.save_png(path)
	print("SHOT ", path, " ", img.get_width(), "x", img.get_height())


func _shot_to(path: String) -> void:
	await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(path)
	print("SHOT ", path)


func _run() -> void:
	get_window().size = Vector2i(720, 1280)
	var dc: Control = Dice.new()
	add_child(dc)
	await get_tree().process_frame
	await get_tree().process_frame

	dc._on_state(_snap("placing"))
	await get_tree().create_timer(0.45).timeout
	await _shot("骰子桌_手机_实机_掷骰中")
	await get_tree().create_timer(1.9).timeout
	await _shot("骰子桌_手机_实机_布阵")
	dc.nudge_popup.open(1, Vector2(330, 690))
	await get_tree().create_timer(0.3).timeout
	await _shot_to("./temp/nudge_popup.png")

	var s3 := _snap("reveal", {
		"hers": {"atk": [1, 0], "def": [], "art": [3], "dice": [2, 5, 1, 4, 3],
			"nudges_left": 3, "nudged": false},
		"last_result": {"my_atk": 5, "her_atk": 7, "my_def": 6, "her_def": 0,
			"my_art": 0, "her_art": 4, "push_to_her": 2, "push_to_me": 0, "net": 2,
			"cells": 2, "rope_before": -1, "rope_after": 3, "mult": 1, "round": 6,
			"my_dice": [5, 3, 6, 2, 1], "her_dice": [2, 5, 1, 4, 3],
			"my_slots": {"atk": [0], "def": [2], "art": []},
			"her_slots": {"atk": [1, 0], "def": [], "art": [3]},
			"my_nudged": true, "her_nudged": false},
		"rope": 3,
	})
	dc._on_state(s3)
	await get_tree().create_timer(0.6).timeout
	await _shot("骰子桌_手机_实机_翻开")

	var s4 := s3.duplicate(true)
	s4["phase"] = "settled"
	s4["outcome"] = "win"
	s4["rope"] = 10
	s4["balance"] = 1300
	dc._on_state(s4)
	await get_tree().create_timer(1.2).timeout
	await _shot("骰子桌_手机_实机_结算")

	get_tree().quit(0)
