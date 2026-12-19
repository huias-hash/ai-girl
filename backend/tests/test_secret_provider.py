"""秘密值 provider 抽象单测（2026-12-09 安卓 P2 抽层）。

覆盖：
- provider 选择（平台路由 + 环境变量覆盖 + 域绑定）；
- 桌面 DPAPI 旧密文（`dpapi:` 前缀）原样解回；新密文前缀/回环/调用参数不变；
- 失败语义：坏密文抛明确异常，不退化为明文；安卓桥不可用抛 SecretProviderUnavailable；
- plain 路径默认禁用，仅显式开关可选；
- db.key 读回真实密钥一致，落盘不含原始 hex。

零出网零 LLM。桌面（Windows）跑真实 DPAPI；其他平台 dpapi 用例按 unavailable 跳过。
"""
import base64
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from security import db_crypto  # noqa: E402
from security.providers import (AndroidKeystoreProvider, DPAPIProvider,  # noqa: E402
                               PlainProvider, SecretProviderUnavailable,
                               select_provider)

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


def _restore_env():
    return os.environ.pop("AIGIRL_SECRET_PROVIDER", None)


def main():
    print("[secret-provider]")

    # 1. 平台路由：桌面两域都选 dpapi，前缀/域绑定正确
    cfg_p = select_provider("config")
    db_p = select_provider("db_key")
    check("桌面 config 域 → dpapi", isinstance(cfg_p, DPAPIProvider) and cfg_p.name == "dpapi")
    check("桌面 db_key 域 → dpapi", isinstance(db_p, DPAPIProvider) and db_p.name == "dpapi")
    check("dpapi 前缀保持 dpapi:", cfg_p.prefix == "dpapi:" and db_p.prefix == "dpapi:")
    check("config 域调用约定：entropy=None/描述 ai-girl api_key/flags=0",
          cfg_p._entropy is None and cfg_p._description == "ai-girl api_key"
          and cfg_p._flags == 0)
    check("db_key 域调用约定：熵 v1/描述 ai-girl db key/flags=0x1",
          db_p._entropy == b"ai-girl/db-key/v1"
          and db_p._description == "ai-girl db key"
          and db_p._flags == 0x1)

    # 2. 环境变量覆盖：plain 仅显式开关；dpapi/android_keystore 覆盖可选中
    old = _restore_env()
    try:
        os.environ["AIGIRL_SECRET_PROVIDER"] = "plain"
        check("显式 plain 覆盖 → PlainProvider",
              isinstance(select_provider("config"), PlainProvider))
        os.environ["AIGIRL_SECRET_PROVIDER"] = "dpapi"
        check("显式 dpapi 覆盖 → DPAPIProvider",
              isinstance(select_provider("db_key"), DPAPIProvider))
        os.environ["AIGIRL_SECRET_PROVIDER"] = "android_keystore"
        check("显式 android_keystore 覆盖 → AndroidKeystoreProvider",
              isinstance(select_provider("config"), AndroidKeystoreProvider))
    finally:
        if old is None:
            os.environ.pop("AIGIRL_SECRET_PROVIDER", None)
        else:
            os.environ["AIGIRL_SECRET_PROVIDER"] = old

    # 3. 域名校验
    try:
        select_provider("nope")
        check("未知 domain 抛 ValueError", False)
    except ValueError:
        check("未知 domain 抛 ValueError", True)

    # 4. 桌面 DPAPI 旧密文回环（旧机落盘的 dpapi: 串能原样解回）
    if isinstance(cfg_p, DPAPIProvider) and cfg_p.available():
        secret = "hello-旧密文-旧配置-中文🔑"
        blob = cfg_p.protect(secret.encode("utf-8"))
        wrapped = "dpapi:" + base64.b64encode(blob).decode("ascii")
        check("新写入密文带 dpapi: 前缀", wrapped.startswith("dpapi:"))
        check("旧密文（dpapi: 前缀）原样解回",
              cfg_p.unprotect(base64.b64decode(wrapped[len("dpapi:"):])).decode("utf-8")
              == secret)

        db_secret = os.urandom(32)
        db_blob = db_p.protect(db_secret)
        check("db.key 包装回环 32 字节一致", db_p.unprotect(db_blob) == db_secret)

        # 坏密文 → 明确异常，不退化为明文
        try:
            cfg_p.unprotect(b"not-a-valid-dpapi-blob")
            check("坏密文抛 SecretError/Unavailable", False)
        except (Exception,) as e:
            check("坏密文抛明确异常（非明文回退）",
                  e.__class__.__name__ in ("SecretError", "SecretProviderUnavailable"),
                  e.__class__.__name__)
    else:
        print("  · 非 Windows：dpapi 回环用例跳过（provider 不可用即拒绝）")

    # 5. 安卓 Keystore 桥不可用：抛 SecretProviderUnavailable，禁止明文
    ks = AndroidKeystoreProvider("ai-girl-dbkey")
    check("桌面/纯 CPython 上 Keystore 不可用", ks.available() is False)
    try:
        ks.protect(b"x")
        check("Keystore 桥不可用抛 Unavailable", False)
    except SecretProviderUnavailable:
        check("Keystore 桥不可用抛 Unavailable（不退明文）", True)
    except Exception as e:  # noqa: BLE001
        check("Keystore 桥不可用抛 Unavailable", False, e.__class__.__name__)
    try:
        ks.unprotect(b"x")
        check("Keystore 解包桥不可用抛 Unavailable", False)
    except SecretProviderUnavailable:
        check("Keystore 解包桥不可用抛 Unavailable（不退明文）", True)

    # 6. plain 提供方：显式开关下可回环；前缀 plain:；默认选择器不给出 plain
    check("默认选择器不是 plain", not isinstance(select_provider("config"), PlainProvider))
    plain = PlainProvider()
    check("plain 回环一致", plain.unprotect(plain.protect(b"abc")) == b"abc")
    check("plain 前缀 plain:", plain.prefix == "plain:" and plain.cipher == "plain")

    # 7. db.key 经 db_crypto 读回真实密钥一致，落盘不含原始 hex
    tmp = tempfile.mkdtemp(prefix="aigirl_provider_")
    try:
        key1 = db_crypto.load_or_create_key(tmp)
        key2 = db_crypto.load_or_create_key(tmp)
        check("db.key 两次读取一致", key1 == key2 and len(key1) == 32)
        doc = json.load(open(os.path.join(tmp, "db.key"), encoding="utf-8"))
        check("db.key 落盘 cipher 受支持",
              doc.get("cipher") in ("dpapi", "plain", "keystore"), str(doc.get("cipher")))
        on_disk = open(os.path.join(tmp, "db.key"), encoding="utf-8").read()
        check("db.key 落盘不含原始密钥 hex", key1.hex() not in on_disk)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n===== secret_provider: {PASS} passed, {FAIL} failed =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
