class_name FlashText
extends Label
## 浮动快闪字（批二v2步3a-3，final-v2 稿 §5f .flash / 01 Balatro "+Mult"）：
## mono 26/800 白（gold=--gold），下硬影 + 微光晕；动的只有数字——
## 弹入后上浮淡出自毁。调用方 add_child 后定位即可。
## HIG §2.8：分数/伤害/治疗飘字属信息性，默认 standard .22 CUBIC OUT 不过冲；
## reward_mode=true 仅由调用方对「大奖/彩头/升级」显式开启 TRANS_BACK 过冲。

var gold := false
var reward_mode := false


func _init(text_ := "", gold_ := false, col_ := Color.TRANSPARENT,
		reward_mode_ := false) -> void:
	gold = gold_
	reward_mode = reward_mode_
	text = text_
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	z_index = 26
	add_theme_font_override("font", UIKit.font_bold())
	add_theme_font_size_override("font_size", 26)
	var col := UIKit.COL_PRIZE if gold_ else Color.WHITE
	if col_.a > 0.0:
		col = col_   # 语义色覆盖（伤害红/治疗绿等壳语义）
	add_theme_color_override("font_color", col)
	add_theme_color_override("font_shadow_color", Color(0, 0, 0, 0.40))
	add_theme_constant_override("shadow_offset_y", 2)
	add_theme_constant_override("shadow_outline_size", 8)


func _ready() -> void:
	pivot_offset = size * 0.5
	scale = Vector2(0.7, 0.7)
	var tw := create_tween()
	if reward_mode:
		# 大奖/彩头/升级：reward 档 TRANS_BACK 过冲（仅显式开启时走此路）
		tw.tween_property(self, "scale", Vector2(1.18, 0.88), 0.22) \
				.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
		tw.tween_property(self, "scale", Vector2.ONE, 0.20) \
				.set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	else:
		# 信息性飘字：standard .22 CUBIC OUT，无过冲
		tw.tween_property(self, "scale", Vector2.ONE, 0.22) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.tween_interval(0.35)
	tw.set_parallel(true)
	tw.tween_property(self, "position:y", position.y - 30.0, 0.45) \
			.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
	tw.tween_property(self, "modulate:a", 0.0, 0.45).set_delay(0.1)
	tw.set_parallel(false)
	tw.tween_callback(queue_free)
