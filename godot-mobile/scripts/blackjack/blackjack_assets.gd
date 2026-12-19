class_name BlackjackAssets
## 素材层（21点牌桌）。
##
## 本桌**没有外部图片素材**：牌面 / 牌背 / 花色 pip 全部由 CardView 矢量绘制，
## 筹码由 ChipView 矢量绘制（见 card_view.gd / chip_view.gd），故不存在三级素材
## 探测（增强层 / CC0 / 兜底）——探测结果固定为 0（纯矢量兜底层），也绝不对
## 缺失路径直接 load()（Godot 引用缺失资源会报错，不是静默跳过）。
##
## 本模块集中：牌靴配置、面额阶梯、手牌扇形排布等共享样式常量与纯取数小工具。
## 样式常量（角度 / 间距 / 时长）集中在此，模块内禁止散落裸魔数。

const SHOE_DECKS := 6
const SHOE_CARDS := SHOE_DECKS * 52

## 下注筹码架四档（与视觉稿 chips_row 一致）。
const BET_DENOMS: Array[int] = [10, 50, 100, 500]
## 底池 / 押注区迷你筹码堆的贪心分解面额（大 → 小）。
const STACK_DENOMS: Array[int] = [500, 100, 50, 10]

## 手牌扇形：第 i 张的旋转角 / 纵向微抬（视觉稿 ±4~9°，暗牌 / 第三张微抬）。
const FAN_ROT: Array[float] = [-5.0, 2.0, 9.0]
const FAN_DY: Array[float] = [0.0, -4.0, 2.0]

## 手牌重叠步距（稿 .cardsrow pcard+pcard margin-left -26px）。
const CARD_STEP := CardView.W - 26.0

## 素材层级：0 = 纯矢量兜底（本桌恒为 0，无图片素材可探测）。
static func tier() -> int:
	return 0


static func has_image_assets() -> bool:
	return false


## 牌面展示点数（A=11 / JQK=10 / 其余面值）。null / 非法 rank 安全取 0。
static func card_pts(c: Dictionary) -> int:
	var rank := str(c.get("rank", ""))
	match rank:
		"A":
			return 11
		"J", "Q", "K":
			return 10
	if rank.is_valid_int():
		return int(rank)
	return 0


## 字典字段安全取整：payload 可能给 null / 字符串 / 浮点，直接 int(null) 会抛
## "Nonexistent 'int' constructor"。
static func int_or(v: Variant, d: int) -> int:
	if v is int:
		return v
	if v is float:
		return int(v)
	if v is String and (v as String).is_valid_int():
		return int(v)
	return d


## 手牌第 i 张的扇形旋转角；超出预设按奇偶回退。
static func fan_rot(i: int) -> float:
	if i < FAN_ROT.size():
		return FAN_ROT[i]
	return 4.0 if i % 2 == 0 else -3.0


static func fan_dy(i: int) -> float:
	if i < FAN_DY.size():
		return FAN_DY[i]
	return 0.0
