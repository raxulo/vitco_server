"""
Support equipment screens (support upgrade, step 3)

POST /support/tickets/{id}/equipment                         the Manager lists an item
POST /support/tickets/{id}/equipment/{item}/update           edit an item nobody has taken yet
POST /support/tickets/{id}/equipment/{item}/remove           remove it
POST /support/tickets/{id}/equipment/{item}/receive          the assigned member took it (note, optional photo)
POST /support/tickets/{id}/equipment/{item}/approve|reject   the Manager decides
POST /support/tickets/{id}/equipment/{item}/return           the member gave it back

Every action goes back to the ticket with a short notice code.

Python 3.13+
"""

from __future__ import annotations

from uuid import UUID

from fastapi import Request

from app.core.exceptions.base import ApplicationException
from app.modules.dependencies import GetHandler
from app.modules.support.application.equipment_command import (
    AddEquipmentCommand,
    ReceiveEquipmentCommand,
    RejectEquipmentCommand,
    UpdateEquipmentCommand,
)
from app.modules.support.domain.exceptions import (
    SupportAccessDeniedException,
    SupportPermissionDeniedException,
    TicketNotFoundException,
)
from app.web.framework.renderer import Renderer
from app.web.support.portal import SupportPortal


def _number(value: object) -> int:
    try:
        return int(str(value or "1").strip())
    except ValueError:
        return 0           # out of range: the handler answers with its own message


def _notice_for(exc: ApplicationException) -> str:
    if isinstance(exc, SupportPermissionDeniedException):
        return "denied"
    return "refused" if exc.status_code in (404, 409) else "invalid"


class SupportEquipmentController:

    @staticmethod
    async def _act(request: Request, ticket_id: UUID, notice: str, call):
        try:
            await SupportPortal.context(request)
        except SupportAccessDeniedException:
            return SupportPortal.denied()
        form = await request.form()
        try:
            await call(GetHandler.equipment_handler(request), form, request.state.user)
        except TicketNotFoundException:
            return Renderer.redirect("/support/tickets")
        except ApplicationException as exc:
            return Renderer.redirect(f"/support/tickets/{ticket_id}?notice={_notice_for(exc)}")
        return Renderer.redirect(f"/support/tickets/{ticket_id}?notice={notice}")

    @classmethod
    async def add(cls, request: Request, ticket_id: UUID):
        async def call(handler, form, user):
            await handler.add(
                AddEquipmentCommand(
                    ticket_id=ticket_id, name=str(form.get("name") or ""),
                    quantity=_number(form.get("quantity")), note=str(form.get("note") or ""),
                ),
                user,
            )
        return await cls._act(request, ticket_id, "equipment_added", call)

    @classmethod
    async def update(cls, request: Request, ticket_id: UUID, equipment_id: UUID):
        async def call(handler, form, user):
            await handler.update(
                UpdateEquipmentCommand(
                    ticket_id=ticket_id, equipment_id=equipment_id, name=str(form.get("name") or ""),
                    quantity=_number(form.get("quantity")), note=str(form.get("note") or ""),
                ),
                user,
            )
        return await cls._act(request, ticket_id, "equipment_saved", call)

    @classmethod
    async def remove(cls, request: Request, ticket_id: UUID, equipment_id: UUID):
        async def call(handler, form, user):
            await handler.remove(ticket_id, equipment_id, user)
        return await cls._act(request, ticket_id, "equipment_removed", call)

    @classmethod
    async def receive(cls, request: Request, ticket_id: UUID, equipment_id: UUID):
        async def call(handler, form, user):
            upload = form.get("file")
            has_file = bool(upload) and getattr(upload, "filename", "")
            await handler.mark_received(
                ReceiveEquipmentCommand(
                    ticket_id=ticket_id, equipment_id=equipment_id, note=str(form.get("note") or ""),
                    file_name=upload.filename if has_file else None,
                    content_type=(upload.content_type or "") if has_file else "",
                    data=await upload.read() if has_file else b"",
                ),
                user,
            )
        return await cls._act(request, ticket_id, "equipment_received", call)

    @classmethod
    async def approve(cls, request: Request, ticket_id: UUID, equipment_id: UUID):
        async def call(handler, form, user):
            await handler.approve(ticket_id, equipment_id, user)
        return await cls._act(request, ticket_id, "equipment_approved", call)

    @classmethod
    async def reject(cls, request: Request, ticket_id: UUID, equipment_id: UUID):
        async def call(handler, form, user):
            await handler.reject(
                RejectEquipmentCommand(ticket_id=ticket_id, equipment_id=equipment_id, reason=str(form.get("reason") or "")),
                user,
            )
        return await cls._act(request, ticket_id, "equipment_rejected", call)

    @classmethod
    async def mark_returned(cls, request: Request, ticket_id: UUID, equipment_id: UUID):
        async def call(handler, form, user):
            await handler.mark_returned(ticket_id, equipment_id, user)
        return await cls._act(request, ticket_id, "equipment_returned", call)
