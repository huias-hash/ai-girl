# ai-girl · 本地桌面 AI 伴侣

一个完全跑在自己电脑上的桌面 AI 伴侣：聊天、长期记忆、日记、说说、语音消息与小游戏，数据都保存在本地。

> 个人自用项目，仅供学习交流。使用前请阅读 [DISCLAIMER.md](DISCLAIMER.md)（合规与免责声明）；安全边界见 [SECURITY.md](SECURITY.md)；第三方素材与开源组件署名见 [CREDITS.md](CREDITS.md)。

## 特性

- **聊天**：流式回复、多模态图片、表情包（按需检索，不把整本表情库塞进提示词）、按需工具调用（联网搜索 / 翻旧账 / 记忆 / 日记等）
- **语音**：录音转文字（自选 ASR 引擎，Key 来源可视）、她的语音消息（IndexTTS 2.5 本地或云端 TTS）
- **长期记忆**：关键词 + 向量混合检索、批量记忆抽取、记忆管理面板
- **日常沉淀**：日记、说说、事件总结、情绪五维、亲密度与关系发展
- **角色与主动性**：可编辑角色卡、世界书、可配置的主动对话
- **游戏大厅（Godot 4）**：与模型一起玩21 点、卡牌战斗、消除战斗、骰子对决、弹珠台、钓鱼（对决与独自垂钓），带金币经济、赛后闲聊与图鉴
- **多端**：Electron 桌面端 + 安卓壳（WebView 前端 + Godot 游戏 Activity），支持电脑手机数据同步

## 技术栈

| 层 | 技术 |
| --- | --- |
| 桌面端 | Electron + 原生 JS/CSS（无框架、无打包器；Alpine.js / marked / DOMPurify 本地 `vendor/` 引入） |
| 后端 | Python 3.10 + FastAPI + WebSocket，仅监听 `127.0.0.1:8765` |
| 存储 | SQLite + SQLCipher 整库加密；数据库密钥与敏感配置由 Windows DPAPI 包装 |
| 游戏 | Godot 4 导出 Web 壳（桌面端）/ 手机壳工程（`godot-mobile/`） |
| 安卓 | Kotlin + WebView + Godot AAR（`android/`） |
| 模型 | 使用者在设置页自行配置第三方 API：OpenAI 兼容端点 / DeepSeek / 智谱 GLM / Ollama 本地模型等 |

## 目录结构

```text
backend/             FastAPI 后端：对话流程、记忆、语音、工具、游戏服务与单测
electron/            Electron 桌面端：主进程、渲染层、预载与内置 Godot Web 壳
godot-shell-src/     桌面游戏壳 Godot 4 源工程（大厅 + 各游戏 + 素材）
godot-mobile/        安卓端 Godot 游戏壳工程
godot-match3-src/    消除战斗独立小工程（内嵌/调试用）
android/             安卓壳工程（Kotlin + Gradle）
tools/               构建、导出、布局提取与冒烟测试脚本
```

仓库不包含：内部设计文档与计划/验收报告、个人聊天记录与用户数据目录、API Key / 本地配置、本地构建产物；受许可限制不可再分发的付费增强素材同样不入库（详见 [CREDITS.md](CREDITS.md)）。

## 快速开始

环境要求：Windows 10/11（64 位）、Python 3.10+、Node.js 18+。仅重新导出 Godot 游戏壳或打包安卓时才需要 Godot 4.7。

```bat
git clone https://github.com/huias-hash/ai-girl.git
cd ai-girl
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd electron
npm install
cd ..
aigirl.bat
```

1. 首次启动后在「设置 → 连接 → 模型」填入你自己的 API Key；要用语音输入再去「设置 → 她 → 声音 → 语音识别」配置 ASR Key。
2. 所有数据默认保存在 `%APPDATA%\ai-desktop-companion\data`，密钥不会离开你的电脑。
3. 数据库使用 SQLCipher 加密，密钥在 `data\db.key`（DPAPI 包装）；**备份或迁移时请连同 `db.key` 一起备份**，丢失后数据不可恢复。
4. 遵守当地法律法规，理性使用。

## 隐私与安全

- 仓库与安装包中没有任何 API Key：`config.json`、`database.db`、`db.key`、日志与用户数据均被排除；发布前可运行 `python tools/check_no_secrets.py` 做自动扫描。
- 后端只监听回环地址，桌面端通过本机 WebSocket 通信；出站请求只发往你配置的模型 / 语音 / 搜索服务。
- DPAPI 只防换 Windows 用户、换机器或拷走文件；同一 Windows 用户下的其他程序仍可解密，与 QQ / 微信 PC 的本地保护同一水平。需要更强隔离请使用独立 Windows 账户或虚拟机。
- 托管模型 API 仍可看到你发送的 prompt 明文；如要厂商完全不可见，请使用本地模型。详见 [SECURITY.md](SECURITY.md)。

## 许可与署名

- 项目代码：[MIT](LICENSE) © 2026 [huias-hash](https://github.com/huias-hash)
- 使用与分发请同时阅读 [DISCLAIMER.md](DISCLAIMER.md)
- 第三方素材与开源组件署名：[CREDITS.md](CREDITS.md)（字体、音效、3D 模型、贴图、图标与前端库的作者及许可）
