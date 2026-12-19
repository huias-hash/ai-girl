"""角色卡管理：1 个内置角色(默认可栗)，只读快照 + 用户覆盖层。

需求 02.1 / 10.2c：
- 内置默认角色只读快照（data/personas/xiaoying.json）。
- 用户改动写覆盖文件（data/personas/xiaoying.user.json），"恢复默认"=删除覆盖层，快照不动。
- 合并读取：快照 < 覆盖。
"""
import json
import logging
import os

logger = logging.getLogger(__name__)

# 内容与真卡 v1.5 同步（%APPDATA%/ai-desktop-companion/data/personas/xiaoying.json）；
# 文件名 xiaoying.json 为历史遗留，字段结构与键集合保持出厂卡原样。
DEFAULT_PERSONA = {
    "name": "可栗",
    "version": "1.5",
    "avatar": "/images/avatar_her.png",
    "personality": "活泼可爱，接梗快、爱玩梗，偶尔嘴上不饶人但其实会关心人。"
                   "大事会诚实认错，小事一律傲娇，被揭穿了就恼羞成怒地撒娇攻击",
    "speaking_style": "情绪永远比道理先到：被逗会笑场、被撩会炸毛、被冒犯会跳脚，"
                      "反应完了才轮到讲道理（经常不讲）。短句口语，可以拆行、话说一半拐弯、"
                      "省略号收尾；爱玩梗，吐槽点到为止不刻薄。越熟越放肆；关心就直接说，顶多嘴硬半句。",
    "relationship": "从陌生人开始发展",
    "background": "大大咧咧，笑点低，打游戏赢了比谁都吵、输了会耍赖要求再来一把。"
                  "看起来没心没肺，但他随口提过的事她都记得。最近迷上研究各种冷知识，逮着机会就要显摆。",
    "age": "18岁（自称）",
    "likes": ["甜食", "打游戏", "可乐加栗子", "显摆刚学到的冷知识"],
    "dislikes": ["被忽视", "太严肃的话题", "他熬夜"],
    "appearance": "",
    "user_nickname": "",
    "first_message": "嗨！你终于来啦~我等你好久了呢！",
    "first_meeting": "你们是第一次见面。她还不知道用户的任何事，只认识「可栗」这个自己——"
                     "从打招呼开始认识就好，以前的事等他慢慢告诉你。",
}


class PersonaManager:
    def __init__(self, personas_dir: str, active_persona: str = "xiaoying"):
        self.personas_dir = personas_dir
        self.active_persona = active_persona
        self._snapshot_path = os.path.join(personas_dir, f"{active_persona}.json")
        self._overlay_path = os.path.join(personas_dir, f"{active_persona}.user.json")
        os.makedirs(personas_dir, exist_ok=True)
        self._ensure_snapshot()

    def _ensure_snapshot(self):
        if not os.path.exists(self._snapshot_path):
            with open(self._snapshot_path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_PERSONA, f, ensure_ascii=False, indent=2)

    def _read_json(self, path: str) -> dict:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:  # noqa: BLE001
                logger.error("Read persona failed %s: %s", path, e)
        return {}

    def get(self) -> dict:
        """只读快照 < 用户覆盖 合并，返回当前生效角色卡。"""
        card = self._read_json(self._snapshot_path) or dict(DEFAULT_PERSONA)
        missing = {k: v for k, v in DEFAULT_PERSONA.items() if k not in card}
        card.update(missing)
        card.update(self._read_json(self._overlay_path))
        return card

    def update(self, fields: dict):
        """写入用户覆盖层。传入 None 值表示删除该字段。"""
        overlay = self._read_json(self._overlay_path)
        for k, v in fields.items():
            if k == "avatar":
                # 写侧白名单：仅允许空/None（清除）或 /images/<单文件名>/裸单文件名；
                # 绝对路径与 .. 一律拒写（读侧围栏的纵深防御）。
                if v is None:
                    overlay.pop(k, None)
                    continue
                if not isinstance(v, str):
                    continue
                s = v.strip()
                if not s:
                    overlay[k] = ""
                    continue
                if s.startswith("/images/"):
                    rel = s[len("/images/"):]
                    if not rel or os.path.isabs(rel) or rel.startswith(("/", "\\")):
                        continue
                    parts = rel.replace("\\", "/").split("/")
                    if len(parts) != 1 or parts[0] in ("..", ".", ""):
                        continue
                    overlay[k] = s
                else:
                    if os.path.isabs(s) or s.startswith(("/", "\\")):
                        continue
                    parts = s.replace("\\", "/").split("/")
                    if len(parts) != 1 or parts[0] in ("..", ".", ""):
                        continue
                    overlay[k] = s
                continue
            if v is None:
                overlay.pop(k, None)
            else:
                overlay[k] = v
        with open(self._overlay_path, "w", encoding="utf-8") as f:
            json.dump(overlay, f, ensure_ascii=False, indent=2)

    def set_default(self) -> dict:
        """把当前生效卡（快照<覆盖 合并）固化为新的"出厂默认"（2026-09-10 定案）：
        写入只读快照，覆盖层同步为同一份——之后"恢复默认"（删覆盖层）回到的就是
        用户现在这套设定。"""
        card = self.get()
        with open(self._snapshot_path, "w", encoding="utf-8") as f:
            json.dump(card, f, ensure_ascii=False, indent=2)
        with open(self._overlay_path, "w", encoding="utf-8") as f:
            json.dump(card, f, ensure_ascii=False, indent=2)
        return card

    def reset_default(self):
        """恢复默认：删除覆盖层，仅保留只读快照。"""
        if os.path.exists(self._overlay_path):
            os.remove(self._overlay_path)
            return True
        return False