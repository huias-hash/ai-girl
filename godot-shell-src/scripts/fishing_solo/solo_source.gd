class_name FishingSoloSource
extends Node
## 独自垂钓（G6-solo）数据源抽象 —— **前端唯一的后端接口面**。
##
## 宿主只认三件事：request(type, params) / changed(snapshot) / toast(text)。
## 后端落地 = 换实现（FishingSoloLiveSource 映射 WS），UI 层零改动；
## 后端未就绪期由 FishingSoloMockSource 本地跑通全流程（演示数据，不产生权威数据）。
## 契约草案（请求类型 / 快照字段 / s2c 消息名）见《钓鱼前端框架_施工说明_20261213.md》。
## 追踪规则同现有游戏桌：快照驱动 UI，UI 永不自行推导权威数值。

signal changed(snapshot: Dictionary)
signal toast(text: String)

const CONTRACT_VERSION := 1

## 请求类型（前端语义名；Live 侧映射成 WS type，改名只动 LiveSource._C2S 一张表）
const REQ_ENTER := "enter"                  # 进桌：拉全量快照
const REQ_SET_SPOT := "set_spot"             # {spot}
const REQ_SET_BAIT := "set_bait"             # {bait}
const REQ_CAST := "cast"                     # {} 抛竿
const REQ_STRIKE := "strike"                 # {} 提竿（假咬=空竿 / 真咬=中钩）
const REQ_TRACK_RESULT := "track_result"     # {outcome, perfect, chest, in_band_s, elapsed_s}
const REQ_DISPOSE := "dispose"               # {how: sell|release|report|gift|keep}
const REQ_CONTINUE := "continue"             # {} 鱼卡处置后继续
const REQ_SETTLE := "settle"                 # {} 离桌结算
const REQ_DEX := "dex"                       # {} 拉图鉴
const REQ_INVENTORY := "inventory"           # {} 拉物品栏
const REQ_CRAFT := "craft"                   # {recipe, n}
const REQ_BUY_BAIT := "buy_bait"             # {bait, n}
const REQ_BUY_GEAR := "buy_gear"             # {gear: rod|line|hook}
const REQ_UNLOCK_SPOT := "unlock_spot"       # {spot}
const REQ_GIFT := "gift"                     # {kind: fish|item, id, n}
const REQ_INV_ACTION := "inv_action"         # {how: sell|release|gift, kind: fish|item, id, n}
const REQ_SHARE := "share"                   # {target: chat|moments, text, card}

## 阶段枚举（快照 phase 字段）
const PHASE_IDLE := "idle"
const PHASE_CASTING := "casting"
const PHASE_WAITING := "waiting"
const PHASE_BITE_FAKE := "bite_fake"
const PHASE_STRIKE := "strike_window"
const PHASE_TRACKING := "tracking"
const PHASE_LAND := "land"              # 上鱼出水演出（演完才进 card）
const PHASE_CARD := "card"
const PHASE_MISS := "miss"
const PHASE_SETTLE := "settle"

var kind := "base"            # mock | live
var available := true         # false = 后端未就绪，宿主回退 mock
var _snap: Dictionary = {}


func request(_type: String, _params: Dictionary = {}) -> void:
	pass


func snapshot() -> Dictionary:
	return _snap


func _emit(snap: Dictionary) -> void:
	_snap = snap
	changed.emit(snap)
