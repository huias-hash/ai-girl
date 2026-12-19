class_name BlackjackBoard
extends Control
## 盘面自绘层（21点牌桌）：绒布桌 / 金字招牌 / 牌靴 / 双方手牌区 / 点数胶囊 /
## 中央底池 / 阶段文案 / 系统提示条 / 押注圈。
##
## 职责：静态构图 + 手牌扇形排布 + 点数胶囊 / 底池 / 牌靴余量刷新。
## 不持业务状态、不发 WS：宿主通过 `set_snapshot` 推数据，卡牌增减由宿主经
## `clear_hands / add_card / relayout` 驱动；发牌 / 翻面 / 结算动画在 BlackjackAnim。
## 几何一律取 BlackjackLayout 语义块（`_ly` 换算到 FeltTable 本地坐标），零裸坐标魔数。

const Assets := preload("res://scripts/blackjack/blackjack_assets.gd")

## 手牌焦点组（D17）：一组牌一个焦点，Tab 不在单张牌之间卡住；
## 不改几何 / 绘制，仅补 FOCUS_ALL + 3px 焦点环外环。
class HandArea extends Control:
	const FOCUS_RADIUS := 10.0

	func _init() -> void:
		focus_mode = Control.FOCUS_ALL
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		if not has_focus():
			return
		var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING,
				int(FOCUS_RADIUS) + 3, 3)
		draw_style_box(ring, Rect2(Vector2.ZERO, size).grow(3.0))


var rects: Dictionary = {}
var felt: FeltTable
var shoe: Control
var dealer_hand: HandArea
var player_hand: HandArea
var pts_dealer: ScoreCap
var pts_player: ScoreCap
var pot_stack: Control
var pill_bet: Label
var fachip_me: Label
var sys_label: Label
var bet_chips: Control
var bamt_label: Label
var shoe_tag_label: Label

var d_views: Array = []
var p_views: Array = []


func setup(root: Control, p_rects: Dictionary) -> void:
	rects = p_rects
	felt = FeltTable.new()
	UIKit.place(felt, rects, "table")
	root.add_child(felt)

	var mark := Hallmark.new("暖栗酒馆", "点数即输赢 · 爆牌即归零 · BLACKJACK 3:2")
	mark.position = _ly("hallmark").position
	mark.size.x = _ly("hallmark").size.x
	mark.size.y = 0   # 高度内容自撑
	felt.add_child(mark)

	_build_shoe()
	dealer_hand = _hand_area(_ly("cards_dealer").position.y)
	player_hand = _hand_area(_ly("cards_player").position.y)

	pts_dealer = ScoreCap.new()
	pts_dealer.visible = false
	felt.add_child(pts_dealer)
	pts_player = ScoreCap.new()
	pts_player.visible = false
	felt.add_child(pts_player)

	_build_band()
	_build_betspot()
	_build_decor()


# ============================================================
# 静态构建
# ============================================================
## layout 语义块 → FeltTable（"table" 块）本地坐标。
func _ly(key: String) -> Rect2:
	return UIKit.rect_in(rects, key, "table")


func _hand_area(y: float) -> HandArea:
	var area := HandArea.new()
	area.set_anchors_preset(Control.PRESET_TOP_WIDE)
	area.offset_top = y
	area.offset_bottom = y + CardView.H
	felt.add_child(area)
	return area


func _build_shoe() -> void:
	shoe = Control.new()
	shoe.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var dr := _ly("deck")
	shoe.position = dr.position
	shoe.size = dr.size
	felt.add_child(shoe)
	# 三层牌背（稿 s3/s2/s1）：缩到稿 62×88 右对齐；标签置于牌背下方，留 ≥8px 间隙。
	var lays: Array = [[6.0, 2.0, 5.0], [3.0, 5.0, -2.0], [0.0, 8.0, 2.0]]
	var bs := 0.72
	for l: Array in lays:
		var cw := CardView.new({})
		cw.scale = Vector2(bs, bs)
		cw.pivot_offset = Vector2(CardView.W, CardView.H) * 0.5
		cw.position = Vector2(dr.size.x - CardView.W * bs + l[0], l[1])
		cw.rotation_degrees = l[2]
		shoe.add_child(cw)
	var tag: PanelContainer = UIKit.pill(
			"牌靴 · 剩 312", 11, Color.WHITE, UIKit.COL_SCRIM,
			Color(1, 1, 1, 0.18), Vector2(9, 2))[0]
	shoe_tag_label = tag.get_child(0)
	tag.set_anchors_preset(Control.PRESET_TOP_WIDE)
	tag.offset_top = dr.size.y - 26.0
	tag.offset_bottom = 0
	tag.offset_left = 0
	tag.offset_right = 0
	shoe.add_child(tag)


func _build_band() -> void:
	var band := VBoxContainer.new()
	band.set_anchors_preset(Control.PRESET_CENTER_TOP)
	band.grow_horizontal = Control.GROW_DIRECTION_BOTH
	band.offset_top = _ly("center_pot").position.y
	band.alignment = BoxContainer.ALIGNMENT_BEGIN
	band.add_theme_constant_override("separation", 10)
	felt.add_child(band)

	# 中央押注池：迷你筹码堆 + 「本局押注」+ 金色金额
	var potc := CenterContainer.new()
	band.add_child(potc)
	var pot := PanelContainer.new()
	var psb := UIKit.scrim_sb(999, 1)
	psb.content_margin_left = 22
	psb.content_margin_right = 22
	psb.content_margin_top = 0
	psb.content_margin_bottom = 0
	pot.add_theme_stylebox_override("panel", psb)
	pot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	potc.add_child(pot)
	var prow := HBoxContainer.new()
	prow.alignment = BoxContainer.ALIGNMENT_CENTER
	prow.add_theme_constant_override("separation", 12)
	pot.add_child(prow)
	pot_stack = Control.new()
	pot_stack.custom_minimum_size = Vector2(34, 46)
	pot_stack.mouse_filter = Control.MOUSE_FILTER_IGNORE
	prow.add_child(pot_stack)
	var stack_vals: Array = [25, 25, 10]
	for i: int in stack_vals.size():
		var mc := ChipView.new(stack_vals[i], true)
		mc.mouse_filter = Control.MOUSE_FILTER_IGNORE
		mc.position = Vector2(0, 12.0 - 12.0 * float(i))
		pot_stack.add_child(mc)
	prow.add_child(UIKit.label("本局押注", 12, Color.WHITE))
	pill_bet = UIKit.label("-", 22, UIKit.COL_PRIZE, true)
	prow.add_child(pill_bet)

	# 阶段文案（稿 .bj-phase：拉字距白字）
	var phc := CenterContainer.new()
	band.add_child(phc)
	var ph_pill := PanelContainer.new()
	var ph_sb := UIKit.scrim_sb(999, 1)
	ph_sb.content_margin_left = 12
	ph_sb.content_margin_right = 12
	ph_sb.content_margin_top = 4
	ph_sb.content_margin_bottom = 4
	ph_pill.add_theme_stylebox_override("panel", ph_sb)
	phc.add_child(ph_pill)
	fachip_me = UIKit.label("", 12, Color.WHITE, true)
	ph_pill.add_child(fachip_me)

	# 系统提示条（system / error 消息）
	var scenter := CenterContainer.new()
	var sys_pill := PanelContainer.new()
	var sys_sb := UIKit.scrim_sb(999, 1)
	sys_sb.content_margin_left = 12
	sys_sb.content_margin_right = 12
	sys_sb.content_margin_top = 4
	sys_sb.content_margin_bottom = 4
	sys_pill.add_theme_stylebox_override("panel", sys_sb)
	scenter.add_child(sys_pill)
	sys_label = UIKit.label("", 12, Color.WHITE)
	sys_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	sys_label.visible = false
	sys_pill.add_child(sys_label)
	band.add_child(scenter)


func _build_betspot() -> void:
	var spot := Control.new()
	spot.set_anchors_preset(Control.PRESET_CENTER_TOP)
	spot.grow_horizontal = Control.GROW_DIRECTION_BOTH
	spot.offset_left = -56
	spot.offset_right = 56
	# 押注圈落在「我方手牌下方 / 我的身份卡上方」，绝不压牌面（竖屏稿口径）。
	spot.offset_top = _ly("seat_player").end.y + 12.0
	spot.offset_bottom = _ly("corner_me").position.y - 12.0
	spot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	felt.add_child(spot)
	spot.draw.connect(func() -> void:
		var c := spot.size * 0.5
		var rad := spot.size.y * 0.5 - 4.0
		UIKit.draw_radial_glow(spot, c, rad, Color(1, 1, 1, 0.07), 12)
		var n := 26
		for i in n:
			var a0 := TAU * float(i) / float(n)
			spot.draw_arc(c, rad, a0, a0 + TAU / float(n) * 0.5, 4,
					Color(1, 1, 1, 0.45), 2.0))
	bet_chips = Control.new()
	bet_chips.mouse_filter = Control.MOUSE_FILTER_IGNORE
	spot.add_child(bet_chips)
	var bamt_pill := PanelContainer.new()
	var bamt_sb := UIKit.scrim_sb(999, 1)
	bamt_sb.content_margin_left = 12
	bamt_sb.content_margin_right = 12
	bamt_sb.content_margin_top = 4
	bamt_sb.content_margin_bottom = 4
	bamt_pill.add_theme_stylebox_override("panel", bamt_sb)
	bamt_pill.set_anchors_preset(Control.PRESET_BOTTOM_WIDE)
	bamt_pill.offset_top = -22
	spot.add_child(bamt_pill)
	bamt_label = UIKit.label("押注区", 11, Color.WHITE, true)
	bamt_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	bamt_pill.add_child(bamt_label)


## 下半毡面装饰占位：底部暖光晕 + 左右备用筹码堆，避免底部大片空毡。
func _build_decor() -> void:
	var ctrl := _ly("controls")
	var chat := _ly("chatline")
	var top: float = ctrl.end.y + 22.0
	var h: float = maxf(chat.position.y - top - 16.0, 40.0)
	var dec := Control.new()
	dec.position = Vector2(0.0, top)
	dec.size = Vector2(_ly("table").size.x, h)
	dec.mouse_filter = Control.MOUSE_FILTER_IGNORE
	felt.add_child(dec)
	dec.draw.connect(func() -> void:
		var c := Vector2(dec.size.x * 0.5, dec.size.y)
		UIKit.draw_radial_glow(dec, c, dec.size.x * 0.32,
				Color(0.89, 0.73, 0.31, 0.10), 18))
	var stack: Array = [50, 25, 100]
	for i: int in stack.size():
		var lc := ChipView.new(stack[i], true)
		lc.mouse_filter = Control.MOUSE_FILTER_IGNORE
		lc.position = Vector2(56.0, dec.size.y - 16.0 - 12.0 * float(i))
		dec.add_child(lc)
		var rc := ChipView.new(stack[stack.size() - 1 - i], true)
		rc.mouse_filter = Control.MOUSE_FILTER_IGNORE
		rc.position = Vector2(dec.size.x - 56.0 - 34.0, dec.size.y - 16.0 - 12.0 * float(i))
		dec.add_child(rc)


# ============================================================
# 卡牌管理
# ============================================================
func clear_hands() -> void:
	for v: CardView in d_views + p_views:
		v.queue_free()
	d_views.clear()
	p_views.clear()
	for c in dealer_hand.get_children():
		c.queue_free()
	for c in player_hand.get_children():
		c.queue_free()


## 摆牌（无动画）：加进手牌区并居中扇形排布。
func add_card(area: Control, views: Array, card: Dictionary) -> CardView:
	var view := CardView.new(card)
	area.add_child(view)
	views.append(view)
	relayout(area, views, false)
	return view


## 居中扇形排布：第 i 张 x = (宽-总宽)/2 + i*step，扇形角度 / 微抬按视觉稿。
func relayout(area: Control, views: Array, animate: bool) -> void:
	var n := views.size()
	if n == 0:
		return
	var total := (n - 1) * Assets.CARD_STEP + CardView.W
	var x0 := (area.size.x - total) / 2.0
	for i: int in n:
		var v: CardView = views[i]
		var target := Vector2(x0 + i * Assets.CARD_STEP, Assets.fan_dy(i))
		var deg := Assets.fan_rot(i)
		if animate:
			var old: Tween = _card_tw.get(v)
			if old != null and old.is_valid():
				old.kill()
			var tw := create_tween().set_parallel(true)
			_card_tw[v] = tw
			tw.tween_property(v, "position", target, 0.22) \
					.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
			tw.tween_property(v, "rotation_degrees", deg, 0.22)
		else:
			v.position = target
			v.rotation_degrees = deg
	_place_pts_pill(area, x0 + total + 16.0)


var _card_tw: Dictionary = {}


func _place_pts_pill(area: Control, _x: float) -> void:
	var cap := pts_dealer if area == dealer_hand else pts_player
	cap.position = Vector2(area.size.x * 0.5 - ScoreCap.MIN_W * 0.5,
			_ly("score_dealer").position.y if area == dealer_hand
			else _ly("score_player").position.y)
	cap.visible = true


# ============================================================
# 快照刷新
# ============================================================
func update_pills(s: Dictionary) -> void:
	var dh := _cards(s, "dealer_hand")
	var ph := _cards(s, "player_hand")
	var phase := str(s.get("phase", ""))
	var outcome := str(s.get("result", ""))
	# 她的点数胶囊（暗牌=墨底「庄?」）
	if dh.is_empty() or s.get("dealer_visible_total") == null:
		pts_dealer.visible = false
	else:
		var hidden2 := dh.any(func(c: Dictionary) -> bool: return _is_hidden(c))
		if hidden2:
			pts_dealer.set_score("?", "hidden", "庄")
		else:
			pts_dealer.set_score(str(Assets.int_or(s.get("dealer_visible_total"), 0)), "add", "庄")
	# 你的点数胶囊（爆=红 / 胜=金 / 默认=加法蓝）
	if ph.is_empty():
		pts_player.visible = false
	else:
		var kind := "add"
		if phase == "settled":
			if outcome == "player_bust":
				kind = "bust"
			elif outcome in ["win", "player_blackjack", "dealer_bust"]:
				kind = "win"
		var soft := bool(s.get("player_soft"))
		pts_player.set_score("%d%s" % [
				Assets.int_or(s.get("player_total", 0), 0), "软" if soft else ""], kind)


## 底池金额文案（"-" 表示 0）。
func set_pot(text: String) -> void:
	pill_bet.text = text


## 押注区迷你筹码堆（贪心分解 500/100/50/10，最多 8 枚）+ 金额文案。
func refresh_betspot(pending: int) -> void:
	bamt_label.text = ("押注 %d" % pending) if pending > 0 else "押注区"
	for c in bet_chips.get_children():
		c.queue_free()
	var rest := pending
	var stack: Array[int] = []
	for d: int in Assets.STACK_DENOMS:
		while rest >= d and stack.size() < 8:
			stack.append(d)
			rest -= d
	for i: int in stack.size():
		var mc := ChipView.new(stack[i], true)
		mc.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var cx: float = (bet_chips.get_parent().size.x - 34.0) * 0.5
		mc.position = Vector2(cx, 10.0 - 12.0 * float(i))
		bet_chips.add_child(mc)


func update_shoe_labels(seen: int) -> void:
	var left := maxi(Assets.SHOE_CARDS - seen, 0)
	shoe_tag_label.text = "牌靴 · 剩 %d" % left


func update_system(text: String, visible: bool) -> void:
	sys_label.text = text
	sys_label.visible = visible


## 快闪字（稿 .flash）：要牌点数在 flash_player 块位跳出。
func spawn_flash(v: int) -> void:
	if v <= 0:
		return
	var f := FlashText.new("+%d" % v)
	f.position = _ly("flash_player").position + Vector2(randf_range(-8.0, 8.0), 0)
	felt.add_child(f)


# ============================================================
# 取数小工具
# ============================================================
func _cards(s: Dictionary, key: String) -> Array:
	var v: Variant = s.get(key, [])
	return v if v is Array else []


static func _is_hidden(c: Dictionary) -> bool:
	return typeof(c) == TYPE_DICTIONARY and bool(c.get("hidden", false))
