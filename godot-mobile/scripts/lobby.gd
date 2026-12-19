extends Control
## 手机竖屏大厅（godot-mobile 独立工程）。720×1280 单画板，六卡纵列；六桌全部可进。
##
## 几何口径：卡片矩形取自 MobileLobbyLayout.RECTS（tools/mobile_mockup_lobby.html 提取），
## 禁手写外框坐标；卡内间距走容器与 UIKit 常量。桌面 godot-shell-src/lobby.gd 保持原样。

const LAY := preload("res://scripts/layout/lobby_layout.gd")

const CARDS := [
	{"key": "card_21", "name": "21 点", "meta": "对局 3–5 分钟", "icon": "spade", "available": true,
		"desc": "和她在同一张牌桌上比点数。押注、要牌、停牌，庄家是她养的电子发牌员。"},
	{"key": "card_cardbattle", "name": "卡牌战斗", "meta": "对局 5–8 分钟", "icon": "gem", "available": true,
		"desc": "轮流出牌的轻量对决。费用、护盾、绝境反杀——她会一边打一边嘴上不服输。"},
	{"key": "card_match3", "name": "消除战斗", "meta": "对局 4–6 分钟", "icon": "gem", "available": true,
		"desc": "三消就是攻击。消除越多，打得越疼；连击连到她开始耍赖。"},
	{"key": "card_pachinko", "name": "弹珠对决", "meta": "对局 5–8 分钟", "icon": "ball", "available": true,
		"desc": "和她在同一块弹珠板上斗心眼：你摆机关、她摆钉，三珠五把定胜负。"},
	{"key": "card_fishing", "name": "钓鱼对决", "meta": "对局 3–5 分钟", "icon": "fish", "available": true,
		"desc": "和她在同一片湖面斗耐心：忍过假咬、真咬提竿，把挣扎的大物遛进护网。"},
	{"key": "card_dice", "name": "骰子对决", "meta": "对局 3–6 分钟", "icon": "dice", "available": true,
		"desc": "拔河式摆骰：白骰摆进攻/防/术三槽，净差推线，先把标记推到她端点就赢。"},
]

var balance_label: Label
var _entered := false
var _cards: Array[Button] = []
var _unsupported: Control
var _unsupported_body: Label


func _ready() -> void:
	_build_greeting()
	_build_cards()
	_build_unsupported()


## 进大厅：拉一次全量状态（余额）。防重复订阅。
func on_enter() -> void:
	if not _entered:
		_entered = true
		Net.state_received.connect(_on_state)
		Net.persona_received.connect(func(_c: Dictionary) -> void: _refresh_name())
	Net.send("get_game_state")
	_refresh_name()


func _on_state(s: Dictionary) -> void:
	if balance_label != null:
		balance_label.text = _fmt_num(int(s.get("balance", 0)))


func _refresh_name() -> void:
	pass


func _build_greeting() -> void:
	var g := UIKit.rect(LAY.RECTS, "greeting")
	var box := PanelContainer.new()
	box.position = g.position
	box.size = g.size
	box.add_theme_stylebox_override("panel",
		UIKit.flat(UIKit.COL_PANEL, UIKit.COL_SEPARATOR, 14, 1))
	add_child(box)
	var row := HBoxContainer.new()
	row.set_anchors_preset(Control.PRESET_FULL_RECT)
	row.offset_left = 18
	row.offset_right = -18
	row.add_theme_constant_override("separation", 12)
	box.add_child(row)
	var title := UIKit.label("要玩哪一局？", 18, UIKit.COL_TEXT, true)
	row.add_child(title)
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(sp)
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])


func _build_cards() -> void:
	for cfg in CARDS:
		var card := _Card.new()
		card.setup(cfg)
		add_child(card)
		UIKit.place(card, LAY.RECTS, cfg["key"])
		_cards.append(card)
		# 未适配桌也可点：进手机专属提示页（不黑屏、不缩进横版）
		card.pressed.connect(_on_card.bind(cfg["key"]))


func _on_card(key: String) -> void:
	Sfx.play("chip")
	var cfg: Dictionary = {}
	for c in CARDS:
		if str(c["key"]) == key:
			cfg = c
			break
	if not bool(cfg.get("available", false)):
		_open_unsupported(str(cfg.get("name", "")))
		return
	if key == "card_dice":
		get_parent().call("show_dice")
	elif key == "card_21":
		get_parent().call("show_blackjack")
	elif key == "card_cardbattle":
		get_parent().call("show_cardbattle")
	elif key == "card_match3":
		get_parent().call("show_match3")
	elif key == "card_pachinko":
		get_parent().call("show_pachinko")
	elif key == "card_fishing":
		get_parent().call("show_fishing")


# ============================================================
# 未适配手机提示页（覆盖整屏，左上返回）
# ============================================================
func _build_unsupported() -> void:
	var page := Control.new()
	page.set_anchors_preset(Control.PRESET_FULL_RECT)
	page.visible = false
	add_child(page)
	_unsupported = page
	var bg := ColorRect.new()
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	bg.color = UIKit.COL_BG
	page.add_child(bg)

	var back := LuxButton.new("plank", "‹ 返回", "", "", Vector2(128, 48), 13)
	UIKit.place(back, LAY.RECTS, "unsupported_back")
	back.pressed.connect(_close_unsupported)
	page.add_child(back)

	var card := PanelContainer.new()
	UIKit.place(card, LAY.RECTS, "unsupported_card")
	card.add_theme_stylebox_override("panel",
		UIKit.flat(UIKit.COL_PANEL, UIKit.COL_SEPARATOR, 16, 1))
	page.add_child(card)
	var box := VBoxContainer.new()
	box.set_anchors_preset(Control.PRESET_FULL_RECT)
	box.offset_left = 24
	box.offset_right = -24
	box.offset_top = 24
	box.offset_bottom = -24
	box.alignment = BoxContainer.ALIGNMENT_CENTER
	box.add_theme_constant_override("separation", 14)
	card.add_child(box)

	var title := UIKit.label("该桌暂未适配手机", 20, UIKit.COL_TEXT, true)
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	box.add_child(title)
	_unsupported_body = UIKit.label("", 14, UIKit.COL_TEXT_2)
	_unsupported_body.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_unsupported_body.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_unsupported_body)


func _open_unsupported(name: String) -> void:
	_unsupported_body.text = "%s\n请在电脑端游玩" % name
	_unsupported.visible = true


func _close_unsupported() -> void:
	_unsupported.visible = false


func _unhandled_input(event: InputEvent) -> void:
	if _unsupported != null and _unsupported.visible \
			and (event.is_action_pressed("ui_escape_shell")
				or event.is_action_pressed("ui_cancel")):
		_close_unsupported()
		get_viewport().set_input_as_handled()


func _fmt_num(v) -> String:
	var s := str(int(v))
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return s + out


## 整卡 Button 基底：surface 底 + 1px hairline + 14 圆角；置灰卡 disabled。
class _Card extends Button:
	var cfg: Dictionary = {}
	var strap_color: Color = UIKit.COL_HER

	func setup(c: Dictionary) -> void:
		cfg = c
		focus_mode = Control.FOCUS_ALL
		for st in ["normal", "hover", "pressed", "disabled", "focus"]:
			add_theme_stylebox_override(st, StyleBoxEmpty.new())
		# 未适配桌保持可点（进提示页），置灰只靠 _draw 配色表达，不挂 disabled 阻断点击
		_build()

	func _build() -> void:
		var avail := bool(cfg["available"])
		var strap: Color = strap_color if avail else UIKit.COL_BORDER_STRONG
		# 顶部 4px 语义色带
		var strap_p := Panel.new()
		strap_p.set_anchors_preset(Control.PRESET_TOP_WIDE)
		strap_p.offset_left = 0
		strap_p.offset_right = 0
		strap_p.offset_bottom = 4
		strap_p.mouse_filter = Control.MOUSE_FILTER_IGNORE
		strap_p.add_theme_stylebox_override("panel",
			UIKit.flat(strap, Color.TRANSPARENT, 0, 0))
		add_child(strap_p)
		# 图标槽 64×64
		var ic := Panel.new()
		ic.position = Vector2(24, 43)
		ic.size = Vector2(64, 64)
		ic.mouse_filter = Control.MOUSE_FILTER_IGNORE
		ic.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_FILL_4, Color.TRANSPARENT, 10, 0))
		add_child(ic)
		var icc := CenterContainer.new()
		icc.set_anchors_preset(Control.PRESET_FULL_RECT)
		icc.mouse_filter = Control.MOUSE_FILTER_IGNORE
		icc.add_child(GameIcon.new(cfg["icon"], 36,
			strap if avail else UIKit.COL_TEXT_3))
		ic.add_child(icc)
		# 文案列
		var title_col := UIKit.COL_TEXT if avail else UIKit.COL_TEXT_4
		var desc_col := UIKit.COL_TEXT_2 if avail else UIKit.COL_TEXT_3
		var t := UIKit.label(cfg["name"], 19, title_col, true)
		t.position = Vector2(112, 28)
		t.size = Vector2(360, 28)
		add_child(t)
		var ds_box := PanelContainer.new()
		ds_box.add_theme_stylebox_override("panel", StyleBoxEmpty.new())
		ds_box.position = Vector2(112, 62)
		ds_box.size = Vector2(380, 44)
		ds_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var ds := UIKit.label(cfg["desc"], 13, desc_col)
		ds.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		ds.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		ds.clip_contents = true
		ds.max_lines_visible = 2
		ds.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		ds_box.add_child(ds)
		add_child(ds_box)
		var meta := UIKit.label(cfg["meta"], 11, UIKit.COL_TEXT_3)
		meta.position = Vector2(112, 118)
		add_child(meta)
		# 右侧 CTA / 占位标签
		if avail:
			var btn := LuxButton.new("plank", "开始游戏", "", "play", Vector2(120, 36), 13)
			btn.icon_px = 13
			btn.radius = 16
			btn.focus_mode = Control.FOCUS_NONE
			btn.position = Vector2(size.x - 144, 57)
			add_child(btn)
		else:
			var tag := PanelContainer.new()
			tag.add_theme_stylebox_override("panel",
				UIKit.flat(UIKit.COL_FILL_4, Color.TRANSPARENT, 999, 0))
			tag.position = Vector2(size.x - 176, 57)
			tag.size = Vector2(152, 36)
			tag.mouse_filter = Control.MOUSE_FILTER_IGNORE
			var tl := UIKit.label("暂未适配", 12, UIKit.COL_TEXT_3)
			tl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			tag.add_child(tl)
			add_child(tag)

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var bg := UIKit.COL_FILL_4 if not bool(cfg.get("available", false)) else UIKit.COL_PANEL
		draw_style_box(UIKit.flat(bg, Color(0, 0, 0, 0.08), 14, 1), r)
		if has_focus():
			var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 17, 3)
			draw_style_box(ring, r.grow(3.0))
