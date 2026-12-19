extends Control
## Main —— 游戏壳根节点：主题装配 + 场景切换（大厅 ⇄ 五张牌桌）。
##
## 2026-12-05 HIG 改版：全场景统一 1440×900；LuxButton 扁平化 + 焦点环；
## 顶栏统一 48 高；主题可经 postMessage 实时切换（不再需要重载 iframe）。
## 场景全部代码构建：只保留 main.tscn 一个入口场景。

const FONT_PATH := "res://fonts/NotoSansCJKsc-Regular.otf"
const BootArgs := preload("res://scripts/boot_args.gd")

var lobby: Control
var table: Control
var match3_table: Control
var cardbattle_table: Control
var pachinko_table: Control
var fishing_table: Control
var dice_table: Control
var solo_table: Control        # 独自垂钓（G6-solo，2026-12-13 追带与图鉴重设计）
var conn_bar: PanelContainer   # 全局断线提示条（D6，_build_conn_bar 构建）
var _theme_cb: JavaScriptObject  # 主题桥回调（强引用防 GC）
var _scenes: Array[Control] = []  # 八场景，索引 0..7（0=大厅 1=21点 2=消除 3=卡战 4=弹珠 5=钓鱼对决 6=骰子 7=独自垂钓）（供换主题整树重建时复原当前场景）
var _scene_idx := 0


func _ready() -> void:
	# 步3 主题通道：URL ?theme=light|dark|dusk（缺省 light）与 ?primary=peach|chestnut
	# （缺省 peach）→ ThemeTokens → UIKit 静态色板。?motion=reduced 关闭持续动效。
	# 宿主 window.js 从主窗 localStorage('theme'/'primary') 透传。
	var theme_arg := "light"
	var primary_arg := "peach"
	var motion_reduced := false
	if OS.has_feature("web"):
		var search := str(JavaScriptBridge.eval("location.search", true))
		theme_arg = _query_param(search, "theme")
		primary_arg = _query_param(search, "primary")
		motion_reduced = _query_param(search, "motion") == "reduced"
	elif OS.has_feature("android"):
		theme_arg = BootArgs.arg("theme", "light")
		primary_arg = BootArgs.arg("primary", "peach")
		motion_reduced = BootArgs.arg("motion") == "reduced"
	LuxButton.reduce_motion = motion_reduced
	ThemeTokens.apply(theme_arg, primary_arg)
	UIKit.retoken()
	# 安卓（AAR / 导出 APK）：expand 会把 1440×900 画板缩成 0.25 倍，必须强制 keep；
	# clear color 跟主题底色，否则 keep 边条是引擎默认深灰。桌面/web 行为一字不动。
	if OS.has_feature("android"):
		get_window().content_scale_aspect = Window.CONTENT_SCALE_ASPECT_KEEP
	RenderingServer.set_default_clear_color(UIKit.COL_BG)
	theme = _build_theme()
	_setup_input_map()
	_setup_theme_bridge()
	# 头像/名字动态化（批二v2步3b）：她=主窗同源 persona 解析链，我=settings 的
	# character.user_avatar 门控 /avatar/me（未配置兜底默认图）。net.gd 连上即
	# get_persona + get_settings（应答直回本连接）；卡片在此落到 AvatarView（取图
	# +真名），各场景经 AvatarView.display_name() 消费名字。换头像的 persona 广播
	# 被主窗抢走时，壳重载后重取生效（与 ?theme= 重载局限同款）。
	Net.persona_received.connect(func(card: Dictionary) -> void:
		AvatarView.apply_persona(card))
	Net.settings_received.connect(func(card: Dictionary) -> void:
		AvatarView.apply_settings(card))
	AvatarView.boot(Net.http_base)
	_create_scenes()
	# D6 牌桌断线提示条：connection_changed 此前只有大厅订阅（lobby.gd on_enter 的
	# 「● 已连接」小字牌仅大厅可见，2026-10-04 实测 grep 全库仅 lobby.gd:96 一处），
	# 重启后端时停在牌桌的用户面对冻结桌面零解释——net.gd 2s 自动重连+欢迎快照
	# 自愈但过程不可见。断线/重连信号 net.gd 已有（net.gd:85/93 emit(true/false)
	# 均防重复），按任务要点复用不新增；此处只补全局消费端。条挂 main 根（八场景
	# 兄弟节点、最后 add_child 绘制在最上），任意场景可见、MOUSE_FILTER_IGNORE
	# 不挡牌桌操作；重连成功自动隐藏。初始不显隐同步：emit(false) 仅在「曾连上后
	# 断开」时发（net.gd:91-93 的 if connected 门），正是本片目标场景；开局后端
	# 未起由 window.js 白屏探测层兜底，不在本片范围（也不借初始 false 闪条）。
	Net.connection_changed.connect(_on_conn_changed)
	_build_conn_bar()
	show_lobby()
	# 邀约直达牌桌（2026-09-10 游戏批）：window.js 把她约的桌经 ?game= 传进来，
	# 首帧直接进对应桌（仍会拉快照/自动开局，与手点大厅卡片同一路径）
	var game_key := ""
	if OS.has_feature("web"):
		var search := str(JavaScriptBridge.eval("location.search", true))
		var idx := search.find("game=")
		if idx != -1:
			var rest := search.substr(idx + 5)
			var end := rest.find("&")
			game_key = rest.substr(0, end) if end != -1 else rest
	elif OS.has_feature("android"):
		game_key = BootArgs.arg("game")
	match game_key:
		"blackjack":
			show_blackjack()
		"match3":
			show_match3()
		"cardbattle":
			show_cardbattle()
		"pachinko":
			show_pachinko()
		"fishing":
			show_fishing()
		"dice":
			show_dice()
		"fishing_solo":
			show_fishing_solo()


## 全局断线提示条（D6）：风格复用 UIKit.pill 徽标通道（字色/边=warning 本体、
## 底=warning_soft，同 blackjack 记录页「我/系统/她」徽标的语义色惯例），文案
## 常驻不变不做自毁演出（区别于 FlashText）。几何不走场景稿誊抄管线——八场景
## 视觉稿均无此全局层，mockup_rects 无稿可提；锚点手法照抄 blackjack 结算
## banner 先例（PRESET + grow 自适应内容，blackjack.gd:324-326），唯一像素值
## offset_top=60 = topbar h48 + 12 间距，条浮 topbar 下方不遮标题。
func _build_conn_bar() -> void:
	var arr := UIKit.pill("连接中断，正在重连…", 12, UIKit.COL_GOLD,
			UIKit.COL_WARNING_SOFT, UIKit.COL_GOLD, Vector2(14, 7))
	conn_bar = arr[0]
	conn_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	conn_bar.set_anchors_preset(Control.PRESET_CENTER_TOP)
	conn_bar.grow_horizontal = Control.GROW_DIRECTION_BOTH
	conn_bar.grow_vertical = Control.GROW_DIRECTION_END
	conn_bar.offset_top = 60.0
	conn_bar.visible = false
	add_child(conn_bar)


## 断线 → 显示；重连成功 → 自动隐藏（emit(true) 与欢迎 game_state 同帧到，
## net.gd _process 里包队列先排空再发信号，隐藏即恢复无时间差）
func _on_conn_changed(ok: bool) -> void:
	if conn_bar == null:
		return
	conn_bar.visible = not ok


## 查询串取值（?a=b&c=d → key=b；缺省空串由调用方兜底）
func _query_param(search: String, key: String) -> String:
	var idx := search.find(key + "=")
	if idx == -1:
		return ""
	var rest := search.substr(idx + key.length() + 1)
	var end := rest.find("&")
	return rest.substr(0, end) if end != -1 else rest


## InputMap：Esc 关闭浮层 / 确认 / 槽位快捷键（各场景 _unhandled_input 消费）。
## 改版前全库零 InputMap、零快捷键，浮层只能点暗幕关。
## 动作消费方：
## · ui_escape_shell —— 各桌浮层（记录抽屉等），经 UIKit.esc_close 消费
## · ui_confirm_shell —— 各桌主行动确认（出牌/开局/提竿等主 CTA），各桌自行监听
## · slot_1 .. slot_5 —— 筹码档位 / 技能槽选择，语义由各桌按自身槽位消费
## · Tab / Shift+Tab 焦点移动走引擎内建 ui_focus_next / ui_focus_prev，不自造动作。
func _setup_input_map() -> void:
	_add_key_action("ui_escape_shell", [KEY_ESCAPE])
	# 确认：Enter / 小键盘 Enter / Space
	_add_key_action("ui_confirm_shell", [KEY_ENTER, KEY_KP_ENTER, KEY_SPACE])
	# 槽位 1..5：选筹码 / 技能
	for i in 5:
		_add_key_action("slot_%d" % (i + 1), [KEY_1 + i])


## 注册键盘动作（已存在则不重复加事件）
func _add_key_action(action: String, keys: Array) -> void:
	if not InputMap.has_action(action):
		InputMap.add_action(action)
	for k in keys:
		var ev := InputEventKey.new()
		ev.physical_keycode = k
		InputMap.action_add_event(action, ev)


## 主题实时切换桥（web）：宿主 window.js 监听主窗主题变化后 postMessage，
## 壳经 JavaScriptBridge 回调接收 → ThemeTokens.apply + UIKit.retoken，
## 不再需要重载 iframe（改版前 P76 已知局限）。
## 回调注册在 window.__aigirlOnTheme；window.js 侧发送 {type:'aigirl-theme',theme,primary,motion}。
func _setup_theme_bridge() -> void:
	if not OS.has_feature("web"):
		return
	JavaScriptBridge.eval("""
		(function(){
			if (window.__aigirlThemeHooked) return;
			window.__aigirlThemeHooked = true;
			window.__aigirlThemeCb = null;
			window.addEventListener('message', function(ev){
				var d = ev.data;
				if (!d || d.type !== 'aigirl-theme') return;
				if (typeof window.__aigirlThemeCb === 'function') {
					window.__aigirlThemeCb(String(d.theme || 'light'),
						String(d.primary || 'peach'), d.motion === 'reduced' ? 1 : 0);
				}
			});
		})();
	""", true)
	var cb: JavaScriptObject = JavaScriptBridge.create_callback(_on_theme_message)
	_theme_cb = cb   # 强引用防 GC（桥回调被回收会导致主题通道静默失效）
	var win := JavaScriptBridge.get_interface("window")
	if win != null:
		win.__aigirlThemeCb = cb


## 主题消息回调（主线程）：换 token + 刷 UIKit 静态色板 + 重建全局 Theme + **整树重建**。
## 为什么重建而不是只 queue_redraw：各场景在构建期就把 COL_* 写进了 StyleBox 与
## Label 的主题覆写，重绘换不掉这些快照值（深色主题会残留浅色卡片）。见 _rebuild_scenes。
func _on_theme_message(theme_: String, primary_: String, motion_reduced: int) -> void:
	ThemeTokens.apply(theme_, primary_)
	UIKit.retoken()
	LuxButton.reduce_motion = motion_reduced == 1
	theme = _build_theme()
	_rebuild_scenes()
	queue_redraw()   # 页底（_draw）也要换色，子节点重建刷不到自己


## 页底：各桌毡面块未铺满 1440×900（如 21点 table=[20,60,1400,680]，底边以下到
## chatline 之间是"桌面浮在页面上"的留白）。不留白直接透出引擎清屏色（深灰），
## light 主题会在毡面下方出现一条暗带 —— 故根节点自绘主题 --bg。
func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), UIKit.COL_BG, true)


func _redraw_all(node: Node) -> void:
	if node is CanvasItem:
		(node as CanvasItem).queue_redraw()
	for ch in node.get_children():
		_redraw_all(ch)


## 八场景实例化（_ready 与换主题整树重建共用；顺序即 _scenes 索引：
## 0 大厅 / 1 21点 / 2 消除 / 3 卡战 / 4 弹珠 / 5 钓鱼 / 6 骰子 / 7 独自垂钓）
func _create_scenes() -> void:
	lobby = preload("res://scripts/lobby.gd").new()
	table = preload("res://scripts/blackjack.gd").new()
	match3_table = preload("res://scripts/match3.gd").new()
	cardbattle_table = preload("res://scripts/cardbattle.gd").new()
	pachinko_table = preload("res://scripts/pachinko.gd").new()
	fishing_table = preload("res://scripts/fishing.gd").new()
	dice_table = preload("res://scripts/dice.gd").new()
	solo_table = preload("res://scripts/fishing_solo.gd").new()
	_scenes = [lobby, table, match3_table, cardbattle_table, pachinko_table, fishing_table, dice_table, solo_table]
	for child: Control in _scenes:
		child.set_anchors_preset(Control.PRESET_FULL_RECT)
		child.visible = false
		add_child(child)
	# 断线提示条常驻最上层（场景重建后要重新抬到最前）
	if conn_bar != null:
		move_child(conn_bar, -1)


## 换主题整树重建（2026-12-05 HIG）：各场景是**代码构建 + 构建期取色**（StyleBox 与
## Label 主题覆写都在 _build_* 里写死成当时的 COL_*），只 queue_redraw 换不掉这些值
## ——深色主题下会留下浅色卡片/浅底深字。故换主题时整树重建，再按索引复原当前场景。
## 状态无损：牌桌状态在服务端，重建后 on_enter 重新拉快照（与首次进桌同一路径）。
func _rebuild_scenes() -> void:
	var idx := _scene_idx
	for child: Control in _scenes:
		child.get_parent().remove_child(child)
		child.queue_free()
	_scenes.clear()
	_create_scenes()
	_show_index(idx)


## 按索引显示场景（0 大厅 / 1 21点 / 2 消除 / 3 卡战 / 4 弹珠 / 5 钓鱼）
func _show_index(idx: int) -> void:
	var i := clampi(idx, 0, _scenes.size() - 1)
	_scene_idx = i
	_switch_to(_scenes[i])


## 场景切换统一入口：隐藏当前可见场景（有 on_leave 就通知，如 match3 停 BGM），
## 再显示目标场景并触发 on_enter。
func _switch_to(target: Control) -> void:
	for child: Control in _scenes:
		if child == target or not child.visible:
			continue
		child.visible = false
		if child.has_method("on_leave"):
			child.call("on_leave")
	target.visible = true
	target.call("on_enter")


func show_lobby() -> void:
	_show_index(0)


func show_blackjack() -> void:
	_show_index(1)


func show_match3() -> void:
	_show_index(2)


func show_cardbattle() -> void:
	_show_index(3)


func show_pachinko() -> void:
	_show_index(4)


func show_fishing() -> void:
	_show_index(5)


func show_dice() -> void:
	_show_index(6)


## 独自垂钓（G6-solo）：`?game=fishing_solo` 直达；大厅第 7 卡待视觉稿重排（P2）。
func show_fishing_solo() -> void:
	_show_index(7)


## 全局默认字体（没有它中文全是豆腐块——已实测踩坑）+ 裸 Button/Label 兜底样式。
## 2026-12-05 HIG 改版：圆角 8→6（--r-sm）、焦点由 StyleBoxEmpty 改为 3px focus_ring
## 外环（改版前显式清空焦点环 = 键盘不可达且无可见焦点）、默认字号 14。
func _build_theme() -> Theme:
	var t := Theme.new()
	var font: Font = load(FONT_PATH)
	if font != null:
		t.default_font = font
	t.default_font_size = 14

	var normal := _flat(UIKit.COL_PANEL, UIKit.COL_BORDER)
	var hover := _flat(UIKit.COL_SURFACE_HOVER, UIKit.COL_BORDER_STRONG)
	var pressed := _flat(UIKit.COL_FILL_3, UIKit.COL_BORDER)
	var disabled := _flat(UIKit.COL_FILL_4, Color.TRANSPARENT)
	var focus := _flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 9, 3)
	t.set_stylebox("normal", "Button", normal)
	t.set_stylebox("hover", "Button", hover)
	t.set_stylebox("pressed", "Button", pressed)
	t.set_stylebox("disabled", "Button", disabled)
	t.set_stylebox("focus", "Button", focus)
	t.set_color("font_color", "Button", UIKit.COL_TEXT)
	t.set_color("font_hover_color", "Button", UIKit.COL_TEXT)
	t.set_color("font_disabled_color", "Button", UIKit.COL_TEXT_4)
	for sb: StyleBoxFlat in [normal, hover, pressed, disabled]:
		sb.content_margin_left = 18
		sb.content_margin_right = 18
		sb.content_margin_top = 9
		sb.content_margin_bottom = 9
	t.set_color("font_color", "Label", UIKit.COL_TEXT)
	return t


func _flat(bg: Color, border: Color, radius := 6, border_w := 1) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.set_border_width_all(border_w)
	sb.set_corner_radius_all(radius)
	return sb
