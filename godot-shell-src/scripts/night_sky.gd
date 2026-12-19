class_name NightSky
extends Control
## 画板底色（批二换肤：《暖木牌桌A》稿 .artboard background = var(--bg) 平涂——
## 浅色=奶油纸底，暗色/黄昏=深底；旧「暗紫星空」配方随紫金视觉一并退役）。
## 类名保留 NightSky：四个场景 + diff 面最小化，语义见本注释。

func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE   # 纯背景，绝不拦截输入


func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), UIKit.COL_NIGHT)
