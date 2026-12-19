class_name StickerText

## 行内表情渲染（主窗 chat.js renderStickers 的 Godot 侧对等件）：
## 后端占位符 [[stk:/images/stickers/x.png]] → HTTP 下载（/images/ 为后端免 token 段，
## 与主窗 <img> 同一 URL 源）→ ImageTexture 进程内缓存 → RichTextLabel 行内混排。
## 贴图未到货/下载失败一律剥占位符只出纯文本——绝不把地址原文摆上屏。
## 缓存与失败记录是静态的：三桌共享，壳重载（重开游戏窗）自然清零。

const H := 20.0   # 行内表情渲染高（对齐主窗 .sticker-inline 的行内观感）

static var _cache: Dictionary = {}    # path -> ImageTexture
static var _failed: Dictionary = {}   # path -> true（下载/解码失败，本壳生命周期不再重试）
static var _re_stk: RegEx = null
static var _re_open: RegEx = null

static func _re() -> RegEx:
	if _re_stk == null:
		_re_stk = RegEx.new()
		_re_stk.compile("\\[\\[stk:([^\\]]+)\\]\\]")
	return _re_stk

## 流式中途的未闭合尾巴（"断了 [[stk:/im"）：与主窗 hideOpenStickerPlaceholder 同口径
static func _strip_open(text: String) -> String:
	if _re_open == null:
		_re_open = RegEx.new()
		_re_open.compile("\\[\\[stk:[^\\]]*$")
	return _re_open.sub(text, "", true)

static func has_sticker(text: String) -> bool:
	return text.contains("[[stk:") and _re().search(text) != null

static func strip(text: String) -> String:
	return _strip_open(_re().sub(text, "", true))

## 切段：{"text": String} / {"img": String(path)}
static func parse(text: String) -> Array:
	var segs: Array = []
	var pos := 0
	for m in _re().search_all(text):
		if m.get_start() > pos:
			segs.append({"text": text.substr(pos, m.get_start() - pos)})
		segs.append({"img": m.get_string(1)})
		pos = m.get_end()
	if pos < text.length():
		segs.append({"text": text.substr(pos)})
	return segs

## 混排后单行尺寸（文本量宽 + 每图 H 等比宽）：供台词条/气泡定 custom_minimum_size
static func measure(text: String, font: Font, size_px: int) -> Vector2:
	text = _strip_open(text)
	var sz := Vector2.ZERO
	var line_h := float(font.get_height(size_px))
	for s in parse(text):
		if s.has("text"):
			var ts := font.get_string_size(s["text"], HORIZONTAL_ALIGNMENT_LEFT, -1, size_px)
			sz.x += ts.x
			line_h = maxf(line_h, ts.y)
		else:
			sz.x += _img_w(_cache.get(s["img"]))
	sz.y = line_h
	return sz

## 富文本构建（UIKit.label 的 RichTextLabel 版）：API 式填充才能吃动态纹理。
## 字体由调用方传入（本类不依赖 UIKit，保 -s 单测无 autoload 可跑）
static func make_rt(size_px: int, color: Color, font: Font, font_bold: Font) -> RichTextLabel:
	var rt := RichTextLabel.new()
	rt.fit_content = true
	rt.scroll_active = false
	rt.selection_enabled = false
	rt.shortcut_keys_enabled = false
	rt.mouse_filter = Control.MOUSE_FILTER_IGNORE
	rt.add_theme_font_override("normal_font", font)
	rt.add_theme_font_override("bold_font", font_bold)
	rt.add_theme_font_size_override("normal_font_size", size_px)
	rt.add_theme_font_size_override("bold_font_size", size_px)
	rt.add_theme_color_override("default_color", color)
	return rt

## 填充：文本段 add_text、图段 add_image；未到货的图先剥，到货/失败后整条重排
## （重排时命中缓存同步上屏、失败记录剥除，顺序由重排保证正确）
## wrap_width：<0 = 老口径（把 measure 整段不换行宽写进 custom_minimum_size，仅适合窄短句）；
## ≥0 = 交给容器/调用方定宽（0 表示不定宽只换行，210 这类值是上限），行内贴图到货重排后
## 仍保持同一宽度策略——否则重排一次就把 min 宽撑成整段不换行宽（战报行撑爆中栏/气泡变白框）。
static func feed(rt: RichTextLabel, text: String, base: String,
		font: Font, size_px: int, wrap_width := -1.0) -> void:
	text = _strip_open(text)
	rt.clear()
	for s in parse(text):
		if s.has("text"):
			rt.add_text(s["text"])
		else:
			var p: String = s["img"]
			var tex: ImageTexture = _cache.get(p)
			if tex != null:
				rt.add_image(tex, int(_img_w(tex)), int(H))
			elif not _failed.has(p):
				_fetch(p, base, rt, func() -> void:
					feed(rt, text, base, font, size_px, wrap_width))
	_apply_min(rt, text, font, size_px, wrap_width)

## 带色粗体前缀（"她："/"我："，对齐 m3 战报行 bbcode 样式）+ 段填充
static func feed_prefixed(rt: RichTextLabel, prefix: String, prefix_col: Color,
		text: String, base: String, font: Font, size_px: int, wrap_width := -1.0) -> void:
	text = _strip_open(text)
	rt.clear()
	rt.push_color(prefix_col)
	rt.push_bold()
	rt.add_text(prefix)
	rt.pop()
	rt.pop()
	for s in parse(text):
		if s.has("text"):
			rt.add_text(s["text"])
		else:
			var p: String = s["img"]
			var tex: ImageTexture = _cache.get(p)
			if tex != null:
				rt.add_image(tex, int(_img_w(tex)), int(H))
			elif not _failed.has(p):
				_fetch(p, base, rt, func() -> void:
					feed_prefixed(rt, prefix, prefix_col, text, base, font, size_px, wrap_width))
	_apply_min(rt, text, font, size_px, wrap_width)

## 最小宽策略：wrap_width≥0 时按「剥掉占位符后的自然宽」封顶（0 = 不定宽），并开自动换行。
## 高度也显式给：fit_content 的高取自当前宽度，气泡在窄堆栈里成形、随后被 210 上限放宽，
## 别指望它跟这次变宽重排——给个按最终宽度算的高度兜底，避免末段被旧高度截掉。
## rows 走 wrap_width=0：宽度由 556 容器从头给定、不变量化，高度仍交给 fit_content。
static func _apply_min(rt: RichTextLabel, text: String, font: Font, size_px: int,
		wrap_width: float) -> void:
	if wrap_width < 0.0:
		rt.custom_minimum_size = measure(text, font, size_px)
		return
	rt.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	text = strip(text)
	var natural := measure(text, font, size_px)
	var w := 0.0 if wrap_width == 0.0 else minf(natural.x, wrap_width)
	var h := natural.y
	if w > 0.0:
		h = maxf(h, font.get_multiline_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, w, size_px).y)
	rt.custom_minimum_size = Vector2(w, h)

static func _img_w(tex: Texture2D) -> float:
	if tex == null or tex.get_height() <= 0:
		return H
	return H * float(tex.get_width()) / float(tex.get_height())

# 贴图取回：解码链与 avatar_view/_fetch 同款（png/jpg/webp，8s 超时，失败静默）。
# 请求挂树根而非 rt：调用点普遍先 feed 后进树（气泡构建序），rt 不在树时挂它的树也拿不到。
# refeed：到货/失败后的整条重排回调（由 feed/feed_prefixed 各自闭包，保住前缀与宽度策略）
static func _fetch(path: String, base: String, rt: RichTextLabel, refeed: Callable) -> void:
	if base.is_empty() or _cache.has(path) or _failed.has(path):
		return
	var tree := rt.get_tree()
	if tree == null:
		tree = Engine.get_main_loop() as SceneTree
	if tree == null:
		return
	var http := HTTPRequest.new()
	http.timeout = 8.0
	await tree.process_frame   # 帧首进树（root 忙装配期不能直接 add_child）
	tree.root.add_child(http)
	if http.request(base + path) != OK:
		http.queue_free()
		return
	var res: Array = await http.request_completed
	if is_instance_valid(http):
		http.queue_free()
	if int(res[0]) != HTTPRequest.RESULT_SUCCESS or int(res[1]) != 200:
		_failed[path] = true
	else:
		var body: PackedByteArray = res[3]
		var img := Image.new()
		if img.load_png_from_buffer(body) != OK \
				and img.load_jpg_from_buffer(body) != OK \
				and img.load_webp_from_buffer(body) != OK:
			_failed[path] = true
		else:
			_cache[path] = ImageTexture.create_from_image(img)
	if is_instance_valid(rt) and refeed.is_valid():
		refeed.call()
