class_name FishingSoloWaterFx
extends Control
## 水面区事件提示层（2026-12-16 实测报告 P0-1 / P0-3）。
##
## 判读不再压在屏幕最底部的提示条上——关键事件的大字直接落在**水面区域**（world 块内）：
##   · 真咬（strike_window）→ 大字「咬钩了！」+ 副行「点画面 / 提竿钮」+ 水面四边金橙闪边
##   · 失败（miss）→ 水面大字：空竿了 / 断线了 / 超时了 / 鱼跑了 + 原因小字 + 一下红闪边
##   · 假咬（bite_fake）**什么都不画**——只留 3D 浮漂单次小幅点动，与真咬的强提示形成对照。
##
## 只做演出：不接输入（mouse_filter IGNORE），判读规则仍在数据源；几何由 FishingSoloLayout
## 的 world 矩形推导（不新增 RECTS 键、不手写屏幕坐标）。增删阶段时宿主调 clear()/show_*。

## miss.reason → [水面大字, 副行原因]
const MISS_TXT := {
	"empty": ["空竿了", "提竿早了一步，鱼还没咬实"],
	"snapped": ["断线了", "追带脱手太久，鱼挣脱了"],
	"timeout": ["超时了", "拖得太久，鱼脱钩跑了"],
	"escaped": ["鱼跑了", "真咬后没及时提竿"],
}
const MISS_DEFAULT: Array[String] = ["没钓上", "再来一竿"]

var _world_rect := Rect2(0, 48, 1440, 708)
var _big: Label
var _sub: Label
var _edge: Panel
var _edge_sb: StyleBoxFlat
var _mode := ""            # "" | "bite" | "miss"
var _t := 0.0


func build(parent: Control, rects: Dictionary) -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	parent.add_child(self)
	var wr: Array = rects["world"]
	_world_rect = Rect2(float(wr[0]), float(wr[1]), float(wr[2]), float(wr[3]))

	# 边缘闪色：只描 world 四边（水面区），不压顶栏与底部按钮
	_edge = Panel.new()
	_edge.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_edge.position = _world_rect.position
	_edge.size = _world_rect.size
	_edge_sb = StyleBoxFlat.new()
	_edge_sb.bg_color = Color.TRANSPARENT
	_edge_sb.draw_center = false
	_edge_sb.set_border_width_all(30)
	_edge_sb.border_color = Color(1.0, 0.38, 0.08, 0.0)
	_edge_sb.set_corner_radius_all(0)
	_edge.add_theme_stylebox_override("panel", _edge_sb)
	_edge.visible = false
	add_child(_edge)

	# 大字：落在水面区上部（水平居中于 world，纵向 32% 处——低于地平线、高于浮漂）
	_big = UIKit.label("咬钩了！", 76, Color.WHITE, true)
	_big.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_big.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_big.position = Vector2(_world_rect.position.x, _world_rect.position.y + _world_rect.size.y * 0.32)
	_big.size = Vector2(_world_rect.size.x, 104)
	_big.add_theme_constant_override("outline_size", 16)
	_big.add_theme_color_override("font_outline_color", Color(0.52, 0.14, 0.04))
	add_child(_big)

	_sub = UIKit.label("", 22, Color.WHITE, true)
	_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_sub.position = Vector2(_world_rect.position.x, _big.position.y + 108.0)
	_sub.size = Vector2(_world_rect.size.x, 34)
	_sub.add_theme_constant_override("outline_size", 8)
	_sub.add_theme_color_override("font_outline_color", Color(0.10, 0.12, 0.14))
	add_child(_sub)

	visible = false


## 真咬：大字 + 闪边，持续到宿主切阶段（提竿窗 3s；兜底 3.6s 自动收）
func show_bite() -> void:
	_mode = "bite"
	_t = 0.0
	_big.text = "咬钩了！"
	_big.add_theme_color_override("font_color", Color(1.0, 0.93, 0.66))
	_big.add_theme_color_override("font_outline_color", Color(0.62, 0.13, 0.03))
	_sub.text = "点画面 / 提竿钮"
	_sub.visible = true
	_big.scale = Vector2.ONE
	_big.modulate.a = 1.0
	_sub.modulate.a = 1.0
	_edge.visible = true
	visible = true


## 失败：按 miss.reason 出水字（空竿了 / 断线了 / 超时了 / 鱼跑了）+ 一下红闪边
func show_miss(reason: String) -> void:
	var pair: Array = MISS_TXT.get(reason, MISS_DEFAULT)
	_mode = "miss"
	_t = 0.0
	_big.text = str(pair[0])
	_big.add_theme_color_override("font_color", Color(1.0, 0.97, 0.93))
	_big.add_theme_color_override("font_outline_color", Color(0.16, 0.12, 0.10))
	_sub.text = str(pair[1])
	_sub.visible = true
	_big.scale = Vector2.ONE
	_big.modulate.a = 1.0
	_sub.modulate.a = 1.0
	_edge.visible = true
	visible = true


func clear() -> void:
	_mode = ""
	_t = 0.0
	visible = false
	_edge.visible = false


func _process(delta: float) -> void:
	if _mode == "":
		return
	_t += delta
	_big.pivot_offset = _big.size * 0.5
	match _mode:
		"bite":
			# 0.16s 从 1.28 砸到 1.0，随后轻微呼吸（拍在手感上的一下"顿"）
			var k := clampf(_t / 0.16, 0.0, 1.0)
			var s := lerpf(1.28, 1.0, 1.0 - pow(1.0 - k, 3.0)) + 0.015 * sin(_t * 9.0)
			_big.scale = Vector2(s, s)
			_sub.modulate.a = clampf((_t - 0.10) / 0.15, 0.0, 1.0)
			# 闪边：0.07s 冲亮，之后 7Hz 搏动（提竿窗全程可见）
			var a := 0.92 if _t < 0.07 else (0.62 + 0.30 * absf(sin(_t * 7.0)))
			_edge_sb.border_color = Color(1.0, 0.38, 0.08, a)
			if _t > 3.6:
				clear()
		"miss":
			var k2 := clampf(_t / 0.12, 0.0, 1.0)
			var s2 := lerpf(1.22, 1.0, 1.0 - pow(1.0 - k2, 3.0))
			_big.scale = Vector2(s2, s2)
			# 1.0s 空竿/跑鱼收尾：前 0.75s 实，后 0.35s 淡出
			var al := clampf((1.10 - _t) / 0.35, 0.0, 1.0)
			_big.modulate.a = al
			_sub.modulate.a = al
			_edge_sb.border_color = Color(0.86, 0.16, 0.12, 0.55 * exp(-_t * 6.0))
			_edge.visible = _t < 0.7
			if _t > 1.35:
				clear()