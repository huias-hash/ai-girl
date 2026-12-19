extends Control
## 21点桌 v2 实机渲染截图（非 headless，opengl3 真实渲染器）：喂假快照 → 四态落图 →
## 同时导出动画帧供 GIF 合成。
## 跑法：godot --path godot-shell-src --rendering-driver opengl3 res://scripts/blackjack/_shot_blackjack.tscn
## 产物：tools/output/blackjack_v2/01_下注.png 02_牌局中.png 03_翻开.png 04_结算.png；
##       动画帧落 temp/bj_frames（gen_bj_gif.py 合成 GIF）。

const BJ := preload("res://scripts/blackjack.gd")
const OUT := "./tools/output/blackjack_v2"
const FRAME_DIR := "./temp/bj_frames"

var _frame_i := 0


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
	DirAccess.make_dir_recursive_absolute(FRAME_DIR)
	call_deferred("_run")


func _shot(name: String) -> void:
	await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	var path := "%s/%s.png" % [OUT, name]
	img.save_png(path)
	print("SHOT ", path, " ", img.get_width(), "x", img.get_height())


func _dump_frame() -> void:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	var path := "%s/f%03d.png" % [FRAME_DIR, _frame_i]
	img.save_png(path)
	_frame_i += 1


func _run() -> void:
	get_window().size = Vector2i(1440, 900)
	var t: Control = BJ.new()
	t.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(t)
	await get_tree().process_frame
	await get_tree().process_frame

	# 1) 下注阶段：筹码架 + 发牌钮（未下注禁用）
	t._on_state(_snap("betting", {
		"player_hand": [], "dealer_hand": [], "dealer_visible_total": null,
		"bet": 0, "last_event": "start",
	}))
	await get_tree().create_timer(0.5).timeout
	await _shot("01_下注")

	# 2) 牌局中：开局发牌序列（逐张飞入），抓 GIF 帧
	t._on_state(_snap("player_turn"))
	for i in 34:
		await _dump_frame()
	await get_tree().create_timer(0.7).timeout
	await _shot("02_牌局中")

	# 3) 翻开瞬间：庄家暗牌压扁→换面→弹回
	t._on_state(_snap("dealer_turn", {
		"dealer_hand": [{"rank": "9", "suit": "♣"}, {"rank": "8", "suit": "♦"}],
		"dealer_visible_total": 17, "last_event": "stand",
	}))
	for i in 16:
		await _dump_frame()
	await get_tree().create_timer(0.4).timeout
	await _shot("03_翻开")

	# 4) 结算：落定演出 → 盖板横幅（等横幅落出再落图，不依赖固定等待）
	t._on_state(_snap("settled", {
		"result": "win",
		"result_info": {"payout": 0, "delta": 50, "balance": 1290},
		"last_event": "settle",
	}))
	var tw3 := 0.0
	while not t.banner.visible and tw3 < 3.0:
		await _dump_frame()
		tw3 += 1.0 / 60.0
	for i in 10:
		await _dump_frame()
	await get_tree().create_timer(0.3).timeout
	await _shot("04_结算")

	get_tree().quit(0)
