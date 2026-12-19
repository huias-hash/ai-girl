extends SceneTree
## _test_fishing_solo.gd —— 独自垂钓前端框架 headless 验收（v2 §10 验收 1~5 + 数据表自检）。
## 用法：
##   godot --headless --path godot-shell-src --script res://_test_fishing_solo.gd
## 计数式断言（不裸 assert：debug 构建里 assert 失败会中断 _initialize，进程悬挂）；
## 退出码 = quit(1 if failed>0 else 0)；脚本错误不改退出码，另看日志里的 SCRIPT ERROR 行。
## 覆盖：参数硬校验 / 停顿占比 / 慢手全档可过 / 熟手 / 走神脱钩 / 不操作失败 /
##       点按悬停 / 种子可重放 / 宝箱 30% / 完美标记 / 鱼种表完整性 / 经济规则。

const Data := preload("res://scripts/fishing_solo/solo_data.gd")
const Track := preload("res://scripts/fishing_solo/solo_track.gd")

var passed := 0
var failed := 0


func _initialize() -> void:
	var tests: Array[String] = [
		"test_validate_all", "test_rest_ratio", "test_progress_mechanic", "test_slow_hand", "test_fast_hand",
		"test_distracted_snaps", "test_idle_fails", "test_tap_hover",
		"test_deterministic", "test_chest_rate", "test_perfect_flag",
		"test_species_table", "test_economy", "test_layout_and_contrast",
		"test_b3_layout_and_contrast",
	]
	for t in tests:
		var r: Variant = call(t)
		if r != true:
			failed += 1
			push_error("FAIL %s: 未跑完（运行时错误？）" % t)
	print("Results: %d passed, %d failed" % [passed, failed])
	quit(1 if failed > 0 else 0)


func _ok(cond: bool, what: String) -> void:
	if cond:
		passed += 1
		print("  PASS  %s" % what)
	else:
		failed += 1
		printerr("  FAIL  %s" % what)


func _p(rarity: String, size := "M", gear := {}) -> Dictionary:
	return Data.track_params(rarity, size, gear)


## 进度制（2026-12-14 定案）：无固定 T 秒数；带内涨、带外掉；时长由表现决定
func test_progress_mechanic() -> bool:
	var bad: Array[String] = []
	for r in Data.RARITY_ORDER:
		var p: Dictionary = _p(r)
		if not p.has("fill_rate") or not p.has("drain_rate") or p.has("T"):
			bad.append("%s 缺 fill/drain 或仍带 T" % r)
		elif float(p["fill_rate"]) <= 0.0 or float(p["drain_rate"]) <= 0.0:
			bad.append("%s fill/drain 非正" % r)
		elif not is_equal_approx(float(p["timeout"]), Data.TRACK_TIMEOUT_S):
			bad.append("%s timeout 不是兜底值" % r)
	_ok(bad.is_empty(), "进度制参数齐备（6 档 fill/drain，无固定 T）%s" % ["" if bad.is_empty() else " → " + str(bad)])
	# 鱼性：5 档全部有物种落位
	var used := {}
	for sp in Data.SPECIES:
		used[Data.behavior_of(str(sp["id"]))] = true
	var missing: Array[String] = []
	for b in Data.BEHAVIORS:
		if not used.has(b):
			missing.append(b)
	_ok(missing.is_empty(), "5 种鱼性都有物种落位（%d 类）%s" % [used.size(),
			"" if missing.is_empty() else " → 缺 " + str(missing)])
	# 时长由表现决定（无写死秒数）：全程在带内 ≈ (1−起手进度)/fill_rate；档位越高越久
	var elapsed := {}
	for r in Data.RARITY_ORDER:
		elapsed[r] = float(Track.simulate(_p(r), 777,
				{"reaction_s": 0.2, "sees_telegraph": true})["elapsed_s"])
	var expects: Array[String] = []
	for r in ["common", "mythic"]:
		var p: Dictionary = _p(r)
		var ideal: float = (1.0 - Track.START_PROGRESS) / float(p["fill_rate"])
		if absf(float(elapsed[r]) - ideal) > ideal * 0.35:
			expects.append("%s 实测 %.1fs ≠ 理论 %.1fs" % [r, float(elapsed[r]), ideal])
	_ok(expects.is_empty() and float(elapsed["common"]) < float(elapsed["mythic"]),
			"时长由 fill_rate 决定（common %.1fs < mythic %.1fs）%s"
			% [float(elapsed["common"]), float(elapsed["mythic"]),
			"" if expects.is_empty() else " → " + str(expects)])
	return true


## v2 §2.1 硬校验：全稀有度 × 全体型 × 满级钓具都不得违反 power_max_down ≥ speed×1.5
func test_validate_all() -> bool:
	var bad: Array[String] = []
	for r in Data.RARITY_ORDER:
		for sz in ["S", "M", "L", "XL"]:
			for g in [{}, {"rod": 4, "line": 4, "hook": 4}]:
				var errs: Array = Data.validate_track(_p(r, sz, g))
				if not errs.is_empty():
					bad.append("%s/%s/%s: %s" % [r, sz, str(g), str(errs)])
	_ok(bad.is_empty(), "参数硬校验全通过（%d 组合）%s" % [6 * 4 * 2, "" if bad.is_empty() else " → " + str(bad)])
	return true


## v2 §2.3：停顿占比 ≥ 55%
func test_rest_ratio() -> bool:
	for r in Data.RARITY_ORDER:
		var ratio: float = Track.rest_ratio(_p(r))
		_ok(ratio >= 0.55, "停顿占比 %s = %.1f%%（≥55%%）" % [r, ratio * 100.0])
	return true


## 验收 1：慢手（反应 0.6s，不看预告）全档可过
func test_slow_hand() -> bool:
	for r in Data.RARITY_ORDER:
		var landed := 0
		var fails: Array[String] = []
		for s in range(20):
			var res: Dictionary = Track.simulate(_p(r), 1000 + s,
					{"reaction_s": 0.6, "sees_telegraph": false})
			if str(res["outcome"]) == "landed":
				landed += 1
			else:
				fails.append("%d:%s@%.1fs" % [1000 + s, str(res["outcome"]), float(res["elapsed_s"])])
		_ok(landed == 20, "慢手 0.6s 不看预告 %s 可过 20/20（实得 %d%s）"
				% [r, landed, "" if fails.is_empty() else " 失败样本 " + ", ".join(fails)])
	return true


## 验收 2：熟手（0.25s，看预告）全档可过，且完美率可观（只奖励精通）
func test_fast_hand() -> bool:
	for r in Data.RARITY_ORDER:
		var landed := 0
		var perfect := 0
		for s in range(20):
			var res: Dictionary = Track.simulate(_p(r), 2000 + s,
					{"reaction_s": 0.25, "sees_telegraph": true})
			if str(res["outcome"]) == "landed":
				landed += 1
			if bool(res["perfect"]):
				perfect += 1
		_ok(landed == 20, "熟手 0.25s %s 可过 20/20（实得 %d，完美 %d）" % [r, landed, perfect])
	return true


## 验收 3：走神 5s → 脱钩（连续脱带容忍 3.0s）。
## 低档 T 虽短，但开局绿带只停半拍就动，不操作时钩子会沉底脱带 → 全档一致脱钩。
func test_distracted_snaps() -> bool:
	for r in Data.RARITY_ORDER:
		var snapped := 0
		for s in range(10):
			var res: Dictionary = Track.simulate(_p(r), 3000 + s,
					{"reaction_s": 0.4, "sees_telegraph": true,
					"distract_at": 0.5, "distract_s": 5.0})
			if str(res["outcome"]) == "snapped":
				snapped += 1
		_ok(snapped == 10, "走神 5s %s 脱钩 10/10（实得 %d）" % [r, snapped])
	return true


## 验收 1 反面：完全不操作必失败（出口按 v2 §2.2 张力规则先到 = snapped；见文件头待裁决）
func test_idle_fails() -> bool:
	var tally := {"snapped": 0, "timeout": 0, "landed": 0}
	for r in Data.RARITY_ORDER:
		for s in range(5):
			var res: Dictionary = Track.simulate(_p(r), 4000 + s, {"idle": true})
			var o := str(res["outcome"])
			tally[o] = int(tally.get(o, 0)) + 1
	_ok(int(tally["landed"]) == 0 and int(tally["snapped"]) + int(tally["timeout"]) == 30,
			"完全不操作 30/30 失败（snapped %d / timeout %d）"
			% [int(tally["snapped"]), int(tally["timeout"])])
	return true


## 验收 5：点按悬停 —— 10Hz 点按 1s，钩子不下坠
func test_tap_hover() -> bool:
	var tr := Track.new()
	tr.setup(_p("common"), 77)
	tr.chest = false
	for i in range(10):
		tr.press()
		for _k in range(6):
			tr.step(1.0 / 60.0)      # 按 0.10s < TAP_S
		tr.release()
		for _k in range(6):
			tr.step(1.0 / 60.0)
	_ok(absf(tr.h - 0.5) < 0.02, "点按悬停 1s 后钩子位移 %.4f（<0.02）" % absf(tr.h - 0.5))
	# 对照：完全不按 1s 应明显下坠
	var tr2 := Track.new()
	tr2.setup(_p("common"), 77)
	tr2.chest = false
	for _i in range(60):
		tr2.step(1.0 / 60.0)
	_ok(tr2.h < 0.45, "不按 1s 钩子下坠到 %.3f（<0.45）" % tr2.h)
	return true


## 种子可重放：同参数同种子 → 同结果（后端复算/客诉排查的前提）
func test_deterministic() -> bool:
	var a: Dictionary = Track.simulate(_p("epic"), 424242, {"reaction_s": 0.5})
	var b: Dictionary = Track.simulate(_p("epic"), 424242, {"reaction_s": 0.5})
	_ok(str(a) == str(b), "同种子两次模拟结果一致")
	return true


## v2 §2.5：宝箱出现率 ≈ 30%
func test_chest_rate() -> bool:
	var n := 0
	for s in range(300):
		var tr := Track.new()
		tr.setup(_p("rare"), 5000 + s)
		if tr.chest:
			n += 1
	var rate := float(n) / 300.0
	_ok(rate > 0.22 and rate < 0.38, "宝箱出现率 %.1f%%（目标 30%%）" % (rate * 100.0))
	return true


## 完美标记：全程在带内 → perfect；完全不操作（必脱带）→ 非完美（只奖励精通，不惩罚失败）
func test_perfect_flag() -> bool:
	var clean: Dictionary = Track.simulate(_p("common"), 9,
			{"reaction_s": 0.05, "sees_telegraph": true})
	var sloppy: Dictionary = Track.simulate(_p("rare"), 9, {"idle": true})
	_ok(bool(clean["perfect"]) and not bool(sloppy["perfect"]),
			"完美标记正确（全程在带内 perfect=%s / 脱带过 perfect=%s）"
			% [str(clean["perfect"]), str(sloppy["perfect"])])
	return true


## 鱼种表完整性：39 种 / id 唯一 / 钓场·鱼饵·物品·配方引用有效 / 类别数量符合 v1 §5.3
func test_species_table() -> bool:
	var ids := {}
	var cats := {"living": 0, "extinct": 0, "fantasy": 0}
	var spot_ids: Array = []
	for s in Data.SPOTS:
		spot_ids.append(str(s["id"]))
	var bait_ids: Array = []
	for b in Data.BAITS:
		bait_ids.append(str(b["id"]))
	var item_ids: Array = []
	for it in Data.ITEMS:
		item_ids.append(str(it["id"]))
	var bad: Array[String] = []
	for sp in Data.SPECIES:
		var id := str(sp["id"])
		if ids.has(id):
			bad.append("重复 id " + id)
		ids[id] = true
		cats[str(sp["cat"])] = int(cats.get(str(sp["cat"]), 0)) + 1
		if not Data.RARITY_TRACK.has(str(sp["rarity"])):
			bad.append(id + " 稀有度未知")
		if not Data.SIZE_MULT.has(str(sp["size"])):
			bad.append(id + " 体型未知")
		for st in sp["spots"]:
			if not spot_ids.has(str(st)):
				bad.append("%s 钓场未知 %s" % [id, str(st)])
		for bt in sp["baits"]:
			if not bait_ids.has(str(bt)):
				bad.append("%s 鱼饵未知 %s" % [id, str(bt)])
		if float(sp["wmin"]) > float(sp["wmax"]) or float(sp["std"]) <= 0.0:
			bad.append(id + " 重量区间非法")
	for rc in Data.RECIPES:
		if not bait_ids.has(str(rc["out"])):
			bad.append("配方产出未知 " + str(rc["out"]))
		for nd in rc["needs"]:
			var k := str(nd["k"])
			if not k.begins_with("fish_") and not item_ids.has(k):
				bad.append("配方材料未知 " + k)
	_ok(Data.SPECIES.size() == 39, "鱼种 39 种（实得 %d）" % Data.SPECIES.size())
	_ok(int(cats["living"]) == 19 and int(cats["extinct"]) == 6 and int(cats["fantasy"]) == 14,
			"类别数量 现生19/灭绝6/幻想14（实得 %d/%d/%d）"
			% [int(cats["living"]), int(cats["extinct"]), int(cats["fantasy"])])
	_ok(bad.is_empty(), "表引用完整性 %s" % ("" if bad.is_empty() else "→ " + str(bad)))
	return true


## 经济规则：保护种/入侵种/幻想种/普通鱼不可售；放生给鱼拓；新种奖金降档（裁决 10）
## 2026-12-16 批 4：common 只走放生（售价 1 金币没存在感 → 不可售）；湖解锁 300 → 90 鱼拓。
func test_economy() -> bool:
	var sturgeon: Dictionary = Data.species("sturgeon")
	var gar: Dictionary = Data.species("gar")
	var moon: Dictionary = Data.species("moonfish")
	var crucian: Dictionary = Data.species("crucian")
	var carp: Dictionary = Data.species("red_carp")
	_ok(Data.sell_price(sturgeon, 80.0, 1) == 0 and Data.release_points(sturgeon, 1) > 0,
			"保护种不可售、放生给鱼拓")
	_ok(Data.sellable(gar) == false and Data.report_only(gar) == true, "入侵种强制上报")
	_ok(Data.sell_price(moon, 20.0, 3) == 0, "幻想种不可售")
	_ok(Data.sellable(crucian) == false and Data.sell_price(crucian, 0.3, 1) == 0
			and Data.release_points(crucian, 1) > 0,
			"普通鱼只走放生（不可售；放生 %d 鱼拓）" % Data.release_points(crucian, 1))
	_ok(Data.sell_price(carp, 1.2, 1) >= 1,
			"uncommon 现生种可售（%.0f 金币）" % Data.sell_price(carp, 1.2, 1))
	var lake_cost := -1
	for s in Data.SPOTS:
		if str(s["id"]) == "lake":
			lake_cost = int(s["cost"])
	_ok(lake_cost >= 80 and lake_cost <= 100, "湖解锁价落在 80~100 鱼拓（实得 %d）" % lake_cost)
	_ok(int(Data.NEW_BONUS["mythic"]) == 1200 and int(Data.NEW_BONUS["common"]) == 1,
			"新种奖金按裁决 10 降一个数量级（mythic %d / common %d）"
			% [int(Data.NEW_BONUS["mythic"]), int(Data.NEW_BONUS["common"])])
	return true


## 批 2（2026-12-16 实测报告）：P1-1 追带读数几何（视觉稿重提产物）+ P1-10 次要文字对比度
func test_layout_and_contrast() -> bool:
	var r: Dictionary = FishingSoloLayout.RECTS
	var rd: Array = r["track_readout"]
	var col: Array = r["track_col"]
	var pn: Array = r["track_panel"]
	_ok(int(rd[2]) >= 180, "P1-1 读数栏宽 ≥180（实得 %d）" % int(rd[2]))
	_ok(int(rd[0]) + int(rd[2]) <= int(col[0]) and int(col[2]) >= 48,
			"P1-1 读数栏与竖柱不相交（读数右缘 %d ≤ 竖柱 x %d；竖柱宽 %d）"
			% [int(rd[0]) + int(rd[2]), int(col[0]), int(col[2])])
	_ok(int(col[0]) + int(col[2]) <= int(pn[0]) + int(pn[2]) - 16,
			"P1-1 竖柱仍在面板内（右缘 %d ≤ 面板右缘-16 %d）"
			% [int(col[0]) + int(col[2]), int(pn[0]) + int(pn[2]) - 16])
	# P1-10：白底上 次要正文色 对比度 ≥ 7:1（WCAG AAA 正文）；且没有改 UIKit 全局
	# （--script headless 下不加载 UIKit：ui_kit 依赖 autoload Sfx 编译不过 → 旧色/正文色写字面量）
	var c_sub := _contrast(Data.COL_SUB, Color.WHITE)
	var c_old := _contrast(Color(115.0 / 255.0, 115.0 / 255.0, 120.0 / 255.0), Color.WHITE)   # COL_TEXT_2 合成白底 ≈ #737378
	var c_text := _contrast(Color("#1d1d1f"), Color.WHITE)                                   # COL_TEXT
	_ok(c_sub >= 7.0, "P1-10 COL_SUB #%s 白底对比 %.2f:1（≥7）" % [Data.COL_SUB.to_html(false), c_sub])
	_ok(c_old < c_sub and c_old < 5.0, "P1-10 比原 UIKit.COL_TEXT_2（%.2f:1，贴 4.5 线）更深" % c_old)
	_ok(c_text > c_sub, "层级仍在：正文 %.1f:1 > 次要 %.1f:1" % [c_text, c_sub])
	return true


## 批 3（2026-12-17 视觉构图交底 §2）：可 headless 判定的几何 / 对比度项
## （渲染类项——帧率/钓竿投影/手/鱼影/远岸/竖条/剪影/观景不位移——在 _smoke_fishing_solo.gd 与实测记录里）
func test_b3_layout_and_contrast() -> bool:
	var r: Dictionary = FishingSoloLayout.RECTS
	# 验收 8：提示条槽位收到最窄（420，居中），不再横贯全屏
	var hb: Array = r["hintbar"]
	_ok(int(hb[2]) <= 420, "B3-8 提示条槽位宽 ≤420（实得 %d）" % int(hb[2]))
	var hb_cx := float(hb[0]) + float(hb[2]) * 0.5
	_ok(absf(hb_cx - 720.0) <= 1.0, "B3-8 提示条槽位居中（中心 %.1f）" % hb_cx)
	_ok(int(hb[1]) + int(hb[3]) <= 816, "B3-8 提示条底缘 ≤ 底栏顶 816（实得 %d）" % (int(hb[1]) + int(hb[3])))
	# 验收 10：新「设置」浮层槽位由 mockup 提取而来，在顶栏下方右侧且不出屏
	_ok(r.has("settings_pop"), "B3-10 RECTS 含 settings_pop（mockup 管线提取）")
	var sp: Array = r.get("settings_pop", [0, 0, 0, 0])
	_ok(int(sp[1]) >= 48 and int(sp[0]) + int(sp[2]) <= 1440 - 8 and int(sp[3]) >= 100,
			"B3-10 settings_pop [%d,%d,%d,%d] 在顶栏(48)下方且不出屏" % [int(sp[0]), int(sp[1]), int(sp[2]), int(sp[3])])
	# 批 3 尾巴（收口）：288×132 偏紧 → 320×156，右缘仍贴顶栏右内边距 1424
	_ok(int(sp[2]) >= 320 and int(sp[3]) >= 156 and int(sp[0]) + int(sp[2]) == 1440 - 16,
			"B3-tail settings_pop 放宽到 %d×%d 且右缘=1424（实得 [%d,%d,%d,%d]）"
			% [int(sp[2]), int(sp[3]), int(sp[0]), int(sp[1]), int(sp[2]), int(sp[3])])
	# 验收 7：追带深色面板 —— COL_NIGHT(#f5f5f7) 亮字压 COL_BOARD_BG(#1c1c1e)@0.86 透白合成底
	# （字面量 = ui_kit.gd 现有令牌值；--script headless 不加载 UIKit，同 P1-10 做法）
	var dk := Color("#1c1c1e")
	var bg := Color(0.86 * dk.r + 0.14, 0.86 * dk.g + 0.14, 0.86 * dk.b + 0.14)   # 0.86 面板叠在最亮白底上
	var c_main := _contrast(Color("#f5f5f7"), bg)      # COL_NIGHT 主文字
	var c_win := _contrast(Color("#34c759"), bg)       # COL_WIN_FILL 在带内状态字
	var c_gold := _contrast(Color("#f5c64f"), bg)      # COL_FX_GOLD 发力/宝箱
	var c_dsoft := _contrast(Color("#fdeaea"), bg)     # COL_DANGER_SOFT 脱带状态字
	var c_bad := _contrast(Color("#ff3b30"), bg)       # COL_DANGER_FILL 只配做条/环填充，不可当深底文字
	_ok(c_main >= 7.0, "B3-7 深底主文字 COL_NIGHT 对比 %.2f:1（≥7）" % c_main)
	_ok(c_win >= 4.5, "B3-7 深底 COL_WIN_FILL 状态字 %.2f:1（≥4.5）" % c_win)
	_ok(c_gold >= 4.5, "B3-7 深底 COL_FX_GOLD 字 %.2f:1（≥4.5）" % c_gold)
	_ok(c_dsoft >= 4.5, "B3-7 深底 COL_DANGER_SOFT 脱带字 %.2f:1（≥4.5）" % c_dsoft)
	_ok(c_bad < 4.5, "B3-7 记录：COL_DANGER_FILL 深底只有 %.2f:1（<4.5，只做填充色）" % c_bad)
	# 验收 11：免费饵（面团 src=free）在数据层标了 free（HUD / 物品栏据此显示 ×∞）
	_ok(str(Data.bait("dough").get("src", "")) == "free", "B3-11 面团 src=free（×∞ 判据）")
	var free_n := 0
	for b in Data.BAITS:
		if str(b.get("src", "")) == "free":
			free_n += 1
	_ok(free_n >= 1, "B3-11 免费饵 %d 种" % free_n)
	return true


func _lum(c: Color) -> float:
	var f := func(v: float) -> float:
		return v / 12.92 if v <= 0.03928 else pow((v + 0.055) / 1.055, 2.4)
	return 0.2126 * float(f.call(c.r)) + 0.7152 * float(f.call(c.g)) + 0.0722 * float(f.call(c.b))


func _contrast(a: Color, b: Color) -> float:
	var la := _lum(a)
	var lb := _lum(b)
	return (maxf(la, lb) + 0.05) / (minf(la, lb) + 0.05)
