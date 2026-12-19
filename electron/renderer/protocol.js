/* ============================================================
   protocol.js —— WS 消息协议单一来源（重构方案 3.3.9）
   前端各视图与浏览器预览假后端（mock-api.js）以此表为准；
   真实实现见 backend/app/routers/*（80 个 @ws_message，2026-10-17 核对），
   协议速查见 执行手册 §五（分路由全表）。
   改消息类型/字段的三处同步：① 本表登记 ② 后端处理器 ③ 消费端。

   用法：Protocol.check(msg, 's2c'|'c2s') —— mock-api 在收发两侧调用，
   预览环境即时报协议漂移（console.warn），生产环境不加载本文件的开销。
   ============================================================ */
(function (global) {
  'use strict';

  // type → { dir: 'c2s'|'s2c', keys: [payload 必填顶层字段] }
  // keys 为空数组 = 不校验字段（透传 dict 或可选字段为主的消息）
  const TYPES = {
    // ---- 聊天 ----
    // chat 为多形态消息，字段不校验：{message[,scope]} / {resend_message_id}（重发）
    // / 游戏窗带 scope='game'——见 chat_pipeline.handle_chat 三入口
    'chat':                 { dir: 'c2s', keys: [] },   // {message, images?, voice_reply?}（T-E：语音回复开关）
    // N7 停止生成（2026-10-06）：可选字段 scope（牌桌聊天，缺省主聊天）；
    // 后端 Task.cancel 该 scope 在跑的生成任务并回 chat_done{aborted:true}
    'chat_stop':            { dir: 'c2s', keys: [] },
    'chat_ack':             { dir: 's2c', keys: ['user_message_id'] },
    'chat_chunk':           { dir: 's2c', keys: ['text'] },
    // deprecated 2026-09-09：思维链停发停显（后端不再产生、前端不再渲染），
    // 登记保留防旧壳/mock 报未知类型；批2 起思维链改经 chat_done.thought /
    // messages[].thought 折叠展示（默认收起），chat_reasoning 本身仍不复活
    'chat_reasoning':       { dir: 's2c', keys: ['text'] },
    // 可选字段：thought（思维链，批2 折叠展示，空则不下发或为 null）、asset_ids（I2 表情图）、
    // collected_sticker（D3a 她主动收藏名）、aborted（N7 停止生成：任务被用户取消，
    // 不带正文不落库，前端保留已流式上屏的半截文本并解锁输入）
    'chat_done':            { dir: 's2c', keys: ['full_text'] },
    'chat_system':          { dir: 's2c', keys: ['text'] },
    'error':                { dir: 's2c', keys: ['code', 'message'] },
    // ---- 搜索旁路 ----
    'search_confirm_ack':   { dir: 'c2s', keys: ['token', 'ok'] },
    'search_test_source':   { dir: 'c2s', keys: ['name'] },
    'search_status':        { dir: 's2c', keys: ['done'] },
    'search_done':          { dir: 's2c', keys: ['content'] },
    'search_confirm':       { dir: 's2c', keys: ['token', 'description'] },
    'search_source_tested': { dir: 's2c', keys: ['name', 'ok'] },
    'search_results':       { dir: 's2c', keys: ['results', 'total'] },
    // ---- 游戏 ----
    'game_start':           { dir: 'c2s', keys: [] },
    'game_setup':           { dir: 'c2s', keys: [] },
    'game_bet':             { dir: 'c2s', keys: ['amount'] },
    'game_action':          { dir: 'c2s', keys: ['action'] },
    'get_game_state':       { dir: 'c2s', keys: [] },
    'game_abandon':         { dir: 'c2s', keys: [] },
    // 退出游戏视图（不结束对局）：触发后端牌桌对话滚动摘要（token 阈值本地判定）
    'game_exit':            { dir: 'c2s', keys: [] },
    'game_messages':        { dir: 'c2s', keys: ['game_session_id'] },
    // 邀约回应（2026-09-10 游戏批）：接受后后端广播 open_game 开游戏窗
    'invite_accept':        { dir: 'c2s', keys: ['game'] },
    'invite_decline':       { dir: 'c2s', keys: ['game'] },
    'open_game':            { dir: 's2c', keys: ['game'] },
    'game_state':           { dir: 's2c', keys: [] },
    'game_comment':         { dir: 's2c', keys: ['text', 'event'] },  // 可选字段：source（'decide'=决策随口话直推，B2 2026-10-04，event=None；缺省=引擎事件台词（games._game_push_comment），source 路径见 games._game_push_say）
    // ---- 设置 / 角色 / 预设 / 模型 ----
    'ping':                 { dir: 'c2s', keys: [] },
    'pong':                 { dir: 's2c', keys: [] },
    'get_settings':         { dir: 'c2s', keys: [] },
    'save_settings':        { dir: 'c2s', keys: [] },
    'settings':             { dir: 's2c', keys: [] },
    'settings_saved':       { dir: 's2c', keys: [] },  // 可选字段：warnings[]（参数被归一的人话提示，2026-12-12 400 故障批）
    // 高级配置面板（2026-10-17）：config.json 单键写入（后端按 DEFAULT_CONFIG 类型
    // 强校验；拒收 models/network/preset/character/version 与任意 api_key）。可选字段：
    // value（成功回显归一值）/message（失败原因，面板就地 toast 并回滚控件）
    'save_config_key':      { dir: 'c2s', keys: ['path', 'value'] },
    'config_key_saved':     { dir: 's2c', keys: ['ok', 'path'] },
    'test_model':           { dir: 'c2s', keys: [] },   // 可选字段：target（chat|memory|embedding，缺省 chat）
    'model_test':           { dir: 's2c', keys: ['ok', 'message'] },  // 可选字段：target
    'list_models':          { dir: 'c2s', keys: [] },   // {target, provider, url, api_key?}（2026-09-10 模型面板）
    'models_list':          { dir: 's2c', keys: ['ok', 'target', 'models'] },  // 可选字段：message
    'save_model_preset':    { dir: 'c2s', keys: ['name'] },
    'apply_model_preset':   { dir: 'c2s', keys: ['name'] },
    'delete_model_preset':  { dir: 'c2s', keys: ['name'] },
    'model_preset_saved':   { dir: 's2c', keys: ['ok'] },
    'model_preset_applied': { dir: 's2c', keys: ['ok'] },
    'model_preset_deleted': { dir: 's2c', keys: ['ok'] },
    'get_stats':            { dir: 'c2s', keys: [] },
    'stats':                { dir: 's2c', keys: [] },
    'get_model_health':     { dir: 'c2s', keys: [] },   // 09-11 健康巡检：面板健康条+聊天横幅
    'model_health':         { dir: 's2c', keys: ['slots'] },  // 降级/恢复边界才推送
    'get_last_llm_requests':{ dir: 'c2s', keys: [] },   // 09-25 模型请求面板：各槽位模型的调用快照历史
    'last_llm_requests':    { dir: 's2c', keys: ['chat', 'memory', 'memory_configured'] },  // chat/memory=快照数组(新→旧,≤20)：{id,time,purpose,model,ok(三态),error,reply_chars,empty_reply,usage,messages}
    'get_game_prompt_log':  { dir: 'c2s', keys: [] },   // 09-25 模型请求面板·对局复盘：落盘的游戏用途提示词
    'game_prompt_log':      { dir: 's2c', keys: ['rows'] },  // rows=快照数组(新→旧,≤50)：同上条目形制+session_id/round_id/input_chars
    'export_backup':        { dir: 'c2s', keys: [] },   // 09-11 一键打包：DB快照+config+images+personas
    'backup_done':          { dir: 's2c', keys: ['ok', 'name'] },
    'list_backups':         { dir: 'c2s', keys: [] },
    'backups':              { dir: 's2c', keys: ['items'] },  // 可选字段：size/mtime
    'restore_backup':       { dir: 'c2s', keys: ['name', 'confirm'] },  // confirm 必须显式 true
    'backup_restored':      { dir: 's2c', keys: ['ok'] },  // 可选字段：message
    // N23 2026-10-06 清空数据/恢复出厂（09 需求 9.4）：先自动快照后单事务清库，
    // 保留角色卡与模型设置。可选字段：message/snapshot/rows
    'wipe_data':            { dir: 'c2s', keys: ['confirm'] },  // confirm 必须显式 true
    'data_wiped':           { dir: 's2c', keys: ['ok'] },  // 可选字段：message/snapshot/rows
    // P0-3 B 方案 2026-12-06：可移植明文 JSON（记忆/日记/世界书/说说），换机重建库
    'export_portable':      { dir: 'c2s', keys: [] },
    'portable_exported':    { dir: 's2c', keys: ['ok', 'path', 'counts'] },  // 可选字段：json
    'import_portable':      { dir: 'c2s', keys: ['json_text'] },
    'portable_imported':    { dir: 's2c', keys: ['ok'] },  // 可选：inserted/duplicated/skipped/by_section/message
    'get_usage':            { dir: 'c2s', keys: [] },   // 可选字段：start/end（YYYY-MM-DD，缺省近7天）
    'usage':                { dir: 's2c', keys: ['rows'] },  // 2026-09-10 官网式用量页：日期×模型分组行
    'get_persona':          { dir: 'c2s', keys: [] },
    'update_persona':       { dir: 'c2s', keys: [] },
    'reset_persona':        { dir: 'c2s', keys: [] },
    'persona':              { dir: 's2c', keys: [] },
    'persona_saved':        { dir: 's2c', keys: [] },
    'persona_reset':        { dir: 's2c', keys: [] },
    'set_persona_default':  { dir: 'c2s', keys: [] },   // 2026-09-10：当前设定固化为出厂默认
    'persona_default_saved':{ dir: 's2c', keys: ['ok'] },
    'get_presets':          { dir: 'c2s', keys: [] },
    'apply_preset':         { dir: 'c2s', keys: ['id'] },
    'save_preset_params':   { dir: 'c2s', keys: ['params'] },
    'save_preset_segments': { dir: 'c2s', keys: ['overrides'] },
    'presets':              { dir: 's2c', keys: [] },
    'preset_applied':       { dir: 's2c', keys: ['ok'] },
    'preset_params_saved':  { dir: 's2c', keys: ['ok'] },  // 可选字段：warnings[]（同 settings_saved）
    'preset_segments_saved':{ dir: 's2c', keys: [] },
    // ---- 提示词模板（2026-12-12 批A3：正文可改、协议段锁定；落 data/prompts/*.md，不进 config）----
    // get_prompt_template → prompt_template{items{system,tone,long_dialog:{text,default,is_custom,max_chars}},
    //   locked{thought_protocol,…}, preview(生效整条 system 段), long_dialog{enabled,threshold}, anchor_preview}
    // save_prompt_template{name,text}：空文本 = 恢复默认；name ∈ system|tone|long_dialog（协议段拒绝）
    // reset_prompt_template{name}：删覆盖文件回默认
    'get_prompt_template':  { dir: 'c2s', keys: [] },
    'prompt_template':      { dir: 's2c', keys: [] },
    'save_prompt_template': { dir: 'c2s', keys: ['name'] },
    'reset_prompt_template':{ dir: 'c2s', keys: ['name'] },
    'prompt_template_saved':{ dir: 's2c', keys: ['ok'] },  // 可选：message（失败原因）/ is_custom
    // 长对话锚点的开关与阈值走既有 save_config_key：prompt.long_dialog.enabled / .threshold
    // ---- 说说（空间动态，2026-09-10）----
    'get_moments':          { dir: 'c2s', keys: [] },
    'like_moment':          { dir: 'c2s', keys: ['id', 'liked'] },
    'moments':              { dir: 's2c', keys: ['items'] },
    'moment_liked':         { dir: 's2c', keys: ['ok', 'id'] },
    'moment_new':           { dir: 's2c', keys: ['id', 'content'] },  // 可选字段：source/created_at
    // ---- 记忆 / 日记 / 亲密度 ----
    // get_memories 扩参（D2）：{query?, kind?('fact'|'todo'), offset?, limit?} → memories {items, total}
    'get_memories':         { dir: 'c2s', keys: [] },
    'memories':             { dir: 's2c', keys: [] },
    'save_memory':          { dir: 'c2s', keys: ['content'] },
    'delete_memory':        { dir: 'c2s', keys: ['id'] },
    'memory_saved':         { dir: 's2c', keys: ['ok'] },
    'run_memory_extract':   { dir: 'c2s', keys: [] },   // 2026-09-10 手动触发批量深抽
    'memory_extracted':     { dir: 's2c', keys: ['ok'] },   // 可选字段：added/message
    'memory_deleted':       { dir: 's2c', keys: ['ok'] },
    'apply_supersede':      { dir: 'c2s', keys: [] },   // M-B 手动取代：{new_id, old_ids, reason?}
    'memory_superseded':    { dir: 's2c', keys: ['ok'] },
    'get_diary_list':       { dir: 'c2s', keys: [] },
    'get_diary_detail':     { dir: 'c2s', keys: ['id'] },
    'update_diary':         { dir: 'c2s', keys: ['id', 'body'] },
    'delete_diary':         { dir: 'c2s', keys: ['id'] },
    'diary_list':           { dir: 's2c', keys: [] },
    'diary_detail':         { dir: 's2c', keys: [] },
    'diary_saved':          { dir: 's2c', keys: ['ok'] },
    'diary_deleted_ack':    { dir: 's2c', keys: ['ok'] },
    'gen_diary_now':        { dir: 'c2s', keys: [] },   // N4 2026-10-06 手动补写今天/昨天
    'diary_now_done':       { dir: 's2c', keys: ['ok'] },   // 可选字段：written/missing/message
    'export_diary':         { dir: 'c2s', keys: [] },   // N22 2026-10-06 日记导出 Markdown
    'diary_exported':       { dir: 's2c', keys: ['ok'] },   // 可选字段：path/count/message
    'get_relationship':     { dir: 'c2s', keys: [] },
    'relationship':         { dir: 's2c', keys: [] },
    'stage_up':             { dir: 's2c', keys: [] },  // D1 仪式感：晋级实时推送
    // ---- 金币商店（D5，06 §6.6 金币出口）----
    'shop_list':            { dir: 'c2s', keys: [] },
    'shop_items':           { dir: 's2c', keys: [] },  // 可选字段：her_purse（她的零花钱，批4 A2 只读展示）
    // shop_buy 另带 client_order_id（P66 购买幂等，2026-10-06：前端随机唯一
    // 购买单号，后端按号去重防超时重试双扣；custom 单还带 custom_name/custom_price）
    'shop_buy':             { dir: 'c2s', keys: ['item_id', 'client_order_id'] },
    'shop_bought':          { dir: 's2c', keys: ['ok'] },
    // ---- 世界书 / 收藏 / 标注 / 表情 / 头像 ----
    'get_worldbook':        { dir: 'c2s', keys: [] },
    'save_worldbook_entry': { dir: 'c2s', keys: [] },
    'delete_worldbook_entry': { dir: 'c2s', keys: ['id'] },
    'import_worldbook':     { dir: 'c2s', keys: ['json_text'] },
    'export_worldbook':     { dir: 'c2s', keys: [] },
    'worldbook':            { dir: 's2c', keys: [] },
    'worldbook_saved':      { dir: 's2c', keys: ['ok'] },
    'worldbook_deleted':    { dir: 's2c', keys: ['ok'] },
    'worldbook_imported':   { dir: 's2c', keys: ['ok'] },
    'worldbook_export':     { dir: 's2c', keys: [] },
    'toggle_bookmark':      { dir: 'c2s', keys: ['message_id', 'bookmarked'] },
    'get_bookmarks':        { dir: 'c2s', keys: [] },
    'bookmark_changed':     { dir: 's2c', keys: [] },
    'bookmarks':            { dir: 's2c', keys: [] },
    'set_note':             { dir: 'c2s', keys: ['message_id', 'note'] },
    'note_saved':           { dir: 's2c', keys: ['ok'] },
    // ---- 语音输入 / 音频库（V-C，契约 voice_contract.md §3）----
    // 前端自封 16k/16bit/mono WAV（base64 data URL）；data_url 完整 data:audio/wav;base64,...
    'voice_input':          { dir: 'c2s', keys: ['data_url', 'duration_ms'] },
    'retry_audio':          { dir: 'c2s', keys: ['message_id'] },  // 对识别失败的语音消息重跑 ASR
    'get_voice_status':     { dir: 'c2s', keys: [] },             // 连接后拉一次：决定麦克风入口/额度
    'list_audio':           { dir: 'c2s', keys: [] },             // 可选 limit（默认 100，上限 500）
    'collect_audio':        { dir: 'c2s', keys: ['message_id'] }, // 可选 name；用户侧收藏该消息的音频
    'favorite_audio':       { dir: 'c2s', keys: ['id', 'favorite'] }, // 开关收藏
    'delete_audio':         { dir: 'c2s', keys: ['id'] },        // 软删除（铁律 15）
    'send_audio':           { dir: 'c2s', keys: ['id'] },         // 从音频库拉取再发送（不重跑 ASR）
    // 可选字段：voice_done 带 audio_url/seconds/model/tier/free|paid/realname_required；
    // voice_failed 带 audio_id/realname_required/detail；
    // audio_collected 带 name/duplicate；audio_sent 带 message_id
    'voice_accepted':       { dir: 's2c', keys: ['message_id', 'audio_id', 'duration_ms'] },
    'voice_done':           { dir: 's2c', keys: ['message_id', 'text', 'duration_ms', 'seconds', 'model', 'tier', 'realname_required'] },
    'voice_failed':         { dir: 's2c', keys: ['message_id', 'reason', 'realname_required'] },
    'voice_status':         { dir: 's2c', keys: ['enabled', 'max_input_s', 'max_bytes', 'daily_max_seconds', 'used_seconds', 'remaining_seconds'] },
    'audio_list':           { dir: 's2c', keys: ['items'] },
    'audio_collected':      { dir: 's2c', keys: ['ok', 'id'] },
    'audio_favorited':      { dir: 's2c', keys: ['ok', 'id', 'is_favorite'] },
    'audio_deleted':        { dir: 's2c', keys: ['ok', 'id'] },
    'audio_sent':            { dir: 's2c', keys: ['ok', 'id'] },
    // ---- TTS 语音合成（T-C，OpenAI 兼容适配器口径 12-08 定案）----
    // engine ∈ auto|local|fallback|off；engine_effective ∈ local|fallback|none
    // tts_status 可选字段：voice_message_enabled(语音消息闸,默认 true,与 enabled 朗读闸独立)/engine_effective/has_local/has_fallback/preview_text/local{base_url,fallback_base_url,voice,fallback_voice,response_format,emo_vector,state,pid,owned,auto_start,idle_shutdown_s,start_timeout_s,can_release,last_used_ago_s}；
    // tts_audio 可选字段：message_id(int|null)/engine/text_hash/duration_ms/preview(bool)；
    // tts_skip 可选字段：message_id(int|null)/preview(bool)；tts_set 字段全可选（增量写入）
    'get_tts_status':       { dir: 'c2s', keys: [] },
    'tts_status':           { dir: 's2c', keys: ['enabled', 'voice_message_enabled', 'engine', 'volume', 'speed_factor', 'speed_supported'] },
    'tts_preview':          { dir: 'c2s', keys: [] },             // 可选 text/engine（local|fallback）；空 text → preview_text
    'tts_audio':            { dir: 's2c', keys: ['url'] },
    'tts_skip':              { dir: 's2c', keys: ['reason'] },
    // tts_set: enabled?(朗读闸)/voice_message_enabled?(语音闸)/volume?/engine?/speed_factor?/local{base_url?,fallback_base_url?,voice?,fallback_voice?,response_format?,emo_vector?,auto_start?,idle_shutdown_s?,start_timeout_s?}
    'tts_set':               { dir: 'c2s', keys: [] },
    // ---- T-E：她侧语音消息（微信式语音气泡，绝不自动播）----
    'tts_make_voice':        { dir: 'c2s', keys: ['message_id'] },
    // 批D（2026-12-12）：语音消息不再「就地升级源文字气泡」，改为**保留原消息 + 追加独立语音行**。
    // message_id 仍是源消息 id（兼容旧前端）；source_message_id 同值显式化；
    // voice_message_id = 新追加语音行 id（源本身就是 voice 行时 == source，前端只更新不追加）；
    // text = 口语化清洗后的转写（已剥 [[stk:...]]/[表情:...]，转写显示只准用它）；
    // timestamp = 新语音行落库时间。旧包无 voice_message_id 时前端走原「翻泡」兼容路径。
    'tts_voice_ready':       { dir: 's2c', keys: ['message_id', 'url', 'duration_ms', 'engine',
                                                 'source_message_id', 'voice_message_id', 'text', 'timestamp'] },
    'tts_voice_failed':       { dir: 's2c', keys: ['message_id', 'reason', 'source_message_id'] },
    // ---- W-F/W-G：本地引擎 Supervisor（薄壳按需拉起 + 空闲关闭 + 手动预热）----
    // tts_local_state{state, detail, pid, owned, reason?}：状态迁移推送；state ∈
    // not_started|starting|running|webui_busy|stopped|failed；pid=壳进程号（仅本程序 spawn 的记）；
    // owned=当前 9880 壳是否本程序启动；reason 仅失败/占用时带（webui_busy|engine_unavailable|not_configured|start_timeout）；
    // state='starting' 时前端按点击时刻起本地计时（1s 刷新「已等待 Ns」），ready/failed 后自清
    'tts_local_state':       { dir: 's2c', keys: ['state', 'pid', 'owned'] },
    // tts_voice_progress{message_id, phase}：每次语音合成开始都推一帧；phase='starting'（引擎未就绪）/ 'synthesizing'（引擎已在跑）；ready/failed 后前端自清
    'tts_voice_progress':    { dir: 's2c', keys: ['message_id', 'phase'] },
    // tts_local_engine{action}：action ∈ 'release'（释放本程序启动的壳）|'start'（手动预热拉起）；回包 tts_status + 广播 tts_local_state
    'tts_local_engine':      { dir: 'c2s', keys: ['action'] },
    // tts_local_engine_result{action,ok,state,reason,elapsed_ms}：预热/释放回执；action ∈ start|release；
    // ok=布尔；reason 可为 null（webui_busy|start_timeout|engine_unavailable）；elapsed_ms=后端耗时毫秒
    'tts_local_engine_result': { dir: 's2c', keys: ['action', 'ok', 'state', 'reason', 'elapsed_ms'] },
    // ---- 本地服务统一托管（契约.md §2）：SearXNG + TTS 对称 ----
    // 上行 local_service{service, action, payload}；action ∈ status|start|stop|test|probe|open_log|open_dir|validate；
    // tts 的 probe 传 payload:{vendor: deepseek|siliconflow|volcengine}；本轮不实调，回「按文档实现，未实调」
    // validate 传候选配置片段（dir/port/python 等），占用时 detail 必须含「端口被占用，请换端口」
    'local_service':          { dir: 'c2s', keys: ['service', 'action'] },
    // 下行 local_service_result{service, action, ok, state, detail, data}；status 回完整快照
    'local_service_result':   { dir: 's2c', keys: ['service', 'action', 'ok'] },
    // searxng_local_state{service, state, pid, port, url, dir, start_mode, idle_shutdown_s, detail, since}
    'searxng_local_state':    { dir: 's2c', keys: ['state', 'pid'] },
    // ASR（听你说话）状态：当前生效模型 / 免费付费 / 本月用量；realname_required=True 为 403 未实名
    'get_asr_status':          { dir: 'c2s', keys: [] },
    'asr_status':              { dir: 's2c', keys: ['model', 'paid', 'billed', 'price_per_sec', 'monthly_count', 'monthly_seconds', 'estimated_cost', 'realname_required'] },
    // 语音识别「检查配置」（2026-12-12 批C）：后端只做本地解析（引擎/Key 来源/base_url/模型链），
    // 零网络调用零费用；asr_status 另加可选字段 engine / engine_config / key_source / base_url / reuse_embedding_key
    'asr_check':               { dir: 'c2s', keys: [] },
    'asr_check_result':        { dir: 's2c', keys: ['ok', 'problems'] },
    // ---- 连接与服务（2026-12-11 手机端「连接与服务」页；契约 §4/§6）----
    // connect_test{host} → connect_result{host,ok,searxng_ok,tts_ok,elapsed_ms,detail,source}；
    // local_service{action:'test',service} → local_service_result{service,ok,elapsed_ms,message}；
    // chain_status 推送当前链状态：search{order,active,hit,hit_index} / tts{tier,vendor} /
    // asr{model,billed} / voice(引擎名，兼容旧口径)，字段全可选
    'connect_test':         { dir: 'c2s', keys: [] },
    'connect_result':       { dir: 's2c', keys: ['ok', 'searxng_ok', 'tts_ok', 'elapsed_ms', 'detail', 'source'] },
    'chain_status':        { dir: 's2c', keys: ['search', 'tts', 'asr', 'voice'] },
    // 刷新链状态（2026-12-12 批B）：改完搜索源顺序要一份新的生效链；回包同上 chain_status
    'get_chain_status':    { dir: 'c2s', keys: [] },
    'list_stickers':        { dir: 'c2s', keys: [] },
    'stickers':             { dir: 's2c', keys: [] },
    'upload_sticker':       { dir: 'c2s', keys: ['name', 'data_url'] },
    'collect_sticker':      { dir: 'c2s', keys: ['path'] },
    'delete_sticker':       { dir: 'c2s', keys: ['id'] },
    'sticker_collected':    { dir: 's2c', keys: ['ok'] },
    'sticker_deleted':      { dir: 's2c', keys: ['ok'] },
    'sticker_uploaded':     { dir: 's2c', keys: ['ok'] },
    'set_avatar':           { dir: 'c2s', keys: ['kind', 'data_url'] },
    'clear_avatar':         { dir: 'c2s', keys: ['kind'] },
    'avatar_saved':         { dir: 's2c', keys: ['ok'] },
    // ---- 主动行为 ----
    'proactive_dnd':        { dir: 'c2s', keys: ['mode'] },
    'get_proactive_dnd':    { dir: 'c2s', keys: [] },
    'get_proactive_status': { dir: 'c2s', keys: [] },
    'proactive_reflect':    { dir: 'c2s', keys: [] },
    'proactive_dnd_state':  { dir: 's2c', keys: [] },
    'proactive_status':     { dir: 's2c', keys: [] },
    'proactive_message':    { dir: 's2c', keys: [] },
    'proactive_push':       { dir: 's2c', keys: [] },
    // 主动消息轻回应（批4 A5）：气泡下快捷按钮的情绪修正（纯规则，增量在后端
    // config emotion.drift.reactions.*，批5 迁入）；回应正文另发普通 chat 消息，无 s2c 应答
    'proactive_reaction':   { dir: 'c2s', keys: ['kind'] },
    // ---- 数据 ----
    'search_messages':      { dir: 'c2s', keys: ['query'] },
    'load_messages':        { dir: 'c2s', keys: [] },
    'messages':             { dir: 's2c', keys: ['messages'] },  // 每条消息可选字段：thought（仅 assistant 且非空才带，批2 折叠展示）、pending_reply（仅"最后一条主聊天是 user"的那条带 true，2026-12-12：前端据此恢复「回复失败 · 点击重试」，刷新/切会话/重启后仍可重试）
    'get_events':           { dir: 'c2s', keys: [] },
    'events':               { dir: 's2c', keys: [] },
    'export_chat':          { dir: 'c2s', keys: [] },
    'chat_exported':        { dir: 's2c', keys: ['ok'] },
    'get_logs':             { dir: 'c2s', keys: [] },
    'logs':                 { dir: 's2c', keys: [] },
    'clear_caches':         { dir: 'c2s', keys: [] },
    'caches_cleared':       { dir: 's2c', keys: ['ok'] },
    // 导入 API 配置（2026-12-13 批C）：两段式，预览只回脱敏，应用只回 index
    // import_api_config{text} → api_config_import{ok,shape?,import_id?,items?,warnings?|error?}
    // import_api_apply{import_id,picks{chat|memory|embedding: index}} → api_config_applied{ok,slots?|error?}
    'import_api_config':    { dir: 'c2s', keys: ['text'] },
    'api_config_import':    { dir: 's2c', keys: ['ok'] },
    'import_api_apply':     { dir: 'c2s', keys: ['import_id'] },
    'api_config_applied':   { dir: 's2c', keys: ['ok'] },
  };

  /** 校验一条消息；漂移返回问题字符串数组（无问题返回空数组）。 */
  function check(msg, dir) {
    const problems = [];
    if (!msg || typeof msg.type !== 'string') {
      return ['消息缺少 type 字段'];
    }
    const spec = TYPES[msg.type];
    if (!spec) {
      problems.push(`未登记的消息类型 "${msg.type}"（请到 protocol.js 登记）`);
      return problems;
    }
    if (spec.dir !== dir) {
      problems.push(`消息 "${msg.type}" 方向不符：登记为 ${spec.dir}，实际 ${dir}`);
    }
    const payload = msg.payload;
    if (spec.keys.length && (payload == null || typeof payload !== 'object')) {
      problems.push(`消息 "${msg.type}" 缺 payload（需要 ${spec.keys.join(', ')}）`);
    } else if (spec.keys.length) {
      for (const key of spec.keys) {
        if (!(key in payload)) {
          problems.push(`消息 "${msg.type}" payload 缺必填字段 "${key}"`);
        }
      }
    }
    return problems;
  }

  /** 校验并在漂移时 console.warn（预览环境即时暴露前后端协议漂移）。 */
  function guard(msg, dir) {
    for (const problem of check(msg, dir)) {
      console.warn(`[protocol] ${problem}`);
    }
  }

  global.Protocol = { TYPES, check, guard };
})(window);
