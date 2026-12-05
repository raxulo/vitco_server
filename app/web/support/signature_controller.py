"""
Support signature screens (support upgrade, step 4)

POST /support/tickets/{id}/signature/request    ask the requester to sign
POST /support/tickets/{id}/signature/cancel     withdraw the waiting request

The requester answers from the mobile app (see `api/v1/routers/support.py`).

Python 3.13+
"""

from __future__ import annotations

from uuid import UUID

from fastapi import Request

from app.core.exceptions.base import ApplicationException
from app.modules.dependencies import GetHandler
from app.modules.support.domain.exceptions import (
    SupportAccessDeniedException,
    SupportPermissionDeniedException,
    TicketNotFoundException,
)
from app.web.framework.renderer import Renderer
from app.web.support.portal import SupportPortal


def _notice_for(exc: ApplicationException) -> str:
    if isinstance(exc, SupportPermissionDeniedException):
        return "denied"
    return "refused" if exc.status_code in (404, 409) else "invalid"


class SupportSignatureController:

    @staticmethod
    async def _act(request: Request, ticket_id: UUID, notice: str, call):
        try:
            await SupportPortal.context(request)
        except SupportAccessDeniedException:
            return SupportPortal.denied()
        try:
            await call(GetHandler.signature_handler(request), request.state.user)
        except TicketNotFoundException:
            return Renderer.redirect("/support/tickets")
        except ApplicationException as exc:
            return Renderer.redirect(f"/support/tickets/{ticket_id}?notice={_notice_for(exc)}")
        return Renderer.redirect(f"/support/tickets/{ticket_id}?notice={notice}")

    @classmethod
    async def request_signature(cls, request: Request, ticket_id: UUID):
        async def call(handler, user):
            await handler.request(ticket_id, user)
        return await cls._act(request, ticket_id, "signature_requested", call)

    @classmethod
    async def cancel(cls, request: Request, ticket_id: UUID):
        async def call(handler, user):
            await handler.cancel(ticket_id, user)
        return await cls._act(request, ticket_id, "signature_cancelled", call)
