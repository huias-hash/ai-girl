class_name FishingSoloTrack
extends RefCounted
## 追带核心（v2 §2）—— 纯逻辑、零节点、种子化可重放；UI 只读 view()，测试走 simulate()。
##
## 规则（v2 定案，v1 数值整表作废）：
##   · 钩子：按住加速上升（+power_max），松开加速下坠（−power_max_down），点按 <0.12s 抵消下坠
##           并进入 0.25s 悬停保持窗（≥4Hz 点按可真正悬停）；触顶/触底速度归零并反弹 20%；
##           位置再经一阶平滑 hook_lag（手感延迟来源）。
##   · 绿带：hold（停）→ telegraph（预告：目标虚影 + 方向箭头）→ move（匀速滑向新目标）→ hold；
##           另有 surge（鱼发力：1.8~2.6s 一次、0.6s 内快速下移 0.12~0.18，逼玩家松一下再按）。
##   · 进度（2026-12-14 进度制定案，参考星露谷）：带内按 fill_rate 上涨、带外按 drain_rate 下降；
##           满 1 = 上鱼，见 0 = 脱钩。**没有固定秒数 T**，时长由表现决定（新手 15~20s / 熟练 5~8s）。
##   · 失败：进度见 0，或连续脱带满 tension_s（3s，挂机/走神必脱钩），或兜底超时 90s。
##   · 鱼性（5 档）：smooth 稳、floater 偏上、sinker 偏下、dart 短停长窜、mixed 默认；
##           鱼性同时改绿带走位与速度/停顿，不只是快慢。
##   · 精通：全程零脱带 = 完美捕获（品质 +1 星）；不惩罚失败，只奖励精通。
##   · 贪心：宝箱副目标（30%），要够它得短暂离开绿带；鱼跑了箱子也没。
## 加速度常量 v2 未给数值，POWER_ACCEL / POWER_FALL 为【提案】。
## 裁决已定（2026-12-14）：完全不动 3s 内因连续脱带脱钩（tension 规则保留，与进度见 0 并存）。

const POWER_MAX := 0.90          # v2 §2.1 按住上限（/s）
const POWER_MAX_DOWN := 0.70     # v2 §2.1 松开下限（/s）；硬校验 ≥ band_speed_max × 1.5
const POWER_ACCEL := 2.60        # 【提案】上升加速度（/s²）
const POWER_FALL := 2.20         # 【提案】下坠加速度（/s²）
const TAP_S := 0.12              # 点按判定窗（v2 §2.1）
const HOVER_HOLD_S := 0.25       # 【提案】点按后悬停保持窗（v2 只写"抵消下坠"，未给时长；
                                 #   取 0.25s 使 ≥4Hz 点按可真正悬停，与验收 5 对齐）
const BOUNCE := 0.20             # 触边反弹比例（v2 §2.1）
const HOOK_LAG_BASE := 0.12      # 钩子惯性（v2 §2.1）
const HOOK_LAG_MAX := 0.05       # 钓竿满级
const TENSION_FILL_S := 3.0      # 连续脱带容忍（v2 §2.2 统一 3.0s）
const TENSION_RECOVER_S := 0.80  # 带内张力全额回落用时（v2 §2.4 验算要求 ≤ 带内时长）
const CHEST_CHANCE := 0.30       # v2 §2.5
const CHEST_APPEAR_MIN := 1.0
const CHEST_APPEAR_MAX := 3.0
const CHEST_OFFSET := 0.20       # 宝箱相对绿带边缘的固定偏移（带外）
const CHEST_HALF := 0.05         # 宝箱判定半宽
const CHEST_NEED_S := 1.2        # 【提案】宝箱自身进度需求
const START_PROGRESS := 0.18      # 起手进度（0.18 的底 + 0.6s 不扣进度，保证开局不误判）
const MOVE_MEAN := 0.35          # 验算用平均移动距离（v2 §2.3 停顿占比表）
# —— 「鱼发力」脉冲（2026-12-14 节奏调优）：每 1.8~2.6s 一次，绿带在 0.6s 内快速下移
#    0.12~0.18，然后回稳。逼玩家"松一下再按"，而不是一路按住过关。
const SURGE_GAP_MIN := 1.8
const SURGE_GAP_MAX := 2.6
const SURGE_DUR := 0.6
const SURGE_DROP_MIN := 0.12
const SURGE_DROP_MAX := 0.18

var params: Dictionary = {}
var seed_value := 0
var rng := RandomNumberGenerator.new()

var t := 0.0
var h := 0.5                    # 钩子位置（0=底 1=顶），已含惯性平滑
var v := 0.0
var holding := false
var band_c := 0.5
var band_w := 0.3
var band_state := "hold"        # hold / telegraph / move
var band_target := 0.5
var telegraph_left := 0.0
var progress := 0.0
var in_band := true
var out_t := 0.0                # 连续脱带时长（UI 计时环）
var tension := 0.0              # 0..1，涨满脱钩
var in_band_time := 0.0
var perfect := true
var chest := false              # 本局是否出宝箱
var chest_side := 1.0
var chest_progress := 0.0
var chest_done := false
var chest_t := 0.0
var outcome := ""               # "" | landed | snapped | timeout

var _h_raw := 0.5
var _press_t := 0.0
var _hover_left := 0.0
var _dwell_left := 0.0
var _need := 1.0
var _timeout := 30.0
var _fill_rate := 0.2
var _drain_rate := 0.06
var _behavior := "mixed"
var _grace := 0.0
var _speed := 0.2
var _telegraph := 0.5
var _dwell_min := 1.0
var _dwell_max := 2.0
var _hook_lag := HOOK_LAG_BASE
var _tension_fill := TENSION_FILL_S
var _tension_recover := TENSION_RECOVER_S

# 鱼发力脉冲态（0 表示空闲）
var _surge_left := 0.0
var _surge_rate := 0.0
var _surge_target := 0.5
var _surge_gap_left := 2.2


func setup(p: Dictionary, seed_: int) -> void:
	params = p.duplicate(true)
	seed_value = seed_
	rng.seed = seed_
	band_w = float(params.get("w", 0.3))
	_fill_rate = maxf(float(params.get("fill_rate", 0.2)), 0.01)
	_drain_rate = maxf(float(params.get("drain_rate", 0.06)), 0.01)
	_behavior = str(params.get("behavior", "mixed"))
	_timeout = float(params.get("timeout", 90.0))
	_speed = float(params.get("band_speed", 0.2))
	_telegraph = float(params.get("telegraph", 0.5))
	_dwell_min = float(params.get("dwell_min", 1.0))
	_dwell_max = float(params.get("dwell_max", 2.0))
	# 鱼性：dart 更急、smooth 更慢更久（速度上限已在 validate_track 用基础值守过）
	match _behavior:
		"dart":
			_speed *= 1.35
			_telegraph *= 0.7
			_dwell_min *= 0.6
			_dwell_max *= 0.6
		"smooth":
			_speed *= 0.75
			_dwell_min *= 1.35
			_dwell_max *= 1.35
	_hook_lag = maxf(float(params.get("hook_lag", HOOK_LAG_BASE)), 0.01)
	_tension_fill = maxf(float(params.get("tension_s", TENSION_FILL_S)), 0.1)
	_tension_recover = TENSION_RECOVER_S
	t = 0.0
	h = 0.5
	_h_raw = 0.5
	v = 0.0
	holding = false
	_press_t = 0.0
	_hover_left = 0.0
	band_c = 0.5
	band_target = 0.5
	band_state = "hold"
	telegraph_left = 0.0
	_dwell_left = rng.randf_range(_dwell_min, _dwell_max) * 0.5   # 开局先歇半拍再动
	progress = START_PROGRESS        # 起手给一点底（否则第一帧就被判脱钩）
	_grace = 0.6
	in_band = true
	out_t = 0.0
	tension = 0.0
	in_band_time = 0.0
	perfect = true
	chest = rng.randf() < float(params.get("chest_chance", CHEST_CHANCE))
	chest_t = rng.randf_range(CHEST_APPEAR_MIN, CHEST_APPEAR_MAX)
	chest_side = 1.0 if rng.randf() < 0.5 else -1.0
	chest_progress = 0.0
	chest_done = false
	outcome = ""
	_surge_left = 0.0
	_surge_rate = 0.0
	_surge_gap_left = rng.randf_range(float(params.get("surge_gap_min", SURGE_GAP_MIN)),
			float(params.get("surge_gap_max", SURGE_GAP_MAX)))


func press() -> void:
	if holding:
		return
	holding = true
	_press_t = 0.0
	_hover_left = 0.0
	if v < 0.0:
		v = 0.0    # 按下即抵消下坠（v2 §2.1「点按抵消下坠」）


func release() -> void:
	if not holding:
		return
	holding = false
	if _press_t < TAP_S:
		v = 0.0
		_hover_left = HOVER_HOLD_S    # 点按 → 悬停保持窗（学 Stardew 的 repeated pressing）


func step(dt: float) -> void:
	if outcome != "":
		return
	t += dt
	_step_hook(dt)
	_step_band(dt)
	_step_judge(dt)
	_step_chest(dt)
	if progress >= 1.0:
		outcome = "landed"
	elif progress <= 0.0:
		outcome = "snapped"
	elif out_t >= _tension_fill:
		outcome = "snapped"       # 连续脱带满 3s（挂机/走神必脱钩，v2 §2.2 张力规则保留）
	elif t >= _timeout:
		outcome = "timeout"


func _step_hook(dt: float) -> void:
	if holding:
		_press_t += dt
		if _press_t < TAP_S:
			v = 0.0                                  # 点按窗内不加力（悬停）
		else:
			v = move_toward(v, POWER_MAX, POWER_ACCEL * dt)
	elif _hover_left > 0.0:
		_hover_left -= dt
		v = 0.0                                      # 点按后的悬停保持窗
	else:
		v = move_toward(v, -POWER_MAX_DOWN, POWER_FALL * dt)
	_h_raw += v * dt
	if _h_raw <= 0.0:
		_h_raw = 0.0
		if v < 0.0:
			v = -v * BOUNCE
	elif _h_raw >= 1.0:
		_h_raw = 1.0
		if v > 0.0:
			v = -v * BOUNCE
	h += (_h_raw - h) * (1.0 - exp(-dt / _hook_lag))


func _step_band(dt: float) -> void:
	if _surge_left > 0.0:
		# 鱼发力：绿带按固定速率快速下移，到点即回稳
		band_c = move_toward(band_c, _surge_target, _surge_rate * dt)
		_surge_left -= dt
		if _surge_left <= 0.0 or is_equal_approx(band_c, _surge_target):
			_surge_left = 0.0
			band_state = "hold"
			_dwell_left = rng.randf_range(_dwell_min, _dwell_max)
			_surge_gap_left = rng.randf_range(float(params.get("surge_gap_min", SURGE_GAP_MIN)),
					float(params.get("surge_gap_max", SURGE_GAP_MAX)))
		return
	# 脉冲只在"带稳住了"之后计时/触发：否则长距离移动刚结束就立刻发力，
	# 会让慢手（0.6s 反应）连续脱带 >3s 直接脱钩（实测 mythic 16/20）。
	if band_state == "hold":
		_surge_gap_left -= dt
	if _surge_gap_left <= 0.0 and band_state == "hold":
		var lo := _band_lo()
		# 位移按带宽比例封顶（0.18 对 mythic 的 0.16 带是"整条带跳走"，会让慢手直接脱钩）
		var drop := minf(rng.randf_range(float(params.get("surge_drop_min", SURGE_DROP_MIN)),
				float(params.get("surge_drop_max", SURGE_DROP_MAX))), band_w * 0.55)
		_surge_target = clampf(band_c - drop, lo, maxf(1.0 - lo, lo + 0.01))
		_surge_rate = absf(band_c - _surge_target) / SURGE_DUR
		if _surge_rate <= 0.0:
			_surge_gap_left = SURGE_GAP_MIN
			return
		_surge_left = SURGE_DUR
		band_state = "surge"
		return
	match band_state:
		"hold":
			_dwell_left -= dt
			if _dwell_left <= 0.0:
				band_state = "telegraph"
				telegraph_left = _telegraph
				band_target = _pick_target()
		"telegraph":
			telegraph_left -= dt
			if telegraph_left <= 0.0:
				band_state = "move"
		"move":
			band_c = move_toward(band_c, band_target, _speed * dt)
			if is_equal_approx(band_c, band_target):
				band_state = "hold"
				_dwell_left = rng.randf_range(_dwell_min, _dwell_max)
				# 移动结束至少稳 1.2s 再谈发力，避免"移动 + 脉冲"叠成一次长脱带
				_surge_gap_left = maxf(_surge_gap_left, 1.2)


func _band_lo() -> float:
	# 绿带中心不许贴到 0/1：钩子在底/顶时必须**明确脱带**（否则"走神必脱钩"这条会偶发不成立）
	return band_w * 0.5 + 0.03


func _pick_target() -> float:
	var lo := _band_lo()
	var hi := maxf(1.0 - lo, lo + 0.01)
	# 鱼性决定绿带"怎么动"（不只是快慢）
	match _behavior:
		"floater":
			return rng.randf_range(clampf(band_c + 0.12, lo, hi), hi)
		"sinker":
			return rng.randf_range(lo, clampf(band_c - 0.06, lo, hi))
		"smooth":
			var step := rng.randf_range(0.10, 0.22)
			if rng.randf() < 0.5:
				step = -step
			return clampf(band_c + step, lo, hi)
		"dart":
			# 突进：一跳就到远处（离当前至少 0.35，真的"窜"）
			var far_hi := hi if band_c < 0.5 else clampf(band_c - 0.35, lo, hi)
			var far_lo := clampf(band_c + 0.35, lo, hi) if band_c < 0.5 else lo
			if far_lo <= far_hi:
				return rng.randf_range(far_lo, far_hi)
			return lo if band_c > 0.5 else hi
	return rng.randf_range(lo, hi)


## 进度制判定（星露谷式）：带内 fill 涨、带外 drain 掉；满 1 上鱼、见 0 脱钩。
## 时长由表现决定（新手 15~20s / 熟练 5~8s），不再有写死的 T 秒数。
func _step_judge(dt: float) -> void:
	in_band = absf(h - band_c) <= band_w * 0.5
	var drain_ok := true
	if _grace > 0.0:
		_grace -= dt
		drain_ok = false                       # 开局 0.6s 不扣进度，给够反应
	if in_band:
		progress += _fill_rate * dt
		in_band_time += dt
		out_t = 0.0
		tension = maxf(0.0, tension - dt / _tension_recover)
	else:
		out_t += dt
		perfect = false
		tension = minf(1.0, tension + dt / _tension_fill)
		if drain_ok:
			progress -= _drain_rate * dt
	progress = clampf(progress, 0.0, 1.0)


func chest_pos() -> float:
	return clampf(band_c + chest_side * (band_w * 0.5 + CHEST_OFFSET), 0.03, 0.97)


func chest_active() -> bool:
	return chest and not chest_done and t >= chest_t


func _step_chest(dt: float) -> void:
	if not chest_active():
		return
	if absf(h - chest_pos()) <= CHEST_HALF:
		chest_progress += dt
		if chest_progress >= CHEST_NEED_S:
			chest_done = true


## UI 只读视图（每帧由宿主调用；不含任何可写引用）
func view() -> Dictionary:
	return {
		"t": t, "h": h, "v": v, "holding": holding,
		"band_c": band_c, "band_w": band_w, "band_state": band_state,
		"band_target": band_target, "telegraph_left": telegraph_left,
		"surge_left": _surge_left, "surge": _surge_left > 0.0, "behavior": _behavior,
		"progress": progress, "need": 1.0, "timeout": _timeout,
		"in_band": in_band, "out_t": out_t, "tension": tension,
		"tension_fill_s": _tension_fill, "perfect": perfect,
		"chest": chest_active(), "chest_pos": chest_pos(),
		"chest_progress": chest_progress, "chest_need": CHEST_NEED_S,
		"chest_done": chest_done, "outcome": outcome,
	}


## 结算上报（→ 后端 track_result；后端只记账不重算，v1 §13 信任边界同款）
func result() -> Dictionary:
	return {
		"outcome": outcome,
		"perfect": perfect and outcome == "landed",
		"chest": chest_done and outcome == "landed",
		"in_band_s": in_band_time, "elapsed_s": t,
		"progress": progress, "need": 1.0,
	}


## 停顿占比（v2 §2.3 校验用：要求 ≥ 55%，即一半以上时间无需操作）
static func rest_ratio(p: Dictionary) -> float:
	var dwell := (float(p.get("dwell_min", 1.0)) + float(p.get("dwell_max", 2.0))) * 0.5
	var tele := float(p.get("telegraph", 0.5))
	var move_s := MOVE_MEAN / maxf(float(p.get("band_speed", 0.2)), 0.001)
	return (dwell + tele) / (dwell + tele + move_s)


## 自动化模拟（v2 §10 验收 1~5）：prof = {reaction_s, sees_telegraph, idle, distract_at, distract_s}
## 返回 result() 字典（outcome/perfect/chest/in_band_s/elapsed_s）。
static func simulate(p: Dictionary, seed_: int, prof: Dictionary = {}) -> Dictionary:
	var tr := new()
	tr.setup(p, seed_)
	var react := float(prof.get("reaction_s", 0.6))
	var sees := bool(prof.get("sees_telegraph", true))
	var idle := bool(prof.get("idle", false))
	var distract_at := float(prof.get("distract_at", -1.0))
	var distract_s := float(prof.get("distract_s", 0.0))
	var dt := 1.0 / 60.0
	var aim := tr.band_c
	var last_change := 0.0
	var prev_state := tr.band_state
	var prev_target := tr.band_target
	var tap_phase := 0.0
	var guard := 0
	while tr.outcome == "" and guard < 60 * 240:
		guard += 1
		if tr.band_state != prev_state or not is_equal_approx(tr.band_target, prev_target):
			prev_state = tr.band_state
			prev_target = tr.band_target
			last_change = tr.t
		if tr.t - last_change >= react:
			aim = tr.band_target if (sees and tr.band_state == "telegraph") else tr.band_c
		var distracted := distract_at >= 0.0 and tr.t >= distract_at \
				and tr.t < distract_at + distract_s
		if idle or distracted:
			if tr.holding:
				tr.release()
		else:
			# 预判式控带（人类会"提前松手刹车"，不是纯 bang-bang）：
			#   需要上升 → 按住，但松手后的滑行距离会冲过头时提前松手；
			#   需要下降 → 松手；到位（|err| ≤ 0.02）→ 点按悬停。
			var err := aim - tr.h
			if err > 0.02:
				var coast := (tr.v * tr.v) / (2.0 * POWER_FALL) if tr.v > 0.0 else 0.0
				if tr.v > 0.0 and tr.h + coast > aim:
					if tr.holding:
						tr.release()
				elif not tr.holding:
					tr.press()
			elif err < -0.02:
				if tr.holding:
					tr.release()
			else:
				tap_phase += dt
				if tap_phase >= 0.06:
					tap_phase = 0.0
					if tr.holding:
						tr.release()
					else:
						tr.press()
		tr.step(dt)
	return tr.result()
