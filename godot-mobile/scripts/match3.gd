extends Control
## 消除战斗（G4 双棋盘）—— Godot 表现层。游戏逻辑权威在后端 Python 引擎
## （games/match3.py，快照契约冻结），本场景只做：双盘渲染 / 拖动交换输入 /
## 本地演出时序（swap → 逐波 消除→下落）/ 中二喊字 / HUD / 押注 / 结算。
##
## 协议（实测 _m3_probe.py + service.py）：
##   game_start{match3} → game_state(betting) → game_bet{amount} →
##   game_state(player_turn) → game_action{swap|ult} →
##   [还剩交换次数: 1 条 game_state(last_resolve=mine)] 或
##   [换完: game_state(dealer_turn, 我那手) → 她想 LLM… → game_state(她的手)] → … → settled
## 演出契约：last_resolve.id 去重；动画期间新快照挂起（held），播完先应用 HUD
## 再看挂起快照；id 相同的快照不重播。busy/cascade 双锁对齐 DOM 渲染器 v3。

const N := Match3Board.N
const ITEM_NAMES := {"recolor": "换色石", "clear8": "局部清屏", "echo": "回响",
		"extra": "再动", "lock": "禁锢锁", "hammer": "拆咒锤",
		"dice": "戏命骰", "fog": "混乱雾"}
const CALLOUT_BIG := {
	"a": {"lines": ["斩！", "一闪！"], "tone": "red"},
	"h": {"lines": ["愈·光！", "圣辉！"], "tone": "green"},
	"s": {"lines": ["铁壁！", "不动如山！"], "tone": "blue"},
	"e": {"lines": ["雷驰！", "过载！"], "tone": "gold"},
}
## 喊字语义色（HIG §7.5：收编进 theme_tokens.gem_*；orange/darkred 为喊字备用 tone）
var TONES := {
	"red": UIKit.COL_GEM_ATK, "green": UIKit.COL_GEM_HEAL, "blue": UIKit.COL_GEM_SHIELD,
	"gold": UIKit.COL_GEM_ENERGY, "white": UIKit.COL_GEM_WILD,
	"orange": UIKit.COL_GEM_ORANGE, "magenta": UIKit.COL_GEM_CURSE,
	"darkred": UIKit.COL_GEM_DARKRED,
}
const FLAVOR := {
	"betting": ["她转着硬币，笑而不语", "她活动了一下手指，跃跃欲试", "她冲你眨了眨眼"],
	"player_turn": ["她托着腮，等着你的招", "她哼着歌，故作轻松", "她盯着你，眼神发亮"],
	"dealer_turn": ["她的目光扫过整张棋盘……", "她指尖轻敲桌面，盘算着什么", "她嘴角微扬，杀招将至"],
	"settled": ["胜负已分，尘埃落定"],
}
const CURSE_SELF_DMG := 15   # 与引擎同名的展示口径（每枚诅咒反噬伤害，仅战报用）

var snap: Dictionary = {}
var busy := false
## busy 复位路径审计（P0 排查记录，全部赋值点逐一配对）：
##   _on_deal/_try_swap/_send_ult/_on_same_bet/_on_change_bet/_start_new/_on_abandon_pressed
##     → 复位：下一条 game_state（_on_state 顶部 busy=false / resolve 播完复位）
##             或 error（_on_error busy=false + 乐观交换回退）。
##   _play_resolve（busy=true 与 cascade_lock=true 成对）→ 复位：函数尾成对复位
##     + held 快照在复位后才重放（再入由 cascade_lock 挡）。
##   已知盲区：动作发出后若响应快照与 error 都没到达（网络黑洞/乱序被覆盖），
##   busy 永远不复位 → _process 自愈守卫兜底（player_turn + 无演出 + 无挂起
##   超过 _busy_grace 秒强制复位）。
var _busy_stuck_t := 0.0
var _busy_grace := 2.5   # 宽限期：乐观演出 <0.4s、RTT 通常 <0.5s，2.5s 足够覆盖
# D4/B1 看门狗：连锁演出（cascade_lock）中途死亡（await 链被脚本错误/异常打断）
# 会让 cascade_lock 永久卡死 → 之后所有交换被状态门静默拒绝（用户实测『不能交换/
# 宝石停在任意处』）。每播完一波盖时间戳，超过 _cascade_grace 无进展即强制复位
# 并按权威快照整盘重铺（_resync_check）。
var _cascade_progress_ms := 0
var _cascade_grace_ms := 5000
var cascade_lock := false
var held_snap := {}
var last_resolve_id := -1
var pending_bet := 0
var _bet_min := 10
var _bet_cap := 1000
var _last_bet := 0
var _entered := false
var _auto_start_pending := true   # 每次进场只允许一次"无对局自动开局"；放弃/结算后的空外壳不再自动重开
var _wrong_game := false
var _pending_swap := []          # [i1, i2] 乐观交换，出错回退
var _swap_sent_ms := -1000000    # 我方交换发出时刻：回放前等乐观滑动动画播完
var _special_fired := false
var _co_last := {}
var _feed_round := -1
var _flavor_key := ""
var _last_enemy_key := ""
var _banner_tw: Tween
var _shake_tw: Tween
var _stats := {"you_dmg": 0, "her_dmg": 0, "her_chain": 0, "low_hp": 1.0, "ora_used": false}
# 拖动状态
var _drag_idx := -1
var _drag_start := Vector2.ZERO
var _drag_moved := false
## 点选两段式：先点一颗宝石，再点相邻格交换（与拖拽等效的第二条输入路径）
var _tap_idx := -1
var _kb_sel := -1               # 键盘游标选中首格（-1=未选；整盘一个焦点模型）

# 节点
var boards := {}                 # "you"/"foe" -> Match3Board
var board_tags := {}
var balance_label: Label
var hud_panels := {}             # side -> IdCard（v2 双人角本体；_flash_panel 沿用）
var badges := {}                 # side -> WaxBadge | null（稿 .badge-state，她侧=占上风）
var hp_bars := {}
var pip_rows := {}
var etext_labels := {}
var enote_labels := {}
var chip_rows := {}
var chat_stack: ChatStack        # 她头像角区对话气泡组（台词+聊天统一，09-26 定案）
var combo_tag: PanelContainer    # 连击金标（稿 .m3-combo：金底斜贴 + num-pop）
var round_label: Label
var phase_chip: PanelContainer
var phase_label: Label
var flavor_label: Label          # 回合卡氛围小字；系统提示临时借用此槽显示
var _flavor_tw: Tween
var env_row: HBoxContainer
var mstats_vals := {}            # "you_dmg"/"her_dmg"/"her_chain" -> 数值 Label（视觉稿 .mstats）
var feed_scroll: ScrollContainer
var feed_list: VBoxContainer
var mid_box: VBoxContainer
var banner: GradientPanel
var banner_main: Label
var banner_sub: Label
var stamps := {}                 # side -> 盘面浮层小章（她的行动公告，视觉稿 .stamp）
var fx_layer: Control
var shake_root: Control
var action_bar: GradientPanel
var bet_group: VBoxContainer
var bet_cap_label: Label
var deal_btn: LuxButton
var chip_wrappers: Array = []
var turn_group: VBoxContainer
var swap_pips: HBoxContainer     # 交换次数六角 pip（视觉稿 .spip）
var swap_cap: Label
var turn_hint: Label
var item_box: PanelContainer     # 道具槽（视觉稿 .slot：54 箱 + 图标 + 名）
var item_icon: TextureRect
var item_ph: Label               # 无图标道具的字符占位
var item_name: Label
var ult_btn: LuxButton
var recolor_row: HBoxContainer
var dealer_label: Label          # 她的回合时行动条占位提示
var settled_group: HBoxContainer
var same_btn: LuxButton
var change_btn: LuxButton
var abandoned_group: HBoxContainer
var abandon_btn: LuxButton
var abandon_armed := false
var bgm: AudioStreamPlayer
# 聊天（牌桌聊天以战报流 taunt 行 + HUD 气泡呈现，视觉稿无独立聊天框）
var chat_input: LineEdit
var _chat_stream_row: Control = null
var _chat_stream_idx := -1
var _chat_log: Array = []
var _chat_waiting := false
var records_drawer: RecordsDrawer   # 2026-12-05 改版：换共享组件
var rules_overlay: Control = null
# 闲置提示（体验包：5 秒无操作微光提示一个可行交换；纯前端本地计算）
const IDLE_HINT_AFTER := 5.0
var _idle_t := 0.0
var _hint_pair: Array = []


func _ready() -> void:
	add_child(NightSky.new())
	# 暖木牌桌（layout "table" 块；台呢印字 match3 无对应文案故留空）
	var table := FeltTable.new("")
	UIKit.place(table, Match3Layout.RECTS, "table")
	add_child(table)
	shake_root = Control.new()
	shake_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	shake_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(shake_root)

	_build_topbar()
	_build_board("foe", "board_her")
	_build_board("you", "board_me")
	# v2 稿 §9：双人角 = ID 卡（分段血条 + 能量格 + 徽标并入；panel_her/me 浮岛废除）
	_build_hud("foe", "idcard_her")
	_build_hud("you", "idcard_me")
	_build_mid()
	_build_combo_tag()
	_build_action_bar()
	_build_chat_bar()
	_build_records_drawer()

	fx_layer = Control.new()
	fx_layer.set_anchors_preset(Control.PRESET_FULL_RECT)
	fx_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(fx_layer)

	_build_bgm()


## 输入链路排查埋点（调用点保留：交换被拒的分支原因都从这里过）。
## 临时 debug 条已随复核完成移除；需要时把下面接回可见 Label 即可复用。
func _dbg(_text: String) -> void:
	pass


# ============================================================
# 静态构建
# ============================================================
func _build_bgm() -> void:
	bgm = AudioStreamPlayer.new()
	var stream: AudioStream = load("res://bgm/battle.mp3")
	if stream != null and (stream is AudioStreamMP3 or stream is AudioStreamOggVorbis):
		stream.loop = true
	bgm.stream = stream
	bgm.volume_db = -12.0
	add_child(bgm)


func _build_topbar() -> void:
	var tb := UIKit.topbar("消除战斗 · 双盘对决", GameIcon.new("gem", 12, UIKit.COL_GEM_ATK))
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	add_child(top)
	UIKit.place(top, Match3Layout.RECTS, "topbar")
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


func _build_board(side: String, rect_key: String) -> void:
	var b: Match3Board = Match3Board.new(side)
	UIKit.place(b, Match3Layout.RECTS, rect_key)
	for k in Match3Board.TEX_NAME:
		b.tex[k] = load("res://assets/match3/gem-%s.svg" % Match3Board.TEX_NAME[k])
	shake_root.add_child(b)
	boards[side] = b
	# 盘角标（谁在行动）：盘内右上角，毡面白字胶囊
	# HIG C：盘角标白字走 scrim 深衬底，不靠压暗毡面
	var tag: PanelContainer = UIKit.pill("", 11, Color.WHITE, UIKit.COL_SCRIM,
			Color(UIKit.COL_HER, 0.5) if side == "foe" else Color(UIKit.COL_ME, 0.55),
			Vector2(10, 3))[0]
	tag.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	tag.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	tag.offset_top = 10
	tag.offset_right = -10
	b.add_child(tag)
	board_tags[side] = tag.get_child(0)
	if side == "you":
		b.gui_input.connect(_on_board_input)


## HUD（v2 稿 §9：ID 卡 = 双人角本体）：头像框 + 名字/状态词 + 分段血条 +
## 能量格 + 徽标行 + 火漆徽章（她侧）；side 取快照口径 foe/you
func _build_hud(side: String, rect_key: String) -> void:
	var mine := side == "you"
	var card := IdCard.new("me" if mine else "her")
	UIKit.place(card, Match3Layout.RECTS, rect_key)
	shake_root.add_child(card)
	hud_panels[side] = card
	if not mine:
		card.name_label.text = AvatarView.display_name()   # persona 真名（步3b）
	card.state_label.text = "连击回合" if mine else "盯着你的棋盘"
	if not mine:
		badges[side] = card.make_badge()
	else:
		badges[side] = null

	# 她头像角区对话气泡组（09-26 定案：台词+聊天统一堆叠；锚稿 bubble_her 块，
	# 动态内容位不改稿。仅她侧建一份——原双侧单实例气泡只有 foe 侧被用过）
	if not mine:
		var br: Array = Match3Layout.RECTS["bubble_her"]
		chat_stack = ChatStack.new()
		chat_stack.http_base = Net.http_base   # 表情贴图根（P77：实例注入，类不依赖 autoload）
		chat_stack.position = Vector2(br[0], br[1])
		chat_stack.custom_minimum_size.x = br[2]
		chat_stack.z_index = 5
		shake_root.add_child(chat_stack)

	# HP 行：分段血条（残影/盾叠加/内嵌数值沿 v1 能力，样式=稿 .hpseg）
	var hprow := card.add_row("HP")
	var bar := HpBar.new(UIKit.COL_ME if mine else UIKit.COL_HER, not mine)
	bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hprow.add_child(bar)
	hp_bars[side] = bar

	# 能量行：方形格 + 计数 + 备注（稿 .pips）
	var erow := card.add_row("能量")
	var pips := HBoxContainer.new()
	pips.add_theme_constant_override("separation", 4)
	erow.add_child(pips)
	pip_rows[side] = pips
	var et := UIKit.label("0/6", 11, UIKit.COL_GOLD, true)
	erow.add_child(et)
	etext_labels[side] = et
	var enote := UIKit.label("", 11, UIKit.COL_TEXT_3)
	erow.add_child(enote)
	enote_labels[side] = enote

	# 徽标行（狂暴/攻势/道具/锁/反弹；稿 .buffs）
	var chips := HBoxContainer.new()
	chips.add_theme_constant_override("separation", 5)
	card.add_row().add_child(chips)
	chip_rows[side] = chips
	card._fit_height()


func _build_mid() -> void:
	# 中央细条（center_card 块 664×88）：上行回合胶囊、下行三统计细条；
	# 必须完全落在两盘之间的缝里，不与 you/foe 棋盘热区相交。
	mid_box = VBoxContainer.new()
	mid_box.add_theme_constant_override("separation", 8)
	mid_box.clip_contents = true
	UIKit.place(mid_box, Match3Layout.RECTS, "center_card")
	shake_root.add_child(mid_box)

	# 上行：回合胶囊一行（回合数 + 阶段 chip + 环境事件 chips）
	var row1 := HBoxContainer.new()
	row1.alignment = BoxContainer.ALIGNMENT_CENTER
	row1.add_theme_constant_override("separation", 10)
	mid_box.add_child(row1)
	round_label = UIKit.label("第 1 回合", 16, UIKit.COL_TEXT, true)
	row1.add_child(round_label)
	phase_chip = UIKit.pill("", 12, UIKit.COL_TEXT_2, UIKit.COL_BG_SUNKEN,
			UIKit.COL_BORDER)[0]
	row1.add_child(phase_chip)
	phase_label = phase_chip.get_child(0)
	env_row = HBoxContainer.new()
	env_row.alignment = BoxContainer.ALIGNMENT_CENTER
	env_row.add_theme_constant_override("separation", 6)
	row1.add_child(env_row)
	# 氛围/提示文本只作文本槽保留，不占可见行（避免压盘）
	flavor_label = UIKit.label("", 11, UIKit.COL_TEXT_2)
	flavor_label.visible = false

	# 战报流保留数据挂载，但脱离可见层（不进中央细条）
	feed_scroll = ScrollContainer.new()
	feed_list = VBoxContainer.new()
	feed_scroll.add_child(feed_list)

	# 下行：三统计细条（一行三格，贴在两盘之间缝里）
	var mstats := HBoxContainer.new()
	mstats.add_theme_constant_override("separation", 8)
	mid_box.add_child(mstats)
	var spec := [["her_chain", "她的最高连击", UIKit.COL_HER],
			["you_dmg", "你的总伤害", UIKit.COL_ME],
			["her_dmg", "她的总伤害", UIKit.COL_GOLD]]
	for s: Array in spec:
		var cell := PanelContainer.new()
		cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		cell.custom_minimum_size = Vector2(0, 36)
		var cell_sb := UIKit.panel_sb(true, 10)
		cell_sb.content_margin_top = 4
		cell_sb.content_margin_bottom = 4
		cell.add_theme_stylebox_override("panel", cell_sb)
		mstats.add_child(cell)
		var v := VBoxContainer.new()
		v.alignment = BoxContainer.ALIGNMENT_CENTER
		cell.add_child(v)
		var val := UIKit.label("0", 18, s[2], true)
		val.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		v.add_child(val)
		mstats_vals[s[0]] = val
		v.add_child(UIKit.label(str(s[1]), 10, UIKit.COL_TEXT_3))

	# 结算横幅（顶部胶囊：离开双盘热区，不覆盖任何格子；原稿居中会压我的棋盘）
	banner = GradientPanel.new([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]],
			14, Vector2(40, 18), UIKit.COL_BORDER, 1)
	banner.position = Vector2(60, 64)
	banner.size = Vector2(600, 84)
	banner.visible = false
	shake_root.add_child(banner)
	var bv := VBoxContainer.new()
	bv.alignment = BoxContainer.ALIGNMENT_CENTER
	banner.add_child(bv)
	banner_main = UIKit.label("你赢了", 22, UIKit.COL_TEXT, true)
	banner_main.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	bv.add_child(banner_main)
	banner_sub = UIKit.label("", 12, UIKit.COL_TEXT_2)
	banner_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	bv.add_child(banner_sub)


## 连击金标（稿 .m3-combo：金底深字、斜贴 6°、num-pop 出场；挂 layout "combo" 块位）
func _build_combo_tag() -> void:
	combo_tag = UIKit.pill("", 15, UIKit.COL_GOLD_INK, UIKit.COL_PRIZE,
			Color.TRANSPARENT, Vector2(16, 8))[0]
	combo_tag.rotation_degrees = 6.0
	combo_tag.visible = false
	combo_tag.mouse_filter = Control.MOUSE_FILTER_IGNORE
	shake_root.add_child(combo_tag)
	combo_tag.position = UIKit.rect_in(Match3Layout.RECTS, "combo", "table").position


var _combo_tw: Tween


func _show_combo(n: int) -> void:
	if combo_tag == null:
		return
	(combo_tag.get_child(0) as Label).text = "×%d 连击" % n
	combo_tag.visible = true
	combo_tag.modulate.a = 1.0
	combo_tag.reset_size()
	combo_tag.pivot_offset = combo_tag.size * 0.5
	combo_tag.scale = Vector2(0.5, 0.5)
	if _combo_tw != null:
		_combo_tw.kill()
	_combo_tw = create_tween()
	# reward 级：连击金标是规范 §7.5 唯一允许保留 BACK 过冲的信息元素（它就是奖励）
	_combo_tw.tween_property(combo_tag, "scale", Vector2.ONE, 0.24) \
			.set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	_combo_tw.tween_interval(1.2)
	_combo_tw.tween_property(combo_tag, "modulate:a", 0.0, 0.25)
	_combo_tw.tween_callback(func() -> void: combo_tag.visible = false)
func _build_action_bar() -> void:
	# 稿 .controls：透明操作区（桌下 bg 上，无底板）
	action_bar = GradientPanel.new([], 14, Vector2(0, 0))
	UIKit.place(action_bar, Match3Layout.RECTS, "controls")
	add_child(action_bar)

	# 竖屏操作区：外层 VBox 上下两行（上行=押注筹码+开局；下行=行动组/结算组），
	# 不再横版单行横排（720 宽 HBox 装不下筹码排+按钮+道具组）。
	var col := VBoxContainer.new()
	col.set_anchors_preset(Control.PRESET_FULL_RECT)
	col.alignment = BoxContainer.ALIGNMENT_CENTER
	col.add_theme_constant_override("separation", 10)
	action_bar.add_child(col)
	var row_top := HBoxContainer.new()
	row_top.alignment = BoxContainer.ALIGNMENT_CENTER
	row_top.add_theme_constant_override("separation", 18)
	col.add_child(row_top)
	var row_bot := HBoxContainer.new()
	row_bot.alignment = BoxContainer.ALIGNMENT_CENTER
	row_bot.add_theme_constant_override("separation", 18)
	col.add_child(row_bot)

	# ---- 押注组 ----
	bet_group = VBoxContainer.new()
	bet_group.add_theme_constant_override("separation", 5)
	row_top.add_child(bet_group)
	var blab := HBoxContainer.new()
	blab.add_theme_constant_override("separation", 10)
	bet_group.add_child(blab)
	blab.add_child(UIKit.label("押注 · 点选筹码", 11, UIKit.COL_TEXT_3, true))
	bet_cap_label = UIKit.label("", 11, UIKit.COL_GOLD, true)
	blab.add_child(bet_cap_label)
	var rack := HBoxContainer.new()
	rack.alignment = BoxContainer.ALIGNMENT_CENTER
	rack.add_theme_constant_override("separation", 10)
	bet_group.add_child(rack)
	for v: int in [10, 50, 100, 500]:
		var wrap := Control.new()
		wrap.custom_minimum_size = Vector2(46, 58)   # 行动条高 88：label+筹码须收在条内（曾溢出被聊天条挡点击）
		var chip := ChipView.new(v)
		chip.position = Vector2(0, 0)
		chip.pressed.connect(_on_chip.bind(v, chip))
		wrap.add_child(chip)
		rack.add_child(wrap)
		chip_wrappers.append({"wrap": wrap, "chip": chip, "value": v})
	var clear := LuxButton.new("ghost_red", "清零", "", "", Vector2(88, 44), 13)
	clear.pressed.connect(_on_clear_bet)
	rack.add_child(clear)

	var div1 := _vsep()
	row_top.add_child(div1)
	deal_btn = LuxButton.new("gold", "确认开局", "点选筹码下注", "play", Vector2(220, 48), 15)
	deal_btn.radius = 14
	deal_btn.sub_size = 11
	deal_btn.icon_px = 22
	deal_btn.pressed.connect(_on_deal)
	row_top.add_child(deal_btn)
	var div2 := _vsep()
	row_top.add_child(div2)
	deal_btn.set_meta("div2", div2)

	# ---- 回合组（视觉稿：六角交换 pip + 道具箱 + 大招金钮）----
	turn_group = VBoxContainer.new()
	turn_group.add_theme_constant_override("separation", 5)
	row_bot.add_child(turn_group)
	turn_group.add_child(UIKit.label("行动 · 你的回合", 11, UIKit.COL_TEXT_2, true))
	var trow := HBoxContainer.new()
	trow.alignment = BoxContainer.ALIGNMENT_CENTER
	trow.add_theme_constant_override("separation", 18)
	turn_group.add_child(trow)
	var swap_box := VBoxContainer.new()
	swap_box.add_theme_constant_override("separation", 4)
	trow.add_child(swap_box)
	var swapline := HBoxContainer.new()
	swapline.alignment = BoxContainer.ALIGNMENT_CENTER
	swapline.add_theme_constant_override("separation", 6)
	swap_box.add_child(swapline)
	swap_pips = HBoxContainer.new()
	swap_pips.add_theme_constant_override("separation", 6)
	swapline.add_child(swap_pips)
	for i in 2:
		swap_pips.add_child(Spip.new())
	swap_cap = UIKit.label("", 11, UIKit.COL_TEXT_2, true)
	swapline.add_child(swap_cap)
	turn_hint = UIKit.label("拖动宝石滑向相邻方向 · 也可点选相邻格交换", 11, Color(1, 1, 1, 0.55))
	swap_box.add_child(turn_hint)

	# 道具槽（视觉稿 .slot：54 箱 + 图标 + 名）
	var slotcol := VBoxContainer.new()
	slotcol.alignment = BoxContainer.ALIGNMENT_CENTER
	slotcol.add_theme_constant_override("separation", 4)
	trow.add_child(slotcol)
	item_box = PanelContainer.new()
	item_box.custom_minimum_size = Vector2(54, 54)
	item_box.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, 10, 1.5))
	slotcol.add_child(item_box)
	item_icon = TextureRect.new()
	item_icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	item_icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	item_icon.custom_minimum_size = Vector2(34, 34)
	item_box.add_child(item_icon)
	item_ph = UIKit.label("空", 17, UIKit.COL_TEXT_3, true)
	item_ph.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	item_box.add_child(item_ph)
	item_name = UIKit.label("空", 11, UIKit.COL_TEXT_2)
	item_name.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	slotcol.add_child(item_name)

	recolor_row = HBoxContainer.new()
	recolor_row.add_theme_constant_override("separation", 6)
	recolor_row.visible = false
	trow.add_child(recolor_row)
	for pair: Array in [["a", "换攻"], ["h", "换治"], ["s", "换盾"], ["e", "换能"]]:
		var rb := LuxButton.new("ghost_dark", str(pair[1]), "", "", Vector2(80, 44), 13)
		rb.pressed.connect(_send_ult.bind({"target": pair[0]}))
		recolor_row.add_child(rb)
	ult_btn = LuxButton.new("gold2", "兑现 · 星陨", "能量 0/6 · 充能中", "", Vector2(220, 48), 15)
	ult_btn.icon_px = 0
	ult_btn.pressed.connect(_send_ult.bind({}))
	trow.add_child(ult_btn)

	# ---- 她的回合提示 ----
	dealer_label = UIKit.label("她在棋盘上找杀招…", 15, UIKit.COL_GOLD, true)
	dealer_label.visible = false
	row_bot.add_child(dealer_label)

	# ---- 结算组 ----
	settled_group = HBoxContainer.new()
	settled_group.add_theme_constant_override("separation", 14)
	settled_group.visible = false
	row_bot.add_child(settled_group)
	same_btn = LuxButton.new("gold2", "再来一局 · 同注", "", "", Vector2(200, 48), 15)
	same_btn.pressed.connect(_on_same_bet)
	settled_group.add_child(same_btn)
	change_btn = LuxButton.new("ink", "换注再来", "", "", Vector2(132, 44), 14)
	change_btn.pressed.connect(_on_change_bet)
	settled_group.add_child(change_btn)
	settled_group.add_child(_lobby_btn())

	# ---- 弃局组 ----
	abandoned_group = HBoxContainer.new()
	abandoned_group.add_theme_constant_override("separation", 14)
	abandoned_group.visible = false
	row_bot.add_child(abandoned_group)
	abandoned_group.add_child(UIKit.label("对局已放弃 · 押注已退还", 14, UIKit.COL_TEXT_2))
	abandoned_group.add_child(_lobby_btn())

	for c: Control in [bet_group, deal_btn, deal_btn.get_meta("div2"), turn_group,
			dealer_label, settled_group, abandoned_group]:
		c.visible = false


func _vsep() -> Control:
	var s := ColorRect.new()
	s.color = UIKit.COL_SEPARATOR
	s.custom_minimum_size = Vector2(1, 54)
	s.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	return s


func _lobby_btn() -> LuxButton:
	var b := LuxButton.new("ghost_dark", "回大厅", "", "", Vector2(132, 44), 14)
	b.pressed.connect(_go_lobby)
	return b


## 聊天条（视觉稿 .chatline：窗口底部通栏 34px；牌桌聊天以战报 taunt 行 + HUD 气泡呈现）
func _build_chat_bar() -> void:
	var bar := Panel.new()
	UIKit.place(bar, Match3Layout.RECTS, "chatline")
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, 0, 1)
	sb.border_width_left = 0
	sb.border_width_right = 0
	sb.border_width_bottom = 0
	bar.add_theme_stylebox_override("panel", sb)
	add_child(bar)
	var row := HBoxContainer.new()
	row.set_anchors_preset(Control.PRESET_FULL_RECT)
	row.offset_left = 16
	row.offset_right = -16
	row.offset_top = 8
	row.offset_bottom = -8
	row.add_theme_constant_override("separation", 8)
	bar.add_child(row)
	chat_input = LineEdit.new()
	chat_input.placeholder_text = "随时和她说句话…（聊天/挑衅都会被她记住）"
	chat_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	chat_input.add_theme_font_override("font", UIKit.font())
	chat_input.add_theme_font_size_override("font_size", 13)
	chat_input.add_theme_color_override("font_color", UIKit.COL_TEXT)
	chat_input.add_theme_color_override("font_placeholder_color", UIKit.COL_TEXT_3)
	chat_input.add_theme_color_override("caret_color", UIKit.COL_HER)
	var isb := UIKit.flat(UIKit.COL_NIGHT, UIKit.COL_BORDER_STRONG, 999, 1)
	isb.content_margin_left = 12
	isb.content_margin_right = 12
	chat_input.add_theme_stylebox_override("normal", isb)
	chat_input.add_theme_stylebox_override("focus",
			UIKit.flat(UIKit.COL_NIGHT, Color(UIKit.COL_HER, 0.35), 999, 1))
	chat_input.text_submitted.connect(func(_t: String) -> void: _send_chat_text())
	chat_input.text_changed.connect(func(_t: String) -> void: _disarm_abandon())
	row.add_child(chat_input)
	var chat_send := LuxButton.new("pink", "", "", "play", Vector2(32, 32), 12)
	chat_send.capsule = true   # 实色圆钮（改版统一 32×32；原 24×24 低于最小点击区）
	chat_send.radius = 16
	chat_send.icon_px = 14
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
# 进出场 / 信号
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
		Net.persona_received.connect(_on_persona)   # 名签跟真名（头像 AvatarView 组刷新）
	busy = false
	cascade_lock = false
	held_snap = {}
	_auto_start_pending = true
	_clear_idle_hint()
	if bgm.stream != null and not bgm.playing:
		bgm.play()
	Net.send("get_game_state")
	# HIG D：进场焦点落到你的棋盘（键盘可达起点；主 CTA 由 Tab 序到达）
	boards["you"].grab_focus()


## persona 下发（步3b 展示接线）：她侧 ID 卡名字对齐主窗配置
func _on_persona(_card: Dictionary) -> void:
	var foe: IdCard = hud_panels.get("foe")
	if foe != null:
		foe.name_label.text = AvatarView.display_name()


func on_leave() -> void:
	if bgm.stream != null:
		bgm.stop()


func _go_lobby() -> void:
	get_parent().call("show_lobby")


# ============================================================
# 拖动交换（唯一交互口径）：按住 = 拿起宝石跟随指针；拖到相邻格过阈 = 交换；
# 松手未构成交换 = 宝石落回原位（无点选两段式，无选中残留）。
# 输入契约（P0 修复）：cua/触控的 pointermove 是离散跳跃（单步 32~58px），
# 阈值判定必须事件驱动——任一 move 距「起点」超阈即触发；松手事件再兜底判定一次。
# ============================================================
func _on_board_input(ev: InputEvent) -> void:
	var b: Match3Board = boards["you"]
	if ev is InputEventMouseButton and ev.button_index == MOUSE_BUTTON_LEFT:
		if ev.pressed:
			_clear_idle_hint()
			var idx := b.idx_at(ev.position)
			if idx < 0:
				return
			# 点选等效：已选中一颗后，第二下落在相邻格 → 直接交换；同格再点 = 取消
			if _tap_pick(idx):
				return
			_tap_idx = idx
			_drag_idx = idx
			_drag_start = ev.position
			_drag_moved = false
			var g := b.gem(idx)
			if g != null and is_instance_valid(g):
				g.scale = Vector2.ONE * 1.08   # 拿起：微放大示意选中
			b.set_highlights(idx, -1)
		elif _drag_idx >= 0:
			_drag_step(b, ev.position, true)   # 松手：判定交换或落回
	elif ev is InputEventMouseMotion and _drag_idx >= 0:
		_drag_step(b, ev.position, false)


## 两格是否上下左右相邻（点选两段式判定用）。
func _is_adjacent(a: int, c: int) -> bool:
	return absi(a / N - c / N) + absi(a % N - c % N) == 1


## 点选两段式：选中第一颗；第二颗相邻则交换（返回是否触发交换），同格取消，否则改选第二颗。
func _tap_pick(idx: int) -> bool:
	var b: Match3Board = boards["you"]
	if _tap_idx >= 0:
		if _tap_idx == idx:
			b.set_highlights(-1, -1)
			_tap_idx = -1
			return false
		if _is_adjacent(_tap_idx, idx):
			var a := _tap_idx
			_tap_idx = -1
			b.set_highlights(-1, -1)
			_try_swap(a, idx)
			return true
	_tap_idx = idx
	return false


## 位移 → 目标邻格（轴向主位移决定方向）。无指向返回 -1。
func _drag_target(d: Vector2) -> int:
	var th := maxf(12.0, boards["you"].cell * 0.28)
	if absf(d.x) < th and absf(d.y) < th:
		return -1
	var nr := _drag_idx / N
	var nc := _drag_idx % N
	if absf(d.x) >= absf(d.y):
		nc += 1 if d.x > 0.0 else -1
	else:
		nr += 1 if d.y > 0.0 else -1
	if nr < 0 or nr >= N or nc < 0 or nc >= N:
		return -1
	return nr * N + nc


## 拖动/松手统一判定。is_release=false：宝石跟随 + 高亮 + 深阈（0.55 格）触发；
## is_release=true：已朝相邻格移动过阈即触发（浅拖也算拖），否则按点选/弹回收尾。
func _drag_step(b: Match3Board, pos: Vector2, is_release: bool) -> void:
	var d := pos - _drag_start
	_drag_moved = _drag_moved or d.length() > 10.0
	var tgt := _drag_target(d)
	var g := b.gem(_drag_idx)
	if g != null and is_instance_valid(g):
		g.position = pos - Vector2(Match3Board.PAD, Match3Board.PAD)
		g.scale = Vector2.ONE * 1.08
	b.set_highlights(_drag_idx, tgt)   # 拖动中只高亮落点
	if is_release:
		_finish_drag(b, tgt)   # 交换只在松手时结算（用户定案：没松手不交换）


## 松手：构成交换则交换；否则宝石落回原位（无点选两段式，松手即取消拿起）
func _finish_drag(b: Match3Board, tgt: int) -> void:
	var idx := _drag_idx
	_drag_idx = -1
	b.set_highlights(-1, -1)
	var g := b.gem(idx)
	if tgt >= 0 and _drag_moved:
		# 受理：不回位，a 从指针当前位置顺滑滑向 b 的格子（swap_visual 接管）；
		# 拒绝：无论哪条拒绝路径，宝石必须顺滑落回原位（2026-09-09 B1 整改）
		var accepted := _try_swap(idx, tgt)
		if g != null and is_instance_valid(g):
			g.scale = Vector2.ONE
			if not accepted:
				_dbg("松手 %d→%d 未受理 → 强制落回" % [idx, tgt])
				var tb := create_tween()
				tb.tween_property(g, "position", b.layer_center(idx), 0.16) \
						.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
		return
	_dbg("松手 %d 未构成交换 → 落回" % idx)
	if g != null and is_instance_valid(g):
		g.scale = Vector2.ONE
		var tw := create_tween()
		tw.tween_property(g, "position", b.layer_center(idx), 0.14) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


func _process(delta: float) -> void:
	# 兜底：release 事件丢失（指针捕获边缘情况）时按按钮态收尾
	if _drag_idx >= 0 and not Input.is_mouse_button_pressed(MOUSE_BUTTON_LEFT):
		_drag_step(boards["you"], boards["you"].get_local_mouse_position(), true)
	# P0 自愈守卫：player_turn + 无连锁演出（cascade=false）+ 无挂起快照时，
	# busy 不应长时间为真（演出窗口 <0.4s、RTT 通常 <0.5s）。超过宽限期即强制
	# 复位，防一切遗漏路径卡死对局；真在演出/等她的回合时守卫不介入。
	if busy and not cascade_lock and held_snap.is_empty() \
			and str(snap.get("phase", "")) == "player_turn":
		_busy_stuck_t += delta
		if _busy_stuck_t >= _busy_grace:
			_busy_stuck_t = 0.0
			busy = false
			_dbg("自愈守卫：player_turn 无演出 busy 超 %.1fs → 强制复位" % _busy_grace)
			_render_controls(snap)
	else:
		_busy_stuck_t = 0.0
	# B1 看门狗：cascade_lock 挂起超过宽限无进展 → 强制解锁并按权威快照整盘重铺
	# （防 await 链中途死亡造成永久『不能交换』）
	if cascade_lock and Time.get_ticks_msec() - _cascade_progress_ms > _cascade_grace_ms:
		_dbg("自愈守卫：cascade 演出 %.1fs 无进展 → 强制解锁+resync"
				% (_cascade_grace_ms / 1000.0))
		cascade_lock = false
		busy = false
		_resync_check()
	# 闲置提示（体验包）：你的回合无操作 5 秒 → 微光提示一个可行交换
	if str(snap.get("phase", "")) == "player_turn" and not busy and not cascade_lock \
			and _drag_idx < 0 and _pending_swap.is_empty():
		_idle_t += delta
		if _idle_t >= IDLE_HINT_AFTER and _hint_pair.is_empty():
			_hint_pair = _find_hint()
			if _hint_pair.size() == 2:
				boards["you"].set_hint_pair(_hint_pair)
			else:
				_idle_t = -IDLE_HINT_AFTER   # 无可换（等引擎洗牌护栏）：再等一个周期
	else:
		_clear_idle_hint()


## 清除闲置提示并重新计时（任何输入/状态变化都调用）
func _clear_idle_hint() -> void:
	_idle_t = 0.0
	_kb_sel = -1
	if not _hint_pair.is_empty():
		_hint_pair = []
		boards["you"].set_hint_pair([])


## 本地扫描一个可行交换（复用与引擎同源的整盘预检；纯前端，不动契约）
func _find_hint() -> Array:
	var board: String = boards["you"].board_str
	if board.length() != N * N:
		return []
	for i in N * N:
		if i % N < N - 1 and _local_precheck(board, i, i + 1):
			return [i, i + 1]
		if i + N < N * N and _local_precheck(board, i, i + N):
			return [i, i + N]
	return []


func _try_swap(i1: int, i2: int) -> bool:
	# 返回是否"受理"：true=已乐观交换（swap_visual 接管宝石位置）；
	# false=拒绝——调用方负责把宝石送回原位（2026-09-09 B1：拒绝路径原先
	# 静默返回，宝石停留在指针松手处=『任意放置/不回位』的根因）
	var b: Match3Board = boards["you"]
	var s := snap
	# 所有拒绝路径都进 debug 条（P0 排查口径：不允许静默吞交换）
	if s.is_empty() or str(s.get("phase", "")) != "player_turn" or busy or cascade_lock:
		_dbg("交换 %d↔%d 拒：状态门（phase=%s busy=%s cascade=%s）" % [i1, i2,
				str(s.get("phase", "-")), str(busy), str(cascade_lock)])
		return false
	if not bool(_dict(s.get("you")).get("swaps_left", 0)):
		_dbg("交换 %d↔%d 拒：swaps_left=0" % [i1, i2])
		b.shake_gem(i1)
		b.shake_gem(i2)
		return true   # 摇头动画自带回位
	var locked: Array = _arr(_dict(s.get("locked")).get("you"))
	if locked.has(i1) or locked.has(i2):
		_dbg("交换 %d↔%d 拒：禁锢锁" % [i1, i2])
		b.shake_gem(i1)
		b.shake_gem(i2)
		return true   # 摇头动画自带回位
	if absi(i1 / N - i2 / N) + absi(i1 % N - i2 % N) != 1:
		_dbg("交换 %d↔%d 拒：不相邻" % [i1, i2])
		return false
	if not _local_precheck(b.board_str, i1, i2):
		# 行业标准无效交换演出：滑到位再弹回（服务端仍是权威）
		_dbg("交换 %d↔%d 预检拒绝（交换后整盘无 ≥3 团块）" % [i1, i2])
		b.swap_bounce(i1, i2)
		Sfx.play("flip")
		_clear_idle_hint()
		return true   # 弹回动画自带回位
	busy = true
	_pending_swap = [i1, i2]
	b.swap_visual(i1, i2)
	Sfx.play("deal")
	_dbg("交换 %d↔%d 已发送 game_action=swap" % [i1, i2])
	_render_controls(s)
	Net.send("game_action", {"action": "swap",
			"params": {"a": [i1 / N, i1 % N], "b": [i2 / N, i2 % N]}})
	_swap_sent_ms = Time.get_ticks_msec()
	return true


## 本地预检 —— 与引擎 find_groups 完全同源（v3.2 团块判定）：交换后整盘跑
## 正交连通 ≥3 团块 flood-fill（w 贴团/connector、c 只与 c 成团）。
## 2026-09-09 修复：原实现仍是 v3.1 的行/列直线判定——团块版本下合法的
## L 形/异形交换会被本地误拒（弹回），与服务端规则不一致。
func _local_precheck(board: String, i1: int, i2: int) -> bool:
	var buf := ""
	for i in board.length():
		if i == i1:
			buf += board[i2]
		elif i == i2:
			buf += board[i1]
		else:
			buf += board[i]
	return _has_group(buf)


const _CLUSTER_COLORS := ["a", "h", "s", "e"]


## 引擎 find_groups 的"是否存在 ≥3 团块"布尔版（flood-fill，含 w 贴团/connector）
func _has_group(buf: String) -> bool:
	var seen := {}
	var wilds: Array = []
	for i in N * N:
		if buf[i] == "w":
			wilds.append(i)
	for start in N * N:
		if seen.has(start):
			continue
		var t: String = buf[start]
		seen[start] = true
		if t != "c" and not _CLUSTER_COLORS.has(t):
			continue                       # w 不自成一团（connector 规则另算）
		var stack: Array = [start]
		var cells: Array = [start]
		while not stack.is_empty():
			var cur: int = stack.pop_back()
			for d: int in [1, -1, N, -N]:
				if d == 1 and cur % N == N - 1:
					continue
				if d == -1 and cur % N == 0:
					continue
				var nb: int = cur + d
				if nb < 0 or nb >= N * N or seen.has(nb):
					continue
				if buf[nb] == t:
					seen[nb] = true
					stack.append(nb)
					cells.append(nb)
		if t == "c":
			if cells.size() >= 3:
				return true
			continue
		var touch := {}
		for w in wilds:
			for cc in cells:
				if absi(w / N - cc / N) + absi(w % N - cc % N) == 1:
					touch[w] = true
		if cells.size() + touch.size() >= 3:
			return true
	# 万能 connector：w 的正交同色邻格 ≥2 → 成团（"a w a" 隔位百搭）
	for w in wilds:
		var by_color := {}
		for d2: int in [1, -1, N, -N]:
			if d2 == 1 and w % N == N - 1:
				continue
			if d2 == -1 and w % N == 0:
				continue
			var nb2: int = w + d2
			if nb2 < 0 or nb2 >= N * N:
				continue
			var t2: String = buf[nb2]
			if t2 != "c" and _CLUSTER_COLORS.has(t2):
				by_color[t2] = int(by_color.get(t2, 0)) + 1
		for t3 in by_color:
			if int(by_color[t3]) >= 2:
				return true
	return false

func _on_state(s: Dictionary) -> void:
	if s.is_empty():
		return
	var gt := str(s.get("game_type", ""))
	if gt != "" and gt != "match3":
		# 桌上有别的对局（如 21点）：桌内直接给放弃出口（StaleGate）
		_wrong_game = true
		snap = {}
		busy = false
		cascade_lock = false
		_show_wrong_game(s)
		return
	_wrong_game = false
	if s.has("phase"):
		_auto_start_pending = false   # 见过真实对局后本场不再自动开局（放弃后的空外壳不重开）
	if cascade_lock:
		held_snap = s
		return
	var prev: Dictionary = snap
	snap = s
	busy = false
	_clear_idle_hint()

	if not s.has("phase"):
		# 无对局外壳 → 自动开一局消除战斗（仅进场后第一次；防放弃后又被塞进新局）
		if _auto_start_pending:
			_auto_start_pending = false
			round_label.text = "消除战斗"
			phase_label.text = "开局中…"
			Net.send("game_start", {"game_type": "match3"})
			_render_controls({})
		return

	var lr = s.get("last_resolve")
	var waves_ok: bool = lr is Dictionary and (lr.get("waves", []) as Array).size() > 0
	var fresh: bool = waves_ok and int(lr.get("id", -1)) != last_resolve_id
	var phase := str(s.get("phase", ""))
	if fresh and phase != "settled":
		last_resolve_id = int(lr.get("id"))
		_play_resolve(s, prev)
		return
	if fresh:
		last_resolve_id = int(lr.get("id"))
	_full_render(s, prev)


func _show_wrong_game(s: Dictionary) -> void:
	round_label.text = "消除战斗"
	phase_label.text = StaleGate.describe(s)
	flavor_label.text = StaleGate.hint()
	var bal := int(s.get("balance", -1))
	if bal >= 0:
		balance_label.text = _fmt(bal)
	for c: Control in [bet_group, deal_btn, deal_btn.get_meta("div2"), turn_group,
			dealer_label, settled_group, abandoned_group]:
		c.visible = false
	abandon_btn.visible = true   # 桌内直接放弃别桌残局（StaleGate 2026-10-01）
	_hide_banner()


func _full_render(s: Dictionary, prev: Dictionary) -> void:
	balance_label.text = _fmt(int(s.get("balance", 0)))
	var phase := str(s.get("phase", ""))
	var fresh_session: bool = phase == "betting" \
			or int(prev.get("session_id", -1)) != int(s.get("session_id", -1)) \
			or (not boards["you"].gems.any(func(g) -> bool: return g != null))
	if fresh_session:
		last_resolve_id = -1
		_last_enemy_key = ""
		_stats = {"you_dmg": 0, "her_dmg": 0, "her_chain": 0, "low_hp": 1.0, "ora_used": false}
		_clear_feed()
		for side in ["you", "foe"]:
			boards[side].clear_gems()
			boards[side].board_str = ""

	_render_mid(s, prev)
	_render_panels(s, prev)
	_announce_checks(s, prev)
	_update_banner(s)
	_render_boards(s)
	_render_controls(s)


func _render_mid(s: Dictionary, _prev: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	round_label.text = "第 %d 回合" % int(s.get("round", 1))
	var you: Dictionary = s.get("you", {}) if s.get("you", {}) is Dictionary else {}
	match phase:
		"player_turn":
			phase_label.text = "你的回合 · 剩余交换 %d" % int(you.get("swaps_left", 0))
			phase_chip.add_theme_stylebox_override("panel",
					UIKit.flat(Color(UIKit.COL_ME, 0.14), Color(UIKit.COL_ME, 0.4), 999, 1))
			phase_label.add_theme_color_override("font_color", UIKit.COL_ME)
		"dealer_turn":
			phase_label.text = "她的回合 · 找杀招中…"
			phase_chip.add_theme_stylebox_override("panel",
					UIKit.flat(Color(UIKit.COL_HER, 0.14), Color(UIKit.COL_HER, 0.4), 999, 1))
			phase_label.add_theme_color_override("font_color", UIKit.COL_HER)
		"betting":
			phase_label.text = "下注开局"
		"settled", "abandoned":
			phase_label.text = "对局结束"
		_:
			phase_label.text = phase
	board_tags["foe"].text = "她 · %s" % ("自动对局中" if phase == "dealer_turn" else "对局中")
	board_tags["you"].text = "你 · %s" % ("你的回合" if phase == "player_turn" else "等待中")
	# 环境
	for c in env_row.get_children():
		c.queue_free()
	for e: Dictionary in s.get("env", []) if s.get("env", []) is Array else []:
		var CN := {"atk": "攻", "heal": "治", "shield": "盾", "energy": "能"}
		# GDScript 的 % 不支持 %g：倍率按整值/一位小数显式拼，避免模板串残留
		var fac_v := float(e.get("factor", 1.0))
		var fac_txt := str(int(roundf(fac_v))) if absf(fac_v - roundf(fac_v)) < 1e-6 \
				else ("%.1f" % fac_v)
		var t: PanelContainer = UIKit.pill(
				"%s ×%s · 剩 %d 回合" % [CN.get(str(e.get("type", "")), "事件"),
				fac_txt, int(e.get("turns", 0))], 11,
				UIKit.COL_GOLD, UIKit.COL_WARNING_SOFT,
				UIKit.COL_GOLD)[0]
		env_row.add_child(t)
	# 氛围小字（阶段切换才换）
	var fkey := "settled" if phase in ["settled", "abandoned"] else phase
	if _flavor_key != fkey:
		_flavor_key = fkey
		var pool: Array = FLAVOR.get(fkey, [""])
		flavor_label.text = str(pool[(int(s.get("round", 1)) - 1) % pool.size()])
	# 战报回合分隔线
	if _feed_round != int(s.get("round", 1)):
		if _feed_round >= 0:
			_feed_divider("第 %d 回合" % int(s.get("round", 1)))
		_feed_round = int(s.get("round", 1))


func _render_panels(s: Dictionary, prev: Dictionary) -> void:
	_render_panel("foe", s, prev)
	_render_panel("you", s, prev)
	_stats.low_hp = minf(_stats.low_hp,
			float(int(_dict(s.get("you")).get("hp", 1))) \
			/ maxf(float(int(_dict(s.get("you")).get("hp_max", 1))), 1.0))


func _render_panel(side: String, s: Dictionary, prev: Dictionary) -> void:
	var now: Dictionary = s.get("foe", {}) if side == "foe" else s.get("you", {})
	if now.is_empty():
		return
	var was: Dictionary = prev.get(side, {}) if prev.get(side) is Dictionary else {}
	var hp := float(int(now.get("hp", 0)))
	var hp_max := maxf(float(int(now.get("hp_max", 1))), 1.0)
	var shield := float(int(now.get("shield", 0)))
	# 数值/盾徽标内嵌在 HP 轨上（视觉稿 .hnum/.shv）
	hp_bars[side].set_vals(hp, hp_max, shield)
	# 能量 pips
	var energy := int(now.get("energy", 0))
	var energy_max := int(now.get("energy_max", 6))
	_render_pips(side, energy, energy_max)
	var et: Label = etext_labels[side]
	et.text = "%d/%d" % [energy, energy_max]
	et.add_theme_color_override("font_color",
			UIKit.COL_FX_GOLD if energy >= energy_max else UIKit.COL_GOLD)
	var enote: Label = enote_labels[side]
	enote.text = "大招就绪" if energy >= energy_max else "还差 %d 格" % (energy_max - energy)
	enote.add_theme_color_override("font_color",
			UIKit.COL_FX_GOLD if energy >= energy_max else UIKit.COL_TEXT_3)
	# 徽标 chips
	var chips: HBoxContainer = chip_rows[side]
	for c in chips.get_children():
		c.queue_free()
	if bool(now.get("rage", false)):
		chips.add_child(UIKit.pill("狂暴", 11, UIKit.COL_DANGER,
				UIKit.COL_DANGER_SOFT, UIKit.COL_DANGER)[0])
	if int(now.get("atk_bonus", 0)) > 0:
		chips.add_child(UIKit.pill("攻势 +%d%%" % int(now.get("atk_bonus", 0)), 11,
				UIKit.COL_DANGER, UIKit.COL_DANGER_SOFT, UIKit.COL_DANGER)[0])
	var item_v = now.get("item")
	var item := "" if item_v == null else str(item_v)   # JSON null → ""（防 <null> 泄漏）
	if item != "":
		chips.add_child(UIKit.pill(str(ITEM_NAMES.get(item, item)), 11, UIKit.COL_GOLD,
				UIKit.COL_WARNING_SOFT, UIKit.COL_GOLD)[0])
	var deb: Dictionary = _dict(_dict(s.get("debuff")).get(side))
	# HIG 改版：待收编（下一轮）——debuff 紫（咒/反弹）语义色，本轮不改值
	if deb.get("dice", 0):
		chips.add_child(UIKit.pill("效果随机", 11, Color("7c55c8"),
				Color(0.541, 0.310, 0.816, 0.14), Color(0.541, 0.310, 0.816, 0.4))[0])
	if deb.get("mirror", 0):
		chips.add_child(UIKit.pill("反弹 %d%%" % int(deb.get("mirror", 0)), 11,
				Color("7c55c8"), Color(0.541, 0.310, 0.816, 0.14),
				Color(0.541, 0.310, 0.816, 0.4))[0])
	if side == "you" and (_dict(s.get("locked")).get("you", []) as Array).size() > 0:
		chips.add_child(UIKit.pill("锁 %d 格" % (_dict(s.get("locked"))
				.get("you", []) as Array).size(), 11, UIKit.COL_DANGER,
				UIKit.COL_DANGER_SOFT, UIKit.COL_DANGER)[0])
	# 占上风（稿：火漆徽章扣她 ID 卡角，她占上风时亮「占上风/LEADING」）
	var foe_now: Dictionary = s.get("you", {}) if side == "foe" else s.get("foe", {})
	var i_lead := hp / hp_max > float(int(foe_now.get("hp", 0))) \
			/ maxf(float(int(foe_now.get("hp_max", 1))), 1.0) + 0.001
	var badge = badges.get(side)
	if side == "foe" and badge != null and is_instance_valid(badge):
		if i_lead:
			badge.set_state("占上风", "LEADING")
			badge.visible = true
		else:
			badge.set_state("对局中", "PLAYING")
	# HP 变化演出：数值从盘面飞向 HUD（_fly_values，体验包）；此处只做音效/震屏/面板脉冲
	if not was.is_empty() and int(was.get("hp", 0)) != int(now.get("hp", 0)):
		var delta := int(now.get("hp", 0)) - int(was.get("hp", 0))
		if delta < 0:
			Sfx.play("m3_hurt")
			if side == "you":
				_shake(6.0)
			_flash_panel(side)
		else:
			Sfx.play("m3_heal")
			_flash_panel(side)


func _render_pips(side: String, energy: int, energy_max: int) -> void:
	var row: HBoxContainer = pip_rows[side]
	while row.get_child_count() > energy_max:
		row.get_child(row.get_child_count() - 1).queue_free()
		row.remove_child(row.get_child(row.get_child_count() - 1))
	while row.get_child_count() < energy_max:
		row.add_child(EnergyPip.new())
	for i in energy_max:
		(row.get_child(i) as EnergyPip).set_lit(i < energy)


func _render_boards(s: Dictionary) -> void:
	for side in ["foe", "you"]:
		var b: Match3Board = boards[side]
		b.set_locks(_dict(s.get("locked")).get(side, []) as Array)
		var board: String = str(_dict(s.get("boards")).get(side, ""))
		if board == "" or board == b.board_str:
			continue
		var empty: bool = not b.gems.any(func(g) -> bool: return g != null)
		b.build_all(board, "wave" if empty else "top")


# ============================================================
# 演出：连锁回放（last_resolve.id 去重在 _on_state）
# ============================================================
func _play_resolve(s: Dictionary, prev: Dictionary) -> void:
	cascade_lock = true
	busy = true
	_cascade_progress_ms = Time.get_ticks_msec()   # B1 看门狗：播放起点
	var lr: Dictionary = s.get("last_resolve", {})
	var side := str(lr.get("side", "you"))
	var waves: Array = lr.get("waves", []) as Array
	_special_fired = false
	var pre_energy := int(_dict(prev.get("you")).get("energy", -1))
	var b: Match3Board = boards[side]

	var sw = lr.get("swap")
	if sw is Dictionary and not sw.is_empty() and side == "foe":
		# 她的交换：先播两宝石互滑（我的交换在发送时已乐观播过）
		var a: Array = sw.get("a", [0, 0])
		var bb: Array = sw.get("b", [0, 1])
		b.swap_visual(int(a[0]) * N + int(a[1]), int(bb[0]) * N + int(bb[1]), 0.18)
		Sfx.play("flip")
		await _delay(0.2)
	elif lr.get("ult") != null:
		_feed_ult(side)
		Sfx.play("m3_skill")
		if side == "you":
			_callout("you", "兑现！", "l2", "gold")
		await _delay(0.12)
	else:
		# 我方交换：等乐观互滑动画（0.16s）播完再开始消除，a→b / b→a 两侧动画都可见
		var elapsed := (Time.get_ticks_msec() - _swap_sent_ms) / 1000.0
		await _delay(maxf(0.0, 0.2 - elapsed))

	for w: Dictionary in waves:
		_cascade_progress_ms = Time.get_ticks_msec()
		_flash_wave(w, side)
		if waves.size() >= 2:
			b.set_hot(true)   # 连击整盘变色位（06 Mixolumia：金描边 + 宝石提亮）
		await _delay(0.24)
		b.apply_after(str(w.get("board_after", "")))
		_play_later("m3_fall", 0.18)
		await _delay(0.34)

	b.set_hot(false)   # 演出结束还原盘沿（纯展示，时序不变）
	cascade_lock = false
	busy = false
	_combo_finish(waves.size(), side, lr, s, pre_energy)
	_render_boards(s)
	balance_label.text = _fmt(int(s.get("balance", 0)))   # resolve 路径不经过 _full_render，余额在此补刷
	_render_mid(s, s)      # 中轴列（回合/胶囊/阶段chip）同步终态——此前只刷面板导致胶囊数值滞后
	_render_panels(s, s)   # HUD 冻结到此刻才应用（数字不抢跑）
	_render_controls(s)
	_resync_check()


## 精灵/盘串一致性自愈：差量回放若有漏格/错位，整盘按终局串快速重铺（防永久空格）。
## P65：重铺基准优先取权威快照 snap.boards（获取点=_on_state:1027 先 snap=s 再进
## 演出，演出期新快照只挂 held_snap 不动 snap，故看门狗/播完触发本函数时
## snap.boards 即本次连锁的权威终局盘）；本地差量 board_str 由逐波 apply_after
## 维护，await 链死在中间波时停在中间波，按它重铺视觉差一波——仅在无权威快照
## （空外壳/串长不符）时回落差量兜底。
func _resync_check() -> void:
	for side in ["foe", "you"]:
		var b: Match3Board = boards[side]
		if b.board_str.length() != N * N:
			continue
		var want: String = str(_dict(snap.get("boards")).get(side, ""))
		if want.length() != N * N:
			want = b.board_str   # 无权威快照 → 维持差量兜底（P65）
		var bad := false
		for i in N * N:
			var g: Node2D = b.gems[i]
			if g == null or not is_instance_valid(g) \
					or str(g.get_meta("type")) != want[i]:
				bad = true
				break
		if bad:
			print("[M3] sprite/board desync on ", side, " → resync")
			b.build_all(want, "top")
	var held := held_snap
	held_snap = {}
	if not held.is_empty():
		_on_state(held)


func _flash_wave(w: Dictionary, side: String) -> void:
	var b: Match3Board = boards[side]
	var before := b.board_str
	var counts := {}
	var cleared: Array = w.get("cleared", []) as Array
	var cleared_idx: Array = []
	for rc: Array in cleared:
		var i: int = int(rc[0]) * N + int(rc[1])
		cleared_idx.append(i)
		var t := before[i] if i < before.length() else "a"
		counts[t] = int(counts.get(t, 0)) + 1
		var g := b.take_gem(i)
		if g != null:
			_clear_gem_anim(b, g, t)
	b.mark_socks(cleared_idx)   # 空穴暗槽（视觉稿 .cell.sock），refill 时自动清除
	Sfx.play("m3_burst" if cleared.size() >= 8 else "m3_pop")
	# 特殊消除盘面演出（纯展示）：4 连炸弹 3×3 爆闪 / 5 连同色全消闪光
	_special_wave_fx(b, cleared)
	# 特殊消除喊字（一次操作只喊第一条；普通 3 消禁喊）
	if not _special_fired and not cleared.is_empty():
		var maxt := ""
		for k in counts:
			if maxt == "" or int(counts[k]) > int(counts[maxt]):
				maxt = k
		if cleared.size() >= 12:
			_callout(side, "星灭！", "l2", "white")
			_special_fired = true
		elif cleared.size() >= 8:
			_callout(side, "爆裂·粉碎！", "l1", "orange")
			_special_fired = true
		elif maxt != "" and int(counts[maxt]) >= 6 and CALLOUT_BIG.has(maxt):
			var spec: Dictionary = CALLOUT_BIG[maxt]
			var lines: Array = spec["lines"]
			_callout(side, str(lines[randi() % lines.size()]), "l1", str(spec["tone"]))
			_special_fired = true
	var fx: Dictionary = w.get("fx", {}) if w.get("fx", {}) is Dictionary else {}
	if int(fx.get("atk", 0)) > 0:
		_flash_panel("foe" if side == "you" else "you")
		if side == "foe":
			_shake(5.0)
	_feed_wave(side, counts, fx)
	# 数值飞行（体验包）：从被消宝石质心飞向受方/己方 HUD
	if int(fx.get("atk", 0)) + int(fx.get("heal", 0)) + int(fx.get("shield", 0)) \
			+ int(fx.get("energy", 0)) > 0:
		var cen := Vector2.ZERO
		for rc: Array in cleared:
			cen += b.layer_center(int(rc[0]) * N + int(rc[1]))
		if cleared.size() > 0:
			cen = cen / float(cleared.size()) + Vector2(Match3Board.PAD, Match3Board.PAD)
			_fly_values(side, fx, b.global_position + cen)


## 数值飞行：伤害飞向受方 HUD，治疗/盾/充能飞向己方 HUD（二次贝塞尔，UIKit 同款曲线）
func _fly_values(attacker: String, fx: Dictionary, origin: Vector2) -> void:
	var flights: Array = []
	if int(fx.get("atk", 0)) > 0:
		flights.append(["−%d" % int(fx.get("atk", 0)), UIKit.COL_LOSE,
				"foe" if attacker == "you" else "you"])
	if int(fx.get("heal", 0)) > 0:
		flights.append(["+%d" % int(fx.get("heal", 0)), UIKit.COL_WIN, attacker])
	if int(fx.get("shield", 0)) > 0:
		flights.append(["盾 +%d" % int(fx.get("shield", 0)), UIKit.COL_ME, attacker])
	if int(fx.get("energy", 0)) > 0:
		flights.append(["充能 +%d" % int(fx.get("energy", 0)), UIKit.COL_FX_GOLD, attacker])
	var i := 0
	for f: Array in flights:
		var target_side: String = f[2]
		var dst := (hp_bars[target_side] as Control).get_global_rect().get_center()
		var l := UIKit.label(str(f[0]), 17, f[1], true)
		l.add_theme_color_override("font_outline_color", Color(0.05, 0.03, 0.1, 0.9))
		l.add_theme_constant_override("outline_size", 7)
		l.z_index = 20
		l.position = origin + Vector2(randf_range(-34, 34), randf_range(-18, 10))
		fx_layer.add_child(l)
		var ctrl := (l.position + dst) * 0.5 + Vector2(0, -80)
		var tw := create_tween()
		tw.tween_method(_bezier_step.bind(l, l.position, ctrl, dst), 0.0, 1.0, 0.6) \
				.set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_IN).set_delay(i * 0.09)
		tw.tween_callback(func() -> void:
			if is_instance_valid(l):
				l.queue_free()
			_flash_panel(target_side))
		i += 1


func _bezier_step(t: float, l: Control, p0: Vector2, p1: Vector2, p2: Vector2) -> void:
	if not is_instance_valid(l):
		return
	var a := p0.lerp(p1, t)
	var b2 := p1.lerp(p2, t)
	l.position = a.lerp(b2, t)
	l.modulate.a = 1.0 if t < 0.85 else clampf((1.0 - t) / 0.15, 0.0, 1.0)


## 特殊消除判定（纯展示近似）：同型 ≥5 或含直五连 → 全盘该色闪光；否则四连 → 炸弹 3×3 爆闪
func _special_wave_fx(b: Match3Board, cleared: Array) -> void:
	if cleared.size() < 4:
		return
	var by_type := {}
	for rc: Array in cleared:
		by_type.get_or_add(b.gem_type(int(rc[0]) * N + int(rc[1])), []).append([int(rc[1]), int(rc[0])])
	for t in by_type:
		var cells: Array = by_type[t]
		if cells.size() >= 5:
			_flash_type_cells(b, t)
			continue
		var run := _longest_run(cells)
		if run.size() >= 4:
			_bomb_flash(b, run[int(run.size() / 2.0)])


## 横/竖向最长连续段（cells = [c, r] 列表）
func _longest_run(cells: Array) -> Array:
	var best: Array = []
	for axis in 2:
		var lines := {}
		for c in cells:
			lines.get_or_add(c[1 - axis], []).append(c[axis])
		for k in lines:
			var arr: Array = lines[k]
			arr.sort()
			var run: Array = [arr[0]]
			for i in range(1, arr.size()):
				if int(arr[i]) - int(arr[i - 1]) == 1:
					run.append(arr[i])
				else:
					if run.size() > best.size():
						best = run.map(func(v): return [k, v] if axis == 0 else [v, k])
					run = [arr[i]]
			if run.size() > best.size():
				best = run.map(func(v): return [k, v] if axis == 0 else [v, k])
	return best


## 炸弹 3×3 爆闪（以 run 中心格为核）
func _bomb_flash(b: Match3Board, center: Array) -> void:
	var c0: int = center[0]
	var r0: int = center[1]
	for dr in range(-1, 2):
		for dc in range(-1, 2):
			var rr := r0 + dr
			var cc := c0 + dc
			if rr < 0 or rr >= N or cc < 0 or cc >= N:
				continue
			_cell_flash(b, Vector2(cc, rr), Color(UIKit.COL_GOLD, 0.55), 0.35, 60 + (absi(dr) + absi(dc)) * 50)
	_shake(4.0)


## 该色全盘连锁闪光（5 连同色全消）
func _flash_type_cells(b: Match3Board, t: String) -> void:
	var delay := 0.0
	for i in N * N:
		if b.gem_type(i) == t:
			_cell_flash(b, Vector2(i % N, i / N), Color(1, 1, 1, 0.5), 0.45, int(delay * 1000))
			delay += 0.03


## 单格闪光覆盖片：gold 矩形淡出（delay_ms 错峰）
func _cell_flash(b: Match3Board, rc: Vector2, col: Color, dur: float, delay_ms: int) -> void:
	var rect := ColorRect.new()
	rect.color = col
	rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	rect.position = Vector2(Match3Board.PAD + rc.x * b.pitch, Match3Board.PAD + rc.y * b.pitch)
	rect.size = Vector2(b.cell, b.cell)
	rect.z_index = 5
	b.add_child(rect)
	var tw := create_tween()
	tw.tween_interval(delay_ms / 1000.0)
	tw.tween_property(rect, "modulate:a", 0.0, dur)
	tw.tween_callback(rect.queue_free)


func _clear_gem_anim(b: Match3Board, g: Node2D, t: String) -> void:
	g.z_index = 6
	_burst(b, g.position, Match3Board.TYPE_TINT.get(t, Color.WHITE), 7)
	var tw := create_tween()
	tw.tween_property(g, "scale", Vector2.ONE * 1.25, 0.09) \
			.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
	tw.set_parallel(true)
	tw.tween_property(g, "scale", Vector2.ONE * 0.05, 0.2)
	tw.tween_property(g, "rotation", 0.55 if randf() < 0.5 else -0.55, 0.2)
	tw.tween_property(g, "modulate:a", 0.0, 0.2)
	tw.chain().tween_callback(g.queue_free)


func _combo_finish(n: int, side: String, lr: Dictionary, s: Dictionary,
		pre_energy: int) -> void:
	# 连击喊字按峰值一级
	if n >= 5 and not _stats.ora_used:
		_stats.ora_used = true
		_callout(side, "欧拉欧拉欧拉欧拉！！", "l3p", "white")
	elif n == 4:
		_callout(side, "暴风连斩！！", "l3", "red")
	elif n == 3:
		_callout(side, "三连·烈！", "l2", "gold")
	elif n == 2:
		_callout(side, "怒涛！", "l2", "white")
	if n >= 2:
		Sfx.play("m3_combo%d" % mini(n, 4))
		_show_combo(n)
	var t: Dictionary = lr.get("totals", {}) if lr.get("totals", {}) is Dictionary else {}
	if side == "you":
		_stats.you_dmg += int(t.get("dmg", 0))
	else:
		_stats.her_dmg += int(t.get("dmg", 0))
		_stats.her_chain = maxi(_stats.her_chain, n)
		if int(t.get("dmg", 0)) >= 25:
			_callout("you", "危！！", "l1", "darkred")
	# 能量充满：星辉满溢！
	var you: Dictionary = s.get("you", {}) if s.get("you", {}) is Dictionary else {}
	if side == "you" and pre_energy >= 0 and pre_energy < int(you.get("energy_max", 6)) \
			and int(you.get("energy", 0)) >= int(you.get("energy_max", 6)):
		_callout("you", "星辉满溢！", "l2", "gold")
		Sfx.play("m3_ready")
	_feed_total(side, t)
	_render_stats()
	# 她的行动公告（last_enemy 变化时）
	var le: Dictionary = s.get("last_enemy", {}) if s.get("last_enemy", {}) is Dictionary \
			else {}
	if side == "foe" and not le.is_empty():
		var key := "%s|%s" % [str(le.get("name", "")), str(le.get("desc", ""))]
		if key != _last_enemy_key:
			_last_enemy_key = key
			var text := "她发动【%s】%s" % [str(le.get("name", "")), str(le.get("desc", ""))]
			_announce(_strip(text))
			_feed_side_row("foe", _strip(text))


func _render_stats() -> void:
	(mstats_vals["you_dmg"] as Label).text = str(_stats.you_dmg)
	(mstats_vals["her_dmg"] as Label).text = str(_stats.her_dmg)
	(mstats_vals["her_chain"] as Label).text = str(_stats.her_chain)


# ============================================================
# 中二喊字 / 震屏 / 粒子 / 浮字 / 公告
# ============================================================
func _callout(side: String, text: String, tier: String, tone := "white") -> void:
	var now := Time.get_ticks_msec()
	if _co_last.has(text) and now - int(_co_last[text]) < 3000:
		return
	_co_last[text] = now
	var board: Match3Board = boards[side]
	var br := Rect2(board.global_position, board.size)
	var col: Color = TONES.get(tone, Color.WHITE)
	if tier != "l1":
		for c in fx_layer.get_children():
			if c.is_in_group("m3_callout_main"):
				c.queue_free()
	var holder := Control.new()
	holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	holder.set_meta("ttl", 0.8 if tier == "l1" else 1.3 if tier == "l2" else 1.8)
	fx_layer.add_child(holder)
	if tier == "l1":
		holder.add_to_group("m3_callout_main")
		var p: PanelContainer = UIKit.pill(text, 17, col, Color(0.055, 0.039, 0.110, 0.9),
				Color(col, 0.55), Vector2(14, 4))[0]
		holder.add_child(p)
		holder.position = br.position + Vector2(br.size.x * 0.5, 26)
		_pop_center(holder, p)
	elif tier == "l2":
		holder.add_to_group("m3_callout_main")
		var l := _big_label(text, 40, col)
		holder.add_child(l)
		holder.position = br.get_center()
		_pop_center(holder, l)
		_rise_fade(holder, 1.3)
	elif tier == "l3":
		holder.add_to_group("m3_callout_main")
		var l := _big_label(text, 40, col)
		holder.add_child(l)
		holder.position = br.get_center()
		_pop_center(holder, l)
		_rise_fade(holder, 1.8)
		_shake(7.0)
	else:   # l3p 逐字弹出（字用 modulate 隐藏而非 visible，保证容器先量出真实宽度）
		holder.add_to_group("m3_callout_main")
		var row := HBoxContainer.new()
		row.add_theme_constant_override("separation", 2)
		holder.add_child(row)
		var k := 0
		for ch in text:
			var l := _big_label(ch, 40, col)
			l.modulate.a = 0.0
			row.add_child(l)
			var tw := create_tween()
			tw.tween_interval(0.07 * k)
			tw.tween_callback(func() -> void:
				if is_instance_valid(l):
					l.modulate.a = 1.0
					l.pivot_offset = l.size / 2.0
					l.scale = Vector2(1.8, 1.8)
					var tw2 := create_tween()
					tw2.tween_property(l, "scale", Vector2.ONE, 0.12) \
							.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT))
			k += 1
		holder.modulate.a = 0.0
		var tw3 := create_tween()
		tw3.tween_interval(0.03)
		tw3.tween_callback(func() -> void:
			holder.position = br.get_center() - Vector2(row.size.x * 0.5, row.size.y * 0.5)
			holder.modulate.a = 1.0)
		_rise_fade(holder, 1.8)
		_shake(6.0)
	var tw4 := create_tween()
	tw4.tween_interval(float(holder.get_meta("ttl")))
	tw4.tween_callback(holder.queue_free)


func _big_label(text: String, px: int, col: Color) -> Label:
	var l := UIKit.label(text, px, col, true)
	l.add_theme_color_override("font_outline_color", Color(0.055, 0.03, 0.11, 0.9))
	l.add_theme_constant_override("outline_size", 12)
	return l


func _pop_center(holder: Control, content: Control) -> void:
	holder.modulate.a = 0.0
	var tw := create_tween()
	tw.tween_interval(0.01)
	tw.tween_callback(func() -> void:
		holder.position -= content.size * 0.5
		holder.pivot_offset = content.size * 0.5
		holder.modulate.a = 1.0
		holder.scale = Vector2(0.5, 0.5))
	tw.tween_property(holder, "scale", Vector2.ONE, 0.22) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


func _rise_fade(holder: Control, ttl: float) -> void:
	var tw := create_tween()
	tw.tween_interval(ttl * 0.55)
	tw.tween_property(holder, "position:y", holder.position.y - 26.0, ttl * 0.45) \
			.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
	var tw2 := create_tween()
	tw2.tween_interval(ttl * 0.7)
	tw2.tween_property(holder, "modulate:a", 0.0, ttl * 0.3)


func _shake(amp: float) -> void:
	if _shake_tw != null:
		_shake_tw.kill()
	_shake_tw = create_tween()
	for i in 6:
		var k := 1.0 - float(i) / 6.0
		var off := Vector2(randf_range(-amp, amp), randf_range(-amp, amp)) * k
		_shake_tw.tween_property(shake_root, "position", off, 0.05)
	_shake_tw.tween_property(shake_root, "position", Vector2.ZERO, 0.06)


func _burst(b: Match3Board, layer_pos: Vector2, tint: Color, n: int) -> void:
	var p := CPUParticles2D.new()
	p.position = b.global_position + Vector2(Match3Board.PAD, Match3Board.PAD) + layer_pos
	p.amount = n
	p.lifetime = 0.55
	p.one_shot = true
	p.explosiveness = 1.0
	p.spread = 180.0
	p.gravity = Vector2(0, 260)
	p.initial_velocity_min = 90.0
	p.initial_velocity_max = 200.0
	p.scale_amount_min = 2.5
	p.scale_amount_max = 5.0
	var grad := Gradient.new()
	grad.set_color(0, Color.WHITE)
	grad.set_color(1, Color(tint, 0.0))
	p.color = tint
	p.color_ramp = grad
	p.emitting = true
	fx_layer.add_child(p)
	get_tree().create_timer(1.1).timeout.connect(p.queue_free)


func _flash_panel(side: String) -> void:
	var panel: PanelContainer = hud_panels[side]
	var tw := create_tween()
	tw.tween_property(panel, "modulate", Color(1.25, 0.9, 0.95), 0.08)
	tw.tween_property(panel, "modulate", Color.WHITE, 0.22)


## 盘面浮层小章（视觉稿 .stamp.burst）：她的行动公告压在她盘上，短暂出现即消失
func _announce(text: String) -> void:
	var b: Match3Board = boards["foe"]
	var old = stamps.get("foe")
	if old != null and is_instance_valid(old):
		old.queue_free()
	# HIG 改版：待收编（下一轮）——她侧公告章粉/暗红语义色，本轮不改值
	var p: PanelContainer = UIKit.pill(_strip(text), 12, Color("ffd7e1"),
			Color(0.588, 0.157, 0.294, 0.9), Color(1.0, 0.620, 0.706, 0.75),
			Vector2(11, 4))[0]
	p.rotation_degrees = 2.0
	p.z_index = 7
	b.add_child(p)
	p.reset_size()
	p.position = Vector2(b.size.x * 0.5 - p.size.x * 0.5, 120)
	p.pivot_offset = p.size * 0.5
	p.scale = Vector2(0.7, 0.7)
	p.modulate.a = 0.0
	stamps["foe"] = p
	Sfx.play("m3_skill")
	var tw := create_tween()
	tw.set_parallel(true)
	tw.tween_property(p, "modulate:a", 1.0, 0.18)
	tw.tween_property(p, "scale", Vector2.ONE, 0.22) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.set_parallel(false)
	tw.tween_interval(2.4)
	tw.tween_property(p, "modulate:a", 0.0, 0.3)
	tw.tween_callback(p.queue_free)


func _play_later(key: String, delay: float) -> void:
	var tw := create_tween()
	tw.tween_interval(delay)
	tw.tween_callback(func() -> void: Sfx.play(key))


func _delay(t: float) -> void:
	await get_tree().create_timer(t).timeout


# ============================================================
# 战报流
# ============================================================
func _clear_feed() -> void:
	for c in feed_list.get_children():
		c.queue_free()
	_feed_round = -1


func _feed_add(row: Control) -> void:
	feed_list.add_child(row)
	while feed_list.get_child_count() > 30:
		feed_list.get_child(0).queue_free()
		feed_list.remove_child(feed_list.get_child(0))
	_scroll_feed()


func _scroll_feed() -> void:
	var sc := feed_scroll
	var tw := create_tween()
	tw.tween_interval(0.05)
	tw.tween_callback(func() -> void:
		if is_instance_valid(sc):
			sc.scroll_vertical = int(sc.get_v_scroll_bar().max_value))


## 战报行（视觉稿 .fi）：底色 + 阵营左条（wave/total）+ Rich 富文本——文字/宝石图标/
## 着色数值混排可换行（忠实对齐 DOM v3 的流式行，312px 窄列不再挤爆重叠）
func _fi_row(bb: String, style := "wave_you", fresh := false) -> PanelContainer:
	var p := PanelContainer.new()
	var sb := UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER, 10, 1)
	if style.begins_with("wave") or style == "total":
		sb.border_width_left = 3
		sb.border_color = UIKit.COL_ME if style.ends_with("you") else UIKit.COL_HER
	elif style == "taunt_her":
		sb.bg_color = UIKit.COL_ACCENT_SOFT
		sb.border_color = UIKit.COL_HER
	elif style == "taunt_me":
		sb.bg_color = UIKit.COL_INFO_SOFT
		sb.border_color = UIKit.COL_ME
	elif style == "sys":
		sb.bg_color = UIKit.COL_BG_SUNKEN
	sb.content_margin_left = 11
	sb.content_margin_right = 11
	sb.content_margin_top = 8
	sb.content_margin_bottom = 8
	p.add_theme_stylebox_override("panel", sb)
	p.mouse_filter = Control.MOUSE_FILTER_IGNORE   # 战报行纯展示：绝不吞棋盘拖拽/点击
	var rl := RichTextLabel.new()
	rl.bbcode_enabled = true
	rl.fit_content = true
	rl.scroll_active = false
	rl.selection_enabled = false
	rl.shortcut_keys_enabled = false
	rl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	rl.add_theme_color_override("default_color", UIKit.COL_TEXT)
	rl.add_theme_font_override("normal_font", UIKit.font())
	rl.add_theme_font_override("bold_font", UIKit.font_bold())
	rl.add_theme_font_size_override("normal_font_size", 12)
	rl.add_theme_font_size_override("bold_font_size", 12)
	rl.add_theme_constant_override("line_separation", 3)
	p.add_child(rl)
	rl.text = bb
	if fresh:
		# NEW 角标：PanelContainer 会把子节点撑满整行，须包一层 Control 定位右上角
		var wrap := Control.new()
		wrap.mouse_filter = Control.MOUSE_FILTER_IGNORE
		p.add_child(wrap)
		var badge := UIKit.label("NEW", 11, UIKit.COL_GOLD.darkened(0.45), true)
		badge.set_anchors_preset(Control.PRESET_TOP_RIGHT)
		badge.grow_horizontal = Control.GROW_DIRECTION_BEGIN
		badge.offset_top = -1
		badge.offset_right = -1
		var bb2 := UIKit.flat(UIKit.COL_FX_GOLD, Color.TRANSPARENT, 4, 0)
		bb2.content_margin_left = 5
		bb2.content_margin_right = 5
		bb2.content_margin_top = 1
		bb2.content_margin_bottom = 1
		badge.add_theme_stylebox_override("normal", bb2)
		wrap.add_child(badge)
		get_tree().create_timer(2.0).timeout.connect(wrap.queue_free)
	return p


func _bb_who(side: String) -> String:
	var c := "#" + (UIKit.COL_ME if side == "you" else UIKit.COL_HER).to_html(false)
	return "[color=%s][b]%s[/b][/color]" % [c, "你" if side == "you" else "她"]


func _bb_types(counts: Dictionary) -> String:
	var parts: Array[String] = []
	for t in counts:
		var col: String = "#" + Match3Board.TYPE_TINT.get(t, Color.WHITE).to_html(false)
		var ico := "res://assets/match3/gem-%s.svg" % Match3Board.TEX_NAME.get(t, "atk")
		parts.append("[img=17x17]%s[/img][color=%s][b]%s×%d[/b][/color]" %
				[ico, col, Match3Board.TYPE_CN.get(t, t), int(counts[t])])
	return "＋".join(parts)


func _feed_side_row(side: String, text: String, strong := false) -> void:
	var body := _bb_who(side) + ((("[b]%s[/b]" % text) if strong else text))
	_feed_add(_fi_row(body, "wave_" + side))


func _feed_wave(side: String, counts: Dictionary, fx: Dictionary) -> void:
	var bb := _bb_who(side) + " 消除 " + _bb_types(counts)
	var vals: Array[String] = []
	if int(fx.get("atk", 0)) > 0:
		vals.append("[color=#%s][b]−%d[/b][/color]" % [UIKit.COL_LOSE.to_html(false), int(fx.get("atk", 0))])
	if int(fx.get("heal", 0)) > 0:
		vals.append("[color=#%s][b]HP+%d[/b][/color]" % [UIKit.COL_WIN.to_html(false), int(fx.get("heal", 0))])
	if int(fx.get("shield", 0)) > 0:
		vals.append("[color=#%s][b]盾+%d[/b][/color]" % [UIKit.COL_ME.to_html(false), int(fx.get("shield", 0))])
	if int(fx.get("energy", 0)) > 0:
		vals.append("[color=#%s][b]充能+%d[/b][/color]" % [UIKit.COL_FX_GOLD.to_html(false), int(fx.get("energy", 0))])
	if int(fx.get("curse", 0)) > 0:
		vals.append("[color=#9b7bd4][b]咒×%d[/b][/color]" % int(fx.get("curse", 0)))
	if not vals.is_empty():
		bb += "  " + " ".join(vals)
	_feed_add(_fi_row(bb, "wave_" + side, true))


func _feed_total(side: String, t: Dictionary) -> void:
	var parts: Array[String] = []
	var dmg := int(t.get("dmg", 0))
	var heal := int(t.get("heal", 0))
	var shield := int(t.get("shield", 0))
	var energy := int(t.get("energy", 0))
	var curse_self := int(t.get("curse_self", 0))
	if dmg > 0:
		parts.append("对她 %d 伤害" % dmg if side == "you"
				else "受到 %d 伤害" % dmg)
	if heal > 0:
		parts.append(("回复 " if side == "you" else "她回复 ") + str(heal))
	if shield > 0:
		parts.append("护盾 +%d" % shield)
	if energy > 0:
		parts.append("能量 +%d" % energy)
	if curse_self > 0:
		parts.append("诅咒反噬 %d" % curse_self)
	if parts.is_empty():
		return
	_feed_side_row(side, "　".join(parts), true)


func _feed_ult(side: String) -> void:
	_feed_side_row(side, "兑现大招（能量兑换）", true)


func _feed_divider(text: String) -> void:
	var l := UIKit.label("—— %s ——" % text, 11, UIKit.COL_TEXT_3)
	l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_feed_add(l)


# ============================================================
# 公告检查（狂暴 / 随机事件）
# ============================================================
func _announce_checks(s: Dictionary, prev: Dictionary) -> void:
	if prev.is_empty() or int(s.get("seq", 0)) == int(prev.get("seq", 0)):
		return
	var le: Dictionary = s.get("last_enemy", {}) if s.get("last_enemy", {}) is Dictionary \
			else {}
	var event := str(s.get("last_event", ""))
	if event == "rage" and not bool(_dict(prev.get("foe")).get("rage", false)) \
			and bool(_dict(s.get("foe")).get("rage", false)):
		_announce("她被激怒，进入狂暴状态！")
		_callout("foe", "「哼…陪你认真玩！」", "l2", "magenta")
	elif event == "event":
		_announce("随机事件触发！")
		_feed_side_row("foe", "随机事件触发！", true)
	elif not le.is_empty() and _last_enemy_key == "":
		# 恢复对局时的既有 last_enemy：只登记不播报
		_last_enemy_key = "%s|%s" % [str(le.get("name", "")), str(le.get("desc", ""))]


# ============================================================
# 结算横幅
# ============================================================
func _update_banner(s: Dictionary) -> void:
	if str(s.get("phase", "")) != "settled" or str(s.get("summary", "")) == "":
		_hide_banner()
		return
	var win := str(s.get("result", "")) == "win"
	banner_main.text = "你赢了！" if win else "你倒下了…"
	banner_sub.text = _strip(str(s.get("summary", "")))
	if win:
		banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
		banner.set_border(UIKit.COL_BORDER)
		banner_main.add_theme_color_override("font_color", UIKit.COL_PRIZE)
		banner_sub.add_theme_color_override("font_color", UIKit.COL_TEXT_2)
		Sfx.play("win")
		if _stats.low_hp <= 0.3:
			_callout("you", "绝境·回天！", "l3p", "gold")
	else:
		banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
		banner.set_border(UIKit.COL_BORDER)
		banner_main.add_theme_color_override("font_color", UIKit.COL_LOSE)
		banner_sub.add_theme_color_override("font_color", UIKit.COL_TEXT_2)
		Sfx.play("lose")
	banner.visible = true
	await get_tree().process_frame
	banner.pivot_offset = banner.size * 0.5
	banner.scale = Vector2(0.6, 0.6)
	var tw := create_tween()
	tw.tween_property(banner, "scale", Vector2.ONE, 0.34) \
			.set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
	if _banner_tw != null:
		_banner_tw.kill()
	_banner_tw = create_tween()
	_banner_tw.tween_interval(3.4)
	_banner_tw.tween_callback(_hide_banner)


func _hide_banner() -> void:
	if _banner_tw != null:
		_banner_tw.kill()
		_banner_tw = null
	banner.visible = false


# ============================================================
# 操作区（按 phase 切组）
# ============================================================
func _render_controls(s: Dictionary) -> void:
	for c: Control in [bet_group, deal_btn, deal_btn.get_meta("div2"), turn_group,
			dealer_label, settled_group, abandoned_group]:
		c.visible = false
	_disarm_abandon()
	if _wrong_game:
		abandon_btn.visible = false
		return
	var phase := str(s.get("phase", "")) if not s.is_empty() else ""
	var active := bool(s.get("active", false)) if not s.is_empty() else false
	abandon_btn.visible = active and phase in ["betting", "player_turn", "dealer_turn"]

	if phase == "betting" and active:
		bet_group.visible = true
		deal_btn.visible = true
		deal_btn.get_meta("div2").visible = true
		_bet_min = int(s.get("bet_min", 10))
		_bet_cap = mini(int(s.get("bet_max", 1000)), int(s.get("balance", 0)))
		pending_bet = clampi(pending_bet, 0, _bet_cap)
		for w: Dictionary in chip_wrappers:
			w["chip"].disabled = busy or int(w["value"]) > _bet_cap
		_refresh_bet_ui()
	elif phase == "player_turn" and active:
		turn_group.visible = true
		var you: Dictionary = s.get("you", {})
		var swaps := int(you.get("swaps_left", 0))
		# 交换次数六角 pip（视觉稿 .spip/.swapcap）
		var pips: HBoxContainer = swap_pips
		while pips.get_child_count() > maxi(swaps, 1):
			pips.get_child(pips.get_child_count() - 1).queue_free()
			pips.remove_child(pips.get_child(pips.get_child_count() - 1))
		while pips.get_child_count() < maxi(swaps, 1):
			pips.add_child(Spip.new())
		for i in pips.get_child_count():
			(pips.get_child(i) as Spip).set_lit(i < swaps)
		swap_cap.text = "×%d" % swaps
		turn_hint.text = "拖动宝石滑向相邻方向 · 消不掉会被拒" if swaps > 1 \
				else "最后一次交换 · 珍惜手气"
		var item_v = you.get("item")
		var item := "" if item_v == null else str(item_v)   # JSON null → ""
		_update_item_slot(item)
		var full := int(you.get("energy", 0)) >= int(you.get("energy_max", 6))
		var locked := busy or cascade_lock
		if item == "recolor" and full:
			ult_btn.visible = false
			recolor_row.visible = true
			for b in recolor_row.get_children():
				b.disabled = locked
		else:
			recolor_row.visible = false
			ult_btn.visible = true
			var main_txt := "兑现 · %s" % (str(ITEM_NAMES.get(item, item)) if item != "" else "星陨")
			var sub := "能量 %d/%d · 释放" % [int(you.get("energy", 0)),
					int(you.get("energy_max", 6))] if full \
					else "能量 %d/%d · 充能中" % [int(you.get("energy", 0)),
					int(you.get("energy_max", 6))]
			if ult_btn.main_text != main_txt:
				ult_btn.main_text = main_txt
				ult_btn._rebuild_content()
			ult_btn.set_sub(sub)
			ult_btn.disabled = locked or not full
			ult_btn.pulse = full and not locked
	elif phase == "dealer_turn" and active:
		dealer_label.visible = true
		dealer_label.text = "她在棋盘上找杀招…"
	elif phase == "settled":
		settled_group.visible = true
		var bet := int(s.get("bet", 0))
		same_btn.visible = bet > 0 and bet <= int(s.get("balance", 0))
		same_btn.disabled = busy
		change_btn.disabled = busy
	elif phase == "abandoned":
		abandoned_group.visible = true


const ITEM_ICONS := {
	"hammer": "res://assets/match3/item-hammer.svg",
	"dice": "res://assets/match3/item-dice.svg",
}


## 道具槽渲染：有图用图（锤/骰），无图用名字首字符占位
func _update_item_slot(item: String) -> void:
	if item != "" and ITEM_ICONS.has(item):
		item_icon.texture = load(ITEM_ICONS[item])
		item_icon.visible = true
		item_ph.visible = false
	else:
		item_icon.visible = false
		item_ph.visible = true
		item_ph.text = "空" if item == "" else str(ITEM_NAMES.get(item, item)).substr(0, 1)
	item_name.text = str(ITEM_NAMES.get(item, item)) if item != "" else "空"
	# 2026-09-09 修复：Godot 4 无 get_theme_stylebox_override（创建时已 add override，
	# get_theme_stylebox 即取到本面板实例的 StyleBoxFlat）——原错误 API 每次快照
	# 渲染都抛脚本错误并中断整条 _render_controls 调用链（实测 P0）
	var sb: StyleBoxFlat = item_box.get_theme_stylebox("panel")
	sb.set_border_width_all(1 if item != "" else 1)
	sb.border_color = Color(UIKit.COL_GOLD, 0.55) if item != "" else Color(1, 1, 1, 0.18)
	if item == "":
		sb.set_border_width_all(1)


func _on_chip(v: int, chip: ChipView) -> void:
	if busy or v > _bet_cap:
		return
	Sfx.play("chip")
	pending_bet = mini(pending_bet + v, _bet_cap)
	for w: Dictionary in chip_wrappers:
		var sel: bool = w["chip"] == chip
		w["chip"].selected = sel
		var ty := 0.0 if sel else 6.0
		create_tween().tween_property(w["chip"], "position:y", ty, 0.12) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	_refresh_bet_ui()


func _on_clear_bet() -> void:
	if busy:
		return
	Sfx.play("flip")
	pending_bet = 0
	for w: Dictionary in chip_wrappers:
		w["chip"].selected = false
		create_tween().tween_property(w["chip"], "position:y", 12.0, 0.12)
	_refresh_bet_ui()


func _on_deal() -> void:
	if busy or pending_bet < _bet_min or pending_bet > _bet_cap:
		return
	Sfx.play("chip")
	deal_btn.disabled = true
	busy = true
	_last_bet = pending_bet
	Net.send("game_bet", {"amount": pending_bet})


func _refresh_bet_ui() -> void:
	bet_cap_label.text = ("已选 %d" % pending_bet) if pending_bet > 0 else ""
	if str(snap.get("phase", "")) == "betting":
		phase_label.text = ("下注开局 · 已选 %d" % pending_bet) if pending_bet > 0 else "下注开局"
	deal_btn.disabled = busy or pending_bet < _bet_min or pending_bet > _bet_cap
	deal_btn.set_sub(("押注 %d · 点击开局" % pending_bet) if pending_bet > 0 else "点选筹码下注")


func _send_ult(params: Dictionary) -> void:
	if busy or cascade_lock:
		return
	Sfx.play("m3_skill")
	busy = true
	_burst_at_my_hp()
	_render_controls(snap)
	Net.send("game_action", {"action": "ult", "params": params})


func _burst_at_my_hp() -> void:
	var anchor: Control = hp_bars["you"]
	var p := CPUParticles2D.new()
	p.position = anchor.global_position + anchor.size * 0.5
	p.amount = 16
	p.lifetime = 0.6
	p.one_shot = true
	p.explosiveness = 1.0
	p.spread = 180.0
	p.gravity = Vector2(0, 220)
	p.initial_velocity_min = 120.0
	p.initial_velocity_max = 220.0
	p.scale_amount_min = 2.5
	p.scale_amount_max = 5.0
	p.color = UIKit.COL_FX_GOLD
	p.emitting = true
	fx_layer.add_child(p)
	get_tree().create_timer(1.2).timeout.connect(p.queue_free)


func _on_same_bet() -> void:
	if busy:
		return
	busy = true
	_start_new(_last_bet)


func _on_change_bet() -> void:
	if busy:
		return
	busy = true
	_start_new(0)


func _start_new(bet: int) -> void:
	pending_bet = clampi(bet, 0, _bet_cap)
	Net.send("game_start", {"game_type": "match3"})


## 放弃（二次确认）
func _on_abandon_pressed() -> void:
	if not abandon_armed:
		abandon_armed = true
		abandon_btn.main_text = "确认放弃？"
		abandon_btn._rebuild_content()
		_sys_flash("放弃 = 退还押注 · 再点一次确认", UIKit.COL_GOLD)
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


# ============================================================
# 她的台词（game_comment）—— HUD 气泡（视觉稿 .bubble）+ 战报 taunt 行
# ============================================================
func _on_comment(payload: Dictionary) -> void:
	var text := _strip(str(payload.get("text", "")))
	if text.is_empty():
		return
	_feed_add(_taunt_row("her", text))   # 视觉稿 .fi.taunt 粉调行
	chat_stack.push(text, "her", true)   # 头像角区堆叠（打字机）


## 系统提示借用回合卡氛围槽（避免任何自由浮层），到期恢复氛围小字
func _sys_flash(t: String, col: Color) -> void:
	flavor_label.text = t
	flavor_label.add_theme_color_override("font_color", col)
	if _flavor_tw != null:
		_flavor_tw.kill()
	_flavor_tw = create_tween()
	_flavor_tw.tween_interval(4.0)
	_flavor_tw.tween_callback(func() -> void:
		_flavor_key = ""
		if not snap.is_empty():
			_render_mid(snap, snap))


func _on_system(text: String) -> void:
	var t := _strip(text)
	_feed_add(_system_row(t))
	# HIG 改版：待收编（下一轮）——系统提示成功绿，本轮不改值
	_sys_flash(t, Color("7fa88c"))


func _system_row(t: String) -> Control:
	return _fi_row("[color=#7fa88c]%s[/color]" % t, "sys")


func _on_error(payload: Dictionary) -> void:
	busy = false
	chat_stack.stop_typing()   # 等回复途中的错误：收掉"…"指示泡
	# 乐观交换被拒：回退本地盘面
	if not _pending_swap.is_empty():
		var b: Match3Board = boards["you"]
		b.swap_visual(_pending_swap[0], _pending_swap[1], 0.14)
		_pending_swap = []
	_pending_swap = []
	if _chat_waiting:
		_chat_waiting = false
		if chat_input != null:
			chat_input.editable = true
	# HIG 改版：待收编（下一轮）——错误提示红，本轮不改值
	_sys_flash("！%s" % _strip(str(payload.get("message", "操作失败"))), Color("ff8e9e"))
	_render_controls(snap)


# ============================================================
# 聊天（scope=game）→ 战报 taunt 行 + 她的 HUD 气泡；记录抽屉照旧
# ============================================================
func _send_chat_text() -> void:
	if chat_input == null:
		return
	var t := chat_input.text.strip_edges()
	if t.is_empty() or _chat_waiting:
		return
	chat_stack.push(t, "me")   # 我的话：她头像角区右对齐泡
	chat_stack.show_typing()
	chat_input.text = ""
	_chat_waiting = true
	Net.send("chat", {"message": t, "scope": "game"})


## taunt 风格战报行（视觉稿 .fi.taunt；我=蓝调，她=粉调）
## HIG 改版：待收编（下一轮）——我/她聊天字色（浅蓝/浅粉），本轮不改值
func _taunt_row(who: String, text: String) -> Control:
	var mine := who == "me"
	var row := _fi_row("", "taunt_me" if mine else "taunt_her")
	var rt := row.get_child(0) as RichTextLabel
	if StickerText.has_sticker(text):
		StickerText.feed_prefixed(rt, "我：" if mine else "她：",
				Color("c4d9ff") if mine else Color("ffc9d6"),
				_strip(text), Net.http_base, UIKit.font(), 12, 0.0)
	else:
		rt.text = ("[color=#c4d9ff][b]我：[/b][/color]" if mine
				else "[color=#ffc9d6][b]她：[/b][/color]") + _strip(text)
	return row


## 流式聊天行的正文刷新（她侧可带 [[stk:…]] 行内表情，贴图到货整条重排）
func _stream_chat_row(rt: RichTextLabel, text: String) -> void:
	if StickerText.has_sticker(text):
		StickerText.feed_prefixed(rt, "她：", Color("ffc9d6"), _strip(text),
				Net.http_base, UIKit.font(), 12, 0.0)
	else:
		rt.text = "她：" + _strip(text)


func _append_chat(who: String, text: String) -> void:
	# 只进战报流（live 兜底，G9 P1）；气泡在 send/done/comment 层整条上屏
	_chat_log.append({"who": who, "text": text})
	while _chat_log.size() > 40:
		_chat_log.pop_front()
	_feed_add(_taunt_row(who, text))


func _on_chat_ack(_payload: Dictionary) -> void:
	pass


func _on_chat_chunk(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	var piece := str(payload.get("text", ""))
	if piece.is_empty():
		return
	if _chat_stream_idx < 0:
		_append_chat("her", piece)
		_chat_stream_idx = _chat_log.size() - 1
		_chat_stream_row = feed_list.get_child(feed_list.get_child_count() - 1)
	else:
		_chat_log[_chat_stream_idx]["text"] = str(_chat_log[_chat_stream_idx]["text"]) + piece
		if _chat_stream_row != null and is_instance_valid(_chat_stream_row):
			_stream_chat_row(_chat_stream_row.get_child(0) as RichTextLabel,
					str(_chat_log[_chat_stream_idx]["text"]))


func _on_chat_done(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	var full := str(payload.get("full_text", ""))
	if _chat_stream_idx >= 0 and _chat_stream_idx < _chat_log.size():
		_chat_log[_chat_stream_idx]["text"] = full
	if _chat_stream_row != null and is_instance_valid(_chat_stream_row):
		_stream_chat_row(_chat_stream_row.get_child(0) as RichTextLabel, full)
	_chat_stream_row = null
	_chat_stream_idx = -1
	_chat_waiting = false
	if not full.strip_edges().is_empty():
		chat_stack.push(full, "her")   # 她的回复：头像角区整条上屏（表情由栈分派）
	else:
		chat_stack.stop_typing()   # 她选择沉默：只收指示泡


func _toggle_records() -> void:
	records_drawer.toggle(int(snap.get("session_id") or 0))


func _on_game_messages(payload: Dictionary) -> void:
	records_drawer.on_messages(payload)


func _toggle_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return
	rules_overlay = RulesOverlay.new("match3")
	add_child(rules_overlay)


## 键盘输入（HIG §2.9/§7.1）：Esc 关浮层；Enter/Space 主行动；1..5 槽位；方向键棋盘游标。
## 游标模型：整盘一个焦点，方向键移动选中格，Enter/Space 确认交换；鼠标拖动口径不变。
func _unhandled_input(event: InputEvent) -> void:
	if UIKit.esc_close(event, [records_drawer]):
		get_viewport().set_input_as_handled()
		return
	# 玩法教程浮层自处理输入；可见时不抢键
	if rules_overlay != null and is_instance_valid(rules_overlay) and rules_overlay.visible:
		return
	# 聊天输入框聚焦时不抢确认/槽位/方向键语义
	if chat_input != null and get_viewport().gui_get_focus_owner() == chat_input:
		return
	var phase := str(snap.get("phase", ""))
	var b: Match3Board = boards["you"]

	if event.is_action_pressed("ui_up") or event.is_action_pressed("ui_down") \
			or event.is_action_pressed("ui_left") or event.is_action_pressed("ui_right"):
		if phase == "player_turn" and not busy and not cascade_lock:
			var dr := 1 if event.is_action_pressed("ui_down") \
					else -1 if event.is_action_pressed("ui_up") else 0
			var dc := 1 if event.is_action_pressed("ui_right") \
					else -1 if event.is_action_pressed("ui_left") else 0
			b.grab_focus()
			b.move_cursor(dr, dc)
			_kb_sel = -1
			b.set_highlights(-1, -1)
			get_viewport().set_input_as_handled()
		return

	if event.is_action_pressed("ui_confirm_shell"):
		_kb_confirm(phase)
		return

	for n in 5:
		if event.is_action_pressed("slot_%d" % (n + 1)):
			_kb_slot(n + 1, phase)
			return


## 主行动确认：下注开局 / 结算再来一局 / 棋盘交换
func _kb_confirm(phase: String) -> void:
	if phase == "betting":
		if deal_btn.visible and not deal_btn.disabled:
			_on_deal()
	elif phase == "settled":
		if same_btn.visible and not same_btn.disabled:
			_on_same_bet()
	elif phase == "player_turn":
		_kb_swap()


## 键盘交换：首格确认 → 再按确认与游标所在格交换（鼠标两段式口径不变）
func _kb_swap() -> void:
	var b: Match3Board = boards["you"]
	if str(snap.get("phase", "")) != "player_turn" or busy or cascade_lock:
		return
	if _kb_sel < 0:
		_kb_sel = b.cursor_idx
		b.set_highlights(_kb_sel, -1)
		return
	var i1 := _kb_sel
	var i2 := b.cursor_idx
	_kb_sel = -1
	b.set_highlights(-1, -1)
	_try_swap(i1, i2)


## 槽位快捷键：1..4 下注筹码 / 换色石；5 兑现大招
func _kb_slot(n: int, phase: String) -> void:
	if phase == "betting":
		if n >= 1 and n <= chip_wrappers.size():
			var w: Dictionary = chip_wrappers[n - 1]
			_on_chip(int(w["value"]), w["chip"])
	elif phase == "player_turn":
		if recolor_row.visible:
			var targets := ["a", "h", "s", "e"]
			if n >= 1 and n <= targets.size():
				_send_ult({"target": targets[n - 1]})
		elif n == 5:
			_send_ult({})


# ============================================================
# 小工具
# ============================================================
## 快照字段安全取型（GDScript 的 `x or {}` 返回 bool，不能当 Python 用）
func _dict(v) -> Dictionary:
	return v if v is Dictionary else {}


func _arr(v) -> Array:
	return v if v is Array else []


func _fmt(v: int) -> String:
	var neg := v < 0
	var s := str(absi(v))
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return ("-" if neg else "") + s + out


## 剥掉后端文案里的 emoji（Noto Sans CJK 无彩色 emoji 字形，直接显示会出豆腐块）
func _strip(t: String) -> String:
	var out := ""
	for ch in t:
		var c := ch.unicode_at(0)
		if c == 0xFE0F or (c >= 0x2190 and c <= 0x2BFF) or c >= 0x1F000 \
				or (c >= 0x2300 and c <= 0x23FF) or (c >= 0x1F1E6 and c <= 0x1F1FF):
			continue
		out += ch
	return out.strip_edges()


## HP 轨（视觉稿 .hptrack）：底槽 / 掉血残影 / 阵营渐变 / 盾叠加段 / 内嵌数值+盾徽标
class HpBar extends Control:
	var ratio := 1.0
	var ghost_ratio := 1.0   # 掉血残影：滞后收缩到新血量位置
	var shield_ratio := 0.0
	var fac := Color("e8708c")
	var her := true          # 阵营判定（填充色随主题 --accent/--info，不能比颜色字面值）
	var num_label: Label
	var shv: PanelContainer

	func _init(fac_: Color, is_her_ := true) -> void:
		fac = fac_
		her = is_her_
		custom_minimum_size = Vector2(0, 20)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _ready() -> void:
		num_label = UIKit.label("", 12, UIKit.COL_TEXT, true)
		num_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(num_label)
		shv = UIKit.pill("", 11, UIKit.COL_ME, UIKit.COL_INFO_SOFT,
				UIKit.COL_ME, Vector2(6, 0))[0]
		shv.visible = false
		add_child(shv)

	## 子节点最小尺寸（含样式边距/字体度量），不用未布局的 size 字段
	func _min_w(c: Control) -> float:
		return c.get_combined_minimum_size().x

	func _min_h(c: Control) -> float:
		return c.get_combined_minimum_size().y

	func set_vals(hp: float, hp_max: float, shield: float) -> void:
		var nr := clampf(hp / hp_max, 0.0, 1.0)
		var ns := clampf(shield / hp_max, 0.0, 1.0 - nr)
		num_label.text = "%d / %d" % [int(hp), int(hp_max)]
		shv.visible = shield >= 1.0
		(shv.get_child(0) as Label).text = "盾 +%d" % int(shield)
		var tw := create_tween().set_parallel(true)
		tw.tween_property(self, "ratio", nr, 0.3) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
		# 残影延迟收缩（视觉稿 .ghost 掉血轨迹）
		tw.tween_property(self, "ghost_ratio", nr, 0.5) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT).set_delay(0.3)
		tw.tween_property(self, "shield_ratio", ns, 0.3) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)

	func _process(_d: float) -> void:
		if num_label == null:
			return
		var nw := _min_w(num_label)
		var nh := _min_h(num_label)
		num_label.position = Vector2(size.x - nw - 8.0, (size.y - nh) * 0.5)
		num_label.size = Vector2(nw, nh)
		if shv.visible:
			var sw := _min_w(shv)
			var sh := _min_h(shv)
			shv.position = Vector2(size.x - nw - 16.0 - sw, (size.y - sh) * 0.5)
			shv.size = Vector2(sw, sh)

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		# 分段格（批二v2步3a-3，稿 .hpseg：10 段；空段=--seg-empty 内凹）
		var n := 10
		var gap := 2.0
		var seg_w := (size.x - gap * float(n - 1)) / float(n)
		for i in n:
			var rc := Rect2(Vector2(float(i) * (seg_w + gap), 0), Vector2(seg_w, size.y))
			draw_style_box(UIKit.flat(UIKit.COL_SEG_EMPTY, Color.TRANSPARENT, 3), rc)
		var fill_w := size.x * ratio
		var ghost_w := size.x * maxf(ghost_ratio, ratio)
		if ghost_w > fill_w + 0.5:
			# 掉血残影（视觉稿 .ghost：滞后收缩的暗区）
			draw_style_box(UIKit.flat(Color(0, 0, 0, 0.12), Color.TRANSPARENT, 3),
					Rect2(r.position + Vector2(fill_w, 0), Vector2(ghost_w - fill_w, r.size.y)))
		if ratio > 0.003:
			# 阵营色分段填充（含尾段部分填充）
			var light := fac.lightened(0.25)
			var deep := fac.darkened(0.18)
			var segs := ratio * float(n)
			var full := int(segs)
			for i in full:
				UIKit.draw_gradient_v(self, Rect2(
						Vector2(float(i) * (seg_w + gap), 0), Vector2(seg_w, size.y)),
						[[0.0, light], [1.0, deep]], 3)
			var frac := segs - float(full)
			if full < n and frac > 0.02:
				UIKit.draw_gradient_v(self, Rect2(
						Vector2(float(full) * (seg_w + gap), 0),
						Vector2(seg_w * frac, size.y)), [[0.0, light], [1.0, deep]], 3)
		if shield_ratio > 0.003:
			# 盾值段（视觉稿 .hshield 钢蓝近似）叠在血量之后 + 左缘亮线
		# HIG 改版：待收编（下一轮）——盾段钢蓝色，本轮不改值
			draw_style_box(UIKit.flat(Color(0.663, 0.749, 0.875, 0.85),
					Color(0.902, 0.933, 0.976, 0.9), 3, 1),
					Rect2(r.position + Vector2(fill_w, 0),
					Vector2(size.x * shield_ratio, r.size.y)).grow(-1.0))


## 能量格（批二v2步3a-3，稿 §5h .pips/.pip：11px 圆角方 r3；
## 亮=--gold + 内亮面 + 微光，空=--seg-empty 内凹）
class EnergyPip extends Control:
	var lit := false

	func _init() -> void:
		custom_minimum_size = Vector2(11, 13)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func set_lit(v: bool) -> void:
		if lit == v:
			return
		lit = v
		queue_redraw()

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		if lit:
			draw_style_box(UIKit.flat(Color(UIKit.COL_PRIZE, 0.35), Color.TRANSPARENT, 5),
					r.grow(2.0))
			draw_style_box(UIKit.flat(UIKit.COL_PRIZE, Color.TRANSPARENT, 3), r)
			Match3Board.draw_inner_highlight(self, r, UIKit.COL_PRIZE)
		else:
			draw_style_box(UIKit.flat(UIKit.COL_SEG_EMPTY, Color.TRANSPARENT, 3), r)


## 交换次数格（稿无对应件；形态随能量格统一方形，阵营色=--info）
class Spip extends Control:
	var lit := false

	func _init() -> void:
		custom_minimum_size = Vector2(11, 13)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func set_lit(v: bool) -> void:
		if lit == v:
			return
		lit = v
		queue_redraw()

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		if lit:
			draw_style_box(UIKit.flat(UIKit.COL_ME, Color.TRANSPARENT, 3), r)
			Match3Board.draw_inner_highlight(self, r, UIKit.COL_ME)
		else:
			draw_style_box(UIKit.flat(UIKit.COL_SEG_EMPTY, Color.TRANSPARENT, 3), r)
