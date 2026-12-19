extends Control
## 手机壳隔离后端联调冒烟：真实 WS 进桌 → 开局 → 下一手 → 收快照；落 report JSON。
## 跑法（Python 编排注入 AIGIRL_PORT）：
##   godot --path godot-mobile --rendering-driver opengl3 --resolution 720x1280 \
##         res://_smoke_mobile.tscn -- --game=blackjack|cardbattle
## 产物：$SMOKE_OUT/smoke_<game>.json
const BJ := preload("res://scripts/blackjack.gd")
const CB := preload("res://scripts/cardbattle.gd")
const BootArgs := preload("res://scripts/boot_args.gd")

var game: String
var host: Control
var phases: Array[String] = []
var errors: Array = []
var last: Dictionary = {}
var bet_sent := false
var act_sent := false
var t0 := 0.0


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	game = BootArgs.arg("game", "blackjack")
	ThemeTokens.apply(BootArgs.arg("theme", "light"), BootArgs.arg("primary", "peach"))
	host = BJ.new() if game == "blackjack" else CB.new()
	add_child(host)
	Net.state_received.connect(_on_state)
	Net.error_received.connect(_on_error)
	host.on_enter()
	t0 = Time.get_ticks_msec()
	print("SMOKE start game=", game)
	get_tree().create_timer(0.4).timeout.connect(_start_table)


func _start_table() -> void:
	# 先清掉上一手残留对局（后端不允许在 active 桌上直接 start），再开自己这桌。
	Net.send("game_abandon", {})
	get_tree().create_timer(0.35).timeout.connect(func():
		Net.send("game_start", {"game_type": game}))


func _on_state(s: Dictionary) -> void:
	last = s
	var gt: String = str(s.get("game_type", ""))
	if gt != "" and gt != game:
		return
	var ph: String = str(s.get("phase", ""))
	if ph != "" and (phases.is_empty() or phases[-1] != ph):
		phases.append(ph)
	print("SMOKE phase=", ph, " active=", s.get("active"), " balance=", s.get("balance"),
		" bet=", s.get("bet"), " result=", s.get("result"))
	if ph == "betting" and not bet_sent:
		bet_sent = true
		Net.send("game_bet", {"amount": 50})
	if ph == "player_turn" and not act_sent:
		act_sent = true
		if game == "blackjack":
			Net.send("game_action", {"action": "stand"})
		else:
			Net.send("game_action", {"action": "end_turn"})


func _on_error(p: Dictionary) -> void:
	errors.append(p)
	print("SMOKE error=", JSON.stringify(p))


func _process(_delta: float) -> void:
	var elapsed := (Time.get_ticks_msec() - t0) / 1000.0
	if elapsed > 25.0:
		_finish()


func _finish() -> void:
	var out_dir := OS.get_environment("SMOKE_OUT")
	if out_dir == "":
		out_dir = "./tools/output/mobile_games_smoke"
	var keys := last.keys()
	keys.sort()
	var report := {
		"game": game, "phases": phases, "balance": last.get("balance"),
		"active": last.get("active"), "bet": last.get("bet"),
		"result": last.get("result"), "errors": errors,
		"keys": keys, "elapsed_s": (Time.get_ticks_msec() - t0) / 1000.0,
	}
	var path := "%s/smoke_%s.json" % [out_dir, game]
	var f := FileAccess.open(path, FileAccess.WRITE)
	if f:
		f.store_string(JSON.stringify(report, "  "))
		f.close()
	print("SMOKE report=", path)
	get_tree().quit(0)
