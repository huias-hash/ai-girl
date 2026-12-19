extends Control
## 钓鱼对决（G6）—— Godot 表现层。逻辑权威在后端 games/fishing.py（payload 契约
## G6 详设 §6.4：phase=内部机值 betting/rod/performing/reeling/settled/abandoned，
## bite_schedule 假咬+真咬混合、真咬带 real 标记；剧本奖励信息（鱼种/重量/揭晓前
## 体型档）与 seed 不出快照）。引擎零计时器：等待/咬口/遛鱼全部本端 60fps 演出，
## 动作 cast/strike/reel 走 game_action（详设 §7/§8.1 客户端责任清单）。
## 湖面自绘（WaterView：湖面/浮漂/鱼影/涟漪/炸花，程序化基线详设 §9）+ HUD 复用
## 共享件；视觉稿 fishing_mockup_port.html（720×1280 竖屏 1:1）→ FishingLayout.RECTS
## 零魔数。输入三原语 press/hold/release（详设 §8.2）：鼠标与触摸走同一 _to_primitive
## 归一层（任意键、无光标位移/hover 判定）；10-16 起湖面=直操作面（rod 点水域选区抛竿 /
## performing 点画面提竿 / reeling 按住画面收线）；同日追改：底部提竿钮去除，咬口提醒改为
## 湖面弹字（WaterView._strike_pop，真咬转金字倒计时），收线垫/钓区卡保留为等价二路。
## 遛鱼本地张力小游戏（§3.4）：速率/阈值常量在 FEEL（镜像 config game.fishing.reel.*
## 出厂值——快照只带 struggle_table，改后端须同步改 FEEL）。
## 残局恢复口径：performing 重演整段咬口时间轴（动画钟自快照到达重起，t_ms 上报与
## 可见咬口同钟自洽）；reeling 重开本地小游戏（duration_ms 自恢复起算，短于档界下沿
## 会被服务端按 lost 记账——§13 v1 信任边界的可接受代价）。

# 动画节奏常量（详设 §10 FEEL 全表；提竿窗=真咬后 3s 充足反应（10-16 定案「不考反应力」），
# 前摇~200+触屏触达~200+人类反应~250=650ms 远小于窗宽——窗宽改动不得低于 600ms 硬底线）。
# 末段=reel 小游戏常量，逐位镜像 backend/config.py game.fishing.reel.*（详设 §2.3）。
const FEEL := {
	"float_idle_bob_ms": 1600, "float_idle_amp_px": 3,
	"fake_bob_amp_px": 5, "fake_bob_period_ms": 420,
	"real_lead_in_ms": 200, "real_bob_amp_px": 16, "real_bob_period_ms": 200,
	"bite_big_text_ms": 900, "shake_amp_px": 10, "shake_ms": 400,
	"ripple_ms": 600,
	"reel_warn_flash_ms": 250, "card_hold_ms": 2200, "empty_rod_ms": 1200,
	"her_cast_anim_ms": 1800, "round_board_ms": 1600,
	"tension_rise_per_s": 0.55, "tension_fall_per_s": 0.85,
	"snap_hold_s": 1.30, "slack_hold_s": 1.60,
	"progress_zone_lo": 0.35, "progress_zone_hi": 0.85,
	# 逐档收线速率（镜像 config game.fishing.reel.progress_per_s；≈20/30/45/90s 拉扯，10-16 定案）
	"progress_per_s": {"S": 0.050, "M": 0.033, "L": 0.022, "XL": 0.011},
	"partial_factor": 0.4,
	"tension_top": 0.98, "tension_bottom": 0.02,
	"pull_jitter": 0.20,
}

const ZONE_KEYS := ["shallow", "reed", "deep"]   # 与 layout zone_a/b/c 顺序一致
const ZONES := {
	"shallow": {"name": "静水湾", "tag": "咬快 · 鱼小 · 稳", "mono": "等 2~5s · 期望 80.6"},
	"reed": {"name": "芦苇荡", "tag": "中庸 · 偶见大物", "mono": "等 4~8s · 期望 98.9"},
	"deep": {"name": "深水潭", "tag": "咬慢 · 大物稀有 · 挣扎猛", "mono": "等 7~12s · 期望 127.4"},
}
const RARITY_ZH := {"common": "普通", "uncommon": "优良", "rare": "稀有",
		"epic": "史诗", "legendary": "传说"}
# 稀有度色（详设 §4.2：common 白/uncommon 绿/rare 蓝/epic 紫/legendary 金）
# 2026-12-05 改版补全：原表只列了 common/epic 两档，其余三档取不到色会落到默认。
const RARITY_COL_HEX := {"common": "f2f0ec", "uncommon": "34c759", "rare": "007aff",
		"epic": "af52de", "legendary": "f5c64f"}

const OUTCOME_TXT := {"win": "你赢了！", "lose": "你输了…", "draw": "平局 · 押注退还"}

var snap: Dictionary = {}
var busy := false
var _entered := false
var _auto_start_pending := true
var pending_bet := 0
var _bet_min := 10
var _bet_cap := 1000

# performing 时钟（客户端动画钟：t_ms 自收到 performing 快照起算，详设 §2.2）
var _cast_t0 := 0
var _schedule: Array = []        # [{t_ms, real}]
var _real_t := 0                 # 真咬时刻 T（本地钟 ms）
var _win_ms := 3000
var _tol_ms := 200
var _fired := {}                 # 已演咬口下标
var _struck := false
var _auto_missed := false
# 遛鱼本地小游戏（§3.4 逐拍=公开挣扎档+本地 RNG）
var _reel_t0 := 0
var _reel_tier := ""
var _tension := 0.45
var _progress := 0.0
var _holding := false
var _pulling := false
var _pull_left := 0.0
var _pull_in := 0.6
var _snap_acc := 0.0
var _slack_acc := 0.0
var _reel_done := false
var _reel_end_kind := ""         # snap/escape（本地记，空竿文案分音效用）
var _pull_rng := RandomNumberGenerator.new()
# 回合闭合/终局演出守卫
var _shown_round_no := 0
var _final_shown := false
var _her_cast_t0 := -100000
var bgm: AudioStreamPlayer       # 桌曲（批6 产出 bgm/fishing_bgm.ogg；缺文件静默 no-op）
var reel_audio: AudioStreamPlayer   # fs-reel_loop 循环底噪（音高随张力）
var rules_overlay: Control = null
var records_drawer: RecordsDrawer   # 2026-12-05 改版新增：钓鱼原本无记录入口
var _shake_tw: Tween
var _card_tw: Tween

# 节点
var balance_label: Label
var water: WaterView
var bigtext: BigTextView
var her_card: IdCard
var her_badge = null
var her_total_pill: Label
var her_zone_pill: Label
var my_card: IdCard
var my_cnt: Label
var my_bet_pill: Label
var chat_stack: ChatStack
var phase_pill_lbl: Label
var wish_name_lbl: Label
var track: ScoreTrack
var me_big: Label
var her_big: Label
var shake_root: Control
var fx_layer: Control
var hint_label: Label
var fishcard: FishCard
var settled_group: PanelContainer
var settled_fin: Label
var settled_amt: Label
var same_btn: LuxButton
var change_btn: LuxButton
var stay_btn: LuxButton
var zone_cards: Array = []       # [ZoneCard×3]
var zones_lab: Label
var tension_bar: TensionBar
var hold_pad: HoldPad
var controls: Control
var btn_reel_in: LuxButton
var btn_reel_out: LuxButton
var bet_row: HBoxContainer
var bet_cap_label: Label
var chip_wrappers: Array = []
var confirm_btn: LuxButton
var chat_input: LineEdit
var chat_send: LuxButton
var _chat_waiting := false
var abandon_btn: LuxButton
var abandon_armed := false
# 深毡湖面恒亮字基色（稿 .hint2 落在浅毡操作台上，随主题 text-3；hint 用 text-2）
const HINT_COL := Color(1, 1, 1, 0.72)


func _ready() -> void:
	add_child(NightSky.new())
	# 毡面垫底必须先于 shake_root（pachinko bug②：后加者在上，震屏只动 shake_root）
	var felt := FeltTable.new("")
	UIKit.place(felt, FishingLayout.RECTS, "table")
	add_child(felt)

	shake_root = Control.new()
	shake_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	shake_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(shake_root)

	water = WaterView.new()
	UIKit.place(water, FishingLayout.RECTS, "water")
	shake_root.add_child(water)
	water.host = self
	water.zone_labels = []
	for zk in ZONE_KEYS:
		water.zone_labels.append([ZONES[zk]["name"], ZONES[zk]["tag"]])
	bigtext = BigTextView.new()
	UIKit.place(bigtext, FishingLayout.RECTS, "bigtext")
	bigtext.visible = false
	bigtext.mouse_filter = Control.MOUSE_FILTER_IGNORE   # 大字期点击仍直达湖面直操作
	shake_root.add_child(bigtext)

	_build_her_hud()
	_build_my_hud()
	_build_scorebars()
	_build_wish_slot()
	_build_phase_pill()
	fishcard = FishCard.new()
	UIKit.place(fishcard, FishingLayout.RECTS, "fishcard")
	fishcard.visible = false
	fishcard.mouse_filter = Control.MOUSE_FILTER_IGNORE   # 鱼卡悬停期不挡湖面直操作
	shake_root.add_child(fishcard)
	_build_settled_overlay()
	_build_controls()
	_build_topbar()
	_build_chat_bar()
	_build_records_drawer()

	fx_layer = Control.new()
	fx_layer.set_anchors_preset(Control.PRESET_FULL_RECT)
	fx_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(fx_layer)

	_build_bgm()
	_build_reel_audio()


## 桌曲（pachinko 同款惯例：on_enter 播 / on_leave 停，恒定 -12dB）。
## 批6 素材 bgm/fishing_bgm.ogg；ResourceLoader.exists 先探——旧导出缺文件时静默。
func _build_bgm() -> void:
	bgm = AudioStreamPlayer.new()
	var path := "res://bgm/fishing_bgm.ogg"
	if ResourceLoader.exists(path):
		var stream: AudioStream = load(path)
		if stream != null and (stream is AudioStreamMP3 or stream is AudioStreamOggVorbis):
			stream.loop = true
		bgm.stream = stream
	bgm.volume_db = -12.0
	add_child(bgm)


## 遛鱼循环音（sfx.gd 播放器是一次性的，循环底噪需要独立 stop/音高控制；
## fs-reel_loop.ogg.import 已按 loop=true 导入（批6），VOLUMES 基准 -10dB）
func _build_reel_audio() -> void:
	reel_audio = AudioStreamPlayer.new()
	var path := "res://sfx/fs-reel_loop.ogg"
	if ResourceLoader.exists(path):
		reel_audio.stream = load(path)
	reel_audio.volume_db = -10.0
	add_child(reel_audio)


func _build_topbar() -> void:
	var tb := UIKit.topbar("钓鱼对决 · 与她对局", GameIcon.new("fish", 12, UIKit.COL_HER))
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	add_child(top)
	UIKit.place(top, FishingLayout.RECTS, "topbar")
	var coin := UIKit.coin_pill()
	balance_label = coin[1]
	row.add_child(coin[0])
	row.add_child(UIKit.volume_control())
	var rules_btn := LuxButton.new("ghost_dark", "玩法", "", "book", Vector2(0, 28), 13)
	rules_btn.icon_px = 16
	rules_btn.pressed.connect(_toggle_rules)
	row.add_child(rules_btn)
	# 2026-12-05 改版补齐：钓鱼原本没有「记录」入口（其余四桌都有），现接共享 RecordsDrawer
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
	# 顶栏小铭牌（稿 .topbar .hallmark，木底金字；pachinko 同款）
	var plaque := plaque_new()
	row.add_child(plaque)


func plaque_new() -> Control:
	# 稿 .topbar .hallmark：木底金字 14px 拉字距 + gold 55% 边（pachinko WoodPlaque 同稿）
	var c := Control.new()
	c.custom_minimum_size = Vector2(96, 26)
	c.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	c.mouse_filter = Control.MOUSE_FILTER_IGNORE
	c.draw.connect(func() -> void:
		var r := Rect2(Vector2.ZERO, c.size)
		UIKit.draw_gradient_v(c, r,
				[[0.0, UIKit.COL_WOOD_MID], [1.0, UIKit.COL_WOOD_LO]], 8.0)
		c.draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(UIKit.COL_PRIZE, 0.55), 8, 1), r)
		c.draw_string(UIKit.font_bold(), Vector2(0, c.size.y * 0.5 + 5.0),
				Hallmark.spaced("湖畔钓场"), HORIZONTAL_ALIGNMENT_CENTER, c.size.x, 14,
				UIKit.COL_PRIZE))
	return c


func _build_her_hud() -> void:
	her_card = IdCard.new("her")
	UIKit.place(her_card, FishingLayout.RECTS, "idcard_her")
	shake_root.add_child(her_card)
	her_card.name_label.text = AvatarView.display_name()
	her_card.state_label.text = "盯漂中"
	var row1 := her_card.add_row("总分")
	var tp := IdCard.count_pill("◆ --")
	her_total_pill = tp[1]
	row1.add_child(tp[0])
	var row2 := her_card.add_row("钓区")
	var zp := IdCard.count_pill("--")
	her_zone_pill = zp[1]
	row2.add_child(zp[0])
	her_badge = her_card.make_badge()
	her_badge.set_state("待机", "IDLE")


func _build_my_hud() -> void:
	my_card = IdCard.new("me")
	UIKit.place(my_card, FishingLayout.RECTS, "idcard_me")
	shake_root.add_child(my_card)
	my_card.state_label.text = "余额"
	var c1 := IdCard.count_pill("--")
	my_cnt = c1[1]
	my_card.add_row().add_child(c1[0])
	var c2 := IdCard.count_pill("押注 --")
	my_bet_pill = c2[1]
	my_card.add_row().add_child(c2[0])


## 五回合计分板（稿 .fs-score：双端大数字 + 五竿赛道；轨体 ScoreTrack 内件自绘）
func _build_scorebars() -> void:
	var panel := PanelContainer.new()
	var sb := UIKit.flat(Color(0, 0, 0, 0.30), UIKit.COL_STITCH, 12, 1)
	sb.content_margin_left = 14
	sb.content_margin_right = 14
	sb.content_margin_top = 3
	sb.content_margin_bottom = 3
	panel.add_theme_stylebox_override("panel", sb)
	UIKit.place(panel, FishingLayout.RECTS, "scorebars")
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	shake_root.add_child(panel)
	var h := HBoxContainer.new()
	h.add_theme_constant_override("separation", 10)
	panel.add_child(h)
	h.add_child(_score_side("你", true))
	track = ScoreTrack.new()
	track.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	track.size_flags_vertical = Control.SIZE_EXPAND_FILL
	h.add_child(track)
	h.add_child(_score_side("她", false))


## 稿 .fs-score .side：小签 8px + 大数字 16px mono 800（你=info 混白 / 她=gold）
func _score_side(cap: String, me: bool) -> VBoxContainer:
	var v := VBoxContainer.new()
	v.alignment = BoxContainer.ALIGNMENT_CENTER
	v.add_theme_constant_override("separation", 0)
	var small := UIKit.label(cap, 8, Color(1, 1, 1, 0.55))
	small.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	v.add_child(small)
	var big := UIKit.label("0", 16,
			UIKit.COL_ME.lerp(Color.WHITE, 0.45) if me else UIKit.COL_PRIZE, true)
	big.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	if me:
		me_big = big
	else:
		her_big = big
	v.add_child(big)
	return v


## 心愿鱼位（稿 .fs-wish：金框金光；开局她点名，双方钓中该尾分数 ×2）
func _build_wish_slot() -> void:
	var p := PanelContainer.new()
	var sb := UIKit.flat(Color(0, 0, 0, 0.30), UIKit.COL_PRIZE, 12, 2)
	sb.content_margin_left = 11
	sb.content_margin_right = 11
	sb.content_margin_top = 6
	sb.content_margin_bottom = 6
	p.add_theme_stylebox_override("panel", sb)
	UIKit.place(p, FishingLayout.RECTS, "wish_slot")
	p.mouse_filter = Control.MOUSE_FILTER_IGNORE
	shake_root.add_child(p)
	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 1)
	p.add_child(v)
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 6)
	v.add_child(row)
	row.add_child(GameIcon.new("fish", 18, UIKit.COL_PRIZE))
	row.add_child(UIKit.label("心愿鱼", 8, UIKit.COL_PRIZE.lerp(Color.WHITE, 0.3), true))
	wish_name_lbl = UIKit.label("--", 13, Color.WHITE, true)
	row.add_child(wish_name_lbl)
	row.add_child(UIKit.label("×2", 13, UIKit.COL_PRIZE, true))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(sp)
	var small := UIKit.label("她开局点名 · 双方钓中该尾分数 ×2", 8, Color(1, 1, 1, 0.62))
	v.add_child(small)


func _build_phase_pill() -> void:
	var pill: PanelContainer = UIKit.pill("等待下注", 11, Color.WHITE,
			Color.TRANSPARENT, Color(1, 1, 1, 0.30), Vector2(14, 5))[0]
	# HIG 改版 C：阶段字走 scrim 深色衬底，白字不依赖压暗背景
	pill.add_theme_stylebox_override("panel", UIKit.scrim_sb(999, 1))
	UIKit.place(pill, FishingLayout.RECTS, "phasepill")
	shake_root.add_child(pill)
	phase_pill_lbl = pill.get_child(0)


## 入护全屏鱼卡（稿 .fs-card：金框 + 稀有度缎带 + 心愿旗 + 中二文案；居中浮起演出）
func _build_settled_overlay() -> void:
	# 终局条（稿 .fs-settled：终局 +N 横幅 + 三紧凑钮；弃局复用同锚点换文案）
	settled_group = PanelContainer.new()
	var sb := UIKit.flat(Color(UIKit.COL_PANEL, 0.94), UIKit.COL_BORDER_STRONG, 11, 1.5)
	sb.content_margin_left = 12
	sb.content_margin_right = 12
	sb.content_margin_top = 4
	sb.content_margin_bottom = 4
	sb.shadow_color = Color(0, 0, 0, 0.40)
	sb.shadow_size = 10
	sb.shadow_offset = Vector2(0, 4)
	settled_group.add_theme_stylebox_override("panel", sb)
	UIKit.place(settled_group, FishingLayout.RECTS, "settled_overlay")
	settled_group.visible = false
	settled_group.mouse_filter = Control.MOUSE_FILTER_IGNORE
	shake_root.add_child(settled_group)
	var h := HBoxContainer.new()
	h.alignment = BoxContainer.ALIGNMENT_CENTER
	h.add_theme_constant_override("separation", 7)
	settled_group.add_child(h)
	settled_fin = UIKit.label("终局", 9, UIKit.COL_TEXT_2, true)
	h.add_child(settled_fin)
	settled_amt = UIKit.label("+0", 16, UIKit.COL_GOLD_DEEP, true)
	h.add_child(settled_amt)
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	h.add_child(sp)
	# 结算行小钮全部走核心 LuxButton（2026-12-05 串行收口：消灭桌内第二套 MiniBtn
	# 体系）。尺寸沿用稿上冻结值 24 高、r6（圆角档）、11px 字，`freeze_width()` 让
	# 内部留白不再把窄钮顶大；金面用 gold_solid（去掉了旧 2px 厚度底的拟物件）。
	same_btn = _mini_btn("gold_solid", "再来一局", Vector2(72, 24))
	same_btn.pressed.connect(_on_same_bet)
	h.add_child(same_btn)
	change_btn = _mini_btn("on_felt", "换注", Vector2(46, 24))
	change_btn.pressed.connect(func() -> void:
		busy = true
		Net.send("game_start", {"game_type": "fishing"}))
	h.add_child(change_btn)
	stay_btn = _mini_btn("gold_solid", "留下", Vector2(42, 24))
	stay_btn.pressed.connect(func() -> void: settled_group.visible = false)
	h.add_child(stay_btn)
	var lobby_btn := _mini_btn("on_felt", "回大厅", Vector2(56, 24))
	lobby_btn.pressed.connect(_go_lobby)
	h.add_child(lobby_btn)


## 稿 .btn.mini 的 LuxButton 封装（24 高 / 圆角 6 档 / 11px / 冻结宽）。
## 2026-12-05 串行收口：取代桌内私有 MiniBtn（第二套按钮体系已删）。
func _mini_btn(accent: String, txt: String, min_size: Vector2) -> LuxButton:
	var b := LuxButton.new(accent, txt, "", "", min_size, 11)
	b.radius = 6
	b.freeze_width()
	return b


## controls 块内本地矩形 → 画板绝对矩形（操作区子件挂 shake_root 时用）。
## JSON 里 zones/zone_*/tension_bar/hold_pad/btn_reel_*/bet_row 存的是 controls 内本地坐标。
func _ctl_abs(key: String) -> Rect2:
	var ctl := UIKit.rect(FishingLayout.RECTS, "controls")
	var r := UIKit.rect(FishingLayout.RECTS, key)
	return Rect2(ctl.position + r.position, r.size)


func _build_controls() -> void:
	# 操作区（稿 .controls）：三组相位元件——选区卡 / 遛鱼组 / 下注行。
	# 子件直接挂 shake_root、按画板绝对坐标摆放（与卡战/弹珠同范式，不依赖中间容器嵌套）。
	controls = Control.new()
	UIKit.place(controls, FishingLayout.RECTS, "controls")
	add_child(controls)

	zones_lab = UIKit.label("① 选 区 · 抛 竿", 11, UIKit.COL_TEXT_2, true)
	shake_root.add_child(zones_lab)
	var zones_r := _ctl_abs("zones")
	zones_lab.position = Vector2(zones_r.position.x,
			zones_r.position.y - zones_lab.get_minimum_size().y - 2.0)
	for i in 3:
		var zc := ZoneCard.new(ZONE_KEYS[i], ZONES[ZONE_KEYS[i]]["name"],
				ZONES[ZONE_KEYS[i]]["tag"], ZONES[ZONE_KEYS[i]]["mono"], self)
		var zcr := _ctl_abs("zone_" + ["a", "b", "c"][i])
		zc.position = zcr.position
		zc.size = zcr.size
		zc.picked.connect(_on_zone_pressed)
		shake_root.add_child(zc)
		zone_cards.append(zc)

	# HIG 改版 A1：编号补跳号 ③→②（与 ① 成 ①/②）；1/1.5 补偿取档 8px（显示 11~12px），升 COL_TEXT_2
	var reel_lab := UIKit.label("② 遛 鱼 · 收 线", 8, UIKit.COL_TEXT_2, true)
	shake_root.add_child(reel_lab)
	var tb_r := _ctl_abs("tension_bar")
	reel_lab.position = Vector2(tb_r.position.x, controls.position.y + 96.0)
	tension_bar = TensionBar.new()
	tension_bar.position = tb_r.position
	tension_bar.size = tb_r.size
	shake_root.add_child(tension_bar)
	hold_pad = HoldPad.new(self)
	var hp_r := _ctl_abs("hold_pad")
	hold_pad.position = hp_r.position
	hold_pad.size = hp_r.size
	shake_root.add_child(hold_pad)
	# 点按等效二路：收线/松线各一颗大钮（点按切换 holding 态，与按住垫等价；竖屏单手可达）
	var ri_r := _ctl_abs("btn_reel_in")
	btn_reel_in = LuxButton.new("gold", "收 线", "", "", ri_r.size, 13)
	btn_reel_in.radius = 12
	btn_reel_in.pressed.connect(func() -> void: _set_holding(true))
	btn_reel_in.position = ri_r.position
	shake_root.add_child(btn_reel_in)
	var ro_r := _ctl_abs("btn_reel_out")
	btn_reel_out = LuxButton.new("on_felt", "松 线", "", "", ro_r.size, 13)
	btn_reel_out.radius = 12
	btn_reel_out.pressed.connect(func() -> void: _set_holding(false))
	btn_reel_out.position = ro_r.position
	shake_root.add_child(btn_reel_out)

	# 操作提示槽（系统消息/错误/残局 Gate 借此展示，居中于操作区）
	hint_label = UIKit.label("", 12, UIKit.COL_TEXT_2)
	hint_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hint_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	hint_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hint_label.position = controls.position
	hint_label.size = controls.size
	hint_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	shake_root.add_child(hint_label)

	# 下注行（G0 壳面板语义：筹码 + 清零 + 确认开局；锚 controls 内 bet_row 块）
	bet_row = HBoxContainer.new()
	bet_row.alignment = BoxContainer.ALIGNMENT_CENTER
	bet_row.add_theme_constant_override("separation", 8)
	var br_r := _ctl_abs("bet_row")
	bet_row.position = br_r.position
	bet_row.size = br_r.size
	shake_root.add_child(bet_row)
	bet_row.add_child(UIKit.label("押注", 10, UIKit.COL_TEXT_2, true))
	bet_cap_label = UIKit.label("", 9, UIKit.COL_GOLD, true)
	bet_row.add_child(bet_cap_label)
	var clear := _mini_btn("on_felt", "清零", Vector2(38, 24))
	clear.pressed.connect(_on_clear_bet)
	bet_row.add_child(clear)
	for v: int in [10, 50, 100, 500]:
		var wrap := Control.new()
		wrap.custom_minimum_size = Vector2(26, 26)
		var chip := ChipView.new(v, true)
		chip.scale = Vector2(0.72, 0.72)
		chip.position = Vector2(-4, -4)
		chip.pressed.connect(_on_chip.bind(v, chip))
		wrap.add_child(chip)
		bet_row.add_child(wrap)
		chip_wrappers.append({"chip": chip, "value": v})
	# 主 CTA：≥48 高、拇指可达弧内（竖屏单手）。
	confirm_btn = LuxButton.new("gold", "确认开局", "", "fish", Vector2(150, 48), 13)
	confirm_btn.icon_px = 13
	confirm_btn.sub_size = 10
	confirm_btn.pressed.connect(_on_confirm_bet)
	bet_row.add_child(confirm_btn)

	for c: Control in [zones_lab, tension_bar, hold_pad, btn_reel_in, btn_reel_out, hint_label, bet_row]:
		c.visible = false
	for zc: ZoneCard in zone_cards:
		zc.visible = false


func _build_chat_bar() -> void:
	# 她头像角区对话气泡组（09-26 四桌惯例：台词+聊天统一堆叠；等待期闲聊在此展示）
	var br := UIKit.rect(FishingLayout.RECTS, "bubble_her")
	chat_stack = ChatStack.new()
	chat_stack.http_base = Net.http_base
	chat_stack.position = br.position
	chat_stack.custom_minimum_size.x = br.size.x
	chat_stack.z_index = 5
	shake_root.add_child(chat_stack)
	var bar := Panel.new()
	var cr := UIKit.rect(FishingLayout.RECTS, "chatline")
	add_child(bar)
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
	chat_input.placeholder_text = "随时和她说句话…（等鱼时她也会找你聊）"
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
	# HIG 改版 D：进桌后主控件抓焦点（下注 CTA；不可见时引擎忽略，快照到达后随相位渲染）
	if confirm_btn != null:
		confirm_btn.grab_focus()


func on_leave() -> void:
	_disarm_abandon()
	chat_stack.stop_typing()
	if bgm != null and bgm.stream != null:
		bgm.stop()
	_stop_reel_audio()


func _go_lobby() -> void:
	get_parent().call("show_lobby")


func _on_persona(_card: Dictionary) -> void:
	her_card.name_label.text = AvatarView.display_name()


# ============================================================
# 输入三原语（详设 §8.2）：press/hold/release，鼠标与触摸同层归一。
# 禁写死清单自查：①不判 button_index（任意键同层）②不读坐标/relative/hover
# ③鼠标键与 ScreenTouch 走同一函数路径。
# ============================================================
func _to_primitive(ev: InputEvent) -> String:
	if ev is InputEventMouseButton or ev is InputEventScreenTouch:
		return "press" if ev.pressed else "release"
	return ""


## 按住收线的全局保险：press 落在收线垫上后，任意位置的 release 原语都松线
## （触摸抬起/鼠标在垫外松开不丢 release；位置无关，不依赖 hover/位移）
func _input(ev: InputEvent) -> void:
	if _holding and _to_primitive(ev) == "release":
		_set_holding(false)


func _set_holding(on: bool) -> void:
	_holding = on
	hold_pad.set_pressed(on)


# ============================================================
# 湖面直操作（10-16 用户定案：点中间画面即可操作，不必须点按钮）
# rod=点水域选区抛竿 / performing=点画面提竿 / reeling=按住画面收线
# （松手=宿主 _input 全局兜底，位置无关）；底部提竿钮同日已去除（提醒=湖面弹字），
# 收线垫/钓区卡保留为等价二路。
# ============================================================
func _on_water_cast_band(band: int) -> void:
	_on_zone_pressed(ZONE_KEYS[clampi(band, 0, 2)])


func _on_water_press() -> void:
	var phase := str(snap.get("phase", ""))
	if phase == "performing":
		_on_strike()
	elif phase == "reeling" and not _reel_done and not busy:
		_set_holding(true)


# ============================================================
# 快照 → 界面
# ============================================================
func _on_state(s: Dictionary) -> void:
	if s.is_empty():
		return
	var gt := str(s.get("game_type", ""))
	if gt != "" and gt != "fishing":
		_show_stale_gate(s)
		return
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
			Net.send("game_start", {"game_type": "fishing"})
		_render_controls({})
		return
	_auto_start_pending = false

	var phase := str(s.get("phase", ""))
	if phase == "betting" or int(prev.get("session_id", -1)) != int(s.get("session_id", -1)):
		chat_stack.clear()      # 换局清空角区气泡（ChatStack 惯例）
		_shown_round_no = 0
		_final_shown = false
		_hide_fishcard()
		water.reset()
		_stop_reel_audio()

	_apply_hud(s)
	_sync_phase(s, prev)
	_render_controls(s)


## ID 卡徽章 / 阶段 pill / 双卡数据行 / 计分板 / 心愿鱼位
func _apply_hud(s: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	var round_no := int(s.get("round_no", 1))
	phase_pill_lbl.text = _phase_text(s)
	if her_badge != null:
		var bd: Array = _badge_text(s)
		her_badge.set_state(bd[0], bd[1])
	her_total_pill.text = "◆ %d" % int(s.get("her_total", 0))
	var hz := _jstr(s.get("her_zone"))
	her_zone_pill.text = ZONES[hz]["name"] if ZONES.has(hz) else "--"
	my_bet_pill.text = "押注 %s" % (str(int(s.get("bet", 0))) if int(s.get("bet", 0)) > 0 else "--")
	var hist: Array = s.get("history", []) if s.get("history", []) is Array else []
	var active := phase in ["rod", "performing", "reeling"]
	track.set_data(hist, round_no, int(Time.get_ticks_msec()), active)
	var my_sum := 0
	var her_sum := 0
	for h: Dictionary in hist:
		my_sum += int(h.get("my", 0))
		her_sum += int(h.get("her", 0))
	me_big.text = str(my_sum)
	her_big.text = str(her_sum)
	var wish: Dictionary = s.get("wish", {}) if s.get("wish", {}) is Dictionary else {}
	wish_name_lbl.text = str(wish.get("name", "--")) if not wish.is_empty() else "--"


func _phase_text(s: Dictionary) -> String:
	var phase := str(s.get("phase", ""))
	var no := int(s.get("round_no", 1))
	match phase:
		"betting":
			return "等待下注"
		"rod":
			return "第 %d 回合 · %s" % [no, "她在选钓区…" if _jstr(s.get("her_zone")) == ""
					else "选区抛竿"]
		"performing":
			return "第 %d 回合 · %s · 等待咬口" % [no, _zone_name(_jstr(s.get("zone")))]
		"reeling":
			return "第 %d 回合 · %s · 遛鱼中！" % [no, _zone_name(_jstr(s.get("zone")))]
		"settled":
			return "终局 %d : %d" % [int(s.get("my_total", 0)), int(s.get("her_total", 0))]
		"abandoned":
			return "已弃局"
	return phase


func _badge_text(s: Dictionary) -> Array:
	match str(s.get("phase", "")):
		"betting":
			return ["待机", "IDLE"]
		"rod":
			if _jstr(s.get("her_zone")) == "":
				return ["选区中", "PICKING"]
			return ["抛竿中", "CASTING"] if Time.get_ticks_msec() - _her_cast_t0 \
					< int(FEEL["her_cast_anim_ms"]) else ["盯漂中", "WATCHING"]
		"performing":
			return ["盯漂中", "WATCHING"]
		"reeling":
			return ["遛鱼中", "FIGHTING"]
		"settled":
			return ["结算", "SETTLED"]
		"abandoned":
			return ["已弃局", "FOLDED"]
	return ["待机", "IDLE"]


## 相位迁移侧效：performing 时钟与咬口演出 / 入遛鱼 / 回合闭合演出 / 终局
func _sync_phase(s: Dictionary, prev: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	var prev_phase := str(prev.get("phase", ""))
	match phase:
		"rod":
			if _jstr(s.get("her_zone")) == "":
				chat_stack.show_typing()   # 她在想可见（G9 P10：先让用户看见）
			else:
				chat_stack.stop_typing()
				if _jstr(prev.get("her_zone")) != _jstr(s.get("her_zone")):
					_her_cast_t0 = Time.get_ticks_msec()
					Sfx.play("fs_cast")   # 她抛竿（剪影演出，FEEL her_cast_anim_ms 内徽章 CASTING）
			water.set_cast(false)
			_stop_reel_audio()
			_play_round_result(s)   # 回合闭合（含第 5 回合后 settled 的 last_round）
		"betting":
			water.set_cast(false)
			_stop_reel_audio()
		"performing":
			chat_stack.stop_typing()
			water.set_cast(true)
			if prev_phase != "performing":
				_begin_performing(s)
			_perform_tick()
		"reeling":
			chat_stack.stop_typing()
			water.set_cast(true)
			if prev_phase != "reeling":
				_begin_reeling(s)
		"settled":
			water.set_cast(false)
			_stop_reel_audio()
			chat_stack.stop_typing()
			_play_round_result(s)
			if not _final_shown:
				_final_shown = true
				_show_final(s)
		"abandoned":
			water.set_cast(false)
			_stop_reel_audio()
			chat_stack.stop_typing()


# ============================================================
# 操作区（按 phase 切组）
# ============================================================
func _render_controls(s: Dictionary) -> void:
	for c: Control in [zones_lab, tension_bar, hold_pad, btn_reel_in, btn_reel_out, hint_label, bet_row]:
		c.visible = false
	for zc: ZoneCard in zone_cards:
		zc.visible = false
		settled_group.visible = false
	_disarm_abandon()
	if s.is_empty() or not s.has("phase"):
		abandon_btn.visible = false
		water.set_zone_hint(false, false)
		water.set_strike_hint("", false)
		return
	var phase := str(s.get("phase", ""))
	var active := bool(s.get("active", false))
	abandon_btn.visible = active and phase in ["betting", "rod", "performing", "reeling"]
	water.set_zone_hint(phase == "rod" and active, _jstr(s.get("her_zone")) != "")
	water.set_strike_hint("", false)   # 咬口弹字默认收字（performing 分支再放行）

	if phase == "betting" and active:
		bet_row.visible = true
		_bet_min = int(s.get("bet_min", 10))
		_bet_cap = mini(int(s.get("bet_max", 1000)), int(s.get("balance", 0)))
		pending_bet = clampi(pending_bet, 0, _bet_cap)
		for w: Dictionary in chip_wrappers:
			w["chip"].disabled = busy or int(w["value"]) > _bet_cap
		_refresh_bet_ui()
	elif phase == "rod" and active:
		for zc: ZoneCard in zone_cards:
			zc.visible = true
			zc.set_disabled(busy or _jstr(s.get("her_zone")) == "")
		zones_lab.visible = true
		zones_lab.text = "① 她在选钓区…" if _jstr(s.get("her_zone")) == "" \
				else "① 选 区 · 抛 竿"
	elif phase == "performing" and active:
		water.set_strike_hint(_strike_hint_text(), _strike_in_window())
		_apply_hud(s)   # 徽章 CASTING→WATCHING 随动画钟刷新
	elif phase == "reeling" and active:
		tension_bar.visible = true
		hold_pad.visible = true
		hold_pad.set_disabled(_reel_done)
		btn_reel_in.visible = true
		btn_reel_out.visible = true
		btn_reel_in.disabled = _reel_done
		btn_reel_out.disabled = _reel_done
	elif phase == "settled":
		settled_group.visible = true
		settled_fin.text = "终局"
		settled_amt.visible = true
		same_btn.visible = true
		change_btn.visible = true
		stay_btn.visible = false
		var bet := int(s.get("bet", 0))
		same_btn.disabled = busy or bet <= 0 or bet > int(s.get("balance", 0))
		change_btn.disabled = busy
	elif phase == "abandoned":
		settled_group.visible = true
		settled_fin.text = "已弃局 · 押注已退还"
		settled_amt.visible = false
		same_btn.visible = false
		change_btn.visible = false
		stay_btn.visible = true


func _refresh_bet_ui() -> void:
	confirm_btn.disabled = busy or pending_bet < _bet_min or pending_bet > _bet_cap
	bet_cap_label.text = "%d~%d" % [_bet_min, _bet_cap]


func _on_chip(v: int, chip: ChipView) -> void:
	if busy:
		return
	Sfx.play("chip")
	pending_bet = mini(pending_bet + v, _bet_cap)
	_refresh_bet_ui()
	for w: Dictionary in chip_wrappers:
		w["chip"].disabled = busy or int(w["value"]) > _bet_cap - pending_bet


func _on_clear_bet() -> void:
	if busy:
		return
	Sfx.play("chip")
	pending_bet = 0
	_refresh_bet_ui()
	for w: Dictionary in chip_wrappers:
		w["chip"].disabled = busy or int(w["value"]) > _bet_cap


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
	Net.send("game_start", {"game_type": "fishing"})


# ============================================================
# 动作：cast / strike / reel（全部走 game_action，零新 WS 消息类型）
# ============================================================
func _on_zone_pressed(zone: String) -> void:
	if busy or str(snap.get("phase", "")) != "rod":
		return
	if _jstr(snap.get("her_zone")) == "":
		_flash_hint("她还在选钓区，稍等一下…")
		return
	Sfx.play("fs_cast")
	busy = true
	Net.send("game_action", {"action": "cast", "params": {"zone": zone}})


func _on_strike() -> void:
	if busy or _struck or str(snap.get("phase", "")) != "performing":
		return
	_struck = true
	busy = true
	var t_ms := int(Time.get_ticks_msec() - _cast_t0)
	Net.send("game_action", {"action": "strike", "params": {"t_ms": t_ms}})


func _finish_reel(result: String) -> void:
	if _reel_done:
		return
	_reel_done = true
	_reel_end_kind = result
	_stop_reel_audio()
	water.set_reel("")
	hold_pad.set_disabled(true)
	busy = true
	var dur := int(Time.get_ticks_msec() - _reel_t0)
	Net.send("game_action", {"action": "reel",
			"params": {"result": result, "duration_ms": dur}})


func _stop_reel_audio() -> void:
	if reel_audio != null and reel_audio.playing:
		reel_audio.stop()


# ============================================================
# performing：剧本公开段时间轴驱动（真咬窗关闭自动补发 miss，详设 §8.1-③）
# ============================================================
func _begin_performing(s: Dictionary) -> void:
	_cast_t0 = Time.get_ticks_msec()
	var sched: Array = s.get("bite_schedule", []) \
			if s.get("bite_schedule", []) is Array else []
	_schedule = []
	for b: Dictionary in sched:
		_schedule.append({"t_ms": int(b.get("t_ms", 0)), "real": bool(b.get("real", false))})
	_schedule.sort_custom(func(a, b): return int(a["t_ms"]) < int(b["t_ms"]))
	_fired = {}
	_struck = false
	_auto_missed = false
	_win_ms = int(s.get("strike_window_ms", 3000))
	_tol_ms = int(s.get("strike_tolerance_ms", 200))
	_real_t = 0
	for b: Dictionary in _schedule:
		if bool(b["real"]):
			_real_t = int(b["t_ms"])
	Sfx.play("fs_splash")   # 浮漂落水（fs_cast 在选区按下时已发）
	water.ripple(false)


func _perform_tick() -> void:
	if _schedule.is_empty():
		return
	var el := int(Time.get_ticks_msec() - _cast_t0)
	for i in _schedule.size():
		if _fired.has(i):
			continue
		var b: Dictionary = _schedule[i]
		if int(b["t_ms"]) > el:
			break
		_fired[i] = true
		if bool(b["real"]):
			_fire_real_bite()
		else:
			Sfx.play("fs_bob_fake")
			water.fake_bite()
	if not _struck and not _auto_missed and _real_t > 0 \
			and el > _real_t + _win_ms + _tol_ms + 1:
		# 真咬窗关闭未提竿：自动补发 strike{t_ms=T+W+tol+1}（引擎零计时器的收尾责任）
		_auto_missed = true
		busy = true
		Net.send("game_action", {"action": "strike",
				"params": {"t_ms": _real_t + _win_ms + _tol_ms + 1}})
	water.set_strike_hint(_strike_hint_text(), _strike_in_window())   # 湖面弹字实时倒计时（充足反应可见化）


## 咬口弹字文案（10-16 追改：底部提竿钮去除，提醒改湖面弹字——湖面=唯一一级操作面）：
## 咬口期=窗宽口径 / 真咬窗内=剩余秒数倒计时 / 已提竿或空竿=收字
func _strike_hint_text() -> String:
	if _struck or _auto_missed:
		return ""
	var el := int(Time.get_ticks_msec() - _cast_t0)
	if _real_t <= 0 or el < _real_t - _tol_ms:
		return "忍过假咬 · 真咬后 %.0f 秒内点画面提竿都算中" % (float(_win_ms) / 1000.0)
	var left := maxf(0.0, float(_real_t + _win_ms + _tol_ms - el) / 1000.0)
	return "就是现在！点画面提竿 · 剩余 %.1f 秒" % left


## 真咬窗是否已开（弹字转「就是现在」态；与 _strike_hint_text 同钟）
func _strike_in_window() -> bool:
	if _real_t <= 0 or _struck or _auto_missed:
		return false
	return int(Time.get_ticks_msec() - _cast_t0) >= _real_t - _tol_ms


## 真咬：全屏波纹+大字+震屏（就地演，不等服务端，详设 §8.1-②）；
## 浮漂「真咬大点动」持续到窗关（3s 窗内一直可见，不提前复位成闲漂）
func _fire_real_bite() -> void:
	Sfx.play("fs_bite_real")
	water.real_bite(_win_ms + _tol_ms + 300)
	bigtext.show_bite(Time.get_ticks_msec())
	_shake(float(FEEL["shake_amp_px"]), float(FEEL["shake_ms"]) / 1000.0)
	# 提示转态由湖面弹字承担（真咬→金字「就是现在」倒计时，见 WaterView._strike_pop）


# ============================================================
# reeling：本地张力小游戏（§3.4 按住收线/松手泄力；逐拍=公开挣扎档+本地 RNG）
# ============================================================
func _begin_reeling(s: Dictionary) -> void:
	var tier := _jstr(s.get("size_tier"))
	_reel_tier = tier if tier != "" else "M"
	_reel_t0 = Time.get_ticks_msec()
	_tension = 0.45
	_progress = 0.0
	_holding = false
	hold_pad.set_pressed(false)
	_pulling = false
	_pull_left = 0.0
	_pull_in = 0.6
	_snap_acc = 0.0
	_slack_acc = 0.0
	_reel_done = false
	_reel_end_kind = ""
	_pull_rng.randomize()
	Sfx.play("fs_strike_hit")
	water.set_reel(_reel_tier)
	if reel_audio.stream != null:
		reel_audio.pitch_scale = 1.0
		reel_audio.play()


func _reel_tick(delta: float) -> void:
	if _reel_done or _reel_tier == "":
		return
	var st: Dictionary = _struggle_of(_reel_tier)
	var pull_every := float(st.get("pull_every_s", 1.8))
	var pull_gain := float(st.get("pull_gain", 0.4))
	var pull_hold := float(st.get("pull_hold_s", 0.7))
	# 鱼的逐拍拉扯（pull_every_s 抖动 ±20%、pull_gain 瞬时叠加、pull_hold_s 顶张力）
	if _pulling:
		_pull_left -= delta
		_tension += pull_gain / maxf(pull_hold, 0.1) * delta
		if _pull_left <= 0.0:
			_pulling = false
			_pull_in = pull_every * (1.0 + _pull_rng.randf_range(
					-float(FEEL["pull_jitter"]), float(FEEL["pull_jitter"])))
	else:
		_pull_in -= delta
		if _pull_in <= 0.0:
			_pulling = true
			_pull_left = pull_hold
			water.pull(_reel_tier)
			if _reel_tier == "L" or _reel_tier == "XL":
				# 稀有鱼炸花：触发信号=公开体型档 L/XL（详设 §10；小震屏）
				Sfx.play("fs_burst")
				_shake(4.0, 0.24)
	# 玩家收线（hold 原语：按住张力升 / 松手降）
	_tension += (float(FEEL["tension_rise_per_s"]) if _holding
			else -float(FEEL["tension_fall_per_s"])) * delta
	_tension = clampf(_tension, 0.0, 1.0)
	# 断线（顶格保持）/ 跑鱼（贴底保持）累计
	if _tension >= float(FEEL["tension_top"]):
		_snap_acc += delta
		if _snap_acc >= float(FEEL["snap_hold_s"]):
			_finish_reel("lost")
			return
	else:
		_snap_acc = 0.0
	if _tension <= float(FEEL["tension_bottom"]):
		_slack_acc += delta
		if _slack_acc >= float(FEEL["slack_hold_s"]):
			_finish_reel("lost")
			return
	else:
		_slack_acc = 0.0
	# 收线进度（有效张力带内全速 / 带下打折 / 顶格不涨；逐档速率=体型档拉扯时长）
	var lo := float(FEEL["progress_zone_lo"])
	var hi := float(FEEL["progress_zone_hi"])
	var rate := _progress_rate()
	if _tension >= lo and _tension <= hi:
		_progress += rate * delta
	elif _tension < lo:
		_progress += rate * float(FEEL["partial_factor"]) * delta
	if _progress >= 1.0:
		_finish_reel("landed")
		return
	# HUD 同步：张力条 + 循环音音高随张力 + 警戒闪
	tension_bar.set_vals(_tension, _progress, Time.get_ticks_msec(),
			_snap_acc > 0.0 or _slack_acc > 0.0, float(FEEL["reel_warn_flash_ms"]))
	if reel_audio.playing:
		reel_audio.pitch_scale = 0.75 + _tension * 0.7


func _struggle_of(tier: String) -> Dictionary:
	var tbl: Dictionary = snap.get("struggle_table", {}) \
			if snap.get("struggle_table", {}) is Dictionary else {}
	var st: Dictionary = tbl.get(tier, {}) if tbl.get(tier, {}) is Dictionary else {}
	return st


## 逐档收线速率（FEEL 镜像 config game.fishing.reel.progress_per_s；标量/字典两形态兼容）
func _progress_rate() -> float:
	var per: Variant = FEEL.get("progress_per_s", 0.05)
	if per is Dictionary:
		return float((per as Dictionary).get(_reel_tier, 0.05))
	return float(per)


func _process(delta: float) -> void:
	if not visible:
		return
	if str(snap.get("phase", "")) == "performing":
		_perform_tick()
	elif str(snap.get("phase", "")) == "reeling":
		_reel_tick(delta)


# ============================================================
# 回合闭合 / 终局演出
# ============================================================
## 入护鱼卡 / 空竿灰字 / 她的渔获揭晓（last_round 回合闭合后至下次 cast 前）
func _play_round_result(s: Dictionary) -> void:
	var lr: Dictionary = s.get("last_round", {}) \
			if s.get("last_round", {}) is Dictionary else {}
	if lr.is_empty():
		return
	var no := int(lr.get("no", 0))
	if no <= _shown_round_no:
		return
	_shown_round_no = no
	var my: Dictionary = lr.get("my", {}) if lr.get("my", {}) is Dictionary else {}
	var her: Dictionary = lr.get("her", {}) if lr.get("her", {}) is Dictionary else {}
	Sfx.play("fs_round")
	match str(my.get("result", "")):
		"landed":
			_show_fishcard(s, my)
		"empty":
			Sfx.play("fs_miss")
			_flash_hint("空竿… 时机不对，忍住别抢跳", float(FEEL["empty_rod_ms"]) / 1000.0)
		"lost":
			Sfx.play("fs_snap" if _reel_end_kind == "snap" else "fs_escape")
			_flash_hint("脱钩了… 大物跑掉了", float(FEEL["empty_rod_ms"]) / 1000.0)
	if str(her.get("result", "")) == "landed":
		var cat: Dictionary = s.get("species_catalog", {}) \
				if s.get("species_catalog", {}) is Dictionary else {}
		var d: Dictionary = cat.get(str(her.get("species_id", "")), {}) \
				if cat.get(str(her.get("species_id", "")), {}) is Dictionary else {}
		var wish_tag := " · 心愿×2！" if bool(her.get("wish", false)) else ""
		_flash_at(her_card.position + Vector2(her_card.size.x * 0.5, her_card.size.y + 14.0),
				"她钓上【%s】%.1fkg +%d分%s" % [str(d.get("name", "???")),
				float(her.get("weight_kg", 0.0)), int(her.get("score", 0)), wish_tag],
				UIKit.COL_HER)
	_reel_end_kind = ""


## 入护全屏鱼卡（稀有度缎带/心愿金旗/中二文案；FEEL card_hold_ms 后自动收起）
func _show_fishcard(s: Dictionary, my: Dictionary) -> void:
	var cat: Dictionary = s.get("species_catalog", {}) \
			if s.get("species_catalog", {}) is Dictionary else {}
	var d: Dictionary = cat.get(str(my.get("species_id", "")), {}) \
			if cat.get(str(my.get("species_id", "")), {}) is Dictionary else {}
	fishcard.populate(str(d.get("name", "？？？")), str(d.get("tier", "?")),
			str(d.get("rarity", "common")), str(d.get("flavor", "")),
			_zone_name(_jstr(s.get("zone"))), float(my.get("weight_kg", 0.0)),
			int(my.get("score", 0)), bool(my.get("wish", false)))
	Sfx.play("fs_land")
	if bool(my.get("wish", false)):
		Sfx.play("fs_wish")
		_callout("心愿鱼 ×2！", 40, UIKit.COL_FX_GOLD)
	Sfx.play("fs_card")
	fishcard.pop_in()
	if _card_tw != null:
		_card_tw.kill()
	_card_tw = create_tween()
	_card_tw.tween_interval(float(FEEL["card_hold_ms"]) / 1000.0)
	_card_tw.tween_callback(_hide_fishcard)


func _hide_fishcard() -> void:
	if _card_tw != null:
		_card_tw.kill()
		_card_tw = null
	fishcard.visible = false


## 终局（win 金 / lose 红灰 / draw 中性；payload outcome 已映射 push→draw）
func _show_final(s: Dictionary) -> void:
	var oc := str(s.get("outcome", "draw"))
	var my := int(s.get("my_total", 0))
	var her := int(s.get("her_total", 0))
	var bet := int(s.get("bet", 0))
	var delta := bet if oc == "win" else (-bet if oc == "lose" else 0)
	settled_amt.text = "%+d" % delta
	Sfx.play("fs_win" if oc == "win" else ("fs_lose" if oc == "lose" else "fs_draw"))
	var col: Color = UIKit.COL_PRIZE if oc == "win" \
			else (UIKit.COL_LOSE if oc == "lose" else UIKit.COL_TEXT_2)
	_callout(OUTCOME_TXT.get(oc, "对局结束"), 48, col)
	if oc == "win":
		_shake(6.0, 0.36)


# ============================================================
# 演出小件
# ============================================================
## JSON 值安全转字符串：null/非字符串 → ""（GDScript 的 or 返回 bool，
## str(null or "")=="false"——avatar_view/_jstr 已登记教训，pachinko 同款）
func _jstr(v: Variant) -> String:
	return v if v is String else ""


func _zone_name(zone: String) -> String:
	return ZONES[zone]["name"] if ZONES.has(zone) else "？钓区"


func _flash_at(pos: Vector2, text: String, col: Color) -> void:
	var l := UIKit.label(text, 13, col, true)
	l.add_theme_color_override("font_outline_color", Color(0.05, 0.03, 0.02, 0.85))
	l.add_theme_constant_override("outline_size", 8)
	fx_layer.add_child(l)
	l.reset_size()
	l.position = pos - l.size * 0.5   # fx_layer 满幅挂根，本地坐标=画板坐标
	l.position.x = clampf(l.position.x, 8.0, fx_layer.size.x - l.size.x - 8.0)
	l.pivot_offset = l.size * 0.5
	var tw := create_tween()
	tw.tween_interval(1.6)
	# HIG 改版 C：分数飘字=信息性动效，EXPO + EASE_OUT（standard .22），不用过冲
	tw.tween_property(l, "modulate:a", 0.0, 0.22) \
			.set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
	tw.tween_callback(l.queue_free)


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
	tw.parallel().tween_property(holder, "scale", Vector2.ONE, 0.42) \
			.from(Vector2(0.62, 0.62)).set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
	tw.tween_interval(1.1)
	tw.tween_property(holder, "modulate:a", 0.0, 0.4)
	tw.tween_callback(holder.queue_free)


func _shake(amp: float, seconds := 0.3) -> void:
	if _shake_tw != null:
		_shake_tw.kill()
	_shake_tw = create_tween()
	var steps := 6
	for i in steps:
		var k := 1.0 - float(i) / float(steps)
		var off := Vector2(randf_range(-amp, amp), randf_range(-amp, amp)) * k
		_shake_tw.tween_property(shake_root, "position", off, seconds / float(steps + 1))
	_shake_tw.tween_property(shake_root, "position", Vector2.ZERO, seconds / float(steps + 1))


## 操作区提示槽临时字（系统/错误/空竿文案），到期还原 phase 正字
func _flash_hint(text: String, seconds := 2.2) -> void:
	hint_label.visible = true
	hint_label.text = text
	hint_label.add_theme_color_override("font_color", UIKit.COL_TEXT_2)
	var tw := create_tween()
	tw.tween_interval(seconds)
	tw.tween_callback(func() -> void:
		if not snap.is_empty():
			_render_controls(snap))


# ============================================================
# 她的台词 / 系统 / 错误（ChatStack 四桌惯例）
# ============================================================
func _on_comment(payload: Dictionary) -> void:
	var text := str(payload.get("text", ""))
	if text.is_empty():
		return
	chat_stack.push(text, "her", true)   # 头像角区堆叠（打字机）——等待期闲聊在此展示


func _on_system(text: String) -> void:
	if text.is_empty():
		return
	_flash_hint(text, 5.0)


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


# ---- 别桌残局占单例：桌内直接给放弃（StaleGate 定案 2026-10-01，pachinko 同款）----
func _show_stale_gate(s: Dictionary) -> void:
	snap = {}
	busy = false
	_struck = false
	_reel_done = true
	_stop_reel_audio()
	water.reset()
	hint_label.visible = true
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


# ---- 玩法浮层（共享 RulesOverlay 通道，四桌同款）----
func _toggle_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return
	rules_overlay = RulesOverlay.new("fishing")
	add_child(rules_overlay)


# ---- 记录抽屉（2026-12-05 改版新增：钓鱼原本缺失，接共享 RecordsDrawer）----
func _build_records_drawer() -> void:
	records_drawer = RecordsDrawer.new()
	add_child(records_drawer)
	records_drawer.load_more_requested.connect(func(sid: int, before: int) -> void:
		if before > 0:
			Net.send("game_messages", {"game_session_id": sid, "before_id": before, "limit": 20})
		else:
			Net.send("game_messages", {"game_session_id": sid, "limit": 20}))


func _toggle_records() -> void:
	records_drawer.toggle(int(snap.get("session_id") or 0))


func _on_game_messages(payload: Dictionary) -> void:
	records_drawer.on_messages(payload)


## 键盘可达（HIG 改版 D，规范 §2.9/§7.1）：
## · Esc：先关记录抽屉/规则浮层，再回大厅；
## · Enter/Space（ui_confirm_shell）= 当前主行动：确认开局 / 抛竿 / 提竿 / 按住收线；
## · ←/→（ui_left/ui_right）在三个可见钓区间移动焦点；
## · slot_1..slot_3（键 1/2/3）直选三个钓区（可选映射，与方向键同一路由）。
func _unhandled_input(event: InputEvent) -> void:
	# Esc：浮层优先，逐层关闭；无浮层时回大厅
	if event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel"):
		if records_drawer != null and is_instance_valid(records_drawer) and records_drawer.visible:
			records_drawer.visible = false
			get_viewport().set_input_as_handled()
			return
		if rules_overlay != null and is_instance_valid(rules_overlay):
			rules_overlay.queue_free()
			rules_overlay = null
			get_viewport().set_input_as_handled()
			return
		_go_lobby()
		get_viewport().set_input_as_handled()
		return
	# 方向键：钓区间移动焦点（rod 相三卡可见时）
	if event.is_action_pressed("ui_left") or event.is_action_pressed("ui_right"):
		var vis := _visible_zone_cards()
		if vis.is_empty():
			return
		var idx := -1
		for i in vis.size():
			if vis[i].has_focus():
				idx = i
		var dir := -1 if event.is_action_pressed("ui_left") else 1
		var nxt := idx + dir if idx >= 0 else 0
		nxt = clampi(nxt, 0, vis.size() - 1)
		vis[nxt].grab_focus()
		get_viewport().set_input_as_handled()
		return
	# slot_1..3 → 三个钓区（可选映射；先聚焦再抛竿）
	for i in 3:
		if event.is_action_pressed("slot_%d" % (i + 1)):
			var vis2 := _visible_zone_cards()
			if i < vis2.size():
				vis2[i].grab_focus()
				_on_zone_pressed(ZONE_KEYS[i])
			get_viewport().set_input_as_handled()
			return
	# 确认 = 当前主行动（press 触发 / release 松线）
	if event.is_action_pressed("ui_confirm_shell"):
		_on_confirm_action(true)
		get_viewport().set_input_as_handled()
		return
	if event.is_action_released("ui_confirm_shell"):
		_on_confirm_action(false)
		get_viewport().set_input_as_handled()


## 可见钓区卡列表（键盘路由用）
func _visible_zone_cards() -> Array:
	var out: Array = []
	for zc: ZoneCard in zone_cards:
		if zc.visible:
			out.append(zc)
	return out


## 主行动确认（ui_confirm_shell）：按当前相位映射到抛竿/提竿/收线/确认开局。
func _on_confirm_action(pressed: bool) -> void:
	var phase := str(snap.get("phase", ""))
	match phase:
		"betting":
			if pressed and confirm_btn != null and not confirm_btn.disabled:
				_on_confirm_bet()
		"rod":
			if pressed:
				var vis := _visible_zone_cards()
				var zc: ZoneCard = null
				for z in vis:
					if z.has_focus():
						zc = z
				if zc == null and not vis.is_empty():
					zc = vis[0]
				if zc != null:
					_on_zone_pressed(zc.zone)
		"performing":
			if pressed:
				_on_strike()
		"reeling":
			if not _reel_done:
				_set_holding(pressed)


func _fmt_num(v: int) -> String:
	var s := str(v)
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return s + out


# ============================================================
# 内件：五竿赛道 / 钓区卡 / 收线垫 / 张力条 / 湖面 / 大字 / 鱼卡 / 小钮
# ============================================================
class ScoreTrack extends Control:
	## 五竿赛道（稿 .fs-score .track）：已入护=稀有度色框，本竿=accent 虚线，
	## 新入护金光闪（FEEL round_board_ms）
	var hist: Array = []
	var cur_round := 1
	var active := false        # 回合进行中：仅此时才渲染「本竿」accent 光晕/虚线
	var _flash_ms := -100000

	func set_data(h: Array, rnd: int, now_ms: int, active_ := true) -> void:
		var grew := h.size() > hist.size()
		hist = h
		cur_round = rnd
		active = active_
		if grew:
			_flash_ms = now_ms
		queue_redraw()

	func _process(_delta: float) -> void:
		if Time.get_ticks_msec() - _flash_ms < int(FEEL["round_board_ms"]):
			queue_redraw()

	func _draw() -> void:
		var w := size.x
		var h := size.y
		if w <= 1.0 or h <= 1.0:
			return
		var now := Time.get_ticks_msec()
		var gap := 5.0
		var cw := (w - gap * 4.0) / 5.0
		var ch := minf(h - 4.0, 38.0)
		var cy := (h - ch) * 0.5
		for i in 5:
			var cell := Rect2((cw + gap) * float(i), cy, cw, ch)
			var played := i < hist.size()
			var val := str(int(hist[i].get("my", 0))) if played else "—"
			var is_cur := i == cur_round - 1 and not played and active
			if is_cur:
				# 本竿 accent 虚线框 + accent 晕（稿 .track i.cur）
				UIKit.draw_radial_glow(self, cell.get_center(), cw * 0.5,
						Color(UIKit.COL_HER, 0.18), 5)
				_dash_rrect(cell, 8.0, 6.0, 4.0, UIKit.COL_HER, 1.5)
			elif played:
				draw_style_box(UIKit.flat(Color(0, 0, 0, 0.42),
						Color(1, 1, 1, 0.55), 8, 1.5), cell)
			else:
				draw_style_box(UIKit.flat(Color(0, 0, 0, 0.42),
						Color(1, 1, 1, 0.18), 8, 1.5), cell)
			var small := "R%d" % (i + 1)
			draw_string(UIKit.font(), Vector2(cell.position.x, cell.position.y + 12.0),
					small, HORIZONTAL_ALIGNMENT_CENTER, cw, 8, Color(1, 1, 1, 0.60))
			draw_string(UIKit.font_bold(),
					Vector2(cell.position.x, cell.position.y + ch - 7.0), val,
					HORIZONTAL_ALIGNMENT_CENTER, cw, 13,
					Color.WHITE if played else Color(1, 1, 1, 0.45))
			# 新入护金光闪（§10 回合板对比动画）
			if i == hist.size() - 1 and now - _flash_ms < int(FEEL["round_board_ms"]):
				var k := float(now - _flash_ms) / float(FEEL["round_board_ms"])
				draw_style_box(UIKit.flat(Color.TRANSPARENT,
						Color(UIKit.COL_FX_GOLD, (1.0 - k) * 0.8), 8, 2),
						cell.grow(1.0 + k * 3.0))

	func _dash_rrect(r: Rect2, radius: float, dash: float, gap: float,
			col: Color, w: float) -> void:
		var segs := [
			[r.position, r.position + Vector2(r.size.x - radius, 0)],
			[r.position + Vector2(radius, r.size.y),
				r.position + Vector2(r.size.x - radius, r.size.y)],
			[r.position, r.position + Vector2(0, r.size.y - radius)],
			[r.position + Vector2(r.size.x, radius), r.position + r.size],
		]
		for s: Array in segs:
			_dash_line(s[0], s[1], dash, gap, col, w)
		var cs := [
			[r.position + Vector2(radius, radius), PI, PI * 1.5],
			[r.position + Vector2(r.size.x - radius, radius), PI * 1.5, TAU],
			[r.position + Vector2(radius, r.size.y - radius), PI * 0.5, PI],
			[r.position + Vector2(r.size.x - radius, r.size.y - radius), 0.0, PI * 0.5],
		]
		for c: Array in cs:
			var a: float = c[1]
			while a < float(c[2]):
				var a1 := minf(a + dash / radius, float(c[2]))
				draw_arc(c[0], radius, a, a1, 5, col, w)
				a = a1 + gap / radius

	func _dash_line(a: Vector2, b: Vector2, dash: float, gap: float,
			col: Color, w: float) -> void:
		var dir := (b - a).normalized()
		var t := 0.0
		var total := a.distance_to(b)
		while t < total:
			var t1 := minf(t + dash, total)
			draw_line(a + dir * t, a + dir * t1, col, w)
			t = t1 + gap


class ZoneCard extends Control:
	## 钓区卡（稿 .zone-card：surface 面 + 墨线边 + 名/语义签/mono 数据行；
	## press 原语 → cast{zone}，鼠标触摸同层）
	signal picked(zone: String)

	var zone := ""
	var zname := ""
	var tag := ""
	var mono := ""
	var disabled := false
	var _host: Control

	func _init(zone_: String, name_: String, tag_: String, mono_: String, host: Control) -> void:
		zone = zone_
		zname = name_
		tag = tag_
		mono = mono_
		_host = host
		mouse_filter = Control.MOUSE_FILTER_STOP
		focus_mode = Control.FOCUS_ALL   # HIG 改版 D：钓区命中块可键盘聚焦

	func set_disabled(on: bool) -> void:
		disabled = on
		modulate = Color(1, 1, 1, 0.55) if on else Color.WHITE
		queue_redraw()

	func _gui_input(ev: InputEvent) -> void:
		if disabled:
			return
		# 三原语归一（宿主 _to_primitive）：任意鼠标键/触摸同层，无位移/hover 判定
		if _host != null and _host._to_primitive(ev) == "press":
			accept_event()
			picked.emit(zone)

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var lo := UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.14), 11, 2)
		lo.border_width_left = 0
		lo.border_width_right = 0
		lo.border_width_top = 0
		draw_style_box(lo, Rect2(r.position + Vector2(0, 2), r.size))   # 厚度底边
		draw_style_box(UIKit.flat(UIKit.COL_PANEL, UIKit.COL_BORDER_STRONG, 11, 1.5), r)
		if has_focus():   # HIG 改版 D：自绘 3px 焦点环
			draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 13, 3), r.grow(1.0))
		draw_string(UIKit.font_bold(), Vector2(0, size.y * 0.5 - 12.0), zname,
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 14, UIKit.COL_TEXT)
		draw_string(UIKit.font(), Vector2(0, size.y * 0.5 + 4.0), tag,
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 10, UIKit.COL_TEXT_2)
		draw_string(UIKit.font(), Vector2(0, size.y * 0.5 + 20.0), mono,
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 9, UIKit.COL_TEXT_2)


class HoldPad extends Control:
	## 按住收线软垫（稿 .hold-pad：info 虚线框；hold 原语 → 张力升/降）
	var pressed := false
	var disabled := true
	var _host: Control

	func _init(host: Control) -> void:
		_host = host
		mouse_filter = Control.MOUSE_FILTER_STOP
		focus_mode = Control.FOCUS_ALL   # HIG 改版 D：按住垫可键盘聚焦
		# HIG 改版 A6：最小点击区 44（场景值；本桌 1.5× 下实际更大）
		custom_minimum_size = Vector2(0, 44)

	func _ready() -> void:
		if size.y < 44.0:
			size.y = 44.0

	func set_pressed(on: bool) -> void:
		pressed = on
		queue_redraw()

	func set_disabled(on: bool) -> void:
		disabled = on
		modulate = Color(1, 1, 1, 0.55) if on else Color.WHITE
		queue_redraw()

	func _gui_input(ev: InputEvent) -> void:
		if disabled:
			return
		# 三原语归一：press/hold/release（release 兜底在宿主 _input，位置无关）
		var p: String = _host._to_primitive(ev) if _host != null else ""
		if p == "press":
			accept_event()
			_host._set_holding(true)
		elif p == "release":
			_host._set_holding(false)

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var lo := UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.12), 10, 2)
		lo.border_width_left = 0
		lo.border_width_right = 0
		lo.border_width_top = 0
		draw_style_box(lo, Rect2(r.position + Vector2(0, 2), r.size))
		var bg := UIKit.COL_INFO_SOFT if pressed else Color(UIKit.COL_ME, 0.10)
		var fill := bg if pressed else UIKit.COL_PANEL.lerp(Color(UIKit.COL_ME, 0.06), 0.6)
		draw_style_box(UIKit.flat(fill, Color.TRANSPARENT, 10), r)
		if has_focus():   # HIG 改版 D：自绘 3px 焦点环
			draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 12, 3), r.grow(1.0))
		_dash_rrect(r.grow(-2.0), 8.0, 6.0, 4.0, Color(UIKit.COL_ME, 0.70), 1.5)
		draw_string(UIKit.font_bold(), Vector2(0, size.y * 0.5 + 5.0),
				"收 线 中…" if pressed else "按 住 收 线",
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 12, UIKit.COL_TEXT)

	func _dash_rrect(r: Rect2, radius: float, dash: float, gap: float,
			col: Color, w: float) -> void:
		var segs := [
			[r.position, r.position + Vector2(r.size.x - radius, 0)],
			[r.position + Vector2(radius, r.size.y),
				r.position + Vector2(r.size.x - radius, r.size.y)],
			[r.position, r.position + Vector2(0, r.size.y - radius)],
			[r.position + Vector2(r.size.x, radius), r.position + r.size],
		]
		for s: Array in segs:
			var dir: Vector2 = (s[1] - s[0]).normalized()
			var t := 0.0
			var total: float = s[0].distance_to(s[1])
			while t < total:
				var t1 := minf(t + dash, total)
				draw_line(s[0] + dir * t, s[0] + dir * t1, col, w)
				t = t1 + gap
		var cs := [
			[r.position + Vector2(radius, radius), PI, PI * 1.5],
			[r.position + Vector2(r.size.x - radius, radius), PI * 1.5, TAU],
			[r.position + Vector2(radius, r.size.y - radius), PI * 0.5, PI],
			[r.position + Vector2(r.size.x - radius, r.size.y - radius), 0.0, PI * 0.5],
		]
		for c: Array in cs:
			var a: float = c[1]
			while a < float(c[2]):
				var a1 := minf(a + dash / radius, float(c[2]))
				draw_arc(c[0], radius, a, a1, 5, col, w)
				a = a1 + gap / radius


class TensionBar extends Control:
	## 张力条（稿 .t-bar：贴底|有效带|顶格 三区 + 张力针；下方自绘收线进度条 +
	## 贴底/顶格阈值小字——几何全部相对自身 rect 派生，无外部魔数）
	var tension := 0.0
	var progress := 0.0
	var _warn_ms := -100000
	var _warn_dur := 250

	func set_vals(t: float, p: float, now_ms: int, warn: bool, warn_dur_ms: float) -> void:
		tension = t
		progress = p
		if warn:
			if now_ms - _warn_ms > int(warn_dur_ms) * 2:
				_warn_ms = now_ms
		_warn_dur = int(warn_dur_ms)
		queue_redraw()

	func _draw() -> void:
		var w := size.x
		var h := size.y
		var r := Rect2(Vector2.ZERO, size)
		# 三区底（稿 .t-bar 渐变分段）
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.30), UIKit.COL_STITCH, 9, 1.5), r)
		var seg := func(a: float, b: float, col: Color) -> void:
			draw_style_box(UIKit.flat(col, Color.TRANSPARENT, 4),
					Rect2(Vector2(2.0 + a * (w - 4.0), 2.0), Vector2((b - a) * (w - 4.0), h - 4.0)))
		seg.call(0.0, 0.02, Color(UIKit.COL_LOSE, 0.32))
		seg.call(0.35, 0.85, Color(UIKit.COL_WIN, 0.40))
		seg.call(0.98, 1.0, Color(UIKit.COL_LOSE, 0.48))
		# 张力填充（accent 渐变近似=accent 半透明白起）
		var fw := tension * (w - 4.0)
		if fw > 1.0:
			draw_style_box(UIKit.flat(Color(UIKit.COL_ME, 0.88), Color.TRANSPARENT, 7),
					Rect2(Vector2(2.0, 2.0), Vector2(fw, h - 4.0)))
		# 白针（稿 .t-needle 白 3px + 光晕）
		var nx := 2.0 + tension * (w - 4.0)
		draw_rect(Rect2(nx - 1.5, -2.0, 3.0, h + 4.0), Color.WHITE)
		# 警戒闪（贴底/顶格累计中 → 红边呼吸，FEEL reel_warn_flash_ms）
		if Time.get_ticks_msec() - _warn_ms < _warn_dur * 2 \
				and (int(Time.get_ticks_msec() - _warn_ms) / _warn_dur) % 2 == 0:
			draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_LOSE, 9, 2.5), r)
		# 收线进度条（自绘于条下：y=h+4，高 6，金填充）
		var py := h + 4.0
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.16), UIKit.COL_BORDER_STRONG, 4, 1),
				Rect2(Vector2(0, py), Vector2(w, 6.0)))
		if progress > 0.01:
			draw_style_box(UIKit.flat(UIKit.COL_GOLD, Color.TRANSPARENT, 4),
					Rect2(Vector2(1.0, py + 1.0), Vector2(maxf(progress * (w - 2.0), 2.0), 4.0)))
		# 阈值小字（稿 .t-caps：贴底 → 跑鱼 / 顶格 → 断线）
		var cy := py + 6.0 + 11.0
		draw_string(UIKit.font(), Vector2(0, cy), "贴底 %.1fs → 跑鱼" % float(FEEL["slack_hold_s"]),
				HORIZONTAL_ALIGNMENT_LEFT, w * 0.5, 8, UIKit.COL_LOSE)
		draw_string(UIKit.font(), Vector2(w * 0.5, cy), "顶格 %.1fs → 断线" % float(FEEL["snap_hold_s"]),
				HORIZONTAL_ALIGNMENT_RIGHT, w * 0.5, 8, UIKit.COL_LOSE)


class WaterView extends Control:
	## 湖面演出区（稿 .fs-water 几何块内自绘，详设 §9 程序化基线）：
	## 湖面渐变+微波/睡莲/芦苇/双竿影/红白立漂（闲漂/假咬/真咬三态）+涟漪/
	## 鱼影（只示意体型档）/L·XL 炸花；rod 相另绘三区带=直操作（10-16 定案）。
	## 宿主经 set_cast/fake_bite/real_bite/ripple/set_reel/pull/set_zone_hint/set_strike_hint 驱动；
	## 点击经 host 三原语归一路由（本件只发 press 语义，release 由宿主 _input 兜底）。
	var float_on := false
	var shadow_tier := ""
	var _fake_until := -100000
	var _real_until := -100000
	var _ripples: Array = []        # [{t0:int, big:bool}]
	var _pull_flash_until := -100000
	var _burst_until := -100000
	# 湖面直操作（10-16 定案）：rod 相画三区带，点一片水=向该区抛竿
	var host: Control = null
	var zone_hint := false
	var zone_hint_enabled := true
	var zone_labels: Array = []     # [[名, 语义签]×3]（宿主 _ready 注入，随 ZONES 单源）
	var strike_hint_text := ""      # 咬口弹字（10-16 追改；空串=不画）
	var strike_hint_urgent := false

	func reset() -> void:
		float_on = false
		shadow_tier = ""
		_fake_until = -100000
		_real_until = -100000
		_ripples.clear()
		strike_hint_text = ""
		strike_hint_urgent = false
		queue_redraw()

	func set_cast(on: bool) -> void:
		if float_on != on:
			float_on = on
			queue_redraw()

	func fake_bite() -> void:
		_fake_until = Time.get_ticks_msec() + int(FEEL["fake_bob_period_ms"]) * 2
		ripple(false)

	func real_bite(dur_ms: int = 0) -> void:
		_real_until = Time.get_ticks_msec() + (dur_ms if dur_ms > 0
				else int(FEEL["real_bob_period_ms"]) * 4)
		ripple(true)

	func ripple(big: bool) -> void:
		_ripples.append({"t0": Time.get_ticks_msec(), "big": big})
		queue_redraw()

	func set_reel(tier: String) -> void:
		shadow_tier = tier
		queue_redraw()

	func pull(tier: String) -> void:
		_pull_flash_until = Time.get_ticks_msec() + 220
		if tier == "L" or tier == "XL":
			_burst_until = Time.get_ticks_msec() + 620
		ripple(false)

	func set_zone_hint(on: bool, enabled: bool) -> void:
		if zone_hint == on and zone_hint_enabled == enabled:
			return
		zone_hint = on
		zone_hint_enabled = enabled
		queue_redraw()

	func set_strike_hint(text: String, urgent: bool) -> void:
		if strike_hint_text == text and strike_hint_urgent == urgent:
			return
		strike_hint_text = text
		strike_hint_urgent = urgent
		queue_redraw()

	func _gui_input(ev: InputEvent) -> void:
		if host == null or host._to_primitive(ev) != "press":
			return
		accept_event()
		var phase := str(host.snap.get("phase", ""))
		if phase == "rod" and zone_hint:
			host._on_water_cast_band(_band_of(ev.position))
		else:
			host._on_water_press()

	func _band_of(p: Vector2) -> int:
		return clampi(int(floor(p.x / maxf(size.x / 3.0, 1.0))), 0, 2)

	func _process(_delta: float) -> void:
		# HIG 改版 C：减弱动效下持续动效（漂浮/鱼影摇摆）停帧；涟漪/炸花等事件衰减仍播
		var continuous := (float_on or shadow_tier != "") and not LuxButton.reduce_motion
		if continuous or not _ripples.is_empty() or strike_hint_text != "" \
				or Time.get_ticks_msec() < _burst_until:
			queue_redraw()

	func _draw() -> void:
		var w := size.x
		var h := size.y
		if w <= 1.0 or h <= 1.0:
			return
		var now := Time.get_ticks_msec()
		# 湖面渐变（HIG 改版 B10：三层湖色收编 UIKit.COL_FISH_WATER_*）
		var top := UIKit.COL_FELT_HI.lerp(UIKit.COL_FISH_WATER_TOP, 0.52)
		var mid := UIKit.COL_FELT.lerp(UIKit.COL_FISH_WATER_MID, 0.60)
		var bot := UIKit.COL_FELT_LO.lerp(UIKit.COL_FISH_WATER_BOT, 0.55)
		UIKit.draw_gradient_v(self, Rect2(Vector2.ZERO, size),
				[[0.0, top], [0.55, mid], [1.0, bot]], 12.0)
		# 微波横纹（稿 repeating-linear-gradient 178deg 白 .05）
		for i in 6:
			var yy := h * (0.14 + 0.14 * float(i))
			draw_line(Vector2(0, yy), Vector2(w, yy), Color(1, 1, 1, 0.035), 2.0)
		# 顶部受光 + 暗角 + 虚线缝线边（稿 inset 阴影 + dashed stitch 70%）
		UIKit.draw_vignette(self, Vector2(w * 0.5, h * 0.5), size.length() * 0.52,
				Color(0.02, 0.09, 0.09, 0.30))
		_dash_rrect(Rect2(3.0, 3.0, w - 6.0, h - 6.0), 10.0, 7.0, 5.0,
				Color(UIKit.COL_STITCH, 0.30), 1.5)
		# 睡莲 ×2（稿 .lily 深绿圆叶 + 缺口 + 小花点）
		_lily(Vector2(w * 0.07 + 32.0, h * 0.12 + 26.0), 32.0, 26.0, true)
		_lily(Vector2(w * 0.67 - 22.0, h * 0.84 - 18.0), 22.0, 18.0, false)
		# 芦苇丛（稿 .reeds 左下 4 茎 + 蒲棒）
		_reeds(Vector2(w * 0.035, h - 4.0), h)
		# 双竿影（HIG 改版 B10：她/我竿影收编 UIKit.COL_FISH_ROD_*）
		var her_from := Vector2(w * 150.0 / 1332.0, h * 128.0 / 550.0)
		_rod(her_from, deg_to_rad(24.0), w * 200.0 / 1332.0, UIKit.COL_FISH_ROD_HER)
		var me_from := Vector2(w - w * 236.0 / 1332.0, h - h * 128.0 / 550.0)
		_rod(me_from, deg_to_rad(-32.0), w * 320.0 / 1332.0, UIKit.COL_FISH_ROD_ME)
		# 涟漪（咬口/落水事件；big=真咬大波纹）
		var keep: Array = []
		for rp: Dictionary in _ripples:
			var age := float(now - int(rp["t0"]))
			var dur := float(FEEL["ripple_ms"])
			if age < dur:
				keep.append(rp)
				var k := age / dur
				var rr := (30.0 if not bool(rp["big"]) else 60.0) + k * (70.0 if not bool(rp["big"]) else 220.0)
				var base := _float_base()
				draw_set_transform(base, 0.0, Vector2(1.0, 0.30))
				draw_arc(Vector2.ZERO, rr, 0, TAU, 48,
						Color(1, 1, 1, (0.45 if bool(rp["big"]) else 0.30) * (1.0 - k)), 2.0)
				draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		_ripples = keep
		# 鱼影（遛鱼期只示意体型档，§6.4 口径）
		if shadow_tier != "":
			_shadow(now)
		# 炸花（L/XL 拉扯：八芒白金 rays + 金晕）
		if now < _burst_until:
			_burst(now)
		# 红白立漂（等待/咬口/遛鱼三相共用锚点 float_bob）
		if float_on:
			_float(now)
		# rod 相三区带（点一片水=抛竿；她在选区中=压暗）
		if zone_hint:
			_zone_bands()
		# 咬口弹字（performing 相；替代底部提竿钮——真咬转金字「就是现在」倒计时）
		if strike_hint_text != "":
			_strike_pop(now)

	func _float_base() -> Vector2:
		var fr := UIKit.rect_in(FishingLayout.RECTS, "float_bob", "water")
		return Vector2(fr.position.x + fr.size.x * 0.5, fr.position.y + fr.size.y * 0.72)

	func _zone_bands() -> void:
		# rod 相湖区三带（左/中/右=静水湾/芦苇荡/深水潭）：点一片水=向该区抛竿；
		# 她在选区中（未 enabled）=压暗、点击仅提示。坐标相对自身 rect 派生（无外部魔数）。
		var bw := size.x / 3.0
		var a := 0.92 if zone_hint_enabled else 0.40
		var cy := size.y * 0.50
		for i in 3:
			if i >= zone_labels.size():
				break
			var r := Rect2(bw * float(i) + 30.0, cy, bw - 60.0, 56.0)
			var zsb := UIKit.scrim_sb(10, 1.5)
			zsb.border_color = Color(UIKit.COL_BORDER_STRONG, 0.55 * a)
			draw_style_box(zsb, r)
			draw_string(UIKit.font_bold(), r.position + Vector2(0.0, 25.0),
					str(zone_labels[i][0]), HORIZONTAL_ALIGNMENT_CENTER, r.size.x, 14,
					Color(UIKit.COL_TEXT, a))
			draw_string(UIKit.font(), r.position + Vector2(0.0, 43.0),
					str(zone_labels[i][1]), HORIZONTAL_ALIGNMENT_CENTER, r.size.x, 9,
					Color(UIKit.COL_TEXT_2, a))

	func _strike_pop(now: int) -> void:
		# 咬口弹字（10-16 追改）：架在浮漂正上方；真咬=金字金边脉冲（窗内实时倒计时）
		# HIG 改版 C：湖面深底上的弹字走 scrim 衬底；减弱动效下金边脉冲停在静态满幅。
		var pw := minf(size.x - 200.0, 480.0)
		var r := Rect2(_float_base().x - pw * 0.5, size.y * 0.50 - 56.0, pw, 56.0)
		if strike_hint_urgent:
			var pulse := 1.0 if LuxButton.reduce_motion \
					else 0.55 + 0.45 * (0.5 + 0.5 * sin(float(now) * 0.012))
			var sb := UIKit.scrim_sb(12, 2.5)
			sb.border_color = Color(UIKit.COL_FX_GOLD, pulse)
			draw_style_box(sb, r)
			draw_string(UIKit.font_bold(), r.position + Vector2(0.0, 35.0),
					strike_hint_text, HORIZONTAL_ALIGNMENT_CENTER, r.size.x, 16,
					Color(UIKit.COL_FX_GOLD, 1.0))
		else:
			draw_style_box(UIKit.scrim_sb(10, 1.5), r)
			draw_string(UIKit.font(), r.position + Vector2(0.0, 34.0),
					strike_hint_text, HORIZONTAL_ALIGNMENT_CENTER, r.size.x, 13,
					Color(UIKit.COL_TEXT, 0.95))

	func _float(now: int) -> void:
		var fr := UIKit.rect_in(FishingLayout.RECTS, "float_bob", "water")
		var cx := fr.position.x + fr.size.x * 0.5
		var base := _float_base()
		# 三态浮沉：闲漂 / 假咬小点动 / 真咬大点动；遛鱼=拉扯抖动（pull flash）
		# HIG 改版 C：减弱动效下漂浮停在基线（off=0）
		var off := 0.0
		if not LuxButton.reduce_motion:
			if now < _real_until:
				off = float(FEEL["real_bob_amp_px"]) * sin(TAU * float(now % int(FEEL["real_bob_period_ms"]))
						/ float(FEEL["real_bob_period_ms"]))
			elif now < _fake_until:
				off = float(FEEL["fake_bob_amp_px"]) * sin(TAU * float(now % int(FEEL["fake_bob_period_ms"]))
						/ float(FEEL["fake_bob_period_ms"]))
			elif now < _pull_flash_until:
				off = 4.0 * sin(float(now) * 0.09)
			else:
				off = float(FEEL["float_idle_amp_px"]) * sin(TAU
						* float(now % int(FEEL["float_idle_bob_ms"])) / float(FEEL["float_idle_bob_ms"]))
		# 常驻双环（稿 .ring r1/r2 椭圆描边）
		draw_set_transform(Vector2(cx, base.y - 6.0), 0.0, Vector2(1.0, 0.30))
		draw_arc(Vector2.ZERO, 38.0, 0, TAU, 40, Color(1, 1, 1, 0.22), 1.5)
		draw_arc(Vector2.ZERO, 59.0, 0, TAU, 48, Color(1, 1, 1, 0.13), 1.5)
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		# 漂身：深色漂脚(20) + 红上身/白下身(26) + 金亮点(7)，整体随 off 浮沉
		var top_y := fr.position.y + off
		draw_rect(Rect2(cx - 1.5, top_y, 3.0, 20.0), UIKit.COL_FISH_FLOAT_LEG)
		var body := Rect2(cx - 10.0, top_y + 20.0, 20.0, 26.0)
		var upper := body
		upper.size.y = body.size.y * 0.54
		var lower := body
		lower.position.y = body.position.y + body.size.y * 0.54
		lower.size.y = body.size.y * 0.46
		var usb := UIKit.flat(UIKit.COL_DANGER, Color(0, 0, 0, 0.40), 10, 1.5)
		usb.corner_radius_bottom_left = 0
		usb.corner_radius_bottom_right = 0
		draw_style_box(usb, upper)
		var lsb := UIKit.flat(UIKit.COL_FISH_FLOAT_BODY, Color(0, 0, 0, 0.40), 10, 1.5)
		lsb.corner_radius_top_left = 0
		lsb.corner_radius_top_right = 0
		draw_style_box(lsb, lower)
		draw_circle(Vector2(cx, body.end.y + 6.5), 3.5, UIKit.COL_PRIZE)

	func _shadow(now: int) -> void:
		var sr := UIKit.rect_in(FishingLayout.RECTS, "fishshadow", "water")
		var c := Vector2(sr.position.x + sr.size.x * 0.5, sr.position.y + sr.size.y * 0.5)
		# 体型档缩放：S 0.6 / M 0.8 / L 1.0 / XL 1.25（只示意档，不透露鱼种）
		var k := 0.6
		match shadow_tier:
			"M":
				k = 0.8
			"L":
				k = 1.0
			"XL":
				k = 1.25
		var jit := 0.0
		if now < _pull_flash_until:
			jit = 6.0 * sin(float(now) * 0.12)
		# HIG 改版 C：减弱动效下鱼影停止常驻左右摇摆（pull flash 抖动为事件反应，保留）
		var sway := 0.0 if LuxButton.reduce_motion else sin(float(now) * 0.0016) * 14.0
		var body_r := sr.size.x * 0.5 * k
		draw_set_transform(c + Vector2(sway + jit, 0.0), deg_to_rad(-8.0),
				Vector2(k, 0.42 * k))
		draw_circle(Vector2.ZERO, body_r, Color(UIKit.COL_FISH_SHADOW, 0.42))
		draw_circle(Vector2.ZERO, body_r * 0.72, Color(UIKit.COL_FISH_SHADOW, 0.30))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		# 尾鳍三角
		var tail := PackedVector2Array([
			c + Vector2(sway - body_r * k - 14.0 * k, -9.0 * k + jit * 0.4),
			c + Vector2(sway - body_r * k + 8.0 * k, 0.0 + jit * 0.4),
			c + Vector2(sway - body_r * k - 14.0 * k, 9.0 * k + jit * 0.4)])
		draw_colored_polygon(tail, Color(UIKit.COL_FISH_SHADOW, 0.34))
		draw_string(UIKit.font(), c + Vector2(-sr.size.x * 0.35, sr.size.y * 0.42 * k + 16.0),
				"鱼影 · 体型 %s" % shadow_tier, HORIZONTAL_ALIGNMENT_LEFT, -1, 9,
				Color(1, 1, 1, 0.60))

	func _burst(now: int) -> void:
		var br := UIKit.rect_in(FishingLayout.RECTS, "burst", "water")
		var c := Vector2(br.position.x + br.size.x * 0.5, br.position.y + br.size.y * 0.42)
		var k := 1.0 - float(_burst_until - now) / 620.0   # 0→1 渐隐
		UIKit.draw_radial_glow(self, c, 34.0 + 26.0 * k, Color(UIKit.COL_FX_GOLD, 0.5 * (1.0 - k)), 6)
		for i in 8:
			var a := TAU * float(i) / 8.0 + float(now) * 0.002
			var len := (26.0 + 34.0 * k) * (0.8 + 0.2 * float(i % 2))
			var dir := Vector2(cos(a), sin(a))
			draw_line(c + dir * 10.0, c + dir * len, Color(1, 1, 1, 0.9 * (1.0 - k)), 2.5)
			draw_line(c + dir * len * 0.7, c + dir * len, Color(UIKit.COL_PRIZE, 0.85 * (1.0 - k)), 2.5)
		for j in 4:
			var a2 := TAU * float(j) / 4.0 + 0.6
			draw_circle(c + Vector2(cos(a2), sin(a2)) * (30.0 + 40.0 * k),
					3.0, Color(UIKit.COL_FX_GOLD, 0.8 * (1.0 - k)))
		draw_circle(c, 9.0, Color(1, 1, 1, 0.95 * (1.0 - k)))

	# HIG 改版：睡莲/芦苇 6 色（#2f5243/#4e7d5b/#24463c/#3e5f49/#7fa98b/#6b4a2e）
	# 领域色待收编 theme_tokens.fish_*（下一轮），本轮不改值。
	func _lily(c: Vector2, rx: float, ry: float, flower: bool) -> void:
		draw_set_transform(c, 0.35, Vector2(1.0, ry / rx))
		draw_circle(Vector2.ZERO, rx, Color("2f5243"))
		draw_circle(Vector2(-rx * 0.1, -ry * 0.08), rx * 0.78, Color("4e7d5b"))
		# 叶缺口（楔形挖空→用背景近似色盖出楔口）
		draw_colored_polygon(PackedVector2Array([
			Vector2.ZERO, Vector2(rx * 1.1, -rx * 0.24), Vector2(rx * 1.1, rx * 0.24)]),
			Color("24463c"))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		if flower:
			draw_circle(c + Vector2(-rx * 0.28, -ry * 0.30), 5.5, UIKit.COL_ACCENT_SOFT)

	func _reeds(origin: Vector2, h: float) -> void:
		var heights := [0.167, 0.120, 0.150, 0.095]
		var leans := [-0.07, 0.05, -0.035, 0.09]
		for i in 4:
			var hh: float = h * heights[i]
			var base := origin + Vector2(float(i) * 18.0 + 6.0, 0.0)
			var tip := base + Vector2(sin(leans[i]) * hh, -hh)
			draw_line(base, tip, Color("3e5f49"), 5.0)
			draw_line(base, base.lerp(tip, 0.5), Color("7fa98b"), 5.0)
			if i == 0 or i == 2:
				draw_style_box(UIKit.flat(Color("6b4a2e"), Color.TRANSPARENT, 3),
						Rect2(tip - Vector2(4.0, 16.0), Vector2(8.0, 17.0)))

	func _rod(from: Vector2, ang: float, length: float, col: Color) -> void:
		draw_line(from, from + Vector2(cos(ang), sin(ang)) * length, col, 2.0)

	func _dash_rrect(r: Rect2, radius: float, dash: float, gap: float,
			col: Color, w: float) -> void:
		var segs := [
			[r.position, r.position + Vector2(r.size.x - radius, 0)],
			[r.position + Vector2(radius, r.size.y),
				r.position + Vector2(r.size.x - radius, r.size.y)],
			[r.position, r.position + Vector2(0, r.size.y - radius)],
			[r.position + Vector2(r.size.x, radius), r.position + r.size],
		]
		for s: Array in segs:
			var dir: Vector2 = (s[1] - s[0]).normalized()
			var t := 0.0
			var total: float = s[0].distance_to(s[1])
			while t < total:
				var t1 := minf(t + dash, total)
				draw_line(s[0] + dir * t, s[0] + dir * t1, col, w)
				t = t1 + gap
		var cs := [
			[r.position + Vector2(radius, radius), PI, PI * 1.5],
			[r.position + Vector2(r.size.x - radius, radius), PI * 1.5, TAU],
			[r.position + Vector2(radius, r.size.y - radius), PI * 0.5, PI],
			[r.position + Vector2(r.size.x - radius, r.size.y - radius), 0.0, PI * 0.5],
		]
		for c: Array in cs:
			var a: float = c[1]
			while a < float(c[2]):
				var a1 := minf(a + dash / radius, float(c[2]))
				draw_arc(c[0], radius, a, a1, 6, col, w)
				a = a1 + gap / radius


class BigTextView extends Control:
	## 真咬大字（稿 .fs-bigtext：金字「咬钩了!!」+ 红重影 ±7px + 双层扩张波纹；
	## FEEL bite_big_text_ms 后自收）
	var _t0 := -100000

	func show_bite(now_ms: int) -> void:
		_t0 = now_ms
		visible = true

	func _process(_delta: float) -> void:
		if visible:
			if Time.get_ticks_msec() - _t0 > int(FEEL["bite_big_text_ms"]):
				visible = false
			else:
				queue_redraw()

	func _draw() -> void:
		var c := size * 0.5
		var age := float(Time.get_ticks_msec() - _t0)
		var k := clampf(age / float(FEEL["bite_big_text_ms"]), 0.0, 1.0)
		# 全屏波纹（稿 ::before/::after 两层椭圆扩张）
		draw_set_transform(Vector2(c.x, c.y + 34.0), 0.0, Vector2(1.0, 0.22))
		draw_arc(Vector2.ZERO, 120.0 + 160.0 * k, 0, TAU, 56, Color(1, 1, 1, 0.38 * (1.0 - k)), 2.0)
		draw_arc(Vector2.ZERO, 170.0 + 220.0 * k, 0, TAU, 64, Color(1, 1, 1, 0.20 * (1.0 - k)), 2.0)
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		# 红重影（±7,±5）+ 金字主体（稿 b 60px gold + shadow；width=块宽居中，溢出对称）
		var f := UIKit.font_bold()
		var txt := "咬钩了!!"
		draw_string(f, c + Vector2(-7.0, 20.0 + 5.0), txt, HORIZONTAL_ALIGNMENT_CENTER,
				size.x, 58, Color(UIKit.COL_DANGER, 0.30))
		draw_string(f, c + Vector2(7.0, 20.0 - 5.0), txt, HORIZONTAL_ALIGNMENT_CENTER,
				size.x, 58, Color(UIKit.COL_DANGER, 0.30))
		draw_string(f, c + Vector2(2.0, 22.0), txt, HORIZONTAL_ALIGNMENT_CENTER,
				size.x, 58, Color(0, 0, 0, 0.5))
		draw_string(f, c + Vector2(0.0, 20.0), txt, HORIZONTAL_ALIGNMENT_CENTER,
				size.x, 58, UIKit.COL_PRIZE)
		draw_string(f, c + Vector2(0.0, 44.0), "真咬 · 快提竿！", HORIZONTAL_ALIGNMENT_CENTER,
				size.x, 10, Color(1, 1, 1, 0.78 * (1.0 - k * 0.5)))


class FishCard extends Control:
	## 入护鱼卡（稿 .fs-card：白面金框 -2.5° 斜贴 + 稀有度缎带 + 心愿金旗 +
	## 程序化鱼形 + 名/规格/中二文案 + 得分金胶囊；奖励拆分系数不出快照，
	## 只亮总分——§6.4 信息公平口径）
	var fname := ""
	var ftier := ""
	var frarity := "common"
	var fflavor := ""
	var fzone := ""
	var fweight := 0.0
	var fscore := 0
	var fwish := false

	func populate(nm: String, tier: String, rarity: String, flavor: String,
			zone: String, weight: float, score: int, wish: bool) -> void:
		fname = nm
		ftier = tier
		frarity = rarity
		fflavor = flavor
		fzone = zone
		fweight = weight
		fscore = score
		fwish = wish
		queue_redraw()

	func pop_in() -> void:
		visible = true
		pivot_offset = size * 0.5
		scale = Vector2(0.7, 0.7)
		rotation_degrees = -6.0
		var tw := create_tween()
		tw.set_parallel(true)
		tw.tween_property(self, "scale", Vector2.ONE, 0.26) \
				.set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
		tw.tween_property(self, "rotation_degrees", -2.5, 0.26) \
				.set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)

	func _rarity_col() -> Color:
		# HIG 改版 B10：五档统一取 RARITY_COL_HEX（uncommon #34c759 / rare #007aff /
		# legendary #f5c64f 等均经本表落地，不再绕 COL_WIN/COL_ME/COL_PRIZE）
		return Color(RARITY_COL_HEX.get(frarity, RARITY_COL_HEX["common"]))

	func _draw() -> void:
		var r := Rect2(Vector2.ZERO, size)
		var rc := _rarity_col()
		var border_c := UIKit.COL_PRIZE if fwish or frarity == "legendary" else rc
		# 厚度底边 + 投影（稿 0 6px 0 black .24 + shadow-3 + 金晕）
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.24), Color.TRANSPARENT, 16),
				Rect2(r.position + Vector2(0, 6.0), r.size))
		if fwish or frarity == "legendary":
			draw_style_box(UIKit.flat(Color(UIKit.COL_PRIZE, 0.30), Color.TRANSPARENT, 18),
					r.grow(8.0))
		# 本体（稿 surface 面 + 3px 边 + outline）
		draw_style_box(UIKit.flat(UIKit.COL_PANEL, border_c, 16, 3), r)
		draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.28), 17, 1.5), r.grow(1.5))
		# 稀有度缎带（稿 .rz-ribbon 金/稀有度色底深字，顶部居中）
		var rtxt := "%s %s" % [str(RARITY_ZH.get(frarity, frarity)), frarity.to_upper()]
		var rw := UIKit.font_bold().get_string_size(rtxt, HORIZONTAL_ALIGNMENT_LEFT, -1, 11).x + 32.0
		var rib := Rect2(Vector2(size.x * 0.5 - rw * 0.5, -13.0), Vector2(rw, 24.0))
		draw_style_box(UIKit.flat(border_c, Color(0, 0, 0, 0.24), 999, 0),
				Rect2(rib.position + Vector2(0, 3.0), rib.size))
		draw_style_box(UIKit.flat(border_c.lightened(0.1), Color.TRANSPARENT, 999), rib)
		draw_string(UIKit.font_bold(), rib.position + Vector2(16.0, 16.0), rtxt,
				HORIZONTAL_ALIGNMENT_LEFT, -1, 11,
				Color("3a2a10") if frarity == "legendary" or fwish else Color.WHITE)
		# 心愿金旗（稿 .wish-flag 右上转 7°）
		if fwish:
			draw_set_transform(Vector2(size.x - 46.0, 30.0), deg_to_rad(7.0), Vector2.ONE)
			var wf := Rect2(Vector2(-38.0, -10.0), Vector2(76.0, 20.0))
			draw_style_box(UIKit.flat(UIKit.COL_GOLD_DEEP, Color(1, 1, 1, 0.9), 7, 2), wf)
			draw_string(UIKit.font_bold(), Vector2(-34.0, 4.0), "心愿 ×2",
					HORIZONTAL_ALIGNMENT_LEFT, -1, 10, Color.WHITE)
			draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		# 程序化鱼形（稿 .fish-art：aura + 墨色鱼身 + 金鳍 + 白眼）
		var ac := c_center() + Vector2(0, -26.0)
		UIKit.draw_radial_glow(self, ac, 92.0, Color(border_c, 0.20), 8)
		_draw_fish(ac, 1.35)
		# 名 / 规格 / 中二文案
		var f := UIKit.font_bold()
		draw_string(f, Vector2(0, size.y * 0.42 + 4.0), fname,
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 22, UIKit.COL_INK)
		draw_string(UIKit.font(), Vector2(0, size.y * 0.42 + 24.0),
				"%s · %s · %.1f kg" % [fzone, ftier, fweight],
				HORIZONTAL_ALIGNMENT_CENTER, size.x, 11, UIKit.COL_TEXT_2)
		var fl := UIKit.font()
		var lines := _wrap(fflavor, size.x - 40.0, 14)
		var fy := size.y * 0.42 + 48.0
		for ln: String in lines:
			draw_string(fl, Vector2(20.0, fy), ln, HORIZONTAL_ALIGNMENT_CENTER,
					size.x - 40.0, 14, UIKit.COL_HER.darkened(0.30))
			fy += 21.0
		# 得分金胶囊（稿 .fs-duo 终值；拆分系数不出快照不亮）
		var cap_txt := "+%d" % fscore
		var cw := maxf(UIKit.font_bold().get_string_size(cap_txt,
				HORIZONTAL_ALIGNMENT_LEFT, -1, 18).x + 28.0, 62.0)
		var cap := Rect2(Vector2(size.x * 0.5 - cw * 0.5, size.y - 58.0), Vector2(cw, 36.0))
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.28), Color.TRANSPARENT, 11),
				Rect2(cap.position + Vector2(0, 3.0), cap.size))
		draw_style_box(UIKit.flat(UIKit.COL_PRIZE, Color(1, 1, 1, 0.85), 11, 2), cap)
		var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.30), 10, 1)
		hi.border_width_left = 0
		hi.border_width_right = 0
		hi.border_width_bottom = 0
		draw_style_box(hi, cap.grow(-2.0))
		var cap_lab := "得分 · 心愿×2" if fwish else "得分"
		draw_string(UIKit.font(), cap.position + Vector2(0, -4.0), cap_lab,
				HORIZONTAL_ALIGNMENT_CENTER, cap.size.x, 8, UIKit.COL_TEXT_3)
		draw_string(UIKit.font_bold(), cap.position + Vector2(0, cap.size.y * 0.5 + 6.0),
				cap_txt, HORIZONTAL_ALIGNMENT_CENTER, cap.size.x, 18, Color("3a2a10"))

	func c_center() -> Vector2:
		return Vector2(size.x * 0.5, size.y * 0.28)

	func _draw_fish(c: Vector2, k: float) -> void:
		# 墨色鱼身（贝塞尔体近似=椭圆 + 楔尾）+ 金背鳍/腹鳍 + 白眼珠
		draw_set_transform(c + Vector2(6.0 * k, 0.0), deg_to_rad(-6.0),
				Vector2(k, 0.52 * k))
		draw_circle(Vector2.ZERO, 62.0, UIKit.COL_INK)
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		var tail := PackedVector2Array([
			c + Vector2(-58.0 * k, 0.0), c + Vector2(-96.0 * k, -22.0 * k),
			c + Vector2(-84.0 * k, 0.0), c + Vector2(-96.0 * k, 22.0 * k)])
		draw_colored_polygon(tail, UIKit.COL_INK)
		draw_set_transform(c + Vector2(4.0 * k, -26.0 * k), deg_to_rad(-18.0),
				Vector2(k, k))
		draw_colored_polygon(PackedVector2Array([
			Vector2(-18.0, 8.0), Vector2(2.0, -14.0), Vector2(20.0, 6.0)]),
			Color(UIKit.COL_PRIZE_DEEP, 0.9))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		draw_set_transform(c + Vector2(-2.0 * k, 24.0 * k), deg_to_rad(14.0),
				Vector2(k, k))
		draw_colored_polygon(PackedVector2Array([
			Vector2(-14.0, 0.0), Vector2(2.0, 12.0), Vector2(16.0, 0.0)]),
			Color(UIKit.COL_PRIZE_DEEP, 0.8))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
		# HIG 改版：领域色待收编 theme_tokens.fish_*（下一轮）
		draw_circle(c + Vector2(38.0 * k, -6.0 * k), 5.5 * k, Color("f6f3ee"))
		draw_circle(c + Vector2(39.5 * k, -5.5 * k), 2.6 * k, Color("1a1815"))

	func _wrap(text: String, width: float, font_px: int) -> Array:
		var out: Array = []
		var line := ""
		var f := UIKit.font()
		for ch in text:
			if f.get_string_size(line + ch, HORIZONTAL_ALIGNMENT_LEFT, -1, font_px).x > width:
				out.append(line)
				line = ch
			else:
				line += ch
		if line != "":
			out.append(line)
		return out

