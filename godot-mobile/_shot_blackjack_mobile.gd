extends Control
## 21点 v2 手机竖屏实机渲染截图（非 headless，opengl3 真窗口，720×1280）：四态落图。
## 跑法：godot --path godot-mobile --rendering-driver opengl3 --resolution 720x1280 res://_shot_blackjack_mobile.tscn
## 产物：tools/output/blackjack_mobile/21点_手机_实机_*.png

const BJ := preload("res://scripts/blackjack.gd")
const OUT := "./tools/output/blackjack_mobile"


func _snap(phase: String, extra: Dictionary = {}) -> Dictionary:
	var s := {
		"game_type": "blackjack", "phase": phase, "active": true,
		"bet": 50, "balance": 1240, "bet_min": 10, "bet_max": 1000,
		"player_hand": [{"rank": "10", "suit": "♠"}, {"rank": "7", "suit": "♥"}],
		"dealer_hand": [{"rank": "9", "suit": "♣"}, {"hidden": true}],
		"dealer_visible_total": 9, "player_total": 17, "player_soft": false,
		"can_double": false, "result": null, "result_info": null,
		"last_event": "deal", "session_id": 1,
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
	var t: Control = BJ.new()
	add_child(t)
	await get_tree().process_frame
	await get_tree().process_frame

	# 1) 下注：空手牌，押注组 + 筹码架
	t._on_state(_snap("betting", {
		"player_hand": [], "dealer_hand": [], "dealer_visible_total": null,
		"bet": 0, "last_event": "start",
	}))
	await get_tree().create_timer(0.45).timeout
	await _shot("21点_手机_实机_下注")

	# 2) 牌局中：两明一暗，玩家 17，行动组可见
	t._on_state(_snap("player_turn", {"can_double": true}))
	await get_tree().create_timer(1.6).timeout
	await _shot("21点_手机_实机_牌局中")

	# 3) 翻开：庄家暗牌翻面转正，明牌 17
	t._on_state(_snap("dealer_turn", {
		"dealer_hand": [{"rank": "9", "suit": "♣"}, {"rank": "8", "suit": "♦"}],
		"dealer_visible_total": 17, "last_event": "stand",
	}))
	await get_tree().create_timer(0.8).timeout
	await _shot("21点_手机_实机_翻开")

	# 4) 结算：赢牌盖板（等落定演出 + 盖板弹入）
	t._on_state(_snap("settled", {
		"result": "win",
		"result_info": {"payout": 100, "delta": 50, "balance": 1290},
		"last_event": "settle",
	}))
	var waited := 0.0
	while not t.banner.visible and waited < 2.0:
		await get_tree().create_timer(0.1).timeout
		waited += 0.1
	print("SETTLE banner vis=%s size=%s wait=%.1f" % [
		t.banner.visible, str(t.banner.size), waited])
	await get_tree().create_timer(0.4).timeout
	await _shot("21点_手机_实机_结算")

	get_tree().quit(0)
