extends Control
## 大厅 —— 2026-12-05 HIG G 批：吃 hig-v3 定稿几何（LobbyLayout.RECTS，1440×900）+
## §7.2 视觉语言 + D 批键盘可达（卡片 Button 基底 / FOCUS_ALL / 自绘 3px 焦点环）。
## 结构誊抄：顶栏 h48 / 暖木毛毡牌桌（FeltTable）/ 招牌 Hallmark / 双人角 ID 卡 +
## 在线徽章 + 她的气泡 / 七卡 4+3（308×208）/ 我的 ID 卡 / 提示胶囊 / 聊天条。
##
## 余额来源：后端 game_state 快照自带 balance（无对局时 get_game_state 也返回，
## 见 games/service.py state_payload 的"游戏外壳"）——WS 有真钱包数据，非占位。
##
## 几何口径：所有块位置/尺寸一律经 UIKit.place/rect 取 LobbyLayout.RECTS，禁止手写坐标；
## 卡内坐标（槽 20,36 / 标题 100,38 / 描述 20,112 / foot 底边）对稿 hig-v3/lobby.html。

var balance_label: Label          # 顶栏金币胶囊
var corner_me_status: Label       # 我的 ID 卡余额计数 pill
var conn_label_ref: Label         # 顶栏连接状态文案（11px caption）
var _conn_dot: Panel              # 顶栏连接状态 6px 状态点
var her_card: IdCard              # 她 · ID 卡（名字接 persona 真名，步3b）
var bj_btn: LuxButton             # 21点卡按钮：有未完成对局时改"回到牌桌"+软垫 CTA
var m3_btn: LuxButton             # 消除战斗卡按钮：同理"回到对局"
var cb_btn: LuxButton             # 卡牌战斗卡按钮：残局"回到牌桌"（Web 桥接由宿主恢复）
var pk_btn: LuxButton             # 弹珠对决卡按钮：残局"回到牌桌"（G5 批4 同款）
var fs_btn: LuxButton             # 钓鱼对决卡按钮：残局"回到牌桌"（G6 批5 同款）
var dc_btn: LuxButton             # 骰子对决卡按钮：残局"回到牌桌"（G7 批5 同款）
var flags := {}                   # kind -> 右上 6px 未完成圆点 Panel（稿 .card .dot）
var _cards: Array[Button] = []    # 七张卡（Tab 顺序 = 行序；on_enter 焦点落第一张可玩卡）
var _entered := false


func _ready() -> void:
	add_child(NightSky.new())
	# 暖木长桌（稿 .table；毡面由 FeltTable 内件按 10px 木沿内衬，与 layout felt 块同值）
	var table := FeltTable.new("")
	UIKit.place(table, LobbyLayout.RECTS, "table")
	add_child(table)
	_build_topbar()
	_build_corners()
	_build_head()
	_build_cards()
	_build_notice()
	_build_chatline()


func _build_topbar() -> void:
	var tb := UIKit.topbar("游戏大厅 · AI-girl 游戏室", GameIcon.new("dot", 10))
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	add_child(top)
	UIKit.place(top, LobbyLayout.RECTS, "topbar")
	# 金币胶囊（稿 .coinpill）
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])
	row.add_child(UIKit.volume_control())
	# 游戏修复D4（2026-10-04 拍板）：大厅层「玩法」按钮已删——原写死 RulesOverlay.new("blackjack")
	# 只会讲 21点规则（注释自称过渡态未收口），而五桌内均有各自规则入口（RulesOverlay 同源），
	# 大厅不再设玩法教程入口；topbar 行内流式布局少一控件自动收缩，无 layout/几何常量残留。
	# 连接状态（§7.1：6px 状态点 + 11px caption；成功 COL_WIN / 失败 COL_LOSE）
	var conn_row := HBoxContainer.new()
	conn_row.add_theme_constant_override("separation", 6)
	_conn_dot = Panel.new()
	_conn_dot.custom_minimum_size = Vector2(6, 6)
	_conn_dot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	conn_row.add_child(_conn_dot)
	conn_label_ref = UIKit.label("", 11, UIKit.COL_TEXT_3)
	conn_row.add_child(conn_label_ref)
	row.add_child(conn_row)


func _build_corners() -> void:
	# v2 稿 §6：双人角 = ID 卡（她=主色框；我=钢青框 + 余额计数）
	var her_card := IdCard.new("her")
	UIKit.place(her_card, LobbyLayout.RECTS, "idcard_her")
	add_child(her_card)
	# 名字接 persona 真名（主窗 applyPersona 同源；取不到兜底"她"，步3b 前的占位名清除）
	her_card.name_label.text = AvatarView.display_name()
	self.her_card = her_card
	her_card.state_label.text = "想玩游戏了"
	# 在线徽章：定稿 badge_her 块 48×48 圆、primary-soft 底 + primary 35% 边。
	# 字色取 COL_TEXT 而非 COL_HER：11px 小字压同色系淡底在 light/dusk 都只有 ~2.5:1，
	# 违反规范 §9（小字 ≥4.5:1）；her 色改由描边+淡底承担，文字保证可读。
	# 旧 WaxBadge 火漆件（56px 旋转 8°）属拟物稿，大厅不挂；IdCard.make_badge 保留给其它场景。
	var badge := PanelContainer.new()
	var bsb := UIKit.flat(UIKit.COL_ACCENT_SOFT, Color(UIKit.COL_HER, 0.35), 999, 1)
	# 48px 圆里只剩 ~26px 可用宽，默认 10px 内边距会把「在线」挤出圆周（左溢出）；
	# 内边距归零 + 文字水平/垂直居中，保证字在圆周内居中。
	bsb.content_margin_left = 0
	bsb.content_margin_right = 0
	bsb.content_margin_top = 0
	bsb.content_margin_bottom = 0
	badge.add_theme_stylebox_override("panel", bsb)
	var online_l := UIKit.label("在线", 11, UIKit.COL_TEXT, true)
	online_l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	online_l.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	badge.add_child(online_l)
	add_child(badge)
	UIKit.place(badge, LobbyLayout.RECTS, "badge_her")
	# 她的气泡：bubble_her 块 200×40，surface 面 + 1px hairline + r-lg 14
	var bubble := PanelContainer.new()
	bubble.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_PANEL, Color(0, 0, 0, 0.06), 14, 1))
	bubble.add_child(UIKit.label("要玩哪一局？", 13, UIKit.COL_TEXT_2))
	add_child(bubble)
	UIKit.place(bubble, LobbyLayout.RECTS, "bubble_her")
	# 我：名字/状态词 + 余额计数 pill（真实数据，_on_state 刷新）
	var me_card := IdCard.new("me")
	UIKit.place(me_card, LobbyLayout.RECTS, "idcard_me")
	add_child(me_card)
	me_card.state_label.text = "余额"
	var cnt := IdCard.count_pill("--")
	corner_me_status = cnt[1]
	me_card.add_row().add_child(cnt[0])


## 进大厅：拉一次全量状态（余额 + 是否有未完成对局可回到牌桌）。
## 防重复连接信号：Control 常驻（切换只是 visible），只在第一次进时订阅。
func on_enter() -> void:
	if not _entered:
		_entered = true
		Net.state_received.connect(_on_state)
		Net.connection_changed.connect(_on_conn)
		Net.persona_received.connect(_on_persona)
	Net.send("get_game_state")
	_set_conn(Net.connected)
	# D 批键盘可达：焦点落第一张可玩卡（Tab 序 = 七卡行序）
	for c in _cards:
		if not c.disabled:
			c.grab_focus()
			break


## persona 下发（含换头像广播）：她的名签跟真名（头像纹理由 AvatarView 组刷新）
func _on_persona(_card: Dictionary) -> void:
	her_card.name_label.text = AvatarView.display_name()


func _on_state(s: Dictionary) -> void:
	var txt := _fmt_num(s.get("balance", 0))
	balance_label.text = txt
	if corner_me_status != null:
		corner_me_status.text = txt
	# 未完成对局恢复入口（对齐 DOM 版大厅"回到牌桌"）：稿「昨晚没打完」圆点 + 唯一软垫 CTA
	var active := bool(s.get("active", false))
	var gt := str(s.get("game_type", ""))
	if bj_btn != null:
		var resumable := active and gt == "blackjack"
		bj_btn.main_text = "回到牌桌" if resumable else "开始游戏"
		bj_btn._rebuild_content()
		bj_btn.set_pad(resumable)
		_show_flag("bj", resumable)
	if m3_btn != null:
		var m3_resume := active and gt == "match3"
		m3_btn.main_text = "回到对局" if m3_resume else "开始游戏"
		m3_btn._rebuild_content()
		m3_btn.set_pad(m3_resume)
		_show_flag("m3", m3_resume)
	if cb_btn != null:
		var cb_resume := active and gt == "cardbattle"
		cb_btn.main_text = "回到牌桌" if cb_resume else "开始游戏"
		cb_btn._rebuild_content()
		cb_btn.set_pad(cb_resume)
		_show_flag("cards", cb_resume)
	if pk_btn != null:
		var pk_resume := active and gt == "pachinko"
		pk_btn.main_text = "回到牌桌" if pk_resume else "开始游戏"
		pk_btn._rebuild_content()
		pk_btn.set_pad(pk_resume)
		_show_flag("pk", pk_resume)
	if fs_btn != null:
		var fs_resume := active and gt == "fishing"
		fs_btn.main_text = "回到牌桌" if fs_resume else "开始游戏"
		fs_btn._rebuild_content()
		fs_btn.set_pad(fs_resume)
		_show_flag("fish", fs_resume)
	if dc_btn != null:
		var dc_resume := active and gt == "dice"
		dc_btn.main_text = "回到牌桌" if dc_resume else "开始游戏"
		dc_btn._rebuild_content()
		dc_btn.set_pad(dc_resume)
		_show_flag("dice", dc_resume)


func _show_flag(kind: String, on: bool) -> void:
	if flags.has(kind) and is_instance_valid(flags[kind]):
		flags[kind].visible = on


func _on_conn(ok: bool) -> void:
	_set_conn(ok)


func _set_conn(ok: bool) -> void:
	if conn_label_ref == null:
		return
	if ok:
		conn_label_ref.text = "已连接"
		conn_label_ref.add_theme_color_override("font_color", UIKit.COL_WIN)
		_paint_dot(UIKit.COL_WIN)
	else:
		conn_label_ref.text = "连接中…"
		conn_label_ref.add_theme_color_override("font_color", UIKit.COL_LOSE)
		_paint_dot(UIKit.COL_LOSE)


func _paint_dot(c: Color) -> void:
	if _conn_dot == null:
		return
	_conn_dot.add_theme_stylebox_override("panel",
			UIKit.flat(c, Color.TRANSPARENT, 3, 0))


func _fmt_num(v) -> String:
	var s := str(int(v))
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return s + out


func _build_head() -> void:
	# 稿 .lb-head = in-world 金字招牌（暖栗酒馆 + 副题，见 Hallmark 组件）
	var head := Hallmark.new("暖栗酒馆", "和她玩一把 · 挑一局她就坐在对面")
	add_child(head)
	UIKit.place(head, LobbyLayout.RECTS, "lobby_head")
	head.size.y = 0   # 高度内容自撑，仅锚定块位置（宽=块宽居中）


func _build_notice() -> void:
	# 稿 .lb-notice：mat_popover 底 + separator 边 + r-full 胶囊，11px 居中
	var board := PanelContainer.new()
	board.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_MAT_POPOVER, UIKit.COL_SEPARATOR, 999, 1))
	var lab := UIKit.label("点一张卡开始 · 她的牌桌一直留着你的位置", 11, UIKit.COL_TEXT_2)
	lab.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	board.add_child(lab)
	add_child(board)
	UIKit.place(board, LobbyLayout.RECTS, "lobby_notice")


func _build_chatline() -> void:
	# 稿 .chatline：贴底通栏 surface 条 + 1px 上边（h=48）；输入 36 高 r-full，发送 32×32 圆。
	# 大厅无 ChatStack 回复渲染（聊天接线属新功能，本轮不动后端/不加功能）：输入与发送钮
	# 本轮只誊抄视觉，置 disabled；接入大厅聊天流另案（与五桌 _send_chat_text 同款路径）。
	var bar := Panel.new()
	add_child(bar)
	UIKit.place(bar, LobbyLayout.RECTS, "chatline")
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_SEPARATOR, 0, 1)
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
	row.add_theme_constant_override("separation", 8)
	bar.add_child(row)
	var inp := LineEdit.new()
	inp.placeholder_text = "和她说点什么…"
	inp.editable = false
	inp.custom_minimum_size = Vector2(0, 36)
	inp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	inp.add_theme_font_override("font", UIKit.font())
	inp.add_theme_font_size_override("font_size", 13)
	inp.add_theme_color_override("font_placeholder_color", UIKit.COL_TEXT_3)
	var isb := UIKit.flat(UIKit.COL_FILL_4, Color.TRANSPARENT, 999, 0)
	isb.content_margin_left = 14
	isb.content_margin_right = 14
	inp.add_theme_stylebox_override("normal", isb)
	inp.add_theme_stylebox_override("focus", isb)
	row.add_child(inp)
	var send := LuxButton.new("her", "", "", "play", Vector2(32, 32), 12)
	send.capsule = true
	send.radius = 16
	send.icon_px = 14
	send.disabled = true
	row.add_child(send)


func _build_cards() -> void:
	# 稿 lb-grid 4+3 平衡阵（2026-12-13 七卡重排，layout 推导见 lobby_layout.gd 头注）：
	# 行1 = 21点/卡战/消除/弹珠，行2 = 钓鱼对决/独自垂钓/骰子对决。
	# 色带取 §2.6 语义 fill 色：21点=primary(COL_HER)、卡战=info(COL_ME_FILL)、
	# 消除=success(COL_WIN_FILL)、弹珠=orange(warning_fill)、钓鱼=teal 兜底湖面顶色、
	# 独自垂钓=teal_fill（同一片水，比对决浅一档区分「一个人」）。
	_game_card("card_21", "bj", "21 点", "对局 3–5 分钟", "spade",
			UIKit.COL_HER,
			"同一张牌桌比点数：押注、要牌、停牌，庄家是她养的。", true)
	_game_card("card_cardbattle", "cards", "卡牌战斗", "对局 5–8 分钟", "gem",
			UIKit.COL_ME_FILL,
			"轮流出牌的轻量对决：费用、护盾、绝境反杀，她嘴上不服输。", true)
	_game_card("card_match3", "m3", "消除战斗", "对局 4–6 分钟", "gem",
			UIKit.COL_WIN_FILL,
			"三消就是攻击：消除越多打得越疼，连击连到她耍赖。", true)
	_game_card("card_pachinko", "pk", "弹珠对决", "对局 5–8 分钟", "ball",
			_warning_fill(),
			"同一块弹珠板上斗心眼：你摆机关她摆钉，五把定胜负。", true)
	# teal_fill 未进 UIKit 静态板（不许改 ui_kit）：按任务兜底取湖面顶色 COL_FISH_WATER_TOP。
	_game_card("card_fishing", "fish", "钓鱼对决", "对局 3–5 分钟", "fish",
			UIKit.COL_FISH_WATER_TOP,
			"同一片湖面斗耐心：忍过假咬、真咬提竿，把大物遛进护网。", true)
	# 独自垂钓（2026-12-13 P2）：同一片水的单人模式，走 ?game=fishing_solo 那张场景。
	_game_card("card_fishing_solo", "fish_solo", "独自垂钓", "单局 3–6 分钟", "book",
			_teal_fill(),
			"一个人也能下竿：抛竿、遛鱼、收鱼拓，39 种鱼补齐图鉴。", true,
			"res://assets/fishing/sky/lobby_cover_krea.png")
	_game_card("card_dice", "dice", "骰子对决", "对局 3–6 分钟", "dice",
			_warning_fill(),
			"拔河式摆骰：白骰摆进三槽，净差推线，先到她端点就赢。", true)


## 开始游戏：挂在本脚本（lobby 是 Main 的直接子节点），get_parent() 才是 Main。
## 之前把连接写在按钮 lambda 里，get_parent() 取到的是按钮所在 VBox，
## call("show_blackjack") 落空（控制台报错、界面无响应）——点击链路断裂根因。
func _start_game(kind: String) -> void:
	Sfx.play("chip")
	match kind:
		"m3":
			get_parent().call("show_match3")
		"cards":
			get_parent().call("show_cardbattle")
		"pk":
			get_parent().call("show_pachinko")
		"fish":
			get_parent().call("show_fishing")
		"fish_solo":
			get_parent().call("show_fishing_solo")
		"dice":
			get_parent().call("show_dice")
		_:
			get_parent().call("show_blackjack")


## warning_fill 语义色：UIKit 静态板未登记 warning_fill（与 teal_fill 同因，不许改 ui_kit），
## 直读 ThemeTokens.t 当前主题值；离线兜底 #FF9500。
static func _warning_fill() -> Color:
	return ThemeTokens.t.get("warning_fill", Color("ff9500"))


## teal_fill 语义色：同上，直读主题；离线兜底 teal。
static func _teal_fill() -> Color:
	return ThemeTokens.t.get("teal_fill", Color("2aa198"))


## 游戏卡（§7.2 / D 批）：Button 基底（FOCUS_ALL，Enter/Space 走 pressed），surface 底 +
## r-lg 14 + 1px rgba(0,0,0,.08) hairline（elev-1 一部分，不回 1.5px 墨线）；顶部 4px
## 语义色带；图标 48 在 64×64 fill-4 r-md 槽；标题 17/600；描述 13 最多两行；meta 11；
## CTA 胶囊 h32；右上 6px 橙点 + tooltip。hover 抬升 2px / 220ms CUBIC OUT，press 回落 0。
## 不可玩卡 disabled：fill-4 底 + text-4 字（不用 opacity 压暗）。
## 改版删除（§3.9 已完成，不重做）：1.5px 墨线边、4px 黑厚度底边、旋转 3° 金旗贴纸、
## hover 抬升 5px + TRANS_BACK 过冲。
func _game_card(rect_key: String, kind: String, name_: String, meta_text: String,
		icon_kind: String, strap: Color, desc: String, available: bool, cover := "") -> void:
	var card := GameCard.new()
	card.strap_color = strap
	card.is_disabled = not available
	card.focus_mode = Control.FOCUS_ALL
	for st in ["normal", "hover", "pressed", "disabled", "focus"]:
		card.add_theme_stylebox_override(st, StyleBoxEmpty.new())
	add_child(card)
	UIKit.place(card, LobbyLayout.RECTS, rect_key)
	var base_y := UIKit.rect(LobbyLayout.RECTS, rect_key).position.y
	# 卡宽来自 layout（4+3 后 308）：卡内块宽度一律由卡宽推导，700 宽换 400 不重排版
	var w := card.size.x
	_cards.append(card)

	if available:
		card.pressed.connect(_start_game.bind(kind))
		card.mouse_entered.connect(func() -> void:
			if LuxButton.reduce_motion:
				return
			var tw := create_tween()
			tw.tween_property(card, "position:y", base_y - 2.0, 0.22) \
					.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT))
		card.mouse_exited.connect(func() -> void:
			if LuxButton.reduce_motion:
				return
			var tw := create_tween()
			tw.tween_property(card, "position:y", base_y, 0.22) \
					.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT))
	else:
		card.disabled = true

	# 「昨晚没打完」标记：右上角 6px 橙点 + tooltip（旧金旗/胶囊标签已删）
	var dot := Panel.new()
	dot.add_theme_stylebox_override("panel",
			UIKit.flat(_warning_fill(), Color.TRANSPARENT, 3, 0))
	dot.position = Vector2(card.size.x - 14.0 - 6.0, 14.0)
	dot.size = Vector2(6, 6)
	dot.mouse_filter = Control.MOUSE_FILTER_IGNORE
	dot.tooltip_text = "昨晚没打完"
	dot.visible = false
	card.add_child(dot)
	flags[kind] = dot

	# 顶部 4px 语义色带（左右满宽，下圆角 4）
	var strap_p := Panel.new()
	var ssb := UIKit.flat(strap if available else UIKit.COL_BORDER_STRONG,
			Color.TRANSPARENT, 0, 0)
	ssb.corner_radius_top_left = 14
	ssb.corner_radius_top_right = 14
	ssb.corner_radius_bottom_left = 4
	ssb.corner_radius_bottom_right = 4
	strap_p.add_theme_stylebox_override("panel", ssb)
	strap_p.mouse_filter = Control.MOUSE_FILTER_IGNORE
	strap_p.set_anchors_preset(Control.PRESET_TOP_WIDE)
	strap_p.offset_left = 0
	strap_p.offset_right = 0
	strap_p.offset_bottom = 4
	card.add_child(strap_p)

	# 封面图（P9）：可选参数。照片只铺卡片上半（y=4..154），下半留给 foot/CTA，
	# 上面压一层白纱保证深色标题仍可读；卡宽/卡高与 4+3 布局都不动。
	if cover != "" and ResourceLoader.exists(cover):
		card.clip_contents = true
		var cimg := TextureRect.new()
		cimg.texture = load(cover)
		cimg.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		cimg.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		cimg.position = Vector2(0, 4)
		cimg.size = Vector2(w, 150)
		cimg.mouse_filter = Control.MOUSE_FILTER_IGNORE
		card.add_child(cimg)
		var scrim := Panel.new()
		scrim.add_theme_stylebox_override("panel",
				UIKit.flat(Color(1, 1, 1, 0.52), Color.TRANSPARENT, 0, 0))
		scrim.position = Vector2(0, 4)
		scrim.size = Vector2(w, 150)
		scrim.mouse_filter = Control.MOUSE_FILTER_IGNORE
		card.add_child(scrim)

	var title_col := UIKit.COL_TEXT if available else UIKit.COL_TEXT_4
	var desc_col := UIKit.COL_TEXT_2 if available else UIKit.COL_TEXT_4
	var meta_col := UIKit.COL_TEXT_3 if available else UIKit.COL_TEXT_4

	# 图标槽 64×64 fill-4 r-md 10（稿 .slot），图标 48×48 居中
	var ic := Panel.new()
	ic.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_FILL_4, Color.TRANSPARENT, 10, 0))
	ic.position = Vector2(20, 36)
	ic.size = Vector2(64, 64)
	ic.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var icc := CenterContainer.new()
	icc.set_anchors_preset(Control.PRESET_FULL_RECT)
	icc.mouse_filter = Control.MOUSE_FILTER_IGNORE
	icc.add_child(GameIcon.new(icon_kind, 48, strap if available else UIKit.COL_TEXT_3))
	ic.add_child(icc)
	card.add_child(ic)

	# 标题 17/600（稿 .tt，x=100 起）
	var t := UIKit.label(name_, 17, title_col, true)
	t.position = Vector2(100, 38)
	t.size = Vector2(w - 124, 26)
	card.add_child(t)

	# 描述 13 / label-2，最多两行（稿 .ds，y=112 起；宽 = 卡内内容宽 w−2×20；
	# 两行预算 36，foot 起于 y=156 不压 CTA；超出两行省略收口）。
	# 注：裸 Label 绝对定位不按显式宽度换行（探针实测会回弹到全文宽单行），必须外套
	# 容器约束宽度，故用 PanelContainer 定 (w−44)×40、Label 在其内 EXPAND_FILL 换行。
	var ds_box := PanelContainer.new()
	ds_box.add_theme_stylebox_override("panel", StyleBoxEmpty.new())
	ds_box.position = Vector2(20, 112)
	ds_box.size = Vector2(w - 44, 40)
	ds_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var ds := UIKit.label(desc, 13, desc_col)
	ds.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	ds.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	ds.clip_contents = true
	ds.max_lines_visible = 2
	ds.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	ds_box.add_child(ds)
	card.add_child(ds_box)

	# foot：meta 左下 + CTA 右下 h32（稿 .meta / .cta）
	var foot := HBoxContainer.new()
	foot.set_anchors_preset(Control.PRESET_BOTTOM_WIDE)
	foot.offset_left = 20
	foot.offset_right = -20
	foot.offset_top = -52
	foot.offset_bottom = -20
	foot.add_theme_constant_override("separation", 10)
	card.add_child(foot)
	foot.add_child(UIKit.label(meta_text, 11, meta_col))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	foot.add_child(sp)

	if available:
		# CTA 默认 = 次按钮（plank：fill_3 底 + text 字）；仅残局可继续那张 _on_state 里
		# set_pad(true) 升 Primary（primary_solid 底白字）。注意共享 LuxButton 的 capsule 标志
		# 会强制走实色圆钮档（HER_SOLID/ME_FILL），次按钮因此不置 capsule，radius=16 取
		# 32 高钮的圆胶囊观感；不改共享组件。
		var btn := LuxButton.new("plank", "开始游戏", "", "play", Vector2(0, 32), 13)
		btn.icon_px = 13
		btn.radius = 16
		# Tab 序只留整卡（卡片自身即焦点目标），内嵌 CTA 不参与 Tab
		btn.focus_mode = Control.FOCUS_NONE
		match name_:
			"21 点":
				bj_btn = btn
			"消除战斗":
				m3_btn = btn
			"卡牌战斗":
				cb_btn = btn
			"弹珠对决":
				pk_btn = btn
			"钓鱼对决":
				fs_btn = btn
		btn.pressed.connect(_start_game.bind(kind))
		foot.add_child(btn)
	else:
		var btn := LuxButton.new("ghost_dark", "敬请期待", "", "", Vector2(96, 32), 13)
		btn.disabled = true
		foot.add_child(btn)


## 整卡 Button 基底：自绘面 + 3px focus_ring 外环（main.gd 主题给裸 Button 的 focus
## stylebox 已被上面的 Empty 覆盖，环必须自绘）。悬停/按压抬回落由 builder 的 tween 管。
class GameCard extends Button:
	var strap_color := UIKit.COL_HER
	var is_disabled := false

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var bg := UIKit.COL_FILL_4 if is_disabled else UIKit.COL_PANEL
		draw_style_box(UIKit.flat(bg, Color(0, 0, 0, 0.08), 14, 1), r)
		if has_focus() and not is_disabled:
			var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 17, 3)
			draw_style_box(ring, r.grow(3.0))
