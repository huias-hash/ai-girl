extends SceneTree
## 只做编译探针：把 solo_source_live.gd 装进来，能 load 且实例化成功才说明语法过。

func _init() -> void:
	var scr = load("res://scripts/fishing_solo/solo_source_live.gd")
	if scr == null:
		print("PROBE_FAIL: 加载失败")
		quit(1)
		return
	var inst = scr.new()
	if inst == null:
		print("PROBE_FAIL: 实例化失败")
		quit(1)
		return
	print("PROBE_OK: live 源编译通过，kind=%s available=%s" % [
			str(inst.get("kind")), str(inst.get("available"))])
	inst.free()
	quit(0)
