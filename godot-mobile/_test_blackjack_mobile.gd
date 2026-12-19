extends Control
## 21点 v2 手机竖屏自测（headless，720×1280）：不连后端，直接喂假快照走 betting → player_turn
## → dealer_turn → settled。断言：牌数 / 点数胶囊 / 暗牌不泄点 / 发牌动画 / 翻牌转正 /
## 结算盖板与文案 / 按钮 enable 态；竖屏命中区 ≥48px（小图标钮另列说明）。
## 跑法：godot --headless --path godot-mobile res://_test_blackjack_mobile.tscn

const BJ := preload("res://scripts/blackjack.gd")
const Modals := preload("res://scripts/blackjack/blackjack_modals.gd")

var fails := 0


func _check(ok: bool, what: String, detail: String = "") -> void:
	if not ok:
		fails += 1
	var tag := "  PASS  "
	if not ok:
		tag = "  FAIL  "
	var line := tag + what
	if detail != "":
		line += "  " + detail
	print(line)


func _snap(phase: String, extra: Dictionary = {}) -> Dictionary:
	var s := {
		"game_type": "blackjack", "phase": phase, "active": true,
		"bet": 50, "balance": 1240, "bet_min": 10, "bet_max": 1000,
		"player_hand": [{"rank": "10", "suit": "♠"}, {"rank": "7", "suit": "♥"}],
		"dealer_hand": [{"rank": "9", "suit": "♣"}, {"hidden": true}],
		"dealer_visible_total": 9, "player_total": 17, "player_soft": false,
		"can_double": false, "result": null, "result_info": null,
		"last_event": "deal", "session_id": 1,
	}
	for k in extra:
		s[k] = extra[k]
	return s


func _ready() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	call_deferred("_run")


func _run() -> void:
	get_window().size = Vector2i(720, 1280)
	var t: Control = BJ.new()
	add_child(t)
	await get_tree().process_frame
	await get_tree().process_frame

	# 1) betting：下注组可见，发牌钮在未下注时禁用
	t._on_state(_snap("betting", {
		"player_hand": [], "dealer_hand": [], "dealer_visible_total": null, "bet": 0,
		"last_event": "start",
	}))
	await get_tree().process_frame
	_check(t.actions.bet_group.visible, "下注组可见")
	_check(t.actions.deal_btn.disabled, "未下注时发牌钮禁用")
	_check(t.actions.chip_wrappers.size() == 4, "筹码架四档", str(t.actions.chip_wrappers.size()))

	# 2) 开局发牌：逐张飞入，两明一暗
	t._on_state(_snap("player_turn"))
	await get_tree().process_frame
	_check(t.anim.is_busy(), "发牌动画在播")
	var tw := 0.0
	while t.anim.is_busy() and tw < 6.0:
		await get_tree().process_frame
		tw += 1.0 / 60.0
	_check(not t.anim.is_busy(), "发牌动画播完", "耗时 %.2fs" % tw)
	_check(t.p_views.size() == 2, "玩家手牌两张", str(t.p_views.size()))
	_check(t.d_views.size() == 2, "庄家手牌两张", str(t.d_views.size()))
	var hole: CardView = t.d_views[1]
	_check(hole.is_hidden, "庄家暗牌画牌背")
	_check(hole.rank == "" and hole.suit == "", "暗牌不泄点数花色",
			"%s%s" % [hole.rank, hole.suit])
	_check(t.pts_player.text == "17", "玩家点数胶囊 17", t.pts_player.text)
	_check(t.pts_dealer.text == "?", "庄家暗牌胶囊 ?", t.pts_dealer.text)

	# 3) 庄家回合：暗牌翻面 → 转正
	var s2 := _snap("dealer_turn", {
		"dealer_hand": [{"rank": "9", "suit": "♣"}, {"rank": "8", "suit": "♦"}],
		"dealer_visible_total": 17, "last_event": "stand",
	})
	t._on_state(s2)
	await get_tree().process_frame
	var tw2 := 0.0
	while t.anim.is_busy() and tw2 < 3.0:
		await get_tree().process_frame
		tw2 += 1.0 / 60.0
	var flipped: CardView = t.d_views[1]
	_check(not flipped.is_hidden, "翻牌后正面朝上")
	_check(flipped.rank == "8" and flipped.suit == "♦", "翻牌转正：点数花色正确",
			"%s%s" % [flipped.rank, flipped.suit])
	_check(t.pts_dealer.text == "17", "庄家明牌胶囊 17", t.pts_dealer.text)

	# 4) 按钮 enable 态
	var s3 := _snap("player_turn", {"can_double": true})
	t._on_state(s3)
	await get_tree().process_frame
	_check(not t.hit_btn.disabled and not t.stand_btn.disabled, "要牌/停牌可用")
	_check(not t.dbl_btn.disabled, "can_double 时加倍可用")
	var s3b := _snap("player_turn", {"can_double": false})
	t._on_state(s3b)
	await get_tree().process_frame
	_check(t.dbl_btn.disabled, "不可加倍时加倍禁用")

	# 5) 命中区 ≥48px（筹码包 / 主按钮 / 行动组 / 结算组）
	for w: Dictionary in t.actions.chip_wrappers:
		var wr: Vector2 = w["wrap"].size
		_check(wr.x >= 48.0 and wr.y >= 48.0, "筹码命中区 ≥48px", str(wr))
	for btn: Button in [t.actions.deal_btn, t.actions.hit_btn, t.actions.stand_btn,
			t.actions.dbl_btn, t.actions.same_btn, t.actions.change_btn]:
		var br: Vector2 = btn.size
		_check(br.x >= 48.0 and br.y >= 48.0, "按钮命中区 ≥48px：%s" % btn.text,
				str(br))

	# 6) 结算演出 + 七类结算文案
	var outcomes := ["player_blackjack", "win", "dealer_bust", "push",
			"player_bust", "lose", "dealer_blackjack"]
	var deltas := {
		"player_blackjack": 75, "win": 50, "dealer_bust": 50, "push": 0,
		"player_bust": -50, "lose": -50, "dealer_blackjack": -50,
	}
	for oc in outcomes:
		var ss := _snap("settled", {
			"result": oc,
			"result_info": {"payout": 0, "delta": deltas[oc], "balance": 1240},
			"last_event": "settle",
		})
		t._on_state(ss)
		var tw3 := 0.0
		while not t.banner.visible and tw3 < 2.0:
			await get_tree().process_frame
			tw3 += 1.0 / 60.0
		_check(t.banner.visible, "盖板落出：%s" % oc)
		var copy: Dictionary = Modals.settle_copy(oc)
		_check(t.banner_main.text == copy["main"], "结算文案：%s" % oc, t.banner_main.text)
		t.modals.hide_settle()

	var msg := "全部通过"
	if fails > 0:
		msg = "%d 项失败" % fails
	print("===== 21点 v2 手机自测：%s =====" % msg)
	get_tree().quit(1 if fails > 0 else 0)
