"""联网搜索 · 网页阅读（需求 07 / S 详设）。

模块划分：
- providers.py BaseSearchProvider 注册式多源（DDG HTML / Bing API / SearXNG）+ 降级换源
- webreader.py Jina Reader 主通道 + 本地降级抽取 + 正文率/截断（§2.4）
- manager.py   SearchManager：触发判定（URL/关键词，0 AI）/ 缓存 / 限流 /
               失败链 / 摘要 / search_log 留痕

S 详设铁律：程序管确定性（去重/正文率/截断/缓存/限流），AI 管判断与措辞；
结果必须经聊天送达，失败也有可见回应（S4）；隐私总闸默认关（S5）。
"""
