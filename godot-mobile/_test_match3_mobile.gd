extends Control
## G4 消除战斗竖屏（godot-mobile 720×1280）无头自测。
## 范式照 _test_dice_mobile.gd：不连后端，直接构造场景并喂三态快照，
## 断言布局不溢出、双盘等大、命中区达标、三态可达。harness 不加 --quit-after N
## （会掐断协程导致假失败）；断言写完即 quit。

const Match3 := preload("res://scripts/match3.gd")
const Match3Layout := preload("res://scripts/layout/match3_layout.gd")

const VP := Vector2(720, 1280)
const SAFE_LEFT := 16.0
const SAFE_RIGHT := 704.0
const THUMB_Y := VP.y / 3.0

var m3: Control
var _fails: Array[String] = []
var _pass := 0


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	call_deferred("_run")


func _run() -> void:
	var win := get_window()
	win.size = VP
	await get_tree().process_frame
	await get_tree().process_frame

	m3 = Match3.new()
	add_child(m3)
	await get_tree().process_frame
	await get_tree().process_frame

	# ---- 1. 双盘存在、等大正方形、落在 720×1280 内、格边长达标 ----
	for side in ["you", "foe"]:
		var b: Control = m3.boards.get(side)
		if b == null:
			_fail("boards[%s] 未构造" % side)
			continue
		_check(b.size.x >= 300.0, "boards[%s] 宽 %.0f ≥ 300" % [side, b.size.x])
		_check(b.size.y >= 300.0, "boards[%s] 高 %.0f ≥ 300" % [side, b.size.y])
		_check(absf(b.size.x - b.size.y) <= 2.0,
			"boards[%s] 等大正方形 %.0f×%.0f" % [side, b.size.x, b.size.y])
		_check(_inside_viewport(b), "boards[%s] 不越出视口" % side)
		_check(b.cell >= 30.0, "boards[%s] 格边长 %.1f ≥ 30" % [side, b.cell])

	# ---- 2. 身份卡 + layout 注册顶层块全部落在 720×1280 内 ----
	for side in ["foe", "you"]:
		_check(_inside_viewport(m3.hud_panels[side], 2.0), "身份卡 %s 在视口内" % side)
	for key in ["center_card", "controls"]:
		var r := UIKit.rect(Match3Layout.RECTS, key)
		_check(r.position.x >= SAFE_LEFT - 1.0 and r.end.x <= SAFE_RIGHT + 1.0
			and r.end.y <= VP.y + 1.0,
			"layout 块 %s 落安全区 %s" % [key, r])
	for key in ["board_her", "board_me", "idcard_her", "idcard_me", "bubble_her", "combo"]:
		var r := UIKit.rect(Match3Layout.RECTS, key)
		_check(r.position.x >= SAFE_LEFT - 1.0 and r.end.x <= SAFE_RIGHT + 1.0,
			"layout 块 %s 右界 ≤704 %s" % [key, r])

	# ---- 2b. 可见控件无横向/纵向溢出（隐藏的抽屉/规则层不参与） ----
	_walk_bounds(m3)

	# ---- 3. 开局前（下注态） ----
	m3._on_state(_snap("betting"))
	await get_tree().process_frame
	_check(m3.bet_group.visible, "下注态：筹码组可见")
	_check(m3.deal_btn.visible, "下注态：开局钮可见")
	_check(m3.turn_group.visible == false, "下注态：行动组隐藏")
	_check(m3.settled_group.visible == false, "下注态：结算组隐藏")
	_check("下注" in m3.phase_label.text, "下注态阶段文案：%s" % m3.phase_label.text)
	_check("1,240" in m3.balance_label.text, "余额标签：%s" % m3.balance_label.text)

	# ---- 4. 中局（玩家回合） ----
	m3._on_state(_snap("player_turn"))
	await get_tree().process_frame
	_check(m3.turn_group.visible, "玩家回合：行动组可见")
	_check(m3.bet_group.visible == false, "玩家回合：筹码组隐藏")
	_check(m3.swap_cap.text == "×2", "交换次数标注：%s" % m3.swap_cap.text)
	_check("你的回合" in m3.phase_label.text, "中局阶段文案：%s" % m3.phase_label.text)
	# 命中路径：盘心落点必须解析到合法格（0..63）
	var by: Control = m3.boards["you"]
	var idx: int = by.idx_at(by.size * 0.5)
	_check(idx >= 0 and idx < 64, "盘心命中格 idx=%d ∈ [0,64]" % idx)
	_check(by.size.x >= 48.0 and by.size.y >= 48.0, "你的盘命中区 ≥48px")
	# 主操作同屏 ≤3；回合主钮落拇指可达区
	var turn_btns: Array = [m3.ult_btn]
	var main_visible := 0
	for b in turn_btns:
		if b != null and b.visible:
			main_visible += 1
			_check(_center_y(b) >= THUMB_Y, "主钮 %s 中心 y=%.0f ≥ 拇指线" % [b.text, _center_y(b)])
	_check(main_visible <= 3, "回合主操作 ≤3（实 %d）" % main_visible)

	# ---- 4a. 渲染后全局矩形对账（量 get_global_rect()，不量 layout 常量）----
	var bF: Rect2 = m3.boards["foe"].get_global_rect()
	var bY: Rect2 = m3.boards["you"].get_global_rect()
	var hF: Rect2 = m3.hud_panels["foe"].get_global_rect()
	var hY: Rect2 = m3.hud_panels["you"].get_global_rect()
	var midR: Rect2 = m3.mid_box.get_global_rect()
	_check(bF.intersection(hF).get_area() <= 1.0, "她卡与上盘全局矩形不相交")
	_check(bY.intersection(hY).get_area() <= 1.0, "我卡与下盘全局矩形不相交")
	_check(bF.intersection(midR).get_area() <= 1.0, "中央细条与上盘不相交")
	_check(bY.intersection(midR).get_area() <= 1.0, "中央细条与下盘不相交")
	_check(_gap_ok(hF.end.y, bF.position.y), "她卡底 → 上盘顶 间距 ∈[8,44]")
	_check(_gap_ok(bF.end.y, midR.position.y), "上盘底 → 中条顶 间距 ∈[8,44]")
	_check(_gap_ok(midR.end.y, bY.position.y), "中条底 → 下盘顶 间距 ∈[8,44]")
	_check(_gap_ok(bY.end.y, hY.position.y), "下盘底 → 我卡顶 间距 ∈[8,44]")
	for r in [hF, bF, midR, bY, hY]:
		_check(r.position.x >= SAFE_LEFT - 1.0 and r.end.x <= SAFE_RIGHT + 1.0
			and r.position.y >= 47.0 and r.end.y <= 1233.0,
			"块落安全区 %s" % r)

	# ---- 4a2. ID 卡内容不被裁：每个子节点全局矩形 ⊆ 卡矩形 ----
	for side in ["foe", "you"]:
		var card: Control = m3.hud_panels[side]
		var card_r: Rect2 = card.get_global_rect()
		var m := _card_margin(card, side, card_r)
		_check(m >= 0.0, "%s 卡子节点全部落在卡内（最小 margin %.1f）" % [side, m])

	# ---- 4c. 徽标/数值文案无未替换占位符；HP 数值与盾徽标不相交 ----
	var bad_texts: Array[String] = []
	_collect_placeholders(m3, bad_texts)
	_check(bad_texts.is_empty(), "徽标/标签文案无占位符残留: " + str(bad_texts))
	for side in ["you", "foe"]:
		var bar = m3.hp_bars[side]
		if bar.shv.visible:
			var num_r: Rect2 = bar.num_label.get_global_rect()
			var pill_r: Rect2 = bar.shv.get_global_rect()
			var inter: Rect2 = num_r.intersection(pill_r)
			_check(inter.get_area() <= 1.0 and pill_r.end.x <= num_r.position.x + 1.0,
				"%s HP 数值矩形与盾徽标矩形不相交（pill 右 %.1f ≤ 数值左 %.1f，area=%.1f）"
				% [side, pill_r.end.x, num_r.position.x, inter.get_area()])

	# ---- 4b. 点选两段式（与拖拽等效的第二条交换路径） ----
	_check(m3._is_adjacent(0, 1), "0 与 1 相邻")
	_check(not m3._is_adjacent(0, 9), "0 与 9 不相邻")
	m3._tap_pick(0)
	_check(m3._tap_idx == 0, "点选：第一颗 #0 落槽 _tap_idx=0")
	var triggered: bool = m3._tap_pick(1)
	_check(triggered, "点选：相邻第二颗触发交换")
	_check(m3._tap_idx == -1, "点选：交换后清空选中")
	m3._tap_pick(2)
	_check(m3._tap_idx == 2, "点选：非相邻第二颗改选 #2")
	m3._tap_pick(2)
	_check(m3._tap_idx == -1, "点选：再点同格取消选中")

	# ---- 5. 结算态 ----
	m3._on_state(_snap("settled"))
	await get_tree().process_frame
	_check(m3.settled_group.visible, "结算态：结算组可见")
	_check("结束" in m3.phase_label.text, "结算阶段文案：%s" % m3.phase_label.text)
	# 结算横幅移出棋盘：不与任何棋盘热区相交
	if m3.banner.visible:
		var br: Rect2 = m3.banner.get_global_rect()
		for side in ["you", "foe"]:
			var b: Control = m3.boards[side]
			var brd: Rect2 = b.get_global_rect()
			_check(not br.intersects(brd), "结算横幅不压 %s 棋盘热区" % side)
	else:
		_fail("结算态横幅应可见")

	# ---- 汇总退出 ----
	var total := _pass + _fails.size()
	print("MATCH3-PORT PASS=%d FAIL=%d" % [_pass, _fails.size()])
	for f in _fails:
		print("  FAIL: ", f)
	get_tree().quit(0 if _fails.is_empty() else 1)


func _snap(phase: String) -> Dictionary:
	var board := "a".repeat(64)
	var s := {
		"game_type": "match3", "phase": phase, "round": 1, "session_id": 1,
		"balance": 1240, "bet": 0, "bet_min": 10, "bet_max": 500, "active": true,
		"boards": {"you": board, "foe": board},
		"locked": {"you": [], "foe": []},
		"you": {"hp": 250, "hp_max": 250, "shield": 0, "shield_max": 30,
			"energy": 1, "energy_max": 6, "atk_bonus": 0, "item": "", "swaps_left": 2},
		"foe": {"hp": 460, "hp_max": 460, "shield": 0, "shield_max": 30,
			"energy": 0, "energy_max": 6, "atk_bonus": 0, "item": "", "swaps_left": 1},
		"env": [], "last_resolve": null, "result": null, "summary": "",
	}
	if phase == "player_turn":
		s["env"] = [{"type": "heal", "factor": 2.0, "turns": 3}]
		s["you"]["shield"] = 30
	if phase == "settled":
		s["bet"] = 100
		s["result"] = "win"
		s["summary"] = "你以 HP 优势获胜"
	return s


## 递归校验卡内每个可见子节点矩形 ⊆ 卡矩形；返回子节点相对卡边的最小 margin。
func _card_margin(root: Control, tag: String, cr: Rect2) -> float:
	var m := 1.0e9
	for c in root.get_children():
		if c is Control:
			var r: Rect2 = c.get_global_rect()
			if r.size.x > 4.0 and r.size.y > 4.0:
				var inter: Rect2 = cr.intersection(r)
				if inter.get_area() < r.get_area() - 0.5:
					_fail("%s 卡子节点 %s 越出卡矩形 child=%s card=%s" % [tag, c.name, r, cr])
				var left_m := r.position.x - cr.position.x
				var right_m := cr.end.x - r.end.x
				var top_m := r.position.y - cr.position.y
				var bottom_m := cr.end.y - r.end.y
				m = minf(m, minf(minf(left_m, right_m), minf(top_m, bottom_m)))
		m = minf(m, _card_margin(c, tag, cr))
	return m


func _collect_placeholders(n: Node, out: Array[String]) -> void:
	for c in n.get_children():
		if c is Label:
			var t: String = c.text
			if "%s" in t or "%d" in t or "{}" in t or "{0}" in t:
				out.append(t)
		_collect_placeholders(c, out)


func _center_y(c: Control) -> float:
	return c.global_position.y + c.size.y * 0.5


func _gap_ok(after: float, before: float) -> bool:
	var g := before - after
	return g >= 8.0 and g <= 44.0


func _inside_viewport(c: Control, tol := 2.0) -> bool:
	var g := c.global_position
	var end := g + c.size
	return g.x >= -tol and g.y >= -tol \
		and end.x <= VP.x + tol and end.y <= VP.y + tol


func _walk_bounds(n: Node) -> void:
	for c in n.get_children():
		if c is Control and c.is_visible_in_tree():
			if not _inside_viewport(c, 2.0):
				_fail("控件越界 %s global=%s size=%s" % [c.name, c.global_position, c.size])
		_walk_bounds(c)


func _check(cond: bool, label: String) -> void:
	if cond:
		_pass += 1
		print("  PASS: ", label)
	else:
		_fail(label)


func _fail(label: String) -> void:
	_fails.append(label)
