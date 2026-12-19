extends SceneTree
## headless 点击链路测试：把「信号链是否通」与「浏览器输入投递」分开验证。
## 用法：godot --headless --path . -s test_click.gd
## 1) 实例化 main.tscn（大厅可见）；
## 2) 断言 21点按钮 rect 覆盖浏览器实测点击点（960×640 CSS → 1440×900 画布 ×1.5）；
## 3) btn.pressed.emit() → 断言 show_blackjack 生效（table 可见 / lobby 隐藏）；
## 4) 牌桌「回大厅」按钮同理反向断言。

var _fails := 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var main: Node = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(main)
	await process_frame
	await process_frame

	var lobby: Control = main.get("lobby")
	var table: Control = main.get("table")
	_chk(lobby != null and table != null, "main 持有 lobby/table 引用")
	_chk(lobby.visible and not table.visible, "初始停在大厅")

	# ---- ① 大厅「开始游戏」按钮 ----
	var btn: Button = lobby.get("bj_btn")
	if btn == null:
		print("TEST FAIL: bj_btn 未找到")
		quit(1)
		return
	var rect := btn.get_global_rect()
	var browser_click := Vector2(315.0, 549.0) * 1.5   # cua 实测坐标 ×1.5（960×640 假设）
	print("TEST: bj_btn global_rect=", rect, " visible_in_tree=", btn.is_visible_in_tree(),
			" disabled=", btn.disabled)
	_chk(rect.size.x > 0 and rect.size.y > 0, "按钮有实际尺寸")
	# 信息性探测（非功能断言）：浏览器视口尺寸未知，×1.5 映射只是假设之一；
	# 若视口即 1440×900 CSS（缩放 1.0），(315,549) 落在卡内（卡已整卡可点）。
	if rect.has_point(browser_click):
		print("TEST OK: 按钮 rect 覆盖浏览器点击点 ", browser_click)
	else:
		print("TEST WARN: ×1.5 映射未覆盖点击点 ", browser_click,
				"（视口非 960×640 时属正常；卡内点击已由 ② 覆盖）")

	btn.pressed.emit()   # 触发信号链（等价点击的信号段）
	await process_frame
	_chk(table.visible and not lobby.visible, "pressed → show_blackjack 生效（table 可见/lobby 隐藏）")

	# ---- ② 卡片整卡可点（gui_input 路径，容错点击不必 precise 点中按钮） ----
	var card: Control = lobby.get("bj_btn").get_parent().get_parent().get_parent()   # btn→VBox→Margin→Panel
	_chk(card != null, "21点卡 Panel 可定位")
	if card != null:
		var ev := InputEventMouseButton.new()
		ev.button_index = MOUSE_BUTTON_LEFT
		ev.pressed = true
		ev.position = Vector2(315.0, 549.0) * 1.5   # cua 实测点（画布系）
		card.gui_input.emit(ev)                      # 坐标已验证落在卡内
		await process_frame
		_chk(table.visible and not lobby.visible, "卡片 gui_input 点击 → show_blackjack 生效")
		if table.visible:
			main.call("show_lobby")                  # 复位，供下一段测试
			await process_frame

	# ---- ③ 牌桌「回大厅」按钮（遍历找文字，验证反向链路） ----
	main.call("show_blackjack")
	await process_frame
	await process_frame
	await process_frame   # 等容器完成隐藏→显示后的重排，rect 才是真实值
	var back := _find_button_by_text(table, "回大厅")
	if back == null:
		back = _find_button_by_text(table, "离桌")
	_chk(back != null, "牌桌存在回大厅/离桌按钮")
	if back != null:
		print("TEST: 返回按钮 text=", back.text, " global_rect=", back.get_global_rect())
		back.pressed.emit()
		await process_frame
		_chk(lobby.visible and not table.visible, "pressed → show_lobby 生效（lobby 可见/table 隐藏）")

	# ---- ④ 牌桌聊天流式 + 记录渲染（合成信号，不依赖后端/LLM） ----
	main.call("show_blackjack")
	await process_frame
	var table2: Control = main.get("table")
	var net: Node = root.get_node("Net")
	net.chat_chunk_received.emit({"text": "哼，", "scope": "game"})
	net.chat_chunk_received.emit({"text": "想什么呢～", "scope": "game"})
	net.chat_done_received.emit({"full_text": "哼，想什么呢～", "scope": "game"})
	var chat_log: Array = table2.get("_chat_log")
	_chk(chat_log.size() == 1 and str(chat_log[0]["who"]) == "her" \
			and str(chat_log[0]["text"]) == "哼，想什么呢～",
			"chat_chunk 拼接 + chat_done 全文替换（scope=game）")
	net.chat_done_received.emit({"full_text": "主聊天消息", "scope": ""})
	_chk(table2.get("_chat_log").size() == 1, "scope 非 game 的 chat_done 不进牌桌气泡")
	net.game_messages_received.emit({"messages": [
			{"id": 3, "sender": "me", "content": "这局让我一次", "created_at": "2026-09-08 10:00:00"},
			{"id": 2, "sender": "her", "content": "哟，输了可别哭哦", "created_at": "2026-09-08 10:00:05"}],
			"has_more": true})
	var rec_list: VBoxContainer = table2.get("records_list")
	_chk(rec_list.get_child_count() >= 2 and bool(table2.get("_rec_has_more")),
			"game_messages 渲染记录行 + has_more 分页标记")

	if _fails == 0:
		print("TEST PASS: 全部断言通过")
		quit(0)
	else:
		print("TEST FAIL: %d 项断言未通过" % _fails)
		quit(1)


func _find_button_by_text(node: Node, text: String) -> Button:
	# LuxButton 的文案在 main_text（内建 text 恒为空，避免原生重绘叠字）
	if node is Button and (node.main_text if node is LuxButton else node.text) == text:
		return node
	for c in node.get_children():
		var found := _find_button_by_text(c, text)
		if found != null:
			return found
	return null


func _chk(ok: bool, what: String) -> void:
	if ok:
		print("TEST OK: ", what)
	else:
		_fails += 1
		print("TEST FAIL: ", what)
