extends Node
## Sfx —— 音效单例：预载真实 ogg（Kenney 套件，electron/renderer/game/assets/
## common/sfx/cards/ 同源拷贝到 res://sfx/），play(name) 播放。
## 键名与 DOM 版 shared/sfx.js 对齐：deal/flip/chip/win/lose/push。
## 映射：deal=card-slide-2 / flip=card-place-1 / chip=chips-stack-3 /
##       win=jingles_PIZZI02 / lose=jingles_PIZZI01 / push=chips-stack-3（押注退还）。
## 网页导出需用户手势后才能出声（浏览器策略）。

const SOUNDS := {
	"deal": "res://sfx/card-slide-2.ogg",
	"flip": "res://sfx/card-place-1.ogg",
	"chip": "res://sfx/chips-stack-3.ogg",
	"win": "res://sfx/jingles_PIZZI02.ogg",
	"lose": "res://sfx/jingles_PIZZI01.ogg",
	"push": "res://sfx/chips-stack-3.ogg",
	# —— 消除战斗（Kenney Sci-Fi Sounds，CC0，见 electron/renderer/game/assets/LICENSE.md）——
	"m3_pop": "res://sfx/m3-pop.ogg",
	"m3_burst": "res://sfx/m3-burst.ogg",
	"m3_fall": "res://sfx/m3-fall.ogg",
	"m3_combo1": "res://sfx/m3-combo1.ogg",
	"m3_combo2": "res://sfx/m3-combo2.ogg",
	"m3_combo3": "res://sfx/m3-combo3.ogg",
	"m3_combo4": "res://sfx/m3-combo4.ogg",
	"m3_ready": "res://sfx/m3-ready.ogg",
	"m3_skill": "res://sfx/m3-skill.ogg",
	"m3_hurt": "res://sfx/m3-hurt.ogg",
	"m3_heal": "res://sfx/m3-heal.ogg",
	# —— 弹珠台对决（Kenney Casino/Interface/Impact Sounds + 自合成，均 CC0，
	#    见 electron/renderer/game/assets/LICENSE.md）——
	"pk_launch": "res://sfx/pk-launch.ogg",
	"pk_peg": "res://sfx/pk-peg.ogg",
	"pk_pegset": "res://sfx/pk-pegset.ogg",
	"pk_pegdrop": "res://sfx/pk-pegdrop.ogg",
	"pk_item": "res://sfx/pk-item.ogg",
	"pk_chain": "res://sfx/pk-chain.ogg",
	"pk_slot": "res://sfx/pk-slot.ogg",
	"pk_swallow": "res://sfx/pk-swallow.ogg",
	"pk_settle": "res://sfx/pk-settle.ogg",
	"pk_counter": "res://sfx/pk-counter.ogg",
	# —— 钓鱼对决（批6 全自产/程序合成，gen_bgm.py 同源管线；详设 §10 清单，
	#    fs-reel_loop 导入参数 loop=true 循环+音高随张力）——
	"fs_cast": "res://sfx/fs-cast.ogg",
	"fs_splash": "res://sfx/fs-splash.ogg",
	"fs_bob_fake": "res://sfx/fs-bob_fake.ogg",
	"fs_bite_real": "res://sfx/fs-bite_real.ogg",
	"fs_strike_hit": "res://sfx/fs-strike_hit.ogg",
	"fs_miss": "res://sfx/fs-miss.ogg",
	"fs_reel_loop": "res://sfx/fs-reel_loop.ogg",
	"fs_burst": "res://sfx/fs-burst.ogg",
	"fs_snap": "res://sfx/fs-snap.ogg",
	"fs_escape": "res://sfx/fs-escape.ogg",
	"fs_land": "res://sfx/fs-land.ogg",
	"fs_card": "res://sfx/fs-card.ogg",
	"fs_wish": "res://sfx/fs-wish.ogg",
	"fs_round": "res://sfx/fs-round.ogg",
	"fs_win": "res://sfx/fs-win.ogg",
	"fs_lose": "res://sfx/fs-lose.ogg",
	"fs_draw": "res://sfx/fs-draw.ogg",
	# —— 骰子对决（G7；manifest godot-shell-src/sfx/dice_assets_manifest.json，
	#    三层：底噪床 dc_bed_NN / 落定层 dc_settle_N / 低频层 dc_thud_N；BGM 循环）——
	"dc_bed_01": "res://sfx/dc-bed-01.ogg",
	"dc_bed_02": "res://sfx/dc-bed-02.ogg",
	"dc_bed_03": "res://sfx/dc-bed-03.ogg",
	"dc_bed_04": "res://sfx/dc-bed-04.ogg",
	"dc_bed_05": "res://sfx/dc-bed-05.ogg",
	"dc_bed_06": "res://sfx/dc-bed-06.ogg",
	"dc_bed_07": "res://sfx/dc-bed-07.ogg",
	"dc_bed_08": "res://sfx/dc-bed-08.ogg",
	"dc_bed_09": "res://sfx/dc-bed-09.ogg",
	"dc_bed_10": "res://sfx/dc-bed-10.ogg",
	"dc_bed_11": "res://sfx/dc-bed-11.ogg",
	"dc_bed_12": "res://sfx/dc-bed-12.ogg",
	"dc_bed_13": "res://sfx/dc-bed-13.ogg",
	"dc_bed_14": "res://sfx/dc-bed-14.ogg",
	"dc_bed_15": "res://sfx/dc-bed-15.ogg",
	"dc_bed_16": "res://sfx/dc-bed-16.ogg",
	"dc_bed_17": "res://sfx/dc-bed-17.ogg",
	"dc_bed_18": "res://sfx/dc-bed-18.ogg",
	"dc_bed_19": "res://sfx/dc-bed-19.ogg",
	"dc_bed_20": "res://sfx/dc-bed-20.ogg",
	"dc_bed_21": "res://sfx/dc-bed-21.ogg",
	"dc_bed_22": "res://sfx/dc-bed-22.ogg",
	"dc_bed_23": "res://sfx/dc-bed-23.ogg",
	"dc_bed_24": "res://sfx/dc-bed-24.ogg",
	"dc_bed_25": "res://sfx/dc-bed-25.ogg",
	"dc_bed_26": "res://sfx/dc-bed-26.ogg",
	"dc_bed_27": "res://sfx/dc-bed-27.ogg",
	"dc_bed_28": "res://sfx/dc-bed-28.ogg",
	"dc_bed_29": "res://sfx/dc-bed-29.ogg",
	"dc_settle_1": "res://sfx/dc-settle-1.ogg",
	"dc_settle_2": "res://sfx/dc-settle-2.ogg",
	"dc_settle_3": "res://sfx/dc-settle-3.ogg",
	"dc_settle_4": "res://sfx/dc-settle-4.ogg",
	"dc_thud_1": "res://sfx/dc-thud-1.ogg",
	"dc_thud_2": "res://sfx/dc-thud-2.ogg",
	"dc_thud_3": "res://sfx/dc-thud-3.ogg",
	"dc_thud_4": "res://sfx/dc-thud-4.ogg",
	"dc_thud_5": "res://sfx/dc-thud-5.ogg",
	"dc_thud_6": "res://sfx/dc-thud-6.ogg",
	"bgm_dice": "res://bgm/dice_bgm.ogg",
	# —— 界面通用（P7：Kenney「Interface Sounds」CC0，见 assets/fishing/LICENSE.md）——
	"ui_click": "res://sfx/ui-click.ogg",
	"ui_back": "res://sfx/ui-back.ogg",
	"ui_confirm": "res://sfx/ui-confirm.ogg",
}

const VOLUMES := {
	"deal": -4.0,
	"flip": -4.0,
	"chip": -6.0,
	"win": -5.0,
	"lose": -5.0,
	"push": -10.0,
	"m3_pop": -8.0,
	"m3_burst": -6.0,
	"m3_fall": -12.0,
	"m3_combo1": -6.0,
	"m3_combo2": -6.0,
	"m3_combo3": -6.0,
	"m3_combo4": -6.0,
	"m3_ready": -6.0,
	"m3_skill": -7.0,
	"m3_hurt": -7.0,
	"m3_heal": -10.0,
	"pk_launch": -6.0,
	"pk_peg": -12.0,
	"pk_pegset": -6.0,
	"pk_pegdrop": -8.0,
	"pk_item": -6.0,
	"pk_chain": -5.0,
	"pk_slot": -6.0,
	"pk_swallow": -6.0,
	"pk_settle": -5.0,
	"pk_counter": -4.0,
	# 钓鱼：假咬轻、真咬重（全屏大字级注意力）、reel_loop 是持续循环底噪取最低档
	"fs_cast": -8.0,
	"fs_splash": -8.0,
	"fs_bob_fake": -12.0,
	"fs_bite_real": -4.0,
	"fs_strike_hit": -5.0,
	"fs_miss": -10.0,
	"fs_reel_loop": -10.0,
	"fs_burst": -5.0,
	"fs_snap": -6.0,
	"fs_escape": -7.0,
	"fs_land": -6.0,
	"fs_card": -8.0,
	"fs_wish": -5.0,
	"fs_round": -6.0,
	"fs_win": -5.0,
	"fs_lose": -6.0,
	"fs_draw": -8.0,
	# 骰子：底噪床 -10（manifest 推荐）；落定层 -6；低频层 -8（压 -6~-10dB）；
	# dc_settle_4 实测 RMS -34.6 偏低（批6 遗留），播放处补 +3dB 增益到 -3。
	"dc_bed_01": -10.0, "dc_bed_02": -10.0, "dc_bed_03": -10.0, "dc_bed_04": -10.0,
	"dc_bed_05": -10.0, "dc_bed_06": -10.0, "dc_bed_07": -10.0, "dc_bed_08": -10.0,
	"dc_bed_09": -10.0, "dc_bed_10": -10.0, "dc_bed_11": -10.0, "dc_bed_12": -10.0,
	"dc_bed_13": -10.0, "dc_bed_14": -10.0, "dc_bed_15": -10.0, "dc_bed_16": -10.0,
	"dc_bed_17": -10.0, "dc_bed_18": -10.0, "dc_bed_19": -10.0, "dc_bed_20": -10.0,
	"dc_bed_21": -10.0, "dc_bed_22": -10.0, "dc_bed_23": -10.0, "dc_bed_24": -10.0,
	"dc_bed_25": -10.0, "dc_bed_26": -10.0, "dc_bed_27": -10.0, "dc_bed_28": -10.0,
	"dc_bed_29": -10.0,
	"dc_settle_1": -6.0, "dc_settle_2": -6.0, "dc_settle_3": -6.0, "dc_settle_4": -3.0,
	"dc_thud_1": -8.0, "dc_thud_2": -8.0, "dc_thud_3": -8.0,
	"dc_thud_4": -8.0, "dc_thud_5": -8.0, "dc_thud_6": -8.0,
	"bgm_dice": -12.0,
	# 界面通用：click 轻、back 更轻、confirm 提示级
	"ui_click": -10.0,
	"ui_back": -12.0,
	"ui_confirm": -8.0,
}

var _players := {}
# 用户主音量 0..1（A3：宿主 window.html 经 iframe 查询串 ?vol=0..100 传入，
# 与 DOM 版 shared/sfx.js 的 localStorage 'game_vol' 同源同口径（存 0..1，
# 宿主侧 window.js 按 0..1 读、×100 后走 ?vol=）；默认 1 不变。
# 滑条调音走 set_user_volume()，这是全壳唯一音量口径（不碰 AudioServer 总线）
var master := 1.0

const BootArgs := preload("res://scripts/boot_args.gd")
const VOLUME_CFG := "user://game_vol.cfg"


func _ready() -> void:
	master = _initial_volume()
	for key: String in SOUNDS:
		var stream: AudioStream = load(SOUNDS[key])
		if stream == null:
			push_warning("Sfx: 缺失音效 %s" % SOUNDS[key])
			continue
		var p := AudioStreamPlayer.new()
		p.stream = stream
		p.volume_db = _db(key)
		add_child(p)
		_players[key] = p


func _db(key: String) -> float:
	# master=0 → -80dB 静音；否则按线性比例叠加在每音效基准 dB 上
	if master <= 0.0:
		return -80.0
	return VOLUMES.get(key, -6.0) + linear_to_db(master)


## 启动音量定标：web 读 localStorage 'game_vol'（滑条上次落点，0..1）> ?vol=（宿主透传
## 0..100）；AAR（非 web）读 user:// 落盘 > --vol=（0..100）；读不到/异常一律回落 1.0，不抛错。
func _initial_volume() -> float:
	if OS.has_feature("web"):
		var saved := str(JavaScriptBridge.eval(
			"try{localStorage.getItem('game_vol')||''}catch(e){''}", true))
		if saved != "":
			return clampf(float(saved), 0.0, 1.0)
		var search := str(JavaScriptBridge.eval("location.search", true))
		var idx := search.find("vol=")
		if idx != -1:
			var rest := search.substr(idx + 4)
			var end := rest.find("&")
			var raw := rest.substr(0, end) if end != -1 else rest
			return clampf(float(raw) / 100.0, 0.0, 1.0)
	elif OS.has_feature("android"):
		var persisted := _read_persisted_volume()
		if persisted >= 0.0:
			return persisted
		var raw := BootArgs.arg("vol")
		if raw != "":
			return clampf(float(raw) / 100.0, 0.0, 1.0)
	return 1.0


## AAR 落盘：读上次滑条落点（0..1）；无文件/异常返回 -1.0 由调用方回落。
func _read_persisted_volume() -> float:
	var cfg := ConfigFile.new()
	if cfg.load(VOLUME_CFG) != OK:
		return -1.0
	var v: Variant = cfg.get_value("volume", "master", -1.0)
	if typeof(v) == TYPE_FLOAT or typeof(v) == TYPE_INT:
		return clampf(float(v), 0.0, 1.0)
	return -1.0


## AAR 落盘：滑条改动后写回 user://（web 侧仍走 localStorage，见 ui_kit.gd）。
func persist_volume() -> void:
	var cfg := ConfigFile.new()
	cfg.set_value("volume", "master", master)
	cfg.save(VOLUME_CFG)


## 用户音量唯一写入口（滑条等共用，可重入）：更新 master 并实时重刷现存
## 播放器——与启动 _db 同一条 per-player 缩放路径，无第二套口径。
func set_user_volume(v: float) -> void:
	master = clampf(v, 0.0, 1.0)
	for key: String in _players:
		_players[key].volume_db = _db(key)


func play(name_: String) -> void:
	var p: AudioStreamPlayer = _players.get(name_)
	if p != null:
		p.play()
