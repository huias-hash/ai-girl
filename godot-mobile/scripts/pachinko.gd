extends Control
## 弹珠台对决（G5）—— Godot 表现层。逻辑权威在后端 games/pachinko.py（payload 契约
## G5 §6.4 批1 口径：phase=内部机值 betting/peg_turn/placing/dropping/settled/abandoned）。
## 板面自绘（PachinkoBoard，钉/槽/珠全按 payload 坐标经变换绘制）+ 回放器（航点抛物线
## 插值，不跑真物理）+ 三态操作流 + HUD；她的台词一律走 ChatStack 角区堆叠（09-26 惯例）。
## 视觉稿 pachinko_mockup_port.html（720×1280 竖屏）→ PachinkoLayout.RECTS 零魔数；
## 舞台 1:1 铺满、不平移不等比缩放，页面纵向流式堆叠（2026-12-11 竖屏改造）。
## 三态盖板锚上板面（bet/settled/abandoned_overlay）+ 比分柱「五把赛道」横轨 +
## 演出补齐（钉雨收尾震屏/浮字字号档/连锁板缘泛光 board.set_chain_glow 接线）。

const PHASE_TXT := {
	"betting": "等待下注", "peg_turn": "她摆钉", "placing": "布阵中",
	"dropping": "落珠中", "settled": "结算", "abandoned": "已弃局",
}
const BADGE_TXT := {
	"betting": ["待机", "IDLE"], "peg_turn": ["挑钉中", "PICKING"],
	"placing": ["已摆钉", "PEGS SET"], "dropping": ["落珠中", "DROPPING"],
	"settled": ["结算", "SETTLED"], "abandoned": ["已弃局", "FOLDED"],
}
const OUTCOME_TXT := {"win": "你赢了！", "lose": "你输了…", "draw": "平局 · 押注退还"}
# 终局照位慢放（§10）：settled 且 payload 带 last_timeline 时回放最后一珠的速度
const FINAL_SLOW := 0.6
# 传送门（引擎约束成对 0/2，backend/games/pachinko.py _do_place；批6.5 UX 成对布阵）
const WARP_ID := "warp_gate"

var snap: Dictionary = {}
var busy := false
var _entered := false
var _auto_start_pending := true
var pending_bet := 0
var _bet_min := 10
var _bet_cap := 1000
var _selected_item := ""        # 布阵中已点选的机关
var _warp_pending := ""         # 传送门成对布阵的 A 槽（待配对态，二点另一空槽才发请求）
var _prev_peg_sig := ""         # 上一 payload 的钉布局签名（识别她刚摆的新钉）
var _pending_replay_round := -1 # 正在回放（其结果暂不上比分柱）
var _chain_count := 0           # 本把机关触发累计（回放演出用）
var _final_replaying := false   # 终局照位慢放进行中（settled + last_timeline）
var _final_shown := false       # 终局结算板已上（settled 快照幂等，不重放不重上）
var bgm: AudioStreamPlayer      # 桌曲（批5 产出 bgm/pachinko_bgm.ogg；缺文件安全 no-op）

# 节点
var balance_label: Label
var board: PachinkoBoard
var her_card: IdCard
var her_badge = null            # IdCard.WaxBadge（内件，match3 同款不显式标注类型）
var her_total_pill: Label
var her_par_pill: Label
var my_card: IdCard
var my_cnt: Label
var my_bet_pill: Label
var chat_stack: ChatStack
var phase_pill_lbl: Label
var shake_root: Control
var fx_layer: Control
var hint_label: Label
var hint_box: PanelContainer
var inv_list: HBoxContainer
var inv_panel: VBoxContainer
var draft_row: HBoxContainer
var btn_drop: LuxButton
var btn_skip: LuxButton
# 三态盖板（稿 .pk-modal：下注/终局/弃局，锚在板上 bet/settled/abandoned_overlay 键，
# z 序 board 之上、fx_layer 之下；旧"居中于 controls 条"布局废止）
var bet_group: PanelContainer
var bet_cap_label: Label
var chip_wrappers: Array = []
var confirm_btn: LuxButton
var settled_group: PanelContainer
var settled_amt: Label
var same_btn: Button
var change_btn: Button
var abandoned_group: PanelContainer
var stay_btn: Button
var abandon_btn: LuxButton
var abandon_armed := false
# 结算板（把结算双色 / 终局换色复用同锚点）
var settle_plate: PanelContainer
var round_box: HBoxContainer
var cap_add: ScoreCap
var cap_mult: ScoreCap
var cap_gold: ScoreCap
var final_box: VBoxContainer
var final_main: Label
var final_sub: Label
var _settle_tw: Tween
var _plate_tw: Tween
# 比分柱
var bars: ScoreBars
var bars_me_ft: Label
var bars_her_ft: Label
# 外壳
var chat_input: LineEdit
var chat_send: LuxButton
var _chat_waiting := false
var records_drawer: RecordsDrawer   # 2026-12-05 改版：换共享组件
var rules_overlay: Control = null
var _shake_tw: Tween
var _stage_node: Control
var _rail: Control
var _last_chain_ms := -10000
# 深毡栏恒亮字基色（HIG C：白字 ≥.92，压 scrim 深衬底，不靠压暗背景蒙混）
const HINT_COL := Color(1, 1, 1, 0.92)


func _ready() -> void:
	add_child(NightSky.new())
	_build_stage()
	_build_topbar()
	_build_action_area()
	_build_chat_bar()
	_build_records_drawer()
	_build_bgm()
	fx_layer = Control.new()
	fx_layer.set_anchors_preset(Control.PRESET_FULL_RECT)
	fx_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage_node.add_child(fx_layer)


## 竖屏 1:1 容器：子件直接落 layout 矩形；不做横版整幅等比缩放（杜绝中段横条+上下留白）。
func _build_stage() -> void:
	_stage_node = Control.new()
	_stage_node.name = "Stage"
	_stage_node.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage_node.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(_stage_node)
	_apply_stage_scale()

	# 暖木托盘 + 缝线毡面（layout "table" 块；台呢印字留空）。
	# 毡面垫底（批6.5 bug②）：必须先于 shake_root 加入——后加者在上，曾把
	# 板/双方 ID 卡/比分柱/结算板/相位 pill 全盖住（震屏机制保留：只动 shake_root）
	var felt := FeltTable.new("")
	UIKit.place(felt, PachinkoLayout.RECTS, "table")
	_stage_node.add_child(felt)

	# 底部操作区深毡+木沿垫底（稿 .controls）。层级铁律：必须垫在 shake_root 之下
	# （同级后加者在上——曾挂 controls 内随 controls 后加，整块压死她卡/我卡/
	# 比分柱/结算板，返修 Bug1）；越界裁剪见 RailPlate（画层走被裁子层 RailCanvas）
	var rail := RailPlate.new()
	_rail = rail
	UIKit.place(rail, PachinkoLayout.RECTS, "controls")
	_stage_node.add_child(rail)

	shake_root = Control.new()
	shake_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	shake_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage_node.add_child(shake_root)

	# 深色绒面弹珠板（board 块；引擎 payload 坐标经板内变换自绘）
	board = PachinkoBoard.new()
	UIKit.place(board, PachinkoLayout.RECTS, "board")
	shake_root.add_child(board)
	board.slot_clicked.connect(_on_slot_clicked)
	board.peg_dropped.connect(_on_peg_dropped)
	board.wp_event.connect(_on_wp_event)
	board.ball_ended.connect(_on_ball_ended)
	board.replay_finished.connect(_on_replay_finished)

	_build_her_hud()
	_build_my_hud()
	_build_phase_pill()
	_build_settle_plate()
	_build_scorebars()

	# 她头像角区对话气泡组（09-26 三桌惯例：台词+聊天统一堆叠）
	var br := UIKit.rect(PachinkoLayout.RECTS, "bubble_her")
	chat_stack = ChatStack.new()
	chat_stack.http_base = Net.http_base
	chat_stack.position = br.position
	chat_stack.custom_minimum_size.x = br.size.x
	chat_stack.z_index = 5
	shake_root.add_child(chat_stack)


func _apply_stage_scale() -> void:
	# 竖屏：1:1 不缩放、不平移；几何全部来自 PachinkoLayout.RECTS。
	_stage_node.scale = Vector2.ONE
	_stage_node.position = Vector2.ZERO


## controls 块内本地矩形 → 画板绝对矩形（操作区子件挂 shake_root 时用）。
## 注：JSON 里 hint/inv_row/draft_row/btn_drop/btn_skip 存的就是 controls 内本地坐标，直接叠加。
func _ctl_abs(key: String) -> Rect2:
	var ctl := UIKit.rect(PachinkoLayout.RECTS, "controls")
	var r := UIKit.rect(PachinkoLayout.RECTS, key)
	return Rect2(ctl.position + r.position, r.size)


## 桌曲（match3 同款惯例：on_enter 播 / on_leave 停，恒定 -12dB 不受音量滑条控）。
## 批5 素材 bgm/pachinko_bgm.ogg；ResourceLoader.exists 先探——批5 未就位/旧导出
## 缺文件时保持静默 no-op（load 缺文件会在日志刷错）。
func _build_bgm() -> void:
	bgm = AudioStreamPlayer.new()
	var path := "res://bgm/pachinko_bgm.ogg"
	if ResourceLoader.exists(path):
		var stream: AudioStream = load(path)
		if stream != null and (stream is AudioStreamMP3 or stream is AudioStreamOggVorbis):
			stream.loop = true
		bgm.stream = stream
	bgm.volume_db = -12.0
	add_child(bgm)


func _build_topbar() -> void:
	var pk_icon := GameIcon.new("pk", 12, UIKit.COL_HER)
	# 顶栏 HBox 默认横纵双向拉伸会把方形图标拽成窄盒，pk 光晕圆心右偏，右缘被盒壁裁成单边竖条；
	# 横纵都约束回方形并居中（与铭牌同款 SIZE_SHRINK_CENTER）。
	pk_icon.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	pk_icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	var tb := UIKit.topbar("弹珠对决 · 与她对局", pk_icon)
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	_stage_node.add_child(top)
	UIKit.place(top, PachinkoLayout.RECTS, "topbar")
	top.size = Vector2(top.size.x, 48)   # HIG §7.1：顶栏高 44→48（layout 提取值仍 44，此处覆盖）
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])
	row.add_child(UIKit.volume_control())
	var rules_btn := LuxButton.new("ghost_dark", "玩法", "", "book", Vector2(0, 28), 13)
	rules_btn.icon_px = 16
	rules_btn.pressed.connect(_toggle_rules)
	row.add_child(rules_btn)
	var records_btn := LuxButton.new("ghost_dark", "记录", "", "chat", Vector2(0, 28), 13)
	records_btn.icon_px = 16
	records_btn.pressed.connect(_toggle_records)
	row.add_child(records_btn)
	abandon_btn = LuxButton.new("ghost_red", "放弃", "", "", Vector2(0, 28), 13)
	abandon_btn.visible = false
	abandon_btn.pressed.connect(_on_abandon_pressed)
	row.add_child(abandon_btn)
	var leave := LuxButton.new("ghost_dark", "离桌", "", "", Vector2(0, 28), 13)
	leave.pressed.connect(_go_lobby)
	row.add_child(leave)
	# hallmark v2：顶栏小铭牌（HIG 改版：panel 卡片底 + 金字；拟物木渐变自绘废止）
	var plaque := PanelContainer.new()
	var plaque_sb := UIKit.panel_sb(false, 10)
	plaque_sb.content_margin_left = 10
	plaque_sb.content_margin_right = 10
	plaque_sb.content_margin_top = 3
	plaque_sb.content_margin_bottom = 3
	plaque.add_theme_stylebox_override("panel", plaque_sb)
	plaque.add_child(UIKit.label(Hallmark.spaced("暖栗酒馆"), 9, UIKit.COL_PRIZE, true))
	plaque.custom_minimum_size = UIKit.rect(PachinkoLayout.RECTS, "hallmark").size
	plaque.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(plaque)
	row.move_child(plaque, 2)


func _build_her_hud() -> void:
	her_card = IdCard.new("her")
	# 画板绝对坐标（批6.5 bug② 现场二：旧 place_in("table") 是毡面本地坐标，
	# 却挂 stage 原点的 shake_root → 双卡再偏 table 原点 (12,52)；match3 同款用 place）
	UIKit.place(her_card, PachinkoLayout.RECTS, "idcard_her")
	shake_root.add_child(her_card)
	her_card.name_label.text = AvatarView.display_name()
	her_card.state_label.text = "盯着板子偷笑"
	var row1 := her_card.add_row("总分")
	var tp := IdCard.count_pill("◆ --")
	her_total_pill = tp[1]
	row1.add_child(tp[0])
	var row2 := her_card.add_row("本把线")
	var pp := IdCard.count_pill("线 --")
	her_par_pill = pp[1]
	row2.add_child(pp[0])
	her_badge = her_card.make_badge()
	her_badge.set_state("待机", "IDLE")


func _build_my_hud() -> void:
	my_card = IdCard.new("me")
	UIKit.place(my_card, PachinkoLayout.RECTS, "idcard_me")
	shake_root.add_child(my_card)
	my_card.state_label.text = "余额"
	var c1 := IdCard.count_pill("--")
	my_cnt = c1[1]
	my_card.add_row().add_child(c1[0])
	var c2 := IdCard.count_pill("押注 --")
	my_bet_pill = c2[1]
	my_card.add_row().add_child(c2[0])


func _build_phase_pill() -> void:
	var pill: PanelContainer = UIKit.pill("等待下注", 12, Color.WHITE,
			Color(0, 0, 0, 0.26), Color(1, 1, 1, 0.30), Vector2(16, 5))[0]
	UIKit.place(pill, PachinkoLayout.RECTS, "phasepill")
	shake_root.add_child(pill)
	phase_pill_lbl = pill.get_child(0)


## 把结算双色板（稿 .pk-settle：珠分蓝 × 连锁红 = 派彩金；终局同锚点换色）
func _build_settle_plate() -> void:
	settle_plate = PanelContainer.new()
	var sb := UIKit.flat(Color(0.055, 0.039, 0.11, 0.9), Color(UIKit.COL_PRIZE, 0.5), 10, 1)
	sb.content_margin_left = 14
	sb.content_margin_right = 14
	sb.content_margin_top = 8
	sb.content_margin_bottom = 8
	settle_plate.add_theme_stylebox_override("panel", sb)
	UIKit.place(settle_plate, PachinkoLayout.RECTS, "settle")
	settle_plate.visible = false
	settle_plate.mouse_filter = Control.MOUSE_FILTER_IGNORE
	shake_root.add_child(settle_plate)

	round_box = HBoxContainer.new()
	round_box.alignment = BoxContainer.ALIGNMENT_CENTER
	round_box.add_theme_constant_override("separation", 10)
	settle_plate.add_child(round_box)
	cap_add = ScoreCap.new()
	cap_add.set_score("0", "add", "珠分")
	round_box.add_child(cap_add)
	round_box.add_child(UIKit.label("×", 16, Color(1, 1, 1, 0.92), true))
	cap_mult = ScoreCap.new()
	cap_mult.set_score("1", "bust", "连锁")
	round_box.add_child(cap_mult)
	round_box.add_child(UIKit.label("=", 16, Color(1, 1, 1, 0.92), true))
	cap_gold = ScoreCap.new()
	cap_gold.set_score("+0", "win", "派彩")
	round_box.add_child(cap_gold)

	final_box = VBoxContainer.new()
	final_box.alignment = BoxContainer.ALIGNMENT_CENTER
	settle_plate.add_child(final_box)
	final_main = UIKit.label("", 20, UIKit.COL_PRIZE, true)
	final_main.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	final_box.add_child(final_main)
	final_sub = UIKit.label("", 11, Color(1, 1, 1, 0.92))
	final_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	final_box.add_child(final_sub)


## 比分柱 v2（稿 .pk-score：「五把赛道」横轨 + 她 par 金菱标 + 双端大数字，
## 替代五根灰条；轨体在 ScoreBars 内件按稿重绘）
func _build_scorebars() -> void:
	var panel := PanelContainer.new()
	var sb := UIKit.flat(Color(0, 0, 0, 0.30), UIKit.COL_STITCH, 10, 1)   # 稿 .pk-score 面/缝线边
	sb.content_margin_left = 10
	sb.content_margin_right = 10
	sb.content_margin_top = 3
	sb.content_margin_bottom = 3
	panel.add_theme_stylebox_override("panel", sb)
	UIKit.place(panel, PachinkoLayout.RECTS, "scorebars")
	shake_root.add_child(panel)
	var h := HBoxContainer.new()
	h.add_theme_constant_override("separation", 9)
	panel.add_child(h)
	h.add_child(_score_side("你", true))
	bars = ScoreBars.new()
	bars.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bars.size_flags_vertical = Control.SIZE_EXPAND_FILL
	h.add_child(bars)
	h.add_child(_score_side("她", false))


## 稿 .pk-score .side：小签 8px + 大数字 15px mono 800（你=info 混白 / 她=gold）
func _score_side(cap: String, me: bool) -> VBoxContainer:
	var v := VBoxContainer.new()
	v.alignment = BoxContainer.ALIGNMENT_CENTER
	v.add_theme_constant_override("separation", 0)
	var small := UIKit.label(cap, 8, Color(1, 1, 1, 0.92))
	small.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	v.add_child(small)
	var big := UIKit.label("0", 15,
			UIKit.COL_ME.lerp(Color.WHITE, 0.45) if me else UIKit.COL_PRIZE, true)
	big.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	if me:
		bars_me_ft = big
	else:
		bars_her_ft = big
	v.add_child(big)
	return v


func _build_action_area() -> void:
	# 稿 v2：右竖栏（controls 键名不变）= 深毡+木沿操作台，垫底 RailPlate 已在
	# _build_stage 挂到 shake_root 之下（返修 Bug1 的 z 序倒挂）；本容器只承担
	# hint/机关库/落珠/跳过/draft 的稿锚（place_in "controls"）。下注/终局/弃局
	# 三态盖板照稿 .pk-modal 锚在板面（bet/settled/abandoned_overlay 键，z 序
	# board 之上、fx_layer 之下），旧"居中于 controls 条"的布局废止。
	# 操作区子件直接挂 shake_root，按 controls 块本地矩形换算到画板绝对坐标（与卡战同范式，
	# 不依赖中间容器嵌套定位）；底部毡面垫底 RailPlate 已在 _build_stage 挂到 Stage。
	var controls := shake_root

	# ---- 下注盖板（稿 .pk-bet 104×102：小铭行 + 筹码 2×2 + 确认开局小钮）----
	bet_group = PanelContainer.new()
	var bsb := _modal_sb()
	bsb.content_margin_left = 6
	bsb.content_margin_right = 6
	bsb.content_margin_top = 2
	bsb.content_margin_bottom = 3
	bet_group.add_theme_stylebox_override("panel", bsb)
	UIKit.place(bet_group, PachinkoLayout.RECTS, "bet_overlay")
	shake_root.add_child(bet_group)
	var bv := VBoxContainer.new()
	bv.add_theme_constant_override("separation", 3)
	bv.size_flags_vertical = Control.SIZE_EXPAND_FILL
	bet_group.add_child(bv)
	var lab_row := HBoxContainer.new()
	lab_row.add_theme_constant_override("separation", 4)
	bv.add_child(lab_row)
	lab_row.add_child(UIKit.label("下注", 9, UIKit.COL_TEXT_2, true))
	bet_cap_label = UIKit.label("", 8, UIKit.COL_GOLD, true)
	lab_row.add_child(bet_cap_label)
	var lsp := Control.new()
	lsp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	lab_row.add_child(lsp)
	var clear := LuxButton.new("ghost_dark", "清零", "", "", Vector2(32, 16), 8)
	clear.pressed.connect(_on_clear_bet)
	lab_row.add_child(clear)
	var grid := GridContainer.new()
	grid.columns = 2
	grid.add_theme_constant_override("h_separation", 6)
	grid.add_theme_constant_override("v_separation", 1)
	grid.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	bv.add_child(grid)
	for v: int in [10, 50, 100, 500]:
		var wrap := Control.new()
		wrap.custom_minimum_size = Vector2(26, 26)
		var chip := ChipView.new(v, true)
		chip.focus_mode = Control.FOCUS_ALL   # D：筹码键盘可达（共享件默认 FOCUS_NONE，场景侧放开）
		chip.scale = Vector2(0.72, 0.72)   # 稿 .chip.sm 迷你筹码（mini 34 ×0.72≈24 视觉）
		chip.position = Vector2(-4, -4)    # pivot 居中补偿：34 盒缩放后对齐 26 格
		chip.pressed.connect(_on_chip.bind(v, chip))
		wrap.add_child(chip)
		grid.add_child(wrap)
		chip_wrappers.append({"chip": chip, "value": v})
	var chip_list: Array = []
	for w: Dictionary in chip_wrappers:
		chip_list.append(w["chip"])
	call_deferred("_link_focus_grid", chip_list, 2)   # 入树后再算相对路径
	call_deferred("_link_bet_focus")
	var csp := Control.new()
	csp.size_flags_vertical = Control.SIZE_EXPAND_FILL
	bv.add_child(csp)
	confirm_btn = LuxButton.new("gold", "确认开局", "", "", Vector2(160, 52), 13)
	confirm_btn.sub_size = 10
	confirm_btn.pulse = false
	confirm_btn.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	confirm_btn.pressed.connect(_on_confirm_bet)
	bv.add_child(confirm_btn)

	# ---- 终局盖板（稿 .pk-settled 304×34：终局 +N 横幅 + 三紧凑钮）----
	settled_group = PanelContainer.new()
	var ssb := _modal_sb()
	ssb.content_margin_left = 4
	ssb.content_margin_right = 4
	ssb.content_margin_top = 4
	ssb.content_margin_bottom = 4
	settled_group.add_theme_stylebox_override("panel", ssb)
	UIKit.place(settled_group, PachinkoLayout.RECTS, "settled_overlay")
	shake_root.add_child(settled_group)
	var sh := HBoxContainer.new()
	sh.alignment = BoxContainer.ALIGNMENT_CENTER
	sh.add_theme_constant_override("separation", 7)
	settled_group.add_child(sh)
	sh.add_child(UIKit.label("终局", 9, UIKit.COL_TEXT_2, true))
	settled_amt = UIKit.label("+0", 16, UIKit.COL_GOLD_DEEP, true)
	sh.add_child(settled_amt)
	var ssp := Control.new()
	ssp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	sh.add_child(ssp)
	same_btn = LuxButton.new("plank", "再来一局", "", "", Vector2(72, 24), 9)
	same_btn.set_pad(true)
	same_btn.pressed.connect(_on_same_bet)
	sh.add_child(same_btn)
	change_btn = LuxButton.new("plank", "换注", "", "", Vector2(46, 24), 9)
	change_btn.pressed.connect(func() -> void:
		busy = true
		Net.send("game_start", {"game_type": "pachinko"}))
	sh.add_child(change_btn)
	var lobby_btn := LuxButton.new("plank", "回大厅", "", "", Vector2(56, 24), 9)
	lobby_btn.pressed.connect(_go_lobby)
	sh.add_child(lobby_btn)

	# ---- 弃局盖板（稿 .pk-abandoned 104×102：弃局挽留 + 留下/离桌）----
	abandoned_group = PanelContainer.new()
	var asb := _modal_sb()
	asb.content_margin_left = 5
	asb.content_margin_right = 5
	asb.content_margin_top = 6
	asb.content_margin_bottom = 6
	abandoned_group.add_theme_stylebox_override("panel", asb)
	UIKit.place(abandoned_group, PachinkoLayout.RECTS, "abandoned_overlay")
	shake_root.add_child(abandoned_group)
	var av := VBoxContainer.new()
	av.alignment = BoxContainer.ALIGNMENT_CENTER
	av.add_theme_constant_override("separation", 4)
	abandoned_group.add_child(av)
	var alab := UIKit.label("已弃局", 9, UIKit.COL_TEXT_2, true)
	alab.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	av.add_child(alab)
	var say := UIKit.label("押注已退还 · 她还想\n再玩一把…走了会想她的", 9, UIKit.COL_TEXT_2)
	say.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	av.add_child(say)
	var arow := HBoxContainer.new()
	arow.alignment = BoxContainer.ALIGNMENT_CENTER
	arow.add_theme_constant_override("separation", 5)
	av.add_child(arow)
	stay_btn = LuxButton.new("plank", "留下", "", "", Vector2(42, 22), 9)
	stay_btn.set_pad(true)
	stay_btn.pressed.connect(_on_stay_table)
	arow.add_child(stay_btn)
	var lobby_btn2 := LuxButton.new("plank", "离桌", "", "", Vector2(42, 22), 9)
	lobby_btn2.pressed.connect(_go_lobby)
	arow.add_child(lobby_btn2)

	# ---- 稿锚定块（placing/dropping 专用，深毡栏恒亮字；HIG C：scrim 深衬底 + 白字 ≥.92）----
	hint_box = PanelContainer.new()
	var hsb := UIKit.scrim_sb(10, 1)
	hsb.content_margin_left = 8
	hsb.content_margin_right = 8
	hsb.content_margin_top = 4
	hsb.content_margin_bottom = 4
	hint_box.add_theme_stylebox_override("panel", hsb)
	hint_label = UIKit.label("", 9, HINT_COL)
	hint_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hint_box.add_child(hint_label)
	var hr := _ctl_abs("hint")
	hint_box.position = hr.position
	hint_box.size = hr.size
	controls.add_child(hint_box)

	inv_panel = VBoxContainer.new()
	inv_panel.add_theme_constant_override("separation", 3)
	var ir := _ctl_abs("inv_row")
	inv_panel.position = ir.position
	inv_panel.size = ir.size
	controls.add_child(inv_panel)
	var inv_head := PanelContainer.new()
	var isb := UIKit.scrim_sb(10, 1)
	isb.content_margin_left = 8
	isb.content_margin_right = 8
	isb.content_margin_top = 3
	isb.content_margin_bottom = 3
	inv_head.add_theme_stylebox_override("panel", isb)
	var inv_lab := UIKit.label(Hallmark.spaced("机关库 · 点选上阵"), 8,
			Color(1, 1, 1, 0.92), true)   # HIG C：白字 ≥.92，压 scrim 衬底
	inv_head.add_child(inv_lab)
	inv_panel.add_child(inv_head)
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_NEVER
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	inv_panel.add_child(scroll)
	inv_list = HBoxContainer.new()
	inv_list.add_theme_constant_override("separation", 6)
	scroll.add_child(inv_list)

	var dr := _ctl_abs("btn_drop")
	btn_drop = LuxButton.new("gold", "落 珠 ×3", "", "play", dr.size, 15)
	btn_drop.position = dr.position
	btn_drop.set_pad(true)
	btn_drop.icon_px = 18
	btn_drop.pressed.connect(_on_drop)
	controls.add_child(btn_drop)

	var sr := _ctl_abs("btn_skip")
	btn_skip = LuxButton.new("ghost_dark", "跳 过", "", "", sr.size, 9)
	btn_skip.position = sr.position
	btn_skip.pressed.connect(_on_skip_btn)
	controls.add_child(btn_skip)

	draft_row = HBoxContainer.new()
	draft_row.alignment = BoxContainer.ALIGNMENT_CENTER
	draft_row.add_theme_constant_override("separation", 42)   # 稿 .pk-draft .row gap 42（3×64 卡）
	var dr2 := _ctl_abs("draft_row")
	draft_row.position = dr2.position
	draft_row.size = dr2.size
	controls.add_child(draft_row)

	for c: Control in [bet_group, confirm_btn, settled_group, abandoned_group,
			hint_box, inv_panel, btn_drop, btn_skip, draft_row]:
		c.visible = false


## 稿 .pk-modal 共用面：surface 94% + border-strong 1.5px + r11 + 投影
func _modal_sb() -> StyleBoxFlat:
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG, 10, 1.5)
	sb.shadow_color = Color(0, 0, 0, 0.40)
	sb.shadow_size = 10
	sb.shadow_offset = Vector2(0, 4)
	return sb


func _build_chat_bar() -> void:
	var bar := Panel.new()
	var cr := UIKit.rect(PachinkoLayout.RECTS, "chatline")
	_stage_node.add_child(bar)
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
	chat_input.add_theme_color_override("caret_color", UIKit.COL_HER)
	var isb := UIKit.flat(UIKit.COL_NIGHT, UIKit.COL_BORDER_STRONG, 999, 1)
	isb.content_margin_left = 14
	isb.content_margin_right = 14
	chat_input.add_theme_stylebox_override("normal", isb)
	chat_input.add_theme_stylebox_override("focus",
			UIKit.flat(UIKit.COL_NIGHT, Color(UIKit.COL_HER, 0.35), 999, 1))
	chat_input.text_submitted.connect(func(_t: String) -> void: _send_chat_text())
	chat_input.text_changed.connect(func(_t: String) -> void: _disarm_abandon())
	row.add_child(chat_input)
	chat_send = LuxButton.new("pink", "", "", "play", Vector2(28, 28), 12)
	chat_send.capsule = true
	chat_send.radius = 14
	chat_send.icon_px = 12
	chat_send.pressed.connect(_send_chat_text)
	row.add_child(chat_send)


func _build_records_drawer() -> void:
	records_drawer = RecordsDrawer.new()
	add_child(records_drawer)
	records_drawer.load_more_requested.connect(func(sid: int, before: int) -> void:
		if before > 0:
			Net.send("game_messages", {"game_session_id": sid, "before_id": before, "limit": 20})
		else:
			Net.send("game_messages", {"game_session_id": sid, "limit": 20}))


# ============================================================
# 进出场 / 信号订阅
# ============================================================
func on_enter() -> void:
	if not _entered:
		_entered = true
		Net.state_received.connect(_on_state)
		Net.comment_received.connect(_on_comment)
		Net.system_received.connect(_on_system)
		Net.error_received.connect(_on_error)
		Net.chat_ack_received.connect(_on_chat_ack)
		Net.chat_chunk_received.connect(_on_chat_chunk)
		Net.chat_done_received.connect(_on_chat_done)
		Net.game_messages_received.connect(_on_game_messages)
		Net.persona_received.connect(_on_persona)
	busy = false
	_auto_start_pending = true
	if bgm != null and bgm.stream != null and not bgm.playing:
		bgm.play()
	Net.send("get_game_state")
	call_deferred("_focus_main_control")


## D：进桌后把焦点交给当前主行动控件，Tab 顺序从顶栏→板面→行动条合理起步。
## P2-3：三选一浮出时把焦点交给第一张卡（回车即选，符合"槽位"交互预期）；
## 下注态仍落"确认开局"（回车=主行动），↑ 可进入筹码网格。
func _focus_main_control() -> void:
	if draft_row != null and draft_row.visible and draft_row.get_child_count() > 0:
		(draft_row.get_child(0) as Control).grab_focus()
	elif btn_drop != null and btn_drop.visible:
		btn_drop.grab_focus()
	elif confirm_btn != null and confirm_btn.visible:
		confirm_btn.grab_focus()
	elif board != null:
		board.grab_focus()


func on_leave() -> void:
	_disarm_abandon()
	chat_stack.stop_typing()
	if bgm != null and bgm.stream != null:
		bgm.stop()


func _go_lobby() -> void:
	get_parent().call("show_lobby")


## 弃局盖板「留下」（稿 .pk-abandoned 挽留钮）：收起挽留卡留在桌边，不改已弃局状态
func _on_stay_table() -> void:
	Sfx.play("flip")
	abandoned_group.visible = false


func _on_persona(_card: Dictionary) -> void:
	her_card.name_label.text = AvatarView.display_name()


# ============================================================
# 快照 → 界面
# ============================================================
func _on_state(s: Dictionary) -> void:
	if s.is_empty():
		return
	var gt := str(s.get("game_type", ""))
	if gt != "" and gt != "pachinko":
		_show_stale_gate(s)
		return
	board.stop_replay()   # 新权威快照到达即停旧回放（正常时序下回放早已结束）
	_final_replaying = false
	var prev: Dictionary = snap
	snap = s
	busy = false

	var bal := _fmt_num(int(s.get("balance", 0)))
	balance_label.text = bal
	my_cnt.text = bal

	if not s.has("phase"):
		# 无对局外壳 → 自动开一局（仅进桌后第一次；放弃/结算后的空外壳不重开）
		if _auto_start_pending:
			_auto_start_pending = false
			phase_pill_lbl.text = "开局中…"
			Net.send("game_start", {"game_type": "pachinko"})
			_render_controls({})
		return
	_auto_start_pending = false

	var phase := str(s.get("phase", ""))
	if phase == "betting" or int(prev.get("session_id", -1)) != int(s.get("session_id", -1)):
		chat_stack.clear()   # 换局清空角区气泡（ChatStack 惯例）
		_chain_count = 0
		_final_shown = false
		_hide_settle()

	# 回放标记必须先于 HUD/操作区渲染：比分柱在回放期间隐去本把（防剧透）
	var replay_tl := {}
	if phase == "dropping" and _pending_replay_round < 0:
		replay_tl = s.get("timeline", {}) if s.get("timeline", {}) is Dictionary else {}
		var balls: Array = replay_tl.get("balls", []) \
				if replay_tl.get("balls", []) is Array else []
		if balls.is_empty():
			replay_tl = {}   # 无时间轴（异常兜底）：不回放，直接呈现结果态
		else:
			_pending_replay_round = int(s.get("round_no", 1))
			_chain_count = 0

	_apply_hud(s)
	_sync_layout(s, prev)
	if not replay_tl.is_empty():
		board.start_replay(replay_tl)
	_render_controls(s)

	match phase:
		"peg_turn":
			chat_stack.show_typing()   # 她在想可见（G9 P10：先让用户看见）
		"placing":
			chat_stack.stop_typing()
		"settled":
			chat_stack.stop_typing()
			if not _try_final_replay(s):
				_final_shown = true
				_show_final(s)   # 无 last_timeline（旧快照/异常）直接结算板
		"abandoned":
			chat_stack.stop_typing()


## ID 卡徽章 / 阶段 pill / 她卡数据行 / 比分柱（回放中暂缓本把柱形，防剧透）
func _apply_hud(s: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	var round_no := int(s.get("round_no", 1))
	phase_pill_lbl.text = ("第 %d 把 · %s" % [round_no, PHASE_TXT.get(phase, phase)]) \
			if phase != "betting" else "等待下注"
	if her_badge != null and BADGE_TXT.has(phase):
		her_badge.set_state(BADGE_TXT[phase][0], BADGE_TXT[phase][1])
	her_total_pill.text = "◆ %d" % int(s.get("her_total", 0))
	var par: Array = s.get("par_curve", []) if s.get("par_curve", []) is Array else []
	var par_now: int = int(par[round_no - 1]) if round_no >= 1 and round_no <= par.size() else 0
	her_par_pill.text = "线 %d" % par_now
	my_bet_pill.text = "押注 %s" % (str(int(s.get("bet", 0))) if int(s.get("bet", 0)) > 0 else "--")
	# 比分柱：dropping 回放未完时隐去本把（history 末位是刚落完的把）
	var hist: Array = s.get("history", []) if s.get("history", []) is Array else []
	var shown := hist
	if _pending_replay_round == round_no and phase == "dropping" and not hist.is_empty():
		shown = hist.slice(0, hist.size() - 1)
	var pk_active := phase in ["peg_turn", "placing", "dropping"]
	bars.set_data(shown, par, round_no, pk_active)
	var my_shown := 0
	var her_shown := 0
	for h: Dictionary in shown:
		my_shown += int(h.get("my", 0))
		her_shown += int(h.get("par", 0))
	bars_me_ft.text = str(my_shown)    # 稿 .pk-score .side 双端大数字
	bars_her_ft.text = str(her_shown)


## 板面数据同步；她刚摆好新钉（placing 且钉签名变化）→ 逐颗砸落动画
func _sync_layout(s: Dictionary, prev: Dictionary) -> void:
	var layout: Dictionary = s.get("layout", {}) if s.get("layout", {}) is Dictionary else {}
	var pegs: Array = layout.get("pegs", []) if layout.get("pegs", []) is Array else []
	var slots: Array = layout.get("slots", []) if layout.get("slots", []) is Array else []
	var catalog: Dictionary = s.get("item_catalog", {}) \
			if s.get("item_catalog", {}) is Dictionary else {}
	var phase := str(s.get("phase", ""))
	var sig := _peg_sig(pegs)
	board.set_layout(pegs, slots, int(s.get("round_no", 1)), catalog)
	if phase == "placing" and sig != _prev_peg_sig and prev.has("phase") \
			and str(prev.get("phase", "")) == "peg_turn":
		board.play_peg_drop()
		Sfx.play("pk_pegset")
	_prev_peg_sig = sig


func _peg_sig(pegs: Array) -> String:
	var parts: Array = []
	for p: Dictionary in pegs:
		parts.append("%s:%s:%s:%s" % [p.get("id", ""), p.get("x", ""), p.get("y", ""),
				p.get("kind", "")])
	parts.sort()
	return ",".join(parts)


# ============================================================
# 操作区（按 phase 切组）
# ============================================================
func _render_controls(s: Dictionary) -> void:
	for c: Control in [bet_group, confirm_btn, settled_group, abandoned_group,
			hint_box, inv_box(), btn_drop, btn_skip, draft_row]:
		c.visible = false
	_disarm_abandon()
	var phase := str(s.get("phase", ""))
	if s.is_empty() or phase != "placing":
		_clear_warp_pending()   # 离开布阵态即退出传送门待配对
	if s.is_empty():
		abandon_btn.visible = false
		return
	var active := bool(s.get("active", false))
	abandon_btn.visible = active and phase in ["betting", "peg_turn", "placing", "dropping"]

	if phase == "betting" and active:
		bet_group.visible = true
		confirm_btn.visible = true
		_bet_min = int(s.get("bet_min", 10))
		_bet_cap = mini(int(s.get("bet_max", 1000)), int(s.get("balance", 0)))
		pending_bet = clampi(pending_bet, 0, _bet_cap)
		for w: Dictionary in chip_wrappers:
			w["chip"].disabled = busy or int(w["value"]) > _bet_cap
		_refresh_bet_ui()
	elif phase == "peg_turn" and active:
		board.set_place_mode(false, "")
		hint_box.visible = true
		var cand: Array = s.get("cand", []) if s.get("cand", []) is Array else []
		if cand.is_empty():
			hint_label.text = "她正在从三套候选里挑本把的障碍钉…"
		else:
			var descs: Array = []
			for c: Dictionary in cand:
				descs.append(str(c.get("desc", "")))
			hint_label.text = "她在挑钉：\n" + "／".join(descs)
	elif phase == "placing" and active:
		hint_box.visible = true
		if _warp_pending != "":
			hint_label.text = "传送门待配对：A 槽已置 %s · 再点另一空槽成对上阵\n（再点同槽＝取消）" % _warp_pending
		elif _selected_item == WARP_ID:
			hint_label.text = "布阵：传送门需成对（点两个空槽自动配对）\n（点已上阵传送门任一槽＝整体摘除 · 跳过＝沿用上把）"
		else:
			hint_label.text = "布阵：点机关库选中 → 点板上槽位上阵\n（点已上阵槽＝换件 · 跳过＝沿用上把）"
		inv_box().visible = true
		_rebuild_inventory()
		btn_drop.visible = true
		btn_skip.visible = true
		btn_drop.disabled = busy
		btn_skip.disabled = busy
		btn_drop.set_main("落 珠 ×3")
		btn_skip.set_main("跳 过")
		board.set_place_mode(true, _selected_item)
	elif phase == "dropping" and active:
		board.set_place_mode(false, "")
		var pool: Array = s.get("draft", []) if s.get("draft", []) is Array else []
		if _pending_replay_round >= 0:
			# 回放进行中：跳过钮可跳到结果态
			hint_box.visible = true
			hint_label.text = "落珠回放中…"
			btn_skip.visible = true
			btn_skip.disabled = false
			btn_skip.set_main("跳过回放")
		elif not pool.is_empty():
			# 回放已完（或被跳过）：draft 三选一窗口
			hint_box.visible = true
			hint_label.text = "落珠完毕 · 三选一免费挑一件新机关入库"
			_rebuild_draft_row(pool)
			draft_row.visible = true
	elif phase == "settled":
		settled_group.visible = true
		var bet := int(s.get("bet", 0))
		same_btn.visible = bet > 0 and bet <= int(s.get("balance", 0))
		same_btn.disabled = busy
		change_btn.disabled = busy
		board.set_place_mode(false, "")
	elif phase == "abandoned":
		abandoned_group.visible = true
		board.set_place_mode(false, "")


func inv_box() -> Control:
	return inv_panel


func _refresh_bet_ui() -> void:
	confirm_btn.disabled = busy or pending_bet < _bet_min or pending_bet > _bet_cap
	# 稿 .pk-bet 确认钮无副行：88×26 里常驻副行被裁半（评审实拍）。占位态留空，
	# 仅已点筹码时短句"押注 N"；区间口径常驻 bet_cap_label。副行 Label 只在
	# _rebuild_content 里创建/移除（set_sub 仅改文本），增删时须重建。
	var sub := ("押注 %d" % pending_bet) if pending_bet > 0 else ""
	if confirm_btn.sub_text != sub:
		confirm_btn.set_sub(sub)
		confirm_btn._rebuild_content()
	bet_cap_label.text = "%d~%d" % [_bet_min, _bet_cap]


func _on_chip(v: int, chip: ChipView) -> void:
	if busy:
		return
	Sfx.play("chip")
	pending_bet = mini(pending_bet + v, _bet_cap)
	chip.disabled = true   # 连点节流：_refresh_bet_ui 解锁
	_refresh_bet_ui()
	for w: Dictionary in chip_wrappers:
		w["chip"].disabled = int(w["value"]) > _bet_cap - pending_bet


func _on_clear_bet() -> void:
	if busy:
		return
	Sfx.play("chip")
	pending_bet = 0
	_refresh_bet_ui()
	for w: Dictionary in chip_wrappers:
		w["chip"].disabled = int(w["value"]) > _bet_cap


func _on_confirm_bet() -> void:
	if busy or pending_bet < _bet_min or pending_bet > _bet_cap:
		return
	Sfx.play("chip")
	confirm_btn.disabled = true
	busy = true
	Net.send("game_bet", {"amount": pending_bet})


func _on_same_bet() -> void:
	if busy:
		return
	busy = true
	same_btn.disabled = true
	Net.send("game_start", {"game_type": "pachinko"})


# ---- 布阵（placing）----
func _rebuild_inventory() -> void:
	for c in inv_list.get_children():
		inv_list.remove_child(c)
		c.queue_free()
	var catalog: Dictionary = snap.get("item_catalog", {}) \
			if snap.get("item_catalog", {}) is Dictionary else {}
	var inv: Array = snap.get("inventory", []) if snap.get("inventory", []) is Array else []
	for iid: String in inv:
		var d: Dictionary = catalog.get(iid, {}) if catalog.get(iid, {}) is Dictionary else {}
		var chip := InvChip.new(iid, str(d.get("name", iid)), str(d.get("tier", "?")),
				str(d.get("desc", "")))
		chip.set_selected(iid == _selected_item)
		chip.picked.connect(_on_item_picked)
		inv_list.add_child(chip)


func _on_item_picked(iid: String) -> void:
	_selected_item = "" if _selected_item == iid else iid
	_clear_warp_pending()   # 换选/取消选中即退出待配对态
	Sfx.play("flip")
	board.set_place_mode(true, _selected_item)
	for c in inv_list.get_children():
		if c is InvChip:
			(c as InvChip).set_selected((c as InvChip).iid == _selected_item)


func _on_slot_clicked(sid: String) -> void:
	if busy or str(snap.get("phase", "")) != "placing":
		return
	# 已上阵的传送门：任一槽点击＝整体摘除（引擎成对约束 0/2，只摘一槽必被拒——批6.5 UX）
	if _slot_item_of(sid) == WARP_ID:
		var mate := _warp_mate_of(sid)
		if mate == "":
			return
		_clear_warp_pending()
		Sfx.play("chip")
		busy = true
		Net.send("game_action", {"action": "place",
				"params": {"slots": {sid: null, mate: null}}})
		return
	if _selected_item == WARP_ID:
		# 传送门成对布阵：一点空槽＝置 A 槽待配对（本地态，不发布阵请求——
		# 单击单槽永远凑不齐一对，曾令该机关不可合法上阵）；二点另一空槽＝自动成对
		if _warp_pending != "":
			if sid == _warp_pending:
				_clear_warp_pending()
				_flash_hint("已取消待配对 · 再点空槽重新开始成对布阵")
				return
			if _slot_item_of(sid) != "":
				_flash_hint("传送门要成对上阵：第二个点位也得是空槽")
				return
			var first := _warp_pending
			_clear_warp_pending()
			Sfx.play("chip")
			busy = true
			Net.send("game_action", {"action": "place",
					"params": {"slots": {first: WARP_ID, sid: WARP_ID}}})
			return
		if _slot_item_of(sid) != "":
			_flash_hint("传送门要成对上阵：请点两个空槽（点已上阵传送门＝整体摘除）")
			return
		_warp_pending = sid
		board.set_pending_slot(sid)
		Sfx.play("flip")
		_flash_hint("传送门 A 槽已置 %s · 再点另一空槽成对上阵（再点同槽＝取消）" % sid)
		return
	if _selected_item == "":
		_flash_hint("先在「机关库」点选一件机关，再点槽位上阵")
		return
	# 换件/移位：若该机关已摆在别的槽，随本次 place 一并置空（引擎 merge 语义）
	var params := {"slots": {sid: _selected_item}}
	var layout: Dictionary = snap.get("layout", {}) if snap.get("layout", {}) is Dictionary else {}
	var slots: Array = layout.get("slots", []) if layout.get("slots", []) is Array else []
	for sl: Dictionary in slots:
		if str(sl.get("id", "")) != sid \
				and _jstr(sl.get("item_id")) == _selected_item:
			params["slots"][str(sl.get("id", ""))] = null
	Sfx.play("chip")
	busy = true
	Net.send("game_action", {"action": "place", "params": params})


## 已上阵传送门的配对槽 id（无=空）
func _warp_mate_of(sid: String) -> String:
	var layout: Dictionary = snap.get("layout", {}) if snap.get("layout", {}) is Dictionary else {}
	var slots: Array = layout.get("slots", []) if layout.get("slots", []) is Array else []
	for sl: Dictionary in slots:
		if str(sl.get("id", "")) != sid \
				and _jstr(sl.get("item_id")) == WARP_ID:
			return str(sl.get("id", ""))
	return ""


func _clear_warp_pending() -> void:
	_warp_pending = ""
	if board != null:
		board.set_pending_slot("")


func _on_drop() -> void:
	if busy or str(snap.get("phase", "")) != "placing":
		return
	Sfx.play("flip")
	busy = true
	btn_drop.disabled = true
	Net.send("game_action", {"action": "drop"})


func _on_skip_btn() -> void:
	var phase := str(snap.get("phase", ""))
	if phase == "placing" and not busy:
		Sfx.play("flip")
		busy = true
		btn_skip.disabled = true
		Net.send("game_action", {"action": "skip"})
	elif phase == "dropping" and board.is_replaying():
		Sfx.play("flip")
		board.skip_replay()   # 跳到结果态（replay_finished 随后触发）


# ---- draft（dropping 回放完）----
func _rebuild_draft_row(pool: Array) -> void:
	if draft_row.get_child_count() == pool.size():
		return   # 已按本把池建好，避免重渲抖动
	for c in draft_row.get_children():
		draft_row.remove_child(c)
		c.queue_free()
	var catalog: Dictionary = snap.get("item_catalog", {}) \
			if snap.get("item_catalog", {}) is Dictionary else {}
	for iid: String in pool:
		var d: Dictionary = catalog.get(iid, {}) if catalog.get(iid, {}) is Dictionary else {}
		var card := DraftCard.new(iid, str(d.get("name", iid)), str(d.get("tier", "?")),
				str(d.get("desc", "")))
		card.picked.connect(_send_draft)
		draft_row.add_child(card)
	# P2-3：三选一槽位 ←/→ 横向移动（单行，上下自指）
	var cards: Array = []
	for c in draft_row.get_children():
		if c is DraftCard:
			cards.append(c)
	_link_focus_grid(cards, cards.size())


func _send_draft(iid: String) -> void:
	if busy or str(snap.get("phase", "")) != "dropping":
		return
	Sfx.play("win")
	busy = true
	Net.send("game_action", {"action": "draft", "params": {"item_id": iid}})


# ============================================================
# 回放演出（§10 演出清单；音效批5 入库，Sfx 缺键时静默降级）
# ============================================================
func _on_peg_dropped(i: int, total: int) -> void:
	Sfx.play("pk_pegdrop")   # 每钉一击（§10）
	if i == total - 1:
		_shake(3.0)          # 钉雨收尾小震屏（§10 钉逐颗砸落+尘土）


func _on_wp_event(ev: String, ref: String, pos: Vector2) -> void:
	match ev:
		"spawn":
			Sfx.play("pk_launch")
		"peg":
			Sfx.play("pk_peg")
		"item":
			Sfx.play("pk_item")
			_chain_count += 1
			_flash_at(pos, _item_name_of(ref), _item_color_of(ref), 1.2)   # 稿机关浮字加强
			var now := Time.get_ticks_msec()
			if _chain_count >= 3 and now - _last_chain_ms > 800:
				_last_chain_ms = now
				board.set_chain_glow(_chain_count)   # F：连锁≥3 板缘金光脉冲（批三新接口）
				_callout("连锁 ×%d！" % _chain_count, 44, UIKit.COL_FX_GOLD)
				_shake(6.0)
				Sfx.play("pk_chain")   # 连击递增音（§10）
		"slot":
			pass   # 进槽音效统一在 ball_ended 发（防双响）
		"wall":
			pass   # 墙碰不单发演出（防噪音，§10 无此项）


func _on_ball_ended(pos: Vector2, _slot: int, score: int, swallowed: bool) -> void:
	if swallowed:
		Sfx.play("pk_swallow")
		_flash_at(pos + Vector2(0, 24), "被吞了…", Color(0.75, 0.6, 0.9))
	else:
		Sfx.play("pk_slot")   # 进槽音阶（§10 倍率越高音越高由音效批定）
		_flash_at(pos + Vector2(0, -18), "+%d" % score, UIKit.COL_PRIZE,
				1.0 + clampf(float(score) / 240.0, 0.0, 0.6))   # 稿倍率跳字：分大字大


func _on_replay_finished() -> void:
	if _final_replaying:
		_final_replaying = false
		_final_shown = true
		_show_final(snap)        # 慢放完再上终局双色结算板（§10 终局照位慢放）
		return
	if _pending_replay_round >= 0:
		_pending_replay_round = -1
		_apply_hud(snap)          # 本把柱形与总分上柱（对比动画静态呈现）
		_show_round_settle()
		Sfx.play("pk_settle")
	if str(snap.get("phase", "")) == "dropping":
		_render_controls(snap)   # 落珠钮收起、draft 三选一窗口亮出


## 终局照位慢放（§10；批4 遗留①接线）：settled 且 payload 带 last_timeline
## → 只回放最后一珠（速度压到 ~0.6×），回放完经 replay_finished 上结算板。
## 返回 true=慢放已启动（结算板延迟）；false=无数据/已播过，走直接结算板降级。
func _try_final_replay(s: Dictionary) -> bool:
	if _final_shown:
		return false
	if _final_replaying:
		return true
	var lt: Dictionary = s.get("last_timeline", {}) \
			if s.get("last_timeline", {}) is Dictionary else {}
	var balls: Array = lt.get("balls", []) if lt.get("balls", []) is Array else []
	var last: Dictionary = balls[balls.size() - 1] \
			if not balls.is_empty() and balls[balls.size() - 1] is Dictionary else {}
	var wps: Array = last.get("waypoints", []) \
			if last.get("waypoints", []) is Array else []
	if wps.is_empty():
		return false
	_final_replaying = true
	_chain_count = 0
	board.start_replay({"balls": [last]})
	_slow_replay(FINAL_SLOW)
	return true


## 回放器时钟放慢到 speed 倍速：pachinko_board.gd 红线禁改，故在宿主侧把
## 回放状态就地等比拉长（durs/starts/total；航点、演出与信号全部复用原回放器）。
func _slow_replay(speed: float) -> void:
	var rp: Dictionary = board._rp
	if rp.is_empty():
		return
	var durs: Array = rp.get("durs", []) if rp.get("durs", []) is Array else []
	var starts: Array = []
	var acc := 0.0
	for i in durs.size():
		durs[i] = float(durs[i]) / speed
		starts.append(acc)
		acc += float(durs[i]) + (board.BALL_GAP if i < durs.size() - 1 else 0.0)
	rp["starts"] = starts
	rp["total"] = acc


## 把结算双色板：Σ珠分 × 连锁(派彩/珠分反推，含连击珠掣的合成系数) = 派彩
func _show_round_settle() -> void:
	var hist: Array = snap.get("history", []) if snap.get("history", []) is Array else []
	if hist.is_empty():
		return
	var last: Dictionary = hist[hist.size() - 1]
	var payout := int(last.get("my", 0))
	var ball_total := 0
	var tl: Dictionary = snap.get("timeline", {}) if snap.get("timeline", {}) is Dictionary else {}
	var balls: Array = tl.get("balls", []) if tl.get("balls", []) is Array else []
	for b: Dictionary in balls:
		ball_total += int(b.get("score", 0))
	final_box.visible = false
	round_box.visible = true
	if ball_total > 0:
		cap_add.set_score(str(ball_total), "add", "珠分")
		cap_mult.set_score(_fmt_ratio(float(payout) / float(ball_total)), "bust", "连锁")
	else:
		cap_add.set_score(str(ball_total), "add", "珠分")
		cap_mult.set_score("-", "hidden", "连锁")
	cap_gold.set_score("+%d" % payout, "win", "派彩")
	_show_settle_plate(3.2)
	if payout > int(last.get("par", 0)) * 1.5:
		_counterkill()   # 反杀（单把超 par 50%）：她卡抖动 + 暴走贴纸（§10）


func _counterkill() -> void:
	Sfx.play("pk_counter")
	_shake_card(her_card)
	var tag: PanelContainer = UIKit.pill("反杀！", 15, Color("3a2a10"),
			UIKit.COL_PRIZE, Color.TRANSPARENT, Vector2(14, 6))[0]
	tag.rotation_degrees = -8.0
	tag.mouse_filter = Control.MOUSE_FILTER_IGNORE
	tag.z_index = 20
	shake_root.add_child(tag)
	tag.position = her_card.position + Vector2(her_card.size.x - 60.0, 8.0)
	tag.reset_size()
	tag.pivot_offset = tag.size * 0.5
	tag.scale = Vector2(0.4, 0.4)
	var tw := create_tween()
	# 槽位中奖标签属信息性弹入（非 reward），按 §2.8 走 standard 档不过冲
	tw.tween_property(tag, "scale", Vector2.ONE, 0.22) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.tween_interval(1.4)
	tw.tween_property(tag, "modulate:a", 0.0, 0.3)
	tw.tween_callback(tag.queue_free)


## 终局双色结算板（win 金 / lose 蓝灰 / push 中性，payload outcome 已映射 push→draw）
func _show_final(s: Dictionary) -> void:
	var oc := str(s.get("outcome", "draw"))
	var my := int(s.get("my_total", 0))
	var her := int(s.get("her_total", 0))
	var bet := int(s.get("bet", 0))
	var delta := bet if oc == "win" else (-bet if oc == "lose" else 0)
	round_box.visible = false
	final_box.visible = true
	final_main.text = OUTCOME_TXT.get(oc, "对局结束")
	var col: Color = UIKit.COL_PRIZE if oc == "win" \
			else (UIKit.COL_ME.darkened(0.15) if oc == "lose" else UIKit.COL_TEXT_2)
	final_main.add_theme_color_override("font_color", col)
	final_sub.text = "五把 %d : %d · 押注 %d · 净 %+d" % [my, her, bet, delta]
	settled_amt.text = "%+d" % delta   # 稿 .pk-settled .amt：终局横幅大金额
	settle_plate.add_theme_stylebox_override("panel",
			UIKit.flat(Color(0.055, 0.039, 0.11, 0.9), Color(col, 0.55), 10, 1))
	_show_settle_plate(0.0)   # 终局常驻
	Sfx.play("win" if oc == "win" else ("lose" if oc == "lose" else "push"))
	_callout(OUTCOME_TXT.get(oc, ""), 52, col)
	if oc == "win":
		_shake(5.0)


func _show_settle_plate(seconds: float) -> void:
	settle_plate.visible = true
	settle_plate.modulate.a = 1.0
	settle_plate.pivot_offset = settle_plate.size * 0.5
	settle_plate.scale = Vector2(0.7, 0.7)
	# HIG §2.8：托板抬起属信息性弹入 → CUBIC + EASE_OUT / standard .22（非奖励类禁用 BACK）
	if _plate_tw != null:
		_plate_tw.kill()
		_plate_tw = null
	_plate_tw = create_tween()
	_plate_tw.tween_property(settle_plate, "scale", Vector2.ONE, 0.22) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	if _settle_tw != null:
		_settle_tw.kill()
		_settle_tw = null
	if seconds > 0.0:
		_settle_tw = create_tween()
		_settle_tw.tween_interval(seconds)
		_settle_tw.tween_property(settle_plate, "modulate:a", 0.0, 0.35)
		_settle_tw.tween_callback(func() -> void: settle_plate.visible = false)


func _hide_settle() -> void:
	if _settle_tw != null:
		_settle_tw.kill()
		_settle_tw = null
	if _plate_tw != null:
		_plate_tw.kill()
		_plate_tw = null
	settle_plate.visible = false


# ============================================================
# 演出小件
# ============================================================
## JSON 值安全转字符串：null/非字符串 → ""。GDScript 的 or 返回 bool
## （实测 str(null or "")=="false"、str(真值 or "")=="true"，avatar_view.gd _jstr
## 同款教训）——批4 曾在槽位读取上误用该惯用法：板面槽名全渲成 "true/false"、
## 换件置空失灵、传送门配对槽永远找不到（批6.5 随 bug② 揭盖修复）。
func _jstr(v: Variant) -> String:
	return v if v is String else ""


## 快照 layout.slots 里 sid 槽的机关 id（空/未上阵=""）
func _slot_item_of(slot_id: String) -> String:
	var layout: Dictionary = snap.get("layout", {}) if snap.get("layout", {}) is Dictionary else {}
	var slots: Array = layout.get("slots", []) if layout.get("slots", []) is Array else []
	for sl: Dictionary in slots:
		if str(sl.get("id", "")) == slot_id:
			return _jstr(sl.get("item_id"))
	return ""


func _item_name_of(slot_id: String) -> String:
	var iid := _slot_item_of(slot_id)
	if iid == "":
		return "机关！"
	var cat: Dictionary = snap.get("item_catalog", {}) \
			if snap.get("item_catalog", {}) is Dictionary else {}
	var d: Dictionary = cat.get(iid, {}) if cat.get(iid, {}) is Dictionary else {}
	return str(d.get("name", iid))


func _item_color_of(slot_id: String) -> Color:
	var iid := _slot_item_of(slot_id)
	var cat: Dictionary = snap.get("item_catalog", {}) \
			if snap.get("item_catalog", {}) is Dictionary else {}
	var d: Dictionary = cat.get(iid, {}) if cat.get(iid, {}) is Dictionary else {}
	match str(d.get("tier", "C")):
		"A":
			return UIKit.COL_PRIZE
		"B":
			return UIKit.COL_HER
		"D":
			return UIKit.COL_WIN
	return UIKit.COL_ME


## 板上浮字（FlashText 共享件字号固定 26、只读 → 外层 holder 缩放近似稿字号档）。
## 批三修复（冒烟揭盖）：fx_layer 是 Control 没有 to_local（Node2D 方法）——旧码
## fx_layer.to_local(...) 每次机关浮字/进槽跳字都运行时报错断链，改全局变换逆映射。
func _flash_at(engine_pos: Vector2, text: String, col: Color, scl := 1.0) -> void:
	var l := FlashText.new(text, false, col)
	var holder := Control.new()
	holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	holder.add_child(l)
	holder.scale = Vector2(scl, scl)
	fx_layer.add_child(holder)
	l.reset_size()
	var gp: Vector2 = board.engine_to_global(engine_pos)
	holder.position = (fx_layer.get_global_transform().affine_inverse() * gp) \
			- l.size * 0.5 * scl
	l.pivot_offset = l.size * 0.5


func _callout(text: String, px: int, col: Color) -> void:
	if text.is_empty():
		return
	var l := UIKit.label(text, px, col, true)
	l.add_theme_color_override("font_outline_color", Color(0.055, 0.03, 0.11, 0.9))
	l.add_theme_constant_override("outline_size", 12)
	var holder := Control.new()
	holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	holder.add_child(l)
	fx_layer.add_child(holder)
	holder.position = (fx_layer.size - l.get_minimum_size()) * 0.5
	holder.pivot_offset = l.get_minimum_size() * 0.5
	holder.modulate.a = 0.0
	var tw := create_tween()
	tw.tween_interval(0.01)
	tw.tween_callback(func() -> void: holder.modulate.a = 1.0)
	tw.parallel().tween_property(holder, "scale", Vector2.ONE, 0.34) \
			.from(Vector2(0.62, 0.62)).set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
	tw.tween_interval(1.1)
	tw.tween_property(holder, "modulate:a", 0.0, 0.4)
	tw.tween_callback(holder.queue_free)


func _shake(amp: float) -> void:
	if _shake_tw != null:
		_shake_tw.kill()
	_shake_tw = create_tween()
	for i in 6:
		var k := 1.0 - float(i) / 6.0
		var off := Vector2(randf_range(-amp, amp), randf_range(-amp, amp)) * k
		_shake_tw.tween_property(shake_root, "position", off, 0.05)
	_shake_tw.tween_property(shake_root, "position", Vector2.ZERO, 0.06)


func _shake_card(card: Control) -> void:
	var base := card.position
	var tw := create_tween()
	for off: float in [6.0, -6.0, 4.0, -4.0, 2.0, 0.0]:
		tw.tween_property(card, "position:x", base.x + off, 0.05)
	tw.tween_callback(func() -> void: card.position = base)


## hint 槽临时金字（系统消息/错误/操作提示），到期重渲操作区还原 phase 正字
func _flash_hint(text: String, seconds := 2.2) -> void:
	if hint_label == null:
		return
	hint_box.visible = true
	hint_label.text = text
	hint_label.add_theme_color_override("font_color", UIKit.COL_GOLD)
	var tw := create_tween()
	tw.tween_interval(seconds)
	tw.tween_callback(func() -> void:
		hint_label.add_theme_color_override("font_color", HINT_COL)   # 还原深毡栏亮字基色
		if not snap.is_empty():
			_render_controls(snap))


# ============================================================
# 她的台词 / 系统 / 错误（ChatStack 三桌惯例）
# ============================================================
func _on_comment(payload: Dictionary) -> void:
	var text := str(payload.get("text", ""))
	if text.is_empty():
		return
	chat_stack.push(text, "her", true)   # 头像角区堆叠（打字机）


func _on_system(text: String) -> void:
	if text.is_empty():
		return
	_flash_hint(text, 5.0)   # 系统消息借 hint 槽展示 5s，到期还原正字


func _on_error(payload: Dictionary) -> void:
	busy = false
	chat_stack.stop_typing()
	# 等她回复途中的错误（chat 流失败）：解锁聊天发送（同 blackjack/cardbattle 惯例）
	if _chat_waiting:
		_chat_waiting = false
		chat_send.disabled = false
	_flash_hint("出错了：%s" % str(payload.get("message", "未知错误")), 4.0)
	if not snap.is_empty():
		_render_controls(snap)


# ---- 牌桌聊天（scope=game；我方乐观上屏 + 她的回复进角区堆叠）----
func _send_chat_text() -> void:
	if chat_input == null:
		return
	var t := chat_input.text.strip_edges()
	if t.is_empty() or _chat_waiting:
		return
	chat_stack.push(t, "me")
	chat_input.text = ""
	_chat_waiting = true
	chat_send.disabled = true
	chat_stack.show_typing()
	Net.send("chat", {"message": t, "scope": "game"})


func _on_chat_ack(_payload: Dictionary) -> void:
	pass


func _on_chat_chunk(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	if str(payload.get("text", "")).is_empty():
		return
	chat_stack.show_typing()


func _on_chat_done(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	var full := str(payload.get("full_text", ""))
	_chat_waiting = false
	chat_send.disabled = false
	if not full.strip_edges().is_empty():
		chat_stack.push(full, "her")
	else:
		chat_stack.stop_typing()


# ---- 记录抽屉（2026-12-05 改版：换共享 RecordsDrawer 组件）----
func _toggle_records() -> void:
	records_drawer.toggle(int(snap.get("session_id") or 0))


func _on_game_messages(payload: Dictionary) -> void:
	records_drawer.on_messages(payload)


# ---- 别桌残局占单例：桌内直接给放弃（StaleGate 定案 2026-10-01） ----
## 替代旧"回大厅处理"路径（原 _render_controls 内的提示块在该调用路径下不可达，
## 一并移除）。提示走既有 hint_label、按钮复用既有放弃（二次确认、game_abandon
## 退还该局押注）；真实快照到达时 _render_controls 自然收回按钮与提示。
func _show_stale_gate(s: Dictionary) -> void:
	snap = {}
	busy = false
	board.stop_replay()
	_final_replaying = false
	_pending_replay_round = -1
	hint_box.visible = true
	hint_label.text = "%s —— %s" % [StaleGate.describe(s), StaleGate.hint()]
	var bal := int(s.get("balance", -1))
	if bal >= 0:
		var bal_s := _fmt_num(bal)
		balance_label.text = bal_s
		my_cnt.text = bal_s
	abandon_btn.visible = true


# ---- 放弃（两次确认）----
func _on_abandon_pressed() -> void:
	if not abandon_armed:
		abandon_armed = true
		abandon_btn.main_text = "确认放弃？"
		abandon_btn._rebuild_content()
		_flash_hint("放弃 = 退还押注 · 再点一次确认")
		var tw := create_tween()
		tw.tween_interval(4.0)
		tw.tween_callback(_disarm_abandon)
		return
	_disarm_abandon()
	busy = true
	Net.send("game_abandon", {})


func _disarm_abandon() -> void:
	if abandon_btn != null and abandon_btn.main_text != "放弃":
		abandon_btn.main_text = "放弃"
		abandon_btn._rebuild_content()
	abandon_armed = false


# ---- 玩法浮层（批4遗留②：词表已回填 game_rules.gd PACHINKO 段，
# 删本地 RULES_TEXT 自建浮层，切回共享 RulesOverlay 通道——三桌同款）----
func _toggle_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return
	rules_overlay = RulesOverlay.new("pachinko")
	add_child(rules_overlay)


## 键盘路由（D / §2.9 / §7.1）：
## · Esc：先关记录抽屉/玩法浮层；无可见浮层时返回大厅
## · Enter/KP_Enter/Space：当前主行动（确认开局 / 落珠 / 跳过 / 再来一局）
## · 1..5：筹码档（betting）/ draft 槽位（dropping 三选一）
func _unhandled_input(event: InputEvent) -> void:
	if UIKit.esc_close(event, [records_drawer]):
		get_viewport().set_input_as_handled()
		return
	if event.is_action_pressed("ui_escape_shell"):
		_go_lobby()
		get_viewport().set_input_as_handled()
		return
	if event.is_action_pressed("ui_confirm_shell"):
		_on_confirm_key()
		get_viewport().set_input_as_handled()
		return
	for i in 5:
		if event.is_action_pressed("slot_%d" % (i + 1)):
			_on_slot_key(i + 1)
			get_viewport().set_input_as_handled()
			return


## 槽位方向键（P2-3，对齐其余四桌）：不去抢 `ui_left/right/up/down` 事件，而是给
## 槽位显式指定焦点邻居（`focus_neighbor_*`），由引擎内建导航在槽位之间走：
## 筹码 2×2 网格（←/→ 同行、↑/↓ 换行、边界自指不环绕）、draft 1×3 一行。
## 这样既不会与 Viewport 的自动焦点搜索打架（实测手写路由会"引擎移一格 + 自己移一格"
## 跳两格），也不吞 LineEdit 里的方向键。焦点环：ChipView 自绘 3px、DraftCard 用
## _FocusRing；回车确认：ChipView 是 Button 走内建 ui_accept，DraftCard 在自己的
## _gui_input 里认 ui_confirm_shell/ui_accept。
func _link_focus_grid(items: Array, cols: int) -> void:
	var n := items.size()
	if n == 0:
		return
	for i in n:
		var c: Control = items[i]
		if not is_instance_valid(c) or c.get_parent() == null:
			continue
		var row := int(i / cols)
		var col := i % cols
		var li := i - 1 if col > 0 else i
		var ri := i + 1 if (col < cols - 1 and i + 1 < n) else i
		var ui := i - cols if row > 0 else i
		var di := i + cols if (row + 1) * cols + col < n else i
		c.focus_neighbor_left = c.get_path_to(items[li])
		c.focus_neighbor_right = c.get_path_to(items[ri])
		c.focus_neighbor_top = c.get_path_to(items[ui])
		c.focus_neighbor_bottom = c.get_path_to(items[di])


## 下注态入口/出口（P2-3）：确认钮 ↑ 进筹码网格第二行，网格第二行 ↓ 回确认钮；
## 确认钮 ←/→ 自指，避免引擎全局搜索把焦点丢到聊天输入框。
func _link_bet_focus() -> void:
	if confirm_btn == null or chip_wrappers.size() < 4:
		return
	var c2: Control = chip_wrappers[2]["chip"]
	var c3: Control = chip_wrappers[3]["chip"]
	c2.focus_neighbor_bottom = c2.get_path_to(confirm_btn)
	c3.focus_neighbor_bottom = c3.get_path_to(confirm_btn)
	confirm_btn.focus_neighbor_top = confirm_btn.get_path_to(c2)
	confirm_btn.focus_neighbor_left = confirm_btn.get_path_to(confirm_btn)
	confirm_btn.focus_neighbor_right = confirm_btn.get_path_to(confirm_btn)


## 主行动确认（Enter/Space）：按当前 phase 路由到可见的主 CTA。
## 焦点落在 Button/LineEdit 上时由内建激活路径消费，本路由不重复触发。
func _on_confirm_key() -> void:
	var foc := get_viewport().gui_get_focus_owner()
	if foc is Button or foc is LineEdit:
		return
	var phase := str(snap.get("phase", ""))
	if phase == "betting" and bet_group.visible:
		_on_confirm_bet()
	elif phase == "placing" and btn_drop.visible:
		_on_drop()
	elif phase == "placing" and btn_skip.visible:
		_on_skip_btn()
	elif phase == "dropping" and btn_skip.visible:
		_on_skip_btn()
	elif phase == "settled" and same_btn.visible:
		_on_same_bet()


## 槽位快捷键：1..4 = 筹码档；dropping 三选一 1..3 = draft 卡。
func _on_slot_key(n: int) -> void:
	var phase := str(snap.get("phase", ""))
	if phase == "betting":
		if n >= 1 and n <= chip_wrappers.size():
			var w: Dictionary = chip_wrappers[n - 1]
			_on_chip(int(w["value"]), w["chip"])
	elif phase == "dropping" and draft_row.visible:
		var kids := draft_row.get_children()
		if n >= 1 and n <= kids.size():
			var card := kids[n - 1] as DraftCard
			card.picked.emit(card.iid)


func _fmt_num(v: int) -> String:
	var s := str(v)
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return s + out


## 连锁系数显示（批6.5 bug③：GDScript % 不支持 "%.4g"，运行时 String format error
## 中断每把结算板）——%.2f 后去尾零：1.50→"1.5"、2.00→"2"、1.25→"1.25"，
## 对齐稿 .pk-settle 数字风格（"96 珠分 × 1.5 连锁 = 144 派彩"）。
func _fmt_ratio(v: float) -> String:
	var s := "%.2f" % v
	while s.ends_with("0"):
		s = s.substr(0, s.length() - 1)
	return s.trim_suffix(".")


# ============================================================
# 内件：比分柱 / 机关库 chips / draft 三选一卡
# ============================================================
class ScoreBars extends Control:
	## 「五把赛道」横轨（稿 .pk-score .track）：赢把金格 / 当前把 accent 描边 /
	## 她 par 金菱标悬当前把上方；新赢把上轨点亮闪光（§10 把结算柱状对比的轨上版）。
	var hist: Array = []
	var par: Array = []
	var cur_round := 1
	var active := false        # 回合进行中：仅此时才渲染「当前把」accent 光晕/描边
	var _last_n := 0
	var _flash_ms := -10000

	func set_data(h: Array, p: Array, rnd: int, active_ := true) -> void:
		if h.size() < hist.size():
			_last_n = 0   # 换局/回放中隐去本把：计数复位
		if h.size() > _last_n:
			_flash_ms = Time.get_ticks_msec()
		_last_n = h.size()
		hist = h
		par = p
		cur_round = rnd
		active = active_
		queue_redraw()

	func _process(_delta: float) -> void:
		if Time.get_ticks_msec() - _flash_ms < 700:
			queue_redraw()   # 点亮闪光期间保帧

	func _draw() -> void:
		var w := size.x
		var h := size.y
		if w <= 1.0 or h <= 1.0:
			return
		var now := Time.get_ticks_msec()
		var gap := 4.0
		var cw := (w - gap * 4.0) / 5.0
		var ch := 16.0
		var cy := h - ch - 2.0   # 轨道贴下，顶部留 par 菱标位（稿 track 上方 .par）
		for i in 5:
			var cell := Rect2((cw + gap) * float(i), cy, cw, ch)
			var my := 0
			var hpar := -1.0
			if i < hist.size():
				my = int(hist[i].get("my", 0))
				hpar = float(hist[i].get("par", -1.0))
				if hpar < 0.0 and i < par.size():
					hpar = float(par[i])
			var won := hpar >= 0.0 and float(my) >= hpar
			if won:
				# 赢把金格（稿 .track i.w：金渐变 + 深金字 + 金晕）
				UIKit.draw_radial_glow(self, cell.get_center() + Vector2(0, 2),
						cw * 0.9, Color(UIKit.COL_PRIZE, 0.30), 6)
				draw_style_box(UIKit.flat(UIKit.COL_PRIZE, Color.TRANSPARENT, 5), cell)
				draw_style_box(UIKit.flat(Color(UIKit.COL_PRIZE, 0.5).lightened(0.4),
						Color.TRANSPARENT, 5),
						Rect2(cell.position, Vector2(cell.size.x, cell.size.y * 0.45)))
			else:
				draw_style_box(UIKit.flat(Color(0, 0, 0, 0.42), Color(1, 1, 1, 0.18), 5, 1), cell)
				if i == cur_round - 1 and active:
					# 当前把 accent 描边（稿 .track i.cur）；红晕收 cw*0.55，
					# 防上溢轨顶留白压住 par 菱标（评审实拍打磨项）
					UIKit.draw_radial_glow(self, cell.get_center(), cw * 0.55,
							Color(UIKit.COL_HER, 0.25), 6)
					draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_HER, 5, 1.5),
							cell.grow(0.5))
			var played := i < hist.size()
			var val := str(my) if played else "—"
			var vcol := Color("3a2a10") if won \
					else (Color(1, 1, 1, 0.85) if played else UIKit.COL_TEXT_3)
			draw_string(UIKit.font_bold(),
					Vector2(cell.position.x, cell.position.y + ch * 0.5 + 3.0), val,
					HORIZONTAL_ALIGNMENT_CENTER, cw, 8, vcol)
			# 新赢把点亮闪光（§10）
			if i == hist.size() - 1 and now - _flash_ms < 650:
				var k := float(now - _flash_ms) / 650.0
				draw_style_box(UIKit.flat(Color.TRANSPARENT,
						Color(UIKit.COL_FX_GOLD, (1.0 - k) * 0.8), 5, 2),
						cell.grow(1.0 + k * 4.0))
		# 她 par 金菱标（稿 .track .par：◆她 par N 金字悬当前把上方）
		if cur_round >= 1 and cur_round <= par.size():
			var px := (cw + gap) * float(cur_round - 1) + cw * 0.5
			var txt := "◆她 par %d" % int(par[cur_round - 1])
			var tw := UIKit.font_bold().get_string_size(txt, HORIZONTAL_ALIGNMENT_LEFT, -1, 8).x
			var tx := clampf(px - tw * 0.5, 0.0, w - tw)
			draw_string(UIKit.font_bold(), Vector2(tx, cy - 6.0), txt,
					HORIZONTAL_ALIGNMENT_LEFT, -1, 8, UIKit.COL_PRIZE)


class InvChip extends PanelContainer:
	## 机关库条目（稿 .pk-item 63×38：体系色点 + 名 + TIER；选中=accent 边）
	signal picked(iid: String)

	var iid := ""
	var sel := false
	var _sb: StyleBoxFlat

	func _init(iid_: String, name_: String, tier: String, desc: String) -> void:
		iid = iid_
		custom_minimum_size = Vector2(63, 38)
		mouse_filter = Control.MOUSE_FILTER_STOP
		focus_mode = Control.FOCUS_ALL   # D：机关库条目键盘可达
		tooltip_text = "%s\n%s" % [name_, desc] if desc != "" else name_
		_sb = UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG, 10, 1.5)
		_sb.content_margin_left = 4
		_sb.content_margin_right = 4
		_sb.content_margin_top = 4
		_sb.content_margin_bottom = 3
		add_theme_stylebox_override("panel", _sb)
		var v := VBoxContainer.new()
		v.alignment = BoxContainer.ALIGNMENT_CENTER
		v.add_theme_constant_override("separation", 1)
		v.mouse_filter = Control.MOUSE_FILTER_PASS
		add_child(v)
		var top := HBoxContainer.new()
		top.alignment = BoxContainer.ALIGNMENT_CENTER
		top.add_theme_constant_override("separation", 4)
		v.add_child(top)
		var dot := Panel.new()
		dot.custom_minimum_size = Vector2(9, 9)
		dot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		dot.mouse_filter = Control.MOUSE_FILTER_IGNORE
		dot.add_theme_stylebox_override("panel",
				UIKit.flat(_tier_col(tier), Color(1, 1, 1, 0.4), 3, 1))
		top.add_child(dot)
		var nm := UIKit.label(name_, 10, UIKit.COL_TEXT, true)
		top.add_child(nm)
		var tr := UIKit.label("TIER %s" % tier, 8, UIKit.COL_TEXT_2)
		tr.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		v.add_child(tr)
		add_child(_FocusRing.new(self))

	func _tier_col(tier: String) -> Color:
		match tier:
			"A":
				return UIKit.COL_PRIZE
			"B":
				return UIKit.COL_HER
			"D":
				return UIKit.COL_WIN
		return UIKit.COL_ME

	func set_selected(on: bool) -> void:
		sel = on
		if on:
			_sb.border_color = UIKit.COL_HER   # 稿 .pk-item.sel accent 边
			_sb.set_border_width_all(2)
		else:
			_sb.border_color = UIKit.COL_BORDER_STRONG
			_sb.set_border_width_all(1)
		queue_redraw()

	func _gui_input(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed \
				and ev.button_index == MOUSE_BUTTON_LEFT:
			picked.emit(iid)


class DraftCard extends PanelContainer:
	## 三选一竖卡（稿 .pk-draft .cand 64×76：字形图标 + 名 + 小效文案 + 底签"免费"；
	## 稀有度=卡框色染（参考模式 12），出卡即 draft_row 亮出（稿"出卡滑入"静态近似））
	signal picked(iid: String)

	var iid := ""

	func _init(iid_: String, name_: String, tier: String, desc: String) -> void:
		iid = iid_
		custom_minimum_size = Vector2(64, 76)
		mouse_filter = Control.MOUSE_FILTER_STOP
		focus_mode = Control.FOCUS_ALL   # D：draft 槽位键盘可达
		tooltip_text = "%s\n%s" % [name_, desc] if desc != "" else name_
		var tcol := _tier_col(tier)
		var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG.lerp(tcol, 0.55), 10, 1.5)
		sb.content_margin_left = 3
		sb.content_margin_right = 3
		sb.content_margin_top = 4
		sb.content_margin_bottom = 3
		add_theme_stylebox_override("panel", sb)
		var v := VBoxContainer.new()
		v.alignment = BoxContainer.ALIGNMENT_CENTER
		v.add_theme_constant_override("separation", 1)
		v.mouse_filter = Control.MOUSE_FILTER_PASS
		add_child(v)
		var g := GlyphIcon.new(iid, tcol, 16.0)
		g.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		v.add_child(g)
		var nm := UIKit.label(name_, 10, UIKit.COL_TEXT, true)
		nm.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		v.add_child(nm)
		if desc != "":
			var ds := UIKit.label(desc, 8, UIKit.COL_TEXT_2)
			ds.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			ds.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			ds.custom_minimum_size = Vector2(56, 0)
			v.add_child(ds)
		var sp := Control.new()
		sp.size_flags_vertical = Control.SIZE_EXPAND_FILL
		v.add_child(sp)
		var em := UIKit.label("免费", 8, UIKit.COL_GOLD_DEEP, true)
		em.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		v.add_child(em)
		add_child(_FocusRing.new(self))

	func _tier_col(tier: String) -> Color:
		match tier:
			"A":
				return UIKit.COL_PRIZE
			"B":
				return UIKit.COL_HER
			"D":
				return UIKit.COL_WIN
		return UIKit.COL_ME

	func _gui_input(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed \
				and ev.button_index == MOUSE_BUTTON_LEFT:
			picked.emit(iid)
		# P2-3：方向键挪到本卡后，回车/空格 = 选中（其余四桌同语义；PanelContainer
		# 不会被 Button 的 ui_accept 内建路径接管，故在 _gui_input 显式消费）
		elif ev.is_action_pressed("ui_confirm_shell") or ev.is_action_pressed("ui_accept"):
			picked.emit(iid)
			accept_event()


class GlyphIcon extends Control:
	## 机关字形小图（复用 PachinkoBoard.draw_item_glyph 程序化字形，库/draft 卡共用）
	var iid := ""
	var gcol := Color.WHITE

	func _init(iid_: String, col_: Color, box := 16.0) -> void:
		iid = iid_
		gcol = col_
		custom_minimum_size = Vector2(box, box)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		PachinkoBoard.draw_item_glyph(self, iid, size * 0.5, minf(size.x, size.y), gcol)


## 软删除（2026-12-05 HIG 改版）：自绘迷你钮已全部换 LuxButton，本类无引用，
## 按纪律保留源码不 rm，改名 .bak 后缀防误用。
class MiniBtn_bak_20261205 extends Button:
	## 稿 .btn.mini（24 高 11px r7 小钮）：gold=金面深字+厚度底边（稿 .btn.gold）/
	## plank=描边薄板 / ghost=无面无边。
	var txt := ""
	var variant := "plank"
	var fs := 11
	var _lbl: Label

	func _init(t: String, min_size: Vector2, variant_ := "plank", fs_ := 11) -> void:
		txt = t
		variant = variant_
		fs = fs_
		custom_minimum_size = min_size
		focus_mode = Control.FOCUS_NONE
		mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		for st in ["normal", "hover", "pressed", "disabled", "focus"]:
			add_theme_stylebox_override(st, StyleBoxEmpty.new())

	func _ready() -> void:
		var center := CenterContainer.new()
		center.set_anchors_preset(Control.PRESET_FULL_RECT)
		center.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(center)
		_lbl = UIKit.label(txt, fs,
				Color("3a2a10") if variant == "gold" else UIKit.COL_TEXT_2, true)
		_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		center.add_child(_lbl)

	func _process(_delta: float) -> void:
		if _lbl != null:
			_lbl.modulate = Color(1, 1, 1, 0.55) if disabled else Color.WHITE

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var rr := 7
		if variant == "gold":
			if disabled:
				draw_style_box(UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, rr, 1), r)
				return
			var bg := UIKit.COL_PRIZE.lightened(0.06) if is_hovered() else UIKit.COL_PRIZE
			# 厚度底边（稿 .btn.gold box-shadow 0 2px 0 gold-deep）
			draw_style_box(UIKit.flat(UIKit.COL_PRIZE_DEEP, Color.TRANSPARENT, rr),
					Rect2(r.position + Vector2(0, 2), r.size))
			draw_style_box(UIKit.flat(bg, Color.TRANSPARENT, rr), r)
			var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.35), rr - 1, 1)
			hi.border_width_left = 0
			hi.border_width_right = 0
			hi.border_width_bottom = 0
			draw_style_box(hi, r.grow(-1.0))
		elif variant == "ghost":
			if disabled:
				return
			var hov := is_hovered()
			draw_style_box(UIKit.flat(UIKit.COL_BG_SUNKEN if hov else Color.TRANSPARENT,
					UIKit.COL_BORDER if hov else Color.TRANSPARENT, rr, 1), r)
		else:
			if disabled:
				draw_style_box(UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, rr, 1), r)
				return
			draw_style_box(UIKit.flat(
					Color(UIKit.COL_TEXT, 0.05) if is_hovered() else Color.TRANSPARENT,
					UIKit.COL_BORDER_STRONG, rr, 1.5), r)


## 软删除（2026-12-05 HIG 改版）：顶栏小铭牌已换 panel_sb 卡片底 + 金字，本类无引用。
class WoodPlaque_bak_20261205 extends Control:
	## 稿 .topbar .hallmark（v2）：木底金字自绘铭牌（拟物语言废止，保留源码备查）。
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		UIKit.draw_gradient_v(self, r,
				[[0.0, UIKit.COL_WOOD_MID], [1.0, UIKit.COL_WOOD_LO]], 8.0)
		draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(UIKit.COL_PRIZE, 0.55), 8, 1), r)
		var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.18), 7, 1)
		hi.border_width_left = 0
		hi.border_width_right = 0
		hi.border_width_bottom = 0
		draw_style_box(hi, r.grow(-1.0))
		draw_string(UIKit.font_bold(), Vector2(0, size.y * 0.5 + 5.0),
				Hallmark.spaced("暖栗酒馆"), HORIZONTAL_ALIGNMENT_CENTER, size.x, 14,
				UIKit.COL_PRIZE)


class RailPlate extends Control:
	## 稿 .controls：深毡+木沿竖栏垫底容器。自身只做裁剪（clip_contents 只裁子节点、
	## 不裁控件自身 _draw——返修 Bug1/2：径向圆盘 r≈438/暗角 r≈335 曾越界画到
	## controls 块外盖死 HUD），实际绘制全部在被裁子层 RailCanvas
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		clip_contents = true
		var c := RailCanvas.new()
		c.set_anchors_preset(Control.PRESET_FULL_RECT)
		add_child(c)


class RailCanvas extends Control:
	## 稿 .controls 画层：radial felt 混黑 + 2px 木边 + 顶部内阴影 + 暗角 +
	## 7px inset 缝线虚线 .45 + 噪点——三主题下恒深毡亮字操作台
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		texture_repeat = CanvasItem.TEXTURE_REPEAT_ENABLED   # 噪点 140×140 平铺

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		# 深毡径向底（稿 radial ellipse 130% 90% at 50% 28%：felt 混黑 48/56/72%）
		var c0 := UIKit.COL_FELT * 0.52
		var c1 := UIKit.COL_FELT_LO * 0.44
		var c2 := UIKit.COL_FELT_LO * 0.28
		var ctr := Vector2(size.x * 0.5, size.y * 0.28)
		var maxr := size.length() * 0.72
		var n := 16
		for i in n:
			var k := 1.0 - float(i) / float(n)   # 1=中心
			var col: Color = c1.lerp(c2, k / 0.68) if k < 0.68 \
					else c0.lerp(c1, (k - 0.68) / 0.32)
			draw_circle(ctr, maxr * (1.0 - k), col)
		# 木沿 2px（稿 border 2px solid --wood-mid）
		draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_WOOD_MID, 14, 2), r)
		# 顶部内阴影（稿 inset 0 2px 10px black .45）
		var sh := UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.45), 10, 6)
		sh.border_width_left = 0
		sh.border_width_right = 0
		sh.border_width_bottom = 0
		draw_style_box(sh, r)
		UIKit.draw_vignette(self, Vector2(size.x * 0.5, size.y * 0.45),
				size.length() * 0.55, Color(0, 0, 0, 0.28))
		# 缝线虚线内衬（稿 ::before inset 7 / r9 / 1.5px dashed --stitch .45）
		_dash_rrect(Rect2(7.0, 7.0, size.x - 14.0, size.y - 14.0), 9.0,
				Color(UIKit.COL_STITCH, 0.45))
		draw_texture_rect(UIKit.noise_tex(), r, true, Color(0.5, 0.5, 0.5, 0.08))

	func _dash_rrect(r: Rect2, radius: float, col: Color) -> void:
		var segs := [
			[r.position, r.position + Vector2(r.size.x - radius, 0)],
			[r.position + Vector2(radius, r.size.y),
				r.position + Vector2(r.size.x - radius, r.size.y)],
			[r.position, r.position + Vector2(0, r.size.y - radius)],
			[r.position + Vector2(r.size.x, radius), r.position + r.size],
		]
		for s: Array in segs:
			_dash_line(s[0], s[1], col)
		var cs := [
			[r.position + Vector2(radius, radius), PI, PI * 1.5],
			[r.position + Vector2(r.size.x - radius, radius), PI * 1.5, TAU],
			[r.position + Vector2(radius, r.size.y - radius), PI * 0.5, PI],
			[r.position + Vector2(r.size.x - radius, r.size.y - radius), 0.0, PI * 0.5],
		]
		for c: Array in cs:
			var a: float = c[1]
			while a < float(c[2]):
				var a1 := minf(a + 7.0 / radius, float(c[2]))
				draw_arc(c[0], radius, a, a1, 6, col, 1.5)
				a = a1 + 5.0 / radius

	func _dash_line(a: Vector2, b: Vector2, col: Color) -> void:
		var dir := (b - a).normalized()
		var t := 0.0
		var total := a.distance_to(b)
		while t < total:
			var t1 := minf(t + 7.0, total)
			draw_line(a + dir * t, a + dir * t1, col, 1.5)
			t = t1 + 5.0


## D：自绘卡片焦点环。PanelContainer 自身 _draw 由 C++ 占用，不能在子类覆写，
## 故用全屏子层在 has_focus() 时画 3px COL_FOCUS_RING 外环。
class _FocusRing extends Control:
	var target: Control

	func _init(t: Control) -> void:
		target = t
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)
		target.focus_entered.connect(queue_redraw)
		target.focus_exited.connect(queue_redraw)

	func _draw() -> void:
		if target == null or not target.has_focus():
			return
		var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 10, 3)
		draw_style_box(ring, Rect2(Vector2.ZERO, size).grow(3.0))
