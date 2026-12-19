"""游戏系统：注册式可插拔游戏（需求 06 / G 详设）。

- rules.py：21点纯规则（牌堆/点数/庄家策略），无 IO，可独立单测。
- service.py：GameService——单例 Gate、状态机落库、幂等结算、崩溃恢复。
- commentary.py：她的话（聊天模型生成，失败回退台词池）。
新增游戏 = 新增一个 BaseGame 实现 + 在 service 注册，不改调度与前端路由。
"""
