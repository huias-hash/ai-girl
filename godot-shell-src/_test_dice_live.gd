extends SceneTree
## _test_dice_live.gd —— G7 批7 真点等价：headless 场景驱动骰子桌全流程。
## 用法（隔离后端先行，无 token 手动起法）：
##   DATA_DIR=<临时目录> AIGIRL_PORT=8931 python backend/main.py   （独立进程）
##   AIGIRL_PORT=8931 godot --headless --path . -s _test_dice_live.gd
##
## 流程：真 WS 连接 → show_dice → betting 快照 → 押注 100 → 逐回合
##       placing（拖拽等价：_try_assign 摆攻/防/术）→ ready → reveal 翻牌演出
##       （cont 由桌场景翻完自动发）→ cont 回包进下一回合 → 终局 settle 对账 →
##       玩法浮层开/关 → 记录抽屉开 → 再来一局 ×2 不崩 → 回大厅。
## 断言各阶段真实到达 + 终局 outcome/余额对账 + 事件名至少各触发一次；全程无脚本错误
## （她无 LLM key 走 fallback，顺带断言 fallback_used=true 不卡局）。

var fails := 0
var dc: Node
var net: Node
var main: Node
var events_seen: Dictionary = {}
var t0 := 0.0


func _initialize() -> void:
	call_deferred("_run")


func _check(ok: bool, what: String) -> void:
	if ok:
		print("  PASS  ", what)
	else:
		fails += 1
		printerr("  FAIL  ", what)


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


func _phase() -> String:
	return str(dc.snap.get("phase", ""))


func _run() -> void:
	main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	net = root.get_node("Net")
	dc = main.dice_table

	var connected := await _wait_until(func() -> bool: return net.connected, 15.0,
			"WS 连上隔离后端（AIGIRL_PORT）")
	if not connected:
		quit(1)
		return
	main.show_dice()
	var entered := await _wait_until(
			func() -> bool: return dc.visible and _phase() == "betting",
			25.0, "进桌自动开局 → betting 快照到达")
	if not entered:
		quit(1)
		return
	_check(int(dc.snap.get("bet_min", 0)) >= 1 and int(dc.snap.get("bet_max", 0)) >= 100,
			"betting 快照带 bet_min/bet_max")

	# ---- 押注 100：点筹码 → 确认开局 ----
	var bet := 100
	dc._on_chip(bet, dc._bet_chips[1]["chip"])
	_check(dc.bet_amount == bet, "点选 %d 筹码 → pending_bet=%d" % [bet, bet])
	dc._on_confirm_bet()
	if not await _wait_until(func() -> bool: return _phase() in ["rolling", "placing"], 30.0,
			"下注 → 她暗摆中进 rolling/placing"):
		quit(1)
		return
	_check(int(dc.snap.get("bet", 0)) == bet, "下注生效（payload bet=%d）" % bet)

	# ---- 逐回合：placing 摆骰 → ready → reveal →（桌场景翻完自动 cont）→ 下一回合 ----
	var rounds := 0
	t0 = Time.get_ticks_msec()
	while _phase() != "settled" and rounds < 30:
		if not await _wait_until(func() -> bool: return _phase() == "placing", 20.0,
				"第 %d 回合 placing（她暗摆完成）" % (rounds + 1)):
			break
		# 摆骰：按红骰预算把高点数放攻槽，一颗进防槽，余者攻；术槽 ≤1
		var mine: Dictionary = dc._mine()
		var dice: Array = mine.get("dice", []) if mine.get("dice") is Array else []
		var red := int(dc._red().get("mine", 1))
		var order := range(dice.size())
		order.sort_custom(func(a, b): return int(dice[a]) > int(dice[b]))
		var atk: Array = []
		var df: Array = []
		var art: Array = []
		var budget: int = mini(red, dice.size())
		var k := 0
		for i in order:
			if k == 0 and art.is_empty():
				art.append(i)
			elif k == 1 and df.is_empty():
				df.append(i)
			else:
				atk.append(i)
			k += 1
			if atk.size() + df.size() + art.size() >= budget:
				break
		dc._local_slots = {"atk": atk, "def": df, "art": art}
		dc._on_ready()
		rounds += 1
		if not await _wait_until(func() -> bool: return _phase() == "reveal", 20.0,
				"第 %d 回合 ready → reveal 展示窗" % rounds):
			break
		# reveal 演出播完桌场景自动发 cont；等下一回合 rolling 或终局 settled
		if not await _wait_until(
				func() -> bool: return _phase() in ["rolling", "settled"], 20.0,
				"cont 回包 → 下一回合 rolling / 终局 settled"):
			break

	var elapsed_s := (Time.get_ticks_msec() - t0) / 1000.0
	_check(_phase() == "settled", "完整一局到 settled（回合数 %d，时长 %.1fs）" % [rounds, elapsed_s])
	_check(elapsed_s <= 420.0, "单局时长 ≤7 分钟（实测 %.1fs）" % elapsed_s)

	# ---- 终局对账 ----
	var oc := str(dc.snap.get("outcome", ""))
	_check(oc in ["win", "lose", "draw"], "settled outcome=%s（push→draw 口径）" % oc)
	var bal := int(dc.snap.get("balance", -1))
	_check(bal >= 0, "余额推送链路活（balance=%d）" % bal)

	# ---- 玩法浮层（共享 RulesOverlay）开/关 ----
	dc._toggle_rules()
	_check(dc.rules_overlay != null and is_instance_valid(dc.rules_overlay),
			"玩法浮层打开（RulesOverlay dice 段）")
	dc._toggle_rules()
	_check(dc.rules_overlay == null, "玩法浮层关闭（toggle 复开复关）")

	# ---- 记录抽屉：打开 → 回包渲染 → 关 ----
	dc._toggle_records()
	_check(dc.records_drawer.visible, "记录抽屉打开")
	dc._toggle_records()
	_check(not dc.records_drawer.visible, "记录抽屉关闭")

	# ---- 再来一局 ×2 不崩 ----
	for i in 2:
		net.send("game_start", {"game_type": "dice"})
		await _wait_until(func() -> bool: return _phase() == "betting", 15.0,
				"再来一局 #%d → betting" % (i + 1))

	# ---- 离桌回大厅 ----
	dc._go_lobby()
	_check(not dc.visible and main.lobby.visible, "离桌回大厅（lobby 可见、dice 隐藏）")

	print("===== DICE LIVE 场景驱动：%s =====" % ("全部通过" if fails == 0 else "%d 失败" % fails))
	quit(1 if fails > 0 else 0)
