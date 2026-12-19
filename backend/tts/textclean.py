"""TTS 朗读文本清洗：把落库后的 content 剥成可直接朗读的纯文本（契约 §1.2）。

对齐 `需求/归档/语音与同步_20261207/TTS接入设计_20261207.md` §2.2 / §8.1-1：删表情占位符、残留表情/收藏标记、
Markdown 符号、链接与裸 URL、代码块；保留正常标点与换行语义。本模块只做清洗，
长度截断在 manager 里做；结果幂等（再跑一次不变）。
"""
import re

# 行内表情/收藏标记（中英文冒号都要）：[表情:开心] / [表情：开心] / [收藏:…]
_MARKER_RE = re.compile(r"\[(?:表情|收藏)[：:][^\]]*\]")
# 她侧语音请求标记 [语音]；可带参数 [语音:{"emotion":"...","intensity":0.8}]
_VOICE_MARKER_RE = re.compile(r"\[语音\]")
_VOICE_SPEC_RE = re.compile(r"\[语音(?:[:：]([^\]]*))?\]")
# 表情占位符 [[stk:<file>]]（落库后给前端渲染用，朗读时整段删除）
_STK_RE = re.compile(r"\[\[stk:[^\]]*\]\]")
# 围栏代码块 ``` ... ```（整块删除，含代码语言标注行）
_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
# 图片 ![alt](url)：整段删除
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# 链接 [文字](url)：只留文字
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# 裸 URL（http/https；尾部标点不属于链接）
_URL_RE = re.compile(r"https?://[^\s)）\]】，。！？、；：“”‘’<>]+")
# 行首标题 #、引用 >、列表符 - / *
_LINE_PREFIX_RE = re.compile(r"^\s*(?:#{1,6}\s+|>\s+|[-*]\s+)", re.MULTILINE)
# 粗体/下划线强调标记
_BOLD_RE = re.compile(r"\*\*|__")
# 单星号/单下划线强调残留
_EMPHASIS_RE = re.compile(r"[*_]")
# 反引号（行内代码残留包裹符）
_BACKTICK_RE = re.compile(r"`+")
# 连续空白（含换行）折叠
_WS_RE = re.compile(r"\s+")
# 是否含可读字符（字母/数字/CJK）；纯符号/纯空白 → 空
_READABLE_RE = re.compile(r"[0-9A-Za-z一-鿿]")


def parse_voice_marker(text: str) -> tuple[str, bool]:
    """剥掉 [语音] 标记（任意位置、可多次），返回 (剩余文本, 是否请求语音)。

    剩余文本做基本收拾：连续空行压成一空行、行首尾空格清理；正文其它字符不动。
    """
    if not text:
        return "", False
    wanted = _VOICE_SPEC_RE.search(text) is not None
    out = _VOICE_SPEC_RE.sub("", text)
    lines = [ln.strip() for ln in out.splitlines()]
    cleaned: list[str] = []
    blank = False
    for ln in lines:
        if not ln:
            if not blank:
                cleaned.append("")
            blank = True
        else:
            cleaned.append(ln)
            blank = False
    return "\n".join(cleaned).strip(), wanted


def parse_voice_marker_spec(text: str) -> tuple[str, dict | None]:
    """解析 `[语音:{...}]` 降级标记，返回 (剩余文本, 参数 dict | None)。

    - 纯 `[语音]`：返回 (文本, None)——表示要语音，但无参数（走默认）；
    - `[语音:{"emotion":"温柔平静","intensity":0.8}]`：参数 JSON 解析成功 → dict；
    - 标记载体不是合法 JSON：视为没写参数（None），按纯标记/纯文字走；
    - 多个标记只取第一个参数，其余一并剥除。参数校验在 voice_message 校验器。
    """
    if not text:
        return "", None
    matches = list(_VOICE_SPEC_RE.finditer(text))
    if not matches:
        return text.strip(), None
    spec: dict | None = None
    for m in matches:
        raw = (m.group(1) or "").strip()
        if not raw:
            continue
        try:
            import json
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                spec = {k: v for k, v in parsed.items()
                        if k in ("voice", "emotion", "intensity", "speed")}
                break
        except ValueError:
            spec = None  # 载体不对：当没写参数
    out = _VOICE_SPEC_RE.sub("", text)
    lines = [ln.strip() for ln in out.splitlines()]
    cleaned: list[str] = []
    blank = False
    for ln in lines:
        if not ln:
            if not blank:
                cleaned.append("")
            blank = True
        else:
            cleaned.append(ln)
            blank = False
    return "\n".join(cleaned).strip(), spec


# 句末切分点（中文句号/问号/叹号/分号/逗号/换行），超长时优先在这些位置断
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;，,])")


def split_for_tts(text: str, max_chars: int) -> list[str]:
    """按 max_chars 切分合成文本：优先句末断，退而按字符硬切；每段 ≤ max_chars。

    注意：W-F 起校验器/合成链不再应用层切段（≤240 全文交引擎，分段由 IndexTTS
    内部完成）；本函数仅保留为独立分段工具，不参与默认合成路径。空文本返回 []。
    """
    cleaned = plain_text_for_tts(text or "")
    if not cleaned:
        return []
    if max_chars <= 0 or len(cleaned) <= max_chars:
        return [cleaned] if cleaned else []
    chunks: list[str] = []
    buf = ""
    for piece in _SENTENCE_SPLIT_RE.split(cleaned):
        if not piece:
            continue
        if len(buf) + len(piece) <= max_chars:
            buf += piece
        else:
            if buf:
                chunks.append(buf)
            while len(piece) > max_chars:
                chunks.append(piece[:max_chars])
                piece = piece[max_chars:]
            buf = piece
    if buf:
        chunks.append(buf)
    return [c for c in chunks if c.strip()]


def plain_text_for_tts(text: str) -> str:
    """返回可朗读纯文本；空/纯空白/纯符号返回 ""（调用方据此 skip，reason=empty）。"""
    if not text:
        return ""
    out = str(text)
    # 1) 代码块整块删除（先于一切行内处理，避免块内符号被当 Markdown 拆）
    out = _CODE_BLOCK_RE.sub(" ", out)
    # 2) 图片整段删；表情占位符整段删；残留表情/收藏标记整段删
    out = _IMAGE_RE.sub(" ", out)
    out = _STK_RE.sub(" ", out)
    out = _MARKER_RE.sub(" ", out)
    out = _VOICE_SPEC_RE.sub(" ", out)  # 残留 [语音]/[语音:{...}] 也剥掉，防止念出"语音"
    # 3) 链接留文字；裸 URL 删除
    out = _LINK_RE.sub(r"\1", out)
    out = _URL_RE.sub(" ", out)
    # 4) Markdown 强调/反引号/行首符号
    out = _BOLD_RE.sub("", out)
    out = _BACKTICK_RE.sub("", out)
    out = _EMPHASIS_RE.sub("", out)
    out = _LINE_PREFIX_RE.sub("", out)
    # 5) 空白折叠 + 去首尾（换行折叠成单个空格，口径稳定）
    out = _WS_RE.sub(" ", out).strip()
    # 6) 纯符号/纯空白 → 空
    if not _READABLE_RE.search(out):
        return ""
    return out
