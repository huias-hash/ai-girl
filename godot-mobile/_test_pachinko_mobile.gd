extends Control
## G5 弹珠对决竖屏（godot-mobile 720×1280）无头自测。
## 不连后端，直接构造三态快照喂入；几何对账量 get_global_rect() 渲染后全局矩形：
## 右界 ≤704、相邻块 gap ∈[8,44]、可见块互不相交、卡内子节点被包住、
## 主操作中心 y ≥ 1280/3（拇指可达）、热区 ≥48、点选路径可走通、stage 1:1 强制 portrait。
## harness 不加 --quit-after N（会掐断协程致假失败）；断言写完即 quit。

const PK := preload("res://scripts/pachinko.gd")
const PKLayout := preload("res://scripts/layout/pachinko_layout.gd")

const VP := Vector2(720, 1280)
const SAFE_LEFT := 16.0
const SAFE_RIGHT := 704.0
const THUMB_Y := VP.y / 3.0   # 426.7：主操作中心须落拇指可达弧内
const LOCAL_IN_CONTROLS := ["hint", "inv_row", "draft_row", "btn_drop", "btn_skip"]

var pk: Control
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

	pk = PK.new()
	add_child(pk)
	await get_tree().process_frame
	await get_tree().process_frame

	# ---- 1. layout 注册块：内容块落安全区 16..704；满宽条豁免 ----
	for key in ["idcard_her", "bubble_her", "board", "scorebars", "idcard_me",
			"controls", "hint", "inv_row", "draft_row", "btn_drop", "btn_skip"]:
		var r := _layout_rect(key)
		_check(r.position.x >= SAFE_LEFT - 1.0 and r.end.x <= SAFE_RIGHT + 1.0
			and r.position.y >= -1.0 and r.end.y <= VP.y + 1.0,
			"layout 块 %s 落安全区 %s" % [key, r])

	# ---- 1a. 竖屏强制：stage 1:1、零平移 ----
	_check(pk._stage_node.scale == Vector2.ONE, "stage 无等比缩放（scale=ONE）")
	_check(pk._stage_node.position == Vector2.ZERO, "stage 不平移（position=ZERO）")

	# ---- 1c. 可见控件不越出 720 视口 ----
	_walk_bounds(pk)

	# ---- 2. 下注态 ----
	pk._on_state(_snap("betting"))
	await get_tree().process_frame
	_check(pk.bet_group.visible, "下注态：下注盖板可见")
	_check(pk.confirm_btn.visible, "下注态：确认开局钮可见（底部 CTA）")
	_check(pk.settled_group.visible == false, "下注态：终局盖板隐藏")
	_check(not pk.bars.active, "下注态：当前把 accent 光晕/描边隐藏（静止态无光斑）")
	_check(pk.confirm_btn.size.y >= 48.0 and pk.confirm_btn.size.x >= 48.0,
		"开局钮命中区 ≥48px（%s）" % pk.confirm_btn.size)
	_check(_center_y(pk.confirm_btn) >= THUMB_Y,
		"开局钮中心 y=%.0f ≥ 拇指线 %.0f" % [_center_y(pk.confirm_btn), THUMB_Y])

	# ---- 3. 布阵态（机关库 + 落珠/跳过 + 板上槽位） ----
	pk._on_state(_snap("placing"))
	await get_tree().process_frame
	_check(pk.hint_box.visible, "布阵态：提示带可见")
	_check(pk.inv_list.get_parent().is_visible_in_tree(), "布阵态：机关库可见")
	_check(pk.btn_drop.visible, "布阵态：落珠钮可见")
	_check(pk.bars.active, "布阵态：当前把光晕可见")
	_check(pk.btn_skip.visible, "布阵态：跳过钮可见")
	for b in [pk.btn_drop, pk.btn_skip]:
		_check(b.size.x >= 48.0 and b.size.y >= 48.0, "按钮 %s 热区 ≥48（%s）" % [b.text, b.size])
		_check(_center_y(b) >= THUMB_Y, "按钮 %s 中心 y=%.0f ≥ 拇指线" % [b.text, _center_y(b)])

	# ---- 3a. 渲染后全局矩形对账（量 get_global_rect()，不量 layout 常量）----
	var board_r: Rect2 = pk.board.get_global_rect()
	var bars_r: Rect2 = pk.bars.get_global_rect()
	var me_r: Rect2 = pk.my_card.get_global_rect()
	var controls_r: Rect2 = pk._rail.get_global_rect()
	_check(board_r.end.x <= SAFE_RIGHT + 1.0, "弹珠板右界 %.1f ≤ 704" % board_r.end.x)
	_check(bars_r.end.x <= SAFE_RIGHT + 1.0, "五把赛道右界 %.1f ≤ 704" % bars_r.end.x)
	# 相邻块互不相交
	_check(board_r.intersection(bars_r).get_area() <= 1.0, "弹珠板与赛道全局矩形不相交")
	_check(bars_r.intersection(me_r).get_area() <= 1.0, "赛道与我卡全局矩形不相交")
	_check(me_r.intersection(controls_r).get_area() <= 1.0, "我卡与操作区全局矩形不相交")
	# gap ∈[8,44]
	var g1 := bars_r.position.y - board_r.end.y
	_check(g1 >= 8.0 and g1 <= 44.0, "板底 → 赛道顶 间距 ∈[8,44]（%.0f）" % g1)
	var g2 := me_r.position.y - bars_r.end.y
	_check(g2 >= 8.0 and g2 <= 44.0, "赛道底 → 我卡顶 间距 ∈[8,44]（%.0f）" % g2)
	var g3 := controls_r.position.y - me_r.end.y
	_check(g3 >= 8.0 and g3 <= 44.0, "我卡底 → 操作区顶 间距 ∈[8,44]（%.0f）" % g3)
	_check(controls_r.end.y <= 1232.0 + 1.0, "操作区贴底 end=%.0f ≤1232" % controls_r.end.y)
	for blk in [board_r, bars_r, me_r, controls_r]:
		_check(blk.position.x >= SAFE_LEFT - 1.0 and blk.end.x <= SAFE_RIGHT + 1.0
			and blk.position.y >= 47.0 and blk.end.y <= 1233.0, "块落安全区 %s" % blk)

	# ---- 3b. ID 卡内容不被裁：每个子节点全局矩形完整落在卡矩形内 ----
	for pair in [[pk.her_card, "她卡"], [pk.my_card, "我卡"]]:
		var card: Control = pair[0]
		var tag: String = pair[1]
		var card_r: Rect2 = card.get_global_rect()
		var m := _card_margin(card, tag, card_r)
		_check(m >= 0.0, "%s 子节点全部落在卡内（最小 margin %.1f）" % [tag, m])

	# ---- 3c. 两步点选隔离：点机关选中 → 再点取消；点槽位发阵（离线不发包） ----
	pk._on_item_picked("fence")
	_check(pk._selected_item == "fence", "点机关「fence」落槽 _selected_item=fence")
	pk._on_item_picked("fence")
	_check(pk._selected_item == "", "再点同一机关取消选中（点选等效路径）")
	pk._on_item_picked("fence")
	pk._on_slot_clicked("slot_0")   # 离线 Net.send 空转；不崩、不越界
	_check(pk._selected_item == "fence", "点槽位后机关仍保持选中")

	# ---- 4. 落珠回放完：draft 三选一窗口 ----
	pk._on_state(_snap("dropping"))
	await get_tree().process_frame
	_check(pk.draft_row.visible, "落珠态：三选一窗口可见")
	_check(pk.draft_row.get_child_count() == 3, "三选一渲染 3 张（实 %d）" % pk.draft_row.get_child_count())
	for i in pk.draft_row.get_child_count():
		var c: Control = pk.draft_row.get_child(i)
		var cr := c.get_global_rect()
		_check(cr.size.x >= 48.0 and cr.size.y >= 48.0, "draft 卡 #%d 热区 ≥48（%.0f×%.0f）" % [i, cr.size.x, cr.size.y])

	# ---- 5. 结算态 ----
	pk._on_state(_snap("settled"))
	await get_tree().process_frame
	_check(pk.settled_group.visible, "结算态：终局盖板可见")
	_check(pk.same_btn.visible, "结算态：再来一局可见")
	for b in [pk.same_btn, pk.change_btn]:
		if b != null and b.visible:
			_check(b.size.y >= 44.0, "结算钮 %s 热区达标 %s" % [b.text, b.size])
			_check(_center_y(b) >= THUMB_Y, "结算钮 %s 落拇指可达区" % b.text)

	# ---- 汇总退出 ----
	print("PACHINKO-PORT PASS=%d FAIL=%d" % [_pass, _fails.size()])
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


func _center_y(c: Control) -> float:
	return c.global_position.y + c.size.y * 0.5


## controls 块内本地矩形 → 画板绝对矩形；其余键直接取 layout 常量。
func _layout_rect(key: String) -> Rect2:
	var r := UIKit.rect(PKLayout.RECTS, key)
	if key in LOCAL_IN_CONTROLS:
		var ctl := UIKit.rect(PKLayout.RECTS, "controls")
		r = Rect2(ctl.position + r.position, r.size)
	return r


func _snap(phase: String) -> Dictionary:
	var catalog := {
		"fence": {"name": "栅栏", "tier": "B", "desc": "挡珠"},
		"hammer": {"name": "摆锤", "tier": "A", "desc": "砸珠"},
		"warp": {"name": "传送门", "tier": "D", "desc": "成对"},
	}
	var s := {
		"game_type": "pachinko", "phase": phase, "session_id": 1, "active": true,
		"balance": 1240, "bet": 0, "bet_min": 10, "bet_max": 500,
		"her_total": 0, "par_curve": [], "round_no": 1, "history": [],
		"layout": {"pegs": [], "slots": []}, "item_catalog": catalog,
		"inventory": ["fence", "hammer", "warp"], "cand": [], "draft": [],
	}
	if phase == "dropping":
		s["draft"] = ["fence", "hammer", "warp"]
	if phase == "settled":
		s["bet"] = 100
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
