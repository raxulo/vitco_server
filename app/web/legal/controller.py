"""
Legal Web Controller

Public pages (no login): Privacy Policy and Terms & Conditions.
"""

from fastapi import Request

from app.web.framework.renderer import Renderer

# Shown at the top of both pages; change it whenever the text changes
LAST_UPDATED = "9 December 2026"


class LegalController:

    @staticmethod
    async def privacy_page(request: Request):
        return Renderer.page(
            request=request,
            template="pages/legal/privacy_policy.html",
            model={"last_updated": LAST_UPDATED},
        )

    @staticmethod
    async def terms_page(request: Request):
        return Renderer.page(
            request=request,
            template="pages/legal/terms_and_conditions.html",
            model={"last_updated": LAST_UPDATED},
        )
