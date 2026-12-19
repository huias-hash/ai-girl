extends Control
## 独自垂钓（G6-solo）真点冒烟 harness（不参与游戏流程）。
##
## 用法（必须非 headless：截图要真渲染）：
##   godot --path godot-shell-src res://_smoke_fishing_solo.tscn
##   （建议 --rendering-driver opengl3；产物 ./tools/output/fishing_solo/*.png）
##
## 覆盖：抛竿 → 假咬忍住/空竿 → 真咬提竿 → 追带真实鼠标按住/松开 → 鱼卡五种处置 →
##       图鉴（页签/详情/转台）→ 物品栏（卖鱼/买饵/合成/升级钓具）→ 结算/分享 → 离桌 →
##       39 物种 make_fish 无报错。
## 点击一律走 Viewport.push_input 命中测试（等价真人点），不是直接 emit 信号。

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const Track := preload("res://scripts/fishing_solo/solo_track.gd")
const World := preload("res://scripts/fishing_solo/solo_world3d.gd")
const OUT_DIR := "./tools/output/fishing_solo"

var main: Control
var solo: Control
var source: Node
var _pass := 0
var _fail := 0
var _last_phase := ""
var _fails: Array[String] = []


func _ready() -> void:
	DisplayServer.window_set_size(Vector2i(1440, 900))
	DirAccess.make_dir_recursive_absolute(OUT_DIR)
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	await settle(6)
	main.call("show_fishing_solo")
	await settle(10)
	solo = main.get("solo_table")
	source = solo.get("source")
	if source != null and source.get("rng") != null:
		source.rng.seed = 20261213
	await _run()
	print("==== fishing_solo smoke: %d passed, %d failed (fps=%d) ====" % [_pass, _fail,
			Engine.get_frames_per_second()])
	for f in _fails:
		print("  FAILED: ", f)
	get_tree().quit(1 if _fail > 0 else 0)


func _run() -> void:
	print("  DIAG window=", DisplayServer.window_get_size(), " vp=", get_viewport_rect().size,
			" screen_xf=", get_viewport().get_screen_transform(), " dpi=", DisplayServer.screen_get_scale())
	var texts: Array = []
	for b in solo.find_children("*", "Button", true, false):
		var t := _btn_text(b)
		if t != "":
			texts.append(t.substr(0, 8))
	print("  DIAG buttons=", texts.size(), " ", texts)
	var stage: Node = solo.get("_stage")
	print("  DIAG solo_children=", solo.get_child_count(), " stage_children=", stage.get_child_count())
	# ---------- 0. 装配 ----------
	chk(solo != null, "宿主 fishing_solo 已注册进 main")
	chk(solo.visible, "?game=fishing_solo 直达（宿主可见）")
	chk(str(solo.get("_phase")) == "idle", "初始 phase=idle")
	var world: Control = solo.get("world")
	var vp: SubViewport = world.get("_vp")
	chk(vp != null and vp.own_world_3d, "3D 走 SubViewport(own_world_3d)")
	var water_ok := false
	for n in world.get("_world").find_children("*", "MeshInstance3D", true, false):
		var mi := n as MeshInstance3D
		if mi.mesh is PlaneMesh and mi.material_override is ShaderMaterial:
			water_ok = true
	chk(water_ok, "水面 = PlaneMesh + solo_water.gdshader（非 2D）")
	var fish_n := (world.get("_fishes") as Array).size()
	chk(fish_n >= 6, "鱼影节点 ≥6（实得 %d，批 3 / 1.4）" % fish_n)

	# ---------- 0b. 批 3 构图/画质/顶栏装配（交底 §1.1~1.6 / 1.10 / 1.11） ----------
	var hd0: Node = solo.get("hud")
	var cam: Camera3D = world.get("_cam")
	var vp_h := float(vp.size.y)
	# 验收 1：默认画质档 = 标准 std；省电档 3D 缩放 0.80（实测帧率记在 quality.gd 注释 / 交底 §4）
	chk(str(Quality.level) == "std" and is_equal_approx(Quality.scale_3d(), 0.85),
			"B3-1 默认画质档 = 标准 std（实得 %s / s3d %.2f）" % [str(Quality.level), Quality.scale_3d()])
	chk(is_equal_approx(float(Quality.PRESETS["eco"]["s3d"]), 0.80),
			"B3-1 省电档 3D 缩放 0.60 → 0.80（实得 %.2f）" % float(Quality.PRESETS["eco"]["s3d"]))
	# 验收 2：钓竿不遮挡浮漂 —— 浮漂落点 FLOAT_REST 到竿身(梢→根)的最短像素距 ≥ 200
	var fr2 := cam.unproject_position(World.FLOAT_REST)
	var pt2 := cam.unproject_position(World.ROD_TIP)
	var pb2 := cam.unproject_position(World.ROD_BASE)
	var rod_d := _seg_dist(fr2, pt2, pb2)
	chk(rod_d >= 200.0, "B3-2 浮漂落点距竿身 %.0fpx（≥200；漂(%.0f,%.0f) 梢(%.0f,%.0f) 根(%.0f,%.0f)）"
			% [rod_d, fr2.x, fr2.y, pt2.x, pt2.y, pb2.x, pb2.y])
	chk(pt2.x >= 1040.0, "B3-2 竿身贴右侧一列（梢 x=%.0f ≥1040）" % pt2.x)
	# 验收 3：idle 阶段看不到透明手 —— 等入场/开场竿舞演完（_rod_seq 清空、_rod_hold=0）再判：
	# 手 α 从 0.55 指数衰减到 <0.02 约需 31 帧（6×/s），这里再 settle 45 帧
	var hr: Node3D = world.get("_hands_root")
	for _i in 600:
		if (world.get("_rod_seq") as Array).is_empty() and not bool(world.get("_tracking")) \
				and float(world.get("_rod_hold")) <= 0.0:
			break
		await get_tree().process_frame
	await settle(45)
	chk(hr != null and not hr.visible and float(world.get("_hands_alpha")) <= 0.02,
			"B3-3 idle 手隐藏（visible=%s alpha=%.3f）" % [str(hr != null and hr.visible), float(world.get("_hands_alpha"))])
	# 批 3 尾巴：reset() 的 0.25s 收竿余韵不该把 idle 的手点亮（_rod_play(..., false)）
	world.reset()
	await settle(3)
	chk(not hr.visible and float(world.get("_hands_alpha")) <= 0.02,
			"B3-tail reset() 0.25s 余韵不亮手（visible=%s alpha=%.3f seq=%d）" % [
				str(hr.visible), float(world.get("_hands_alpha")), (world.get("_rod_seq") as Array).size()])
	for _j in 90:
		if (world.get("_rod_seq") as Array).is_empty():
			break
		await get_tree().process_frame
	await settle(10)
	chk(not hr.visible and float(world.get("_hands_alpha")) <= 0.02, "B3-tail reset() 余韵播完手仍隐藏")
	# 验收 4：鱼影 = 深色剪影（unshaded、alpha ≤0.8、暗色）+ 摆尾放慢
	var shadow_ok := true
	var shadow_n := 0
	var spd_ok := true
	for f in (world.get("_fishes") as Array):
		var sp := float((f as Dictionary).get("anim_speed", 1.0))
		if sp < 0.40 or sp > 0.70:
			spd_ok = false
		for m in World._all_meshes((f as Dictionary)["node"]):
			var mo: Variant = (m as MeshInstance3D).material_override
			if mo is StandardMaterial3D:
				shadow_n += 1
				var sm := mo as StandardMaterial3D
				if sm.shading_mode != BaseMaterial3D.SHADING_MODE_UNSHADED \
						or sm.albedo_color.get_luminance() > 0.30 or sm.albedo_color.a > 0.80:
					shadow_ok = false
	chk(shadow_n >= 6 and shadow_ok, "B3-4 鱼影材质=unshaded 深色剪影（%d 个 mesh，ok=%s）" % [shadow_n, str(shadow_ok)])
	chk(spd_ok, "B3-4 鱼影摆尾放慢（动画速度 0.42~0.68）")
	# 批 3（1.4）：鱼影浮在水面之上（y>0.05，透明深色按深度序排在水面之后 → 水面投影剪影，探针实测亮度 −33%）
	var depth_ok := true
	for f in (world.get("_fishes") as Array):
		if bool(((f as Dictionary)["node"] as Node3D).visible) and float((f as Dictionary).get("depth", -0.5)) < 0.05:
			depth_ok = false
	chk(depth_ok, "B3-4 鱼影在水面投影层（y=+0.09~0.15，不再沉在水下看不见）")
	# 验收 5：远岸岸线带占画面高度 12~18%（岸线 y → 山脊顶 y）
	var y_shore := cam.unproject_position(Vector3(0.0, World.LAND_TOP_Y, World.SHORE_Z)).y
	var y_ridge := cam.unproject_position(Vector3(0.0, 6.0, World.SHORE_Z - 62.0)).y
	var shore_share := (y_shore - y_ridge) / vp_h
	chk(shore_share >= 0.12 and shore_share <= 0.18,
			"B3-5 远岸岸线带占画面 %.1f%%（12~18%%；岸线 y=%.0f 山脊 y=%.0f / %.0f）" % [shore_share * 100.0, y_shore, y_ridge, vp_h])
	# 验收 6：地平线无孤立竖条 —— 灌木/草丛改整模型节点，不再走 MultiMesh（旧版只截第一个 MeshInstance）
	var mm_bad: Array = []
	var plant_nodes := 0
	for c in (world.get("_scenery_root") as Node).get_children():
		if c.get_class() == "Node3D":
			plant_nodes += 1
		elif c is MultiMeshInstance3D:
			var nm := str(c.name)
			if nm.begins_with("Grass") or nm.begins_with("Bush") or nm.begins_with("Fern") \
					or nm.begins_with("Plant_") or nm.begins_with("Flower") or nm.begins_with("Clover"):
				mm_bad.append(nm)
	chk(plant_nodes >= 1 and mm_bad.is_empty(),
			"B3-6 灌木/草丛 = 整模型节点（%d 丛），MultiMesh 残留 %d（%s）" % [plant_nodes, mm_bad.size(), str(mm_bad)])
	# 验收 10：顶栏控件 ≤ 8；旧「玩法/画质/音量」不在顶栏
	# UIKit.topbar 的 row 自带 icon + 标题 + 弹性空白 3 个前置子节点，其余才是本页控件
	var top_row: Node = hd0.get("_top_row")
	var top_n := top_row.get_child_count() - 3 if top_row != null else -1
	chk(top_n == 8, "B3-10 顶栏控件 = 8（实得 %d，另 3 个 = 图标/标题/空白）" % top_n)
	chk(top_row != null and _find_btn(top_row, "玩法") == null and _find_btn(top_row, "设置") != null
			and _find_btn(top_row, "图鉴") != null and _find_btn(top_row, "物品栏") != null,
			"B3-10 顶栏 = 金币/鱼拓/鱼护/图鉴/物品栏/观景/设置/离桌（玩法已挪入图鉴）")
	# 验收 11：面团 ×∞
	var bait_btns: Dictionary = hd0.get("_bait_btns")
	var dough_btn: Variant = bait_btns.get("dough", null)
	chk(dough_btn != null and str((dough_btn as Node).get("main_text")).ends_with("×∞"),
			"B3-11 底部鱼饵条 面团 ×∞（实得「%s」）" % (str((dough_btn as Node).get("main_text")) if dough_btn != null else "无"))
	# 验收 8：提示条宽度 ≤ 文案宽 + 48、≤ 420，不横贯全屏
	var hw := float(hd0.call("hint_bar_width"))
	var hl: Label = hd0.get("_hint_lbl")
	var h_tw := _label_w(hl)
	chk(hw > 0.0 and hw <= h_tw + 48.5 and hw <= 420.5,
			"B3-8 提示条宽 %.0f ≤ 文案 %.0f+48 且 ≤420（%s）" % [hw, h_tw, hl.text])
	await shot("01_idle")

	# ---------- 1. 假咬 → 空竿 ----------
	var got_miss := false
	for attempt in 10:
		await _ensure_idle()
		await _solo_action()                      # 抛竿
		var ph := await _wait_phase(["bite_fake", "strike_window", "miss"], 30.0)
		if ph == "bite_fake":
			await shot("02_bite_fake")            # 先留证（低帧率下窗口只有几帧，不能 settle）
			var wfx_f: Node = solo.get("water_fx")
			chk(wfx_f != null and not bool(wfx_f.get("visible"))
					and str(wfx_f.get("_mode")) == "",
					"假咬：水面区无大字/闪边（P0-1 对照，仅浮漂小幅点动）")
			await click_at(Vector2(720, 400))     # 点水面 = 提竿
			await _wait_phase(["miss"], 4.0)
			got_miss = str(solo.get("_phase")) == "miss"
			# P0-3：空竿要有水面大字 + 震屏 + 浮漂演出（不只底部提示条）
			var wfx_m: Node = solo.get("water_fx")
			var mtxt := str(wfx_m.get("_big").get("text"))
			var mtra := float(world.get("_trauma"))
			var mstate := str(world.get("_bob_state"))
			await shot("03_miss")
			chk(bool(wfx_m.get("visible")) and wfx_m.get("_edge") != null
					and ["空竿了", "断线了", "超时了", "鱼跑了"].has(mtxt),
					"失败水面大字（实得「%s」）+ 闪边（P0-3）" % mtxt)
			chk(mtra > 0.05, "失败震屏（trauma=%.2f）" % mtra)
			chk(mstate != "idle" or float(world.get("_miss_kick")) > 0.0,
					"失败时浮漂/鱼线有演出（_bob_state=%s）" % mstate)
			await _continue_to_idle()
			break
		# 这竿没出假咬：真咬窗里故意不点，让它超时跑鱼（只在投掷/等待里点继续）
		await _wait_phase(["miss", "card", "idle"], 22.0)
		await _continue_to_idle()
	chk(got_miss, "假咬提竿 = 空竿（miss 阶段）")

	# ---------- 2. 真咬 → 追带 ----------
	var landed := false
	for attempt in 8:
		if str(solo.get("_phase")) == "idle":
			await _solo_action()
		var ph := await _wait_phase(["strike_window", "bite_fake", "miss", "idle"], 42.0)
		if ph == "bite_fake":
			await _wait_phase(["strike_window", "miss"], 16.0)
			ph = str(solo.get("_phase"))
		if ph == "strike_window":
			await settle(2)
			# P0-1：真咬水面强提示 —— 大字「咬钩了！」+ 闪边 + 浮漂持续强点动
			var wfx_r: Node = solo.get("water_fx")
			chk(bool(wfx_r.get("visible"))
					and str(wfx_r.get("_big").get("text")) == "咬钩了！"
					and bool(wfx_r.get("_edge").get("visible")),
					"真咬：水面大字「咬钩了！」+ 四边闪边（P0-1）")
			chk(float(world.get("_bite_fever")) > 0.0,
					"真咬：浮漂持续强点动 fever=%.2f（P0-1）" % float(world.get("_bite_fever")))
			await shot("04_strike")
			chk(float(world.get("_trauma")) > 0.05, "真咬轻震屏（trauma=%.2f）" % float(world.get("_trauma")))
			await click_at(Vector2(720, 400))
			await _wait_phase(["tracking"], 2.0)
			if str(solo.get("_phase")) == "tracking":
				await settle(3)
				chk((solo.get("track_view") as Control).visible, "追带面板只在 tracking 出现")
				# P1-1：读数栏几何溢出修复 —— 栏宽 182、每个可见 Label 右缘 ≤ 竖柱左缘（不再压到竖柱上）
				var tv: Control = solo.get("track_view")
				var col_x := (tv.get("_col") as Control).get_global_rect().position.x
				var box_w := (tv.get("_box") as Control).size.x
				var overflow := ""
				for key in ["_title_lbl", "_beh_lbl", "_state_lbl", "_prog_lbl", "_prog_hint_lbl",
						"_tension_lbl", "_time_lbl", "_chest_lbl"]:
					var lb: Label = tv.get(key)
					if lb != null and lb.visible and lb.get_global_rect().end.x > col_x + 0.5:
						overflow += "%s(%.0f>%.0f) " % [str(key), lb.get_global_rect().end.x, col_x]
				chk(overflow == "", "P1-1 追带读数不溢出到竖柱（竖柱 x=%.0f）%s" % [col_x, overflow])
				chk(is_equal_approx(box_w, 182.0), "P1-1 读数栏宽 182（视觉稿重提，实得 %.0f）" % box_w)
				chk(not str((tv.get("_prog_lbl") as Label).text).contains("满 100"),
						"P1-1 进度文案拆短（%s）" % str((tv.get("_prog_lbl") as Label).text))
				var hd: Node = solo.get("hud")
				chk(not bool((hd.get("_action_btn") as Control).visible),
						"追带期主按钮收起（不留写着「按住加力」却点不动的按钮，P0-2）")
				chk(str((hd.get("_hint_lbl") as Label).text).contains("加力"),
						"追带期操作说明在提示条（%s）" % str((hd.get("_hint_lbl") as Label).text))
				chk(not bool(wfx_r.get("visible")), "进追带后水面大字已清（不挡追带）")
				# ---- 批 3（交底 1.7 / 1.8）----
				# 验收 7：追带面板深色底（COL_BOARD_BG@0.86），稀有度色只出现在描边
				var pn: Panel = tv.get("_panel")
				var sbx: StyleBoxFlat = pn.get_theme_stylebox("panel") as StyleBoxFlat
				chk(sbx != null and sbx.bg_color.get_luminance() < 0.25,
						"B3-7 追带面板深色底（bg=#%s lum=%.3f）" % [
							sbx.bg_color.to_html(false) if sbx != null else "?", sbx.bg_color.get_luminance() if sbx != null else -1.0])
				chk(sbx != null and sbx.border_width_left >= 1 and sbx.border_color.a > 0.6 and sbx.border_color != sbx.bg_color,
						"B3-7 稀有度色只描边（边=#%s w=%d）" % [
							sbx.border_color.to_html(true) if sbx != null else "?", sbx.border_width_left if sbx != null else 0])
				# 验收 8：追带期提示条宽 ≤ 文案+48 / ≤420
				var hw2 := float(hd.call("hint_bar_width"))
				var ht2 := _label_w(hd.get("_hint_lbl") as Label)
				chk(hw2 > 0.0 and hw2 <= ht2 + 48.5 and hw2 <= 420.5,
						"B3-8 追带提示条宽 %.0f ≤ 文案 %.0f+48 且 ≤420" % [hw2, ht2])
				# 验收 9（1.8）：浮漂随追带钩位 h 前后移动（_bobber.z 偏移 = (h_s-0.5)*1.8），平滑量向 h 收敛
				# 提竿上扬 0.35s（pulled→ROD_TIP）后落回水面 floating，之后才按 h 位移
				for _i in 150:
					if str(world.get("_bob_state")) == "floating":
						break
					await get_tree().process_frame
				chk(str(world.get("_bob_state")) == "floating" and (world.get("_bobber") as Node3D).visible,
						"B3-9 追带期浮漂落回水面可见（state=%s）" % str(world.get("_bob_state")))
				await settle(10)
				var trk: Variant = solo.get("_track")
				var th := float(trk.get("h"))
				var th_fill := float(world.call("track_fill"))
				var th_s := float(world.get("_track_h_s"))
				var bob: Node3D = world.get("_bobber")
				var want_z := World.FLOAT_REST.z + (th_s - 0.5) * 1.8
				chk(absf(th_fill - th) < 0.02, "B3-9 宿主把追带 h 喂给 3D（track=%0.3f world=%.3f）" % [th, th_fill])
				chk(absf(th_s - th) <= absf(0.5 - th) + 0.001,
						"B3-9 浮漂位移量收敛到追带 h（h=%.3f 平滑=%.3f）" % [th, th_s])
				chk(bob != null and absf(bob.position.z - want_z) < 0.02,
						"B3-9 浮漂 z = FLOAT_REST.z + (h_s-0.5)*1.8（实得 %.3f vs %.3f）" % [bob.position.z if bob != null else 0.0, want_z])
				# 验收 3 续：追带期才显示手（alpha 0 → 0.55）
				chk(hr != null and hr.visible and float(world.get("_hands_alpha")) > 0.02,
						"B3-3 追带期手出现（visible=%s alpha=%.2f）" % [str(hr != null and hr.visible), float(world.get("_hands_alpha"))])
				await shot("05_tracking")
				landed = await _play_track(70.0)
		if landed:
			# 只有鱼才走五种处置；打捞物只会给「卖出/收进/分享」——重抛直到真上鱼
			var kind := str((solo.get("_last_catch") as Dictionary).get("kind", ""))
			if kind == "fish":
				break
			await _click_button_text(solo.get("catch_card"), "收进物品栏")
			await _continue_to_idle()
			landed = false
			continue
		# 失败（脱钩/跑鱼）→ 回 idle 再来（点「继续」，别点「提竿」）
		await _wait_phase(["card", "miss"], 5.0)
		await _continue_to_idle()
	chk(landed, "追带可真实控带成功（鼠标按住/松开）")
	await settle(8)
	await shot("06_card")
	chk(str(solo.get("_phase")) == "card", "上鱼后 phase=card")
	var card: Control = solo.get("catch_card")
	chk(card.visible, "鱼卡显示")
	var dispose_btns: Array = []
	for b in card.find_children("*", "Button", true, false):
		var t := _btn_text(b)
		if t != "" and t != "关闭":
			dispose_btns.append(t)
	print("  鱼卡按钮：", dispose_btns)
	chk(dispose_btns.size() >= 4, "鱼卡处置按钮 ≥4（含分享）")

	# 第一步：收进物品栏（保证图鉴/物品栏有东西可看）
	await _click_button_text(card, "收进物品栏")
	await _wait_phase(["idle"], 3.0)
	chk(str(solo.get("_phase")) == "idle", "处置后回 idle")

	# ---------- 3. 图鉴 ----------
	await _click_hud("图鉴")
	await settle(6)
	var dex: Control = solo.get("dex")
	chk(dex.visible, "图鉴浮层打开")
	# 批 3（1.9）：打开即有默认选中（第一个已解锁项），详情区不再空着；格子区按稀有度分节
	var sel0 := str(dex.get("_selected"))
	chk(sel0 != "", "B3-9 图鉴打开即默认选中（_selected=%s）" % sel0)
	chk(dex.get("_turntable") != null, "B3-9 默认选中项详情立即渲染（含 3D 转台）")
	var grid_box: Node = dex.get("_grid_box")
	chk(grid_box != null and grid_box.get_child_count() >= 2, "B3-9 图鉴格子区按稀有度分节（%d 个子块：节头+子网格）"
			% (grid_box.get_child_count() if grid_box != null else 0))
	# 点第一个已解锁格子（P1-2：格子 = Button + 缩略图/文字子节点，用 meta 认；meta dex_tile/dex_id/unlocked）
	var tile: Button = null
	var tiles_n := 0
	var thumbs_n := 0
	for b in dex.find_children("*", "Button", true, false):
		if b.has_meta("dex_tile"):
			tiles_n += 1
			if b.has_node("Thumb") and b.get_node("Thumb") is TextureRect:
				thumbs_n += 1
			if tile == null and bool(b.get_meta("unlocked")):
				tile = b as Button
	chk(tiles_n == 19 and thumbs_n == tiles_n, "图鉴格子带缩略图子节点（现生 %d 格 / 缩略图 %d，P1-2）" % [tiles_n, thumbs_n])
	chk(tile != null, "图鉴有已解锁格子")
	# P1-2：等离屏缩略图队列渲完 → 已解锁格挂的是 240×160 的 3D 鱼渲染图（不是剪影），未解锁格仍是剪影
	for _i in 240:
		if FishingSoloThumb.pending() == 0:
			break
		await get_tree().process_frame
	chk(FishingSoloThumb.pending() == 0, "缩略图离屏渲染队列已清空（cache=%d）" % FishingSoloThumb.cache_size())
	var dtex: Texture2D = (tile.get_meta("thumb") as TextureRect).texture if tile != null else null
	chk(dtex != null and dtex != FishingSoloThumb.silhouette()
			and dtex.get_width() == 240 and dtex.get_height() == 160,
			"已解锁图鉴格子挂 3D 鱼缩略图（%dx%d，非剪影，P1-2）" % [
				dtex.get_width() if dtex != null else 0, dtex.get_height() if dtex != null else 0])
	# 批 3（1.9）：未解锁格子 = 按物种剪影（真模型渲出来的轮廓），缺模型的物种才落回通用剪影
	var locked_n := 0
	var locked_species := 0
	var locked_generic := 0
	var locked_tex_kinds := {}
	var locked_ids := []
	for b in dex.find_children("*", "Button", true, false):
		if b.has_meta("dex_tile") and not bool(b.get_meta("unlocked")):
			locked_n += 1
			var ltex: Texture2D = (b.get_meta("thumb") as TextureRect).texture
			locked_ids.append(str(b.get_meta("dex_id")))
			if ltex != null and ltex != FishingSoloThumb.silhouette():
				locked_species += 1
				locked_tex_kinds[ltex] = true
			else:
				locked_generic += 1
	chk(locked_n > 0 and locked_species >= 1 and locked_tex_kinds.size() >= 2,
			"B3-9 未解锁格按物种剪影（未解锁 %d 格：物种剪影 %d / 通用 %d，不同贴图 %d 种）" % [
				locked_n, locked_species, locked_generic, locked_tex_kinds.size()])
	chk(FishingSoloThumb.sil_cache_size() >= 2,
			"B3-9 按物种剪影缓存已建（sil_cache=%d / color_cache=%d）" % [
				FishingSoloThumb.sil_cache_size(), FishingSoloThumb.cache_size()])
	print("  图鉴未解锁格：", locked_ids.size(), " 物种剪影=", locked_species, " 通用=", locked_generic)
	await shot("07_dex")
	if tile != null:
		await _click_control(tile)
		await settle(8)
		await shot("08_dex_detail")
		chk(dex.get("_turntable") != null, "图鉴详情 3D 转台已建")
		# 批 3 尾巴·构图：转台机位按鱼的包围盒算距离 —— 鱼鳍不贴视口底（下方 6px 就是「分享这条」按钮）
		var tcam: Camera3D = dex.get("_turntable_cam")
		var tt: Node3D = dex.get("_turntable")
		var ttext: String = "无 _turntable_cam"
		var tok := false
		if tcam != null and tt != null and is_instance_valid(tt) and tcam.get_viewport() != tt.get_viewport():
			ttext = "cam 不在同一视口"
		elif tcam != null and tt != null and is_instance_valid(tt):
			var tvp: Viewport = tcam.get_viewport()
			var vps: Vector2 = tvp.get_visible_rect().size if tvp != null else Vector2.ZERO
			var tymin := 1e9
			var tymax := -1e9
			var txmin := 1e9
			var txmax := -1e9
			var vn := 0
			if vps.y > 1.0:
				# 取真实网格顶点（不是 AABB 八个空角 —— 旋转后的包围盒角在透视下会外扩很多，不是真实鱼鳍）
				for mi in World._all_meshes(tt):
					var mm := (mi as MeshInstance3D).mesh
					var mxf: Transform3D = (mi as MeshInstance3D).global_transform
					for si in mm.get_surface_count():
						var arr: Array = mm.surface_get_arrays(si)
						var verts: PackedVector3Array = arr[Mesh.ARRAY_VERTEX]
						for v in verts:
							var pp := tcam.unproject_position(mxf * v)
							tymin = minf(tymin, pp.y)
							tymax = maxf(tymax, pp.y)
							txmin = minf(txmin, pp.x)
							txmax = maxf(txmax, pp.x)
							vn += 1
				tok = vn > 0 and tymin >= 6.0 and tymax <= vps.y - 12.0 and txmin >= -1.0 and txmax <= vps.x + 1.0
				ttext = "%d 顶点，投影 x %.0f~%.0f y %.0f~%.0f / 视口 %.0fx%.0f（上下留白 %.0f / %.0f）" % [
					vn, txmin, txmax, tymin, tymax, vps.x, vps.y, tymin, vps.y - tymax]
			else:
				ttext = "SubViewport 尺寸未定 %s" % str(vps)
		chk(tok, "B3-tail 图鉴转台取景留白（%s）" % ttext)
	# 页签：灭绝种
	for b in dex.find_children("*", "Button", true, false):
		if _btn_text(b).begins_with("灭绝种"):
			await _click_control(b as Button)
			break
	await settle(4)
	await shot("09_dex_extinct")
	# Esc 关
	_key(KEY_ESCAPE)
	await settle(3)
	chk(not dex.visible, "Esc 关闭图鉴")

	# ---------- 4. 物品栏 ----------
	await _click_hud("物品栏")
	await settle(6)
	var inv: Control = solo.get("inventory")
	chk(inv.visible, "物品栏浮层打开")
	await shot("10_inv")
	# 批 3（1.10）：行内留白收窄 —— 文本列定宽 340，按钮紧跟其后（起点 ≤ 400，不再被挤到最右空 800px）
	var rows_n := 0
	var row_worst := 0.0
	for ch in (inv.get("_list") as Node).get_children():
		if ch is HBoxContainer:
			rows_n += 1
			for cc in ch.get_children():
				if cc is Button:
					row_worst = maxf(row_worst, (cc as Control).position.x)
					break
	chk(rows_n == 0 or row_worst <= 400.0, "B3-10 物品栏行内按钮起点 ≤400（%d 行，最右起点 %.0f）" % [rows_n, row_worst])
	# 钓具页：升级钓竿
	var lvl0 := int(world.get("_rod_level"))
	await _click_button_text(inv, "钓具与钓场")
	await settle(4)
	await shot("11_inv_gear")
	var up_ok := false
	for b in inv.find_children("*", "Button", true, false):
		if _btn_text(b).begins_with("升级"):
			await _click_control(b as Button)
			up_ok = true
			break
	await settle(8)
	# 接真后端后升级由服务端记账：鱼拓够则换竿，不够则必须被挡下且不换竿（两种都不许"本地偷偷升"）
	var lvl1 := int(world.get("_rod_level"))
	var pts := int(solo.get("source").get("points"))
	if pts >= 20:
		chk(up_ok and lvl1 == lvl0 + 1,
				"钓具升级后 3D 钓竿换级（%d → %d）" % [lvl0, lvl1])
	else:
		chk(up_ok and lvl1 == lvl0,
				"鱼拓 %d < 20 时服务端挡下升级、竿不换级（%d → %d）" % [pts, lvl0, lvl1])
	# 鱼饵页：买 1 + 合成
	await _click_button_text(inv, "鱼饵")
	await settle(4)
	# 批 3（1.11）：物品栏面团显示 ×∞
	var inf := false
	var dough_txt := ""
	for l in inv.find_children("*", "Label", true, false):
		var lt2 := str((l as Label).text)
		if lt2.contains("×∞"):
			inf = true
			dough_txt = lt2
	chk(inf, "B3-11 物品栏 面团 ×∞（「%s」）" % dough_txt)
	var bought := false
	for b in inv.find_children("*", "Button", true, false):
		if _btn_text(b) == "买 1":
			await _click_control(b as Button)
			bought = true
			break
	await settle(4)
	chk(bought, "鱼饵可买（买 1）")
	for b in inv.find_children("*", "Button", true, false):
		if _btn_text(b) == "合成":
			await _click_control(b as Button)
			break
	await settle(4)
	await shot("12_inv_bait")
	# 成就页签（P0-5）：快照 achievements[] 现成数据 → 物品栏第 5 个页签纯展示
	await _click_button_text(inv, "成就")
	await settle(4)
	var ach_rows := 0
	var ach_prog := 0
	for l in inv.find_children("*", "Label", true, false):
		var lt := str((l as Label).text)
		if lt.begins_with("✓ ") or lt.begins_with("○ "):
			ach_rows += 1
		if lt.contains("进度 ") or lt.contains("已达成"):
			ach_prog += 1
	chk(ach_rows >= 5, "成就页签列出快照 achievements[] 条目（%d 条）" % ach_rows)
	chk(ach_prog >= 5, "成就页签显示进度/已达成（%d 处）" % ach_prog)
	await shot("12b_inv_ach")
	_key(KEY_ESCAPE)
	await settle(3)
	chk(not inv.visible, "Esc 关闭物品栏")
	await shot("13_world_after_gear")

	# ---------- 5. 设置浮层 + 观景 ----------
	# 批 3（1.10）：设置浮层 —— 画质档循环 + 音量滑条（顶栏 8 控件里的「设置」）
	var hs: Node = solo.get("hud")
	await _click_control(hs.get("_settings_btn"))
	await settle(3)
	var pop: Panel = hs.get("_settings_pop")
	chk(pop != null and pop.visible and (hs.get("_quality_btn") as Control).is_visible_in_tree()
			and (hs.get("_vol_slider") as Control).is_visible_in_tree(),
			"B3-10 设置浮层：画质按钮 + 音量滑条可见")
	# 批 3 尾巴：浮层放宽到 320×156（右缘仍=1424），控件不挤：都完整落在浮层内、滑条不窄于 170
	var pop_r := pop.get_global_rect() if pop != null else Rect2()
	var qb_r := (hs.get("_quality_btn") as Control).get_global_rect()
	var vs: HSlider = hs.get("_vol_slider") as HSlider
	var vs_r := vs.get_global_rect()
	chk(pop_r.size.x >= 320.0 - 0.5 and pop_r.size.y >= 156.0 - 0.5 and absf(pop_r.end.x - 1424.0) <= 1.0,
			"B3-tail 设置浮层 %.0f×%.0f（右缘 %.0f=1424）" % [pop_r.size.x, pop_r.size.y, pop_r.end.x])
	chk(pop_r.encloses(qb_r) and pop_r.encloses(vs_r) and vs_r.size.x >= 160.0 and vs_r.size.y >= 26.0,
			"B3-tail 设置浮层控件不挤（画质按钮 %s、滑条 %s 都在浮层 %s 内）" % [str(qb_r), str(vs_r), str(pop_r)])
	# 批 3 尾巴：音量滑条换 UIKit 主题（不是默认深色半透明细条）—— 轨道/已填段/24px 圆形把手都用覆盖项
	var sb_tr: StyleBox = vs.get_theme_stylebox("slider") if vs != null else null
	var sb_fi: StyleBox = vs.get_theme_stylebox("grabber_area") if vs != null else null
	var gi: Texture2D = vs.get_theme_icon("grabber") if vs != null else null
	chk(vs != null and vs.has_theme_stylebox_override("slider") and vs.has_theme_stylebox_override("grabber_area")
			and vs.has_theme_icon_override("grabber") and sb_tr is StyleBoxFlat and sb_fi is StyleBoxFlat
			and (sb_tr as StyleBoxFlat).bg_color.is_equal_approx(UIKit.COL_FILL_3)
			and (sb_fi as StyleBoxFlat).bg_color.is_equal_approx(UIKit.COL_ME_FILL)
			and gi != null and gi.get_width() == 24 and gi.get_height() == 24 and vs.get_theme_constant("center_grabber") == 1,
			"B3-tail 音量滑条 UIKit 主题（轨道 %s / 已填 %s / 把手 %s / 居中=%d）" % [
				str((sb_tr as StyleBoxFlat).bg_color) if sb_tr is StyleBoxFlat else "?",
				str((sb_fi as StyleBoxFlat).bg_color) if sb_fi is StyleBoxFlat else "?",
				"%dx%d" % [gi.get_width(), gi.get_height()] if gi != null else "无",
				vs.get_theme_constant("center_grabber") if vs != null else -1])
	await shot("19_settings")
	var lv0 := str(Quality.level)
	await _click_control(hs.get("_quality_btn"))
	await settle(3)
	chk(str(Quality.level) != lv0 and str((hs.get("_quality_btn") as Node).get("main_text")) == str(Quality.label()),
			"B3-1 设置浮层可切画质档（%s → %s，按钮「%s」）" % [lv0, str(Quality.level),
				str((hs.get("_quality_btn") as Node).get("main_text"))])
	Quality.set_level(lv0)             # 还原标准档（后续截图按默认档）
	await settle(3)
	await _click_control(hs.get("_settings_btn"))
	await settle(2)
	chk(pop != null and not pop.visible, "再点「设置」收起浮层")
	# 批 3（1.10）：观景切换顶栏不位移（「观景」↔「退出观景」固定 96 宽）
	var vb: Control = hs.get("_view_btn")
	var vbx0 := vb.global_position.x
	var vbw0 := vb.size.x
	var lbx0 := (hs.get("_leave_btn") as Control).global_position.x
	var sbx0 := (hs.get("_settings_btn") as Control).global_position.x
	# P0-4：SubViewportContainer stretch 开着时引擎自动同步 SubViewport.size（708 ↔ 852），
	# 不再手动赋 _vp.size（那会触发 WARNING 且赋值被忽略）
	var vp_h0 := vp.size.y
	_key(KEY_H)
	await settle(6)
	chk(bool(solo.get("_view_only")), "H 键进入观景（2D 面板隐藏）")
	chk(int(world.size.y) == 852 and vp.size.y == 852,
			"观景：3D 容器与 SubViewport 同步铺到 852（实得 %d / %d，原 %d）"
			% [int(world.size.y), vp.size.y, vp_h0])
	chk(not bool((solo.get("hud").get("_action_btn") as Control).visible), "观景时主按钮不可见")
	chk(is_equal_approx(vb.global_position.x, vbx0) and is_equal_approx(vb.size.x, vbw0)
			and is_equal_approx((hs.get("_leave_btn") as Control).global_position.x, lbx0)
			and is_equal_approx((hs.get("_settings_btn") as Control).global_position.x, sbx0),
			"B3-10 进入观景顶栏不位移（观景 x %.1f→%.1f w %.0f→%.0f 离桌 x %.0f→%.0f 设置 x %.0f→%.0f）" % [
				vbx0, vb.global_position.x, vbw0, vb.size.x, lbx0,
				(hs.get("_leave_btn") as Control).global_position.x, sbx0,
				(hs.get("_settings_btn") as Control).global_position.x])
	await shot("14_view_only")
	_key(KEY_H)
	await settle(6)
	chk(not bool(solo.get("_view_only")), "再按 H 退出观景")
	chk(int(world.size.y) == 708 and vp.size.y == 708,
			"退出观景：容器与视口恢复 708（实得 %d / %d）" % [int(world.size.y), vp.size.y])
	chk(bool((solo.get("hud").get("_action_btn") as Control).visible), "退出观景后主按钮恢复")
	chk(is_equal_approx(vb.global_position.x, vbx0) and is_equal_approx(vb.size.x, vbw0)
			and is_equal_approx((hs.get("_leave_btn") as Control).global_position.x, lbx0),
			"B3-10 退出观景顶栏归位（观景 x %.1f w %.0f 离桌 x %.1f）" % [
				vb.global_position.x, vb.size.x, (hs.get("_leave_btn") as Control).global_position.x])

	# ---------- 6. 玩法浮层（批 3 / 1.10：入口从顶栏挪到图鉴页头） ----------
	await _click_hud("图鉴")
	await settle(6)
	chk(dex.visible, "图鉴再次打开（玩法入口所在）")
	var rb := _find_btn(dex, "玩法")
	chk(rb != null, "B3-10 图鉴页头有「玩法」按钮（顶栏已撤）")
	if rb != null:
		await _click_control(rb)
	await settle(6)
	var rules: Control = solo.get("rules_overlay")
	chk(rules != null and is_instance_valid(rules), "玩法浮层可打开（图鉴页头入口）")
	await shot("15_rules")
	_key(KEY_ESCAPE)
	await settle(3)
	chk(not is_instance_valid(solo.get("rules_overlay")), "Esc 关闭玩法浮层")
	chk(dex.visible, "关玩法后图鉴仍开着（不连带关）")
	_key(KEY_ESCAPE)
	await settle(3)
	chk(not dex.visible, "再 Esc 关图鉴")

	# ---------- 7. 结算 / 分享 ----------
	await _click_control(solo.get("hud").get("_side_btn"))
	await _wait_phase(["settle"], 3.0)
	chk(str(solo.get("_phase")) == "settle", "回码头结算 → settle")
	var summary: Control = solo.get("summary")
	chk(summary != null and summary.visible, "结算浮层打开")
	await settle(4)
	# P1-4：附件区=图鉴缩略图（与 P1-2 同一数据源，240×160）+ 文字说明
	for _i in 240:
		if FishingSoloThumb.pending() == 0:
			break
		await get_tree().process_frame
	var sthumb: TextureRect = summary.get("_card_thumb")
	var stex: Texture2D = sthumb.texture if sthumb != null else null
	chk(sthumb != null and sthumb.visible and stex != null
			and stex != FishingSoloThumb.silhouette() and stex.get_width() == 240,
			"结算附件区带鱼卡缩略图（P1-4：%dx%d，非剪影）「%s」" % [
				stex.get_width() if stex != null else 0, stex.get_height() if stex != null else 0,
				str((summary.get("_card_lbl") as Label).text)])
	# 批 3（1.10）：结算左栏下半截补「本次新种 / 成就」块
	var ex: Node = summary.get("_extra")
	var ex_txt := ""
	if ex != null:
		for l in ex.find_children("*", "Label", true, false):
			ex_txt += str((l as Label).text) + "|"
	chk(ex != null and ex.get_child_count() >= 4 and ex_txt.contains("本次新种") and ex_txt.contains("成就"),
			"B3-10 结算左栏补「本次新种 / 成就」块（%d 个子项：%s）" % [
				ex.get_child_count() if ex != null else 0, ex_txt.substr(0, 90)])
	await shot("16_summary")
	await _click_button_text(summary, "程序总结")
	await settle(2)
	await shot("17_summary_text")
	var target_chat := false
	for b in summary.find_children("*", "Button", true, false):
		if _btn_text(b).begins_with("发到我的说说"):
			await _click_control(b as Button)
			target_chat = true
			break
	await settle(6)
	chk(target_chat and not summary.visible, "发布后结算浮层关闭（mock 只记账 + toast）")
	await shot("18_share_toast")

	# ---------- 8. 离桌 ----------
	await _click_control(solo.get("hud").get("_leave_btn"))
	await settle(6)
	chk(not solo.visible and main.get("lobby").visible, "离桌回大厅")

	# ---------- 9. 39 物种模型/剪影 ----------
	var bad: Array[String] = []
	var missing: Array[String] = []
	for sp in Data.SPECIES:
		var id := str(sp["id"])
		var spec: Dictionary = Data.MODEL_MAP.get(id, {})
		if spec.has("model"):
			var ok := false
			for ext: String in ["fbx", "glb", "obj"]:
				if ResourceLoader.exists("res://assets/fishing/models/%s.%s" % [spec["model"], ext]):
					ok = true
			if not ok:
				missing.append("%s(%s)" % [id, spec["model"]])
		var node := World.make_fish(id)
		if node == null or node.get_child_count() == 0:
			bad.append(id)
		node.free()
	chk(bad.is_empty(), "39 物种 make_fish 均可生成（坏 %d：%s）" % [bad.size(), str(bad)])
	chk(missing.is_empty(), "MODEL_MAP 引用的模型文件都在（缺 %d：%s）" % [missing.size(), str(missing)])


# ============================================================ 追带真实操作
func _play_track(limit_s: float) -> bool:
	var t := 0.0
	var holding := false
	var tap_phase := 0.0
	var dt := 1.0 / 60.0
	var center := Vector2(720, 420)
	while t < limit_s:
		var tr = solo.get("_track")
		if tr == null:
			break
		var aim: float = tr.band_target if str(tr.band_state) == "telegraph" else tr.band_c
		var err: float = aim - float(tr.h)
		if err > 0.02:
			var coast: float = (float(tr.v) * float(tr.v)) / (2.0 * Track.POWER_FALL) if float(tr.v) > 0.0 else 0.0
			if float(tr.v) > 0.0 and float(tr.h) + coast > aim:
				if holding:
					await _mouse(center, false)
					holding = false
			elif not holding:
				await _mouse(center, true)
				holding = true
		elif err < -0.02:
			if holding:
				await _mouse(center, false)
				holding = false
		else:
			tap_phase += dt
			if tap_phase >= 0.06:
				tap_phase = 0.0
				await _mouse(center, not holding)
				holding = not holding
		await get_tree().process_frame
		t += dt
	if holding:
		await _mouse(center, false)
	# 节奏调优后上鱼先进 land 演出（1s）再弹卡，这里要等演出走完再判定
	if str(solo.get("_phase")) == "land":
		await _wait_phase(["card", "miss"], 3.0)
	return str(solo.get("_phase")) == "card"


# ============================================================ 输入 / 断言 / 截图
## 点 p 到线段 ab 的最短距离（批 3 验收 2：浮漂落点到竿身投影的像素距离）
func _seg_dist(p: Vector2, a: Vector2, b: Vector2) -> float:
	var ab := b - a
	var l2 := ab.length_squared()
	if l2 <= 0.0001:
		return p.distance_to(a)
	var t := clampf((p - a).dot(ab) / l2, 0.0, 1.0)
	return p.distance_to(a + ab * t)


## Label 当前文案在自身字体/字号下的像素宽（批 3 验收 8：提示条宽 ≤ 文案宽 + 48）
func _label_w(l: Label) -> float:
	if l == null or l.text == "":
		return 0.0
	var f: Font = l.get_theme_font("font")
	var fs := l.get_theme_font_size("font_size")
	if f == null:
		return 0.0
	return f.get_string_size(l.text, HORIZONTAL_ALIGNMENT_LEFT, -1, fs).x


func settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


func _mouse(pos: Vector2, down: bool) -> void:
	# 走完整输入管线（含 stretch 变换），等价系统级点击；position 为窗口坐标。
	# 按下前先补一次 motion，让 Button 的 hover/enter 状态与真人一致。
	var mv := InputEventMouseMotion.new()
	mv.position = pos
	mv.global_position = pos
	Input.parse_input_event(mv)
	var ev := InputEventMouseButton.new()
	ev.button_index = MOUSE_BUTTON_LEFT
	ev.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
	ev.pressed = down
	ev.position = pos
	ev.global_position = pos
	Input.parse_input_event(ev)
	await get_tree().process_frame


func click_at(pos: Vector2) -> void:
	await _mouse(pos, true)
	await _mouse(pos, false)


func _click_control(c: Control) -> void:
	if c == null:
		return
	var r := c.get_global_rect()
	await click_at(r.get_center())


func _key(code: Key) -> void:
	var ev := InputEventKey.new()
	ev.physical_keycode = code
	ev.keycode = code
	ev.pressed = true
	Input.parse_input_event(ev)
	var up := InputEventKey.new()
	up.physical_keycode = code
	up.keycode = code
	up.pressed = false
	Input.parse_input_event(up)


func _btn_text(b: Node) -> String:
	# LuxButton 的文案在 main_text（Button.text 恒空）；图鉴格子是原生 Button.text
	if b == null:
		return ""
	if "main_text" in b:
		return str(b.get("main_text"))
	return str((b as Button).text)


func _find_btn(root: Node, text: String) -> Button:
	if root == null:
		return null
	for b in root.find_children("*", "Button", true, false):
		if _btn_text(b) == text:
			return b as Button
	return null


func _click_hud(text: String) -> void:
	# HUD 把控件挂在 stage 下（不是 hud 自己），所以在宿主整棵树里找
	var b := _find_btn(solo, text)
	chk(b != null, "顶栏按钮「%s」存在" % text)
	if b != null:
		await _click_control(b)


func _click_button_text(root: Node, text: String) -> void:
	var b := _find_btn(root, text)
	if b != null:
		await _click_control(b)


func _solo_action() -> void:
	var hud: Node = solo.get("hud")
	var b: Button = hud.get("_action_btn")
	await _click_control(b)


func _ensure_idle() -> void:
	var t0 := Time.get_ticks_msec()
	while Time.get_ticks_msec() - t0 < 20000:
		var p := str(solo.get("_phase"))
		if p == "idle" or p == "settle":
			return
		if p == "card" or p == "miss":
			await _solo_action()          # 继续
		await get_tree().process_frame


func _continue_to_idle() -> void:
	var t0 := Time.get_ticks_msec()
	while Time.get_ticks_msec() - t0 < 4000:
		var p := str(solo.get("_phase"))
		if p == "idle":
			return
		if p == "card" or p == "miss":
			await _solo_action()
		await get_tree().process_frame


func _wait_phase(names: Array, timeout_s: float) -> String:
	var t0 := Time.get_ticks_msec()
	while Time.get_ticks_msec() - t0 < int(timeout_s * 1000.0):
		var p := str(solo.get("_phase"))
		if p != _last_phase:
			_last_phase = p
			print("    [phase] ", p, "  (+%.1fs)" % ((Time.get_ticks_msec() - t0) / 1000.0))
		if names.has(p):
			return p
		await get_tree().process_frame
	return str(solo.get("_phase"))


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


func _walk(n: Node, out: Array, depth: int) -> void:
	if n == null or depth > 4:
		return
	out.append("%s<%s>%s" % ["  ".repeat(depth), n.get_class(), n.name])
	for c in n.get_children():
		_walk(c, out, depth + 1)



