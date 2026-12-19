class_name RecordsDrawer
extends Control
## 本局对话记录抽屉（game_messages，倒序分页）—— 2026-12-05 HIG 改版抽取的共享组件。
##
## 改版前：blackjack / cardbattle / match3 / pachinko 各复制一份（约 120 行 ×4），
## 几何硬编码（offset_left=-408 / top=50 / bottom=-12），暗幕 alpha 各桌不一，
## 钓鱼**完全没有**记录入口。改版后五桌共用本组件：
## · 宽 360（改版前 396）、mat_sheet 材质底、r-xl 20（左两角）、内部 padding 20
## · 暗幕统一 rgba(0,0,0,.40)（改版前 0.4 紫幕 / 各桌不一）
## · Esc 关闭：组件内 _unhandled_input 自处理（可见时自行隐藏并消费）；各桌已写的
##   UIKit.esc_close(event, [records_drawer]) 仍保留——抽屉隐藏后 esc_close 见其不可见
##   即返回 false，不会重复消费出错
## · 关闭钮 32×32 圆形图标钮（改版前 28×28 文字 "×"）
## · 徽标用语义色（我=info / 她=accent / 系统=fill），文字最小 11px（改版前 10px）
##
## 用法：
##   drawer = RecordsDrawer.new()
##   add_child(drawer)
##   drawer.toggle(session_id)          # 打开并按需拉首批
##   drawer.on_messages(payload)        # 接 Net.game_messages_received
## 信号：load_more_requested(session_id, before_id)

signal load_more_requested(session_id: int, before_id: int)

const PAGE := 20

var drawer: Control
var list: VBoxContainer
var more_btn: LuxButton
var hint: Label
var _msgs: Array = []          # [{id, sender, content, created_at}] 按时间正序
var _has_more := false
var _session := -1
var _loading_more := false
var _opened := false


func _init() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	visible = false
	mouse_filter = Control.MOUSE_FILTER_STOP


func _ready() -> void:
	drawer = self
	var dim := ColorRect.new()
	dim.set_anchors_preset(Control.PRESET_FULL_RECT)
	dim.color = Color(0, 0, 0, 0.40)
	dim.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed:
			visible = false)
	add_child(dim)

	var panel := Panel.new()
	panel.set_anchors_preset(Control.PRESET_RIGHT_WIDE)
	panel.offset_left = -372
	panel.offset_right = -12
	panel.offset_top = 56
	panel.offset_bottom = -12
	panel.add_theme_stylebox_override("panel", UIKit.flat(UIKit.COL_MAT_SHEET,
			UIKit.COL_SEPARATOR, 20, 1))
	add_child(panel)

	var v := VBoxContainer.new()
	v.set_anchors_preset(Control.PRESET_FULL_RECT)
	v.offset_left = 20
	v.offset_right = -20
	v.offset_top = 18
	v.offset_bottom = -18
	v.add_theme_constant_override("separation", 12)
	panel.add_child(v)

	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	v.add_child(head)
	head.add_child(GameIcon.new("chat", 18, UIKit.COL_HER))
	head.add_child(UIKit.label("本局对话记录", 15, UIKit.COL_TEXT, true))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	var close := LuxButton.new("ghost_dark", "", "", "x", Vector2(32, 32), 13)
	close.capsule = true
	close.icon_px = 14
	close.pressed.connect(func() -> void: visible = false)
	head.add_child(close)

	hint = UIKit.label("暂无记录 —— 开局后牌桌上的发言与她的台词都会留在这里", 12,
			UIKit.COL_TEXT_3)
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	hint.visible = false
	v.add_child(hint)

	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	v.add_child(scroll)
	list = VBoxContainer.new()
	list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	list.add_theme_constant_override("separation", 12)
	scroll.add_child(list)

	more_btn = LuxButton.new("ghost_dark", "加载更早的消息", "", "", Vector2(0, 36), 13)
	more_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	more_btn.radius = 10
	more_btn.visible = false
	more_btn.pressed.connect(_on_more)
	v.add_child(more_btn)


## Esc 自处理（§3.11-19）：可见时自行关闭并消费事件；不可见直接放过，
## 交各桌 _unhandled_input → UIKit.esc_close 链路（见文件头注释，不重复消费）。
func _unhandled_input(event: InputEvent) -> void:
	if not visible:
		return
	if event.is_action_pressed("ui_escape_shell") or event.is_action_pressed("ui_cancel"):
		visible = false
		get_viewport().set_input_as_handled()


## 开/关。打开时若换了对局则清空重拉；session_id<=0 只渲染空态不发请求。
func toggle(session_id: int) -> void:
	visible = not visible
	_opened = visible
	if not visible:
		return
	if session_id != _session:
		_session = session_id
		_msgs.clear()
		_has_more = false
		_loading_more = false
		_render()
		if session_id > 0:
			load_more_requested.emit(session_id, 0)


## 后端 game_messages 应答（messages 倒序：新→旧）。
func on_messages(payload: Dictionary) -> void:
	var msgs: Array = payload.get("messages", []) if payload.get("messages", []) is Array else []
	var chron: Array = msgs.duplicate()
	chron.reverse()
	if _loading_more:
		for m in chron:
			_msgs.push_front(m)
		_loading_more = false
	else:
		_msgs = chron
	_has_more = bool(payload.get("has_more", false))
	_render()


func _on_more() -> void:
	if _msgs.is_empty() or _loading_more or _session <= 0:
		return
	_loading_more = true
	load_more_requested.emit(_session, int(_msgs[0].get("id", 0)))


func _render() -> void:
	for c in list.get_children():
		c.queue_free()
	hint.visible = _msgs.is_empty()
	for m: Dictionary in _msgs:
		list.add_child(_row(m))
	more_btn.visible = _has_more and not _msgs.is_empty()


func _row(m: Dictionary) -> Control:
	var sender := str(m.get("sender", "her"))
	var content := str(m.get("content", ""))
	var created := str(m.get("created_at", ""))
	var clock := created.substr(11, 5) if created.length() >= 16 else created
	var v := VBoxContainer.new()
	v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	v.add_theme_constant_override("separation", 4)
	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 8)
	v.add_child(head)
	if sender == "me":
		head.add_child(UIKit.pill("我", 11, UIKit.COL_ME,
				UIKit.COL_INFO_SOFT, Color(UIKit.COL_ME, 0.3))[0])
		v.add_child(_text(content, UIKit.COL_TEXT))
	elif sender == "system":
		head.add_child(UIKit.pill("系统", 11, UIKit.COL_TEXT_2,
				UIKit.COL_FILL_4, Color.TRANSPARENT)[0])
		v.add_child(_text(content, UIKit.COL_TEXT_2))
	else:
		head.add_child(UIKit.pill("她", 11, UIKit.COL_HER,
				UIKit.COL_ACCENT_SOFT, Color(UIKit.COL_HER, 0.3))[0])
		v.add_child(_text(content, UIKit.COL_TEXT))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(sp)
	head.add_child(UIKit.label(clock, 11, UIKit.COL_TEXT_3))
	var sep := ColorRect.new()
	sep.color = UIKit.COL_SEPARATOR
	sep.custom_minimum_size = Vector2(0, 1)
	v.add_child(sep)
	return v


func _text(content: String, color: Color) -> Label:
	var l := UIKit.label(content, 13, color)
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	l.custom_minimum_size = Vector2(300, 0)
	return l
