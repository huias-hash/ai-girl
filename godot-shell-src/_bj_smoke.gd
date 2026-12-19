extends Control
## _bj_smoke.gd —— 21点端到端整局冒烟 harness（非 headless，opengl3）。
##
## 由 tools/blackjack_smoke.py 编排拉起：隔离后端已先行起活，本脚本走真实 WS 连接、
## 等价真点（同一套 handler / 上行路径）驱动 ≥2 手完整 blackjack，逐阶段落图，
## 断言 settled / 信息公平 / 结算盖板 / 余额链路 / WS 零 error；横竖两套画板各起一次实例。
##
## 快照口径：结果/余额/相位一律以 Net 推送的 game_state 载荷（last_state）为准，
## 不依赖桌内 snap 的刷新时机；桌实例（bj）只用于触发上行动作与读盖板/牌面视图。
##
## 环境变量：
##   BJ_ORIENT = land | port   （决定窗口 1440×900 / 720×1280）
##   BJ_OUT    = 截图与 report 落盘绝对目录
##   AIGIRL_PORT = 隔离后端端口
##
## 产物：<BJ_OUT>/<orient>_<phase>.png + report_<orient>.json
## 零脚本错误为硬验收；断言逐条写进 report JSON，由 Python 侧汇总。

var OUT := OS.get_environment("BJ_OUT")
var ORIENT := OS.get_environment("BJ_ORIENT") if OS.has_environment("BJ_ORIENT") else "land"

const LEGAL_OUTCOMES := ["player_blackjack", "win", "dealer_bust", "push",
	"player_bust", "lose", "dealer_blackjack"]

var main: Control
var net: Node
var bj: Control
var last_state: Dictionary = {}
var checks: Array = []
var shots: Array = []
var events: Array = []
var harness_errors: Array = []
var games: Array = []
var info_fair_ok := true
var leak_note := ""
var settled_balance := -1
var last_outcome := ""


func _ready() -> void:
	if OUT == "":
		OUT = "./tools/output/blackjack_smoke"
	DirAccess.make_dir_recursive_absolute(OUT)
	if ORIENT == "port":
		DisplayServer.window_set_size(Vector2i(720, 1280))
	else:
		DisplayServer.window_set_size(Vector2i(1440, 900))
	get_window().size = Vector2i(720, 1280) if ORIENT == "port" else Vector2i(1440, 900)
	call_deferred("_run")


func _check(ok: bool, what: String, detail: String = "") -> void:
	checks.append({"id": what, "ok": bool(ok), "detail": detail})
	print(("  PASS  " if ok else "  FAIL  ") + what + ("  " + detail if detail != "" else ""))


func _phase() -> String:
	return str(last_state.get("phase", ""))


func _wait_until(fn: Callable, timeout_s: float, what: String) -> bool:
	var t := 0.0
	while t < timeout_s:
		if fn.call():
			_check(true, what)
			return true
		await get_tree().create_timer(0.25).timeout
		t += 0.25
	_check(false, what, "等待 %.0fs 超时" % timeout_s)
	return false


func _shot(name: String) -> String:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	var path := "%s/%s_%s.png" % [OUT, ORIENT, name]
	img.save_png(path)
	shots.append(path)
	print("shot: ", path)
	return path


func _run() -> void:
	main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	add_child(main)
	net = get_tree().root.get_node("Net")
	bj = main.table
	net.comment_received.connect(func(p: Dictionary): events.append(str(p.get("event", ""))))
	net.error_received.connect(func(p: Dictionary): harness_errors.append(str(p)))
	net.state_received.connect(func(s: Dictionary): last_state = s)

	var connected := await _wait_until(func() -> bool: return net.connected, 15.0,
			"WS 连上隔离后端（AIGIRL_PORT）")
	if not connected:
		_finish(1)
		return
	main.show_blackjack()
	var ok_tab := await _wait_until(func() -> bool:
			return bj.visible and _phase() in ["betting", "player_turn", "dealer_turn", "settled"],
			30.0, "进桌 → 对局快照到达")
	if not ok_tab:
		_debug_dump("对局快照未到达")
		_finish(1)
		return
	_check(int(last_state.get("bet_min", 0)) >= 1 and int(last_state.get("bet_max", 0)) >= 100,
			"betting 快照带 bet_min/bet_max",
			"min=%d max=%d" % [int(last_state.get("bet_min", 0)), int(last_state.get("bet_max", 0))])

	# 进来若是上一手残留的 settled/abandoned（Python WS 打完留下的终态），先开新局回 betting；
	# 空桌无对局壳由宿主自动 game_start，这里只兜底非 betting 终态，避免往 settled 引擎下注被拒。
	if _phase() != "betting":
		bj._on_change()
		await _wait_until(func() -> bool: return _phase() == "betting", 30.0, "开局 → betting")
	await _shot("betting")

	# 手 1：下注 → 发到 settled
	games.append(await _play_hand(1))

	# 再来一局：同注开局 → 手 2
	if _phase() == "settled":
		bj._on_same_bet()
		if await _wait_until(func() -> bool: return _phase() == "betting", 30.0,
				"再来一局 #2 → betting"):
			games.append(await _play_hand(2))

	# ---- 汇总断言 ----
	_check(games.size() >= 2, "壳侧跑完 ≥2 手（再来一局链路不卡）", "手数 %d" % games.size())
	for g in games:
		var oc := str(g.get("outcome", ""))
		_check(oc in LEGAL_OUTCOMES, "settled outcome 合法（手 %d）" % g.get("hand_no", 0),
				"outcome=%s" % oc)
	_check(settled_balance >= 0, "余额推送链路活", "balance=%d" % settled_balance)
	_check(info_fair_ok, "信息公平：翻牌前暗牌只给 hidden、前端不泄点数花色", leak_note)
	_check(harness_errors.is_empty(), "WS 零后端 error 回包", str(harness_errors))

	var max_elapsed := 0.0
	for g in games:
		max_elapsed = maxf(max_elapsed, float(g.get("elapsed_s", 0.0)))
	_check(max_elapsed <= 420.0, "单局时长 ≤7 分钟", "实测 %.1fs" % max_elapsed)

	await _shot("settled")
	_finish(0)


## 打一手完整对局：选筹码 → 发牌 → 按策略要/停牌到 settled。
## 策略：玩家点数 ≤11 要牌，否则停牌（壳侧只验证链路，不追求最优牌）。
func _play_hand(hand_no: int) -> Dictionary:
	var t0 := Time.get_ticks_msec()
	bj._on_clear()   # 局间隔离：清掉上一手残留的 pending_bet / 筹码选中态
	var chip_val := 100
	var chip_view: ChipView = null
	for w: Dictionary in bj.chip_wrappers:
		if int(w.get("value", 0)) == 100:
			chip_view = w["chip"]
			break
	if chip_view == null and not bj.chip_wrappers.is_empty():
		chip_view = bj.chip_wrappers[0]["chip"]
		chip_val = int(bj.chip_wrappers[0].get("value", chip_val))
	if chip_view != null:
		bj._on_chip(chip_val, chip_view)
	_check(bj.pending_bet >= int(last_state.get("bet_min", 10)),
			"点选 %d 筹码 → pending_bet（手 %d）" % [chip_val, hand_no],
			"pending=%d" % bj.pending_bet)
	bj._on_deal()

	await _wait_until(
			func() -> bool: return _phase() in ["player_turn", "settled"], 30.0,
			"手 %d 发牌 → player_turn/settled" % hand_no)
	var actions := 0
	var saw_in_play := false
	var settle_snap: Dictionary = {}
	while _phase() != "settled" and actions < 8:
		var ph := _phase()
		if ph == "player_turn":
			if not saw_in_play:
				saw_in_play = true
				await _shot("in_play")
			_check_fairness()
			# 等桌内忙锁松开再发下一个动作，避免快照未回就被 busy 守卫丢掉。
			await _wait_until(func() -> bool: return not bj.busy, 5.0,
					"手 %d 动作锁松开" % hand_no)
			# 发动作前再校验相位：等待期间快照可能已推进到 dealer_turn/settled，
			# 此时再发 hit/stand 会被后端以 invalid_state 拒绝。
			if _phase() != "player_turn":
				continue
			var total := int(last_state.get("player_total", 0))
			if total <= 11:
				bj._act("hit")
			else:
				bj._act("stand")
			actions += 1
			if not await _wait_until(
					func() -> bool: return _phase() in ["player_turn", "dealer_turn", "settled"],
					40.0, "手 %d 第 %d 个动作回包" % [hand_no, actions]):
				break
		elif ph == "dealer_turn":
			if not await _wait_until(
					func() -> bool: return _phase() == "settled", 60.0,
					"手 %d 庄家回合 → settled" % hand_no):
				break
		else:
			break
		if _phase() == "settled":
			# 立刻深拷结算快照：之后可能有空闲壳/下一局 betting 快照覆盖载荷，
			# 结果与余额以这一刻的 settled 帧为准，避免读到 result=null 的陈旧帧。
			settle_snap = last_state.duplicate(true)

	if settle_snap.is_empty():
		settle_snap = last_state.duplicate(true)

	# 结算盖板横幅（演出结束后由 show_settle 落盖板）
	await _wait_until(func() -> bool: return bj.banner.visible, 10.0,
			"手 %d 结算盖板横幅出现" % hand_no)

	var snap: Dictionary = settle_snap
	var outcome := str(snap.get("result", ""))
	var balance := int(snap.get("balance", -1))
	last_outcome = outcome
	settled_balance = balance
	var elapsed := (Time.get_ticks_msec() - t0) / 1000.0
	return {"hand_no": hand_no, "outcome": outcome, "balance": balance,
		"elapsed_s": roundf(elapsed), "actions": actions}


## 信息公平帧：player_turn 阶段暗牌快照必须是 {"hidden": true}（无 rank/suit），
## 前端对应 CardView 必须 is_hidden 且点数花色留空。
func _check_fairness() -> void:
	var dh: Array = last_state.get("dealer_hand", [])
	if dh.size() < 2:
		return
	var hole: Dictionary = dh[1]
	if not bool(hole.get("hidden", false)):
		info_fair_ok = false
		leak_note = "暗牌快照未隐藏: %s" % JSON.stringify(hole)
		return
	if hole.has("rank") or hole.has("suit"):
		info_fair_ok = false
		leak_note = "暗牌快照泄露点数/花色: %s" % JSON.stringify(hole)
	if bj.d_views.size() >= 2:
		var v: CardView = bj.d_views[1]
		if not v.is_hidden or v.rank != "" or v.suit != "":
			info_fair_ok = false
			leak_note = "前端暗牌泄露: rank=%s suit=%s hidden=%s" % [v.rank, v.suit, v.is_hidden]


func _debug_dump(tag: String) -> void:
	print("DEBUG[", tag, "] net.connected=", net.connected,
			" bj.visible=", bj.visible, " phase=", _phase(),
			" snap=", JSON.stringify(last_state).substr(0, 300))


func _finish(code: int) -> void:
	var report := {
		"orient": ORIENT,
		"window": {"w": get_viewport_rect().size.x, "h": get_viewport_rect().size.y},
		"games": games,
		"games_played": games.size(),
		"elapsed_s": roundf(([0.0] + games.map(func(g): return float(g.get("elapsed_s", 0.0)))).max()),
		"outcome": last_outcome,
		"settle_balance": settled_balance,
		"info_fair_ok": info_fair_ok,
		"events_seen": events,
		"errors_seen": harness_errors,
		"checks": checks,
		"shots": shots,
	}
	var path := "%s/report_%s.json" % [OUT, ORIENT]
	var f := FileAccess.open(path, FileAccess.WRITE)
	f.store_string(JSON.stringify(report, "  "))
	f.close()
	print("REPORT -> ", path)
	print("===== BJ SMOKE %s：%s =====" % [ORIENT,
			"全部通过" if checks.filter(func(c): return not c["ok"]).is_empty() else "存在失败"])
	get_tree().quit(code)
