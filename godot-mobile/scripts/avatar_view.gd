class_name AvatarView
extends Control
## 头像（批二v2步3b 动态化）：默认仍是项目自绘 SVG（assets/match3/avatar-her/me.svg，
## 与旧 DOM 渲染器同素材）兜底；权威来源=主窗同款后端解析链——
##   persona 卡（WS get_persona 应答/广播，net.gd persona_received）
##   → GET {http_base}/avatar/her（media.py _avatar_path → FileResponse；
##     /avatar 免 token）。她侧探测按 persona.avatar 门控、我侧按 settings 的
##     character.user_avatar 门控（chat.js 同款）——未配置不发请求；配置了但文件
##     缺失/超时 → 404 或失败 → 保留内置默认图，不白屏不崩。kind: "her" | "me"。
## 换头像：persona 广播到达即换纹理（?v=时间戳绕缓存）；广播被主窗连接抢走时
## （ws.py 单 _current_ws），下次壳重载生效——与 theme 的重载局限同款。
## 环：3px 实环 + 外圈半透明（IdCard 内嵌用法 ring=false）。

const TEX := {
	"her": "res://assets/match3/avatar-her.svg",
	"me": "res://assets/match3/avatar-me.svg",
}
const DEFAULT_NAME := "她"   # persona 未取到时的中性兜底（步3b 前的占位名已清除）

## web 端直接采样 SVG 压缩纹理会渲染成白块：运行时解码成 ImageTexture 并缓存
static var _cache := {}
## 后端动态图缓存：kind -> Texture2D（取到才覆写；persona 清空头像时移除回默认）
static var _dyn_tex := {}
## persona 下发的真名（空=未取到，展示层用 DEFAULT_NAME；主窗 applyPersona 同源）
static var persona_name := ""
## 取图基址（boot 时由 main.gd 传入 Net.http_base；空=未启动取图）
static var _base := ""

var kind := "her"
var ring := true


func _init(kind_: String, px := 86.0, ring_ := true) -> void:
	kind = kind_
	ring = ring_
	custom_minimum_size = Vector2(px, px)
	size = Vector2(px, px)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_to_group("avatar_view")   # 动态图到达后经 refresh_all 全员重绘


func _draw() -> void:
	var u := size.x / 86.0
	var c := Vector2(43, 43) * u
	var tex: Texture2D = _dyn_tex.get(kind)
	if tex == null:
		tex = _cache.get(kind)
		if tex == null:
			var src: Texture2D = load(TEX.get(kind, TEX["her"]))
			if src != null:
				var img: Image = src.get_image()
				if img != null:
					img.convert(Image.FORMAT_RGBA8)
					tex = ImageTexture.create_from_image(img)
			_cache[kind] = tex
	if tex != null:
		# 素材 96×96 视框，居中绘制（留 5px 给环）
		var s := size.x - 10.0 * u
		draw_texture_rect(tex, Rect2(Vector2(5, 5) * u, Vector2(s, s)), false)
	if ring:
		var fac: Color = UIKit.COL_HER if kind == "her" else UIKit.COL_ME
		draw_arc(c, 44.5 * u, 0, TAU, 48, fac, 3.0 * u)
		draw_arc(c, 47.0 * u, 0, TAU, 48, Color(fac, 0.25), 2.0 * u)


## 展示名：persona 真名优先，取不到兜底"她"（大厅/三桌 ID 卡共用）
static func display_name() -> String:
	return persona_name if persona_name != "" else DEFAULT_NAME


## 进壳即记下取图基址（main.gd _ready 调一次）。探测由配置门控（chat.js 同款）：
## persona 应答带 avatar 才探她侧、settings 的 character.user_avatar 非空才探我侧
## ——未配置时不发请求，不产生 404 噪音（文件被删的 404 仍走兜底默认图）
static func boot(http_base: String) -> void:
	if http_base == "" or _base != "":
		return
	_base = http_base


## JSON 值安全转字符串：null/非字符串 → ""。注意 GDScript 的 or 返回 bool
## （实测 str(null or "")=="false"、str(真值 or "")=="true"），禁用 str(x or "") 惯用法
static func _jstr(v: Variant) -> String:
	return v if v is String else ""


## persona 卡应用（net.gd persona_received → main.gd 转发）：真名 + 她侧头像刷新
static func apply_persona(card: Dictionary) -> void:
	persona_name = _jstr(card.get("name")).strip_edges()
	if _base != "":
		var av := _jstr(card.get("avatar")).strip_edges()
		if av != "":
			# ?v= 时间戳与主窗 chat.js 同款：换图后绕过 HTTP 缓存
			_fetch("her", "%s/avatar/her?v=%d" % [_base, Time.get_ticks_msec()])
		else:
			_dyn_tex.erase("her")   # 显式清空：回内置默认图
	refresh_all()


## settings 卡应用（net.gd settings_received → main.gd 转发）：我侧头像门控探测
static func apply_settings(card: Dictionary) -> void:
	var ch: Dictionary = card.get("character") if card.get("character") is Dictionary \
			else {}
	if _base == "":
		return
	if _jstr(ch.get("user_avatar")).strip_edges() != "":
		_fetch("me", "%s/avatar/me?v=%d" % [_base, Time.get_ticks_msec()])
	else:
		_dyn_tex.erase("me")   # 未配置：保持内置默认图


## 全员重绘（头像纹理/名字变化后调用；实例经组收集，免静态持有引用泄漏）
static func refresh_all() -> void:
	var tree := Engine.get_main_loop() as SceneTree
	if tree == null:
		return
	for n in tree.get_nodes_in_group("avatar_view"):
		(n as Control).queue_redraw()


## 取图：HTTPRequest 下载 → Image 解码（png/jpg/webp，与 set_avatar 落盘格式对齐）
## → ImageTexture。超时/非 200（404=未配置/文件缺失）/解不了（如 gif）→ 什么都不
## 改，界面继续显示默认图（不白屏不崩）。后台异步，绝不阻塞 WS/动作路径。
static func _fetch(kind: String, url: String) -> void:
	var tree := Engine.get_main_loop() as SceneTree
	if tree == null:
		return
	var http := HTTPRequest.new()
	http.timeout = 8.0
	# boot 由 main._ready 触发：此刻 root 还在装配子节点，直接 add_child 会被拒
	# （parent busy）→ 挂 deferred，等一帧进树后再发请求
	tree.root.add_child.call_deferred(http)
	await tree.process_frame
	if not is_instance_valid(http) or http.request(url) != OK:
		if is_instance_valid(http):
			http.queue_free()
		return
	var res: Array = await http.request_completed   # [result, response_code, headers, body]
	http.queue_free()
	if int(res[0]) != HTTPRequest.RESULT_SUCCESS or int(res[1]) != 200:
		return
	var body: PackedByteArray = res[3]
	var img := Image.new()
	if img.load_png_from_buffer(body) != OK \
			and img.load_jpg_from_buffer(body) != OK \
			and img.load_webp_from_buffer(body) != OK:
		return
	_dyn_tex[kind] = ImageTexture.create_from_image(img)
	refresh_all()
