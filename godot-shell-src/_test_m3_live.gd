extends SceneTree
## _test_m3_live.gd —— 真场景 × 真后端 全链路联调（LLM 在环，一趟约 10~60s）。
## 用法：godot --headless --path . -s _test_m3_live.gd
## 流程：真 WS 连接 → 大厅 → show_match3（真快照流入）→ 真下注 →
##       找合法交换并 _try_swap（乐观交换 + 真回包波次演出）→ 等她的回合 →
##       收尾 game_abandon（退款清场）。断言：betting/resolve/settled 各阶段真实到达。

var fails := 0
var m3: Node
var net: Node
var main: Node


func _initialize() -> void:
	call_deferred("_run")


func _check(ok: bool, what: String) -> void:
	if ok:
		print("  PASS  %s" % what)
	else:
		fails += 1
		printerr("  FAIL  %s" % what)


func _wait_until(fn: Callable, timeout_s: float, what: String) -> bool:
	var t := 0.0
	while t < timeout_s:
		if fn.call():
			_check(true, what)
			return true
		await create_timer(0.25).timeout
		t += 0.25
	_check(false, "%s（等待 %.0fs 超时）" % [what, timeout_s])
	return false


func _find_swap_idx(board: String) -> Vector2i:
	for i in 64:
		for d: int in [1, 8]:
			var j: int = i + d
			if j >= 64:
				continue
			if d == 1 and (i / 8) != (j / 8):
				continue
			if m3._local_precheck(board, i, j):
				return Vector2i(i, j)
	return Vector2i(-1, -1)


func _run() -> void:
	main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	net = root.get_node("Net")
	m3 = main.match3_table

	var connected := await _wait_until(func() -> bool: return net.connected, 15.0,
			"WS 连上真后端")
	if not connected:
		quit(1)
		return
	main.show_match3()
	# 等真实快照到达（betting=新开局；player_turn=恢复残留局，同样成立）
	var resumed := await _wait_until(
			func() -> bool: return str(m3.snap.get("phase", "")) in ["betting", "player_turn"],
			20.0, "真实 match3 快照到达（新局或恢复残留局）")
	if not resumed:
		quit(1)
		return

	if str(m3.snap.get("phase", "")) == "betting":
		m3._on_chip(10, m3.chip_wrappers[0]["chip"])
		m3._on_deal()
		var in_turn2 := await _wait_until(
				func() -> bool: return str(m3.snap.get("phase", "")) == "player_turn", 20.0,
				"下注后进入 player_turn")
		if not in_turn2:
			quit(1)
			return
	else:
		print("  INFO  恢复到 player_turn 残留局（断线恢复路径）")

	# 真交换（本地预检通过的合法交换）
	await create_timer(0.5).timeout
	var board := str(m3.boards["you"].board_str)
	var mv := _find_swap_idx(board)
	_check(mv.x >= 0, "找到本地合法交换 idx=%s" % str(mv))
	m3._try_swap(mv.x, mv.y)
	_check(m3.busy, "乐观交换后 busy 锁")
	var resolved := await _wait_until(
			func() -> bool: return m3.last_resolve_id > 0 and not m3.cascade_lock, 20.0,
			"我的 resolve 波次演出完成")
	if not resolved:
		quit(1)
		return
	var phase := str(m3.snap.get("phase", ""))
	print("  INFO  交换后 phase=%s swaps_left=%s" % [phase,
			str(m3.snap.get("you", {}).get("swaps_left", "?"))])

	# 若还剩交换次数，用掉第二次，进入她的回合
	if phase == "player_turn" and int(m3.snap.get("you", {}).get("swaps_left", 0)) > 0:
		await create_timer(0.4).timeout
		board = str(m3.boards["you"].board_str)
		mv = _find_swap_idx(board)
		if mv.x >= 0:
			m3._try_swap(mv.x, mv.y)
			await _wait_until(func() -> bool: return str(m3.snap.get("phase", "")) == "dealer_turn",
					15.0, "进入她的回合（dealer_turn）")

	# 等她的 LLM 决策回包（她的 resolve side=foe）
	var foe_id_before := -1
	var got_foe := await _wait_until(func() -> bool:
		var lr = m3.snap.get("last_resolve")
		if lr is Dictionary and int(lr.get("id", -1)) != foe_id_before \
				and str(lr.get("side", "")) == "foe":
			foe_id_before = int(lr.get("id"))
			return true
		return false, 75.0, "她的 resolve 到达并演出（LLM 决策在环）")

	# 收尾：放弃退款。真后端 abandon 的应答是"无对局外壳"快照，
	# 场景按既有设计（同 21点）自动开新局 → 期待回到 betting、session 递增。
	var old_session := int(m3.snap.get("session_id", 0))
	net.send("game_abandon", {})
	await _wait_until(func() -> bool:
		return str(m3.snap.get("phase", "")) == "betting" \
				and int(m3.snap.get("session_id", 0)) > old_session,
			15.0, "放弃退款并自动回到新局押注（同 21点 场景行为）")

	print("===== M3 LIVE 联调：%s =====" % ("全部通过" if fails == 0 else "%d 失败" % fails))
	quit(1 if fails > 0 else 0)
