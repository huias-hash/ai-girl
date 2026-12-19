extends SceneTree
## _test_pachinko_live.gd —— G5 批6 真点等价：headless 场景驱动弹珠桌全流程。
## 用法（隔离后端先行，无 token 手动起法）：
##   DATA_DIR=<临时目录> AIGIRL_PORT=8931 python backend/main.py   （独立进程）
##   AIGIRL_PORT=8931 godot --headless --path . -s _test_pachinko_live.gd
## 流程：真 WS 连接 → show_pachinko → betting 快照 → 弃自动局重开 seed=3 定案局
##       （引擎 setup() 注入 hook，R2 后 draft 池必含 warp_gate，生产壳不传 seed）→
##       真点下注（筹码+确认）→ 五把逐把程序化触发按钮 handler：跳过/点选机关+
##       点槽位布阵（第 3 把传送门 A 槽待配对→成对上阵→整体摘除）/落珠/draft 三选一 →
##       settled 终局板 → 玩法浮层开/关 → 记录抽屉开（game_messages 回包渲染）→
##       回大厅。断言各阶段真实到达 + 终局板/浮层/抽屉状态推进，全程无脚本错误
##       （她无 LLM key 走 fallback，顺带断言 fallback_used=true 不卡局）。

var fails := 0
var pk: Node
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


func _phase() -> String:
	return str(pk.snap.get("phase", ""))


## 当前快照里槽位 sid 上的机关 id（空=未上阵）
func _slot_item(sid: String) -> String:
	var layout: Variant = pk.snap.get("layout", {})
	if layout is Dictionary:
		var slots: Variant = layout.get("slots", [])
		if slots is Array:
			for sl: Variant in slots:
				if sl is Dictionary and str(sl.get("id", "")) == sid:
					var v: Variant = sl.get("item_id")
					return v if v is String else ""
	return ""


func _idle() -> bool:
	return not pk.busy


## 等到指定阶段且上一动作回包已落地（busy=false）
func _await_phase(p: String, what := "", timeout_s := 25.0) -> bool:
	return await _wait_until(
			func() -> bool: return _phase() == p and not pk.busy,
			timeout_s, what if what != "" else "阶段到达 %s（回包落地）" % p)


## 一把的完整推进：placing →（布阵或跳过）→ drop →（非末把）draft 三选一
func _play_round(round_no: int, place_item: String, place_slot: String) -> bool:
	if not await _await_phase("placing", "第 %d 把 placing（她钉已落）" % round_no):
		return false
	if place_item != "":
		# 真点等价：点选机关库 chip（_on_item_picked）→ 点板面槽位（_on_slot_clicked）
		_check(str(pk.snap.get("game_type", "")) == "pachinko",
				"第 %d 把快照 game_type=pachinko" % round_no)
		pk._on_item_picked(place_item)
		_check(pk._selected_item == place_item,
				"第 %d 把点选机关 %s 进入布阵态" % [round_no, place_item])
		if place_item == "warp_gate":
			# 批6.5 成对布阵真点等价（引擎约束 0/2）：单击只置 A 槽待配对（本地态，
			# 不发布阵请求——批6 前单击单槽永远凑不齐一对=该机关不可合法上阵）→
			# 再点同槽取消 → 二点另一空槽自动成对 → 点已上阵任一槽整体摘除
			pk._on_slot_clicked("s4")
			_check(pk._warp_pending == "s4" and not pk.busy,
					"第 %d 把传送门单击不上阵（s4 置 A 槽待配对，未发布阵请求）" % round_no)
			pk._on_slot_clicked("s4")
			_check(pk._warp_pending == "",
					"第 %d 把再点同槽＝取消待配对" % round_no)
			pk._on_slot_clicked("s4")   # 重新置 A 槽
			_check(pk._warp_pending == "s4",
					"第 %d 把重新置 A 槽待配对" % round_no)
			pk._on_slot_clicked("s5")
			_check(pk.busy, "第 %d 把二点另一空槽 s5＝自动成对发布阵请求" % round_no)
			if not await _wait_until(func() -> bool: return not pk.busy, 15.0,
					"第 %d 把成对布阵 place 回包落地" % round_no):
				return false
			_check(_slot_item("s4") == "warp_gate" and _slot_item("s5") == "warp_gate",
					"第 %d 把传送门成对上阵成功（s4+s5 均为传送门）" % round_no)
			pk._on_slot_clicked("s4")   # 点已上阵传送门任一槽 → 整体摘除
			if not await _wait_until(func() -> bool: return not pk.busy, 15.0,
					"第 %d 把摘除布阵 place 回包落地" % round_no):
				return false
			_check(_slot_item("s4") == "" and _slot_item("s5") == "",
					"第 %d 把点已上阵传送门任一槽＝整体摘除（s4/s5 复空）" % round_no)
		else:
			pk._on_slot_clicked(place_slot)
			if not await _wait_until(func() -> bool: return not pk.busy, 15.0,
					"第 %d 把布阵 place 回包落地" % round_no):
				return false
	else:
		pk._on_skip_btn()
		if not await _wait_until(func() -> bool: return not pk.busy, 15.0,
				"第 %d 把跳过回包落地" % round_no):
			return false
	pk._on_drop()
	if round_no < 5:
		if not await _await_phase("dropping", "第 %d 把落珠 → dropping" % round_no):
			return false
		var tl: Variant = pk.snap.get("timeline", {})
		var balls: Array = tl.get("balls", []) \
				if tl is Dictionary and tl.get("balls", []) is Array else []
		_check(balls.size() >= 3,
				"第 %d 把时间轴下发（%d 珠航点回放数据）" % [round_no, balls.size()])
		var draft: Array = pk.snap.get("draft", []) \
				if pk.snap.get("draft", []) is Array else []
		if draft.is_empty():
			_check(false, "第 %d 把 draft 池为空" % round_no)
			return false
		# 批6.5 起传送门可合法成对上阵；seed=3 定案池 R2 后必含 warp_gate
		# → 第 3 把确定性走"成对上阵/整体摘除"分支
		var pick := "warp_gate" if draft.has("warp_gate") else str(draft[0])
		pk._send_draft(pick)
		if not await _await_phase("placing", "draft 后进入第 %d 把" % (round_no + 1)):
			return false
	else:
		if not await _await_phase("settled", "第 5 把落珠直结 settled"):
			return false
	var hist: Array = pk.snap.get("history", []) \
			if pk.snap.get("history", []) is Array else []
	_check(hist.size() == round_no, "第 %d 把计入 history（%d/%d）" % [round_no, hist.size(), round_no])
	return true


func _run() -> void:
	main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	net = root.get_node("Net")
	pk = main.pachinko_table

	var connected := await _wait_until(func() -> bool: return net.connected, 15.0,
			"WS 连上隔离后端（AIGIRL_PORT）")
	if not connected:
		quit(1)
		return
	main.show_pachinko()
	var entered := await _wait_until(
			func() -> bool: return pk.visible and _phase() == "betting",
			25.0, "进桌自动开局 → betting 快照到达")
	if not entered:
		quit(1)
		return
	_check(int(pk.snap.get("bet_min", 0)) >= 1 and int(pk.snap.get("bet_max", 0)) >= 100,
			"betting 快照带 bet_min/bet_max（下注面板口径）")

	# ---- 会话定案（批6.5）：引擎 setup() 的 seed 注入 hook（生产壳不传 seed）——
	#      弃掉自动局重开 seed=3 局：R2 后 draft 池必含 warp_gate，第 3 把
	#      确定性走"成对上阵/整体摘除"真点断言 ----
	net.send("game_abandon", {})
	net.send("game_start", {"game_type": "pachinko", "params": {"seed": 3}})
	if not await _wait_until(
			func() -> bool: return _phase() == "betting" and not pk.busy,
			20.0, "弃自动局 + seed=3 定案局重开 → betting"):
		quit(1)
		return

	# ---- 真点等价下注：点 100 筹码 → 确认开局 ----
	pk._on_chip(100, pk.chip_wrappers[2]["chip"])
	_check(pk.pending_bet == 100, "点选 100 筹码 → pending_bet=100")
	pk._on_confirm_bet()
	if not await _await_phase("placing", "下注 → 她摆钉完成进 placing", 30.0):
		quit(1)
		return
	_check(int(pk.snap.get("bet", 0)) == 100, "下注生效（payload bet=100）")
	_check(bool(pk.snap.get("fallback_used", false)),
			"她摆钉 fallback_used=true（无 LLM key 兜底不卡局）")
	_check(not (pk.snap.get("layout", {}).get("pegs", []) as Array).is_empty(),
			"她的钉已摆上板（fallback 布局下发）")

	# ---- 五把：R1 跳过；R2~R5 把 draft 到手的机关逐把点选布阵（s1/s2/s3/s5）----
	var slots := ["s1", "s2", "s3", "s5"]
	for r in range(1, 6):
		var item := ""
		var slot := ""
		if r >= 2:
			var inv: Array = pk.snap.get("inventory", []) \
					if pk.snap.get("inventory", []) is Array else []
			var placed_n := r - 2   # 之前已摆的件数（每把摆一件、不重复）
			item = str(inv[inv.size() - 1]) if inv.size() > placed_n else ""
			slot = slots[r - 2] if r - 2 < slots.size() else "s1"
		if not await _play_round(r, item, slot):
			quit(1)
			return

	# ---- settled：终局板 + 对账 + 慢放接线 ----
	var oc := str(pk.snap.get("outcome", ""))
	_check(oc in ["win", "lose", "draw"], "settled outcome=%s（push→draw 口径）" % oc)
	var my: int = int(pk.snap.get("my_total", 0))
	var her: int = int(pk.snap.get("her_total", 0))
	_check((my > her and oc == "win") or (my < her and oc == "lose")
			or (my == her and oc == "draw"), "比分对账 %d:%d 与 outcome 一致" % [my, her])
	var lt: Variant = pk.snap.get("last_timeline", {})
	_check(lt is Dictionary and not (lt.get("balls", []) as Array).is_empty(),
			"settled 附 last_timeline（终局照位慢放数据，批4遗留①接线）")
	var plate_ok := await _wait_until(
			func() -> bool: return pk._final_shown or pk.final_box.visible, 60.0,
			"终局照位慢放完成 → 双色结算板上屏")
	if not plate_ok:
		quit(1)
		return
	_check(net.last_balance >= 0,
			"余额推送链路活（net.last_balance=%d）" % net.last_balance)

	# ---- 玩法浮层（共享 game_rules 通道）开/关 ----
	pk._toggle_rules()
	_check(pk.rules_overlay != null and is_instance_valid(pk.rules_overlay),
			"玩法浮层打开（RulesOverlay pachinko 段）")
	pk._toggle_rules()
	_check(pk.rules_overlay == null, "玩法浮层关闭（toggle 复开复关）")

	# ---- 记录抽屉：打开 → game_messages 回包渲染 → 关 ----
	pk._toggle_records()
	_check(pk.records_drawer.visible, "记录抽屉打开")
	var got_msgs := await _wait_until(
			func() -> bool: return not pk._rec_msgs.is_empty() or pk.records_hint.visible,
			15.0, "记录抽屉渲染（game_messages 回包或空态提示）")
	if not got_msgs:
		quit(1)
		return
	pk._toggle_records()
	_check(not pk.records_drawer.visible, "记录抽屉关闭")

	# ---- 离桌回大厅（settled 组「回大厅」按钮 handler）----
	pk._go_lobby()
	_check(not pk.visible and main.lobby.visible,
			"离桌回大厅（lobby 可见、pachinko 隐藏）")

	print("===== PACHINKO LIVE 场景驱动：%s =====" % ("全部通过" if fails == 0 else "%d 失败" % fails))
	quit(1 if fails > 0 else 0)
