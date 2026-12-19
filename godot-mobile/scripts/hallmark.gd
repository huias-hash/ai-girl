class_name Hallmark
extends VBoxContainer
## in-world 金字招牌（批二v2步3a-3，final-v2 稿 §5b .hallmark / §6 .lb-head）：
## 桌中央装饰，代替 tooltip/说明面板（02 DDG "Jack's Tavern"）。
## h1 42px 金（--gold）+ 拉字距 + 投影；p 11px 拉字距（gold 72% 混白），
## 前后 · 装饰（稿 ::before/::after）。
## 字体偏差：稿 --font-display 楷体，壳仅 Noto Sans CJK —— 合成粗体 + 拉字距近似
## （仓库无楷体字库，登记偏差）。

## 文本拉字距（稿 letter-spacing .26em：字符间插全角空格近似）
static func spaced(t: String) -> String:
	var out := ""
	for i in t.length():
		out += t[i]
		if i < t.length() - 1 and t[i] != " ":
			out += " "
	return out


func _init(title: String, subtitle := "") -> void:
	alignment = BoxContainer.ALIGNMENT_BEGIN
	add_theme_constant_override("separation", 5)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	var h1 := UIKit.label(spaced(title), 40, UIKit.COL_PRIZE, true)
	h1.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	h1.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_label_shadow(h1, 2)
	add_child(h1)
	if subtitle != "":
		var p := UIKit.label("·  %s  ·" % subtitle, 11,
				UIKit.COL_PRIZE.lerp(Color.WHITE, 0.28), true)
		p.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		p.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		_label_shadow(p, 2)
		add_child(p)


## 金字投影（稿 text-shadow 0 1px 0 black .45 + 0 3px 12px black .35 的近似：
## 下偏移硬影 + outline 微扩）
func _label_shadow(l: Label, off: int) -> void:
	l.add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.45))
	l.add_theme_constant_override("shadow_offset_x", 0)
	l.add_theme_constant_override("shadow_offset_y", off)
	l.add_theme_constant_override("shadow_outline_size", 6)
