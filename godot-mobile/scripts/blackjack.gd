extends Control
## 21点牌桌 —— 手机端场景宿主（godot-mobile 独立工程）。逻辑权威在后端 games/blackjack.py。
##
## 本文件只做三件事：状态机编排 / WS 收发 / 各模块接线。表现与交互全部下沉到模块：
##   scripts/blackjack/blackjack_assets.gd   素材探测 / 面额阶梯 / 牌靴配置 / 共享常量
##   scripts/blackjack/blackjack_anim.gd      发牌飞入 / 暗牌翻面 / 结算落定演出
##   scripts/blackjack/blackjack_board.gd     绒布桌 / 牌靴 / 手牌区 / 点数胶囊 / 底池
##   scripts/blackjack/blackjack_hud.gd        顶栏 / 双方 ID 卡 / 聊天气泡 / 聊天条 / 记录抽屉
##   scripts/blackjack/blackjack_actions.gd   下注筹码行 / 发牌 / 行动按钮组 / 结算组
##   scripts/blackjack/blackjack_modals.gd     放弃二次确认 / 结算横幅盖板 / 残局横幅
##   scripts/layout/blackjack_layout.gd        视觉稿提取的几何常量（手机竖屏一套表）
##
## 等比 Stage：画板 720×1280 竖屏；scale = min(vp/design) 整幅居中，背景整幅铺；无横屏分支。
## 信息公平：庄家暗牌在揭示前快照里只是 `{"hidden": true}`，前端物理不画点数花色。
## 协议：game_start{game_type} / game_bet{amount} / game_action{action}，状态全靠推送。

const Layout := preload("res://scripts/layout/blackjack_layout.gd")
const Board := preload("res://scripts/blackjack/blackjack_board.gd")
const Anim := preload("res://scripts/blackjack/blackjack_anim.gd")
const Hud := preload("res://scripts/blackjack/blackjack_hud.gd")
const Actions := preload("res://scripts/blackjack/blackjack_actions.gd")
const Modals := preload("res://scripts/blackjack/blackjack_modals.gd")
const Assets := preload("res://scripts/blackjack/blackjack_assets.gd")

const PHASE_CHIP := {
	"betting": "等待下注",
	"player_turn": "行动中",
	"dealer_turn": "她回合",
	"settled": "结算",
	"abandoned": "已弃局",
}

## 火漆状态徽章词（稿 .badge-state：中文 + 拉字距英文小字）
const BJ_BADGE := {
	"betting": ["押注中", "BETTING"],
	"player_turn": ["观战中", "WATCHING"],
	"dealer_turn": ["她回合", "HER TURN"],
	"settled": ["结算", "SETTLED"],
	"abandoned": ["已弃局", "FOLDED"],
}

var snap: Dictionary = {}
var pending_bet := 0
var busy := false
var _entered := false
var _auto_start_pending := true
var _bet_min := 10
var _bet_cap := 1000
var _cards_seen := 0
var _last_delta := 0
var _has_delta := false
var _selected_chip := -1
var _chat_waiting := false
var _game_type := "blackjack"

# 模块
var board: Board
var anim: Anim
var hud: Hud
var actions: Actions
var modals: Modals
var fx_layer: Control
var rules_overlay: Control = null
var bgm: AudioStreamPlayer

# 等比 Stage（与手机骰子桌同构）
var _stage: Control
var _shake_root: Control
var _rects: Dictionary = {}
var _design := Vector2(720, 1280)

# ---- 冒烟 harness / 旧调用点兼容别名（不新增业务含义）----
var confirm_btn: LuxButton = null
var deal_btn: LuxButton:
	get: return actions.deal_btn
var hit_btn: LuxButton:
	get: return actions.hit_btn
var stand_btn: LuxButton:
	get: return actions.stand_btn
var dbl_btn: LuxButton:
	get: return actions.dbl_btn
var change_btn: LuxButton:
	get: return actions.change_btn
var same_btn: LuxButton:
	get: return actions.same_btn
var her_card: IdCard:
	get: return hud.her_card
var my_card: IdCard:
	get: return hud.my_card
var chat_stack: ChatStack:
	get: return hud.chat_stack
var records_drawer: RecordsDrawer:
	get: return hud.records_drawer
var pts_dealer: ScoreCap:
	get: return board.pts_dealer
var pts_player: ScoreCap:
	get: return board.pts_player
var action_bar: GradientPanel:
	get: return actions.action_bar
var bet_group: VBoxContainer:
	get: return actions.bet_group
var act_group: VBoxContainer:
	get: return actions.act_group
var chip_wrappers: Array:
	get: return actions.chip_wrappers
var bet_chips: Control:
	get: return board.bet_chips
var dealer_hand: Control:
	get: return board.dealer_hand
var player_hand: Control:
	get: return board.player_hand
var fachip_me: Label:
	get: return board.fachip_me
var pill_bet: Label:
	get: return board.pill_bet
var sys_label: Label:
	get: return board.sys_label
var banner: GradientPanel:
	get: return modals.banner
var banner_star: Control:
	get: return modals.banner_star
var banner_main: Label:
	get: return modals.banner_main
var banner_amt: Label:
	get: return modals.banner_amt
var banner_sub: Label:
	get: return modals.banner_sub
var balance_label: Label:
	get: return hud.balance_label
var hud_balance: Label:
	get: return hud.hud_balance
var hud_bet: Label:
	get: return hud.hud_bet
var hud_last: Label:
	get: return hud.hud_last
var shoe_tag_label: Label:
	get: return board.shoe_tag_label
var shoe_row_label: Label:
	get: return hud.shoe_row_label
var pot_stack: Control:
	get: return board.pot_stack
var felt: FeltTable:
	get: return board.felt
var shoe: Control:
	get: return board.shoe
var records_btn: LuxButton:
	get: return hud.records_btn
var abandon_btn: LuxButton:
	get: return hud.abandon_btn
var rules_btn: LuxButton:
	get: return hud.rules_btn
var chat_input: LineEdit:
	get: return hud.chat_input
var chat_send: LuxButton:
	get: return hud.chat_send
var abandon_overlay: Control:
	get: return modals.abandon_overlay
var d_views: Array:
	get: return board.d_views
var p_views: Array:
	get: return board.p_views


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
	_rects = Layout.pick(false)
	var end := UIKit.rect(_rects, "chatline").end
	_design = Vector2(end.x, end.y)


func _build_stage() -> void:
	_stage = Control.new()
	_stage.name = "Stage"
	_stage.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.size = _design
	add_child(_stage)
	_apply_stage_scale()
	_shake_root = Control.new()
	_shake_root.set_anchors_preset(Control.PRESET_FULL_RECT)
	_shake_root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.add_child(_shake_root)


func _build_modules() -> void:
	board = Board.new()
	_stage.add_child(board)
	board.setup(_stage, _rects)

	fx_layer = Control.new()
	fx_layer.set_anchors_preset(Control.PRESET_FULL_RECT)
	fx_layer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_shake_root.add_child(fx_layer)

	anim = Anim.new()
	anim.setup(fx_layer, board.shoe)
	anim.bind_hands(board.dealer_hand, board.player_hand)
	fx_layer.add_child(anim)

	hud = Hud.new()
	hud.build_static(_stage, _rects)
	hud.build_shaking(board.felt, _rects)
	hud.build_records(self)
	hud.rules_pressed.connect(_toggle_rules)
	hud.records_pressed.connect(_toggle_records)
	hud.abandon_pressed.connect(_on_abandon_pressed)
	hud.leave_pressed.connect(_go_lobby)
	hud.chat_submitted.connect(_send_chat_text)

	actions = Actions.new()
	actions.setup(_stage, _rects, board)
	actions.chip_picked.connect(_on_chip)
	actions.clear_pressed.connect(_on_clear)
	actions.deal_pressed.connect(_on_deal)
	actions.action_pressed.connect(_act)
	actions.same_bet_pressed.connect(_on_same_bet)
	actions.change_pressed.connect(_on_change)
	actions.lobby_pressed.connect(_go_lobby)

	modals = Modals.new()
	_stage.add_child(modals)
	modals.set_anchors_preset(Control.PRESET_FULL_RECT)
	modals.setup(_stage)
	_stage.move_child(modals, _stage.get_child_count() - 1)   # 盖板置顶于盘面/控件之上
	modals.abandon_confirmed.connect(_do_abandon)
	modals.abandon_cancelled.connect(_disarm_abandon)


func _apply_stage_scale() -> void:
	var vp := get_viewport_rect().size
	var sc := minf(vp.x / _design.x, vp.y / _design.y)
	_stage.scale = Vector2(sc, sc)
	_stage.position = (vp - _design * sc) * 0.5


func _on_resize() -> void:
	_apply_stage_scale()


func _build_bgm() -> void:
	bgm = AudioStreamPlayer.new()
	var path := "res://bgm/bgm-blackjack.ogg"
	if ResourceLoader.exists(path):
		bgm.stream = load(path)
	if bgm.stream != null and (bgm.stream is AudioStreamMP3 or bgm.stream is AudioStreamOggVorbis):
		bgm.stream.loop = true
	bgm.volume_db = -12.0
	add_child(bgm)


# ============================================================
# 进出场 / 信号订阅
# ============================================================
func on_enter() -> void:
	if bgm == null:
		_build_bgm()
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
	if bgm.stream != null and not bgm.playing:
		bgm.play()
	Net.send("get_game_state")
	_focus_primary_cta()


func on_leave() -> void:
	anim.cancel()
	hud.chat_stack.stop_typing()
	modals.close_abandon()
	if bgm.stream != null:
		bgm.stop()


func _go_lobby() -> void:
	get_parent().call("show_lobby")


func _on_persona(_card: Dictionary) -> void:
	hud.set_her_name()


# ============================================================
# 快照 → 界面（全量重渲骨架 + 增量动画）
# ============================================================
func _on_state(s: Dictionary) -> void:
	if s.is_empty():
		return
	# 单例 Gate：别的游戏的残局快照也会广播到本桌——桌内直接给放弃出口（StaleGate）
	var gt := str(s.get("game_type", ""))
	if gt != "" and gt != "blackjack":
		_show_stale_gate(s)
		return
	var prev: Dictionary = snap
	snap = s
	busy = false
	modals.hide_settle()

	var bal := Assets.int_or(s.get("balance", 0), 0)
	hud.set_balance(_fmt(bal))
	hud.set_my_balance(_fmt(bal))

	var phase := str(s.get("phase", ""))
	if s.has("phase"):
		_auto_start_pending = false   # 见过真实对局后本桌不再自动开局
	else:
		# 无对局（快照只有 active/balance 外壳）→ 自动开一局（仅进桌后第一次）
		_disarm_abandon()
		hud.set_abandon_visible(false)
		if _auto_start_pending:
			_auto_start_pending = false
			board.fachip_me.text = "开局中…"
			Net.send("game_start", {"game_type": "blackjack"})
		return

	# 手牌容器会话级清理：换局（session 变化）或回到空桌下注阶段
	var fresh := prev.is_empty() \
		or Assets.int_or(prev.get("session_id"), -1) != Assets.int_or(s.get("session_id"), -1) \
		or (phase == "betting" and (_cards(s, "player_hand") as Array).is_empty())
	if fresh:
		board.clear_hands()
		_cards_seen = 0
		hud.chat_stack.clear()
		board.update_system("", false)

	var bet0 := Assets.int_or(s.get("bet", 0), 0)
	board.set_pot(str(bet0) if bet0 > 0 else "-")
	board.fachip_me.text = Hallmark.spaced(str(PHASE_CHIP.get(phase, "")))

	_bet_min = Assets.int_or(s.get("bet_min", 10), 10)
	_bet_cap = mini(Assets.int_or(s.get("bet_max", 1000), 1000), bal)
	pending_bet = clampi(pending_bet, 0, _bet_cap)

	if fresh:
		_render_all_cards(s)
	else:
		_diff_cards(prev, s)
	board.update_pills(s)
	_update_hud_rows(s)
	_update_banner(s)
	actions.set_controls(s, busy, pending_bet)
	_refresh_badge(s)


func _refresh_badge(s: Dictionary) -> void:
	var phase := str(s.get("phase", ""))
	var active := bool(s.get("active", false))
	var b: Array = BJ_BADGE.get(phase, ["", ""])
	hud.set_phase_badge(str(b[0]), str(b[1]))
	hud.set_abandon_visible(active and phase in ["betting", "player_turn", "dealer_turn"])


func _render_all_cards(s: Dictionary) -> void:
	board.clear_hands()
	var ph := _cards(s, "player_hand")
	var dh := _cards(s, "dealer_hand")
	for c: Dictionary in ph:
		board.add_card(board.player_hand, board.p_views, c)
	for c: Dictionary in dh:
		board.add_card(board.dealer_hand, board.d_views, c)
	_cards_seen += ph.size() + dh.size()
	board.update_shoe_labels(_cards_seen)


## 增量：补新牌（飞入）+ 揭暗牌（翻面）。快照与视图不一致（数量回退）就整体重建。
func _diff_cards(prev: Dictionary, s: Dictionary) -> void:
	var ph := _cards(s, "player_hand")
	var dh := _cards(s, "dealer_hand")
	if board.p_views.size() > ph.size() or board.d_views.size() > dh.size():
		_render_all_cards(s)
		return

	var new_cards := 0
	if str(s.get("last_event", "")) == "deal" and board.p_views.is_empty() \
			and ph.size() == 2 and dh.size() == 2:
		# 开局发牌：你/她/你/她 交替，末张（她的暗牌）不翻
		anim.play_deal(board.player_hand, board.p_views, ph[0], 0.0, true)
		anim.play_deal(board.dealer_hand, board.d_views, dh[0], 0.15, true)
		anim.play_deal(board.player_hand, board.p_views, ph[1], 0.3, true)
		anim.play_deal(board.dealer_hand, board.d_views, dh[1], 0.45, false)
		new_cards = 4
	else:
		var delay := 0.0
		var added_player: Array = []
		for i: int in range(board.p_views.size(), ph.size()):
			anim.play_deal(board.player_hand, board.p_views, ph[i], delay, true)
			added_player.append(ph[i])
			delay += 0.15
			new_cards += 1
		for i: int in range(board.d_views.size(), dh.size()):
			anim.play_deal(board.dealer_hand, board.d_views, dh[i], delay, true)
			delay += 0.15
			new_cards += 1
		# 快闪字位（稿 .flash「+6」）：刚抽的牌点数在她手边跳一下
		for c: Dictionary in added_player:
			board.spawn_flash(Assets.card_pts(c))
	if new_cards > 0:
		_cards_seen += new_cards
		board.update_shoe_labels(_cards_seen)

	# 揭暗牌（player_turn → dealer_turn）
	var prev_dh := _cards(prev, "dealer_hand")
	var now_hidden := _is_hidden(dh, 1)
	var prev_hidden := _is_hidden(prev_dh, 1)
	if board.d_views.size() > 1 and prev_hidden and not now_hidden:
		anim.play_flip(board.d_views[1], dh[1])


func _is_hidden(cards: Array, i: int) -> bool:
	if i >= cards.size() or typeof(cards[i]) != TYPE_DICTIONARY:
		return false
	return bool(cards[i].get("hidden", false))


func _update_hud_rows(s: Dictionary) -> void:
	var bet := Assets.int_or(s.get("bet", 0), 0)
	var bet_text: String
	if str(s.get("phase", "")) == "betting" and pending_bet > 0:
		bet_text = "押注中 %d" % pending_bet
	else:
		bet_text = "押注中 %s" % (_fmt(bet) if bet > 0 else "-")
	var last_text := "—"
	if _has_delta:
		last_text = "+%d" % _last_delta if _last_delta >= 0 else str(_last_delta)
	hud.set_bet_row(bet_text, last_text)


## 结算：先播落定演出（爆点 / 黑杰克 / 胜负可辨识），演完再落盖板横幅。
func _update_banner(s: Dictionary) -> void:
	if str(s.get("phase", "")) != "settled":
		modals.hide_settle()
		return
	var outcome := str(s.get("result", ""))
	var info: Variant = s.get("result_info", {})
	var info_dict: Dictionary = info if info is Dictionary else {}
	var delta := Assets.int_or(info_dict.get("delta", 0), 0)
	_last_delta = delta
	_has_delta = true
	hud.set_bet_row(hud.hud_bet.text,
			"+%d" % delta if delta >= 0 else str(delta))
	var center := board.felt.global_position + board.felt.size * 0.5
	anim.play_settle(outcome, center, Callable(modals.show_settle).bind(outcome, delta))


# ============================================================
# 操作上行
# ============================================================
func _on_chip(v: int, chip: ChipView) -> void:
	if busy or v > _bet_cap:
		return
	Sfx.play("chip")
	pending_bet = mini(pending_bet + v, _bet_cap)
	for w: Dictionary in actions.chip_wrappers:
		var sel: bool = w["chip"] == chip
		w["chip"].selected = sel
		actions.animate_chip_y(w["chip"], 6.0 if sel else 12.0)
	actions.refresh_bet_ui(pending_bet, _bet_min, _bet_cap, busy)


func _on_clear() -> void:
	if busy:
		return
	Sfx.play("flip")
	pending_bet = 0
	_selected_chip = -1
	for w: Dictionary in actions.chip_wrappers:
		w["chip"].selected = false
		actions.animate_chip_y(w["chip"], 12.0)
	actions.refresh_bet_ui(0, _bet_min, _bet_cap, busy)


func _on_deal() -> void:
	if busy or pending_bet < _bet_min or pending_bet > _bet_cap:
		return
	Sfx.play("chip")
	actions.deal_btn.disabled = true   # 快照没到前防连点
	busy = true
	Net.send("game_bet", {"amount": pending_bet})


func _on_same_bet() -> void:
	if busy:
		return
	busy = true
	actions.same_btn.disabled = true
	Net.send("game_start", {"game_type": "blackjack"})


func _on_change() -> void:
	busy = true
	Net.send("game_start", {"game_type": "blackjack"})


func _act(action: String) -> void:
	if busy:
		return
	Sfx.play("flip")
	busy = true
	Net.send("game_action", {"action": action})
	actions.set_controls(snap, busy, pending_bet)   # 立即锁按钮（快照没到前防连点）


# ============================================================
# 她的台词（game_comment）—— 打字机式浮现
# ============================================================
func _on_comment(payload: Dictionary) -> void:
	var text := str(payload.get("text", ""))
	if text.is_empty():
		return
	hud.chat_stack.push(text, "her", true)


func _on_system(text: String) -> void:
	board.update_system(text, true)
	var tw := create_tween()
	tw.tween_interval(5.0)
	tw.tween_callback(func() -> void: board.update_system("", false))


func _on_error(payload: Dictionary) -> void:
	busy = false
	# 等她回复途中的错误（chat 流失败）：收掉"…"指示泡并解锁输入
	if _chat_waiting:
		_chat_waiting = false
		hud.chat_send.disabled = false
		hud.chat_stack.stop_typing()
	board.update_system("！%s" % str(payload.get("message", "操作失败")), true)
	var tw := create_tween()
	tw.tween_interval(4.0)
	tw.tween_callback(func() -> void: board.update_system("", false))
	actions.set_controls(snap, busy, pending_bet)


# ============================================================
# 聊天（scope=game，双方消息仅本局可见、全部落库）
# ============================================================
func _send_chat_text() -> void:
	if hud.chat_input == null:
		return
	var t := hud.chat_input.text.strip_edges()
	if t.is_empty() or _chat_waiting:
		return
	hud.chat_stack.push(t, "me")
	hud.chat_input.text = ""
	_chat_waiting = true
	hud.chat_send.disabled = true
	hud.chat_stack.show_typing()
	Net.send("chat", {"message": t, "scope": "game"})


func _on_chat_ack(_payload: Dictionary) -> void:
	pass   # 我的消息已落盘（乐观上屏在前），无需变更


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
	_chat_waiting = false
	hud.chat_send.disabled = false
	if not full.strip_edges().is_empty():
		hud.chat_stack.push(full, "her")
	else:
		hud.chat_stack.stop_typing()


# ============================================================
# 记录抽屉 / 玩法教程
# ============================================================
func _toggle_records() -> void:
	records_drawer.toggle(Assets.int_or(snap.get("session_id"), 0))


func _on_game_messages(payload: Dictionary) -> void:
	records_drawer.on_messages(payload)


func _toggle_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return
	rules_overlay = RulesOverlay.new(_game_type)
	add_child(rules_overlay)


# ============================================================
# 对局中放弃（game_abandon → 快照 phase=abandoned，押注退还）
# ============================================================
func _on_abandon_pressed() -> void:
	_open_abandon_confirm()


func _open_abandon_confirm() -> void:
	modals.open_abandon()


func _close_abandon_confirm() -> void:
	modals.close_abandon()


func _do_abandon() -> void:
	busy = true
	Net.send("game_abandon", {})


func _disarm_abandon() -> void:
	# 旧内联两步确认已改为模态浮层；保留钩子供快照 / 控件刷新调用，无需复位文案。
	pass


## 别桌残局占单例（StaleGate 定案）：桌内直接给放弃，不用回原桌绕路。
func _show_stale_gate(s: Dictionary) -> void:
	busy = false
	var bal := Assets.int_or(s.get("balance", -1), -1)
	if bal >= 0:
		hud.set_balance(_fmt(bal))
		hud.set_my_balance(_fmt(bal))
	modals.show_stale(StaleGate.describe(s), StaleGate.hint(), "")
	hud.set_abandon_visible(true)


# ============================================================
# 键盘可达（D16）：Esc 先关浮层再回大厅；确认键触发主 CTA；数字键选筹码；
# 方向键在她/我的牌区间移动焦点。Tab/Shift+Tab 走引擎内建焦点链，不自造。
# ============================================================
func _unhandled_input(event: InputEvent) -> void:
	# 1) 先关当前可见浮层（放弃确认 / 规则教程 / 记录抽屉）
	if _close_open_overlay(event):
		get_viewport().set_input_as_handled()
		return
	# 2) Esc：无浮层时回大厅
	if event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel"):
		_go_lobby()
		get_viewport().set_input_as_handled()
		return
	# 3) 确认键：触发当前主 CTA；焦点在按钮/输入框时交原生处理，避免双触发
	if event.is_action_pressed("ui_confirm_shell"):
		if not _focus_is_button_or_text():
			_activate_primary_cta()
		get_viewport().set_input_as_handled()
		return
	# 4) 数字键 1..4：选筹码（复用点击筹码回调）
	for i: int in actions.chip_wrappers.size():
		if event.is_action_pressed("slot_%d" % (i + 1)):
			var w: Dictionary = actions.chip_wrappers[i]
			_on_chip(int(w["value"]), w["chip"])
			get_viewport().set_input_as_handled()
			return
	# 5) 方向键：她的牌区 ↔ 我的牌区
	if event.is_action_pressed("ui_up") or event.is_action_pressed("ui_down"):
		if board.dealer_hand != null and board.player_hand != null \
				and board.dealer_hand.focus_mode != Control.FOCUS_NONE \
				and board.player_hand.focus_mode != Control.FOCUS_NONE:
			if board.player_hand.has_focus():
				board.dealer_hand.grab_focus()
			elif board.dealer_hand.has_focus():
				board.player_hand.grab_focus()
		get_viewport().set_input_as_handled()


## 关当前可见浮层；返回 true = 已消费。规则浮层自身也监听 Esc，这里兜底关闭。
func _close_open_overlay(event: InputEvent) -> bool:
	if not (event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel")):
		return false
	if modals.is_abandon_open():
		_close_abandon_confirm()
		return true
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return true
	return UIKit.esc_close(event, [records_drawer])


func _focus_is_button_or_text() -> bool:
	var foc := get_viewport().gui_get_focus_owner()
	return foc is Button or foc is LineEdit or foc is TextEdit


## 触发当前阶段主 CTA：下注期=确认发牌 / 行动期=要牌 / 结算=再来一局同注。
func _activate_primary_cta() -> void:
	if busy:
		return
	if actions.deal_btn.visible and not actions.deal_btn.disabled:
		_on_deal()
		return
	if actions.hit_btn.visible and not actions.hit_btn.disabled:
		_act("hit")
		return
	if actions.same_btn.visible and not actions.same_btn.disabled:
		_on_same_bet()


## 进桌后把焦点落到当前主 CTA（Tab 链起点）；用户已在桌内导航时不抢焦点。
func _focus_primary_cta() -> void:
	var foc := get_viewport().gui_get_focus_owner()
	if foc != null and is_ancestor_of(foc) and foc != board.dealer_hand and foc != board.player_hand:
		return
	for b in [actions.deal_btn, actions.hit_btn, actions.same_btn]:
		if b != null and b.visible and not b.disabled:
			b.grab_focus()
			return


# ============================================================
# 取数小工具
# ============================================================
func _cards(s: Dictionary, key: String) -> Array:
	var v: Variant = s.get(key, [])
	return v if v is Array else []


func _fmt(v: int) -> String:
	var neg := v < 0
	var s := str(absi(v))
	var out := ""
	while s.length() > 3:
		out = "," + s.substr(s.length() - 3) + out
		s = s.substr(0, s.length() - 3)
	return ("-" if neg else "") + s + out
