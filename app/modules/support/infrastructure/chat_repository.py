"""
Team Chat Repository (support upgrade, step 5)

Rooms, messages, files and read marks of the team chat. Never commits: the handler owns the transaction.

Python 3.13+
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database.manager import DatabaseManager
from app.modules.administration.infrastructure.models import UserModel
from app.modules.support.domain.entities import ChatAttachment, ChatMessage, ChatRoom
from app.modules.support.infrastructure.models import (
    SupportChatAttachmentModel,
    SupportChatMessageModel as M,
    SupportChatReadModel as R,
    SupportChatRoomModel,
    SupportPresenceModel,
)


class ChatRepository:

    __slots__ = ("_database",)

    def __init__(self, database: DatabaseManager) -> None:
        self._database = database

    @property
    def _session(self) -> AsyncSession:
        return self._database.session

    # ------------------------------------------------------------ rooms

    @staticmethod
    def _to_room(model: SupportChatRoomModel) -> ChatRoom:
        return ChatRoom(
            id=model.id, kind=model.kind, team_id=model.team_id, room_key=model.room_key,
            user_a=model.user_a, user_b=model.user_b, created_at=model.created_at,
        )

    async def get_room(self, room_id: UUID) -> ChatRoom | None:
        model = await self._session.get(SupportChatRoomModel, room_id)
        return self._to_room(model) if model else None

    async def get_room_by_key(self, room_key: str) -> ChatRoom | None:
        model = (await self._session.execute(
            select(SupportChatRoomModel).where(SupportChatRoomModel.room_key == room_key)
        )).scalar_one_or_none()
        return self._to_room(model) if model else None

    async def add_room(self, room: ChatRoom) -> tuple[ChatRoom, bool]:
        """(the room, created). Two members opening the same room at once end up with one row."""
        try:
            async with self._session.begin_nested():
                self._session.add(
                    SupportChatRoomModel(
                        id=room.id, kind=room.kind, team_id=room.team_id, room_key=room.room_key,
                        user_a=room.user_a, user_b=room.user_b,
                    )
                )
                await self._session.flush()
        except IntegrityError:
            existing = await self.get_room_by_key(room.room_key)
            if existing is None:
                raise
            return existing, False
        return (await self.get_room(room.id)) or room, True

    async def list_direct_rooms(self, user_id: UUID, team_id: UUID) -> list[ChatRoom]:
        rows = (await self._session.execute(
            select(SupportChatRoomModel).where(
                SupportChatRoomModel.team_id == team_id,
                or_(SupportChatRoomModel.user_a == user_id, SupportChatRoomModel.user_b == user_id),
            )
        )).scalars().all()
        return [self._to_room(row) for row in rows]

    # ------------------------------------------------------------ messages

    @staticmethod
    def _to_attachment(model: SupportChatAttachmentModel) -> ChatAttachment:
        return ChatAttachment(
            id=model.id, message_id=model.message_id, uploaded_by=model.uploaded_by, file_name=model.file_name,
            mime_type=model.mime_type, size_bytes=model.size_bytes, storage_key=model.storage_key,
            created_at=model.created_at,
        )

    @staticmethod
    def _to_message(row) -> ChatMessage:
        model: M = row[0]
        return ChatMessage(
            id=model.id, room_id=model.room_id, sender_user_id=model.sender_user_id, body=model.body,
            client_request_id=model.client_request_id, created_at=model.created_at, deleted_at=model.deleted_at,
            sender_name=row.sender_name,
        )

    @staticmethod
    def _message_query():
        return select(M, UserModel.name.label("sender_name")).join(UserModel, UserModel.id == M.sender_user_id)

    async def _with_files(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        ids = [message.id for message in messages if message.id is not None]
        if ids:
            files = (await self._session.execute(
                select(SupportChatAttachmentModel)
                .where(SupportChatAttachmentModel.message_id.in_(ids))
                .order_by(SupportChatAttachmentModel.created_at)
            )).scalars().all()
            by_id = {message.id: message for message in messages}
            for file in files:
                by_id[file.message_id].attachments.append(self._to_attachment(file))
        return messages

    async def add_message(self, message: ChatMessage) -> ChatMessage:
        model = M(
            room_id=message.room_id, sender_user_id=message.sender_user_id, body=message.body,
            client_request_id=message.client_request_id,
        )
        self._session.add(model)
        await self._session.flush()
        row = (await self._session.execute(self._message_query().where(M.id == model.id))).first()
        return self._to_message(row)

    async def add_attachment(self, attachment: ChatAttachment) -> None:
        self._session.add(
            SupportChatAttachmentModel(
                id=attachment.id, message_id=attachment.message_id, uploaded_by=attachment.uploaded_by,
                file_name=attachment.file_name, mime_type=attachment.mime_type, size_bytes=attachment.size_bytes,
                storage_key=attachment.storage_key,
            )
        )
        await self._session.flush()

    async def get_message(self, message_id: int) -> ChatMessage | None:
        row = (await self._session.execute(self._message_query().where(M.id == message_id))).first()
        if row is None:
            return None
        return (await self._with_files([self._to_message(row)]))[0]

    async def find_by_client_request(self, room_id: UUID, sender_id: UUID, client_request_id: str) -> ChatMessage | None:
        row = (await self._session.execute(
            self._message_query().where(
                M.room_id == room_id, M.sender_user_id == sender_id, M.client_request_id == client_request_id,
            )
        )).first()
        if row is None:
            return None
        return (await self._with_files([self._to_message(row)]))[0]

    async def list_messages(self, room_id: UUID, *, after_id: int | None, limit: int) -> list[ChatMessage]:
        """Oldest first. Without `after_id`: the latest `limit`; with it: what came after it."""
        stmt = self._message_query().where(M.room_id == room_id)
        if after_id is None:
            rows = (await self._session.execute(stmt.order_by(M.id.desc()).limit(limit))).all()
            rows.reverse()
        else:
            rows = (await self._session.execute(stmt.where(M.id > after_id).order_by(M.id).limit(limit))).all()
        return await self._with_files([self._to_message(row) for row in rows])

    async def latest_message_id(self, room_id: UUID) -> int:
        return int(await self._session.scalar(select(func.max(M.id)).where(M.room_id == room_id)) or 0)

    async def mark_deleted(self, message_id: int, when: datetime) -> list[str]:
        """Blank the message, drop its file rows and return their storage keys (removed after commit)."""
        files = (await self._session.execute(
            select(SupportChatAttachmentModel).where(SupportChatAttachmentModel.message_id == message_id)
        )).scalars().all()
        keys = [file.storage_key for file in files]
        await self._session.execute(delete(SupportChatAttachmentModel).where(SupportChatAttachmentModel.message_id == message_id))
        await self._session.execute(
            update(M).where(M.id == message_id).values(body="", deleted_at=when).execution_options(synchronize_session=False)
        )
        return keys

    async def get_attachment(self, attachment_id: UUID) -> ChatAttachment | None:
        model = await self._session.get(SupportChatAttachmentModel, attachment_id)
        return self._to_attachment(model) if model else None

    # ------------------------------------------------------------ read marks and counts

    async def set_last_read(self, room_id: UUID, user_id: UUID, message_id: int) -> bool:
        """Move the read mark forward; True when it moved."""
        row = await self._session.get(R, (room_id, user_id))
        if row is None:
            self._session.add(R(room_id=room_id, user_id=user_id, last_read_id=message_id))
            await self._session.flush()
            return message_id > 0
        if message_id <= row.last_read_id:
            return False
        row.last_read_id = message_id
        await self._session.flush()
        return True

    async def touch_last_seen(self, user_id: UUID, at: datetime) -> None:
        row = await self._session.get(SupportPresenceModel, user_id)
        if row is None:
            self._session.add(SupportPresenceModel(user_id=user_id, last_seen_at=at))
        else:
            row.last_seen_at = at
        await self._session.flush()

    async def last_seen(self, user_ids: list[UUID]) -> dict[UUID, datetime]:
        if not user_ids:
            return {}
        rows = (await self._session.execute(
            select(SupportPresenceModel.user_id, SupportPresenceModel.last_seen_at)
            .where(SupportPresenceModel.user_id.in_(user_ids))
        )).all()
        return {row[0]: row[1] for row in rows}

    async def unread_by_room(self, user_id: UUID, room_ids: list[UUID]) -> dict[UUID, int]:
        if not room_ids:
            return {}
        rows = (await self._session.execute(
            select(M.room_id, func.count(M.id))
            .outerjoin(R, and_(R.room_id == M.room_id, R.user_id == user_id))
            .where(
                M.room_id.in_(room_ids), M.sender_user_id != user_id, M.deleted_at.is_(None),
                M.id > func.coalesce(R.last_read_id, 0),
            )
            .group_by(M.room_id)
        )).all()
        return {row[0]: int(row[1]) for row in rows}

    async def last_message_at(self, room_ids: list[UUID]) -> dict[UUID, datetime]:
        if not room_ids:
            return {}
        rows = (await self._session.execute(
            select(M.room_id, func.max(M.created_at)).where(M.room_id.in_(room_ids)).group_by(M.room_id)
        )).all()
        return {row[0]: row[1] for row in rows}
