extends Control
## 骰子桌 v2 模块化重构自测（headless）：不连后端，直接喂假快照走 placing → reveal → settled。
## 断言：零脚本错误 + 盘面几何/手牌/槽位/翻开阶段/掷骰动画各模块接线正确。
## 跑法：godot --headless --path godot-shell-src res://scripts/dice/_test_dice_v2.tscn

const Dice := preload("res://scripts/dice.gd")

var fails := 0


func _check(ok: bool, what: String, detail: String = "") -> void:
	if not ok:
		fails += 1
	var tag := "  PASS  "
	if not ok:
		tag = "  FAIL  "
	var line := tag + what
	if detail != "":
		line += "  " + detail
	print(line)


func _snap(phase: String, extra: Dictionary = {}) -> Dictionary:
	var s := {
		"game_type": "dice", "phase": phase, "round_no": 1, "bet": 50,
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
	call_deferred("_run")


func _run() -> void:
	get_window().size = Vector2i(1440, 900)
	var dc: Control = Dice.new()
	add_child(dc)
	await get_tree().process_frame
	await get_tree().process_frame

	# ---- placing：整轮新掷 ----
	dc._on_state(_snap("placing"))
	await get_tree().process_frame
	_check(dc.board.hand_indices() == [1, 3, 4], "手牌 = 未落槽的骰子",
			str(dc.board.hand_indices()))
	_check(dc.roll_fx.is_rolling(), "整轮新掷：掷骰动画播放中")
	_check(dc.board.conceal_mine, "掷骰期间盘面暂不画我的骰")
	_check(dc.board.slot_rect("atk").size.x > 100.0, "槽位几何可用",
			str(dc.board.slot_rect("atk")))
	_check(dc.board.hit_hand_die(dc.board.hand_die_rect(1).get_center()) == 1,
			"手牌命中判定与绘制同源")

	# 掷骰播完 → 淡出 → 盘面接手
	var t := 0.0
	while dc.roll_fx.is_rolling() and t < 4.0:
		await get_tree().process_frame
		t += 1.0 / 60.0
	_check(not dc.roll_fx.is_rolling(), "掷骰动画播完", "耗时 %.2fs" % t)
	await get_tree().create_timer(0.7).timeout
	_check(not dc.board.conceal_mine, "淡出后盘面接手画骰")

	# ---- 拨骰：单颗点数变化 → 单骰翻滚 ----
	var s2 := _snap("placing")
	s2["mine"]["dice"] = [5, 4, 6, 2, 1]
	dc._on_state(s2)
	await get_tree().create_timer(0.3).timeout
	_check(dc.roll_fx.is_rolling(), "拨骰后单骰翻滚动画播放")
	await get_tree().create_timer(1.2).timeout

	# ---- reveal：逐槽翻开 ----
	var s3 := _snap("reveal", {
		"hers": {"atk": [1, 0], "def": [], "art": [3], "dice": [2, 5, 1, 4, 3],
			"nudges_left": 3, "nudged": false},
		"last_result": {"my_atk": 5, "her_atk": 7, "my_def": 6, "her_def": 0,
			"my_art": 0, "her_art": 4, "push_to_her": 2, "push_to_me": 0, "net": 2,
			"cells": 2, "rope_before": -1, "rope_after": 1, "mult": 1, "round": 1,
			"my_dice": [5, 3, 6, 2, 1], "her_dice": [2, 5, 1, 4, 3],
			"my_slots": {"atk": [0], "def": [2], "art": []},
			"her_slots": {"atk": [1, 0], "def": [], "art": [3]},
			"my_nudged": true, "her_nudged": false},
		"rope": 1,
	})
	dc._on_state(s3)
	await get_tree().create_timer(0.5).timeout
	_check(dc.board.reveal_stage == 3, "翻开三槽逐槽推进", str(dc.board.reveal_stage))
	_check(dc.board.is_open(), "reveal 态判定为已翻开")

	# ---- settled：终局同样播翻开 + 落终局盖板 ----
	var s4 := s3.duplicate(true)
	s4["phase"] = "settled"
	s4["outcome"] = "win"
	s4["rope"] = 10
	s4["balance"] = 1300
	dc._on_state(s4)
	await get_tree().create_timer(1.0).timeout
	_check(dc.modals.settle_plate.visible, "终局盖板落出")
	_check(dc.board.reveal_stage == 3, "终局也播了翻开演出")

	var msg := "全部通过"
	if fails > 0:
		msg = "%d 项失败" % fails
	print("===== 骰子桌 v2 自测：%s =====" % msg)
	get_tree().quit(1 if fails > 0 else 0)
