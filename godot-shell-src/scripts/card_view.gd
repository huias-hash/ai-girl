class_name CardView
extends Control
## 扑克牌视图（批二v2换肤，final-v2 视觉稿 .pcard）：86×122 · 圆角12 · 白面恒定
## · 1px 墨线描边（--card-ink，规范 §7.3）· 厚度落影（0 3px 0 black .16 + shadow-2）
## · 双上角大号点数（rank 22px 衬线 600 + 花色 14px，右下角同款旋转 180°）· 极简中心 pip 42px
## （稿 5c：白底大圆角 + 大号角标 + 极简 pip，01/02/07/09 四方一致）。
## 红花色 --card-red #C4453C / 黑花色 --card-ink #33302D（实体牌三主题恒定）。
## 牌背 = --card-back 砖红恒定 + 奶油菱纹 ±45°（--card-back-pat）+ 4px 奶油宽边 +
## 1px 墨线外描边（稿 .pcard.back，02 DDG 红纹牌背；v1 的樱花纹章随稿废除）。
## 暗牌（payload {"hidden": true}）画牌背——后端揭示前物理不出点数花色（契约冻结）。
## F 批字体补齐：rank 改 Noto Serif 子集衬线（wght 600，§7.3 22px），
## 花色 pip 与牌面几何保持不动；衬线仅用于拉丁数字/字母，中文仍走无衬线。

const W := 86.0
const H := 122.0
const RED := ThemeTokens.CARD_RED
const INK := ThemeTokens.CARD_INK
const RANK_FONT_PATH := "res://fonts/NotoSerif-Rank.ttf"

var rank := ""
var suit := ""
var is_hidden := false
var _rank_font_cache: Font


func _init(card: Dictionary = {}) -> void:
	custom_minimum_size = Vector2(W, H)
	size = Vector2(W, H)
	pivot_offset = Vector2(W, H) * 0.5
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	apply_card(card)


func apply_card(card: Dictionary) -> void:
	if card.is_empty() or bool(card.get("hidden", false)):
		is_hidden = true
		rank = ""
		suit = ""
	else:
		is_hidden = false
		rank = str(card.get("rank", ""))
		suit = str(card.get("suit", ""))
	queue_redraw()


func _is_red() -> bool:
	return suit == "♥" or suit == "♦"


func _draw() -> void:
	# 落影（稿 0 3px 0 black .16 厚度边 + --shadow-2 软影，两层近似）
	draw_style_box(UIKit.flat(Color(0, 0, 0, 0.16), Color.TRANSPARENT, 12),
			Rect2(Vector2(0, 3), Vector2(W, H)))
	draw_style_box(UIKit.flat(Color(30.0 / 255.0, 25.0 / 255.0, 20.0 / 255.0, 0.08),
			Color.TRANSPARENT, 12), Rect2(Vector2(2, 5), Vector2(W, H)))
	if is_hidden:
		_draw_back()
	else:
		_draw_face()


func _draw_face() -> void:
	var col := RED if _is_red() else INK
	var r := Rect2(Vector2.ZERO, Vector2(W, H))
	# 白面（稿 .pcard background #FFFFFF + 1px var(--card-ink) 边 + radius 12）
	draw_style_box(UIKit.flat(UIKit.COL_CARD_FACE, INK, 12, 1), r)
	_corner(col)
	# 右下角同款角标旋转 180°（稿 .rk2 transform rotate(180deg)）
	draw_set_transform(Vector2(W, H), PI, Vector2.ONE)
	_corner(col)
	draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
	# 中心大花色（稿 .st 42px，padding-top 6 略沉）
	UIKit.draw_suit(self, suit, Vector2(W * 0.5, H * 0.5 + 6), 42, col)


## 牌面 rank 衬线字体（Noto Serif 子集，wght 600；tnum 等宽数字）。
func _rank_font() -> Font:
	if _rank_font_cache == null:
		var fv := FontVariation.new()
		fv.base_font = load(RANK_FONT_PATH)
		var ts := TextServerManager.get_primary_interface()
		var wght_tag: int = ts.name_to_tag("wght")
		fv.variation_opentype = {wght_tag: 600}
		fv.opentype_features = {"tnum": 1}
		_rank_font_cache = fv
	return _rank_font_cache


## 左上角标组：rank 22px 衬线 600 + 花色 14px（稿 .rk / .rk small；变换后复用画右下角）
func _corner(col: Color) -> void:
	draw_string(_rank_font(), Vector2(8, 26), rank,
			HORIZONTAL_ALIGNMENT_LEFT, -1, 22, col)
	UIKit.draw_suit(self, suit, Vector2(15.0, 41), 14, col)


func _draw_back() -> void:
	var r := Rect2(Vector2.ZERO, Vector2(W, H))
	# 墨线外描边 + 奶油宽边（稿 border 4px #F4E8D8 + outline 1px var(--card-ink)）
	draw_style_box(UIKit.flat(ThemeTokens.CARD_BACK_EDGE, INK, 12, 1), r)
	var inner := Rect2(4, 4, W - 8, H - 8)
	# 砖红底（稿 var(--card-back)，三主题恒定）
	draw_style_box(UIKit.flat(ThemeTokens.CARD_BACK, Color.TRANSPARENT, 9), inner)
	# ±45° 奶油菱纹（稿 repeating-linear-gradient ±45deg：pat 0 2px / 透明 2px 10px）
	var band := inner.grow(-3.0)
	UIKit.draw_diag_bands(self, band, 10.0, 2.0, PI / 4.0, ThemeTokens.CARD_BACK_PAT)
	UIKit.draw_diag_bands(self, band, 10.0, 2.0, -PI / 4.0, ThemeTokens.CARD_BACK_PAT)
