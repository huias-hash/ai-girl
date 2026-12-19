"""独钓（solo fishing）HTTP 路由：bootstrap / cast / land / dispose / 经济四接口。

- 纯 HTTP 适配层：业务/掷鱼/记账在 ``games/fishing_solo.py``，本文件不写 SQL。
- 状态全部落 SQLite（经 C.writer / C.reader 单写队列），断线/重启从库恢复。
- 契约字段名固定（前端已按此对接）；错误形状 ``{ok:false, reason:...}``。
- 可用入口清单（回执同源）：
  GET  /api/fishing/solo/bootstrap
  POST /api/fishing/solo/cast        body {spot, bait, gear_hint?}
  POST /api/fishing/solo/land         body {cast_id, outcome, perfect, elapsed_s, in_band_s, chest, size_override?}
  POST /api/fishing/solo/dispose     body {fish_id, action: sell|release|report|gift|keep}
  POST /api/fishing/solo/sell        body {fish_id}（别名）
  POST /api/fishing/solo/report      body {fish_id}（别名，上报鱼拓）
  POST /api/fishing/solo/gift        body {fish_id}（每日 3 次配额，超出 reason=daily_quota）
  POST /api/fishing/solo/buy_bait    body {bait, n}
  POST /api/fishing/solo/buy_gear    body {gear}
  POST /api/fishing/solo/unlock_spot body {spot}
  POST /api/fishing/solo/craft       body {recipe, n}
"""
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import composition as C
from games.fishing_solo import SoloFishingService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/fishing/solo", tags=["fishing_solo"])

# writer/reader 为装配层单例；服务持有引用即可，无需重复建连
_service = SoloFishingService(C.writer, C.reader)

_DISPOSE_ACTIONS = ("sell", "release", "report", "gift", "keep")


async def _body(request: Request) -> dict:
    try:
        payload = await request.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


@router.get("/bootstrap")
async def bootstrap():
    """一次拿全 profile / dex / inventory / daily / config。"""
    return _service.bootstrap()


@router.post("/cast")
async def cast(request: Request):
    body = await _body(request)
    spot = str(body.get("spot") or "stream")
    bait = str(body.get("bait") or "dough")
    gear_hint = body.get("gear_hint") if isinstance(body.get("gear_hint"), dict) else {}
    return _service.cast(spot, bait, gear_hint)


@router.post("/land")
async def land(request: Request):
    body = await _body(request)
    cast_id = str(body.get("cast_id") or "")
    if not cast_id:
        return JSONResponse({"ok": False, "reason": "missing_cast_id"}, status_code=400)
    outcome = str(body.get("outcome") or "miss")
    perfect = bool(body.get("perfect", False))
    elapsed_s = float(body.get("elapsed_s") or 0)
    in_band_s = float(body.get("in_band_s") or 0)
    chest = bool(body.get("chest", False))
    size_override = body.get("size_override")
    result = _service.land(
        cast_id, outcome, perfect, elapsed_s, in_band_s, chest,
        str(size_override) if size_override else None)
    if result.get("ok") is False and result.get("reason") in ("unknown_cast",):
        return JSONResponse(result, status_code=404)
    return result


@router.post("/dispose")
async def dispose(request: Request):
    body = await _body(request)
    fish_id = _int(body.get("fish_id"))
    action = str(body.get("action") or "")
    if not fish_id or action not in _DISPOSE_ACTIONS:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.dispose(fish_id, action)


@router.post("/sell")
async def sell(request: Request):
    body = await _body(request)
    fish_id = _int(body.get("fish_id"))
    if not fish_id:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.sell(fish_id)


@router.post("/report")
async def report(request: Request):
    body = await _body(request)
    fish_id = _int(body.get("fish_id"))
    if not fish_id:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.dispose(fish_id, "report")


@router.post("/gift")
async def gift(request: Request):
    body = await _body(request)
    fish_id = _int(body.get("fish_id"))
    if not fish_id:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.gift(fish_id)


@router.post("/buy_bait")
async def buy_bait(request: Request):
    body = await _body(request)
    bait = str(body.get("bait") or "")
    n = _int(body.get("n"), 1)
    if not bait or n < 1:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.buy_bait(bait, n)


@router.post("/buy_gear")
async def buy_gear(request: Request):
    body = await _body(request)
    gear = str(body.get("gear") or "")
    if gear not in ("rod", "line", "hook"):
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.buy_gear(gear)


@router.post("/unlock_spot")
async def unlock_spot(request: Request):
    body = await _body(request)
    spot = str(body.get("spot") or "")
    if not spot:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.unlock_spot(spot)


@router.post("/craft")
async def craft(request: Request):
    body = await _body(request)
    recipe = str(body.get("recipe") or "")
    n = _int(body.get("n"), 1)
    if not recipe or n < 1:
        return JSONResponse({"ok": False, "reason": "bad_request"}, status_code=400)
    return _service.craft(recipe, n)
