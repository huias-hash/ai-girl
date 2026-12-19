class_name BlackjackModals
extends Control
## 模态层（21点牌桌）：放弃二次确认浮层 + 结算横幅盖板 + 残局 StaleGate 横幅。
##
## 只负责"长什么样、点了发什么信号"，不取快照、不发 WS：
##   - abandon_confirmed   确认放弃（宿主上行 game_abandon）
##   - abandon_cancelled   再想想 / 点暗幕关闭
## 结算横幅：演出结束后由宿主调用 `show_settle` 落盖板（见 BlackjackAnim 结算演出）。

signal abandon_confirmed
signal abandon_cancelled

var abandon_overlay: Control = null
var banner_dim: ColorRect
var banner: GradientPanel
var banner_star: Control
var banner_main: Label
var banner_amt: Label
var banner_sub: Label

var _banner_tw: Tween = null
var _banner_pop_tw: Tween = null


func setup(root: Control) -> void:
	_build_banner(root)


# ============================================================
# 结算 / 残局横幅
# ============================================================
## 结算文案映射（宿主与自测共用，避免两处抄表）。
static func settle_copy(outcome: String) -> Dictionary:
	match outcome:
		"player_blackjack":
			return {"main": "黑杰克！", "sub": "3 : 2 赔付 · 她不服气地嘟起嘴"}
		"win":
			return {"main": "你赢了", "sub": "她嘟着嘴，把筹码推了过来"}
		"dealer_bust":
			return {"main": "庄家爆牌", "sub": "她嘟囔着「手气真差」"}
		"push":
			return {"main": "平局", "sub": "押注退还 · 她撇撇嘴：「算你走运」"}
		"player_bust":
			return {"main": "爆了…", "sub": "「就说了让你停牌嘛～」她笑得狡黠"}
		"lose":
			return {"main": "庄家胜", "sub": "「就说了让你停牌嘛～」她笑得狡黠"}
		"dealer_blackjack":
			return {"main": "庄家黑杰克", "sub": "她的 3 : 2 · 下一把讨回来"}
	return {"main": outcome, "sub": ""}


## 落结算盖板：文案 + 金额配色 + 弹入回弹 + 3.2s 自动退场。
func show_settle(outcome: String, delta: int) -> void:
	var copy := settle_copy(outcome)
	_present(copy["main"], copy["sub"], delta, outcome == "player_blackjack")


## 残局 StaleGate：横幅常驻不自动退场，真实快照到达时宿主收掉。
func show_stale(main: String, sub: String, amt: String) -> void:
	_kill_tweens()
	banner_main.text = main
	banner_amt.text = amt
	banner_sub.text = sub
	banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
	banner.set_border(UIKit.COL_BORDER)
	banner_amt.add_theme_color_override("font_color", UIKit.COL_TEXT)
	banner_star.visible = false
	banner.scale = Vector2.ONE
	banner.visible = true
	banner_dim.visible = true


func hide_settle() -> void:
	_kill_tweens()
	banner.visible = false
	banner_dim.visible = false


func _present(main: String, sub: String, delta: int, gold_back: bool) -> void:
	banner_main.text = main
	banner_amt.text = ("+%d" % delta) if delta >= 0 else str(delta)
	banner_sub.text = sub
	banner.set_stops([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]])
	banner.set_border(UIKit.COL_PRIZE_DEEP if delta > 0 else UIKit.COL_BORDER)
	if delta > 0:
		banner_amt.add_theme_color_override("font_color", UIKit.COL_PRIZE)
		Sfx.play("win")
	elif delta < 0:
		banner_amt.add_theme_color_override("font_color", UIKit.COL_LOSE)
		Sfx.play("lose")
	else:
		banner_amt.add_theme_color_override("font_color", UIKit.COL_PUSH)
		Sfx.play("push")
	banner_star.visible = delta > 0
	banner.visible = true
	banner_dim.visible = true
	await get_tree().process_frame
	banner.pivot_offset = banner.size / 2.0
	banner.scale = Vector2(0.6, 0.6)
	if _banner_pop_tw != null and _banner_pop_tw.is_valid():
		_banner_pop_tw.kill()
	_banner_pop_tw = create_tween()
	if gold_back:
		# 自然黑杰克 3:2 赔付：reward 级回弹（.42 BACK）
		_banner_pop_tw.tween_property(banner, "scale", Vector2.ONE, 0.42) \
				.set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	else:
		# 信息性结算：emphasis 级 .34 EXPO OUT，无过冲
		_banner_pop_tw.tween_property(banner, "scale", Vector2.ONE, 0.34) \
				.set_trans(Tween.TRANS_EXPO).set_ease(Tween.EASE_OUT)
	_banner_tw = create_tween()
	_banner_tw.tween_interval(3.2)
	_banner_tw.tween_callback(hide_settle)


func _kill_tweens() -> void:
	if _banner_tw != null:
		_banner_tw.kill()
		_banner_tw = null
	if _banner_pop_tw != null and _banner_pop_tw.is_valid():
		_banner_pop_tw.kill()
		_banner_pop_tw = null


# ============================================================
# 放弃二次确认
# ============================================================
func open_abandon() -> void:
	if abandon_overlay != null and is_instance_valid(abandon_overlay):
		return
	var ov := Control.new()
	ov.set_anchors_preset(Control.PRESET_FULL_RECT)
	ov.mouse_filter = Control.MOUSE_FILTER_STOP
	abandon_overlay = ov
	add_child(ov)

	var dim := ColorRect.new()
	dim.set_anchors_preset(Control.PRESET_FULL_RECT)
	dim.color = Color(0, 0, 0, 0.40)
	dim.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed:
			close_abandon())
	ov.add_child(dim)

	var panel := Panel.new()
	panel.set_anchors_preset(Control.PRESET_CENTER)
	panel.grow_horizontal = Control.GROW_DIRECTION_BOTH
	panel.grow_vertical = Control.GROW_DIRECTION_BOTH
	panel.offset_left = -220
	panel.offset_right = 220
	panel.offset_top = -110
	panel.offset_bottom = 110
	panel.add_theme_stylebox_override("panel",
			UIKit.flat(UIKit.COL_MAT_SHEET, UIKit.COL_SEPARATOR, 20, 1))
	ov.add_child(panel)

	var v := VBoxContainer.new()
	v.set_anchors_preset(Control.PRESET_FULL_RECT)
	v.offset_left = 24
	v.offset_right = -24
	v.offset_top = 20
	v.offset_bottom = -20
	v.add_theme_constant_override("separation", 14)
	panel.add_child(v)
	v.add_child(UIKit.label("放弃本局？", 17, UIKit.COL_TEXT, true))
	v.add_child(UIKit.label("押注将退还，当前对局终止。此操作不可撤销。", 13, UIKit.COL_TEXT_2))
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_END
	row.add_theme_constant_override("separation", 12)
	v.add_child(row)
	var cancel := LuxButton.new("ghost_dark", "再想想", "", "", Vector2(132, 44), 14)
	cancel.pressed.connect(func() -> void:
		close_abandon()
		abandon_cancelled.emit())
	row.add_child(cancel)
	var confirm := LuxButton.new("danger", "确认放弃", "", "", Vector2(132, 44), 14)
	confirm.pressed.connect(func() -> void:
		close_abandon()
		abandon_confirmed.emit())
	row.add_child(confirm)
	cancel.grab_focus()


func close_abandon() -> void:
	if abandon_overlay != null and is_instance_valid(abandon_overlay):
		abandon_overlay.queue_free()
	abandon_overlay = null


func is_abandon_open() -> bool:
	return abandon_overlay != null and is_instance_valid(abandon_overlay)


# ============================================================
# 内部
# ============================================================
func _build_banner(root: Control) -> void:
	# 半透明遮罩：盖板出现时把手牌 / 毡面整体压暗（桌面版口径）。
	banner_dim = ColorRect.new()
	banner_dim.set_anchors_preset(Control.PRESET_FULL_RECT)
	banner_dim.color = Color(0.04, 0.07, 0.05, 0.55)
	banner_dim.mouse_filter = Control.MOUSE_FILTER_STOP
	banner_dim.visible = false
	root.add_child(banner_dim)
	# 遮罩压在毡面/手牌之上、HUD 与操作钮之下：结算时按钮不被暗幕洗色，盖板仍置顶。
	# stage 子序：0 _shake_root / 1 board(毡面) / 2 topbar / 3 chatline / 4 action_bar。
	root.move_child(banner_dim, 2)

	banner = GradientPanel.new([[0.0, UIKit.COL_PANEL], [1.0, UIKit.COL_PANEL]],
			22, Vector2(40, 30), UIKit.COL_PRIZE_DEEP, 3)
	banner.set_anchors_preset(Control.PRESET_CENTER)
	banner.grow_horizontal = Control.GROW_DIRECTION_BOTH
	banner.grow_vertical = Control.GROW_DIRECTION_BOTH
	banner.offset_left = -260
	banner.offset_right = 260
	banner.offset_top = -110
	banner.offset_bottom = 110
	banner.visible = false
	root.add_child(banner)

	var v := VBoxContainer.new()
	v.alignment = BoxContainer.ALIGNMENT_CENTER
	banner.add_child(v)
	var row := HBoxContainer.new()
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", 10)
	v.add_child(row)
	banner_star = GameIcon.new("star", 19)
	row.add_child(banner_star)
	banner_main = UIKit.label("你赢了", 22, UIKit.COL_TEXT, true)
	row.add_child(banner_main)
	banner_amt = UIKit.label("+0", 26, UIKit.COL_WIN, true)
	row.add_child(banner_amt)
	banner_sub = UIKit.label("", 12, UIKit.COL_TEXT_2)
	banner_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	v.add_child(banner_sub)
