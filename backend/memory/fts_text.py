"""FTS5 索引文本构造（M-A，2026-12-06）。

SQLite 内没有 jieba，索引文本只能在 Python 侧算好写进 ``memories.search_text``
真实列（external-content FTS 表的列名必须与基表一致）。实测结论：

- ``tokenize='trigram'`` 对 2 字中文查询恒 0 命中（北京/猫/上班/喜欢/上海 均空），
  只有 ≥3 字才命中；中文记忆里 2 字词是主流，故 trigram 不作主路径。
- ``unicode61`` + jieba ``cut_for_search`` 空格连接：2 字词正常命中。
"""
import re

try:
    import jieba as _jieba
    _jieba.setLogLevel(60)  # 关掉首次加载的 build 前缀日志
except ImportError:  # noqa: BLE001
    _jieba = None


def _fallback_words(text: str):
    return (m.group(0) for m in re.finditer(r"[A-Za-z]{2,}|[\u4e00-\u9fff]+", text))


def index_text(content: str, keywords: str = "") -> str:
    """记忆内容 + 关键词 → FTS 索引词，空格连接（去重保序）。

    返回空串时该行不参与 FTS 命中（检索侧仍可被全表扫兜底捞到）。
    """
    parts: list[str] = []
    text = (content or "").strip()
    if text:
        words = _jieba.cut_for_search(text) if _jieba is not None else _fallback_words(text)
        for w in words:
            w = (w or "").strip()
            if w:
                parts.append(w)
    for k in str(keywords or "").split(","):
        k = k.strip()
        if k:
            parts.append(k)
    seen: set[str] = set()
    out: list[str] = []
    for w in parts:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return " ".join(out)
