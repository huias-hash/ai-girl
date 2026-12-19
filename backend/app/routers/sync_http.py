"""HTTP 同步端点（P3，2026-12-09）：``/sync/manifest`` / ``/sync/pull`` / ``/sync/push``。

- 同步走 HTTP，不新增 WS 消息类型；
- 鉴权用独立配对密钥（``AIGIRL_SYNC_KEY`` 环境变量 + ``x-sync-key`` 头），
  与 ``AIGIRL_TOKEN`` 一次性令牌是两套；护栏 Origin 例外只放开 `/sync/` 前缀，
  其余本机访问规则不变；
- 纯逻辑在 ``sync.server``，本文件只做 HTTP 适配 + 配对校验。
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import composition as C
from sync import auth, server

router = APIRouter(prefix="/sync", tags=["sync"])


def _auth(request: Request):
    """返回 (device_id, None) 或 (None, JSONResponse 错误)。"""
    provided = request.headers.get("x-sync-key", "")
    ok, status, message = auth.verify(auth.configured_key(), provided)
    if not ok:
        code = {401: "unauthorized", 403: "forbidden", 503: "sync_not_paired"}.get(
            status, "error")
        return None, JSONResponse({"code": code, "message": message}, status_code=status)
    device = request.headers.get("x-sync-device", "").strip() or server.default_device_id()
    return device, None


@router.get("/manifest")
async def manifest(request: Request):
    device, err = _auth(request)
    if err is not None:
        return err
    return server.build_manifest(C.store, device)


@router.get("/pull")
async def pull(request: Request):
    device, err = _auth(request)
    if err is not None:
        return err
    return server.build_pull(C.store, device)


@router.post("/push")
async def push(request: Request):
    device, err = _auth(request)
    if err is not None:
        return err
    try:
        bundle = await request.json()
    except ValueError:
        return JSONResponse({"code": "bad_json", "message": "请求体不是合法 JSON"},
                             status_code=400)
    levels = C.config.get("relationship.levels", [10, 30, 60])
    stats = server.apply_push(C.store, bundle, device, levels=levels)
    return {"ok": True, **stats}
