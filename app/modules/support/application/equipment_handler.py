"""
Equipment Handler (support upgrade, step 3)

The Manager lists what a member must take for a ticket; the assigned member marks each item received
(note and optional photo as proof); the Manager approves or rejects it; the member marks it returned.

- everything here is staff only: a requester never sees equipment, its events or its proof files;
- adding, editing, removing, approving and rejecting need `support.equipment.manage`;
- only the member the ticket is assigned to can receive, and the one who received cannot approve;
- every change writes a staff-only timeline event, an audit row and a realtime event in one transaction.

Python 3.13+
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from app.core.clock import now_naive_ist
from app.core.database.manager import DatabaseManager
from app.middleware.authentication import CurrentUser
from app.modules.support.application.attachment_service import AttachmentService, is_audio
from app.modules.support.application.equipment_command import (
    AddEquipmentCommand,
    ReceiveEquipmentCommand,
    RejectEquipmentCommand,
    UpdateEquipmentCommand,
)
from app.modules.support.application.event_bus import EventBus
from app.modules.support.application.events import TICKET_UPDATED, SupportEvent
from app.modules.support.application.guard import SupportContext, SupportGuard
from app.modules.support.application.ticket_command import AddAttachmentCommand
from app.modules.support.application.validation import clean_name, clean_text
from app.modules.support.domain import equipment_rules
from app.modules.support.domain.entities import AuditEntry, Ticket, TicketEquipment, TicketEvent
from app.modules.support.domain.enums import AuditAction, EquipmentStatus, EventType, TicketStatus
from app.modules.support.domain.exceptions import (
    EquipmentNotFoundException,
    SupportPermissionDeniedException,
    SupportValidationException,
    TicketClosedException,
    TicketNotFoundException,
)
from app.modules.support.domain.irepository import ISupportRepository, ITicketRepository
from app.modules.support.domain.permissions import SupportPermission
from app.modules.support.infrastructure.equipment_repository import EquipmentRepository

MAX_QUANTITY = 999
MAX_NOTE = 500


def _quantity(value: int | None) -> int:
    try:
        quantity = int(value if value is not None else 1)
    except (TypeError, ValueError):
        raise SupportValidationException("Quantity must be a number.") from None
    if not 1 <= quantity <= MAX_QUANTITY:
        raise SupportValidationException(f"Quantity must be between 1 and {MAX_QUANTITY}.")
    return quantity


def _optional_note(value: str | None, label: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    return clean_text(text, label=label, maximum=MAX_NOTE)


class EquipmentHandler:

    __slots__ = ("_database", "_equipment", "_tickets", "_support", "_guard", "_attachments", "_events")

    def __init__(
        self,
        *,
        database: DatabaseManager,
        equipment: EquipmentRepository,
        tickets: ITicketRepository,
        support: ISupportRepository,
        attachments: AttachmentService,
        events: EventBus | None = None,
    ) -> None:
        self._database = database
        self._equipment = equipment
        self._tickets = tickets
        self._support = support
        self._guard = SupportGuard(support)
        self._attachments = attachments
        self._events = events or EventBus()

    # ------------------------------------------------------------ helpers

    async def _visible_ticket(self, ctx: SupportContext, ticket_id: UUID) -> Ticket:
        from app.modules.support.application.ticket_handler import TicketHandler

        ticket = await self._tickets.get_ticket(ticket_id)
        if ticket is None or not TicketHandler._staff_can_see(ctx, ticket):
            raise TicketNotFoundException()
        return ticket

    async def _item(self, ctx: SupportContext, ticket_id: UUID, equipment_id: UUID) -> tuple[Ticket, TicketEquipment]:
        ticket = await self._visible_ticket(ctx, ticket_id)
        item = await self._equipment.get(equipment_id)
        # An item of another ticket looks like one that does not exist
        if item is None or item.ticket_id != ticket.id:
            raise EquipmentNotFoundException()
        return ticket, item

    @staticmethod
    def _open(ticket: Ticket) -> None:
        if ticket.status is TicketStatus.CLOSED:
            raise TicketClosedException()

    @staticmethod
    def _is_assignee(ctx: SupportContext, ticket: Ticket) -> bool:
        return ticket.assigned_to is not None and ticket.assigned_to == ctx.user_id

    def _emit(self, ticket: Ticket) -> None:
        self._events.after_commit(
            self._database.session,
            SupportEvent(
                type=TICKET_UPDATED, ticket_id=str(ticket.id), ticket_no=ticket.ticket_no,
                team_id=str(ticket.team_id) if ticket.team_id else None, requester_id=str(ticket.requester_user_id),
                assigned_to=str(ticket.assigned_to) if ticket.assigned_to else None, public=False,
                data={"change": "equipment"},
            ),
        )

    async def _record(
        self, ctx: SupportContext, ticket: Ticket, item: TicketEquipment, event: EventType, action: AuditAction,
        **meta: Any,
    ) -> None:
        """Timeline event (staff only), audit row and realtime event of one change."""
        details = {"item": item.name, "quantity": item.quantity, **meta}
        await self._tickets.add_event(
            TicketEvent(
                ticket_id=ticket.id, actor_user_id=ctx.user_id, event_type=event,
                to_value=item.status.value, meta=details, is_public=False,
            )
        )
        await self._support.add_audit(
            AuditEntry(
                actor_id=ctx.user_id, action=str(action), entity="ticket", entity_id=str(ticket.id),
                team_id=ticket.team_id, meta={"ticket_no": ticket.ticket_no, "equipment_id": str(item.id), **details},
            )
        )
        self._emit(ticket)

    # ------------------------------------------------------------ reading

    async def list_for_ticket(self, ticket_id: UUID, actor: CurrentUser | None) -> list[TicketEquipment]:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ticket = await self._visible_ticket(ctx, ticket_id)
            return await self._equipment.list_for_ticket(ticket.id)

    # ------------------------------------------------------------ the Manager lists the items

    async def add(self, command: AddEquipmentCommand, actor: CurrentUser | None) -> TicketEquipment:
        name = clean_name(command.name, label="Item name", minimum=2, maximum=120)
        quantity = _quantity(command.quantity)
        note = _optional_note(command.note, "Note")
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.EQUIPMENT_MANAGE)
            ticket = await self._visible_ticket(ctx, command.ticket_id)
            self._open(ticket)
            item = TicketEquipment(
                id=uuid4(), ticket_id=ticket.id, name=name, quantity=quantity, note=note, requested_by=ctx.user_id,
            )
            await self._equipment.add(item)
            await self._record(ctx, ticket, item, EventType.EQUIPMENT_ADDED, AuditAction.EQUIPMENT_ADDED)
            return await self._equipment.get(item.id) or item

    async def update(self, command: UpdateEquipmentCommand, actor: CurrentUser | None) -> TicketEquipment:
        name = clean_name(command.name, label="Item name", minimum=2, maximum=120)
        quantity = _quantity(command.quantity)
        note = _optional_note(command.note, "Note")
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.EQUIPMENT_MANAGE)
            ticket, item = await self._item(ctx, command.ticket_id, command.equipment_id)
            self._open(ticket)
            equipment_rules.ensure_editable(item.status)
            await self._equipment.update(item.id, {"name": name, "quantity": quantity, "note": note})
            item = await self._equipment.get(item.id) or item
            await self._record(ctx, ticket, item, EventType.EQUIPMENT_UPDATED, AuditAction.EQUIPMENT_UPDATED)
            return item

    async def remove(self, ticket_id: UUID, equipment_id: UUID, actor: CurrentUser | None) -> None:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.EQUIPMENT_MANAGE)
            ticket, item = await self._item(ctx, ticket_id, equipment_id)
            self._open(ticket)
            equipment_rules.ensure_editable(item.status)
            await self._equipment.delete(item.id)
            await self._record(ctx, ticket, item, EventType.EQUIPMENT_REMOVED, AuditAction.EQUIPMENT_REMOVED)

    # ------------------------------------------------------------ the member receives

    async def mark_received(self, command: ReceiveEquipmentCommand, actor: CurrentUser | None) -> TicketEquipment:
        note = _optional_note(command.note, "Note")
        has_file = bool(command.data)
        if has_file and is_audio(command.content_type or ""):
            raise SupportValidationException("Attach a photo or a PDF as proof.")
        async with self._database.transaction() as session:
            ctx = await self._guard.resolve(actor)
            ticket, item = await self._item(ctx, command.ticket_id, command.equipment_id)
            # Only the member the ticket is assigned to can say they took it
            if not self._is_assignee(ctx, ticket):
                raise SupportPermissionDeniedException()
            self._open(ticket)
            equipment_rules.ensure_move(item.status, EquipmentStatus.RECEIVED)

            proof = None
            if has_file:
                proof = await self._attachments.store(
                    session, ticket.id,
                    AddAttachmentCommand(
                        ticket_id=ticket.id, file_name=command.file_name or "proof",
                        content_type=command.content_type, data=command.data, internal=True,
                    ),
                )
                proof.equipment_id = item.id
                proof.uploaded_by = ctx.user_id
                await self._tickets.add_attachment(proof)
            await self._equipment.update(
                item.id,
                {
                    "status": EquipmentStatus.RECEIVED, "received_by": ctx.user_id, "received_at": now_naive_ist(),
                    "receive_note": note, "approved_by": None, "approved_at": None, "reject_reason": None,
                },
            )
            item = await self._equipment.get(item.id) or item
            await self._record(
                ctx, ticket, item, EventType.EQUIPMENT_RECEIVED, AuditAction.EQUIPMENT_RECEIVED,
                with_proof=proof is not None,
            )
            return item

    async def mark_returned(self, ticket_id: UUID, equipment_id: UUID, actor: CurrentUser | None) -> TicketEquipment:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ticket, item = await self._item(ctx, ticket_id, equipment_id)
            if not (self._is_assignee(ctx, ticket) or ctx.has(SupportPermission.EQUIPMENT_MANAGE)):
                raise SupportPermissionDeniedException()
            self._open(ticket)
            equipment_rules.ensure_move(item.status, EquipmentStatus.RETURNED)
            await self._equipment.update(item.id, {"status": EquipmentStatus.RETURNED, "returned_at": now_naive_ist()})
            item = await self._equipment.get(item.id) or item
            await self._record(ctx, ticket, item, EventType.EQUIPMENT_RETURNED, AuditAction.EQUIPMENT_RETURNED)
            return item

    # ------------------------------------------------------------ the Manager decides

    async def approve(self, ticket_id: UUID, equipment_id: UUID, actor: CurrentUser | None) -> TicketEquipment:
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.EQUIPMENT_MANAGE)
            ticket, item = await self._item(ctx, ticket_id, equipment_id)
            self._open(ticket)
            equipment_rules.ensure_move(item.status, EquipmentStatus.APPROVED)
            # Whoever received it cannot also confirm it
            if item.received_by == ctx.user_id:
                raise SupportPermissionDeniedException()
            await self._equipment.update(
                item.id,
                {"status": EquipmentStatus.APPROVED, "approved_by": ctx.user_id, "approved_at": now_naive_ist(), "reject_reason": None},
            )
            item = await self._equipment.get(item.id) or item
            await self._record(ctx, ticket, item, EventType.EQUIPMENT_APPROVED, AuditAction.EQUIPMENT_APPROVED)
            return item

    async def reject(self, command: RejectEquipmentCommand, actor: CurrentUser | None) -> TicketEquipment:
        reason = clean_text(command.reason, label="Reason", minimum=3, maximum=MAX_NOTE)
        async with self._database.transaction():
            ctx = await self._guard.resolve(actor)
            ctx.require(SupportPermission.EQUIPMENT_MANAGE)
            ticket, item = await self._item(ctx, command.ticket_id, command.equipment_id)
            self._open(ticket)
            equipment_rules.ensure_move(item.status, EquipmentStatus.REJECTED)
            await self._equipment.update(
                item.id,
                {"status": EquipmentStatus.REJECTED, "approved_by": ctx.user_id, "approved_at": now_naive_ist(), "reject_reason": reason},
            )
            item = await self._equipment.get(item.id) or item
            await self._record(
                ctx, ticket, item, EventType.EQUIPMENT_REJECTED, AuditAction.EQUIPMENT_REJECTED, reason=reason,
            )
            return item
