class_name PachinkoBoard
extends Control
## 弹珠板面子件（G5 详设 §8）：引擎逻辑板 640×560 → 本块内等比缩放居中自绘。
## 视觉批三（2026-09-26 稿 v2 重做，视觉真源 pachinko_final/pachinko_mockup.html）：
## 深绒板面质感（纵向深渐变+同心环带+金属包角+铆钉深框+内阴影+双聚光锥）+
## 八种钉 gadget 分型（金属帽/毒液滴/黑洞旋涡/弹弓人字/栅栏螺栓/风车残影/幽灵虚线/
## 木纹斜面）+ 12 机关槽组合件（凹版空槽·底座四螺栓+品质色环+程序化字形+件名）+
## 7 底槽奖池桶（梯形桶+倍率大字+金桶聚光+跑马灯珠+进桶下压回弹+金光喷洒+吞珠内爆）+
## 金珠拖尾残影（低白/中金/高品红，参考模式 8）+ 命中点亮光环（参考模式 9）+
## 连锁板缘金光脉冲（set_chain_glow，批三新增接口）。
## 批三返修（冒烟 Bug2）：Control.clip_contents 只裁子节点、不裁控件自身 _draw——
## 环带/聚光锥/涟漪/暗角等可能越界的层曾直接画在板自身横贯整窗；现全部绘制裁进
## 子层 BoardCanvas（board.clip_contents 真裁子层），板自身 _draw 不承载内容。
## 钉/机关槽坐标全部来自 payload（layout.pegs / layout.slots），经唯一变换绘制；
## 板框几何（墙/发射位/分隔桩/底槽倍率）为 G5 §3.1 冻结契约（"客户端按此回放"），
## 与 backend/games/pachinko.py 常量逐字对应——改引擎几何须三处同步。
## 回放器（§8.1）：不跑真物理，timeline 航点间按 g=1800 抛物线解析插值
## （段内 vy0 由"恰好命中下一航点"反解），单珠 ≤3s、珠间 1.2s、整把 ≤9s、可跳过。

signal slot_clicked(sid: String)          # placing：点板上槽位（含已上阵=换件；传送门=成对/整体摘除）
signal peg_dropped(i: int, total: int)    # 她摆钉动画：每颗落地震一次
signal wp_event(ev: String, ref: String, pos: Vector2)   # 航点演出（engine 坐标）
signal ball_ended(pos: Vector2, slot: int, score: int, swallowed: bool)
signal replay_finished()

# ---- G5 §3.1 引擎契约几何（与 pachinko.py 常量一致，勿单改）----
const ENGINE_W := 640.0
const ENGINE_H := 560.0
const WALL_L := 20.0
const WALL_R := 620.0
const SEP_Y := 522.0
const SEP_R := 7.0
const POCKET_TOP := 524.0
const POCKET_BOT := 558.0
const LAND_Y := 540.0      # 珠心过此线判进槽（回放末航点所在）
const LAUNCH_XS := [180.0, 320.0, 460.0]
const SLOT_MULTS := [0.5, 1.0, 1.5, 3.0, 1.5, 1.0, 0.5]
const GRAV := 1800.0
const FENCE_HALF := 30.0     # 栅栏 len 60
const SWING_HALF := 22.0     # 摆动钉 len 44
const SWING_AMP_DEG := 20.0
const SWING_PERIOD := 2.0
const GHOST_FROM := 3        # 幽灵钉第 3 把显形

# ---- 回放节奏（§8.1）----
const BALL_MAX := 3.0
const BALL_MIN := 1.0
const BALL_GAP := 1.2
const ROUND_MAX := 9.0

# ---- 板面配色（2026-12-05 HIG B8 收编）：全部运行时取 UIKit.COL_BOARD_* 主题令牌，
# 三主题色值由 ThemeTokens 落地，本文件不再持有色值常量。----
const RING_R0 := 76.0                  # 稿 .pk-board 同心环带首环半径 76px（板局部 px）
const RING_STEP := 82.0                # 稿 环带周期 82px

# ---- 20 机关 id → 字形分发键（G5 §4.2 体系分组；draw_item_glyph 唯一字典，禁散落 if）----
const GLYPHS := {
	"mult_small": "mult_s", "mult_big": "mult_b", "chain_counter": "chain",
	"spike_array": "spike", "double_slot": "dbl", "lucky_corner": "lucky",
	"splitter": "split", "ball_maker": "maker", "shield": "shield",
	"boomerang": "boomer", "piggy_bank": "piggy", "warp_gate": "warp",
	"slow_field": "slow", "magnet": "magnet", "reroller": "reroll",
	"deflector": "deflect", "poison_armor": "parmor", "greed_hole": "greed",
	"gambler_hole": "gambler", "her_bane": "bane",
}

# ---- 布阵/回放状态 ----
var pegs: Array = []         # payload layout.pegs（id/x/y/r/kind）
var slots: Array = []        # payload layout.slots（id/x/y/item_id）
var catalog := {}            # item_catalog 注入（id -> {name,desc,tier}）
var round_no := 1
var placing_mode := false    # placing：槽位可点 + 高亮
var selected_item := ""      # 已选中机关（空=未选）
var pending_slot := ""       # 传送门成对布阵的 A 槽（待配对态，批6.5 UX）

var _sc := 1.0               # engine→local 等比
var _org := Vector2.ZERO     # engine(0,0) 在本块内的落点
var _drop_anim := {}         # 她摆钉动画 {t, step, fired:{}}；空=无动画
var _rp := {}                # 回放 {balls, durs, starts, total, t, next:[], skipped}
var _fx: Array = []          # 瞬态涟漪 {p(engine), born(ms), col, maxr, kind}
var _peg_hits := {}          # 钉命中点亮 {index: msec}（参考模式 9 三件套之一）
var _trail: Array = []       # 珠拖尾残影 [{p(engine), ms}]（参考模式 8）
var _sprays: Array = []      # 进桶金光喷洒粒子 [{p, v, born, col}]
var _bucket_press := {}      # 底桶下压回弹 {i, ms}（参考模式 6 桶体下压）
var _rp_chain := 0           # 回放内机关触发计数（拖尾分段色：低白/中金/高品红）
var _launch_on := -1.0       # 当前回放发射口 x（稿 .pk-launch i.on 亮口）
var _glow_level := 0         # 连锁泛光级（set_chain_glow 注入，≥3 起）
var _glow_until := 0
var _canvas: BoardCanvas     # 板面画层（被本块 clip_contents 真裁的子节点）


func _init() -> void:
	custom_minimum_size = Vector2(404, 340)
	mouse_filter = Control.MOUSE_FILTER_STOP
	focus_mode = Control.FOCUS_ALL   # D：棋盘命中区键盘可达（Tab 顺序：顶栏→板面→行动条）
	clip_contents = true   # 深绒板=实体托盘：绘制内容全部在 _canvas 子层，裁进板块内


func _ready() -> void:
	_recompute_transform()
	_canvas = BoardCanvas.new()
	_canvas.host = self
	add_child(_canvas)
	focus_entered.connect(queue_redraw)
	focus_exited.connect(queue_redraw)


func _draw() -> void:
	# 焦点环：自绘命中区自绘 3px focus_ring 外环（环画在板自身，不被 clip_contents 裁掉）
	if has_focus():
		var ring := UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 14, 3)
		draw_style_box(ring, Rect2(Vector2.ZERO, size).grow(3.0))


func _recompute_transform() -> void:
	_sc = minf(size.x / ENGINE_W, size.y / ENGINE_H)
	_org = Vector2((size.x - ENGINE_W * _sc) * 0.5, (size.y - ENGINE_H * _sc) * 0.5)


## 板面绘制统一重刷入口：内容全在 _canvas 子层（自身 _draw 只画焦点环，见类头注）
func _redraw_all() -> void:
	if _canvas != null:
		_canvas.queue_redraw()


## 引擎坐标 → 本块局部坐标
func to_local_board(p: Vector2) -> Vector2:
	return _org + p * _sc


## 引擎坐标 → 画布全局坐标（父场景 fx 层落字用）
func engine_to_global(p: Vector2) -> Vector2:
	return get_global_transform() * to_local_board(p)


# ============================================================
# 数据进 / 模式
# ============================================================
func set_layout(pegs_: Array, slots_: Array, round_no_: int, catalog_: Dictionary) -> void:
	pegs = pegs_
	slots = slots_
	round_no = maxi(1, round_no_)
	catalog = catalog_
	_peg_hits.clear()        # 新布局旧命中态作废
	_bucket_press = {}
	_sprays.clear()
	_trail.clear()
	_recompute_transform()
	_redraw_all()


func set_place_mode(on: bool, selected: String) -> void:
	if placing_mode == on and selected_item == selected:
		return
	placing_mode = on
	selected_item = selected
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND if on \
			else Control.CURSOR_ARROW
	_redraw_all()


## 传送门待配对槽（A 槽）；空串=清除
func set_pending_slot(sid: String) -> void:
	if pending_slot == sid:
		return
	pending_slot = sid
	_redraw_all()


## 她摆钉：整套新钉逐颗砸落（≈2.4s + 末钉缓冲，§10 每钉一击由 peg_dropped 信号驱动）
func play_peg_drop() -> void:
	var n := pegs.size()
	if n <= 0:
		return
	var step := clampf(2.0 / float(maxi(n - 1, 1)), 0.05, 0.22)
	_drop_anim = {"t": 0.0, "step": step, "fired": {}}
	_redraw_all()


## 连锁板缘泛光（批三新增，F）：连锁 ≥3 时由场景侧调用，级越高光越强；
## 金光呼吸脉冲 ms 毫秒后自熄（pachinko.gd _on_wp_event 连锁分支接线）。
func set_chain_glow(level: int, ms := 700) -> void:
	_glow_level = level
	_glow_until = Time.get_ticks_msec() + ms
	_redraw_all()


# ============================================================
# 回放器
# ============================================================
func is_replaying() -> bool:
	return not _rp.is_empty() and not bool(_rp.get("done", false))


func start_replay(timeline: Dictionary) -> void:
	stop_replay()
	var raw: Array = timeline.get("balls", []) if timeline.get("balls", []) is Array else []
	var balls: Array = []
	var durs: Array = []
	for b: Dictionary in raw:
		var wps: Array = b.get("waypoints", []) if b.get("waypoints", []) is Array else []
		balls.append({"wps": wps, "slot": int(b.get("slot", 0)),
				"score": int(b.get("score", 0))})
		var span := 0.0
		if wps.size() > 0:
			span = maxf(float(wps[wps.size() - 1].get("t", 0.0)), 0.2)
		durs.append(clampf(span, BALL_MIN, BALL_MAX))
	var gap_total := BALL_GAP * float(maxi(balls.size() - 1, 0))
	var sum_d := 0.0
	for d: float in durs:
		sum_d += d
	if sum_d > 0.0 and sum_d + gap_total > ROUND_MAX:
		var k := (ROUND_MAX - gap_total) / sum_d
		for i in durs.size():
			durs[i] = maxf(durs[i] * k, 0.5)
	var starts: Array = []
	var acc := 0.0
	for i in balls.size():
		starts.append(acc)
		acc += float(durs[i]) + (BALL_GAP if i < balls.size() - 1 else 0.0)
	_rp = {"balls": balls, "durs": durs, "starts": starts, "total": acc,
			"t": 0.0, "next": [], "skipped": false, "done": false}
	for i in balls.size():
		_rp["next"].append(0)
	# 演出瞬态清零（拖尾/命中点亮/连锁分段/发射口/桶压/喷洒）
	_trail.clear()
	_peg_hits.clear()
	_bucket_press = {}
	_sprays.clear()
	_rp_chain = 0
	_launch_on = -1.0
	_redraw_all()


## 跳过：直接呈现结果态（所有珠停在终点，不触发途中演出）
func skip_replay() -> void:
	if _rp.is_empty():
		return
	_rp["skipped"] = true
	_rp["t"] = float(_rp["total"])
	_trail.clear()           # 跳过不补途中演出：拖尾/喷洒瞬态一并清场
	_bucket_press = {}
	_sprays.clear()
	_finish_replay()
	_redraw_all()


func stop_replay() -> void:
	_rp = {}
	_redraw_all()


func _finish_replay() -> void:
	if bool(_rp.get("done", false)):
		return
	_rp["done"] = true
	replay_finished.emit()


func _process(delta: float) -> void:
	var now := Time.get_ticks_msec()
	var dirty := false
	# 她摆钉动画推进
	if not _drop_anim.is_empty():
		_drop_anim["t"] = float(_drop_anim["t"]) + delta
		var step := float(_drop_anim["step"])
		var n := pegs.size()
		for i in n:
			var delay := step * float(i)
			if float(_drop_anim["t"]) >= delay + 0.35 \
					and not _drop_anim["fired"].has(i):
				_drop_anim["fired"][i] = true
				var pg: Dictionary = pegs[i]
				_add_fx(Vector2(float(pg["x"]), float(pg["y"])),
						Color(0.55, 0.5, 0.42, 0.8), 26.0, "dust")   # 钉雨落地尘土（§10）
				peg_dropped.emit(i, n)
		if float(_drop_anim["t"]) >= step * float(n) + 0.6:
			_drop_anim = {}
		dirty = true
	# 回放推进（按航点驱动，不逐帧采样：位置=解析插值，事件=航点越过即触发）
	if not _rp.is_empty() and not bool(_rp.get("done", false)):
		_rp["t"] = float(_rp["t"]) + delta
		var bi := _active_ball()
		if bi >= 0:
			var et := _ball_engine_t(bi)
			var wps: Array = _rp["balls"][bi]["wps"]
			var nxt: int = _rp["next"][bi]
			while nxt < wps.size() and float(wps[nxt].get("t", 0.0)) <= et + 0.0001:
				var wp: Dictionary = wps[nxt]
				var ev := str(wp.get("ev", ""))
				var pos := Vector2(float(wp.get("x", 0.0)), float(wp.get("y", 0.0)))
				match ev:
					"spawn":
						_launch_on = pos.x   # 稿 .pk-launch i.on：当前发口亮 accent
						_add_fx(pos, Color(UIKit.COL_HER, 0.85), 34.0, "launch")
					"peg":
						var hi := _nearest_peg(pos)
						if hi >= 0:
							_peg_hits[hi] = now   # 命中点亮（参考模式 9）
						_add_fx(pos, Color(1, 1, 1, 0.8), 22.0, "ring")
					"item":
						_rp_chain += 1        # 拖尾分段：低白/中金/高品红
						_add_fx(pos, Color(UIKit.COL_FX_GOLD, 0.9), 40.0, "ring")
					"slot":
						_add_fx(pos, Color(UIKit.COL_PRIZE, 0.95), 44.0, "ring")
				wp_event.emit(ev, str(wp.get("ref", "")), pos)
				nxt += 1
			_rp["next"][bi] = nxt
			# 拖尾残影：飞行中逐帧留影（回放中每帧重绘 → 残影串连续）
			if not _ball_done(bi, et):
				_trail.append({"p": _ball_pos(bi), "ms": now})
				while _trail.size() > 12:
					_trail.pop_front()
			if _ball_done(bi, et):
				var b: Dictionary = _rp["balls"][bi]
				var tail: Vector2 = _ball_end_pos(bi)
				var swallowed := not _has_slot_wp(b)
				ball_ended.emit(tail, int(b["slot"]), int(b["score"]), swallowed)
				if swallowed:
					_add_fx(tail, Color(0.08, 0.05, 0.12, 0.95), 46.0, "implode")
				else:
					_bucket_press = {"i": clampi(int(b.get("slot", 3)),
							0, SLOT_MULTS.size() - 1), "ms": now}
					_spawn_spray(tail)
		elif float(_rp["t"]) >= float(_rp["total"]) + 0.25:
			_finish_replay()
			return
		dirty = true
	# 演出瞬态活性期保持重绘（泛光/桶压回弹/喷洒/拖尾余韵）
	if now < _glow_until or not _bucket_press.is_empty() or not _sprays.is_empty():
		dirty = true
	if not _bucket_press.is_empty() and now - int(_bucket_press.get("ms", 0)) > 520:
		_bucket_press = {}
	if not _sprays.is_empty():
		for f: Dictionary in _sprays:
			f["p"] = (f["p"] as Vector2) + (f["v"] as Vector2) * delta
			f["v"] = Vector2((f["v"] as Vector2).x,
					(f["v"] as Vector2).y + 760.0 * delta)
		_sprays = _sprays.filter(func(f: Dictionary) -> bool:
			return now - int(f["born"]) < 650)
	if not _trail.is_empty():
		_trail = _trail.filter(func(f: Dictionary) -> bool:
			return now - int(f["ms"]) < 420)
	# 瞬态涟漪清理
	if not _fx.is_empty():
		_fx = _fx.filter(func(f: Dictionary) -> bool:
			return now - int(f["born"]) < 500)
		dirty = true
	if dirty:
		_redraw_all()


func _nearest_peg(p: Vector2) -> int:
	var best := -1
	var best_d := 16.0
	for i in pegs.size():
		var d := p.distance_to(Vector2(float(pegs[i]["x"]), float(pegs[i]["y"])))
		if d < best_d:
			best_d = d
			best = i
	return best


func _spawn_spray(p: Vector2) -> void:
	# 进槽金光喷洒（参考模式 6 桶口溅金币；D 施工项）
	for i in 9:
		_sprays.append({"p": p, "v": Vector2(randf_range(-110.0, 110.0),
				randf_range(-300.0, -120.0)), "born": Time.get_ticks_msec(),
				"col": UIKit.COL_FX_GOLD if randf() < 0.5 else UIKit.COL_PRIZE})


func _active_ball() -> int:
	for i in _rp["balls"].size():
		var t := float(_rp["t"])
		var start := float(_rp["starts"][i])
		var dur := float(_rp["durs"][i])
		if t >= start and t < start + dur + BALL_GAP:
			if _ball_done(i, _ball_engine_t(i)):
				continue
			return i
	return -1


## 该珠是否已走到终点（引擎时间越过末航点）
func _ball_done(bi: int, et: float) -> bool:
	var wps: Array = _rp["balls"][bi]["wps"]
	if wps.is_empty():
		return true
	return et >= float(wps[wps.size() - 1].get("t", 0.0)) - 0.0001


func _has_slot_wp(b: Dictionary) -> bool:
	for wp: Dictionary in b["wps"]:
		if str(wp.get("ev", "")) == "slot":
			return true
	return false


func _ball_end_pos(bi: int) -> Vector2:
	var wps: Array = _rp["balls"][bi]["wps"]
	if wps.is_empty():
		return Vector2(320, LAND_Y)
	var wp: Dictionary = wps[wps.size() - 1]
	return Vector2(float(wp.get("x", 320.0)), float(wp.get("y", LAND_Y)))


## 活动珠的引擎时间（回放时钟按每珠压缩比线性折算）
func _ball_engine_t(bi: int) -> float:
	var span := _ball_span(bi)
	var dur := maxf(float(_rp["durs"][bi]), 0.001)
	var local_t := clampf(float(_rp["t"]) - float(_rp["starts"][bi]), 0.0, dur)
	return local_t / dur * span


func _ball_span(bi: int) -> float:
	var wps: Array = _rp["balls"][bi]["wps"]
	if wps.is_empty():
		return 0.2
	return maxf(float(wps[wps.size() - 1].get("t", 0.0)), 0.2)


## 珠当前位置：航点间按 g 抛物线解析插值（vy0 由"命中下一航点"反解）
func _ball_pos(bi: int) -> Vector2:
	var wps: Array = _rp["balls"][bi]["wps"]
	if wps.is_empty():
		return Vector2(320, LAND_Y)
	var et := _ball_engine_t(bi)
	var p0: Dictionary = wps[0]
	var pos := Vector2(float(p0.get("x", 320.0)), float(p0.get("y", 0.0)))
	for j in range(wps.size() - 1):
		var a: Dictionary = wps[j]
		var b: Dictionary = wps[j + 1]
		var t0 := float(a.get("t", 0.0))
		var t1 := maxf(float(b.get("t", t0 + 0.001)), t0 + 0.001)
		if et < t1 or j == wps.size() - 2:
			var dt := t1 - t0
			var x0 := float(a.get("x", 0.0))
			var y0 := float(a.get("y", 0.0))
			var vx := (float(b.get("x", x0)) - x0) / dt
			var vy := (float(b.get("y", y0)) - y0 - 0.5 * GRAV * dt * dt) / dt
			var u := clampf(et - t0, 0.0, dt)
			return Vector2(x0 + vx * u, y0 + vy * u + 0.5 * GRAV * u * u)
		pos = Vector2(float(b.get("x", 0.0)), float(b.get("y", 0.0)))
	return pos


func _add_fx(p: Vector2, col: Color, maxr: float, kind := "ring") -> void:
	_fx.append({"p": p, "born": Time.get_ticks_msec(), "col": col, "maxr": maxr,
			"kind": kind})


# ============================================================
# 输入：placing 下点槽位（engine 坐标反解 → 最近槽）
# ============================================================
func _gui_input(ev: InputEvent) -> void:
	if not placing_mode:
		return
	if ev is InputEventMouseButton and ev.pressed \
			and ev.button_index == MOUSE_BUTTON_LEFT:
		var ep := (get_local_mouse_position() - _org) / _sc   # 反解回引擎坐标
		var best := ""
		var best_d := 1e9
		for s: Dictionary in slots:
			var d := ep.distance_to(Vector2(float(s["x"]), float(s["y"])))
			if d < best_d:
				best_d = d
				best = str(s["id"])
		if best != "" and best_d <= 70.0:
			slot_clicked.emit(best)


# ============================================================
# 20 机关程序化字形（G5 §4.2；板面槽 / 库 chips / draft 卡共用）
# 体系语言：A 倍率=×/链/星阵/双桶 · B 增益=草/分岔/加珠/盾/回力/币 ·
# C 特殊=门/沙漏/磁/骰/镜 · D 风险=滴/兽口/赌洞/裂心
# ============================================================
static func draw_item_glyph(ci: CanvasItem, iid: String, c: Vector2, s: float,
		col: Color) -> void:
	var k := s * 0.5
	var lw := maxf(1.2, s * 0.10)
	match str(GLYPHS.get(iid, "dot")):
		"mult_s":    # A 小倍率钉：× 印
			_cross(ci, c, k * 0.6, lw * 1.3, col)
		"mult_b":    # A 大倍率钉：× 印 + 外环（强调大倍率）
			_cross(ci, c, k * 0.5, lw * 1.3, col)
			ci.draw_arc(c, k * 0.85, 0, TAU, 20, col, lw)
		"chain":     # A 连击珠掣：双环相扣（链 +1）
			ci.draw_arc(c + Vector2(-k * 0.32, 0), k * 0.5, 0, TAU, 16, col, lw)
			ci.draw_arc(c + Vector2(k * 0.32, 0), k * 0.5, 0, TAU, 16, col, lw)
		"spike":     # A 尖刺阵：八角星阵
			ci.draw_colored_polygon(UIKit.star_pts(c, k * 0.95, 0.45), col)
		"dbl":       # A 双倍底槽：并排双梯形桶
			for d: float in [-1.0, 1.0]:
				var bx := c + Vector2(d * k * 0.42, 0)
				ci.draw_colored_polygon(PackedVector2Array([
					bx + Vector2(-k * 0.26, -k * 0.55), bx + Vector2(k * 0.26, -k * 0.55),
					bx + Vector2(k * 0.36, k * 0.55), bx + Vector2(-k * 0.36, k * 0.55)]), col)
		"lucky":     # B 幸运角：四叶草
			for d: Vector2 in [Vector2(-1, -1), Vector2(1, -1), Vector2(-1, 1), Vector2(1, 1)]:
				ci.draw_circle(c + d * k * 0.42, k * 0.34, col)
			ci.draw_circle(c, k * 0.16, col)
		"split":     # B 分裂器：一分二岔路
			ci.draw_line(c + Vector2(0, k * 0.7), c, col, lw)
			ci.draw_line(c, c + Vector2(-k * 0.55, -k * 0.6), col, lw)
			ci.draw_line(c, c + Vector2(k * 0.55, -k * 0.6), col, lw)
			ci.draw_circle(c + Vector2(-k * 0.55, -k * 0.6), k * 0.18, col)
			ci.draw_circle(c + Vector2(k * 0.55, -k * 0.6), k * 0.18, col)
		"maker":     # B 加珠器：⊕ 加珠
			ci.draw_arc(c, k * 0.72, 0, TAU, 20, col, lw)
			ci.draw_line(c + Vector2(0, -k * 0.42), c + Vector2(0, k * 0.42), col, lw)
			ci.draw_line(c + Vector2(-k * 0.42, 0), c + Vector2(k * 0.42, 0), col, lw)
		"shield":    # B 护珠罩：盾徽
			var sh := PackedVector2Array([
				c + Vector2(-k * 0.6, -k * 0.62), c + Vector2(k * 0.6, -k * 0.62),
				c + Vector2(k * 0.6, k * 0.05), c, c + Vector2(0, k * 0.68),
				c + Vector2(-k * 0.6, k * 0.05)])
			ci.draw_colored_polygon(sh, Color(col, 0.35))
			var shp := PackedVector2Array(sh)
			shp.append(sh[0])
			ci.draw_polyline(shp, col, lw)
		"boomer":    # B 回力板：人字回旋
			ci.draw_polyline(PackedVector2Array([
				c + Vector2(-k * 0.62, -k * 0.45), c + Vector2(0, k * 0.5),
				c + Vector2(k * 0.62, -k * 0.45)]), col, lw * 1.4)
		"piggy":     # B 存钱罐：投币口硬币
			ci.draw_circle(c, k * 0.72, col)
			ci.draw_arc(c, k * 0.46, 0, TAU, 16, Color(0, 0, 0, 0.45), lw)
			ci.draw_line(c + Vector2(-k * 0.2, -k * 0.55), c + Vector2(k * 0.2, -k * 0.55),
					Color(0, 0, 0, 0.45), lw)
		"warp":      # C 传送门：双旋涡门
			ci.draw_arc(c, k * 0.78, 0.4, TAU - 0.4, 20, col, lw)
			ci.draw_arc(c, k * 0.42, PI * 0.6, PI * 2.2, 14, col, lw)
			ci.draw_circle(c, k * 0.12, col)
		"slow":      # C 缓速场：沙漏
			ci.draw_colored_polygon(PackedVector2Array([
				c + Vector2(-k * 0.55, -k * 0.65), c + Vector2(k * 0.55, -k * 0.65), c]),
				Color(col, 0.35))
			ci.draw_colored_polygon(PackedVector2Array([
				c, c + Vector2(-k * 0.55, k * 0.65), c + Vector2(k * 0.55, k * 0.65)]), col)
		"magnet":    # C 磁石：马蹄磁
			ci.draw_arc(c + Vector2(0, -k * 0.1), k * 0.5, PI, TAU, 14, col, lw * 1.6)
			ci.draw_line(c + Vector2(-k * 0.5, -k * 0.1), c + Vector2(-k * 0.5, k * 0.55),
					col, lw * 1.6)
			ci.draw_line(c + Vector2(k * 0.5, -k * 0.1), c + Vector2(k * 0.5, k * 0.55),
					col, lw * 1.6)
		"reroll":    # C 重掷骰：骰面三点
			ci.draw_style_box(UIKit.flat(Color.TRANSPARENT, col, int(lw * 2.0), int(lw)),
					Rect2(c - Vector2(k * 0.6, k * 0.6), Vector2(k * 1.2, k * 1.2)))
			for d: Vector2 in [Vector2(-0.28, -0.28), Vector2(0, 0), Vector2(0.28, 0.28)]:
				ci.draw_circle(c + Vector2(k * d.x, k * d.y), k * 0.12, col)
		"deflect":   # C 偏转镜：斜置镜面
			ci.draw_arc(c, k * 0.75, 0, TAU, 18, col, lw)
			ci.draw_line(c + Vector2(-k * 0.42, k * 0.42), c + Vector2(k * 0.42, -k * 0.42),
					col, lw * 1.4)
		"parmor":    # D 毒抗镀层：液滴镀膜
			_drop_shape(ci, c, k * 0.5, col)
		"greed":     # D 吞珠兽：兽口尖牙环
			ci.draw_circle(c, k * 0.4, Color(0, 0, 0, 0.5))
			for i in 8:
				var a := TAU * float(i) / 8.0
				var tip := c + Vector2(cos(a), sin(a)) * k * 0.8
				var la := c + Vector2(cos(a + 0.3), sin(a + 0.3)) * k * 0.4
				var ra := c + Vector2(cos(a - 0.3), sin(a - 0.3)) * k * 0.4
				ci.draw_colored_polygon(PackedVector2Array([la, tip, ra]), col)
		"gambler":   # D 赌徒洞：半明半暗赌洞
			ci.draw_arc(c, k * 0.72, 0, TAU, 20, col, lw)
			ci.draw_circle(c, k * 0.5, Color(col, 0.4))
			ci.draw_circle(c, k * 0.16, col)
		"bane":      # D 她的克星：裂心
			ci.draw_circle(c + Vector2(-k * 0.22, -k * 0.2), k * 0.34, col)
			ci.draw_circle(c + Vector2(k * 0.22, -k * 0.2), k * 0.34, col)
			ci.draw_colored_polygon(PackedVector2Array([
				c + Vector2(-k * 0.52, -k * 0.06), c + Vector2(k * 0.52, -k * 0.06),
				c + Vector2(0, k * 0.7)]), col)
			ci.draw_polyline(PackedVector2Array([
				c + Vector2(0, -k * 0.32), c + Vector2(-k * 0.14, -k * 0.04),
				c + Vector2(k * 0.1, k * 0.14), c + Vector2(0, k * 0.48)]),
				Color(0.1, 0.06, 0.1, 0.9), lw)
		_:
			ci.draw_circle(c, k * 0.3, col)


static func _cross(ci: CanvasItem, c: Vector2, r: float, lw: float, col: Color) -> void:
	ci.draw_line(c + Vector2(-r, -r), c + Vector2(r, r), col, lw)
	ci.draw_line(c + Vector2(-r, r), c + Vector2(r, -r), col, lw)


static func _drop_shape(ci: CanvasItem, c: Vector2, s: float, col: Color) -> void:
	ci.draw_colored_polygon(PackedVector2Array([
		c + Vector2(0, -s * 1.55), c + Vector2(-s * 0.8, -s * 0.15),
		c + Vector2(s * 0.8, -s * 0.15)]), col)
	ci.draw_circle(c + Vector2(0, s * 0.2), s, col)


# ============================================================
# 板面画层：全部绘制在被 board.clip_contents 真裁的子层（返修 Bug2）
# 绘制顺序=调用顺序：托盘→框→发口→桶→跑马灯→槽→钉→fx→喷洒→拖尾→珠→连锁泛光
# ============================================================
class BoardCanvas extends Control:
	var host: PachinkoBoard

	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)

	func _draw() -> void:
		_draw_tray()        # A：深绒底 + 同心环带 + 双聚光锥 + 内阴影
		_draw_frame()       # A：板框 + 铆钉 + 金属包角
		_draw_launch_ports()
		_draw_pockets()     # D：7 奖池桶 + 分隔桩
		_draw_marquee()     # D：金桶口跑马灯珠
		_draw_slots()       # C：12 机关槽组合件
		_draw_pegs()        # B：八种钉分型
		_draw_fx()
		_draw_sprays()      # D：进桶金光喷洒
		_draw_trail()       # E：拖尾残影
		_draw_ball()
		_draw_chain_glow()  # F：连锁板缘泛光

	## A：深绒板面（稿 .pk-board：radial 深渐变 + repeating-radial 同心环带 +
	## 顶部聚光锥 .pk-cone + 金桶聚光锥 .pk-goldcone + 上下内阴影）
	func _draw_tray() -> void:
		var felt := UIKit.COL_FELT_LO   # 板底色从毡 token 压暗派生（三主题成立，勿写死）
		var c_center := UIKit.COL_BOARD_BG.lerp(felt, 0.30)   # 稿 color-mix(felt-outer 30%, #0B0913)
		var c_edge := UIKit.COL_BOARD_DEEP.lerp(felt, 0.12)     # 稿 color-mix(felt-outer 12%, #08060F)
		var ctr := Vector2(size.x * 0.5, size.y * 0.30)
		var maxr := Vector2(size.x * 0.55, size.y * 0.75).length() * 1.05
		var n := 22
		for i in n:
			var t := float(i) / float(n)
			draw_circle(ctr, maxr * (1.0 - t), c_edge.lerp(c_center, 1.0 - t))
		# 同心环带（稿 repeating-radial at 50% 36%：白 .05 每 82px 一带）
		var ring_ctr := Vector2(size.x * 0.5, size.y * 0.36)
		var rr := RING_R0
		while rr < maxr * 1.2:
			draw_arc(ring_ctr, rr, 0, TAU, 72, Color(1, 1, 1, 0.05), 2.5)
			rr += RING_STEP
		# 顶部聚光锥（稿 .pk-cone：顶 22 → 底-74，上口 44%~56%，白 .11 → 82% 淡出）
		_cone(size.x * 0.5, 22.0, size.y - 96.0, size.x * 0.06, size.x * 0.5,
				Color(1, 1, 1, 0.11), Color(1, 1, 1, 0.0))
		# 金桶聚光锥（稿 .pk-goldcone：金桶上方 160×128，透明 → gold 20%）
		_cone(size.x * 0.5, size.y - 196.0, 128.0, 6.4, 80.0,
				Color(UIKit.COL_PRIZE, 0.0), Color(UIKit.COL_PRIZE, 0.20))
		# 顶部内阴影（稿 inset 0 12px 34px black .5）
		for i in 8:
			draw_rect(Rect2(0, float(i) * 4.0, size.x, 4.2),
					Color(0, 0, 0, 0.30 * (1.0 - float(i) / 8.0)))
		# 底部内阴影（稿 inset 0 -8px 26px black .42）
		for i in 6:
			draw_rect(Rect2(0, size.y - float(i + 1) * 4.2, size.x, 4.2),
					Color(0, 0, 0, 0.26 * (1.0 - float(i) / 6.0)))
		UIKit.draw_vignette(self, Vector2(size.x * 0.5, size.y * 0.42), maxr * 0.98,
				Color(0, 0, 0, 0.30))

	## 锥形聚光（稿 clip-path 多边形 + 纵向渐隐）：切片梯形近似
	func _cone(cx: float, y0: float, h: float, hw0: float, hw1: float,
			col0: Color, col1: Color) -> void:
		var steps := 14
		for i in steps:
			var f0 := float(i) / float(steps)
			var f1 := float(i + 1) / float(steps)
			var y_a := y0 + h * f0
			var y_b := y0 + h * f1
			var w_a := lerpf(hw0, hw1, f0)
			var w_b := lerpf(hw0, hw1, f1)
			draw_colored_polygon(PackedVector2Array([
				Vector2(cx - w_a, y_a), Vector2(cx + w_a, y_a),
				Vector2(cx + w_b, y_b), Vector2(cx - w_b, y_b)]),
				col0.lerp(col1, (f0 + f1) * 0.5))

	## A：板框（稿 .pk-board border 3px #3A3444 + 外缘白 .14 + 内缘白 .09）+
	## 铆钉深框（稿注"金属包角+铆钉深框"）+ 四角金属包角（稿 .pk-corn 17px 2.5px #99A2B2）
	func _draw_frame() -> void:
		var r := Rect2(Vector2.ZERO, size)
		# HIG B8：板体 1px 不透明分隔外框 + elev-1 轻投影（板外 2px 半透明深色圆角描边近似）
		draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(0, 0, 0, 0.18), 14, 2), r.grow(2.0))
		draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_SEPARATOR_OPAQUE, 14, 1),
				r.grow(0.5))
		draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.14), 14, 1), r.grow(1.0))
		draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_BOARD_FRAME, 14, 3), r)
		draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.09), 10, 1.5), r.grow(-3.0))
		# 铆钉：框中圈均布小帽钉（程序化，对稿注"铆钉深框"）
		var inset := 8.0
		var step := 46.0
		var x := inset + 16.0
		while x < size.x - inset - 10.0:
			_rivet(Vector2(x, inset))
			_rivet(Vector2(x, size.y - inset))
			x += step
		var y := inset + 16.0
		while y < size.y - inset - 10.0:
			_rivet(Vector2(inset, y))
			_rivet(Vector2(size.x - inset, y))
			y += step
		# 四角金属包角（稿 .pk-corn：L 形 2.5px，外角圆弧，内缩 4px）
		var m := 4.0
		var ln := 17.0
		var rad := 8.0
		for csv: Array in [[Vector2(m, m), Vector2(1, 1)],
				[Vector2(size.x - m, m), Vector2(-1, 1)],
				[Vector2(size.x - m, size.y - m), Vector2(-1, -1)],
				[Vector2(m, size.y - m), Vector2(1, -1)]]:
			var org: Vector2 = csv[0]
			var sv: Vector2 = csv[1]
			_corner_legs(org, sv, ln, rad, Color(0, 0, 0, 0.5), Vector2(1, 1))   # 落影
			_corner_legs(org, sv, ln, rad, UIKit.COL_BOARD_CORNER, Vector2.ZERO)

	func _corner_legs(org: Vector2, sv: Vector2, ln: float, rad: float, col: Color,
			off: Vector2) -> void:
		var a0 := 0.0
		if sv.x > 0.0 and sv.y > 0.0:
			a0 = PI
		elif sv.x < 0.0 and sv.y > 0.0:
			a0 = PI * 1.5
		elif sv.x < 0.0 and sv.y < 0.0:
			a0 = 0.0
		else:
			a0 = PI * 0.5
		draw_arc(org + Vector2(rad * sv.x, rad * sv.y) + off, rad, a0, a0 + PI * 0.5, 8,
				col, 2.5)
		draw_line(org + Vector2(0, rad * sv.y) + off, org + Vector2(0, ln * sv.y) + off,
				col, 2.5)
		draw_line(org + Vector2(rad * sv.x, 0) + off, org + Vector2(ln * sv.x, 0) + off,
				col, 2.5)

	func _rivet(p: Vector2) -> void:
		draw_circle(p + Vector2(0.5, 0.8), 1.9, Color(0, 0, 0, 0.45))
		draw_circle(p, 1.9, UIKit.COL_BOARD_CORNER.darkened(0.15))
		draw_circle(p - Vector2(0.4, 0.5), 0.7, Color(1, 1, 1, 0.6))

	## 发射位三口（稿 .pk-launch：半胶囊口 + 横向导光线；回放当前发口亮 accent=.on）
	func _draw_launch_ports() -> void:
		var gy := host.to_local_board(Vector2(0, 1.0)).y - 2.0
		draw_line(Vector2(26.0, gy), Vector2(size.x - 26.0, gy), Color(1, 1, 1, 0.16), 2.0)
		for x: float in LAUNCH_XS:
			var lp := host.to_local_board(Vector2(x, 1.0))
			var w := 25.0 * host._sc
			var h := 11.0 * host._sc
			var on := absf(x - host._launch_on) < 0.5
			UIKit.draw_radial_glow(self, lp + Vector2(0, h * 0.5),
					w * (1.1 if on else 0.9), Color(UIKit.COL_HER, 0.35 if on else 0.16), 8)
			var sb := UIKit.flat(Color(UIKit.COL_HER, 0.95) if on else Color(1, 1, 1, 0.14),
					Color(1, 1, 1, 0.42) if not on else Color.TRANSPARENT, 0, 1)
			sb.corner_radius_bottom_left = int(h * 0.55)
			sb.corner_radius_bottom_right = int(h * 0.55)
			draw_style_box(sb, Rect2(lp - Vector2(w * 0.5, 0), Vector2(w, h)))

	## D：底槽奖池化（稿 .pk-pockets：梯形桶 + 倍率大字 + 两端更高更暗 +
	## 中央 3× 金桶发光 + 进桶下压回弹；桶高 50/60/62 板局部 px 对稿 .b/.outer/.hot）
	func _draw_pockets() -> void:
		var now := Time.get_ticks_msec()
		var span := (WALL_R - WALL_L) / float(SLOT_MULTS.size())
		var bot_y := host.to_local_board(Vector2(0, POCKET_BOT)).y + 1.0
		for i in SLOT_MULTS.size():
			var mult := float(SLOT_MULTS[i])
			var hot := i == 3
			var outer := i == 0 or i == SLOT_MULTS.size() - 1
			var bh := 62.0 if hot else (60.0 if outer else 50.0)
			var press := 0.0
			if not host._bucket_press.is_empty() \
					and int(host._bucket_press.get("i", -1)) == i:
				var u := clampf(float(now - int(host._bucket_press.get("ms", 0))) / 420.0,
						0.0, 1.0)
				press = sin(u * PI) * 4.0   # 参考模式 6：桶体下压 4px 回弹
			var cx := host.to_local_board(Vector2(WALL_L + span * (float(i) + 0.5), 0.0)).x
			var half_w := (span - 4.0) * host._sc * 0.5
			var top_y := bot_y - bh + press
			var tw := half_w * 0.82   # 稿 clip-path 9% 内收梯形口
			if hot:
				# 金桶背后光晕（稿 .hot drop-shadow gold .65）
				UIKit.draw_radial_glow(self, Vector2(cx, bot_y - bh * 0.45),
						half_w * 1.6, Color(UIKit.COL_PRIZE, 0.30), 10)
			_draw_bucket_body(cx, top_y, bot_y, half_w, tw, hot, outer)
			# 桶口沿线（稿 border-top 2px white .30 / .hot white .65）
			draw_line(Vector2(cx - tw, top_y), Vector2(cx + tw, top_y),
					Color(1, 1, 1, 0.65 if hot else 0.30), 2.0)
			# 倍率大字（稿 .b 14px mono 800；壳无 mono 字库 → 合成粗体近似，登记偏差）
			var fs := 15 if hot else 14
			var tcol := Color("3a2a10") if hot \
					else Color(1, 1, 1, 0.92)
			draw_string(UIKit.font_bold(),
					Vector2(cx - half_w, (top_y + bot_y) * 0.5 + fs * 0.36),
					_fmt_mult(mult), HORIZONTAL_ALIGNMENT_CENTER, half_w * 2.0, fs, tcol)
		# 分隔桩金属帽（稿 .stk：白→C9CED8→78808F 小圆帽 + 投影）
		for sp in range(1, SLOT_MULTS.size()):
			var c := host.to_local_board(Vector2(WALL_L + span * float(sp), SEP_Y))
			var rr := SEP_R * host._sc
			draw_circle(c + Vector2(0, rr * 0.25), rr, Color(0, 0, 0, 0.5))
			draw_circle(c, rr, UIKit.COL_BOARD_METAL_LO)
			draw_circle(c, rr * 0.7, UIKit.COL_BOARD_METAL_HI)
			draw_arc(c - Vector2(rr * 0.1, rr * 0.1), rr * 0.4, PI * 0.8, PI * 1.5, 8,
					Color(1, 1, 1, 0.65), 1.0)

	## 桶身梯形切片渐变（稿 .b：white .13 → black .5@34% → black .72；
	## .outer 更暗、.hot 金渐变 #F2D27A→gold→#9A751E）
	func _draw_bucket_body(cx: float, top_y: float, bot_y: float, hw: float, tw: float,
			hot: bool, outer: bool) -> void:
		var c0 := Color(1, 1, 1, 0.13)
		var c1 := Color(0, 0, 0, 0.50)
		var c2 := Color(0, 0, 0, 0.72)
		if hot:
			c0 = Color("f2d27a")
			c1 = UIKit.COL_PRIZE
			c2 = Color("9a751e")
		elif outer:
			c0 = Color(1, 1, 1, 0.08)
			c1 = Color(0, 0, 0, 0.55)
			c2 = Color(0.023, 0.016, 0.047, 0.85)
		var steps := 10
		for i in steps:
			var f0 := float(i) / float(steps)
			var f1 := float(i + 1) / float(steps)
			var y_a := lerpf(top_y, bot_y, f0)
			var y_b := lerpf(top_y, bot_y, f1)
			var col: Color
			if f0 < 0.34:
				col = c0.lerp(c1, f0 / 0.34)
			else:
				col = c1.lerp(c2, (f0 - 0.34) / 0.66)
			var w_a := lerpf(tw, hw, f0)
			var w_b := lerpf(tw, hw, f1)
			draw_colored_polygon(PackedVector2Array([
				Vector2(cx - w_a, y_a), Vector2(cx + w_a, y_a),
				Vector2(cx + w_b, y_b), Vector2(cx - w_b, y_b)]), col)

	## 金桶口跑马灯珠（稿 .pk-marquee：8 珠 112px 宽隔一亮，参考模式 7 灯泡跑马灯）
	func _draw_marquee() -> void:
		var hot_top := host.to_local_board(Vector2(0, POCKET_BOT)).y + 1.0 - 62.0
		var y := hot_top - 6.0
		var n := 8
		var w := 112.0
		var x0 := size.x * 0.5 - w * 0.5
		for i in n:
			var c := Vector2(x0 + w * float(i) / float(n - 1), y)
			var lit := i % 2 == 0
			if lit:
				UIKit.draw_radial_glow(self, c, 5.0, Color(UIKit.COL_PRIZE, 0.5), 6)
			draw_circle(c, 2.5, UIKit.COL_PRIZE if lit else Color(1, 1, 1, 0.18))

	## C：机关槽组合件（稿 .pk-slot：空槽=凹版暗刻插座 + "+" 记号（批三弃白虚线框）；
	## 上阵件=底座 + 四螺栓 + 品质色环 + 居中字形 + 件名小字；碰撞体 r=16 §3.1）
	func _draw_slots() -> void:
		for s: Dictionary in host.slots:
			var c := host.to_local_board(Vector2(float(s["x"]), float(s["y"])))
			var rr := 16.0 * host._sc   # G5 §3.1 机关碰撞体 r=16
			var item_v: Variant = s.get("item_id")
			var iid: String = item_v if item_v is String else ""
			var empty := iid == ""
			if empty:
				# 凹版暗刻插座（稿 .pk-slot.empty 黑 .38 底 + 内阴影）
				draw_circle(c + Vector2(0, rr * 0.12), rr, Color(0, 0, 0, 0.26))
				draw_circle(c, rr, Color(0, 0, 0, 0.38))
				draw_arc(c, rr - 0.5, 0, TAU, 28, Color(0, 0, 0, 0.5), 1.5)
				draw_arc(c, rr * 0.72, PI * 0.15, PI * 0.85, 16, Color(1, 1, 1, 0.10), 1.0)
				# "+" 记号（稿 .empty::after 13px 800 white .40）
				var pl := rr * 0.32
				draw_line(c + Vector2(-pl, 0), c + Vector2(pl, 0), Color(1, 1, 1, 0.40), 1.6)
				draw_line(c + Vector2(0, -pl), c + Vector2(0, pl), Color(1, 1, 1, 0.40), 1.6)
				if host.placing_mode and str(s.get("id", "")) == host.pending_slot:
					# 传送门待配对态（批6.5 UX 原功能保留）：金环 + 金晕 + 字样
					UIKit.draw_radial_glow(self, c, rr * 2.0, Color(UIKit.COL_FX_GOLD, 0.30), 8)
					draw_arc(c, rr + 1.5, 0, TAU, 28, UIKit.COL_FX_GOLD, 2.0)
					draw_string(UIKit.font_bold(), c + Vector2(0, rr + 10.0), "待配对",
							HORIZONTAL_ALIGNMENT_CENTER, rr * 4.0, 8, UIKit.COL_FX_GOLD)
				elif host.placing_mode and host.selected_item != "":
					# 点选上阵态（稿 .empty.target：accent 外环 + 光晕 + "空槽"）
					UIKit.draw_radial_glow(self, c, rr * 1.9, Color(UIKit.COL_HER, 0.28), 8)
					draw_arc(c, rr + 1.0, 0, TAU, 28, Color(UIKit.COL_HER, 0.85), 2.0)
					draw_string(UIKit.font_bold(), c + Vector2(0, rr + 10.0), "空槽",
							HORIZONTAL_ALIGNMENT_CENTER, rr * 4.0, 7,
							UIKit.COL_HER.lerp(Color.WHITE, 0.4))
			else:
				var d: Dictionary = host.catalog.get(iid, {}) \
						if host.catalog.get(iid, {}) is Dictionary else {}
				var qcol := _tier_col(str(d.get("tier", "C")))
				# 底座（稿 .filled radial #3A3448→#241F30）
				draw_circle(c + Vector2(0, rr * 0.18), rr, Color(0, 0, 0, 0.45))
				draw_circle(c, rr, UIKit.COL_BOARD_SLOT_LO)
				draw_circle(c - Vector2(0, rr * 0.08), rr * 0.66, UIKit.COL_BOARD_SLOT_HI)
				# 四螺栓点（稿 4× radial 白 .55 对角分布）
				for dir: Vector2 in [Vector2(-1, -1), Vector2(1, -1),
						Vector2(-1, 1), Vector2(1, 1)]:
					draw_circle(c + dir * rr * 0.68, maxf(1.3, rr * 0.09),
							Color(1, 1, 1, 0.55))
				# 品质色环 + 同色微光（稿 border 2px 品质色 + glow）
				UIKit.draw_radial_glow(self, c, rr * 1.7, Color(qcol, 0.22), 8)
				draw_arc(c, rr - 0.8, 0, TAU, 28, qcol, 2.0)
				# 居中主题字形（白，参考模式 5"描边插画风图标"）
				PachinkoBoard.draw_item_glyph(self, iid, c, rr * 1.3, Color.WHITE)
				# 件名小字（稿 .filled small 6.5px white .78；沿用 catalog 名）
				var nm_txt := str(d.get("name", iid))
				draw_string(UIKit.font(), Vector2(c.x - rr * 2.4, c.y + rr + 9.0), nm_txt,
						HORIZONTAL_ALIGNMENT_CENTER, rr * 4.8, 8, Color(1, 1, 1, 0.92))
				if host.placing_mode:
					# 换件提示环（原功能：金=可换件 / 蓝=本件被选）
					var sel_col := Color(UIKit.COL_FX_GOLD, 0.9) \
							if host.selected_item != "" else Color(UIKit.COL_ME, 0.9)
					draw_arc(c, rr + 2.5, 0, TAU, 28, sel_col, 1.5)

	func _tier_col(tier: String) -> Color:
		match tier:
			"A":
				return UIKit.COL_PRIZE
			"B":
				return UIKit.COL_HER
			"D":
				return UIKit.COL_WIN
		return UIKit.COL_ME   # C

	func _fmt_mult(v: float) -> String:
		return str(int(v)) if absf(v - roundf(v)) < 0.001 else "%.1f" % v

	## B：八种钉 gadget 分型（稿 .pk-pegs 八钉全出镜；参考模式 2/3/4）
	func _draw_pegs() -> void:
		var anim_t := -1.0 if host._drop_anim.is_empty() else float(host._drop_anim["t"])
		var step := float(host._drop_anim.get("step", 0.2)) \
				if not host._drop_anim.is_empty() else 0.0
		var swing_t := _current_swing_t()
		var replaying := not host._rp.is_empty() and not bool(host._rp.get("done", false))
		var now := Time.get_ticks_msec()
		for i in host.pegs.size():
			var pg: Dictionary = host.pegs[i]
			var kind := str(pg.get("kind", "peg"))
			var p := host.to_local_board(Vector2(float(pg["x"]), float(pg["y"])))
			var rr := float(pg.get("r", 9.0)) * host._sc
			# 摆钉动画：逐颗从上方砸落（offset -60 → 0，末端回弹）
			if anim_t >= 0.0:
				var pr := clampf((anim_t - step * float(i)) / 0.35, 0.0, 1.0)
				if pr <= 0.0:
					continue
				var ease_p := 1.0 - pow(1.0 - pr, 3.0)
				p.y -= (1.0 - ease_p) * 60.0 * host._sc
			var lit := now - int(host._peg_hits.get(i, -99999)) < 260
			match kind:
				"fence":
					_draw_fence(p, rr, lit)
				"swing":
					_draw_swing(p, rr, swing_t, replaying)
				"poison":
					_draw_poison(p, rr, lit)
				"void":
					# 非回放时旋涡是常驻装饰动效；reduce_motion 下冻结（§2.8 持续动效分级）
					var void_t := swing_t if replaying else \
							(0.0 if LuxButton.reduce_motion else float(now) / 1000.0 * 0.6)
					_draw_void(p, rr, void_t)
				"ghost":
					if host.round_no < GHOST_FROM:
						# 未显形：虚线轮廓 + 低透明填充、无投影（稿 .peg.ghost）
						draw_circle(p, rr, Color(1, 1, 1, 0.12))
						_draw_dashed_circle(p, rr, Color(1, 1, 1, 0.48))
					else:
						_draw_peg_cap(p, rr, lit)
				"sling":
					_draw_sling(p, rr, lit)
				"deflector":
					_draw_deflector(p, rr)
				_:
					_draw_peg_cap(p, rr, lit)
			if lit:
				# 命中亮起外罩（参考模式 9 三件套；外扩光环走 _fx ring）
				UIKit.draw_radial_glow(self, p, rr * 2.0, Color(1, 1, 1, 0.30), 6)

	## 普通钉=金属帽双层圆（参考模式 2：外环深灰 + 帽面亮金属 + 左上高光弧 + 触地投影）
	func _draw_peg_cap(p: Vector2, rr: float, lit := false) -> void:
		draw_circle(p + Vector2(0, rr * 0.3), rr, Color(0, 0, 0, 0.45))
		draw_circle(p, rr, UIKit.COL_BOARD_METAL_LO)
		draw_circle(p, rr * 0.82, Color(1, 1, 1, 0.96) if lit else UIKit.COL_BOARD_METAL_HI)
		draw_arc(p - Vector2(rr * 0.12, rr * 0.12), rr * 0.5, PI * 0.8, PI * 1.5, 10,
				Color(1, 1, 1, 0.7), maxf(1.1, rr * 0.16))

	## 毒钉（稿 .peg.poison：深绿描边 + 绿帽 + 液滴刻记 + 微绿光晕）
	func _draw_poison(p: Vector2, rr: float, lit: bool) -> void:
		draw_circle(p + Vector2(0, rr * 0.3), rr, Color(0, 0, 0, 0.45))
		UIKit.draw_radial_glow(self, p, rr * 1.9, Color(UIKit.COL_BOARD_POISON_HI, 0.30), 8)
		draw_circle(p, rr, UIKit.COL_BOARD_POISON_LO)
		draw_circle(p, rr * 0.8, UIKit.COL_BOARD_POISON_HI.lightened(0.3) if lit else UIKit.COL_BOARD_POISON_HI)
		draw_circle(p - Vector2(rr * 0.16, rr * 0.18), rr * 0.26, Color("e2f6d4"))
		PachinkoBoard._drop_shape(self, p + Vector2(0, rr * 0.02), rr * 0.30,
				Color(0.08, 0.24, 0.06, 0.85))

	## 黑洞钉（稿 .peg.void：紫黑旋涡 + 周暗晕 + 吸入弧，参考模式 4）
	func _draw_void(p: Vector2, rr: float, vt: float) -> void:
		draw_circle(p, rr * 2.1, Color(0.07, 0.03, 0.12, 0.40))   # 周围板面变暗晕
		UIKit.draw_radial_glow(self, p, rr * 1.7, Color(UIKit.COL_BOARD_VOID_HI, 0.20), 8)
		draw_circle(p, rr, Color(0.02, 0.012, 0.03, 0.98))
		draw_arc(p, rr * 1.1, 0, TAU, 24, UIKit.COL_BOARD_VOID_HI, maxf(1.2, rr * 0.14))
		for arm in 2:
			var a0 := PI * float(arm) + vt * 1.7
			for k in 3:
				var ra := rr * (0.30 + 0.26 * float(k))
				draw_arc(p, ra, a0 + float(k) * 1.15, a0 + float(k) * 1.15 + 1.15, 8,
						Color(UIKit.COL_BOARD_VOID_MID.lightened(0.25), 0.85 - 0.18 * float(k)),
						maxf(1.0, rr * 0.13))
		# 吸入粒子弧
		draw_arc(p, rr * 1.42, vt * 2.3 + 2.6, vt * 2.3 + 3.9, 10, Color(UIKit.COL_BOARD_VOID_HI, 0.45),
				maxf(1.0, rr * 0.12))

	## 弹弓钉（稿 .peg.sling：红/橙方帽 + 白人字刻印）
	func _draw_sling(p: Vector2, rr: float, lit: bool) -> void:
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.4), Color.TRANSPARENT, int(rr * 0.7)),
				Rect2(p - Vector2(rr, rr) * 0.95 + Vector2(0, rr * 0.3),
						Vector2(rr, rr) * 1.9))
		draw_style_box(UIKit.flat(UIKit.COL_BOARD_SLING_HI if lit else UIKit.COL_BOARD_SLING_LO, Color("7a241a"),
				int(rr * 0.7), 1), Rect2(p - Vector2(rr, rr) * 0.95, Vector2(rr, rr) * 1.9))
		var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.35),
				maxi(int(rr * 0.7) - 1, 1), 1)
		hi.border_width_left = 0
		hi.border_width_right = 0
		hi.border_width_bottom = 0
		draw_style_box(hi,
				Rect2(p - Vector2(rr, rr) * 0.95, Vector2(rr, rr) * 1.9).grow(-1.0))
		draw_polyline(PackedVector2Array([
			p + Vector2(-rr * 0.42, rr * 0.28), p + Vector2(0, -rr * 0.32),
			p + Vector2(rr * 0.42, rr * 0.28)]), Color(1, 1, 1, 0.95),
			maxf(1.4, rr * 0.2))

	## 栅栏（稿 .peg.fence：横杆渐变 + 两端固定螺栓点）
	func _draw_fence(p: Vector2, rr: float, lit: bool) -> void:
		var half := FENCE_HALF * host._sc
		draw_style_box(UIKit.flat(Color(0, 0, 0, 0.4), Color.TRANSPARENT, 4),
				Rect2(p - Vector2(half, rr * 0.55) + Vector2(0, rr * 0.35),
						Vector2(half * 2.0, rr * 1.1)))
		draw_style_box(UIKit.flat((UIKit.COL_BOARD_METAL_HI if lit else UIKit.COL_BOARD_METAL_LO).darkened(0.25),
				Color(0, 0, 0, 0.55), 4, 1),
				Rect2(p - Vector2(half, rr * 0.55), Vector2(half * 2.0, rr * 1.1)))
		var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.5), 3, 1)
		hi.border_width_left = 0
		hi.border_width_right = 0
		hi.border_width_bottom = 0
		draw_style_box(hi, Rect2(p - Vector2(half * 0.92, rr * 0.4),
				Vector2(half * 1.84, rr * 0.6)))
		for sx: float in [-1.0, 1.0]:
			var bp := p + Vector2(sx * (half - rr * 0.5), 0)
			draw_circle(bp, rr * 0.3, UIKit.COL_BOARD_METAL_EDGE)
			draw_circle(bp - Vector2(0, rr * 0.08), rr * 0.12, Color(1, 1, 1, 0.5))

	## 摆动钉=风车（稿 .peg.spin 四象限风车 + 外柔光环；回放中带滞后残影）
	func _draw_swing(p: Vector2, rr: float, swing_t: float, replaying: bool) -> void:
		if replaying:
			for k: float in [0.12, 0.24]:
				var aa := deg_to_rad(SWING_AMP_DEG) \
						* sin(TAU * (swing_t - k) / SWING_PERIOD)
				_draw_windmill(p, rr, aa, 0.16 if k < 0.2 else 0.08)
		var ang := deg_to_rad(SWING_AMP_DEG) * sin(TAU * swing_t / SWING_PERIOD)
		_draw_windmill(p, rr, ang, 1.0)
		draw_circle(p, rr * 0.42, Color("3a4050"))   # 稿 .spin::after 深毂
		draw_arc(p - Vector2(rr * 0.08, rr * 0.08), rr * 0.2, PI, TAU, 8,
				Color(1, 1, 1, 0.35), 1.0)

	func _draw_windmill(p: Vector2, rr: float, ang: float, alpha: float) -> void:
		for q in 4:
			var a := ang + TAU * float(q) / 4.0
			var tip := p + Vector2(cos(a), sin(a)) * rr * 1.12
			var side := p + Vector2(cos(a + PI * 0.5), sin(a + PI * 0.5)) * rr * 0.55
			var col := Color("f2f5fa") if q % 2 == 0 else Color("7e8698")
			col.a = alpha
			draw_colored_polygon(PackedVector2Array([p, tip, side]), col)
		draw_arc(p, rr * 1.32, 0, TAU, 22, Color(1, 1, 1, 0.13 * alpha), rr * 0.45)

	## 斜面钉（稿 .peg.ramp：-12° 木纹长条 #A98B68/#8F7250 交替 + 端头金属圆帽；
	## 视觉条长略溢出碰撞圆（引擎 r=9 圆碰撞 §3.1），对稿 46px 长条比例）
	func _draw_deflector(p: Vector2, rr: float) -> void:
		var half := rr * 1.35
		draw_set_transform(p, -0.21, Vector2.ONE)
		draw_rect(Rect2(-half, -rr * 0.5, half * 2.0, rr), Color(0, 0, 0, 0.35))
		var x := -half
		while x < half:
			var seg := minf(4.5 * host._sc, half - x)
			draw_rect(Rect2(x, -rr * 0.5, seg + 0.5, rr),
					Color("a98b68") if fmod(x, 9.0) < 4.5 else Color("8f7250"))
			x += seg
		draw_rect(Rect2(-half, -rr * 0.5, half * 2.0, rr), Color(0, 0, 0, 0.5), false, 1.0)
		for sx: float in [-1.0, 1.0]:
			var cp := Vector2(sx * (half + rr * 0.1), 0)
			draw_circle(cp + Vector2(0, rr * 0.2), rr * 0.55, Color(0, 0, 0, 0.4))
			draw_circle(cp, rr * 0.55, UIKit.COL_BOARD_METAL_HI)
			draw_circle(cp - Vector2(rr * 0.12, rr * 0.12), rr * 0.2, Color(1, 1, 1, 0.7))
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)

	func _draw_dashed_circle(p: Vector2, rr: float, col: Color) -> void:
		var n := 10
		for i in n:
			var a0 := TAU * float(i) / float(n)
			draw_arc(p, rr, a0, a0 + TAU / float(n) * 0.5, 5, col, 1.5 * host._sc)

	func _current_swing_t() -> float:
		if not host._rp.is_empty() and not bool(host._rp.get("done", false)):
			var bi := host._active_ball()
			if bi >= 0:
				return host._ball_engine_t(bi)
		return 0.0

	## 瞬态涟漪（kind 分型：ring=双环涟漪 / dust=钉雨尘土 / launch=发射闪光 / implode=吞珠内爆）
	func _draw_fx() -> void:
		var now := Time.get_ticks_msec()
		for f: Dictionary in host._fx:
			var age := float(now - int(f["born"])) / 1000.0
			var k := clampf(age / 0.45, 0.0, 1.0)
			var col: Color = f["col"]
			col.a *= (1.0 - k)
			var lp := host.to_local_board(f["p"])
			var rad := (6.0 + float(f["maxr"]) * k) * host._sc
			match str(f.get("kind", "ring")):
				"ring":
					# 双环涟漪（E：落珠涟漪加强）
					draw_arc(lp, rad, 0, TAU, 24, col, 2.4 * host._sc)
					draw_arc(lp, rad * 0.62, 0, TAU, 20, Color(col, col.a * 0.7),
							1.6 * host._sc)
				"dust":
					# 落钉尘土（§10 钉逐颗砸落+尘土）：横向散开三点
					for d in 3:
						var off := Vector2(float(d - 1) * float(f["maxr"]) * 0.5 * k,
								-3.0 * k * float(d % 2))
						draw_circle(lp + off, maxf(1.0, 4.5 - 3.0 * k) * host._sc, col)
				"launch":
					# 发射闪光（稿注：发射口 .on 光）：光环 + 上冲光楔
					draw_arc(lp, rad * 0.5, 0, TAU, 18, col, 2.0 * host._sc)
					var w := 10.0 * host._sc
					draw_colored_polygon(PackedVector2Array([
						lp + Vector2(-w, 0), lp + Vector2(w, 0),
						lp + Vector2(0, -rad * 1.6)]), col)
				"implode":
					# 吞珠暗色内爆（参考模式 4 黑洞语言）：收缩暗盘 + 内吸点
					var rr2 := (1.0 - k) * float(f["maxr"]) * host._sc
					draw_circle(lp, rr2, col)
					for d in 6:
						var a := TAU * float(d) / 6.0 + k * 2.4
						draw_circle(lp + Vector2(cos(a), sin(a)) * rr2, 1.6 * host._sc,
								Color(0.05, 0.03, 0.09, col.a))
				_:
					draw_arc(lp, rad, 0, TAU, 24, col, 2.4 * host._sc)

	## 进桶金光喷洒粒子（D：重力抛洒小金粒）
	func _draw_sprays() -> void:
		var now := Time.get_ticks_msec()
		for f: Dictionary in host._sprays:
			var age := float(now - int(f["born"])) / 650.0
			var col: Color = f["col"]
			col.a = 1.0 - age
			draw_circle(host.to_local_board(f["p"]),
					maxf(1.0, 3.4 * (1.0 - age)) * host._sc * 1.2, col)

	## 金珠拖尾残影（参考模式 8：8~12 节渐大渐淡串，颜色随连锁段 低白/中金/高品红）
	func _draw_trail() -> void:
		var now := Time.get_ticks_msec()
		var seg_col := Color(1, 1, 1, 1)
		if host._rp_chain >= 6:
			seg_col = UIKit.COL_BOARD_TRAIL
		elif host._rp_chain >= 3:
			seg_col = UIKit.COL_FX_GOLD
		for f: Dictionary in host._trail:
			var age := float(now - int(f["ms"])) / 380.0
			if age >= 1.0:
				continue
			var k := 1.0 - age   # 越新越大越浓
			var col := seg_col
			col.a = 0.45 * k
			draw_circle(host.to_local_board(f["p"]), (1.2 + 3.6 * k) * host._sc, col)

	## 发光珠（accent 实心 + 光晕 + 内高光；连锁升温向金珠靠拢——稿 .pk-ball 金珠语言）
	func _draw_ball() -> void:
		if host._rp.is_empty():
			return
		var balls: Array = host._rp["balls"]
		for i in balls.size():
			var pos: Vector2
			var done := host._ball_done(i, host._ball_engine_t(i))
			var active := host._active_ball() == i
			var started := float(host._rp["t"]) >= float(host._rp["starts"][i])
			if not started:
				continue
			if done or not active:
				pos = host.to_local_board(host._ball_end_pos(i))
			else:
				pos = host.to_local_board(host._ball_pos(i))
			var rr := 10.0 * host._sc
			var bcol := UIKit.COL_HER.lerp(UIKit.COL_FX_GOLD,
					clampf(float(host._rp_chain) / 6.0, 0.0, 0.75))
			UIKit.draw_radial_glow(self, pos, rr * 2.6, Color(bcol, 0.35), 10)
			draw_circle(pos, rr, bcol)
			draw_circle(pos - Vector2(rr * 0.3, rr * 0.34), rr * 0.32, Color(1, 1, 1, 0.6))

	## F：连锁板缘金光脉冲（稿注"连锁泛金光"；向板内涨圈避免越界）
	func _draw_chain_glow() -> void:
		var now := Time.get_ticks_msec()
		if now >= host._glow_until or host._glow_level < 3:
			return
		var k := clampf(float(host._glow_until - now) / 700.0, 0.0, 1.0)   # 尾段淡出
		var amp := clampf(float(host._glow_level) / 6.0, 0.5, 1.0) * k
		var ph := fmod(float(now), 480.0) / 480.0
		var r := Rect2(Vector2.ZERO, size)
		for i in 3:
			var t := fmod(ph + float(i) / 3.0, 1.0)
			var col := Color(UIKit.COL_FX_GOLD, amp * (1.0 - t) * 0.55)
			draw_style_box(UIKit.flat(Color.TRANSPARENT, col, 13, 3),
					r.grow(-1.0 - t * 6.0))
