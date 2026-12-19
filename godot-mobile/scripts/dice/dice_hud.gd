class_name DiceHud
extends Control
## 骰子桌 HUD：顶栏 / 她的身份卡 + 气泡 / 行动区（拨骰余量 + 就绪钮）/ 聊天条 / 记录抽屉。
##
## 分两批挂载（沿用改造前的震屏边界，不改观感）：
##   build_static(stage, rects)      → 顶栏、行动区、聊天条（不随震屏抖）
##   build_shaking(shake_root, rects) → 她的身份卡 + 聊天气泡（随震屏抖）
## 几何一律 UIKit.place / place_in 取视觉稿语义块，零手写坐标。
##
## 只发信号不做业务：rules/records/abandon/leave/ready/chat 交给宿主 dice.gd 接线。

signal rules_pressed
signal records_pressed
signal abandon_pressed
signal leave_pressed
signal ready_pressed
signal chat_submitted(text: String)

const NUDGE_MAX := 3

var balance_label: Label
var her_card: IdCard
var her_badge = null
var chat_stack: ChatStack
var btn_ready: LuxButton
var reroll_lbl: Label
var chat_input: LineEdit
var chat_send: LuxButton
var records_drawer: RecordsDrawer
var abandon_btn: LuxButton


## 不随震屏的部分：顶栏 / 行动区 / 聊天条。
func build_static(stage: Control, rects: Dictionary) -> void:
	_build_topbar(stage, rects)
	_build_action_area(stage, rects)
	_build_chat_bar(stage, rects)


## 随震屏的部分：她的身份卡 + 聊天气泡。
func build_shaking(shake_root: Control, rects: Dictionary) -> void:
	her_card = IdCard.new("her")
	UIKit.place(her_card, rects, "idcard_her")
	shake_root.add_child(her_card)
	her_card.name_label.text = AvatarView.display_name()
	her_card.state_label.text = "盯着骰杯偷笑"
	her_badge = her_card.make_badge()
	her_badge.set_state("待机", "IDLE")

	var br := UIKit.rect(rects, "bubble_her")
	chat_stack = ChatStack.new()
	chat_stack.http_base = Net.http_base
	chat_stack.position = br.position
	chat_stack.custom_minimum_size.x = br.size.x
	chat_stack.z_index = 5
	shake_root.add_child(chat_stack)


## 记录抽屉挂场景根（与各桌同款，独立于 stage 缩放）。
func build_records(root: Control) -> void:
	records_drawer = RecordsDrawer.new()
	root.add_child(records_drawer)
	records_drawer.load_more_requested.connect(func(sid: int, before: int) -> void:
		if before > 0:
			Net.send("game_messages", {"game_session_id": sid, "before_id": before, "limit": 20})
		else:
			Net.send("game_messages", {"game_session_id": sid, "limit": 20}))


func _build_topbar(stage: Control, rects: Dictionary) -> void:
	var icon := GameIcon.new("dice", 12, UIKit.COL_HER)
	icon.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	var tb := UIKit.topbar("骰子对决 · 与她拔河", icon)
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	stage.add_child(top)
	UIKit.place(top, rects, "topbar")
	top.size = Vector2(top.size.x, 48)
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])
	row.add_child(UIKit.volume_control())
	var rules_btn := LuxButton.new("ghost_dark", "玩法", "", "book", Vector2(0, 28), 13)
	rules_btn.icon_px = 16
	rules_btn.pressed.connect(func() -> void: rules_pressed.emit())
	row.add_child(rules_btn)
	var records_btn := LuxButton.new("ghost_dark", "记录", "", "chat", Vector2(0, 28), 13)
	records_btn.icon_px = 16
	records_btn.pressed.connect(func() -> void: records_pressed.emit())
	row.add_child(records_btn)
	abandon_btn = LuxButton.new("ghost_red", "放弃", "", "", Vector2(0, 28), 13)
	abandon_btn.visible = false
	abandon_btn.pressed.connect(func() -> void: abandon_pressed.emit())
	row.add_child(abandon_btn)
	var leave := LuxButton.new("ghost_dark", "离桌", "", "", Vector2(0, 28), 13)
	leave.pressed.connect(func() -> void: leave_pressed.emit())
	row.add_child(leave)


func _build_action_area(stage: Control, rects: Dictionary) -> void:
	var area := Control.new()
	UIKit.place(area, rects, "action")
	stage.add_child(area)
	var rc := PanelContainer.new()
	var rcsb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG, 12, 1.5)
	rc.add_theme_stylebox_override("panel", rcsb)
	# action 区子件一律 place_in 相对定位（真机踩过：绝对坐标会被父块再偏移一次，按钮落空）
	UIKit.place_in(rc, rects, "reroll_count", "action")
	area.add_child(rc)
	var rrow := HBoxContainer.new()
	rrow.add_theme_constant_override("separation", 12)
	rrow.alignment = BoxContainer.ALIGNMENT_CENTER
	rc.add_child(rrow)
	reroll_lbl = UIKit.label("拨骰 · 剩 --/%d" % NUDGE_MAX, 12, UIKit.COL_TEXT_2)
	rrow.add_child(reroll_lbl)

	btn_ready = LuxButton.new("gold", "就 绪", "", "play",
			UIKit.rect(rects, "btn_ready").size, 15)
	btn_ready.set_pad(true)
	btn_ready.icon_px = 18
	btn_ready.pressed.connect(func() -> void: ready_pressed.emit())
	UIKit.place_in(btn_ready, rects, "btn_ready", "action")
	area.add_child(btn_ready)


func _build_chat_bar(stage: Control, rects: Dictionary) -> void:
	var bar := Panel.new()
	var cr := UIKit.rect(rects, "chatline")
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
	row.offset_top = 6
	row.offset_bottom = -6
	row.add_theme_constant_override("separation", 10)
	bar.add_child(row)
	chat_input = LineEdit.new()
	chat_input.placeholder_text = "随时和她说句话…"
	chat_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	chat_input.add_theme_font_override("font", UIKit.font())
	chat_input.add_theme_font_size_override("font_size", 13)
	chat_input.add_theme_color_override("font_color", UIKit.COL_TEXT)
	chat_input.add_theme_color_override("font_placeholder_color", UIKit.COL_TEXT_3)
	var isb := UIKit.flat(UIKit.COL_NIGHT, UIKit.COL_BORDER_STRONG, 999, 1)
	isb.content_margin_left = 14
	isb.content_margin_right = 14
	chat_input.add_theme_stylebox_override("normal", isb)
	chat_input.add_theme_stylebox_override("focus",
			UIKit.flat(UIKit.COL_NIGHT, Color(UIKit.COL_HER, 0.35), 999, 1))
	chat_input.text_submitted.connect(func(_t: String) -> void: _submit_chat())
	row.add_child(chat_input)
	chat_send = LuxButton.new("pink", "", "", "play", Vector2(28, 28), 12)
	chat_send.capsule = true
	chat_send.radius = 14
	chat_send.icon_px = 12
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


func set_phase_badge(text: String) -> void:
	if her_badge != null:
		her_badge.set_state(text, "IDLE")


func set_her_state(text: String) -> void:
	her_card.state_label.text = text


func set_her_name() -> void:
	her_card.name_label.text = AvatarView.display_name()


func set_nudges(mine_left: int, her_left: int) -> void:
	reroll_lbl.text = "拨骰 · 剩 %d/%d" % [mine_left, NUDGE_MAX]
	her_card.state_label.text = "拨骰剩 %d 颗" % her_left


func set_ready_enabled(b: bool) -> void:
	btn_ready.disabled = not b


func set_abandon_visible(b: bool) -> void:
	abandon_btn.visible = b


func set_abandon_armed(armed: bool) -> void:
	abandon_btn.main_text = "确认放弃？" if armed else "放弃"
	abandon_btn._rebuild_content()
