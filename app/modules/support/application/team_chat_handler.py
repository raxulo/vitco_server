"""
Team Chat Handler (support upgrade, step 5)

The members of a support team chat with each other: one group room per team (every member who may use
team chat) and one room for each pair of teammates. Separate from the ticket conversation with a requester.

- needs `support.teamchat.use`; Super Admin has no team of its own and is not in the chat;
- a member reaches only their own team's group room and the rooms they are in; anything else looks like a
  room that does not exist;
- the team room is created the first time somebody opens the chat, a pair's room the first time one of
  them opens it;
- a message is written once (`client_request_id` makes a repeated send harmless), its sender can delete it
  (the row stays as "deleted", its files go once the deletion commits);
- every change is announced live to exactly the people in the room (`SupportEvent.audience`), never through
  ticket permissions. Chat text is not written to the audit log, only rooms created and messages deleted.

Python 3.13+
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.core.clock import now_naive_ist
from app.core.database.manager import DatabaseManager
from app.middleware.authentication import CurrentUser
from app.modules.support.application.attachment_service import AttachmentService
from app.modules.support.application.chat_command import SendChatMessageCommand
from app.modules.support.application.chat_dto import ChatContact, ChatOverview, ChatRoomPage, ChatRoomView
from app.modules.support.application.event_bus import EventBus
from app.modules.support.application.events import CHAT_DELETED, CHAT_MESSAGE, CHAT_READ, PRESENCE, SupportEvent
from app.modules.support.application.guard import SupportContext, SupportGuard
from app.modules.support.application.ticket_command import AddAttachmentCommand
from app.modules.support.application.validation import clean_text
from app.modules.support.domain.entities import AuditEntry, ChatAttachment, ChatMessage, ChatRoom, SupportMember
from app.modules.support.domain.enums import AuditAction, ChatRoomKind
from app.modules.support.domain.exceptions import (
    ChatRoomNotFoundException,
    InvalidChatPartnerException,
    MessageNotFoundException,
    SupportAccessDeniedException,
    SupportPermissionDeniedException,
    SupportValidationException,
)
from app.modules.support.domain.irepository import ISupportRepository
from app.modules.support.domain.permissions import SupportPermission
from app.modules.support.infrastructure.chat_repository import ChatRepository

MAX_BODY = 4000
MAX_MESSAGES = 200


def team_key(team_id: UUID) -> str:
    return f"team:{team_id}"


def direct_key(first: UUID, second: UUID) -> str:
    low, high = sorted((str(first), str(second)))
    return f"dm:{low}:{high}"


def _can_chat(member: SupportMember) -> bool:
    return member.is_active and (member.is_manager or SupportPermission.TEAMCHAT_USE in member.permissions)


def status_label(online: bool, last_seen: datetime | None, now: datetime) -> str:
    """What the chat shows next to a teammate: "Online", "Last seen today at 6:12 PM", "Offline"."""
    if online:
        return "Online"
    if last_seen is None:
        return "Offline"
    clock = last_seen.strftime("%I:%M %p").lstrip("0")
    days = (now.date() - last_seen.date()).days
    if days == 0:
        return f"Last seen today at {clock}"
    if days == 1:
        return f"Last seen yesterday at {clock}"
    return f"Last seen {last_seen.strftime('%d %b')} at {clock}"


def _request_id(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > 64:
        raise SupportValidationException("Request id must be at most 64 characters.")
    return text


class TeamChatHandler:

    __slots__ = ("_database", "_chat", "_support", "_guard", "_attachments", "_events", "_online")

    def __init__(
        self,
        *,
        database: DatabaseManager,
        chat: ChatRepository,
        support: ISupportRepository,
        attachments: AttachmentService,
        events: EventBus | None = None,
        online: Callable[[UUID], Awaitable[bool]] | None = None,
    ) -> None:
        self._database = database
        self._chat = chat
        self._support = support
        self._guard = SupportGuard(support)
        self._attachments = attachments
        self._events = events or EventBus()
        self._online = online

    # ------------------------------------------------------------ helpers

    async def _ctx(self, actor: CurrentUser | None) -> SupportContext:
        ctx = await self._guard.resolve(actor)
        if ctx.member is None:
            raise SupportPermissionDeniedException()          # Super Admin has no team to chat in
        ctx.require(SupportPermission.TEAMCHAT_USE)
        return ctx

    async def _audit(self, ctx: SupportContext, action: AuditAction, room: ChatRoom, **meta: Any) -> None:
        await self._support.add_audit(
            AuditEntry(
                actor_id=ctx.user_id, action=str(action), entity="chat_room", entity_id=str(room.id),
                team_id=room.team_id, meta={"kind": room.kind.value, **meta},
            )
        )

    async def _room_or_create(self, ctx: SupportContext, room: ChatRoom) -> ChatRoom:
        stored, created = await self._chat.add_room(room)
        if created:
            await self._audit(ctx, AuditAction.CHAT_ROOM_CREATED, stored)
        return stored

    async def _team_room(self, ctx: SupportContext) -> ChatRoom:
        existing = await self._chat.get_room_by_key(team_key(ctx.team_id))
        if existing is not None:
            return existing
        return await self._room_or_create(
            ctx, ChatRoom(id=uuid4(), kind=ChatRoomKind.TEAM, team_id=ctx.team_id, room_key=team_key(ctx.team_id)),
        )

    async def _room_for(self, ctx: SupportContext, room_id: UUID) -> ChatRoom:
        """The room if this member is in it; anything else looks like a room that does not exist."""
        room = await self._chat.get_room(room_id)
        if room is None or room.team_id != ctx.team_id:
            raise ChatRoomNotFoundException()
        if room.kind is ChatRoomKind.DIRECT and ctx.user_id not in (room.user_a, room.user_b):
            raise ChatRoomNotFoundException()
        return room

    async def _team_members(self, team_id: UUID) -> list[SupportMember]:
        members, _total = await self._support.list_members(team_id, search=None, limit=200, offset=0)
        return [member for member in members if _can_chat(member)]

    async def _audience(self, room: ChatRoom) -> list[str]:
        if room.kind is ChatRoomKind.DIRECT:
            return [str(room.user_a), str(room.user_b)]
        return [str(member.user_id) for member in await self._team_members(room.team_id)]

    async def _is_online(self, user_id: UUID) -> bool:
        return bool(self._online and await self._online(user_id))

    def _emit(self, kind: str, room: ChatRoom, audience: list[str], **data: Any) -> None:
        self._events.after_commit(
            self._database.session,
            SupportEvent(
                type=kind, ticket_id="", team_id=str(room.team_id), public=False, audience=audience,
                data={"room_id": str(room.id), **data},
            ),
        )

    # ------------------------------------------------------------ rooms

    async def overview(self, actor: CurrentUser | None) -> ChatOverview:
        """The team room and every teammate the member can chat with, with unread counts."""
        async with self._database.transaction():
            ctx = await self._ctx(actor)
            team = await self._team_room(ctx)
            directs = {room.other_user(ctx.user_id): room for room in await self._chat.list_direct_rooms(ctx.user_id, ctx.team_id)}
            ids = [team.id, *(room.id for room in directs.values())]
            unread = await self._chat.unread_by_room(ctx.user_id, ids)
            latest = await self._chat.last_message_at(ids)
            people = [member for member in await self._team_members(ctx.team_id) if member.user_id != ctx.user_id]
            seen = await self._chat.last_seen([member.user_id for member in people])
            now = now_naive_ist()
            online = {member.user_id: await self._is_online(member.user_id) for member in people}
            contacts = [
                ChatContact(
                    user_id=member.user_id, name=member.name, role_label=member.role_name or "Member",
                    room_id=directs[member.user_id].id if member.user_id in directs else None,
                    unread=unread.get(directs[member.user_id].id, 0) if member.user_id in directs else 0,
                    last_at=latest.get(directs[member.user_id].id) if member.user_id in directs else None,
                    online=online[member.user_id],
                    status_label=status_label(online[member.user_id], seen.get(member.user_id), now),
                )
                for member in people
            ]
            # People you talk to most recently first, then the rest by name
            contacts.sort(key=lambda c: (c.last_at is None, -(c.last_at.timestamp() if c.last_at else 0), c.name.lower()))
            name = ctx.member.team_name or "Team"
            return ChatOverview(
                team=ChatRoomView(room=team, title=name, unread=unread.get(team.id, 0), last_at=latest.get(team.id)),
                contacts=contacts,
            )

    async def open_direct(self, user_id: UUID, actor: CurrentUser | None) -> ChatRoom:
        """The room of the member and one teammate; made the first time."""
        async with self._database.transaction():
            ctx = await self._ctx(actor)
            other = await self._support.get_member_by_user(user_id)
            if (
                user_id == ctx.user_id or other is None or other.team_id != ctx.team_id or not _can_chat(other)
            ):
                raise InvalidChatPartnerException()
            low, high = sorted((ctx.user_id, user_id), key=str)
            return await self._room_or_create(
                ctx,
                ChatRoom(
                    id=uuid4(), kind=ChatRoomKind.DIRECT, team_id=ctx.team_id,
                    room_key=direct_key(ctx.user_id, user_id), user_a=low, user_b=high,
                ),
            )

    async def open_room(self, room_id: UUID, actor: CurrentUser | None) -> ChatRoomPage:
        """The room with its latest messages (200 at most)."""
        async with self._database.transaction():
            ctx = await self._ctx(actor)
            room = await self._room_for(ctx, room_id)
            messages = await self._chat.list_messages(room.id, after_id=None, limit=MAX_MESSAGES)
            return ChatRoomPage(
                view=await self._view(ctx, room), messages=messages, last_message_id=messages[-1].id if messages else 0,
            )

    async def _view(self, ctx: SupportContext, room: ChatRoom) -> ChatRoomView:
        if room.kind is ChatRoomKind.TEAM:
            title = ctx.member.team_name or "Team"
        else:
            other = await self._support.get_member_by_user(room.other_user(ctx.user_id))
            title = other.name if other else "Teammate"
        unread = await self._chat.unread_by_room(ctx.user_id, [room.id])
        view = ChatRoomView(room=room, title=title, unread=unread.get(room.id, 0))
        if room.kind is ChatRoomKind.DIRECT:
            other_id = room.other_user(ctx.user_id)
            view.other_user_id = other_id
            view.online = await self._is_online(other_id)
            seen = (await self._chat.last_seen([other_id])).get(other_id)
            view.status_label = status_label(view.online, seen, now_naive_ist())
        return view

    # ------------------------------------------------------------ messages

    async def list_messages(self, room_id: UUID, after_id: int | None, actor: CurrentUser | None) -> list[ChatMessage]:
        async with self._database.transaction():
            ctx = await self._ctx(actor)
            room = await self._room_for(ctx, room_id)
            return await self._chat.list_messages(room.id, after_id=after_id, limit=MAX_MESSAGES)

    async def send(self, command: SendChatMessageCommand, actor: CurrentUser | None) -> ChatMessage:
        text = (command.body or "").strip()
        has_file = bool(command.data)
        if not text and not has_file:
            raise SupportValidationException("Write a message or choose a file.")
        if text:
            text = clean_text(text, label="Message", maximum=MAX_BODY)
        request_id = _request_id(command.client_request_id)
        async with self._database.transaction() as session:
            ctx = await self._ctx(actor)
            room = await self._room_for(ctx, command.room_id)
            if request_id:
                repeated = await self._chat.find_by_client_request(room.id, ctx.user_id, request_id)
                if repeated is not None:
                    return repeated
            message = await self._chat.add_message(
                ChatMessage(room_id=room.id, sender_user_id=ctx.user_id, body=text, client_request_id=request_id)
            )
            if has_file:
                # The files of a room are stored under the room's id, the way a ticket's are under the ticket's
                stored = await self._attachments.store(
                    session, room.id,
                    AddAttachmentCommand(
                        ticket_id=room.id, file_name=command.file_name or "attachment",
                        content_type=command.content_type, data=command.data,
                    ),
                )
                attachment = ChatAttachment(
                    id=stored.id, message_id=message.id, uploaded_by=ctx.user_id, file_name=stored.file_name,
                    mime_type=stored.mime_type, size_bytes=stored.size_bytes, storage_key=stored.storage_key,
                )
                await self._chat.add_attachment(attachment)
                message.attachments.append(attachment)
            await self._chat.set_last_read(room.id, ctx.user_id, message.id)          # your own message is read
            self._emit(
                CHAT_MESSAGE, room, await self._audience(room), message_id=message.id, sender_id=str(ctx.user_id),
                sender_name=message.sender_name or "", room_kind=room.kind.value,
            )
            return message

    async def delete_message(self, room_id: UUID, message_id: int, actor: CurrentUser | None) -> ChatMessage:
        async with self._database.transaction() as session:
            ctx = await self._ctx(actor)
            room = await self._room_for(ctx, room_id)
            message = await self._chat.get_message(message_id)
            if message is None or message.room_id != room.id:
                raise MessageNotFoundException()
            if message.sender_user_id != ctx.user_id:
                raise SupportPermissionDeniedException()          # only the sender deletes
            if message.is_deleted:
                return message
            keys = await self._chat.mark_deleted(message.id, now_naive_ist())
            self._attachments.remove_after_commit(session, keys)
            await self._audit(ctx, AuditAction.CHAT_MESSAGE_DELETED, room, message_id=message.id)
            self._emit(CHAT_DELETED, room, await self._audience(room), message_id=message.id)
            return await self._chat.get_message(message.id) or message

    async def mark_read(self, room_id: UUID, actor: CurrentUser | None) -> None:
        async with self._database.transaction():
            ctx = await self._ctx(actor)
            room = await self._room_for(ctx, room_id)
            latest = await self._chat.latest_message_id(room.id)
            if latest and await self._chat.set_last_read(room.id, ctx.user_id, latest):
                # Tell the member's other open pages, so their badge falls too
                self._emit(CHAT_READ, room, [str(ctx.user_id)])

    # ------------------------------------------------------------ badge, files, typing

    async def unread_total(self, ctx: SupportContext) -> int:
        """Unread messages across the member's rooms (0 for anyone outside team chat)."""
        if ctx.member is None or not ctx.has(SupportPermission.TEAMCHAT_USE):
            return 0
        async with self._database.transaction():
            rooms = list(await self._chat.list_direct_rooms(ctx.user_id, ctx.team_id))
            team = await self._chat.get_room_by_key(team_key(ctx.team_id))
            ids = [room.id for room in rooms] + ([team.id] if team else [])
            return sum((await self._chat.unread_by_room(ctx.user_id, ids)).values())

    async def open_attachment(self, attachment_id: UUID, actor: CurrentUser | None) -> tuple[ChatAttachment, Path]:
        async with self._database.transaction():
            ctx = await self._ctx(actor)
            attachment = await self._chat.get_attachment(attachment_id)
            message = await self._chat.get_message(attachment.message_id) if attachment else None
            if attachment is None or message is None:
                raise ChatRoomNotFoundException()
            await self._room_for(ctx, message.room_id)
        return attachment, self._attachments.path_of(attachment)

    async def announce_presence(self, actor: CurrentUser | None, online: bool) -> None:
        """Tell the teammates that this member came online or went offline; going offline also stores "last seen"."""
        try:
            async with self._database.transaction():
                ctx = await self._ctx(actor)
                now = now_naive_ist()
                await self._chat.touch_last_seen(ctx.user_id, now)
                audience = [str(m.user_id) for m in await self._team_members(ctx.team_id) if m.user_id != ctx.user_id]
        except (SupportPermissionDeniedException, SupportAccessDeniedException):
            return                                  # Super Admin, or someone outside team chat: nothing to announce
        if audience:
            await self._events.publish(SupportEvent(
                type=PRESENCE, ticket_id="", team_id=str(ctx.team_id), public=False, audience=audience,
                data={"user_id": str(ctx.user_id), "online": online, "label": status_label(online, now, now)},
            ))

    async def typing_audience(self, actor: CurrentUser | None, room_id: UUID) -> list[str] | None:
        """Who should see "is typing" for this room (not the typist), or None when the user is not in it."""
        try:
            async with self._database.transaction():
                ctx = await self._ctx(actor)
                room = await self._room_for(ctx, room_id)
                return [user for user in await self._audience(room) if user != str(ctx.user_id)]
        except (ChatRoomNotFoundException, SupportPermissionDeniedException, SupportAccessDeniedException):
            return None
