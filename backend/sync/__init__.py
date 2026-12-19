"""P3 双向同步内核（2026-12-09）。

- ``merge.py``：字段级合并规则唯一集中处（max / 新者胜 / 同时 tie-break / stage 重算）。
- ``server.py``：manifest/pull/push 三端点的纯逻辑（不依赖 FastAPI，可直接单测）。
- ``client.py``：推拉编排 + 时钟差判定；HTTP 薄封装委托给 server 纯逻辑。

硬约束：跨端标识一律内容指纹，绝不用数据库自增 id；单段追加型指纹并集，
单行累计型按 merge.py 策略合并；transactions 只作历史展示，绝不回算余额。
"""
