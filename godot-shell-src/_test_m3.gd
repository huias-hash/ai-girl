extends SceneTree
## _test_m3.gd —— 消除战斗场景 headless 冒烟测试（不连后端，直接喂合成快照）。
## 用法：godot --headless --path . -s _test_m3.gd
## 覆盖：大厅第四卡入口 → 场景切换 → 押注 UI → 行动 UI → 乐观交换 →
##       resolve 波次演出（消除→下落→战报）→ 结算横幅 → 台词浮条。

const BOARD_YOU := "aabbccddbbddaaccccabddbaddaaccbbabbaabccbccdbddacaabdacddbccadab"
const BOARD_AFTER := "aehsccddbaddaaccccabddbaddaaccbbabbaabccbccdbddacaabdacddbccadab"

var fails := 0


func _initialize() -> void:
	call_deferred("_run")


func _check(ok: bool, what: String) -> void:
	if ok:
		print("  PASS  %s" % what)
	else:
		fails += 1
		printerr("  FAIL  %s" % what)


func _state(over: Dictionary) -> Dictionary:
	var base := {
		"active": true, "game_type": "match3", "display_name": "消除战斗",
		"phase": "betting", "seq": 1, "last_event": "start", "round": 1,
		"board_size": 8,
		"boards": {"you": BOARD_YOU, "foe": BOARD_YOU},
		"locked": {"you": [], "foe": []}, "debuff": {"you": {}, "foe": {}},
		"you": {"hp": 250, "hp_max": 250, "shield": 0, "shield_max": 30,
			"energy": 0, "energy_max": 6, "atk_bonus": 0, "item": null, "swaps_left": 2},
		"foe": {"hp": 460, "hp_max": 460, "shield": 0, "energy": 0, "energy_max": 6,
			"atk_bonus": 0, "item": null, "rage": false, "swaps_left": 1},
		"env": [], "last_resolve": null, "last_enemy": null,
		"result": null, "summary": "", "balance": 1000, "bet": 0,
		"bet_min": 10, "bet_max": 1000, "session_id": 77,
	}
	base.merge(over, true)
	return base


func _run() -> void:
	# 关键：真后端就在 8765 跑着，Net 会连上并用真实快照干扰合成数据——
	# 置 _retry_scheduled 永久挂起重连 + 断开 socket，让本测试完全离线。
	var net: Node = root.get_node("Net")
	net.connected = false
	net._retry_scheduled = true
	net._ws.close()

	var main: Node = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	await process_frame
	await process_frame

	print("== 1. 大厅入口 ==")
	var m3_btn: Button = main.lobby.m3_btn
	_check(m3_btn != null, "大厅存在消除战斗卡按钮")
	m3_btn.pressed.emit()
	await process_frame
	_check(main.match3_table.visible and not main.lobby.visible, "点卡切到消除战斗场景")

	var m3: Node = main.match3_table

	print("== 2. 押注阶段 ==")
	net.state_received.emit(_state({"phase": "betting", "bet": 0}))
	await process_frame
	_check(m3.deal_btn.visible, "押注组可见")
	m3._on_chip(50, m3.chip_wrappers[1]["chip"])
	_check(m3.pending_bet == 50, "筹码下注累计 50")
	m3._on_deal()
	_check(m3.busy, "确认开局进入 busy 锁")

	print("== 3. 行动阶段 ==")
	net.state_received.emit(_state({"phase": "player_turn", "bet": 50, "seq": 2,
		"last_event": "bet"}))
	await process_frame
	_check(not m3.busy, "快照到达解锁 busy")
	_check(m3.turn_group.visible, "行动组可见")
	var b: Node = m3.boards["you"]
	var filled := 0
	for g in b.gems:
		if g != null:
			filled += 1
	_check(filled == 64, "首铺 64 颗宝石（实际 %d）" % filled)
	_check(b.board_str == BOARD_YOU, "你的盘串与快照一致")

	print("== 4. 乐观交换 + resolve 波次演出 ==")
	m3._try_swap(1, 9)   # [0,1] <-> [1,1]
	_check(b.board_str != BOARD_YOU, "本地盘串已交换（乐观）")
	net.state_received.emit(_state({"phase": "player_turn", "bet": 50, "seq": 3,
		"last_event": "swap",
		"boards": {"you": BOARD_AFTER, "foe": BOARD_YOU},
		"you": {"hp": 250, "hp_max": 250, "shield": 0, "shield_max": 30,
			"energy": 1, "energy_max": 6, "atk_bonus": 0, "item": null, "swaps_left": 1},
		"foe": {"hp": 442, "hp_max": 460, "shield": 0, "energy": 0, "energy_max": 6,
			"atk_bonus": 0, "item": null, "rage": false, "swaps_left": 1},
		"last_resolve": {"id": 5, "side": "you",
			"swap": {"a": [0, 1], "b": [1, 1]}, "ult": null,
			"waves": [{"cleared": [[0, 1], [0, 2], [0, 3]],
				"board_after": BOARD_AFTER,
				"fx": {"atk": 18, "heal": 0, "shield": 0, "energy": 1, "curse": 0},
				"mult": 1.0}],
			"totals": {"dmg": 18, "heal": 0, "shield": 0, "energy": 1,
				"curse_self": 0, "bonus_gain": 0}},
	}))
	await create_timer(2.2).timeout
	await process_frame
	_check(str(b.board_str) == BOARD_AFTER, "波次播完盘串落到 board_after")
	_check(not m3.cascade_lock and not m3.busy, "演出结束双锁释放")
	_check(m3.feed_list.get_child_count() >= 2, "战报流有波次/总结行")
	_check(m3.stats_label.text.contains("18"), "战绩行累计伤害")
	_check(m3.last_resolve_id == 5, "resolve id 去重登记")
	var again: int = m3.feed_list.get_child_count()
	net.state_received.emit(_state({"phase": "player_turn", "seq": 3,
		"last_resolve": {"id": 5, "side": "you", "waves": [], "totals": {}}}))
	await process_frame
	_check(m3.feed_list.get_child_count() == again, "同 id 快照不重播")

	print("== 5. 她的行动（side=foe）+ 台词 ==")
	var foe_b: Node = m3.boards["foe"]
	var foe_before := str(foe_b.board_str)
	var foe_after: String = foe_before.substr(0, 27) + "aah" + foe_before.substr(30)
	net.state_received.emit(_state({"phase": "dealer_turn", "seq": 4, "round": 2,
		"boards": {"you": BOARD_AFTER, "foe": foe_after},
		"you": {"hp": 232, "hp_max": 250, "shield": 0, "shield_max": 30,
			"energy": 1, "energy_max": 6, "atk_bonus": 0, "item": null, "swaps_left": 1},
		"foe": {"hp": 442, "hp_max": 460, "shield": 0, "energy": 2, "energy_max": 6,
			"atk_bonus": 0, "item": "hammer", "rage": false, "swaps_left": 1},
		"last_resolve": {"id": 6, "side": "foe",
			"swap": {"a": [2, 3], "b": [3, 3]}, "ult": null,
			"waves": [{"cleared": [[3, 3], [3, 4], [3, 5]],
				"board_after": foe_after,
				"fx": {"atk": 27, "heal": 0, "shield": 0, "energy": 0, "curse": 0},
				"mult": 1.0}],
			"totals": {"dmg": 27, "heal": 0, "shield": 0, "energy": 0, "curse_self": 0}},
		"last_enemy": {"id": "swap", "name": "交换消除", "desc": "伤27", "curses": []},
	}))
	await create_timer(2.2).timeout
	await process_frame
	_check(not m3.cascade_lock, "她的波次播完解锁")
	_check(str(foe_b.board_str) == foe_after, "她的盘落到 board_after")
	_check(m3.feed_list.get_child_count() > again, "她的战报已入流")
	net.comment_received.emit({"text": "哼，看我的棋盘！", "event": "foe_swap"})
	await process_frame
	_check(m3.quote_panel.visible, "台词浮条可见")

	print("== 6. 结算 ==")
	net.state_received.emit(_state({"phase": "settled", "seq": 9, "last_event": "settle",
		"result": "win", "summary": "消除战斗 · 你赢了，押注50，净变动+50", "bet": 50}))
	await process_frame
	await process_frame
	_check(m3.banner.visible, "结算横幅可见")
	_check(m3.settled_group.visible, "结算操作组可见")
	_check(m3.same_btn.visible, "再来一局·同注可见")

	print("== 7. 回大厅（on_leave 停 BGM 不报错）==")
	main.show_lobby()
	await process_frame
	_check(main.lobby.visible and not main.match3_table.visible, "切回大厅")

	print("===== M3 冒烟测试：%s =====" % ("全部通过" if fails == 0 else "%d 失败" % fails))
	quit(1 if fails > 0 else 0)
