class_name Match3Board
extends Control
## 消除战斗单棋盘（G4 双棋盘）：底格自绘（交替色 / 锁定 / 选中 / 提示 / 空穴）
## + 宝石精灵层（Node2D + Sprite2D，gem-*.svg 纹理）。
## 宝石差量更新：消除/下落只动该动的元素，整盘永不重铺（对齐 DOM 渲染器 v3 思路）。
## 几何誊抄自定稿视觉稿（批二 · layout/match3_layout.gd "board_her"/"board_me"）：
## 盘 340、内衬 10（稿 .m3-board padding 10）、格距 = 格 + 缝 5（稿 gap 5）；
## 盘底 = --felt-outer 混黑（稿 color-mix felt-outer 55% 黑）+ 白 .28 边。
## side 取快照口径："you"（蓝，可交互）|"foe"（粉）。

const N := 8
const PAD := 10.0        # 稿 .m3-board padding 10
const GAP := 5.0         # 稿 .m3-board gap 5
const TYPE_CN := {"a": "攻", "h": "治", "s": "盾", "e": "能", "w": "万能", "c": "诅咒"}
## 宝石语义色（HIG §7.5：收编进 theme_tokens.gem_*；粒子 burst / 战报图标色复用）
static var TYPE_TINT := {
	"a": UIKit.COL_GEM_ATK, "h": UIKit.COL_GEM_HEAL, "s": UIKit.COL_GEM_SHIELD,
	"e": UIKit.COL_GEM_ENERGY, "w": UIKit.COL_GEM_WILD, "c": UIKit.COL_GEM_CURSE,
}
const TEX_NAME := {"a": "atk", "h": "heal", "s": "shield", "e": "energy",
		"w": "wild", "c": "curse"}

## 一致的 2px 内高光（HIG §7.5：格/宝石内高光统一口径，勿再散落各画各的）
const HIGHLIGHT_INSET := 2.0

## 内高光统一绘制：底色提亮 0.30、内缩 2px、无边；格内亮面一律走本函数
static func draw_inner_highlight(ci: CanvasItem, r: Rect2, col: Color) -> void:
	var hi := UIKit.flat(col.lightened(0.30), Color.TRANSPARENT, 2)
	hi.set_content_margin_all(0)
	ci.draw_style_box(hi, r.grow(-HIGHLIGHT_INSET))

var side := "you"
var cell := 62.0         # 格边长（誊抄值，_ready 按盘宽复核）
var pitch := 64.0        # 格距 = cell + GAP
var hot := false         # 连击整盘变色位（稿 .m3-board.hot：金描边+宝石提亮）
var board_str := ""
var locks := {}                # idx -> true（集合用法）
var socks := {}                # idx -> true：刚消除的空穴（下陷暗槽，短暂显示）
var hint_pair := []            # [idx, idx]：闲置提示高亮
var selected_idx := -1
var target_idx := -1
var cursor_idx := 0            # 键盘游标（整盘一个焦点；方向键移动，鼠标行为不变）
var gems: Array = []           # Node2D | null × 64
var tex: Dictionary = {}       # "a" -> Texture2D（match3.gd 注入）

var _gem_layer: Node2D


func _init(side_: String, px := 534.0) -> void:
	side = side_
	# 尺寸由 UIKit.place 按 layout 矩形下发；这里不预设最小尺寸（否则 set_size 被
	# custom_minimum_size 钳回 px，竖屏 356 方盘会被顶成 534 溢出）。
	custom_minimum_size = Vector2.ZERO
	size = Vector2.ZERO
	# 你的盘吃输入；她的盘纯展示不拦鼠标
	mouse_filter = Control.MOUSE_FILTER_STOP if side_ == "you" \
			else Control.MOUSE_FILTER_IGNORE
	# 键盘焦点：仅你的盘可聚焦（整盘一个焦点，游标模型见 match3.gd）
	focus_mode = Control.FOCUS_ALL if side_ == "you" else Control.FOCUS_NONE
	clip_contents = true   # 新宝石从顶上掉入时裁掉框外部分（下落入框观感）


func _ready() -> void:
	cell = (size.x - PAD * 2.0 - GAP * float(N - 1)) / float(N)
	pitch = cell + GAP
	gems.resize(N * N)
	_gem_layer = Node2D.new()
	_gem_layer.position = Vector2(PAD, PAD)
	add_child(_gem_layer)


func _draw() -> void:
	var r := Rect2(Vector2.ZERO, size)
	var fac: Color = UIKit.COL_ME if side == "you" else UIKit.COL_HER
	var board_bg := UIKit.COL_FELT_LO.darkened(0.22)   # 稿 color-mix(felt-outer 55%, 黑)
	# 盘体（稿 .m3-board：下沉托盘 = 毡色混黑底 + 2px 虚线缝线边）
	draw_style_box(UIKit.flat(board_bg, Color(1, 1, 1, 0.28), 14, 1), r)
	draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_STITCH, 14, 2), r.grow(-5.0))
	if hot:
		# 连击变色（稿 .m3-board.hot：--gold 边 + 金辉外圈）
		draw_style_box(UIKit.flat(Color(UIKit.COL_PRIZE, 0.10), Color.TRANSPARENT, 14),
				r.grow(3.0))
		draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_PRIZE, 14, 2), r)
	for i in N * N:
		var rr := i / N
		var cc := i % N
		var crect := Rect2(Vector2(PAD + cc * pitch, PAD + rr * pitch),
				Vector2(cell, cell))
		if locks.has(i):
			# HIG 改版：待收编（下一轮）——锁紫描边/锁体色
			draw_style_box(UIKit.flat(board_bg.darkened(0.35),
					Color(0.541, 0.310, 0.816, 0.45), 10, 1.5), crect)
			_draw_lock(crect.get_center(), crect.size.x * 0.3)
			continue
		if socks.has(i):
			# 刚消除的空穴：下陷暗槽 + 阵营色内描边（视觉稿 .cell.sock）
			draw_style_box(UIKit.flat(board_bg.darkened(0.35), Color(fac, 0.35), 10, 1.5), crect)
			continue
		var bg := Color(1, 1, 1, 0.05) if (rr + cc) % 2 == 1 else Color(0, 0, 0, 0.05)
		draw_style_box(UIKit.flat(bg, Color.TRANSPARENT, 10), crect)
		if i == selected_idx:
			draw_style_box(UIKit.flat(Color(1, 1, 1, 0.10), Color.TRANSPARENT, 10), crect)
		if i == selected_idx or i == target_idx:
			# 选中：金色实线环；拖动目标：金色半透明环（视觉稿 .cell.sel）
			var gold := UIKit.COL_FX_GOLD
			var a := 0.95 if i == selected_idx else 0.6
			draw_style_box(UIKit.flat(Color.TRANSPARENT, Color(gold, a), 10, 2.0), crect)
		elif hint_pair.has(i):
			# 闲置提示：金色虚线框（视觉稿 .cell.hint）
			_draw_dashes(crect.grow(-3.0), Color(UIKit.COL_FX_GOLD, 0.75))
		elif i == cursor_idx and has_focus():
			# 键盘游标：焦点环描当前格（整盘一个焦点，非 64 个独立焦点）
			draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 10, 2), crect)
	# 整盘焦点环：3px focus_ring 外环（§7.1 键盘可达）
	if has_focus():
		draw_style_box(UIKit.flat(Color.TRANSPARENT, UIKit.COL_FOCUS_RING, 14, 3), r)


## 键盘游标移动（行列夹紧；不改动鼠标拖动口径）
func move_cursor(dr: int, dc: int) -> void:
	var rr := clampi(cursor_idx / N + dr, 0, N - 1)
	var cc := clampi(cursor_idx % N + dc, 0, N - 1)
	cursor_idx = rr * N + cc
	queue_redraw()


## 金色虚线框（闲置提示，视觉稿 .cell.hint 的描边近似）
func _draw_dashes(r: Rect2, col: Color) -> void:
	var seg := 5.0
	var gap2 := 4.0
	var corners := [
		[r.position, r.position + Vector2(r.size.x, 0)],
		[r.position + Vector2(0, r.size.y), r.position + r.size],
		[r.position, r.position + Vector2(0, r.size.y)],
		[r.position + Vector2(r.size.x, 0), r.position + r.size],
	]
	for e2 in corners:
		var a: Vector2 = e2[0]
		var b: Vector2 = e2[1]
		var seglen := a.distance_to(b)
		var dir := (b - a).normalized()
		var t := 0.0
		while t < seglen:
			var t2 := minf(t + seg, seglen)
			draw_line(a + dir * t, a + dir * t2, col, 1.5)
			t = t2 + gap2


func _draw_lock(c: Vector2, s: float) -> void:
	# 小挂锁：锁环 + 锁体（禁锢锁语义）
	# HIG 改版：待收编（下一轮）——锁紫描边/锁体色，本轮不改值
	draw_arc(c + Vector2(0, -s * 0.28), s * 0.34, PI, TAU, 12, Color("b48ae0"), s * 0.14)
	draw_style_box(UIKit.flat(Color("6a3fa8"), Color("e2cbf5"), int(s * 0.18), s * 0.1),
			Rect2(c + Vector2(-s * 0.42, -s * 0.26), Vector2(s * 0.84, s * 0.72)))


# ------------------------------------------------------------------
# 坐标 / 输入辅助
# ------------------------------------------------------------------
func idx_at(local: Vector2) -> int:
	var p := local - Vector2(PAD, PAD)
	var cc := clampi(int(p.x / pitch), 0, N - 1)
	var rr := clampi(int(p.y / pitch), 0, N - 1)
	return rr * N + cc


func layer_center(idx: int) -> Vector2:
	return Vector2(idx % N, idx / N) * pitch + Vector2.ONE * (cell * 0.5)


func board_center(idx: int) -> Vector2:
	return Vector2(PAD, PAD) + layer_center(idx)


func gem(idx: int) -> Node2D:
	return gems[idx] if idx >= 0 and idx < gems.size() else null


func set_locks(locked_idx: Array) -> void:
	locks.clear()
	for v in locked_idx:
		locks[int(v)] = true
	queue_redraw()


## 连击整盘变色（稿 .m3-board.hot）：金描边走 _draw，宝石提亮走 modulate（纯展示）
func set_hot(on: bool) -> void:
	if hot == on:
		return
	hot = on
	for g in gems:
		if g != null and is_instance_valid(g):
			g.modulate = Color(1.07, 1.05, 0.94) if on else Color.WHITE
	queue_redraw()


func set_socks(locked_idx: Array) -> void:
	socks.clear()
	for v in locked_idx:
		socks[int(v)] = true
	queue_redraw()


func set_hint_pair(pair: Array) -> void:
	hint_pair = pair
	queue_redraw()


func set_highlights(sel: int, tgt: int) -> void:
	if sel == selected_idx and tgt == target_idx:
		return
	selected_idx = sel
	target_idx = tgt
	queue_redraw()


# ------------------------------------------------------------------
# 宝石生命周期
# ------------------------------------------------------------------
func make_gem(t: String, idx: int, entry_delay := 0.0) -> Node2D:
	var g := Node2D.new()
	var sp := Sprite2D.new()
	sp.texture = tex.get(t)
	# 绘制尺寸 = 格 62 - 内衬 10；缩放按纹理实际宽度算（SVG 导入 2× 后源图为 128）
	var tw := 64.0
	if sp.texture != null:
		tw = float(sp.texture.get_width())
	sp.scale = Vector2.ONE * ((cell - 10.0) / tw)
	g.add_child(sp)
	g.set_meta("type", t)
	_gem_layer.add_child(g)
	gems[idx] = g
	g.position = layer_center(idx)
	if entry_delay > 0.0:
		g.scale = Vector2.ZERO
		var atw := create_tween()
		atw.tween_interval(entry_delay)
		atw.tween_property(g, "scale", Vector2.ONE, 0.22) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	return g


func place_gem(idx: int, g: Node2D, animate := false, from_offset := 0.0) -> void:
	var target := layer_center(idx)
	if animate:
		g.position = target + Vector2(0, from_offset)
		var drop := absf(from_offset) / pitch
		var dur := clampf(0.22 + 0.03 * drop, 0.22, 0.42)
		var tw := create_tween()
		tw.tween_property(g, "position", target, dur) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	else:
		g.position = target


## 整盘铺设。mode: "wave"（首铺对角波浪入场）| "top"（洗牌/恢复：从上方整批落下）
func build_all(board: String, mode := "wave") -> void:
	clear_gems()
	board_str = board
	var from_top := mode == "top"
	for i in N * N:
		var delay := 0.0
		if not from_top:
			delay = (float(i / N) + float(i % N)) * 0.022
		var g := make_gem(board[i], i)
		if from_top:
			place_gem(i, g, true, -(float(N - i / N)) * pitch)
		elif delay > 0.0:
			g.scale = Vector2.ZERO
			var tw := create_tween()
			tw.tween_interval(delay)
			tw.tween_property(g, "scale", Vector2.ONE, 0.22) \
					.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


func clear_gems() -> void:
	for i in gems.size():
		if gems[i] != null and is_instance_valid(gems[i]):
			gems[i].queue_free()
		gems[i] = null


## 消除波之后：清位 → 同列幸存者压实下落 → 顶部新宝石补入（差量，不重铺）。
## 与 DOM applyBoardAfter 同构；下落 Tween 由 place_gem(animate) 负责。
func apply_after(board_after: String) -> void:
	socks.clear()
	for c in N:
		var write := N - 1
		for r in range(N - 1, -1, -1):
			var from := r * N + c
			var g: Node2D = gems[from]
			if g == null or not is_instance_valid(g):
				continue
			var to := write * N + c
			if to != from:
				gems[to] = g
				gems[from] = null
				place_gem(to, g, true)
			write -= 1
		for r in range(write, -1, -1):
			var i := r * N + c
			var g2 := make_gem(board_after[i], i)
			place_gem(i, g2, true, -(float(write) + 1.0) * pitch)
	board_str = board_after


## 滑动交换：两颗宝石 Tween 互滑 + 本地盘串同步（父场景调用）。
func swap_visual(ai: int, bi: int, dur := 0.16) -> void:
	var ga: Node2D = gems[ai]
	var gb: Node2D = gems[bi]
	if ga == null or gb == null:
		return
	gems[ai] = gb
	gems[bi] = ga
	var arr := board_str   # 字符串值类型，赋值即拷贝
	# 拼装交换后的盘串
	var buf := ""
	for i in arr.length():
		if i == ai:
			buf += arr[bi]
		elif i == bi:
			buf += arr[ai]
		else:
			buf += arr[i]
	board_str = buf
	for pair in [[ai, ga], [bi, gb]]:
		var idx: int = pair[0]
		var g: Node2D = pair[1]
		var tw := create_tween()
		tw.tween_property(g, "position", layer_center(idx), dur) \
				.set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


## 无效交换演出（行业标准：滑到位再弹回）。不动 board_str/gems 表——引擎未变。
func swap_bounce(ai: int, bi: int) -> void:
	var ga: Node2D = gems[ai]
	var gb: Node2D = gems[bi]
	if ga == null or gb == null:
		return
	var ca := layer_center(ai)
	var cb := layer_center(bi)
	var tw := create_tween()
	tw.tween_property(ga, "position", cb, 0.09).set_trans(Tween.TRANS_SINE)
	tw.parallel().tween_property(gb, "position", ca, 0.09).set_trans(Tween.TRANS_SINE)
	tw.tween_property(ga, "position", ca, 0.13).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	tw.parallel().tween_property(gb, "position", cb, 0.13).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)


## 非法交换抖动反馈（锁定/无交换次数等硬拒绝用）。
func shake_gem(idx: int) -> void:
	var g: Node2D = gems[idx]
	if g == null:
		return
	var base := layer_center(idx)
	var tw := create_tween()
	tw.tween_property(g, "position", base + Vector2(5, 0), 0.05)
	tw.tween_property(g, "position", base - Vector2(5, 0), 0.07)
	tw.tween_property(g, "position", base + Vector2(3, 0), 0.06)
	tw.tween_property(g, "position", base, 0.06)


## 取走宝石（消除演出用）：调用方负责动画与 queue_free；占位即刻置空。
func take_gem(idx: int) -> Node2D:
	var g: Node2D = gems[idx]
	gems[idx] = null
	return g


## 消除格短暂显示空穴，refill 前由调用方清除
func mark_socks(idx_list: Array) -> void:
	for i in idx_list:
		socks[int(i)] = true
	queue_redraw()


func gem_type(idx: int) -> String:
	return board_str[idx] if idx >= 0 and idx < board_str.length() else "a"
