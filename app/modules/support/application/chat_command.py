"""
Team chat commands (support upgrade, step 5)

Python 3.13+
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(slots=True, kw_only=True)
class SendChatMessageCommand:
    """A message with a text, a file or both; `client_request_id` makes a repeated send harmless."""

    room_id: UUID
    body: str = ""
    client_request_id: str | None = None
    file_name: str | None = None
    content_type: str = ""
    data: bytes = b""
