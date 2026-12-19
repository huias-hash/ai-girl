"""独钓（solo fishing）后端服务：权威数据表 + 掷鱼/记账纯逻辑 + SQLite 持久化。

来源对齐（只读参考，未改动前端工程）：
- 前端镜像表：``godot-shell-src/scripts/fishing_solo/solo_data.gd``
  （39 物种 / 6 稀有度 / 重量区间 / 价格积分 / 饵表 / 钓具 / 配额）。
  本模块是后端权威表，数值与上述 gd 快照逐键对齐；改数值先改这里。

职责边界：
- 服务端掷骰：稀有度权重、重量区间、体型、是否打捞物、等待秒数、假咬时刻表、
  追带参数全部由服务端给出；前端只做演算，不掷骰。
- 状态落 SQLite（fishing_profile / fishing_dex / fishing_inventory /
  fishing_daily / fishing_catches），断线/重启后从库恢复。
- 本模块零 LLM、零计时器、零线程；DB 读写经注入的 writer/reader（单写队列）。

契约（前端已按此对接，字段名固定）：
- GET  /api/fishing/solo/bootstrap
- POST /api/fishing/solo/cast      {spot, bait, gear_hint?}
- POST /api/fishing/solo/land      {cast_id, outcome, perfect, elapsed_s, in_band_s, chest, size_override?}
- POST /api/fishing/solo/dispose   {fish_id, action: sell|release|report|gift|keep}
- POST /api/fishing/solo/sell|report|gift  {fish_id}（dispose 的兼容别名）
- POST /api/fishing/solo/buy_bait {bait, n}
- POST /api/fishing/solo/buy_gear  {gear}
- POST /api/fishing/solo/unlock_spot {spot}
- POST /api/fishing/solo/craft     {recipe, n}
"""
import json
import logging
import random
import time
from datetime import datetime

logger = logging.getLogger(__name__)

# ======================================================================
# 权威数据表（对齐 solo_data.gd §经济/§钓场/§鱼饵/§鱼种表）
# ======================================================================

RARITY_ORDER = ["common", "uncommon", "rare", "epic", "legendary", "mythic"]

RARITY_ZH = {
    "common": "普通", "uncommon": "优良", "rare": "稀有",
    "epic": "史诗", "legendary": "传说", "mythic": "神话",
}

# 出现概率（无饵加成，gd RARITY_PROB）
RARITY_PROB = {
    "common": 0.55, "uncommon": 0.25, "rare": 0.13,
    "epic": 0.05, "legendary": 0.010, "mythic": 0.002,
}

# 售价 / 积分 / 新种首钓奖金（gd PRICE / POINTS / NEW_BONUS）
# 2026-12-16 批 4：common 只走放生（sellable 判 false，售价占位 0），与 solo_data.gd 同口径。
PRICE = {"common": 0, "uncommon": 4, "rare": 15, "epic": 60,
         "legendary": 300, "mythic": 1200}
POINTS = {"common": 2, "uncommon": 5, "rare": 15, "epic": 45,
          "legendary": 150, "mythic": 500}
NEW_BONUS = {"common": 1, "uncommon": 4, "rare": 15, "epic": 60,
             "legendary": 300, "mythic": 1200}
STAR_MULT = [1.0, 1.3, 1.8]
WEIGHT_MULT_LO = 0.5
WEIGHT_MULT_HI = 2.5

# 追带参数（gd RARITY_TRACK，唯一真源；进度制：fill/drain 起归零速率，无固定时长 T）
RARITY_TRACK = {
    "common": {"w": 0.42, "fill": 0.16, "drain": 0.075, "dwell_min": 3.0,
               "dwell_max": 5.0, "speed": 0.12, "telegraph": 0.60},
    "uncommon": {"w": 0.36, "fill": 0.155, "drain": 0.082, "dwell_min": 2.2,
                 "dwell_max": 3.6, "speed": 0.17, "telegraph": 0.55},
    "rare": {"w": 0.32, "fill": 0.15, "drain": 0.090, "dwell_min": 1.6,
             "dwell_max": 2.6, "speed": 0.20, "telegraph": 0.50},
    "epic": {"w": 0.28, "fill": 0.145, "drain": 0.100, "dwell_min": 1.3,
             "dwell_max": 2.1, "speed": 0.24, "telegraph": 0.45},
    "legendary": {"w": 0.24, "fill": 0.14, "drain": 0.108, "dwell_min": 1.1,
                  "dwell_max": 1.8, "speed": 0.28, "telegraph": 0.40},
    "mythic": {"w": 0.22, "fill": 0.135, "drain": 0.118, "dwell_min": 1.0,
               "dwell_max": 1.7, "speed": 0.32, "telegraph": 0.35},
}

# 体型修正（gd SIZE_MULT：fill/w 倍率，叠乘）
SIZE_MULT = {
    "S": {"fill": 1.10, "w": 1.15},
    "M": {"fill": 1.00, "w": 1.00},
    "L": {"fill": 0.90, "w": 0.88},
    "XL": {"fill": 0.80, "w": 0.78},
}

# 鱼性（behavior）映射（gd 物种归类；未知 species_id 一律落 mixed）
BEHAVIOR_MAP = {
    "smooth": {"crucian", "bream", "red_carp", "bluegill", "shad", "mirror_koi",
               "moonfish", "sucker"},
    "floater": {"bleak", "culter", "knife", "lantern", "star_ray", "dream_catfish"},
    "sinker": {"catfish", "crab", "sturgeon", "salamander", "coelacanth",
               "abyss_eel", "whale_fall", "lantern_dragon"},
    "dart": {"perch", "gar", "oarfish", "lake_lord", "siren", "time_scale",
             "counter_carp"},
}
_BEHAVIOR_BY_SID = {sid: b for b, sids in BEHAVIOR_MAP.items() for sid in sids}

# 鱼性对速率的修正（speed/dwell 倍率由前端 Track.setup 再乘，后端不重复乘）
_BEHAVIOR_RATE = {
    "smooth": {"fill": 1.05, "drain": 0.90},
    "dart": {"fill": 0.92, "drain": 1.10},
}

# 钓具（gd GEAR / GEAR_COST）
GEAR = {
    "rod": {"name": "钓竿", "desc": "钩子更跟手（惯性延迟 −15%/级）", "per": 0.15, "max": 4},
    "line": {"name": "鱼线", "desc": "脱带容忍 +12%/级", "per": 0.12, "max": 4},
    "hook": {"name": "鱼钩", "desc": "绿带更宽 +8%/级", "per": 0.08, "max": 4},
}
GEAR_COST = [20, 60, 150, 400]

# 配额 / 容量（裁决 5 每日送 3 条；物品栏容量按后端契约 caps）
GIFT_DAILY_CAP = 3
# 两级容量：鱼护（本次出钓、待处置）8；物品栏·鱼（留着）20；物品栏·杂物 30；饵 12
CREEL_CAP = 8
FISH_CAP = 20
ITEM_CAP = 30
BAIT_CAP = 12

# 钓场（gd SPOTS）
# 2026-12-16 批 4：湖 300 → 90 鱼拓（与 solo_data.gd SPOTS 同口径）
SPOTS = [
    {"id": "stream", "name": "溪流", "cost": 0, "desc": "浅水小鱼，练手的地方"},
    {"id": "lake", "name": "湖", "cost": 90, "desc": "鱼种渐多，偶有大物"},
    {"id": "deep", "name": "深潭", "cost": 1500, "desc": "保护种与幻想种出没"},
    {"id": "sea", "name": "远海", "cost": 6000, "desc": "巨物与深海传说"},
    {"id": "old", "name": "旧日深潭", "cost": 20000, "desc": "灭绝种与神话种"},
]

# 鱼饵（gd BAITS；price=0 免费无限）
BAITS = [
    {"id": "dough", "name": "面团", "price": 0, "src": "free"},
    {"id": "worm", "name": "蚯蚓", "price": 20, "src": "shop"},
    {"id": "corn", "name": "玉米粒", "price": 30, "src": "shop"},
    {"id": "shrimp", "name": "河虾", "price": 60, "src": "shop"},
    {"id": "lure", "name": "拟饵", "price": 120, "src": "shop"},
    {"id": "glow", "name": "夜光饵", "price": 300, "src": "shop"},
    {"id": "ferment", "name": "发酵饵", "price": 0, "src": "craft"},
    {"id": "liver", "name": "鱼肝饵", "price": 0, "src": "craft"},
    {"id": "bone", "name": "骨粉饵", "price": 0, "src": "craft"},
    {"id": "star", "name": "星屑饵", "price": 0, "src": "craft"},
    {"id": "timesand", "name": "时之砂", "price": 0, "src": "craft"},
    {"id": "omni", "name": "万能饵", "price": 0, "src": "reward"},
]

# 打捞物（gd ITEMS；走同一套追带，common~rare 档参数）
ITEMS = [
    {"id": "shoe", "name": "破鞋", "cat": "trash", "coins": 1, "points": 0, "gift": False},
    {"id": "bottle", "name": "塑料瓶", "cat": "trash", "coins": 1, "points": 0, "gift": False},
    {"id": "can", "name": "罐头", "cat": "trash", "coins": 1, "points": 0, "gift": False},
    {"id": "bone_mat", "name": "兽骨", "cat": "material", "coins": 0, "points": 0, "gift": False},
    {"id": "star_sand", "name": "星砂", "cat": "material", "coins": 0, "points": 0, "gift": False},
    {"id": "old_shard", "name": "旧日残片", "cat": "material", "coins": 0, "points": 0, "gift": False},
    {"id": "coin_pouch", "name": "沉船钱袋", "cat": "relic", "coins": 120, "points": 0, "gift": False},
    {"id": "drift_bottle", "name": "漂流瓶", "cat": "relic", "coins": 0, "points": 30, "gift": False},
    {"id": "old_coin", "name": "古币", "cat": "relic", "coins": 60, "points": 0, "gift": False},
    {"id": "pearl", "name": "珍珠", "cat": "treasure", "coins": 400, "points": 0, "gift": True},
    {"id": "coral", "name": "珊瑚", "cat": "treasure", "coins": 250, "points": 0, "gift": True},
    {"id": "amber", "name": "琥珀", "cat": "treasure", "coins": 600, "points": 0, "gift": True},
    {"id": "dex_page", "name": "图鉴残页", "cat": "special", "coins": 0, "points": 20, "gift": False},
]

# 合成配方（gd RECIPES；ingredient: fish_common=任意普通鱼 / fish_M / fish_L / fish_epic，
# 其余 bone_mat/star_sand/old_shard 走物品袋）
RECIPES = [
    {"id": "ferment", "out": "ferment", "n": 1,
     "needs": [{"k": "fish_common", "n": 3}], "desc": "杂鱼 ×3"},
    {"id": "liver", "out": "liver", "n": 1,
     "needs": [{"k": "fish_L", "n": 1}, {"k": "fish_M", "n": 2}], "desc": "L 鱼 ×1 + M 鱼 ×2"},
    {"id": "bone", "out": "bone", "n": 1,
     "needs": [{"k": "bone_mat", "n": 2}], "desc": "兽骨 ×2"},
    {"id": "star", "out": "star", "n": 1,
     "needs": [{"k": "star_sand", "n": 3}, {"k": "fish_epic", "n": 1}],
     "desc": "星砂 ×3 + epic 鱼 ×1"},
    {"id": "timesand", "out": "timesand", "n": 1,
     "needs": [{"k": "old_shard", "n": 5}], "desc": "旧日残片 ×5"},
]

# 鱼饵权重倍率（gd BAIT_PREF_MULT / BAIT_WRONG_MULT / BAIT_OMNI_MULT）
BAIT_PREF_MULT = 3.0
BAIT_WRONG_MULT = 0.35
BAIT_OMNI_MULT = 1.5
ITEM_CHANCE = 0.15  # 每次咬钩是打捞物而非鱼的概率（gd ITEM_CHANCE，提案值）

# 鱼种表（gd SPECIES，39 种；wmin/wmax/std 单位 kg）
SPECIES = {
    # —— 现生种 19 ——
    "crucian": {"name": "银鳞鲫", "cat": "living", "rarity": "common", "size": "S",
                "spots": ["stream"], "wmin": 0.1, "wmax": 0.8, "std": 0.3,
                "baits": ["dough", "corn"], "desc": "最常见的溪鱼，鳞片在浅水里闪银光。"},
    "bleak": {"name": "白条", "cat": "living", "rarity": "common", "size": "S",
              "spots": ["stream"], "wmin": 0.02, "wmax": 0.2, "std": 0.08,
              "baits": ["dough"], "desc": "成群结队，咬钩快得像在抢。"},
    "perch": {"name": "黑背鲈", "cat": "living", "rarity": "common", "size": "M",
              "spots": ["stream", "lake"], "wmin": 0.3, "wmax": 2.5, "std": 1.0,
              "baits": ["worm", "shrimp"], "desc": "背上一道黑纹，性情凶猛。"},
    "bream": {"name": "大鳍鳊", "cat": "living", "rarity": "common", "size": "M",
              "spots": ["stream", "lake"], "wmin": 0.2, "wmax": 1.8, "std": 0.8,
              "baits": ["dough", "corn"], "desc": "侧扁的身子，鳍大得像帆。"},
    "red_carp": {"name": "红鲤", "cat": "living", "rarity": "uncommon", "size": "M",
                 "spots": ["lake"], "wmin": 0.8, "wmax": 6.0, "std": 2.5,
                 "baits": ["worm", "corn"], "desc": "通体橙红，钓上来像捞起一团火。"},
    "catfish": {"name": "巨鲶", "cat": "living", "rarity": "uncommon", "size": "L",
                "spots": ["lake", "deep"], "wmin": 3.0, "wmax": 40.0, "std": 12.0,
                "baits": ["worm", "lure"], "desc": "胡须比手指还长，咬住就不松口。"},
    "culter": {"name": "翘嘴鲌", "cat": "living", "rarity": "uncommon", "size": "M",
               "spots": ["lake"], "wmin": 0.5, "wmax": 5.0, "std": 2.0,
               "baits": ["worm", "lure"], "desc": "嘴往上翘，冲刺时把水面划出一道线。"},
    "bluegill": {"name": "蓝鳃太阳鱼", "cat": "living", "rarity": "rare", "size": "S",
                 "spots": ["stream", "lake"], "wmin": 0.1, "wmax": 0.6, "std": 0.3,
                 "baits": ["shrimp"], "desc": "鳃盖上一抹蓝，个头小脾气大。"},
    "crab": {"name": "河蟹", "cat": "living", "rarity": "rare", "size": "S",
             "spots": ["lake"], "wmin": 0.05, "wmax": 0.4, "std": 0.2,
             "baits": ["shrimp"], "desc": "不是鱼，是夹住鱼饵不放的蟹。"},
    "lantern": {"name": "提灯鮟鱇", "cat": "living", "rarity": "rare", "size": "M",
                "spots": ["deep", "sea"], "wmin": 1.0, "wmax": 12.0, "std": 5.0,
                "baits": ["glow"], "desc": "头顶一盏小灯，在黑暗里钓鱼。"},
    "sturgeon": {"name": "中华鲟", "cat": "living", "rarity": "epic", "size": "L",
                 "spots": ["deep"], "wmin": 20.0, "wmax": 200.0, "std": 80.0,
                 "baits": ["shrimp", "liver"], "protected": True,
                 "desc": "活化石级的古老鱼种，受保护，只能放生。"},
    "sucker": {"name": "胭脂鱼", "cat": "living", "rarity": "epic", "size": "M",
               "spots": ["deep"], "wmin": 2.0, "wmax": 15.0, "std": 7.0,
               "baits": ["ferment"], "protected": True,
               "desc": "体色如胭脂，受保护，只能放生。"},
    "salamander": {"name": "大鲵", "cat": "living", "rarity": "epic", "size": "L",
                    "spots": ["deep"], "wmin": 5.0, "wmax": 50.0, "std": 20.0,
                    "baits": ["liver"], "protected": True,
                    "desc": "两栖的深潭隐士，受保护，只能放生。"},
    "shad": {"name": "鲥鱼", "cat": "living", "rarity": "rare", "size": "M",
             "spots": ["sea"], "wmin": 0.8, "wmax": 4.0, "std": 2.0,
             "baits": ["ferment"], "protected": True,
             "desc": "每年按时令洄游，受保护，只能放生。"},
    "knife": {"name": "刀鲚", "cat": "living", "rarity": "rare", "size": "S",
              "spots": ["sea"], "wmin": 0.05, "wmax": 0.3, "std": 0.15,
              "baits": ["ferment"], "protected": True,
              "desc": "身形薄如刀刃，受保护，只能放生。"},
    "gar": {"name": "鳄雀鳝", "cat": "living", "rarity": "epic", "size": "L",
            "spots": ["lake", "deep"], "wmin": 10.0, "wmax": 80.0, "std": 35.0,
            "baits": ["lure"], "invasive": True,
            "desc": "入侵种，凶猛无天敌，钓到必须上报。"},
    "oarfish": {"name": "皇带鱼", "cat": "living", "rarity": "legendary", "size": "XL",
                "spots": ["sea"], "wmin": 40.0, "wmax": 300.0, "std": 120.0,
                "baits": ["glow"], "desc": "银白的长带，传说它一出现就要地震。"},
    "coelacanth": {"name": "腔棘鱼", "cat": "living", "rarity": "legendary", "size": "L",
                   "spots": ["deep", "old"], "wmin": 30.0, "wmax": 120.0, "std": 60.0,
                   "baits": ["glow", "liver"], "desc": "本该灭绝的活化石，肉鳍像四肢。"},
    "megamouth": {"name": "巨口鲨", "cat": "living", "rarity": "legendary", "size": "XL",
                  "spots": ["sea"], "wmin": 200.0, "wmax": 900.0, "std": 500.0,
                  "baits": ["glow"], "desc": "张开的嘴能吞下一辆车。"},
    # —— 灭绝种 6 ——
    "dunkleosteus": {"name": "邓氏鱼", "cat": "extinct", "era": "泥盆纪晚期",
                     "rarity": "mythic", "size": "XL", "spots": ["old"],
                     "wmin": 500.0, "wmax": 2000.0, "std": 1000.0, "baits": ["bone"],
                     "desc": "披着骨板的远古猎手，咬合力冠绝古今。"},
    "megalodon": {"name": "巨齿鲨", "cat": "extinct", "era": "中新世—上新世",
                  "rarity": "mythic", "size": "XL", "spots": ["old"],
                  "wmin": 5000.0, "wmax": 30000.0, "std": 15000.0, "baits": ["bone"],
                  "desc": "牙齿像手掌一样大的海中暴君。"},
    "helicoprion": {"name": "旋齿鲨", "cat": "extinct", "era": "二叠纪",
                    "rarity": "legendary", "size": "L", "spots": ["old"],
                    "wmin": 100.0, "wmax": 400.0, "std": 200.0, "baits": ["bone"],
                    "desc": "下颌长着一圈螺旋齿，像一把圆锯。"},
    "xiphactinus": {"name": "剑射鱼", "cat": "extinct", "era": "白垩纪晚期",
                    "rarity": "epic", "size": "L", "spots": ["old"],
                    "wmin": 60.0, "wmax": 300.0, "std": 150.0, "baits": ["bone"],
                    "desc": "白垩纪的猎食者，胃里常能发现整条鱼。"},
    "dinichthys": {"name": "恐鱼", "cat": "extinct", "era": "泥盆纪晚期",
                   "rarity": "epic", "size": "L", "spots": ["old"],
                   "wmin": 80.0, "wmax": 350.0, "std": 180.0, "baits": ["bone"],
                   "desc": "邓氏鱼的近亲，同样披甲带刃。"},
    "lepidotes": {"name": "鳞齿鱼", "cat": "extinct", "era": "中生代",
                  "rarity": "rare", "size": "M", "spots": ["old"],
                  "wmin": 1.0, "wmax": 8.0, "std": 4.0, "baits": ["bone"],
                  "desc": "长着厚实珐琅质鳞片的古代小鱼。"},
    # —— 幻想种 14 ——
    "moonfish": {"name": "银月鱼", "cat": "fantasy", "rarity": "epic", "size": "L",
                 "spots": ["lake", "deep"], "wmin": 8.0, "wmax": 40.0, "std": 20.0,
                 "baits": ["star"], "desc": "鳞片映着月光，夜里才浮上来。"},
    "ghost_koi": {"name": "幽冥锦鲤", "cat": "fantasy", "rarity": "epic", "size": "L",
                  "spots": ["deep"], "wmin": 6.0, "wmax": 30.0, "std": 15.0,
                  "baits": ["star"], "desc": "半透明的锦鲤，据说能带着记忆游过忘川。"},
    "lake_lord": {"name": "湖主黑鱼", "cat": "fantasy", "rarity": "epic", "size": "XL",
                  "spots": ["deep"], "wmin": 20.0, "wmax": 90.0, "std": 45.0,
                  "baits": ["star"], "desc": "整片深潭的账都记在它身上。"},
    "arowana": {"name": "翡翠龙鱼", "cat": "fantasy", "rarity": "legendary", "size": "L",
                "spots": ["lake", "deep"], "wmin": 15.0, "wmax": 60.0, "std": 30.0,
                "baits": ["star"], "desc": "鳞如翡翠，触须似龙。"},
    "abyss_eel": {"name": "深渊鳗", "cat": "fantasy", "rarity": "legendary", "size": "XL",
                  "spots": ["sea"], "wmin": 60.0, "wmax": 260.0, "std": 120.0,
                  "baits": ["star"], "desc": "身体里流淌着幽蓝的光。"},
    "mirror_koi": {"name": "镜鲤", "cat": "fantasy", "rarity": "epic", "size": "M",
                   "spots": ["lake"], "wmin": 3.0, "wmax": 14.0, "std": 7.0,
                   "baits": ["star"], "desc": "鳞片大如镜面，能照见人影。"},
    "dream_catfish": {"name": "梦貘鲶", "cat": "fantasy", "rarity": "rare", "size": "L",
                      "spots": ["deep"], "wmin": 10.0, "wmax": 45.0, "std": 22.0,
                      "baits": ["star"], "desc": "专吃别人的梦，钓上来会让人犯困。"},
    "lantern_dragon": {"name": "灯龙鱼", "cat": "fantasy", "rarity": "legendary", "size": "L",
                       "spots": ["sea"], "wmin": 20.0, "wmax": 90.0, "std": 45.0,
                       "baits": ["star"], "desc": "一串发光鳍棘，像提着灯笼巡海。"},
    "star_ray": {"name": "星屑鳐", "cat": "fantasy", "rarity": "legendary", "size": "L",
                 "spots": ["sea"], "wmin": 25.0, "wmax": 110.0, "std": 55.0,
                 "baits": ["star"], "desc": "背上的斑点像把银河拓了下来。"},
    "kun": {"name": "鲲（幼体）", "cat": "fantasy", "rarity": "mythic", "size": "XL",
            "spots": ["old"], "wmin": 800.0, "wmax": 4000.0, "std": 2000.0,
            "baits": ["timesand", "star"], "desc": "北冥有鱼，其名为鲲——这只是幼体。"},
    "siren": {"name": "塞壬之歌", "cat": "fantasy", "rarity": "mythic", "size": "M",
              "spots": ["sea"], "wmin": 5.0, "wmax": 30.0, "std": 15.0,
              "baits": ["star"], "desc": "咬钩时能听见一段旋律，千万别跟着哼。"},
    "time_scale": {"name": "时之鳞", "cat": "fantasy", "rarity": "mythic", "size": "S",
                   "spots": ["old"], "wmin": 0.01, "wmax": 0.1, "std": 0.05,
                   "baits": ["timesand"], "desc": "每片鳞都记着一天，脱落的那片会重演。"},
    "whale_fall": {"name": "鲸落守望者", "cat": "fantasy", "rarity": "mythic", "size": "XL",
                   "spots": ["old"], "wmin": 1000.0, "wmax": 5000.0, "std": 2500.0,
                   "baits": ["timesand"], "desc": "一鲸落，万物生——它是那片绿洲的看守。"},
    "counter_carp": {"name": "逆流之鲤", "cat": "fantasy", "rarity": "mythic", "size": "M",
                     "spots": ["old"], "wmin": 3.0, "wmax": 20.0, "std": 10.0,
                     "baits": ["timesand"], "desc": "永远逆着水游，据说跃过龙门的那条就是它。"},
}


# ======================================================================
# 纯函数（对齐 solo_data.gd 静态方法，单测可直接调用）
# ======================================================================

def species(sid: str) -> dict:
    return SPECIES.get(sid, {})


def bait_mult(sp: dict, bait_id: str) -> float:
    """鱼饵权重倍率（gd bait_mult）：万能 ×1.5 / 偏好 ×3.0 / 其余 ×0.35。"""
    if bait_id == "omni":
        return BAIT_OMNI_MULT
    if bait_id in (sp.get("baits") or []):
        return BAIT_PREF_MULT
    return BAIT_WRONG_MULT


def roll_weight(sp: dict, rng: random.Random) -> float:
    """重量 w = wmin + (wmax−wmin)·u^1.8，偏向小个体（gd roll_weight）。"""
    lo = float(sp.get("wmin", 0.1))
    hi = float(sp.get("wmax", 1.0))
    return round(lo + (hi - lo) * (rng.random() ** 1.8), 3)


def stars_for(sp: dict, weight: float) -> int:
    """按该种重量分位 <0.5→1★ / <0.85→2★ / ≥0.85→3★（gd stars_for）。"""
    lo = float(sp.get("wmin", 0.1))
    hi = float(sp.get("wmax", 1.0))
    q = max(0.0, min(1.0, (weight - lo) / max(hi - lo, 0.0001)))
    if q >= 0.85:
        return 3
    if q >= 0.5:
        return 2
    return 1


def weight_mult(sp: dict, weight: float) -> float:
    return max(WEIGHT_MULT_LO, min(WEIGHT_MULT_HI,
                                   weight / max(float(sp.get("std", 1.0)), 0.0001)))


def sellable(sp: dict) -> bool:
    """可售（gd sellable）：保护种 / 入侵种 / 灭绝种 / 幻想种不可售；普通鱼只走放生（批 4）。"""
    if sp.get("protected") or sp.get("invasive"):
        return False
    if sp.get("cat", "living") != "living":
        return False
    return sp.get("rarity", "common") != "common"


def sell_price(sp: dict, weight: float, stars: int) -> int:
    if not sellable(sp):
        return 0
    r = sp.get("rarity", "common")
    raw = PRICE.get(r, 1) * weight_mult(sp, weight) \
        * STAR_MULT[max(1, min(3, stars)) - 1]
    # 可售鱼保底 1 金币（小个体按 gd 公式四舍五入可能为 0，玩法上售价不为零）
    return max(1, int(round(raw)))


def release_points(sp: dict, stars: int) -> int:
    r = sp.get("rarity", "common")
    return int(round(POINTS.get(r, 2) * STAR_MULT[max(1, min(3, stars)) - 1]))


def new_bonus(sp: dict) -> int:
    return int(NEW_BONUS.get(sp.get("rarity", "common"), 1))


def behavior_of(sid: str | None) -> str:
    """物种 → 鱼性（smooth/floater/sinker/dart/mixed）；未知落 mixed，不报错。"""
    return _BEHAVIOR_BY_SID.get(sid or "", "mixed")


def track_params(rarity: str, size_tier: str = "M", gear: dict | None = None,
                 behavior: str = "mixed") -> dict:
    """追带参数装配（gd track_params → 契约 track 形状，进度制）。

    回传字段：w / fill_rate / drain_rate / band_speed / telegraph / dwell_min /
    dwell_max / behavior / timeout / tension_s / hook_lag。无固定时长 T 字段。
    """
    gear = gear or {}
    base = RARITY_TRACK.get(rarity, RARITY_TRACK["common"])
    sz = SIZE_MULT.get(size_tier, SIZE_MULT["M"])
    rod = max(0, min(4, int(gear.get("rod", 0))))
    line = max(0, min(4, int(gear.get("line", 0))))
    hook = max(0, min(4, int(gear.get("hook", 0))))

    w = float(base["w"]) * float(sz["w"]) * (1.0 + 0.08 * hook)
    fill = float(base["fill"]) * float(sz["fill"])
    drain = float(base["drain"])
    mod = _BEHAVIOR_RATE.get(behavior)
    if mod:
        fill *= mod["fill"]
        drain *= mod["drain"]

    return {
        "w": round(max(0.05, min(0.90, w)), 3),
        "timeout": 90.0,
        "dwell_min": float(base["dwell_min"]),
        "dwell_max": float(base["dwell_max"]),
        "fill_rate": round(fill, 3),
        "drain_rate": round(drain, 3),
        "band_speed": float(base["speed"]),
        "telegraph": float(base["telegraph"]),
        "tension_s": round(3.0 * (1.0 + 0.12 * line), 3),
        "hook_lag": round(0.12 + (0.05 - 0.12) * rod / 4.0, 3),
        "behavior": behavior,
    }


# ======================================================================
# 服务层（DB 经注入的 writer/reader）
# ======================================================================

class SoloFishingService:
    """独钓业务入口：bootstrap / cast / land / dispose / 经济四接口。"""

    def __init__(self, writer, reader):
        self.writer = writer
        self.reader = reader

    # ------------------------------------------------------------------
    # 读库装配
    # ------------------------------------------------------------------
    def _today(self) -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _load_profile(self, conn) -> dict:
        row = conn.execute("SELECT * FROM fishing_profile WHERE id=1").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO fishing_profile "
                "(id, coins, points, gear_rod, gear_line, gear_hook, spot, "
                "spots_unlocked, baits, items) "
                "VALUES (1, ?, ?, 0, 0, 0, ?, ?, ?, ?)",
                (500, 0, "stream", json.dumps(["stream"]),
                 json.dumps({"dough": 3}), json.dumps({})))
            row = conn.execute("SELECT * FROM fishing_profile WHERE id=1").fetchone()
        return dict(row)

    def _profile_view(self, row: dict) -> dict:
        return {
            "coins": int(row["coins"]),
            "points": int(row["points"]),
            "gear": {"rod": int(row["gear_rod"]), "line": int(row["gear_line"]),
                     "hook": int(row["gear_hook"])},
            "spot": row["spot"],
            "spots_unlocked": json.loads(row["spots_unlocked"] or "[]"),
        }

    def _load_dex(self, conn) -> dict:
        rows = conn.execute("SELECT * FROM fishing_dex").fetchall()
        entries = {}
        for r in rows:
            entries[r["species_id"]] = {
                "count": int(r["count"]),
                "best_weight": round(float(r["best_weight"] or 0), 3),
                "first_at": r["first_at"],
                "best_stars": int(r["best_stars"] or 1),
            }
        return {"unlocked": len(entries), "total": len(SPECIES), "entries": entries}

    def _load_fish(self, conn) -> list[dict]:
        rows = conn.execute(
            "SELECT * FROM fishing_inventory WHERE status IN ('creel','kept') "
            "ORDER BY id").fetchall()
        out = []
        for r in rows:
            out.append({
                "id": int(r["id"]),
                "species_id": r["species_id"],
                "name": r["name"],
                "size": r["size"],
                "weight": round(float(r["weight"] or 0), 3),
                "stars": int(r["stars"] or 1),
                "perfect": bool(r["perfect"]),
                "status": r["status"],
                "at": r["caught_at"],
            })
        return out

    @staticmethod
    def _creel_count(conn) -> int:
        return int(conn.execute(
            "SELECT COUNT(*) n FROM fishing_inventory WHERE status='creel'").fetchone()["n"])

    def _load_bags(self, conn) -> tuple[dict, dict]:
        row = conn.execute("SELECT baits, items FROM fishing_profile WHERE id=1").fetchone()
        baits = json.loads(row["baits"] or "{}") if row else {}
        items = json.loads(row["items"] or "{}") if row else {}
        return baits, items

    def _load_daily(self, conn) -> dict:
        row = conn.execute(
            "SELECT gifts_used, shares_used FROM fishing_daily WHERE day=?",
            (self._today(),)).fetchone()
        gifts_used = int(row["gifts_used"]) if row else 0
        shares_used = int(row["shares_used"]) if row else 0
        return {"gifts_left": max(0, GIFT_DAILY_CAP - gifts_used),
                "gifts_cap": GIFT_DAILY_CAP,
                "gifts_used": gifts_used, "shares_used": shares_used}

    def _config_view(self) -> dict:
        return {"spots": SPOTS, "baits": BAITS, "gear": list(GEAR.values())}

    def bootstrap(self) -> dict:
        def _do(conn):
            row = self._load_profile(conn)
            return {
                "profile": self._profile_view(row),
                "dex": self._load_dex(conn),
                "inventory": {
                    "baits": json.loads(row["baits"] or "{}"),
                    "items": json.loads(row["items"] or "{}"),
                    "fish": self._load_fish(conn),
                    "creel": {"used": self._creel_count(conn), "cap": CREEL_CAP},
                    "caps": {"fish": FISH_CAP, "items": ITEM_CAP, "baits": BAIT_CAP},
                },
                "daily": self._load_daily(conn),
                "config": self._config_view(),
            }

        snap = self.writer.execute(_do)
        return {"ok": True, **snap, "server_ms": int(time.time() * 1000)}

    # ------------------------------------------------------------------
    # 抛竿：服务端掷鱼，参数全回前端演算
    # ------------------------------------------------------------------
    def cast(self, spot: str, bait: str, gear_hint: dict | None = None) -> dict:
        gear_hint = gear_hint or {}
        # 钓场/饵合法性回退（前端契约：非法值不炸，落默认）
        spot = spot if any(s["id"] == spot for s in SPOTS) else "stream"
        bait = bait if any(b["id"] == bait for b in BAITS) else "dough"

        # 钓具等级：前端 gear_hint 优先，缺省回退服务端 profile 的 gear_*
        prof = self.reader.query_one(
            "SELECT gear_rod, gear_line, gear_hook FROM fishing_profile WHERE id=1") \
            or {"gear_rod": 0, "gear_line": 0, "gear_hook": 0}
        gear = {
            "rod": int(gear_hint.get("rod", prof["gear_rod"])),
            "line": int(gear_hint.get("line", prof["gear_line"])),
            "hook": int(gear_hint.get("hook", prof["gear_hook"])),
        }

        # 种子：系统随机取种，全程 random.Random(seed) 确定性掷骰，seed 回传前端
        seed = random.SystemRandom().getrandbits(31)
        rng = random.Random(seed)

        candidates = [(sid, sp) for sid, sp in SPECIES.items() if spot in sp["spots"]]
        if not candidates:
            candidates = list(SPECIES.items())

        is_item = rng.random() < ITEM_CHANCE
        cast_id = f"cast_{seed}_{rng.getrandbits(20):08x}"

        if is_item:
            item = rng.choice(ITEMS)
            wait_s = self._roll_wait(rng, spot, bait)
            fake = self._roll_fake_schedule(rng, wait_s)
            track = track_params("common", "M", gear)
            payload = {"spot": spot, "bait": bait, "item": item}
            self.writer.execute(
                lambda conn: conn.execute(
                    "INSERT INTO fishing_catches "
                    "(cast_id, spot, bait, species_id, rarity, size, weight, stars, "
                    "chest, outcome, settled, payload) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
                    (cast_id, spot, bait, None, None, None, None, 1,
                     1, None, json.dumps(payload))))
            self._consume_bait(bait)
            return {
                "ok": True,
                "cast_id": cast_id,
                "species_id": None,
                "rarity": None,
                "size": None,
                "weight": None,
                "chest": True,
                "item": item,
                "wait_s": wait_s,
                "fake_schedule": fake,
                "strike_window_s": 3.0,
                "track": track,
                "seed": seed,
            }

        # 按稀有度概率 × 饵倍率加权抽物种
        weights = [RARITY_PROB[sp["rarity"]] * bait_mult(sp, bait)
                   for _, sp in candidates]
        sid, sp = rng.choices(candidates, weights=weights, k=1)[0]
        size_tier = sp["size"]
        weight = roll_weight(sp, rng)
        stars = stars_for(sp, weight)
        wait_s = self._roll_wait(rng, spot, bait)
        fake = self._roll_fake_schedule(rng, wait_s)
        track = track_params(sp["rarity"], size_tier, gear, behavior_of(sid))

        payload = {"spot": spot, "bait": bait, "species_id": sid,
                   "rarity": sp["rarity"], "size": size_tier, "weight": weight,
                   "stars": stars}
        self.writer.execute(
            lambda conn: conn.execute(
                "INSERT INTO fishing_catches "
                "(cast_id, spot, bait, species_id, rarity, size, weight, stars, "
                "chest, outcome, settled, payload) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,0,?)",
                (cast_id, spot, bait, sid, sp["rarity"], size_tier, weight, stars,
                 0, None, json.dumps(payload))))

        # 消耗鱼饵（免费面团无限；其余有库存才扣，不足回退面团）
        self._consume_bait(bait)

        return {
            "ok": True,
            "cast_id": cast_id,
            "species_id": sid,
            "rarity": sp["rarity"],
            "size": size_tier,
            "weight": weight,
            "chest": False,
            "wait_s": wait_s,
            "fake_schedule": fake,
            "strike_window_s": 3.0,
            "track": track,
            "seed": seed,
        }

    @staticmethod
    def _roll_wait(rng: random.Random, spot: str, bait: str) -> float:
        wait = 3.0 + rng.random() * 9.0  # 基础 3.0~12.0s
        sp_pref = next((sp for sp in SPECIES.values() if bait in sp.get("baits", [])), None)
        if bait == "omni":
            wait -= 1.0
        elif sp_pref is not None:
            wait -= 1.5
        else:
            wait += 0.5
        if spot in ("deep", "sea", "old"):
            wait += 0.5
        return round(max(3.0, min(12.0, wait)), 2)

    @staticmethod
    def _roll_fake_schedule(rng: random.Random, wait_s: float) -> list[float]:
        n = rng.choice([0, 0, 1, 1, 2, 3])
        times: list[float] = []
        lo, hi = 1.0, max(1.1, wait_s - 0.8)
        for _ in range(n):
            t = round(lo + rng.random() * (hi - lo), 2)
            if all(abs(t - x) >= 0.5 for x in times):
                times.append(t)
        return sorted(times)

    def _consume_bait(self, bait: str) -> None:
        if bait == "dough":
            return
        def _do(conn):
            row = self._load_profile(conn)
            baits = json.loads(row["baits"] or "{}")
            if int(baits.get(bait, 0)) > 0:
                baits[bait] -= 1
                conn.execute(
                    "UPDATE fishing_profile SET baits=?, updated_at=CURRENT_TIMESTAMP WHERE id=1",
                    (json.dumps(baits),))
        self.writer.execute(_do)

    # ------------------------------------------------------------------
    # 落地结算：记账 / 图鉴 / 幂等
    # ------------------------------------------------------------------
    def land(self, cast_id: str, outcome: str, perfect: bool, elapsed_s: float,
             in_band_s: float, chest: bool, size_override: str | None = None) -> dict:
        outcome = outcome if outcome in ("landed", "snapped", "escaped", "miss") else "miss"

        def _do(conn):
            row = conn.execute(
                "SELECT * FROM fishing_catches WHERE cast_id=?", (cast_id,)).fetchone()
            if row is None:
                return {"ok": False, "reason": "unknown_cast", "duplicate": False}
            if int(row["settled"]) == 1:
                # 重复 cast_id 幂等：不重复记账、不再改库
                return {"ok": True, "duplicate": True,
                        "profile": self._profile_view(self._load_profile(conn)),
                        "dex_delta": None, "fish": None}

            payload = json.loads(row["payload"] or "{}")
            # 打捞物（宝箱/杂物）：进物品袋，鱼护为空，不进图鉴
            if int(row["chest"]) == 1:
                item = payload.get("item") or {}
                if outcome == "landed" and item:
                    coins = int(item.get("coins") or 0)
                    points = int(item.get("points") or 0)
                    baits, items = self._load_bags(conn)
                    if len(items) < ITEM_CAP:
                        items[item["id"]] = int(items.get(item["id"], 0)) + 1
                    conn.execute(
                        "UPDATE fishing_profile SET items=?, coins=coins+?, "
                        "points=points+?, updated_at=CURRENT_TIMESTAMP WHERE id=1",
                        (json.dumps(items), coins, points))
                conn.execute(
                    "UPDATE fishing_catches SET outcome=?, settled=1, "
                    "updated_at=CURRENT_TIMESTAMP WHERE cast_id=?",
                    (outcome, cast_id))
                return {"ok": True, "duplicate": False, "outcome": outcome,
                        "toast": f"捞上来一件【{item.get('name', '杂物')}】。",
                        "profile": self._profile_view(self._load_profile(conn)),
                        "dex_delta": None, "fish": None}

            # 未中钩：只落台账，不进图鉴/鱼护，不发奖
            if outcome != "landed":
                conn.execute(
                    "UPDATE fishing_catches SET outcome=?, settled=1, "
                    "updated_at=CURRENT_TIMESTAMP WHERE cast_id=?",
                    (outcome, cast_id))
                return {"ok": True, "duplicate": False, "outcome": outcome,
                        "profile": self._profile_view(self._load_profile(conn)),
                        "dex_delta": None, "fish": None}

            sid = row["species_id"]
            sp = species(sid)
            if not sp:
                conn.execute(
                    "UPDATE fishing_catches SET outcome=?, settled=1 WHERE cast_id=?",
                    (outcome, cast_id))
                return {"ok": False, "reason": "unknown_species", "duplicate": False}

            size_tier = size_override or row["size"] or sp["size"]
            weight = round(float(row["weight"] or 0), 3)
            if size_override:
                weight = roll_weight(sp, random.Random(int(cast_id[-8:], 16)))
            # 完美捕获：品质 +1 星（上限 3）；落地不发金币，钱在处置（sell）时才结算
            base_stars = stars_for(sp, weight)
            stars = min(3, base_stars + (1 if perfect else 0))

            # 图鉴记账
            prev = conn.execute(
                "SELECT count, best_weight, best_stars FROM fishing_dex WHERE species_id=?",
                (sid,)).fetchone()
            is_new = prev is None
            count = (int(prev["count"]) if prev else 0) + 1
            best_weight = max(float(prev["best_weight"] or 0), weight) if prev else weight
            best_stars = max(int(prev["best_stars"] or 1), stars) if prev else stars
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if is_new:
                conn.execute(
                    "INSERT INTO fishing_dex "
                    "(species_id, count, best_weight, first_at, best_stars) "
                    "VALUES (?,?,?,?,?)", (sid, count, best_weight, now, best_stars))
            else:
                conn.execute(
                    "UPDATE fishing_dex SET count=?, best_weight=?, best_stars=? "
                    "WHERE species_id=?", (count, best_weight, best_stars, sid))

            # 落地只记图鉴 + 进鱼护，不发金币；积分仅新种首钓鱼拓奖金（release/report
            # 的积分在处置结算时发，落地不重复计）
            bonus = new_bonus(sp) if is_new else 0
            points = bonus

            # 进鱼护：鱼护 8 满 → 硬守卫不再进（creel_full）；物品栏鱼 20 总满 → 满护放生
            creel_n = self._creel_count(conn)
            kept_n = int(conn.execute(
                "SELECT COUNT(*) n FROM fishing_inventory WHERE status='kept'").fetchone()["n"])
            creel_full = creel_n >= CREEL_CAP
            inv_full = (creel_n + kept_n) >= FISH_CAP
            fish_row = None
            if not creel_full and not inv_full:
                cur = conn.execute(
                    "INSERT INTO fishing_inventory "
                    "(species_id, name, size, weight, stars, perfect, caught_at, status) "
                    "VALUES (?,?,?,?,?,?,?, 'creel')",
                    (sid, sp["name"], size_tier, weight, stars, 1 if perfect else 0, now))
                fish_row = {"id": int(cur.lastrowid), "species_id": sid, "name": sp["name"],
                            "size": size_tier, "weight": weight, "stars": stars,
                            "perfect": bool(perfect), "status": "creel", "at": now}

            conn.execute(
                "UPDATE fishing_profile SET points=points+?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1", (points,))
            conn.execute(
                "UPDATE fishing_catches SET outcome=?, settled=1, fish_id=?, "
                "stars=?, perfect=?, updated_at=CURRENT_TIMESTAMP WHERE cast_id=?",
                (outcome, fish_row["id"] if fish_row else None, stars,
                 1 if perfect else 0, cast_id))

            dex_delta = {"species_id": sid, "is_new": is_new, "count": count,
                         "best_weight": round(best_weight, 3)}
            toast = self._land_toast(sp, stars, perfect, is_new, bonus, creel_full)
            return {"ok": True, "duplicate": False, "outcome": outcome,
                    "toast": toast, "creel_full": creel_full or inv_full,
                    "profile": self._profile_view(self._load_profile(conn)),
                    "dex_delta": dex_delta, "fish": fish_row,
                    "reward": {"coins": 0, "points": points, "bonus": bonus}}

        result = self.writer.execute(_do)
        return result

    @staticmethod
    def _land_toast(sp: dict, stars: int, perfect: bool, is_new: bool,
                    bonus: int, creel_full: bool) -> str:
        name = sp["name"]
        parts = [f"钓到了【{name}】"]
        if stars == 3:
            parts.append("三条杠的大个体")
        if perfect:
            parts.append("完美落护")
        if is_new:
            parts.append(f"新种图鉴 +{bonus} 鱼拓")
        if creel_full:
            parts.append("鱼护已满，已放生")
        return "，".join(parts) + "。"

    # ------------------------------------------------------------------
    # 处置：sell / release / report / gift / keep（别名 sell/report/gift 走同一入口）
    # ------------------------------------------------------------------
    def dispose(self, fish_id: int, action: str) -> dict:
        # 处置动作集（前端 REQ_DISPOSE how）：sell 卖钱 / release 放生 / report 上报鱼拓
        # / gift 送她（每日 3 次）/ keep 留护。钱只在处置时发，落地不结算金币。
        if action not in ("sell", "release", "report", "gift", "keep"):
            return {"ok": False, "reason": "bad_action"}
        fish_id = int(fish_id)

        def _do(conn):
            row = conn.execute(
                "SELECT * FROM fishing_inventory WHERE id=? AND status='creel'",
                (fish_id,)).fetchone()
            if row is None:
                return {"ok": False, "reason": "not_found",
                        "profile": self._profile_view(self._load_profile(conn)),
                        "fish": self._load_fish(conn)}

            sp = species(row["species_id"])
            weight = float(row["weight"] or 0)
            stars = int(row["stars"] or 1)
            name = sp.get("name", row["species_id"])

            if action == "keep":
                kept_n = int(conn.execute(
                    "SELECT COUNT(*) n FROM fishing_inventory WHERE status='kept'").fetchone()["n"])
                creel_n = self._creel_count(conn)
                if kept_n + creel_n - 1 >= FISH_CAP:
                    return {"ok": False, "reason": "inv_full",
                            "profile": self._profile_view(self._load_profile(conn)),
                            "fish": self._load_fish(conn)}
                conn.execute(
                    "UPDATE fishing_inventory SET status='kept', "
                    "caught_at=CURRENT_TIMESTAMP WHERE id=?", (fish_id,))
                return {"ok": True, "toast": f"把【{name}】收进物品栏。",
                        "profile": self._profile_view(self._load_profile(conn)),
                        "fish": self._load_fish(conn)}

            if action == "gift":
                daily = self._load_daily(conn)
                if daily["gifts_used"] >= GIFT_DAILY_CAP:
                    return {"ok": False, "reason": "daily_quota",
                            "profile": self._profile_view(self._load_profile(conn)),
                            "fish": self._load_fish(conn)}
                day = self._today()
                conn.execute(
                    "INSERT INTO fishing_daily (day, gifts_used, shares_used) "
                    "VALUES (?, 1, 0) ON CONFLICT(day) DO UPDATE SET "
                    "gifts_used=gifts_used+1, updated_at=CURRENT_TIMESTAMP", (day,))
                conn.execute(
                    "UPDATE fishing_inventory SET status='gifted', "
                    "caught_at=CURRENT_TIMESTAMP WHERE id=?", (fish_id,))
                return {"ok": True, "toast": f"把【{name}】送给了她。",
                        "profile": self._profile_view(self._load_profile(conn)),
                        "fish": self._load_fish(conn)}

            if action in ("release", "report"):
                # 放生 / 上报鱼拓：都只拿积分，不走金币
                points = release_points(sp, stars)
                status = "released" if action == "release" else "reported"
                conn.execute(
                    "UPDATE fishing_profile SET points=points+?, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=1", (points,))
                conn.execute(
                    "UPDATE fishing_inventory SET status=?, "
                    "caught_at=CURRENT_TIMESTAMP WHERE id=?", (status, fish_id))
                verb = "放生了" if action == "release" else "上报了鱼拓"
                return {"ok": True, "toast": f"{verb}【{name}】+{points} 鱼拓。",
                        "profile": self._profile_view(self._load_profile(conn)),
                        "fish": self._load_fish(conn),
                        "reward": {"coins": 0, "points": points}}

            # sell：可售判定（保护/入侵/灭绝/幻想种不可售），只加金币不动积分
            if not sellable(sp):
                return {"ok": False, "reason": "not_sellable",
                        "profile": self._profile_view(self._load_profile(conn)),
                        "fish": self._load_fish(conn)}
            coins = sell_price(sp, weight, stars)
            conn.execute(
                "UPDATE fishing_profile SET coins=coins+?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1", (coins,))
            conn.execute(
                "UPDATE fishing_inventory SET status='sold', "
                "caught_at=CURRENT_TIMESTAMP WHERE id=?", (fish_id,))
            return {"ok": True, "toast": f"卖掉【{name}】+{coins} 金币。",
                    "profile": self._profile_view(self._load_profile(conn)),
                    "fish": self._load_fish(conn),
                    "reward": {"coins": coins, "points": 0}}

        return self.writer.execute(_do)

    # 兼容别名（前端若直接打 /sell /gift 也可用）
    def sell(self, fish_id: int) -> dict:
        return self.dispose(fish_id, "sell")

    def gift(self, fish_id: int) -> dict:
        return self.dispose(fish_id, "gift")

    # ------------------------------------------------------------------
    # 经济：买饵 / 升级钓具 / 解锁钓场 / 合成（定价/等级/配方取上方常量）
    # ------------------------------------------------------------------
    def buy_bait(self, bait: str, n: int) -> dict:
        bait_def = next((b for b in BAITS if b["id"] == bait), None)
        if bait_def is None:
            return {"ok": False, "reason": "bad_bait"}
        n = max(1, int(n))
        cost = int(bait_def["price"]) * n

        def _do(conn):
            row = self._load_profile(conn)
            if int(row["coins"]) < cost:
                return {"ok": False, "reason": "no_coins",
                        "profile": self._profile_view(row)}
            baits = json.loads(row["baits"] or "{}")
            baits[bait] = int(baits.get(bait, 0)) + n
            conn.execute(
                "UPDATE fishing_profile SET coins=coins-?, baits=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1", (cost, json.dumps(baits)))
            row = self._load_profile(conn)
            return {"ok": True, "toast": f"购入【{bait_def['name']}】×{n}。",
                    "profile": self._profile_view(row),
                    "inventory": {"baits": baits, "items": json.loads(row["items"] or "{}")}}

        return self.writer.execute(_do)

    def buy_gear(self, gear: str) -> dict:
        if gear not in GEAR:
            return {"ok": False, "reason": "bad_gear"}

        def _do(conn):
            row = self._load_profile(conn)
            level = int(row[f"gear_{gear}"])
            if level >= GEAR[gear]["max"]:
                return {"ok": False, "reason": "max_level",
                        "profile": self._profile_view(row)}
            cost = GEAR_COST[level]
            if int(row["points"]) < cost:
                return {"ok": False, "reason": "no_points",
                        "profile": self._profile_view(row)}
            conn.execute(
                f"UPDATE fishing_profile SET points=points-?, gear_{gear}=gear_{gear}+1, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1", (cost,))
            row = self._load_profile(conn)
            return {"ok": True, "toast": f"【{GEAR[gear]['name']}】升到 {level + 1} 级。",
                    "profile": self._profile_view(row)}

        return self.writer.execute(_do)

    def unlock_spot(self, spot: str) -> dict:
        spot_def = next((s for s in SPOTS if s["id"] == spot), None)
        if spot_def is None:
            return {"ok": False, "reason": "bad_spot"}

        def _do(conn):
            row = self._load_profile(conn)
            unlocked = json.loads(row["spots_unlocked"] or "[]")
            if spot in unlocked:
                return {"ok": False, "reason": "already",
                        "profile": self._profile_view(row)}
            cost = int(spot_def["cost"])
            if int(row["points"]) < cost:
                return {"ok": False, "reason": "no_points",
                        "profile": self._profile_view(row)}
            unlocked.append(spot)
            conn.execute(
                "UPDATE fishing_profile SET points=points-?, spots_unlocked=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1",
                (cost, json.dumps(unlocked)))
            row = self._load_profile(conn)
            return {"ok": True, "toast": f"解锁钓场【{spot_def['name']}】。",
                    "profile": self._profile_view(row)}

        return self.writer.execute(_do)

    def craft(self, recipe: str, n: int) -> dict:
        rc = next((r for r in RECIPES if r["id"] == recipe), None)
        if rc is None:
            return {"ok": False, "reason": "bad_recipe"}
        n = max(1, int(n))

        def _fish_match(r: dict, kind: str) -> bool:
            sp = species(r["species_id"])
            if kind == "fish_common":
                return sp.get("rarity") == "common"
            if kind == "fish_M":
                return sp.get("size") == "M"
            if kind == "fish_L":
                return sp.get("size") == "L"
            if kind == "fish_epic":
                return sp.get("rarity") == "epic"
            return False

        def _do(conn):
            row = self._load_profile(conn)
            items = json.loads(row["items"] or "{}")
            creel = conn.execute(
                "SELECT * FROM fishing_inventory WHERE status='creel'").fetchall()

            # 材料校验：鱼材料按鱼护内稀有度/体型计数，其余走物品袋
            need_map = {}
            for need in rc["needs"]:
                k = need["k"]
                req = int(need["n"]) * n
                if k.startswith("fish_"):
                    cnt = sum(1 for r in creel if _fish_match(r, k))
                else:
                    cnt = int(items.get(k, 0))
                if cnt < req:
                    return {"ok": False, "reason": "no_material",
                            "profile": self._profile_view(row)}
                need_map[k] = req

            # 扣鱼材料：命中的鱼置为 'used'（不进鱼护列表）
            for need in rc["needs"]:
                k = need["k"]
                if not k.startswith("fish_"):
                    items[k] = int(items.get(k, 0)) - need_map[k]
                    continue
                left = need_map[k]
                for r in creel:
                    if left <= 0:
                        break
                    if _fish_match(r, k):
                        conn.execute(
                            "UPDATE fishing_inventory SET status='used', "
                            "caught_at=CURRENT_TIMESTAMP WHERE id=?", (r["id"],))
                        left -= 1

            baits = json.loads(row["baits"] or "{}")
            baits[rc["out"]] = int(baits.get(rc["out"], 0)) + rc["n"] * n
            conn.execute(
                "UPDATE fishing_profile SET items=?, baits=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=1",
                (json.dumps(items), json.dumps(baits)))
            row = self._load_profile(conn)
            return {"ok": True,
                    "toast": f"合成【{next((b['name'] for b in BAITS if b['id']==rc['out']), rc['out'])}】×{rc['n'] * n}。",
                    "profile": self._profile_view(row),
                    "inventory": {"baits": baits, "items": items}}

        return self.writer.execute(_do)
