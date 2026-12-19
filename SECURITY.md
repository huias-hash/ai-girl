# 安全说明（SECURITY）

本项目是**本机自用**的桌面应用：后端只监听 `127.0.0.1`，数据只写本机数据目录。
下面是当前（2026-12-12）的安全边界，以及「Key 不进仓库、不进安装包」的自动校验口径。

## 1. 密钥存在哪里

| 内容 | 位置 | 保护 |
| --- | --- | --- |
| 模型 / 嵌入 / ASR / TTS 的 API Key | `%APPDATA%\ai-desktop-companion\data\config.json` | 敏感字段走 Windows **DPAPI**（当前 Windows 用户绑定）加密 |
| 数据库密钥 | `%APPDATA%\ai-desktop-companion\data\db.key` | DPAPI 包装 |
| 数据库本体 | `%APPDATA%\ai-desktop-companion\data\database.db` | SQLCipher 整库加密（用普通 sqlite3 打开会报 `file is not a database`） |
| 图片 / 导出 | 同上数据目录 | 明文 |

要点：

- **仓库、安装包（`electron/dist/*.exe`）、内置运行时（`electron/resources/`）都不含任何 Key 与用户数据**；
  源码里只有 `""` 空串默认值与环境变量名（如 `DEEPSEEK_API_KEY`）。
- DPAPI 只防「换 Windows 用户 / 换机器 / 把文件拷走」；**同一 Windows 用户下的其他程序仍可解密**，
  与 QQ / 微信 PC 的本地保护同一水平。要更强隔离请用独立 Windows 账户或虚拟机。
- `db.key` 丢失 = 数据不可恢复；备份 zip 必须同时包含 `db.key`。

## 2. 语音识别（ASR）的 Key 来源

`backend/asr.py` 的 `key_source()` 会把「这次识别用的是哪个 Key」明确归类，设置页「语音识别」面板直接显示：

- `own`：本页填的 `voice.asr.api_key`（自有 Key，优先）；
- `reuse_embedding`：**明示开关** `voice.asr.reuse_embedding_key` 打开时，运行时复用
  `models.embedding.api_key`（你本机的硅基 Key）——只在请求头里用，不上传、不随安装包分发；
- `reuse_chat`：DeepSeek 引擎且对话槽就是 DeepSeek 时复用该槽的 Key（同样是你自己的）；
- `env`：环境变量（如 `SILICONFLOW_API_KEY`）；
- `nokey`：都没有 → 明确报「未配置」并指路「设置 → 声音 → 语音识别」，**不会隐式借用**。

关掉 `reuse_embedding_key` 且没填自己的 Key，就是 `nokey`，不会再去蹭嵌入模型的 Key。
「检查配置」按钮（`asr_check`）只做本地解析：不联网、不产生任何调用费用。

## 3. 自动校验（发布前必跑）

```bash
python tools/check_no_secrets.py          # 仓库文本 + electron/dist、electron/resources
python tools/check_no_secrets.py --history # 额外扫 git log -p --all（只报告，不重写历史）
```

- 扫描模式：`sk-[A-Za-z0-9]{24,}`、`sk-proj-…`、`ghp_/gho_/…`、`github_pat_…`、`AKIA…`、`AIza…`、
  `xox[abp]-…`、`-----BEGIN … PRIVATE KEY-----`。测试用的 `sk-smoke-…` / `sk-embedding-test-…`
  这类带连字符的假 Key 不会被误报（真 Key 正文是连续 32~64 位字母数字）。
- 产物断言：`electron/dist`、`electron/resources` 里出现 `config.json`、`db.key`、`database.db` 即失败
  （内置运行时的 `Lib/` 内部同名示例文件除外）；`.exe` 会按二进制扫一遍 Key 模式。
- 已接进构建流程：`python tools/build_exe.py verify` 会先跑本检查，失败返回非 0（不再继续打运行时/出包）。
- 当前基线（2026-12-12 实测）：仓库 0 命中、产物 0 命中、`git log -p --all` 历史 0 命中。

## 4. 报告问题

个人项目，按「自用」标准维护；发现密钥泄漏类问题请直接提 issue（**不要在 issue 里贴真 Key**），
并立刻到对应服务商后台轮换该 Key。
