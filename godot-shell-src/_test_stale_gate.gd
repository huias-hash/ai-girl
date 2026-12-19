extends SceneTree
## _test_stale_gate.gd —— 别桌残局 Gate 的桌内放弃出口（StaleGate，2026-10-01 用户定案
## "在当局游戏里直接给放弃"）四桌离线驱动冒烟。范式沿用 _test_pachinko_live.gd。
##
## 不需要后端：直接对四桌 _on_state 喂外来残局快照（占住 GameService 单例的
## 那种 shape），断言——
##   ① 桌面给出放弃出口（abandon_btn 可见）+ 提示文案含「残局/放弃」；
##   ② 余额标签跟随外来快照（Gate 挡了正常渲染路径，余额不能一直 "--"）；
##   ③ 残局被放弃后的空外壳快照到达：出口收回、本桌一次性自动开局已触发。
## 用法：godot --headless --path . -s _test_stale_gate.gd   （无后端，Net 断线重连静默）

var fails := 0


func _initialize() -> void:
	# 看门狗：任何路径下 90s 强制退出，绝不悬挂冒烟
	create_timer(90.0).timeout.connect(func() -> void:
		printerr("STALE_GATE_SMOKE_TIMEOUT")
		quit(3))
	call_deferred("_run")


func _check(ok: bool, what: String) -> void:
	if ok:
		print("  PASS  %s" % what)
	else:
		fails += 1
		printerr("  FAIL  %s" % what)


func _run() -> void:
	var main: Node = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	await process_frame
	await process_frame

	# 四桌循环互喂：每桌吃一张别桌残局快照（GameService 单例被占时的真实 shape）
	var foreign_of := {
		"blackjack": "pachinko", "cardbattle": "blackjack",
		"match3": "cardbattle", "pachinko": "match3",
	}
	var tables := {
		"blackjack": main.table, "cardbattle": main.cardbattle_table,
		"match3": main.match3_table, "pachinko": main.pachinko_table,
	}
	# 提示文案面：21点/卡战=横幅主副行，消除=HUD 标签行，弹珠=hint_label
	var surface_of := {
		"blackjack": "banner", "cardbattle": "banner",
		"match3": "labels", "pachinko": "hint",
	}

	for gt: String in tables:
		var t: Node = tables[gt]
		var fg: String = foreign_of[gt]
		main.call("show_" + gt)
		await process_frame
		t._on_state({
			"active": true, "game": fg, "game_type": fg, "phase": "player_turn",
			"balance": 1234, "session_id": 72,
		})
		await process_frame
		_check(t.abandon_btn.visible, "[%s] 外来残局(%s)：放弃按钮可见" % [gt, fg])
		var surface: String = surface_of[gt]
		var txt := ""
		if surface == "banner":
			txt = "%s / %s" % [t.banner_main.text, t.banner_sub.text]
		elif surface == "labels":
			txt = "%s / %s" % [t.phase_label.text, t.flavor_label.text]
		else:
			txt = str(t.hint_label.text)
		_check(txt.contains("残局") and txt.contains("放弃"),
				"[%s] 提示文案含「残局/放弃」：%s" % [gt, txt])
		_check(str(t.balance_label.text).contains("234"),
				"[%s] 余额标签跟随外来快照（%s）" % [gt, t.balance_label.text])
		t._on_state({
			"active": false, "session_id": null, "balance": 1234,
			"her_purse": 0, "her_stake": 0, "bet_min": 10, "bet_max": 1000,
		})
		await process_frame
		_check(not t.abandon_btn.visible, "[%s] 空外壳：放弃出口收回" % gt)
		_check(bool(t.get("_auto_start_pending")) == false,
				"[%s] 空外壳：本桌自动开局已触发" % gt)

	if fails == 0:
		print("STALE_GATE_SMOKE_ALL_PASS")
	else:
		printerr("STALE_GATE_SMOKE_FAILS=%d" % fails)
	quit(1 if fails > 0 else 0)
