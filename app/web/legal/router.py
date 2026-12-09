"""
Legal Routes (public)
"""

from fastapi import APIRouter

from app.web.legal.controller import LegalController


router = APIRouter(tags=["Web Legal"])

router.add_api_route(
    path="/privacy-policy",
    endpoint=LegalController.privacy_page,
    methods=["GET"],
)

router.add_api_route(
    path="/terms-and-conditions",
    endpoint=LegalController.terms_page,
    methods=["GET"],
)
