class_name BlackjackHud
extends Control
## HUD 层（21点牌桌）：顶栏 / 双方 ID 卡 + 火漆徽章 / 聊天气泡组 / 聊天条 / 记录抽屉。
##
## 分两批挂载（沿用改造前的震屏边界，不改观感；与 dice v2 同构）：
##   build_static(stage, rects)      → 顶栏 / 聊天条（不随震屏抖）
##   build_shaking(felt, rects)      → 她的 ID 卡 + 聊天气泡组（随震屏抖）
##   build_records(root)             → 记录抽屉（挂场景根，独立于 stage 缩放）
##
## 只发信号不做业务：rules / records / abandon / leave / chat 交给宿主 blackjack.gd 接线。
## 几何一律 UIKit.place / place_in 取视觉稿语义块，零手写坐标。

signal rules_pressed
signal records_pressed
signal abandon_pressed
signal leave_pressed
signal chat_submitted(text: String)

var balance_label: Label
var her_card: IdCard
var my_card: IdCard
var chat_stack: ChatStack
var chat_input: LineEdit
var chat_send: LuxButton
var records_drawer: RecordsDrawer
var records_btn: LuxButton
var abandon_btn: LuxButton
var rules_btn: LuxButton
var shoe_row_label: Label
var hud_balance: Label
var hud_bet: Label
var hud_last: Label

var _rects: Dictionary = {}


func build_static(stage: Control, rects: Dictionary) -> void:
	_rects = rects
	_build_topbar(stage)
	_build_chat_bar(stage)


func build_shaking(felt: Control, rects: Dictionary) -> void:
	_rects = rects
	_build_her_card(felt)
	_build_my_card(felt)
	# 她头像角区对话气泡组（09-26 定案：回合台词 + 聊天回复统一在此堆叠）
	chat_stack = ChatStack.new()
	chat_stack.http_base = Net.http_base
	chat_stack.position = UIKit.rect_in(rects, "bubble_her", "table").position
	chat_stack.custom_minimum_size.x = UIKit.rect_in(rects, "bubble_her", "table").size.x
	felt.add_child(chat_stack)


func build_records(root: Control) -> void:
	records_drawer = RecordsDrawer.new()
	root.add_child(records_drawer)
	records_drawer.load_more_requested.connect(func(sid: int, before: int) -> void:
		if before > 0:
			Net.send("game_messages", {"game_session_id": sid, "before_id": before, "limit": 20})
		else:
			Net.send("game_messages", {"game_session_id": sid, "limit": 20}))


# ============================================================
# 静态构建
# ============================================================
func _build_topbar(stage: Control) -> void:
	var tb := UIKit.topbar("21点 · 与她对局", GameIcon.new("dot", 10))
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	stage.add_child(top)
	UIKit.place(top, _rects, "topbar")
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])
	row.add_child(UIKit.volume_control())

	rules_btn = LuxButton.new("ghost_dark", "玩法", "", "book", Vector2(0, 28), 13)
	rules_btn.icon_px = 16
	rules_btn.pressed.connect(func() -> void: rules_pressed.emit())
	row.add_child(rules_btn)

	records_btn = LuxButton.new("ghost_dark", "记录", "", "chat", Vector2(0, 28), 13)
	records_btn.icon_px = 16
	records_btn.pressed.connect(func() -> void: records_pressed.emit())
	row.add_child(records_btn)

	abandon_btn = LuxButton.new("danger", "放弃", "", "", Vector2(0, 28), 13)
	abandon_btn.visible = false
	abandon_btn.pressed.connect(func() -> void: abandon_pressed.emit())
	row.add_child(abandon_btn)

	var leave := LuxButton.new("ghost_dark", "离桌", "", "", Vector2(0, 28), 13)
	leave.pressed.connect(func() -> void: leave_pressed.emit())
	row.add_child(leave)


func _build_her_card(felt: Control) -> void:
	her_card = IdCard.new("her")
	UIKit.place_in(her_card, _rects, "idcard_her", "table")
	felt.add_child(her_card)
	her_card.name_label.text = AvatarView.display_name()
	her_card.state_label.text = "这局她坐庄"
	var shoe_row := her_card.add_row("牌靴")
	shoe_row_label = UIKit.label("6 副 · 剩 312 张", 12, UIKit.COL_GOLD, true)
	shoe_row.add_child(shoe_row_label)
	her_card.make_badge()


func _build_my_card(felt: Control) -> void:
	my_card = IdCard.new("me")
	UIKit.place_in(my_card, _rects, "idcard_me", "table")
	felt.add_child(my_card)
	my_card.state_label.text = "余额"
	var cnt := IdCard.count_pill("--")
	hud_balance = cnt[1]
	var crow := my_card.add_row()
	crow.add_child(cnt[0])
	var brow := my_card.add_row("押注")
	hud_bet = UIKit.label("-", 12, UIKit.COL_TEXT, true)
	brow.add_child(hud_bet)
	brow.add_child(UIKit.label("· 上一局", 11, UIKit.COL_TEXT_3))
	hud_last = UIKit.label("—", 12, UIKit.COL_GOLD, true)
	brow.add_child(hud_last)


func _build_chat_bar(stage: Control) -> void:
	var bar := Panel.new()
	var cr := UIKit.rect(_rects, "chatline")
	stage.add_child(bar)
	bar.position = cr.position
	bar.size = cr.size
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, 0, 1)
	sb.border_width_left = 0
	sb.border_width_right = 0
	sb.border_width_bottom = 0
	bar.add_theme_stylebox_override("panel", sb)
	var row := HBoxContainer.new()
	row.set_anchors_preset(Control.PRESET_FULL_RECT)
	row.offset_left = 16
	row.offset_right = -16
	row.offset_top = 8
	row.offset_bottom = -8
	row.add_theme_constant_override("separation", 10)
	bar.add_child(row)

	chat_input = LineEdit.new()
	chat_input.placeholder_text = "随时和她说句话…"
	chat_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	chat_input.add_theme_font_override("font", UIKit.font())
	chat_input.add_theme_font_size_override("font_size", 13)
	chat_input.add_theme_color_override("font_color", UIKit.COL_TEXT)
	chat_input.add_theme_color_override("font_placeholder_color", UIKit.COL_TEXT_3)
	chat_input.add_theme_color_override("caret_color", UIKit.COL_HER)
	var isb := UIKit.flat(UIKit.COL_NIGHT, UIKit.COL_BORDER_STRONG, 999, 1)
	isb.content_margin_left = 14
	isb.content_margin_right = 14
	chat_input.add_theme_stylebox_override("normal", isb)
	chat_input.add_theme_stylebox_override("focus",
			UIKit.flat(UIKit.COL_NIGHT, Color(UIKit.COL_HER, 0.35), 999, 1))
	chat_input.text_submitted.connect(func(_t: String) -> void: _submit_chat())
	row.add_child(chat_input)

	chat_send = LuxButton.new("pink", "", "", "play", Vector2(32, 32), 12)
	chat_send.capsule = true
	chat_send.radius = 14
	chat_send.icon_px = 14
	chat_send.pressed.connect(_submit_chat)
	row.add_child(chat_send)


func _submit_chat() -> void:
	if chat_input == null:
		return
	var t := chat_input.text.strip_edges()
	if t.is_empty():
		return
	chat_input.text = ""
	chat_submitted.emit(t)


# ============================================================
# 供宿主调用的小接口
# ============================================================
func set_balance(text: String) -> void:
	balance_label.text = text


func set_her_name() -> void:
	her_card.name_label.text = AvatarView.display_name()


func set_phase_badge(zh: String, en: String) -> void:
	if her_card != null and her_card.badge != null:
		her_card.badge.set_state(zh, en)
		her_card.badge.visible = zh != ""


func set_my_balance(text: String) -> void:
	hud_balance.text = text


func set_bet_row(bet_text: String, last_text: String) -> void:
	hud_bet.text = bet_text
	hud_last.text = last_text


func set_abandon_visible(b: bool) -> void:
	abandon_btn.visible = b
