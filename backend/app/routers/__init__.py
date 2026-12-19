"""WS 处理器路由包：按业务域拆分的 ws_message 注册模块（自 main.py 迁入）。

导入任一子模块即完成其处理器注册（副作用：写入 app.ws.HANDLERS），
注册入口与顺序由 backend/main.py 统一控制。
"""
