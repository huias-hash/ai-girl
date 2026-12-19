class_name ThemeTokens
extends Object
## 三主题设计 token。
##
## 2026-12-05 Apple HIG 改版批（需求/归档/HIG改版_20261205/界面设计规范_AppleHIG改版_20261205.md §2.5/§2.6）：
## · 中性色重排为 window/content/sidebar/surface/surface-2 + fill-1..4 + separator + label-1..4
## · 语义色对齐 Apple system colors，每色两档：`*`（承载文字，对比度达标）/ `*_fill`（装饰/图标）
## · 主色拆两档：`primary`（装饰/描边/图标）+ `primary_solid`（实底按钮，白字 ≥4.5:1）
## · 新增 `scrim`（毡面文字容器统一深色衬底，白字 ≥4.5:1，不靠压暗毡面）
## · 新增 `focus_ring`（3px 主色 40% 焦点环）与 `gold_ink`（金底深字，收编散落的 #3a2a10）
##
## 旧键全部保留（bg/bg_sunken/surface/surface_hover/border/border_strong/text/text_2/
## text_3/primary*/accent*/success*/warning*/danger*/info*/bubble_*/fx_*/felt_*/wood_*/
## stitch/seg_empty/gold/gold_deep），取值改为新体系——调用点零改动即吃到新配色。
## 其中 text_3 由 #a39e99（白面 2.6:1）升为 #6e6e73（5.1:1），修复说明文字对比度不足。
##
## 主题来源：壳 main.gd 启动读 ?theme=light|dark|dusk（缺省 light）与
## ?primary=peach|chestnut（缺省 peach）；宿主 window.js 从 localStorage 透传。
## 消费方式：main.gd _ready 先调 ThemeTokens.apply(...)，再调 UIKit.retoken()
## 把 token 同步进 UIKit.COL_* 静态变量；组件与场景只经 UIKit 取色，不直接读本类。
## chestnut 主色只影响 light 主题（dark/dusk 的 accent 是显式字面值，与 tokens.css 一致）。

const THEMES := {
	"light": {
		# ---- 中性：背景层 ----
		"bg": Color("f5f5f7"), "bg_sunken": Color("ececee"),
		"surface": Color("ffffff"), "surface_hover": Color("f7f7f9"),
		"surface_2": Color("f2f2f7"), "sidebar": Color("e6e6e6"),
		# ---- 中性：填充 ----
		"fill_1": Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.20),
		"fill_2": Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.16),
		"fill_3": Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.12),
		"fill_4": Color(116.0 / 255.0, 116.0 / 255.0, 128.0 / 255.0, 0.08),
		# ---- 中性：分隔 ----
		"border": Color(0, 0, 0, 0.10), "border_strong": Color("c6c6c8"),
		"separator": Color(0, 0, 0, 0.10), "separator_opaque": Color("c6c6c8"),
		# ---- 中性：文字 ----
		"text": Color("1d1d1f"), "text_inverse": Color("ffffff"),
		"text_2": Color(60.0 / 255.0, 60.0 / 255.0, 67.0 / 255.0, 0.72),
		"text_3": Color("6e6e73"),
		"text_4": Color(60.0 / 255.0, 60.0 / 255.0, 67.0 / 255.0, 0.38),
		# ---- 主色（装饰档 / 实底档）----
		"primary": Color("e8746a"), "primary_hover": Color("d95f55"),
		"primary_solid": Color("c94a40"), "primary_pressed": Color("a63b33"),
		"primary_soft": Color("fdeee9"), "primary_text": Color("b5433a"),
		"on_primary": Color("ffffff"),
		"accent": Color("e8746a"), "accent_hover": Color("d95f55"),
		"accent_solid": Color("c94a40"), "accent_pressed": Color("a63b33"),
		"accent_soft": Color("fdeee9"), "accent_text": Color("b5433a"),
		# ---- 语义色：`*` 承载文字 / `*_fill` 装饰 ----
		"success": Color("1f7a34"), "success_fill": Color("34c759"),
		"warning": Color("b25000"), "warning_fill": Color("ff9500"),
		"danger": Color("d70015"), "danger_fill": Color("ff3b30"),
		"info": Color("0060df"), "info_fill": Color("007aff"),
		"purple": Color("8e3bb8"), "purple_fill": Color("af52de"),
		"teal": Color("0b7a8c"), "teal_fill": Color("30b0c7"),
		"indigo": Color("4744b8"), "indigo_fill": Color("5856d6"),
		"pink": Color("d0143c"), "pink_fill": Color("ff2d55"),
		"success_soft": Color("e8f6ec"), "warning_soft": Color("fdf1e0"),
		"danger_soft": Color("fdeaea"), "info_soft": Color("e6f0fd"),
		# ---- 焦点 / 材质 / 衬底 ----
		"focus_ring": Color(232.0 / 255.0, 116.0 / 255.0, 106.0 / 255.0, 0.40),
		"scrim": Color(0, 0, 0, 0.46),
		"mat_toolbar": Color(236.0 / 255.0, 236.0 / 255.0, 236.0 / 255.0, 0.80),
		"mat_popover": Color(246.0 / 255.0, 246.0 / 255.0, 246.0 / 255.0, 0.82),
		"mat_sheet": Color(250.0 / 255.0, 250.0 / 255.0, 250.0 / 255.0, 0.92),
		# ---- 聊天气泡 ----
		"bubble_her": Color("ffffff"), "bubble_her_border": Color(0, 0, 0, 0.06),
		"bubble_me": Color("c94a40"), "bubble_me_text": Color("ffffff"),
		# ---- 特效 ----
		"fx_dmg": Color("ff8a8a"), "fx_heal": Color("9ce8b8"), "fx_gold": Color("f5c64f"),
		# ---- 毡面（内容材质，三主题成套；毡上白字一律走 scrim 衬底）----
		"felt_inner": Color("9dbaa8"), "felt_mid": Color("7e9e8b"),
		"felt_outer": Color("64836f"), "felt_rim": Color("b9a78f"),
		"felt_shade": Color(22.0 / 255.0, 46.0 / 255.0, 34.0 / 255.0, 0.42),
		# ---- 木沿 ----
		"wood_hi": Color("a98b68"), "wood_mid": Color("8f7250"),
		"wood_lo": Color("74593b"), "wood_edge": Color(52.0 / 255.0, 37.0 / 255.0, 22.0 / 255.0, 0.65),
		# ---- 缝线 / 分段 / 奖励金 ----
		"stitch": Color(1.0, 1.0, 1.0, 0.38),
		"seg_empty": Color(0.0, 0.0, 0.0, 0.16),
		"gold": Color("e2b94e"), "gold_deep": Color("b98f2c"), "gold_ink": Color("3a2a10"),
		# ---- 消除宝石（§7.5 语义色 + 2px 内高光；atk/heal/shield/energy/wild/curse 六类 + orange/darkred 喊字备用色）----
		"gem_atk": Color("ff3b30"), "gem_heal": Color("34c759"),
		"gem_shield": Color("007aff"), "gem_energy": Color("ffcc00"),
		"gem_wild": Color("ffffff"), "gem_curse": Color("af52de"),
		"gem_orange": Color("ff9500"), "gem_darkred": Color("d70015"),
		# ---- 弹珠板面（§7.6；light 板面底由纯黑提到 #1C1C1E 解决"黑块贴白纸"，dark/dusk 保留深观感）----
		"board_metal_hi": Color("c9ced8"), "board_metal_lo": Color("78808f"),
		"board_metal_edge": Color("565c68"), "board_frame": Color("3a3444"),
		"board_corner": Color("99a2b2"), "board_bg": Color("1c1c1e"),
		"board_deep": Color("161618"), "board_poison_hi": Color("7fbf5a"),
		"board_poison_lo": Color("3e7a2e"), "board_void_hi": Color("6a4a8c"),
		"board_void_mid": Color("4a2a66"), "board_sling_hi": Color("e8704c"),
		"board_sling_lo": Color("b03a28"), "board_trail": Color("e05ab8"),
		"board_slot_hi": Color("3a3448"), "board_slot_lo": Color("241f30"),
		# ---- 卡牌战斗（§7.4；attack 两套旧值统一 #E05A5B）----
		"card_attack": Color("e05a5b"), "card_block": Color("007aff"),
		"card_shield": Color("007aff"), "card_heal": Color("34c759"),
		"card_fusion": Color("f5c64f"), "card_disrupt": Color("ffcc00"),
		"card_skill": Color("f5c64f"), "card_wheel": Color("af52de"),
		"card_desperate": Color("ff9500"), "card_light": Color("e05a5b"),
		"card_heavy": Color("c93148"), "card_kind_shield": Color("5b9be0"),
		"card_kind_heal": Color("5fbf7a"), "card_kind_disrupt": Color("e8b93f"),
		# ---- 钓鱼场景（§7.7 湖面/浮漂/鱼影/竿影）----
		"fish_water_top": Color("2e5a52"), "fish_water_mid": Color("1c3a3c"),
		"fish_water_bot": Color("0e2226"), "fish_float_leg": Color("3a3430"),
		"fish_float_body": Color("f6f3ee"),
		"fish_shadow": Color(0.03, 0.08, 0.07, 1.0),
		"fish_rod_her": Color(0.08, 0.06, 0.05, 0.50),
		"fish_rod_me": Color(0.92, 0.94, 0.92, 0.45),
	},
	"dark": {
		"bg": Color("1c1c1e"), "bg_sunken": Color("161618"),
		"surface": Color("2c2c2e"), "surface_hover": Color("343436"),
		"surface_2": Color("3a3a3c"), "sidebar": Color("262626"),
		"fill_1": Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.36),
		"fill_2": Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.32),
		"fill_3": Color(120.0 / 255.0, 120.0 / 255.0, 128.0 / 255.0, 0.24),
		"fill_4": Color(116.0 / 255.0, 116.0 / 255.0, 128.0 / 255.0, 0.18),
		"border": Color(1, 1, 1, 0.12), "border_strong": Color("48484a"),
		"separator": Color(1, 1, 1, 0.12), "separator_opaque": Color("38383a"),
		"text": Color("f5f5f7"), "text_inverse": Color("1c1c1e"),
		"text_2": Color(235.0 / 255.0, 235.0 / 255.0, 245.0 / 255.0, 0.72),
		"text_3": Color("aeaeb2"),
		"text_4": Color(235.0 / 255.0, 235.0 / 255.0, 245.0 / 255.0, 0.38),
		"primary": Color("e8708c"), "primary_hover": Color("f0829a"),
		"primary_solid": Color("e8708c"), "primary_pressed": Color("d9627e"),
		"primary_soft": Color("3a252c"), "primary_text": Color("f08ca2"),
		"on_primary": Color("1b1a19"),
		"accent": Color("e8708c"), "accent_hover": Color("f0829a"),
		"accent_solid": Color("e8708c"), "accent_pressed": Color("d9627e"),
		"accent_soft": Color("3a252c"), "accent_text": Color("f08ca2"),
		"success": Color("4cd97b"), "success_fill": Color("30d158"),
		"warning": Color("ffb340"), "warning_fill": Color("ff9f0a"),
		"danger": Color("ff6961"), "danger_fill": Color("ff453a"),
		"info": Color("4da3ff"), "info_fill": Color("0a84ff"),
		"purple": Color("d08bff"), "purple_fill": Color("bf5af2"),
		"teal": Color("5ed6ea"), "teal_fill": Color("40c8e0"),
		"indigo": Color("8a88f0"), "indigo_fill": Color("5e5ce6"),
		"pink": Color("ff6e8a"), "pink_fill": Color("ff375f"),
		"success_soft": Color("1e3229"), "warning_soft": Color("372c18"),
		"danger_soft": Color("3a2222"), "info_soft": Color("20293a"),
		"focus_ring": Color(232.0 / 255.0, 112.0 / 255.0, 140.0 / 255.0, 0.45),
		"scrim": Color(0, 0, 0, 0.52),
		"mat_toolbar": Color(30.0 / 255.0, 30.0 / 255.0, 30.0 / 255.0, 0.80),
		"mat_popover": Color(40.0 / 255.0, 40.0 / 255.0, 40.0 / 255.0, 0.82),
		"mat_sheet": Color(44.0 / 255.0, 44.0 / 255.0, 46.0 / 255.0, 0.92),
		"bubble_her": Color("2c2c2e"), "bubble_her_border": Color(1, 1, 1, 0.08),
		"bubble_me": Color("e8708c"), "bubble_me_text": Color("1b1a19"),
		"fx_dmg": Color("ff8a8a"), "fx_heal": Color("9ce8b8"), "fx_gold": Color("f5c64f"),
		"felt_inner": Color("276a50"), "felt_mid": Color("1c5340"),
		"felt_outer": Color("113a2c"), "felt_rim": Color("4a3527"),
		"felt_shade": Color(0.0, 0.0, 0.0, 0.62),
		"wood_hi": Color("54412f"), "wood_mid": Color("44331f"),
		"wood_lo": Color("362816"), "wood_edge": Color(0.0, 0.0, 0.0, 0.65),
		"stitch": Color(1.0, 1.0, 1.0, 0.30),
		"seg_empty": Color(0.0, 0.0, 0.0, 0.38),
		"gold": Color("e8be62"), "gold_deep": Color("a87f24"), "gold_ink": Color("3a2a10"),
		# ---- 消除宝石（dark 档语义 fill）----
		"gem_atk": Color("ff453a"), "gem_heal": Color("30d158"),
		"gem_shield": Color("0a84ff"), "gem_energy": Color("ffd60a"),
		"gem_wild": Color("ffffff"), "gem_curse": Color("bf5af2"),
		"gem_orange": Color("ff9f0a"), "gem_darkred": Color("ff6961"),
		# ---- 弹珠板面（dark 保留现有深黑观感；金属/机关色恒定）----
		"board_metal_hi": Color("c9ced8"), "board_metal_lo": Color("78808f"),
		"board_metal_edge": Color("565c68"), "board_frame": Color("3a3444"),
		"board_corner": Color("99a2b2"), "board_bg": Color("0b0913"),
		"board_deep": Color("08060f"), "board_poison_hi": Color("7fbf5a"),
		"board_poison_lo": Color("3e7a2e"), "board_void_hi": Color("6a4a8c"),
		"board_void_mid": Color("4a2a66"), "board_sling_hi": Color("e8704c"),
		"board_sling_lo": Color("b03a28"), "board_trail": Color("e05ab8"),
		"board_slot_hi": Color("3a3448"), "board_slot_lo": Color("241f30"),
		# ---- 卡牌战斗（dark 档；attack 恒定 #E05A5B）----
		"card_attack": Color("e05a5b"), "card_block": Color("0a84ff"),
		"card_shield": Color("0a84ff"), "card_heal": Color("30d158"),
		"card_fusion": Color("f5c64f"), "card_disrupt": Color("ffd60a"),
		"card_skill": Color("f5c64f"), "card_wheel": Color("bf5af2"),
		"card_desperate": Color("ff9f0a"), "card_light": Color("e05a5b"),
		"card_heavy": Color("c93148"), "card_kind_shield": Color("0a84ff"),
		"card_kind_heal": Color("30d158"), "card_kind_disrupt": Color("ff9f0a"),
		# ---- 钓鱼场景（dark 档湖面压深）----
		"fish_water_top": Color("1e463e"), "fish_water_mid": Color("143234"),
		"fish_water_bot": Color("0b1c1e"), "fish_float_leg": Color("3a3430"),
		"fish_float_body": Color("f6f3ee"),
		"fish_shadow": Color(0.03, 0.08, 0.07, 1.0),
		"fish_rod_her": Color(0.08, 0.06, 0.05, 0.50),
		"fish_rod_me": Color(0.92, 0.94, 0.92, 0.45),
	},
	"dusk": {
		"bg": Color("232030"), "bg_sunken": Color("1c1927"),
		"surface": Color("2c283b"), "surface_hover": Color("353046"),
		"surface_2": Color("353046"), "sidebar": Color("262236"),
		"fill_1": Color(160.0 / 255.0, 150.0 / 255.0, 190.0 / 255.0, 0.32),
		"fill_2": Color(160.0 / 255.0, 150.0 / 255.0, 190.0 / 255.0, 0.26),
		"fill_3": Color(160.0 / 255.0, 150.0 / 255.0, 190.0 / 255.0, 0.20),
		"fill_4": Color(160.0 / 255.0, 150.0 / 255.0, 190.0 / 255.0, 0.14),
		"border": Color(1, 1, 1, 0.10), "border_strong": Color("4e4766"),
		"separator": Color(1, 1, 1, 0.10), "separator_opaque": Color("3e3852"),
		"text": Color("efebe3"), "text_inverse": Color("232030"),
		"text_2": Color(239.0 / 255.0, 235.0 / 255.0, 227.0 / 255.0, 0.74),
		"text_3": Color("a39cb8"),
		"text_4": Color(239.0 / 255.0, 235.0 / 255.0, 227.0 / 255.0, 0.40),
		"primary": Color("be8140"), "primary_hover": Color("ce9354"),
		"primary_solid": Color("e0a969"), "primary_pressed": Color("c48548"),
		"primary_soft": Color("3a3145"), "primary_text": Color("f2b980"),
		"on_primary": Color("2a2138"),
		"accent": Color("be8140"), "accent_hover": Color("ce9354"),
		"accent_solid": Color("e0a969"), "accent_pressed": Color("c48548"),
		"accent_soft": Color("3a3145"), "accent_text": Color("f2b980"),
		"success": Color("85bc96"), "success_fill": Color("30d158"),
		"warning": Color("d2a860"), "warning_fill": Color("ff9f0a"),
		"danger": Color("d97e7e"), "danger_fill": Color("ff453a"),
		"info": Color("8e9cd6"), "info_fill": Color("0a84ff"),
		"purple": Color("d08bff"), "purple_fill": Color("bf5af2"),
		"teal": Color("5ed6ea"), "teal_fill": Color("40c8e0"),
		"indigo": Color("8a88f0"), "indigo_fill": Color("5e5ce6"),
		"pink": Color("ff6e8a"), "pink_fill": Color("ff375f"),
		"success_soft": Color("2b3a33"), "warning_soft": Color("3b3423"),
		"danger_soft": Color("422c30"), "info_soft": Color("2f3348"),
		"focus_ring": Color(224.0 / 255.0, 169.0 / 255.0, 105.0 / 255.0, 0.45),
		"scrim": Color(0, 0, 0, 0.52),
		"mat_toolbar": Color(30.0 / 255.0, 27.0 / 255.0, 42.0 / 255.0, 0.80),
		"mat_popover": Color(44.0 / 255.0, 40.0 / 255.0, 59.0 / 255.0, 0.82),
		"mat_sheet": Color(44.0 / 255.0, 40.0 / 255.0, 59.0 / 255.0, 0.92),
		"bubble_her": Color("322d44"), "bubble_her_border": Color(1, 1, 1, 0.08),
		"bubble_me": Color("e0a969"), "bubble_me_text": Color("2a2138"),
		"fx_dmg": Color("e59696"), "fx_heal": Color("96d4ac"), "fx_gold": Color("e0be72"),
		"felt_inner": Color("3c4368"), "felt_mid": Color("2d3355"),
		"felt_outer": Color("1e2340"), "felt_rim": Color("4e4034"),
		"felt_shade": Color(6.0 / 255.0, 5.0 / 255.0, 20.0 / 255.0, 0.66),
		"wood_hi": Color("5e4a38"), "wood_mid": Color("4c3b2a"),
		"wood_lo": Color("3d2e1f"), "wood_edge": Color(8.0 / 255.0, 6.0 / 255.0, 20.0 / 255.0, 0.6),
		"stitch": Color(1.0, 1.0, 1.0, 0.26),
		"seg_empty": Color(0.0, 0.0, 0.0, 0.34),
		"gold": Color("e4bc6e"), "gold_deep": Color("a87f30"), "gold_ink": Color("3a2a10"),
		# ---- 消除宝石（dusk 档语义 fill）----
		"gem_atk": Color("ff453a"), "gem_heal": Color("30d158"),
		"gem_shield": Color("0a84ff"), "gem_energy": Color("ffd60a"),
		"gem_wild": Color("ffffff"), "gem_curse": Color("bf5af2"),
		"gem_orange": Color("ff9f0a"), "gem_darkred": Color("d97e7e"),
		# ---- 弹珠板面（dusk 深紫底；金属/机关色恒定）----
		"board_metal_hi": Color("c9ced8"), "board_metal_lo": Color("78808f"),
		"board_metal_edge": Color("565c68"), "board_frame": Color("3a3444"),
		"board_corner": Color("99a2b2"), "board_bg": Color("151221"),
		"board_deep": Color("100d1b"), "board_poison_hi": Color("7fbf5a"),
		"board_poison_lo": Color("3e7a2e"), "board_void_hi": Color("6a4a8c"),
		"board_void_mid": Color("4a2a66"), "board_sling_hi": Color("e8704c"),
		"board_sling_lo": Color("b03a28"), "board_trail": Color("e05ab8"),
		"board_slot_hi": Color("3a3448"), "board_slot_lo": Color("241f30"),
		# ---- 卡牌战斗（dusk 档；attack/heavy 恒定）----
		"card_attack": Color("e05a5b"), "card_block": Color("0a84ff"),
		"card_shield": Color("0a84ff"), "card_heal": Color("30d158"),
		"card_fusion": Color("f5c64f"), "card_disrupt": Color("ffd60a"),
		"card_skill": Color("f5c64f"), "card_wheel": Color("bf5af2"),
		"card_desperate": Color("ff9f0a"), "card_light": Color("e05a5b"),
		"card_heavy": Color("c93148"), "card_kind_shield": Color("0a84ff"),
		"card_kind_heal": Color("30d158"), "card_kind_disrupt": Color("ff9f0a"),
		# ---- 钓鱼场景（dusk 湖面偏冷蓝绿）----
		"fish_water_top": Color("24384a"), "fish_water_mid": Color("1b2c3e"),
		"fish_water_bot": Color("121e2c"), "fish_float_leg": Color("3a3430"),
		"fish_float_body": Color("f6f3ee"),
		"fish_shadow": Color(0.03, 0.08, 0.07, 1.0),
		"fish_rod_her": Color(0.08, 0.06, 0.05, 0.50),
		"fish_rod_me": Color(0.92, 0.94, 0.92, 0.45),
	},
}

## 主色双套。peach = light 主题默认值。chestnut 只覆盖 light 的 primary/accent 系列。
const PRIMARIES := {
	"peach": {
		"primary": Color("e8746a"), "primary_hover": Color("d95f55"),
		"primary_solid": Color("c94a40"), "primary_pressed": Color("a63b33"),
		"primary_soft": Color("fdeee9"), "primary_text": Color("b5433a"),
		"accent": Color("e8746a"), "accent_hover": Color("d95f55"),
		"accent_solid": Color("c94a40"), "accent_pressed": Color("a63b33"),
		"accent_soft": Color("fdeee9"), "accent_text": Color("b5433a"),
	},
	"chestnut": {
		"primary": Color("8a4a2e"), "primary_hover": Color("773e26"),
		"primary_solid": Color("7a3f26"), "primary_pressed": Color("693620"),
		"primary_soft": Color("f4e7de"), "primary_text": Color("6e3a22"),
		"accent": Color("8a4a2e"), "accent_hover": Color("773e26"),
		"accent_solid": Color("7a3f26"), "accent_pressed": Color("693620"),
		"accent_soft": Color("f4e7de"), "accent_text": Color("6e3a22"),
	},
}

# ---- 牌墨/牌背（实体牌三主题恒定）----
const CARD_INK := Color("33302d")          # 黑花色 ♠♣ / 牌面墨线
const CARD_RED := Color("c4453c")          # 红花色 ♥♦
const CARD_BACK := Color("a8453a")         # 牌背砖红
const CARD_BACK_PAT := Color(244.0 / 255.0, 232.0 / 255.0, 210.0 / 255.0, 0.5)  # 奶油菱纹
const CARD_BACK_EDGE := Color("f4e8d8")    # 牌背奶油宽边

static var theme_name := "light"
static var primary_name := "peach"
## 合并后的当前主题 token（apply 后只读）
static var t: Dictionary = {}


## 合并主题 + 主色（chestnut 覆盖 light 的 primary/accent 系列值；dark/dusk 不受影响）
static func apply(theme_: String, primary_ := "peach") -> void:
	theme_name = theme_ if THEMES.has(theme_) else "light"
	primary_name = primary_ if PRIMARIES.has(primary_) else "peach"
	t = (THEMES[theme_name] as Dictionary).duplicate()
	if primary_name == "chestnut" and theme_name == "light":
		t.merge(PRIMARIES["chestnut"] as Dictionary)


static func c(key: String) -> Color:
	return t.get(key, Color.MAGENTA)
