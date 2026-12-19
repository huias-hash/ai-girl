class_name FishingSoloHud
extends Control
## 独自垂钓 HUD：顶栏（钱包/鱼拓/鱼护 + 图鉴/物品栏/观景/设置/离桌 = 8 控件）+ 钓场行 + 提示条 + 鱼饵行 + 主按钮。
##
## 可读性（v1 §3）：提示条**不落水面**、有不透明底板（≥0.85）、正文 ≥14px、每条只说一个动作；
## 顶栏与控件一律用 UIKit/LuxButton 现成件，几何全部来自 FishingSoloLayout（零魔数）。
## 批 3（2026-12-17）：① 顶栏 10 → 8 控件 —— 画质档位 + 音量滑条合进「设置」浮层（settings_pop）；
##   ② 「玩法」入口挪进图鉴页头部（solo_dex 的 rules_pressed → 宿主 _open_rules）；
##   ③ 「观景」按钮固定 96 宽（观景↔退出观景 顶栏不位移）；④ 提示条收窄到文本宽+48 居中贴底；
##   ⑤ 免费饵（面团）显示 ×∞。
## 本节点只发信号，不做规则判定；状态文字由宿主按快照 phase 调 set_phase()。

signal action_pressed          # 主按钮：抛竿 / 提竿 / 继续
signal dex_pressed
signal inv_pressed
signal leave_pressed
signal settle_pressed
signal bait_picked(id: String)
signal spot_cycle_pressed
signal view_pressed                 # 「观景」：只留顶栏 + 3D 水面（规范 §3.1-4）

const Data := preload("res://scripts/fishing_solo/solo_data.gd")

## 阶段 → 提示条文案（每条只说一个动作）
const HINT := {
	"idle": "选好鱼饵，点「抛竿」",
	"casting": "抛竿中…",
	"waiting": "等鱼咬钩，别急着提竿",
	"bite_fake": "假咬的小抖动，忍住别点",
	"strike_window": "咬钩了！点画面提竿",
	"tracking": "按住水面任意处加力 · 松手泄力",
	"land": "上鱼了！",
	"card": "选一种处置方式",
	"miss": "这一竿空了，再抛一次",
	"settle": "今天到这儿",
}
const ACTION_TXT := {
	"idle": "抛竿", "casting": "提竿", "waiting": "提竿", "bite_fake": "提竿",
	"strike_window": "提竿", "tracking": "按住加力", "land": "上鱼了", "card": "继续",
	"miss": "继续", "settle": "回大厅",
}

var _coin_lbl: Label
var _points_lbl: Label
var _creel_lbl: Label
var _spot_btn: LuxButton
var _source_pill: PanelContainer
var _source_lbl: Label
var _toast_pill: PanelContainer
var _toast_lbl: Label
var _hint_lbl: Label
var _hint_bar: Panel
var _hint_slot := [510.0, 764.0, 420.0, 52.0]   # 视觉稿 hintbar 槽位（最宽 420，居中）；运行时按文案收窄
var _action_btn: LuxButton
var _side_btn: LuxButton
var _bait_row: HBoxContainer
var _bait_btns := {}
var _toast_left := 0.0
var _phase := "idle"
var _view_only := false
var _top_nodes: Array = []      # 观景模式下要隐藏的 2D 块（顶栏除外）
var _view_btn: LuxButton
var _leave_btn: LuxButton
var _settings_btn: LuxButton
var _top_row: HBoxContainer      # 顶栏控件行（批 3 验收 10：控件清点用）
var _settings_pop: Panel
var _quality_btn: LuxButton
var _vol_slider: HSlider


func build(parent: Control, rects: Dictionary) -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	# 自己进树（toast 计时在 _process 里）；2D 块仍挂在舞台 parent 上，几何全走 RECTS
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	parent.add_child(self)
	_build_topbar(parent, rects)
	_build_spot_row(parent, rects)
	_build_hintbar(parent, rects)
	_build_controls(parent, rects)
	_build_settings(parent, rects)


func _build_topbar(parent: Control, rects: Dictionary) -> void:
	var tb: Array = UIKit.topbar("独自垂钓 · 追带与图鉴", GameIcon.new("lucide:fish", 14, UIKit.COL_HER))
	var top: Panel = tb[0]
	var row: HBoxContainer = tb[1]
	_top_row = row
	UIKit.place(top, rects, "topbar")
	parent.add_child(top)

	var coin: Array = UIKit.coin_pill()
	_coin_lbl = coin[1]
	row.add_child(coin[0])
	var pts: Array = UIKit.pill("鱼拓 0", 13, UIKit.COL_TEXT, UIKit.COL_FILL_4, UIKit.COL_BORDER)
	_points_lbl = pts[1]
	row.add_child(pts[0])
	var creel: Array = UIKit.pill("鱼护 0/8", 13, UIKit.COL_TEXT, UIKit.COL_FILL_4, UIKit.COL_BORDER)
	_creel_lbl = creel[1]
	row.add_child(creel[0])

	# 图标：Lucide ISC SVG（规范 §8-3 修订后允许，GameIcon 作 fallback，颜色只走 UIKit 令牌）
	var b_dex := LuxButton.new("ghost_dark", "图鉴", "", "lucide:book-open", Vector2(0, 26), 12)
	b_dex.pressed.connect(func() -> void:
		Sfx.play("ui_click")
		dex_pressed.emit())
	row.add_child(b_dex)
	var b_inv := LuxButton.new("ghost_dark", "物品栏", "", "lucide:package", Vector2(0, 26), 12)
	b_inv.pressed.connect(func() -> void:
		Sfx.play("ui_click")
		inv_pressed.emit())
	row.add_child(b_inv)
	# 批 3（1.10）：顶栏去掉「玩法」（挪到图鉴页头，见 solo_dex.rules_pressed）与「画质/音量」单独控件（合进设置浮层）
	# 观景：纯文字（规范 §4.1 未给图标，不自造）。批 3（1.10）：固定 96 宽 ——
	# 「观景」↔「退出观景」切换时按钮宽度不变，后面的设置/离桌按钮不位移
	_view_btn = LuxButton.new("ghost_dark", "观景", "", "", Vector2(96, 26), 12)
	_view_btn.pressed.connect(func() -> void:
		Sfx.play("ui_click")
		view_pressed.emit())
	row.add_child(_view_btn)
	# 设置：画质档位 + 音量滑条合进一个浮层（批 3 / 1.10，顶栏 10 → 8 控件）
	_settings_btn = LuxButton.new("ghost_dark", "设置", "", "", Vector2(0, 26), 12)
	_settings_btn.pressed.connect(func() -> void:
		Sfx.play("ui_click")
		_toggle_settings())
	row.add_child(_settings_btn)
	var b_leave := LuxButton.new("ghost_red", "离桌", "", "lucide:x", Vector2(0, 26), 12)
	b_leave.pressed.connect(func() -> void:
		Sfx.play("ui_back")
		leave_pressed.emit())
	row.add_child(b_leave)
	_leave_btn = b_leave
	# 顶栏控件清点（验收 ⑩）：3 pill + 图鉴/物品栏/观景/设置/离桌 = 8（「玩法」移到图鉴页头部，见 solo_dex）


## 设置浮层（批 3 / 1.10）：画质档位循环 + 音量滑条。几何来自视觉稿 settings_pop（320×156，右缘对齐顶栏 1424）。
func _build_settings(parent: Control, rects: Dictionary) -> void:
	_settings_pop = Panel.new()
	_settings_pop.add_theme_stylebox_override("panel", UIKit.panel_sb(false, 14))
	UIKit.place(_settings_pop, rects, "settings_pop")
	_settings_pop.visible = false
	parent.add_child(_settings_pop)
	var m := MarginContainer.new()
	m.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for k in ["margin_left", "margin_right"]:
		m.add_theme_constant_override(k, 18)
	for k in ["margin_top", "margin_bottom"]:
		m.add_theme_constant_override(k, 14)
	_settings_pop.add_child(m)
	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", 10)
	v.alignment = BoxContainer.ALIGNMENT_CENTER     # 320×156 内容区 128 / 内容高 96 → 上下各留 ~30px（+14 margin），视觉居中不顶底
	m.add_child(v)

	var r1 := HBoxContainer.new()
	r1.add_theme_constant_override("separation", 8)
	v.add_child(r1)
	r1.add_child(UIKit.label("画质", 13, Data.COL_SUB, true))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	r1.add_child(sp)
	_quality_btn = LuxButton.new("blue", Quality.label(), "", "", Vector2(100, 32), 13)
	_quality_btn.pressed.connect(func() -> void:
		Sfx.play("ui_click")
		Quality.cycle()
		_quality_btn.set_main(Quality.label()))
	r1.add_child(_quality_btn)
	v.add_child(UIKit.label("点按钮切档：省电 / 标准 / 高清", 11, Data.COL_SUB))

	var r2 := HBoxContainer.new()
	r2.add_theme_constant_override("separation", 10)
	v.add_child(r2)
	var vl := UIKit.label("音量", 13, Data.COL_SUB, true)
	vl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	r2.add_child(vl)
	_vol_slider = HSlider.new()
	_vol_slider.min_value = 0.0
	_vol_slider.max_value = 100.0
	_vol_slider.step = 1.0
	_vol_slider.value = roundf(Sfx.master * 100.0)
	_vol_slider.custom_minimum_size = Vector2(170, 28)
	_vol_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_vol_slider.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	UIKit.theme_slider(_vol_slider)          # 批 3 尾巴：轨道/已填段/圆形把手走 UIKit 令牌，不再是默认灰细条
	_vol_slider.value_changed.connect(func(val: float) -> void:
		Sfx.set_user_volume(val / 100.0)
		if OS.has_feature("web"):
			JavaScriptBridge.eval(
				"try{localStorage.setItem('game_vol',%f)}catch(e){}" % Sfx.master)
		elif OS.has_feature("android"):
			Sfx.persist_volume())
	r2.add_child(_vol_slider)


func _toggle_settings() -> void:
	if _settings_pop == null:
		return
	_settings_pop.visible = not _settings_pop.visible
	if _settings_pop.visible and _quality_btn != null:
		_quality_btn.set_main(Quality.label())


func _build_spot_row(parent: Control, rects: Dictionary) -> void:
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	UIKit.place(row, rects, "spot_row")
	parent.add_child(row)
	var l := UIKit.label("钓场", 13, Data.COL_SUB)
	row.add_child(l)
	_spot_btn = LuxButton.new("ghost_dark", "溪流", "", "", Vector2(120, 26), 12)
	_spot_btn.pressed.connect(func() -> void: spot_cycle_pressed.emit())
	row.add_child(_spot_btn)
	_top_nodes.append(row)

	var src: Array = UIKit.pill("离线演示", 12, Data.COL_SUB,
			UIKit.COL_PANEL, UIKit.COL_BORDER, Vector2(10, 4))
	_source_pill = src[0]
	_source_lbl = src[1]
	UIKit.place(_source_pill, rects, "source_pill")
	parent.add_child(_source_pill)

	var tt: Array = UIKit.pill("", 13, UIKit.COL_TEXT, UIKit.COL_PANEL, UIKit.COL_BORDER,
			Vector2(12, 5))
	_toast_pill = tt[0]
	_toast_lbl = tt[1]
	_toast_pill.visible = false
	UIKit.place(_toast_pill, rects, "toast")
	parent.add_child(_toast_pill)
	_top_nodes.append(_source_pill)
	_top_nodes.append(_toast_pill)


func _build_hintbar(parent: Control, rects: Dictionary) -> void:
	# 批 3（1.7）：提示条保留不透明底板（0.94 ≥ 0.85），但宽度收窄到「文本宽 + 48」并居中贴底 ——
	# 视觉稿 hintbar 只是槽位（[510,764,420,52]，居中，底 816 贴 bait_row 顶 824 上方 8px），
	# 真机宽度由 _fit_hint() 按当前文案实测，绝不再横贯 1400px。
	if rects.has("hintbar"):
		var rr: Array = rects["hintbar"]
		_hint_slot = [float(rr[0]), float(rr[1]), float(rr[2]), float(rr[3])]
	var p := Panel.new()
	# 不透明底板（v1 §3：≥0.85），文字 15px 深色 → 对比度远超 4.5:1
	var sb := UIKit.flat(Color(UIKit.COL_PANEL, 0.94), UIKit.COL_BORDER, 12, 1)
	p.add_theme_stylebox_override("panel", sb)
	p.mouse_filter = Control.MOUSE_FILTER_IGNORE
	UIKit.place(p, rects, "hintbar")
	parent.add_child(p)
	_hint_bar = p
	_top_nodes.append(p)
	_hint_lbl = UIKit.label("", 15, UIKit.COL_TEXT, true)
	_hint_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_hint_lbl.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_hint_lbl.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	p.add_child(_hint_lbl)


## 按当前文案实测宽度收窄提示条（宽度 = 文本宽 + 左右各 24px 内边距，上限 = 视觉稿槽位宽 420），
## 水平居中于槽位、纵向贴槽位底。验收 ⑧：宽 ≤ 内容宽+48 且不横贯全屏。
func _fit_hint() -> void:
	if _hint_bar == null or _hint_lbl == null:
		return
	var f: Font = _hint_lbl.get_theme_font("font")
	var fs := _hint_lbl.get_theme_font_size("font_size")
	var tw := 0.0
	if f != null and _hint_lbl.text != "":
		tw = f.get_string_size(_hint_lbl.text, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x
	var w := clampf(ceilf(tw) + 48.0, 120.0, float(_hint_slot[2]))
	_hint_bar.size = Vector2(w, float(_hint_slot[3]))
	_hint_bar.position = Vector2(float(_hint_slot[0]) + (float(_hint_slot[2]) - w) * 0.5, float(_hint_slot[1]))


func hint_bar_width() -> float:
	return _hint_bar.size.x if _hint_bar != null else 0.0


func _build_controls(parent: Control, rects: Dictionary) -> void:
	_bait_row = HBoxContainer.new()
	_bait_row.add_theme_constant_override("separation", 8)
	UIKit.place(_bait_row, rects, "bait_row")
	parent.add_child(_bait_row)

	_action_btn = LuxButton.new("blue", "抛竿", "", "", Vector2(250, 56), 17)
	_action_btn.set_pad(true)          # 每屏唯一主 CTA
	_action_btn.pressed.connect(func() -> void: action_pressed.emit())
	UIKit.place(_action_btn, rects, "action_btn")
	parent.add_child(_action_btn)

	_side_btn = LuxButton.new("blue", "回码头结算", "", "", Vector2(238, 56), 14)
	_side_btn.pressed.connect(func() -> void: settle_pressed.emit())
	UIKit.place(_side_btn, rects, "side_btn")
	parent.add_child(_side_btn)
	_top_nodes.append(_bait_row)
	_top_nodes.append(_action_btn)
	_top_nodes.append(_side_btn)


## 快照驱动刷新（宿主每次 changed 调）
func apply(snap: Dictionary) -> void:
	var wallet: Dictionary = snap.get("wallet", {})
	_coin_lbl.text = str(int(wallet.get("coins", 0)))
	_points_lbl.text = "鱼拓 %d" % int(wallet.get("points", 0))
	var creel: Dictionary = snap.get("creel", {})
	_creel_lbl.text = "鱼护 %d/%d" % [int(creel.get("used", 0)), int(creel.get("cap", 8))]
	_spot_btn.set_main(str(Data.spot(str(snap.get("spot", "stream"))).get("name", "溪流")))
	_source_pill.visible = str(snap.get("source", "mock")) == "mock"
	_rebuild_baits(snap)
	set_phase(str(snap.get("phase", "idle")))


func _rebuild_baits(snap: Dictionary) -> void:
	for c in _bait_row.get_children():
		c.queue_free()
	_bait_btns.clear()
	var cur := str(snap.get("bait", ""))
	var baits: Array = snap.get("baits", [])
	var shown := 0
	for b in baits:
		var id := str(b["id"])
		# 批 3（1.11）：免费饵（Data.BAITS src=="free"，面团）显示 ×∞ 而不是 ×999/×3
		var free := str(Data.bait(id).get("src", "")) == "free"
		var n := int(b.get("count", 0))
		if n <= 0 and not free:
			continue
		if shown >= 7:          # 一行放不下 12 种：只列拥有的；更多在物品栏
			break
		shown += 1
		var cnt_txt := "∞" if free else str(n)
		var btn := LuxButton.new("blue", "%s ×%s" % [str(b["name"]), cnt_txt],
				"已选" if id == cur else "", "", Vector2(118, 52), 13)
		btn.pressed.connect(_on_bait.bind(id))
		_bait_row.add_child(btn)
		_bait_btns[id] = btn


func _on_bait(id: String) -> void:
	bait_picked.emit(id)


func set_phase(phase: String) -> void:
	_phase = phase
	_hint_lbl.text = str(HINT.get(phase, ""))
	_fit_hint()
	_action_btn.set_main(str(ACTION_TXT.get(phase, "抛竿")))
	_apply_phase_controls()


## 阶段 → 主按钮可见/可用（2026-12-16 实测报告 P0-2）
## · tracking（按住加力）/ land（上鱼演出）期：**直接收起**主按钮 —— 这两阶段的操作在
##   水面/任意位置（按住加力）或根本没操作（1s 演出），留着写着操作名却点不动的按钮就是骗点。
## · card / settle：按钮保留但禁用（卡上已有处置按钮；settle 用「回大厅」走 leave 信号）。
## · 观景模式下主按钮一律不显示（「可见」还要看 _view_only，避免中途阶段切换把按钮又放出来）。
func _apply_phase_controls() -> void:
	var hide_main := _phase == "tracking" or _phase == "land"
	_action_btn.visible = (not _view_only) and not hide_main
	_action_btn.disabled = _phase == "card" or _phase == "settle"
	_side_btn.disabled = _phase == "tracking" or _phase == "card"
	_bait_row.modulate.a = 1.0 if _phase == "idle" else 0.45


func show_toast(text: String) -> void:
	if text == "":
		return
	_toast_lbl.text = text
	_toast_pill.visible = true
	_toast_left = 2.6


## 观景模式（规范 §3.1-4）：只留顶栏与 3D 水面；再按一次恢复。
## tracking 阶段宿主会禁用本入口（避免误触断演出）。
func set_view_only(on: bool) -> void:
	_view_only = on
	for n in _top_nodes:
		if n != null and is_instance_valid(n):
			(n as CanvasItem).visible = not on
	if _settings_pop != null:
		_settings_pop.visible = false        # 进观景：收起设置浮层
	if _view_btn != null:
		_view_btn.set_main("退出观景" if on else "观景")
	# 退出观景时按当前阶段重算主按钮可见性（tracking/land 仍要收着）
	_apply_phase_controls()


func can_toggle_view() -> bool:
	return _phase != "tracking"


func _process(delta: float) -> void:
	if _toast_left > 0.0:
		_toast_left -= delta
		if _toast_left <= 0.0:
			_toast_pill.visible = false
