"""
Signature Rules

When a signature may be asked for. Pure Python: the handler calls these before writing anything.

- only while the ticket is in progress or resolved (the work is done or nearly done);
- one request at a time, and none once the requester has signed;
- a declined or cancelled request can be asked again.

Python 3.13+
"""

from __future__ import annotations

from app.modules.support.domain.enums import SignatureStatus, TicketStatus
from app.modules.support.domain.exceptions import InvalidSignatureStateException

REQUESTABLE_STATUSES = frozenset({TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED})


def can_request(ticket_status: TicketStatus, latest: SignatureStatus | None) -> bool:
    return ticket_status in REQUESTABLE_STATUSES and latest not in (SignatureStatus.PENDING, SignatureStatus.SIGNED)


def ensure_can_request(ticket_status: TicketStatus, latest: SignatureStatus | None) -> None:
    if latest is SignatureStatus.PENDING:
        raise InvalidSignatureStateException("A signature has already been asked for and is waiting.")
    if latest is SignatureStatus.SIGNED:
        raise InvalidSignatureStateException("The requester has already signed this ticket.")
    if ticket_status not in REQUESTABLE_STATUSES:
        raise InvalidSignatureStateException("Ask for a signature while the ticket is in progress or resolved.")
