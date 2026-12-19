"""世界书（02·2.4 / W 详设）：关键词 → 知识注入，独立模块（约束 1：PromptBuilder 只消费）。

实现 M-01~M-12：any/all/regex 匹配、大小写、常驻、概率、冷却、防递归、
selective 去重、排序（常驻条目恒在命中条目之前，组内 position→anchor→
priority→order；2026-10-01 前缀缓存批）、预算裁剪（整条丢弃，
priority 大者优先保留，min_reserve 保底 1 条）、MAX_HITS 防爆。

偏差（已回写 W 详设）：预算按字符近似（非 token）；大语料索引模式未做
（遍历语义一致，阈值留 config）；锚定只用于组内排序不拆尾段；trace 随
chat_done 到前端气泡展示。
"""
import json
import logging
import random
import re
import sqlite3
import time

logger = logging.getLogger(__name__)

_MAX_HITS = 30
_ANCH_ORDER = {"before_char": 0, "after_char": 1, "before_user": 2}


class WorldBookError(ValueError):
    """条目校验失败（保存/导入时拦截）。"""


class WorldBookManager:
    def __init__(self, config, writer, reader):
        self.cfg = config
        self.writer = writer
        self.reader = reader

    # ------------------------------------------------------------------
    # 匹配主流程（W 详设 §2.3）
    # ------------------------------------------------------------------
    def match(self, scan_text: str) -> tuple[str, list[dict]]:
        """返回 (注入文本, trace)。无命中 → ("", [])。"""
        rows = self.reader.query(
            "SELECT * FROM worldbook_entries WHERE enabled=1 AND is_deleted=0")
        now = time.time()
        budget = int(self.cfg.get("worldbook.budget_chars", 1500))
        injected: list[tuple[dict, dict]] = []      # (entry, matched) 按 sort 序
        trace: list[dict] = []
        protected = ""                              # M-06 递归保护文本
        matched_keys_so_far: set = set()            # M-07 selective 覆盖判定

        def _tr(entry, matched, injected_=True, reason=""):
            trace.append({"name": entry["name"], "matched": matched,
                          "injected": injected_, "reason": reason})

        for e in rows:
            if len(injected) >= _MAX_HITS:
                _tr(e, "", False, "max_hits")
                continue
            matched = []
            if e["constant"]:
                matched = ["constant"]               # M-08：不参与匹配恒注入
            else:
                if e["cooldown_sec"] and e["last_hit_at"] \
                        and now - e["last_hit_at"] < e["cooldown_sec"]:
                    continue                          # M-10 冷却
                matched = self._match_keys(e, scan_text)
                if not matched:
                    continue
                if e["probability"] < 1 and random.random() > e["probability"]:
                    _tr(e, matched, False, "skipped_prob")   # M-11
                    continue
            # M-07 selective：其关键词已被本次其他命中条目的关键词覆盖 → 跳过
            if e["selective"] and (set(self._keys(e)) & matched_keys_so_far):
                _tr(e, matched, False, "selective")
                continue
            # M-06 防递归：关键词命中点落在已注入内容里 → 跳过
            if e["exclude_recursion"] and protected and matched \
                    and any(k and k in protected for k in matched):
                _tr(e, matched, False, "recursion")
                continue
            injected.append((dict(e), matched))
            matched_keys_so_far.update(self._keys(e))
            if not e["constant"]:
                protected += e["content"] or ""
            _tr(e, matched)

        # M-09 同内容去重（保留排序在前者）
        seen_content, unique = set(), []
        for e, m in injected:
            if e["content"] in seen_content:
                continue
            seen_content.add(e["content"])
            unique.append((e, m))
        injected = unique

        # §2.4.2 排序 + 常驻优先（2026-10-01 前缀缓存批，统筹批准的范围扩展）：
        # 常驻条目恒在命中条目之前——常驻部分逐轮不变，先出才能保住 system
        # 前缀缓存；组内仍按 position→anchor→priority→order。
        injected.sort(key=lambda em: (not em[0]["constant"],
                                      em[0]["injection_position"],
                                      _ANCH_ORDER.get(em[0]["anchor"], 1),
                                      -em[0]["priority"], em[0]["injection_order"]))
        # §2.6.2 预算裁剪：先按 priority 保留，再回原序注入
        used, kept, dropped = 0, [], []
        for e, m in injected:
            cost = len(e["content"] or "")
            if used + cost <= budget or (kept == [] and
                                         bool(self.cfg.get("worldbook.min_reserve", True))):
                kept.append((e, m))
                used += cost
            else:
                dropped.append((e, m))
        by_name = {e["name"]: e for e, _ in kept}
        for e, m in dropped:
            for t in trace:
                if t["name"] == e["name"]:
                    t["injected"], t["reason"] = False, "quota"

        text = "\n".join(e["content"] for e, _ in kept if e["content"])
        # 命中统计（写走单写队列；constant 亦计）
        if kept:
            ids = [e["id"] for e, _ in kept]

            def _do(conn: sqlite3.Connection):
                conn.executemany(
                    "UPDATE worldbook_entries SET hit_count=hit_count+1, last_hit_at=? "
                    "WHERE id=?", [(now, i) for i in ids])
            try:
                self.writer.execute(_do)
            except Exception:  # noqa: BLE001
                logger.warning("worldbook hit stat failed")
        return text, trace

    def _keys(self, e) -> list[str]:
        try:
            return json.loads(e["keys_json"] or "[]")
        except (ValueError, TypeError):
            return []

    def _match_keys(self, e, scan_text: str) -> list[str]:
        mode = e["match_mode"]
        cs = bool(e["case_sensitive"])
        if mode == "regex":
            try:
                pattern = re.compile(e["regex_source"] or "",
                                     0 if cs else re.IGNORECASE)
            except re.error:
                logger.warning("worldbook bad regex id=%s disabled", e["id"])
                return []
            m = pattern.search(scan_text)
            return [f"regex:{e['regex_source']}"] if m else []
        text = scan_text if cs else scan_text.lower()
        keys = self._keys(e)
        if mode == "all":
            hit = [k for k in keys if (k if cs else k.lower()) in text]
            return hit if len(hit) == len(keys) and keys else []
        return [k for k in keys if k and (k if cs else k.lower()) in text]

    # ------------------------------------------------------------------
    # CRUD / 导入导出
    # ------------------------------------------------------------------
    def list_entries(self) -> list[dict]:
        return self.reader.query(
            "SELECT * FROM worldbook_entries WHERE is_deleted=0 "
            "ORDER BY enabled DESC, priority DESC, id")

    def save(self, data: dict) -> int:
        """新增/更新（§2.7 校验：必填、正则可编译、概率钳制、constant 豁免 keys）。"""
        name = (data.get("name") or "").strip()
        content = (data.get("content") or "").strip()
        if not name or not content:
            raise WorldBookError("名称和内容都是必填的")
        keys = [k.strip() for k in (data.get("keys") or []) if k.strip()]
        constant = bool(data.get("constant", 0))
        mode = data.get("match_mode") or "any"
        if mode not in ("any", "all", "regex"):
            raise WorldBookError("匹配模式不合法")
        if not keys and not constant and mode in ("any", "all"):
            raise WorldBookError("非正则/常驻条目至少要有一个关键词")
        regex_source = (data.get("regex_source") or "").strip() or None
        if mode == "regex":
            if not regex_source:
                raise WorldBookError("正则模式需要正则表达式")
            try:
                re.compile(regex_source)
            except re.error as e:
                raise WorldBookError(f"正则无法编译：{e}") from e
        try:
            probability = min(1.0, max(0.0, float(data.get("probability", 1))))
        except (TypeError, ValueError):
            probability = 1.0
        entry_id = data.get("id")

        def _do(conn: sqlite3.Connection):
            if entry_id:
                cur = conn.execute(
                    "UPDATE worldbook_entries SET name=?, content=?, keys_json=?, "
                    "match_mode=?, regex_source=?, constant=?, selective=?, enabled=?, "
                    "injection_position=?, anchor=?, priority=?, injection_order=?, "
                    "probability=?, cooldown_sec=?, scan_depth=?, case_sensitive=?, "
                    "exclude_recursion=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (name, content, json.dumps(keys, ensure_ascii=False), mode,
                     regex_source, int(constant), int(bool(data.get("selective", 0))),
                     int(bool(data.get("enabled", True))),
                     int(data.get("injection_position", 0)),
                     data.get("anchor") or "after_char",
                     int(data.get("priority", 0)), int(data.get("injection_order", 0)),
                     probability, int(data.get("cooldown_sec", 0)),
                     max(0, int(data.get("scan_depth", 5))),
                     int(bool(data.get("case_sensitive", 0))),
                     int(bool(data.get("exclude_recursion", 0))), entry_id))
                return entry_id
            cur = conn.execute(
                "INSERT INTO worldbook_entries (persona_id, name, content, keys_json, "
                "match_mode, regex_source, constant, selective, enabled, "
                "injection_position, anchor, priority, injection_order, probability, "
                "cooldown_sec, scan_depth, case_sensitive, exclude_recursion, source) "
                "VALUES ((SELECT active_persona_id FROM sessions WHERE is_active=1), "
                "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (name, content, json.dumps(keys, ensure_ascii=False), mode,
                 regex_source, int(constant), int(bool(data.get("selective", 0))),
                 int(bool(data.get("enabled", True))), int(data.get("injection_position", 0)),
                 data.get("anchor") or "after_char", int(data.get("priority", 0)),
                 int(data.get("injection_order", 0)), probability,
                 int(data.get("cooldown_sec", 0)), max(0, int(data.get("scan_depth", 5))),
                 int(bool(data.get("case_sensitive", 0))),
                 int(bool(data.get("exclude_recursion", 0))),
                 data.get("source") or "global"))
            return cur.lastrowid
        return self.writer.execute(_do)

    def delete(self, entry_id: int) -> bool:
        """软删除（铁律 15）：物理保留 is_deleted=1，注入与面板双端默认不可见。"""
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "UPDATE worldbook_entries SET is_deleted=1, "
                "enabled=0, updated_at=CURRENT_TIMESTAMP WHERE id=? AND is_deleted=0",
                (entry_id,))
            return cur.rowcount > 0
        return bool(self.writer.execute(_do))

    def import_st(self, json_text: str) -> dict:
        """ST Lorebook 导入（§1.7/§2.2 映射）。返回统计；损坏整体拒入。"""
        try:
            data = json.loads(json_text)
        except json.JSONDecodeError as e:
            raise WorldBookError(f"JSON 解析失败：{e}") from e
        entries = data.get("entries") if isinstance(data, dict) else None
        if entries is None and isinstance(data, dict):
            entries = ((data.get("data") or {}).get("character_book") or {}).get("entries")
        if entries is None and isinstance(data, list):
            entries = data
        if not isinstance(entries, dict) and not isinstance(entries, list):
            raise WorldBookError("没有找到 entries（支持 Lorebook / 角色卡内嵌）")
        items = entries.values() if isinstance(entries, dict) else entries
        batch = f"st_{int(time.time())}"
        ok = skipped = 0
        for raw in items:
            try:
                ext = raw.get("extensions") or {}
                keys = raw.get("keys") or ([raw["key"]] if raw.get("key") else [])
                position = int(raw.get("position", 0) or 0)
                self.save({
                    "name": (str(raw.get("comment") or "").strip()
                             or str(raw.get("content") or "").strip()[:12]
                             or f"条目{raw.get('uid', ok + 1)}")[:60],
                    "content": str(raw.get("content") or "")[:8000],
                    "keys": [str(k) for k in keys][:20],
                    "match_mode": "regex" if ext.get("regex") else "any",
                    "regex_source": ext.get("regex"),
                    "constant": raw.get("constant", 0),
                    "selective": raw.get("selective", 0),
                    "enabled": raw.get("enabled", 1),
                    "injection_position": 1 if position in (1, 2) else 0,
                    "priority": int(ext.get("depth", raw.get("insertion_order", 0)) or 0),
                    "probability": (float(ext.get("probability", 100)) / 100.0
                                    if ext.get("useProbability", True) else 1.0),
                    "cooldown_sec": 0,
                    "scan_depth": int(ext.get("scan_depth", 5) or 5),
                    "case_sensitive": raw.get("case_sensitive", 0),
                    "exclude_recursion": ext.get("exclude_recursion", 0),
                    "source": "imported_st",
                })
                # 修 source/import_batch（save 不收这两项之外的字段）
                self.writer.execute(lambda c, b=batch: c.execute(
                    "UPDATE worldbook_entries SET import_batch_id=? WHERE id="
                    "(SELECT MAX(id) FROM worldbook_entries)", (b,)))
                ok += 1
            except (WorldBookError, TypeError, ValueError):
                skipped += 1
        if ok == 0:
            raise WorldBookError("没有可导入的合法条目")
        return {"imported": ok, "skipped": skipped, "batch": batch}

    def export(self) -> str:
        rows = self.list_entries()
        entries = {}
        for i, r in enumerate(rows):
            entries[str(i)] = {
                "uid": i, "key": json.loads(r["keys_json"] or "[]"),
                "name": r["name"], "content": r["content"],
                "enabled": bool(r["enabled"]), "constant": bool(r["constant"]),
                "insertion_order": r["priority"], "position": r["injection_position"],
                "extensions": {"probability": int(r["probability"] * 100),
                               "useProbability": True,
                               "scan_depth": r["scan_depth"],
                               "exclude_recursion": bool(r["exclude_recursion"])},
            }
        return json.dumps({"entries": entries}, ensure_ascii=False, indent=2)
