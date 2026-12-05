"""
Team chat views (support upgrade, step 5)

Python 3.13+
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from app.modules.support.domain.entities import ChatMessage, ChatRoom


@dataclass(slots=True, kw_only=True)
class ChatRoomView:
    room: ChatRoom
    title: str
    unread: int = 0
    last_at: datetime | None = None
    # A direct room only: the other person
    other_user_id: UUID | None = None
    online: bool = False
    status_label: str = ""


@dataclass(slots=True, kw_only=True)
class ChatContact:
    """A teammate the member can chat with; `room_id` is None until the first message opens the room."""

    user_id: UUID
    name: str
    role_label: str
    room_id: UUID | None = None
    unread: int = 0
    last_at: datetime | None = None
    online: bool = False
    status_label: str = ""          # "Online", "Last seen today at 6:12 PM" or "Offline"


@dataclass(slots=True, kw_only=True)
class ChatOverview:
    team: ChatRoomView
    contacts: list[ChatContact] = field(default_factory=list)


@dataclass(slots=True, kw_only=True)
class ChatRoomPage:
    """One open room with its messages, ready for the screen."""

    view: ChatRoomView
    messages: list[ChatMessage] = field(default_factory=list)
    last_message_id: int = 0
