"""头像媒体层：解析链服务端一侧 + GameService 头像回调绑定（自 main.py 迁入）。

职责（G0 §2.4）：她=persona.avatar、你=config 自定义图；未配置/文件缺失 → None，
前端回退内置默认图；URL 用 BASE_URL 绝对地址（file:// 页面相对路径会失效）。
约束：单例与路径常量一律经 app.composition 访问；模块导入即执行
game.bind_avatars 绑定（由 composition 在原装配位置触发本模块导入）。
"""
import os

from app import composition as C


def _avatar_path(kind: str) -> str | None:
    if kind == "her":
        p = (C.persona.get().get("avatar") or "").strip()
    elif kind == "me":
        p = (C.config.get("character.user_avatar", "") or "").strip()
    else:
        return None
    if not p:
        return None
    if p.startswith("/images/"):      # set_avatar 现行写入的相对路径格式
        rel = p[len("/images/"):]
        if not rel or os.path.isabs(rel) or rel.startswith(("/", "\\")):
            return None
        if ".." in rel.replace("\\", "/").split("/"):
            return None
        base = os.path.normpath(C.IMAGES_DIR)
        full = os.path.normpath(os.path.join(base, rel))
        if os.path.commonpath([base, full]) != base:
            return None
        p = full
    elif os.path.isabs(p) or p.startswith(("/", "\\")):  # 绝对路径拒绝（任意读封堵）
        return None
    else:        # 兼容旧"裸文件名"写法：her 按 personas 目录解析
        if ".." in p.replace("\\", "/").split("/"):
            return None
        base = os.path.normpath(C.PERSONAS_DIR if kind == "her" else C.IMAGES_DIR)
        full = os.path.normpath(os.path.join(base, p))
        if os.path.commonpath([base, full]) != base:
            return None
        p = full
    return p if os.path.isfile(p) else None


def _avatar_payload() -> dict:
    """头像解析链第一环：配置了且文件存在 → 给 URL，否则 None（前端回退默认图）。

    URL 用绝对地址（file:// 页面里相对 /avatar 会被解析成 file:///avatar 而失效）。
    """
    return {"her": f"{C.BASE_URL}/avatar/her" if _avatar_path("her") else None,
            "me": f"{C.BASE_URL}/avatar/me" if _avatar_path("me") else None}


C.game.bind_avatars(_avatar_payload)
