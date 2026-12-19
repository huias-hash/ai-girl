extends Control
## _verify_dice_touch.gd —— 骰子桌输入双路（触摸 / 鼠标）离线合成事件探针。
##
## 不调任何动作内部方法（不直调 _try_assign/_open_nudge_popup，也不直写摆法）：
## 构造引擎真实 InputEvent 对象，按与 `_test_m3_swap.gd` C 段同一离线注入范式，
## 喂给盘面模块 `DiceBoard._gui_input`（其转成 input_press/move/release 信号，
## 交宿主的 `DiceDrag` 拖拽状态机），事件类型/坐标/状态机与真机触摸/鼠标一致。
##
## 覆盖：
##   1. 触摸路：ScreenTouch 按下 → ScreenDrag 插值移动 → ScreenTouch 抬起，落槽；
##   2. 去重：同一次手势同时喂 Screen 事件 + 合成 Mouse 事件，断言只落一次；
##   3. 短按：同点按下/抬起，断言拨骰弹窗打开且命中正确骰下标；
##   4. 鼠标路回归：MouseButton + MouseMotion 同操作，结果与触摸路一致。
##
## 环境变量：TOUCH_PROBE_OUT = 报告/JSON 落盘目录。
## 产物：<OUT>/report_touch.json；由 tools/verify_dice_touch.py 汇总成 TOUCH_PROBE.md。

var OUT := OS.get_environment("TOUCH_PROBE_OUT")
var main: Control
var dc: Control
var checks: Array = []
var info: Dictionary = {}
var _centers: Array = []
var _SLOT_C := {}


func _ready() -> void:
	if OUT == "":
		OUT = "./tools/output/dice_smoke"
	DirAccess.make_dir_recursive_absolute(OUT)
	DisplayServer.window_set_size(Vector2i(1440, 900))  # scale=1，设计坐标 == 视口坐标
	call_deferred("_run")


func _check(ok: bool, what: String, detail: String = "") -> void:
	checks.append({"id": what, "ok": bool(ok), "detail": detail})
	print(("  PASS  " if ok else "  FAIL  ") + what +
			("  " + detail if detail != "" else ""))


func _settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


func _run() -> void:
	main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	add_child(main)
	await _settle(3)
	dc = main.dice_table
	main.show_dice()
	await _settle(3)

	_feed_snapshot()
	# 喂快照会触发整轮掷骰演出（期间盘面不画我的骰、且宿主拒绝拖拽），
	# 等骰子落位后再开始注入手势——与真机节奏一致。
	var waited := 0.0
	while (dc.board.conceal_mine or dc.roll_fx.is_rolling()) and waited < 6.0:
		await _settle(1)
		waited += 1.0 / 60.0
	await _settle(30)
	_geometry()

	# 1. 触摸路：die0→art，die1→def，die2→atk
	_reset_slots()
	await _touch_drag(0, "art")
	await _touch_drag(1, "def")
	await _touch_drag(2, "atk")
	await _settle(2)
	_evaluate_touch_path()

	# 2. 去重：die3 同时喂触摸 + 合成鼠标（模拟 emulate_mouse_from_touch 双发），
	#    断言只落槽一次，不重复赋值。
	_reset_slots()
	await _duplicate_drag(3, "atk")
	await _settle(2)
	_evaluate_dedup()

	# 3. 短按：同点按下/抬起 → 拨骰弹窗
	_reset_slots()
	await _short_press_touch(0)
	await _settle(2)
	_evaluate_short_press()

	# 4. 鼠标路回归：die0→art，结果形状应与触摸路一致
	_reset_slots()
	await _mouse_drag(0, "art")
	await _settle(2)
	_evaluate_mouse_path()

	_finish()


# ---------------------------------------------------------------------------
# 造快照 / 几何
# ---------------------------------------------------------------------------
func _feed_snapshot() -> void:
	var snap := {
		"game_type": "dice", "phase": "placing", "session_id": 1,
		"balance": 1000, "bet": 10, "bet_min": 10, "bet_max": 1000,
		"mine": {"dice": [1, 2, 3, 4, 5], "nudges_left": 3},
		"hers": {"dice": null, "atk": null, "def": null, "art": null, "nudges_left": 3},
		"red": {"mine": 5, "hers": 5}, "rope": 0, "round_no": 1, "mult": 1,
	}
	dc._on_state(snap)


func _geometry() -> void:
	# 几何一律问盘面模块（与绘制同源），不自己复算——手牌会随落槽重排，必须每次现取。
	_centers.clear()
	var dice: Array = dc._mine().get("dice", [])
	for i in dice.size():
		_centers.append(dc.board.hand_die_rect(i).get_center())
	for key in ["atk", "def", "art"]:
		_SLOT_C[key] = dc.board.slot_rect(key).get_center()
	var hc: Array = []
	for c in _centers:
		hc.append(str(c))
	info["hand_centers"] = hc
	var sc := {}
	for k in _SLOT_C:
		sc[k] = str(_SLOT_C[k])
	info["slot_centers"] = sc


## 当前这刻某颗手牌骰的中心（落槽会重排，必须现取）。
func _die_center(i: int) -> Vector2:
	return dc.board.hand_die_rect(i).get_center()


func _reset_slots() -> void:
	dc.nudge_popup.close()
	dc._local_slots = {"atk": [], "def": [], "art": []}
	dc.board.set_local_slots(dc._local_slots)
	dc.drag.reset()
	dc.board.clear_drag()


# ---------------------------------------------------------------------------
# 事件构造与投递（真实输入管线：Input.parse_input_event）
# ---------------------------------------------------------------------------
func _dispatch(e: InputEvent) -> void:
	# 与 _test_m3_swap.gd C 段同一离线注入范式：构造真实 InputEvent 对象，
	# 直接喂给盘面模块 DiceBoard._gui_input（其转成 input_press/move/release 信号
	# 交宿主的 DiceDrag 状态机）。不走动作方法；事件仍是引擎真实类型。
	dc.board._gui_input(e)


func _touch_down(pos: Vector2) -> void:
	var e := InputEventScreenTouch.new()
	e.pressed = true
	e.index = 0
	e.position = pos
	_dispatch(e)


func _touch_move(pos: Vector2) -> void:
	var e := InputEventScreenDrag.new()
	e.index = 0
	e.position = pos
	_dispatch(e)


func _touch_up(pos: Vector2) -> void:
	var e := InputEventScreenTouch.new()
	e.pressed = false
	e.index = 0
	e.position = pos
	_dispatch(e)


func _mouse_down(pos: Vector2) -> void:
	var e := InputEventMouseButton.new()
	e.button_index = MOUSE_BUTTON_LEFT
	e.pressed = true
	e.position = pos
	e.global_position = pos
	_dispatch(e)


func _mouse_move(pos: Vector2) -> void:
	var e := InputEventMouseMotion.new()
	e.position = pos
	e.global_position = pos
	e.button_mask = MOUSE_BUTTON_MASK_LEFT
	_dispatch(e)


func _mouse_up(pos: Vector2) -> void:
	var e := InputEventMouseButton.new()
	e.button_index = MOUSE_BUTTON_LEFT
	e.pressed = false
	e.position = pos
	e.global_position = pos
	e.button_mask = 0
	_dispatch(e)


func _touch_drag(die_i: int, slot_key: String) -> void:
	var a: Vector2 = _die_center(die_i)
	var b: Vector2 = _SLOT_C[slot_key]
	_touch_down(a)
	await _settle(1)
	for t in [0.33, 0.66, 1.0]:
		_touch_move(a.lerp(b, t))
		await _settle(1)
	_touch_up(b)
	await _settle(1)


## 模拟 emulate_mouse_from_touch：同一手势触摸 + 鼠标双发，验证去重只落一次。
func _duplicate_drag(die_i: int, slot_key: String) -> void:
	var a: Vector2 = _die_center(die_i)
	var b: Vector2 = _SLOT_C[slot_key]
	_touch_down(a)
	_mouse_down(a)
	await _settle(1)
	for t in [0.33, 0.66, 1.0]:
		var m := a.lerp(b, t)
		_touch_move(m)
		_mouse_move(m)
		await _settle(1)
	_touch_up(b)
	_mouse_up(b)
	await _settle(1)


func _short_press_touch(die_i: int) -> void:
	var p: Vector2 = _die_center(die_i)
	_touch_down(p)
	await _settle(1)
	_touch_up(p)
	await _settle(1)


func _mouse_drag(die_i: int, slot_key: String) -> void:
	var a: Vector2 = _die_center(die_i)
	var b: Vector2 = _SLOT_C[slot_key]
	_mouse_down(a)
	await _settle(1)
	for t in [0.33, 0.66, 1.0]:
		_mouse_move(a.lerp(b, t))
		await _settle(1)
	_mouse_up(b)
	await _settle(1)


# ---------------------------------------------------------------------------
# 断言
# ---------------------------------------------------------------------------
func _slots() -> Dictionary:
	return dc._local_slots


func _slot_copy(s: Dictionary) -> Dictionary:
	var out := {}
	for k in s:
		out[k] = (s[k] as Array).duplicate()
	return out


func _evaluate_touch_path() -> void:
	var s := _slots()
	info["touch_slots"] = _slot_copy(s)
	_check(s.get("art", []) == [0], "触摸：die0 落术槽", "art=" + str(s.get("art")))
	_check(s.get("def", []) == [1], "触摸：die1 落防槽", "def=" + str(s.get("def")))
	_check(s.get("atk", []) == [2], "触摸：die2 落攻槽", "atk=" + str(s.get("atk")))
	var total: int = s["atk"].size() + s["def"].size() + s["art"].size()
	_check(total == 3, "触摸：共落 3 颗（无丢失）", "total=%d" % total)
	_check(dc.drag.source == "" and not dc.drag.active(), "触摸：抬手后拖拽状态已清空",
			"source=" + str(dc.drag.source))


func _evaluate_dedup() -> void:
	var s := _slots()
	info["dedup_slots"] = _slot_copy(s)
	var atk: Array = s.get("atk", [])
	_check(atk.size() == 1 and atk[0] == 3,
			"去重：双发手势只落槽一次（die3 仅一份）", "atk=" + str(atk))
	var duplicated := atk.count(3) > 1
	_check(not duplicated, "去重：同一骰子未被重复赋值", "count(die3)=%d" % atk.count(3))


func _evaluate_short_press() -> void:
	var popup_ok: bool = dc.nudge_popup != null and is_instance_valid(dc.nudge_popup) \
			and dc.nudge_popup.is_open()
	_check(popup_ok, "短按：拨骰弹窗已弹出", "nudge_popup=" + str(popup_ok))
	_check(int(dc.nudge_popup.current_idx()) == 0, "短按：命中 die0",
			"_nudge_idx=" + str(dc.nudge_popup.current_idx()))


func _evaluate_mouse_path() -> void:
	var s := _slots()
	info["mouse_slots"] = _slot_copy(s)
	_check(s.get("art", []) == [0], "鼠标：die0 落术槽（与触摸路一致）",
			"art=" + str(s.get("art")))
	_check(dc.drag.source == "" and not dc.drag.active(), "鼠标：抬手后拖拽状态已清空",
			"source=" + str(dc.drag.source))


func _finish() -> void:
	var report := {
		"out": OUT,
		"checks": checks,
		"info": info,
		"all_pass": checks.filter(func(c): return not c["ok"]).is_empty(),
	}
	var f := FileAccess.open(OUT + "/report_touch.json", FileAccess.WRITE)
	f.store_string(JSON.stringify(report, "  "))
	f.close()
	print("REPORT -> ", OUT + "/report_touch.json")
	print("===== TOUCH PROBE：%s =====" %
			("全部通过" if report["all_pass"] else "存在失败"))
	get_tree().quit(0 if report["all_pass"] else 1)
