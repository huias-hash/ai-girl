class_name UIKit
extends Object
## 视觉稿共享素材库（批二换肤：定稿视觉稿《暖木牌桌A》需求/视觉稿/游戏UI_20260923/final）：
## 颜色 / 字体 / StyleBox / 矢量绘制助手。设计基准 1440×900（project 视口即此尺寸）。
## 色板全部来自 ThemeTokens（三主题 + 主色双套，数值逐字照 mockup.css §1/§2）；
## main.gd 启动时 ThemeTokens.apply(...) → retoken() 同步进下列静态变量，
## 组件/场景只在运行时取色（所以同一份导出产物带三主题）。

# ---- 色板（static var：retoken() 按 ThemeTokens.t 刷新；初值 = light 主题）----
static var COL_NIGHT := Color("f5f5f7")     # 画板底 --bg（历史名保留防四场景 diff 噪声）
static var COL_BG := Color("f5f5f7")        # --bg 正名（与 COL_NIGHT 同值；壳页底用这个）
static var COL_PANEL := Color("ffffff")     # 面板 --surface
static var COL_SURFACE_HOVER := Color("f7f7f9")
static var COL_SURFACE_2 := Color("f2f2f7")  # 次级填充（气泡/代码块/表头）
static var COL_BG_SUNKEN := Color("ececee")
static var COL_BORDER := Color(0, 0, 0, 0.10)
static var COL_BORDER_STRONG := Color("c6c6c8")
static var COL_SEPARATOR := Color(0, 0, 0, 0.10)
static var COL_SEPARATOR_OPAQUE := Color("c6c6c8")  # --separator-opaque（不透明分隔/外框，light 板面描边用）
static var COL_FILL_1 := Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.20)
static var COL_FILL_2 := Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.16)
static var COL_FILL_3 := Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.12)
static var COL_FILL_4 := Color(116.0 / 255.0, 116.0 / 255.0, 128.0 / 255.0, 0.08)
static var COL_SCRIM := Color(0, 0, 0, 0.46)  # 毡面文字容器衬底（白字 ≥4.5:1）
static var COL_FOCUS_RING := Color(232.0 / 255.0, 116.0 / 255.0, 106.0 / 255.0, 0.40)
static var COL_MAT_TOOLBAR := Color(236.0 / 255.0, 236.0 / 255.0, 236.0 / 255.0, 0.80)
static var COL_MAT_POPOVER := Color(246.0 / 255.0, 246.0 / 255.0, 246.0 / 255.0, 0.82)
static var COL_MAT_SHEET := Color(250.0 / 255.0, 250.0 / 255.0, 250.0 / 255.0, 0.92)
static var COL_FELT_HI := Color("9dbaa8")   # 毛毡三层 --felt-inner/mid/outer
static var COL_FELT := Color("7e9e8b")
static var COL_FELT_LO := Color("64836f")
static var COL_FELT_RIM := Color("b9a78f")  # --felt-rim 毡缘（token 保留）
static var COL_FELT_SHADE := Color(22.0 / 255.0, 46.0 / 255.0, 34.0 / 255.0, 0.42)  # --felt-shade
static var COL_WOOD_HI := Color("a98b68")   # 木沿 --wood-hi/mid/lo/edge
static var COL_WOOD_MID := Color("8f7250")
static var COL_WOOD_LO := Color("74593b")
static var COL_WOOD_EDGE := Color(52.0 / 255.0, 37.0 / 255.0, 22.0 / 255.0, 0.65)
static var COL_STITCH := Color(1, 1, 1, 0.38)      # --stitch 缝线（跑道桌沿/毡上胶囊边）
static var COL_SEG_EMPTY := Color(0, 0, 0, 0.16)   # --seg-empty 分段血条空段
static var COL_PRIZE := Color("e2b94e")     # --gold 奖励金/金字招牌
static var COL_PRIZE_DEEP := Color("b98f2c")  # --gold-deep（描边）
static var COL_GOLD_INK := Color("3a2a10")  # 金底深字（收编散落硬编码）
# ---- 消除宝石（§7.5 语义色；retoken 按 ThemeTokens.t 刷新）----
static var COL_GEM_ATK := Color("ff3b30")
static var COL_GEM_HEAL := Color("34c759")
static var COL_GEM_SHIELD := Color("007aff")
static var COL_GEM_ENERGY := Color("ffcc00")
static var COL_GEM_WILD := Color("ffffff")
static var COL_GEM_CURSE := Color("af52de")
static var COL_GEM_ORANGE := Color("ff9500")
static var COL_GEM_DARKRED := Color("d70015")
# ---- 弹珠板面（§7.6；light 板面底 #1C1C1E，dark/dusk 深观感）----
static var COL_BOARD_METAL_HI := Color("c9ced8")
static var COL_BOARD_METAL_LO := Color("78808f")
static var COL_BOARD_METAL_EDGE := Color("565c68")
static var COL_BOARD_FRAME := Color("3a3444")
static var COL_BOARD_CORNER := Color("99a2b2")
static var COL_BOARD_BG := Color("1c1c1e")
static var COL_BOARD_DEEP := Color("161618")
static var COL_BOARD_POISON_HI := Color("7fbf5a")
static var COL_BOARD_POISON_LO := Color("3e7a2e")
static var COL_BOARD_VOID_HI := Color("6a4a8c")
static var COL_BOARD_VOID_MID := Color("4a2a66")
static var COL_BOARD_SLING_HI := Color("e8704c")
static var COL_BOARD_SLING_LO := Color("b03a28")
static var COL_BOARD_TRAIL := Color("e05ab8")
static var COL_BOARD_SLOT_HI := Color("3a3448")
static var COL_BOARD_SLOT_LO := Color("241f30")
# ---- 卡牌战斗（§7.4；attack 统一 #E05A5B）----
static var COL_CARD_ATTACK := Color("e05a5b")
static var COL_CARD_BLOCK := Color("007aff")
static var COL_CARD_SHIELD := Color("007aff")
static var COL_CARD_HEAL := Color("34c759")
static var COL_CARD_FUSION := Color("f5c64f")
static var COL_CARD_DISRUPT := Color("ffcc00")
static var COL_CARD_SKILL := Color("f5c64f")
static var COL_CARD_WHEEL := Color("af52de")
static var COL_CARD_DESPERATE := Color("ff9500")
static var COL_CARD_LIGHT := Color("e05a5b")
static var COL_CARD_HEAVY := Color("c93148")
static var COL_CARD_KIND_SHIELD := Color("5b9be0")
static var COL_CARD_KIND_HEAL := Color("5fbf7a")
static var COL_CARD_KIND_DISRUPT := Color("e8b93f")
# ---- 钓鱼场景（§7.7 湖面/浮漂/鱼影/竿影）----
static var COL_FISH_WATER_TOP := Color("2e5a52")
static var COL_FISH_WATER_MID := Color("1c3a3c")
static var COL_FISH_WATER_BOT := Color("0e2226")
static var COL_FISH_FLOAT_LEG := Color("3a3430")
static var COL_FISH_FLOAT_BODY := Color("f6f3ee")
static var COL_FISH_SHADOW := Color(0.03, 0.08, 0.07, 1.0)
static var COL_FISH_ROD_HER := Color(0.08, 0.06, 0.05, 0.50)
static var COL_FISH_ROD_ME := Color(0.92, 0.94, 0.92, 0.45)
static var COL_CARD_FACE := Color.WHITE     # 实体牌白面（三主题恒定）
static var COL_RED := Color("c4453c")       # --card-red 红花色 ♥♦（恒定）
static var COL_INK := Color("33302d")       # --card-ink 黑花色 ♠♣ / 牌面墨线（恒定）
static var COL_HER := Color("e8746a")       # 她 · 装饰档 --accent
static var COL_HER_SOLID := Color("c94a40")  # 她 · 实底档（白字 4.6:1）
static var COL_HER_PRESSED := Color("a63b33")
static var COL_ON_HER := Color("ffffff")    # 实底上的文字
static var COL_ACCENT_HOVER := Color("d95f55")
static var COL_ACCENT_SOFT := Color("fdeee9")
static var COL_ME := Color("0060df")        # 我 · --info（承载文字档）
static var COL_ME_FILL := Color("007aff")   # 我 · --info-fill（装饰档）
static var COL_INFO_SOFT := Color("e6f0fd")
static var COL_GOLD := Color("b25000")      # 金币系 · --warning（承载文字档）
static var COL_GOLD_DEEP := Color("a06f15") # warning 深一档（描边）
static var COL_WARNING_SOFT := Color("fdf1e0")
static var COL_SUCCESS_SOFT := Color("e8f6ec")
static var COL_DANGER := Color("d70015")    # --danger（承载文字档）
static var COL_DANGER_FILL := Color("ff3b30")  # --danger-fill（装饰档）
static var COL_DANGER_SOFT := Color("fdeaea")
static var COL_FX_GOLD := Color("f5c64f")   # --fx-gold（能量 pip 点亮色）
static var COL_WIN := Color("1f7a34")       # --success（承载文字档）
static var COL_WIN_FILL := Color("34c759")  # --success-fill（装饰档）
static var COL_LOSE := Color("d70015")      # --danger
static var COL_PUSH := Color("0060df")      # 平局 · --info
static var COL_TEXT := Color("1d1d1f")
static var COL_TEXT_2 := Color(60.0 / 255.0, 60.0 / 255.0, 67.0 / 255.0, 0.72)
static var COL_TEXT_3 := Color("6e6e73")    # 5.1:1（原 #a39e99 仅 2.6:1）
static var COL_TEXT_4 := Color(60.0 / 255.0, 60.0 / 255.0, 67.0 / 255.0, 0.38)  # 仅装饰/禁用

static var _font: Font
static var _font_medium: Font
static var _font_bold: Font
static var _num_font: Font      # 数字子集（tnum 常开），见 num_font()
static var _noise: NoiseTexture2D


## 主题落地：把 ThemeTokens.t 逐项刷进上面的静态变量（main.gd _ready 调用一次）。
static func retoken() -> void:
	var d: Dictionary = ThemeTokens.t
	COL_NIGHT = d["bg"]
	COL_BG = d["bg"]
	COL_PANEL = d["surface"]
	COL_SURFACE_HOVER = d["surface_hover"]
	COL_SURFACE_2 = d["surface_2"]
	COL_BG_SUNKEN = d["bg_sunken"]
	COL_BORDER = d["border"]
	COL_BORDER_STRONG = d["border_strong"]
	COL_SEPARATOR = d["separator"]
	COL_SEPARATOR_OPAQUE = d["separator_opaque"]
	COL_FILL_1 = d["fill_1"]
	COL_FILL_2 = d["fill_2"]
	COL_FILL_3 = d["fill_3"]
	COL_FILL_4 = d["fill_4"]
	COL_SCRIM = d["scrim"]
	COL_FOCUS_RING = d["focus_ring"]
	COL_MAT_TOOLBAR = d["mat_toolbar"]
	COL_MAT_POPOVER = d["mat_popover"]
	COL_MAT_SHEET = d["mat_sheet"]
	COL_FELT_HI = d["felt_inner"]
	COL_FELT = d["felt_mid"]
	COL_FELT_LO = d["felt_outer"]
	COL_FELT_RIM = d["felt_rim"]
	COL_FELT_SHADE = d["felt_shade"]
	COL_WOOD_HI = d["wood_hi"]
	COL_WOOD_MID = d["wood_mid"]
	COL_WOOD_LO = d["wood_lo"]
	COL_WOOD_EDGE = d["wood_edge"]
	COL_STITCH = d["stitch"]
	COL_SEG_EMPTY = d["seg_empty"]
	COL_PRIZE = d["gold"]
	COL_PRIZE_DEEP = d["gold_deep"]
	COL_GOLD_INK = d["gold_ink"]
	COL_HER = d["accent"]
	COL_HER_SOLID = d["accent_solid"]
	COL_HER_PRESSED = d["accent_pressed"]
	COL_ON_HER = d["on_primary"]
	COL_ACCENT_HOVER = d["accent_hover"]
	COL_ACCENT_SOFT = d["accent_soft"]
	COL_ME = d["info"]
	COL_ME_FILL = d["info_fill"]
	COL_INFO_SOFT = d["info_soft"]
	COL_GOLD = d["warning"]
	COL_GOLD_DEEP = d["warning"]
	COL_WARNING_SOFT = d["warning_soft"]
	COL_SUCCESS_SOFT = d["success_soft"]
	COL_DANGER = d["danger"]
	COL_DANGER_FILL = d["danger_fill"]
	COL_DANGER_SOFT = d["danger_soft"]
	COL_FX_GOLD = d["fx_gold"]
	COL_WIN = d["success"]
	COL_WIN_FILL = d["success_fill"]
	COL_LOSE = d["danger"]
	COL_PUSH = d["info"]
	COL_TEXT = d["text"]
	COL_TEXT_2 = d["text_2"]
	COL_TEXT_3 = d["text_3"]
	COL_TEXT_4 = d["text_4"]
	# 消除宝石
	COL_GEM_ATK = d["gem_atk"]
	COL_GEM_HEAL = d["gem_heal"]
	COL_GEM_SHIELD = d["gem_shield"]
	COL_GEM_ENERGY = d["gem_energy"]
	COL_GEM_WILD = d["gem_wild"]
	COL_GEM_CURSE = d["gem_curse"]
	COL_GEM_ORANGE = d["gem_orange"]
	COL_GEM_DARKRED = d["gem_darkred"]
	# 弹珠板面
	COL_BOARD_METAL_HI = d["board_metal_hi"]
	COL_BOARD_METAL_LO = d["board_metal_lo"]
	COL_BOARD_METAL_EDGE = d["board_metal_edge"]
	COL_BOARD_FRAME = d["board_frame"]
	COL_BOARD_CORNER = d["board_corner"]
	COL_BOARD_BG = d["board_bg"]
	COL_BOARD_DEEP = d["board_deep"]
	COL_BOARD_POISON_HI = d["board_poison_hi"]
	COL_BOARD_POISON_LO = d["board_poison_lo"]
	COL_BOARD_VOID_HI = d["board_void_hi"]
	COL_BOARD_VOID_MID = d["board_void_mid"]
	COL_BOARD_SLING_HI = d["board_sling_hi"]
	COL_BOARD_SLING_LO = d["board_sling_lo"]
	COL_BOARD_TRAIL = d["board_trail"]
	COL_BOARD_SLOT_HI = d["board_slot_hi"]
	COL_BOARD_SLOT_LO = d["board_slot_lo"]
	# 卡牌战斗
	COL_CARD_ATTACK = d["card_attack"]
	COL_CARD_BLOCK = d["card_block"]
	COL_CARD_SHIELD = d["card_shield"]
	COL_CARD_HEAL = d["card_heal"]
	COL_CARD_FUSION = d["card_fusion"]
	COL_CARD_DISRUPT = d["card_disrupt"]
	COL_CARD_SKILL = d["card_skill"]
	COL_CARD_WHEEL = d["card_wheel"]
	COL_CARD_DESPERATE = d["card_desperate"]
	COL_CARD_LIGHT = d["card_light"]
	COL_CARD_HEAVY = d["card_heavy"]
	COL_CARD_KIND_SHIELD = d["card_kind_shield"]
	COL_CARD_KIND_HEAL = d["card_kind_heal"]
	COL_CARD_KIND_DISRUPT = d["card_kind_disrupt"]
	# 钓鱼场景
	COL_FISH_WATER_TOP = d["fish_water_top"]
	COL_FISH_WATER_MID = d["fish_water_mid"]
	COL_FISH_WATER_BOT = d["fish_water_bot"]
	COL_FISH_FLOAT_LEG = d["fish_float_leg"]
	COL_FISH_FLOAT_BODY = d["fish_float_body"]
	COL_FISH_SHADOW = d["fish_shadow"]
	COL_FISH_ROD_HER = d["fish_rod_her"]
	COL_FISH_ROD_ME = d["fish_rod_me"]



## 稿 --noise：SVG fractalNoise 140×140 平铺噪点 → Godot 侧无缝 Perlin 近似。
## 组件以低 alpha 叠在木面/毡面做材质颗粒（_draw 里 draw_texture 复用同一纹理）。
static func noise_tex() -> Texture2D:
	if _noise == null:
		var n := FastNoiseLite.new()
		n.noise_type = FastNoiseLite.TYPE_PERLIN
		n.fractal_octaves = 2
		n.frequency = 0.85   # 稿 baseFrequency 0.85
		var t := NoiseTexture2D.new()
		t.noise = n
		t.seamless = true
		t.width = 140
		t.height = 140
		_noise = t
	return _noise


# ---- 稿通用 StyleBox -------------------------------------------------------
## 面板：surface 底 + border 边 + 圆角；on_felt → 边换白 .35
static func panel_sb(on_felt := false, radius := 12) -> StyleBoxFlat:
	return flat(COL_PANEL, Color(1, 1, 1, 0.35) if on_felt else COL_BORDER, radius, 1)


## 毡上文字容器（改版新增）：scrim 深色衬底 + 白 .18 边，白字 ≥4.5:1。
## 改版前毡面 12px 白字 alpha .82~.88 直接压 felt_mid，仅 4.3:1 勉强；
## 统一走本函数后不依赖毡色明度。返回 StyleBoxFlat，调用方自建 Panel/PanelContainer。
static func scrim_sb(radius := 999, border_w := 1) -> StyleBoxFlat:
	return flat(COL_SCRIM, Color(1, 1, 1, 0.18), radius, border_w)


## 毡面胶囊（改版：白 .14 面 → scrim 深衬底，白字可读）
static func pill_on_felt_sb() -> StyleBoxFlat:
	return scrim_sb(999, 1)


## 顶栏（2026-12-05 HIG 改版：h=48 统一，材质 mat_toolbar 底 + 1px separator 下边，
## 左右 padding 16，gap 8）。改版前：surface 实底 + border 边、gap 10、弹珠 44 高。
## 返回 [Panel, HBox]：调用方把 Panel 摆到 layout "topbar" 块，再往 HBox 尾部
## 追加各桌自有的功能钮（玩法/记录/放弃/离桌）。
static func topbar(title: String, icon: Control = null) -> Array:
	var top := Panel.new()
	var sb := flat(COL_MAT_TOOLBAR, COL_SEPARATOR, 0, 1)
	sb.border_width_left = 0
	sb.border_width_right = 0
	sb.border_width_top = 0
	top.add_theme_stylebox_override("panel", sb)
	var row := HBoxContainer.new()
	top.add_child(row)
	row.set_anchors_preset(Control.PRESET_FULL_RECT)
	row.offset_left = 16
	row.offset_right = -16
	row.add_theme_constant_override("separation", 8)
	if icon != null:
		row.add_child(icon)
	row.add_child(label(title, 15, COL_TEXT, true))
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(sp)
	return [top, row]


## 金币胶囊（改版：h28 统一，warning_soft 底 + warning 32% 边 + warning 字）。
## 返回 [PanelContainer, Label]，调用方持有 Label 刷余额。
static func coin_pill() -> Array:
	var p := PanelContainer.new()
	var sb := flat(COL_WARNING_SOFT, Color(COL_GOLD, 0.32), 999, 1)
	sb.content_margin_left = 10
	sb.content_margin_right = 14
	sb.content_margin_top = 5
	sb.content_margin_bottom = 5
	p.add_theme_stylebox_override("panel", sb)
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 6)
	p.add_child(row)
	row.add_child(GameIcon.new("coin", 15))
	var l := label("--", 13, COL_GOLD, true)
	l.add_theme_font_override("font", num_font())   # 余额是纯数字：等宽数字，跳动不抖
	row.add_child(l)
	return [p, l]


## Esc 关闭浮层辅助（2026-12-05 HIG 改版新增）。
## 各桌在 _unhandled_input 首行调用：if UIKit.esc_close(event, [records_drawer]): return
## 返回 true = 已消费（调用方应 set_input_as_handled）。
## 只关 visible 的浮层；没有可见浮层时返回 false（Esc 不做别的，留给未来"返回大厅"）。
static func esc_close(event: InputEvent, layers: Array) -> bool:
	if not (event.is_action_pressed("ui_escape_shell")
			or event.is_action_pressed("ui_cancel")):
		return false
	for l in layers:
		if l != null and is_instance_valid(l) and (l as CanvasItem).visible:
			(l as CanvasItem).visible = false
			return true
	return false


# ---- 视觉稿布局誊抄 ------------------------------------------------------
## 布局常量由 tools/mockup_rects.js + tools/rects_to_gd.py 从定稿视觉稿自动提取
## （scripts/layout/<场景>_layout.gd）。场景代码只准引用常量键，禁止手写坐标——
## 这是"效果图很好、实现总偏移"的流程解：几何=视觉稿提取，不靠目测。
static func rect(spec: Dictionary, key: String) -> Rect2:
	var v: Array = spec.get(key, [0, 0, 0, 0])
	return Rect2(Vector2(float(v[0]), float(v[1])), Vector2(float(v[2]), float(v[3])))

## 把控件放到视觉稿语义块位置（position+size 一步到位），返回控件便于链式
static func place(ctrl: Control, spec: Dictionary, key: String) -> Control:
	var r := rect(spec, key)
	ctrl.position = r.position
	ctrl.size = r.size
	return ctrl


## 语义块矩形换算到指定父块本地坐标（父块自己也由同一 spec 摆放）。
## 牌桌子件挂在 FeltTable（"table" 块）下时用它换算，保持场景零魔数。
static func rect_in(spec: Dictionary, key: String, origin_key: String) -> Rect2:
	var r := rect(spec, key)
	var o := rect(spec, origin_key)
	return Rect2(r.position - o.position, r.size)


## place 的挂父块内坐标对称件（rect_in + position+size 一步到位）。
## 定稿尺寸件（ID 卡等）挂 FeltTable 下必须双赋值：只锚 position 时 Control
## 尺寸停留 (0,0)，内层 FULL_RECT 容器只撑到内容最小宽（实测 135 < 稿块 236），
## 且按 size.x 定位的卡角火漆徽章落点随之错位出屏（批二v2修复卡2）。
static func place_in(ctrl: Control, spec: Dictionary, key: String,
		origin_key: String) -> Control:
	var r := rect_in(spec, key, origin_key)
	ctrl.position = r.position
	ctrl.size = r.size
	return ctrl


## 顶栏音量控件：按钮点开内联滑条（web 端 Popup 弹层不可靠），无级调节壳音效
## user volume（Sfx.set_user_volume 单一口径，0=静音，不碰 Master 总线）。
## 初始值取 Sfx.master（sfx.gd 启动已按 壳localStorage'game_vol' > ？vol= > 1
## 定标，0..1 刻度）；滑条落点实时生效并写回壳同源 localStorage 'game_vol'
## （0..1，与宿主 DOM 时代同刻度——宿主 window.js 按 0..1 读后 ×100 走 ？vol=）。
## 返回 HBox（按钮 + 滑条），调用方直接 add 进顶栏行。
static func volume_control() -> Control:
	var bar := HBoxContainer.new()
	bar.add_theme_constant_override("separation", 8)
	var btn := LuxButton.new("ghost_dark", "音量", "", "", Vector2(0, 26), 12)
	bar.add_child(btn)
	var slider := HSlider.new()
	slider.min_value = 0.0
	slider.max_value = 100.0
	slider.step = 1.0
	slider.value = roundf(Sfx.master * 100.0)
	slider.custom_minimum_size = Vector2(120, 26)
	slider.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	slider.visible = false
	bar.add_child(slider)
	slider.value_changed.connect(func(val: float) -> void:
		Sfx.set_user_volume(val / 100.0)
		if OS.has_feature("web"):
			JavaScriptBridge.eval(
				"try{localStorage.setItem('game_vol',%f)}catch(e){}" % Sfx.master)
		elif OS.has_feature("android"):
			Sfx.persist_volume())
	btn.pressed.connect(func() -> void:
		slider.visible = not slider.visible)
	return bar


## 主体无衬线：Noto Sans SC 变量字体（wght 100–900；文件内默认实例已置 400）。
static func font() -> Font:
	if _font == null:
		_font = load("res://fonts/NotoSansCJKsc-Regular.otf")
	return _font


## 字重变体：Godot 4.7.2 实测 `variation_opentype` 的轴键必须传整数 tag
## （TextServer.name_to_tag("wght")）；传字符串名 "wght" 会被静默忽略、轴不生效
## （探针像素比对：400/600/700 墨水量 5573 / 7601 / 8102，单调变粗实证）。
static func _sans_variation(wght: int) -> Font:
	var fv := FontVariation.new()
	fv.base_font = font()
	var ts := TextServerManager.get_primary_interface()
	var wght_tag: int = ts.name_to_tag("wght")
	fv.variation_opentype = {wght_tag: wght}
	return fv


## 中字重（500）：规范 §2.3 档位之一，供次级强调标题使用。
static func font_medium() -> Font:
	if _font_medium == null:
		_font_medium = _sans_variation(500)
	return _font_medium


## 强调字重（600 SemiBold）：规范 §2.3 禁用 700（中文过重），最高 600。
## 旧版 variation_embolden 0.7 伪描边加粗已废弃，改为变量字体真字重轴。
static func font_bold() -> Font:
	if _font_bold == null:
		_font_bold = _sans_variation(600)
	return _font_bold


## 数字专用等宽字体（2026-12-06 收尾批）：`fonts/NotoSansNum.ttf` = Noto Sans 拉丁子集
## （仅 0-9 . , + - % 与空格，8KB，OFL），保留 tnum/lnum 并在下面默认开启。
## 子集缺中文字形（如 "押注 --"/"◆ --"），故挂 `fallbacks=[font()]` 回落到 CJK 主字体，
## 保证任何混排文案都不出豆腐块。
## 只给**金额/分数/计数类** Label 与数值绘制用；正文文案仍走 font()/font_bold()。
## 牌面 rank 用衬线 `NotoSerif-Rank.ttf`（见 card_view.gd），不走这里。
static func num_font() -> Font:
	if _num_font == null:
		var base: Font = load("res://fonts/NotoSansNum.ttf")
		if base == null:
			return font()
		var fv := FontVariation.new()
		fv.base_font = base
		fv.fallbacks = [font()]
		fv.opentype_features = {"tnum": 1, "lnum": 1}
		_num_font = fv
	return _num_font


static func label(text: String, size_px: int, color: Color, bold := false) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_override("font", font_bold() if bold else font())
	l.add_theme_font_size_override("font_size", size_px)
	l.add_theme_color_override("font_color", color)
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return l


static func flat(bg: Color, border := Color.TRANSPARENT, radius := 10, border_w := 1) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = bg
	if border.a > 0.0:
		sb.border_color = border
		sb.set_border_width_all(border_w)
	sb.set_corner_radius_all(radius)
	sb.anti_aliasing = true
	return sb


## 圆角胶囊小面板（fachip / 徽标 / 角签）：返回 [PanelContainer, Label]
static func pill(text: String, size_px: int, color: Color, bg: Color, border: Color,
		margins := Vector2(8, 3)) -> Array:
	var p := PanelContainer.new()
	var sb := flat(bg, border, 999, 1)
	sb.content_margin_left = margins.x
	sb.content_margin_right = margins.x
	sb.content_margin_top = margins.y
	sb.content_margin_bottom = margins.y
	p.add_theme_stylebox_override("panel", sb)
	var l := label(text, size_px, color, true)
	p.add_child(l)
	return [p, l]


## 滑条（HSlider）主题（批 3 尾巴）：默认主题是「深色半透明 8px 扁轨 + 白半透明已填段 + 16px 灰圆点」，
## 落在浅色面板上像根灰细条出戏 → 统一换成 UIKit 令牌：
##   · 轨道 = COL_FILL_3 的 6px 胶囊（content_margin 3/3 → StyleBoxFlat 最小高 6）；已填段 = COL_ME_FILL 同款
##   · 把手 = 24px 白芯（COL_PANEL）+ 2px 蓝环（COL_ME_FILL）圆形，运行时画 ImageTexture（不引外部素材）
## 只改该实例的主题覆盖，不碰 ThemeDB/全局主题。
static func theme_slider(s: HSlider, knob_d := 24) -> void:
	if s == null:
		return
	var track := flat(COL_FILL_3, Color.TRANSPARENT, 3)
	track.content_margin_top = 3
	track.content_margin_bottom = 3
	var fill := flat(COL_ME_FILL, Color.TRANSPARENT, 3)
	fill.content_margin_top = 3
	fill.content_margin_bottom = 3
	s.add_theme_stylebox_override("slider", track)
	s.add_theme_stylebox_override("grabber_area", fill)
	s.add_theme_stylebox_override("grabber_area_highlight", fill)
	var tex := _slider_knob(knob_d, COL_PANEL, COL_ME_FILL, 2.0)
	s.add_theme_icon_override("grabber", tex)
	s.add_theme_icon_override("grabber_highlight", tex)
	s.add_theme_icon_override("grabber_disabled", tex)
	s.add_theme_constant_override("center_grabber", 1)   # 1 = CENTER（把手垂直居中于细轨）
	s.add_theme_constant_override("grabber_offset", 0)


## 圆形抓手贴图：白芯 + 蓝环 + 四角透明（按半径逐像素抗锯齿）
static func _slider_knob(d: int, core: Color, ring: Color, ring_w: float) -> ImageTexture:
	var c := (d - 1) * 0.5
	var r := d * 0.5 - 1.0
	var img := Image.create(d, d, false, Image.FORMAT_RGBA8)
	for y in d:
		for x in d:
			var dist := Vector2(x - c, y - c).length()
			var a := clampf(r - dist + 0.5, 0.0, 1.0)
			if a <= 0.0:
				img.set_pixel(x, y, Color(0, 0, 0, 0))
				continue
			var col := ring if dist > r - ring_w else core
			col.a *= a
			img.set_pixel(x, y, col)
	return ImageTexture.create_from_image(img)


# ============================================================
# 绘制助手（全部画在传入的 CanvasItem 上）
# ============================================================

## 多段竖直渐变圆角矩形。stops: [[t: float, Color], ...]，t 递增 0→1。
static func draw_gradient_v(ci: CanvasItem, rect: Rect2, stops: Array, radius := 0.0) -> void:
	if stops.is_empty():
		return
	if radius > 0.0:
		ci.draw_style_box(flat(_sample_stops(stops, 0.5), Color.TRANSPARENT, int(radius)), rect)
	var cap := radius
	if rect.size.y < cap * 2.0:
		cap = rect.size.y * 0.5
	var y0 := rect.position.y + cap
	var y1 := rect.end.y - cap
	if y1 > y0:
		var n := 24
		for i in n:
			var f0 := float(i) / float(n)
			var f1 := float(i + 1) / float(n)
			var yy0 := lerpf(y0, y1, f0)
			var yy1 := maxf(lerpf(y0, y1, f1), yy0 + 0.5)
			ci.draw_rect(Rect2(rect.position.x, yy0, rect.size.x, yy1 - yy0),
					_sample_stops(stops, (f0 + f1) * 0.5))
	if cap > 0.0:
		var top_sb := flat(_sample_stops(stops, 0.0), Color.TRANSPARENT, int(radius))
		top_sb.corner_radius_bottom_left = 0
		top_sb.corner_radius_bottom_right = 0
		ci.draw_style_box(top_sb, Rect2(rect.position, Vector2(rect.size.x, cap + 1.0)))
		var bot_sb := flat(_sample_stops(stops, 1.0), Color.TRANSPARENT, int(radius))
		bot_sb.corner_radius_top_left = 0
		bot_sb.corner_radius_top_right = 0
		ci.draw_style_box(bot_sb, Rect2(Vector2(rect.position.x, y1 - 1.0),
				Vector2(rect.size.x, cap + 1.0)))


static func _sample_stops(stops: Array, t: float) -> Color:
	if t <= float(stops[0][0]):
		return stops[0][1]
	for i in range(1, stops.size()):
		if t <= float(stops[i][0]):
			var t0 := float(stops[i - 1][0])
			var t1 := float(stops[i][0])
			var k := (t - t0) / maxf(t1 - t0, 0.0001)
			return (stops[i - 1][1] as Color).lerp(stops[i][1], k)
	return stops[stops.size() - 1][1]


## 径向辉光（星云 / 灯光晕）：同心圆叠 alpha，外淡内浓。
static func draw_radial_glow(ci: CanvasItem, center: Vector2, radius: float, color: Color,
		steps := 22) -> void:
	for i in steps:
		var t := float(i) / float(steps)
		var col := Color(color, color.a * (1.0 - t))
		ci.draw_circle(center, radius * (1.0 - t), col)


## 环形暗角（外缘渐暗）
static func draw_vignette(ci: CanvasItem, center: Vector2, radius: float, color: Color,
		steps := 26) -> void:
	for i in steps:
		var t := (float(i) + 0.5) / float(steps)
		var col := Color(color, color.a * pow(t, 1.7))
		ci.draw_arc(center, radius * t, 0, TAU, 64, col, radius / float(steps) + 2.0)


## 与 rect 求交的斜向条带（呢绒织纹 / 牌背暗纹）
static func draw_diag_bands(ci: CanvasItem, rect: Rect2, spacing: float, width: float,
		angle_rad: float, col: Color) -> void:
	var d := Vector2(cos(angle_rad), sin(angle_rad))
	var nrm := Vector2(-d.y, d.x)
	var half := rect.size.x + rect.size.y
	var k := -half
	while k <= half:
		var base := rect.get_center() + nrm * k
		var tmin := -half
		var tmax := half
		var ok := true
		for axis in 2:
			var da: float = d[axis]
			var ra: float = base[axis]
			var lo: float = rect.position[axis]
			var hi: float = rect.position[axis] + rect.size[axis]
			if absf(da) < 0.0001:
				if ra < lo or ra > hi:
					ok = false
					break
			else:
				var t0 := (lo - ra) / da
				var t1 := (hi - ra) / da
				if t0 > t1:
					var tmp := t0
					t0 = t1
					t1 = tmp
				tmin = maxf(tmin, t0)
				tmax = minf(tmax, t1)
		if ok and tmax > tmin:
			ci.draw_line(base + d * tmin, base + d * tmax, col, width)
		k += spacing


## 沿二次贝塞尔曲线排字（台呢烫金弧形印字）。文字基线落在曲线上，整体水平居中。
static func draw_arc_text(ci: CanvasItem, text: String, p0: Vector2, p1: Vector2, p2: Vector2,
		font_size: int, color: Color, extra_spacing := 4.0, bold := true) -> void:
	var f := font_bold() if bold else font()
	var n := 160
	var pts := PackedVector2Array()
	pts.resize(n + 1)
	var cum := PackedFloat32Array()
	cum.resize(n + 1)
	var total := 0.0
	for i in n + 1:
		var t := float(i) / float(n)
		pts[i] = _quad_bezier(p0, p1, p2, t)
		if i > 0:
			total += pts[i].distance_to(pts[i - 1])
		cum[i] = total
	var cursor := 0.0
	for ch in text:
		var w := f.get_string_size(ch, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x + extra_spacing
		var target := cursor + w * 0.5
		if target >= 0.0 and target <= total:
			var idx := clampi(int(target / total * float(n)), 0, n - 1)
			var a := pts[idx]
			var b := pts[idx + 1]
			ci.draw_set_transform(a, (b - a).angle(), Vector2.ONE)
			ci.draw_string(f, Vector2(-w * 0.5, 0.0), ch, HORIZONTAL_ALIGNMENT_LEFT, -1,
					font_size, color)
		cursor += w
	ci.draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)


static func draw_arc_polyline(ci: CanvasItem, p0: Vector2, p1: Vector2, p2: Vector2,
		color: Color, width: float) -> void:
	var pl := PackedVector2Array()
	for i in 61:
		pl.append(_quad_bezier(p0, p1, p2, float(i) / 60.0))
	ci.draw_polyline(pl, color, width)


static func _quad_bezier(p0: Vector2, p1: Vector2, p2: Vector2, t: float) -> Vector2:
	var s := 1.0 - t
	return p0 * (s * s) + p1 * (2.0 * s * t) + p2 * (t * t)


## 扇形（筹码 conic 条纹用）
static func draw_sector(ci: CanvasItem, c: Vector2, r: float, a0: float, a1: float,
		col: Color) -> void:
	var pts := PackedVector2Array([c])
	var n := 8
	for i in n + 1:
		var a := lerpf(a0, a1, float(i) / float(n))
		pts.append(c + Vector2(cos(a), sin(a)) * r)
	ci.draw_colored_polygon(pts, col)


## 扑克花色矢量形状（红 #E0334F / 夜墨 #2B2444 由调用方传入），画在 c 处、外接 s×s。
static func draw_suit(ci: CanvasItem, suit: String, c: Vector2, s: float, col: Color) -> void:
	var k := s / 64.0
	match suit:
		"♥":
			var o := c - Vector2(32, 32) * k
			ci.draw_circle(o + Vector2(23, 25) * k, 14.6 * k, col)
			ci.draw_circle(o + Vector2(41, 25) * k, 14.6 * k, col)
			ci.draw_colored_polygon(PackedVector2Array([
				o + Vector2(9.4, 29) * k, o + Vector2(32, 57) * k,
				o + Vector2(54.6, 29) * k]), col)
		"♦":
			ci.draw_colored_polygon(PackedVector2Array([
				c + Vector2(0, -27.5) * k, c + Vector2(22, 0) * k,
				c + Vector2(0, 27.5) * k, c + Vector2(-22, 0) * k]), col)
		"♠":
			var o := c - Vector2(32, 32) * k
			ci.draw_circle(o + Vector2(22, 36) * k, 13.6 * k, col)
			ci.draw_circle(o + Vector2(42, 36) * k, 13.6 * k, col)
			ci.draw_colored_polygon(PackedVector2Array([
				o + Vector2(32, 5) * k, o + Vector2(10.5, 39) * k,
				o + Vector2(53.5, 39) * k]), col)
			ci.draw_colored_polygon(PackedVector2Array([
				o + Vector2(29, 39) * k, o + Vector2(35, 39) * k,
				o + Vector2(39.5, 56) * k, o + Vector2(24.5, 56) * k]), col)
		"♣":
			var o := c - Vector2(32, 32) * k
			ci.draw_circle(o + Vector2(32, 18) * k, 11.8 * k, col)
			ci.draw_circle(o + Vector2(18.5, 36) * k, 11.8 * k, col)
			ci.draw_circle(o + Vector2(45.5, 36) * k, 11.8 * k, col)
			ci.draw_colored_polygon(PackedVector2Array([
				o + Vector2(29, 38) * k, o + Vector2(35, 38) * k,
				o + Vector2(40, 56) * k, o + Vector2(24, 56) * k]), col)


static func star_pts(c: Vector2, r: float, inner := 0.42) -> PackedVector2Array:
	var pts := PackedVector2Array()
	for i in 10:
		var ang := -PI / 2.0 + TAU * float(i) / 10.0
		var rr := r if i % 2 == 0 else r * inner
		pts.append(c + Vector2(cos(ang), sin(ang)) * rr)
	return pts


## 金币（顶栏 / 余额行图标）：金身随 --fx-gold 主题微调，轮廓恒深金
static func draw_coin(ci: CanvasItem, c: Vector2, r: float) -> void:
	var g := COL_FX_GOLD
	ci.draw_circle(c, r, g.darkened(0.55))
	ci.draw_circle(c, r * 0.92, g)
	ci.draw_circle(c, r * 0.66, g.darkened(0.18))
	ci.draw_circle(c, r * 0.62, g.lightened(0.12))
	ci.draw_colored_polygon(star_pts(c, r * 0.5), g.lightened(0.45))


## 樱花纹章（牌背中央，她的元素）：金虚线环 + 五瓣樱 + 花蕊
static func draw_sakura(ci: CanvasItem, c: Vector2, size: float) -> void:
	var s := size / 64.0
	# 金色虚线环
	var ring_r := 24.0 * s
	var n := 16
	for i in n:
		var a0 := TAU * float(i) / float(n)
		ci.draw_arc(c, ring_r, a0, a0 + TAU / float(n) * 0.45, 4, Color(1.0, 0.878, 0.588, 0.5), 1.3 * s)
	# 五瓣（样条近似：细长水滴形，右缘下行 → 左缘上行，闭合不交叉）
	var petal := PackedVector2Array()
	var tip := Vector2(0, -19.0 * s)
	var side := 4.8 * s
	var bottom := Vector2(0.5 * side, -0.5 * s)
	for i in 13:
		var t := float(i) / 12.0
		petal.append(_quad_bezier(tip, Vector2(side, -13.0 * s), bottom, t))
	for i in 12:
		var u := float(i + 1) / 12.0
		petal.append(_quad_bezier(bottom, Vector2(-side, -13.0 * s), tip, u))
	for k in 5:
		var a := TAU * float(k) / 5.0
		var pl := PackedVector2Array()
		for pt in petal:
			pl.append(c + pt.rotated(a))
		ci.draw_colored_polygon(pl, Color("f6a9bc"))
		var outline := pl.duplicate()
		outline.append(pl[0])
		ci.draw_polyline(outline, Color(0.588, 0.137, 0.294, 0.45), 1.0 * s)
	# 花蕊
	for k in 5:
		var a := TAU * float(k) / 5.0 + TAU / 10.0
		ci.draw_circle(c + Vector2(cos(a), sin(a)) * 6.5 * s, 1.1 * s, Color("ffe9a8"))
	ci.draw_circle(c, 2.4 * s, Color("ffe9a8"))


# ============================================================
# 纹理助手（径向渐变 TextureRect，配合 clip_contents 做呢绒底 / 光晕 / 暗角）
# ============================================================
static func radial_tex(stops: Array, from: Vector2, to: Vector2, px := 256) -> GradientTexture2D:
	var g := Gradient.new()
	var offs := PackedFloat32Array()
	var cols := PackedColorArray()
	for s in stops:
		offs.append(float(s[0]))
		cols.append(s[1])
	g.offsets = offs
	g.colors = cols
	var t := GradientTexture2D.new()
	t.gradient = g
	t.fill = GradientTexture2D.FILL_RADIAL
	t.fill_from = from
	t.fill_to = to
	t.width = px
	t.height = px
	return t


static func tex_rect(tex: Texture2D) -> TextureRect:
	var tr := TextureRect.new()
	tr.texture = tex
	tr.set_anchors_preset(Control.PRESET_FULL_RECT)
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tr.stretch_mode = TextureRect.STRETCH_SCALE
	tr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return tr
