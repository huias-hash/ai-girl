"""数据库加密：SQLCipher 整库 + DPAPI 包装随机密钥（需求 08/11，2026-10-18）。

职责：
- `data/db.key` 持久化随机 32 字节数据库密钥；Windows 下用 DPAPI（当前用户作用域，
  固定 entropy 做域分离）包装，落盘只有 `dpapi:<base64>`，内存中保持 bytes。
- 统一 SQLCipher 连接工厂：`PRAGMA key` 必须是连接后的第一条 SQL；WAL / busy_timeout
  / query_only 由本模块统一设置。
- 首次启动把旧的明文 `database.db`（以及 data/backups/ 下的明文热备份）迁移为密文，
  迁移前生成一份**已加密**的 pre-encrypt 备份；失败不动原库。
- 加密库热备份（SQLCipher backup API，已验证跨密钥会重加密）。

边界（与 QQ/微信 PC 同款）：
- DPAPI 只防“换 Windows 用户 / 换机器 / 把文件拷走 / 直接打开数据库”；
  同一 Windows 用户下运行的其他程序仍可调用 DPAPI 解出密钥（或读进程内存）。
- `db.key` 丢失 = 数据库不可恢复；`_pack_backup` 必须把 db.key 一起打进备份包。
- 非 Windows 无 DPAPI：默认抛 `DBKeyError`/`SecretProviderUnavailable`，拒绝落盘明文；
  仅显式 `AIGIRL_SECRET_PROVIDER=plain` 才退化 `plain:<base64>`（测试/开发，日志告警）。
"""
import base64
import json
import logging
import os
import shutil
import sqlite3
from datetime import datetime

logger = logging.getLogger(__name__)

KEY_FILENAME = "db.key"
KEY_BAK_FILENAME = "db.key.bak"
KEY_VERSION = 1
DB_KEY_BYTES = 32
_DPAPI_PREFIX = "dpapi:"
_PLAIN_PREFIX = "plain:"
# 固定 entropy：同一用户下别的程序即使知道 DPAPI 用法，也必须知道这串才能解；
# 这不是强隔离（同用户程序可反编译拿到），只是域分离，避免拿别的 DPAPI blob 直接复用。
_DPAPI_ENTROPY = b"ai-girl/db-key/v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class DBKeyError(RuntimeError):
    """密钥缺失/不匹配/DPAPI 失败——调用方应给出用户可读的恢复指引。"""


class DBDriverMissing(RuntimeError):
    """sqlcipher3 未安装。"""


# ---------------------------------------------------------------------------
# 秘密值包装：平台 provider 抽象（2026-12-09 安卓 P2 抽层）
# 桌面 DPAPI 的熵/描述/flags/异常文案与 2026-10-18 旧版一字不动；安卓接 Keystore；
# 桥不可用一律抛错，绝不静默落明文。
# ---------------------------------------------------------------------------
def _secret():
    from security.providers import (SecretError, SecretProviderUnavailable,
                                    select_provider)
    return select_provider("db_key"), SecretError, SecretProviderUnavailable


def _dpapi_protect(data: bytes) -> bytes:
    provider, SecretError_, Unavailable = _secret()
    if provider.name != "dpapi":
        raise DBKeyError("DPAPI 仅 Windows 可用")
    try:
        return provider.protect(data)
    except Unavailable as e:
        raise DBKeyError("DPAPI 仅 Windows 可用") from e
    except SecretError_ as e:
        raise DBKeyError("DPAPI 加密失败（CryptProtectData）") from e


def _dpapi_unprotect(data: bytes) -> bytes:
    provider, SecretError_, Unavailable = _secret()
    if provider.name != "dpapi":
        raise DBKeyError("DPAPI 仅 Windows 可用")
    try:
        return provider.unprotect(data)
    except Unavailable as e:
        raise DBKeyError("DPAPI 仅 Windows 可用") from e
    except SecretError_ as e:
        raise DBKeyError(
            "DPAPI 解密失败：db.key 可能来自另一台电脑/另一个 Windows 用户，"
            "或用户配置损坏。请从备份包恢复配套的 db.key。") from e


# ---------------------------------------------------------------------------
# 密钥文件
# ---------------------------------------------------------------------------
def _encode_key(key: bytes) -> dict:
    provider, SecretError_, Unavailable = _secret()
    if provider.name == "dpapi":
        blob = _dpapi_protect(key)
        return {"version": KEY_VERSION, "cipher": "dpapi",
                "key": _DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")}
    if provider.name == "plain":
        logger.warning("DPAPI unavailable (non-Windows): storing database key as plain base64; "
                       "this is for development only")
        return {"version": KEY_VERSION, "cipher": "plain",
                "key": _PLAIN_PREFIX + base64.b64encode(key).decode("ascii")}
    if provider.name == "android_keystore":
        # 桥不可用/包装失败 → 包成 DBKeyError 上抛，拒绝落盘明文密钥
        try:
            blob = provider.protect(key)
        except (Unavailable, SecretError_) as e:
            raise DBKeyError(f"Android Keystore 包装失败，拒绝落盘明文密钥: {e}") from e
        return {"version": KEY_VERSION, "cipher": "keystore",
                "key": provider.prefix + base64.b64encode(blob).decode("ascii")}
    raise DBKeyError(f"未知密钥提供方: {provider.name!r}")


def _decode_key(doc: dict) -> bytes:
    if not isinstance(doc, dict):
        raise DBKeyError("db.key 格式无效")
    cipher = str(doc.get("cipher") or "")
    value = str(doc.get("key") or "")
    if cipher == "dpapi":
        if not value.startswith(_DPAPI_PREFIX):
            raise DBKeyError("db.key 的 dpapi 密文格式无效")
        key = _dpapi_unprotect(base64.b64decode(value[len(_DPAPI_PREFIX):]))
    elif cipher == "plain":
        if not value.startswith(_PLAIN_PREFIX):
            raise DBKeyError("db.key 的 plain 密钥格式无效")
        key = base64.b64decode(value[len(_PLAIN_PREFIX):])
    elif cipher == "keystore":
        provider, SecretError_, Unavailable = _secret()
        if provider.name != "android_keystore":
            raise DBKeyError("db.key 是 Android Keystore 包装，当前平台无法解开")
        if not value.startswith(provider.prefix):
            raise DBKeyError("db.key 的 keystore 密文格式无效")
        try:
            key = provider.unprotect(base64.b64decode(value[len(provider.prefix):]))
        except Unavailable as e:
            raise DBKeyError(f"Android Keystore 不可用: {e}") from e
        except SecretError_ as e:
            raise DBKeyError("Android Keystore 解包失败：db.key 损坏或与本机密钥不匹配") from e
    else:
        raise DBKeyError(f"db.key 未知加密类型: {cipher!r}")
    if len(key) != DB_KEY_BYTES:
        raise DBKeyError(f"db.key 密钥长度异常: {len(key)}")
    return key


def _read_key_file(path: str) -> bytes:
    with open(path, "r", encoding="utf-8") as f:
        return _decode_key(json.load(f))


def read_key_file(path: str) -> bytes:
    """公开包装：读取并解密一个 db.key 文件（备份包还原时用于尝试旧密钥）。"""
    return _read_key_file(path)


def _atomic_write_json(path: str, doc: dict) -> None:
    tmp = path + ".tmp"
    data = json.dumps(doc, ensure_ascii=False, indent=2)
    # 0o600 在 Windows 上不生效；真正的保护是 DPAPI 密文本身。
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def key_path(data_dir: str) -> str:
    return os.path.join(data_dir, KEY_FILENAME)


def has_key_file(data_dir: str) -> bool:
    return (os.path.isfile(os.path.join(data_dir, KEY_FILENAME))
            or os.path.isfile(os.path.join(data_dir, KEY_BAK_FILENAME)))


def load_or_create_key(data_dir: str) -> bytes:
    """读取 db.key（主文件损坏时回退 db.key.bak）；不存在则生成并原子落盘。"""
    primary = os.path.join(data_dir, KEY_FILENAME)
    backup = os.path.join(data_dir, KEY_BAK_FILENAME)
    if os.path.isfile(primary):
        try:
            return _read_key_file(primary)
        except Exception as e:  # noqa: BLE001
            logger.error("db.key 读取失败，尝试 db.key.bak: %s", e)
            if not os.path.isfile(backup):
                raise
    if os.path.isfile(backup):
        try:
            key = _read_key_file(backup)
            logger.warning("已从 db.key.bak 恢复数据库密钥")
            _atomic_write_json(primary, _encode_key(key))
            return key
        except Exception as e:  # noqa: BLE001
            raise DBKeyError(f"db.key 与 db.key.bak 都无法解密: {e}") from e
    key = os.urandom(DB_KEY_BYTES)
    doc = _encode_key(key)
    _atomic_write_json(primary, doc)
    _atomic_write_json(backup, doc)
    provider_name = _secret()[0].name
    logger.info("已生成新的数据库密钥 %s（密钥包装，%s）", primary, provider_name)
    return key


# ---------------------------------------------------------------------------
# SQLCipher 连接
# ---------------------------------------------------------------------------
def _driver():
    try:
        import sqlcipher3.dbapi2 as _d  # noqa: PLC0415
    except ImportError as e:  # pragma: no cover - 依赖缺失时给用户可读报错
        raise DBDriverMissing(
            "缺少 sqlcipher3：请在后端 Python 环境执行 "
            "`pip install sqlcipher3==0.6.4`（Windows 有自带 SQLCipher 的 wheel）") from e
    return _d


def ensure_driver() -> None:
    """启动期快速失败：加密已开启但驱动缺失时，不要等写线程每 3 秒重试。"""
    _driver()


def connect(path: str, key: bytes | None, *, readonly: bool = False):
    """打开数据库。key=None 走普通 sqlite3（仅测试/禁用加密时）。"""
    if key is None:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        if readonly:
            conn.execute("PRAGMA query_only = ON")
        else:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        return conn
    driver = _driver()
    conn = driver.connect(path, check_same_thread=False)
    conn.row_factory = driver.Row
    # PRAGMA key 必须是第一条 SQL；此后任何读写都会触发密钥校验。
    conn.execute('PRAGMA key = "x\'%s\'"' % key.hex())
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception as e:  # noqa: BLE001
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        raise DBKeyError(
            "数据库密钥不匹配：database.db 不是用当前 db.key 加密的，"
            "或文件已损坏。请从备份包恢复配套的 db.key/database.db。") from e
    conn.execute("PRAGMA busy_timeout = 5000")
    if readonly:
        conn.execute("PRAGMA query_only = ON")
    else:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def is_plaintext(path: str) -> bool:
    """SQLite 明文库头是 'SQLite format 3\\0'；密文库头是随机 salt。"""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) < 16:
            return False
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _verify_encrypted(path: str, key: bytes) -> None:
    conn = connect(path, key, readonly=True)
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        n = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
    finally:
        conn.close()
    if ok != "ok":
        raise DBKeyError(f"加密库完整性校验失败: {ok}")
    if n <= 0:
        raise DBKeyError("加密库为空（迁移结果异常）")


def encrypt_plain_file(src_path: str, dst_path: str, key: bytes) -> None:
    """公开包装：明文 SQLite -> 加密 SQLite（sqlcipher_export）；不替换 src。"""
    _encrypt_plain_file(src_path, dst_path, key)


def _encrypt_plain_file(src_path: str, dst_path: str, key: bytes) -> None:
    """明文 SQLite -> 加密 SQLite（sqlcipher_export）；不替换 src。"""
    if os.path.exists(dst_path):
        os.remove(dst_path)
    src = _driver().connect(src_path)
    try:
        src.execute("ATTACH DATABASE ? AS encrypted KEY \"x'%s'\"" % key.hex(), (dst_path,))
        src.execute("SELECT sqlcipher_export('encrypted')")
        src.execute("DETACH DATABASE encrypted")
    finally:
        src.close()
    _verify_encrypted(dst_path, key)


def migrate_plaintext_if_needed(path: str, key: bytes | None, backup_dir: str) -> str:
    """把旧的明文主库原地加密。返回 'new' | 'plain' | 'already' | 'migrated'。

    迁移前先把“明文库”导出成一份**已加密**的 pre-encrypt 备份；失败不动原库。
    """
    if key is None:
        if os.path.isfile(path) and not is_plaintext(path):
            raise DBKeyError(
                "database.db 已加密，但当前以 AIGIRL_DB_ENCRYPT=0 启动；"
                "请恢复加密启动，或先用 db.key 备份/迁移后再关闭。")
        return "plain"
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return "new"
    if not is_plaintext(path):
        # 每次启动只做轻量密钥校验（connect 内的 sqlite_master 查询），
        # 不跑全库 integrity_check——大库启动时间不能被它拖住。
        conn = connect(path, key, readonly=True)
        conn.close()
        return "already"

    logger.warning("检测到明文 database.db，开始迁移为 SQLCipher 加密库（原库先加密备份）")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp = path + ".enc.tmp"
    pre = os.path.join(backup_dir, f"database_pre_encrypt_{stamp}.db")
    try:
        _encrypt_plain_file(path, tmp, key)
        # pre-encrypt 备份也必须是密文：直接复制刚导出的密文库
        shutil.copy2(tmp, pre)
        # 明文库的 WAL/SHM 属于旧库，替换前必须清掉，否则新库会读到旧页
        for suffix in ("-wal", "-shm"):
            old = path + suffix
            if os.path.exists(old):
                os.remove(old)
        os.replace(tmp, path)
        logger.info("数据库加密迁移完成（pre-encrypt 备份：%s）", pre)
        return "migrated"
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def migrate_backup_dir(backup_dir: str, key: bytes | None) -> int:
    """把 data/backups/ 下旧的明文热备份原地加密；返回迁移数量。"""
    if key is None or not os.path.isdir(backup_dir):
        return 0
    moved = 0
    for name in sorted(os.listdir(backup_dir)):
        if not name.startswith("database_") or not name.endswith(".db"):
            continue
        if name.startswith("database_pre_encrypt_"):
            continue
        p = os.path.join(backup_dir, name)
        if not is_plaintext(p):
            continue
        tmp = p + ".enc.tmp"
        try:
            _encrypt_plain_file(p, tmp, key)
            # 旧备份若带 WAL/SHM，替换后必须清掉，否则新密文库会读到旧页
            for suffix in ("-wal", "-shm"):
                old = p + suffix
                if os.path.exists(old):
                    os.remove(old)
            os.replace(tmp, p)
            moved += 1
        except Exception as e:  # noqa: BLE001
            logger.warning("旧热备份加密失败（保留原文件）：%s: %s", p, e)
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    if moved:
        logger.info("已把 %d 份旧明文热备份迁移为密文", moved)
    return moved


def backup_database(src_path: str, dst_path: str, key: bytes | None) -> None:
    """加密库热备份；SQLCipher backup API 会在目标库按目标密钥重新加密。"""
    src = connect(src_path, key, readonly=True)
    dst = connect(dst_path, key)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
