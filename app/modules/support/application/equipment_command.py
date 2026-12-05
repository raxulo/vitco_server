"""
Equipment commands (support upgrade, step 3)

Python 3.13+
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(slots=True, kw_only=True)
class AddEquipmentCommand:
    ticket_id: UUID
    name: str
    quantity: int = 1
    note: str | None = None


@dataclass(slots=True, kw_only=True)
class UpdateEquipmentCommand:
    ticket_id: UUID
    equipment_id: UUID
    name: str
    quantity: int = 1
    note: str | None = None


@dataclass(slots=True, kw_only=True)
class ReceiveEquipmentCommand:
    """The assigned member took the item; a note and one photo or PDF are the proof."""

    ticket_id: UUID
    equipment_id: UUID
    note: str | None = None
    file_name: str | None = None
    content_type: str = ""
    data: bytes = b""


@dataclass(slots=True, kw_only=True)
class RejectEquipmentCommand:
    ticket_id: UUID
    equipment_id: UUID
    reason: str
