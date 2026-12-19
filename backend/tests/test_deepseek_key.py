"""DeepSeek 搜索密钥四分支解析（契约 §2b，零出网）。

覆盖 key_slot.resolve_key：
 #1 手填 api_key 直接用，记「手填」
 #2 auto + models.chat 的 url host 是 api.deepseek.com → 复用，记 models.chat
 #3 auto 无 deepseek 槽 → 环境变量 DEEPSEEK_API_KEY，记「环境变量」
 #4 都没有 → 未配置（空串），调用方自报不可用
 #5 反向：models.chat 是 deepseek host 但 key 空；embedding 是 siliconflow host → 不串用
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from key_slot import DEEPSEEK_HOSTS, resolve_key  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


class FakeCfg:
    def __init__(self, data: dict):
        self.data = data

    def get(self, path: str, default=None):
        node = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def main() -> int:
    print("[#1 手填优先]")
    cfg1 = FakeCfg({"search": {"providers": {"deepseek": {"api_key": "sk-direct"}}},
                    "models": {"chat": {"url": "https://api.deepseek.com", "api_key": "sk-chat"}}})
    key, src = resolve_key(cfg1, cfg1.get("search.providers.deepseek"),
                           slot_hosts=DEEPSEEK_HOSTS, env_name="DEEPSEEK_API_KEY")
    check("key=sk-direct", key == "sk-direct", key)
    check("来源=手填", src == "手填", src)

    print("[#2 同 host 模型槽复用]")
    cfg2 = FakeCfg({"models": {"chat": {"url": "https://api.deepseek.com/v1",
                                        "api_key": "sk-chat-ds"}}})
    key, src = resolve_key(cfg2, {}, slot_hosts=DEEPSEEK_HOSTS, env_name="DEEPSEEK_API_KEY")
    check("key=sk-chat-ds", key == "sk-chat-ds", key)
    check("来源=models.chat", src == "models.chat", src)

    print("[#3 环境变量兜底]")
    os.environ["DEEPSEEK_API_KEY"] = "sk-env-ds"
    cfg3 = FakeCfg({"models": {"embedding": {"url": "https://api.siliconflow.cn/v1",
                                             "api_key": "sk-sf"}}})
    key, src = resolve_key(cfg3, {}, slot_hosts=DEEPSEEK_HOSTS, env_name="DEEPSEEK_API_KEY")
    check("key=sk-env-ds", key == "sk-env-ds", key)
    check("来源=环境变量", src == "环境变量", src)
    del os.environ["DEEPSEEK_API_KEY"]

    print("[#4 未配置]")
    cfg4 = FakeCfg({"models": {"embedding": {"url": "https://api.siliconflow.cn/v1",
                                             "api_key": "sk-sf"}}})
    key, src = resolve_key(cfg4, {}, slot_hosts=DEEPSEEK_HOSTS, env_name="DEEPSEEK_API_KEY")
    check("key=空", key == "", repr(key))
    check("来源=未配置", src == "未配置", src)

    print("[#5 不串用异厂商槽]")
    cfg5 = FakeCfg({"models": {"chat": {"url": "https://api.deepseek.com", "api_key": ""},
                                "embedding": {"url": "https://api.siliconflow.cn/v1",
                                              "api_key": "sk-sf-must-not-use"}}})
    key, src = resolve_key(cfg5, {}, slot_hosts=DEEPSEEK_HOSTS, env_name="DEEPSEEK_API_KEY")
    check("未复用 siliconflow key", key == "", repr(key))
    check("来源=未配置", src == "未配置", src)

    print(f"\nDeepSeek 密钥解析单测：{PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
