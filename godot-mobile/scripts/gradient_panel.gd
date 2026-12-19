class_name GradientPanel
extends PanelContainer
## 圆角渐变面板（结算横幅 / 行动条底板）：背景自绘多段竖直渐变，子节点照常布局。

var stops: Array = []
var corner := 14
var border_col := Color.TRANSPARENT
var border_w := 0.0


func _init(stops_ := [], corner_ := 14, margin := Vector2(20, 10),
		border_col_ := Color.TRANSPARENT, border_w_ := 0.0) -> void:
	stops = stops_
	corner = corner_
	border_col = border_col_
	border_w = border_w_
	var sb := StyleBoxEmpty.new()
	sb.content_margin_left = margin.x
	sb.content_margin_right = margin.x
	sb.content_margin_top = margin.y
	sb.content_margin_bottom = margin.y
	add_theme_stylebox_override("panel", sb)
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func set_stops(stops_: Array) -> void:
	stops = stops_
	queue_redraw()


func set_border(col: Color) -> void:
	border_col = col
	queue_redraw()


func _draw() -> void:
	if stops.is_empty():
		return
	var r := Rect2(Vector2.ZERO, size)
	UIKit.draw_gradient_v(self, r, stops, corner)
	if border_w > 0.0 and border_col.a > 0.0:
		draw_style_box(UIKit.flat(Color.TRANSPARENT, border_col, corner, border_w), r)
