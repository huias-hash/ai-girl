class_name FishingSoloLiveSource
extends "res://scripts/fishing_solo/solo_source_mock.gd"
## 后端真实数据源（2026-12-14 定案）：本地演出 + 服务端权威记账。
##
## 与 mock 的关系：**继承** mock 的相位机/演出驱动（前端仍只认 request/changed/toast），
## 但下列三件事改为走 HTTP 后端（127.0.0.1:8765/api/fishing/solo/*）：
##   1) 进桌 bootstrap —— 金币/图鉴/物品栏/每日赠送配额全部来自服务端；
##   2) 抛竿 cast —— 鱼种/稀有度/尺寸/重量/宝箱/等待秒数/假咬时刻表/追带参数/seed 由服务端掷；
##   3) 上鱼 land —— 服务端记账（含 cast_id 幂等），返回新 profile/dex 增量。
## 失败即降级：bootstrap 或 cast 失败 → kind 变 "mock"（HUD 角标显示「离线演示」），
## 但**不回滚已到手的服务端数据**（避免把真实进度覆盖成演示数据）。
##
## 约定（与现有游戏桌一致）：追带在本端演算（60Hz），后端只收结果记账，不重算（v1 §13 信任边界）。

const BASE_PATH := "/api/fishing/solo"

var _base := "http://127.0.0.1:8765"
var _online := false
var _boot_tried := false
var _cast_id := ""
var _server_track := {}
var _inflight := false
var _creel_used := 0                    # 鱼护已用格（服务端 status='creel' 的行数，cap 8）


func _init() -> void:
	kind = "live"
	available = true                      # 乐观：bootstrap 失败会在第一次请求时降级成离线演示


func _ready() -> void:
	var net := get_node_or_null("/root/Net")
	if net != null:
		var hb := str(net.get("http_base"))
		if hb == "":
			hb = "http://127.0.0.1:8765"
		_base = hb.rstrip("/")
	_bootstrap()


func _bootstrap() -> void:
	if _boot_tried:
		return
	_boot_tried = true
	var r: Dictionary = await _http("GET", "/bootstrap", {})
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		_go_offline("后端未接入（bootstrap 失败），已切离线演示")
		return
	_online = true
	kind = "live"
	_apply_bootstrap(d)
	_emit(_build())


## 记账后拉一次 bootstrap 对齐（买饵/升级/解锁这类改了背包的操作走这里，
## 免得本地算的和库里不一致）。失败不降级：已有真实数据不能因为一次刷新失败就被当演示。
func _refresh() -> void:
	if not _online:
		return
	var r: Dictionary = await _http("GET", "/bootstrap", {})
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) == 200 and bool(d.get("ok", false)):
		_apply_bootstrap(d)
		_emit(_build())


func _go_offline(msg: String) -> void:
	_online = false
	kind = "mock"
	if msg != "":
		toast.emit(msg)
	_emit(_build())


# ================================================================ 请求入口
func request(type_: String, params: Dictionary = {}) -> void:
	if kind == "mock":
		super.request(type_, params)
		return
	match type_:
		REQ_ENTER:
			if not _online:
				_bootstrap()
			_emit(_build())
		REQ_DEX:
			_emit(_build())
		REQ_INVENTORY:
			_emit(_build())
		_:
			super.request(type_, params)


# ================================================================ 抛竿：服务端掷鱼
func _enter_waiting() -> void:
	if kind == "mock" or not _online or _inflight:
		super._enter_waiting()
		return
	_inflight = true
	# gear_hint 让服务端按本地钓具等级装追带参数（bootstrap 后 gear 与库一致，缺省仍取库里 profile）
	var r: Dictionary = await _http("POST", "/cast",
			{"spot": spot, "bait": bait, "gear_hint": gear.duplicate(true)})
	_inflight = false
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		_go_offline("抛竿失败（后端无响应），本竿走离线演示")
		super._enter_waiting()
		return
	_cast_id = str(d.get("cast_id", ""))
	var trv: Variant = d.get("track", null)
	_server_track = (trv as Dictionary).duplicate(true) if typeof(trv) == TYPE_DICTIONARY else {}
	# 演出时刻表由服务端给（wait_s + fake_schedule），不在本端再掷
	var at := _num(d.get("wait_s"), 6.0)
	_script = []
	var fs: Variant = d.get("fake_schedule", null)
	if typeof(fs) == TYPE_ARRAY:
		for t in (fs as Array):
			_script.append({"at": _num(t, 0.0), "kind": "fake"})
	_script.append({"at": at, "kind": "real"})
	_next_idx = 0
	# 渔获信息（含鱼种）由服务端给，本端只负责演；
	# 打捞物（item）cast 的 weight/stars/rarity/size 会回 null，必须用 _num 兜住
	_pending = {
		"kind": "fish" if str(d.get("species_id", "")) != "" else "junk",
		"species_id": str(d.get("species_id", "")),
		"rarity": str(d.get("rarity", "common")) if d.get("rarity") != null else "common",
		"size": str(d.get("size", "M")) if d.get("size") != null else "M",
		"weight": _num(d.get("weight"), 0.0),
		"chest": bool(d.get("chest", false)),
		"stars": int(_num(d.get("stars"), 2.0)),
	}
	if _pending["kind"] == "fish":
		var sp: Dictionary = Data.species(str(_pending["species_id"]))
		_pending["name"] = str(sp.get("name", _pending["species_id"]))
	else:
		var it: Variant = d.get("item", null)
		if typeof(it) == TYPE_DICTIONARY:
			var id := str((it as Dictionary).get("id", ""))
			_pending["item_id"] = id
			_pending["name"] = str((it as Dictionary).get("name", "杂物"))
			_pending["cat"] = str((it as Dictionary).get("cat", "trash"))
			_pending["coins"] = int(_num((it as Dictionary).get("coins"), 0.0))
			_pending["points"] = int(_num((it as Dictionary).get("points"), 0.0))
			_pending["giftable"] = bool((it as Dictionary).get("gift", false))
			_pending["desc"] = "打捞物 · %s" % str(Data.ITEM_CAT_ZH.get(_pending["cat"], ""))
	_set_phase(PHASE_WAITING)


## 服务端 JSON 里的数字可能是 null（打捞物），统一兜底，别让 float(null) 直接炸
func _num(v: Variant, dflt: float) -> float:
	if v == null:
		return dflt
	if typeof(v) == TYPE_INT or typeof(v) == TYPE_FLOAT:
		return float(v)
	return dflt


func _start_tracking() -> void:
	if kind == "mock" or not _online:
		super._start_tracking()
		return
	var rarity := str(_pending.get("rarity", "common"))
	var size := str(_pending.get("size", "M"))
	var tr: Dictionary = _server_track if not _server_track.is_empty() \
			else Data.track_params(rarity, size, gear, str(_pending.get("species_id", "")))
	_track_params = tr.duplicate(true)
	_track_params["rarity"] = rarity
	_track_params["size"] = size
	if not _track_params.has("behavior") or not Data.BEHAVIORS.has(str(_track_params.get("behavior", ""))):
		_track_params["behavior"] = Data.behavior_of(str(_pending.get("species_id", "")))
	if not _track_params.has("telegraph") and _track_params.has("telegraph_s"):
		_track_params["telegraph"] = float(_track_params["telegraph_s"])
	# 兜底超时是纯保险丝（进度制不按秒数收尾），服务端给了别的值就归一
	_track_params["timeout"] = Data.TRACK_TIMEOUT_S
	_track_params["w"] = clampf(float(_track_params.get("w", 0.32)), 0.05, 0.90)
	var errs: Array = Data.validate_track(_track_params)
	if not errs.is_empty():
		push_error("[solo-live] 服务端追带参数非法：%s" % str(errs))
		# 服务端参数不合法就用本地表兜底（宁可演完也不卡住玩家）
		_track_params = Data.track_params(rarity, size, gear, str(_pending.get("species_id", "")))
	_track_seed = rng.randi()
	_set_phase(PHASE_TRACKING)


# ================================================================ 上鱼：服务端记账
func _finish_catch(r: Dictionary) -> void:
	super._finish_catch(r)            # 本地先算卡片文案/星级（演出不等网络）
	if kind == "mock" or not _online or _cast_id == "":
		return
	_report_land(r)


func _report_land(r: Dictionary) -> void:
	var body := {
		"cast_id": _cast_id,
		"outcome": "landed",
		"perfect": bool(r.get("perfect", false)),
		"chest": bool(r.get("chest", false)),
		"elapsed_s": float(r.get("elapsed_s", 0.0)),
		"in_band_s": float(r.get("in_band_s", 0.0)),
	}
	var res: Dictionary = await _http("POST", "/land", body)
	var d: Dictionary = res.get("data", {})
	if int(res.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		toast.emit("这竿没能记账（后端无响应）")
		return
	if bool(d.get("duplicate", false)):
		toast.emit("这一竿已经记过账了")
	_apply_profile(d)
	var fv: Variant = d.get("fish", null)          # 鱼回字典，打捞物回 null
	if typeof(fv) == TYPE_DICTIONARY and not _catch.is_empty():
		var f: Dictionary = fv
		_catch["id"] = int(f.get("id", 0))        # 处置时要用服务端的鱼 id
		_creel_used += 1                          # 入护一格（服务端超 8 会回 creel_full，下次 bootstrap 校正）
	if bool(d.get("creel_full", false)):
		_creel_used = Data.CREEL_CAP
	if d.has("toast") and str(d.get("toast")) != "":
		toast.emit(str(d.get("toast")))
	_emit(_build())


# ================================================================ 空竿 / 脱钩：也要落台账
## 服务端台账要能看见"这竿没中"，否则统计只有成功竿（对不齐真实钓鱼记录）
func _miss(reason: String) -> void:
	if kind != "mock" and _online and _cast_id != "":
		_report_miss(reason)
	super._miss(reason)


func _report_miss(reason: String) -> void:
	var outcome := "miss"
	if reason == "snapped":
		outcome = "snapped"
	elif reason == "timeout":
		outcome = "escaped"
	var r: Dictionary = await _http("POST", "/land", {
		"cast_id": _cast_id, "outcome": outcome, "perfect": false, "chest": false,
		"elapsed_s": 0.0, "in_band_s": 0.0})
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) == 200 and bool(d.get("ok", false)):
		_apply_profile(d)
		_emit(_build())


# ================================================================ 处置与经济：服务端记账
## 卡片处置：sell / release / report / gift / keep 全送服务端，回来以库为准刷新本地
func _dispose(how: String) -> void:
	if kind == "mock" or not _online or _phase != PHASE_CARD or _catch.is_empty() \
			or int(_catch.get("id", 0)) <= 0:
		super._dispose(how)                    # 宝箱/杂物/离线：本地照演
		return
	var r: Dictionary = await _http("POST", "/dispose",
			{"fish_id": int(_catch["id"]), "action": _action_of(how)})
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		# 服务端拒了或没响应：本地照演一遍保证不卡死，钱账下次 bootstrap 以库为准
		if d.has("reason") and str(d.get("reason")) == "daily_quota":
			toast.emit("今天送她的已经满 %d 条了" % Data.GIFT_DAILY_CAP)
			return
		super._dispose(how)
		return
	_settle_local_dispose(how, d)


## 前端动作名 → 服务端 action（release=放生、report=上报，都是拿鱼拓不走钱）
func _action_of(how: String) -> String:
	match how:
		"sell", "gift", "keep", "share":
			return how
		"release":
			return "release"
		"report":
			return "report"
		_:
			return "keep"


## 把服务端处置回执落到本地演出态（钱/背包/鱼护以回执为准）
func _settle_local_dispose(how: String, d: Dictionary) -> void:
	_apply_profile(d)
	var fish: Variant = d.get("fish", null)
	if typeof(fish) == TYPE_ARRAY:
		fish_inv = _fish_list(fish)     # 服务端给的是「鱼护现有鱼」，直接整表替换
		_creel_used = _count_creel()
	var c: Dictionary = _catch.duplicate(true)
	if str(c.get("kind", "")) == "fish":
		creel.append({"name": str(c.get("name", "")), "weight": float(c.get("weight", 0.0)),
				"rarity": str(c.get("rarity", "")), "stars": int(c.get("stars", 1))})
	session["catches"].append({"name": str(c.get("name", "")), "how": how})
	if d.has("toast") and str(d.get("toast")) != "":
		toast.emit(str(d.get("toast")))
	_catch = {}
	_set_phase(PHASE_IDLE)


## 物品栏里送她（走 /dispose gift，配额与记账都在服务端）
func _gift(kind: String, id: String, n: int) -> void:
	if not _online:
		super._gift(kind, id, n)
		return
	if kind != "fish":
		super._gift(kind, id, n)               # 物品赠礼暂无服务端接口，仍走本地演示
		return
	var fid := _fish_id_of(id)
	if fid <= 0:
		toast.emit("鱼护里没有这条鱼")
		return
	var r: Dictionary = await _http("POST", "/dispose", {"fish_id": fid, "action": "gift"})
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		if str(d.get("reason", "")) == "daily_quota":
			toast.emit("今天送她的已经满 %d 条了" % Data.GIFT_DAILY_CAP)
			return
		super._gift(kind, id, n)
		return
	_apply_profile(d)
	var fish: Variant = d.get("fish", null)
	if typeof(fish) == TYPE_ARRAY:
		fish_inv = _fish_list(fish)
		_creel_used = _count_creel()
	if d.has("toast") and str(d.get("toast")) != "":
		toast.emit(str(d.get("toast")))
	_emit(_build())


## 物品栏动作（卖/放生/送她）：鱼走服务端 dispose，物品仍本地
func _inv_action(how: String, kind: String, id: String, n: int) -> void:
	if not _online or kind != "fish":
		super._inv_action(how, kind, id, n)
		return
	if how == "gift":
		_gift(kind, id, n)
		return
	var fid := _fish_id_of(id)
	if fid <= 0:
		return
	var r: Dictionary = await _http("POST", "/dispose", {"fish_id": fid, "action": _action_of(how)})
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		super._inv_action(how, kind, id, n)
		return
	_apply_profile(d)
	var fish: Variant = d.get("fish", null)
	if typeof(fish) == TYPE_ARRAY:
		fish_inv = _fish_list(fish)
		_creel_used = _count_creel()
	if d.has("toast") and str(d.get("toast")) != "":
		toast.emit(str(d.get("toast")))
	_emit(_build())


func kind_mock_only(k: String) -> bool:
	return k != "fish"


func _fish_id_of(species_id: String) -> int:
	for f in fish_inv:
		if str(f.get("species_id", "")) == species_id and int(f.get("id", 0)) > 0:
			return int(f["id"])
	return 0


# ================================================================ 花钱：买饵/升级/解锁/合成
func _buy_bait(id: String, n: int) -> void:
	if not _online:
		super._buy_bait(id, n)
		return
	if await _spend("/buy_bait", {"bait": id, "n": n}) < 0:
		super._buy_bait(id, n)


func _buy_gear(k: String) -> void:
	if not _online:
		super._buy_gear(k)
		return
	if await _spend("/buy_gear", {"gear": k}) < 0:
		super._buy_gear(k)


func _unlock_spot(id: String) -> void:
	if not _online:
		super._unlock_spot(id)
		return
	if await _spend("/unlock_spot", {"spot": id}) < 0:
		super._unlock_spot(id)


func _craft(recipe_id: String, n: int) -> void:
	if not _online:
		super._craft(recipe_id, n)
		return
	if await _spend("/craft", {"recipe": recipe_id, "n": n}) < 0:
		super._craft(recipe_id, n)


## 统一花钱入口。返回 1=成功（已刷新）／0=服务端明确拒绝（已 toast 原因）／-1=连不上要回落本地
func _spend(path_: String, body: Dictionary) -> int:
	var r: Dictionary = await _http("POST", path_, body)
	var d: Dictionary = r.get("data", {})
	if int(r.get("code", 0)) == 0:
		return -1                              # 连不上/超时：交给本地兜底，别把玩家卡在这儿
	if int(r.get("code", 0)) != 200 or not bool(d.get("ok", false)):
		if d.has("reason"):
			toast.emit(_reason_text(str(d.get("reason", ""))))
		else:
			return -1
		return 0
	_apply_profile(d)
	if d.has("toast") and str(d.get("toast")) != "":
		toast.emit(str(d.get("toast")))
	_emit(_build())
	await _refresh()          # 买饵/升级后拉一次 bootstrap，背包数字当场对齐（不等下次进桌）
	return 1


func _reason_text(reason: String) -> String:
	match reason:
		"no_coins":
			return "金币不够"
		"no_points":
			return "鱼拓不够"
		"max_level":
			return "已经满级了"
		"already":
			return "已经解锁过了"
		"no_material":
			return "材料不够"
		_:
			return "操作失败（%s）" % reason


# ================================================================ 服务端数据 → 本地态
func _apply_bootstrap(d: Dictionary) -> void:
	var pv: Variant = d.get("profile", null)
	if typeof(pv) != TYPE_DICTIONARY:
		push_error("[solo-live] bootstrap 缺 profile，按失败处理")
		return
	var p: Dictionary = (pv as Dictionary)
	coins = int(p.get("coins", coins))
	points = int(p.get("points", points))
	var g: Dictionary = p.get("gear", {})
	for k in g.keys():
		gear[str(k)] = int(g[k])
	if p.has("spot"):
		spot = str(p["spot"])
	var su: Array = p.get("spots_unlocked", [])
	if not su.is_empty():
		spots_unlocked.clear()                 # 解锁也以库为准（否则本地残留的解锁会盖住服务端）
		for s in su:
			spots_unlocked[str(s)] = true
	var dx: Dictionary = d.get("dex", {})
	var entries: Dictionary = dx.get("entries", {})
	# 服务端 → 本地图鉴形状：库用 best_weight，前端图鉴读 max_weight（不换名 deck 面板直接报错）
	dex = {}
	for sid in entries.keys():
		var e: Dictionary = entries[sid]
		dex[str(sid)] = {
			"unlocked": true,
			"first_at": str(e.get("first_at", "")),
			"count": int(_num(e.get("count"), 0.0)),
			"max_weight": _num(e.get("best_weight"), 0.0),
			"best_stars": int(_num(e.get("best_stars"), 1.0)),
		}
	var inv: Dictionary = d.get("inventory", {})
	baits = (inv.get("baits", {}) as Dictionary).duplicate(true)   # 库为权威：整表替换，不做合并
	item_inv = (inv.get("items", {}) as Dictionary).duplicate(true)
	fish_inv = []
	var rows: Array = inv.get("fish", [])
	for f in rows:
		if typeof(f) == TYPE_DICTIONARY:
			fish_inv.append(_enrich_fish(f))
	var cr: Dictionary = inv.get("creel", {})
	_creel_used = int(cr.get("used", _count_creel()))
	var daily: Dictionary = d.get("daily", {})
	gifts_today = int(daily.get("gifts_cap", Data.GIFT_DAILY_CAP)) - int(daily.get("gifts_left",
			Data.GIFT_DAILY_CAP))


func _apply_profile(d: Dictionary) -> void:
	var p: Variant = d.get("profile", null)
	if typeof(p) == TYPE_DICTIONARY:
		if (p as Dictionary).has("coins"):
			coins = int((p as Dictionary)["coins"])
		if (p as Dictionary).has("points"):
			points = int((p as Dictionary)["points"])
		var g: Variant = (p as Dictionary).get("gear", null)
		if typeof(g) == TYPE_DICTIONARY:
			for k in (g as Dictionary).keys():
				gear[str(k)] = int((g as Dictionary)[k])
		var su: Variant = (p as Dictionary).get("spots_unlocked", null)
		if typeof(su) == TYPE_ARRAY:
			for s in (su as Array):
				spots_unlocked[str(s)] = true
	# 服务端可选项会显式回 null（dex_delta/fish/daily 都可能是 null），一律先判类型再用
	var dd: Variant = d.get("dex_delta", null)
	if typeof(dd) == TYPE_DICTIONARY:
		var sid := str((dd as Dictionary).get("species_id", ""))
		if sid != "":
			var e: Dictionary = dex.get(sid, {"unlocked": true, "first_at": "",
					"count": 0, "max_weight": 0.0, "best_stars": 1})
			e["unlocked"] = true
			e["count"] = int(_num((dd as Dictionary).get("count"), float(e.get("count", 0))))
			e["max_weight"] = _num((dd as Dictionary).get("best_weight"), float(e.get("max_weight", 0.0)))
			dex[sid] = e
	var f: Variant = d.get("fish", null)
	if typeof(f) == TYPE_DICTIONARY and not (f as Dictionary).is_empty():
		fish_inv.append(_enrich_fish(f))
	var daily: Variant = d.get("daily", null)
	if typeof(daily) == TYPE_DICTIONARY and (daily as Dictionary).has("gifts_left"):
		gifts_today = int((daily as Dictionary).get("gifts_cap", Data.GIFT_DAILY_CAP)) \
				- int((daily as Dictionary).get("gifts_left"))


# ================================================================ HTTP 小工具
## 返回 {code:int, data:Dictionary}；超时/网络错误 code=0（调用方按失败处理）
func _http(method: String, path_: String, body: Dictionary) -> Dictionary:
	var req := HTTPRequest.new()
	req.timeout = 6.0
	add_child(req)
	var headers := PackedStringArray(["Content-Type: application/json"])
	var err := OK
	if method == "GET":
		err = req.request(_base + BASE_PATH + path_, headers, HTTPClient.METHOD_GET)
	else:
		err = req.request(_base + BASE_PATH + path_, headers, HTTPClient.METHOD_POST,
				JSON.stringify(body))
	if err != OK:
		req.queue_free()
		return {"code": 0, "data": {}}
	var res: Array = await req.request_completed
	req.queue_free()
	var code := int(res[1]) if res.size() > 1 else 0
	var text := ""
	if res.size() > 3 and res[3] != null:
		text = (res[3] as PackedByteArray).get_string_from_utf8()
	var data: Variant = JSON.parse_string(text) if text != "" else {}
	return {"code": code, "data": data if typeof(data) == TYPE_DICTIONARY else {}}


# ================================================================ 抛竿前置 / 鱼护计数（服务端为权威）
## 抛竿前置检查改成看「服务端鱼护」：fish_inv 才是库里 status='creel' 的鱼，
## 本地 creel 只是本次出钓的记账数组，重启就空，拿它判上限会在后期误卡
func _cast() -> void:
	if kind == "mock" or not _online:
		super._cast()
		return
	if _phase != PHASE_IDLE:
		return
	if _creel_used >= Data.CREEL_CAP:
		toast.emit("鱼护满了，先结算再出钓")
		return
	if int(baits.get(bait, 0)) <= 0:
		toast.emit("这种鱼饵用完了，换一种或去合成")
		return
	if str(Data.bait(bait).get("src", "")) != "free":
		baits[bait] = int(baits.get(bait, 0)) - 1      # 与服务端 /cast 各扣一次，数对齐
	_t = 0.0
	_pending = {}
	_catch = {}
	_set_phase(PHASE_CASTING)


## HUD 的「鱼护 N/8」按库里的鱼算（离线演示时才用本地数组）
func _build() -> Dictionary:
	var s: Dictionary = super._build()
	if kind != "mock":
		s["creel"] = {"used": _creel_used, "cap": Data.CREEL_CAP}
	return s


## 鱼护占用 = 服务端 status='creel' 的行数（keep 过的鱼算物品栏，不占鱼护）
func _count_creel() -> int:
	var n := 0
	for f in fish_inv:
		if str((f as Dictionary).get("status", "creel")) == "creel":
			n += 1
	return n


## 服务端的鱼行只有 id/name/size/weight/stars/perfect/at，物品栏要价/可售/上报这些
## 靠本地表补（表是 DTO，不是账面，补了不写库）
func _fish_list(a: Array) -> Array:
	var out := []
	for f in a:
		if typeof(f) == TYPE_DICTIONARY:
			out.append(_enrich_fish(f))
	return out


func _enrich_fish(f: Dictionary) -> Dictionary:
	var out: Dictionary = f.duplicate(true)
	var sp: Dictionary = Data.species(str(out.get("species_id", "")))
	if not sp.is_empty():
		var stars := int(_num(out.get("stars"), 1.0))
		out["rarity"] = str(sp.get("rarity", "common"))
		out["cat"] = str(sp.get("cat", ""))
		out["protected"] = bool(sp.get("protected", false))
		out["sellable"] = Data.sellable(sp)
		out["report_only"] = Data.report_only(sp)
		out["price"] = Data.sell_price(sp, float(_num(out.get("weight"), 0.0)), stars)
		out["points"] = Data.release_points(sp, stars)
	return out
