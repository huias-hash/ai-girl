class_name FishingSoloData
extends RefCounted
## 独自垂钓（G6-solo）数据表 —— **客户端镜像，权威在后端**（后端未就绪期的 mock 依据）。
##
## 来源：《需求/归档/钓鱼重设计_20261213/钓鱼玩法重设计_追带与图鉴_20261213.md》v1 §4/§5 + 《v2_3D与鱼饵经济》v2 §2.3/§3/§4
##      + 《需求/归档/钓鱼重设计_20261213/钓鱼重设计_裁决记录_20261213.md》定案 4（物品栏）/5（送她 3 条）/9（鱼拓）/10（奖金降档）。
## 约束：只放纯数据与纯函数，零节点零 IO；改数值只改这里。后端落地后以快照为准，
##      本表退化为"离线兜底 + 文案字典"（物种名/稀有度词/钓场名仍由前端持有）。
## 提案值标注：重量区间/标准重/加速度等 v1/v2 未给的数值一律标【提案】，后端可覆盖。

# ---------------------------------------------------------------- 稀有度
const RARITY_ORDER: Array[String] = ["common", "uncommon", "rare", "epic", "legendary", "mythic"]
## 追带常量引用（避免靠全局类缓存解析；solo_track 不反向依赖本表，无循环）
const TrackRef := preload("res://scripts/fishing_solo/solo_track.gd")

const RARITY_ZH := {
	"common": "普通", "uncommon": "优良", "rare": "稀有",
	"epic": "史诗", "legendary": "传说", "mythic": "神话",
}

## 稀有度色只用于边框与徽章，**不用于文字本体**（v1 §3.3 对比度硬规则）。
const RARITY_HEX := {
	"common": "8e8e93", "uncommon": "34c759", "rare": "007aff",
	"epic": "af52de", "legendary": "f5c64f", "mythic": "ff2d55",
}

## 次要正文色（P1-10 对比度整改，2026-12-16 实测报告）：钓鱼模块自己的深灰，不改 UIKit 全局。
## UIKit.COL_TEXT_2 = rgba(60,60,67,.72) → 白底 ≈ #737378（约 4.6:1，13px 压白底发灰）；
## COL_SUB = #48484f → 白底 ≈ 9.0:1（≥ v1 §3 正文 4.5:1，且仍浅于正文 COL_TEXT #1d1d1f ≈ 16:1 有层级）。
const COL_SUB := Color("#48484f")

## 追带参数（2026-12-14 用户定案：改「进度制」，参考星露谷）
## 固定时长 T 已删：带内 fill 上涨、带外 drain 下降，fill≥1 上鱼、fill≤0 脱钩。
## 时长因此由表现决定（新手 15~20s、熟练 5~8s），不再写死秒数。
## 硬校验 power_max_down(0.70) ≥ band_speed×1.5 保留（最高 0.38×1.5=0.57）。
const RARITY_TRACK := {
	"common": {"w": 0.42, "fill": 0.16, "drain": 0.075, "dwell_min": 3.0, "dwell_max": 5.0, "speed": 0.12, "telegraph": 0.60},
	"uncommon": {"w": 0.36, "fill": 0.155, "drain": 0.082, "dwell_min": 2.2, "dwell_max": 3.6, "speed": 0.17, "telegraph": 0.55},
	"rare": {"w": 0.32, "fill": 0.15, "drain": 0.090, "dwell_min": 1.6, "dwell_max": 2.6, "speed": 0.20, "telegraph": 0.50},
	"epic": {"w": 0.28, "fill": 0.145, "drain": 0.100, "dwell_min": 1.3, "dwell_max": 2.1, "speed": 0.24, "telegraph": 0.45},
	"legendary": {"w": 0.24, "fill": 0.14, "drain": 0.108, "dwell_min": 1.1, "dwell_max": 1.8, "speed": 0.28, "telegraph": 0.40},
	"mythic": {"w": 0.22, "fill": 0.135, "drain": 0.118, "dwell_min": 1.0, "dwell_max": 1.7, "speed": 0.32, "telegraph": 0.35},
}

## 鱼性（星露谷式 5 档）：决定绿带怎么动，不只是快慢
const BEHAVIORS := ["mixed", "smooth", "floater", "sinker", "dart"]
const BEHAVIOR_ZH := {
	"mixed": "混合", "smooth": "平稳", "floater": "上浮", "sinker": "下沉", "dart": "突进",
}
## 物种 → 鱼性（39 种；未列出的默认 mixed）
const SPECIES_BEHAVIOR := {
	# 平稳：游得匀、停得久，适合新手
	"crucian": "smooth", "bream": "smooth", "red_carp": "smooth", "bluegill": "smooth",
	"shad": "smooth", "mirror_koi": "smooth", "moonfish": "smooth", "sucker": "smooth",
	# 上浮：爱在水面带，band 偏高
	"bleak": "floater", "culter": "floater", "knife": "floater", "lantern": "floater",
	"star_ray": "floater", "dream_catfish": "floater",
	# 下沉：贴着水底，band 偏低
	"catfish": "sinker", "crab": "sinker", "sturgeon": "sinker", "salamander": "sinker",
	"coelacanth": "sinker", "abyss_eel": "sinker", "whale_fall": "sinker", "lantern_dragon": "sinker",
	# 突进：短停长冲，band 一下就窜出去
	"perch": "dart", "gar": "dart", "oarfish": "dart", "lake_lord": "dart",
	"siren": "dart", "time_scale": "dart", "counter_carp": "dart",
	# 其余（megamouth/ghost_koi/arowana/kun/…）走 mixed：停与动各半
}

## 体型修正（v1 §2.4，叠乘；T 已退役 → fill 倍率：越大越难涨）
## 体型修正（叠乘；T 已退役 → fill 倍率：越大越难涨）
const SIZE_MULT := {
	"S": {"fill": 1.10, "w": 1.15}, "M": {"fill": 1.00, "w": 1.00},
	"L": {"fill": 0.90, "w": 0.88}, "XL": {"fill": 0.80, "w": 0.78},
}
const SIZE_ZH := {"S": "小型", "M": "中型", "L": "大型", "XL": "巨型"}
## 进度制兜底上限：正常一局 5~25s，超过就按超时收尾（防挂机/极端参数）
const TRACK_TIMEOUT_S := 90.0

# ---------------------------------------------------------------- 3D 模型映射（素材方案 §3/§5）
## species_id → {model: Quaternius 模型名, scale: 体型档, tint?: 十六进制, alpha?, len?: 体长覆盖}
## 模型文件在 res://assets/fishing/models/<model>.fbx（CC0，见 assets/fishing/LICENSE.md）。
## 缺 model 键 = C 级无匹配 → make_fish 走半透明椭球剪影（神秘感反而合适）。
## 只改本表：模型名/染色/体型档一律在这里，别散落到场景代码。
const MODEL_MAP := {
	"crucian": {"model": "Tetra", "scale": "S"},
	"bleak": {"model": "CardinalFish", "scale": "S"},
	"perch": {"model": "RedSnapper", "scale": "M"},
	"bream": {"model": "ButterflyFish", "scale": "M"},
	"red_carp": {"model": "Koi", "scale": "M"},
	"catfish": {"model": "ArmoredCatfish", "scale": "L"},
	"culter": {"model": "Tang", "scale": "M"},
	"bluegill": {"model": "BlueGoldfish", "scale": "S"},
	"crab": {"scale": "S"},
	"lantern": {"model": "Anglerfish", "scale": "M"},
	"sturgeon": {"model": "Humphead", "scale": "L", "tint": "8a9aa8"},
	"sucker": {"model": "FlowerHorn", "scale": "M"},
	"salamander": {"scale": "L"},
	"shad": {"model": "Tuna", "scale": "M"},
	"knife": {"model": "Betta", "scale": "S", "tint": "dfe6ea"},
	"gar": {"model": "Swordfish", "scale": "L", "tint": "6b7a4a"},
	"oarfish": {"scale": "XL"},
	"coelacanth": {"model": "CoralGrouper", "scale": "L", "tint": "4a5560"},
	"megamouth": {"model": "Shark", "scale": "XL"},
	"dunkleosteus": {"model": "GoblinShark", "scale": "XL", "tint": "7a6f62"},
	"megalodon": {"model": "Shark", "scale": "XL", "len": 3.5, "tint": "3c4046"},
	"helicoprion": {"model": "GoblinShark", "scale": "L", "tint": "8a5a44"},
	"xiphactinus": {"model": "Swordfish", "scale": "L", "tint": "4f6f8f"},
	"dinichthys": {"model": "Humphead", "scale": "L", "tint": "5f5146"},
	"lepidotes": {"model": "Cowfish", "scale": "M"},
	"moonfish": {"model": "Sunfish", "scale": "L", "tint": "e6edf2"},
	"ghost_koi": {"model": "Koi", "scale": "L", "tint": "7fd6d0", "alpha": 0.55},
	"lake_lord": {"model": "BlackLionFish", "scale": "XL"},
	"arowana": {"model": "ParrotFish", "scale": "L", "tint": "3fae7a"},
	"abyss_eel": {"scale": "XL"},
	"mirror_koi": {"model": "Goldfish", "scale": "M", "tint": "eef2f5"},
	"dream_catfish": {"model": "ArmoredCatfish", "scale": "L", "tint": "b79be0"},
	"lantern_dragon": {"model": "Lionfish", "scale": "L"},
	"star_ray": {"model": "Flatfish", "scale": "L", "tint": "2a3f6a"},
	"kun": {"scale": "XL"},
	"siren": {"model": "RoyalGramma", "scale": "M"},
	"time_scale": {"model": "ZebraClownFish", "scale": "S"},
	"whale_fall": {"scale": "XL"},
	"counter_carp": {"model": "BlueTang", "scale": "M"},
}
## 归一化后的标准体长（世界单位；make_fish 按包围盒最长边缩到这个值）
const MODEL_SCALE := {"S": 0.5, "M": 0.9, "L": 1.4, "XL": 2.2}

## 出现概率（无饵加成，v1 §4.3）
const RARITY_PROB := {
	"common": 0.55, "uncommon": 0.25, "rare": 0.13,
	"epic": 0.05, "legendary": 0.010, "mythic": 0.002,
}

# ---------------------------------------------------------------- 经济
## 售价 / 鱼拓（v1 §4.2）；新种首钓奖金按裁决 10 降一个数量级（v2 §3.5）。
## 2026-12-16 实测整改（批 4）：普通鱼（common）卖 1 金币毫无存在感 → **common 只走放生**
## （sellable() 判 false，PRICE.common 留 0 占位）；金币收益交给打捞物与 uncommon 及以上。
const PRICE := {"common": 0, "uncommon": 4, "rare": 15, "epic": 60, "legendary": 300, "mythic": 1200}
const POINTS := {"common": 2, "uncommon": 5, "rare": 15, "epic": 45, "legendary": 150, "mythic": 500}
const NEW_BONUS := {"common": 1, "uncommon": 4, "rare": 15, "epic": 60, "legendary": 300, "mythic": 1200}
const STAR_MULT: Array[float] = [1.0, 1.3, 1.8]
const WEIGHT_MULT_LO := 0.5
const WEIGHT_MULT_HI := 2.5

## 钓具（v1 §4.4，鱼拓购买，每级 20/60/150/400；v2 §2.1 钓竿满级 hook_lag 0.05）
const GEAR := {
	"rod": {"name": "钓竿", "desc": "钩子更跟手（惯性延迟 −15%/级）", "per": 0.15, "max": 4},
	"line": {"name": "鱼线", "desc": "脱带容忍 +12%/级", "per": 0.12, "max": 4},
	"hook": {"name": "鱼钩", "desc": "绿带更宽 +8%/级", "per": 0.08, "max": 4},
}
const GEAR_COST: Array[int] = [20, 60, 150, 400]
const CREEL_CAP := 8            # 鱼护容量（v1 §4.5 调参旋钮之一）
const GIFT_DAILY_CAP := 3       # 送她每日上限（裁决 5）

# ---------------------------------------------------------------- 钓场 / 鱼饵 / 配方 / 物品
## 钓场解锁（v1 §4.4，鱼拓支付）
## 2026-12-16 实测整改（批 4）：首个解锁的「湖」300 鱼拓 ≈ 100 条杂鱼、一个多小时才够 →
## 降为 90 鱼拓（≈ 30 条溪流杂鱼放生 / 8~12 分钟，报告建议区间 80~100）。
const SPOTS: Array[Dictionary] = [
	{"id": "stream", "name": "溪流", "cost": 0, "desc": "浅水小鱼，练手的地方", "speed": 1.0},
	{"id": "lake", "name": "湖", "cost": 90, "desc": "鱼种渐多，偶有大物", "speed": 0.92},
	{"id": "deep", "name": "深潭", "cost": 1500, "desc": "保护种与幻想种出没", "speed": 0.86},
	{"id": "sea", "name": "远海", "cost": 6000, "desc": "巨物与深海传说", "speed": 0.80},
	{"id": "old", "name": "旧日深潭", "cost": 20000, "desc": "灭绝种与神话种", "speed": 0.72},
]

## 鱼饵（v2 §3.1；用对 ×3 / 用错 ×0.35 / 万能 ×1.5；price=0 表示免费无限）
const BAIT_PREF_MULT := 3.0
const BAIT_WRONG_MULT := 0.35
const BAIT_OMNI_MULT := 1.5
const BAITS: Array[Dictionary] = [
	{"id": "dough", "name": "面团", "price": 0, "src": "free", "speed": 1.0},
	{"id": "worm", "name": "蚯蚓", "price": 20, "src": "shop", "speed": 0.88},
	{"id": "corn", "name": "玉米粒", "price": 30, "src": "shop", "speed": 0.86},
	{"id": "shrimp", "name": "河虾", "price": 60, "src": "shop", "speed": 0.82},
	{"id": "lure", "name": "拟饵", "price": 120, "src": "shop", "speed": 0.78},
	{"id": "glow", "name": "夜光饵", "price": 300, "src": "shop", "speed": 0.70},
	{"id": "ferment", "name": "发酵饵", "price": 0, "src": "craft"},
	{"id": "liver", "name": "鱼肝饵", "price": 0, "src": "craft"},
	{"id": "bone", "name": "骨粉饵", "price": 0, "src": "craft"},
	{"id": "star", "name": "星屑饵", "price": 0, "src": "craft"},
	{"id": "timesand", "name": "时之砂", "price": 0, "src": "craft"},
	{"id": "omni", "name": "万能饵", "price": 0, "src": "reward", "speed": 0.66},
]

## 合成配方（v2 §3.2；ingredient: fish_common=任意普通鱼 / fish_M / fish_L / fish_epic）
const RECIPES: Array[Dictionary] = [
	{"id": "ferment", "out": "ferment", "n": 1,
		"needs": [{"k": "fish_common", "n": 3}], "desc": "杂鱼 ×3"},
	{"id": "liver", "out": "liver", "n": 1,
		"needs": [{"k": "fish_L", "n": 1}, {"k": "fish_M", "n": 2}], "desc": "L 鱼 ×1 + M 鱼 ×2"},
	{"id": "bone", "out": "bone", "n": 1,
		"needs": [{"k": "bone_mat", "n": 2}], "desc": "兽骨 ×2"},
	{"id": "star", "out": "star", "n": 1,
		"needs": [{"k": "star_sand", "n": 3}, {"k": "fish_epic", "n": 1}], "desc": "星砂 ×3 + epic 鱼 ×1"},
	{"id": "timesand", "out": "timesand", "n": 1,
		"needs": [{"k": "old_shard", "n": 5}], "desc": "旧日残片 ×5"},
]

## 打捞物（v2 §3.3；走同一套追带，common~rare 档参数）
const ITEMS: Array[Dictionary] = [
	{"id": "shoe", "name": "破鞋", "cat": "trash", "coins": 1, "points": 0, "gift": false},
	{"id": "bottle", "name": "塑料瓶", "cat": "trash", "coins": 1, "points": 0, "gift": false},
	{"id": "can", "name": "罐头", "cat": "trash", "coins": 1, "points": 0, "gift": false},
	{"id": "bone_mat", "name": "兽骨", "cat": "material", "coins": 0, "points": 0, "gift": false},
	{"id": "star_sand", "name": "星砂", "cat": "material", "coins": 0, "points": 0, "gift": false},
	{"id": "old_shard", "name": "旧日残片", "cat": "material", "coins": 0, "points": 0, "gift": false},
	{"id": "coin_pouch", "name": "沉船钱袋", "cat": "relic", "coins": 120, "points": 0, "gift": false},
	{"id": "drift_bottle", "name": "漂流瓶", "cat": "relic", "coins": 0, "points": 30, "gift": false},
	{"id": "old_coin", "name": "古币", "cat": "relic", "coins": 60, "points": 0, "gift": false},
	{"id": "pearl", "name": "珍珠", "cat": "treasure", "coins": 400, "points": 0, "gift": true},
	{"id": "coral", "name": "珊瑚", "cat": "treasure", "coins": 250, "points": 0, "gift": true},
	{"id": "amber", "name": "琥珀", "cat": "treasure", "coins": 600, "points": 0, "gift": true},
	{"id": "dex_page", "name": "图鉴残页", "cat": "special", "coins": 0, "points": 20, "gift": false},
]
const ITEM_CAT_ZH := {"trash": "垃圾", "material": "材料", "relic": "遗物",
		"treasure": "珍宝", "special": "特殊"}
const ITEM_CHANCE := 0.15       # 每次咬钩是打捞物而非鱼的概率【提案】

# ---------------------------------------------------------------- 鱼种表（v1 §5.3，39 种）
## cat: living 现生 / extinct 灭绝 / fantasy 幻想；protected=保护种（只能放生）；
## invasive=入侵种（强制上报）；wmin/wmax/std 为【提案】重量（kg），后端可覆盖。
const SPECIES: Array[Dictionary] = [
	# —— 现生种 19 ——
	{"id": "crucian", "name": "银鳞鲫", "cat": "living", "rarity": "common", "size": "S",
		"spots": ["stream"], "wmin": 0.1, "wmax": 0.8, "std": 0.3, "baits": ["dough", "corn"],
		"desc": "最常见的溪鱼，鳞片在浅水里闪银光。"},
	{"id": "bleak", "name": "白条", "cat": "living", "rarity": "common", "size": "S",
		"spots": ["stream"], "wmin": 0.02, "wmax": 0.2, "std": 0.08, "baits": ["dough"],
		"desc": "成群结队，咬钩快得像在抢。"},
	{"id": "perch", "name": "黑背鲈", "cat": "living", "rarity": "common", "size": "M",
		"spots": ["stream", "lake"], "wmin": 0.3, "wmax": 2.5, "std": 1.0, "baits": ["worm", "shrimp"],
		"desc": "背上一道黑纹，性情凶猛。"},
	{"id": "bream", "name": "大鳍鳊", "cat": "living", "rarity": "common", "size": "M",
		"spots": ["stream", "lake"], "wmin": 0.2, "wmax": 1.8, "std": 0.8, "baits": ["dough", "corn"],
		"desc": "侧扁的身子，鳍大得像帆。"},
	{"id": "red_carp", "name": "红鲤", "cat": "living", "rarity": "uncommon", "size": "M",
		"spots": ["lake"], "wmin": 0.8, "wmax": 6.0, "std": 2.5, "baits": ["worm", "corn"],
		"desc": "通体橙红，钓上来像捞起一团火。"},
	{"id": "catfish", "name": "巨鲶", "cat": "living", "rarity": "uncommon", "size": "L",
		"spots": ["lake", "deep"], "wmin": 3.0, "wmax": 40.0, "std": 12.0, "baits": ["worm", "lure"],
		"desc": "胡须比手指还长，咬住就不松口。"},
	{"id": "culter", "name": "翘嘴鲌", "cat": "living", "rarity": "uncommon", "size": "M",
		"spots": ["lake"], "wmin": 0.5, "wmax": 5.0, "std": 2.0, "baits": ["worm", "lure"],
		"desc": "嘴往上翘，冲刺时把水面划出一道线。"},
	{"id": "bluegill", "name": "蓝鳃太阳鱼", "cat": "living", "rarity": "rare", "size": "S",
		"spots": ["stream", "lake"], "wmin": 0.1, "wmax": 0.6, "std": 0.3, "baits": ["shrimp"],
		"desc": "鳃盖上一抹蓝，个头小脾气大。"},
	{"id": "crab", "name": "河蟹", "cat": "living", "rarity": "rare", "size": "S",
		"spots": ["lake"], "wmin": 0.05, "wmax": 0.4, "std": 0.2, "baits": ["shrimp"],
		"desc": "不是鱼，是夹住鱼饵不放的蟹。"},
	{"id": "lantern", "name": "提灯鮟鱇", "cat": "living", "rarity": "rare", "size": "M",
		"spots": ["deep", "sea"], "wmin": 1.0, "wmax": 12.0, "std": 5.0, "baits": ["glow"],
		"desc": "头顶一盏小灯，在黑暗里钓鱼。"},
	{"id": "sturgeon", "name": "中华鲟", "cat": "living", "rarity": "epic", "size": "L",
		"spots": ["deep"], "wmin": 20.0, "wmax": 200.0, "std": 80.0, "baits": ["shrimp", "liver"],
		"protected": true, "desc": "活化石级的古老鱼种，受保护，只能放生。"},
	{"id": "sucker", "name": "胭脂鱼", "cat": "living", "rarity": "epic", "size": "M",
		"spots": ["deep"], "wmin": 2.0, "wmax": 15.0, "std": 7.0, "baits": ["ferment"],
		"protected": true, "desc": "体色如胭脂，受保护，只能放生。"},
	{"id": "salamander", "name": "大鲵", "cat": "living", "rarity": "epic", "size": "L",
		"spots": ["deep"], "wmin": 5.0, "wmax": 50.0, "std": 20.0, "baits": ["liver"],
		"protected": true, "desc": "两栖的深潭隐士，受保护，只能放生。"},
	{"id": "shad", "name": "鲥鱼", "cat": "living", "rarity": "rare", "size": "M",
		"spots": ["sea"], "wmin": 0.8, "wmax": 4.0, "std": 2.0, "baits": ["ferment"],
		"protected": true, "desc": "每年按时令洄游，受保护，只能放生。"},
	{"id": "knife", "name": "刀鲚", "cat": "living", "rarity": "rare", "size": "S",
		"spots": ["sea"], "wmin": 0.05, "wmax": 0.3, "std": 0.15, "baits": ["ferment"],
		"protected": true, "desc": "身形薄如刀刃，受保护，只能放生。"},
	{"id": "gar", "name": "鳄雀鳝", "cat": "living", "rarity": "epic", "size": "L",
		"spots": ["lake", "deep"], "wmin": 10.0, "wmax": 80.0, "std": 35.0, "baits": ["lure"],
		"invasive": true, "desc": "入侵种，凶猛无天敌，钓到必须上报。"},
	{"id": "oarfish", "name": "皇带鱼", "cat": "living", "rarity": "legendary", "size": "XL",
		"spots": ["sea"], "wmin": 40.0, "wmax": 300.0, "std": 120.0, "baits": ["glow"],
		"desc": "银白的长带，传说它一出现就要地震。"},
	{"id": "coelacanth", "name": "腔棘鱼", "cat": "living", "rarity": "legendary", "size": "L",
		"spots": ["deep", "old"], "wmin": 30.0, "wmax": 120.0, "std": 60.0, "baits": ["glow", "liver"],
		"desc": "本该灭绝的活化石，肉鳍像四肢。"},
	{"id": "megamouth", "name": "巨口鲨", "cat": "living", "rarity": "legendary", "size": "XL",
		"spots": ["sea"], "wmin": 200.0, "wmax": 900.0, "std": 500.0, "baits": ["glow"],
		"desc": "张开的嘴能吞下一辆车。"},
	# —— 灭绝种 6 ——
	{"id": "dunkleosteus", "name": "邓氏鱼", "cat": "extinct", "era": "泥盆纪晚期",
		"rarity": "mythic", "size": "XL", "spots": ["old"], "wmin": 500.0, "wmax": 2000.0, "std": 1000.0,
		"baits": ["bone"], "desc": "披着骨板的远古猎手，咬合力冠绝古今。"},
	{"id": "megalodon", "name": "巨齿鲨", "cat": "extinct", "era": "中新世—上新世",
		"rarity": "mythic", "size": "XL", "spots": ["old"], "wmin": 5000.0, "wmax": 30000.0, "std": 15000.0,
		"baits": ["bone"], "desc": "牙齿像手掌一样大的海中暴君。"},
	{"id": "helicoprion", "name": "旋齿鲨", "cat": "extinct", "era": "二叠纪",
		"rarity": "legendary", "size": "L", "spots": ["old"], "wmin": 100.0, "wmax": 400.0, "std": 200.0,
		"baits": ["bone"], "desc": "下颌长着一圈螺旋齿，像一把圆锯。"},
	{"id": "xiphactinus", "name": "剑射鱼", "cat": "extinct", "era": "白垩纪晚期",
		"rarity": "epic", "size": "L", "spots": ["old"], "wmin": 60.0, "wmax": 300.0, "std": 150.0,
		"baits": ["bone"], "desc": "白垩纪的猎食者，胃里常能发现整条鱼。"},
	{"id": "dinichthys", "name": "恐鱼", "cat": "extinct", "era": "泥盆纪晚期",
		"rarity": "epic", "size": "L", "spots": ["old"], "wmin": 80.0, "wmax": 350.0, "std": 180.0,
		"baits": ["bone"], "desc": "邓氏鱼的近亲，同样披甲带刃。"},
	{"id": "lepidotes", "name": "鳞齿鱼", "cat": "extinct", "era": "中生代",
		"rarity": "rare", "size": "M", "spots": ["old"], "wmin": 1.0, "wmax": 8.0, "std": 4.0,
		"baits": ["bone"], "desc": "长着厚实珐琅质鳞片的古代小鱼。"},
	# —— 幻想种 14 ——
	{"id": "moonfish", "name": "银月鱼", "cat": "fantasy", "rarity": "epic", "size": "L",
		"spots": ["lake", "deep"], "wmin": 8.0, "wmax": 40.0, "std": 20.0, "baits": ["star"],
		"desc": "鳞片映着月光，夜里才浮上来。"},
	{"id": "ghost_koi", "name": "幽冥锦鲤", "cat": "fantasy", "rarity": "epic", "size": "L",
		"spots": ["deep"], "wmin": 6.0, "wmax": 30.0, "std": 15.0, "baits": ["star"],
		"desc": "半透明的锦鲤，据说能带着记忆游过忘川。"},
	{"id": "lake_lord", "name": "湖主黑鱼", "cat": "fantasy", "rarity": "epic", "size": "XL",
		"spots": ["deep"], "wmin": 20.0, "wmax": 90.0, "std": 45.0, "baits": ["star"],
		"desc": "整片深潭的账都记在它身上。"},
	{"id": "arowana", "name": "翡翠龙鱼", "cat": "fantasy", "rarity": "legendary", "size": "L",
		"spots": ["lake", "deep"], "wmin": 15.0, "wmax": 60.0, "std": 30.0, "baits": ["star"],
		"desc": "鳞如翡翠，触须似龙。"},
	{"id": "abyss_eel", "name": "深渊鳗", "cat": "fantasy", "rarity": "legendary", "size": "XL",
		"spots": ["sea"], "wmin": 60.0, "wmax": 260.0, "std": 120.0, "baits": ["star"],
		"desc": "身体里流淌着幽蓝的光。"},
	{"id": "mirror_koi", "name": "镜鲤", "cat": "fantasy", "rarity": "epic", "size": "M",
		"spots": ["lake"], "wmin": 3.0, "wmax": 14.0, "std": 7.0, "baits": ["star"],
		"desc": "鳞片大如镜面，能照见人影。"},
	{"id": "dream_catfish", "name": "梦貘鲶", "cat": "fantasy", "rarity": "rare", "size": "L",
		"spots": ["deep"], "wmin": 10.0, "wmax": 45.0, "std": 22.0, "baits": ["star"],
		"desc": "专吃别人的梦，钓上来会让人犯困。"},
	{"id": "lantern_dragon", "name": "灯龙鱼", "cat": "fantasy", "rarity": "legendary", "size": "L",
		"spots": ["sea"], "wmin": 20.0, "wmax": 90.0, "std": 45.0, "baits": ["star"],
		"desc": "一串发光鳍棘，像提着灯笼巡海。"},
	{"id": "star_ray", "name": "星屑鳐", "cat": "fantasy", "rarity": "legendary", "size": "L",
		"spots": ["sea"], "wmin": 25.0, "wmax": 110.0, "std": 55.0, "baits": ["star"],
		"desc": "背上的斑点像把银河拓了下来。"},
	{"id": "kun", "name": "鲲（幼体）", "cat": "fantasy", "rarity": "mythic", "size": "XL",
		"spots": ["old"], "wmin": 800.0, "wmax": 4000.0, "std": 2000.0, "baits": ["timesand", "star"],
		"desc": "北冥有鱼，其名为鲲——这只是幼体。"},
	{"id": "siren", "name": "塞壬之歌", "cat": "fantasy", "rarity": "mythic", "size": "M",
		"spots": ["sea"], "wmin": 5.0, "wmax": 30.0, "std": 15.0, "baits": ["star"],
		"desc": "咬钩时能听见一段旋律，千万别跟着哼。"},
	{"id": "time_scale", "name": "时之鳞", "cat": "fantasy", "rarity": "mythic", "size": "S",
		"spots": ["old"], "wmin": 0.01, "wmax": 0.1, "std": 0.05, "baits": ["timesand"],
		"desc": "每片鳞都记着一天，脱落的那片会重演。"},
	{"id": "whale_fall", "name": "鲸落守望者", "cat": "fantasy", "rarity": "mythic", "size": "XL",
		"spots": ["old"], "wmin": 1000.0, "wmax": 5000.0, "std": 2500.0, "baits": ["timesand"],
		"desc": "一鲸落，万物生——它是那片绿洲的看守。"},
	{"id": "counter_carp", "name": "逆流之鲤", "cat": "fantasy", "rarity": "mythic", "size": "M",
		"spots": ["old"], "wmin": 3.0, "wmax": 20.0, "std": 10.0, "baits": ["timesand"],
		"desc": "永远逆着水游，据说跃过龙门的那条就是它。"},
]
const CAT_ZH := {"living": "现生种", "extinct": "灭绝种", "fantasy": "幻想种"}

# ---------------------------------------------------------------- 成就（v2 §4，数据驱动）
## stat: 触发用的统计键；need: 阈值；reward_points: 鱼拓；reward_bait: 专属饵奖励
const ACHIEVEMENTS: Array[Dictionary] = [
	{"id": "dex_10", "name": "图鉴 10 种", "stat": "dex_unlocked", "need": 10, "points": 50},
	{"id": "dex_20", "name": "图鉴 20 种", "stat": "dex_unlocked", "need": 20, "points": 150},
	{"id": "dex_30", "name": "图鉴 30 种", "stat": "dex_unlocked", "need": 30, "points": 400},
	{"id": "dex_39", "name": "图鉴全 39 种", "stat": "dex_unlocked", "need": 39, "points": 2000},
	{"id": "perfect_1", "name": "首次完美捕获", "stat": "perfect_count", "need": 1, "points": 30,
		"bait": "omni", "bait_n": 5},
	{"id": "catch_100", "name": "累计 100 条", "stat": "total_caught", "need": 100, "points": 50},
	{"id": "catch_500", "name": "累计 500 条", "stat": "total_caught", "need": 500, "points": 200},
	{"id": "catch_1000", "name": "累计 1000 条", "stat": "total_caught", "need": 1000, "points": 800},
	{"id": "heavy_10", "name": "单条破 10 kg", "stat": "max_weight", "need": 10.0, "points": 40},
	{"id": "heavy_20", "name": "单条破 20 kg", "stat": "max_weight", "need": 20.0, "points": 120},
	{"id": "streak_10", "name": "连续 10 条不跑鱼", "stat": "best_streak", "need": 10, "points": 60},
	{"id": "legendary_1", "name": "首条传说", "stat": "legendary_count", "need": 1, "points": 200},
	{"id": "mythic_1", "name": "首条神话", "stat": "mythic_count", "need": 1, "points": 1000},
	{"id": "salvage_50", "name": "打捞 50 件", "stat": "items_salvaged", "need": 50, "points": 40},
	{"id": "chest_10", "name": "开启 10 个宝箱", "stat": "chests_opened", "need": 10, "points": 80},
	{"id": "gift_10", "name": "送她 10 条鱼", "stat": "gifts", "need": 10, "points": 30},
	{"id": "share_10", "name": "分享 10 次", "stat": "shares", "need": 10, "points": 30},
]

# ================================================================ 纯函数
static func species(id: String) -> Dictionary:
	for s in SPECIES:
		if str(s["id"]) == id:
			return s
	return {}


static func species_by_cat(cat: String) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for s in SPECIES:
		if str(s["cat"]) == cat:
			out.append(s)
	return out


static func bait(id: String) -> Dictionary:
	for b in BAITS:
		if str(b["id"]) == id:
			return b
	return {}


static func item(id: String) -> Dictionary:
	for it in ITEMS:
		if str(it["id"]) == id:
			return it
	return {}


static func spot(id: String) -> Dictionary:
	for s in SPOTS:
		if str(s["id"]) == id:
			return s
	return {}


static func rarity_zh(r: String) -> String:
	return str(RARITY_ZH.get(r, r))


static func rarity_color(r: String) -> Color:
	return Color(str(RARITY_HEX.get(r, "8e8e93")))


static func cat_zh(c: String) -> String:
	return str(CAT_ZH.get(c, c))


## 进度制追带参数（无固定秒数：fill/drain 决定时长，表现说了算）
## species_id 决定鱼性（BEHAVIOR），钓具按 v1 §4.4 微调带宽与钩子延迟。
static func track_params(rarity: String, size_tier: String = "M",
		gear: Dictionary = {}, species_id: String = "") -> Dictionary:
	var base: Dictionary = RARITY_TRACK.get(rarity, RARITY_TRACK["common"])
	var sz: Dictionary = SIZE_MULT.get(size_tier, SIZE_MULT["M"])
	var rod := clampi(int(gear.get("rod", 0)), 0, 4)
	var line := clampi(int(gear.get("line", 0)), 0, 4)
	var hook := clampi(int(gear.get("hook", 0)), 0, 4)
	var w := float(base["w"]) * float(sz["w"]) * (1.0 + 0.08 * hook)
	var behavior := behavior_of(species_id)
	# 鱼性修正：smooth 更宽容、dart 更凶，sinker/floater 只动绿带走向（在 Track 内）
	var fill := float(base["fill"]) * float(sz["fill"])
	var drain := float(base["drain"])
	match behavior:
		"smooth":
			fill *= 1.05
			drain *= 0.90
		"dart":
			fill *= 0.92
			drain *= 1.10
	return {
		"rarity": rarity, "size": size_tier, "species_id": species_id, "behavior": behavior,
		"w": clampf(w, 0.05, 0.90),
		"fill_rate": fill, "drain_rate": drain,
		"timeout": TRACK_TIMEOUT_S,
		"dwell_min": float(base["dwell_min"]), "dwell_max": float(base["dwell_max"]),
		"band_speed": float(base["speed"]),
		"telegraph": float(base["telegraph"]),
		"tension_s": 3.0 * (1.0 + 0.12 * line),
		"hook_lag": lerpf(0.12, 0.05, rod / 4.0),
	}


static func behavior_of(species_id: String) -> String:
	return str(SPECIES_BEHAVIOR.get(species_id, "mixed"))


## 硬校验（v2 §2.1：power_max_down ≥ band_speed×1.5；进度制额外校验 fill/drain）
static func validate_track(p: Dictionary) -> Array[String]:
	var errs: Array[String] = []
	var speed := float(p.get("band_speed", 0.0))
	var w := float(p.get("w", 0.0))
	var fill := float(p.get("fill_rate", 0.0))
	var drain := float(p.get("drain_rate", 0.0))
	if speed <= 0.0 or fill <= 0.0:
		errs.append("band_speed/fill_rate 必须为正")
	if drain <= 0.0:
		errs.append("drain_rate 必须为正（带外必须掉进度）")
	if w <= 0.0 or w > 0.90:
		errs.append("绿带宽 w=%.3f 超出 (0, 0.90]" % w)
	if TrackRef.POWER_MAX_DOWN < speed * 1.5 - 0.0001:
		errs.append("power_max_down=%.2f < band_speed×1.5=%.3f（钩子追不上绿带下行）"
				% [TrackRef.POWER_MAX_DOWN, speed * 1.5])
	if float(p.get("hook_lag", 0.12)) <= 0.0:
		errs.append("hook_lag 必须为正")
	if not is_equal_approx(float(p.get("timeout", 0.0)), TRACK_TIMEOUT_S):
		errs.append("timeout 必须等于兜底值 %.0fs（进度制不按秒数收尾）" % TRACK_TIMEOUT_S)
	if not BEHAVIORS.has(str(p.get("behavior", "mixed"))):
		errs.append("behavior 非法：%s" % str(p.get("behavior", "")))
	return errs


## 重量（v1 §4.1：w = wmin + (wmax−wmin)·u^1.8，偏向小个体）
static func roll_weight(sp: Dictionary, rng: RandomNumberGenerator) -> float:
	var lo := float(sp.get("wmin", 0.1))
	var hi := float(sp.get("wmax", 1.0))
	return lo + (hi - lo) * pow(rng.randf(), 1.8)


## 星级（v1 §4.1：按该种重量分位 <0.5→1★ / <0.85→2★ / ≥0.85→3★）
static func stars_for(sp: Dictionary, weight: float) -> int:
	var lo := float(sp.get("wmin", 0.1))
	var hi := float(sp.get("wmax", 1.0))
	var q := clampf((weight - lo) / maxf(hi - lo, 0.0001), 0.0, 1.0)
	if q >= 0.85:
		return 3
	if q >= 0.5:
		return 2
	return 1


static func weight_mult(sp: Dictionary, weight: float) -> float:
	return clampf(weight / maxf(float(sp.get("std", 1.0)), 0.0001), WEIGHT_MULT_LO, WEIGHT_MULT_HI)


static func sell_price(sp: Dictionary, weight: float, stars: int) -> int:
	if not sellable(sp):
		return 0
	var r := str(sp.get("rarity", "common"))
	return int(round(float(PRICE.get(r, 1)) * weight_mult(sp, weight)
			* STAR_MULT[clampi(stars, 1, 3) - 1]))


static func release_points(sp: Dictionary, stars: int) -> int:
	var r := str(sp.get("rarity", "common"))
	return int(round(float(POINTS.get(r, 2)) * STAR_MULT[clampi(stars, 1, 3) - 1]))


static func new_bonus(sp: Dictionary) -> int:
	return int(NEW_BONUS.get(str(sp.get("rarity", "common")), 1))


## 可售（v1 §4.2：保护种 / 灭绝种 / 幻想种不可售）
## 2026-12-16 实测整改（批 4）：普通鱼（common）**只走放生**（换鱼拓），不可出售。
## 后端 games/fishing_solo.py::sellable 同口径（两边必须同时改）。
static func sellable(sp: Dictionary) -> bool:
	if bool(sp.get("protected", false)) or bool(sp.get("invasive", false)):
		return false
	if str(sp.get("cat", "living")) != "living":
		return false
	return str(sp.get("rarity", "common")) != "common"


## 强制上报（入侵种专用：不可放生）
static func report_only(sp: Dictionary) -> bool:
	return bool(sp.get("invasive", false))


## 鱼饵权重倍率（v2 §3.1：用对 ×3 / 用错 ×0.35 / 万能 ×1.5）
static func bait_mult(sp: Dictionary, bait_id: String) -> float:
	if bait_id == "omni":
		return BAIT_OMNI_MULT
	var prefs: Array = sp.get("baits", [])
	if prefs.has(bait_id):
		return BAIT_PREF_MULT
	return BAIT_WRONG_MULT
