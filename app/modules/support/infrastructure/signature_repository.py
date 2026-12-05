"""
Signature Repository (support upgrade, step 4)

Rows of `support_signature_requests` with the name of who asked and the signature file.
Never commits: the handler owns the transaction.

Python 3.13+
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.database.manager import DatabaseManager
from app.modules.administration.infrastructure.models import UserModel
from app.modules.support.domain.entities import SignatureRequest, TicketAttachment
from app.modules.support.infrastructure.models import SupportAttachmentModel, SupportSignatureRequestModel

_Asker = aliased(UserModel)


class SignatureRepository:

    __slots__ = ("_database",)

    def __init__(self, database: DatabaseManager) -> None:
        self._database = database

    @property
    def _session(self) -> AsyncSession:
        return self._database.session

    @staticmethod
    def _query():
        return (
            select(SupportSignatureRequestModel, _Asker.name.label("requested_by_name"))
            .outerjoin(_Asker, _Asker.id == SupportSignatureRequestModel.requested_by)
        )

    @staticmethod
    def _to_request(row) -> SignatureRequest:
        model: SupportSignatureRequestModel = row[0]
        return SignatureRequest(
            id=model.id, ticket_id=model.ticket_id, requested_by=model.requested_by, status=model.status,
            requested_at=model.requested_at, responded_at=model.responded_at, signer_name=model.signer_name,
            declined_reason=model.declined_reason, requested_by_name=row.requested_by_name,
        )

    @staticmethod
    def _to_file(model: SupportAttachmentModel) -> TicketAttachment:
        return TicketAttachment(
            id=model.id, ticket_id=model.ticket_id, message_id=model.message_id, equipment_id=model.equipment_id,
            signature_request_id=model.signature_request_id, uploaded_by=model.uploaded_by,
            file_name=model.file_name, mime_type=model.mime_type, size_bytes=model.size_bytes,
            storage_key=model.storage_key, created_at=model.created_at,
        )

    async def add(self, request: SignatureRequest) -> None:
        self._session.add(
            SupportSignatureRequestModel(
                id=request.id, ticket_id=request.ticket_id, requested_by=request.requested_by,
                status=request.status,
            )
        )
        await self._session.flush()

    async def latest(self, ticket_id: UUID) -> SignatureRequest | None:
        """The newest request of the ticket, with its signature file when signed."""
        row = (await self._session.execute(
            self._query()
            .where(SupportSignatureRequestModel.ticket_id == ticket_id)
            .order_by(SupportSignatureRequestModel.requested_at.desc(), SupportSignatureRequestModel.id.desc())
            .limit(1)
        )).first()
        if row is None:
            return None
        request = self._to_request(row)
        file = (await self._session.execute(
            select(SupportAttachmentModel).where(SupportAttachmentModel.signature_request_id == request.id).limit(1)
        )).scalar_one_or_none()
        request.signature = self._to_file(file) if file else None
        return request

    async def update(self, request_id: UUID, values: dict) -> None:
        await self._session.execute(
            update(SupportSignatureRequestModel)
            .where(SupportSignatureRequestModel.id == request_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
