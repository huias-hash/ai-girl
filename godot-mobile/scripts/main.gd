extends Control
## 手机壳根节点（godot-mobile 独立工程）：主题装配 + 大厅 ⇄ 骰子桌场景切换。
## 仅 720×1280 竖屏；桌面 godot-shell-src/main.gd 保持原样，本文件为手机副本。

const BootArgs := preload("res://scripts/boot_args.gd")

var lobby: Control
var dice_table: Control
var blackjack_table: Control
var cardbattle_table: Control
var match3_table: Control
var pachinko_table: Control
var fishing_table: Control
var _scenes: Array[Control] = []
var _scene_idx := 0


func _ready() -> void:
	var theme_arg := BootArgs.arg("theme", "light")
	var primary_arg := BootArgs.arg("primary", "peach")
	var motion_reduced := BootArgs.arg("motion") == "reduced"
	LuxButton.reduce_motion = motion_reduced
	ThemeTokens.apply(theme_arg, primary_arg)
	UIKit.retoken()
	RenderingServer.set_default_clear_color(UIKit.COL_BG)
	_setup_input_map()
	AvatarView.boot(Net.http_base)
	Net.persona_received.connect(func(card: Dictionary) -> void: AvatarView.apply_persona(card))
	Net.settings_received.connect(func(card: Dictionary) -> void: AvatarView.apply_settings(card))

	_create_scenes()
	show_lobby()

	# 邀约直达牌桌：--game=dice|blackjack|cardbattle|match3 首帧直接进桌（仍会拉快照/自动开局，与手点同路径）
	var game_arg := BootArgs.arg("game", "")
	if game_arg == "dice":
		show_dice()
	elif game_arg == "blackjack":
		show_blackjack()
	elif game_arg == "cardbattle":
		show_cardbattle()
	elif game_arg == "match3":
		show_match3()
	elif game_arg == "pachinko":
		show_pachinko()
	elif game_arg == "fishing":
		show_fishing()


func _create_scenes() -> void:
	lobby = preload("res://scripts/lobby.gd").new()
	dice_table = preload("res://scripts/dice.gd").new()
	blackjack_table = preload("res://scripts/blackjack.gd").new()
	cardbattle_table = preload("res://scripts/cardbattle.gd").new()
	match3_table = preload("res://scripts/match3.gd").new()
	pachinko_table = preload("res://scripts/pachinko.gd").new()
	fishing_table = preload("res://scripts/fishing.gd").new()
	_scenes = [lobby, dice_table, blackjack_table, cardbattle_table, match3_table,
			pachinko_table, fishing_table]
	for child: Control in _scenes:
		child.set_anchors_preset(Control.PRESET_FULL_RECT)
		child.visible = false
		add_child(child)


func _switch_to(target: Control) -> void:
	# 幂等：已在目标场景时重复触发（连点确认/重复邀约直达）不重复 on_enter/订阅/建桌。
	if target.visible:
		return
	for child: Control in _scenes:
		if child == target or not child.visible:
			continue
		child.visible = false
		if child.has_method("on_leave"):
			child.call("on_leave")
	target.visible = true
	target.call("on_enter")


func show_lobby() -> void:
	_scene_idx = 0
	_switch_to(lobby)


func show_dice() -> void:
	_scene_idx = 1
	_switch_to(dice_table)


func show_blackjack() -> void:
	_scene_idx = 2
	_switch_to(blackjack_table)


func show_cardbattle() -> void:
	_scene_idx = 3
	_switch_to(cardbattle_table)


func show_match3() -> void:
	_scene_idx = 4
	_switch_to(match3_table)


func show_pachinko() -> void:
	_scene_idx = 5
	_switch_to(pachinko_table)


func show_fishing() -> void:
	_scene_idx = 6
	_switch_to(fishing_table)


func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), UIKit.COL_BG, true)


func _setup_input_map() -> void:
	_add_key_action("ui_escape_shell", [KEY_ESCAPE])
	_add_key_action("ui_confirm_shell", [KEY_ENTER, KEY_KP_ENTER, KEY_SPACE])
	for i in 5:
		_add_key_action("slot_%d" % (i + 1), [KEY_1 + i])


func _add_key_action(action: String, keys: Array) -> void:
	if not InputMap.has_action(action):
		InputMap.add_action(action)
	for k in keys:
		var ev := InputEventKey.new()
		ev.physical_keycode = k
		InputMap.action_add_event(action, ev)
