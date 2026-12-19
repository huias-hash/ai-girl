"""极简 token 估算：中文按字符/1.5，英文按词。仅用于统计，不影响调用。"""
import re

# base64 data URL（用户图片 5MB 级）不进 token 估算：整段计数会虚高成百上千倍，
# 且多 MB 字符串 str+count 同步跑在事件循环上（2026-09-10 体检 P1）
_DATA_URL_RE = re.compile(r"data:[a-zA-Z0-9./+-]{2,40};base64,[A-Za-z0-9+/=]+")


def strip_data_urls(text: str) -> str:
    """把 base64 图片 data URL 摘成 [img] 占位（token 估算专用）。"""
    return _DATA_URL_RE.sub("[img]", text) if text else text


class TokenCounter:
    def strip_data_urls(self, text: str) -> str:
        return strip_data_urls(text)

    def count(self, text: str) -> int:
        if not text:
            return 0
        text = strip_data_urls(text)
        cjk = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
        non_cjk = sum(1 for c in text if not ("\u4e00" <= c <= "\u9fff") and not c.isspace())
        return cjk + int(non_cjk / 4) + len(text.split())
