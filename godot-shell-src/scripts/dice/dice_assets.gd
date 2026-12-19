class_name DiceAssets
## 三级骰子素材探测 / 取图（G7 骰子对决）。
##
## 层级：
##   2 = 增强层 16 帧滚动条带（paid/rolls/ivory/d6pip_{1..6}_roll.png）
##   1 = CC0 360° 旋转序列（cc0/die360.png）
##   0 = 文字占位兜底（圆角方块 + 点数，不白屏）
##
## 探测规则：一律在 load() 之前用 ResourceLoader.exists() / FileAccess.file_exists()
## 探测，绝不对缺失路径直接 load()——Godot 引用缺失资源会报错，不是静默跳过。
## 每一级都必须能独立跑通（增强层缺面/缺条带 → 回 CC0；CC0 也缺 → 兜底）。

const _ROLL_PATH := "res://assets/dice/paid/rolls/ivory/d6pip_%d_roll.png"
const _FACE_PATH_128 := "res://assets/dice/paid/dice/ivory/png_128/d6pip_%d.png"
const _FACE_PATH_256 := "res://assets/dice/paid/dice/ivory/png_256/d6pip_%d.png"
const _CC0_PATH := "res://assets/dice/cc0/die360.png"

const STRIP_FRAMES := 16
const FRAME_PX := 128
const CC0_GRID := 16
const CC0_FRAMES := 16

static var _tier: int = -1
static var _roll_cache: Dictionary = {}
static var _face_cache: Dictionary = {}
static var _cc0_cache: Array = []


## 2=增强层 / 1=CC0 / 0=兜底；首次调用探测并缓存。
static func tier() -> int:
	if _tier >= 0:
		return _tier
	if _probe_enhanced():
		_tier = 2
	elif _exists(_CC0_PATH):
		_tier = 1
	else:
		_tier = 0
	return _tier


## 增强层是否就位（有无 16 帧滚动条带）。
static func has_roll() -> bool:
	return tier() == 2


## 取某点数值的 16 帧滚动条带（AtlasTexture 切片）；非增强层返回空数组。
static func roll_frames(v: int) -> Array:
	if tier() != 2:
		return []
	var key := clampi(v, 1, 6)
	if _roll_cache.has(key):
		return _roll_cache[key]
	var frames: Array = []
	var strip_path := _ROLL_PATH % key
	if not _exists(strip_path):
		_roll_cache[key] = frames
		return frames
	var strip: Texture2D = load(strip_path) as Texture2D
	if strip == null:
		_roll_cache[key] = frames
		return frames
	for i in STRIP_FRAMES:
		var at := AtlasTexture.new()
		at.atlas = strip
		at.region = Rect2(i * FRAME_PX, 0, FRAME_PX, FRAME_PX)
		frames.append(at)
	_roll_cache[key] = frames
	return frames


## 取静态结果面纹理；按 px 选 png_128 / png_256；缺失或非增强层返回 null。
static func face_tex(v: int, px: int = 128) -> Texture2D:
	if tier() != 2:
		return null
	var norm := clampi(v, 1, 6)
	var key := [norm, px]
	if _face_cache.has(key):
		return _face_cache[key]
	var path := (_FACE_PATH_256 if px == 256 else _FACE_PATH_128) % norm
	if not _exists(path):
		_face_cache[key] = null
		return null
	var tex: Texture2D = load(path) as Texture2D
	_face_cache[key] = tex
	return tex


## CC0 兜底层角度序列帧（AtlasTexture 切片，行优先取首 16 帧）；不可用时返回空数组。
static func cc0_frames() -> Array:
	if tier() != 1:
		return []
	if not _cc0_cache.is_empty():
		return _cc0_cache
	var frames: Array = []
	if not _exists(_CC0_PATH):
		return frames
	var strip: Texture2D = load(_CC0_PATH) as Texture2D
	if strip == null:
		return frames
	for i in CC0_FRAMES:
		var gy := i / CC0_GRID
		var gx := i % CC0_GRID
		var at := AtlasTexture.new()
		at.atlas = strip
		at.region = Rect2(gx * FRAME_PX, gy * FRAME_PX, FRAME_PX, FRAME_PX)
		frames.append(at)
	_cc0_cache = frames
	return frames


## 着色（只改 modulate，不动素材文件）。
## "ivory" 象牙本色（白色=不调制）；"red" 暖红；"cool" 冷调蓝紫。
static func tint_for(kind: String) -> Color:
	match kind:
		"red":
			return Color(1.0, 0.50, 0.46)
		"cool":
			return Color(0.70, 0.78, 1.0)
		_:
			return Color.WHITE


static func _probe_enhanced() -> bool:
	for v in range(1, 7):
		if not _exists(_ROLL_PATH % v):
			return false
	return true


static func _exists(path: String) -> bool:
	return ResourceLoader.exists(path) or FileAccess.file_exists(path)
