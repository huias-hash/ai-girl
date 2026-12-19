extends SceneTree
## _test_fishing_live.gd —— G6 批7 真点等价：headless 场景驱动钓鱼桌全流程。
## 用法（隔离后端先行，无 token 手动起法）：
##   DATA_DIR=<临时目录> AIGIRL_PORT=8931 python backend/main.py   （独立进程）
##   AIGIRL_PORT=8931 godot --headless --path . -s _test_fishing_live.gd
## 流程：真 WS 连接 → show_fishing → betting 快照 → 弃自动局重开（生产壳路径
##       不传 seed；本测试对剧本适应性驱动，无需定案种子）→ 真点下注（筹码+确认）
##       → 五回合程序化驱动：选区卡/湖面三区带经 _gui_input 三原语层触发 cast（右键/
##       触摸轮换=无左键写死实证）→ performing 剧本时间轴推进（R1 不提竿=真咬窗关闭
##       自动补发 miss 收尾 §8.1-③；R2~R5 真咬到达后提竿=中钩，按钮/点湖面两路轮换）
##       → reeling 本地张力小游戏（hold_pad/湖面直按两路轮换 bang-bang 控带，进度满
##       自动收竿 landed）
##       → settled 终局对账 → 玩法浮层开/关 → 残局 Gate（外来快照离线喂入）→
##       回大厅。断言各阶段真实到达 + 演出件上屏 + 总分对账，全程无脚本错误
##       （她无 LLM key 走 fallback，顺带断言 fallback_used=true 不卡局）。

var fails := 0
var pk: Node
var net: Node
var main: Node


func _initialize() -> void:
	# 看门狗：任何路径下 840s 强制退出，绝不悬挂冒烟（10-16 拉扯加长后 5 竿实测 ≤5min）
	create_timer(840.0).timeout.connect(func() -> void:
		printerr("FISHING_LIVE_SMOKE_TIMEOUT")
		quit(3))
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


func _jstr(v: Variant) -> String:
	return v if v is String else ""


## 等到 rod 相且她已选区、上一动作回包已落地（busy=false）
func _await_rod_ready(what: String, timeout_s := 30.0) -> bool:
	return await _wait_until(func() -> bool:
		return _phase() == "rod" and _jstr(pk.snap.get("her_zone")) != "" \
				and not pk.busy, timeout_s, what)


func _await_phase(p: String, what: String, timeout_s := 25.0) -> bool:
	return await _wait_until(func() -> bool:
		return _phase() == p and not pk.busy, timeout_s, what)


## 选区触发（真点等价）：合成输入事件经 ZoneCard._gui_input 三原语归一层。
## 右键与触摸轮换 = 禁写死清单①③实证（任意键/触摸同层，无左键写死）。
func _press_zone(idx: int, touch: bool) -> void:
	var ev: InputEvent
	if touch:
		var ts := InputEventScreenTouch.new()
		ts.pressed = true
		ev = ts
	else:
		var mb := InputEventMouseButton.new()
		mb.button_index = MOUSE_BUTTON_RIGHT
		mb.pressed = true
		ev = mb
	pk.zone_cards[idx]._gui_input(ev)


## 湖面直操作触发（10-16 定案路径）：合成 press 经 WaterView._gui_input 三原语层。
## x_frac=点击横向落点（rod 相三区带映射 1/6·1/2·5/6）；performing/reeling 位置无关。
func _press_water(x_frac: float, touch: bool) -> void:
	var pos := Vector2(pk.water.size.x * x_frac, pk.water.size.y * 0.5)
	var ev: InputEvent
	if touch:
		var ts := InputEventScreenTouch.new()
		ts.pressed = true
		ts.position = pos
		ev = ts
	else:
		var mb := InputEventMouseButton.new()
		mb.button_index = MOUSE_BUTTON_LEFT
		mb.pressed = true
		mb.position = pos
		ev = mb
	pk.water._gui_input(ev)


## 遛鱼本地小游戏驱动：bang-bang 控带 [0.35,0.85]，进度满自动收竿（landed）。
## via_water=true 走湖面直按（press→WaterView，release→宿主 _input 全局兜底=生产路径）；
## false 走收线垫。on_wait 用于湖面路径的 press 语义断言（只查一次）。
func _drive_reel(what: String, timeout_s: float, via_water := false) -> bool:
	var press := InputEventMouseButton.new()
	press.button_index = MOUSE_BUTTON_LEFT
	press.pressed = true
	var release := InputEventMouseButton.new()
	release.button_index = MOUSE_BUTTON_LEFT
	release.pressed = false
	var pressed_once := false
	var t := 0.0
	while t < timeout_s:
		if pk._reel_done:
			# 收竿结果不在此断言：_reel_end_kind 会被回合闭合快照立即重置（竞态），
			# 权威断言在 _play_round 闭合后的 last_round.my.result == "landed"
			_check(true, what)
			return true
		if not pk._holding and float(pk._tension) < 0.60:
			if via_water:
				press.position = Vector2(pk.water.size.x * 0.5, pk.water.size.y * 0.5)
				pk.water._gui_input(press)
			else:
				pk.hold_pad._gui_input(press)
			if not pressed_once:
				pressed_once = true
				_check(pk._holding, "%s：%s press 原语进入收线"
						% [what, "湖面直按" if via_water else "收线垫"])
		elif pk._holding and float(pk._tension) > 0.70:
			if via_water:
				pk._input(release)      # 宿主全局兜底：位置无关松线（生产同路径）
			else:
				pk.hold_pad._gui_input(release)
		await create_timer(0.12).timeout
		t += 0.12
	_check(false, what + "（%.0fs 未收竿 tension=%.2f progress=%.2f）"
			% [timeout_s, float(pk._tension), float(pk._progress)])
	return false


## 一个回合的完整推进：rod 她已选区 → 真点输入面 cast → performing 时间轴 →
## strike（true=真咬点湖面提竿中钩+遛鱼小游戏；false=不提竿等自动补发 miss）→ 闭合。
func _play_round(r: int, zone: String, strike: bool,
		cast_via := "card", reel_via := "pad") -> bool:
	if not await _await_rod_ready("第 %d 回合她已选区（rod/her_zone 齐备）" % r):
		return false
	var idx: int = pk.ZONE_KEYS.find(zone)
	var zc: Control = pk.zone_cards[idx]
	_check(zc.visible and not zc.disabled, "第 %d 回合选区卡「%s」可见可用" % [r, zone])
	if r == 1:
		# 三原语归一断言（详设 §8.2 禁写死清单，只做一次保输出可读）
		var mb := InputEventMouseButton.new()
		mb.button_index = MOUSE_BUTTON_RIGHT
		mb.pressed = true
		_check(pk._to_primitive(mb) == "press", "三原语：右键 press 归一（无左键写死）")
		var ts := InputEventScreenTouch.new()
		ts.pressed = true
		_check(pk._to_primitive(ts) == "press", "三原语：触摸 press 同层")
		_check(pk._to_primitive(InputEventMouseMotion.new()) == "",
				"三原语：MouseMotion 拒识")
		var mr := InputEventMouseButton.new()
		mr.button_index = MOUSE_BUTTON_LEFT
		mr.pressed = false
		_check(pk._to_primitive(mr) == "release", "三原语：释放归一 release")
	if cast_via == "water":
		_press_water(float(idx + 0.5) / 3.0, r % 2 == 1)
		_check(pk.busy, "第 %d 回合点湖面直抛 %s（cast 触发）" % [r, zone])
	else:
		_press_zone(idx, r % 2 == 1)
		_check(pk.busy, "第 %d 回合选区卡 %s 真点触发 cast" % [r, zone])
	if not await _await_phase("performing", "第 %d 回合 cast → performing（咬口时刻表下发）" % r, 15.0):
		return false
	var sched: Array = pk.snap.get("bite_schedule", []) \
			if pk.snap.get("bite_schedule", []) is Array else []
	var has_real := false
	for b: Dictionary in sched:
		if bool(b.get("real", false)):
			has_real = true
	_check(not sched.is_empty() and has_real,
			"第 %d 回合 bite_schedule 非空且带真咬 real 标记（%d 咬口）" % [r, sched.size()])
	_check(int(pk.snap.get("strike_window_ms", 0)) == 3000
			and int(pk.snap.get("strike_tolerance_ms", 0)) == 200,
			"第 %d 回合提竿窗随快照（3000/200=真咬后 3s 充足反应）" % r)
	_check(str(pk.water.strike_hint_text).contains("3 秒"),
			"第 %d 回合咬口弹字随快照上湖面（%s）" % [r, str(pk.water.strike_hint_text)])
	if strike:
		# 剧本时间轴推进：等到真咬时刻（客户端动画钟）→ 大字演出 → 提竿 CTA
		var bit := await _wait_until(func() -> bool:
			return int(pk._real_t) > 0 \
					and int(Time.get_ticks_msec() - pk._cast_t0) >= int(pk._real_t),
				20.0, "第 %d 回合真咬时刻到达（剧本时间轴推进）" % r)
		if not bit:
			return false
		_check(pk.bigtext.visible, "第 %d 回合真咬大字「咬钩了!!」上屏" % r)
		_check(pk.water.strike_hint_urgent and str(pk.water.strike_hint_text).contains("就是现在"),
				"第 %d 回合真咬 → 湖面弹字转「就是现在」倒计时（%s）"
						% [r, str(pk.water.strike_hint_text)])
		_press_water(0.5, false)
		_check(pk._struck, "第 %d 回合点湖面提竿（strike 触发）" % r)
		if not await _await_phase("reeling", "第 %d 回合提竿中钩 → reeling（体型档公开）" % r, 15.0):
			return false
		var tier := _jstr(pk.snap.get("size_tier"))
		_check(tier in ["S", "M", "L", "XL"], "第 %d 回合 size_tier=%s（遛鱼期公开）" % [r, tier])
		_check(pk.tension_bar.visible and pk.hold_pad.visible,
				"第 %d 回合张力条+收线垫上屏" % r)
		_check(_jstr(pk.water.shadow_tier) == tier,
				"第 %d 回合湖面鱼影示意体型档（shadow_tier=%s）" % [r, tier])
		if not await _drive_reel("第 %d 回合遛鱼小游戏（%s）"
				% [r, "湖面直按" if reel_via == "water" else "收线垫"],
				240.0, reel_via == "water"):
			return false
	else:
		# 不提竿：真咬窗关闭自动补发 strike 收尾（§8.1-③，引擎零计时器的对面）
		if not await _wait_until(func() -> bool: return bool(pk._auto_missed), 25.0,
				"第 %d 回合真咬窗关闭自动补发 strike（空竿收尾）" % r):
			return false
	var want_ph := "settled" if r == 5 else "rod"
	if not await _await_phase(want_ph, "第 %d 回合闭合 → %s（last_round 揭晓）" % [r, want_ph], 25.0):
		return false
	var hist: Array = pk.snap.get("history", []) \
			if pk.snap.get("history", []) is Array else []
	_check(hist.size() == r, "第 %d 回合计入 history（%d/%d）" % [r, hist.size(), r])
	var lr: Dictionary = pk.snap.get("last_round", {}) \
			if pk.snap.get("last_round", {}) is Dictionary else {}
	_check(int(lr.get("no", 0)) == r, "第 %d 回合 last_round.no 跟进" % r)
	var my: Dictionary = lr.get("my", {}) if lr.get("my", {}) is Dictionary else {}
	var my_res := str(my.get("result", ""))
	if strike:
		_check(my_res == "landed", "第 %d 回合遛鱼入护（my=%s）" % [r, my_res])
		_check(pk.fishcard.visible, "第 %d 回合入护全屏鱼卡上屏" % r)
	else:
		_check(my_res == "empty", "第 %d 回合空竿记账（my=%s）" % [r, my_res])
	return true


func _run() -> void:
	main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	net = root.get_node("Net")
	pk = main.fishing_table

	var connected := await _wait_until(func() -> bool: return net.connected, 15.0,
			"WS 连上隔离后端（AIGIRL_PORT）")
	if not connected:
		quit(1)
		return
	main.show_fishing()
	var entered := await _wait_until(
			func() -> bool: return pk.visible and _phase() == "betting",
			25.0, "进桌自动开局 → betting 快照到达")
	if not entered:
		quit(1)
		return
	_check(str(pk.snap.get("game_type", "")) == "fishing", "快照 game_type=fishing")
	_check(int(pk.snap.get("bet_min", 0)) >= 1 and int(pk.snap.get("bet_max", 0)) >= 100,
			"betting 快照带 bet_min/bet_max（下注面板口径）")

	# ---- 弃自动局重开（生产壳路径不传 seed）----
	net.send("game_abandon", {})
	net.send("game_start", {"game_type": "fishing"})
	if not await _wait_until(
			func() -> bool: return _phase() == "betting" and not pk.busy,
			20.0, "弃自动局 + 重开 → betting"):
		quit(1)
		return

	# ---- 真点等价下注：点 100 筹码 → 确认开局 ----
	pk._on_chip(100, pk.chip_wrappers[2]["chip"])
	_check(pk.pending_bet == 100, "点选 100 筹码 → pending_bet=100")
	pk._on_confirm_bet()
	if not await _await_rod_ready("下注 → 她选区完成进 rod", 30.0):
		quit(1)
		return
	_check(int(pk.snap.get("bet", 0)) == 100, "下注生效（payload bet=100）")
	_check(bool(pk.snap.get("fallback_used", false)),
			"她选区 fallback_used=true（无 LLM key 兜底不卡局）")
	var wish: Dictionary = pk.snap.get("wish", {}) \
			if pk.snap.get("wish", {}) is Dictionary else {}
	_check(not wish.is_empty() and str(wish.get("name", "")) != "",
			"心愿鱼已点名（wish.name=%s）" % str(wish.get("name")))
	_check(str(pk.wish_name_lbl.text) == str(wish.get("name", "")),
			"心愿鱼位渲染（wish_name_lbl 跟随快照）")
	_check(str(pk.phase_pill_lbl.text).contains("1"),
			"阶段 pill 渲染第 1 回合（%s）" % str(pk.phase_pill_lbl.text))

	# ---- 五回合：R1 不提竿（自动补发空竿）；R2~R5 真咬提竿+遛鱼入护 ----
	var zones := ["shallow", "reed", "shallow", "deep", "shallow"]
	for r in range(1, 6):
		# 湖面直操作路径实测矩阵：R1/R2/R4 cast 点水；提竿全走点水（提竿钮已去，
		# 湖面=唯一一级操作面）；R2 湖面按住收线
		var cast_via := "water" if r in [1, 2, 4] else "card"
		var reel_via := "water" if r == 2 else "pad"
		if not await _play_round(r, zones[r - 1], r > 1, cast_via, reel_via):
			quit(1)
			return

	# ---- settled：终局条 + 总分对账 ----
	var oc := str(pk.snap.get("outcome", ""))
	_check(oc in ["win", "lose", "draw"], "settled outcome=%s（push→draw 口径）" % oc)
	var my := int(pk.snap.get("my_total", 0))
	var her := int(pk.snap.get("her_total", 0))
	var hist: Array = pk.snap.get("history", []) \
			if pk.snap.get("history", []) is Array else []
	var my_sum := 0
	var her_sum := 0
	for h: Dictionary in hist:
		my_sum += int(h.get("my", 0))
		her_sum += int(h.get("her", 0))
	_check(my == my_sum and her == her_sum,
			"总分对账 %d:%d = Σhistory %d:%d" % [my, her, my_sum, her_sum])
	_check((my > her and oc == "win") or (my < her and oc == "lose")
			or (my == her and oc == "draw"), "比分与 outcome 一致（%d:%d → %s）" % [my, her, oc])
	_check(int(pk.snap.get("round_no", 0)) == 5 and hist.size() == 5, "五竿打满（round_no=5）")
	_check(pk.settled_group.visible, "终局结算条上屏")
	_check(str(pk.settled_amt.text).begins_with("+") or str(pk.settled_amt.text).begins_with("-")
			or str(pk.settled_amt.text) == "+0", "终局金额渲染（%s）" % str(pk.settled_amt.text))
	_check(pk.track.hist.size() == 5, "五竿计分板五格点亮")
	_check(net.last_balance >= 0, "余额推送链路活（net.last_balance=%d）" % net.last_balance)

	# ---- 玩法浮层（共享 game_rules 通道）开/关 ----
	pk._toggle_rules()
	_check(pk.rules_overlay != null and is_instance_valid(pk.rules_overlay),
			"玩法浮层打开（RulesOverlay fishing 段）")
	pk._toggle_rules()
	_check(pk.rules_overlay == null, "玩法浮层关闭（toggle 复开复关）")

	# ---- 残局 Gate（_test_stale_gate.gd 同款离线喂入：别桌残局占单例 shape）----
	pk._on_state({
		"active": true, "game": "pachinko", "game_type": "pachinko",
		"phase": "player_turn", "balance": 1234, "session_id": 72,
	})
	await process_frame
	await process_frame
	_check(pk.abandon_btn.visible, "残局 Gate：放弃出口可见（别桌残局占单例）")
	_check(str(pk.hint_label.text).contains("残局") and str(pk.hint_label.text).contains("放弃"),
			"残局 Gate：文案含「残局/放弃」（%s）" % str(pk.hint_label.text))
	_check(str(pk.balance_label.text).contains("234"),
			"残局 Gate：余额标签跟随外来快照（%s）" % str(pk.balance_label.text))

	# ---- 离桌回大厅（settled 组「回大厅」按钮 handler）----
	pk._go_lobby()
	_check(not pk.visible and main.lobby.visible,
			"离桌回大厅（lobby 可见、fishing 隐藏）")

	if fails == 0:
		print("FISHING_LIVE_ALL_PASS")
	print("===== FISHING LIVE 场景驱动：%s =====" % ("全部通过" if fails == 0 else "%d 失败" % fails))
	quit(1 if fails > 0 else 0)
