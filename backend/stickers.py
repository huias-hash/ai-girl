"""表情库：她的表情包与 emoji 表（需求 01·1.7 / I2 详设 2026-09-08）。

模块化约束（模块仓储制）：stickers 表的 SQL 唯一处在本模块。
删除一律软删除（is_deleted=1，双端默认不可见——用户定案 2026-09-08，铁律 15）。
来源：user_upload（面板上传）/ user_sent（聊天图片收藏）/ search（她搜索收藏，二期）。
她的输出协议：回复里写 [表情:名字]，chat_pipeline 落库前解析（I2 §2.3）。
用户侧同款（2026-10-15 用户定案）：表情面板点选往光标处插 [表情:名字]，落库前用
`parse_user_markers` 解析——表情要能混在文字中间，不再只能当图片附件堆在头部。
同图去重（2026-10-12）：入库按文件 sha256 判重，同字节图只留一行活记录——
不同名/重复收藏不再重复入库，调用方拿回已存在行的 id（附实际名）。
三重漏斗（2026-10-14）：L1 sha256 精确 → L2 dHash（汉明距离≤阈值，抓复制/
下载/转格式/缩放）→ L3 pHash（dHash 灰区才算，确认裁剪/编辑变体）。
纯色图跳过视觉层（只认 sha），防误杀。阈值走 config stickers.dedup。
2026-12-17 识图提示（用户提案）：聊天带图先按同一套三重漏斗判断「这图是不是已经在
表情库里」，命中就在本轮提示里告诉模型「这图就是表情库里的【xx】」（附总使用次数
use_count 与最近 7 天次数），命中时不再下发收藏指令、也不接受 [收藏] 标记——从
源头避免模型重复收藏；落库层的三重漏斗去重仍是兜底，两层都不变。
2026-12-17 表情查询制（用户定案）：表情越来越多，不再把整套清单常驻提示词——
`search(query)` 供 search_stickers 工具按情绪/画面/意思查（空 query 列最常用），
`prompt_hint()` 只给用法 + 库存数量；不支持 function calling 的模型降级走
`prompt_hint(with_list=True)` 旧全量清单兜底。
"""
import hashlib
import logging
import os
import re
import shutil
import sqlite3

try:
    from PIL import Image as _PILImage
except ImportError:  # 缺 PIL 时视觉层整体退化为 sha 精确（ddgs 可选依赖同款口径）
    _PILImage = None

logger = logging.getLogger(__name__)

STICKER_MARK_RE = re.compile(r"\[表情[:：]\s*([^\[\]]{1,24}?)\s*\]")
_STICKER_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")

# 三重漏斗默认阈值（config stickers.dedup 可覆盖）：dHash 64 位指纹汉明距离
# ≤10 判同图（业界常用 5~10），10~16 灰区走 pHash 确认（≤8 判同图）
_DEF_DHASH_THRESHOLD = 10
_DEF_DHASH_GRAY = 16
_DEF_PHASH_THRESHOLD = 8
# 纯色图守卫：dHash 置位 <4（近乎全 0/全 1，如纯白/纯黑图）跳过视觉层——
# 不同纯色图的 dHash 必然撞车，只认 sha 精确，防误杀
_MIN_DHASH_POPCOUNT = 4


def _hamming(a_hex: str, b_hex: str) -> int:
    """两 64 位指纹 hex 的汉明距离。"""
    return bin(int(a_hex, 16) ^ int(b_hex, 16)).count("1")


# 表情查询同义词组（2026-12-17 查询制）：模型给的词落在组内任一词上时整组扩词，
# 例：搜「伤心」也能命中「委屈巴巴/装可怜/呜呜」。纯本地小表，按需增补。
_SEARCH_SYNONYMS = (
    ("开心", "高兴", "快乐", "笑", "哈哈", "喜悦", "兴奋"),
    ("难过", "伤心", "哭", "委屈", "可怜", "呜呜"),
    ("生气", "气鼓鼓", "愤怒", "炸毛", "不爽", "哼"),
    ("无语", "无奈", "汗", "尴尬", "翻白眼", "切", "鄙视"),
    ("打招呼", "你好", "嗨", "招手", "hello"),
    ("喜欢", "心动", "爱", "星星眼", "花痴", "最爱"),
    ("得意", "骄傲", "嚣张", "叉腰", "嘚瑟"),
    ("困", "睡觉", "晚安", "睡", "趴", "打哈欠"),
    ("好奇", "疑惑", "问号", "歪头", "探头", "想不通", "问你"),
    ("吃", "干饭", "馋", "流口水", "饿"),
    ("害怕", "发抖", "怕", "吓", "惊恐", "震惊", "吃惊"),
    ("害羞", "脸红", "不好意思", "羞涩", "羞"),
    ("钱", "美金", "红包", "富", "土豪"),
    ("跳舞", "舞", "摇摆", "蹦迪"),
    ("夸", "表扬", "厉害", "漂亮", "赞"),
    ("累", "瘫", "躺", "趴", "摆烂"),
    ("拜托", "求求", "求", "合十"),
    ("游戏", "开黑", "玩", "赢了", "再来一把"),
)


def _search_terms(q: str) -> list[str]:
    """查询词 → 匹配词列表（原词拆词 + 同义词组扩词）。"""
    terms = [t for t in re.split(r"[\s,，、;；/|]+", q) if t]
    expanded = list(terms)
    for group in _SEARCH_SYNONYMS:
        if any(g in q for g in group):
            for g in group:
                if g not in expanded:
                    expanded.append(g)
    return expanded


def _search_score(row, terms: list[str], q: str) -> int:
    """单条表情与查询的相关性打分（名字 > 描述；完全相等最优先）。"""
    name = (row["name"] or "").lower()
    desc = (row["description"] or "").lower()
    score = 0
    if q == name:
        score += 1000
    elif q and q in name:
        score += 400
    elif q and name and name in q and len(name) >= 2:
        score += 300
    if q and q in desc:
        score += 200
    for t in terms:
        if not t:
            continue
        # 短 ASCII 词（如 hi）不做名字子串匹配——'hi' 会误中 'bishi' 这类拼音名
        short_ascii = t.isascii() and len(t) < 3
        if t == name:
            score += 200
        elif not short_ascii and t in name:
            score += 80
        if t in desc:
            score += 40
    return score


def _normalize_image(img):
    """首帧 + 透明通道压白底，统一 RGB；失败返回 None。"""
    try:
        try:
            img.seek(0)  # 动图只看首帧
        except Exception:  # noqa: BLE001
            pass
        if img.mode in ("RGBA", "LA"):
            bg = _PILImage.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        return img
    except Exception:  # noqa: BLE001
        return None


def _hashes_of_image(img) -> tuple[str | None, str | None]:
    img = _normalize_image(img)
    if img is None:
        return None, None
    try:
        return dhash_hex(img), phash_hex(img)
    except Exception:  # noqa: BLE001
        return None, None


def _open_image(path: str):
    """首帧 + 透明通道压白底，返回 PIL 图；失败/缺 PIL 返回 None（退化 sha）。"""
    if _PILImage is None:
        return None
    try:
        return _normalize_image(_PILImage.open(path))
    except Exception:  # noqa: BLE001  坏图/不支持格式：视觉层跳过
        return None


def dhash_hex(img) -> str:
    """dHash：灰度缩 9×8，逐行比相邻像素 → 64 位 hex。"""
    g = img.convert("L").resize((9, 8), _PILImage.BILINEAR)
    px = list(g.getdata())
    bits = 0
    for y in range(8):
        row = y * 9
        for x in range(8):
            bits = (bits << 1) | (1 if px[row + x] > px[row + x + 1] else 0)
    return f"{bits:016x}"


def phash_hex(img) -> str:
    """pHash：灰度缩 32×32 → DCT → 左上 8×8 与中位数比较 → 64 位 hex。
    纯 Python DCT（只在 dHash 灰区跑一次，64 点可接受），不引 numpy。"""
    import math
    g = img.convert("L").resize((32, 32), _PILImage.BILINEAR)
    px = list(g.getdata())
    n, k = 32, 8
    cos_x = [[math.cos((2 * x + 1) * u * math.pi / (2 * n))
              for x in range(n)] for u in range(k)]
    cos_y = [[math.cos((2 * y + 1) * v * math.pi / (2 * n))
              for y in range(n)] for v in range(k)]
    coeffs = []
    for u in range(k):
        cu = 1.0 / math.sqrt(2) if u == 0 else 1.0
        for v in range(k):
            cv = 1.0 / math.sqrt(2) if v == 0 else 1.0
            s = 0.0
            for x in range(n):
                cx = cos_x[u][x]
                for y in range(n):
                    s += px[x * n + y] * cx * cos_y[v][y]
            coeffs.append(cu * cv * s)
    med = sorted(coeffs)[len(coeffs) // 2]
    bits = 0
    for c in coeffs:
        bits = (bits << 1) | (1 if c > med else 0)
    return f"{bits:016x}"


def visual_hashes_of_file(path: str) -> tuple[str | None, str | None]:
    """文件 → (dhash, phash)，算不出返回 (None, None)（调用方退化 sha）。"""
    img = _open_image(path)
    if img is None:
        return None, None
    return _hashes_of_image(img)


def visual_hashes_of_bytes(data: bytes) -> tuple[str | None, str | None]:
    """内存字节 → (dhash, phash)（上传入口：落盘前判重用）。"""
    if _PILImage is None:
        return None, None
    try:
        import io
        return _hashes_of_image(_PILImage.open(io.BytesIO(data)))
    except Exception:  # noqa: BLE001
        return None, None


class StickerLibrary:
    def __init__(self, writer, reader, stickers_dir, images_dir, config=None):
        self.writer = writer
        self.reader = reader
        self.dir = stickers_dir
        self.images_dir = images_dir
        # 三重漏斗阈值（config stickers.dedup；无 config/旧配置走默认）。
        # 2026-10-17 高级配置面板：构造不再快照阈值，只存 config 引用；
        # find_match 每次实时读取——面板改阈值即改即生效，无需重启后端。
        self._cfg = config

    def _dedup_thresholds(self) -> tuple:
        """实时读三重漏斗阈值（config stickers.dedup.*；无 config 走模块默认）。"""
        if self._cfg is None:
            return (_DEF_DHASH_THRESHOLD, _DEF_DHASH_GRAY, _DEF_PHASH_THRESHOLD)
        get = self._cfg.get
        return (int(get("stickers.dedup.dhash_threshold", _DEF_DHASH_THRESHOLD) or 0),
                int(get("stickers.dedup.dhash_gray", _DEF_DHASH_GRAY) or 0),
                int(get("stickers.dedup.phash_threshold", _DEF_PHASH_THRESHOLD) or 0))

    # ------------------------------------------------------------------
    # 一次性迁移：历史"目录即库"文件补录进表（settings 旗标幂等，I2 §2.1）
    # ------------------------------------------------------------------
    def ensure_imported(self):
        done = self.reader.query_one(
            "SELECT value FROM settings WHERE key='migration.stickers_imported'")
        if done:
            return

        def _do(conn: sqlite3.Connection):
            existing = {r["name"] for r in conn.execute("SELECT name FROM stickers")}
            added = 0
            try:
                files = sorted(os.listdir(self.dir))
            except OSError:
                files = []
            for f in files:
                stem, ext = os.path.splitext(f)
                if ext.lower() not in _STICKER_EXTS or stem in existing:
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO stickers (name, file, source) VALUES (?,?, 'user_upload')",
                    (stem, f"/images/stickers/{f}"))
                added += 1
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('migration.stickers_imported','1') "
                "ON CONFLICT(key) DO UPDATE SET value='1'")
            return added

        added = self.writer.execute(_do)
        if added:
            logger.info("Stickers: imported %d legacy files into library", added)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_items(self) -> list[dict]:
        """用户面板：软删不可见（铁律 15）。"""
        return self.reader.query(
            "SELECT id, name, file, description, source, emoji, use_count "
            "FROM stickers WHERE is_deleted=0 ORDER BY id DESC")

    def get_for_prompt(self, limit: int | None = None) -> list[dict]:
        """她的可用清单：全套露出，id 序恒定（批A 2026-09-23 定案）。

        旧版按天哈希轮换只露 12 张——她每轮只见小半库存，库"冷清"的成因之一。
        改为全套注入后清单内容与顺序恒定（除非库存增删），DeepSeek 前缀缓存
        比旧的按天轮换更稳（缓存友好铁律：稳定内容留稳定段；2026-09-10 体检
        定案继续有效：禁 RANDOM()/use_count 排序）。软删不可见（铁律 15）。
        """
        if limit is None:
            return self.reader.query(
                "SELECT name, description FROM stickers WHERE is_deleted=0 ORDER BY id")
        return self.reader.query(
            "SELECT name, description FROM stickers WHERE is_deleted=0 ORDER BY id LIMIT ?",
            (limit,))

    def count_visible(self) -> int:
        """当前可见（未软删）表情数量——查询制提示词只报数量，不列清单。"""
        try:
            row = self.reader.query_one(
                "SELECT COUNT(*) AS n FROM stickers WHERE is_deleted=0")
            return int(row["n"] or 0) if row else 0
        except Exception:  # noqa: BLE001  查库失败当空库，不炸主链
            return 0

    def prompt_hint(self, limit: int | None = None, with_list: bool = False) -> str:
        """她的表情提示（2026-12-17 用户定案：改查询制，不再常驻整套清单）。

        - 默认（工具模式，模型支持 function calling）：用法 + 库存数量，想甩图先调
          `search_stickers` 按情绪/画面/意思查名字，再写 [表情:名字]；表情越加越多
          也不会把提示词撑爆。
        - with_list=True（不支持工具调用的模型降级）：照旧全套列出（id 序恒定，
          前缀缓存友好；limit 可限条数）。
        """
        total = self.count_visible()
        if total <= 0:
            return ""
        tips = ("手头这些表情包都是你的，情绪上头的时候甩图就行——像真人一样，"
                "一次可以连甩 2~3 张（最多 3 张，超出的不会显示）：情绪到哪图到哪，"
                "开场先甩一张定调，话说到一半配一张，结尾再来一张也行，位置随你，"
                "每回都挤在末尾会显得刻意；不想发就不发，硬凑反而尬。")
        if with_list:
            rows = self.get_for_prompt(limit)
            if not rows:
                return ""
            lines = "\n".join(
                f"- {r['name']}｜{(r['description'] or '').strip()}" for r in rows)
            return (tips + "\n用法：回复里写 [表情:名字]，他那边会看到对应的图，标记写在哪图就出现在哪。"
                    + "\n可用表情：\n" + lines + "\nemoji 表情（🎉😮🥺 等）可以直接打字使用。")
        return (tips + "\n表情库里现在有 " + str(total) + " 张，不一一列出来——想甩图时直接调 "
                "search_stickers 工具按画面、情绪或意思查（比如「得意」「委屈」「打招呼」，"
                "不填关键词就看最常用的），从结果里挑名字，在回复里写 [表情:名字]，"
                "他那边会看到对应的图，标记写在哪图就出现在哪；一次最多 3 张。"
                "emoji 表情（🎉😮🥺 等）可以直接打字使用。")

    def search(self, query: str = "", limit: int = 8) -> list[dict]:
        """按情绪/画面/意思查表情（2026-12-17 查询制：search_stickers 工具后端）。

        纯本地同步快调用（零 LLM/零网络）：小写子串打分（名字 > 描述）+
        同义词扩词（如「伤心」扩到「委屈/哭」）；query 为空时按 use_count 降序
        列最常用的。只返回可见行，输出紧凑 {name, desc, used}；未命中返回 []。
        """
        try:
            lim = max(1, min(int(limit or 8), 15))
        except (TypeError, ValueError):
            lim = 8
        try:
            rows = self.reader.query(
                "SELECT id, name, description, use_count FROM stickers "
                "WHERE is_deleted=0 ORDER BY id ASC")
        except Exception:  # noqa: BLE001  旧库缺列/查库失败当无结果
            return []
        q = " ".join((query or "").strip().lower().split())
        if not q:
            ranked = sorted(
                rows, key=lambda r: (-int(r["use_count"] or 0), r["id"]))
        else:
            terms = _search_terms(q)
            scored = []
            for r in rows:
                score = _search_score(r, terms, q)
                if score > 0:
                    scored.append((score, r))
            scored.sort(key=lambda pair: (
                -pair[0], -int(pair[1]["use_count"] or 0), pair[1]["id"]))
            ranked = [r for _, r in scored]
        return [{
            "name": r["name"],
            "desc": (r["description"] or "").strip()[:80],
            "used": int(r["use_count"] or 0),
        } for r in ranked[:lim]]

    def find_by_hash(self, file_hash: str) -> dict | None:
        """同字节图的活记录（2026-10-12 同图去重）：有则返回 {id, name, file}，
        无则 None。软删行不算——删过的图重收视为用户想要回来，走正常入库。"""
        if not file_hash:
            return None
        try:
            return self.reader.query_one(
                "SELECT id, name, file FROM stickers "
                "WHERE is_deleted=0 AND file_hash=? ORDER BY id ASC LIMIT 1",
                (file_hash,))
        except Exception:  # noqa: BLE001  极旧库列未建时退化为"无命中"，不炸主流程
            return None

    def find_match(self, file_hash: str, dhash: str | None = None,
                   phash: str | None = None) -> dict | None:
        """三重漏斗判重（2026-10-14）：L1 sha 精确 → L2 dHash≤阈值 →
        L3 灰区 pHash 确认。命中返回 {id, name, layer, distance}，无则 None。
        纯色图（dhash 置位过少）跳过视觉层，只认 sha。
        阈值每次实时读 config（2026-10-17 高级配置面板：改 stickers.dedup.*
        即改即生效，构造不再快照）。"""
        if file_hash:
            hit = self.find_by_hash(file_hash)
            if hit is not None:
                return {"id": hit["id"], "name": hit["name"],
                        "layer": "sha256", "distance": 0}
        if not dhash or bin(int(dhash, 16)).count("1") < _MIN_DHASH_POPCOUNT \
                or bin(int(dhash, 16)).count("1") > 64 - _MIN_DHASH_POPCOUNT:
            return None
        try:
            rows = self.reader.query(
                "SELECT id, name, dhash, phash FROM stickers "
                "WHERE is_deleted=0 AND dhash<>'' AND dhash IS NOT NULL")
        except Exception:  # noqa: BLE001  极旧库列未建：退化 sha（L1 已查过）即无命中
            return None
        best, best_d = None, None
        for r in rows:
            try:
                d = _hamming(dhash, r["dhash"])
            except (ValueError, TypeError):
                continue
            if best_d is None or d < best_d:
                best, best_d = r, d
        if best is None:
            return None
        dh_t, dh_gray, ph_t = self._dedup_thresholds()
        if best_d <= dh_t:
            return {"id": best["id"], "name": best["name"],
                    "layer": "dhash", "distance": best_d}
        if best_d <= dh_gray and phash and best["phash"]:
            try:
                pd = _hamming(phash, best["phash"])
            except (ValueError, TypeError):
                return None
            if pd <= ph_t:
                return {"id": best["id"], "name": best["name"],
                        "layer": "phash", "distance": pd}
        return None

    # 最近使用次数的统计窗口（天）：与「总次数」use_count 一起随识图提示发给模型
    RECENT_USE_DAYS = 7

    def match_image(self, rel_path: str) -> dict | None:
        """2026-12-17：聊天图片（/images/<name>）是否已经是库里某张表情。

        判据与收藏同款三重漏斗（sha256 → dHash → 灰区 pHash），命中返回
        {id, name, file, use_count, recent_count, layer, distance}；
        无命中/图片缺失/坏图/旧库缺列一律 None（不炸聊天主链）。
        """
        try:
            base = os.path.basename(rel_path or "")
            if not base or os.path.splitext(base)[1].lower() not in _STICKER_EXTS:
                return None
            src = os.path.join(self.images_dir, base)
            if not os.path.isfile(src):
                return None
            with open(src, "rb") as f:
                file_hash = hashlib.sha256(f.read()).hexdigest()
            dh, ph = visual_hashes_of_file(src)
            match = self.find_match(file_hash, dh, ph)
            if match is None:
                return None
            row = self.reader.query_one(
                "SELECT id, name, file, use_count FROM stickers "
                "WHERE id=? AND is_deleted=0", (match["id"],))
            if row is None:
                return None
            return {"id": row["id"], "name": row["name"], "file": row["file"],
                    "use_count": int(row["use_count"] or 0),
                    "recent_count": self.recent_use_count(row["file"]),
                    "layer": match["layer"],
                    "distance": match.get("distance", 0)}
        except Exception:  # noqa: BLE001
            return None

    def recent_use_count(self, rel_file: str, days: int | None = None) -> int:
        """最近 N 天她在聊天里发这张表情的次数（默认 7 天）。

        与 use_count 同口径：只算她（role='assistant'）的消息行，同一回复里
        连甩两次只算 1 次（mark_used_async 按去重后的 id 各 +1）。数据源就是
        落库正文里的行内占位符 [[stk:<file>]]（parse_markers 产物），不新增表。
        """
        if not rel_file:
            return 0
        token = f"[[stk:{rel_file}]]"
        n_days = self.RECENT_USE_DAYS if days is None else int(days)
        try:
            row = self.reader.query_one(
                "SELECT COUNT(*) AS n FROM messages "
                "WHERE role='assistant' AND is_deleted=0 AND instr(content, ?) > 0 "
                "AND timestamp >= datetime('now', ?)",
                (token, f"-{n_days} days"))
            return int(row["n"] or 0) if row else 0
        except Exception:  # noqa: BLE001
            return 0

    def name_of(self, sid: int) -> str | None:
        """行 id → 实际名（去重后调用方拿回的名字可能与请求名不同）。"""
        row = self.reader.query_one("SELECT name FROM stickers WHERE id=?", (sid,))
        return row["name"] if row else None

    def backfill_visual_hashes(self) -> int:
        """存量行补 sha/dhash/phash（settings 旗标幂等，2026-10-14 三重漏斗）。
        用独立新旗标——旧 `migration.stickers_hash_backfilled` 可能已在用户库落戳，
        复用它会漏补视觉指纹。找不到文件的行保持空串（永不参与判重）。"""
        done = self.reader.query_one(
            "SELECT value FROM settings WHERE key='migration.stickers_visual_hash_backfilled'")
        if done:
            return 0

        def _do(conn: sqlite3.Connection):
            try:
                rows = conn.execute(
                    "SELECT id, file, file_hash, dhash FROM stickers").fetchall()
            except sqlite3.OperationalError:
                rows = []
            n = 0
            for r in rows:
                rel = r["file"] or ""
                if not rel.startswith("/images/stickers/"):
                    continue
                p = os.path.join(self.dir, os.path.basename(rel))
                if not os.path.isfile(p):
                    continue
                sets, args = [], []
                if not r["file_hash"]:
                    with open(p, "rb") as f:
                        sets.append("file_hash=?")
                        args.append(hashlib.sha256(f.read()).hexdigest())
                if not r["dhash"]:
                    dh, ph = visual_hashes_of_file(p)
                    if dh:
                        sets.append("dhash=?")
                        args.append(dh)
                    if ph:
                        sets.append("phash=?")
                        args.append(ph)
                if sets:
                    args.append(r["id"])
                    conn.execute(f"UPDATE stickers SET {', '.join(sets)} WHERE id=?", args)
                    n += 1
            conn.execute(
                "INSERT INTO settings (key, value) VALUES "
                "('migration.stickers_visual_hash_backfilled','1') "
                "ON CONFLICT(key) DO UPDATE SET value='1'")
            return n

        n = self.writer.execute(_do)
        if n:
            logger.info("Stickers: backfilled visual hashes for %d rows", n)
        return n

    def resolve(self, name: str) -> dict | None:
        """她的标记名 → {id, file, emoji}；精确 → LIKE 兜底；软删不可见。"""
        if not name:
            return None
        row = self.reader.query_one(
            "SELECT id, file, emoji FROM stickers WHERE is_deleted=0 AND name=?", (name,))
        if row is None:
            # LIKE 兜底按名字长度升序取最贴近的命中，避免短名误中长名表情
            row = self.reader.query_one(
                "SELECT id, file, emoji FROM stickers WHERE is_deleted=0 AND name LIKE ? "
                "ORDER BY LENGTH(name) ASC LIMIT 1",
                (f"%{name}%",))
        return row

    def parse_markers(self, text: str, max_stickers: int = 3):
        """实例便捷入口：解析她的 [表情:名字] 标记（I2 §2.3，见模块级函数）。"""
        return parse_sticker_markers(text, self.resolve, max_stickers)

    def parse_user_markers(self, text: str, max_stickers: int = 20) -> str:
        """用户正文里的行内表情标记 → 落库正文（2026-10-15 用户定案）。

        用户点表情面板往光标处插 [表情:名字]（表情要能像正常聊天软件那样混在
        文字中间），落库前在这里解析成行内占位符 [[stk:<file>]]——前端画成跟
        文字混排的小表情，与她的输出协议完全同款（单一事实来源在本模块）。

        - 名字解析沿用她的协议（精确 → LIKE 兜底，软删不可见）；
        - 未命中（库里没这个名字的表情）原样保留当文字，无害；
        - 上限 20：用户是"手写正文里的表情"，不是她会甩图刷屏，给足余量；
        - 不计入 use_count（那是她自己的使用统计）。
        """
        content, _, _ = parse_sticker_markers(text, self.resolve, max_stickers)
        return content

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------
    def add_file(self, name: str, rel_file: str, description: str = "",
                 source: str = "user_upload", file_hash: str = "",
                 dhash: str = "", phash: str = "") -> int:
        def _do(conn: sqlite3.Connection):
            cur = conn.execute(
                "INSERT INTO stickers (name, file, description, source, file_hash, dhash, phash) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET file=excluded.file, "
                "description=excluded.description, is_deleted=0, "
                "file_hash=CASE WHEN excluded.file_hash<>'' THEN excluded.file_hash "
                "ELSE stickers.file_hash END, "
                "dhash=CASE WHEN excluded.dhash<>'' THEN excluded.dhash "
                "ELSE stickers.dhash END, "
                "phash=CASE WHEN excluded.phash<>'' THEN excluded.phash "
                "ELSE stickers.phash END",
                (name, rel_file, description, source, file_hash, dhash, phash))
            return cur.lastrowid
        return self.writer.execute(_do)

    def soft_delete(self, sid: int) -> bool:
        def _do(conn: sqlite3.Connection):
            cur = conn.execute("UPDATE stickers SET is_deleted=1 WHERE id=?", (sid,))
            return cur.rowcount > 0
        return bool(self.writer.execute(_do))

    async def mark_used_async(self, ids: list[int]):
        """她使用过的表情计数 +1（async 通道，聊天热路径不阻塞）。"""
        marks = list(dict.fromkeys(ids or []))
        if not marks:
            return
        await self.writer.execute_async(lambda c: c.executemany(
            "UPDATE stickers SET use_count=use_count+1 WHERE id=?",
            [(i,) for i in marks]))

    def collect_from_images(self, rel_path: str, description: str = "") -> int:
        """聊天图片（/images/<name>）复制进表情库（user_sent，I2 §2.2）。"""
        base = os.path.basename(rel_path)
        stem = os.path.splitext(base)[0]
        return self.collect_named(rel_path, f"收图_{stem}"[:24], description)

    def hash_of_image(self, rel_path: str) -> str:
        """聊天图片（/images/<name>）的内容 sha256（判重用；不存在/格式错抛 ValueError）。"""
        base = os.path.basename(rel_path)
        src = os.path.join(self.images_dir, base)
        if not os.path.isfile(src):
            raise ValueError("图片不存在")
        if os.path.splitext(base)[1].lower() not in _STICKER_EXTS:
            raise ValueError("不支持的图片格式")
        with open(src, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def collect_named(self, rel_path: str, name: str, description: str = "",
                      source: str = "user_sent") -> int:
        """指名收图（D3a 她主动收藏：名字来自她的 [收藏:名字] 标记）。重名自动 _N。

        三重漏斗去重（2026-10-14）：L1 sha → L2 dHash → L3 灰区 pHash，同图
        只留一行活记录——命中已存在行时直接返回其 id（不复制文件不建新行），
        调用方用 name_of 取实际名回显。软删过的图不算命中（删了又收=想要回来，
        走正常入库）。
        """
        file_hash = self.hash_of_image(rel_path)
        base = os.path.basename(rel_path)
        src = os.path.join(self.images_dir, base)
        dh, ph = visual_hashes_of_file(src)
        match = self.find_match(file_hash, dh, ph)
        if match is not None:
            return match["id"]
        ext = os.path.splitext(base)[1]
        base_name = name[:24]
        final, i = base_name, 1
        while self.reader.query_one("SELECT id FROM stickers WHERE name=?", (final,)):
            final = f"{base_name}_{i}"
            i += 1
        dst_rel = f"/images/stickers/{final}{ext.lower()}"
        shutil.copy2(src, os.path.join(self.dir, final + ext.lower()))
        return self.add_file(final, dst_rel, description, source,
                             file_hash=file_hash, dhash=dh or "", phash=ph or "")


def parse_collect_marker(text: str):
    """她的 [收藏:名字] 标记解析（D3a 她主动收藏，I2 二期）。

    返回 (clean_text, name | None)：只认第一个标记并从文本剥离；
    名字净化为文件名安全字符（同 upload 规则），空名视为无标记。
    未命中/不带图场景原样返回，无害。
    """
    m = re.search(r"\[收藏[:：]\s*([^\][]{1,24})\]", text)
    if not m:
        return text, None
    name = re.sub(r'[\/:*?"<>|\s]', "_", m.group(1).strip()).strip("_")
    clean = (text[:m.start()] + text[m.end():]).strip()
    return clean, (name or None)


def parse_sticker_markers(text: str, resolver, max_stickers: int = 3):
    """她的 [表情:名字] 标记解析（I2 §2.3；2026-09-10 行内化改造）。

    返回 (content, paths, used)：
    - 图片条目：标记**原地替换为占位符** `[[stk:<file>]]`——前端把它渲染成
      跟文字混排的行内小表情；paths 恒为空（贴纸不再走 asset_ids 大图链）；
    - emoji 条目（预留）：标记替换为字符本身；
    - 未命中：原样保留（写错了当文字，无害）。
    硬截断（批A 2026-09-23）：超过 max_stickers 的命中**直接丢弃（取前 N）**，
    不再保留原标记——协议原文 `[表情:…]` 漏进聊天气泡比少一张图更伤，
    也与 emoji 超限丢弃的既有行为对齐。防刷屏默认上限 3。
    """
    used: list[int] = []
    emoji_used = 0
    sticker_used = 0

    def _sub(m: re.Match):
        nonlocal emoji_used, sticker_used
        name = m.group(1).strip()
        row = resolver(name)
        if row is None:
            return m.group(0)
        used.append(row["id"])
        if row.get("emoji"):
            if emoji_used < max_stickers:
                emoji_used += 1
                return row["emoji"]
            return ""
        if sticker_used < max_stickers:
            sticker_used += 1
            return f"[[stk:{row['file']}]]"
        return ""

    content = STICKER_MARK_RE.sub(_sub, text or "")
    content = re.sub(r"\n{3,}", "\n\n", content).strip()
    return content, [], used
