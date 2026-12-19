extends Control
## P8 动画/演出视觉验收 harness（不参与游戏流程）。
##
## 用法（必须非 headless：截图与 GIF 帧要真渲染）：
##   godot --path godot-shell-src res://_smoke_fishing_anim.tscn --rendering-driver opengl3 --resolution 1440x900
## 产物：tools/output/fishing_solo/40~46_*.png + frames/f_000.png...（外部 ffmpeg 合成 demo_anim.gif）
##
## 覆盖：抛竿摆竿 → 鱼线随状态显隐 → 真咬下压 → 提竿上扬 → 上鱼抛物 + 水花 →
##       鱼卡 3D 预览 → 图鉴转台泳姿 → 复位收线。

const OUT_DIR := "./tools/output/fishing_solo"
const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const Track := preload("res://scripts/fishing_solo/solo_track.gd")

var main: Control
var solo: Control
var world: Control
var card: Control
var _pass := 0
var _fail := 0
var _frames := 0
var _tick := 0
var _rec := true


func _ready() -> void:
	Quality.set_level("std")   # 截图/动图用标准档（保留全景天空）；用户默认仍是省电档
	DisplayServer.window_set_size(Vector2i(1440, 900))
	DirAccess.make_dir_recursive_absolute(OUT_DIR)
	DirAccess.make_dir_recursive_absolute(OUT_DIR + "/frames")
	for f in DirAccess.get_files_at(OUT_DIR + "/frames"):
		if f.begins_with("f_"):
			DirAccess.remove_absolute(OUT_DIR + "/frames/" + f)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	await settle(8)
	main.call("show_fishing_solo")
	await settle(12)
	solo = main.get("solo_table")
	world = solo.get("world")
	card = solo.get("catch_card")
	await _run()
	print("==== fishing_anim smoke: %d passed, %d failed (frames=%d) ====" % [_pass, _fail, _frames])
	get_tree().quit(0 if _fail == 0 else 1)


func _run() -> void:
	chk(world != null, "3D 场景就绪")
	var rod: Node3D = world.get("_rod_pivot")
	chk(rod != null, "钓竿支点 _rod_pivot 已建")
	var line: MeshInstance3D = world.get("_line")
	chk(line != null and not line.visible, "idle 时鱼线隐藏")
	chk(world.get("_splash") != null, "水花粒子节点已建（CPUParticles3D）")

	# ---------- 1. 抛竿：后摆 → 前甩 ----------
	world.call("cast")
	await wait_rec(0.10)
	var a_back := float(world.get("_rod_a"))
	chk(a_back < -0.06, "抛竿后摆：竿角 < -0.06（实得 %.3f）" % a_back)
	await shot("40_cast")
	await wait_rec(1.35)
	chk(line.visible, "抛竿后鱼线可见")
	await shot("41_waiting_line")

	# ---------- 2. 真咬：竿梢下压 + 水花 ----------
	world.call("bite", "real")
	# 低帧率下「下压」只有 1~2 帧，逐帧采样取最低点再截图，别按墙钟猜
	var a_bite := 9.0
	for _i in 10:
		await get_tree().process_frame
		_tick += 1
		a_bite = minf(a_bite, float(world.get("_rod_a")))
		if a_bite < -0.10:
			break
	chk(a_bite < -0.06, "真咬时竿梢下压：竿角最低 %.3f（要求 < -0.06）" % a_bite)
	await shot("42_bite")
	await wait_rec(0.6)

	# ---------- 2b. 假咬：小幅抖一次 + 立刻回位（明显区别于真咬） ----------
	world.call("bite", "fake")
	await wait_rec(0.10)
	var jig0 := float(world.get("_fake_jig"))
	chk(jig0 > 0.01 and jig0 < 0.09, "假咬单次抖动幅度 %.3f（0.01~0.09；真咬是下沉 0.10 且有水花）" % jig0)
	await shot("47_bite_fake")
	await wait_rec(0.45)
	chk(float(world.get("_fake_jig")) == 0.0, "假咬 0.55s 内已回位（_fake_jig 归零）")
	await wait_rec(0.6)

	# ---------- 3. 提竿：上扬 ----------
	await wait_rec(1.3)
	world.call("strike")
	await wait_rec(0.16)
	var a_strike := float(world.get("_rod_a"))
	chk(a_strike > 0.18, "提竿上扬：竿角 > 0.18（实得 %.3f）" % a_strike)
	await shot("43_strike_bend")
	await wait_rec(0.9)

	# ---------- 4. 上鱼：抛物 + 水花 + 竿高举 ----------
	world.call("land", "crucian", "M")
	await wait_rec(0.34)
	chk(float(world.get("_rod_hold")) > 0.0, "上鱼后竿保持高举（hold > 0）")
	await shot("44_land_jump")
	# 节奏调优：出水演出 0.9→1.1s，鱼在空中摆尾的顶点留一张
	var jump_t := float(world.get("_jump_t"))
	chk(jump_t >= 0.0 and (world.get("_jumper") as Node3D).visible, "出水抛物线仍在演（t=%.2f）" % jump_t)
	await shot("49_land_anim")

	# ---------- 5. 鱼卡 3D 预览 ----------
	await wait_rec(1.2)
	card.call("show_catch", {
		"kind": "fish", "species_id": "crucian", "name": "银鳞鲫", "rarity": "common",
		"cat": "living", "size": "S", "weight": 0.42, "stars": 3,
		"desc": "最常见的溪鱼，鳞片在浅水里闪银光。", "is_new": true, "perfect": true,
		"sellable": true, "price": 3, "points": 4,
	}, 3)
	await wait_rec(1.3)
	var pbox: Control = card.get("_preview_box")
	var pivot: Node3D = card.get("_pivot")
	chk(pbox != null and pbox.visible, "鱼卡 3D 预览可见")
	chk(pivot != null and pivot.get_child_count() > 0, "鱼卡预览里有鱼模型")
	var ap: Array = pivot.find_children("*", "AnimationPlayer", true, false)
	chk(not ap.is_empty() and (ap[0] as AnimationPlayer).is_playing(), "鱼卡预览的鱼在播泳姿")
	var y0 := pivot.rotation.y
	await wait_rec(0.7)
	chk(absf(pivot.rotation.y - y0) > 0.01, "鱼卡预览在自转")
	await shot("45_catch_card_3d")
	card.call("hide_card")

	# ---------- 5b. 追带进度条 + 鱼发力脉冲（进度制：带内涨/带外掉，脉冲要松力） ----------
	var tv: Control = solo.get("track_view")
	var tr := Track.new()
	tr.setup(Data.track_params("common", "M", {"rod": 0, "line": 0, "hook": 0}, "crucian"), 424242)
	var surge_hit := false
	# 只演算绿带（不动钩子），保证能抓到一次"鱼发力"状态做截图
	for _i in range(60 * 30):
		tr.call("_step_band", 1.0 / 60.0)
		if tr.band_state == "surge":
			surge_hit = true
			break
	tr.progress = 0.62                 # 截图要看到"起鱼进度 62%"
	tr.h = tr.band_c
	tr.in_band = true
	world.call("set_tracking", true)
	tv.call("start", tr)
	tv.call("refresh")
	await settle(3)
	chk(surge_hit, "追带出现鱼发力脉冲（30s 内）")
	chk(bool((tv.get("_view") as Dictionary).get("surge", false)), "脉冲状态已传到追带视图")
	chk(absf(float((tv.get("_view") as Dictionary).get("progress", 0.0)) - 0.62) < 0.02,
			"进度条读到起鱼进度 0.62")
	await shot("48_track_fill")
	tv.call("stop")
	world.call("set_tracking", false)

	# ---------- 6. 图鉴转台泳姿 ----------
	solo.call("_open_dex")
	await wait_rec(0.25)
	var dex: Control = solo.get("dex")
	dex.call("open", {"dex": {"entries": {"crucian": {"count": 3, "max_weight": 0.55, "best_stars": 3}}}})
	await settle(4)
	dex.set("_cat", "living")
	dex.set("_selected", "crucian")
	dex.call("_rebuild_detail")
	await wait_rec(1.0)
	var tt: Node3D = dex.get("_turntable")
	chk(tt != null, "图鉴详情转台已建")
	var ap2: Array = tt.find_children("*", "AnimationPlayer", true, false) if tt != null else []
	chk(not ap2.is_empty() and (ap2[0] as AnimationPlayer).is_playing(), "图鉴转台的鱼在播泳姿")
	await shot("46_dex_swim")

	# ---------- 7. 复位：收线 ----------
	dex.call("close")
	world.call("reset")
	await settle(10)
	chk(not (world.get("_line") as MeshInstance3D).visible, "reset 后鱼线隐藏")
	chk(float(world.get("_rod_hold")) == 0.0, "reset 后竿回到常态")

	# ---------- 8. 数据源角标：接上后端后不许再出现「离线演示」 ----------
	var src: Node = solo.get("source")
	var hud: Control = solo.get("hud")
	var pill: Control = hud.get("_source_pill") if hud != null else null
	var kind := str(src.get("kind")) if src != null else ""
	chk(kind == "live", "数据源 = live（实得 %s）" % kind)
	chk(pill != null and not pill.visible, "「离线演示」角标不可见（后端已接上）")
	await shot("50_live_no_badge")


func chk(cond: bool, label: String) -> void:
	if cond:
		_pass += 1
		print("  PASS  ", label)
	else:
		_fail += 1
		print("  FAIL  ", label)


func settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


## 等真实秒数，同时每 3 帧录一张 GIF 帧（录制开关 _rec）
func wait_rec(sec: float) -> void:
	var t := 0.0
	while t < sec:
		await get_tree().process_frame
		t += get_process_delta_time()
		_tick += 1
		if _rec:
			await RenderingServer.frame_post_draw
			var img := get_viewport().get_texture().get_image()
			img.save_png("%s/frames/f_%03d.png" % [OUT_DIR, _frames])
			_frames += 1


func shot(name_: String) -> void:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	img.save_png("%s/%s.png" % [OUT_DIR, name_])
