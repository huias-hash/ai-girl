"""LLM JSON 输出解析收敛（重构方案 2.5 / 体检 P2-3）。

主动决策（proactive/decider）与游戏台词/决策（games/commentary）此前各持一份
同法的宽松解析；本模块是唯一实现，修复阶梯 L0 的调优只改这里。
"""
import json


def parse_json_block(text: str) -> dict | None:
    """L0 宽松解析：截取首尾大括号之间的块 json.loads。

    非 dict / 解析失败 / 没有大括号 → None（调用方继续走修复阶梯 L1+）。
    """
    if not text:
        return None
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
