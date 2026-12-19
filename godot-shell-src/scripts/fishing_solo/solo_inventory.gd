class_name FishingSoloInventory
extends Control
## 物品栏（裁决 4：鱼 20 / 物品 30 / 饵 12 格）+ 鱼饵商店与合成 + 钓具升级与钓场解锁。
##
## 只发 action(type, params) 信号，由宿主转给数据源；本节点不判定"能不能"（后端权威）。
## 文案里的价格/材料需求来自快照（recipes/gear/spots），不写死在前端。

signal closed
signal action(type_: String, params: Dictionary)

const Data := preload("res://scripts/fishing_solo/solo_data.gd")

const TABS := [["fish", "鱼"], ["item", "物品"], ["bait", "鱼饵"], ["gear", "钓具与钓场"],
		["ach", "成就"]]

var _dim: ColorRect
var _panel: Panel
var _title_lbl: Label
var _tab_row: HBoxContainer
var _list: VBoxContainer
var _snap := {}
var _tab := "fish"


func build(parent: Control, rects: Dictionary) -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	parent.add_child(self)

	_dim = ColorRect.new()
	_dim.color = Color(0, 0, 0, 0.35)
	_dim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(_dim)
	# 三种关闭方式之二：点遮罩空白（规范 §3.1-3）
	_dim.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and (ev as InputEventMouseButton).pressed:
			closed.emit())

	_panel = Panel.new()
	_panel.add_theme_stylebox_override("panel", UIKit.panel_sb(false, 16))
	UIKit.place(_panel, rects, "inv_overlay")
	add_child(_panel)

	var margin := MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for k in ["margin_left", "margin_right", "margin_top", "margin_bottom"]:
		margin.add_theme_constant_override(k, 20)
	_panel.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 10)
	margin.add_child(box)

	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	box.add_child(head)
	_title_lbl = UIKit.label("物品栏", 18, UIKit.COL_TEXT, true)
	head.add_child(_title_lbl)
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	var b_close := LuxButton.new("ghost_dark", "关闭", "", "x", Vector2(0, 28), 13)
	b_close.pressed.connect(func() -> void: closed.emit())
	head.add_child(b_close)

	_tab_row = HBoxContainer.new()
	_tab_row.add_theme_constant_override("separation", 8)
	box.add_child(_tab_row)

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	box.add_child(scroll)
	_list = VBoxContainer.new()
	_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_list.add_theme_constant_override("separation", 6)
	scroll.add_child(_list)


func open(snap: Dictionary) -> void:
	_snap = snap
	visible = true
	_rebuild()


func close() -> void:
	visible = false


func refresh(snap: Dictionary) -> void:
	_snap = snap
	if visible:
		_rebuild()


func _rebuild() -> void:
	for c in _tab_row.get_children():
		c.queue_free()
	var inv: Dictionary = _snap.get("inventory", {})
	var cap: Dictionary = inv.get("cap", {})
	_title_lbl.text = "物品栏 · 鱼 %d/%d · 物品 %d/%d" % [
			(inv.get("fish", []) as Array).size(), int(cap.get("fish", 20)),
			(inv.get("items", []) as Array).size(), int(cap.get("items", 30))]
	for t in TABS:
		var id := str(t[0])
		var btn := LuxButton.new("blue", str(t[1]), "已选" if id == _tab else "",
				"", Vector2(120, 42), 14)
		btn.pressed.connect(_on_tab.bind(id))
		_tab_row.add_child(btn)
	for c in _list.get_children():
		c.queue_free()
	match _tab:
		"fish":
			_fill_fish(inv.get("fish", []))
		"item":
			_fill_items(inv.get("items", []))
		"bait":
			_fill_baits()
		"gear":
			_fill_gear()
		"ach":
			_fill_ach()


func _on_tab(id: String) -> void:
	_tab = id
	_rebuild()


func _row(text: String, sub: String) -> HBoxContainer:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	var box := VBoxContainer.new()
	# 批 3（1.10）：行内留白收窄 —— 旧版 box 弹性撑满（EXPAND_FILL）把按钮挤到最右，文字和按钮间空 ~800px；
	# 改为定宽文本列 340 + 按钮紧跟其后（按钮起点 ≈348，远小于 400 上限）
	box.custom_minimum_size = Vector2(340, 0)
	box.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	box.add_child(UIKit.label(text, 15, UIKit.COL_TEXT, true))
	if sub != "":
		box.add_child(UIKit.label(sub, 12, Data.COL_SUB))
	row.add_child(box)
	_list.add_child(row)
	return row


func _btn(row: HBoxContainer, text: String, type_: String, params: Dictionary,
		enabled := true) -> void:
	var b := LuxButton.new("blue", text, "", "", Vector2(0, 36), 13)
	b.disabled = not enabled
	b.pressed.connect(func() -> void: action.emit(type_, params))
	row.add_child(b)


func _fill_fish(fishes: Array) -> void:
	if fishes.is_empty():
		_list.add_child(UIKit.label("还没有鱼。去钓一条。", 14, Data.COL_SUB))
		return
	var gifts_left := int(_snap.get("gifts_left", 0))
	for f in fishes:
		var id := str(f.get("species_id", ""))
		var stars := clampi(int(f.get("stars", 1)), 1, 3)
		var row := _row("%s  %.2f kg  %s" % [str(f.get("name", "")), float(f.get("weight", 0.0)),
				"★".repeat(stars) + "☆".repeat(3 - stars)],
				"%s · %s" % [Data.rarity_zh(str(f.get("rarity", ""))), str(f.get("cat", ""))])
		if bool(f.get("sellable", false)):
			_btn(row, "出售 +%d" % int(f.get("price", 0)), "inv_action",
					{"how": "sell", "kind": "fish", "id": id, "n": 1})
		_btn(row, "放生 +%d 鱼拓" % int(f.get("points", 0)), "inv_action",
				{"how": "release", "kind": "fish", "id": id, "n": 1},
				not bool(f.get("report_only", false)))
		_btn(row, "送她", "inv_action", {"how": "gift", "kind": "fish", "id": id, "n": 1},
				gifts_left > 0)


func _fill_items(items: Array) -> void:
	if items.is_empty():
		_list.add_child(UIKit.label("还没有打捞物。", 14, Data.COL_SUB))
		return
	var gifts_left := int(_snap.get("gifts_left", 0))
	for it in items:
		var id := str(it.get("id", ""))
		var sub := str(Data.ITEM_CAT_ZH.get(str(it.get("cat", "")), ""))
		if int(it.get("coins", 0)) > 0:
			sub += " · 可卖 %d 金币" % int(it["coins"])
		if int(it.get("points", 0)) > 0:
			sub += " · 可上交 %d 鱼拓" % int(it["points"])
		var row := _row("%s ×%d" % [str(it.get("name", "")), int(it.get("count", 0))], sub)
		if int(it.get("coins", 0)) > 0:
			_btn(row, "卖出", "inv_action", {"how": "sell", "kind": "item", "id": id, "n": 1})
		if int(it.get("points", 0)) > 0:
			_btn(row, "上交", "inv_action", {"how": "release", "kind": "item", "id": id, "n": 1})
		if bool(it.get("gift", false)):
			_btn(row, "送她", "inv_action", {"how": "gift", "kind": "item", "id": id, "n": 1},
					gifts_left > 0)


func _fill_baits() -> void:
	var baits: Array = _snap.get("baits", [])
	_list.add_child(UIKit.label("持有", 13, Data.COL_SUB, true))
	for b in baits:
		var bid := str(b["id"])
		var bfree := str(Data.bait(bid).get("src", "")) == "free"
		# 批 3（1.11）：免费饵（面团）显示 ×∞
		if int(b.get("count", 0)) <= 0 and not bfree:
			continue
		var hold_txt := "%s ×∞" % str(b["name"]) if bfree else "%s ×%d" % [str(b["name"]), int(b["count"])]
		_list.add_child(UIKit.label(hold_txt, 14, UIKit.COL_TEXT))
	_list.add_child(UIKit.label("商店", 13, Data.COL_SUB, true))
	var wallet: Dictionary = _snap.get("wallet", {})
	var coins := int(wallet.get("coins", 0))
	for b in baits:
		var price := int(b.get("price", 0))
		if price <= 0:
			continue
		var id := str(b["id"])
		var row := _row("%s  %d 金币/个" % [str(b["name"]), price], "持有 %d" % int(b.get("count", 0)))
		_btn(row, "买 1", "buy_bait", {"bait": id, "n": 1}, coins >= price)
		_btn(row, "买 5", "buy_bait", {"bait": id, "n": 5}, coins >= price * 5)
	_list.add_child(UIKit.label("合成", 13, Data.COL_SUB, true))
	for rc in _snap.get("recipes", []):
		var out := str(rc.get("out", ""))
		var row2 := _row("%s" % str(Data.bait(out).get("name", out)), str(rc.get("desc", "")))
		_btn(row2, "合成", "craft", {"recipe": str(rc.get("id", "")), "n": 1})


func _fill_gear() -> void:
	var wallet: Dictionary = _snap.get("wallet", {})
	var points := int(wallet.get("points", 0))
	_list.add_child(UIKit.label("钓具（鱼拓升级）", 13, Data.COL_SUB, true))
	for g in _snap.get("gear", []):
		var cost := int(g.get("next_cost", -1))
		var row := _row("%s  Lv.%d/%d" % [str(g["name"]), int(g["level"]), int(g["max"])],
				str(g.get("desc", "")))
		if cost < 0:
			row.add_child(UIKit.label("已满级", 13, Data.COL_SUB))
		else:
			_btn(row, "升级 %d 鱼拓" % cost, "buy_gear", {"gear": str(g["id"])}, points >= cost)
	_list.add_child(UIKit.label("钓场（鱼拓解锁）", 13, Data.COL_SUB, true))
	for s in _snap.get("spots", []):
		var row2 := _row(str(s["name"]), str(s.get("desc", "")))
		if bool(s.get("unlocked", false)):
			row2.add_child(UIKit.label("已解锁", 13, Data.COL_SUB))
		else:
			_btn(row2, "解锁 %d 鱼拓" % int(s["cost"]), "unlock_spot",
					{"spot": str(s["id"])}, points >= int(s["cost"]))


## 成就页签（2026-12-16 实测报告 P0-5）：纯展示——数据早就在快照 achievements[] 里
## （id/name/need/value/done/points），之前没人读。这里只读快照，不自己算进度、不改账。
func _fill_ach() -> void:
	var list: Array = _snap.get("achievements", [])
	if list.is_empty():
		_list.add_child(UIKit.label("还没有成就数据。", 14, Data.COL_SUB))
		return
	var done_n := 0
	for a in list:
		if bool(a.get("done", false)):
			done_n += 1
	_list.add_child(UIKit.label("已达成 %d / %d · 达成即领鱼拓" % [done_n, list.size()],
			13, Data.COL_SUB, true))
	for a in list:
		var is_done := bool(a.get("done", false))
		var need := float(a.get("need", 1.0))
		var val := float(a.get("value", 0.0))
		var pct := int(round(clampf(val / maxf(need, 0.0001), 0.0, 1.0) * 100.0))
		var sub := ""
		if is_done:
			sub = "已达成 · 鱼拓 +%d 已入账" % int(a.get("points", 0))
		else:
			sub = "进度 %s / %s（%d%%）· 达成奖励 %d 鱼拓" % [_fmt_num(val), _fmt_num(need),
					pct, int(a.get("points", 0))]
		var row := _row(("✓ " if is_done else "○ ") + str(a.get("name", "")), sub)
		if is_done:
			row.add_child(UIKit.label("已达成", 13, UIKit.COL_WIN, true))
		else:
			row.add_child(UIKit.label("%d%%" % pct, 13, Data.COL_SUB, true))


## 进度数字显示：整数需求（10 种 / 100 条）不拖 .0；重量类（10.0 kg）保留 1 位
func _fmt_num(v: float) -> String:
	if absf(v - roundf(v)) < 0.05:
		return "%.0f" % roundf(v)
	return "%.1f" % v
