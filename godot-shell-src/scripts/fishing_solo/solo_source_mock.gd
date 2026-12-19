class_name FishingSoloMockSource
extends "res://scripts/fishing_solo/solo_source.gd"
## 离线演示数据源（后端未就绪期的替身）：本地实现 v1 §2.6 全流程 + v2 经济/图鉴/物品栏。
##
## 目的：让前端**全流程可点、可验收**（抛竿→假咬→真咬→提竿→追带→鱼卡→处置→图鉴/物品栏→结算）。
## 边界：演示数据，**不产生权威数据**；任何数值以后端快照为准（LiveSource 接管后本文件只留测试用）。
## 追带本身不在这里跑：这里只发参数 + 种子，宿主用 FishingSoloTrack 本地演算后回 track_result
## （与现有钓鱼桌"引擎零计时器、本端 60fps 演出"的分工一致）。

const Data := preload("res://scripts/fishing_solo/solo_data.gd")

const CAST_S := 0.9
## 节奏（2026-12-14 用户定案二版：改「进度制」，参考星露谷）：
## 等待 3~12s 基础值，再按鱼饵/窝点加速（好饵更快咬，别一刀切拉长）；假咬最多 3 次、间隔 2.5~4.5s；
## 追带不再有固定秒数，改为带内涨进度/带外掉进度（见 solo_track.gd）；真咬提竿窗仍 3.0s。
const WAIT_MIN_S := 3.0
const WAIT_MAX_S := 12.0
const FAKE_GAP_MIN_S := 2.5
const FAKE_GAP_MAX_S := 4.5
const FAKE_WINDOW_S := 1.2
const STRIKE_WINDOW_S := 3.0          # 真咬后提竿窗（v1 定案"不考反应力"，≥600ms 硬底线）
const MISS_HOLD_S := 1.0              # 空竿/脱钩收尾（线松钩空的 1s，再回 idle）
const LAND_HOLD_S := 1.0              # 上鱼出水演出（竿扬+水花+鱼在空中摆尾），演完才弹鱼卡
const MAX_FAKES := 3
const FISH_CAP := 20                  # 裁决 4：鱼 20 / 物品 30 / 饵 12
const ITEM_CAP := 30
const BAIT_CAP := 12

var rng := RandomNumberGenerator.new()

# —— 演示持久态（重启即失，后端接管后由快照下发）——
var coins := 500
var points := 120
var gear := {"rod": 0, "line": 0, "hook": 0}
var spots_unlocked := {"stream": true}
var spot := "stream"
var bait := "dough"
var baits := {"dough": 999, "worm": 5, "corn": 3, "shrimp": 2, "lure": 1, "glow": 1,
		"ferment": 0, "liver": 0, "bone": 0, "star": 0, "timesand": 0, "omni": 1}
var creel: Array = []                 # 本次出钓的鱼护（结算用）
var fish_inv: Array = []              # 物品栏·鱼
var item_inv := {}                    # 物品 id → 数量
var dex := {}                         # species_id → {unlocked, first_at, count, max_weight, best_stars}
var stats := {"total_caught": 0, "perfect_count": 0, "max_weight": 0.0, "best_streak": 0,
		"streak": 0, "legendary_count": 0, "mythic_count": 0, "items_salvaged": 0,
		"chests_opened": 0, "gifts": 0, "shares": 0, "released": 0, "reported": 0}
var achievements_done := {}
var gifts_today := 0
var session := {"catches": [], "coins": 0, "points": 0, "items": 0, "perfect": 0,
		"misses": 0, "new_species": 0, "best": {}}

# —— 流程态 ——
var _phase := PHASE_IDLE
var _t := 0.0                         # 自抛竿起的绝对秒（剧本时间轴）
var _phase_t := 0.0                   # 当前阶段内秒
var _script: Array = []               # [{at, kind: fake|real}]
var _next_idx := 0
var _pending := {}                    # 已决定未揭示的渔获
var _catch := {}                      # 鱼卡（揭示后）
var _track_params := {}
var _track_seed := 0
var _miss_reason := ""


func _ready() -> void:
	kind = "mock"
	available = true
	rng.randomize()
	_emit(_build())


func _process(delta: float) -> void:
	if not available:
		return
	_t += delta
	_phase_t += delta
	match _phase:
		PHASE_CASTING:
			if _phase_t >= CAST_S:
				_enter_waiting()
		PHASE_WAITING:
			if _next_idx < _script.size() and _t >= float(_script[_next_idx]["at"]):
				var k := str(_script[_next_idx]["kind"])
				_next_idx += 1
				if k == "fake":
					_set_phase(PHASE_BITE_FAKE)
				else:
					_set_phase(PHASE_STRIKE)
		PHASE_BITE_FAKE:
			if _phase_t >= FAKE_WINDOW_S:
				_set_phase(PHASE_WAITING)
		PHASE_STRIKE:
			if _phase_t >= STRIKE_WINDOW_S:
				_miss("escaped")           # 真咬窗关闭 = 跑鱼
		PHASE_MISS:
			if _phase_t >= MISS_HOLD_S:
				_set_phase(PHASE_IDLE)
		PHASE_LAND:
			# 上鱼演出 1s（竿扬/水花/鱼在空中摆尾）演完才弹鱼卡，不瞬切
			if _phase_t >= LAND_HOLD_S:
				_set_phase(PHASE_CARD)


# ================================================================ 请求入口
func request(type_: String, params: Dictionary = {}) -> void:
	match type_:
		REQ_ENTER, REQ_DEX, REQ_INVENTORY:
			_emit(_build())
		REQ_SET_SPOT:
			_set_spot(str(params.get("spot", "")))
		REQ_SET_BAIT:
			_set_bait(str(params.get("bait", "")))
		REQ_CAST:
			_cast()
		REQ_STRIKE:
			_strike()
		REQ_TRACK_RESULT:
			_track_result(params)
		REQ_DISPOSE:
			_dispose(str(params.get("how", "keep")))
		REQ_CONTINUE:
			if _phase == PHASE_CARD:
				_set_phase(PHASE_IDLE)
		REQ_SETTLE:
			_set_phase(PHASE_SETTLE)
		REQ_CRAFT:
			_craft(str(params.get("recipe", "")), int(params.get("n", 1)))
		REQ_BUY_BAIT:
			_buy_bait(str(params.get("bait", "")), int(params.get("n", 1)))
		REQ_BUY_GEAR:
			_buy_gear(str(params.get("gear", "")))
		REQ_UNLOCK_SPOT:
			_unlock_spot(str(params.get("spot", "")))
		REQ_GIFT:
			_gift(str(params.get("kind", "")), str(params.get("id", "")), int(params.get("n", 1)))
		REQ_INV_ACTION:
			_inv_action(str(params.get("how", "")), str(params.get("kind", "")),
					str(params.get("id", "")), int(params.get("n", 1)))
		REQ_SHARE:
			_share(params)
		_:
			push_warning("[solo-mock] 未知请求 %s" % type_)


# ================================================================ 流程
func _set_phase(p: String) -> void:
	_phase = p
	_phase_t = 0.0
	_emit(_build())


func _cast() -> void:
	if _phase != PHASE_IDLE:
		return
	if creel.size() >= Data.CREEL_CAP:
		toast.emit("鱼护满了，先结算再出钓")
		return
	if int(baits.get(bait, 0)) <= 0:
		toast.emit("这种鱼饵用完了，换一种或去合成")
		return
	if str(Data.bait(bait).get("src", "")) != "free":
		baits[bait] = int(baits.get(bait, 0)) - 1
	_t = 0.0
	_pending = {}
	_catch = {}
	_set_phase(PHASE_CASTING)


func _enter_waiting() -> void:
	# 等待不写死：基础 3~12s，有饵/好窝点更快咬（星露谷式"有饵更快"，不是一刀切拉长）
	var mult := _bite_speed_mult()
	var at := rng.randf_range(WAIT_MIN_S, WAIT_MAX_S) * mult
	_script = []
	for _i in rng.randi_range(0, MAX_FAKES):
		_script.append({"at": at, "kind": "fake"})
		at += rng.randf_range(FAKE_GAP_MIN_S, FAKE_GAP_MAX_S) * mult
	_script.append({"at": maxf(at, WAIT_MIN_S * mult), "kind": "real"})
	_next_idx = 0
	_set_phase(PHASE_WAITING)


## 咬口提速系数：饵越好、窝点越深 → 越快（1.0 = 最慢的素饵/浅溪）
func _bite_speed_mult() -> float:
	var b: Dictionary = Data.bait(bait)
	var bait_k := float(b.get("speed", 1.0))
	var sp: Dictionary = Data.spot(spot)
	var spot_k := float(sp.get("speed", 1.0))
	return clampf(bait_k * spot_k, 0.35, 1.0)


func _strike() -> void:
	if _phase == PHASE_BITE_FAKE:
		_miss("empty")                  # 假咬提竿 = 空竿
	elif _phase == PHASE_STRIKE:
		_start_tracking()


func _start_tracking() -> void:
	_pending = _roll_catch()
	var rarity := str(_pending.get("rarity", "common"))
	var size := str(_pending.get("size", "M"))
	_track_params = Data.track_params(rarity, size, gear, str(_pending.get("species_id", "")))
	var errs: Array = Data.validate_track(_track_params)
	if not errs.is_empty():
		push_error("[solo-mock] 追带参数非法：%s" % str(errs))
		toast.emit("追带参数非法，已取消本竿")
		_miss("empty")
		return
	_track_seed = rng.randi()
	_set_phase(PHASE_TRACKING)


func _track_result(r: Dictionary) -> void:
	if _phase != PHASE_TRACKING:
		return
	var o := str(r.get("outcome", ""))
	if o != "landed":
		_miss(o)                        # snapped / timeout
		return
	_finish_catch(r)


func _finish_catch(r: Dictionary) -> void:
	var c: Dictionary = _pending.duplicate(true)
	var perfect := bool(r.get("perfect", false))
	var chest := bool(r.get("chest", false))
	c["perfect"] = perfect
	c["chest"] = chest
	if str(c.get("kind", "")) == "fish":
		var sp: Dictionary = Data.species(str(c["species_id"]))
		var stars := int(c["stars"])
		if perfect:
			stars = mini(3, stars + 1)  # 完美捕获：品质 +1 星（v2 §2.4）
		c["stars"] = stars
		c["price"] = Data.sell_price(sp, float(c["weight"]), stars)
		c["points"] = Data.release_points(sp, stars)
		c["sellable"] = Data.sellable(sp)
		c["report_only"] = Data.report_only(sp)
		c["protected"] = bool(sp.get("protected", false))
		c["is_new"] = not dex.has(str(c["species_id"]))
		c["new_bonus"] = Data.new_bonus(sp) if bool(c["is_new"]) else 0
		_register_dex(c)
		_register_stats(c)
		if bool(c["is_new"]):
			points += int(c["new_bonus"])
			session["points"] = int(session["points"]) + int(c["new_bonus"])
			session["new_species"] = int(session["new_species"]) + 1
			toast.emit("新种！图鉴 +1，鱼拓 +%d" % int(c["new_bonus"]))
	else:
		stats["items_salvaged"] = int(stats["items_salvaged"]) + 1
		session["items"] = int(session["items"]) + 1
	if chest:
		var bonus := 20 + 20 * Data.RARITY_ORDER.find(str(c.get("rarity", "common")))
		c["chest_coins"] = bonus
		coins += bonus
		session["coins"] = int(session["coins"]) + bonus
		stats["chests_opened"] = int(stats["chests_opened"]) + 1
		toast.emit("宝箱 +%d 金币" % bonus)
	_check_achievements()
	_catch = c
	_set_phase(PHASE_LAND)              # 先演出（1s 出水）再弹鱼卡


func _register_dex(c: Dictionary) -> void:
	var id := str(c["species_id"])
	var e: Dictionary = dex.get(id, {"unlocked": true, "first_at": "演示", "count": 0,
			"max_weight": 0.0, "best_stars": 0})
	e["count"] = int(e["count"]) + 1
	e["max_weight"] = maxf(float(e["max_weight"]), float(c["weight"]))
	e["best_stars"] = maxi(int(e["best_stars"]), int(c["stars"]))
	dex[id] = e


func _register_stats(c: Dictionary) -> void:
	stats["total_caught"] = int(stats["total_caught"]) + 1
	stats["streak"] = int(stats["streak"]) + 1
	stats["best_streak"] = maxi(int(stats["best_streak"]), int(stats["streak"]))
	stats["max_weight"] = maxf(float(stats["max_weight"]), float(c["weight"]))
	if bool(c.get("perfect", false)):
		stats["perfect_count"] = int(stats["perfect_count"]) + 1
		session["perfect"] = int(session["perfect"]) + 1
	var r := str(c.get("rarity", ""))
	if r == "legendary":
		stats["legendary_count"] = int(stats["legendary_count"]) + 1
	elif r == "mythic":
		stats["mythic_count"] = int(stats["mythic_count"]) + 1
	var best: Dictionary = session["best"]
	if best.is_empty() or float(c["weight"]) > float(best.get("weight", 0.0)):
		session["best"] = {"name": str(c["name"]), "weight": float(c["weight"]), "rarity": r}


func _miss(reason: String) -> void:
	_miss_reason = reason
	stats["streak"] = 0
	session["misses"] = int(session["misses"]) + 1
	_pending = {}
	_set_phase(PHASE_MISS)


func _dispose(how: String) -> void:
	if _phase != PHASE_CARD:
		return
	var c: Dictionary = _catch
	match how:
		"sell":
			if not bool(c.get("sellable", false)):
				toast.emit("这种鱼不能卖")
				return
			coins += int(c.get("price", 0))
			session["coins"] = int(session["coins"]) + int(c.get("price", 0))
		"release":
			points += int(c.get("points", 0))
			session["points"] = int(session["points"]) + int(c.get("points", 0))
			stats["released"] = int(stats["released"]) + 1
		"report":
			points += int(c.get("points", 0))
			session["points"] = int(session["points"]) + int(c.get("points", 0))
			stats["reported"] = int(stats["reported"]) + 1
			toast.emit("已上报，鱼拓 +%d" % int(c.get("points", 0)))
		"gift":
			if gifts_today >= Data.GIFT_DAILY_CAP:
				toast.emit("今天送她的已经满 %d 条了" % Data.GIFT_DAILY_CAP)
				return
			gifts_today += 1
			stats["gifts"] = int(stats["gifts"]) + 1
			toast.emit("已送给她：%s" % str(c.get("name", "")))
		_:  # keep
			if str(c.get("kind", "")) == "fish":
				if fish_inv.size() >= FISH_CAP:
					toast.emit("物品栏的鱼满了（%d 格）" % FISH_CAP)
					return
				fish_inv.append(c)
			else:
				var iid := str(c.get("item_id", ""))
				if item_inv.size() >= ITEM_CAP and not item_inv.has(iid):
					toast.emit("物品栏满了（%d 格）" % ITEM_CAP)
					return
				item_inv[iid] = int(item_inv.get(iid, 0)) + 1
	if str(c.get("kind", "")) == "fish":
		creel.append({"name": str(c["name"]), "weight": float(c["weight"]),
				"rarity": str(c["rarity"]), "stars": int(c["stars"])})
	session["catches"].append({"name": str(c.get("name", "")), "how": how})
	_catch = {}
	_set_phase(PHASE_IDLE)


# ================================================================ 经济 / 物品栏
func _set_spot(id: String) -> void:
	if id == "" or Data.spot(id).is_empty():
		return
	if not bool(spots_unlocked.get(id, false)):
		toast.emit("这个钓场还没解锁")
		return
	spot = id
	_emit(_build())


func _set_bait(id: String) -> void:
	if id == "" or Data.bait(id).is_empty():
		return
	if int(baits.get(id, 0)) <= 0:
		toast.emit("没有这种鱼饵")
		return
	bait = id
	_emit(_build())


func _ing_count(k: String) -> int:
	if k == "fish_common":
		return _count_fish(func(sp: Dictionary) -> bool: return str(sp["rarity"]) == "common")
	if k == "fish_M":
		return _count_fish(func(sp: Dictionary) -> bool: return str(sp["size"]) == "M")
	if k == "fish_L":
		return _count_fish(func(sp: Dictionary) -> bool: return str(sp["size"]) == "L")
	if k == "fish_epic":
		return _count_fish(func(sp: Dictionary) -> bool: return str(sp["rarity"]) == "epic")
	return int(item_inv.get(k, 0))


func _count_fish(pred: Callable) -> int:
	var n := 0
	for f in fish_inv:
		var sp: Dictionary = Data.species(str(f.get("species_id", "")))
		if not sp.is_empty() and pred.call(sp):
			n += 1
	return n


func _ing_consume(k: String, n: int) -> void:
	if k.begins_with("fish_"):
		var left := n
		var i := fish_inv.size() - 1
		while i >= 0 and left > 0:
			var sp: Dictionary = Data.species(str(fish_inv[i].get("species_id", "")))
			var hit := false
			match k:
				"fish_common":
					hit = str(sp.get("rarity", "")) == "common"
				"fish_M":
					hit = str(sp.get("size", "")) == "M"
				"fish_L":
					hit = str(sp.get("size", "")) == "L"
				"fish_epic":
					hit = str(sp.get("rarity", "")) == "epic"
			if hit:
				fish_inv.remove_at(i)
				left -= 1
			i -= 1
		return
	item_inv[k] = maxi(0, int(item_inv.get(k, 0)) - n)
	if int(item_inv[k]) == 0:
		item_inv.erase(k)


func _craft(recipe_id: String, n: int) -> void:
	var rc := {}
	for r in Data.RECIPES:
		if str(r["id"]) == recipe_id:
			rc = r
	if rc.is_empty() or n <= 0:
		return
	for nd in rc["needs"]:
		if _ing_count(str(nd["k"])) < int(nd["n"]) * n:
			toast.emit("材料不够：%s" % str(rc["desc"]))
			return
	for nd in rc["needs"]:
		_ing_consume(str(nd["k"]), int(nd["n"]) * n)
	var out := str(rc["out"])
	baits[out] = int(baits.get(out, 0)) + int(rc["n"]) * n
	toast.emit("合成 %s ×%d" % [str(Data.bait(out).get("name", out)), int(rc["n"]) * n])
	_emit(_build())


func _buy_bait(id: String, n: int) -> void:
	var b: Dictionary = Data.bait(id)
	if b.is_empty() or n <= 0 or int(b.get("price", 0)) <= 0:
		return
	var cost := int(b["price"]) * n
	if coins < cost:
		toast.emit("金币不够（需要 %d）" % cost)
		return
	coins -= cost
	baits[id] = int(baits.get(id, 0)) + n
	toast.emit("买入 %s ×%d" % [str(b["name"]), n])
	_emit(_build())


func _buy_gear(kind: String) -> void:
	if not Data.GEAR.has(kind):
		return
	var lvl := int(gear.get(kind, 0))
	var g: Dictionary = Data.GEAR[kind]
	if lvl >= int(g["max"]):
		toast.emit("%s 已满级" % str(g["name"]))
		return
	var cost := Data.GEAR_COST[lvl]
	if points < cost:
		toast.emit("鱼拓不够（需要 %d）" % cost)
		return
	points -= cost
	gear[kind] = lvl + 1
	toast.emit("%s 升到 %d 级" % [str(g["name"]), lvl + 1])
	_emit(_build())


func _unlock_spot(id: String) -> void:
	var s: Dictionary = Data.spot(id)
	if s.is_empty() or bool(spots_unlocked.get(id, false)):
		return
	var cost := int(s["cost"])
	if points < cost:
		toast.emit("鱼拓不够（需要 %d）" % cost)
		return
	points -= cost
	spots_unlocked[id] = true
	toast.emit("解锁钓场：%s" % str(s["name"]))
	_emit(_build())


func _gift(kind: String, id: String, n: int) -> void:
	if gifts_today >= Data.GIFT_DAILY_CAP:
		toast.emit("今天送她的已经满 %d 条了" % Data.GIFT_DAILY_CAP)
		return
	if kind == "fish":
		for i in range(fish_inv.size() - 1, -1, -1):
			if str(fish_inv[i].get("species_id", "")) == id:
				fish_inv.remove_at(i)
				gifts_today += 1
				stats["gifts"] = int(stats["gifts"]) + 1
				toast.emit("已送给她：%s" % str(Data.species(id).get("name", id)))
				_emit(_build())
				return
	elif kind == "item" and int(item_inv.get(id, 0)) >= n and n > 0:
		var it: Dictionary = Data.item(id)
		if not bool(it.get("gift", false)):
			toast.emit("这个她不一定想要")
			return
		_ing_consume(id, n)
		gifts_today += 1
		stats["gifts"] = int(stats["gifts"]) + 1
		toast.emit("已送给她：%s" % str(it.get("name", id)))
		_emit(_build())


## 物品栏内动作（裁决 4：鱼/物品在物品栏里也能卖/放生/送她）
func _inv_action(how: String, kind: String, id: String, n: int) -> void:
	if n <= 0 or id == "":
		return
	if how == "gift":
		_gift(kind, id, n)
		return
	if kind == "fish":
		for i in range(fish_inv.size() - 1, -1, -1):
			var f: Dictionary = fish_inv[i]
			if str(f.get("species_id", "")) != id:
				continue
			if how == "sell" and not bool(f.get("sellable", false)):
				toast.emit("这种鱼不能卖")
				return
			coins += int(f.get("price", 0)) if how == "sell" else 0
			points += int(f.get("points", 0)) if how == "release" else 0
			fish_inv.remove_at(i)
			_emit(_build())
			return
		return
	var it: Dictionary = Data.item(id)
	if int(item_inv.get(id, 0)) < n:
		return
	if how == "sell":
		coins += int(it.get("coins", 0)) * n
	elif how == "release":
		points += int(it.get("points", 0)) * n
	_ing_consume(id, n)
	_emit(_build())


func _share(params: Dictionary) -> void:
	var target := str(params.get("target", "chat"))
	stats["shares"] = int(stats["shares"]) + 1
	toast.emit("已发布到%s（演示：真正发送走后端）"
			% ("对话" if target == "chat" else "我的说说"))
	_check_achievements()
	_emit(_build())


# ================================================================ 渔获决定
func _roll_catch() -> Dictionary:
	if rng.randf() < Data.ITEM_CHANCE:
		return _roll_item()
	var pool: Array = []
	var weights: Array = []
	var total := 0.0
	for sp in Data.SPECIES:
		var spots: Array = sp["spots"]
		if not spots.has(spot):
			continue
		var w := float(Data.RARITY_PROB.get(str(sp["rarity"]), 0.01)) \
				* Data.bait_mult(sp, bait)
		if w <= 0.0:
			continue
		pool.append(sp)
		weights.append(w)
		total += w
	var pick := rng.randf() * total
	var acc := 0.0
	var chosen: Dictionary = pool[0]
	for i in pool.size():
		acc += float(weights[i])
		if pick <= acc:
			chosen = pool[i]
			break
	var weight := Data.roll_weight(chosen, rng)
	return {"kind": "fish", "species_id": str(chosen["id"]), "name": str(chosen["name"]),
		"rarity": str(chosen["rarity"]), "size": str(chosen["size"]),
		"weight": weight, "stars": Data.stars_for(chosen, weight),
		"cat": str(chosen["cat"]), "desc": str(chosen.get("desc", ""))}


func _roll_item() -> Dictionary:
	var roll := rng.randf()
	var cat := "trash"
	if roll > 0.93:
		cat = "special"
	elif roll > 0.85:
		cat = "treasure"
	elif roll > 0.70:
		cat = "relic"
	elif roll > 0.50:
		cat = "material"
	var pool: Array = []
	for it in Data.ITEMS:
		if str(it["cat"]) == cat:
			pool.append(it)
	var it: Dictionary = pool[rng.randi_range(0, pool.size() - 1)]
	var rarity := "common"
	if cat == "material" or cat == "special":
		rarity = "uncommon"
	elif cat == "relic" or cat == "treasure":
		rarity = "rare"
	return {"kind": "item", "item_id": str(it["id"]), "name": str(it["name"]),
		"rarity": rarity, "size": "S", "cat": cat, "weight": 0.0, "stars": 1,
		"coins": int(it["coins"]), "points": int(it["points"]),
		"giftable": bool(it["gift"]), "desc": "打捞物 · %s" % str(Data.ITEM_CAT_ZH.get(cat, cat))}


# ================================================================ 成就
func _stat_of(key: String) -> float:
	if key == "dex_unlocked":
		return float(dex.size())
	return float(stats.get(key, 0))


func _check_achievements() -> void:
	for a in Data.ACHIEVEMENTS:
		var id := str(a["id"])
		if achievements_done.has(id):
			continue
		if _stat_of(str(a["stat"])) >= float(a["need"]):
			achievements_done[id] = true
			points += int(a.get("points", 0))
			if a.has("bait"):
				var bid := str(a["bait"])
				baits[bid] = int(baits.get(bid, 0)) + int(a.get("bait_n", 1))
			toast.emit("成就：%s（鱼拓 +%d）" % [str(a["name"]), int(a.get("points", 0))])


# ================================================================ 快照
func _summary_text() -> String:
	var n: int = (session["catches"] as Array).size()
	var spot_name := str(Data.spot(spot).get("name", spot))
	if n == 0:
		return "今天在%s空手而归，下次再来。" % spot_name
	var best: Dictionary = session["best"]
	var s := "今天在%s钓了 %d 条" % [spot_name, n]
	if int(session["perfect"]) > 0:
		s += "，其中 %d 条完美" % int(session["perfect"])
	if not best.is_empty():
		s += "，最重的是 %.1f kg 的%s" % [float(best["weight"]), str(best["name"])]
	s += "。金币 %s，鱼拓 %s。" % [str(session["coins"]), str(session["points"])]
	return s


func _build() -> Dictionary:
	var spots: Array = []
	for s in Data.SPOTS:
		spots.append({"id": str(s["id"]), "name": str(s["name"]), "cost": int(s["cost"]),
				"desc": str(s["desc"]), "unlocked": bool(spots_unlocked.get(str(s["id"]), false))})
	var bait_list: Array = []
	for b in Data.BAITS:
		bait_list.append({"id": str(b["id"]), "name": str(b["name"]), "price": int(b["price"]),
				"src": str(b["src"]), "count": int(baits.get(str(b["id"]), 0))})
	var gear_list: Array = []
	for k in Data.GEAR:
		var g: Dictionary = Data.GEAR[k]
		var lvl := int(gear.get(k, 0))
		gear_list.append({"id": k, "name": str(g["name"]), "desc": str(g["desc"]),
				"level": lvl, "max": int(g["max"]),
				"next_cost": Data.GEAR_COST[lvl] if lvl < int(g["max"]) else -1})
	var items: Array = []
	for k in item_inv.keys():
		var it: Dictionary = Data.item(str(k))
		items.append({"id": str(k), "name": str(it.get("name", k)), "cat": str(it.get("cat", "")),
				"count": int(item_inv[k]), "coins": int(it.get("coins", 0)),
				"points": int(it.get("points", 0)), "gift": bool(it.get("gift", false))})
	var ach: Array = []
	for a in Data.ACHIEVEMENTS:
		ach.append({"id": str(a["id"]), "name": str(a["name"]), "need": float(a["need"]),
				"value": _stat_of(str(a["stat"])), "done": achievements_done.has(str(a["id"])),
				"points": int(a.get("points", 0))})
	var snap := {
		"contract": CONTRACT_VERSION, "source": kind, "phase": _phase,
		"spot": spot, "spots": spots,
		"bait": bait, "baits": bait_list,
		"wallet": {"coins": coins, "points": points},
		"gear": gear_list,
		"creel": {"used": creel.size(), "cap": Data.CREEL_CAP},
		"gifts_left": Data.GIFT_DAILY_CAP - gifts_today,
		"bite": {"left_s": maxf(0.0, STRIKE_WINDOW_S - _phase_t) if _phase == PHASE_STRIKE else 0.0,
				"window_s": STRIKE_WINDOW_S},
		"track": _track_params.duplicate(true) if _phase == PHASE_TRACKING else {},
		"track_seed": _track_seed,
		"catch": _catch.duplicate(true) if (_phase == PHASE_CARD or _phase == PHASE_LAND) else {},
		"miss": {"reason": _miss_reason} if _phase == PHASE_MISS else {},
		"dex": {"unlocked": dex.size(), "total": Data.SPECIES.size(), "entries": dex.duplicate(true)},
		"inventory": {"fish": fish_inv.duplicate(true), "items": items,
				"cap": {"fish": FISH_CAP, "items": ITEM_CAP, "baits": BAIT_CAP}},
		"recipes": Data.RECIPES.duplicate(true),
		"achievements": ach,
		"session": session.duplicate(true),
		"summary": {"text": _summary_text()} if _phase == PHASE_SETTLE else {},
	}
	return snap
