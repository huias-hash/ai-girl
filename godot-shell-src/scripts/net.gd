extends Node
## Net —— 后端 WebSocket 客户端单例（Godot 壳 v0.1）。
##
## 协议（backend/app/ws.py + app/routers/games.py 实测）：
## - 收发都是 {"type": string, "payload": object} 的 JSON；
## - 连上后服务端立刻推一次 game_state（崩溃恢复同步入口）；
## - game_start/game_setup/get_game_state/game_abandon 是"请求-应答"：直接回一条 game_state；
## - game_bet/game_action 经 GameService 推送：可能连推多条 game_state（庄家循环逐张推），
##   并捎带 chat_system（游戏产生的系统消息，实时进聊天流）；
## - game_comment 是她（LLM）的台词，后台任务异步到达，绝不阻塞动作路径；
## - error: {code, message}（GameError 原样透出，invalid_message/unknown_type/internal）。
## 断线 2 秒自动重连；重连成功后服务端的欢迎 game_state 会让当前场景自动恢复显示。

signal connection_changed(connected: bool)
signal state_received(snapshot: Dictionary)
signal comment_received(payload: Dictionary)   # {text, event}
signal system_received(text: String)
signal error_received(payload: Dictionary)     # {code, message}
# —— 牌桌外壳追加（chat.py / games.py 实测协议；纯新增，不动上行下行的既有语义）——
signal chat_ack_received(payload: Dictionary)      # {user_message_id, scope}
signal chat_chunk_received(payload: Dictionary)    # {text, done:false, scope} 流式增量
signal chat_done_received(payload: Dictionary)     # {full_text, message_id, scope, tokens}
signal game_messages_received(payload: Dictionary) # {messages:[{id,sender,content,created_at}], has_more}
signal persona_received(card: Dictionary)          # persona 卡（主窗同款：name/avatar/…；步3b）
signal settings_received(card: Dictionary)         # 脱敏 settings 卡（character.user_avatar 门控我侧取图）
signal solo_received(type_: String, payload: Dictionary)  # 独自垂钓（G6-solo）专用 s2c：fishing_solo_*

const URL := "ws://127.0.0.1:8765/ws"
const RECONNECT_DELAY := 2.0
const BootArgs := preload("res://scripts/boot_args.gd")

var ws_url := URL              # 网页导出下跟随页面来源（同源任意端口；隔离测试实例用）
var http_base := ""            # "http://127.0.0.1:8765"：头像取图基址（/avatar/{her,me}，
                               # 免 token 见 composition.py _TOKEN_EXEMPT_GET；步3b）
var connected := false
var last_balance := -1         # 最近一次快照里的金币余额（大厅/牌桌顶栏共用）

var _ws: WebSocketPeer
var _retry_scheduled := false


func _ready() -> void:
	# AIGIRL_PORT（桌面端隔离测试）：与后端 AIGIRL_PORT 同口径——headless 联调/
	# 多实例测试时指向隔离后端，不抢用户正开的应用（2026-09-09）
	var env_port := OS.get_environment("AIGIRL_PORT")
	if env_port.is_valid_int():
		ws_url = "ws://127.0.0.1:%s/ws" % env_port
	if OS.has_feature("web"):
		var host := str(JavaScriptBridge.eval("location.host", true))
		if host.begins_with("127.0.0.1") or host.begins_with("localhost"):
			ws_url = "ws://%s/ws" % host
			# 一次性访问令牌：Electron main.js 注入 iframe src 查询串（?token=…），
			# 原样转发全部查询串即可；手动起后端未设 AIGIRL_TOKEN 时查询串为空，无影响
			var search := str(JavaScriptBridge.eval("location.search", true))
			if search != "" and search != "null":
				ws_url += search
	elif OS.has_feature("android"):
		# AAR：web 通道失效，令牌从 GodotHost 注入的 --token= 取（G2）
		var boot_token := BootArgs.arg("token")
		if boot_token != "":
			ws_url += "?token=" + boot_token
	http_base = _http_base_of(ws_url)
	_ws = WebSocketPeer.new()
	_dial()


## ws://host[:port]/ws?query → http://host[:port]（头像基址推导；与 chat.js 的
## BACKEND_BASE/avatar/her 同一解析链，桌面 headless 联调时跟随 AIGIRL_PORT）
func _http_base_of(url: String) -> String:
	var base := url
	var cut := base.find("?")
	if cut != -1:
		base = base.substr(0, cut)
	cut = base.find("/", 5)   # 跳过 "ws://" 五字符
	if cut != -1:
		base = base.substr(0, cut)
	return "http://" + base.substr(5)


func _dial() -> void:
	_ws.connect_to_url(ws_url)


func _process(_delta: float) -> void:
	_ws.poll()
	var state := _ws.get_ready_state()
	if state == WebSocketPeer.STATE_OPEN:
		if not connected:
			# 先立连接旗再排包：首批包（含服务端欢迎 game_state）处理中触发的
			# 发送（各桌自动 game_start）必须能出去——此前先排包后立旗，进桌首包
			# 恒被静默吞掉，钓鱼桌卡"开局中…"永不开始（2026-10-14 真机实测）。
			connected = true
			connection_changed.emit(true)
			# 连上即拉 persona + settings（两者都是 h_* 直回应答本连接，不经
			# _current_ws 抢占，无主窗竞争）：壳头像/她的名字动态化数据源（步3b）
			send("get_persona")
			send("get_settings")
		while _ws.get_available_packet_count() > 0:
			_handle_packet(_ws.get_packet().get_string_from_utf8())
	elif state == WebSocketPeer.STATE_CLOSED:
		if connected:
			connected = false
			connection_changed.emit(false)
		if not _retry_scheduled:
			_retry_scheduled = true
			get_tree().create_timer(RECONNECT_DELAY).timeout.connect(_retry_dial)


func _retry_dial() -> void:
	_retry_scheduled = false
	if not connected and _ws.get_ready_state() == WebSocketPeer.STATE_CLOSED:
		_dial()


func send(type_: String, payload: Dictionary = {}) -> void:
	if not connected:
		return
	_ws.send_text(JSON.stringify({"type": type_, "payload": payload}))


func _handle_packet(raw: String) -> void:
	var msg = JSON.parse_string(raw)
	if typeof(msg) != TYPE_DICTIONARY:
		return
	var type_: String = str(msg.get("type", ""))
	var payload = msg.get("payload", {})
	if typeof(payload) != TYPE_DICTIONARY:
		payload = {}
	match type_:
		"game_state":
			last_balance = int(payload.get("balance", last_balance))
			state_received.emit(payload)
		"game_comment":
			comment_received.emit(payload)
		"chat_system":
			system_received.emit(str(payload.get("text", "")))
		"error":
			error_received.emit(payload)
		"chat_ack":
			chat_ack_received.emit(payload)
		"chat_chunk":
			chat_chunk_received.emit(payload)
		"chat_done":
			chat_done_received.emit(payload)
		"game_messages":
			game_messages_received.emit(payload)
		"persona":
			# 头像/名字动态化（步3b）：get_persona 应答与 set_avatar 后的广播都走这；
			# 注意"广播"走 ws.py 单 _current_ws（壳后连即归壳，主窗中途重连则被抢走，
			# 壳等下次重载再取——与 ?theme= 重载局限同款），应答不受影响
			persona_received.emit(payload)
		"settings":
			# get_settings 应答（密钥已脱敏，不含密钥值）：character.user_avatar
			# 门控我侧头像探测（chat.js 对她侧 persona.avatar 的同款 gating）
			settings_received.emit(payload)
		"fishing_solo_state", "fishing_solo_dex", "fishing_solo_inventory", "fishing_solo_toast":
			# 独自垂钓（G6-solo）专用 s2c：原样转发给 FishingSoloLiveSource 自行分流。
			# 后端未实现这些 type 时不会有包；这里只加转发，不改既有游戏的任何行为。
			solo_received.emit(type_, payload)
		# 其余类型（chat_message 等）与游戏壳无关，忽略
		_:
			pass
