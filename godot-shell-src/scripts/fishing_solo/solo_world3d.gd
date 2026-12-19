class_name FishingSoloWorld3D
extends Control
## 档1 3D 场景（v2 §1 / 视觉规范 §6 / 素材方案 §4~§5）：SubViewport + 相机/天光/雾/水面 shader +
## 栈桥（Quaternius 低模）/ 浮漂 / 鱼影 / 跳鱼 / 涟漪。
##
## 素材（P7）：全部真实资源，见 assets/fishing/LICENSE.md
##   models/  Quaternius LowPoly（CC0）——鱼 35 / 栈桥 4 / 船 1 / 钓竿 5 / 饵 7
##   nature/  Quaternius Stylized Nature MegaKit（CC0）——远岸树丛/灌木/草/岩石/蘑菇（glTF，自带贴图）
##   textures/water/  Render a House「Clear Pool Water Ripples」（CC0）——normal/roughness/color
##   textures/ground/ Poly Haven 草地 PBR（CC0）——远岸与湖床
##   sky/     Poly Haven「lakeside_dawn_2k.hdr」（CC0）——全景天空 + 环境光
## 探测顺序 .fbx → .glb → .gltf → .obj；缺失自动降级为半透明椭球剪影（不阻塞玩法）。
## 归一化：**不信模型自带尺寸**，按包围盒缩放，再染色。
## 约定：本节点只做表现，不含规则判定；咬口/中钩/上鱼由宿主调 API 触发演出。
## 2D 禁止画水面/鱼/涟漪（规范 §0.1）——全部在本 SubViewport 的 3D 世界里。

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const WATER_SHADER := preload("res://scripts/fishing_solo/solo_water.gdshader")
const SKY_SHADER := preload("res://scripts/fishing_solo/solo_sky.gdshader")
const MODEL_DIR := "res://assets/fishing/models/"
const NATURE_DIR := "res://assets/fishing/nature/"
const TEX_WATER := "res://assets/fishing/textures/water/"
const TEX_GROUND := "res://assets/fishing/textures/ground/"
const SKY_PANO := "res://assets/fishing/sky/dawn_lake_krea.png"    # Krea2 低模黎明湖全景（项目自有 AI 生成，非 CC0）

## 钓场观感（五钓场换皮：同场景换水色/雾/天色/鱼影密度/岸景，不换场景文件）
## amb=环境光能量、bright=整幅亮度（旧日深潭压暗）、fog=雾密度、trees=远岸树种池、
## trees_n=树数量、tree_h=树高、bush_n=灌木/草丛数、rock_n=岸石数、bed=湖床色
const SPOT_LOOK := {
	"stream": {"shallow": "3f7a6e", "deep": "17393b", "fog": "d6e6e2", "sky": "7fb6d6", "fish": 4,
			"dock": "Dock_Long", "amb": 0.95, "bright": 1.0, "fogdens": 0.0045,
			"trees": ["CommonTree_1", "CommonTree_2", "Pine_1", "TwistedTree_1"], "trees_n": 14,
			"tree_h": 6.2, "bush_n": 14, "rock_n": 8, "bed": "33453c"},
	"lake": {"shallow": "2f6a78", "deep": "122f3a", "fog": "cfe0e6", "sky": "74aed2", "fish": 5,
			"dock": "Dock_Long", "amb": 1.0, "bright": 1.0, "fogdens": 0.0038,
			"trees": ["CommonTree_4", "Pine_2", "CommonTree_1", "Bush_Common"], "trees_n": 16,
			"tree_h": 6.8, "bush_n": 16, "rock_n": 7, "bed": "3b4d46"},
	"deep": {"shallow": "1f4a52", "deep": "0a1c22", "fog": "b9ccd0", "sky": "5d8fa8", "fish": 5,
			"dock": "Dock_Long_NoRope", "amb": 0.8, "bright": 0.9, "fogdens": 0.0055,
			"trees": ["Pine_4", "DeadTree_1", "CommonTree_2"], "trees_n": 13,
			"tree_h": 7.2, "bush_n": 8, "rock_n": 12, "bed": "243336"},
	"sea": {"shallow": "1f5878", "deep": "081a2c", "fog": "c4d6e2", "sky": "6aa0c8", "fish": 6,
			"dock": "Boat", "amb": 1.05, "bright": 1.05, "fogdens": 0.0032,
			"trees": ["Pine_1", "CommonTree_1", "Bush_Common"], "trees_n": 9,
			"tree_h": 4.6, "bush_n": 6, "rock_n": 10, "bed": "1d3446"},
	"old": {"shallow": "3a2f52", "deep": "120b1e", "fog": "b7b0c8", "sky": "6a5c8c", "fish": 6,
			"dock": "Dock_Long_NoRope", "amb": 0.7, "bright": 0.62, "fogdens": 0.0075,
			"trees": ["DeadTree_3", "DeadTree_1", "TwistedTree_1"], "trees_n": 12,
			"tree_h": 7.2, "bush_n": 5, "rock_n": 9, "bed": "221a2e", "skytint": "cfc2e2"},
}

const CAM_POS := Vector3(0.0, 3.6, 8.6)
const CAM_TARGET := Vector3(0.0, 0.2, -1.6)
## 钓竿：批 3（2026-12-17）推远/压低到右下角约 1/4 画面 —— 竿身只占右侧一列（屏幕 x≈1120..1320），
## 竿梢仍在画面内（vp≈(1123,226)），竿身到浮漂落点 FLOAT_REST 的投影距离 ≈450px（验收线 200px）。
## 旧坐标 (0.10,3.02,3.92)/(0.56,2.02,7.34) 竿身斜穿画面、距浮漂仅 ~95px → 已废弃。
## 视觉规范 §6 的钓竿坐标已同步成这一组（见交底文档 §4 回写）。
const ROD_TIP := Vector3(2.60, 2.90, 3.90)
const ROD_BASE := Vector3(1.70, 1.90, 7.00)
const FLOAT_REST := Vector3(0.0, 0.0, 1.0)
## 第一人称透明手（WRAD ARMS, CC0）
const HANDS_MODEL := "res://assets/fishing/hands/arms.glb"
const HANDS_SCALE := 0.098         # 模型 AABB 跨 ~11 单位；0.115 ≈ 臂展 1.25m（第一人称近景刚好）
const HANDS_GRIP_ALONG := 0.46     # 双手落点：竿把往上 46cm
const HANDS_BICEP_DEG := 85.0      # 上臂前屈（骨局部 X 轴，左右同号自动镜像）
const HANDS_FOREARM_DEG := 55.0    # 前臂内收
const HANDS_ROLL := 0.0            # 掌心滚转微调
const HANDS_ANCHOR_OFFSET := Vector3(0.48, -0.92, 0.42)   # 肩应处（相机坐标系偏移；右手持竿 → 偏右）
## 批 3（1.3）：静置（idle）时手完全隐藏（α=0），只在抛竿/提竿/咬钩/追带/上鱼演出时显形。
## 旧值 0.30 让 idle 画面常驻一团粉色手，用户反馈"像浮在画面上的肉团"。
const HANDS_ALPHA_IDLE := 0.0
const HANDS_ALPHA_ACT := 0.55
## 远岸（批 3 / 1.5 抬高岸线）：水面在 z=SHORE_Z 收口，岸台顶面 LAND_TOP_Y 离水面 0.35m；
## 台面往后 z=-42..-82 接一块 +8.04° 缓坡山丘板（顶面 y 0.35 → 6.0）当树线背景。
## 投影：岸线 vp y≈200，最高绿像素 vp y≈95 → 岸线带 105px / 708 = 14.8%（验收 12~18%）。
const SHORE_Z := -20.0
const LAND_TOP_Y := 0.35

var _svc: SubViewportContainer
var _vp: SubViewport
var _world: Node3D
var _cam: Camera3D
var _env: Environment
var _sky_mat: ShaderMaterial
var _water_mat: ShaderMaterial
var _bobber: Node3D
var _dock_root: Node3D
var _rod_root: Node3D
var _scenery_root: Node3D
var _bed: MeshInstance3D
var _fishes: Array = []          # [{node, center, radius, speed, phase, depth, bank, has_anim}]
var _rings: Array = []           # [{node, mat, t, life, base}]
var _jumper: Node3D
var _rod_pivot: Node3D           # 竿根支点（旋转它做抛竿/咬口/提竿演出，不挪模型本身）
var _rod_a := 0.0                # 当前竿角（弧度，+ = 竿梢上扬）
var _rod_hold := 0.0             # 持续保持角（上鱼后高举）
var _rod_seq: Array = []         # 待播节拍 [[目标角, 时长], ...]
var _rod_seq_t := 0.0
var _rod_seq_hands := false      # 当前节拍是否算"演出"（亮手）；_anim_cues 的环境轻颤传 false
var _line: MeshInstance3D        # 竿梢→浮漂的真实鱼线（ImmediateMesh 带子）
var _line_mesh: ImmediateMesh
var _splash: CPUParticles3D      # 复用的一次性水花
var _contact_t := 0.0            # 浮漂接触环节拍
var _hands_root: Node3D          # 第一人称透明手（挂在 _rod_pivot 下，随竿挥动）
var _hands_skel: Skeleton3D
var _hands_sk_basis := Basis()      # 骨架节点相对手根节点的轴变换（建库时抓一次）
var _hands_mat: Array = []       # 手部透明材质（统一改 alpha）
var _hands_alpha := HANDS_ALPHA_IDLE
var _hands_target_alpha := HANDS_ALPHA_IDLE
var _reel_phase := 0.0           # 收线腕部循环相位
var _hands_debug := false
var _arm_swing := 0.0            # 挥竿附加臂摆
var _rng := RandomNumberGenerator.new()

var _spot := "stream"
var _rod_level := 0
var _t := 0.0
var _trauma := 0.0
var _bob_state := "idle"         # idle | flying | floating | pulled
var _bob_t := 0.0
var _bob_amp := 0.03
var _bob_amp_target := 0.03
var _bob_dip := 0.0
var _fake_jig := 0.0             # 假咬单次抖动幅度（指数回位，和真咬的大幅下沉区分）
var _fake_jig_t := 0.0
var _bite_fever := 0.0           # 真咬强提示窗剩余秒（期间浮漂持续大幅点动 + 密集大涟漪，P0-1）
var _bite_fever_t := 0.0
var _fever_ring_t := 0.0
var _miss_kick := 0.0            # 空竿：提竿抽空后浮漂向上弹一下再落回（P0-3）
var _miss_kick_t := 0.0
var _cue_next := 2.4             # 等待期环境提示间隔（2~3s 一次）
var _cue_t := 0.0
var _tracking := false
var _track_h := 0.5              # 批 3（1.8）：追带钩位 h（0=底 1=顶），由宿主每帧 set_track_fill 写入
var _track_h_s := 0.5            # 平滑后的 h（浮漂深度位移用，防抖）
var _jump_t := -1.0
var _jump_from := Vector3.ZERO


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_rng.randomize()
	Engine.max_fps = 60          # 性能：别空转到把风扇拉满（godot-web-perf §3）
	_svc = SubViewportContainer.new()
	_svc.stretch = true
	_svc.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_svc.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_svc)
	_vp = SubViewport.new()
	_vp.own_world_3d = true
	_vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	_vp.msaa_3d = Viewport.MSAA_DISABLED   # 性能：Web 档位关 MSAA（godot-optimize-rendering 渲染档）
	_svc.add_child(_vp)
	_world = Node3D.new()
	_vp.add_child(_world)
	_build_env()
	_build_camera()
	_build_water()
	_build_ground()
	_dock_root = Node3D.new()
	_world.add_child(_dock_root)
	_rod_root = Node3D.new()
	_world.add_child(_rod_root)
	_scenery_root = Node3D.new()
	_world.add_child(_scenery_root)
	_build_bobber()
	_build_line()
	_build_splash()
	_build_audio()
	_build_fishes()
	_build_jumper()
	set_spot("stream")
	_apply_quality()
	Quality.changed.connect(_apply_quality)
	# 视口尺寸交给引擎：SubViewportContainer(stretch=true) 会按容器尺寸自动设 SubViewport.size
	# （观景 708↔852 / 窗口 resize 都自动跟随）。**不要**手动赋 _vp.size —— Godot 4.7 在
	# stretch 开着时直接 WARNING 并忽略赋值（2026-12-16 实测报告 P0-4，原 _sync_vp_size 已删；
	# 探针实测 stretch=true 下容器 708→852→708，_vp.size 同步 708→852→708）。


## 画质档位落地（P9）：3D 视口降采样 + 省电档不画全景
## 3D 走 scaling_3d_scale，UI 仍 1:1（文字不糊）；dpr 由网页侧 getter 读同一个键。
func _apply_quality() -> void:
	if _vp != null:
		_vp.scaling_3d_scale = Quality.scale_3d()
	if _sky_mat != null:
		_sky_mat.set_shader_parameter("haze_amount", 0.46 if Quality.sky_on() else 0.62)
	if _env != null:
		var sky_col := Color("7fb6d6")
		if SPOT_LOOK.has(_spot):
			sky_col = Color(str(SPOT_LOOK[_spot]["sky"]))
		if Quality.sky_on():
			_env.background_mode = Environment.BG_SKY
			_env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
		else:
			# 省电档：不渲染全景天空，纯色天顶 + 颜色环境光（少一次全屏天空 pass）
			_env.background_mode = Environment.BG_COLOR
			_env.background_color = sky_col
			_env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
			_env.ambient_light_color = sky_col.lightened(0.35)


# ================================================================ 搭建
func _build_env() -> void:
	_env = Environment.new()
	_env.background_mode = Environment.BG_SKY
	var sky := Sky.new()
	# 全景天空走自定义 sky shader（yaw/地平线雾化/亮度都按钓场调），不用 PanoramaSkyMaterial
	_sky_mat = ShaderMaterial.new()
	_sky_mat.shader = SKY_SHADER
	if ResourceLoader.exists(SKY_PANO):
		_sky_mat.set_shader_parameter("pan", load(SKY_PANO))
	_sky_mat.set_shader_parameter("yaw", 2.35)
	_sky_mat.set_shader_parameter("haze_band", 0.16)
	sky.sky_material = _sky_mat
	sky.radiance_size = Sky.RADIANCE_SIZE_32   # 性能：环境光只要粗糙辐照度，LOW 足够
	sky.process_mode = Sky.PROCESS_MODE_QUALITY
	_env.sky = sky
	# 环境光取天空（HDRI 自带朝阳侧暖光），钓场再按 amb/bright 微调
	_env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	_env.ambient_light_energy = 0.9
	_env.ambient_light_sky_contribution = 1.0
	_env.tonemap_mode = Environment.TONE_MAPPER_LINEAR   # 性能：LINEAR 比 ACES 便宜
	_env.glow_enabled = false
	_env.ssao_enabled = false
	_env.sdfgi_enabled = false
	_env.fog_enabled = true
	_env.fog_density = 0.0045
	_env.fog_sky_affect = 0.12
	# 整幅亮度/冷热用 adjustment 统一压（旧日深潭压暗、远海提亮），不逐个材质改
	_env.adjustment_enabled = true
	_env.adjustment_brightness = 1.0
	var we := WorldEnvironment.new()
	we.environment = _env
	_world.add_child(we)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-48.0, 35.0, 0.0)
	sun.light_energy = 1.15
	sun.shadow_enabled = false       # 档1 省性能：阴影留给定稿
	_world.add_child(sun)


func _build_camera() -> void:
	_cam = Camera3D.new()
	_cam.fov = 52.0
	_cam.near = 0.1
	_cam.far = 120.0
	_world.add_child(_cam)
	_cam.transform = Transform3D(Basis.looking_at(CAM_TARGET - CAM_POS, Vector3.UP), CAM_POS)
	_cam.current = true


## 水面：PlaneMesh + 贴图驱动 shader（两层 normal 滚动 / roughness / 菲涅尔 / 接触泡沫）
func _build_water() -> void:
	var pm := PlaneMesh.new()
	pm.size = Vector2(90.0, 90.0)
	_water_mat = ShaderMaterial.new()
	_water_mat.shader = WATER_SHADER
	_water_mat.set_shader_parameter("normal_a", _tex(TEX_WATER + "water-normal.png"))
	var mi := MeshInstance3D.new()
	mi.mesh = pm
	mi.material_override = _water_mat
	mi.position = Vector3(0.0, 0.0, -6.0)
	_world.add_child(mi)


## 湖床 + 远岸 + 湿边：让半透明水看得出深度、远处有岸线和草地
func _build_ground() -> void:
	# 湖床（水下）——压暗的草地材质，透出水下暗色层次
	_bed = MeshInstance3D.new()
	var bm := PlaneMesh.new()
	bm.size = Vector2(90.0, 90.0)
	_bed.mesh = bm
	_bed.material_override = _ground_mat(Color(1, 1, 1, 1), 26.0)
	_bed.position = Vector3(0.0, -1.5, -6.0)
	_world.add_child(_bed)

	# 远岸主台（草地，批 3 / 1.5）：从 z=SHORE_Z 往远处铺到 SHORE_Z-50，顶面 LAND_TOP_Y=0.35
	# （旧版 0.10 → 岸线在画面里只剩 8% 高的一条细带；抬到 0.35 后岸线带 ≈15%）
	var land := MeshInstance3D.new()
	var lm := BoxMesh.new()
	lm.size = Vector3(160.0, 4.0, 50.0)
	land.mesh = lm
	land.material_override = _ground_mat(Color(0.72, 0.76, 0.66), 30.0)
	land.position = Vector3(0.0, LAND_TOP_Y - 2.0, SHORE_Z - 25.0)   # 顶面 y=LAND_TOP_Y
	_world.add_child(land)

	# 远景山丘板（批 3 / 1.5）：台面远端 (z=SHORE_Z-22, y=LAND_TOP_Y) 接一块 +8.04° 缓坡板，
	# 一直接到 z=SHORE_Z-62、顶 y=6.0 —— 树线背后有绿底、顶缘形成"山脊"层次（不是 5m 垂直崖壁）
	var hill := MeshInstance3D.new()
	var hm := BoxMesh.new()
	hm.size = Vector3(160.0, 1.0, 40.4)
	hill.mesh = hm
	hill.material_override = _ground_mat(Color(0.72, 0.76, 0.66), 30.0)
	hill.position = Vector3(0.0, 2.675, SHORE_Z - 42.0)   # 近缘 (z=SHORE_Z-22) 顶 0.35 → 远缘 (z=SHORE_Z-62) 顶 6.0
	hill.rotation_degrees.x = 8.04                        # 正号：越远越高（面向镜头的一侧低、背后高）
	_world.add_child(hill)

	# 浅滩（岸线前一条低于水面的沙带，透过半透明水看到浅色过渡）
	var wet := MeshInstance3D.new()
	var wm := BoxMesh.new()
	wm.size = Vector3(160.0, 1.0, 3.6)
	wet.mesh = wm
	wet.material_override = _ground_mat(Color(0.86, 0.82, 0.70), 8.0)
	wet.position = Vector3(0.0, -0.62, SHORE_Z - 1.6)     # 顶面 y=-0.12
	_world.add_child(wet)


## 远景植被：树线 / 灌木 / 草丛 / 岸石（Quaternius 自然包，按钓场换树种与密度）
func _rebuild_scenery() -> void:
	for c in _scenery_root.get_children():
		c.queue_free()
	var look: Dictionary = SPOT_LOOK.get(_spot, SPOT_LOOK["stream"])
	if _bed != null:
		_bed.material_override = _ground_mat(Color(str(look["bed"])), 26.0)
	var trees: Array = look["trees"]
	var n_trees := mini(int(look["trees_n"]), 6)   # 性能：远景树线只留 6 棵，其余交给贴图/雾
	var tree_h := float(look["tree_h"])
	var sea := str(look["dock"]) == "Boat"
	var rng := RandomNumberGenerator.new()
	rng.seed = hash(_spot) * 7919 + 13
	# 树线：三排错开，越远越矮小，凑出层次。按模型合并成 MultiMesh（draw call 从 N 降到每模型 1~2）
	var tree_batch := {}
	for i in n_trees:
		var depth := float(i % 3)
		var z := SHORE_Z - 2.5 - depth * rng.randf_range(5.0, 9.0)
		var x := rng.randf_range(-44.0, 44.0)
		if absf(x) < 5.0:
			x += 9.0 * signf(x if x != 0.0 else 1.0)     # 别把正对镜头的浮漂挡住
		var h := tree_h * rng.randf_range(0.72, 1.15) * (1.15 - depth * 0.12)
		var mn := str(trees[i % trees.size()])
		if not tree_batch.has(mn):
			tree_batch[mn] = []
		tree_batch[mn].append({"pos": Vector3(x, LAND_TOP_Y, z), "rot": rng.randf() * TAU, "h": h})
	for mn in tree_batch:
		_multimesh(mn, tree_batch[mn])
	# 灌木 / 草丛：贴着水线铺，形成岸线毛边。批 3（1.6）：改走 `_plant()` 整模型节点 ——
	# 旧版 `_multimesh()` 只截模型第一个 MeshInstance，Grass_Wispy_Tall 只剩一根细长绿叶，
	# 在右侧地平线上就是那根"黄绿竖条"（探针实测 x≈1195）。这里只有 4 丛，多 4~8 个节点开销可忽略。
	var bushes := ["Bush_Common", "Bush_Common_Flowers", "Grass_Wispy_Tall", "Grass_Common_Tall",
			"Fern_1", "Plant_1_Big", "Flower_3_Group", "Clover_1"]
	for i in mini(int(look["bush_n"]), 4):   # 性能：灌木/草 4 丛
		var plant_name := str(bushes[i % bushes.size()])
		var h := 1.1 if not plant_name.begins_with("Grass") else 0.75
		var bz := SHORE_Z + rng.randf_range(-1.6, 2.6)
		var plant := _plant(plant_name, h * rng.randf_range(0.8, 1.25))
		if plant == null:
			continue
		plant.position = Vector3(rng.randf_range(-30.0, 30.0),
				LAND_TOP_Y if bz <= SHORE_Z else 0.02, bz)
		plant.rotation.y = rng.randf() * TAU
		_scenery_root.add_child(plant)
	# 岸石 / 卵石：一半在岸上，一半落在浅水里（半沉，读得出"水到哪儿"）
	var rocks := ["Rock_Medium_1", "Rock_Medium_2", "Pebble_Round_1", "Pebble_Square_1",
			"RockPath_Round_Thin"]
	var rock_batch := {}
	for i in mini(int(look["rock_n"]), 5):   # 性能：岸石 5 块
		var rock_name := str(rocks[i % rocks.size()])
		var h := rng.randf_range(0.5, 1.4) if rock_name.begins_with("Rock_Medium") else rng.randf_range(0.16, 0.4)
		var in_water := rng.randf() < 0.45 and not sea
		if not rock_batch.has(rock_name):
			rock_batch[rock_name] = []
		rock_batch[rock_name].append({"pos": Vector3(rng.randf_range(-26.0, 26.0),
				0.05 if in_water else LAND_TOP_Y + 0.02,
				SHORE_Z + rng.randf_range(0.4, 3.4) if in_water else SHORE_Z - rng.randf_range(0.2, 2.2)),
				"rot": rng.randf() * TAU, "h": h})
	for mn in rock_batch:
		_multimesh(mn, rock_batch[mn])
	# 远海：对岸变成一串小岛（矮树 + 石头），别做出"湖岸"感
	if sea:
		var isl_batch := {}
		for i in 3:
			var mn2 := str(trees[i % trees.size()])
			if not isl_batch.has(mn2):
				isl_batch[mn2] = []
			isl_batch[mn2].append({"pos": Vector3(rng.randf_range(-52.0, 52.0), LAND_TOP_Y,
					SHORE_Z - rng.randf_range(4.0, 26.0)), "rot": 0.0, "h": rng.randf_range(3.0, 5.0)})
		for mn2 in isl_batch:
			_multimesh(mn2, isl_batch[mn2])


## 同模型重复道具 → 1 个 MultiMeshInstance3D（godot-optimize-rendering「GPU Instancing」）
## items: [{pos, rot, h}]；模型缩放按高度归一化、底面锚到 y=pos.y
func _multimesh(model_name: String, items: Array) -> void:
	if items.is_empty():
		return
	var inst := _load_model(model_name)
	if inst == null:
		return
	var mi: MeshInstance3D = null
	for n in inst.find_children("*", "MeshInstance3D", true, false):
		mi = n as MeshInstance3D
		break
	if mi == null or mi.mesh == null:
		inst.queue_free()
		return
	# mesh 节点相对实例根的累计变换（glb 里常带自己的轴/缩放）
	var chain: Array = []
	var node: Node = mi
	while node != null and node != inst:
		chain.push_front(node.transform)
		node = node.get_parent()
	var acc := Transform3D(Basis(), Vector3.ZERO)
	for t in chain:
		acc = acc * (t as Transform3D)
	var box := _mesh_aabb(inst)
	var mesh: Mesh = mi.mesh
	inst.queue_free()
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.mesh = mesh
	mm.instance_count = items.size()
	for i in items.size():
		var it: Dictionary = items[i]
		var h := maxf(float(it["h"]), 0.01)
		var k := h / maxf(box.size.y, 0.001)
		var basis := Basis(Vector3.UP, float(it["rot"])) * acc.basis.scaled(Vector3.ONE * k)
		var pos: Vector3 = it["pos"]
		# 底面锚到 pos.y：acc 变换后的包围盒最低点抬到 0
		pos.y -= (acc * box).position.y * k
		mm.set_instance_transform(i, Transform3D(basis, pos))
	var mmi := MultiMeshInstance3D.new()
	mmi.name = model_name          # 便于排查/验收定位（同名自动加后缀）
	mmi.multimesh = mm
	mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	mmi.visibility_range_end = 72.0
	mmi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF
	_scenery_root.add_child(mmi)


## 贴图（先 exists 再 load，缺失返 null 由材质回退纯色）
static func _tex(path: String) -> Texture2D:
	if not ResourceLoader.exists(path):
		return null
	var t: Resource = load(path)
	return t as Texture2D


## 地面材质：草地 PBR（diffuse + normal + roughness），tile 单位米
func _ground_mat(tint: Color, tile_m: float) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.albedo_color = tint
	m.roughness = 0.95
	m.albedo_texture = _tex(TEX_GROUND + "grass_ground_diff_2k.jpg")
	var nrm := _tex(TEX_GROUND + "grass_ground_nor_gl_2k.jpg")
	if nrm != null:
		m.normal_enabled = true
		m.normal_texture = nrm
		m.normal_scale = 0.8
	var rgh := _tex(TEX_GROUND + "grass_ground_rough_2k.jpg")
	if rgh != null:
		m.roughness_texture = rgh
		m.roughness_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_RED
	# BoxMesh/PlaneMesh 的 UV 是 0..1：按世界尺寸换算 tile（草地 2m 一贴太密，放大到 tile_m）
	m.uv1_triplanar = true
	m.uv1_world_triplanar = true
	m.uv1_scale = Vector3.ONE / maxf(tile_m, 0.01)
	return m


## 栈桥/船：有 Quaternius 模型用模型，缺失回退程序化盒子。
func _rebuild_dock() -> void:
	for c in _dock_root.get_children():
		c.queue_free()
	var look: Dictionary = SPOT_LOOK.get(_spot, SPOT_LOOK["stream"])
	var model := str(look["dock"])
	var boat := model == "Boat"
	var prop := _prop(model, 3.4 if boat else 7.2, "z")
	if prop != null:
		_dock_root.add_child(prop)
		prop.position = Vector3(0.0, 0.05 if boat else 0.0, 6.2 if boat else 6.6)
		if not boat:
			var stairs := _prop("Dock_Stairs", 2.0, "z")
			if stairs != null:
				_dock_root.add_child(stairs)
				stairs.position = Vector3(0.0, 0.0, 9.2)
		_sync_foam()
		return
	var wood := StandardMaterial3D.new()
	wood.albedo_color = Color("8f7250")
	wood.roughness = 0.85
	var deck := MeshInstance3D.new()
	var bm := BoxMesh.new()
	bm.size = Vector3(2.6, 0.16, 7.5)
	deck.mesh = bm
	deck.material_override = wood
	deck.position = Vector3(0.0, 0.34, 6.4)
	_dock_root.add_child(deck)
	for sx in [-1.15, 1.15]:
		var post := MeshInstance3D.new()
		var cm := CylinderMesh.new()
		cm.top_radius = 0.09
		cm.bottom_radius = 0.09
		cm.height = 1.2
		post.mesh = cm
		post.material_override = wood
		post.position = Vector3(sx, 0.1, 3.0)
		_dock_root.add_child(post)


## 钓竿：按钓具等级换 FishingRod_Lvl1..5（0 级 = Lvl1），缺失回退细杆。
## 模型挂在竿根支点 `_rod_pivot` 下（支点位于 ROD_BASE），演出只转支点、不动模型本身。
func _rebuild_rod() -> void:
	for c in _rod_root.get_children():
		c.queue_free()
	_rod_pivot = Node3D.new()
	_rod_pivot.position = ROD_BASE
	_rod_root.add_child(_rod_pivot)
	var lvl := clampi(_rod_level + 1, 1, 5)
	var axis := ROD_TIP - ROD_BASE
	var prop := _prop("FishingRod_Lvl%d" % lvl, axis.length(), "y")
	if prop != null:
		_rod_pivot.add_child(prop)
		_aim(prop, Vector3.ZERO, axis)
		# _prop 已把模型居中：沿竿方向补半根，让竿把落在支点上（否则竿从中间穿出去、线头对不上）
		prop.position = axis.normalized() * (axis.length() * 0.5)
		_build_hands()
		return
	var wood := StandardMaterial3D.new()
	wood.albedo_color = Color("8f7250")
	var rod := MeshInstance3D.new()
	var rm := CylinderMesh.new()
	rm.top_radius = 0.012
	rm.bottom_radius = 0.03
	rm.height = 4.4
	rod.mesh = rm
	rod.material_override = wood
	_rod_pivot.add_child(rod)
	_aim(rod, Vector3.ZERO, axis)
	rod.position = axis.normalized() * (axis.length() * 0.5)
	_build_hands()


# ================================================================ 第一人称透明手（P9）
## WRAD ARMS（wriks, CC0）：只有前臂+手，1200 tris，50 骨。
## 做法：骨摆成握竿姿态 → 用「腕中点」反推整条手臂位姿，保证手真的落在竿把上，
## 而不是靠手调坐标去猜。挂 _rod_pivot 下，挥竿时手与竿同步。
func _build_hands() -> void:
	_hands_root = null
	_hands_mat.clear()
	if not ResourceLoader.exists(HANDS_MODEL):
		return
	var ps: PackedScene = load(HANDS_MODEL)
	if ps == null:
		return
	var inst := ps.instantiate()
	_hands_root = Node3D.new()
	_rod_pivot.add_child(_hands_root)
	_hands_root.add_child(inst)
	_hands_skel = null
	for n in inst.find_children("*", "Skeleton3D", true, false):
		_hands_skel = n as Skeleton3D
		break
	if _hands_skel == null:
		_hands_root.queue_free()
		_hands_root = null
		return
	# 握竿基础姿态：用「骨局部轴」摆臂，左右同号才会自动镜像（模型空间轴会左右不对称）
	_pose_grip(0.0, 0.0)
	_dress_hands(inst)
	# 骨架节点自带 glb 的轴变换；只取一次（每帧重读会把上一帧的缩放进来的反馈闭环）
	_hands_root.transform = Transform3D(Basis(), Vector3.ZERO)
	_hands_sk_basis = _hands_root.global_transform.affine_inverse().basis * _hands_skel.global_transform.basis


## 握竿基础姿态 + 收线/呼吸偏移。bend=呼吸附加角(rad)，reel=收线相位(rad)
## 每帧「绝对」重设（不用 additive，否则每帧叠加会慢慢把手拧成麻花）
func _pose_grip(bend: float, reel: float) -> void:
	if _hands_skel == null:
		return
	for side in ["r", "l"]:
		var fore := HANDS_FOREARM_DEG + (0.0 if side == "r" else 9.0)
		# 左臂略伸一点，两手沿竿错开成"上下并握"，不至于糊成一团
		_set_rot_q("bicep." + side, Quaternion(Vector3.RIGHT, deg_to_rad(HANDS_BICEP_DEG) + bend))
		_set_rot_q("forearm." + side, Quaternion(Vector3.RIGHT, deg_to_rad(fore) + bend * 0.6))
		for f in ["pinky", "ring", "middle", "index"]:
			for seg in [1, 2, 3]:
				_set_rot("finger_%s%d.%s" % [f, seg, side], Vector3.RIGHT,
						deg_to_rad(16.0 if seg < 3 else 10.0))
	# 右手收线：腕绕轮轴小幅循环（只在追带时给相位，平时 reel 近似 0）
	_set_rot_q("wrist.r", Quaternion(Vector3.RIGHT, sin(reel) * 0.26))


## 绝对设置某骨骼姿态（局部轴；左右同名骨同号即可自动镜像）
func _set_rot(bone: String, axis: Vector3, angle: float) -> void:
	_set_rot_q(bone, Quaternion(axis, angle))


func _set_rot_q(bone: String, q: Quaternion) -> void:
	if _hands_skel == null:
		return
	var i := _hands_skel.find_bone(bone)
	if i < 0:
		return
	_hands_skel.set_bone_pose_rotation(i, q)


## 透明化 + 只上 layer 2（鱼卡/图鉴的子相机看不见手）+ 不投影
func _dress_hands(inst: Node) -> void:
	for n in inst.find_children("*", "MeshInstance3D", true, false):
		var mi := n as MeshInstance3D
		mi.layers = 1 << 1
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		mi.extra_cull_margin = 0.2
		if mi.mesh == null:
			continue
		var mesh: Mesh = mi.mesh.duplicate()
		for s in mesh.get_surface_count():
			var src := mesh.surface_get_material(s)
			var mat: StandardMaterial3D
			if src is StandardMaterial3D:
				mat = (src as StandardMaterial3D).duplicate() as StandardMaterial3D
			else:
				mat = StandardMaterial3D.new()
			mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
			mat.albedo_color = Color(mat.albedo_color.r, mat.albedo_color.g,
					mat.albedo_color.b, _hands_alpha)
			mat.rim_enabled = true
			mat.rim = 0.4
			mat.rim_tint = 0.45
			mat.roughness = 0.55
			mat.metallic = 0.0
			mesh.surface_set_material(s, mat)
			if not _hands_mat.has(mat):
				_hands_mat.append(mat)
		mi.mesh = mesh


## 把「腕中点」钉到竿把上：只算位姿，不猜坐标。
## arm_dir = 模型空间里"手→肩"方向；D = 世界(竿局部)里"手→肩应处"方向，两者对齐。
## 每帧重算（竿在抛/提/咬时 pivot 会转，手必须跟着钉在竿上）。
func _hands_place() -> void:
	if _hands_root == null or _hands_skel == null or _rod_pivot == null:
		return
	var i_l := _hands_skel.find_bone("wrist.l")
	var i_r := _hands_skel.find_bone("wrist.r")
	if i_l < 0 or i_r < 0:
		return
	var mid := (_hands_skel.get_bone_global_pose(i_l).origin
			+ _hands_skel.get_bone_global_pose(i_r).origin) * 0.5
	var bl := _hands_skel.find_bone("bicep.l")
	var br := _hands_skel.find_bone("bicep.r")
	var sh := (_hands_skel.get_bone_global_pose(bl).origin
			+ _hands_skel.get_bone_global_pose(br).origin) * 0.5
	var arm_dir := sh - mid
	if arm_dir.length() < 0.001:
		return
	# 骨骼空间 ≠ 世界空间：用建库时抓到一次的骨架轴变换（不每帧重读，否则缩放会反馈自乘）
	var axis := (ROD_TIP - ROD_BASE).normalized()
	var g_world := _rod_pivot.global_transform * (axis * HANDS_GRIP_ALONG)
	# 肩应在相机下方偏后（手从画外下方伸上来够竿，不是从镜头里钻出来）
	var anchor := CAM_POS + HANDS_ANCHOR_OFFSET
	var d := (anchor - g_world)
	if d.length() < 0.001:
		return
	var wd1 := (_hands_sk_basis * arm_dir).normalized()
	var align := Basis(Quaternion(wd1, d.normalized()))
	var m := align * _hands_sk_basis * Basis().scaled(Vector3.ONE * HANDS_SCALE)
	_hands_root.global_transform = Transform3D(m, g_world - m * mid)
	if _hands_debug:
		print("[hands] target=", g_world, " wristMid=", _hands_root.global_transform * mid)


## 手部每帧：透明度过渡 + 呼吸 / 收线骨上小动作 + 钉回竿把（幅度小，不抢水面）
func _hands_tick(delta: float) -> void:
	if _hands_root == null or _hands_skel == null:
		return
	# 演出/收线时显形（α=0.55），静置时 α=0 且整只手隐藏（批 3 / 1.3：idle 不许常驻粉色手）
	var want := HANDS_ALPHA_ACT if (_tracking or _rod_hold > 0.0 or (not _rod_seq.is_empty() and _rod_seq_hands)) else HANDS_ALPHA_IDLE
	_hands_target_alpha = want
	_hands_alpha = lerpf(_hands_alpha, _hands_target_alpha, clampf(delta * 6.0, 0.0, 1.0))
	for mat in _hands_mat:
		var c: Color = (mat as StandardMaterial3D).albedo_color
		if absf(c.a - _hands_alpha) > 0.004:
			c.a = _hands_alpha
			(mat as StandardMaterial3D).albedo_color = c
	# 批 3（1.3）：α 归零后连节点一起藏（透明材质 α=0 仍走绘制，藏着更干净；重建后 α 0→0.55 自动亮回来）
	_hands_root.visible = _hands_alpha > 0.02
	if not _hands_root.visible:
		return
	_reel_phase += delta * (7.0 if _tracking else 0.0)
	# 呼吸 + 挥竿附加臂摆（振幅 0.02rad 级，只做"活得"不抢画面）
	var breathe := sin(_t * 1.3) * 0.018 + _arm_swing * 0.10
	_pose_grip(breathe, _reel_phase)
	_hands_place()


func _hands_alpha_to(v: float) -> void:
	_hands_target_alpha = v


## 鱼线：ImmediateMesh 三角带（1px 线段在水面上太细看不见），每帧按竿梢→浮漂重算
func _build_line() -> void:
	_line_mesh = ImmediateMesh.new()
	_line = MeshInstance3D.new()
	_line.mesh = _line_mesh
	var m := StandardMaterial3D.new()
	m.albedo_color = Color(0.84, 0.87, 0.83, 0.92)
	m.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	m.cull_mode = BaseMaterial3D.CULL_DISABLED
	_line.material_override = m
	_line.visible = false
	_world.add_child(_line)


## 水花：一个复用的 CPUParticles3D（兼容渲染器优先；GPUParticles3D 在 web/GLES3 上不稳）
func _build_splash() -> void:
	_splash = CPUParticles3D.new()
	_splash.emitting = false
	_splash.one_shot = true
	_splash.amount = 14
	_splash.lifetime = 0.5
	_splash.explosiveness = 0.92
	_splash.direction = Vector3(0, 1, 0)
	_splash.spread = 55.0
	_splash.initial_velocity_min = 0.8
	_splash.initial_velocity_max = 2.1
	_splash.gravity = Vector3(0, -6.5, 0)
	_splash.scale_amount_min = 0.5
	_splash.scale_amount_max = 1.3
	var q := QuadMesh.new()
	q.size = Vector2(0.075, 0.075)
	var m := StandardMaterial3D.new()
	m.albedo_color = Color(1, 1, 1, 0.85)
	var drop := _tex("res://assets/fishing/fx/splash_droplet.png")
	if drop != null:
		m.albedo_texture = drop
	m.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	m.billboard_mode = BaseMaterial3D.BILLBOARD_ENABLED
	m.cull_mode = BaseMaterial3D.CULL_DISABLED
	q.material = m
	_splash.mesh = q
	_splash.visible = false
	_world.add_child(_splash)


func _splash_at(p: Vector3, big := false) -> void:
	if _splash == null:
		return
	_splash.position = Vector3(p.x, maxf(p.y, 0.03), p.z)
	_splash.amount = mini(20 if big else 13, Quality.particle_cap())
	_splash.visible = true
	_splash.restart()
	_splash.emitting = true


## 接触泡沫：栈桥两根立柱 + 浮漂落点写进水面 shader（水下接触感）
func _sync_foam() -> void:
	if _water_mat == null:
		return
	var boat := str(SPOT_LOOK[_spot]["dock"]) == "Boat"
	var r := 0.95 if boat else 0.62
	_water_mat.set_shader_parameter("foam_a", Vector4(-1.15 if not boat else -0.7, 3.0 if not boat else 6.0, r, 0.9))
	_water_mat.set_shader_parameter("foam_b", Vector4(1.15 if not boat else 0.7, 3.0 if not boat else 6.0, r, 0.9))
	_water_mat.set_shader_parameter("foam_c", Vector4(FLOAT_REST.x, FLOAT_REST.z, 0.42, 1.0))


func _build_bobber() -> void:
	_bobber = Node3D.new()
	_world.add_child(_bobber)
	var red := StandardMaterial3D.new()
	red.albedo_color = Color("e8746a")
	var white := StandardMaterial3D.new()
	white.albedo_color = Color("f6f3ee")
	var lower := MeshInstance3D.new()
	var s1 := SphereMesh.new()
	s1.radius = 0.09
	s1.height = 0.18
	lower.mesh = s1
	lower.material_override = white
	_bobber.add_child(lower)
	var upper := MeshInstance3D.new()
	var s2 := SphereMesh.new()
	s2.radius = 0.07
	s2.height = 0.14
	upper.mesh = s2
	upper.material_override = red
	upper.position = Vector3(0.0, 0.12, 0.0)
	_bobber.add_child(upper)
	# 露出水面的荧光竿稍：深色水面上 7~10m 以外只看球体会糊成一粒，加根亮杆才有"有鱼在等"的读数
	var tip_mat := StandardMaterial3D.new()
	tip_mat.albedo_color = Color("ff8a4c")
	tip_mat.emission_enabled = true
	tip_mat.emission = Color("ff6a2a")
	tip_mat.emission_energy_multiplier = 0.9
	tip_mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	var tip := MeshInstance3D.new()
	var cyl := CylinderMesh.new()
	cyl.top_radius = 0.006
	cyl.bottom_radius = 0.010
	cyl.height = 0.16
	cyl.radial_segments = 6
	tip.mesh = cyl
	tip.material_override = tip_mat
	tip.position = Vector3(0.0, 0.24, 0.0)
	_bobber.add_child(tip)
	_bobber.visible = false


func _build_fishes() -> void:
	# 批 3（1.4）：节点数上限 6（SPOT_LOOK.fish：溪4/湖5/潭5/海6/古6），按钓场显隐
	for i in 6:
		var node := Node3D.new()
		_world.add_child(node)
		node.visible = false
		_fishes.append({"node": node, "center": Vector3.ZERO, "radius": 2.0,
				"speed": 0.3, "phase": 0.0, "depth": -0.5, "bank": 0.0,
				"heading": 0.0, "has_anim": false})


func _build_jumper() -> void:
	_jumper = Node3D.new()
	_world.add_child(_jumper)
	_jumper.visible = false


# ================================================================ 演出节拍（竿 / 线 / 水花）
## 推一段竿角节拍：[[目标角(rad), 时长(s)], ...]，播完回落到 _rod_hold 或 0
## hands=true 时这段节拍算「演出」，手会跟着显形（α=0.55）；等待期的竿梢轻颤（_anim_cues）传 false ——
## 那是环境提示不是操作演出，不该每隔 2~3 秒把手亮出来闪一下（批 3 / 1.3 idle 不许见手）。
func _rod_play(beats: Array, hands := true) -> void:
	_rod_seq = beats.duplicate()
	_rod_seq_t = 0.0
	_rod_seq_hands = hands


## 竿梢世界坐标（支点旋转后），鱼线从这儿拉出去
func rod_tip() -> Vector3:
	if _rod_pivot == null:
		return ROD_TIP
	return _rod_pivot.transform * (ROD_TIP - ROD_BASE)


func _rod_tick(delta: float) -> void:
	if _rod_pivot == null:
		return
	var target := _rod_hold
	if not _rod_seq.is_empty():
		var beat: Array = _rod_seq[0]
		target = float(beat[0])
		_rod_seq_t += delta
		if _rod_seq_t >= float(beat[1]):
			_rod_seq.pop_front()
			_rod_seq_t = 0.0
	elif _tracking:
		# 追带：按住加力时竿梢吃劲下压、松开回弹（配合鱼线变直/变弯）
		target = _rod_hold + 0.06 + sin(_t * 7.5) * (0.03 + _bob_amp * 0.6)
	# 阻尼跟随：小幅度但有回弹，不会像整根模型被硬掰
	var prev := _rod_a
	_rod_a = lerpf(_rod_a, target, clampf(delta * 13.0, 0.0, 1.0))
	# 臂摆跟随竿角速度（手要跟着竿动，不能像两根筷子插在竿上）
	if delta > 0.0001:
		_arm_swing = lerpf(_arm_swing, clampf((_rod_a - prev) / delta * 0.06, -0.45, 0.45),
				clampf(delta * 9.0, 0.0, 1.0))
	_rod_pivot.rotation.x = _rod_a
	# 追带/提竿时加一点横向微抖（幅度 0.01rad 级，远看不出"整根晃"）
	_rod_pivot.rotation.z = sin(_t * 9.0) * (0.012 if _tracking else 0.004)


func _line_tick() -> void:
	if _line == null:
		return
	var show := _bobber != null and _bobber.visible and _bob_state != "idle"
	_line.visible = show
	if not show:
		return
	var a := rod_tip()
	var b := _bobber.position + Vector3(0.0, 0.05, 0.0)
	var sag := 0.55
	match _bob_state:
		"flying": sag = 0.22
		"pulled": sag = 0.04
		"snapped": sag = 0.05     # 断线：线被拽得绷直
		"dash": sag = 0.22        # 跑鱼：线斜拽进水里
		"floating": sag = 0.55
	if _tracking:
		sag = 0.10
	if _rod_hold > 0.0:
		sag = 0.03
	# 三角带（世界朝上），宽度 3.2cm；深水里深灰色会彻底消失，必须用浅色线
	var flat := Vector3(b.x - a.x, 0.0, b.z - a.z)
	var side := flat.cross(Vector3.UP)
	if side.length() < 0.0001:
		side = Vector3(0.0, 0.0, 0.012)
	side = side.normalized() * 0.016
	_line_mesh.clear_surfaces()
	_line_mesh.surface_begin(Mesh.PRIMITIVE_TRIANGLE_STRIP)
	var n := 16
	for i in n + 1:
		var k := float(i) / float(n)
		var p := a.lerp(b, k)
		p.y -= sag * sin(k * PI) * (1.0 - k * 0.3)
		_line_mesh.surface_add_vertex(p - side)
		_line_mesh.surface_add_vertex(p + side)
	_line_mesh.surface_end()


# ================================================================ 鱼动画
## 找 AnimationPlayer 播 Quaternius 自带的鱼泳动画（"Fish_Armature|Swimming_Normal" 等）。
## 返回 false = 该模型没有动画，调用方自行降级（摆尾/侧倾），绝不报错、绝不定格。
static func play_fish_anim(root: Node, anim := "Swimming_Normal", speed := 1.0, phase := 0.0) -> bool:
	if root == null or not root.is_inside_tree():
		return false
	for n in root.find_children("*", "AnimationPlayer", true, false):
		var ap := n as AnimationPlayer
		var key := ""
		if ap.has_animation(anim):
			key = anim
		else:
			for a: String in ap.get_animation_list():
				if a.ends_with("|" + anim):
					key = a
					break
		if key == "":
			continue
		var a2 := ap.get_animation(key)
		if a2 != null:
			a2.loop_mode = Animation.LOOP_LINEAR
		ap.play(key, -1, speed)
		if phase > 0.0 and a2 != null and a2.length > 0.01:
			ap.seek(fposmod(phase, 1.0) * a2.length, true)
		return true
	return false


# ================================================================ 模型
## 模型名 → 实例（鱼/道具在 models/，自然植被在 nature/；先 exists 再 load，避免报错）
static func _load_model(model_name: String) -> Node3D:
	if model_name == "":
		return null
	for dir: String in [MODEL_DIR, NATURE_DIR]:
		for ext: String in ["fbx", "glb", "gltf", "obj"]:
			var path: String = dir + model_name + "." + ext
			if not ResourceLoader.exists(path):
				continue
			var fs: Resource = load(path)
			if fs is PackedScene:
				var inst: Node = (fs as PackedScene).instantiate()
				if inst is Node3D:
					return inst as Node3D
				inst.queue_free()
	return null


## 资源包围盒（不含骨架变形，低模够用）
static func _mesh_aabb(root: Node) -> AABB:
	var box := AABB()
	var has := false
	var stack: Array = [[root, Transform3D.IDENTITY]]
	while not stack.is_empty():
		var item: Array = stack.pop_back()
		var n: Node = item[0]
		var xf: Transform3D = item[1]
		if n is MeshInstance3D and (n as MeshInstance3D).mesh != null:
			var a: AABB = xf * (n as MeshInstance3D).mesh.get_aabb()
			box = a if not has else box.merge(a)
			has = true
		for ch in n.get_children():
			if ch is Node3D:
				stack.append([ch, xf * (ch as Node3D).transform])
			else:
				stack.append([ch, xf])
	return box


static func _all_meshes(root: Node) -> Array:
	var out: Array = []
	var stack: Array = [root]
	while not stack.is_empty():
		var n: Node = stack.pop_back()
		if n is MeshInstance3D:
			out.append(n)
		for ch in n.get_children():
			stack.append(ch)
	return out


## 归一化道具：最长边缩到 target_len，并把该轴转到 axis（x/y/z）。
static func _prop(model_name: String, target_len: float, axis: String) -> Node3D:
	var inst := _load_model(model_name)
	if inst == null:
		return null
	var wrap := Node3D.new()
	var inner := Node3D.new()
	wrap.add_child(inner)
	inner.add_child(inst)
	var a := _mesh_aabb(inner)
	var longest := "x"
	if a.size.y >= a.size.z and a.size.y >= a.size.x:
		longest = "y"
	elif a.size.z >= a.size.x:
		longest = "z"
	if longest != axis:
		if (longest == "x" and axis == "z") or (longest == "z" and axis == "x"):
			inst.rotation.y = PI * 0.5
		elif (longest == "y" and axis == "z") or (longest == "z" and axis == "y"):
			inst.rotation.x = PI * 0.5
		else:
			inst.rotation.z = PI * 0.5
		a = _mesh_aabb(inner)
	var dim := a.size.x
	if axis == "y":
		dim = a.size.y
	elif axis == "z":
		dim = a.size.z
	inner.position = -a.get_center()
	wrap.scale = Vector3.ONE * (target_len / maxf(dim, 0.001))
	return wrap


## 植被/岩石：按高度归一化并**让底面对齐 y=0**（不旋转，树是立着长的）
static func _plant(model_name: String, height: float) -> Node3D:
	var inst := _load_model(model_name)
	if inst == null:
		return null
	var wrap := Node3D.new()
	var inner := Node3D.new()
	wrap.add_child(inner)
	inner.add_child(inst)
	var a := _mesh_aabb(inner)
	var k := height / maxf(a.size.y, 0.001)
	inner.scale = Vector3.ONE * k
	inner.position = Vector3(-(a.position.x + a.size.x * 0.5) * k,
			-a.position.y * k, -(a.position.z + a.size.z * 0.5) * k)
	_cull_far(wrap)
	return wrap


## 远景道具超过 72m 直接不画（比 LOD 链便宜，godot-web-perf §4）
static func _cull_far(root: Node, dist := 72.0) -> void:
	for n in _all_meshes(root):
		var mi := n as MeshInstance3D
		mi.visibility_range_end = dist
		mi.visibility_range_fade_mode = GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF


## 鱼体：MODEL_MAP → 模型实例（按包围盒归一化 + 染色），无模型 → 椭球剪影。
## 静态：图鉴转台也复用同一套（不要各写一套加载逻辑）。
static func make_fish(id: String) -> Node3D:
	var holder := Node3D.new()
	var spec: Dictionary = Data.MODEL_MAP.get(id, {})
	var scale_tier := str(spec.get("scale", "M"))
	var target := float(spec.get("len", Data.MODEL_SCALE.get(scale_tier, 0.9)))
	var inst := _load_model(str(spec.get("model", "")))
	if inst != null:
		var inner := Node3D.new()
		holder.add_child(inner)
		inner.add_child(inst)
		var a := _mesh_aabb(inner)
		var length := maxf(maxf(a.size.x, a.size.z), 0.001)
		var k := target / length
		inner.scale = Vector3.ONE * k
		inner.position = -a.get_center() * k
		_tint(inner, spec)
		# 入树后自动播泳姿动画（模型自带 Fish_Armature|Swimming_Normal）；无动画则静默返回 false
		holder.tree_entered.connect(play_fish_anim.bind(holder, "Swimming_Normal", 1.0, 0.0))
		return holder
	var mi := MeshInstance3D.new()
	var sm := SphereMesh.new()
	sm.radius = 0.5
	sm.height = 1.0
	mi.mesh = sm
	mi.scale = Vector3(0.26, 0.30, 0.92) * (target / 0.9)
	var mat := StandardMaterial3D.new()
	var col := Color(0.03, 0.08, 0.07, 0.72)
	if spec.has("tint"):
		col = Color(str(spec["tint"]))
		col.a = float(spec.get("alpha", 0.72))
	mat.albedo_color = col
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mi.material_override = mat
	holder.add_child(mi)
	return holder


static func _tint(root: Node, spec: Dictionary) -> void:
	if not spec.has("tint") and not spec.has("alpha"):
		return
	var col := Color(str(spec.get("tint", "ffffff")))
	col.a = float(spec.get("alpha", 1.0))
	var mat := StandardMaterial3D.new()
	mat.albedo_color = col
	mat.roughness = 0.65
	if col.a < 1.0:
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	for m in _all_meshes(root):
		(m as MeshInstance3D).material_override = mat


## 展示用材质整理：卡片/图鉴里的鱼要能看出鳞光，水下剪影那套不行。
## 低模鱼自带的是「每面一个平色 StandardMaterial（roughness 1、无高光）」，
## 放在白底卡片上会变成一块泥巴色疙瘩；这里逐面复制材质、压低粗糙度、补边光(rim)。
static func dress_fish_display(root: Node) -> void:
	for mi in _all_meshes(root):
		var m := mi as MeshInstance3D
		if m.mesh == null:
			continue
		var mesh: Mesh = m.mesh.duplicate()      # 只改这份实例，不动共享的进口资源
		for s in mesh.get_surface_count():
			var src := mesh.surface_get_material(s)
			var mat: StandardMaterial3D
			if src is StandardMaterial3D:
				mat = (src as StandardMaterial3D).duplicate() as StandardMaterial3D
				mat.albedo_color = mat.albedo_color.lerp(
						Color(1, 1, 1, mat.albedo_color.a), 0.16)
			else:
				mat = StandardMaterial3D.new()
			mat.roughness = 0.4
			mat.metallic = 0.04
			mat.metallic_specular = 0.62
			mat.rim_enabled = true
			mat.rim = 0.5
			mat.rim_tint = 0.4
			mesh.surface_set_material(s, mat)
		m.mesh = mesh


## 把 node 的 +Y 轴对准 from→to（Godot 4 不能在树外 look_at，用基向量直接搭）
static func _aim(node: Node3D, from: Vector3, to: Vector3) -> void:
	var dir := (to - from).normalized()
	var right := dir.cross(Vector3.UP)
	if right.length() < 0.001:
		right = dir.cross(Vector3.RIGHT)
	right = right.normalized()
	var fwd := right.cross(dir).normalized()
	var s := node.scale
	node.transform = Transform3D(Basis(right, dir, fwd), from)
	node.scale = s


# ================================================================ 演出 API（宿主调用）
func set_spot(id: String) -> void:
	if not SPOT_LOOK.has(id):
		id = "stream"
	var changed := id != _spot
	_spot = id
	var look: Dictionary = SPOT_LOOK[id]
	_water_mat.set_shader_parameter("shallow_color", Color(str(look["shallow"])))
	_water_mat.set_shader_parameter("deep_color", Color(str(look["deep"])))
	_water_mat.set_shader_parameter("sky_color", Color(str(look["sky"])))
	_env.fog_light_color = Color(str(look["fog"]))
	_env.fog_density = float(look["fogdens"])
	_env.ambient_light_energy = float(look["amb"])
	_env.adjustment_brightness = float(look["bright"])
	_sky_mat.set_shader_parameter("haze_color", Color(str(look["fog"])))
	_sky_mat.set_shader_parameter("bright", float(look["bright"]))
	_sky_mat.set_shader_parameter("tint", Color(str(look.get("skytint", "ffffff"))))
	var n := int(look["fish"])
	for i in _fishes.size():
		var f: Dictionary = _fishes[i]
		var node: Node3D = f["node"]
		node.visible = i < n
		f["center"] = Vector3(_rng.randf_range(-3.5, 3.5), 0.0, _rng.randf_range(-4.5, 0.5))
		f["radius"] = _rng.randf_range(1.2, 3.0)
		f["speed"] = _rng.randf_range(0.18, 0.42) * (1.0 if _rng.randf() < 0.5 else -1.0)
		f["phase"] = _rng.randf() * TAU
		# 批 3（1.4）：水平面投影剪影取代 y∈[-0.75,-0.35] 水下真模型 —— 水面 ALPHA=0.88 只透 12%，
		# 水下真模型实测与旁边水像素差 ≈0（看不见），旧版亮色模型又读成"白斑"。
		# 改 y=+0.09~0.15（略浮在水面波峰 0.052 之上）+ 深色半透明 unshaded 材质 → 深度序排在水面之后，
		# 作为"水面上的深色鱼影"直接可见（栈桥/竿仍按深度测试正常遮挡），配慢摆尾读成"鱼"。
		f["depth"] = _rng.randf_range(0.09, 0.15)
	if changed or _dock_root.get_child_count() == 0:
		_rebuild_dock()
		_rebuild_scenery()
	if _rod_root.get_child_count() == 0:
		_rebuild_rod()


## 鱼影换成该钓场真实物种模型（同场景换皮；数量按 SPOT_LOOK）
## 批 3（1.4）：鱼影 = 深色剪影（unshaded，色取本钓场 deep 再压暗 0.35、α≈0.7 —— 比水暗，不是比水亮）
## + 慢摆尾（泳姿动画 0.42~0.68 倍速；无动画模型靠 _anim_fishes 的正弦摆尾）。
func refresh_fish(spot: String) -> void:
	var pool: Array = []
	for sp in Data.SPECIES:
		if (sp["spots"] as Array).has(spot):
			pool.append(str(sp["id"]))
	if pool.is_empty():
		return
	var deep := Color(str((SPOT_LOOK.get(_spot, SPOT_LOOK["stream"]) as Dictionary).get("deep", "17393b")))
	var shadow := StandardMaterial3D.new()
	shadow.albedo_color = Color(deep.darkened(0.55), 0.42)
	shadow.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	shadow.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	shadow.cull_mode = BaseMaterial3D.CULL_DISABLED
	shadow.no_depth_test = false
	for i in _fishes.size():
		var f: Dictionary = _fishes[i]
		var old: Node3D = f["node"]
		var node: Node3D = make_fish(str(pool[i % pool.size()]))
		node.scale = Vector3.ONE * 0.85    # 水下远景：比跳鱼小，但要在水面下看得见轮廓
		_world.add_child(node)
		old.queue_free()
		f["node"] = node
		node.visible = i < int(SPOT_LOOK[_spot]["fish"])
		for m in _all_meshes(node):
			(m as MeshInstance3D).material_override = shadow
		# 每条错相位、慢速播泳姿（同一动画错开相位才不像"整队齐步走"）
		var aspeed := _rng.randf_range(0.42, 0.68)
		var ok := play_fish_anim(node, "Swimming_Normal", aspeed, _rng.randf())
		f["has_anim"] = ok
		f["anim_speed"] = aspeed


func set_rod_level(level: int) -> void:
	_rod_level = clampi(level, 0, 4)
	_rebuild_rod()


func cast() -> void:
	_bob_state = "flying"
	_bob_t = 0.0
	_bobber.visible = true
	_bob_amp_target = 0.03
	_bob_dip = 0.0
	_bite_fever = 0.0
	_miss_kick = 0.0
	_rod_hold = 0.0
	_play_splash_sfx(1.0)                       # 抛投+落水（真实录音，CC0）
	# 0.12s 后摆 → 0.18s 前甩 → 轻微回弹（幅度小，不穿帮）
	_rod_play([[-0.30, 0.12], [0.34, 0.18], [0.05, 0.22]])


func bite(kind: String) -> void:
	if kind == "real":
		# 真咬（P0-1）：不只是"瞬间一下"——整个提竿窗（3.4s）里浮漂都在持续大幅点动 +
		# 每 0.42s 一个大涟漪 + 出水花；再配水面大字「咬钩了！」和闪边（solo_water_fx）。
		_bite_fever = 3.4
		_bite_fever_t = 0.0
		_fever_ring_t = 0.0
		_bob_amp_target = 0.16
		_bob_dip = 0.14
		_ripple(FLOAT_REST, 1.9, 1.0)
		_ripple(FLOAT_REST, 0.5, 0.5)
		_splash_at(FLOAT_REST, true)
		_rod_play([[-0.20, 0.07], [0.10, 0.14], [-0.06, 0.22]])
		shake(0.30)
	else:
		# 假咬（P0-1）：只留单次小幅点动 + 立刻回位——不水花、不下沉、不抖镜头，
		# 也**不**出水面大字/闪边（solo_water_fx 在 bite_fake 阶段是空的）。
		_bob_amp_target = 0.045
		_bob_dip = 0.0
		_fake_jig = 0.055
		_fake_jig_t = 0.0
		_ripple(FLOAT_REST, 0.55, 0.42)
		_rod_play([[-0.035, 0.05], [0.0, 0.13]])


## 失败收尾演出（P0-3）：宿主在 miss 阶段调它（不再立刻 reset，浮漂/鱼线要有戏）。
## 水面大字由 solo_water_fx.show_miss(reason) 画；这里管 3D：浮漂动势 + 竿回弹 + 震屏。
##   empty（空竿）：提竿抽空——浮漂原地向上弹一下再落回，小涟漪
##   snapped（断线）：浮漂被鱼拽得斜飞出去 + 大涟漪 + 水花，竿猛回弹
##   escaped/timeout（跑鱼/超时）：浮漂被拖得扎进水里朝远处窜走
## 1s 后宿主切 idle → reset() 收场。
func miss(kind: String) -> void:
	_bite_fever = 0.0
	_tracking = false
	if _reel != null:
		_reel.stop()
	_jump_t = -1.0
	_jumper.visible = false
	_rod_hold = 0.0
	match kind:
		"snapped":
			_bob_state = "snapped"
			_bob_t = 0.0
			_ripple(FLOAT_REST, 1.8, 0.8)
			_splash_at(FLOAT_REST, true)
			_rod_play([[0.30, 0.06], [-0.08, 0.20], [0.0, 0.30]])
			shake(0.55)
		"escaped", "timeout":
			_bob_state = "dash"
			_bob_t = 0.0
			_ripple(FLOAT_REST, 1.4, 0.7)
			_splash_at(FLOAT_REST)
			_rod_play([[0.22, 0.07], [0.02, 0.22]])
			shake(0.40)
		_:
			# 空竿：浮漂还在水面上（bite_fake 期从未提起来），轻轻弹一下留在原地
			_miss_kick = 0.16
			_miss_kick_t = 0.0
			_ripple(FLOAT_REST, 0.8, 0.55)
			_rod_play([[0.34, 0.08], [0.06, 0.16], [0.0, 0.28]])
			shake(0.30)


func strike() -> void:
	_bob_state = "pulled"
	_bob_t = 0.0
	_ripple(FLOAT_REST, 1.2, 0.6)
	_splash_at(FLOAT_REST)
	_play_splash_sfx(1.18)
	# 0.18s 提竿上扬 → 保持 → 回落
	_rod_play([[0.42, 0.16], [0.30, 0.22]])
	shake(0.18)


func set_tracking(on: bool) -> void:
	_tracking = on
	_bob_amp_target = 0.10 if on else 0.03
	if not on:
		_track_h = 0.5                       # 追带结束：浮漂回中位（_track_h_s 在 _anim_bobber 里缓动回去）
	if _reel != null:                            # 收线棘轮只在追带期响
		if on and not _reel.playing:
			_reel.play()
		elif not on:
			_reel.stop()


## 批 3（1.8）：追带 h 值（0=底 1=顶）→ 3D 浮漂沿深度方向位移（h 越高越收近镜头），
## 鱼线端点跟 _bobber.position 自动联动（_line_tick），接触环也跟浮漂走。
func set_track_fill(h: float) -> void:
	_track_h = clampf(h, 0.0, 1.0)


func track_fill() -> float:
	return _track_h


func land(species_id: String, size_tier: String) -> void:
	_jump_from = FLOAT_REST
	_jump_t = 0.0
	_jumper.visible = true
	if species_id != "":
		for c in _jumper.get_children():
			c.queue_free()
		var mf := make_fish(species_id)
		_jumper.add_child(mf)
		# 出水/落水播 Impulse（没有就退 Fast，再没有就靠下面的抛物线与侧倾）
		var ok := play_fish_anim(mf, "Swimming_Impulse", 1.1)
		if not ok:
			play_fish_anim(mf, "Swimming_Fast", 1.2)
		# make_fish 已按体型档归一化；这里再按 S/M/L/XL 微调演出尺度
	var s := 1.0
	match size_tier:
		"S": s = 0.8
		"L": s = 1.3
		"XL": s = 1.7
	_jumper.scale = Vector3.ONE * (s * 1.8)     # 演出尺度：鱼卡阶段那条鱼要看得清
	_ripple(FLOAT_REST, 2.0, 1.0)
	_splash_at(FLOAT_REST, true)
	_play_splash_sfx(0.86)                      # 出水大落水：慢半拍更沉
	_rod_hold = 0.30                            # 高举竿，鱼线收紧
	_rod_play([[0.36, 0.18]])
	shake(0.35)


func reset() -> void:
	_bob_state = "idle"
	_bobber.visible = false
	_bob_amp_target = 0.03
	_bob_dip = 0.0
	_bite_fever = 0.0
	_miss_kick = 0.0
	_tracking = false
	_track_h = 0.5
	if _reel != null:
		_reel.stop()
	_jump_t = -1.0
	_jumper.visible = false
	_rod_hold = 0.0
	# 收竿余韵 0.25s；批 3 尾巴：hands=false —— 这段演出紧贴 reset（结算/复位/idle），不该亮手
	_rod_play([[0.0, 0.25]], false)


## 镜头抖动（game-feel：trauma² 衰减，真咬轻、脱钩重；只动相机 offset，不动 3D 世界）
func shake(amount: float) -> void:
	_trauma = clampf(_trauma + amount, 0.0, 1.0)


func _ripple(pos: Vector3, radius: float, life: float) -> void:
	var mi := MeshInstance3D.new()
	var cm := CylinderMesh.new()
	cm.top_radius = 1.0
	cm.bottom_radius = 1.0
	cm.height = 0.02
	mi.mesh = cm
	var mat := StandardMaterial3D.new()
	mat.albedo_color = Color(1, 1, 1, 0.35)
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mi.material_override = mat
	mi.position = Vector3(pos.x, 0.02, pos.z)
	_world.add_child(mi)
	_rings.append({"node": mi, "mat": mat, "t": 0.0, "life": life, "base": radius})


# ================================================================ 音频（P9）
## 三条真实录音 + 三条总线（godot-web-perf：混响/后处理一律不加，只做音量分层）：
##   Master → Ambience（-18dB，进桌淡入 / 离桌淡出）
##          → SFX（收线棘轮 loop 只在 tracking 期、抛投落水一次性）
##          → UI（Kenney 短音，走 Sfx 单例，不改这里）
## 许可：lake_dawn = juskiddink（Freesound, CC BY 4.0，需署名）；
##       reel_winding / cast_splash = CC0；详见 assets/fishing/LICENSE.md。
const AUDIO_AMBIENCE := "res://assets/fishing/audio/lake_dawn.ogg"
const AUDIO_REEL := "res://assets/fishing/audio/reel_winding.ogg"
const AUDIO_CAST := "res://assets/fishing/audio/cast_splash.ogg"
const AMB_TARGET_DB := 0.0
const AMB_SILENT_DB := -42.0

var _amb: AudioStreamPlayer
var _reel: AudioStreamPlayer
var _sfx3d: AudioStreamPlayer3D
var _amb_target := AMB_SILENT_DB


static func _ensure_bus(nm: String, db: float) -> void:
	if AudioServer.get_bus_index(nm) >= 0:
		return
	var i := AudioServer.bus_count
	AudioServer.add_bus(i)
	AudioServer.set_bus_name(i, nm)
	AudioServer.set_bus_send(i, "Master")
	AudioServer.set_bus_volume_db(i, db)


func _build_audio() -> void:
	_ensure_bus("Ambience", -18.0)
	_ensure_bus("SFX", 0.0)
	_amb = AudioStreamPlayer.new()
	_amb.bus = "Ambience"
	var s := load(AUDIO_AMBIENCE) as AudioStreamOggVorbis
	if s != null:
		s.loop = true
		_amb.stream = s
		_amb.volume_db = AMB_SILENT_DB
		add_child(_amb)
	_reel = AudioStreamPlayer.new()
	_reel.bus = "SFX"
	var r := load(AUDIO_REEL) as AudioStreamOggVorbis
	if r != null:
		r.loop = true
		_reel.stream = r
		_reel.volume_db = -9.0
		_reel.pitch_scale = 1.0
		add_child(_reel)
	_sfx3d = AudioStreamPlayer3D.new()
	_sfx3d.bus = "SFX"
	_sfx3d.stream = load(AUDIO_CAST)
	_sfx3d.unit_size = 6.0
	_sfx3d.max_distance = 40.0
	_sfx3d.position = FLOAT_REST
	_world.add_child(_sfx3d)
	visibility_changed.connect(_on_vis_changed)
	if visible:
		_amb_target = AMB_TARGET_DB


func _on_vis_changed() -> void:
	_amb_target = AMB_TARGET_DB if visible else AMB_SILENT_DB


func _audio_tick(delta: float) -> void:
	if _amb == null:
		return
	if _amb.volume_db <= AMB_SILENT_DB + 0.5 and _amb_target <= AMB_SILENT_DB + 0.5:
		if _amb.playing:
			_amb.stop()
		return
	if not _amb.playing:
		if _amb_target <= AMB_SILENT_DB + 0.5:
			return
		_amb.play()
	_amb.volume_db = move_toward(_amb.volume_db, _amb_target, 10.0 * delta)


func _play_splash_sfx(pitch := 1.0) -> void:
	if _sfx3d == null:
		return
	_sfx3d.pitch_scale = pitch
	_sfx3d.play()


func _process(delta: float) -> void:
	_t += delta
	_anim_cues(delta)
	_anim_bobber(delta)
	_anim_fishes(delta)
	_anim_rings(delta)
	_anim_jump(delta)
	_anim_shake(delta)
	_rod_tick(delta)
	_hands_tick(delta)
	_line_tick()
	_contact_ring(delta)
	_audio_tick(delta)


## 浮漂接触环：比大涟漪小一圈、频率更快的细环，读"漂就在水面上"
func _contact_ring(delta: float) -> void:
	if _bob_state != "floating":
		_contact_t = 0.0
		return
	_contact_t += delta
	if _contact_t >= 0.85:
		_contact_t = 0.0
		# 批 3（1.8）：接触环跟浮漂实际位置走（追带期浮漂沿深度位移，环不能留在原地）
		var bp := Vector3(_bobber.position.x, 0.0, _bobber.position.z) if _bobber != null else FLOAT_REST
		_ripple(bp, 0.34 + 0.10 * (_bob_amp / 0.14), 0.75)


func _anim_shake(delta: float) -> void:
	if _cam == null:
		return
	_trauma = maxf(_trauma - 1.6 * delta, 0.0)
	if _trauma <= 0.0:
		_cam.h_offset = 0.0
		_cam.v_offset = 0.0
		return
	var k := _trauma * _trauma
	_cam.h_offset = sin(_t * 47.0) * 0.06 * k
	_cam.v_offset = sin(_t * 61.0) * 0.045 * k


## 等待期环境提示（节奏调优：等 6~14s 也要"有信息量"，每 2~3s 一次）
## 这里只碰演出层，不碰数据层，LiveSource 接管后同样有效。
func _anim_cues(delta: float) -> void:
	if _bob_state != "floating" or _tracking:
		_cue_t = 0.0
		return
	_cue_t += delta
	if _cue_t < _cue_next:
		return
	_cue_t = 0.0
	_cue_next = _rng.randf_range(2.0, 3.0)
	match _rng.randi_range(0, 3):
		0:   # 浮漂旁细波纹
			_ripple(FLOAT_REST + Vector3(_rng.randf_range(-0.9, 0.4), 0.0,
					_rng.randf_range(-0.5, 0.5)), 0.62, 0.55)
		1:   # 竿梢轻颤（极小幅度，读"有东西在探饵"）—— hands=false：不亮手
			_rod_play([[0.026, 0.11], [0.0, 0.17]], false)
		2:   # 水下鱼影慢慢靠近浮漂
			if not _fishes.is_empty():
				var f: Dictionary = _fishes[_rng.randi_range(0, _fishes.size() - 1)]
				f["appr"] = 1.8
		3:   # 远处水面有鱼翻花（远声场，无额外音效）
			_ripple(FLOAT_REST + Vector3(_rng.randf_range(-9.0, -5.0), 0.0,
					_rng.randf_range(-4.0, -1.5)), 0.9, 0.8)


func _anim_bobber(delta: float) -> void:
	_bob_amp = lerpf(_bob_amp, _bob_amp_target, clampf(delta * 6.0, 0.0, 1.0))
	_bob_dip = lerpf(_bob_dip, 0.0, clampf(delta * 3.0, 0.0, 1.0))
	# 批 3（1.8）：追带 h 值 → 浮漂沿深度方向位移（h→1 收近镜头 / h→0 放远，±0.9m）；松手回中位
	_track_h_s = lerpf(_track_h_s, _track_h if _tracking else 0.5, clampf(delta * 5.0, 0.0, 1.0))
	var depth_z := (_track_h_s - 0.5) * 1.8
	_bob_t += delta
	match _bob_state:
		"flying":
			var k := clampf(_bob_t / 0.6, 0.0, 1.0)
			var p := ROD_TIP.lerp(FLOAT_REST, k)
			p.y += sin(k * PI) * 1.4
			_bobber.position = p
			if k >= 1.0:
				_bob_state = "floating"
				_ripple(FLOAT_REST, 1.0, 0.7)
		"pulled":
			var k2 := clampf(_bob_t / 0.35, 0.0, 1.0)
			_bobber.position = FLOAT_REST.lerp(ROD_TIP, k2)
			if k2 >= 1.0:
				if _tracking:
					# 批 3（1.8）：追带期提竿上扬 0.35s 后浮漂落回水面（不隐藏）——floating 分支随后按追带 h
					# 沿深度方向位移（±0.9m），鱼线/接触环都跟着它走，竖柱与 3D 指向同一件事
					_bob_state = "floating"
					_bob_t = 0.0
					_bobber.position = FLOAT_REST
					_ripple(FLOAT_REST, 0.9, 0.6)
				else:
					_bob_state = "idle"
					_bobber.visible = false
		"floating":
			var wob := sin(_t * (9.0 if _tracking else 2.4)) * _bob_amp
			# 假咬：单次快速下沉 + 指数回位（≈0.15s 就归位），绝不与真咬的大幅下沉混淆
			var jig := 0.0
			if _fake_jig > 0.0005:
				_fake_jig_t += delta
				jig = _fake_jig * exp(-_fake_jig_t * 18.0)
				if jig < 0.0005:
					_fake_jig = 0.0
			# 真咬强提示窗（P0-1）：浮漂持续大幅点动（≈2Hz 上下 0.16）+ 每 0.42s 一个大涟漪
			var fever := 0.0
			if _bite_fever > 0.0:
				_bite_fever -= delta
				_bite_fever_t += delta
				fever = 0.11 + 0.075 * sin(_bite_fever_t * 13.0)
				_fever_ring_t += delta
				if _fever_ring_t >= 0.42:
					_fever_ring_t = 0.0
					_ripple(FLOAT_REST, 1.15, 0.55)
			# 空竿（P0-3）：浮漂原地向上弹一下再落回（指数回位）
			var kick := 0.0
			if _miss_kick > 0.0005:
				_miss_kick_t += delta
				kick = _miss_kick * exp(-_miss_kick_t * 9.0) * cos(_miss_kick_t * 14.0)
				if absf(kick) < 0.0005 and _miss_kick_t > 0.7:
					_miss_kick = 0.0
			_bobber.position = Vector3(FLOAT_REST.x,
					wob - _bob_dip - jig - fever + kick, FLOAT_REST.z + depth_z)
			if _tracking:
				_bobber.position.x += sin(_t * 5.0) * 0.25
		"snapped":
			# 断线（P0-3）：浮漂被鱼拽着斜飞出去，0.5s 飞远消失
			var k3 := clampf(_bob_t / 0.5, 0.0, 1.0)
			_bobber.position = FLOAT_REST + Vector3(1.6 * k3,
					1.1 * k3 * (1.0 - k3) + 0.6 * k3, -2.6 * k3)
			if k3 >= 1.0:
				_bob_state = "idle"
				_bobber.visible = false
		"dash":
			# 跑鱼 / 超时（P0-3）：浮漂被拖着扎进水里、朝远处窜走，0.55s 消失
			var k4 := clampf(_bob_t / 0.55, 0.0, 1.0)
			_bobber.position = FLOAT_REST + Vector3(-1.8 * k4, -0.55 * k4 * k4, -2.2 * k4)
			if k4 >= 1.0:
				_bob_state = "idle"
				_bobber.visible = false


func _anim_fishes(delta: float) -> void:
	for f in _fishes:
		var node: Node3D = f["node"]
		if node == null or not is_instance_valid(node) or not node.visible:
			continue
		var sp := float(f["speed"]) * (2.4 if _tracking else 1.0)
		var ph := float(f["phase"]) + _t * sp
		var c: Vector3 = f["center"]
		var r := float(f["radius"])
		# 环境提示"鱼影靠近"：1.8s 内轨道半径压到 45%，再慢慢退回
		var appr := float(f.get("appr", 0.0))
		if appr > 0.0:
			f["appr"] = maxf(0.0, appr - delta)
			r *= 1.0 - 0.55 * minf(appr / 1.8, 1.0)
		var dir := Vector3(-sin(ph) * r, 0.0, cos(ph) * r * 0.6)
		node.position = Vector3(c.x + cos(ph) * r, float(f["depth"]), c.z + sin(ph) * r * 0.6)
		var d := dir.normalized() * (1.0 if sp >= 0.0 else -1.0)
		var heading := atan2(d.x, d.z)
		# 转弯侧倾：按角速度反推 bank（game-feel：倾角上限 0.32rad，阻尼平滑）
		var prev := float(f.get("heading", heading))
		var dh := wrapf(heading - prev, -PI, PI)
		var bank_target := clampf(-dh / maxf(delta, 0.001) * 0.12, -0.32, 0.32)
		f["bank"] = lerpf(float(f.get("bank", 0.0)), bank_target, clampf(delta * 3.0, 0.0, 1.0))
		f["heading"] = heading
		var bank := float(f["bank"])
		# 没有泳姿动画的模型：用正弦摆尾 + 侧倾代替，绝不定格（批 3 / 1.4：放慢摆尾，读"慢游"不读"抖"）
		var sway := 0.0
		if not bool(f.get("has_anim", false)):
			sway = sin(_t * (2.4 if not _tracking else 6.0) + float(f["phase"])) * 0.20
		else:
			sway = sin(_t * 1.2 + float(f["phase"])) * 0.05
		node.rotation = Vector3(0.0, heading, bank + sway * 0.4)
		node.position.y += sin(_t * 1.3 + float(f["phase"])) * 0.03


func _anim_rings(delta: float) -> void:
	for i in range(_rings.size() - 1, -1, -1):
		var r: Dictionary = _rings[i]
		var t := float(r["t"]) + delta
		var life := float(r["life"])
		var node: MeshInstance3D = r["node"]
		if t >= life:
			node.queue_free()
			_rings.remove_at(i)
			continue
		r["t"] = t
		var k := t / life
		var s := float(r["base"]) * (0.25 + k * 0.9)
		node.scale = Vector3(s, 1.0, s)
		var mat: StandardMaterial3D = r["mat"]
		mat.albedo_color.a = 0.35 * (1.0 - k)


func _anim_jump(delta: float) -> void:
	if _jump_t < 0.0:
		return
	_jump_t += delta
	var k := _jump_t / 1.1     # 节奏调优：出水抛物线 0.9→1.1s，进鱼卡时鱼还在空中
	if k >= 1.0:
		_jump_t = -1.0
		_jumper.visible = false
		_ripple(FLOAT_REST, 2.2, 1.1)
		return
	var p := _jump_from + Vector3(0.0, 0.0, -1.6 * k)
	p.y = sin(k * PI) * 1.7
	_jumper.position = p
	_jumper.rotation = Vector3(-cos(k * PI) * 0.9, 0.0, 0.0)
