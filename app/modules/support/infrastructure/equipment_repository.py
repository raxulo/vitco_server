"""
Equipment Repository (support upgrade, step 3)

Rows of `support_ticket_equipment`, with the names of the people involved and the proof files.
Never commits: the handler owns the transaction.

Python 3.13+
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.database.manager import DatabaseManager
from app.modules.administration.infrastructure.models import UserModel
from app.modules.support.domain.entities import TicketAttachment, TicketEquipment
from app.modules.support.infrastructure.models import SupportAttachmentModel, SupportTicketEquipmentModel

_Requested = aliased(UserModel)
_Received = aliased(UserModel)
_Approved = aliased(UserModel)


class EquipmentRepository:

    __slots__ = ("_database",)

    def __init__(self, database: DatabaseManager) -> None:
        self._database = database

    @property
    def _session(self) -> AsyncSession:
        return self._database.session

    @staticmethod
    def _query():
        return (
            select(
                SupportTicketEquipmentModel,
                _Requested.name.label("requested_by_name"),
                _Received.name.label("received_by_name"),
                _Approved.name.label("approved_by_name"),
            )
            .outerjoin(_Requested, _Requested.id == SupportTicketEquipmentModel.requested_by)
            .outerjoin(_Received, _Received.id == SupportTicketEquipmentModel.received_by)
            .outerjoin(_Approved, _Approved.id == SupportTicketEquipmentModel.approved_by)
        )

    @staticmethod
    def _to_item(row) -> TicketEquipment:
        model: SupportTicketEquipmentModel = row[0]
        return TicketEquipment(
            id=model.id, ticket_id=model.ticket_id, name=model.name, quantity=model.quantity, note=model.note,
            status=model.status, requested_by=model.requested_by, created_at=model.created_at,
            received_by=model.received_by, received_at=model.received_at, receive_note=model.receive_note,
            approved_by=model.approved_by, approved_at=model.approved_at, reject_reason=model.reject_reason,
            returned_at=model.returned_at, requested_by_name=row.requested_by_name,
            received_by_name=row.received_by_name, approved_by_name=row.approved_by_name,
        )

    @staticmethod
    def _to_proof(model: SupportAttachmentModel) -> TicketAttachment:
        return TicketAttachment(
            id=model.id, ticket_id=model.ticket_id, message_id=model.message_id, equipment_id=model.equipment_id,
            uploaded_by=model.uploaded_by, file_name=model.file_name, mime_type=model.mime_type,
            size_bytes=model.size_bytes, storage_key=model.storage_key, created_at=model.created_at,
        )

    async def add(self, item: TicketEquipment) -> None:
        self._session.add(
            SupportTicketEquipmentModel(
                id=item.id, ticket_id=item.ticket_id, name=item.name, quantity=item.quantity, note=item.note,
                status=item.status, requested_by=item.requested_by,
            )
        )
        await self._session.flush()

    async def _with_proofs(self, items: list[TicketEquipment]) -> list[TicketEquipment]:
        if items:
            proofs = (await self._session.execute(
                select(SupportAttachmentModel)
                .where(SupportAttachmentModel.equipment_id.in_([item.id for item in items]))
                .order_by(SupportAttachmentModel.created_at)
            )).scalars().all()
            by_id = {item.id: item for item in items}
            for proof in proofs:
                by_id[proof.equipment_id].proofs.append(self._to_proof(proof))
        return items

    async def get(self, equipment_id: UUID) -> TicketEquipment | None:
        row = (await self._session.execute(
            self._query().where(SupportTicketEquipmentModel.id == equipment_id)
        )).first()
        if row is None:
            return None
        return (await self._with_proofs([self._to_item(row)]))[0]

    async def list_for_ticket(self, ticket_id: UUID) -> list[TicketEquipment]:
        rows = (await self._session.execute(
            self._query()
            .where(SupportTicketEquipmentModel.ticket_id == ticket_id)
            .order_by(SupportTicketEquipmentModel.created_at, SupportTicketEquipmentModel.id)
        )).all()
        return await self._with_proofs([self._to_item(row) for row in rows])

    async def update(self, equipment_id: UUID, values: dict) -> None:
        await self._session.execute(
            update(SupportTicketEquipmentModel)
            .where(SupportTicketEquipmentModel.id == equipment_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def delete(self, equipment_id: UUID) -> None:
        await self._session.execute(
            delete(SupportTicketEquipmentModel).where(SupportTicketEquipmentModel.id == equipment_id)
        )
