# -*- coding: utf-8 -*-
"""PromptStore：用户可编辑提示词文本的落盘层（2026-12-12 批A3 用户定案）。

设计口径：
- **不进 config.json**：正文是几百字的大字符串，塞进高级配置会把 `config.json`
  弄脏（也是脱敏/合并/备份逻辑的负担）。改放纯文本文件：
  `data/prompts/{system,tone,long_dialog}.md`。
- **文件即覆盖**：文件在且非空 → 用它；文件缺失 / 空 / 读失败 → 回落到
  `prompts_defaults` 的出厂常量（`read()` 返回空串，调用方回落）。
- **空文本 = 恢复默认**：`save(name, "")` 等价 `reset(name)`（删文件），
  避免"存了一个空文件把默认也遮掉"这种半坏状态。
- 读写都做名称白名单，不接受任意路径（防越权写出 data 目录）。
- 生效时机：下一轮 build 直接读文件，**不需要重启后端**。
"""
import os

from prompts_defaults import (DEFAULT_LONG_DIALOG_ANCHOR, SYSTEM_BODY,
                              THOUGHT_PROTOCOL)

# 可编辑项 → 文件名（白名单，顺序即设置页展示顺序）
PROMPT_FILES = {
    "system": "system.md",
    "tone": "tone.md",
    "long_dialog": "long_dialog.md",
}

# 出厂默认文本（tone 默认随预设走，这里留空表示"没有独立默认"）
DEFAULTS = {
    "system": SYSTEM_BODY,
    "tone": "",
    "long_dialog": DEFAULT_LONG_DIALOG_ANCHOR,
}

# 锁定段（只读展示，保存接口一律拒绝覆盖）
LOCKED_PROTOCOL = {
    "thought_protocol": THOUGHT_PROTOCOL,
    "jailbreak": "破限三段式（开头一对预确认 + system 收尾的身份锚定）",
}

MAX_CHARS = 20000   # 单段上限：够写一整页人格设定，又不至于把提示词撑爆


class PromptStore:
    MAX_CHARS = MAX_CHARS   # 供设置路由 / 面板显示上限

    def __init__(self, data_dir: str):
        self.dir = os.path.join(data_dir, "prompts")

    # ---- 路径 ----
    def _path(self, name: str) -> str | None:
        rel = PROMPT_FILES.get(name)
        if not rel:
            return None
        return os.path.join(self.dir, rel)

    # ---- 读 ----
    def read(self, name: str) -> str:
        """返回用户保存的文本；未保存 / 空 / 读失败 → 空串（调用方回落默认）。"""
        path = self._path(name)
        if not path:
            return ""
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def is_custom(self, name: str) -> bool:
        return bool(self.read(name))

    def effective(self, name: str) -> str:
        """生效文本 = 用户文本 or 出厂默认。"""
        return self.read(name) or DEFAULTS.get(name, "")

    # ---- 写 ----
    def save(self, name: str, text: str) -> bool:
        """保存覆盖文本；空文本 = 恢复默认（删文件）。名称非法返回 False。"""
        path = self._path(name)
        if not path:
            return False
        text = (text or "").strip()
        if len(text) > MAX_CHARS:
            return False
        try:
            if not text:
                return self.reset(name)
            os.makedirs(self.dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(text + "\n")
            os.replace(tmp, path)
            return True
        except OSError:
            return False

    def reset(self, name: str) -> bool:
        """恢复默认（删覆盖文件）；文件本来就不在也算成功（幂等）。"""
        path = self._path(name)
        if not path:
            return False
        try:
            if os.path.exists(path):
                os.remove(path)
            return True
        except OSError:
            return False

    # ---- 快照（设置页渲染 / WS 回包） ----
    def snapshot(self) -> dict:
        """三段现状 + 锁定段，设置页据此渲染 textarea / 只读区。"""
        items = {}
        for name in PROMPT_FILES:
            user = self.read(name)
            items[name] = {
                "text": user or DEFAULTS.get(name, ""),
                "default": DEFAULTS.get(name, ""),
                "is_custom": bool(user),
                "max_chars": MAX_CHARS,
            }
        return {"items": items, "locked": dict(LOCKED_PROTOCOL)}
