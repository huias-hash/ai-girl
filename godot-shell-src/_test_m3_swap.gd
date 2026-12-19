extends SceneTree
## _test_m3_swap.gd —— P0 交换链路 headless 仿真：把「信号链」与「输入判定」拆开验证。
## 用法：godot --headless --path . -s _test_m3_swap.gd
## 覆盖：
##   A. 坐标换算：盘全局位 (964,190)、(0,0) 格心 =(1001.5,227.5)、格距 55（对齐实测 56±1）
##   B. _try_swap 直呼：合法对（构造必成消 (0,4)↔(1,4)）→ 乐观发送（busy/_pending_swap）
##      非法对（交换后整盘无 ≥3 连线）→ 预检拒绝，不发
##   C. 合成事件直灌 _on_board_input（gui_input 的 position 即盘局部系）：
##      点选两连 / 瞬移拖（press→release 无 move）/ 单步大跳 move 触发 —— 全部应发送
## 构盘：底盘 (r*3+c)%4 无任何 ≥2 连；再钉 (1,2)=a (1,3)=a，(0,4)=a 与 (1,4)=h 对换后
##       row1 出现 a a a（直线，引擎 find_groups 同源规则）。

const T := "ahse"
const N := 8

var fails := 0


func _initialize() -> void:
	call_deferred("_run")


func _check(ok: bool, what: String) -> void:
	if ok:
		print("  PASS  %s" % what)
	else:
		fails += 1
		printerr("  FAIL  %s" % what)


func _mkboard() -> String:
	var s := ""
	for r in N:
		for c in N:
			var t := T[(r * 3 + c) % 4]
			# 钉子：row1 在 (1,3)/(1,5) 各一枚 a、(1,4)=h —— 交换 (0,4)↔(1,4) 后
			# (1,4) 变 a → (1,3)(1,4)(1,5) 成 a a a；底盘本身无任何 ≥2 连
			if Vector2i(1, 3) == Vector2i(r, c) or Vector2i(1, 5) == Vector2i(r, c):
				t = "a"
			elif Vector2i(1, 4) == Vector2i(r, c):
				t = "h"
			s += t
	return s


func _has_line(board: String) -> bool:
	# 与引擎 _line_groups 同源的整盘判定（测试自身口径，不借被测代码）
	for r in N:
		var i := 0
		while i < N:
			var j := i
			while j < N and board[r * N + j] == board[r * N + i]:
				j += 1
			if board[r * N + i] != "w" and j - i >= 3:
				return true
			i = j if j > i else i + 1
	for c in N:
		var i := 0
		while i < N:
			var j := i
			while j < N and board[j * N + c] == board[i * N + c]:
				j += 1
			if board[i * N + c] != "w" and j - i >= 3:
				return true
			i = j if j > i else i + 1
	return false


func _state(board: String, over := {}) -> Dictionary:
	var base := {
		"active": true, "game_type": "match3", "display_name": "消除战斗",
		"phase": "player_turn", "seq": 1, "last_event": "swap", "round": 1,
		"board_size": 8,
		"boards": {"you": board, "foe": _mkboard()},
		"locked": {"you": [], "foe": []}, "debuff": {"you": {}, "foe": {}},
		"you": {"hp": 250, "hp_max": 250, "shield": 0, "shield_max": 30,
			"energy": 0, "energy_max": 6, "atk_bonus": 0, "item": null, "swaps_left": 2},
		"foe": {"hp": 460, "hp_max": 460, "shield": 0, "energy": 0, "energy_max": 6,
			"atk_bonus": 0, "item": null, "rage": false, "swaps_left": 1},
		"env": [], "last_resolve": null, "last_enemy": null,
		"result": null, "summary": "", "balance": 1000, "bet": 50,
		"bet_min": 10, "bet_max": 1000, "session_id": 77,
	}
	base.merge(over, true)
	return base


func _btn_ev(pos: Vector2, pressed: bool) -> InputEventMouseButton:
	var ev := InputEventMouseButton.new()
	ev.button_index = MOUSE_BUTTON_LEFT
	ev.pressed = pressed
	ev.position = pos
	ev.global_position = pos
	return ev


func _mot_ev(pos: Vector2) -> InputEventMouseMotion:
	var ev := InputEventMouseMotion.new()
	ev.position = pos
	ev.global_position = pos
	ev.button_mask = MOUSE_BUTTON_MASK_LEFT
	ev.relative = Vector2.ZERO
	return ev


func _run() -> void:
	# 离线：真后端若在跑会推真实快照干扰合成数据（同 _test_m3.gd 的做法）
	var net: Node = root.get_node("Net")
	net.connected = false
	net._retry_scheduled = true
	net._ws.close()

	var main: Node = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	main.call("show_match3")
	await process_frame
	var m3: Control = main.get("match3_table")
	var board := _mkboard()
	var board_after := ""
	var bi1 := 4    # (0,4)
	var bi2 := 12   # (1,4)
	var b_arr := []
	for i in board.length():
		b_arr.append(board[i])
	b_arr[bi1] = board[bi2]
	b_arr[bi2] = board[bi1]
	for t in b_arr:
		board_after += str(t)
	_check(not _has_line(board), "构盘底盘无任何 ≥3 连线")
	_check(_has_line(board_after), "交换 (0,4)↔(1,4) 后出现 ≥3 连线（引擎同源判定）")

	# ---- A. 坐标换算 ----
	var b: Control = m3.get("boards")["you"]
	print("  INFO  盘全局位=", b.global_position, " cell=", b.get("cell"))
	var c00: Vector2 = b.global_position + Vector2(10, 10) + Vector2(b.get("cell"), b.get("cell")) * 0.5
	_check(c00.distance_to(Vector2(1001.5, 227.5)) < 0.5,
			"(0,0) 格心 = %s（主会话实测 (1006,232)，差 ~4.5px 为视口非严格 1440×900 所致）" % c00)

	# ---- B. _try_swap 直呼 ----
	net.state_received.emit(_state(board))
	await process_frame
	m3._try_swap(bi1, bi2)
	_check(m3.get("_pending_swap") == [bi1, bi2] and bool(m3.get("busy")),
			"直呼合法交换 → 乐观发送（_pending_swap=%s busy=%s）" % [m3.get("_pending_swap"), m3.get("busy")])
	net.state_received.emit(_state(board))   # 复位 busy + 盘串
	await process_frame
	var bad1: int = 0 * N + 0
	var bad2: int = 0 * N + 1
	var bad_ok: bool = _has_line(_swapped(board, bad1, bad2))
	_check(not bad_ok, "构盘：非法对 (0,0)↔(0,1) 交换后确实无连线")
	m3._try_swap(bad1, bad2)
	_check(not bool(m3.get("busy")) and m3.get("_pending_swap") == [bi1, bi2],
			"直呼非法交换 → 预检拒绝，不发送不置 busy")

	# ---- C. 合成事件直灌 _on_board_input ----
	# C1 点选两连：点 (0,4) 选中 → 点 (1,4) 交换
	net.state_received.emit(_state(board))
	await process_frame
	m3._on_board_input(_btn_ev(Vector2(257.5, 37.5), true))
	m3._on_board_input(_btn_ev(Vector2(257.5, 37.5), false))
	await process_frame
	_check(m3.get("_selected") == 4, "点选 (0,4) → 选中 idx=4")
	m3._on_board_input(_btn_ev(Vector2(257.5, 92.5), true))
	_check(m3.get("_pending_swap") == [bi1, bi2] and bool(m3.get("busy")),
			"点选第二击 (1,4) → 交换发送")
	# C2 瞬移拖：press→release 无任何 move（cua 两采样形态）
	net.state_received.emit(_state(board))
	await process_frame
	m3._on_board_input(_btn_ev(Vector2(257.5, 37.5), true))
	m3._on_board_input(_btn_ev(Vector2(257.5, 98.0), false))
	await process_frame
	_check(m3.get("_pending_swap") == [bi1, bi2] and bool(m3.get("busy")),
			"瞬移拖（无 move 采样，松手位距起点 60.5px）→ 交换发送")
	# C3 单步大跳 move：press → 一步 58px move → release
	net.state_received.emit(_state(board))
	await process_frame
	m3._on_board_input(_btn_ev(Vector2(257.5, 37.5), true))
	m3._on_board_input(_mot_ev(Vector2(257.5, 95.5)))
	m3._on_board_input(_btn_ev(Vector2(257.5, 95.5), false))
	await process_frame
	_check(m3.get("_pending_swap") == [bi1, bi2] and bool(m3.get("busy")),
			"单步大跳 move（58px 超深阈）→ move 即触发交换")
	# C4 未过阈松手 = 选中（不误发）
	net.state_received.emit(_state(board))
	await process_frame
	m3._on_board_input(_btn_ev(Vector2(257.5, 37.5), true))
	m3._on_board_input(_btn_ev(Vector2(259.5, 39.5), false))
	await process_frame
	_check(m3.get("_selected") == 4 and not bool(m3.get("busy")),
			"微动 2.8px 松手 → 仍判点选，不触发交换")

	# ---- D. busy 自愈守卫（P0：响应黑洞/遗漏路径卡死） ----
	m3.set("_busy_grace", 0.2)   # 测试用短宽限（生产 2.5s）
	net.state_received.emit(_state(board))
	await process_frame
	m3.set("busy", true)   # 模拟任意遗漏路径留下的卡死态
	await create_timer(0.5).timeout
	await process_frame
	_check(not bool(m3.get("busy")), "D1 player_turn+无演出 busy 卡死 → 守卫强制复位")
	_check(str(m3.get("dbg_label").text).contains("自愈守卫"), "D1 debug 条记录自愈事件")
	m3.set("busy", true)
	m3.set("cascade_lock", true)   # 演出进行中：守卫不得介入
	await create_timer(0.4).timeout
	_check(bool(m3.get("busy")), "D2 cascade 演出中 busy=true → 守卫不介入")
	m3.set("busy", false)
	m3.set("cascade_lock", false)
	net.state_received.emit(_state(board, {"phase": "dealer_turn"}))
	await process_frame
	m3.set("busy", true)   # 她的回合：守卫条件不满足
	await create_timer(0.4).timeout
	_check(bool(m3.get("busy")), "D3 dealer_turn 阶段 → 守卫不介入")
	m3.set("busy", false)

	# ---- E. <null> 文案泄漏（item: null JSON） ----
	net.state_received.emit(_state(board))   # you.item = null（显式 JSON null）
	await process_frame
	_check(not str(m3.get("item_slot_label").text).contains("<null>")
			and str(m3.get("item_slot_label").text).contains("空"),
			"E1 道具徽章 item=null 显示「空」而非 <null>")
	var ult_btn: LuxButton = m3.get("ult_btn")
	_check(not ult_btn.main_text.contains("<null>") and ult_btn.main_text.contains("星陨"),
			"E2 兑现按钮主文案显示「兑现 · 星陨」而非 <null>（主文案实测位）")
	_check(not str(ult_btn.get("_sub_label").text).contains("<null>"),
			"E2b 兑现按钮副文案无 <null> 泄漏")

	var dbg: Label = m3.get("dbg_label")
	print("  INFO  debug条=", dbg.text)

	if fails == 0:
		print("TEST PASS: 全部断言通过")
		quit(0)
	else:
		print("TEST FAIL: %d 项未通过" % fails)
		quit(1)


func _swapped(board: String, i1: int, i2: int) -> String:
	var buf := ""
	for i in board.length():
		if i == i1:
			buf += board[i2]
		elif i == i2:
			buf += board[i1]
		else:
			buf += board[i]
	return buf
