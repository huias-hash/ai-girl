class_name DiceRollFx
extends Control
## G7 骰子投掷动画控件。
##
## 六颗错开起播（每颗随机 40~120ms 间隔），每颗播 16 帧（24fps ≈ 0.67s），
## 落点在 area 内随机且互不重叠，红骰最后落；落定瞬间放大定格（1.25→1.0 回弹
## 约 0.18s）；全部落定后发 roll_finished。
##
## 三级素材都能画：增强层播条带 / CC0 序列翻滚停到目标面 / 都没有则圆角方块
## + 点数（不白屏）。着色只改 modulate。
##
## values：下标 0~4 为白骰、下标 5 为红骰（也允许只传 5 个，无红骰）。
## opts：{"area": Rect2, "red_last": true, "stagger_ms": [40,120],
##        "face": "ivory"|"cool", "scale": 1.0}

const DiceAssets := preload("res://scripts/dice/dice_assets.gd")

signal roll_started
signal die_landed(index: int, value: int, is_red: bool, pos: Vector2)
signal roll_finished

const FPS := 24.0
const FRAME_DT := 1.0 / FPS
const STRIP_FRAMES := 16
const BOUNCE_S := 0.18
const LAND_BOUNCE := 1.25
const RED_INDEX := 5

var _dice: Array = []
var _rolling := false
var _area := Rect2()
var _face_kind := "ivory"
var _scale := 1.0
var _size := 48.0


## 播放一轮投掷动画。
func play_roll(values: Array, opts: Dictionary = {}) -> void:
	cancel()
	_scale = float(opts.get("scale", 1.0))
	_face_kind = str(opts.get("face", "ivory"))
	_build(values, opts, false)
	if _dice.is_empty():
		return
	_rolling = true
	emit_signal("roll_started")


## 不播动画，直接把骰子画在落点（恢复快照 / 跳过用）。
func settle_immediately(values: Array, opts: Dictionary = {}) -> void:
	cancel()
	_scale = float(opts.get("scale", 1.0))
	_face_kind = str(opts.get("face", "ivory"))
	_build(values, opts, true)


func is_rolling() -> bool:
	return _rolling


## 立即停并清场。
func cancel() -> void:
	_dice.clear()
	_rolling = false
	queue_redraw()


# ============================================================
# 内部装配
# ============================================================
func _build(values: Array, opts: Dictionary, settled: bool) -> void:
	var n := values.size()
	if n == 0:
		return
	var red_idx := RED_INDEX if n == 6 else -1

	var area_opt: Variant = opts.get("area", Rect2())
	if area_opt is Rect2 and (area_opt as Rect2).size.x > 0.0:
		_area = area_opt
	else:
		var base := Rect2(Vector2.ZERO, size)
		_area = base.grow(-minf(base.size.x, base.size.y) * 0.12)

	var size_opt: Variant = opts.get("size", 0.0)
	if size_opt is float and float(size_opt) > 0.0:
		_size = float(size_opt)
	else:
		_size = clampf(minf(_area.size.y * 0.36, _area.size.x / float(n)) * _scale, 24.0, 128.0)
	var pts := _layout_points(n)

	var stagger: Array = opts.get("stagger_ms", [40, 120])
	var lo := float(stagger[0]) / 1000.0
	var hi := float(stagger[1]) / 1000.0
	var red_last: bool = bool(opts.get("red_last", true))
	var max_white_delay := 0.0

	for i in n:
		var value := int(values[i])
		var is_red := i == red_idx
		var delay := 0.0
		if not settled:
			delay = randf_range(lo, hi)
			if is_red and red_last:
				delay = max_white_delay + randf_range(lo, hi) + 0.08
			elif not is_red:
				max_white_delay = maxf(max_white_delay, delay)
		var tint: Color = DiceAssets.tint_for("red" if is_red else _face_kind)
		_dice.append({
			"index": i, "value": value, "is_red": is_red,
			"state": "landed" if settled else "waiting",
			"t": 0.0, "delay": delay,
			"frame": 0, "frame_acc": 0.0,
			"bounce_t": 0.0, "scale": 1.0,
			"pos": pts[i], "size": _size, "tint": tint,
		})


func _layout_points(n: int) -> Array:
	var inner := _area.grow(-_size * 0.55)
	var pts: Array = []
	# 落点区比骰子还小（拨骰后单骰定位）：直接压在区心，不做随机散布
	if inner.size.x <= 0.0 or inner.size.y <= 0.0:
		for i in n:
			pts.append(_area.get_center())
		return pts
	var attempts := 0
	while pts.size() < n and attempts < 600:
		attempts += 1
		var p := Vector2(
			randf_range(inner.position.x, inner.end.x),
			randf_range(inner.position.y, inner.end.y))
		var ok := true
		for q in pts:
			if p.distance_to(q) < _size * 1.0:
				ok = false
				break
		if ok:
			pts.append(p)
	while pts.size() < n:
		var i := pts.size()
		pts.append(Vector2(
			inner.position.x + inner.size.x * (float(i) + 0.5) / float(n),
			inner.get_center().y))
	return pts


# ============================================================
# 推进
# ============================================================
func _process(delta: float) -> void:
	if not _rolling:
		return
	var all_landed := true
	for d in _dice:
		match d["state"]:
			"waiting":
				d["t"] += delta
				if d["t"] >= d["delay"]:
					d["state"] = "rolling"
			"rolling":
				d["t"] += delta
				d["frame_acc"] += delta
				while d["frame_acc"] >= FRAME_DT:
					d["frame_acc"] -= FRAME_DT
					d["frame"] += 1
				if d["t"] >= STRIP_FRAMES * FRAME_DT:
					_land(d)
			"bounce":
				d["bounce_t"] += delta
				var k: float = d["bounce_t"] / BOUNCE_S
				if k >= 1.0:
					d["state"] = "landed"
					d["scale"] = 1.0
				else:
					d["scale"] = _bounce_scale(k)
			"landed":
				pass
		if d["state"] != "landed":
			all_landed = false
	if all_landed:
		_rolling = false
		emit_signal("roll_finished")
	queue_redraw()


func _land(d: Dictionary) -> void:
	d["state"] = "bounce"
	d["bounce_t"] = 0.0
	emit_signal("die_landed", d["index"], d["value"], d["is_red"], d["pos"])


## 1.25 → 1.0，带回弹的 ease-out back。
func _bounce_scale(k: float) -> float:
	var t := clampf(k, 0.0, 1.0)
	var c1 := 1.70158
	var c3 := c1 + 1.0
	var e := 1.0 + c3 * pow(t - 1.0, 3.0) + c1 * pow(t - 1.0, 2.0)
	return lerpf(LAND_BOUNCE, 1.0, e)


# ============================================================
# 绘制
# ============================================================
func _draw() -> void:
	for d in _dice:
		# 落影：底部接触阴影（半透明椭圆，经缩放画圆）
		draw_set_transform(d["pos"] + Vector2(0.0, d["size"] * 0.34), 0.0,
				Vector2(0.84, 0.22))
		draw_circle(Vector2.ZERO, d["size"] * 0.5, Color(0, 0, 0, 0.26))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)

		var s: float = d["size"] * d["scale"]
		var rect := Rect2(d["pos"] - Vector2(s, s) * 0.5, Vector2(s, s))
		var tex := _current_tex(d)
		if tex != null:
			draw_texture_rect(tex, rect, false, d["tint"])
		else:
			_draw_fallback(rect, d["value"], d["is_red"])


func _current_tex(d: Dictionary) -> Texture2D:
	match DiceAssets.tier():
		2:
			if d["state"] == "rolling":
				var frames := DiceAssets.roll_frames(d["value"])
				if not frames.is_empty():
					return frames[d["frame"] % frames.size()]
			return DiceAssets.face_tex(d["value"])
		1:
			var cc0 := DiceAssets.cc0_frames()
			if cc0.is_empty():
				return null
			if d["state"] == "rolling":
				return cc0[d["frame"] % cc0.size()]
			return cc0[(d["value"] - 1) % cc0.size()]
		_:
			return null


## 兜底画法：圆角方块 + 点数（素材全缺时不白屏）。
func _draw_fallback(rect: Rect2, value: int, is_red: bool) -> void:
	var body := Color("FBF7EE")
	var pip := Color("33302D")
	if is_red:
		body = Color("C94A40")
		pip = Color("FFF6F2")
	var sb := StyleBoxFlat.new()
	sb.bg_color = body
	sb.border_color = Color(0, 0, 0, 0.25)
	sb.border_width_left = 1
	sb.border_width_right = 1
	sb.border_width_top = 1
	sb.border_width_bottom = 1
	sb.corner_radius_top_left = 10
	sb.corner_radius_top_right = 10
	sb.corner_radius_bottom_left = 10
	sb.corner_radius_bottom_right = 10
	draw_style_box(sb, rect)
	for q in _pips(value):
		var pc := rect.position + Vector2(rect.size.x * q.x, rect.size.y * q.y)
		draw_circle(pc, maxf(2.0, rect.size.x * 0.07), pip)


static func _pips(v: int) -> PackedVector2Array:
	match v:
		1:
			return PackedVector2Array([Vector2(0.5, 0.5)])
		2:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.72, 0.72)])
		3:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.5, 0.5),
					Vector2(0.72, 0.72)])
		4:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.72, 0.28),
					Vector2(0.28, 0.72), Vector2(0.72, 0.72)])
		5:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.72, 0.28),
					Vector2(0.5, 0.5), Vector2(0.28, 0.72), Vector2(0.72, 0.72)])
		_:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.72, 0.28),
					Vector2(0.28, 0.5), Vector2(0.72, 0.5),
					Vector2(0.28, 0.72), Vector2(0.72, 0.72)])
