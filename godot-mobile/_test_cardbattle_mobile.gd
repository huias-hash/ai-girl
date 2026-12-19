extends Control
## G2 卡牌战斗竖屏（godot-mobile 720×1280）无头自测。
## 不连后端，直接构造场景喂三态快照；量化断言：
## 右界 ≤704（720-16 安全区）、三态可达、主操作 ≤3、热区 ≥48、相邻不重叠、
## 主操作中心 y ≥ 1280/3（拇指可达）、两步点选隔离（点 N 只选中 N）、stage 1:1 强制 portrait。
## harness 不加 --quit-after N（会掐断协程致假失败）；断言写完即 quit。

const CB := preload("res://scripts/cardbattle.gd")
const CBLayout := preload("res://scripts/layout/cardbattle_layout.gd")

const VP := Vector2(720, 1280)
const SAFE_LEFT := 16.0
const SAFE_RIGHT := 704.0
const THUMB_Y := VP.y / 3.0   # 426.7：主操作中心须落拇指可达弧内

var cb: Control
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

	cb = CB.new()
	add_child(cb)
	await get_tree().process_frame
	await get_tree().process_frame

	# ---- 1. layout 注册块：内容块落安全区 16..704；满宽条豁免 ----
	for key in ["idcard_her", "bubble_her", "hand_her", "deck_her",
			"center_field", "hand_me", "idcard_me", "controls", "main_row", "hint_band"]:
		var r := UIKit.rect(CBLayout.RECTS, key)
		_check(r.position.x >= SAFE_LEFT - 1.0 and r.end.x <= SAFE_RIGHT + 1.0
			and r.position.y >= -1.0 and r.end.y <= VP.y + 1.0,
			"layout 块 %s 落安全区 %s" % [key, r])

	# ---- 1a. 竖屏强制：stage 1:1、零平移 ----
	_check(cb._stage.scale == Vector2.ONE, "stage 无等比缩放（scale=ONE）")
	_check(cb._stage.position == Vector2.ZERO, "stage 不平移（position=ZERO）")

	# ---- 1c. 可见控件不越出 720 视口（隐藏抽屉/规则层不参与） ----
	_walk_bounds(cb)

	# ---- 1d. 禁用态可读性：on_felt 半透黑底 + 55% 白字，对比度 ≥3:1 ----
	var db := LuxButton.new("ink", "禁用", "")
	db.disabled = true
	add_child(db)
	var pal: Dictionary = db._pal()
	_check(pal.txt == Color(1, 1, 1, 0.55), "禁用态文字 55%% 白（%s）" % pal.txt)
	_check(absf(pal.bg.a - 0.35) < 0.01 and pal.bg.r == 0.0 and pal.bg.g == 0.0 and pal.bg.b == 0.0,
		"禁用态底 on_felt rgba(0,0,0,.35)（%s）" % pal.bg)
	var cr := _contrast(Color(1, 1, 1, 0.55), Color(0, 0, 0, 1))
	_check(cr >= 3.0, "禁用态文字/底对比度 %.2f ≥ 3:1" % cr)
	db.queue_free()

	# ---- 2. 下注态 ----
	cb._on_state(_snap("betting"))
	await get_tree().process_frame
	_check(cb.bet_group.visible, "下注态：筹码组可见")
	_check(cb.deal_btn.visible, "下注态：确认开局钮可见（底部 CTA）")
	_check(cb.act_group.visible == false, "下注态：技能/行动组隐藏")
	_check(cb.main_group.visible == false, "下注态：主行动组隐藏")
	_check(cb.settled_group.visible == false, "下注态：结算组隐藏")
	_check(cb.deal_btn.size.y >= 48.0 and cb.deal_btn.size.x >= 48.0,
		"开局钮命中区 ≥48px（%s）" % cb.deal_btn.size)
	_check(_center_y(cb.deal_btn) >= THUMB_Y,
		"开局钮中心 y=%.0f ≥ 拇指线 %.0f" % [_center_y(cb.deal_btn), THUMB_Y])

	# ---- 3. 玩家回合（7 张手牌压测横向溢出 / 缩排 / 热区隔离） ----
	cb._on_state(_snap("player_turn"))
	await get_tree().process_frame
	_check(cb.act_group.visible, "玩家回合：技能组可见")
	_check(cb.main_group.visible, "玩家回合：主行动组可见")
	_check(cb.card_views.size() == 7, "7 张手牌全部渲染（实渲染 %d）" % cb.card_views.size())
	# 外层命中盒（不是内层缩放视觉牌）整体不越界；7 张总宽 ≤688 并居中
	var area_r: Rect2 = cb.you_hand_area.get_global_rect()
	_check(area_r.end.x <= SAFE_RIGHT + 1.0, "手牌外层容器右界 %.1f ≤ 704" % area_r.end.x)
	var prev_end := -1.0
	var first_x := -1.0
	var last_end := -1.0
	for i in cb.card_views.size():
		var hit: Control = cb.card_views[i]
		var hr: Rect2 = hit.get_global_rect()
		var g := hr.position
		var end := hr.end
		_check(end.x <= SAFE_RIGHT + 1.0, "手牌 #%d 外层盒右界 %.1f ≤ 704" % [i, end.x])
		_check(g.x >= SAFE_LEFT - 1.0, "手牌 #%d 外层盒左界 %.1f ≥ 16" % [i, g.x])
		_check(hr.size.x >= 48.0 and hr.size.y >= 48.0,
			"手牌 #%d 热区 %.0f×%.0f ≥48" % [i, hr.size.x, hr.size.y])
		if i > 0:
			_check(g.x >= prev_end - 1.0, "手牌 #%d 与上一张不重叠（左 %.1f ≥ 右 %.1f）" % [i, g.x, prev_end])
		prev_end = end.x
		if i == 0:
			first_x = g.x
		last_end = end.x
	var total_w := last_end - first_x
	_check(total_w <= 688.0 + 1.0, "7 张手牌总宽 %.1f ≤ 688" % total_w)
	_check(absf((first_x + last_end) * 0.5 - 360.0) <= 2.0,
		"手牌整排水平居中（中心 x=%.1f）" % ((first_x + last_end) * 0.5))
	# ---- 3a. 渲染后全局矩形对账（量 get_global_rect()，不量 layout 常量）----
	var hand_r: Rect2 = cb.you_hand_area.get_global_rect()
	var me_r: Rect2 = cb.my_card.get_global_rect()
	var act_r: Rect2 = cb.action_bar.get_global_rect()
	var hint_r: Rect2 = cb.mid_hint.get_global_rect()
	var main_r: Rect2 = cb.main_bar.get_global_rect()
	_check(hand_r.intersection(me_r).get_area() <= 1.0, "手牌块与我卡全局矩形不相交")
	_check(me_r.intersection(act_r).get_area() <= 1.0, "我卡与技能区全局矩形不相交")
	_check(main_r.intersection(act_r).get_area() <= 1.0, "技能区与主行全局矩形不相交")
	_check(me_r.position.y - hand_r.end.y >= 8.0,
		"手牌底 %.0f → 我卡顶 %.0f 间距 ≥8" % [hand_r.end.y, me_r.position.y])
	_check(me_r.position.y - hand_r.end.y <= 44.0,
		"手牌底 → 我卡顶 间距 ≤44（%.0f）" % (me_r.position.y - hand_r.end.y))
	_check(act_r.position.y - me_r.end.y >= 8.0,
		"我卡底 %.0f → 技能顶 %.0f 间距 ≥8" % [me_r.end.y, act_r.position.y])
	_check(act_r.position.y - me_r.end.y <= 44.0,
		"我卡底 → 技能顶 间距 ≤44（%.0f）" % (act_r.position.y - me_r.end.y))
	_check(hint_r.position.y - act_r.end.y >= 8.0 and hint_r.position.y - act_r.end.y <= 44.0,
		"技能底 → 提示带 间距 ∈[8,44]（%.0f）" % (hint_r.position.y - act_r.end.y))
	_check(main_r.position.y - hint_r.end.y >= 8.0 and main_r.position.y - hint_r.end.y <= 44.0,
		"提示带底 → 主行顶 间距 ∈[8,44]（%.0f）" % (main_r.position.y - hint_r.end.y))
	_check(main_r.end.y <= 1232.0 + 1.0, "主操作行贴底 end=%.0f ≤1232" % main_r.end.y)
	_check(main_r.position.y + main_r.size.y * 0.5 >= THUMB_Y,
		"主操作行中心 y=%.0f ≥ 拇指线 %.0f" % [main_r.position.y + main_r.size.y * 0.5, THUMB_Y])
	# 各块落安全区 16..704 / 48..1232
	for blk in [hand_r, me_r, act_r, main_r]:
		_check(blk.position.x >= SAFE_LEFT - 1.0 and blk.end.x <= SAFE_RIGHT + 1.0
			and blk.position.y >= 47.0 and blk.end.y <= 1233.0,
			"块落安全区 %s" % blk)

	# ---- 3b. ID 卡内容不被裁：每个子节点全局矩形完整落在卡矩形内 ----
	for pair in [[cb.her_card, "她卡"], [cb.my_card, "我卡"]]:
		var card: Control = pair[0]
		var tag: String = pair[1]
		var card_r: Rect2 = card.get_global_rect()
		var m := _card_margin(card, tag, card_r)
		_check(m >= 0.0, "%s 子节点全部落在卡内（最小 margin %.1f）" % [tag, m])

	# 技能钮：2 列网格内每钮热区 ≥48、右界 ≤704
	for sk in [cb.roulette_btn, cb.allin_btn, cb.reroll_btn, cb.desp_btn, cb.fuse_btn]:
		if sk != null:
			_check(sk.size.x >= 48.0 and sk.size.y >= 44.0, "技能钮 %s 热区达标 %s" % [sk.text, sk.size])
			_check(sk.global_position.x + sk.size.x <= SAFE_RIGHT + 1.0,
				"技能钮 %s 右界 ≤704" % sk.text)
	# 主行动组同屏 ≤3 个主按钮；全部落拇指可达区
	var main_btns: Array = [cb.play_btn, cb.swap_btn, cb.end_btn]
	var main_visible := 0
	for b in main_btns:
		if b != null and b.visible:
			main_visible += 1
			_check(b.size.x >= 48.0 and b.size.y >= 44.0, "主按钮 %s 命中区达标 %s" % [b.text, b.size])
			_check(_center_y(b) >= THUMB_Y, "主按钮 %s 中心 y=%.0f ≥ 拇指线" % [b.text, _center_y(b)])
	_check(main_visible <= 3, "主行动同屏主操作 ≤3（实 %d）" % main_visible)

	# ---- 3b. 两步点选隔离：点 N 只选中 N，邻牌不被选中 ----
	cb._on_card_picked(0)
	_check(cb._selected == 0, "点选手牌 #0 落槽 _selected=0")
	_check(_inner(1).selected == false, "选中 #0 时 #1 未被连带选中")
	cb._on_card_picked(0)
	_check(cb._selected == -1, "再点同一牌取消选中（点选等效路径）")
	cb._on_card_picked(1)
	_check(cb._selected == 1, "点选手牌 #1 落槽 _selected=1")
	_check(_inner(0).selected == false, "选中 #1 时 #0 未被连带选中")

	# ---- 4. 结算态 ----
	cb._on_state(_snap("settled"))
	await get_tree().process_frame
	_check(cb.settled_group.visible, "结算态：结算组可见")
	_check(cb.same_btn.visible, "结算态：再来一局可见")
	_check(cb.double_btn.visible, "胜利结算：翻倍再战可见")
	for b in [cb.same_btn, cb.double_btn, cb.change_btn]:
		if b != null and b.visible:
			_check(b.size.y >= 44.0, "结算钮 %s 热区达标 %s" % [b.text, b.size])
			_check(_center_y(b) >= THUMB_Y, "结算钮 %s 落拇指可达区" % b.text)

	# ---- 汇总退出 ----
	print("CARDBATTLE-PORT PASS=%d FAIL=%d" % [_pass, _fails.size()])
	for f in _fails:
		print("  FAIL: ", f)
	get_tree().quit(0 if _fails.is_empty() else 1)


## 递归校验卡内每个可见子节点矩形 ⊆ 卡矩形；返回子节点相对卡边的最小 margin。
func _card_margin(root: Control, tag: String, cr: Rect2) -> float:
	var m := 1.0e9
	for c in root.get_children():
		if c is Control:
			var r: Rect2 = c.get_global_rect()
			if r.size.x > 4.0 and r.size.y > 4.0:
				var inter: Rect2 = cr.intersection(r)
				if inter.get_area() < r.get_area() - 0.5:
					_fail("%s 子节点 %s 越出卡矩形 child=%s card=%s" % [tag, c.name, r, cr])
				var left_m := r.position.x - cr.position.x
				var right_m := cr.end.x - r.end.x
				var top_m := r.position.y - cr.position.y
				var bottom_m := cr.end.y - r.end.y
				m = minf(m, minf(minf(left_m, right_m), minf(top_m, bottom_m)))
		m = minf(m, _card_margin(c, tag, cr))
	return m


func _inner(i: int) -> Control:
	return cb.card_views[i].get_child(0)


func _center_y(c: Control) -> float:
	return c.global_position.y + c.size.y * 0.5


func _contrast(fg: Color, bg: Color) -> float:
	var l1 := _lum(fg)
	var l2 := _lum(bg)
	if l1 < l2:
		var t := l1
		l1 = l2
		l2 = t
	return (l1 + 0.05) / (l2 + 0.05)


func _lum(c: Color) -> float:
	var rgb: Array = [c.r, c.g, c.b]
	for i in 3:
		var v: float = rgb[i]
		rgb[i] = v / 12.92 if v <= 0.03928 else pow((v + 0.055) / 1.055, 2.4)
	return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


func _snap(phase: String) -> Dictionary:
	var hand := []
	for i in 7:
		var kinds := ["light", "heavy", "shield", "heal", "disrupt"]
		hand.append({"kind": kinds[i % kinds.size()], "cost": 1 + (i % 2), "name": "牌%d" % i})
	var s := {
		"game_type": "cardbattle", "phase": phase, "session_id": 1, "active": true,
		"balance": 1240, "bet": 0, "bet_min": 10, "bet_max": 500,
		"you": {"hp": 30, "hp_max": 30, "energy": 3, "shield": 0, "skills": {}, "hand": hand},
		"her": {"hp": 30, "hp_max": 30, "hand_count": 7},
		"fortune": {}, "result": "",
	}
	if phase == "settled":
		s["bet"] = 100
		s["you"]["hand"] = []
		s["her"]["hand_count"] = 0
		s["result"] = "win"
	return s


func _inside_viewport(c: Control, tol := 2.0) -> bool:
	var g := c.global_position
	var end := g + c.size * c.scale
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
