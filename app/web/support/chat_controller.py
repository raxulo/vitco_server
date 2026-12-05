"""
Support team chat screens (support upgrade, step 5)

GET  /support/chat                                  the team room
GET  /support/chat/with/{user_id}                   the room with one teammate (made the first time)
GET  /support/chat/rooms/{room_id}                  a room and its conversation
POST /support/chat/rooms/{room_id}/messages         send text and/or a file
POST /support/chat/rooms/{room_id}/messages/{id}/delete
POST /support/chat/rooms/{room_id}/read
GET  /support/chat/attachments/{id}                 a file of a room the member is in

The page sends and deletes through `fetch` (header `X-SP-Fetch`) and gets JSON back; without JavaScript the
same forms redirect to the room.

Python 3.13+
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, Response

from app.core.clock import now_naive_ist
from app.core.exceptions.base import ApplicationException
from app.modules.dependencies import GetHandler
from app.modules.support.application.chat_command import SendChatMessageCommand
from app.modules.support.domain.exceptions import (
    ChatRoomNotFoundException,
    SupportAccessDeniedException,
    SupportPermissionDeniedException,
)
from app.modules.support.domain.permissions import SupportPermission
from app.web.framework.renderer import Renderer
from app.web.support.forms import error_message
from app.web.support.portal import SupportPortal


def _when(value: datetime | None, now: datetime) -> str:
    if value is None:
        return ""
    if value.date() == now.date():
        return value.strftime("%I:%M %p").lstrip("0")
    return value.strftime("%d %b, %I:%M %p")


def _wants_json(request: Request) -> bool:
    return request.headers.get("X-SP-Fetch") == "1"


class SupportChatController:

    @staticmethod
    async def _guarded(request: Request):
        """(context, None) for a member in team chat, else (None, the response to send)."""
        try:
            ctx = await SupportPortal.context(request)
        except SupportAccessDeniedException:
            return None, SupportPortal.denied()
        if ctx.member is None or not ctx.has(SupportPermission.TEAMCHAT_USE):
            return None, Renderer.redirect("/support")
        return ctx, None

    @classmethod
    async def home(cls, request: Request):
        ctx, response = await cls._guarded(request)
        if response is not None:
            return response
        overview = await GetHandler.team_chat_handler(request).overview(request.state.user)
        return Renderer.redirect(f"/support/chat/rooms/{overview.team.room.id}")

    @classmethod
    async def with_user(cls, request: Request, user_id: UUID):
        ctx, response = await cls._guarded(request)
        if response is not None:
            return response
        try:
            room = await GetHandler.team_chat_handler(request).open_direct(user_id, request.state.user)
        except ApplicationException:
            return Renderer.redirect("/support/chat?notice=partner")
        return Renderer.redirect(f"/support/chat/rooms/{room.id}")

    @classmethod
    async def room_page(cls, request: Request, room_id: UUID):
        ctx, response = await cls._guarded(request)
        if response is not None:
            return response
        handler = GetHandler.team_chat_handler(request)
        user = request.state.user
        try:
            page = await handler.open_room(room_id, user)
            # A live refresh (X-SP-Live) is the page looking at itself, not the member reading
            if request.headers.get("X-SP-Live") != "1" and page.messages:
                await handler.mark_read(room_id, user)
                page.view.unread = 0
            overview = await handler.overview(user)
        except ChatRoomNotFoundException:
            return Renderer.redirect("/support/chat")
        now = now_naive_ist()
        messages = [
            {
                "message": message, "mine": message.sender_user_id == ctx.user_id,
                "when": _when(message.created_at, now),
            }
            for message in page.messages
        ]
        return await SupportPortal.page(
            request, template="support/pages/chat/room.html", title="Team chat", active="chat", ctx=ctx,
            model={
                "overview": overview, "view": page.view, "messages": messages, "last_message_id": page.last_message_id,
                "room_id": room_id, "me": ctx.user_id, "new_request_id": uuid4().hex,
                "notice": request.query_params.get("notice"), "error": request.query_params.get("error"),
            },
        )

    @classmethod
    async def post_message(cls, request: Request, room_id: UUID):
        ctx, response = await cls._guarded(request)
        if response is not None:
            return JSONResponse(status_code=403, content={"ok": False}) if _wants_json(request) else response
        form = await request.form()
        upload = form.get("file")
        has_file = bool(upload) and getattr(upload, "filename", "")
        error = None
        try:
            await GetHandler.team_chat_handler(request).send(
                SendChatMessageCommand(
                    room_id=room_id, body=str(form.get("body") or ""),
                    client_request_id=str(form.get("client_request_id") or "") or None,
                    file_name=upload.filename if has_file else None,
                    content_type=(upload.content_type or "") if has_file else "",
                    data=await upload.read() if has_file else b"",
                ),
                request.state.user,
            )
        except ChatRoomNotFoundException:
            return JSONResponse(status_code=404, content={"ok": False}) if _wants_json(request) else Renderer.redirect("/support/chat")
        except (ApplicationException, ValueError) as exc:
            error = error_message(exc)
        if _wants_json(request):
            return JSONResponse(content={"ok": error is None, "error": error}, headers={"Cache-Control": "no-store"})
        suffix = "" if error is None else "?error=" + quote(error)
        return Renderer.redirect(f"/support/chat/rooms/{room_id}{suffix}")

    @classmethod
    async def delete_message(cls, request: Request, room_id: UUID, message_id: int):
        ctx, response = await cls._guarded(request)
        if response is not None:
            return JSONResponse(status_code=403, content={"ok": False}) if _wants_json(request) else response
        ok = True
        try:
            await GetHandler.team_chat_handler(request).delete_message(room_id, message_id, request.state.user)
        except ChatRoomNotFoundException:
            return Renderer.redirect("/support/chat")
        except (ApplicationException, SupportPermissionDeniedException):
            ok = False
        if _wants_json(request):
            return JSONResponse(content={"ok": ok}, headers={"Cache-Control": "no-store"})
        return Renderer.redirect(f"/support/chat/rooms/{room_id}")

    @classmethod
    async def mark_read(cls, request: Request, room_id: UUID):
        ctx, response = await cls._guarded(request)
        if response is not None:
            return JSONResponse(status_code=403, content={"ok": False})
        try:
            await GetHandler.team_chat_handler(request).mark_read(room_id, request.state.user)
        except ChatRoomNotFoundException:
            return JSONResponse(status_code=404, content={"ok": False})
        return JSONResponse(content={"ok": True}, headers={"Cache-Control": "no-store"})

    @classmethod
    async def attachment(cls, request: Request, attachment_id: UUID):
        """A file of a chat room, shown inline for images; never cached and never guessed by the browser."""
        try:
            await SupportPortal.context(request)
            attachment, path = await GetHandler.team_chat_handler(request).open_attachment(
                attachment_id, request.state.user,
            )
        except (SupportAccessDeniedException, SupportPermissionDeniedException, ChatRoomNotFoundException):
            return Response(status_code=404)
        if not path.is_file():
            return Response(status_code=404)
        return FileResponse(
            path, media_type=attachment.mime_type, filename=attachment.file_name, content_disposition_type="inline",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )
