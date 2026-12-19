extends Control
## 骰子桌 v2 手机竖屏自测（headless，720×1280）：不连后端，直接喂假快照走 placing → reveal → settled。
## 断言：零脚本错误 + 盘面几何/手牌/槽位/翻开阶段/掷骰动画各模块接线正确；竖屏命中区 ≥48px。
## 跑法：godot --headless --path godot-mobile res://_test_dice_mobile.tscn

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
	get_window().size = Vector2i(720, 1280)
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
	# 三行槽：整行宽 ≥48px；行归属按 y 判定，三行互不串槽
	var atk_r: Rect2 = dc.board.slot_rect("atk")
	var art_r: Rect2 = dc.board.slot_rect("art")
	_check(atk_r.size.x >= 48.0 and atk_r.size.y >= 24.0, "攻槽命中区可用", str(atk_r.size))
	_check(art_r.size.x >= 48.0 and art_r.size.y >= 24.0, "术槽命中区可用", str(art_r.size))
	_check(dc.board.hit_slot(atk_r.get_center()) == "atk", "攻槽行中心归属 ATK", str(atk_r.get_center()))
	_check(dc.board.hit_slot(dc.board.slot_rect("def").get_center()) == "def", "防槽行中心归属 DEF")
	_check(dc.board.hit_slot(art_r.get_center()) == "art", "术槽行中心归属 ART", str(art_r.get_center()))
	var hd: Rect2 = dc.board.hand_die_rect(1)
	_check(hd.size.x >= 48.0 and hd.size.y >= 48.0, "手牌骰命中区 ≥48px", str(hd.size))
	_check(dc.board.hit_hand_die(hd.get_center()) == 1, "手牌命中判定与绘制同源")

	# ---- A1 前端预算守卫：行动点 = 红骰点数，每落一颗耗 1；术槽上限 1 ----
	var budget_snap := _snap("placing")
	budget_snap["red"]["mine"] = 3
	dc.snap = budget_snap
	# 已落 2 颗（atk 0 / def 1），预算 3：再落一颗刚好用完 → 允许
	dc._local_slots = {"atk": [0], "def": [1], "art": []}
	var chk_ok: Dictionary = dc._slot_capacity("atk", 3)
	_check(bool(chk_ok["ok"]), "预算刚好用完：第三颗允许落槽", str(chk_ok))
	# 已落满 3 颗，预算 3：再落一颗就超 → 拒绝并给行动点提示
	dc._local_slots = {"atk": [0], "def": [1], "art": [2]}
	var chk_over: Dictionary = dc._slot_capacity("atk", 3)
	_check(not bool(chk_over["ok"]) and str(chk_over["reason"]).contains("行动点"),
			"再落一颗就超预算：拒绝 + 行动点提示", str(chk_over))
	# 术槽已占 1 颗：第二颗拒绝（预算够也不行）
	dc._local_slots = {"atk": [0], "def": [1], "art": [3]}
	var chk_art: Dictionary = dc._slot_capacity("art", 4)
	_check(not bool(chk_art["ok"]) and str(chk_art["reason"]).contains("术槽"),
			"术槽第二颗拒绝：术槽最多 1 颗", str(chk_art))
	# 把同颗从旧槽挪到新槽：净消耗不变，仍允许
	dc._local_slots = {"atk": [0], "def": [1], "art": []}
	var chk_move: Dictionary = dc._slot_capacity("def", 0)
	_check(bool(chk_move["ok"]), "同颗挪槽：净消耗不变允许", str(chk_move))

	# ---- F1：恢复带槽位会话——快照 float 下标归一为 int，手牌计数与后端权威一致 ----
	var f_snap := _snap("placing")
	f_snap["mine"]["atk"] = [0.0]
	f_snap["mine"]["def"] = [2.0]
	f_snap["mine"]["art"] = []
	dc._on_state(f_snap)
	await get_tree().process_frame
	_check(dc._local_slots["atk"] == [0] and dc._local_slots["def"] == [2],
			"恢复快照：槽位下标归一为 int", str(dc._local_slots))
	_check(typeof(dc._local_slots["atk"][0]) == TYPE_INT, "槽位元素类型 = int")
	_check(dc.board.hand_indices() == [1, 3, 4], "手牌计数与后端权威槽位一致",
			str(dc.board.hand_indices()))
	# 恢复后再落一颗：新骰进槽、手牌即时回落、上行前本地槽位全 int
	dc._try_assign(3, "def")
	_check(dc._local_slots["def"] == [2, 3], "恢复后落槽：新骰进防槽", str(dc._local_slots))
	_check(dc.board.hand_indices() == [1, 4], "落槽成功手牌即时移除", str(dc.board.hand_indices()))
	var all_int := true
	for k in Dice.SLOT_KEYS:
		for x in dc._local_slots[k]:
			if typeof(x) != TYPE_INT:
				all_int = false
	_check(all_int, "上行 place 前本地槽位全 int")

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
	print("===== 骰子桌 v2 手机自测：%s =====" % msg)
	get_tree().quit(1 if fails > 0 else 0)
