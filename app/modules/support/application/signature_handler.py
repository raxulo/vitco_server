"""
Signature Handler (support upgrade, step 4)

Staff ask the requester to sign once the problem is solved; the requester draws a signature in the
mobile app and sends it as a PNG; staff see it highlighted on the ticket.

- asking and cancelling need `support.ticket.request_signature` and a ticket the member may see;
- the requester can answer only a request on their own ticket: sign (a PNG up to 1 MB) or decline;
- every change writes a staff-only timeline event, an audit row and a realtime event (the requester is
  told live, and by push when asked) in one transaction.

Python 3.13+
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from app.core.clock import now_naive_ist
from app.core.database.manager import DatabaseManager
from app.middleware.authentication import CurrentUser
from app.modules.support.application.attachment_service import AttachmentService
from app.modules.support.application.event_bus import EventBus
from app.modules.support.application.events import MESSAGE_CREATED, TICKET_UPDATED, SupportEvent
from app.modules.support.application.guard import SupportGuard
from app.modules.support.application.push_messages import SupportPush
from app.modules.support.application.ticket_command import AddAttachmentCommand
from app.modules.support.application.ticket_handler import TicketHandler
from app.modules.support.application.validation import clean_text
from app.modules.support.domain import signature_rules
from app.modules.support.domain.entities import AuditEntry, SignatureRequest, Ticket, TicketEvent, TicketMessage
from app.modules.support.domain.enums import AuditAction, EventType, MessageKind, SignatureStatus, TicketStatus
from app.modules.support.domain.exceptions import (
    InvalidSignatureStateException,
    SignatureRequestNotFoundException,
    SupportValidationException,
    TicketClosedException,
    TicketNotFoundException,
)
from app.modules.support.domain.irepository import ISupportRepository, ITicketRepository
from app.modules.support.domain.permissions import SupportPermission
from app.modules.support.infrastructure.signature_repository import SignatureRepository

MAX_SIGNATURE_BYTES = 1024 * 1024
MAX_REASON = 500


class SignatureHandler:

    __slots__ = ("_database", "_signatures", "_tickets", "_support", "_guard", "_attachments", "_events", "_outbox")

    def __init__(
        self,
        *,
        database: DatabaseManager,
        signatures: SignatureRepository,
        tickets: ITicketRepository,
        support: ISupportRepository,
        attachments: AttachmentService,
        events: EventBus | None = None,
        outbox: SupportPush | None = None,
    ) -> None:
        self._database = database
        self._signatures = signatures
        self._tickets = tickets
        self._support = support
        self._guard = SupportGuard(support)
        self._attachments = attachments
        self._events = events or EventBus()
        self._outbox = outbox

    # ------------------------------------------------------------ helpers

    async def _staff_ticket(self, ctx, ticket_id: UUID) -> Ticket:
        ticket = await self._tickets.get_ticket(ticket_id)
        if ticket is None or not TicketHandler._staff_can_see(ctx, ticket):
            raise TicketNotFoundException()
        return ticket

    async def _requester_ticket(self, actor: CurrentUser | None, ticket_id: UUID) -> Ticket:
        requester_id = TicketHandler._require_requester(actor)
        ticket = await self._tickets.get_ticket(ticket_id)
        if ticket is None or ticket.requester_user_id != requester_id:
            raise TicketNotFoundException()
        return ticket

    def _emit(self, ticket: Ticket, status: SignatureStatus) -> None:
        """The requester hears it too (their app shows or clears the request); staff hear it as a ticket update."""
        self._events.after_commit(
            self._database.session,
            SupportEvent(
                type=TICKET_UPDATED, ticket_id=str(ticket.id), ticket_no=ticket.ticket_no,
                team_id=str(ticket.team_id) if ticket.team_id else None, requester_id=str(ticket.requester_user_id),
                assigned_to=str(ticket.assigned_to) if ticket.assigned_to else None, public=True,
                data={"change": "signature", "signature": status.value},
            ),
        )

    async def _record(
        self, ticket: Ticket, actor_id: UUID, request: SignatureRequest, event: EventType, action: AuditAction,
        **meta: Any,
    ) -> None:
        await self._tickets.add_event(
            TicketEvent(
                ticket_id=ticket.id, actor_user_id=actor_id, event_type=event,
                to_value=request.status.value, meta=meta, is_public=False,
            )
        )
        await self._support.add_audit(
            AuditEntry(
                actor_id=actor_id, action=str(action), entity="ticket", entity_id=str(ticket.id),
                team_id=ticket.team_id, meta={"ticket_no": ticket.ticket_no, "signature_request_id": str(request.id), **meta},
            )
        )
        self._emit(ticket, request.status)

    async def _post(self, ticket: Ticket, sender_id: UUID, *, staff: bool, body: str) -> TicketMessage:
        """A card in the conversation, so the requester finds the signature right in the chat."""
        message = await self._tickets.add_message(
            TicketMessage(
                ticket_id=ticket.id, sender_user_id=sender_id, sender_is_staff=staff,
                body=body, kind=MessageKind.SIGNATURE,
            )
        )
        await self._tickets.update_ticket(ticket.id, {"last_message_at": message.created_at})
        await self._tickets.bump_unread(ticket.id, for_staff=not staff)
        self._events.after_commit(
            self._database.session,
            SupportEvent(
                type=MESSAGE_CREATED, ticket_id=str(ticket.id), ticket_no=ticket.ticket_no,
                team_id=str(ticket.team_id) if ticket.team_id else None, requester_id=str(ticket.requester_user_id),
                assigned_to=str(ticket.assigned_to) if ticket.assigned_to else None, public=True,
                data={"message_id": message.id},
            ),
        )
        return message

    async def _pending(self, ticket: Ticket) -> SignatureRequest:
        latest = await self._signatures.latest(ticket.id)
        if latest is None or not latest.is_pending:
            raise SignatureRequestNotFoundException()
        return latest

    # ------------------------------------------------------------ staff

    async def latest_for_ticket(self, ticket_id: UUID, actor: CurrentUser | None) -> SignatureRequest | None:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ticket = await self._staff_ticket(ctx, ticket_id)
            return await self._signatures.latest(ticket.id)

    async def request(self, ticket_id: UUID, actor: CurrentUser | None) -> SignatureRequest:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.TICKET_REQUEST_SIGNATURE)
            ticket = await self._staff_ticket(ctx, ticket_id)
            latest = await self._signatures.latest(ticket.id)
            signature_rules.ensure_can_request(ticket.status, latest.status if latest else None)
            request = SignatureRequest(id=uuid4(), ticket_id=ticket.id, requested_by=ctx.user_id)
            await self._signatures.add(request)
            await self._record(
                ticket, ctx.user_id, request, EventType.SIGNATURE_REQUESTED, AuditAction.SIGNATURE_REQUESTED,
            )
            await self._post(ticket, ctx.user_id, staff=True, body="Please sign to confirm that your problem is solved.")
            if self._outbox is not None:
                await self._outbox.signature_requested(ticket)
            return await self._signatures.latest(ticket.id) or request

    async def cancel(self, ticket_id: UUID, actor: CurrentUser | None) -> SignatureRequest:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.TICKET_REQUEST_SIGNATURE)
            ticket = await self._staff_ticket(ctx, ticket_id)
            request = await self._pending(ticket)
            await self._signatures.update(
                request.id, {"status": SignatureStatus.CANCELLED, "responded_at": now_naive_ist()},
            )
            request.status = SignatureStatus.CANCELLED
            await self._record(
                ticket, ctx.user_id, request, EventType.SIGNATURE_CANCELLED, AuditAction.SIGNATURE_CANCELLED,
            )
            return await self._signatures.latest(ticket.id) or request

    # ------------------------------------------------------------ requester

    async def latest_for_requester(self, ticket_id: UUID, actor: CurrentUser | None) -> SignatureRequest | None:
        async with self._database.transaction():
            ticket = await self._requester_ticket(actor, ticket_id)
            return await self._signatures.latest(ticket.id)

    async def sign(
        self, ticket_id: UUID, *, file_name: str | None, content_type: str, data: bytes, actor: CurrentUser | None,
    ) -> SignatureRequest:
        """The requester sends the drawn signature as a PNG; it answers the waiting request."""
        extension, mime = AttachmentService.validate(
            AddAttachmentCommand(
                ticket_id=ticket_id, file_name=file_name or "signature.png", content_type=content_type, data=data,
            )
        )
        if mime != "image/png":
            raise SupportValidationException("The signature must be a PNG image.")
        if len(data) > MAX_SIGNATURE_BYTES:
            raise SupportValidationException("The signature is larger than 1 MB.")
        async with self._database.transaction() as session:
            ticket = await self._requester_ticket(actor, ticket_id)
            if ticket.status is TicketStatus.CLOSED:
                raise TicketClosedException()
            request = await self._pending(ticket)
            stored = await self._attachments.store(
                session, ticket.id,
                AddAttachmentCommand(
                    ticket_id=ticket.id, file_name="signature.png", content_type="image/png", data=data,
                ),
            )
            signer = ticket.requester_name or "Requester"
            message = await self._post(ticket, ticket.requester_user_id, staff=False, body="Signed")
            stored.signature_request_id = request.id
            stored.message_id = message.id
            stored.uploaded_by = ticket.requester_user_id
            await self._tickets.add_attachment(stored)
            await self._signatures.update(
                request.id,
                {"status": SignatureStatus.SIGNED, "responded_at": now_naive_ist(), "signer_name": signer},
            )
            request.status = SignatureStatus.SIGNED
            await self._record(
                ticket, ticket.requester_user_id, request, EventType.SIGNATURE_SIGNED, AuditAction.SIGNATURE_SIGNED,
                signer=signer,
            )
            return await self._signatures.latest(ticket.id) or request

    async def decline(self, ticket_id: UUID, reason: str | None, actor: CurrentUser | None) -> SignatureRequest:
        text = (reason or "").strip()
        if text:
            text = clean_text(text, label="Reason", maximum=MAX_REASON)
        async with self._database.transaction():
            ticket = await self._requester_ticket(actor, ticket_id)
            request = await self._pending(ticket)
            await self._signatures.update(
                request.id,
                {"status": SignatureStatus.DECLINED, "responded_at": now_naive_ist(), "declined_reason": text or None},
            )
            request.status = SignatureStatus.DECLINED
            await self._record(
                ticket, ticket.requester_user_id, request, EventType.SIGNATURE_DECLINED, AuditAction.SIGNATURE_DECLINED,
                reason=text or None,
            )
            return await self._signatures.latest(ticket.id) or request
