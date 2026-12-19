"""分层配置：内置默认 < 预设(config 文件) < user 覆盖。

对齐 08.3 参数合并原则；所有可变值（重试/预算/阈值/提示词参数）进 config，禁硬编码。
读路径合并后修改仅存于内存，save() 落盘。
"""
import base64
import copy
import json
import logging
import os
import sys

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    "version": "1.0",
    "character": {
        "active_persona": "xiaoying",
        "session_name": "默认会话",
    },
    "models": {
        "chat": {
            "provider": "deepseek",
            "model": "deepseek-chat",
            "api_key": "",
            "url": "",
            # 连接期重试（批3 2026-10-01）：首个 chunk 产出前的可重试失败
            # （429/5xx、网络传输异常）按 failover.retry 退避原样重发，
            # 总尝试 = 1 + retry_attempts；半截流（首 chunk 后）绝不重发
            "retry_attempts": 2,
            # 生成参数由预设（presets.py）给出默认，用户改动后才落到这里
            "params": {},
        },
        "memory": {
            "provider": "deepseek",
            "model": "",
            "api_key": "",
            "url": "",
            # max_tokens 必须给足：杂务槽常配思考模型（如 deepseek-v4-flash），思考 token
            # 计入输出预算——256 会被思考吃光、正文恒空（P75：事件摘要/记忆精选静默饿死）
            "params": {"temperature": 0.0, "max_tokens": 4096},
        },
        "embedding": {
            "provider": "keyword",   # 最小闭环内置关键词嵌入；可换 onnx
            "model": "",
            "api_key": "",
            "url": "",
        },
        # 2026-09-10 新增来源占位：模型面板可选 provider（走各自官方默认端点，
        # 由对应 provider 模块兜底，选中即改 chat/memory 卡的 provider 生效）
        "claude": {
            "provider": "claude",
            "model": "claude-sonnet-4-5",
            "api_key": "",
            "params": {},
        },
        "gemini": {
            "provider": "gemini",
            "model": "gemini-2.5-flash",
            "api_key": "",
            "params": {},
        },
    },
    "failover": {
        "retry": [0.5, 1.0, 2.0],
        "max_retries": 3,
    },
    "network": {
        # 模型请求是否走系统代理（设置→模型面板每卡独立开关，2026-10-11）：
        # False=直连（默认，绕开 Clash MITM 自签证书间歇性失败，2026-10-01 实锤）；
        # True=沿用系统代理（HTTP(S)_PROXY，Gemini 等需代理的端点用）。
        # 本地端点（localhost）恒直连、搜索/抓取池恒走系统代理，均不受此节影响。
        "chat_via_proxy": False,       # 聊天主力卡
        "memory_via_proxy": False,     # 后台杂务小模型卡
        "embedding_via_proxy": False,  # 嵌入模型卡（在线 API 用）
    },
    "data": {
        # 运行期数据保留天数（0=关）；过期清理挂 proactive 每日锚点（_prune_expired）
        "retention_days": 180,
        # 加密热备份轮换保留份数（2026-12-06 P0-2：3 → 7）；库文件与 db.key 副本成对轮换
        "backup_keep": 7,
    },
    "db": {
        # 写队列排队等待超阈值才记 warning（毫秒）；正常路径静默不刷日志。
        # 500ms 为保守值：单条写通常亚毫秒~十几毫秒，超 0.5s 基本是锁竞争/磁盘卡顿。
        "write_warn_ms": 500,
    },
    "budget": {
        # Token/花费日预算闸（2026-12-06 P0-1）：默认 0/关，不配预算时行为与此前完全一致。
        # daily_tokens：当日 prompt+completion 合计上限；0=关。
        "daily_tokens": 0,
        # daily_cost_cny：当日花费上限（元）；0=关。需配 price_table 才有意义，
        # 未配价格表时金额闸自动不生效（无法计价）。
        "daily_cost_cny": 0,
        # 达到上限的该比例时前端用量条变色提醒（不拦截）
        "warn_ratio": 0.8,
        # 超限是否拒绝新调用；False=只告警不拦（观察期用）
        "hard_stop": True,
        # 给聊天预留的额度比例：后台任务（日记/精选/说说/主动决策…）在剩余额度低于
        # 此比例时先让位聊天；聊天主链始终可用满全额。0=不预留。
        "reserve_chat_ratio": 0.3,
        # {model: {"in": 元/1M 输入token, "out": 元/1M 输出token}}；空=金额闸不生效
        "price_table": {},
    },
    "memory": {
        "bookmark_inject": True, # D3b：用户收藏的对话注入她的上下文（尾块，≤5 条）
        "detail_days": 7,        # 两级检索（09-11）：N 天内大事件直接注入，更老的走 search_events 工具
        "extract": {
            "mode": "rule",          # rule | llm（llm 需配置 memory 模型）
            "max_per_chat": 3,
        },
        "retrieve": {
            "top_k": 5,              # 语义权重
            "alpha": 0.3,            # 语义权重
            "beta": 0.7,             # relevance(importance*decay) 权重
        },
        # M-A（2026-12-06）：FTS5 混合检索。索引文本 = jieba.cut_for_search(content)
        # + keywords 词，写进 memories.search_text 真实列；unicode61 分词（实测 trigram
        # 对 2 字中文恒 0 命中，不作主路径）。enabled=False 或 FTS5 不可用时回退旧全表扫。
        "fts": {
            "enabled": True,
            "limit": 200,            # FTS 命中后回表的最大行数
        },
        # M-B（2026-12-06）：记忆取代链。新记忆落库后后台判定同主语同属性的旧事实是否
        # 已被更新；enabled=False=只加列不判定（纯向后兼容）。判定失败/超时静默，绝不
        # 打断写入。
        "supersede": {
            "enabled": True,
            "candidates": 8,         # 参与判定的旧记忆候选数
            "timeout_s": 6.0,
            "max_per_insert": 3,    # 单条新记忆最多取代几条旧记忆
        },
        # M-C（2026-12-06）：自然语言反馈纠错。聊天旁路识别用户主动否定/更正旧记忆，
        # 复用 M-B 取代链；不做成 agent_tools 工具（工具环步数/整环超时不适合被动识别）。
        "correction": {
            "enabled": True,
            "timeout_s": 6.0,
        },
        "decay": {
            "step": 0.05,
            "hit_bonus": 0.05,
            "floor": 0.1,
            "stale_days": 7,         # 连续 N 天未命中才开始衰减（2026-09-10 衰减接线）
            "enabled": True,         # 每日衰减总闸（挂 proactive.bind_daily 调度）
        },
        "curator": {
            "mode": "always",        # always(每条消息都跑编排agent) | off(纯规则检索)
            # 批3（2026-10-01）：False=curator 不再阻塞聊天主链——精选段用上一轮
            # 结果（进程内单槽缓存）或规则检索兜底，本轮精选后台跑供下一轮
            # （「记忆迟到一轮」用户批准）；True=恢复旧阻塞行为（逃生口）
            "blocking": False,
            # 后台精选超时（2026-10-16 8→20）：第三方中转延迟抖动常超 8s，
            # 纯后台任务放宽窗口；失败仍回退规则检索，绝不影响回复
            "timeout_s": 20.0,
        },
        "self": {
            # 批B（2026-10-01）自我记忆：她会自己写「关于自己」的记忆（复用
            # memories.kind='self'，不动表结构）。sediment_self_daily 每日沉淀
            # （昨日素材→杂务模型 1~daily_max 条第一人称短句，挂 proactive
            # bind_daily 锚点）；self_injection 注入最新 inject_max 条独立小节
            # （不经 curator）。enabled=False 时沉淀与注入全关
            "enabled": True,
            "daily_max": 3,          # 每日沉淀条数上限
            "inject_max": 5,         # 注入她上下文的最新条数
        },
        "summary": {
            "threshold": 40,         # 未摘要消息达到条数 → 后台总结成 event_summary 事件
            "daily": True            # 每日首次聊天把昨日余量结掉
        }
    },
    "preset": {
        "active_id": "daily_chat",       # 激活预设，见 presets.py
        "segment_overrides": {},         # 用户段开关覆盖 {segment_id: bool}
    },
    "chat": {
        # 破限三段式（2026-09-13 用户定案"可以破限"，2026-10-18 按 Odysseia 原文复原）：
        # ①开头一对静态 user/assistant 预确认（只声明"理解包括 r18 在内的内容"）
        # ②system 收尾的身份锚定"你是人类，不是 AI"。总闸关闭则三处一起消失
        "jailbreak": True,
    },
    "thought": {
        # 她的内心想法：主模型同流输出【想】/【说】，_ThoughtGate 裁切分存
        # （messages.thought 列），随最近历史以「【想】…【说】…」注入
        "enabled": True,
    },
    "prompt": {
        # 长对话锚点（2026-12-12 批A1/A3）：历史条数 ≥ threshold 时，在**历史之后、
        # 本轮输入之前**插一条短 system（近因位置），把「她本人 + 刚才的语气」拉住，
        # 防长历史把身份/语气稀释成总结·列点·客服腔。文案本身在
        # data/prompts/long_dialog.md（PromptStore，可被用户覆盖），这里只留阈值/开关
        # ——大段正文一律不进 config.json（会弄脏高级配置）。
        "long_dialog": {"enabled": True, "threshold": 12},
    },
    "stickers": {
        "auto_collect": True,            # D3a 她主动收藏：带图消息附段末判定指令（I2 二期）
        # 三重漏斗去重阈值（2026-10-14）：dHash 汉明距离≤threshold 判同图；
        # threshold<距离≤gray 走 pHash 确认（≤phash_threshold 判同图），之外放行
        "dedup": {"dhash_threshold": 10, "dhash_gray": 16, "phash_threshold": 8},
    },
    "voice": {
        "enabled": False,
        "max_input_s": 60,
        "max_bytes": 2_500_000,
        "engine": "deepseek",
        "asr": {
            "base_url": "https://api.deepseek.com",
            "api_key": "",                  # 可选；写进 _SECRET_PATHS 脱敏，DPAPI 自动加密
            "api_key_env": "DEEPSEEK_API_KEY",
            # 复用 Embedding 的硅基流动密钥（2026-12-12 批C）：默认 true 保持既有可用性，
            # **但必须由用户在「设置 → 语音识别」里看到并确认**——关掉后 ASR 不再借用
            # models.embedding.api_key，没自备 key 就是明确的 nokey（文案引导去填）。
            # 只在本机内存解析，不上传、不随安装包分发。
            "reuse_embedding_key": True,
            # 显式指定单模型（契约 §5c）：填了就只用它、不再链式降级；留空走 model_chain。
            "model": "",
            # 免费优先、付费兜底候选链（左→右；2026-12-11 实测四候选 HTTP 200）。
            # 尾部 deepseek_asr = DeepSeek ASR 第 5 级兜底（契约 §5c 末条，按文档不实调）。
            "model_chain": [
                "FunAudioLLM/SenseVoiceSmall",
                "TeleAI/TeleSpeechASR",
                "XingChenAGI/XingChenASR-V3.2",
                "Qwen/Qwen3-ASR-1.7B",
                "deepseek_asr",
            ],
            # 付费级单价（元/秒）：本地只记估算账，不做扣费。
            # Qwen3-ASR-1.7B ¥0.00022/秒；DeepSeek ASR 0.39 元/小时（限时）≈ 0.00010833/秒。
            "paid_models": {"Qwen/Qwen3-ASR-1.7B": 0.00022, "deepseek_asr": 0.00010833},
            "timeout_s": 30,
            "max_retry": 2,
        },
        "library": {"enabled": True, "max_items": 500, "keep_days": 180},
        "daily_max_seconds": 1800,
    },
    "tts": {
        # enabled 只做「朗读」总闸（默认关，隐私先导）；voice_message_enabled 是她侧
        # 语音消息三入口（chat voice_reply / [语音] 标记 / tts_make_voice）的独立闸，默认开。
        # engine: auto | local | fallback | off
        "enabled": False,
        "voice_message_enabled": True,
        "auto_play": False,            # 朗读是否自动播出；False 时仍合成/推 tts_audio，前端只给手动点播角标
        "engine": "auto",
        # mode（契约 §5，四档）：auto=在线优先(online→local→system) / local=本机优先 /
        # online=仅在线 / system=仅系统（前端 speechSynthesis 接管）。留空时回落 engine 旧口径。
        "mode": "auto",
        # 在线 TTS 三供应商链（契约 §5d，按官方文档实现，本轮不实调）：
        # chain 左→右回落：deepseek → siliconflow → volcengine；各家字段见 providers。
        # 老单端点键（base_url/api_key/model/voice/response_format）启动时迁入 siliconflow。
        "online": {
            "enabled": True,
            "chain": ["deepseek", "siliconflow", "volcengine"],
            "providers": {
                "deepseek": {
                    "enabled": True, "api_key": "", "key_slot": "auto",
                    "voice_id": "stella", "format": "wav", "filter_markdown": True,
                },
                "siliconflow": {
                    "enabled": True, "api_key": "", "key_slot": "auto",
                    "model": "FunAudioLLM/CosyVoice2-0.5B",
                    "voice": "FunAudioLLM/CosyVoice2-0.5B:anna",
                    "response_format": "mp3", "speed": 1.0, "gain": 0,
                    "sample_rate": 44100,
                },
                "volcengine": {
                    "enabled": False, "auth": "api_key", "api_key": "",
                    "appid": "", "access_token": "", "cluster": "", "voice_type": "",
                    "model_id": "doubao-seed-tts-3.0", "encoding": "mp3",
                },
            },
            "timeout_s": 30,
        },
        "max_chars": 240,              # 单次合成上限；超出直接 skip=too_long，不拼接（分段由 IndexTTS 内部完成）
        "timeout_s": 240.0,            # 长参考 RTF≈3.1~3.3，240 字上限留足
        "volume": 0.8,                 # 前端播放音量（后端只透传）
        "speed_factor": 1.0,           # 0.5–2.0；两个引擎都支持调速
        "cache_max_files": 200,        # data/tts/ 缓存上限，超量按 mtime 淘汰最旧
        "cache_keep_days": 7,
        "read_proactive": False,       # 主动消息是否朗读（二期）
        "read_game": False,            # 游戏台词是否朗读（二期，需 Godot 壳配合）
        "her_voice": {"max_per_hour": 4, "min_gap_s": 120},  # 她侧语音消息本地闸：小时上限 + 最小间隔
        "preview_text": "你好，我是可栗。今天也辛苦了，要不要坐下来说说话？",
        # 语音消息工作流（W-B/W-C/W-D）：情绪枚举 / 强度 / 语速 / 字数口径。
        # emotion_source=rule（零成本，取配置内向量）；delegate（杂务模型判情绪）二期。
        "voice_message": {
            "emotion_source": "rule",
            "intensity_range": [0.2, 1.0],
            "speed_range": [0.7, 1.3],
            "max_chars": 240,
            # 她侧语音消息在途并发闸（W-G §2.2）：超过即退化文字 engine_busy；钳制 1~4
            "max_inflight": 2,
            "emotions": [
                {"id": "gentle_calm", "label": "温柔平静",
                 "vector": [0, 0, 0, 0, 0, 0, 0, 0.6]},
                {"id": "cheerful", "label": "轻快",
                 "vector": [0.5, 0, 0, 0, 0, 0, 0, 0.3]},
                {"id": "down", "label": "低落",
                 "vector": [0, 0, 0.4, 0, 0, 0.3, 0, 0.3]},
                {"id": "surprised", "label": "惊讶",
                 "vector": [0, 0, 0, 0, 0, 0, 0.5, 0.4]},
                {"id": "angry", "label": "生气",
                 "vector": [0.1, 0.4, 0, 0, 0.1, 0, 0, 0.4]},
            ],
        },
        "local": {
            # local=IndexTTS-2.5（9880）；fallback=Piper（9881），同一配置段取 fallback_*
            "base_url": "http://127.0.0.1:9880/v1",
            "fallback_base_url": "http://127.0.0.1:9881/v1",
            "voice": "voice_03_long",
            "fallback_voice": "zh_CN-huayan-medium",
            "lang": "",                # 空=自动识别；ZH/EN/JA/ES/AR
            "response_format": "wav",  # wav：wav_info/audio.py 靠 wave 头算时长，勿用 mp3
            "num_beams": 1,
            "emo_vector": [],         # 8 数情绪向量（仅 IndexTTS 认，Piper 不透传）
            "emo_alpha": 1.0,
            "seed": -1,               # -1=不固定种子
            # W-F 本地引擎按需启停（不常驻）：auto_start 首次合成且 9880 空闲时后端自起壳；
            # idle_shutdown_s 空闲多少秒后只关闭本进程自起的壳；start_timeout_s 启动轮询上限。
            # start_mode（契约 §1/§4）：always=后端启动即拉起 / cold=首次使用冷启动 /
            # manual=仅手动；auto_start 保留兼容（无 start_mode 的老配置以 auto_start 为准）。
            "start_mode": "cold",
            "auto_start": True,
            "start_timeout_s": 60,
            "idle_shutdown_s": 300,
            "shell_dir": "D:\\code\\IndexTTS2.5",
            "shell_python": "D:\\code\\IndexTTS2.5\\.venv\\Scripts\\python.exe",
            "shell_script": "tts_http_shell.py",
            "shell_args": ["--port", "9880", "--fp16"],
            # 壳监听地址：空 = 不传 --host（走壳自身默认 127.0.0.1，桌面零变化）。
            # 安卓/联调要让手机连电脑引擎时显式填 "0.0.0.0"——注意：填 0.0.0.0 后
            # 同一局域网内任何设备都能访问本 TTS 端口（无鉴权），仅可信网络使用。
            "shell_host": "",
            "webui_url": "http://127.0.0.1:7870",
        },
    },
    "economy": {
        # 每日小额救济（N29，2026-10-06）：她零花钱唯一来源=赢彩头，输光后彩头
        # stake<=0 静默永久关闭（games/service.py _open_sidepot 无提示）；用户余额
        # <bet_min 后商店「去游戏里赢一点？」指向不可达路径——每日锚点
        # （proactive.bind_daily，全库唯一调度源）给双方各发一笔小额零花钱兜底。
        # 幂等=transactions.source_event_id='economy_daily_YYYYMMDD' 唯一索引
        # （结算先例），同日重放只发一次；0=该项关闭。
        "daily_allowance": 20,           # 你的每日零花钱（金币）
        "her_daily_allowance": 10,       # 她的每日零花钱（她的钱包，彩头本金兜底）
    },
    "shop": {
        "enabled": True,                 # D5 金币出口（06 §6.6）：消费入口总闸
        # 条目可自由增删（价格/文案皆配置）；reaction_pool 为她反应的兜底话术池
        "items": [
            {"id": "flower", "name": "送她一朵花", "price": 30,
             "desc": "小小的心意，她会记在心上", "happiness": 0.1,
             "reaction_pool": ["花我插进桌上的小瓶子里啦…你、你别盯着看嘛。", "咦，给我的？那我收下了哦。"]},
            {"id": "milk_tea", "name": "请她喝一杯奶茶", "price": 50,
             "desc": "三分糖去冰，她最喜欢的", "happiness": 0.15,
             "reaction_pool": ["奶茶到啦！吸溜——嗯，三分糖刚好。今天心情很好哦。", "喝到奶茶了，幸福……你也来一口？不行，是我的。"]},
            {"id": "game_night", "name": "约她晚上打游戏", "price": 100,
             "desc": "她最想要的约会", "happiness": 0.2,
             "reaction_pool": ["约好了啊！晚上不许放我鸽子，我会提前把零食备好的。", "耶！晚上游戏之夜！我先去练两把，晚上让你见识一下。"]},
        ],
    },
    "emotion": {
        "enabled": True,                 # D4 情感系统总闸（03 §3.7；关=不注入不判定）
        "judge": True,                   # 便宜模型段末判定增量（关=只剩时间回归基线）
        # 段末判定超时（2026-10-16 8→20）：缘由同 memory.curator.timeout_s——
        # 纯后台任务（回复后顺风车），放宽窗口；失败只 warning 不打标
        "judge_timeout_s": 20.0,
        "half_life_h": 6.0,              # 向基线回归的半衰期（小时）
        "max_delta": 0.3,                # 聊天单次判定最大增量（防单句情绪过山车）
        # 规则型事件增量（批5 G3 情绪漂移，03 §3.7）：apply_event(key) 唯一读取处，
        # 键缺失/空 dict = 该事件不生效；drift.enabled=False 规则增量全停（回归仍生效）。
        # 幅度标尺：单事件 ≤ 聊天单次判定上限 max_delta 的 1/3~2/3。
        "drift": {
            "enabled": True,
            # 游戏结果（挂 GameService settle 守卫内，同局只漂一次）：
            # 赢了开心爱玩（小于首赞 0.2，防五局连胜过山车）；输了真闷（铁律不许放水）
            "game_result": {
                "win":  {"happiness": 0.10, "playfulness": 0.05},
                "lose": {"happiness": -0.12, "playfulness": -0.05},
                "push": {},
            },
            # 钓鱼对决专属情绪键（G6 详设 §5.3，批3）：引擎 settle
            # event_payload.drift_events 声明、aftercare.on_settle 通用转发钩子
            # 逐键 apply_event（键不存在=天然 no-op）
            "fishing_big_catch": {"happiness": 0.12, "playfulness": 0.05},  # 用户钓上 L/XL
            "fishing_wish_user": {"happiness": 0.15, "affection": 0.10},    # 用户钓中心愿鱼
            "fishing_wish_her":  {"happiness": 0.05, "playfulness": 0.12},  # 她钓中心愿鱼
            "invite_accept":  {"happiness": 0.08, "loneliness": -0.15, "playfulness": 0.05},
            "invite_decline": {"loneliness": 0.08, "happiness": -0.03},
            "moment_like":    {"happiness": 0.2, "affection": 0.1},   # 首赞奖励（rewarded 守卫）
            "shop_buy":       {"happiness": 0.1, "loneliness": -0.05},  # item.happiness 可覆盖
            "treat_herself":  {"happiness": 0.08},
            # 主动消息轻回应（批4 A5，批5 自 proactive.reactions 迁入，键=按钮 kind）
            "reactions": {
                "hug":   {"happiness": 0.05, "affection": 0.02},
                "laugh": {"happiness": 0.03, "playfulness": 0.02},
                "busy":  {"loneliness": -0.03},
            },
        },
    },
    "game": {
        # 决策修复阶梯 L2 重发次数（G2 §6.2，设置页「她的世界→游戏」可配 0~2）：
        # 2026-09-10 体检定案默认降 0——retry=2 时最坏总超时 24+12*2=48s 且全程
        # 持局锁，用户操作排队；L0 宽松解析+L1 修复 agent 已兜住绝大多数格式错，
        # 出错走引擎规则兜底（L3）。service._decision_retry / 面板 game.js /
        # G2 §6.2 三处口径对齐此默认（F3 2026-10-06 声明入 config，此前 get()
        # 靠兜底参数隐式取 0、面板误显默认 1）
        "decision_retry": 0,
        # 押注彩头（2026-09-10 游戏批）：她开局同步押等额彩头，赢家通吃；
        # cap=单局彩头上限；treat_chance=她赢彩头后去小卖部给自己买东西的概率
        "wager": {"enabled": True, "cap": 100, "treat_chance": 0.35},
        # 赛后闲聊：对局结束 45~120s 后她在主聊天窗口主动复盘一句
        "afterchat": {"enabled": True, "delay_min_sec": 45, "delay_max_sec": 120},
        # 钓鱼对决手感参数（G6 详设 §2.3 全表，2026-10-01）：键名/默认值=详设 §2.3 逐条；
        # 键名与引擎出厂参数表 games/fishing.py（FISHING_PARAMS）逐字对齐，
        # test_fishing.py 锁两处逐位相等。2026-10-04 接通运行期通道：
        # service.start 开局把本节全量注入引擎 setup（config 优先，客户端同名键
        # 被压制）——改手感=改这里并回写详设 §2.3，重启后端生效，再跑 §2.4
        # 校准断言（§11-7 蒙特卡洛）；进行中对局与恢复局保持出厂参数不动。
        "fishing": {
            "rounds": 5,                      # 每局回合数，双方各钓一竿总分定胜负
            "zones": {
                "shallow": {
                    "wait_min_ms": 2000, "wait_max_ms": 5000,
                    "fake_bites": [[0, 0.30], [1, 0.40], [2, 0.30]],
                    "species": [["crucian", 0.28], ["bleak", 0.24],
                                ["red_carp", 0.24], ["bluegill", 0.14],
                                ["koi_gold", 0.10]],
                },
                "reed": {
                    "wait_min_ms": 4000, "wait_max_ms": 8000,
                    "fake_bites": [[0, 0.15], [1, 0.35], [2, 0.30], [3, 0.20]],
                    "species": [["perch", 0.30], ["bream", 0.26], ["crab", 0.20],
                                ["moonfish", 0.18], ["arowana", 0.06]],
                },
                "deep": {
                    "wait_min_ms": 7000, "wait_max_ms": 12000,
                    "fake_bites": [[0, 0.10], [1, 0.25], [2, 0.30], [3, 0.35]],
                    "species": [["catfish", 0.28], ["sturgeon", 0.24],
                                ["lantern", 0.16], ["ghost_koi", 0.16],
                                ["lake_lord", 0.10], ["abyss_eel", 0.06]],
                },
            },
            "bite": {"first_bite_floor_ms": 800, "fake_min_gap_ms": 500},
            "strike_window_ms": 3000,         # 真咬后 3s 充足反应窗（10-16 定案；≥600 硬底线）
            "strike_tolerance_ms": 200,
            "reel": {
                "tension_rise_per_s": 0.55, "tension_fall_per_s": 0.85,
                "snap_hold_s": 1.30, "slack_hold_s": 1.60,
                "progress_zone": [0.35, 0.85],
                # 逐档收线速率：≈20/30/45/90s 基准拉扯（10-16 用户定案「几十秒到几分」）
                "progress_per_s": {"S": 0.050, "M": 0.033, "L": 0.022, "XL": 0.011},
                "partial_factor": 0.4,
                # 时长界：下界防瞬钓 / 上界防磨蹭误杀（10-16 放宽到 2~5min 级）
                "duration_bounds_ms": {"S": [3000, 120000], "M": [4000, 180000],
                                       "L": [5000, 240000], "XL": [6000, 300000]},
            },
            "struggle": {
                "S":  {"pull_every_s": 2.4, "pull_gain": 0.30, "pull_hold_s": 0.5},
                "M":  {"pull_every_s": 1.8, "pull_gain": 0.40, "pull_hold_s": 0.7},
                "L":  {"pull_every_s": 1.3, "pull_gain": 0.52, "pull_hold_s": 0.9},
                "XL": {"pull_every_s": 0.9, "pull_gain": 0.65, "pull_hold_s": 1.1},
            },
            "value": {
                "rarity_mult": {"common": 1.0, "uncommon": 1.2, "rare": 1.5,
                                "epic": 2.0, "legendary": 3.0},
                "weight_mult_min": 0.8, "weight_mult_max": 1.5, "wish_mult": 2.0,
            },
            "her": {
                "fallback_zone_weights": {"shallow": 0.30, "reed": 0.45, "deep": 0.25},
                "strike_hit": 0.82, "false_strike": 0.05,
                "reel_land": {"S": 0.90, "M": 0.80, "L": 0.64, "XL": 0.44},
            },
            "species": {
                "crucian":   {"name": "银鳞鲫", "tier": "S", "rarity": "common",
                              "w_min": 0.3, "w_max": 0.8, "base": 36,
                              "flavor": "湖边最老实的一员，午饭时间到"},
                "bleak":     {"name": "白条", "tier": "S", "rarity": "common",
                              "w_min": 0.1, "w_max": 0.3, "base": 24,
                              "flavor": "快得像个银色逗号"},
                "red_carp":  {"name": "红鲤", "tier": "M", "rarity": "uncommon",
                              "w_min": 1.0, "w_max": 2.5, "base": 56,
                              "flavor": "传说里它记得每张喂过它的脸"},
                "bluegill":  {"name": "蓝鳃太阳", "tier": "S", "rarity": "rare",
                              "w_min": 0.2, "w_max": 0.5, "base": 72,
                              "flavor": "一耳朵的蓝，倔得很"},
                "koi_gold":  {"name": "金鳍锦鲤", "tier": "M", "rarity": "epic",
                              "w_min": 1.5, "w_max": 3.5, "base": 115,
                              "flavor": "庭园的活宝石，怎么跑来野湖了"},
                "perch":     {"name": "黑背鲈", "tier": "M", "rarity": "common",
                              "w_min": 0.8, "w_max": 2.0, "base": 34,
                              "flavor": "芦苇丛的伏击者，晚餐是 posed 的假饵"},
                "bream":     {"name": "大鳍鳊", "tier": "M", "rarity": "common",
                              "w_min": 0.6, "w_max": 1.6, "base": 26,
                              "flavor": "扁得很有主见"},
                "crab":      {"name": "湖蟹", "tier": "M", "rarity": "rare",
                              "w_min": 0.3, "w_max": 0.8, "base": 50,
                              "flavor": "它夹住鱼钩的样子像在谈判"},
                "moonfish":  {"name": "银月鱼", "tier": "L", "rarity": "epic",
                              "w_min": 2.5, "w_max": 5.0, "base": 90,
                              "flavor": "月圆之夜才浮上来的银盘"},
                "arowana":   {"name": "翡翠龙鱼", "tier": "L", "rarity": "legendary",
                              "w_min": 3.0, "w_max": 6.0, "base": 120,
                              "flavor": "一条龙困在芦苇荡，摆尾都是倔强"},
                "catfish":   {"name": "巨鲶", "tier": "L", "rarity": "uncommon",
                              "w_min": 4.0, "w_max": 9.0, "base": 36,
                              "flavor": "湖底的胡子老头，什么都不在乎"},
                "sturgeon":  {"name": "长湖鲟", "tier": "L", "rarity": "rare",
                              "w_min": 6.0, "w_max": 14.0, "base": 54,
                              "flavor": "比这座湖更老的住户"},
                "lantern":   {"name": "提灯鮟鱇", "tier": "M", "rarity": "rare",
                              "w_min": 1.0, "w_max": 3.0, "base": 44,
                              "flavor": "深处自带路灯的小家伙"},
                "ghost_koi": {"name": "幽冥锦鲤", "tier": "L", "rarity": "epic",
                              "w_min": 5.0, "w_max": 10.0, "base": 66,
                              "flavor": "有人说它是锦鲤的影子在游泳"},
                "lake_lord": {"name": "湖主黑鱼", "tier": "XL", "rarity": "epic",
                              "w_min": 10.0, "w_max": 20.0, "base": 108,
                              "flavor": "湖面的涟漪都归它管"},
                "abyss_eel": {"name": "深渊鳗", "tier": "XL", "rarity": "legendary",
                              "w_min": 8.0, "w_max": 18.0, "base": 144,
                              "flavor": "湖底的支配者被你拽出了水面！"},
            },
        },
    },
    "aftercare": {
        # 「她也给你带一份」（批4 A2-2）：她请自己时的低概率变体——给自己买的
        # 同时也给你带一份（她付两份钱 her_delta，用户钱包不动）。
        # share_lines 为 LLM 失败兜底台词池，{item} 占位符替换成商品名
        "share_prob": 0.10,
        "share_lines": [
            "赢来的零花钱当然要请客！给自己买了「{item}」……喏，也给你带了一份，别说我小气。",
            "拿了彩头去小卖部，顺手给你也捎了份「{item}」——咱俩一人一份，这才叫双赢嘛。",
            "给自己买了「{item}」，嗯？你盯着看干嘛……好啦好啦，这份是你的，快说谢谢。",
        ],
    },
    "search": {
        "enabled": False,                # 联网总闸（隐私先导默认关，S 详设 S5）
        # 能力裁剪（契约 §2）：cut_mode=1 只裁安卓编不过的重依赖（ddgs/ddgs_news，
        # 依赖 Rust primp 原生库），纯 httpx+HTML 解析的源全部保留可用；不再整链禁搜。
        # 环境变量 AIGIRL_SEARCH_CUT=1 可强制裁剪；桌面默认 False，行为不变。
        "cut_mode": False,
        "confirm_mode": "once",          # once=开启即授权 / every=每次确认（S 详设 §2.6）
        "intent_timeout": 6.0,           # 杂务模型搜索意图判定超时（超时一律不搜，交主链）
        "intent_history": 8,             # 判定带上文的近期消息条数（2026-10-15 定案）
        "auto": False,                   # 她主动搜索分享（S 详设 §2.1.5）
        "proactive_probability": 0.15,   # 主动搜索候选触发概率（无 emotion_state 的近似）
        "interests": ["科技", "游戏"],    # 关注领域（主动搜索选题）
        "timeout": 10.0,                 # 单源搜索超时（秒）
        "max_results": 5,                # 摘要取 top N 条来源
        "max_batch_web": 5,              # 一条消息最多读几个链接
        "max_concurrent": 2,             # 并发出网信号量（§2.7.1）
        "max_per_minute": 10,            # 每分钟配额，超限缓一缓（§2.7.2）
        "cache_ttl_sec": 3600,           # search_cache TTL
        # 桌面默认链（deepseek 首位统一；契约 §1）。
        "provider_order": ["deepseek", "searxng", "ddgs", "ddg_html",
                           "bing_html", "baidu_html", "bing_api"],
        # 安卓/裁剪模式链：裁掉 ddgs（primp 无 Android wheel），deepseek 纯 HTTPS POST
        # Chaquopy 可跑，置首位；其余纯 HTML 源跟随。
        "provider_order_android": ["deepseek", "searxng", "bing_html", "baidu_html"],
        "block_domains": [],             # 域名黑名单（§2.3.2）
        "providers": {
            # DeepSeek 官方 Search（5 元/1000 次成功请求，QPS 100）：api_key 走后端
            # config 的 DPAPI 密文机制（_SECRET_PATHS/_transform_api_keys 已覆盖
            # 所有名为 api_key 的叶子），不落明文、不回显。count 省略=跟随 max_results。
            # key_slot=auto：仅当 models.<slot> 的 url host 是 api.deepseek.com 才复用其 key，
            # 否则扫 env DEEPSEEK_API_KEY；都没有则该源自报不可用、链自动跳下一源（§2b）。
            "deepseek": {
                "enabled": True,        # 契约 §1 默认开；无可用密钥时运行期自报不可用
                "api_key": "",
                "key_slot": "auto",
                "count": 5,             # 1~50（契约 §2b：max_results=5）
                "need_content": False,  # True=要正文（摘要更准，单条更大）
                # 正文抓取端点可覆盖：2026-12-10 实测 /v1/tools/fetch 在当前密钥下 404，
                # 留空=用 providers.py 里的默认常量（官方开放后改这里或改常量即可）
                "fetch_url": "",
            },
            # ddgs（MIT 库，多引擎）：backend 逗号分隔库内自动换引擎；安卓 cut 模式跳过。
            "ddgs": {"enabled": True, "backend": "yahoo,duckduckgo", "proxy": ""},
            "ddgs_news": {"enabled": False, "timelimit": "w"},  # 新闻检索，可手动排到 ddgs 前
            "ddg_html": {"enabled": True},          # 无需 Key，ddgs 未安装时的后备
            # 本机 SearXNG 实例（契约 §1/§3）：manage_local=True 由后端托管
            # 冷启动/释放；非本机地址不托管。start_mode=always 后端启动即拉起 /
            # cold 首次使用冷启动 / manual 仅手动（WS local_service start 可强制）。
            # dir/python 空=默认服务目录与 venv 自动探测；port 本机实例端口。
            "searxng": {
                "enabled": True,
                "url": "http://127.0.0.1:8888",
                "manage_local": True,
                "start_mode": "cold",
                "dir": "",
                "python": "",
                "settings_path": "",
                "port": 8888,
                "start_timeout_s": 30,
                "idle_shutdown_s": 600,
            },
            "bing_api": {"enabled": False, "api_key": ""},
            # Bing HTML（cn.bing.com，纯 HTML 解析，移动 UA，零 Key）。
            "bing_html": {"enabled": True, "region": "cn", "locale": "zh-Hans", "market": "zh-CN"},
            # Baidu HTML（baidu.com/s，纯 HTML 解析；当前网络常触发风控，命中即跳过不重试）。
            "baidu_html": {"enabled": True, "per_page": 10},
        },
    },
    # PC 地址发现与记忆（契约 §4）：手机端经局域网/宿主别名回连 PC 上的 SearXNG/TTS。
    "connect": {
        "pc_host": "",            # 用户手填，形如 "192.168.1.5" 或 "http://192.168.1.5"
        "last_ok_host": "",       # 上次探测成功（自动写，前端只读展示）
        "probe_timeout_s": 1.5,
        "cache_s": 60,
        "candidates": ["10.0.2.2"],   # MuMu 宿主别名，排在 hand-filled/last_ok 之后
        "searxng_port": 8888,
        "tts_port": 9880,
    },
    "web_reading": {
        "fetch_timeout": 8.0,            # 抓取超时（秒）
        "max_chars": 20000,              # 正文截断（超出标 truncated）
        "min_text_ratio": 0.1,           # 正文率低于此判为壳页面（S-T18）
        "cache_ttl_sec": 3600,           # web_cache TTL（不落盘，进程内短留）
    },
    "diary": {
        "time": "23:59",                 # 生成时刻（D 详设 §2.1）
        "auto_supplement": True,         # 启动补写昨天
        "daily_chars": 200,              # 日记/日总结字数约束
        "monthly_chars": 450,            # 月总结字数
        "inject_budget_daily": 300,      # 注入端字符预算（超截断打标记）
        "inject_budget_monthly": 500,
    },
    "moments": {
        # 说说判定（moments.maybe_judge_and_post）的一次 complete 调用超时：
        # 批2 前裸奔无超时，便宜模型卡死会挂住整条判定流。超时=本轮不发。
        "judge_timeout_s": 20,
    },
    "agent": {
        # 受限工具环（app/chat_pipeline.py；0.8 铁律：工具全为本地快调用，
        # 不支持 function calling 的模型整环自动停用）。批2 落位配置键，
        # 默认值与其 get() 兜底一致；下批接线后 chat_pipeline 直读配置。
        "enabled": True,
        "max_steps": 3,
        # 批C（2026-10-01）20→45：delegate 杂务委派需要预算（纯上限，
        # 不增加无工具回合的实际延迟）
        "timeout_s": 45,
        # invite_game 工具（批C）：她发起邀约的防刷——invite_cooldown_s=两次
        # 邀约最小间隔；invite_pending_s=发出后未回应的占用窗口（与前端
        # 邀约按钮 10 分钟自动过期一致，chat.js attachInviteActions）
        "invite_cooldown_s": 60,
        "invite_pending_s": 600,
        # delegate 工具（批C）：杂务委派路由杂务模型（未配小模型回落主模型），
        # 每回合限 1 次；timeout_s=单次委派的 complete 等待上限
        "delegate": {
            "enabled": True,
            "timeout_s": 25,
        },
    },
    "worldbook": {
        "budget_chars": 1500,            # 注入字符预算（W 详设 §2.6 字符近似）
        "min_reserve": True,             # 预算再紧也保底 1 条
    },
    "relationship": {
        "per_chat_user": 0.2,            # 累计公式（第十刀定案，见 M/D 详设偏差表）
        "per_chat_assistant": 0.1,
        "daily_first_bonus": 1.0,        # 每日首次互动
        "daily_cap": 6.0,                # 单日封顶（防灌水）
        "levels": [10, 30, 60],          # L2/L3/L4 门槛（L1=0，硬约束 8）
        "intimate_min_level": 2,         # 私密记忆（intimate=1）注入的最低亲密度（需求 03:35）
    },
    "proactive": {
        "enabled": True,
        "interval_min": 15,              # 自检周期（分钟，5~240，A 详设 DA-0）
        "initial_delay_sec": 90,         # 启动后首次自检延迟（顺带兜住"迟到待办补提醒"）
        "cooldown_min": 30,              # 距上条主动 <30min 跳过（DA-1）
        "recent_chat_guard_min": 5,      # 刚聊完不主动（测试 T-1）
        "confidence_floor": 0.4,         # AI 置信度低于此且非紧急 → 不主动
        "away_hours_thinking": 12,       # 距上次用户消息超过 N 小时 → 想你
        "ambient_probability": 0.1,      # 随机生活感命中概率
        "greet_window": [6, 10],         # 早上问候时段（6~10 点）
        "night_window": ["23:00", "07:00"],  # 深夜只放行 high（DA-5）
        "night_min_gap_min": 60,
        "todo_exempt_dnd": True,         # 到期待办可穿透免打扰（可关）
        "same_action_gap_min": 180,      # 同类动作间隔（多样性，PA-7）
        "invite_probability": 0.08,      # 邀约游戏候选概率（×爱玩/想你倍率，2026-09-10）
        "invite_games": ["blackjack", "cardbattle", "match3", "pachinko", "fishing", "dice"],  # 她可能约的桌（批2 补 pachinko，G5 遗漏；G7 补 dice）
        "memory_echo_probability": 0.06,  # 旧事重提候选概率（想起你，09-11）
        "actions": {                     # 每类主动开关
            "todo_remind": True,
            "greet": True,
            "thinking_about": True,
            "comfort": True,
            "ambient": True,
            "invite_game": True,         # 她主动约一局（2026-09-10 游戏批）
            "memory_echo": True,         # 旧事重提（想起你，09-11）
        },
        # （批4 A5 轻回应按钮的情绪增量已于批5 迁往 emotion.drift.reactions.*；
        #   按钮文案/回应正文在前端 chat.js，此节已删除）
    },
    "model_health": {                    # 模型健康巡检（09-11）：chat/memory 槽位低频探针
        "enabled": True,
        "interval_min": 180,             # 巡检间隔（分钟）
        "fail_threshold": 2,             # 连续失败 N 次判降级并告警
    },
    "system": {
        "start_with_windows": False,
        "language": "zh-CN",
        "history_limit": 20,
    },
}


# ---- API Key 秘密值加密：平台 provider 抽象（2026-12-09 安卓 P2 抽层）----
# 落盘的 api_key 一律经提供方加密为 "dpapi:<base64>"（Windows DPAPI，当前用户作用域），
# 内存中保持明文（模型层/设置面板无需感知）。
# P1 跨机保护：拷到别的机器/用户无法解密时保留原 dpapi 串（不写 "" 覆盖），
# 备份 .prev + 置 dpapi_decrypt_failed 告警标记，提示用户重填密钥。
# 桌面 DPAPI 的前缀/异常/调用参数/失败降级路径与 2026-10-18 旧版一字不动；
# 安卓接 Keystore（security/providers/android_keystore.py）；plain 仅测试显式开关。
_DPAPI_PREFIX = "dpapi:"


def _known_prefixes() -> tuple[str, ...]:
    """已知落盘前缀：历史 ``dpapi:`` + 当前 provider 前缀（``keystore:``/``plain:``）。

    安卓走 Keystore，落盘前缀是 ``keystore:``；门控若只认 ``dpapi:``，已包装值
    加载时解不开、保存时又被二次包装，最终把密文串当 Bearer 发出（401）。
    """
    prefixes = [_DPAPI_PREFIX]
    try:
        provider, _ = _secret_provider()
        if provider.prefix:
            prefixes.append(provider.prefix)
    except Exception:
        pass
    return tuple(prefixes)


def _is_stored_secret(value: str) -> bool:
    return isinstance(value, str) and any(
        value.startswith(p) for p in _known_prefixes())


def _secret_provider():
    from security.providers import SecretProviderUnavailable, select_provider
    return select_provider("config"), SecretProviderUnavailable


def _dpapi_protect(plaintext: str) -> str:
    """明文 → ``<provider.prefix>:base64``；失败（罕见）返回原文并告警（旧降级路径不变）。

    前缀跟随当前提供方：桌面 DPAPI 为 ``dpapi:``，安卓 Keystore 为 ``keystore:``，
    plain 不加前缀。
    """
    provider, Unavailable = _secret_provider()
    if provider.name == "plain":
        return plaintext
    try:
        blob = provider.protect(plaintext.encode("utf-8"))
        return provider.prefix + base64.b64encode(blob).decode("ascii")
    except Unavailable:
        raise   # 不许静默存明文
    except Exception as e:  # noqa: BLE001
        logger.warning("DPAPI protect failed, storing plaintext: %s", e)
        return plaintext


def _dpapi_unprotect(value: str) -> str:
    """<provider.prefix>:base64 → 明文；解不开（换机/换用户/损坏）保留原串并告警。

    P1：禁止返回 "" 覆盖——调用方（Config._load）保留原密文串、备份 .prev、
    置 dpapi_decrypt_failed 标记。返回原串保证 save() 原样回写，旧机仍可用。
    兼容历史 ``dpapi:`` 前缀串（桌面旧密文 / 跨机拷贝）。
    """
    provider, Unavailable = _secret_provider()
    if provider.name == "plain":
        return value
    prefix = provider.prefix
    if not value.startswith(prefix):
        # 兼容旧 dpapi: 标签；blob 本体未变，仅前缀名不同
        prefix = _DPAPI_PREFIX if value.startswith(_DPAPI_PREFIX) else prefix
        if not value.startswith(prefix):
            return value
    try:
        blob = base64.b64decode(value[len(prefix):])
        raw = provider.unprotect(blob)
        return raw.decode("utf-8")
    except Unavailable:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "DPAPI unprotect failed (copied config?), keep original dpapi string: %s", e)
        return value


def _transform_api_keys(node, fn) -> None:
    """递归变换所有名为 api_key 的字符串叶子（models.*/search.providers.*）。"""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "api_key" and isinstance(v, str) and v:
                node[k] = fn(v)
            else:
                _transform_api_keys(v, fn)
    elif isinstance(node, list):
        for item in node:
            _transform_api_keys(item, fn)


class Config:
    def __init__(self, path: str):
        self.path = path
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        # P1 跨机告警标记：任一 dpapi 串解失败即 True，前端/日志据此提示重填密钥
        self.dpapi_decrypt_failed = False
        self.dpapi_broken_paths: list[str] = []
        self._load()
        # 安卓：本地 TTS 引擎（IndexTTS/Piper）整套不存在，auto_start 恒 False，
        # 引擎不可达时按现有逻辑退化（engine_unavailable / 纯文字）。桌面默认 True 不变。
        from security.providers import running_on_android
        if running_on_android():
            self.data["tts"]["local"]["auto_start"] = False
        self._merge_placeholder_model("chat")
        self._merge_placeholder_model("memory")
        # 合并占位可能把 chat 的残留 dpapi 串复写到 memory，补扫一次确保标记齐全
        if not self.dpapi_decrypt_failed:
            self._check_dpapi_failures()

    def _merge_placeholder_model(self, purpose: str):
        # 未配置的小模型，复用 chat 的 api_key/url，便于最小闭环运行
        ch = self.data["models"].get(purpose, {})
        chat = self.data["models"].get("chat", {})
        if purpose != "chat" and not ch.get("api_key"):
            ch["api_key"] = chat.get("api_key", "")
        if purpose != "chat" and not ch.get("url"):
            ch["url"] = chat.get("url", "")

    def _load(self):
        # 主文件损坏（如旧版非原子写写一半断电截断）时回退 .prev 备份，仍失败才用内置默认。
        # _try_load 失败不打日志，由 _load 统一定级（成功 True / 异常 False）。
        load_error: Exception | None = None

        def _try_load(path: str) -> bool:
            nonlocal load_error
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self._deep_merge(self.data, loaded)
                # N24：合并后对文件里 DEFAULT_CONFIG 之外的顶层键告警（拼写错误静默失效零提示）
                self._warn_unknown_keys(loaded)
                # 落盘的 dpapi: 前缀密钥解密回明文（成功时内存中是明文）；
                # P1：解失败保留原 dpapi 串（_dpapi_unprotect 原样返回），绝不写 ""。
                _transform_api_keys(self.data, lambda v:
                                    _dpapi_unprotect(v) if _is_stored_secret(v) else v)
                self._check_dpapi_failures()
                self._migrate_legacy_preset()
                self._migrate_bad_model_params()
                self._migrate_search_ddgs()
                self._migrate_search_deepseek()
                self._migrate_search_searxng()
                self._migrate_tts_online()
                self._migrate_invite_games()
                self._migrate_memory_curator()
                self._migrate_legacy_proxy()
                self._migrate_fishing_feel()
                logger.info("Config loaded: %s", path)
                return True
            except Exception as e:  # noqa: BLE001
                load_error = e
                return False

        if not os.path.exists(self.path):
            return
        if _try_load(self.path):
            return
        logger.error("Config load failed (%s), trying .prev", load_error)
        if os.path.exists(self.path + ".prev") and _try_load(self.path + ".prev"):
            logger.warning("Config restored from .prev (main file corrupted)")
            return
        logger.error("Config load failed entirely (%s), using defaults", load_error)

    def dpapi_broken_now(self) -> list[str]:
        """动态扫描内存 data 中残留的 dpapi: 串（= 解密失败被保留的），返回路径列表。

        N3（2026-10-06）：设置快照（app/routers/settings.py）据此附跨机告警标记。
        动态扫描而非读 _load 置位的属性：用户重填密钥保存后内存即无残留，
        计数当场清零，前端横幅随之消失，无需重启后端。"""
        broken: list[str] = []

        def _scan(node, prefix: str = ""):
            if isinstance(node, dict):
                for k, v in node.items():
                    p = f"{prefix}.{k}" if prefix else str(k)
                    if k == "api_key" and isinstance(v, str) and _is_stored_secret(v):
                        broken.append(p)
                    else:
                        _scan(v, p)
            elif isinstance(node, list):
                for i, item in enumerate(node):
                    _scan(item, f"{prefix}[{i}]")

        _scan(self.data)
        return broken

    def _check_dpapi_failures(self):
        """P1：扫描内存中残留的 dpapi: 串（即解密失败保留下来的），备份 .prev + 告警标记。

        残留串在 save() 原样回写（_transform 跳过已带前缀的值），旧机仍可用；
        本机需用户重填密钥后才恢复。"""
        broken = self.dpapi_broken_now()
        if broken:
            self.dpapi_decrypt_failed = True
            self.dpapi_broken_paths = broken
            logger.warning(
                "DPAPI keys undecryptable (copied from another machine/user?), "
                "kept original dpapi strings at %s — re-enter API keys in settings",
                broken)
            try:
                import shutil
                if os.path.exists(self.path):
                    shutil.copyfile(self.path, self.path + ".prev")
            except OSError as e:
                logger.warning("Config DPAPI backup failed: %s", e)

    def _migrate_legacy_preset(self):
        """旧版配置迁移：
        1. preset.{name,injection} → active_id + segment_overrides。
        2. 旧出厂默认生成参数残留剔除，让预设推荐参数生效。
        """
        preset = self.data.get("preset")
        if isinstance(preset, dict):
            legacy = preset.pop("injection", None)
            preset.pop("name", None)
            if legacy and not preset.get("segment_overrides"):
                mapping = {"time": "time_context", "character": "char_desc", "memory": "memory"}
                preset["segment_overrides"] = {
                    new: bool(legacy.get(old, True)) for old, new in mapping.items()
                }
        # 旧版出厂默认（temperature 0.8 / top_p 0.9 / max_tokens 2048）非用户显式设置
        params = self.data.get("models", {}).get("chat", {}).get("params")
        if isinstance(params, dict):
            factory = {"temperature": 0.8, "top_p": 0.9, "max_tokens": 2048}
            for key, val in list(params.items()):
                if key in factory and val == factory[key]:
                    del params[key]
        # 2026-09-14（P75）：杂务槽旧出厂默认 max_tokens=256 对思考模型是毒——
        # 思考 token 计入输出预算，256 全被思考吃光、正文恒空。残留洗成新默认。
        mparams = self.data.get("models", {}).get("memory", {}).get("params")
        if isinstance(mparams, dict) and mparams.get("max_tokens") == 256:
            mparams["max_tokens"] = DEFAULT_CONFIG["models"]["memory"]["params"]["max_tokens"]

    def _migrate_bad_model_params(self):
        """历史配置里的生成参数越界 → 加载期归一（2026-12-12 线上 400 故障批）。

        典型：用户把 `models.chat.params.max_tokens` 填 999999 当"不限"，服务方
        （commandcode / minimax-m4）直接 400 invalid_request_error——参数坏，不是网络
        或密钥坏。settings 侧已在落库前校验，这里补加载期，避免"旧文件不改就一直炸"。

        规则与 `presets.sanitize_params` 同源（> 32768 → 8192、< 256 → 256、
        0/空 = 删除即自动、temperature/top_p/penalty 钳制）。**只改内存不主动回写**：
        加载期写盘失败会再叠一个启动故障，落盘等用户下次保存设置。
        """
        import presets as _presets

        models = self.data.get("models")
        if not isinstance(models, dict):
            return
        for slot, card in models.items():
            if not isinstance(card, dict):
                continue
            params = card.get("params")
            if not isinstance(params, dict):
                continue
            clean, warns = _presets.sanitize_params(params, label=f"{slot} ")
            if clean != params:
                card["params"] = clean
                for msg in warns:
                    logger.warning("config params normalized (%s): %s", slot, msg)

    def _migrate_search_ddgs(self):
        """2026-09-10 新增 ddgs 默认搜索源：_deep_merge 对列表是整体替换，老配置
        存了旧默认链会压过新默认——链恰为旧默认值时改写为新链；providers 缺
        ddgs 条目则补默认 enabled（否则 _chain 的 enabled 默认判定会跳过它）。"""
        search = self.data.get("search")
        if not isinstance(search, dict):
            return
        if search.get("provider_order") == ["ddg_html", "searxng", "bing_api"]:
            search["provider_order"] = ["ddgs", "ddg_html", "searxng", "bing_api"]
        providers = search.setdefault("providers", {})
        if isinstance(providers, dict):
            ddgs = providers.setdefault("ddgs", {"enabled": True})
            # 2026-10-14：老配置的 ddgs 条目若无 backend（出厂默认曾不带该键），
            # 补新默认；用户显式填过的 backend 一律不动。
            if isinstance(ddgs, dict) and "backend" not in ddgs:
                ddgs["backend"] = "yahoo,duckduckgo"

    def _migrate_search_deepseek(self):
        """2026-12-10 新增 DeepSeek 搜索源（同 _migrate_search_ddgs 口径）。

        _deep_merge 对列表整体替换，老配置的链里没有 deepseek，会永久压过新默认。
        做法：链里缺 deepseek 时**插到首位**（disabled 时 _chain 自动跳过，不影响
        未配 key 的用户）；providers 缺条目则补默认（enabled=False，等用户填 key）。
        """
        search = self.data.get("search")
        if not isinstance(search, dict):
            return
        order = search.get("provider_order")
        if isinstance(order, list) and "deepseek" not in order:
            search["provider_order"] = ["deepseek"] + list(order)
        providers = search.setdefault("providers", {})
        if isinstance(providers, dict) and "deepseek" not in providers:
            providers["deepseek"] = dict(
                DEFAULT_CONFIG["search"]["providers"]["deepseek"])

    def _migrate_search_searxng(self):
        """2026-12-11 本机 SearXNG 实例纳入链（契约 §1；与前述迁移同口径）。

        老配置的 `provider_order` **不强制覆盖**（用户改过就留）：
        - 缺 `searxng` → 插到 `deepseek` 之后（无 deepseek 则链首），其余顺序保留；
        - 缺 `bing_html` / `baidu_html` → 补到链尾；
        - providers 缺条目 → 补 DEFAULT_CONFIG 默认值。
        幂等：重复执行链不再变化。
        """
        search = self.data.get("search")
        if not isinstance(search, dict):
            return
        order = search.get("provider_order")
        if isinstance(order, list):
            order = list(order)
            if "searxng" not in order:
                if "deepseek" in order:
                    order.insert(order.index("deepseek") + 1, "searxng")
                else:
                    order.insert(0, "searxng")
            for tag in ("bing_html", "baidu_html"):
                if tag not in order:
                    order.append(tag)
            search["provider_order"] = order
        providers = search.setdefault("providers", {})
        if isinstance(providers, dict):
            for name in ("searxng", "bing_html", "baidu_html"):
                if name not in providers:
                    providers[name] = dict(
                        DEFAULT_CONFIG["search"]["providers"][name])

    def _migrate_tts_online(self):
        """2026-12-11 在线 TTS 单端点 → 三供应商链（契约 §5d）。

        老配置的 `tts.online.base_url/api_key/model/voice/response_format` 迁入
        `providers.siliconflow.*`（目标缺键才补，用户在 providers 里改过的不动）；
        缺链/厂家骨架补 DEFAULT_CONFIG，不覆盖用户显式值。幂等。
        """
        tts = self.data.get("tts")
        if not isinstance(tts, dict):
            return
        online = tts.setdefault("online", {})
        if not isinstance(online, dict):
            return
        providers = online.setdefault("providers", {})
        if not isinstance(providers, dict):
            providers = online["providers"] = {}
        sf = providers.setdefault("siliconflow", {})
        legacy_map = {"base_url": "base_url", "api_key": "api_key", "model": "model",
                      "voice": "voice", "response_format": "response_format"}
        for old, new in legacy_map.items():
            if old in online and (new not in sf or not str(sf[new]).strip()):
                sf[new] = online[old]
        default_online = DEFAULT_CONFIG["tts"]["online"]
        if "chain" not in online:
            online["chain"] = list(default_online["chain"])
        for vendor, conf in default_online["providers"].items():
            providers.setdefault(vendor, dict(conf))

    def _migrate_invite_games(self):
        """批2（2026-10-01）invite_games 补 pachinko（G5 遗漏，她约不出弹珠台）：
        同 _migrate_search_ddgs 口径——_deep_merge 对列表整体替换，老配置存了
        旧出厂邀约清单会压过新默认。恰为历史出厂链（用户未自行裁剪的特征）
        时改写为当前默认链；用户自定义清单一律不动。"""
        pro = self.data.get("proactive")
        if not isinstance(pro, dict):
            return
        legacy_chains = [
            ["blackjack", "cardbattle", "match3"],
            ["blackjack", "cardbattle", "match3", "fishing"],
            ["blackjack", "cardbattle", "match3", "pachinko", "fishing"],  # G7 前出厂
        ]
        if pro.get("invite_games") in legacy_chains:
            pro["invite_games"] = list(DEFAULT_CONFIG["proactive"]["invite_games"])

    def _migrate_memory_curator(self):
        """批3（2026-10-01）memory.curator 字符串 → {mode, blocking} dict：
        旧出厂把 curator 存成字符串 "always"/"off"，_deep_merge 对非 dict 直接
        整体替换，会把新默认 dict 压掉、get("memory.curator.blocking") 拿不到值。
        恰为历史出厂两个字面量时洗成新形态（mode 原值保留）；其他自定义串一律
        不动（memory.manager._curator_mode 兼容读兜底）。"""
        mem = self.data.get("memory")
        if not isinstance(mem, dict):
            return
        legacy = mem.get("curator")
        if isinstance(legacy, str) and legacy in ("always", "off"):
            # 默认形态打底（含 blocking/timeout_s 等新键），mode 保留旧值
            mem["curator"] = {**DEFAULT_CONFIG["memory"]["curator"], "mode": legacy}

    def _migrate_legacy_proxy(self):
        """2026-10-11 单代理键 → 三槽位键：老版本 network.api_via_system_proxy
        （从未进 DEFAULT，只能手改文件开）为 True 时，把三个新槽位键全置 True
        （与老语义"全部走代理"一致）并删除老键；False/缺席只做删除清理。
        新键已由用户显式置 True 的保持不动（OR 口径，不吞用户选择）。"""
        net = self.data.get("network")
        if not isinstance(net, dict):
            return
        legacy = net.pop("api_via_system_proxy", None)
        if legacy:
            for k in ("chat_via_proxy", "memory_via_proxy", "embedding_via_proxy"):
                if not net.get(k):
                    net[k] = True

    def _migrate_fishing_feel(self):
        """R2（2026-10-16）钓鱼手感出厂值换挡：老配置物化会把当时出厂值烤进
        config.json，_deep_merge 下新出厂形同虚设——R1（10-07）窗宽 750→1100
        就因 live 配置钉着 750 从未对用户生效（形状合法的键才压过出厂；reel 节
        反因旧标量 progress_per_s 形状不合被 setup 整键拒收而幸免，窗/容差却是
        真钉死）。恰为历史出厂链（窗 750/1100、容差 80、持闸 0.90/1.20、原始/
        R1 时长界、标量速率）时洗成当前出厂；用户自行改过的值一律不动（与
        _migrate_invite_games 同口径）。值源=DEFAULT_CONFIG（与 games/fishing.py
        出厂常量逐位锁在 test_fishing t_config_lock）。"""
        fishing = self.data.get("game", {}).get("fishing")
        if not isinstance(fishing, dict):
            return
        default_fish = DEFAULT_CONFIG["game"]["fishing"]
        if fishing.get("strike_window_ms") in (750, 1100):
            fishing["strike_window_ms"] = default_fish["strike_window_ms"]
        if fishing.get("strike_tolerance_ms") == 80:
            fishing["strike_tolerance_ms"] = default_fish["strike_tolerance_ms"]
        reel = fishing.get("reel")
        if not isinstance(reel, dict):
            return
        default_reel = default_fish["reel"]
        if reel.get("snap_hold_s") == 0.90:
            reel["snap_hold_s"] = default_reel["snap_hold_s"]
        if reel.get("slack_hold_s") == 1.20:
            reel["slack_hold_s"] = default_reel["slack_hold_s"]
        bounds = reel.get("duration_bounds_ms")
        legacy_bounds = (
            {"S": [2000, 10000], "M": [2500, 12000],
             "L": [3000, 15000], "XL": [4000, 20000]},      # 原始出厂
            {"S": [2000, 20000], "M": [2500, 24000],
             "L": [3000, 30000], "XL": [4000, 40000]},      # R1 上界×2
        )
        if isinstance(bounds, dict) and bounds in legacy_bounds:
            reel["duration_bounds_ms"] = copy.deepcopy(
                default_reel["duration_bounds_ms"])
        pp = reel.get("progress_per_s")
        if isinstance(pp, (int, float)) and not isinstance(pp, bool):
            # 旧口径标量：历史出厂 0.22 → 新出厂逐档表；用户自调值按同速展开
            # （旧语义=全档同一速率，保意图；标量在新口径下本就被形状校验拒收）
            if float(pp) == 0.22:
                reel["progress_per_s"] = copy.deepcopy(
                    default_reel["progress_per_s"])
            else:
                reel["progress_per_s"] = {t: float(pp)
                                          for t in default_reel["progress_per_s"]}

    def _warn_unknown_keys(self, loaded: dict) -> None:
        """N24（2026-10-06）：官方口径就是让用户手改 config.json，而 _deep_merge
        对 override 不做已知键校验、get() 对不存在路径静默回 default——打错顶层键
        （如 emotion.judge 手滑成 emtion.judge）静默失效零提示。加载合并时对
        DEFAULT_CONFIG 之外的顶层键 warning 列出（不拒收不删除，兼容旧配置残留；
        只查顶层：二级及以下误写形态太多，逐键校验维护成本大于收益）。"""
        if not isinstance(loaded, dict):
            return
        unknown = [k for k in loaded if k not in DEFAULT_CONFIG]
        if unknown:
            logger.warning(
                "Config 存在未知顶层键 %s：可能是拼写错误，该键不会生效"
                "（不拒收不删除，已知键清单见 config.py DEFAULT_CONFIG）",
                unknown)

    def _deep_merge(self, base, override):
        for key, value in override.items():
            if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                self._deep_merge(base[key], value)
            else:
                base[key] = value

    def get(self, key_path: str, default=None):
        keys = key_path.split(".")
        value = self.data
        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
            else:
                return default
        return value if value is not None else default

    def update(self, new_data: dict):
        self._deep_merge(self.data, new_data)

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        # 可回退的滚动保存：坏文件 → prev → 内置默认。
        # 备份失败（文件被占用/杀软扫描/权限）不阻断保存本身。
        try:
            if os.path.exists(self.path):
                import shutil
                shutil.copyfile(self.path, self.path + ".prev")
        except OSError as e:
            logger.warning("Config backup failed (keep saving): %s", e)
        # api_key 加密落盘（DPAPI）；self.data 保持明文不动，只加密序列化副本
        to_write = copy.deepcopy(self.data)
        _transform_api_keys(to_write, lambda v:
                            _dpapi_protect(v) if not _is_stored_secret(v) else v)
        # 原子写：先落 .tmp（flush+fsync）再同卷替换，写一半进程死/断电也不会截断主文件
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(to_write, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)  # 同卷原子替换，Windows 可用

    @property
    def chat_model_config(self):
        return self.data.get("models", {}).get("chat", {})

    @property
    def memory_model_config(self):
        return self.data.get("models", {}).get("memory", {})

    @property
    def embedding_config(self):
        return self.data.get("models", {}).get("embedding", {})

    @property
    def failover_config(self):
        return self.data.get("failover", {})