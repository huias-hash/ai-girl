class_name ChatStack
extends VBoxContainer
## 可堆叠对话气泡组（2026-09-26 用户定案）：她的回合台词与聊天回复统一显示在
## 她头像角区，像聊天一样多条堆叠——她左（稿 .bubble 样式）我右（蓝底），
## 每泡独立计时淡出，停留时长随文本加长（原单泡 2.8s → 5~10s）。
## 锚定各桌 layout 的 bubble_her 块位向下生长（动态内容位，不改稿）；
## 表情经 StickerText 渲染（P77：必须先 add_child 进树再 feed，否则请求永不发）。
## 消费方：blackjack / cardbattle / match3 三桌。

const MAX_BUBBLES := 5          # 同屏最多气泡数，超出最旧的立即淡出
const WIDTH_WRAP := 210.0       # 换行钳制宽（列宽 250 - 内边距）
const FADE_OUT := 0.3

var http_base := ""             # 表情贴图下载根（调用方注入 Net.http_base；本类不依赖 autoload，保 -s 可测）
var _typing: PanelContainer = null   # "她在说…"指示泡（发送后/流式期间）
var _pop_queue: Array[WeakRef] = []  # 待下一帧弹入的泡（弱引用——G5 债④收口，见 _pop_in）
var _pop_conn: bool = false          # process_frame 一次性弹入回调是否已挂


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_theme_constant_override("separation", 6)


## 追加一条气泡。who="her" 左对齐她的泡；who="me" 右对齐我的泡。
## typewriter=true 时打字机浮现（回合台词用；聊天回复直接整条）。
func push(text: String, who: String = "her", typewriter: bool = false) -> void:
	text = text.strip_edges()
	if text.is_empty():
		return
	_stop_typing()
	var is_me := who == "me"
	var p := PanelContainer.new()
	p.mouse_filter = Control.MOUSE_FILTER_IGNORE
	p.size_flags_horizontal = Control.SIZE_SHRINK_END if is_me else Control.SIZE_SHRINK_BEGIN
	var sb := UIKit.flat(UIKit.COL_INFO_SOFT if is_me else ThemeTokens.t["bubble_her"],
			UIKit.COL_ME if is_me else ThemeTokens.t["bubble_her_border"], 12, 1)
	if is_me:
		sb.corner_radius_bottom_right = 4
	else:
		sb.corner_radius_bottom_left = 4
	sb.content_margin_left = 12
	sb.content_margin_right = 12
	sb.content_margin_top = 6
	sb.content_margin_bottom = 6
	p.add_theme_stylebox_override("panel", sb)
	var body: Control
	if StickerText.has_sticker(text):
		# 行内表情：富文本贴图。先 add_child 进树再 feed（P77 坑：未进树请求永不发）
		var rt := StickerText.make_rt(12, UIKit.COL_TEXT, UIKit.font(), UIKit.font_bold())
		p.add_child(rt)
		add_child(p)
		StickerText.feed(rt, text, http_base, UIKit.font(), 12, WIDTH_WRAP)
		rt.custom_minimum_size.x = minf(rt.custom_minimum_size.x, WIDTH_WRAP)
		body = rt
	else:
		var lb := UIKit.label(text, 12, UIKit.COL_TEXT)
		if text.length() > 16:
			lb.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
			lb.custom_minimum_size = Vector2(WIDTH_WRAP, 0)
		p.add_child(lb)
		add_child(p)
		body = lb
	_pop_in(p)
	if typewriter:
		body.visible_ratio = 0.0
		var dur := clampf(text.length() * 0.04, 0.6, 3.0)
		var tw := p.create_tween()
		tw.tween_property(body, "visible_ratio", 1.0, dur)
	_linger(p, clampf(3.0 + text.length() * 0.06, 5.0, 10.0))
	_trim()


## "她在说…"指示泡：发送后/流式期间可见，push/stop_typing 收掉。
func show_typing() -> void:
	if _typing != null:
		return
	var p := PanelContainer.new()
	p.mouse_filter = Control.MOUSE_FILTER_IGNORE
	p.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	var sb := UIKit.flat(ThemeTokens.t["bubble_her"],
			ThemeTokens.t["bubble_her_border"], 12, 1)
	sb.corner_radius_bottom_left = 4
	sb.content_margin_left = 12
	sb.content_margin_right = 12
	sb.content_margin_top = 6
	sb.content_margin_bottom = 6
	p.add_theme_stylebox_override("panel", sb)
	p.add_child(UIKit.label("…", 13, UIKit.COL_TEXT_3, true))
	add_child(p)
	_pop_in(p)
	_typing = p
	# 呼吸循环：减弱动效时不启动，指示泡保持静态全透（LuxButton.reduce_motion 闸）
	if not LuxButton.reduce_motion:
		var tw := p.create_tween().set_loops()
		tw.tween_property(p, "modulate:a", 0.35, 0.5).set_delay(0.3)
		tw.tween_property(p, "modulate:a", 1.0, 0.5).set_delay(0.1)


func stop_typing() -> void:
	_stop_typing()


## 换局清空（对齐原台词条换局隐藏行为）。
func clear() -> void:
	_typing = null
	for c in get_children():
		c.queue_free()


func _stop_typing() -> void:
	if _typing != null and is_instance_valid(_typing):
		_typing.queue_free()
	_typing = null


## 弹入：左下角为支点（泡从 ID 卡角冒出），scale 0.85→1 + 淡入。
## G5 债④收口（2026-10-04，执行手册 09-25 G5 追记遗留债④）：原实现跨帧
## await + lambda 强捕获泡节点，泡在窗口期被 clear()（换局）等释放时，恢复
## lambda 打引擎侧告警「Lambda capture at index 0 was freed. Passed "null"
## instead.」（复现于 _pop_in:128）——体内 is_instance_valid 守卫拦不住它，
## 引擎在进入函数体前就解析捕获；且 await 挂在 SceneTree 上，实例若在窗口期
## 被销毁，恢复会撞「after await, but class instance is gone」。改为：泡以
## 弱引用入队，下一帧经一次性信号连接（CONNECT_ONE_SHOT）触发——连接绑定
## 本类方法，节点析构时引擎自动摘除，_exit_tree 再显式断开，退出/销毁两条
## 路径都不留悬空协程；泡先亡（clear/_trim）则 get_ref() 为 null 静默跳过。
func _pop_in(p: PanelContainer) -> void:
	if is_inside_tree():
		_pop_queue.append(weakref(p))
		if not _pop_conn:
			_pop_conn = true
			get_tree().process_frame.connect(_pop_next_frame, CONNECT_ONE_SHOT)
	else:
		_pop_apply(p)   # 未进树（-s 离线构造）无跨帧窗口，直接弹


func _pop_next_frame() -> void:
	_pop_conn = false
	var q := _pop_queue
	_pop_queue = []
	for ref in q:
		var p := ref.get_ref() as PanelContainer
		if p != null:
			_pop_apply(p)


func _pop_apply(p: PanelContainer) -> void:
	p.pivot_offset = Vector2(14, p.size.y)
	p.scale = Vector2(0.85, 0.85)
	p.modulate.a = 0.0
	var tw := p.create_tween()
	tw.set_parallel(true)
	# 气泡弹入属信息性：standard .22 CUBIC OUT（规范 §7.8），不用 BACK 过冲
	tw.tween_property(p, "scale", Vector2.ONE, 0.22) \
			.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.tween_property(p, "modulate:a", 1.0, 0.15)


func _exit_tree() -> void:
	# 债④收口：出树（含进程退出树回收）时摘掉未触发的下一帧弹入回调并清队列。
	# 节点析构时连接本会随引擎自动断开，这里同时兜住「移出树但不销毁」的路径；
	# 回大厅只是 visible=false（桌常驻单例不销毁），不会走到这里。
	_pop_queue.clear()
	if _pop_conn and get_tree() != null \
			and get_tree().process_frame.is_connected(_pop_next_frame):
		get_tree().process_frame.disconnect(_pop_next_frame)
	_pop_conn = false


## 停留后淡出销毁（每泡独立 tween，绑在泡节点上——泡被裁掉时 tween 随之亡）。
func _linger(p: PanelContainer, seconds: float) -> void:
	var tw := p.create_tween()
	tw.tween_interval(seconds)
	tw.tween_property(p, "modulate:a", 0.0, FADE_OUT)
	tw.tween_callback(p.queue_free)


## 超出容量：最旧的立即短淡出（其常驻 tween 绑在泡上，随销毁一并亡）。
func _trim() -> void:
	var bubbles: Array = []
	for c in get_children():
		if c != _typing and is_instance_valid(c):
			bubbles.append(c)
	while bubbles.size() > MAX_BUBBLES:
		var old: PanelContainer = bubbles.pop_front()
		var tw := old.create_tween()
		tw.tween_property(old, "modulate:a", 0.0, 0.2)
		tw.tween_callback(old.queue_free)
