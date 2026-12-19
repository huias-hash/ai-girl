extends Control
## 卡牌战斗手机竖屏实机渲染截图（非 headless，opengl3 真窗口，720×1280）：四态落图。
## 沿用「等比 Stage 整幅自适应」；卡战无独立视觉稿，按横屏设计表等比缩放。
## 跑法：godot --path godot-mobile --rendering-driver opengl3 --resolution 720x1280 res://_shot_cardbattle_mobile.tscn
## 产物：tools/output/cardbattle_mobile/卡战_手机_实机_*.png

const CB := preload("res://scripts/cardbattle.gd")
const OUT := "./tools/output/cardbattle_mobile"


func _side(hand: Array, hp: int, max_hp: int, energy: int, max_energy: int,
		shield: int = 0, hand_count: int = 0) -> Dictionary:
	return {
		"hp": hp, "max_hp": max_hp, "energy": energy, "max_energy": max_energy,
		"shield": shield, "double_mark": false, "desperate": false,
		"deck": 12, "discard": 0, "hand": hand, "hand_count": hand_count,
		"skills": {}, "recent": [],
	}


func _snap(phase: String, extra: Dictionary = {}) -> Dictionary:
	var hand: Array = [
		{"kind": "light", "cost": 1, "name": "轻击", "tier": 1},
		{"kind": "shield", "cost": 2, "name": "格挡", "tier": 1},
		{"kind": "heal", "cost": 2, "name": "包扎", "tier": 1},
	]
	var s := {
		"game_type": "cardbattle", "phase": phase, "active": true,
		"balance": 1240, "bet": 50, "bet_min": 10, "bet_max": 1000,
		"session_id": 1, "seq": 1,
		"you": _side(hand, 24, 30, 3, 4, 0, 3),
		"her": _side([], 27, 30, 3, 4, 0, 3),
		"fortune": {}, "aura": {}, "result": null, "result_info": null,
		"last_event": "start",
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


func _run() -> void:
	get_window().size = Vector2i(720, 1280)
	var t: Control = CB.new()
	add_child(t)
	await get_tree().process_frame
	await get_tree().process_frame

	# 1) 布阵：押注组 + 手牌三张 + 双方血条
	t._on_state(_snap("betting"))
	await get_tree().create_timer(0.5).timeout
	await _shot("卡战_手机_实机_布阵")

	# 2) 中局：我方行动中，行动组可见
	t._on_state(_snap("player_turn", {"last_event": "draw"}))
	await get_tree().create_timer(0.6).timeout
	await _shot("卡战_手机_实机_中局")

	# 3) 关键瞬间：她回合，她护盾 + 血量压低，手牌四张
	t._on_state(_snap("dealer_turn", {
		"her": _side([], 18, 30, 3, 4, 2, 4),
		"you": _side([], 24, 30, 2, 4, 0, 3),
		"last_event": "her_act",
	}))
	await get_tree().create_timer(0.6).timeout
	await _shot("卡战_手机_实机_关键瞬间")

	# 4) 结算：赢牌盖板
	t._on_state(_snap("settled", {
		"result": "win",
		"result_info": {"delta": 50, "balance": 1290},
		"last_event": "settle",
	}))
	await get_tree().create_timer(1.0).timeout
	await _shot("卡战_手机_实机_结算")

	get_tree().quit(0)
