class_name DiceDrag
extends RefCounted
## 骰子桌拖拽状态机（鼠标 + 触摸双路共用一套状态，G7 §5.6 第 13 条）。
##
## 只管"手势进行到哪一步"，不碰节点、不取快照：
##   - 命中判定 / 槽位几何由 DiceBoard 提供（hit_hand_die / nearest_slot / hit_slot）
##   - 落槽合法性、拨骰弹窗、上行 WS 由宿主 dice.gd 决定
##
## 去重约定（安卓实机逼出来的）：emulate_mouse_from_touch 会把一次触摸额外合成一份鼠标事件，
## 靠"同一时刻只允许一个进行中拖拽"去重（begin 时已有拖拽则忽略重复按下）；
## 抬起不按来源拦截——任一路抬指都能结束当前拖拽，避免合成事件漏抬导致状态卡死。

const TAP_SLOP := 12.0        # 移动 ≤ 该距离视为短按（点选 → 拨骰弹窗）
const SNAP_RADIUS := 52.0     # 近槽磁吸半径（像素）

var idx := -1                 # 正在拖的手牌骰下标；-1 = 空闲
var pos := Vector2.ZERO       # 当前指针位置（盘面本地坐标）
var start := Vector2.ZERO     # 按下位置
var source := ""              # "mouse" / "touch"
var hover_slot := ""          # 磁吸目标槽键（"" = 无）


func active() -> bool:
	return idx >= 0


## 按下：hit >= 0 才进入拖拽。已有进行中拖拽时返回 false（合成重复事件）。
func begin(p: Vector2, src: String, hit: int) -> bool:
	if idx >= 0:
		return false
	if hit < 0:
		return false
	idx = hit
	start = p
	pos = p
	source = src
	hover_slot = ""
	return true


## 移动：更新指针与磁吸槽（nearest 由盘面算出）。
func move(p: Vector2, nearest: String) -> void:
	if idx < 0:
		return
	pos = p
	hover_slot = nearest


## 抬起：返回 {"kind": "tap"|"drop"|"none", "idx": int, "slot": String}。
## kind=tap → 短按未拖动（点选该骰）；kind=drop → 拖放，slot 为磁吸槽或指针落槽（可能为 ""）。
func end(p: Vector2, hit_slot: String) -> Dictionary:
	if idx < 0:
		return {"kind": "none", "idx": -1, "slot": ""}
	var out := {"kind": "none", "idx": idx, "slot": ""}
	if p.distance_to(start) <= TAP_SLOP:
		out["kind"] = "tap"
	else:
		out["kind"] = "drop"
		out["slot"] = hover_slot if hover_slot != "" else hit_slot
	reset()
	return out


func reset() -> void:
	idx = -1
	hover_slot = ""
	source = ""
	pos = Vector2.ZERO
	start = Vector2.ZERO
