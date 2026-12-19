extends SceneTree
## headless 自测：跑 play_roll，断言零脚本错误、roll_finished 触发、settle/cancel 不崩。
## 用法：godot --headless --path . -s res://scripts/dice/_test_dice_roll.gd

const FxScript := preload("res://scripts/dice/dice_roll_fx.gd")
const Assets := preload("res://scripts/dice/dice_assets.gd")

var fails := 0
var finished := false


func _on_finished() -> void:
	finished = true


func _initialize() -> void:
	call_deferred("_run")


func _check(ok: bool, what: String) -> void:
	if ok:
		print("  PASS  ", what)
	else:
		fails += 1
		printerr("  FAIL  ", what)


func _run() -> void:
	var fx: Control = FxScript.new()
	root.add_child(fx)
	fx.size = Vector2(900, 420)

	fx.roll_finished.connect(_on_finished)

	print("== 素材探测：tier=", Assets.tier(), " has_roll=", Assets.has_roll())

	fx.play_roll([2, 5, 3, 1, 6, 4], {"face": "ivory", "scale": 1.0})
	_check(fx.is_rolling(), "play_roll 后进入 rolling")

	await create_timer(3.0).timeout
	_check(finished, "roll_finished 信号触发")
	_check(not fx.is_rolling(), "落定后退出 rolling")

	fx.settle_immediately([3, 1, 4, 2, 5], {"face": "cool"})
	_check(not fx.is_rolling(), "settle_immediately 不进入 rolling")

	fx.play_roll([1, 2, 3, 4, 5, 6])
	_check(fx.is_rolling(), "cancel 前 rolling")
	fx.cancel()
	_check(not fx.is_rolling(), "cancel 后停止并清场")

	print("===== DICE ROLL FX 自测：%s =====" % ("全部通过" if fails == 0 else "%d 失败" % fails))
	quit(1 if fails > 0 else 0)
