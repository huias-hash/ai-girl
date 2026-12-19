class_name DiceBoard
extends Control
## 骰子桌盘面自绘（唯一 UI 层，G7 §7）。
##
## 职责：拔河带 / 双方三槽 / 明牌红骰 / 手牌区 的全部绘制 + 运行时几何查询 + 特效
## （翻开火花、濒危边缘脉冲、倍率跳档横幅）。几何一律取 DiceLayout 语义块，
## 骰子面 / 槽内骰位 / 绳格距 / 标记尺寸属运行时几何，不进 layout。
##
## 不持业务状态、不发 WS：宿主 dice.gd 通过 set_snapshot / set_local_slots /
## set_reveal_stage / set_drag 等推数据进来，输入事件原样转成信号交给宿主的拖拽状态机。
##
## 骰子画法：优先 DiceAssets 真 3D 贴图（只改 modulate 着色），缺素材回落矢量点数，不白屏。
## 三槽恒为三行（攻/防/术上下排）；手机壳硬锁竖屏，landscape 分支 dormant 保留待桌体重做清理。

const DiceAssets := preload("res://scripts/dice/dice_assets.gd")

const SLOT_KEYS := ["atk", "def", "art"]
const SLOT_LABEL := {"atk": "攻 ATK", "def": "防 DEF", "art": "术 ART"}
const ROPE_CELLS := 21
const HAND_GAP := 10.0

signal input_press(pos: Vector2, source: String)
signal input_move(pos: Vector2)
signal input_release(pos: Vector2, source: String)

var rects: Dictionary = {}
var landscape := false
var snap: Dictionary = {}
var local_slots := {"atk": [], "def": [], "art": []}

var reveal_stage := 0          # 0 未翻 / 1 攻 / 2 防 / 3 术 / 4 全翻
var hover_slot := ""           # 磁吸目标槽（高亮 + 幽灵骰吸槽心）
var drag_idx := -1             # 拖拽中的手牌骰下标（-1 = 无）
var drag_pos := Vector2.ZERO
var conceal_mine := false      # 掷骰动画播放期间：我的白骰与红骰先不画（由 DiceRollFx 接管）
var anim_rope := 0.0           # 标记动画位（宿主 tween 推）
var mult_banner := 0.0         # 倍率跳档横幅透明度
var edge_pulse := 0.0          # 濒危边缘脉冲相位

var _sparks: Array = []        # 翻开火花 {pos, vel, life, col}


func setup(p_rects: Dictionary, p_landscape: bool) -> void:
	rects = p_rects
	landscape = p_landscape
	mouse_filter = Control.MOUSE_FILTER_STOP
	queue_redraw()


func set_snapshot(s: Dictionary) -> void:
	snap = s
	queue_redraw()


func set_local_slots(d: Dictionary) -> void:
	for k: String in SLOT_KEYS:
		var arr: Variant = d.get(k, [])
		local_slots[k] = _norm_int_array(arr)
	queue_redraw()


func set_drag(idx: int, pos: Vector2, hover: String) -> void:
	drag_idx = idx
	drag_pos = pos
	hover_slot = hover
	queue_redraw()


func clear_drag() -> void:
	drag_idx = -1
	hover_slot = ""
	queue_redraw()


# ============================================================
# 取数
# ============================================================
func _mine() -> Dictionary:
	return snap.get("mine", {}) if snap.get("mine") is Dictionary else {}


func _hers() -> Dictionary:
	return snap.get("hers", {}) if snap.get("hers") is Dictionary else {}


func _red() -> Dictionary:
	return snap.get("red", {}) if snap.get("red") is Dictionary else {}


func _my_dice() -> Array:
	return _norm_int_array(_mine().get("dice", []))


func _her_dice() -> Array:
	return _norm_int_array(_hers().get("dice", []))


func _placed(key: String) -> Array:
	var arr: Variant = local_slots.get(key, [])
	return arr if arr is Array else []


## 手牌 = 我的 5 颗里没落槽的那些（下标保序）。
func hand_indices() -> Array:
	var out: Array = []
	var dice := _my_dice()
	for i: int in dice.size():
		var placed := false
		for k: String in SLOT_KEYS:
			if _placed(k).has(i):
				placed = true
				break
		if not placed:
			out.append(i)
	return out


func is_open() -> bool:
	return str(snap.get("phase", "")) in ["reveal", "settled"]


## 安全取整（payload 可能给 null / 字符串，直接 int() 会在 null 上抛）。
static func _int_or(v: Variant, d: int) -> int:
	if v is int:
		return v
	if v is float:
		return int(v)
	if v is String and (v as String).is_valid_int():
		return int(v)
	return d


## 数组逐项转 int（Godot 4 JSON 整数落地为 float；下标/点数数组统一归一）。
func _norm_int_array(v: Variant) -> Array:
	var out: Array = []
	if v is Array:
		for x: Variant in v:
			out.append(int(x))
	return out


func _rope() -> int:
	return _int_or(snap.get("rope"), 0)


# ============================================================
# 运行时几何（绘制与命中判定共用同一套算式）
# ============================================================
func table_rect() -> Rect2:
	return UIKit.rect(rects, "table")


func band_rect() -> Rect2:
	return UIKit.rect(rects, "center_band")


func hand_rect() -> Rect2:
	return UIKit.rect(rects, "hand_me")


func red_die_rect(her: bool) -> Rect2:
	return UIKit.rect(rects, "red_die_her" if her else "red_die_me")


func slot_frame(her: bool) -> Rect2:
	return UIKit.rect(rects, "slots_her" if her else "slots_me")


func slot_rect(key: String, her := false) -> Rect2:
	var frame := slot_frame(her)
	var inner := frame.grow(-12.0)
	var row_h := inner.size.y / 3.0
	var i := SLOT_KEYS.find(key)
	return Rect2(inner.position + Vector2(0, row_h * i), Vector2(inner.size.x, row_h - 8.0))


## 槽内第 order 颗骰的矩形（竖屏列槽靠右排 / 她的术槽靠左排；横屏行槽左起 78px）。
func _slot_die_rects(sr: Rect2, total: int, her: bool, key: String) -> Array:
	var rects_out: Array = []
	if total <= 0:
		return rects_out
	var chip := clampf(sr.size.y * 0.42, 36.0, 48.0)
	var gap := 6.0
	var x := sr.position.x + 78.0
	var y := sr.position.y + (sr.size.y - chip) * 0.5 - 4.0
	for o in total:
		rects_out.append(Rect2(Vector2(x + o * (chip + gap), y), Vector2(chip, chip)))
	return rects_out


func _hand_area() -> Rect2:
	var hr := hand_rect()
	return Rect2(hr.position + Vector2(12, 30), Vector2(hr.size.x - 24, hr.size.y - 40))


func _hand_die_size(n: int) -> float:
	var a := _hand_area()
	if n <= 0:
		return 36.0
	var by_w := (a.size.x - HAND_GAP * float(n - 1)) / float(n)
	var max_chip := 64.0
	return clampf(minf(by_w, a.size.y * 0.86), 22.0, max_chip)


## 第 i 颗手牌骰的矩形（i 为 mine.dice 下标；未落槽才返回，落在槽里的返回空矩形）。
func hand_die_rect(i: int) -> Rect2:
	var idxs := hand_indices()
	var pos_in_hand := idxs.find(i)
	if pos_in_hand < 0:
		return Rect2()
	var a := _hand_area()
	var n := idxs.size()
	var chip := _hand_die_size(n)
	var total_w := float(n) * chip + float(n - 1) * HAND_GAP
	var x0 := a.position.x + (a.size.x - total_w) * 0.5
	var y0 := a.position.y + (a.size.y - chip) * 0.5
	return Rect2(Vector2(x0 + float(pos_in_hand) * (chip + HAND_GAP), y0), Vector2(chip, chip))


func hit_hand_die(pos: Vector2) -> int:
	for i: int in hand_indices():
		if hand_die_rect(i).grow(4.0).has_point(pos):
			return i
	return -1


## 某颗我的骰子当前所在矩形（在手牌区返回手牌位；已落槽返回槽内位；找不到返回空矩形）。
## 拨骰后单骰翻滚动画用它定位落点。
func die_anchor_rect(i: int) -> Rect2:
	var hr := hand_die_rect(i)
	if hr.size.x > 0.0:
		return hr
	for key: String in SLOT_KEYS:
		if _placed(key).has(i):
			var sr := slot_rect(key)
			var order := _placed(key).find(i)
			var dr := _slot_die_rects(sr, _placed(key).size(), false, key)
			if order >= 0 and order < dr.size():
				return dr[order]
			return sr
	return Rect2()


func hit_slot(pos: Vector2) -> String:
	for key: String in SLOT_KEYS:
		if slot_rect(key).has_point(pos):
			return key
	return ""


## 近槽磁吸：返回指针吸附半径内最近的槽键（无则 ""）。
func nearest_slot(pos: Vector2, radius: float = 52.0) -> String:
	var best := ""
	var best_d := radius
	for key: String in SLOT_KEYS:
		var r := slot_rect(key)
		var d := r.get_center().distance_to(pos)
		if r.grow(radius).has_point(pos) and d < best_d:
			best_d = d
			best = key
	return best


# ============================================================
# 特效
# ============================================================
func spawn_slot_fx(key: String) -> void:
	# 翻开火花：攻槽橙红撞击火花 / 防槽青蓝盾闪余烬 / 术槽紫破防粒子（§8.2 分槽表现）
	# 翻开的是她方槽 → 火花落在她方槽心
	var c := slot_rect(key, true).get_center()
	var col := Color("E8604C")
	if key == "def":
		col = Color("5B8DBE")
	elif key == "art":
		col = Color("9B7BD6")
	for i in 8:
		var ang := randf() * TAU
		_sparks.append({
			"pos": c,
			"vel": Vector2.from_angle(ang) * randf_range(34.0, 86.0),
			"life": 1.0,
			"col": col,
		})


func clear_fx() -> void:
	_sparks.clear()
	mult_banner = 0.0
	queue_redraw()


func tick(delta: float) -> void:
	if abs(_rope()) >= 8:
		edge_pulse += delta
	for sp: Dictionary in _sparks:
		sp["pos"] = sp["pos"] + sp["vel"] * delta
		sp["life"] = float(sp["life"]) - delta * 1.4
	_sparks = _sparks.filter(func(sp: Dictionary) -> bool: return float(sp["life"]) > 0.0)
	if mult_banner > 0.01:
		mult_banner = maxf(0.0, mult_banner - delta * 1.2)
	queue_redraw()


func _gui_input(ev: InputEvent) -> void:
	# 鼠标路径 + 触摸路径原样上抛；去重由宿主的 DiceDrag 状态机负责（§5.6 第 13 条）。
	if ev is InputEventMouseButton:
		if ev.pressed:
			input_press.emit(ev.position, "mouse")
		else:
			input_release.emit(ev.position, "mouse")
		return
	if ev is InputEventMouseMotion:
		input_move.emit(ev.position)
		return
	if ev is InputEventScreenTouch:
		if ev.pressed:
			input_press.emit(ev.position, "touch")
		else:
			input_release.emit(ev.position, "touch")
		return
	if ev is InputEventScreenDrag:
		input_move.emit(ev.position)


# ============================================================
# 绘制
# ============================================================
func _draw() -> void:
	if rects.is_empty():
		return
	_draw_hallmark()
	_draw_band()
	_draw_side(true)
	_draw_side(false)
	_draw_hand()
	_draw_sparks()
	_draw_edge_pulse()
	_draw_mult_banner()


## 桌头金字（视觉稿可选键 hallmark；缺键不画）。
func _draw_hallmark() -> void:
	if not rects.has("hallmark"):
		return
	var r := UIKit.rect(rects, "hallmark")
	_txt_centered(Vector2(r.get_center().x, r.end.y - 6.0), "骰 子 对 决", 17,
			Color(UIKit.COL_PRIZE, 0.92), true)


## 中线拔河带：回合/倍率胶囊 + 两端标注 + 21 格轨道 + 标记。
func _draw_band() -> void:
	var band := band_rect()
	draw_style_box(UIKit.flat(Color(0.07, 0.10, 0.09, 0.46), Color(UIKit.COL_STITCH, 0.55), 16, 1.5),
			band)
	var round_no := _int_or(snap.get("round_no"), 1)
	var mult := _int_or(snap.get("mult"), 1)
	# 顶部两枚胶囊
	var pill_w := band.size.x * 0.36
	var pill_h := 24.0
	var py := band.position.y + 14.0
	var p1 := Rect2(band.position.x + band.size.x * 0.10, py, pill_w, pill_h)
	var p2 := Rect2(band.end.x - band.size.x * 0.10 - pill_w, py, pill_w, pill_h)
	for p: Rect2 in [p1, p2]:
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.34), Color(1, 1, 1, 0.20), 999, 1), p)
	_txt_centered(p1.get_center(), "回合 %d" % round_no, 11, Color(1, 1, 1, 0.92), true)
	_txt_centered(p2.get_center(), "倍率 ×%d" % mult, 11,
			Color(UIKit.COL_PRIZE, 0.95) if mult > 1 else Color(1, 1, 1, 0.92), true)

	# 轨道
	var track := _band_track()
	var her_col := Color(UIKit.COL_DANGER, 0.34)
	var me_col := Color(UIKit.COL_ME_FILL, 0.36)
	var mid_col := Color(0, 0, 0, 0.30)
	if landscape:
		var cw := track.size.x
		var ch := track.size.y / float(ROPE_CELLS)
		for i in ROPE_CELLS:
			var y := track.position.y + track.size.y * float(i) / float(ROPE_CELLS)
			var cell := Rect2(track.position.x, y, cw, ch)
			var col := mid_col
			if i < 10:
				col = her_col
			elif i > 10:
				col = me_col
			draw_rect(cell, col, true)
			draw_line(Vector2(cell.position.x, cell.end.y), Vector2(cell.end.x, cell.end.y),
					Color(1, 1, 1, 0.16), 1.0)
		draw_rect(track, Color(1, 1, 1, 0.22), false, 1.0)
	else:
		var cw := track.size.x / float(ROPE_CELLS)
		for i in ROPE_CELLS:
			var x := track.position.x + track.size.x * float(i) / float(ROPE_CELLS)
			var cell := Rect2(x, track.position.y, cw, track.size.y)
			var col := mid_col
			if i < 10:
				col = her_col
			elif i > 10:
				col = me_col
			draw_rect(cell, col, true)
			draw_line(Vector2(cell.end.x, cell.position.y), Vector2(cell.end.x, cell.end.y),
					Color(1, 1, 1, 0.16), 1.0)
		draw_rect(track, Color(1, 1, 1, 0.22), false, 1.0)

	# 两端标注 + 刻度
	if landscape:
		var top_y := track.position.y - 10.0
		_txt(Vector2(band.position.x + 12.0, top_y), "她端 · 危险区", 10,
				Color(UIKit.COL_DANGER, 0.95), true)
		_txt(Vector2(band.end.x - 34.0, top_y), "-10", 10, Color(1, 1, 1, 0.70), true)
		var bot_y := track.end.y + 20.0
		_txt(Vector2(band.position.x + 12.0, bot_y), "你端 · 我方区", 10,
				Color(UIKit.COL_ME_FILL, 1.0), true)
		_txt(Vector2(band.end.x - 34.0, bot_y), "+10", 10, Color(1, 1, 1, 0.70), true)
		_txt(Vector2(band.position.x + 12.0, track.position.y + 12.0), "-10", 10,
				Color(1, 1, 1, 0.55), true)
		_txt(Vector2(band.position.x + 12.0, track.get_center().y + 4.0), "0", 10,
				Color(1, 1, 1, 0.55), true)
		_txt(Vector2(band.position.x + 12.0, track.end.y - 4.0), "+10", 10,
				Color(1, 1, 1, 0.55), true)
	else:
		var tag_y := track.position.y - 12.0
		_txt(Vector2(band.position.x + 14.0, tag_y), "她端 · 危险区", 10,
				Color(UIKit.COL_DANGER, 0.95), true)
		_txt_right(band.end.x - 14.0, tag_y, "你端 · 我方区", 10,
				Color(UIKit.COL_ME_FILL, 1.0), true)
		_txt(Vector2(band.position.x + 14.0, track.get_center().y + 4.0), "-10", 10,
				Color(1, 1, 1, 0.55), true)
		_txt_right(band.end.x - 14.0, track.get_center().y + 4.0, "+10", 10,
				Color(1, 1, 1, 0.55), true)

	# 标记（rope=+10 贴底/右=你端；rope=-10 贴顶/左=她端），走动画位
	var rope := _rope()
	var frac := clampf((anim_rope + 10.0) / 20.0, 0.0, 1.0)
	var mw := track.size.x * 0.86 if landscape else 68.0
	var mh := 30.0
	var marker: Rect2
	if landscape:
		var my := track.position.y + track.size.y * frac
		marker = Rect2(track.get_center().x - mw * 0.5, my - mh * 0.5, mw, mh)
	else:
		var mx := track.position.x + track.size.x * frac
		marker = Rect2(mx - mw * 0.5, track.get_center().y - mh * 0.5, mw, mh)
	var edge: bool = abs(rope) >= 8
	draw_style_box(UIKit.flat(UIKit.COL_PRIZE, Color(1, 1, 1, 0.45), 8, 1), marker)
	if edge:
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0), Color(UIKit.COL_DANGER, 0.85), 8, 2), marker)
	# 标记两侧小箭头（方向提示：+ 往你端）
	var cy := marker.get_center().y
	for sgn: float in [-1.0, 1.0]:
		var tip := Vector2(marker.get_center().x + sgn * (mw * 0.5 + 9.0), cy)
		draw_colored_polygon(PackedVector2Array([
			tip, tip + Vector2(-sgn * 8.0, -5.0), tip + Vector2(-sgn * 8.0, 5.0)]),
			Color(UIKit.COL_PRIZE, 0.9))


func _band_track() -> Rect2:
	var band := band_rect()
	if landscape:
		var w := band.size.x * 0.34
		return Rect2(band.get_center().x - w * 0.5, band.position.y + 78.0, w,
				band.size.y - 150.0)
	var h := 28.0
	return Rect2(band.position.x + 60.0, band.position.y + 30.0, band.size.x - 120.0, h)


## 双方三槽外框 + 槽内骰子 + 合计 + 明牌红骰。
func _draw_side(her: bool) -> void:
	var frame := slot_frame(her)
	draw_style_box(UIKit.flat(Color(0.06, 0.09, 0.08, 0.30), Color(UIKit.COL_STITCH, 0.60), 16, 1.5),
			frame)
	var phase := str(snap.get("phase", ""))
	var settled := phase == "settled"
	var dice_arr := _her_dice() if her else _my_dice()
	var side := _hers() if her else _mine()
	var face_kind := "cool" if her else "ivory"
	for i: int in SLOT_KEYS.size():
		var key: String = SLOT_KEYS[i]
		var sr := slot_rect(key, her)
		var sb := UIKit.flat(Color(0, 0, 0, 0.30), Color(1, 1, 1, 0.20), 12, 1.5)
		if not her and hover_slot == key:
			sb = UIKit.flat(Color(UIKit.COL_PRIZE, 0.18), Color(UIKit.COL_PRIZE, 0.85), 12, 2.0)
		draw_style_box(sb, sr)
		_txt(sr.position + Vector2(12, 22), SLOT_LABEL[key], 11, Color(1, 1, 1, 0.72), true)

		# 她的槽按翻开阶段逐槽亮；我的槽用本地摆法常显（落槽即时反馈，不等后端回显）
		var raw: Variant = side.get(key, []) if her else _placed(key)
		var slot_idxs: Array = raw if raw is Array else []
		var visible := true
		if her:
			visible = settled or i < reveal_stage
		if not visible:
			_txt_centered(sr.get_center(), "暗 牌", 11, Color(1, 1, 1, 0.38), true)
			continue
		var vals: Array = []
		for di: int in slot_idxs:
			if di >= 0 and di < dice_arr.size():
				vals.append(int(dice_arr[di]))
		if vals.is_empty():
			if not her and phase == "placing":
				_txt_centered(sr.get_center(), "拖骰入槽", 11, Color(1, 1, 1, 0.30), true)
			continue
		var dr := _slot_die_rects(sr, vals.size(), her, key)
		var total := 0
		for vi: int in vals.size():
			total += vals[vi]
			_draw_die(dr[vi], int(vals[vi]), face_kind)
		_txt(Vector2(sr.end.x - 58.0, sr.end.y - 9.0), "合计 %d" % total, 11,
				Color(1, 1, 1, 0.88), true)

	# 明牌红骰（行动点）
	if not (conceal_mine and not her):
		var red_val := int(_red().get("hers" if her else "mine", 1))
		_draw_red_die(red_die_rect(her), red_val)


## 手牌区：只画还没落槽的骰子；拖拽中的那颗跟手（磁吸时吸槽心）。
func _draw_hand() -> void:
	var hr := hand_rect()
	draw_style_box(UIKit.flat(Color(0.06, 0.09, 0.08, 0.30), Color(UIKit.COL_STITCH, 0.60), 16, 1.5),
			hr)
	var idxs := hand_indices()
	var dice := _my_dice()
	_txt(hr.position + Vector2(12, 22), "手牌 · %d 颗" % idxs.size(), 11,
			Color(1, 1, 1, 0.72), true)
	if conceal_mine:
		return
	for i: int in idxs:
		if i == drag_idx:
			continue
		if i < dice.size():
			_draw_die(hand_die_rect(i), int(dice[i]), "ivory")
	if drag_idx >= 0 and drag_idx < dice.size():
		var chip := hand_die_rect(drag_idx).size.x
		if chip <= 0.0:
			chip = 36.0
		chip *= 1.08
		var center := drag_pos
		if hover_slot != "":
			center = slot_rect(hover_slot).get_center()
		_draw_die(Rect2(center - Vector2(chip, chip) * 0.5, Vector2(chip, chip)),
				int(dice[drag_idx]), "ivory", true)


func _draw_sparks() -> void:
	for sp: Dictionary in _sparks:
		var a: float = clampf(float(sp.get("life", 0.0)), 0.0, 1.0)
		var col: Color = sp.get("col", Color(UIKit.COL_PRIZE))
		draw_circle(sp["pos"], 3.2 * a + 1.0, Color(col, a))


## 濒危：标记距端点 ≤2 格（|rope|≥8），毡面边缘红色脉冲边框（§8.2 濒危视觉）。
func _draw_edge_pulse() -> void:
	if abs(_rope()) < 8:
		return
	var a := 0.22 + 0.18 * sin(edge_pulse * 6.0)
	draw_rect(table_rect(), Color(UIKit.COL_DANGER, a), false, 3.0)


## 倍率跳档横幅：1→2 / 2→3 时中央大字 ×N，随后自然衰减。
func _draw_mult_banner() -> void:
	if mult_banner <= 0.01:
		return
	var mult := _int_or(snap.get("mult"), 1)
	if mult <= 1:
		return
	var t := table_rect()
	var center := Vector2(t.get_center().x, t.position.y + t.size.y * 0.42)
	_txt_centered(center, "×%d" % mult, 46, Color(UIKit.COL_PRIZE, mult_banner), true)


# ============================================================
# 骰子画法
# ============================================================
func _draw_red_die(r: Rect2, value: int) -> void:
	draw_style_box(UIKit.flat(Color("B8443A"), Color(0, 0, 0, 0.28), 14, 1), r)
	var inner := r.grow(-r.size.x * 0.10)
	_draw_die(inner, value, "red")


## kind: "ivory"（我的白骰）/ "red"（行动点红骰）/ "cool"（她的骰）。
func _draw_die(r: Rect2, value: int, kind: String, lifted := false) -> void:
	if r.size.x <= 0.0:
		return
	if lifted:
		draw_set_transform(Vector2(r.get_center().x, r.end.y + r.size.y * 0.10), 0.0,
				Vector2(0.86, 0.20))
		draw_circle(Vector2.ZERO, r.size.x * 0.5, Color(0, 0, 0, 0.30))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
	else:
		draw_set_transform(Vector2(r.get_center().x, r.end.y - r.size.y * 0.04), 0.0,
				Vector2(0.80, 0.16))
		draw_circle(Vector2.ZERO, r.size.x * 0.5, Color(0, 0, 0, 0.22))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
	var px := 256 if r.size.x > 72.0 else 128
	var tex := DiceAssets.face_tex(value, px)
	if tex != null:
		draw_texture_rect(tex, r, false, DiceAssets.tint_for(kind))
		return
	_draw_die_fallback(r, value, kind)


func _draw_die_fallback(r: Rect2, value: int, kind: String) -> void:
	var body := Color("FBF7EE")
	var pip := Color("33302D")
	if kind == "red":
		body = Color("C94A40")
		pip = Color("FFF6F2")
	elif kind == "cool":
		body = Color("6E8499")
		pip = Color("F2F7FB")
	draw_style_box(UIKit.flat(body, Color(0, 0, 0, 0.25), 12, 1), r)
	for q: Vector2 in _pips(value):
		var pc := r.position + Vector2(r.size.x * q.x, r.size.y * q.y)
		draw_circle(pc, maxf(2.0, r.size.x * 0.07), pip)


static func _pips(v: int) -> PackedVector2Array:
	match v:
		1:
			return PackedVector2Array([Vector2(0.5, 0.5)])
		2:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.72, 0.72)])
		3:
			return PackedVector2Array([Vector2(0.28, 0.28), Vector2(0.5, 0.5), Vector2(0.72, 0.72)])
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


# ============================================================
# 文字
# ============================================================
func _txt(pos: Vector2, text: String, size: int, color: Color, bold := false) -> void:
	var f: Font = UIKit.font_bold() if bold else UIKit.font()
	draw_string(f, pos, text, HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)


func _txt_right(x: float, y: float, text: String, size: int, color: Color, bold := false) -> void:
	var f: Font = UIKit.font_bold() if bold else UIKit.font()
	var w := f.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, size).x
	draw_string(f, Vector2(x - w, y), text, HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)


func _txt_centered(center: Vector2, text: String, size: int, color: Color, bold := false) -> void:
	var f: Font = UIKit.font_bold() if bold else UIKit.font()
	var w := f.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, size).x
	draw_string(f, Vector2(center.x - w * 0.5, center.y + float(size) * 0.36), text,
			HORIZONTAL_ALIGNMENT_LEFT, -1, size, color)
