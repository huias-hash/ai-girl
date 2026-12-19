class_name ScoreCap
extends Control
## 点数胶囊徽章（批二v2步3a-3，final-v2 稿 §5d .scorecap / 07-03 Dribbble）：
## 大号实色胶囊挂牌角，唯一高亮数值。min-w 46 · h 34 · radius 10 ·
## mono 17/800 白字 + 2px 白 .85 边 + 厚度底边（0 3px 0 black .28）+ 内嵌顶高光。
## kind：add=--num-add 蓝（加法/默认）· hidden=--card-ink 墨（暗牌未揭示）·
## bust=--num-mult 红（爆牌）· win=--gold 金（21点/获胜，深字 gold_ink）。
## 壳无 mono 字库：用合成粗体近似（已在实现说明登记偏差）。
## HIG §2.8：分数胶囊属信息性元素，弹入用 standard .22 CUBIC OUT，不用 BACK 过冲。

const MIN_W := 46.0
const CAPTION_INSET := 10.0

var text := "0"
var kind := "add"      # add | hidden | bust | win
var caption := ""      # 前置小字（稿 em，如 "庄"）

var _pop_tween: Tween


func _init() -> void:
	custom_minimum_size = Vector2(MIN_W, 34)
	size = Vector2(MIN_W, 34)
	pivot_offset = Vector2(MIN_W, 17)
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func _pal() -> Dictionary:
	match kind:
		"hidden":
			return {bg = UIKit.COL_INK, txt = Color.WHITE}
		"bust":
			return {bg = UIKit.COL_DANGER, txt = Color.WHITE}
		"win":
			return {bg = UIKit.COL_PRIZE, txt = UIKit.COL_GOLD_INK}
	return {bg = UIKit.COL_ME, txt = Color.WHITE}   # add（--num-add = --info）


## 更新文本/形态并弹入（信息性：standard .22 CUBIC OUT，无 BACK 过冲）
func set_score(t: String, kind_ := "add", caption_ := "") -> void:
	var changed := t != text or kind_ != kind
	text = t
	kind = kind_
	caption = caption_
	if changed and is_inside_tree():
		queue_redraw()
		if _pop_tween != null:
			_pop_tween.kill()
		scale = Vector2(0.85, 0.85)
		_pop_tween = create_tween()
		_pop_tween.tween_property(self, "scale", Vector2.ONE, 0.22) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	else:
		queue_redraw()


func _draw() -> void:
	var p: Dictionary = _pal()
	var r := Rect2(Vector2.ZERO, size)
	# 厚度底边（稿 0 3px 0 black .28）
	draw_style_box(UIKit.flat(Color(0, 0, 0, 0.28), Color.TRANSPARENT, 10),
			Rect2(Vector2(0, 3), size))
	# 本体（radius 10 + 2px white .85 边）
	draw_style_box(UIKit.flat(p.bg, Color(1, 1, 1, 0.85), 10, 2), r)
	# 内嵌顶高光（稿 inset 0 1px 0 white .30）
	var hi := UIKit.flat(Color.TRANSPARENT, Color(1, 1, 1, 0.30), 10, 1)
	hi.border_width_left = 0
	hi.border_width_right = 0
	hi.border_width_bottom = 0
	draw_style_box(hi, r.grow(-2.0))
	# 文本：可选前置小字（11px .85）+ 主数值等宽数字 17（P1-2：数值专用字体）
	var f := UIKit.font_bold()
	var f_num := UIKit.num_font()
	var has_cap := caption != ""
	var val_w := f_num.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, 17).x
	var cap_w := f.get_string_size(caption, HORIZONTAL_ALIGNMENT_LEFT, -1, 11).x
	var total := val_w + (cap_w + 3.0 if has_cap else 0.0)
	var x0 := (size.x - total) * 0.5
	if has_cap:
		draw_string(f, Vector2(x0, size.y * 0.5 + 5.0), caption,
				HORIZONTAL_ALIGNMENT_LEFT, -1, 11, Color(p.txt, 0.85))
		x0 += cap_w + 3.0
	# 微影（稿 text-shadow 0 1px 1px black .3）
	draw_string(f_num, Vector2(x0 + 0.8, size.y * 0.5 + 6.8), text,
			HORIZONTAL_ALIGNMENT_LEFT, -1, 17, Color(0, 0, 0, 0.3))
	draw_string(f_num, Vector2(x0, size.y * 0.5 + 6.0), text,
			HORIZONTAL_ALIGNMENT_LEFT, -1, 17, p.txt)
