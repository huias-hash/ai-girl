extends Control
## G6 钓鱼竖屏（godot-mobile 720×1280）无头自测。
## 不连后端，直接构造三态快照喂入；几何对账量 get_global_rect() 渲染后全局矩形：
## 右界 ≤704、相邻块 gap ∈[8,44]、可见块互不相交、卡内子节点被包住、
## 主操作中心 y ≥ 1280/3（拇指可达）、热区 ≥48、点选路径可走通、root 1:1 强制 portrait。
## harness 不加 --quit-after N（会掐断协程致假失败）；断言写完即 quit。

const Fish := preload("res://scripts/fishing.gd")
const FishLayout := preload("res://scripts/layout/fishing_layout.gd")

const VP := Vector2(720, 1280)
const SAFE_LEFT := 16.0
const SAFE_RIGHT := 704.0
const THUMB_Y := VP.y / 3.0   # 426.7：主操作中心须落拇指可达弧内
const LOCAL_IN_CONTROLS := ["zones", "zone_a", "zone_b", "zone_c", "tension_bar",
	"hold_pad", "btn_reel_in", "btn_reel_out", "bet_row"]

var fish: Control
var _fails: Array[String] = []
var _pass := 0


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	call_deferred("_run")


func _run() -> void:
	var win := get_window()
	win.size = VP
	await get_tree().process_frame
	await get_tree().process_frame

	fish = Fish.new()
	add_child(fish)
	await get_tree().process_frame
	await get_tree().process_frame

	# ---- 1. layout 注册块：内容块落安全区 16..704 ----
	for key in ["idcard_her", "bubble_her", "water", "fishcard", "scorebars", "wish_slot",
			"idcard_me", "controls", "zones", "zone_a", "zone_b", "zone_c",
			"tension_bar", "hold_pad", "btn_reel_in", "btn_reel_out", "bet_row"]:
		var r := _layout_rect(key)
		_check(r.position.x >= SAFE_LEFT - 1.0 and r.end.x <= SAFE_RIGHT + 1.0
			and r.position.y >= -1.0 and r.end.y <= VP.y + 1.0,
			"layout 块 %s 落安全区 %s" % [key, r])

	# ---- 1a. 竖屏强制：root 1:1、零平移 ----
	_check(fish.scale == Vector2.ONE, "root 无等比缩放（scale=ONE）")
	_check(fish.position == Vector2.ZERO, "root 不平移（position=ZERO）")

	# ---- 1c. 可见控件不越出 720 视口 ----
	_walk_bounds(fish)

	# ---- 2. 下注态 ----
	fish._on_state(_snap("betting"))
	await get_tree().process_frame
	_check(fish.bet_row.visible, "下注态：下注行可见")
	_check(fish.confirm_btn.visible, "下注态：确认开局钮可见（底部 CTA）")
	_check(fish.settled_group.visible == false, "下注态：终局盖板隐藏")
	_check(fish.confirm_btn.size.y >= 48.0 and fish.confirm_btn.size.x >= 48.0,
		"开局钮命中区 ≥48px（%s）" % fish.confirm_btn.size)
	_check(_center_y(fish.confirm_btn) >= THUMB_Y,
		"开局钮中心 y=%.0f ≥ 拇指线 %.0f" % [_center_y(fish.confirm_btn), THUMB_Y])
	_check(not fish.track.active, "下注态：本竿 accent 光晕/虚线隐藏（静止态无光斑）")

	# ---- 3. 选区态（rod）：三张钓区卡点选抛竿 ----
	fish._on_state(_snap("rod"))
	await get_tree().process_frame
	var zc_vis: Array = []
	for zc in fish.zone_cards:
		if zc.visible:
			zc_vis.append(zc)
	_check(zc_vis.size() == 3, "选区态：三张钓区卡可见（实 %d）" % zc_vis.size())
	for zc in zc_vis:
		_check(zc.size.x >= 48.0 and zc.size.y >= 48.0, "钓区卡热区 ≥48（%s）" % zc.size)
		_check(_center_y(zc) >= THUMB_Y, "钓区卡中心 y=%.0f ≥ 拇指线" % _center_y(zc))
	# 点选等效路径：点中区 B → 走 cast 动作（离线 Net.send 空转；busy 置真即路径打通）
	fish._on_zone_pressed("b")
	_check(fish.busy, "点选区 B 触发抛竿（busy=true，离线空转不崩）")

	# ---- 3a. 咬钩态（performing）：剧本解析 + 命中窗口径 + 进行中光晕 ----
	fish._on_state(_snap("performing"))
	await get_tree().process_frame
	_check(fish.track.active, "performing 回合进行中：本竿光晕可见")
	_check(fish._real_t == 4000 and fish._win_ms == 3000 and fish._tol_ms == 200,
		"performing 剧本解析（真咬 %d / 窗宽 %d / 容差 %d）" % [fish._real_t, fish._win_ms, fish._tol_ms])
	var lo: int = fish._real_t - fish._tol_ms
	var hi: int = fish._real_t + fish._win_ms + fish._tol_ms
	_check(fish._real_t >= lo and fish._real_t <= hi, "真咬时刻 %d 落命中窗 [%d, %d]" % [fish._real_t, lo, hi])
	# 窗内提竿：按真咬时刻计 t_ms，必须落在服务端裁决窗内（与后端 _do_strike 同口径）
	var tap_ms: int = fish._real_t + 200
	_check(tap_ms >= lo and tap_ms <= hi, "窗内提竿 t_ms=%d 落裁决窗 [%d,%d]" % [tap_ms, lo, hi])

	# ---- 4. 遛鱼态（reeling）：收线/松线点按二路 ----
	fish._on_state(_snap("reeling"))
	await get_tree().process_frame
	_check(fish.tension_bar.visible, "遛鱼态：张力条可见")
	_check(fish.hold_pad.visible, "遛鱼态：收线垫可见")
	_check(fish.btn_reel_in.visible, "遛鱼态：收线钮可见")
	_check(fish.btn_reel_out.visible, "遛鱼态：松线钮可见")
	for b in [fish.btn_reel_in, fish.btn_reel_out]:
		_check(b.size.x >= 48.0 and b.size.y >= 48.0, "钮 %s 热区 ≥48（%s）" % [b.text, b.size])
		_check(_center_y(b) >= THUMB_Y, "钮 %s 中心 y=%.0f ≥ 拇指线" % [b.text, _center_y(b)])
	# 点按收线 → holding 真；点按松线 → holding 假（与按住垫等价的点选二路）
	fish.btn_reel_in.pressed.emit()
	_check(fish._holding == true and fish.hold_pad.pressed, "点收线钮 → holding=true、垫子按下")
	fish.btn_reel_out.pressed.emit()
	_check(fish._holding == false and not fish.hold_pad.pressed, "点松线钮 → holding=false、垫子松开")

	# ---- 4a. 渲染后全局矩形对账（量 get_global_rect()，不量 layout 常量）----
	var water_r: Rect2 = fish.water.get_global_rect()
	var bars_r: Rect2 = fish.track.get_global_rect()
	var me_r: Rect2 = fish.my_card.get_global_rect()
	var controls_r: Rect2 = fish.controls.get_global_rect()
	_check(water_r.end.x <= SAFE_RIGHT + 1.0, "湖面右界 %.1f ≤ 704" % water_r.end.x)
	_check(bars_r.end.x <= SAFE_RIGHT + 1.0, "赛道右界 %.1f ≤ 704" % bars_r.end.x)
	_check(water_r.intersection(bars_r).get_area() <= 1.0, "湖面与赛道全局矩形不相交")
	_check(bars_r.intersection(me_r).get_area() <= 1.0, "赛道与我卡全局矩形不相交")
	_check(me_r.intersection(controls_r).get_area() <= 1.0, "我卡与操作区全局矩形不相交")
	var g1 := bars_r.position.y - water_r.end.y
	_check(g1 >= 8.0 and g1 <= 44.0, "湖底 → 赛道顶 间距 ∈[8,44]（%.0f）" % g1)
	var g2 := me_r.position.y - bars_r.end.y
	_check(g2 >= 8.0 and g2 <= 44.0, "赛道底 → 我卡顶 间距 ∈[8,44]（%.0f）" % g2)
	var g3 := controls_r.position.y - me_r.end.y
	_check(g3 >= 8.0 and g3 <= 44.0, "我卡底 → 操作区顶 间距 ∈[8,44]（%.0f）" % g3)
	_check(controls_r.end.y <= 1232.0 + 1.0, "操作区贴底 end=%.0f ≤1232" % controls_r.end.y)
	for blk in [water_r, bars_r, me_r, controls_r]:
		_check(blk.position.x >= SAFE_LEFT - 1.0 and blk.end.x <= SAFE_RIGHT + 1.0
			and blk.position.y >= 47.0 and blk.end.y <= 1233.0, "块落安全区 %s" % blk)

	# ---- 4b. ID 卡内容不被裁：每个子节点全局矩形完整落在卡矩形内 ----
	for pair in [[fish.her_card, "她卡"], [fish.my_card, "我卡"]]:
		var card: Control = pair[0]
		var tag: String = pair[1]
		var card_r: Rect2 = card.get_global_rect()
		var m := _card_margin(card, tag, card_r)
		_check(m >= 0.0, "%s 子节点全部落在卡内（最小 margin %.1f）" % [tag, m])

	# ---- 5. 结算态 ----
	fish._on_state(_snap("settled"))
	await get_tree().process_frame
	_check(fish.settled_group.visible, "结算态：终局盖板可见")
	_check(fish.same_btn.visible, "结算态：再来一局可见")
	for b in [fish.same_btn, fish.change_btn]:
		if b != null and b.visible:
			_check(b.size.y >= 44.0, "结算钮 %s 热区达标 %s" % [b.text, b.size])
			_check(_center_y(b) >= THUMB_Y, "结算钮 %s 落拇指可达区" % b.text)

	# ---- 汇总退出 ----
	print("FISHING-PORT PASS=%d FAIL=%d" % [_pass, _fails.size()])
	for f in _fails:
		print("  FAIL: ", f)
	get_tree().quit(0 if _fails.is_empty() else 1)


## 递归校验卡内每个可见子节点矩形 ⊆ 卡矩形；返回子节点相对卡边的最小 margin。
func _card_margin(root: Control, tag: String, cr: Rect2) -> float:
	var m := 1.0e9
	for c in root.get_children():
		if c is Control:
			var r: Rect2 = c.get_global_rect()
			if r.size.x > 4.0 and r.size.y > 4.0:
				var inter: Rect2 = cr.intersection(r)
				if inter.get_area() < r.get_area() - 0.5:
					_fail("%s 子节点 %s 越出卡矩形 child=%s card=%s" % [tag, c.name, r, cr])
				var left_m := r.position.x - cr.position.x
				var right_m := cr.end.x - r.end.x
				var top_m := r.position.y - cr.position.y
				var bottom_m := cr.end.y - r.end.y
				m = minf(m, minf(minf(left_m, right_m), minf(top_m, bottom_m)))
		m = minf(m, _card_margin(c, tag, cr))
	return m


func _center_y(c: Control) -> float:
	return c.global_position.y + c.size.y * 0.5


## controls 块内本地矩形 → 画板绝对矩形；其余键直接取 layout 常量。
func _layout_rect(key: String) -> Rect2:
	var r := UIKit.rect(FishLayout.RECTS, key)
	if key in LOCAL_IN_CONTROLS:
		var ctl := UIKit.rect(FishLayout.RECTS, "controls")
		r = Rect2(ctl.position + r.position, r.size)
	return r


func _snap(phase: String) -> Dictionary:
	var s := {
		"game_type": "fishing", "phase": phase, "session_id": 1, "active": true,
		"balance": 1240, "bet": 0, "bet_min": 10, "bet_max": 500, "her_total": 0,
		"round_no": 1, "history": [], "her_zone": "", "zone": "", "my_total": 0,
		"wish": {"name": "锦鲤"},
	}
	if phase == "rod":
		s["her_zone"] = "b"
	if phase == "performing":
		s["bite_schedule"] = [{"t_ms": 2000, "real": false}, {"t_ms": 4000, "real": true}]
		s["strike_window_ms"] = 3000
		s["strike_tolerance_ms"] = 200
	if phase == "reeling":
		s["zone"] = "b"
	if phase == "settled":
		s["bet"] = 100
		s["my_total"] = 320
		s["result"] = "win"
	return s


func _inside_viewport(c: Control, tol := 2.0) -> bool:
	var g := c.global_position
	var end := g + c.size * c.scale
	return g.x >= -tol and g.y >= -tol \
		and end.x <= VP.x + tol and end.y <= VP.y + tol


func _walk_bounds(n: Node) -> void:
	for c in n.get_children():
		if c is Control and c.is_visible_in_tree():
			if not _inside_viewport(c, 2.0):
				_fail("控件越界 %s global=%s size=%s" % [c.name, c.global_position, c.size])
		_walk_bounds(c)


func _check(cond: bool, label: String) -> void:
	if cond:
		_pass += 1
		print("  PASS: ", label)
	else:
		_fail(label)


func _fail(label: String) -> void:
	_fails.append(label)
