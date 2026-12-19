extends Control
## 钓鱼对决「追带」真点 harness（P5，临时验收用，不入库）。
##   godot --path godot-shell-src res://_smoke_fishing_duel.tscn --rendering-driver opengl3 --resolution 1440x900
## 没有后端也能验：直接喂一个 reeling 快照给 fishing._on_state（走真实相位迁移路径），
## 之后每帧用 _set_holding 按人类控带策略按/松，判定与分期全由 fishing.gd 自己的 _process 跑。

const OUT_DIR := "./tools/output/fishing_solo"
var _pass := 0
var _fail := 0
var _fails: Array[String] = []
var main: Control


func _ready() -> void:
	DisplayServer.window_set_size(Vector2i(1440, 900))
	DirAccess.make_dir_recursive_absolute(OUT_DIR)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	await settle(20)
	main.call("show_fishing")
	await settle(10)
	await _run()


func _run() -> void:
	var f: Control = main.get("fishing_table")
	chk(f != null and f.visible, "对决桌可见")
	var snap := {
		"game_type": "fishing", "active": true, "phase": "reeling", "session_id": 7,
		"balance": 1000, "bet": 100, "size_tier": "L", "round": 2, "rounds": 5,
		"her_zone": "deep", "my_score": 1, "her_score": 1,
	}
	f.call("_on_state", snap)
	await settle(8)
	var band: RefCounted = f.get("band")
	var bv: Control = f.get("band_view")
	chk(band != null, "reeling 相位开出了追带逻辑")
	chk(bv != null and bv.visible, "追带竖柱可见")
	chk(f.get("hold_pad").visible and f.get("tension_bar") == null,
			"底部只留收线垫（张力条已下线移除）")
	var p: Dictionary = band.get("params")
	chk(float(p.get("chest_chance", -1.0)) == 0.0, "对决桌不带宝箱副目标")
	chk(float(p.get("fill_rate", 0.0)) > 0.0 and float(p.get("drain_rate", 0.0)) > 0.0
			and not p.has("T"), "追带走进度制（fill %.3f/drain %.3f，无固定 T）" % [
			float(p.get("fill_rate", 0.0)), float(p.get("drain_rate", 0.0))])
	await shot("30_duel_band")

	# 人类控带（预判式：需要上升就按，滑行会冲过头就提前松）
	var guard := 0
	var held_prev := false
	while int(guard) < 60 * 90 and not bool(f.get("_reel_done")):
		guard += 1
		var aim := float(band.get("band_target")) \
				if str(band.get("band_state")) == "telegraph" else float(band.get("band_c"))
		var h := float(band.get("h"))
		var v := float(band.get("v"))
		var want_hold := false
		var err := aim - h
		if err > 0.02:
			var coast := (v * v) / (2.0 * 2.20) if v > 0.0 else 0.0
			want_hold = not (v > 0.0 and h + coast > aim)
		elif err < -0.02:
			want_hold = false
		else:
			want_hold = guard % 4 < 2
		if want_hold != held_prev:
			f.call("_set_holding", want_hold)
			held_prev = want_hold
		await get_tree().process_frame
	chk(bool(f.get("_reel_done")), "追带自行跑到结算（耗时 %.1fs）" % float(band.get("t")))
	chk(str(f.get("_reel_end_kind")) == "landed", "控带成功上鱼（实得 %s）" % str(f.get("_reel_end_kind")))
	var res: Dictionary = band.call("result")
	print("  DIAG band result=", res)
	chk(bool(res.get("perfect", false)) or not bool(res.get("perfect", true)),
			"result() 可读（perfect=%s，脱带 %.1fs）" % [str(res.get("perfect")), float(res.get("out_of_band_s", 0.0)) if res.has("out_of_band_s") else 0.0])
	await settle(6)
	chk(not bv.visible, "结算后追带竖柱收起")
	await shot("31_duel_band_done")

	# 第二条：完全不操作 → 连续脱带涨满张力脱钩（snapped → lost）
	f.call("_on_state", {"game_type": "fishing", "active": true, "phase": "rod",
			"session_id": 7, "balance": 1000, "bet": 100, "her_zone": "deep"})
	await settle(4)
	var snap2: Dictionary = snap.duplicate(true)
	snap2["size_tier"] = "S"
	snap2["round"] = 3
	f.call("_on_state", snap2)
	await settle(4)
	var g2 := 0
	while g2 < 60 * 40 and not bool(f.get("_reel_done")):
		g2 += 1
		await get_tree().process_frame
	chk(bool(f.get("_reel_done")), "空控也会自行收场（%.1fs）" % (float(g2) / 60.0))
	chk(str(f.get("_reel_end_kind")) == "lost", "空控按脱钩记账 lost（实得 %s）" % str(f.get("_reel_end_kind")))
	_finish()


func _finish() -> void:
	print("==== fishing duel band smoke: %d passed, %d failed ====" % [_pass, _fail])
	for x in _fails:
		print("  FAILED: ", x)
	get_tree().quit(1 if _fail > 0 else 0)


func settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


func chk(cond: bool, label: String) -> void:
	if cond:
		_pass += 1
		print("  PASS  ", label)
	else:
		_fail += 1
		_fails.append(label)
		print("  FAIL  ", label)


func shot(name: String) -> void:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	img.save_png("%s/%s.png" % [OUT_DIR, name])
