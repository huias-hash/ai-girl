class_name FishingSoloThumb
extends RefCounted
## 图鉴缩略图（P1-2 图鉴格子 + P1-4 分享附件共用同一套数据）。
##
## 做法：一只离屏 SubViewport（240×160，透明底）逐条把 3D 鱼渲一帧 → 读回 Image → ImageTexture 缓存。
## 模型加载复用 World.make_fish + World.dress_fish_display（与图鉴转台/鱼卡同一条路径，不另写一套）；
## 渲染过的 id 永久缓存（静态字典），翻页/换筛选不重渲；未解锁格用程序化剪影（不泄模型）。
## 不抢渲染帧：只有队列里有待渲 id 时 SubViewport 才开 UPDATE_ALWAYS，渲完立刻 DISABLED。
## 读回为空（无渲染设备/Web 抓帧失败）时不缓存，调用方保留剪影占位即可（没图也不许崩）。

const World := preload("res://scripts/fishing_solo/solo_world3d.gd")
const Data := preload("res://scripts/fishing_solo/solo_data.gd")

const SIZE := Vector2i(240, 160)

static var _cache: Dictionary = {}      # species_id → ImageTexture（彩色缩略图）
static var _sil_cache: Dictionary = {}  # species_id → ImageTexture（按物种剪影；批 3 / 1.9）
static var _sil: Texture2D = null        # 通用剪影（只生成一次；缺模型的物种/打捞物用）
static var _queue: Array = []            # [[id, callable, kind], ...]  kind: "color" | "sil"
static var _busy := false
static var _vp: SubViewport = null
static var _holder: Node3D = null


## 未解锁格 / 占位：程序化鱼形剪影（不依赖任何素材）
static func silhouette() -> Texture2D:
	if _sil != null:
		return _sil
	var w := 160
	var h := 96
	var img := Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(Color(0, 0, 0, 0))
	var col := Color(0.60, 0.63, 0.68, 0.62)
	for y in h:
		var v := (float(y) / float(h) - 0.5) * 2.0
		for x in w:
			var u := (float(x) / float(w) - 0.5) * 2.0
			# 鱼身：椭圆（中心略偏左，头朝左）
			var body := pow((u + 0.18) / 0.60, 2.0) + pow(v / 0.36, 2.0) <= 1.0
			# 尾鳍：右侧三角
			var tx := (u - 0.36) / 0.56
			var tail := tx >= 0.0 and tx <= 1.0 and absf(v) <= 0.05 + tx * 0.42
			# 背鳍：顶部小三角
			var fx := (u + 0.30) / 0.34
			var fin := fx >= 0.0 and fx <= 1.0 and v < 0.0 and v >= -(0.36 + (1.0 - absf(fx * 2.0 - 1.0)) * 0.26)
			if body or tail or fin:
				img.set_pixel(x, y, col)
	_sil = ImageTexture.create_from_image(img)
	return _sil


static func cached(id: String) -> Texture2D:
	return _cache.get(id, null)


## 批 3（1.9）：按物种剪影 —— 用该物种真模型渲过一帧后的 alpha 轮廓（_to_silhouette）缓存；
## 还没渲过 / 模型缺失 → 返回通用剪影 silhouette()（调用方据此决定要不要排队 request_sil）。
static func silhouette_for(id: String) -> Texture2D:
	if id == "" or Data.species(id).is_empty():
		return silhouette()
	if _sil_cache.has(id):
		return _sil_cache[id]
	return silhouette()


static func sil_cached(id: String) -> Texture2D:
	return _sil_cache.get(id, null)


static func cache_size() -> int:
	return _cache.size()


static func sil_cache_size() -> int:
	return _sil_cache.size()


static func pending() -> int:
	return _queue.size() + (1 if _busy else 0)


static func _queued(id: String, kind: String) -> bool:
	for it in _queue:
		if str(it[0]) == id and str(it[2]) == kind:
			return true
	return false


## 取缩略图：已缓存立即回调；否则入队（同一帧内多次请求同 id 由缓存去重）。
## cb(tex: Texture2D) —— 调用方要自己判 is_instance_valid（格子/面板可能已重建）。
static func request(host: Node, id: String, cb: Callable) -> void:
	if id == "" or Data.species(id).is_empty():
		cb.call(silhouette())
		return
	if _cache.has(id):
		cb.call(_cache[id])
		return
	if not _queued(id, "color"):
		_queue.append([id, cb, "color"])
	if not _busy and host != null and host.is_inside_tree():
		_pump(host)


## 批 3（1.9）：取「按物种剪影」。已缓存立即回调；否则入队（渲染真模型→转剪影）；
## 模型缺失/渲染失败的物种不回调（调用方保留通用剪影占位）。
static func request_sil(host: Node, id: String, cb: Callable) -> void:
	if id == "" or Data.species(id).is_empty():
		cb.call(silhouette())
		return
	if _sil_cache.has(id):
		cb.call(_sil_cache[id])
		return
	if not _has_model(id):
		return                                    # 缺模型 → 不渲，调用方继续用通用剪影
	if not _queued(id, "sil"):
		_queue.append([id, cb, "sil"])
	if not _busy and host != null and host.is_inside_tree():
		_pump(host)


static func _has_model(id: String) -> bool:
	var spec: Dictionary = Data.MODEL_MAP.get(id, {})
	var mn := str(spec.get("model", ""))
	if mn == "":
		return false
	for ext in ["fbx", "glb", "gltf", "obj"]:
		if ResourceLoader.exists(World.MODEL_DIR + mn + "." + ext):
			return true
	return false


static func _pump(host: Node) -> void:
	_busy = true
	while not _queue.is_empty():
		if not is_instance_valid(host) or not host.is_inside_tree():
			_queue.clear()
			break
		var item: Array = _queue.pop_front()
		var id := str(item[0])
		var cb: Callable = item[1]
		var kind := str(item[2]) if item.size() > 2 else "color"
		if kind == "sil":
			if not _sil_cache.has(id) and not _cache.has(id):
				await _render(host, id)            # _render 同时写 _cache 与 _sil_cache
			if not is_instance_valid(host):
				break
			var stex: Texture2D = _sil_cache.get(id, null)
			if stex == null and _cache.has(id):
				# 彩色图已在缓存（之前渲过）但剪影还没转：补转一次
				var timg: Image = (_cache[id] as ImageTexture).get_image()
				_store_sil(id, timg)
				stex = _sil_cache.get(id, null)
			if stex != null and cb.is_valid():
				cb.call(stex)
		else:
			var tex: Texture2D = _cache.get(id, null)
			if tex == null:
				tex = await _render(host, id)
			if not is_instance_valid(host):
				break
			if tex != null and cb.is_valid():
				cb.call(tex)
	_busy = false


## 彩图 → 剪影图（同尺寸，alpha 轮廓 → 灰蓝剪影色，按原 alpha 抗锯齿边缘分级）
static func _to_silhouette(img: Image) -> Image:
	if img == null:
		return null
	var src := img.duplicate() as Image
	if src.is_compressed():
		src.decompress()
	src.convert(Image.FORMAT_RGBA8)
	var w := src.get_width()
	var h := src.get_height()
	if w <= 0 or h <= 0:
		return null
	var data := src.get_data()
	var n := w * h
	var out := PackedByteArray()
	out.resize(n * 4)
	for i in n:
		var a := data[i * 4 + 3]
		out[i * 4] = 153            # 0.60
		out[i * 4 + 1] = 161       # 0.63
		out[i * 4 + 2] = 173       # 0.68
		out[i * 4 + 3] = int(clampf(a / 255.0 * 2.2, 0.0, 1.0) * 158.0) if a > 15 else 0   # 0.62 * 255 ≈ 158
	return Image.create_from_data(w, h, false, Image.FORMAT_RGBA8, out)


static func _store_sil(id: String, img: Image) -> void:
	if _sil_cache.has(id) or not _has_model(id):
		return
	var s := _to_silhouette(img)
	if s != null:
		_sil_cache[id] = ImageTexture.create_from_image(s)


static func _ensure_vp(host: Node) -> void:
	_vp = SubViewport.new()
	_vp.size = SIZE
	_vp.own_world_3d = true
	_vp.transparent_bg = true
	_vp.render_target_update_mode = SubViewport.UPDATE_DISABLED
	host.add_child(_vp)
	var root := Node3D.new()
	_vp.add_child(root)
	var cam := Camera3D.new()
	cam.fov = 40.0
	root.add_child(cam)
	cam.transform = Transform3D(
			Basis.looking_at(Vector3(0, 0, 0) - Vector3(0, 0.24, 1.55), Vector3.UP),
			Vector3(0, 0.24, 1.55))
	cam.current = true
	# 透明底 + 环境光（与图鉴转台同款打光：低模背光面不许黑成石头）
	var env := Environment.new()
	env.background_mode = Environment.BG_CLEAR_COLOR
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.94, 0.96, 1.0)
	env.ambient_light_energy = 0.6
	var we := WorldEnvironment.new()
	we.environment = env
	root.add_child(we)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-32.0, 24.0, 0.0)
	sun.light_energy = 1.35
	root.add_child(sun)
	var fill := DirectionalLight3D.new()
	fill.rotation_degrees = Vector3(-6.0, -118.0, 0.0)
	fill.light_energy = 0.5
	fill.light_color = Color(0.84, 0.91, 1.0)
	root.add_child(fill)
	var riml := DirectionalLight3D.new()
	riml.rotation_degrees = Vector3(14.0, 166.0, 0.0)
	riml.light_energy = 0.8
	riml.light_color = Color(1.0, 0.95, 0.88)
	root.add_child(riml)
	_holder = Node3D.new()
	root.add_child(_holder)


static func _render(host: Node, id: String) -> ImageTexture:
	if not is_instance_valid(_vp) or not _vp.is_inside_tree():
		_ensure_vp(host)
	for c in _holder.get_children():
		_holder.remove_child(c)
		c.queue_free()
	var fish := World.make_fish(id)
	World.dress_fish_display(fish)
	fish.rotation.y = -PI * 0.5 + 0.35        # 3/4 侧身，露出背腹厚度
	_holder.add_child(fish)
	var a: AABB = World._mesh_aabb(fish)
	var length := maxf(maxf(a.size.x, a.size.z), 0.05)
	fish.scale = Vector3.ONE * (1.45 / length)
	_vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	if not is_instance_valid(_vp):
		return null
	var img: Image = _vp.get_texture().get_image()
	_vp.render_target_update_mode = SubViewport.UPDATE_DISABLED
	if img == null:
		return null
	if img.is_compressed():
		img.decompress()
	if _is_blank(img):
		return null
	var tex := ImageTexture.create_from_image(img)
	_cache[id] = tex
	_store_sil(id, img)        # 批 3（1.9）：同一帧顺手生成按物种剪影（有模型的物种才存）
	return tex


## 抓帧失败（全透明）时别把空图塞进缓存，让格子继续挂剪影
static func _is_blank(img: Image) -> bool:
	var w := img.get_width()
	var h := img.get_height()
	if w <= 0 or h <= 0:
		return true
	for y in range(0, h, 8):
		for x in range(0, w, 8):
			if img.get_pixel(x, y).a > 0.02:
				return false
	return true