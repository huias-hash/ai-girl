extends Control
## 批3 双画板漂移治理探针（Godot 侧，由 tools/verify_drift.py 暂存进 res:// 运行）。
## 每尺寸新建一套桌实例（对齐生产：开窗一次性 fit，不复用旧实例跨尺寸），在
## land 1440×900 / mid 960×640 / port 720×1280 三种画板尺寸下量语义块 rect。
## 弹珠内容挂在被等比缩放的 "Stage" 内：量测时反缩放回画板坐标系再与设计常量比对；
## 同时回传 Stage 的相对根矩形与缩放，供驱动核验 fit（不出界、等比居中）。
## 运行：godot --path godot-shell-src res://scenes/drift_probe.tscn（真窗，运行时改窗尺寸）。

const SCENE_DEFS := [
	{"id": "lobby", "script": "res://scripts/lobby.gd", "layout": "res://scripts/layout/lobby_layout.gd"},
	{"id": "blackjack", "script": "res://scripts/blackjack.gd", "layout": "res://scripts/layout/blackjack_layout.gd"},
	{"id": "match3", "script": "res://scripts/match3.gd", "layout": "res://scripts/layout/match3_layout.gd"},
	{"id": "cardbattle", "script": "res://scripts/cardbattle.gd", "layout": "res://scripts/layout/cardbattle_layout.gd"},
	{"id": "pachinko", "script": "res://scripts/pachinko.gd", "layout": "res://scripts/layout/pachinko_layout.gd"},
	{"id": "fishing", "script": "res://scripts/fishing.gd", "layout": "res://scripts/layout/fishing_layout.gd"},
]

const SIZES := [
	{"label": "land", "size": Vector2(1440, 900)},
	{"label": "mid", "size": Vector2(960, 640)},
	{"label": "port", "size": Vector2(720, 1280)},
]

const TOL := 2.0

var _design: Array[Dictionary] = []
var _report: Dictionary = {}


func _ready() -> void:
	ThemeTokens.apply("light", "peach")
	UIKit.retoken()
	for entry in SIZES:
		get_window().size = entry["size"]
		await get_tree().process_frame
		await get_tree().process_frame
		var roots := _build_scenes()
		await get_tree().process_frame
		await get_tree().process_frame
		var maps := _build_maps(roots)
		_measure(str(entry["label"]), roots, maps)
		for r in roots:
			r.queue_free()
	_dump()
	get_tree().quit()


func _build_scenes() -> Array[Control]:
	var roots: Array[Control] = []
	for cfg in SCENE_DEFS:
		var holder := Control.new()
		holder.set_anchors_preset(Control.PRESET_FULL_RECT)
		add_child(holder)
		var sc: Control = load(str(cfg["script"])).new()
		sc.set_anchors_preset(Control.PRESET_FULL_RECT)
		holder.add_child(sc)
		roots.append(sc)
	return roots


func _build_maps(roots: Array) -> Array[Dictionary]:
	var maps: Array[Dictionary] = []
	for i in SCENE_DEFS.size():
		var cfg: Dictionary = SCENE_DEFS[i]
		var sc: Control = roots[i]
		var layout: GDScript = load(str(cfg["layout"]))
		var rects: Dictionary = layout.RECTS
		if i >= _design.size():
			var design: Dictionary = {}
			for k in rects.keys():
				design[k] = Array(rects[k])
			_design.append(design)
		var stage := _stage_of(sc)
		var map: Dictionary = {}
		for key in rects.keys():
			var want := _rect_of(rects[key])
			var best: Control = null
			var best_err := 1e9
			for d in _descendants(sc):
				if not (d is Control):
					continue
				var c: Control = d
				var art := Rect2(c.global_position, c.size)
				if stage != null:
					# 舞台已等比缩放：反缩放回画板坐标系再与设计稿比对
					var art_pos := (c.global_position - stage.global_position) / stage.scale
					var art_size := c.size / stage.scale
					art = Rect2(art_pos, art_size)
				if art.size.x < 1 or art.size.y < 1:
					continue
				var err := art.position.distance_to(want.position) + absf(art.size.x - want.size.x) \
						+ absf(art.size.y - want.size.y)
				if err < best_err:
					best_err = err
					best = c
			if best != null and best_err <= TOL * 3.0:
				map[key] = best
		maps.append(map)
	return maps


func _descendants(n: Node) -> Array:
	var out: Array = []
	for c in n.get_children():
		out.append(c)
		out.append_array(_descendants(c))
	return out


func _rect_of(v: Array) -> Rect2:
	return Rect2(Vector2(float(v[0]), float(v[1])), Vector2(float(v[2]), float(v[3])))


## 在场景根后代里找名为 "Stage" 的整幅等比缩放舞台（弹珠）。
func _stage_of(root: Node) -> Control:
	for d in _descendants(root):
		if d is Control and d.name == "Stage":
			return d
	return null


func _measure(label: String, roots: Array, maps: Array) -> void:
	var vp: Vector2 = get_viewport().size
	for i in SCENE_DEFS.size():
		var sid: String = str(SCENE_DEFS[i]["id"])
		var root: Control = roots[i]
		var map: Dictionary = maps[i]
		var blocks: Dictionary = {}
		var stage_info: Dictionary = {}
		var stage := _stage_of(root)
		if stage != null:
			stage_info = {
				"rect": [snappedf(stage.global_position.x - root.global_position.x, 0.1),
					snappedf(stage.global_position.y - root.global_position.y, 0.1),
					snappedf(stage.size.x, 0.1), snappedf(stage.size.y, 0.1)],
				"scale": [snappedf(stage.scale.x, 0.001), snappedf(stage.scale.y, 0.001)],
			}
		for key in map.keys():
			var node: Control = map[key]
			if not is_instance_valid(node):
				continue
			var gpos := node.global_position
			var sz := node.size
			if stage != null:
				# Stage 已被等比缩放：反缩放回画板坐标系，再与设计常量比对
				var art_pos := (gpos - stage.global_position) / stage.scale
				var art_size := sz / stage.scale
				blocks[key] = [snappedf(art_pos.x, 0.1), snappedf(art_pos.y, 0.1),
						snappedf(art_size.x, 0.1), snappedf(art_size.y, 0.1),
						String(node.get_path())]
			else:
				var rel := gpos - root.global_position
				blocks[key] = [snappedf(rel.x, 0.1), snappedf(rel.y, 0.1),
						snappedf(sz.x, 0.1), snappedf(sz.y, 0.1),
						String(node.get_path())]
		var entry := {
			"viewport": [int(vp.x), int(vp.y)],
			"root_size": [snappedf(root.size.x, 0.1), snappedf(root.size.y, 0.1)],
			"stage": stage_info,
			"blocks": blocks,
		}
		_report[sid] = _report.get(sid, {})
		_report[sid][label] = entry


func _dump() -> void:
	var aspect := str(ProjectSettings.get_setting("display/window/stretch/aspect", "keep"))
	var designs: Dictionary = {}
	for i in SCENE_DEFS.size():
		designs[str(SCENE_DEFS[i]["id"])] = _design[i]
	var out := {"aspect": aspect, "design": designs, "report": _report}
	print("DRIFT_JSON=" + JSON.stringify(out))
