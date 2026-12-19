class_name FishingSoloSummary
extends Control
## 结算 + 分享页（v1 §12 / 裁决 12）：本次统计 → 可编辑总结 → 程序总结 → 发布三选一。
##
## 只发信号：publish(target, text, card) 由宿主转 data source（share）；
## 真正的发送（对话 / 我的说说）在后端，mock 只记账并 toast。
## 分享**必带鱼卡附件**（v1 §12）：card 非空才允许发布，界面上写明附的是哪条鱼。
## 视觉：外框走 FishingSoloLayout 的 summary_overlay；内部一律 Container（规范 §3 末段）。

signal closed
signal publish(target: String, text: String, card: Dictionary)

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const Thumb := preload("res://scripts/fishing_solo/solo_thumb.gd")

var _panel: Panel
var _dim: ColorRect
var _stats: VBoxContainer
var _extra: VBoxContainer          # 批 3（1.10）：统计下面补「本次新种 / 成就」两块，填掉左栏下半截留白
var _edit: TextEdit
var _card_row: HBoxContainer
var _card_thumb: TextureRect
var _card_lbl: Label
var _pub_row: HBoxContainer
var _snap := {}
var _card := {}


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
	UIKit.place(_panel, rects, "summary_overlay")
	add_child(_panel)

	var margin := MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for k in ["margin_left", "margin_right", "margin_top", "margin_bottom"]:
		margin.add_theme_constant_override(k, 20)
	_panel.add_child(margin)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 12)
	margin.add_child(box)

	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	box.add_child(head)
	head.add_child(UIKit.label("今日结算", 18, UIKit.COL_TEXT, true))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	var b_close := LuxButton.new("ghost_dark", "关闭", "", "x", Vector2(0, 28), 13)
	b_close.pressed.connect(func() -> void: closed.emit())
	head.add_child(b_close)

	var body := HBoxContainer.new()
	body.add_theme_constant_override("separation", 14)
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(body)

	# —— 左：统计（session 各项）——
	var left := VBoxContainer.new()
	left.custom_minimum_size = Vector2(380, 0)
	left.add_theme_constant_override("separation", 8)
	body.add_child(left)
	left.add_child(UIKit.label("这次出钓", 13, Data.COL_SUB, true))
	_stats = VBoxContainer.new()
	_stats.add_theme_constant_override("separation", 6)
	left.add_child(_stats)
	# 批 3（1.10）：统计下面原来空 ~300px → 补「本次新种」「成就」两块（只读快照，不改账）
	_extra = VBoxContainer.new()
	_extra.add_theme_constant_override("separation", 4)
	left.add_child(_extra)

	# —— 右：总结编辑 + 发布 ——
	var right := VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", 8)
	body.add_child(right)
	right.add_child(UIKit.label("说点什么", 13, Data.COL_SUB, true))
	_edit = TextEdit.new()
	_edit.custom_minimum_size = Vector2(0, 260)
	_edit.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_edit.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	# 显式定色：TextEdit 默认走引擎暗色主题，在纸白面板上深底深字看不清
	_edit.add_theme_stylebox_override("normal", UIKit.flat(UIKit.COL_FILL_4, UIKit.COL_BORDER, 10, 1))
	_edit.add_theme_stylebox_override("focus", UIKit.flat(UIKit.COL_FILL_4, UIKit.COL_HER, 10, 2))
	_edit.add_theme_font_override("font", UIKit.font())
	_edit.add_theme_font_size_override("font_size", 14)
	_edit.add_theme_color_override("font_color", UIKit.COL_TEXT)
	_edit.add_theme_color_override("font_placeholder_color", Data.COL_SUB)
	_edit.add_theme_color_override("caret_color", UIKit.COL_TEXT)
	_edit.add_theme_color_override("selection_color", Color(UIKit.COL_HER, 0.25))
	right.add_child(_edit)
	var b_gen := LuxButton.new("blue", "程序总结", "", "", Vector2(0, 40), 14)
	b_gen.pressed.connect(_on_generate)
	right.add_child(b_gen)

	# P1-4（2026-12-16 实测）：附件区光有「附鱼卡：银鳞鲫 0.10 kg · 普通」一行字不够，
	# 裁决要求带图鉴图片 → 左缩略图（与图鉴格子同一数据源 FishingSoloThumb）+ 右文字。
	_card_row = HBoxContainer.new()
	_card_row.add_theme_constant_override("separation", 10)
	right.add_child(_card_row)
	_card_thumb = TextureRect.new()
	_card_thumb.name = "CardThumb"
	_card_thumb.custom_minimum_size = Vector2(120, 80)
	_card_thumb.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_card_thumb.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_card_thumb.texture = Thumb.silhouette()
	_card_thumb.visible = false
	_card_row.add_child(_card_thumb)
	_card_lbl = UIKit.label("", 13, Data.COL_SUB)
	_card_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_card_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_card_lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_card_row.add_child(_card_lbl)

	_pub_row = HBoxContainer.new()
	_pub_row.add_theme_constant_override("separation", 8)
	right.add_child(_pub_row)
	_pub_btn("发到对话", "chat")
	_pub_btn("发到我的说说", "moments")
	var b_none := LuxButton.new("ghost_dark", "不发布", "", "", Vector2(0, 44), 14)
	b_none.pressed.connect(_on_publish_none)
	_pub_row.add_child(b_none)


func _pub_btn(text: String, target: String) -> void:
	var b := LuxButton.new("blue", text, "", "", Vector2(0, 44), 14)
	b.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	b.pressed.connect(_on_publish.bind(target))
	_pub_row.add_child(b)


func open(snap: Dictionary, card: Dictionary = {}) -> void:
	_snap = snap
	_card = card
	var session: Dictionary = snap.get("session", {})
	var catches: Array = session.get("catches", [])
	var best: Dictionary = session.get("best", {})
	_clear(_stats)
	_stat("渔获", "%d 条" % catches.size())
	_stat("期间小金库", "金币 +%d" % int(session.get("coins", 0)))
	_stat("鱼拓", "+%d" % int(session.get("points", 0)))
	_stat("完美捕获", "%d 条" % int(session.get("perfect", 0)))
	_stat("新种", "%d 种" % int(session.get("new_species", 0)))
	_stat("打捞物", "%d 件" % int(session.get("items", 0)))
	_stat("空竿/跑鱼", "%d 次" % int(session.get("misses", 0)))
	if not best.is_empty():
		_stat("最重", "%.2f kg %s" % [float(best.get("weight", 0.0)), str(best.get("name", ""))])
	_fill_extra(snap, session)

	var summary: Dictionary = snap.get("summary", {})
	var txt := str(summary.get("text", ""))
	_edit.text = txt

	if _card.is_empty():
		_card_thumb.visible = false
		_card_lbl.text = "不带鱼卡（只发统计）"
	else:
		_card_lbl.text = "附鱼卡：%s %.2f kg · %s" % [str(_card.get("name", "")),
				float(_card.get("weight", 0.0)), Data.rarity_zh(str(_card.get("rarity", "common")))]
		var sid := str(_card.get("species_id", ""))
		if sid == "":
			sid = _species_id_by_name(str(_card.get("name", "")))   # 结算页 best 兜底的卡只带名字
		if sid != "" and not Data.species(sid).is_empty():
			_card_thumb.visible = true
			var hit: Texture2D = Thumb.cached(sid)
			_card_thumb.texture = hit if hit != null else Thumb.silhouette()
			if hit == null:
				Thumb.request(self, sid, _set_card_thumb)
		else:
			_card_thumb.visible = false
	visible = true


## 附件缩略图异步回调（绑成实例方法：宿主被 free 后 is_valid()=false 直接跳过，不报 lambda 捕获已释放）
func _set_card_thumb(tex: Texture2D) -> void:
	if is_instance_valid(_card_thumb):
		_card_thumb.texture = tex


## 批 3（1.10）：左栏下半截 ——「本次新种」清单 + 「成就」进度，全读快照
## （session.new_species / session.catches[{name,how}] / achievements[{name,need,value,done,points}]）。
func _fill_extra(snap: Dictionary, session: Dictionary) -> void:
	_clear(_extra)
	var ns := int(session.get("new_species", 0))
	_extra.add_child(UIKit.label("本次新种", 13, Data.COL_SUB, true))
	if ns <= 0:
		_extra.add_child(UIKit.label("这次没有新种，都是老相识。", 13, Data.COL_SUB))
	else:
		var r := HBoxContainer.new()
		r.add_theme_constant_override("separation", 8)
		var a := UIKit.label("新种 +%d 种" % ns, 15, UIKit.COL_WIN, true)
		r.add_child(a)
		r.add_child(UIKit.label("首次记录已入图鉴", 12, Data.COL_SUB))
		_extra.add_child(r)
	# 本次渔获清单（名字 × 次数，按 catches 里的 name 归并；处置方式取最后一条）
	var catches: Array = session.get("catches", [])
	if not catches.is_empty():
		var tally := {}
		var order: Array = []
		for c in catches:
			var nm := str((c as Dictionary).get("name", ""))
			if nm == "":
				continue
			if not tally.has(nm):
				tally[nm] = {"n": 0, "how": ""}
				order.append(nm)
			tally[nm]["n"] = int(tally[nm]["n"]) + 1
			tally[nm]["how"] = str((c as Dictionary).get("how", ""))
		if not order.is_empty():
			var parts: Array = []
			for nm in order:
				parts.append("%s×%d" % [str(nm), int(tally[nm]["n"])])
			var cl := UIKit.label("渔获：" + "、".join(parts), 12, Data.COL_SUB)
			cl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			_extra.add_child(cl)

	# 成就：已达成计数 + 进度最高的几条（已达成优先，其次按完成比例降序）
	var ach: Array = snap.get("achievements", [])
	_extra.add_child(UIKit.label("成就", 13, Data.COL_SUB, true))
	if ach.is_empty():
		_extra.add_child(UIKit.label("还没有成就数据。", 13, Data.COL_SUB))
		return
	var done_n := 0
	var rows: Array = []
	for a in ach:
		var is_done := bool(a.get("done", false))
		if is_done:
			done_n += 1
		var need := maxf(float(a.get("need", 1.0)), 0.0001)
		var val := float(a.get("value", 0.0))
		var ratio := 1.0 if is_done else clampf(val / need, 0.0, 1.0)
		rows.append({"name": str(a.get("name", "")), "done": is_done, "ratio": ratio,
				"val": val, "need": need})
	rows.sort_custom(func(x: Dictionary, y: Dictionary) -> bool:
		if bool(x["done"]) != bool(y["done"]):
			return bool(x["done"])
		return float(x["ratio"]) > float(y["ratio"]))
	_extra.add_child(UIKit.label("已达成 %d / %d" % [done_n, ach.size()], 14, UIKit.COL_TEXT, true))
	var shown := mini(rows.size(), 3)
	for i in shown:
		var d: Dictionary = rows[i]
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 6)
		var is_done: bool = bool(d["done"])
		var mark := UIKit.label("✓" if is_done else "○", 13,
				UIKit.COL_WIN if is_done else Data.COL_SUB, true)
		mark.custom_minimum_size = Vector2(14, 0)
		row.add_child(mark)
		var nm_l := UIKit.label(str(d["name"]), 13,
				UIKit.COL_TEXT if is_done else Data.COL_SUB, is_done)
		nm_l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		nm_l.clip_text = true
		row.add_child(nm_l)
		var pct_l := UIKit.label("已达成" if is_done else "%d%%" % int(round(float(d["ratio"]) * 100.0)),
				12, Data.COL_SUB)
		row.add_child(pct_l)
		_extra.add_child(row)


func _species_id_by_name(n: String) -> String:
	for sp in Data.SPECIES:
		if str(sp.get("name", "")) == n:
			return str(sp.get("id", ""))
	return ""


func close() -> void:
	visible = false


func _stat(k: String, v: String) -> void:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	var a := UIKit.label(k, 14, Data.COL_SUB)
	a.custom_minimum_size = Vector2(120, 0)
	row.add_child(a)
	var b := UIKit.label(v, 14, UIKit.COL_TEXT, true)
	b.add_theme_font_override("font", UIKit.num_font())
	row.add_child(b)
	_stats.add_child(row)


func _clear(n: Node) -> void:
	for c in n.get_children():
		c.queue_free()


func _on_generate() -> void:
	var summary: Dictionary = _snap.get("summary", {})
	_edit.text = str(summary.get("text", ""))


func _on_publish(target: String) -> void:
	publish.emit(target, _edit.text.strip_edges(), _card)


func _on_publish_none() -> void:
	closed.emit()
