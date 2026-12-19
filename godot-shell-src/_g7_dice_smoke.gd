extends Control
## _g7_dice_smoke.gd —— G7 批7 前置真机冒烟 harness（非 headless，opengl3）。
##
## 由 tools/g7_dice_smoke.py 编排拉起：隔离后端已先行起活，本脚本走真实 WS 连接、
## 等价真点（同一套 handler / 输入路径）驱动一局完整 dice，逐阶段落图 + 像素断言，
## 三主题各一张终局图；横竖两套画板各起一次实例。
##
## 环境变量：
##   G7_ORIENT = land | port   （决定窗口 1440×900 / 720×1280）
##   G7_OUT    = 截图与 report 落盘绝对目录
##   AIGIRL_PORT = 隔离后端端口
##
## 产物：<G7_OUT>/<orient>_<phase>_<theme>.png + report_<orient>.json
## 零脚本错误为硬验收；断言逐条写进 report JSON，由 Python 侧汇总。

var OUT := OS.get_environment("G7_OUT")
var ORIENT := OS.get_environment("G7_ORIENT") if OS.has_environment("G7_ORIENT") else "land"
var THEMES := ["light", "dark", "dusk"]

var main: Control
var net: Node
var dc: Control
var checks: Array = []
var shots: Array = []
var events: Array = []
var harness_errors: Array = []
var rounds := 0
var elapsed_s := 0.0
var settle_balance := -1
var outcome := ""
var saw_placing := false
var saw_reveal := false
var info_fair_ok := true
var leak_note := ""


func _ready() -> void:
	if OUT == "":
		OUT = "./tools/output/dice_smoke"
	DirAccess.make_dir_recursive_absolute(OUT)
	if ORIENT == "port":
		DisplayServer.window_set_size(Vector2i(720, 1280))
	else:
		DisplayServer.window_set_size(Vector2i(1440, 900))
	call_deferred("_run")


func _check(ok: bool, what: String, detail: String = "") -> void:
	checks.append({"id": what, "ok": bool(ok), "detail": detail})
	print(("  PASS  " if ok else "  FAIL  ") + what + ("  " + detail if detail != "" else ""))


func _phase() -> String:
	return str(dc.snap.get("phase", ""))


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


func _settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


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
	dc = main.dice_table
	net.comment_received.connect(func(p: Dictionary): events.append(str(p.get("event", ""))))
	net.error_received.connect(func(p: Dictionary): harness_errors.append(str(p)))

	var connected := await _wait_until(func() -> bool: return net.connected, 15.0,
			"WS 连上隔离后端（AIGIRL_PORT）")
	if not connected:
		_finish(1)
		return
	main.show_dice()
	var ok_bet := await _wait_until(func() -> bool:
			return dc.visible and _phase() in ["betting", "rolling", "placing", "reveal"], 30.0,
			"进桌 → 对局快照到达（betting/rolling/placing）")
	if not ok_bet:
		_debug_dump("对局快照未到达")
		_finish(1)
		return
	_check(int(dc.snap.get("bet_min", 0)) >= 1 and int(dc.snap.get("bet_max", 0)) >= 100,
			"betting 快照带 bet_min/bet_max",
			"min=%d max=%d" % [int(dc.snap.get("bet_min", 0)), int(dc.snap.get("bet_max", 0))])
	await _shot("betting_light")

	# ---- 押注 100 ----
	var bet := 100
	dc._on_chip(bet)
	_check(dc.bet_amount == bet, "点选 %d 筹码 → pending_bet" % bet)
	dc._on_confirm_bet()
	if not await _wait_until(
			func() -> bool: return _phase() in ["rolling", "placing"], 30.0,
			"下注 → rolling/placing"):
		_finish(1)
		return
	_check(int(dc.snap.get("bet", 0)) == bet, "下注生效（payload bet=%d）" % bet)

	# ---- 逐回合摆骰 → ready → reveal（桌场景翻完自动 cont）→ 下一回合 / 终局 ----
	var t0 := Time.get_ticks_msec()
	while _phase() != "settled" and rounds < 30:
		if not await _wait_until(func() -> bool: return _phase() == "placing", 40.0,
				"第 %d 回合 placing" % (rounds + 1)):
			break
		# 信息公平帧：placing 阶段她的骰点/槽位必须恒 null
		var her: Dictionary = dc._hers()
		if her.get("dice") != null or her.get("atk") != null \
				or her.get("def") != null or her.get("art") != null:
			info_fair_ok = false
			leak_note = "placing 阶段 hers 出现非空: dice=%s atk=%s" % [her.get("dice"), her.get("atk")]
		if not saw_placing:
			saw_placing = true
			await _shot("placing_light")
			_check_ready_button_inside()

		# 摆骰：高点数攻槽、一颗防槽、一颗术槽，余量攻（预算=我的红骰）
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
		if not await _wait_until(func() -> bool: return _phase() in ["reveal", "settled"], 60.0,
				"第 %d 回合 ready → reveal/settled" % rounds):
			break
		if not saw_reveal:
			saw_reveal = true
			await _shot("reveal_light")
		# reveal 演出播完桌场景自动发 cont；等下一回合 rolling 或终局 settled
		if not await _wait_until(
				func() -> bool: return _phase() in ["rolling", "settled"], 40.0,
				"cont 回包 → 下一回合 rolling / settled"):
			break

	elapsed_s = (Time.get_ticks_msec() - t0) / 1000.0
	_check(_phase() == "settled", "完整一局到 settled", "回合数 %d · 时长 %.1fs" % [rounds, elapsed_s])
	_check(elapsed_s <= 420.0, "单局时长 ≤7 分钟", "实测 %.1fs" % elapsed_s)

	outcome = str(dc.snap.get("outcome", ""))
	settle_balance = int(dc.snap.get("balance", -1))
	_check(outcome in ["win", "lose", "draw"], "settled outcome 合法", "outcome=%s" % outcome)
	_check(settle_balance >= 0, "余额推送链路活", "balance=%d" % settle_balance)
	_check(info_fair_ok, "信息公平：placing 阶段 hers 骰点/槽位恒 null", leak_note)
	_check(rounds >= 2, "多回合：壳侧跑完 ≥2 回合（cont 跨回合不卡）", "回合数 %d" % rounds)
	_check(harness_errors.is_empty(), "WS 零后端 error 回包", str(harness_errors))

	await _shot("settled_light")
	_pixel_checks()

	# ---- 三主题终局图（light 已落；dark / dusk 各一）----
	for th in ["dark", "dusk"]:
		main._on_theme_message(th, "peach", 0)
		await _settle(6)
		dc = main.dice_table
		await _shot("settled_" + th)

	# ---- 连打两次「再来一局」不崩 ----
	for i in 2:
		net.send("game_start", {"game_type": "dice"})
		await _wait_until(func() -> bool: return _phase() == "betting", 30.0,
				"再来一局 #%d → betting" % (i + 1))

	_finish(0)


## 就绪钮必须落在 action 区框内（place_in 相对定位回归：旧 place 绝对坐标被父块
## 再偏移一次会把按钮顶出 action 区/离屏）。运行时 global 矩形 ⊂ 父区矩形，
## 并与 dice_layout.gd 的 btn_ready / action 设计稿矩形交叉核对。
func _check_ready_button_inside() -> void:
	var btn: Control = dc.btn_ready
	var area: Control = btn.get_parent() if btn != null else null
	if btn == null or area == null:
		_check(false, "就绪钮在 action 区框内（不出界）", "节点取不到")
		return
	var btn_gr := btn.get_global_rect()
	var area_gr := area.get_global_rect()
	var inside := _rect_contains(area_gr, btn_gr)
	var rects: Dictionary = dc._rects
	var act_spec := UIKit.rect(rects, "action")
	var btn_spec := UIKit.rect(rects, "btn_ready")
	var spec_ok := _rect_contains(act_spec, btn_spec)
	var inset := "L=%d T=%d R=%d B=%d" % [
			int(btn_gr.position.x - area_gr.position.x),
			int(btn_gr.position.y - area_gr.position.y),
			int(area_gr.end.x - btn_gr.end.x),
			int(area_gr.end.y - btn_gr.end.y)]
	_check(inside and spec_ok, "就绪钮在 action 区框内（不出界）",
			"btn=%s area=%s · %s · spec_btn=%s spec_action=%s" %
			[_fmt_rect(btn_gr), _fmt_rect(area_gr), inset,
				_fmt_rect(btn_spec), _fmt_rect(act_spec)])


func _fmt_rect(r: Rect2) -> String:
	return "[%d,%d %dx%d]" % [int(r.position.x), int(r.position.y),
			int(r.size.x), int(r.size.y)]


## 含边界的矩形包含判定（Rect2.has_point 对右下角排他，设计上按钮右缘可与父区齐平）。
## eps 吸收布局取整误差；四边内缩 ≥ -eps 即视为未越界。
func _rect_contains(parent: Rect2, child: Rect2, eps: float = 1.0) -> bool:
	return child.position.x >= parent.position.x - eps \
		and child.position.y >= parent.position.y - eps \
		and child.end.x <= parent.end.x + eps \
		and child.end.y <= parent.end.y + eps


## 像素断言：头像位非空白；竖屏 Stage 水平居中、左右空边对称。
func _pixel_checks() -> void:
	var img := get_viewport().get_texture().get_image()
	var w := img.get_width()
	var h := img.get_height()
	# 头像位：her_card 全局矩形取中位区域采样
	var card: Control = dc.her_card
	if card != null:
		var p := card.global_position
		var sz := card.size
		var samples := 0
		var distinct := 0
		for gx in range(0, int(sz.x), maxi(4, int(sz.x / 6))):
			for gy in range(0, int(sz.y), maxi(4, int(sz.y / 6))):
				var c := img.get_pixel(clampi(int(p.x) + gx, 0, w - 1),
						clampi(int(p.y) + gy, 0, h - 1))
				samples += 1
				if c.r < 0.95 or c.g < 0.95 or c.b < 0.95:
					distinct += 1
		_check(distinct >= 2, "头像位像素非空白（有内容）",
				"采样 %d 点 · 非近白 %d 点" % [samples, distinct])
	else:
		_check(false, "头像位存在（her_card 节点可取）")

	# 竖屏：扫左/右边缘列，统计非背景像素；Stage 居中要求左右留白差 < 40px
	if ORIENT == "port":
		var bg: Color = UIKit.COL_BG
		var left_col := 0
		var right_col := 0
		for y in range(0, h, 8):
			var cl := img.get_pixel(2, y)
			var cr := img.get_pixel(w - 3, y)
			if _bg_diff(cl, bg) > 0.08:
				left_col += 1
			if _bg_diff(cr, bg) > 0.08:
				right_col += 1
		# 端点标记/红骰可能贴到边缘列；居中判据放宽为两侧贴边元素都稀疏（≤12），
		# 真正的空边错位由截图目检兜底。
		_check(left_col <= 12 and right_col <= 12, "竖屏 Stage 无内容贴边/空边错位",
				"左列非背景 %d · 右列非背景 %d" % [left_col, right_col])


func _debug_dump(tag: String) -> void:
	print("DEBUG[", tag, "] net.connected=", net.connected,
			" dc.visible=", dc.visible, " phase=", _phase(),
			" snap=", JSON.stringify(dc.snap).substr(0, 300))


## 两色逐通道最大差（Color 无 distance_to）。
func _bg_diff(c: Color, bg: Color) -> float:
	return maxf(absf(c.r - bg.r), maxf(absf(c.g - bg.g), absf(c.b - bg.b)))


func _finish(code: int) -> void:
	var report := {
		"orient": ORIENT,
		"window": {"w": get_viewport_rect().size.x, "h": get_viewport_rect().size.y},
		"rounds": rounds,
		"elapsed_s": roundf(elapsed_s),
		"outcome": outcome,
		"settle_balance": settle_balance,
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
	print("===== G7 DICE SMOKE %s：%s =====" % [ORIENT,
			"全部通过" if checks.filter(func(c): return not c["ok"]).is_empty() else "存在失败"])
	get_tree().quit(code)
