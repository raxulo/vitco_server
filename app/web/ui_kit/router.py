"""
UI Kit Routes
"""

from fastapi import APIRouter

from app.web.ui_kit.controller import UiKitController


router = APIRouter(tags=["UI Kit"])

router.add_api_route(
    path="/ui-kit",
    endpoint=UiKitController.page,
    methods=["GET"],
)
