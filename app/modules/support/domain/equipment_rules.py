"""
Equipment Rules

The legal moves of an equipment item. Pure Python: the handler calls these before writing anything.

    REQUESTED -> RECEIVED   the assigned member took it (note, optional photo)
    RECEIVED  -> APPROVED   the Manager confirms what was received
    RECEIVED  -> REJECTED   the Manager disagrees (a reason is kept)
    REJECTED  -> RECEIVED   the member sends proof again
    APPROVED  -> RETURNED   the member gave the equipment back

Python 3.13+
"""

from __future__ import annotations

from app.modules.support.domain.enums import EquipmentStatus as E
from app.modules.support.domain.exceptions import InvalidEquipmentTransitionException

TRANSITIONS: dict[E, frozenset[E]] = {
    E.REQUESTED: frozenset({E.RECEIVED}),
    E.RECEIVED: frozenset({E.APPROVED, E.REJECTED}),
    E.REJECTED: frozenset({E.RECEIVED}),
    E.APPROVED: frozenset({E.RETURNED}),
    E.RETURNED: frozenset(),
}

# Name, quantity and note can change only before the member has taken anything
EDITABLE = frozenset({E.REQUESTED})


def ensure_move(current: E, target: E) -> None:
    if target not in TRANSITIONS.get(current, frozenset()):
        raise InvalidEquipmentTransitionException(
            f"An item that is {current.label.lower()} cannot be marked {target.label.lower()}."
        )


def ensure_editable(current: E) -> None:
    if current not in EDITABLE:
        raise InvalidEquipmentTransitionException("Only an item nobody has taken yet can be changed or removed.")
