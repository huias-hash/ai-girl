class_name BlackjackAnim
extends Control
## 动画层（21点牌桌）：发牌飞入 / 暗牌翻面 / 结算落定演出。
##
## 纪律（沿用旧单文件 tween 管理，拆分时原样保留）：
##   - 按对象存 tween（`_card_tw`），打断先 kill 旧 tween，杜绝叠加；
##   - 暗牌翻开前绝不 apply_card 正面点数（信息公平红线：`{"hidden": true}` 只画牌背）；
##   - 演出类接口提供 `cancel()` / `is_busy()`，宿主切桌 / 换局时清场。
##
## 信号：deal_started / deal_finished / flip_finished / settle_finished。
## 结算演出：按 outcome 播落定火花（黑杰克=金爆 / 胜=绿金 / 平=蓝 / 负=红），
## 播完再发 settle_finished，宿主此时才落结算盖板（横幅），不一帧闪出。

const Assets := preload("res://scripts/blackjack/blackjack_assets.gd")

signal deal_started
signal deal_finished
signal flip_finished
signal settle_finished

const DEAL_FLY_S := 0.34
const DEAL_ROT := -0.22
const LAND_POP_S := 0.12
const FLAT_S := 0.12
const FLIP_BACK_S := 0.18
const SETTLE_BURST_S := 0.62

var _fx_layer: Control
var _shoe: Control
var _dealer_hand: Control
var _player_hand: Control
var _dealing := 0
var _flipping := false
var _settling := false
var _card_tw: Dictionary = {}
var _ghosts: Array = []
var _sparks: Array = []
var _settle_done: Callable


func setup(p_fx: Control, p_shoe: Control) -> void:
	_fx_layer = p_fx
	_shoe = p_shoe


func bind_hands(dealer: Control, player: Control) -> void:
	_dealer_hand = dealer
	_player_hand = player


## 牌靴飞出点（旧 `_shoe_pos()`：鞋位 + 56,70）。
func shoe_pos() -> Vector2:
	if _shoe == null:
		return Vector2.ZERO
	return _shoe.global_position + Vector2(56.0, 70.0)


## 发一张：幽灵牌背从牌靴飞到目标位，落地弹入。
## open_after=false 落地保持暗牌（庄家暗牌）；open_after=true 落地翻正面。
func play_deal(area: Control, views: Array, card: Dictionary, delay: float, open_after: bool) -> void:
	var view := CardView.new(card)
	if open_after:
		view.is_hidden = true
		view.queue_redraw()
	area.add_child(view)
	views.append(view)
	_layout(area, views)
	view.visible = false

	var ghost := CardView.new({})
	ghost.position = shoe_pos()
	ghost.rotation = DEAL_ROT
	_fx_layer.add_child(ghost)
	_ghosts.append(ghost)

	_dealing += 1
	emit_signal("deal_started")

	var target: Vector2 = view.global_position
	var tw := create_tween()
	tw.tween_interval(maxf(delay, 0.01))
	tw.tween_callback(func() -> void: Sfx.play("deal"))
	tw.set_parallel(true)
	tw.tween_property(ghost, "position", target, DEAL_FLY_S) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.tween_property(ghost, "rotation", 0.0, DEAL_FLY_S)
	tw.set_parallel(false)
	tw.tween_callback(func() -> void:
		# 换局清盘可能在 tween 飞行途中释放 view/ghost：回调里先判活，
		# 已释放的对象只减计数，不再触属性（避免 Nil 基类 SCRIPT ERROR）。
		if is_instance_valid(ghost):
			_ghosts.erase(ghost)
			ghost.queue_free()
		if is_instance_valid(view):
			view.visible = true
			if open_after:
				Sfx.play("flip")
				view.apply_card(card)
				view.scale = Vector2(0.7, 0.7)
				var pop := create_tween()
				pop.tween_property(view, "scale", Vector2.ONE, LAND_POP_S) \
						.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
		_dealing -= 1
		if _dealing <= 0:
			emit_signal("deal_finished"))
	_card_tw[view] = tw


## 揭暗牌：横向压扁 → 换正面 → 弹回。
func play_flip(view: CardView, card: Dictionary) -> void:
	Sfx.play("flip")
	_flipping = true
	var old: Tween = _card_tw.get(view)
	if old != null and old.is_valid():
		old.kill()
	var tw := create_tween()
	tw.tween_property(view, "scale", Vector2(0.05, 1.0), FLAT_S)
	tw.tween_callback(func() -> void: view.apply_card(card))
	tw.tween_property(view, "scale", Vector2.ONE, FLIP_BACK_S) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.tween_callback(func() -> void:
		_flipping = false
		emit_signal("flip_finished"))
	_card_tw[view] = tw


## 结算落定演出：火花迸发 + 音效，结束后回调并发 settle_finished（宿主再落盖板）。
func play_settle(outcome: String, center: Vector2, on_done: Callable) -> void:
	_clear_sparks()
	_settling = true
	_settle_done = on_done
	_burst(outcome, center)
	Sfx.play(_settle_sound(outcome))
	var tw := create_tween()
	tw.tween_interval(SETTLE_BURST_S)
	tw.tween_callback(func() -> void:
		_settling = false
		emit_signal("settle_finished")
		if _settle_done.is_valid():
			_settle_done.call())


func is_busy() -> bool:
	return _dealing > 0 or _flipping or _settling


## 立即停并清场（切桌 / 换局 / 测试跳过用）。
func cancel() -> void:
	for tw in _card_tw.values():
		if tw != null and tw.is_valid():
			tw.kill()
	_card_tw.clear()
	for ghost in _ghosts:
		ghost.queue_free()
	_ghosts.clear()
	_clear_sparks()
	_dealing = 0
	_flipping = false
	_settling = false
	_settle_done = Callable()


# ============================================================
# 内部
# ============================================================
## 手牌扇形排布（无动画：直接落位；几何见 Assets 常量）。
func _layout(area: Control, views: Array) -> void:
	var n := views.size()
	if n == 0:
		return
	var total := (n - 1) * Assets.CARD_STEP + CardView.W
	var x0 := (area.size.x - total) / 2.0
	for i in n:
		var v: CardView = views[i]
		v.position = Vector2(x0 + i * Assets.CARD_STEP, Assets.fan_dy(i))
		v.rotation_degrees = Assets.fan_rot(i)


func _burst(outcome: String, center: Vector2) -> void:
	var col := Color(UIKit.COL_PRIZE)
	match outcome:
		"player_blackjack":
			col = Color(UIKit.COL_FX_GOLD)
		"win", "dealer_bust":
			col = Color(UIKit.COL_WIN_FILL)
		"push":
			col = Color(UIKit.COL_PUSH)
		"player_bust", "lose", "dealer_blackjack":
			col = Color(UIKit.COL_DANGER_FILL)
	var n := 18 if outcome == "player_blackjack" else 12
	for i in n:
		var ang := randf() * TAU
		_sparks.append({
			"pos": center,
			"vel": Vector2.from_angle(ang) * randf_range(34.0, 96.0),
			"life": 1.0,
			"col": col,
			"size": randf_range(2.0, 3.6),
		})


func _settle_sound(outcome: String) -> String:
	match outcome:
		"push":
			return "push"
		"player_bust", "lose", "dealer_blackjack":
			return "lose"
		_:
			return "win"


func _clear_sparks() -> void:
	_sparks.clear()
	queue_redraw()


func _process(delta: float) -> void:
	for sp in _sparks:
		sp["pos"] = sp["pos"] + sp["vel"] * delta
		sp["life"] = float(sp["life"]) - delta * 1.5
	_sparks = _sparks.filter(func(sp: Dictionary) -> bool: return float(sp["life"]) > 0.0)
	if not _sparks.is_empty():
		queue_redraw()


func _draw() -> void:
	for sp: Dictionary in _sparks:
		var a: float = clampf(float(sp.get("life", 0.0)), 0.0, 1.0)
		var col: Color = sp.get("col", Color.WHITE)
		draw_circle(sp["pos"], float(sp["size"]) * a + 0.8, Color(col, a))
