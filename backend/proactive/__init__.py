"""主动行为系统（需求 04 / A 详设）。

模块划分：
- dnd.py    免打扰三态状态机（is_dnd 唯一判断入口，PA-2）
- rules.py  周期输入快照 + 规则预候选层（0 AI，§2.2/§2.3）
- decider.py AI 决策层（便宜模型 JSON，失败静默，PA-6）
- sender.py 送达层（chat 聊天区 + push 主进程系统通知，notif_key 去重，PA-8）
- loop.py   ProactiveLoop 周期主循环（§2.1 伪代码落地）

调度偏差（已回写详设）：不引入 APScheduler，用 asyncio 后台任务实现周期——
单任务串行天然满足 max_instances=1，另加运行标志双保险。
"""
