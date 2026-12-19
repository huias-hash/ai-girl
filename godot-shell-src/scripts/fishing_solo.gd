extends Control
## 独自垂钓（G6-solo）—— 场景宿主：等比舞台 + 模块装配 + 状态机编排 + 输入 + 追带循环。
##
## 分工（《需求/归档/钓鱼重设计_20261213/钓鱼前端框架_设计文档_20261213.md》§1/§3）：
##   · 数据源 = 唯一后端接口面（request/changed/toast）；Live 不可用则回退 Mock（HUD 显示"演示数据"）。
##   · 追带在本端 60fps 演算（FishingSoloTrack），结果回 track_result；后端只记账不重算。
##   · UI 不判定规则：能不能卖、够不够钱全看快照，UI 只发信号。
## 几何：全部来自 FishingSoloLayout.RECTS（视觉稿提取），本文件零手写坐标。
## 3D：水面/栈桥/浮漂/鱼影/涟漪全在 FishingSoloWorld3D 的 SubViewport 里，2D 只做面板与文字。

const LAY := preload("res://scripts/layout/fishing_solo_layout.gd")
const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const World := preload("res://scripts/fishing_solo/solo_world3d.gd")
const Hud := preload("res://scripts/fishing_solo/solo_hud.gd")
const TrackView := preload("res://scripts/fishing_solo/solo_track_view.gd")
const WaterFx := preload("res://scripts/fishing_solo/solo_water_fx.gd")
const CatchCard := preload("res://scripts/fishing_solo/solo_catch_card.gd")
const Dex := preload("res://scripts/fishing_solo/solo_dex.gd")
const Inventory := preload("res://scripts/fishing_solo/solo_inventory.gd")
const Track := preload("res://scripts/fishing_solo/solo_track.gd")
const MockSource := preload("res://scripts/fishing_solo/solo_source_mock.gd")
const LiveSource := preload("res://scripts/fishing_solo/solo_source_live.gd")

const DESIGN := Vector2(1440, 900)
const SUMMARY_PATH := "res://scripts/fishing_solo/solo_summary.gd"

var source: Node
var world: World
var hud: Hud
var track_view: TrackView
var water_fx: WaterFx
var catch_card: CatchCard
var dex: Dex
var inventory: Inventory
var summary: Control = null
var rules_overlay: Control = null

var _stage: Control
var _snap := {}
var _phase := ""
var _spot := ""
var _rod_level := -1
var _track: Track = null
var _track_sent := false
var _entered := false
var _view_only := false
var _last_catch := {}


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_build_stage()
	_build_source()
	_build_modules()
	get_viewport().size_changed.connect(_fit_stage)


# ============================================================ 舞台
func _build_stage() -> void:
	_stage = Control.new()
	_stage.name = "Stage"
	_stage.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.size = DESIGN
	add_child(_stage)
	_fit_stage()


func _fit_stage() -> void:
	if _stage == null:
		return
	var vp := get_viewport_rect().size
	var sc := minf(vp.x / DESIGN.x, vp.y / DESIGN.y)
	_stage.scale = Vector2(sc, sc)
	_stage.position = (vp - DESIGN * sc) * 0.5


# ============================================================ 装配
func _build_source() -> void:
	var live := LiveSource.new()
	if bool(live.available):
		source = live
	else:
		live.queue_free()
		source = MockSource.new()
	add_child(source)
	source.changed.connect(_on_snapshot)
	source.toast.connect(_on_toast)


func _build_modules() -> void:
	world = World.new()
	UIKit.place(world, LAY.RECTS, "world")
	_stage.add_child(world)

	# 水面区事件提示层（P0-1/P0-3）：紧跟 world 之后、hud 之前 —— 大字/闪边压在水面上，
	# 但顶栏/底部提示条/按钮仍在它之上；不接输入（mouse_filter IGNORE）
	water_fx = WaterFx.new()
	water_fx.build(_stage, LAY.RECTS)

	hud = Hud.new()
	hud.build(_stage, LAY.RECTS)
	hud.action_pressed.connect(_on_action)
	hud.dex_pressed.connect(_open_dex)
	hud.inv_pressed.connect(_open_inventory)
	hud.leave_pressed.connect(_leave)
	hud.settle_pressed.connect(func() -> void: source.request(FishingSoloSource.REQ_SETTLE))
	hud.bait_picked.connect(func(id: String) -> void:
		source.request(FishingSoloSource.REQ_SET_BAIT, {"bait": id}))
	hud.spot_cycle_pressed.connect(_cycle_spot)
	hud.view_pressed.connect(_toggle_view)

	track_view = TrackView.new()
	track_view.build(_stage, LAY.RECTS)

	catch_card = CatchCard.new()
	catch_card.build(_stage, LAY.RECTS)
	catch_card.dispose.connect(func(how: String) -> void:
		_last_catch = {}
		source.request(FishingSoloSource.REQ_DISPOSE, {"how": how}))
	catch_card.share_pressed.connect(_share_last)

	dex = Dex.new()
	dex.build(_stage, LAY.RECTS)
	dex.closed.connect(func() -> void: dex.close())
	dex.share_pressed.connect(func(id: String) -> void:
		dex.close()
		_share_species(id))
	# 批 3（1.10）：顶栏 10 → 8 控件，「玩法」入口挪到图鉴页头（dex.rules_pressed）
	dex.rules_pressed.connect(_open_rules)

	inventory = Inventory.new()
	inventory.build(_stage, LAY.RECTS)
	inventory.closed.connect(func() -> void: inventory.close())
	inventory.action.connect(func(type_: String, params: Dictionary) -> void:
		source.request(type_, params))

	if ResourceLoader.exists(SUMMARY_PATH):
		var scr: Script = load(SUMMARY_PATH)
		if scr != null:
			summary = scr.new()
			summary.build(_stage, LAY.RECTS)
			summary.closed.connect(func() -> void: summary.close())
			summary.publish.connect(_on_publish)


# ============================================================ 进出场
func on_enter() -> void:
	if not _entered:
		_entered = true
	_fit_stage()
	source.request(FishingSoloSource.REQ_ENTER)


func on_leave() -> void:
	_track = null
	_track_sent = false
	track_view.stop()
	water_fx.clear()
	catch_card.hide_card()
	_close_overlays()
	if _view_only:
		_view_only = false
		hud.set_view_only(false)
		var r: Array = LAY.RECTS["world"]
		world.position = Vector2(float(r[0]), float(r[1]))
		world.size = Vector2(float(r[2]), float(r[3]))
	if world != null:
		world.reset()


# ============================================================ 快照
func _on_snapshot(snap: Dictionary) -> void:
	if snap.is_empty():
		return
	_snap = snap
	var phase := str(snap.get("phase", "idle"))
	var prev := _phase
	_phase = phase
	hud.apply(snap)
	_apply_spot(str(snap.get("spot", "")))
	_apply_gear(snap)
	_apply_phase(prev, phase, snap)
	# 浮层跟随最新快照刷新（打开态才重建）
	if dex != null and dex.visible:
		dex.open(snap)
	if inventory != null and inventory.visible:
		inventory.refresh(snap)


func _apply_spot(spot: String) -> void:
	if spot == "" or spot == _spot:
		return
	_spot = spot
	world.set_spot(spot)
	world.refresh_fish(spot)


func _apply_gear(snap: Dictionary) -> void:
	for g in snap.get("gear", []):
		if str(g.get("id", "")) == "rod":
			var lvl := int(g.get("level", 0))
			if lvl != _rod_level:
				_rod_level = lvl
				world.set_rod_level(lvl)
			return


func _apply_phase(prev: String, phase: String, snap: Dictionary) -> void:
	if phase == prev:
		return
	# 水面大字/闪边只活在触发它的阶段里：任何阶段切换先清，再由下面按需重画
	if water_fx != null:
		water_fx.clear()
	match phase:
		"idle":
			_end_tracking()
			world.reset()
			catch_card.hide_card()
			_last_catch = {}
		"casting":
			world.cast()
			Sfx.play("fs_cast")
		"waiting":
			pass
		"bite_fake":
			# 假咬：只有 3D 浮漂单次小幅点动 + 小音量假咬音；水面区**不**出字不出闪边（P0-1）
			world.bite("fake")
			Sfx.play("fs_bob_fake")
		"strike_window":
			# 真咬（P0-1）：浮漂持续大幅点动（world.bite 3.4s fever）+ 水面大字「咬钩了！」+ 闪边
			# + 响得多的真咬音 + 轻震屏——判读在水面区就能做完，不靠底部提示条
			world.bite("real")
			water_fx.show_bite()
			Sfx.play("fs_bite_real")
		"tracking":
			world.strike()
			world.set_tracking(true)
			Sfx.play("fs_strike_hit")
			var p: Dictionary = snap.get("track", {})
			if p.is_empty():
				# 快照缺追带参数：立即按失败回传，避免停在无 UI 的 tracking 态
				source.request(FishingSoloSource.REQ_TRACK_RESULT,
						{"outcome": "snapped", "perfect": false, "chest": false,
						"in_band_s": 0.0, "elapsed_s": 0.0})
				return
			_track = Track.new()
			_track.setup(p, int(snap.get("track_seed", 0)))
			_track_sent = false
			track_view.start(_track)
		"land":
			# 上鱼出水演出（1s）：竿上扬 + 水花 + 鱼在空中摆尾 + 音效，演完才弹鱼卡
			world.set_tracking(false)
			track_view.stop()
			var lc: Dictionary = snap.get("catch", {})
			if str(lc.get("kind", "")) == "fish":
				world.land(str(lc.get("species_id", "")), str(lc.get("size", "M")))
			else:
				world.land("", "S")
			Sfx.play("fs_land")
		"card":
			world.set_tracking(false)
			track_view.stop()
			var c: Dictionary = snap.get("catch", {})
			_last_catch = c.duplicate(true)
			# 兼容没有 land 相位的来源（真后端旧快照）：进卡时补一次出水演出
			if prev != "land":
				if str(c.get("kind", "")) == "fish":
					world.land(str(c.get("species_id", "")), str(c.get("size", "M")))
				else:
					world.land("", "S")
				Sfx.play("fs_land")
			catch_card.show_catch(c, int(snap.get("gifts_left", 0)))
		"miss":
			# 失败反馈（P0-3）：不再只留底部提示条 —— 水面大字（空竿了/断线了/超时了/鱼跑了）
			# + 3D 浮漂/鱼线演出（world.miss：弹漂 / 拽飞 / 拖走）+ 震屏；1s 后切 idle 收场
			world.set_tracking(false)
			track_view.stop()
			var mr := str((snap.get("miss", {}) as Dictionary).get("reason", ""))
			world.miss(mr)
			water_fx.show_miss(mr)
			Sfx.play("fs_miss")
		"settle":
			_end_tracking()
			world.reset()
			catch_card.hide_card()
			_open_summary()


func _end_tracking() -> void:
	_track = null
	_track_sent = false
	if track_view != null:
		track_view.stop()
	if world != null:
		world.set_tracking(false)


# ============================================================ 每帧：追带
func _process(delta: float) -> void:
	if _track == null:
		return
	_track.step(delta)
	track_view.refresh()
	# 批 3（1.8）：追带 h（竖柱上的钩位）→ 3D 浮漂深度位移（浮漂/鱼线/接触环联动）
	if world != null:
		world.set_track_fill(_track.h)
	if _track.outcome != "" and not _track_sent:
		_track_sent = true
		var o := _track.outcome
		if o == "landed":
			Sfx.play("fs_burst")
		elif o == "snapped":
			Sfx.play("fs_snap")
			world.shake(0.55)
		else:
			Sfx.play("fs_escape")
		source.request(FishingSoloSource.REQ_TRACK_RESULT, _track.result())
		_track = null


# ============================================================ 输入
## 用 _input 而不是 _unhandled_input：主场景根 Control 是 MOUSE_FILTER_STOP，点空白水面
## 会被它吃掉、永远到不了 unhandled。这里自己判「鼠标下是否有可交互控件」来避免双触发。
func _input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel"):
		if _close_top():
			get_viewport().set_input_as_handled()
		return
	if event is InputEventKey and event.pressed and not event.echo:
		if (event as InputEventKey).physical_keycode == KEY_H:
			_toggle_view()
			get_viewport().set_input_as_handled()
			return
	if _is_ui_hit():
		return
	if _phase == "tracking" and _track != null:
		if event is InputEventMouseButton and (event as InputEventMouseButton).button_index == MOUSE_BUTTON_LEFT:
			if (event as InputEventMouseButton).pressed:
				_track.press()
			else:
				_track.release()
			get_viewport().set_input_as_handled()
			return
		if event is InputEventScreenTouch:
			if (event as InputEventScreenTouch).pressed:
				_track.press()
			else:
				_track.release()
			get_viewport().set_input_as_handled()
			return
		if event.is_action_pressed("ui_confirm_shell"):
			_track.press()
			get_viewport().set_input_as_handled()
			return
		if event.is_action_released("ui_confirm_shell"):
			_track.release()
			get_viewport().set_input_as_handled()
			return
		return
	# 提竿窗与等待期：点画面 = 提竿（假咬时 = 空竿，规则在数据源）
	if _phase == "bite_fake" or _phase == "strike_window" or _phase == "waiting":
		if event is InputEventMouseButton and (event as InputEventMouseButton).pressed \
				and (event as InputEventMouseButton).button_index == MOUSE_BUTTON_LEFT:
			source.request(FishingSoloSource.REQ_STRIKE)
			get_viewport().set_input_as_handled()
			return
		if event is InputEventScreenTouch and (event as InputEventScreenTouch).pressed:
			source.request(FishingSoloSource.REQ_STRIKE)
			get_viewport().set_input_as_handled()


## 鼠标/触点下是否有可交互控件（按钮、输入框、滚动区、滑杆）——有就不算"点水面"
func _is_ui_hit() -> bool:
	var c := get_viewport().gui_get_hovered_control()
	while c != null:
		if c is BaseButton or c is TextEdit or c is LineEdit \
				or c is ScrollContainer or c is Range:
			return true
		c = c.get_parent() as Control
	return false


# ============================================================ 按钮 → 数据源
func _on_action() -> void:
	match _phase:
		"idle":
			source.request(FishingSoloSource.REQ_CAST)
		"casting", "waiting", "bite_fake", "strike_window":
			source.request(FishingSoloSource.REQ_STRIKE)
		"card", "miss":
			source.request(FishingSoloSource.REQ_CONTINUE)
		"settle":
			_leave()


func _cycle_spot() -> void:
	var spots: Array = _snap.get("spots", [])
	if spots.is_empty():
		return
	var ids: Array = []
	for s in spots:
		if bool(s.get("unlocked", false)):
			ids.append(str(s.get("id", "")))
	if ids.size() <= 1:
		source.toast.emit("只解锁了一个钓场，去物品栏解锁更多")
		return
	var i := ids.find(_spot)
	source.request(FishingSoloSource.REQ_SET_SPOT, {"spot": str(ids[(i + 1) % ids.size()])})


# ============================================================ 浮层
func _close_overlays() -> void:
	if dex != null:
		dex.close()
	if inventory != null:
		inventory.close()
	if summary != null:
		summary.close()


func _close_top() -> bool:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		rules_overlay.queue_free()
		rules_overlay = null
		return true
	if summary != null and summary.visible:
		summary.close()
		return true
	if dex.visible:
		dex.close()
		return true
	if inventory.visible:
		inventory.close()
		return true
	return false


func _open_dex() -> void:
	_close_overlays()
	source.request(FishingSoloSource.REQ_DEX)
	dex.open(source.snapshot())


func _open_inventory() -> void:
	_close_overlays()
	source.request(FishingSoloSource.REQ_INVENTORY)
	inventory.open(source.snapshot())


func _open_rules() -> void:
	if rules_overlay != null and is_instance_valid(rules_overlay):
		return
	rules_overlay = RulesOverlay.new("fishing_solo", Data.COL_SUB)
	add_child(rules_overlay)


func _open_summary() -> void:
	if summary == null:
		return
	var card: Dictionary = _last_catch.duplicate(true)
	if card.is_empty():
		var best: Dictionary = (_snap.get("session", {}) as Dictionary).get("best", {})
		if not best.is_empty():
			card = {"kind": "fish", "species_id": "", "name": str(best.get("name", "")),
					"weight": float(best.get("weight", 0.0)), "rarity": str(best.get("rarity", "common"))}
	summary.open(_snap, card)


func _share_last() -> void:
	if _last_catch.is_empty():
		return
	_close_overlays()
	if summary != null:
		summary.open(_snap, _last_catch.duplicate(true))


func _share_species(id: String) -> void:
	var sp: Dictionary = Data.species(id)
	if sp.is_empty():
		return
	var card := {"kind": "fish", "species_id": id, "name": str(sp.get("name", "")),
			"weight": 0.0, "rarity": str(sp.get("rarity", "common"))}
	if summary != null:
		summary.open(_snap, card)
	else:
		source.toast.emit("结算页未载入，无法分享")


func _on_publish(target: String, text: String, card: Dictionary) -> void:
	if summary != null:
		summary.close()
	source.request(FishingSoloSource.REQ_SHARE, {"target": target, "text": text, "card": card})


# ============================================================ 观景
func _toggle_view() -> void:
	if not hud.can_toggle_view():
		source.toast.emit("追带中不能观景")
		return
	_view_only = not _view_only
	hud.set_view_only(_view_only)
	if _view_only:
		track_view.visible = false
		catch_card.hide_card()
	# 观景时 3D 铺满顶栏以下（其余 2D 块已隐藏，留 708 高的空带很出戏）
	var r: Array = LAY.RECTS["world"]
	if _view_only:
		world.position = Vector2(float(r[0]), float(r[1]))
		world.size = Vector2(float(r[2]), DESIGN.y - float(r[1]))
	else:
		world.position = Vector2(float(r[0]), float(r[1]))
		world.size = Vector2(float(r[2]), float(r[3]))


func _on_toast(text: String) -> void:
	hud.show_toast(text)


func _leave() -> void:
	var p := get_parent()
	if p != null:
		p.call("show_lobby")
