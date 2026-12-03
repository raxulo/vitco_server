"""
UI Kit Web Controller

Renders /ui-kit: a live sample of every component of the shared admin theme
(static/css/theme.css, macros/ui.html, js/theme.js), used as the reference
when moving a page onto the theme. Management users only; it reads no data.
"""

from fastapi import Request

from app.middleware.authentication import CurrentUser
from app.modules.administration.domain.enums import Role
from app.web.framework.renderer import Renderer


class UiKitController:

    __slots__ = ()

    _ALLOWED = (Role.SUPER_ADMIN, Role.ADMIN, Role.SUB_ADMIN)

    @staticmethod
    async def page(request: Request, tab: str = "components"):
        user: CurrentUser | None = getattr(request.state, "user", None)
        if not user:
            return Renderer.redirect(url="/login")
        if user.role_type not in UiKitController._ALLOWED:
            return Renderer.redirect(url="/dashboard")

        return Renderer.page(
            request=request,
            template="pages/ui_kit/index.html",
            model={"tab": tab if tab in ("components", "forms", "data") else "components"},
        )
