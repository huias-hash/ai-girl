extends Control
## 骰子对决（G7）—— 手机端场景宿主。逻辑权威在后端 games/dice.py（payload 契约 G7 §5.4/§5.6）。
##
## 本文件只做三件事：状态机编排 / WS 收发 / 各模块接线。表现与交互全部下沉到模块：
##   scripts/dice/dice_assets.gd      素材三级探测与取图（真 3D 骰子贴图）
##   scripts/dice/dice_roll_fx.gd     掷骰演出（六颗错开起播、红骰最后落）
##   scripts/dice/dice_board.gd       盘面自绘 + 运行时几何 + 火花/濒危/倍率横幅
##   scripts/dice/dice_drag.gd        拖拽状态机（鼠标 + 触摸双路去重）
##   scripts/dice/dice_nudge_popup.gd 拨骰弹窗（重投 / 翻转）
##   scripts/dice/dice_hud.gd         顶栏 / 她的身份卡 / 行动区 / 聊天条 / 记录抽屉
##   scripts/dice/dice_modals.gd      下注盖板 / 终局盖板 / 提示条
##   scripts/layout/dice_layout.gd    视觉稿提取的几何常量（手机竖屏一套表）
##
## 等比 Stage：手机壳硬锁竖屏 720×1280，scale = min(w/dw, h/dh)，
## 整幅居中，背景整幅铺；无横屏分支。
## 信息公平：phase ∈ {rolling, placing} 时 hers.dice/atk/def/art 恒为 null，绝不画出她已摆好的假象。

const LAY := preload("res://scripts/layout/dice_layout.gd")
const Board := preload("res://scripts/dice/dice_board.gd")
const RollFx := preload("res://scripts/dice/dice_roll_fx.gd")
const Drag := preload("res://scripts/dice/dice_drag.gd")
const NudgePopup := preload("res://scripts/dice/dice_nudge_popup.gd")
const Hud := preload("res://scripts/dice/dice_hud.gd")
const Modals := preload("res://scripts/dice/dice_modals.gd")

const PHASE_TXT := {
	"betting": "等待下注", "rolling": "她暗摆中", "placing": "布阵中",
	"reveal": "翻开", "settled": "结算", "abandoned": "已弃局",
}
const SLOT_KEYS := ["atk", "def", "art"]

var snap: Dictionary = {}
var busy := false
var _entered := false
var _auto_start_pending := true
var _landscape := false
var _rects: Dictionary = {}
var _design := Vector2(720, 1280)

# 本地摆法（手牌骰子下标 → 槽）；后端权威以快照为准
var _local_slots := {"atk": [], "def": [], "art": []}
var _last_round := -1
var _cont_sent := false
var _bed_rot := 0
var _prev_mult := 1
var _was_edge := false
var _balance_at_placing := -1
var _rope_tw: Tween = null
var _shake_tw: Tween = null
var _fx_tw: Tween = null

# 模块
var board: Board
var roll_fx: RollFx
var drag: Drag
var nudge_popup: NudgePopup
var nudge_mask: ColorRect
var hud: Hud
var modals: Modals
var _stage: Control
var _shake_root: Control
var rules_overlay: Control = null
var abandon_armed := false
var bgm: AudioStreamPlayer


# ============================================================
# 冒烟 harness / 旧调用点兼容别名（不新增业务含义）
# ============================================================
var her_card: IdCard:
	get:
		return hud.her_card if hud != null else null
var btn_ready: LuxButton:
	get:
		return hud.btn_ready if hud != null else null
var records_drawer: RecordsDrawer:
	get:
		return hud.records_drawer if hud != null else null
var balance_label: Label:
	get:
		return hud.balance_label if hud != null else null
var bet_amount: int:
	get:
		return modals.bet_amount if modals != null else 0
var _bet_chips: Array:
	get:
		return modals.bet_chips if modals != null else []


# ============================================================
# 装配
# ============================================================
func _ready() -> void:
	add_child(NightSky.new())
	_resolve_design()
	_build_stage()
	_build_modules()
	_build_bgm()
	get_viewport().size_changed.connect(_on_resize)


func _resolve_design() -> void:
	# 手机壳硬锁竖屏：不按视口比例判断横屏，画板只取竖屏表。
	_rects = LAY.pick(false)
	var end := UIKit.rect(_rects, "chatline").end
	_design = Vector2(end.x, end.y)


func _build_stage() -> void:
	var stage := Control.new()
	stage.name = "Stage"
	stage.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stage.size = _design
	add_child(stage)
	_stage = stage
	_apply_stage_scale()
	var felt := FeltTable.new("")
	UIKit.place(felt, _rects, "table")
	stage.add_child(felt)
	_shake_root = Control.new()
	_shake_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	_shake_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stage.add_child(_shake_root)


func _build_modules() -> void:
	board = Board.new()
	board.set_anchors_preset(Control.PRESET_FULL_RECT)
	board.setup(_rects, _landscape)
	board.input_press.connect(_on_board_press)
	board.input_move.connect(_on_board_move)
	board.input_release.connect(_on_board_release)
	_shake_root.add_child(board)

	roll_fx = RollFx.new()
	roll_fx.set_anchors_preset(Control.PRESET_FULL_RECT)
	roll_fx.mouse_filter = Control.MOUSE_FILTER_IGNORE
	roll_fx.z_index = 8
	roll_fx.die_landed.connect(_on_die_landed)
	roll_fx.roll_finished.connect(_on_roll_finished)
	_shake_root.add_child(roll_fx)

	hud = Hud.new()
	hud.build_shaking(_shake_root, _rects)
	hud.build_static(_stage, _rects)
	hud.build_records(self)
	hud.rules_pressed.connect(_toggle_rules)
	hud.records_pressed.connect(_toggle_records)
	hud.abandon_pressed.connect(_on_abandon_pressed)
	hud.leave_pressed.connect(_go_lobby)
	hud.ready_pressed.connect(_on_ready)
	hud.chat_submitted.connect(_send_chat_text)

	modals = Modals.new()
	_shake_root.add_child(modals)
	modals.setup(_rects)
	modals.chip_picked.connect(_on_chip)
	modals.bet_confirmed.connect(_on_confirm_bet)
	modals.again_pressed.connect(func() -> void: Net.send("game_start", {"game_type": "dice"}))
	modals.lobby_pressed.connect(_go_lobby)

	nudge_popup = NudgePopup.new()
	add_child(nudge_popup)
	nudge_popup.nudged.connect(_on_nudge)

	# 拨骰弹窗遮罩：点遮罩外部关闭弹窗（点弹窗内部不关）；与弹窗同开同收。
	nudge_mask = ColorRect.new()
	nudge_mask.set_anchors_preset(Control.PRESET_FULL_RECT)
	nudge_mask.color = Color(0, 0, 0, 0.35)
	nudge_mask.mouse_filter = Control.MOUSE_FILTER_STOP
	nudge_mask.visible = false
	nudge_mask.z_index = 9
	add_child(nudge_mask)
	nudge_mask.gui_input.connect(_on_mask_input)

	drag = Drag.new()


func _apply_stage_scale() -> void:
	var vp := get_viewport_rect().size
	var sc := minf(vp.x / _design.x, vp.y / _design.y)
	_stage.scale = Vector2(sc, sc)
	_stage.position = (vp - _design * sc) * 0.5


func _on_resize() -> void:
	_apply_stage_scale()


func _build_bgm() -> void:
	bgm = AudioStreamPlayer.new()
	var path := "res://bgm/dice_bgm.ogg"
	if ResourceLoader.exists(path):
		var stream: AudioStream = load(path)
		if stream != null and (stream is AudioStreamMP3 or stream is AudioStreamOggVorbis):
			stream.loop = true
		bgm.stream = stream
	bgm.volume_db = -12.0
	add_child(bgm)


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


func on_leave() -> void:
	_disarm_abandon()
	hud.chat_stack.stop_typing()
	_close_nudge()
	roll_fx.cancel()
	board.conceal_mine = false
	if bgm != null and bgm.stream != null:
		bgm.stop()


func _go_lobby() -> void:
	get_parent().call("show_lobby")


func _on_persona(_card: Dictionary) -> void:
	hud.set_her_name()


func _process(delta: float) -> void:
	board.tick(delta)


# ============================================================
# 快照 → 界面
# ============================================================
func _on_state(s: Dictionary) -> void:
	if s.is_empty():
		return
	var gt := str(s.get("game_type", ""))
	if gt != "" and gt != "dice":
		_show_stale_gate(s)
		return
	var prev: Dictionary = snap
	snap = _normalize_snapshot(s)
	busy = false

	hud.set_balance(_fmt_num(s.get("balance", 0)))
	board.set_snapshot(s)

	if not s.has("phase"):
		if _auto_start_pending:
			_auto_start_pending = false
			Net.send("game_start", {"game_type": "dice"})
		return
	_auto_start_pending = false

	var phase := str(s.get("phase", ""))
	var new_session := _int_or(prev.get("session_id"), -1) != _int_or(s.get("session_id"), -1)
	if phase == "betting" or new_session:
		hud.chat_stack.clear()
		_cont_sent = false
		modals.reset_bet()
		roll_fx.cancel()
		board.conceal_mine = false
	# 新一轮（rolling/placing）：重置翻开阶段、火花与续行标记。
	# _cont_sent 跨回合必须重置——上一回合 reveal 发过 cont 后标记恒真，
	# 若不在新一轮清掉，第 2 回合 reveal 的续行定时器会被守卫挡掉（§5.6 第 12 条）。
	var new_round := false
	if phase in ["rolling", "placing"]:
		board.reveal_stage = 0
		board.clear_fx()
		_cont_sent = false
		var rno := _int_or(s.get("round_no"), 1)
		if rno != _last_round:
			new_round = true
			_last_round = rno
			for k: String in SLOT_KEYS:
				var arr: Variant = _mine().get(k, [])
				_local_slots[k] = _norm_int_array(arr)
			board.set_local_slots(_local_slots)
		elif phase == "placing":
			# 非新一轮：以后端回传的槽位为准回写本地摆法（落槽成功即时从手牌移除；
			# 被后端判回退的骰也回到手牌，避免手牌层与后端真值分叉）。
			for k: String in SLOT_KEYS:
				var arr: Variant = _mine().get(k, [])
				if arr is Array:
					_local_slots[k] = _norm_int_array(arr)
			board.set_local_slots(_local_slots)

	_apply_hud(s)
	_refresh_controls(s)

	# 濒危（|rope|≥8）：进入边缘区播一次低频心跳
	var new_rope := _int_or(s.get("rope"), 0)
	var old_rope := _int_or(prev.get("rope"), 0) if not prev.is_empty() else 0
	var edge_now: bool = abs(new_rope) >= 8
	if edge_now and not _was_edge:
		Sfx.play("dc_thud_%d" % (1 + (randi() % 6)))
	_was_edge = edge_now
	# 推线：标记沿绳缓动（阻尼过冲）；位移超过一格时逐格叠低频棘轮
	var moved: int = abs(new_rope - old_rope)
	for k in range(1, moved):
		Sfx.play("dc_thud_%d" % (1 + (randi() % 6)))
	if _rope_tw != null:
		_rope_tw.kill()
	board.anim_rope = float(old_rope)
	_rope_tw = create_tween()
	_rope_tw.tween_property(board, "anim_rope", float(new_rope), 0.35) \
		.set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	# 倍率跳档（1→2 / 2→3）：横幅大字 + 轻微震屏
	var new_mult := _int_or(s.get("mult"), 1)
	if new_mult > _prev_mult:
		board.mult_banner = 1.0
		_shake(4.0)
	_prev_mult = new_mult

	# 掷骰演出：整轮新掷（六颗） vs 本回合拨骰改的那一颗
	if phase in ["rolling", "placing"]:
		if new_round:
			_play_round_roll()
		elif phase == "placing":
			_play_nudge_rolls(prev)

	if phase == "placing":
		_balance_at_placing = _int_or(s.get("balance"), 0)

	match phase:
		"rolling":
			hud.chat_stack.show_typing()
			_play_roll_bed()
		"placing":
			hud.chat_stack.stop_typing()
		"reveal":
			hud.chat_stack.stop_typing()
			_play_reveal(true)
		"settled":
			hud.chat_stack.stop_typing()
			_play_reveal(false)
		"abandoned":
			hud.chat_stack.stop_typing()


func _apply_hud(s: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	hud.set_phase_badge(PHASE_TXT.get(phase, phase))
	var her := _hers()
	var red := _red()
	hud.set_her_state("行动点 %d · 拨骰剩 %d 颗" % [
		_int_or(red.get("mine"), 1), _int_or(her.get("nudges_left"), 0)])
	hud.reroll_lbl.text = "拨骰 · 剩 %d/%d" % [_int_or(_mine().get("nudges_left"), 0), Hud.NUDGE_MAX]


func _refresh_controls(s: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	modals.set_bet_visible(phase == "betting")
	if phase != "settled":
		modals.hide_settle()
	hud.set_ready_enabled(phase == "placing")
	hud.set_abandon_visible(phase in ["rolling", "placing", "reveal"])
	if phase == "abandoned":
		modals.set_hint("已弃局 · 押注已退还")
	elif phase != "betting":
		modals.set_hint("")


# ============================================================
# 掷骰演出
# ============================================================

## 整轮新掷：五白 + 一红错开起播，落定后扫向手牌区并淡出，随后盘面接手。
func _play_round_roll() -> void:
	var dice: Variant = _mine().get("dice", [])
	if not (dice is Array) or (dice as Array).is_empty():
		return
	var values: Array = []
	for v: Variant in dice:
		values.append(int(v))
	values.append(_int_or(_red().get("mine"), 1))
	board.conceal_mine = true
	roll_fx.modulate = Color.WHITE
	roll_fx.position = Vector2.ZERO
	roll_fx.play_roll(values, {"area": _throw_area(), "red_last": true, "face": "ivory"})
	_play_roll_bed()


## 掷骰落点区：她方槽框与中线带之间的空毡面（几何由视觉稿块推算，不手写坐标）。
func _throw_area() -> Rect2:
	var her := UIKit.rect(_rects, "slots_her")
	var band := UIKit.rect(_rects, "center_band")
	var x0 := her.end.x + 18.0
	var x1 := band.position.x - 18.0
	if x1 - x0 < 120.0:
		var t := UIKit.rect(_rects, "table")
		return Rect2(t.position.x + t.size.x * 0.25, t.position.y + t.size.y * 0.2,
				t.size.x * 0.5, t.size.y * 0.5)
	return Rect2(x0, her.position.y - 30.0, x1 - x0, her.size.y + 190.0)


## 拨骰（重投 / 翻转）后：逐颗播单骰翻滚，落在该骰当前位置。
func _play_nudge_rolls(prev: Dictionary) -> void:
	var old_dice: Variant = prev.get("mine", {}).get("dice", []) if prev.get("mine") is Dictionary else []
	var new_dice: Variant = _mine().get("dice", [])
	if not (old_dice is Array) or not (new_dice is Array):
		return
	if (old_dice as Array).size() != (new_dice as Array).size():
		return
	var n := 0
	for i: int in (new_dice as Array).size():
		if int(old_dice[i]) == int(new_dice[i]):
			continue
		var anchor := board.die_anchor_rect(i)
		if anchor.size.x <= 0.0:
			continue
		var delay := 0.12 * float(n)
		n += 1
		get_tree().create_timer(delay).timeout.connect(func() -> void:
			roll_fx.modulate = Color.WHITE
			roll_fx.position = Vector2.ZERO
			roll_fx.play_roll([int(new_dice[i])], {
				"area": anchor.grow(4.0), "size": anchor.size.x, "face": "ivory"})
			Sfx.play("dc_bed_%02d" % (1 + (randi() % 29))))


func _on_die_landed(_idx: int, _value: int, is_red: bool, _pos: Vector2) -> void:
	# 落定层：每颗落定各一条短音；红骰落定加重
	if is_red:
		Sfx.play("dc_thud_%d" % (1 + (randi() % 6)))
	else:
		Sfx.play("dc_settle_%d" % (1 + (randi() % 4)))


func _on_roll_finished() -> void:
	if _fx_tw != null:
		_fx_tw.kill()
	var to_hand := board.hand_rect().get_center() - _throw_area().get_center()
	_fx_tw = create_tween()
	_fx_tw.tween_interval(0.22)
	_fx_tw.tween_property(roll_fx, "modulate", Color(1, 1, 1, 0), 0.22)
	_fx_tw.parallel().tween_property(roll_fx, "position", to_hand * 0.55, 0.22) \
		.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_IN)
	_fx_tw.tween_callback(func() -> void:
		roll_fx.cancel()
		roll_fx.modulate = Color.WHITE
		roll_fx.position = Vector2.ZERO
		board.conceal_mine = false
		board.queue_redraw())


func _play_roll_bed() -> void:
	_bed_rot = (_bed_rot % 29) + 1
	Sfx.play("dc_bed_%02d" % _bed_rot)


# ============================================================
# 翻开 / 终局
# ============================================================

## 翻开演出：攻→防→术逐槽翻开（各 70ms），全翻完再发 cont（§5.6 第 2 条）。
## 终局（settled）无独立 reveal 推送，同样走这条演出，播完再落终局盖板。
func _play_reveal(send_cont: bool) -> void:
	Sfx.play("dc_thud_%d" % (1 + (randi() % 6)))
	board.reveal_stage = 0
	if send_cont:
		_cont_sent = false
	var delays := [0.07, 0.14, 0.21]
	for i in delays.size():
		var st := i + 1
		get_tree().create_timer(delays[i]).timeout.connect(func() -> void:
			board.reveal_stage = st
			board.spawn_slot_fx(SLOT_KEYS[st - 1]))
	if send_cont:
		get_tree().create_timer(0.30).timeout.connect(func() -> void:
			if _cont_sent:
				return
			_cont_sent = true
			Net.send("game_action", {"action": "cont"}))
	else:
		get_tree().create_timer(0.42).timeout.connect(func() -> void:
			if str(snap.get("phase", "")) == "settled":
				_show_final(snap))


func _show_final(s: Dictionary) -> void:
	var oc := str(s.get("outcome", ""))
	var main := "平局 · 押注退还"
	match oc:
		"win":
			main = "你赢了！"
			Sfx.play("win")
		"lose":
			main = "你输了…"
			Sfx.play("lose")
		_:
			Sfx.play("push")
	var sub := "回合 %d · 中线 %+d" % [_int_or(s.get("round_no"), 1), _int_or(s.get("rope"), 0)]
	# 派彩不在 state_payload（结算 event_payload 不广播），用布阵期余额差推净变动
	if _balance_at_placing >= 0:
		var delta := _int_or(s.get("balance"), 0) - _balance_at_placing
		if delta != 0:
			sub += " · 净变动 %+d" % delta
	modals.show_settle(main, sub)


# ============================================================
# 动作上行
# ============================================================
func _on_chip(v: int, _chip = null) -> void:
	modals.pick_chip(v)
	Sfx.play("chip")


func _on_confirm_bet() -> void:
	if busy:
		return
	if modals.bet_amount <= 0:
		return
	busy = true
	Net.send("game_bet", {"amount": modals.bet_amount})


func _on_ready() -> void:
	if busy:
		return
	# 先把本地摆法整包上传（place），再就绪（ready → reveal 展示窗）
	Net.send("game_action", {"action": "place", "params": {
		"atk": _local_slots["atk"], "def": _local_slots["def"], "art": _local_slots["art"]}})
	Net.send("game_action", {"action": "ready"})
	Sfx.play("dc_settle_%d" % (1 + (randi() % 4)))


func _on_nudge(kind: String, idx: int) -> void:
	if busy:
		return
	_close_nudge()
	Net.send("game_action", {"action": "nudge", "params": {"kind": kind, "idx": idx}})
	Sfx.play("dc_settle_%d" % (1 + (randi() % 4)))


## 关闭拨骰弹窗连同遮罩（点遮罩 / 返回键 / 选完动作都走这一条）。
func _close_nudge() -> void:
	nudge_popup.close()
	if nudge_mask != null:
		nudge_mask.visible = false


func _on_mask_input(ev: InputEvent) -> void:
	if ev is InputEventMouseButton and ev.pressed:
		_close_nudge()


func _unhandled_input(event: InputEvent) -> void:
	# 返回键 / Esc：弹窗开着时优先关弹窗，不把返回事件再往下漏。
	if nudge_popup.is_open() and (event.is_action_pressed("ui_escape_shell")
			or event.is_action_pressed("ui_cancel")):
		_close_nudge()
		get_viewport().set_input_as_handled()


func _send_chat_text(t: String) -> void:
	if t.strip_edges().is_empty():
		return
	hud.chat_stack.push(t, "me")
	hud.chat_stack.show_typing()
	Net.send("chat", {"message": t, "scope": "game"})


# ---- 信号回包 ----
func _on_comment(payload: Dictionary) -> void:
	var text := str(payload.get("text", ""))
	if text.is_empty():
		return
	hud.chat_stack.push(text, "her", true)


func _on_system(text: String) -> void:
	if text.is_empty():
		return
	modals.flash_hint(text, 5.0)


func _on_error(payload: Dictionary) -> void:
	busy = false
	hud.chat_stack.stop_typing()
	modals.set_hint("出错了：%s" % str(payload.get("message", "未知错误")))


func _on_chat_ack(_payload: Dictionary) -> void:
	pass


func _on_chat_chunk(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	if str(payload.get("text", "")).is_empty():
		return
	hud.chat_stack.show_typing()


func _on_chat_done(payload: Dictionary) -> void:
	if str(payload.get("scope", "")) != "game":
		return
	var full := str(payload.get("full_text", ""))
	hud.chat_send.disabled = false
	if not full.strip_edges().is_empty():
		hud.chat_stack.push(full, "her")
	else:
		hud.chat_stack.stop_typing()


func _on_game_messages(payload: Dictionary) -> void:
	hud.records_drawer.on_messages(payload)


func _toggle_records() -> void:
	hud.records_drawer.toggle(_int_or(snap.get("session_id"), 0))


func _toggle_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return
	rules_overlay = RulesOverlay.new("dice")
	add_child(rules_overlay)


func _show_stale_gate(s: Dictionary) -> void:
	snap = {}
	busy = false
	board.set_snapshot({})
	modals.set_hint("%s —— %s" % [StaleGate.describe(s), StaleGate.hint()])
	hud.set_abandon_visible(true)


func _on_abandon_pressed() -> void:
	if not abandon_armed:
		abandon_armed = true
		hud.set_abandon_armed(true)
		modals.set_hint("放弃 = 退还押注 · 再点一次确认")
		var tw := create_tween()
		tw.tween_interval(4.0)
		tw.tween_callback(_disarm_abandon)
		return
	_disarm_abandon()
	busy = true
	Net.send("game_abandon", {})


func _disarm_abandon() -> void:
	if hud != null:
		hud.set_abandon_armed(false)
	abandon_armed = false


# ============================================================
# 盘面输入（拖拽 / 点选摆骰；鼠标 + 触摸同层）
# ============================================================
func _on_board_press(pos: Vector2, source: String) -> void:
	if str(snap.get("phase", "")) != "placing":
		return
	# 掷骰演出期间我的骰子还没落位（盘面暂不画），此时不接受拖拽
	if board.conceal_mine or roll_fx.is_rolling():
		return
	if drag.begin(pos, source, board.hit_hand_die(pos)):
		board.set_drag(drag.idx, drag.pos, drag.hover_slot)


func _on_board_move(pos: Vector2) -> void:
	if not drag.active():
		return
	drag.move(pos, board.nearest_slot(pos, Drag.SNAP_RADIUS))
	board.set_drag(drag.idx, drag.pos, drag.hover_slot)


func _on_board_release(pos: Vector2, _source: String) -> void:
	if not drag.active():
		return
	# 抬起不按来源拦截：任一路抬指都能结束当前拖拽，避免合成事件漏抬卡死（§5.6 第 13 条）
	var r := drag.end(pos, board.hit_slot(pos))
	board.clear_drag()
	match str(r.get("kind", "none")):
		"tap":
			# 短按未拖动 = 点选该骰 → 拨骰弹窗（重投 / 翻转）
			nudge_popup.open(int(r.get("idx", -1)), pos)
			nudge_mask.visible = true
		"drop":
			var slot := str(r.get("slot", ""))
			var idx := int(r.get("idx", -1))
			if slot != "":
				var chk := _slot_capacity(slot, idx)
				if chk["ok"]:
					_try_assign(idx, slot)
				else:
					# 预算不足 / 术槽已满：前端显式拒绝 + 提示条，不等后端回退
					modals.flash_hint(str(chk["reason"]), 2.0)
					Sfx.play("dc_settle_%d" % (1 + (randi() % 4)))
			else:
				Sfx.play("dc_settle_%d" % (1 + (randi() % 4)))


## 前端容量守卫（后端权威；这里只做提前拦截，避免非法落点回弹）。
## 行动点预算 = 我的红骰点数，每落一颗耗 1 点；术槽最多 1 颗（对齐 dice.py ART_MAX / budget）。
## 把同一颗从旧槽挪到新槽时，净消耗不变：投影用量 = 已落槽数 - 该颗已占槽 + 1。
## 返回 {ok: bool, reason: String}。
func _slot_capacity(key: String, idx: int = -1) -> Dictionary:
	var red := _int_or(_red().get("mine"), 1)
	var used := 0
	var already := false
	for k: String in SLOT_KEYS:
		var arr: Array = _local_slots[k]
		used += arr.size()
		if idx >= 0 and arr.has(idx):
			already = true
	var projected := used - (1 if already else 0) + 1
	if key == "art" and _local_slots["art"].size() >= 1:
		return {"ok": false, "reason": "术槽最多放 1 颗"}
	if projected > red:
		return {"ok": false, "reason": "行动点不足，无法再落骰"}
	return {"ok": true, "reason": ""}


func _try_assign(idx: int, slot: String) -> void:
	if idx < 0:
		return
	# 本地摆法：先从所有槽移除，再放入目标槽（同一颗只占一个槽）
	for k: String in SLOT_KEYS:
		if _local_slots[k].has(idx):
			_local_slots[k].erase(idx)
	if slot != "":
		_local_slots[slot].append(idx)
	board.set_local_slots(_local_slots)
	# 上传整包摆法（后端校验行动点预算与术槽上限）
	Net.send("game_action", {"action": "place", "params": {
		"atk": _local_slots["atk"], "def": _local_slots["def"], "art": _local_slots["art"]}})
	Sfx.play("dc_settle_%d" % (1 + (randi() % 4)))


# ============================================================
# 取数小工具
# ============================================================
func _mine() -> Dictionary:
	return snap.get("mine", {}) if snap.get("mine") is Dictionary else {}


func _hers() -> Dictionary:
	return snap.get("hers", {}) if snap.get("hers") is Dictionary else {}


func _red() -> Dictionary:
	return snap.get("red", {}) if snap.get("red") is Dictionary else {}


## 轻微震屏（倍率跳档 / 终局冲击用），仅动 shake_root。
func _shake(amp: float) -> void:
	if _shake_tw != null:
		_shake_tw.kill()
	_shake_tw = create_tween()
	for i in 6:
		var k := 1.0 - float(i) / 6.0
		var off := Vector2(randf_range(-amp, amp), randf_range(-amp, amp)) * k
		_shake_tw.tween_property(_shake_root, "position", off, 0.05)
	_shake_tw.tween_property(_shake_root, "position", Vector2.ZERO, 0.06)


func _fmt_num(v) -> String:
	var s := str(_int_or(v, 0))
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return s + out


## 安全取整：payload 里可能是 null / 字符串 / 浮点，直接 int() 会在 null 上抛
## "Nonexistent 'int' constructor"（冒烟实测 session_id 出现过 null）。
func _int_or(v: Variant, d: int) -> int:
	if v is int:
		return v
	if v is float:
		return int(v)
	if v is String and (v as String).is_valid_int():
		return int(v)
	return d

## 快照数组逐项转 int：Godot 4 `JSON.parse_string` 把 JSON 整数解成 TYPE_FLOAT，
## 后端 place/nudge 校验下标必须是 int，混 float 会被拒「骰子下标必须是整数」。
func _norm_int_array(v: Variant) -> Array:
	var out: Array = []
	if v is Array:
		for x: Variant in v:
			out.append(int(x))
	return out

## 快照边界归一：mine/hers 的骰子面与三槽下标数组全部落 int；
## 点数类标量仍由各处 `_int_or` 兜底，这里只处理数组。
func _normalize_snapshot(s: Dictionary) -> Dictionary:
	var out := s.duplicate(true)
	for who: String in ["mine", "hers"]:
		var side: Variant = out.get(who)
		if side is Dictionary:
			for k: String in ["dice", "atk", "def", "art"]:
				if side.has(k):
					side[k] = _norm_int_array(side[k])
	return out
