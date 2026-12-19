"""安全基础设施包：数据库密钥与 SQLCipher 连接（2026-10-18 本地加密批）。

模块：
- db_crypto：data/db.key 的 DPAPI 包装、SQLCipher 连接工厂、明文库迁移、加密热备份。

约束：业务模块不得自行 sqlite3.connect；统一走 core.db_writer（内部用本包）。
"""
