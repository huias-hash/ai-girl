extends Control
## 验收截图 harness（2026-12-05 HIG 改版）——不参与游戏流程，只给验收用。
##
## 用法：
##   cd godot-shell-src
##   godot --path . res://verify_shots.tscn
## 产物：./gui-test-screenshots/hig/step-<场景>-<主题>.png（6 场景 × 3 主题）
##
## 说明：
## · 必须**非 headless**运行（headless 用 dummy 渲染器，抓到的 viewport 是空的）；
##   建议配 --rendering-driver opengl3（本工程 renderer=gl_compatibility）。
## · 逐主题重建 Theme（main._build_theme）+ 全树 queue_redraw，等价于运行时主题桥的效果。
## · 各桌 on_enter 会发 WS 请求；后端未起时数据为空、只验版式/配色/字阶，不验玩法内容。

const THEMES := ["light", "dark", "dusk"]
const SHOTS := [
	["lobby", "show_lobby"],
	["blackjack", "show_blackjack"],
	["cardbattle", "show_cardbattle"],
	["match3", "show_match3"],
	["pachinko", "show_pachinko"],
	["fishing", "show_fishing"],
]
const OUT_DIR := "./gui-test-screenshots/hig"
const SETTLE_FRAMES := 10

var main: Control


func _ready() -> void:
	DisplayServer.window_set_size(Vector2i(1440, 900))
	main = load("res://scenes/main.tscn").instantiate()
	add_child(main)
	await _settle(4)
	DirAccess.make_dir_recursive_absolute(OUT_DIR)
	for theme_name: String in THEMES:
		# 走运行时同一条主题桥路径（apply → retoken → 重建 Theme → 整树重建），
		# 保证截图看到的就是主窗换主题后玩家看到的效果。
		main._on_theme_message(theme_name, "peach", 0)
		await _settle(4)
		for pair: Array in SHOTS:
			main.call(str(pair[1]))
			await _settle(SETTLE_FRAMES)
			await _shot("%s/step-%s-%s.png" % [OUT_DIR, str(pair[0]), theme_name])
			print("shot: %s / %s" % [str(pair[0]), theme_name])
	print("ALL SHOTS DONE -> %s" % OUT_DIR)
	get_tree().quit()


func _settle(n: int) -> void:
	for _i in n:
		await get_tree().process_frame


func _shot(path: String) -> void:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	img.save_png(path)
