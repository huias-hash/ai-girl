class_name GameIcon
extends Control
## 简单矢量图标（程序化自绘，无 emoji / 无图标字体 / 无第三方库）：
## dot / coin / star / spade / heart / play / hit / stand / dbl / gem / dice / plane /
## ball（pk 同形）/ fish / book / chat
## 2026-12-05 HIG 改版新增：x(close) / more / back(chevron_left) / volume / flag
## hit/stand/dbl 已按规范 §8 改纯图形（无文字）：COL_FILL_4 底 + tint 描边双层，
## 线宽 1.5/24 视口、antialiased；颜色由调用方 tint 驱动。

var kind := ""
var tint := Color.WHITE

## P7（2026-12-13）Lucide 线性图标：kind 写 "lucide:<文件名>"，取 assets/fishing/ui/icons/<名>.svg
## （Lucide ISC；入库时把 stroke 改成纯白，染色只靠 tint，颜色仍只来自 UIKit 令牌）。
## 找不到资源/名字不认识时回落同名旧矢量（LUCIDE_FB），保证其它桌不因缺图变空白。
## 图标字体仍然禁用——这是普通 SVG 贴图，不是字体。
const LUCIDE_DIR := "res://assets/fishing/ui/icons/"
const LUCIDE_FB := {
	"fish": "fish", "book-open": "book", "package": "gem", "x": "x",
	"volume-2": "volume", "share-2": "chat", "trophy": "star", "coins": "coin",
	"chevron-left": "back", "sparkles": "star", "trees": "flag",
}
static var _lucide_cache := {}


static func _lucide(name_: String) -> Texture2D:
	if _lucide_cache.has(name_):
		return _lucide_cache[name_]
	var tex: Texture2D = null
	var path := LUCIDE_DIR + name_ + ".svg"
	if ResourceLoader.exists(path):
		tex = load(path) as Texture2D
	_lucide_cache[name_] = tex
	return tex


func _init(kind_: String, px := 22.0, tint_ := Color.WHITE) -> void:
	kind = kind_
	tint = tint_
	custom_minimum_size = Vector2(px, px)
	size = Vector2(px, px)
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func _draw() -> void:
	var s := minf(size.x, size.y)
	var c := size * 0.5
	if kind.begins_with("lucide:"):
		var nm := kind.substr(7)
		var tex := _lucide(nm)
		if tex != null:
			draw_texture_rect(tex, Rect2(c - Vector2(s, s) * 0.5, Vector2(s, s)), false, tint)
			return
		kind = str(LUCIDE_FB.get(nm, ""))
	match kind:
		"dot":
			draw_circle(c, s * 0.28, Color(UIKit.COL_WIN, 0.18))
			draw_circle(c, s * 0.17, UIKit.COL_WIN)
		"coin":
			UIKit.draw_coin(self, c, s * 0.48)
		"star":
			draw_colored_polygon(UIKit.star_pts(c, s * 0.46), UIKit.COL_FX_GOLD)
			var pl := UIKit.star_pts(c, s * 0.46)
			pl.append(pl[0])
			draw_polyline(pl, UIKit.COL_GOLD, 1.4)
		"spade":
			UIKit.draw_suit(self, "♠", c, s * 0.86, tint)
		"heart":
			UIKit.draw_suit(self, "♥", c, s * 0.86, tint)
		"play":
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(-s * 0.16, -s * 0.26), c + Vector2(-s * 0.16, s * 0.26),
				c + Vector2(s * 0.28, 0)]), tint)
		"hit":
			# 要牌：小牌轮廓 + 加号圆（纯图形；fill_4 底 + tint 描边）
			var w := maxf(1.5, s * 0.085)
			var card := Rect2(c + Vector2(-s * 0.30, -s * 0.38), Vector2(s * 0.42, s * 0.58))
			draw_style_box(UIKit.flat(UIKit.COL_FILL_4, tint, int(w), 1), card)
			var p := c + Vector2(s * 0.18, s * 0.17)
			draw_circle(p, s * 0.19, UIKit.COL_FILL_4)
			draw_arc(p, s * 0.19, 0, TAU, 24, tint, w, true)
			draw_line(p + Vector2(-s * 0.09, 0), p + Vector2(s * 0.09, 0), tint, w, true)
			draw_line(p + Vector2(0, -s * 0.09), p + Vector2(0, s * 0.09), tint, w, true)
		"stand":
			# 停牌：八边形停车标志轮廓（纯图形，无「停」字；fill_4 底 + tint 描边）
			var w := maxf(1.5, s * 0.085)
			var r := s * 0.40
			var pl := PackedVector2Array()
			for i in 8:
				var a := TAU * float(i) / 8.0 + PI / 8.0
				pl.append(c + Vector2(cos(a), sin(a)) * r)
			draw_colored_polygon(pl, UIKit.COL_FILL_4)
			pl.append(pl[0])
			draw_polyline(pl, tint, w, true)
		"dbl":
			# 翻倍：双叠筹码 + 倍率圆（纯图形，无 "2x" 文字；fill_4 底 + tint 描边）
			var w := maxf(1.5, s * 0.085)
			for i in 2:
				var yy := c.y + (float(i) - 0.5) * s * 0.20
				draw_set_transform(Vector2(c.x - s * 0.12, yy), 0.0, Vector2(1.0, 0.38))
				draw_arc(Vector2.ZERO, s * 0.24, 0, TAU, 24, tint, w, true)
			draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
			var p2 := c + Vector2(s * 0.18, s * 0.06)
			draw_circle(p2, s * 0.19, UIKit.COL_FILL_4)
			draw_arc(p2, s * 0.19, 0, TAU, 24, tint, w, true)
			var k := s * 0.08
			draw_line(p2 + Vector2(-k, -k), p2 + Vector2(k, k), tint, w, true)
			draw_line(p2 + Vector2(k, -k), p2 + Vector2(-k, k), tint, w, true)
		"gem":
			# 宝石（大厅卡牌战斗封面）：tint 为主色
			var k := s * 0.5
			var pts := PackedVector2Array([
				c + Vector2(0, -k), c + Vector2(k, 0), c + Vector2(0, k), c + Vector2(-k, 0)])
			draw_colored_polygon(pts, tint.darkened(0.15))
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(0, -k), c + Vector2(k, 0), c + Vector2(0, k)]),
				Color(tint, 0.55).lightened(0.15))
			draw_circle(c + Vector2(-k * 0.34, -k * 0.4), k * 0.14, Color(1, 1, 1, 0.75))
		"dice":
			# 骰子（飞行棋封面）：纸面 + 墨线（v2 恒定牌墨系，弃 v1 紫夜配色）
			var d := s * 0.72
			var r := Rect2(c - Vector2(d, d) * 0.5, Vector2(d, d))
			draw_style_box(UIKit.flat(Color("f4efe6"), ThemeTokens.CARD_INK, int(s * 0.18), 2.0), r)
			var dot_c := ThemeTokens.CARD_INK
			var off := d * 0.26
			for q in [Vector2(-off, -off), Vector2(off, -off), Vector2(-off, off), Vector2(off, off)]:
				draw_circle(c + q, s * 0.06, dot_c)
			draw_circle(c, s * 0.06, ThemeTokens.CARD_RED)
		"plane":
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(s * 0.46, -s * 0.38), c + Vector2(-s * 0.46, s * 0.18),
				c + Vector2(-s * 0.12, s * 0.24)]), Color("eaf1fc"))
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(-s * 0.12, s * 0.24), c + Vector2(s * 0.46, -s * 0.38),
				c + Vector2(-s * 0.04, s * 0.42)]), Color("c6d4ec"))
		"ball", "pk":
			# 弹珠台（弹珠对决封面/顶栏）：三颗钉 + 下坠弹珠 + 轨迹弧（tint 为主色）
			var peg_col := Color(1, 1, 1, 0.9).lerp(tint, 0.15)
			for q: Vector2 in [Vector2(-s * 0.28, -s * 0.34), Vector2(s * 0.02, -s * 0.16),
					Vector2(-s * 0.24, s * 0.06)]:
				draw_circle(c + q, s * 0.10, peg_col)
			var pts := PackedVector2Array()
			# 轨迹弧：起点右上 → 终点左中，叠加弹道下坠。端点必须**在 c 之内**再插值
			# （2026-12-05 修：原先写成 `c + A.lerp(c + B, t)`，把 c 加了两次，
			# 折线被推到图标右缘变成一条 1.6px 竖直亮线，light 主题下顶栏可见竖带）。
			var p0 := c + Vector2(s * 0.42, -s * 0.42)
			var p1 := c + Vector2(-s * 0.06, s * 0.10)
			for i in 14:
				var t := float(i) / 13.0
				pts.append(p0.lerp(p1, t) + Vector2(0, (t * t) * s * 0.30))
			draw_polyline(pts, Color(tint, 0.55), 1.6)
			var bc := c + Vector2(s * 0.20, s * 0.26)
			UIKit.draw_radial_glow(self, bc, s * 0.30, Color(tint, 0.30), 8)
			draw_circle(bc, s * 0.17, tint)
			draw_circle(bc + Vector2(-s * 0.05, -s * 0.05), s * 0.05, Color(1, 1, 1, 0.7))
		"fish":
			# 钓鱼对决（大厅卡封面/顶栏）：红白浮漂 + 鱼影 + 水波线（tint 染鱼身/漂顶）
			var fc := c + Vector2(s * 0.08, -s * 0.08)
			draw_set_transform(fc, deg_to_rad(-14.0), Vector2(1.0, 0.62))
			draw_circle(Vector2.ZERO, s * 0.24, tint)   # 鱼身（椭圆）
			draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)
			draw_colored_polygon(PackedVector2Array([
				fc + Vector2(-s * 0.24, -s * 0.04), fc + Vector2(-s * 0.40, -s * 0.16),
				fc + Vector2(-s * 0.36, 0.0), fc + Vector2(-s * 0.40, s * 0.14)]), tint)
			draw_circle(fc + Vector2(s * 0.16, -s * 0.10), s * 0.035,
					Color(1, 1, 1, 0.9).lerp(tint, 0.2))   # 眼
			# 红白浮漂（右上小立漂）
			var bob := c + Vector2(s * 0.26, -s * 0.26)
			draw_line(bob + Vector2(0, -s * 0.16), bob + Vector2(0, -s * 0.06),
					Color("3a3430"), 2.0)
			draw_rect(Rect2(bob + Vector2(-s * 0.05, -s * 0.07),
					Vector2(s * 0.10, s * 0.08)), UIKit.COL_DANGER)
			draw_rect(Rect2(bob + Vector2(-s * 0.05, s * 0.01),
					Vector2(s * 0.10, s * 0.06)), Color("f6f3ee"))
			# 水波双弧线
			for wi in 2:
				var wy := c.y + s * (0.22 + 0.14 * float(wi))
				draw_arc(Vector2(c.x, wy + s * 0.10), s * 0.34, PI + 0.5, TAU - 0.5, 20,
						Color(tint, 0.55 - 0.2 * float(wi)), 1.8)
		"book":
			# 打开的书：双页 + 书脊
			var pg := Rect2(c + Vector2(-s * 0.40, -s * 0.30), Vector2(s * 0.80, s * 0.60))
			draw_style_box(UIKit.flat(Color(0, 0, 0, 0), tint, int(s * 0.06), 2.2), pg)
			draw_line(c + Vector2(0, -s * 0.30), c + Vector2(0, s * 0.30), tint, 2.0)
			draw_line(c + Vector2(-s * 0.28, -s * 0.10), c + Vector2(-s * 0.08, -s * 0.10), tint, 1.4)
			draw_line(c + Vector2(-s * 0.28, s * 0.04), c + Vector2(-s * 0.08, s * 0.04), tint, 1.4)
			draw_line(c + Vector2(s * 0.08, -s * 0.10), c + Vector2(s * 0.28, -s * 0.10), tint, 1.4)
			draw_line(c + Vector2(s * 0.08, s * 0.04), c + Vector2(s * 0.28, s * 0.04), tint, 1.4)
		"chat":
			# 对话气泡 + 尾巴 + 三点
			var bb := Rect2(c + Vector2(-s * 0.40, -s * 0.34), Vector2(s * 0.80, s * 0.56))
			draw_style_box(UIKit.flat(Color(tint, 0.14), tint, int(s * 0.12), 2.2), bb)
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(-s * 0.10, s * 0.21), c + Vector2(-s * 0.24, s * 0.40),
				c + Vector2(s * 0.05, s * 0.21)]), tint)
			for i in 3:
				draw_circle(c + Vector2((float(i) - 1.0) * s * 0.16, s * -0.06), s * 0.045, tint)
		"x", "close":
			# 关闭（2026-12-05 HIG 改版新增）：线性叉，线宽随尺寸 1.5/24 视口
			var k := s * 0.26
			var w := maxf(1.5, s * 0.085)
			draw_line(c + Vector2(-k, -k), c + Vector2(k, k), tint, w, true)
			draw_line(c + Vector2(k, -k), c + Vector2(-k, k), tint, w, true)
		"more":
			# 更多菜单（改版新增）：三点横排
			for i in 3:
				draw_circle(c + Vector2((float(i) - 1.0) * s * 0.24, 0), s * 0.065, tint)
		"back", "chevron_left":
			# 返回（改版新增）：左向折角
			var w2 := maxf(1.5, s * 0.085)
			var k2 := s * 0.20
			draw_line(c + Vector2(k2 * 0.5, -k2), c + Vector2(-k2 * 0.5, 0), tint, w2, true)
			draw_line(c + Vector2(-k2 * 0.5, 0), c + Vector2(k2 * 0.5, k2), tint, w2, true)
		"volume":
			# 音量（改版新增）：喇叭 + 两道声波
			var w3 := maxf(1.5, s * 0.075)
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(-s * 0.34, -s * 0.10), c + Vector2(-s * 0.18, -s * 0.10),
				c + Vector2(-s * 0.02, -s * 0.26), c + Vector2(-s * 0.02, s * 0.26),
				c + Vector2(-s * 0.18, s * 0.10), c + Vector2(-s * 0.34, s * 0.10)]), tint)
			draw_arc(c + Vector2(-s * 0.02, 0), s * 0.20, -0.7, 0.7, 8, tint, w3, true)
			draw_arc(c + Vector2(-s * 0.02, 0), s * 0.36, -0.7, 0.7, 10, tint, w3, true)
		"flag":
			# 放弃（改版新增）：旗
			var w4 := maxf(1.5, s * 0.075)
			draw_line(c + Vector2(-s * 0.22, -s * 0.32), c + Vector2(-s * 0.22, s * 0.34), tint, w4, true)
			draw_colored_polygon(PackedVector2Array([
				c + Vector2(-s * 0.22, -s * 0.30), c + Vector2(s * 0.30, -s * 0.16),
				c + Vector2(-s * 0.22, -s * 0.02)]), tint)
