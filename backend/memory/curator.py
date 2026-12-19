"""Curator 编排 agent：两段式回复的第一段（每条消息都跑，常驻）。

职责（用户拍板的"agent 判断再塞提示词"）：
- 程序粗筛：规则/向量检索取 ~12 条记忆候选 + 最近几条过往摘要（零成本）
- curator 精选：便宜模型判断用户情绪（高兴/低落/吵架/回忆…），
  挑真正相关的记忆与事件摘要，并随机带 1~2 条情绪相同或相反的小事（真人式联想）
- 输出严格 JSON 且只认候选池内 id，防幻觉注入
- 超时(默认 20s，config 键 memory.curator.timeout_s)/失败/输出非法 → 抛
  CuratorError，调用方自动回退规则检索，回复永不阻塞
- 批3（2026-10-01）起默认非阻塞（memory.curator.blocking=False）：本模块的
  curate 由 memory.manager 的后台任务调用（结果写单槽缓存供下一轮注入，
  「记忆迟到一轮」用户批准），聊天主链不再内联等待；blocking=True 恢复内联
"""
import asyncio
import json
import logging
import random

logger = logging.getLogger(__name__)

CANDIDATE_LIMIT = 12      # 记忆候选池上限
DIGEST_LIMIT = 3          # 过往摘要候选上限
BOOKMARK_LIMIT = 3        # 收藏精选上限（curator 判断要不要给，最多给3条）
TIMEOUT = 20.0            # 超时兜底默认（2026-10-16 8→20）；调用方传 memory.curator.timeout_s

_VALID_TONES = {"happy", "sad", "angry", "nostalgic", "neutral", "excited", "worried"}

_PROMPT = (
    "你是对话记忆编排器。根据用户的最新消息，从候选中挑选应该让 AI 伴侣'想起来'的内容。\n"
    "规则：\n"
    "1. 判断用户情绪 tone：happy/sad/angry/nostalgic/neutral/excited/worried 之一\n"
    "2. 从 memories 里挑真正相关的（id 用候选给出的编号）；没有相关的就给空数组；"
    "游戏战绩类候选只有当用户消息与游戏相关时才挑\n"
    "3. 从 digests 里挑相关的过往日子；没有相关就空数组\n"
    "4. 额外随机挑 1~2 条与情绪相同或相反的小事放 aside（制造真人式联想；候选不足可空）\n"
    "5. 从 bookmarks 里只挑与用户消息相关的收藏（用户收藏=他觉得重要；她收藏=她觉得重要）；没有就空数组\n"
    "6. 只输出 JSON，格式："
    '{"tone":"...","memories":[id,...],"digests":[id,...],"aside":[id,...],'
    '"bookmarks":[id,...]}，不要其他文字'
)


class CuratorError(Exception):
    """curator 失败（超时/非法输出/模型缺失），调用方据此回退规则检索。"""


async def curate(model_getter, user_msg: str,
                 memory_candidates: list[dict], digest_candidates: list[dict],
                 bookmark_candidates: list[dict] | None = None,
                 timeout: float | None = None) -> dict:
    """运行 curator。返回 {"tone", "memories", "digests", "aside", "bookmarks"}
    （均为候选的原始 dict 列表）。

    timeout 缺省用模块 TIMEOUT（调用方一般传 memory.curator.timeout_s）。
    任一失败抛 CuratorError；绝不返回候选池之外的内容。
    """
    model = model_getter() if model_getter else None
    if model is None:
        raise CuratorError("no model")
    bookmark_candidates = bookmark_candidates or []

    mem_lines = [f"{i + 1}. {m['content']}" for i, m in enumerate(memory_candidates)]
    dig_lines = [f"{i + 1}. {d['summary']}" for i, d in enumerate(digest_candidates)]
    bm_lines = [f"{i + 1}. {b['content']}" for i, b in enumerate(bookmark_candidates)]
    user_prompt = (
        f"用户最新消息：{user_msg}\n\n"
        f"memories 候选（编号即id）：\n" + ("\n".join(mem_lines) or "（无）") + "\n\n"
        f"digests 候选（编号即id）：\n" + ("\n".join(dig_lines) or "（无）") + "\n\n"
        f"bookmarks 候选（编号即id）：\n" + ("\n".join(bm_lines) or "（无）")
    )
    try:
        raw = await asyncio.wait_for(
            model.complete([
                {"role": "system", "content": _PROMPT},
                {"role": "user", "content": user_prompt},
            ], purpose="记忆精选"), TIMEOUT if timeout is None else float(timeout))
    except Exception as e:  # noqa: BLE001
        raise CuratorError(f"model failed: {e}") from e

    try:
        obj = _parse_json(raw or "")
    except ValueError as e:
        raise CuratorError(f"bad output: {raw!r}") from e

    tone = obj.get("tone", "neutral")
    if tone not in _VALID_TONES:
        tone = "neutral"

    def _pick(field: str, pool: list) -> list:
        picked, seen = [], set()
        for n in obj.get(field, []) or []:
            try:
                idx = int(n)
            except (TypeError, ValueError):
                continue
            if 1 <= idx <= len(pool) and idx not in seen:
                seen.add(idx)
                picked.append(pool[idx - 1])
        return picked

    memories = _pick("memories", memory_candidates)
    digests = _pick("digests", digest_candidates)
    bookmarks = _pick("bookmarks", bookmark_candidates)[:BOOKMARK_LIMIT]
    aside_pool = [m for m in memory_candidates if m not in memories]
    aside = _pick("aside", aside_pool)
    if len(aside) < 2 and len(aside_pool) > len(aside):
        # 联想不足时程序随机补足 1~2 条（真人式走神，仍限候选池内）
        rest = [m for m in aside_pool if m not in aside]
        random.shuffle(rest)
        aside += rest[: 2 - len(aside)]

    logger.info("Curator tone=%s pick=%d digests=%d aside=%d bookmarks=%d",
                tone, len(memories), len(digests), len(aside), len(bookmarks))
    return {"tone": tone, "memories": memories, "digests": digests,
            "aside": aside, "bookmarks": bookmarks}


def _parse_json(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").lstrip("json").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no json object")
    obj = json.loads(text[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("not a dict")
    return obj
