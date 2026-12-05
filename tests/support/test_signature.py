"""
Requester signature (support upgrade, step 4): staff ask, the requester draws a signature in the app
and sends a PNG, staff see it highlighted on the ticket.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from uuid import uuid4

import pytest

from app.modules.administration.domain.enums import Role
from app.modules.support.application.events import SupportEvent
from app.modules.support.application.signature_handler import SignatureHandler
from app.modules.support.application.ticket_command import AssignTicketCommand, ChangeStatusCommand
from app.modules.support.domain import signature_rules
from app.modules.support.domain.enums import EventType, SignatureStatus as SS, TicketStatus as T
from app.modules.support.domain.exceptions import (
    InvalidSignatureStateException,
    SignatureRequestNotFoundException,
    SupportPermissionDeniedException,
    TicketNotFoundException,
)
from app.modules.support.domain.permissions import ASSIGNABLE_PERMISSIONS, PERMISSION_GROUPS, ROLE_TEMPLATES, SupportPermission as P
from app.modules.support.infrastructure.models import SupportRoleModel
from tests.support.test_foundation import _make_member, _make_team
from tests.support.test_ticket_screens import PNG, _get, _post, _redirect, portal  # noqa: F401
from tests.support.test_tickets import _audit_count, _team_ticket, desk  # noqa: F401  (desk is a fixture)

BASE = "/api/v1/support"


@pytest.fixture
async def world(desk, token_for):
    """A ticket assigned to a Technical Support member and moved to IN_PROGRESS."""
    from app.main import app

    team, manager, ticket, requester = await _team_ticket(desk)
    worker, worker_actor = await _make_member(desk, manager, "Technical Support")
    await desk.tickets.assign(AssignTicketCommand(ticket_id=ticket.id, assignee_user_id=worker.user_id), manager)
    await desk.tickets.change_status(ChangeStatusCommand(ticket_id=ticket.id, status=T.IN_PROGRESS), manager)
    return type("World", (), {
        "desk": desk, "team": team, "manager": manager, "ticket": ticket, "requester": requester,
        "worker": worker, "worker_actor": worker_actor,
        "headers": token_for(requester.id, Role.FARMER),
        "signatures": app.state.application.container.resolve(SignatureHandler),
        "token_for": staticmethod(token_for),
    })


def _png(name="signature.png"):
    return {"file": (name, PNG, "image/png")}


async def _sign(world, api, **kwargs):
    return await api.post(f"{BASE}/tickets/{world.ticket.id}/signature-request/sign", headers=world.headers, **({"files": _png()} | kwargs))


# ---------------------------------------------------------- rules (no database)

def test_when_a_signature_may_be_asked_for():
    assert signature_rules.can_request(T.IN_PROGRESS, None)
    assert signature_rules.can_request(T.RESOLVED, SS.DECLINED)
    assert signature_rules.can_request(T.IN_PROGRESS, SS.CANCELLED)
    assert not signature_rules.can_request(T.IN_PROGRESS, SS.PENDING)
    assert not signature_rules.can_request(T.RESOLVED, SS.SIGNED)
    for status in (T.NEW, T.ASSIGNED, T.WAITING_ON_USER, T.ESCALATED, T.CLOSED, T.REOPENED):
        assert not signature_rules.can_request(status, None)
        with pytest.raises(InvalidSignatureStateException):
            signature_rules.ensure_can_request(status, None)


def test_the_permission_is_assignable_listed_and_only_technical_support_has_it():
    assert P.TICKET_REQUEST_SIGNATURE in ASSIGNABLE_PERMISSIONS
    assert P.TICKET_REQUEST_SIGNATURE in {p for _title, items in PERMISSION_GROUPS for p, _help in items}
    assert [name for name, perms in ROLE_TEMPLATES.items() if P.TICKET_REQUEST_SIGNATURE in perms] == ["Technical Support"]


def test_the_requester_hears_about_a_signature_but_no_staff_detail():
    event = SupportEvent(
        type="ticket.updated", ticket_id=str(uuid4()), ticket_no="TS-1", requester_id=str(uuid4()),
        assigned_to=str(uuid4()), data={"change": "signature", "signature": "PENDING", "staff_only": "x"},
    )
    assert event.for_requester()["data"] == {"change": "signature", "signature": "PENDING"}


# ---------------------------------------------------------- the flow

async def test_ask_sign_and_see_the_signature(world, api):
    asked = await world.signatures.request(world.ticket.id, world.worker_actor)
    assert asked.status is SS.PENDING and asked.requested_by_name == world.worker.name

    detail = (await api.get(f"{BASE}/tickets/{world.ticket.id}", headers=world.headers)).json()["data"]
    assert detail["signature_request"]["status"] == "PENDING" and detail["signature_request"]["can_sign"] is True
    assert detail["signature_request"]["signature_url"] is None

    response = await _sign(world, api)
    assert response.status_code == 200, response.text
    body = response.json()["data"]
    assert body["status"] == "SIGNED" and body["can_sign"] is False and body["signer_name"]
    assert body["signature_url"].startswith(f"{BASE}/attachments/")

    # Staff see who signed, when, and the file
    latest = await world.signatures.latest_for_ticket(world.ticket.id, world.worker_actor)
    assert latest.status is SS.SIGNED and latest.signature is not None and latest.signature.mime_type == "image/png"
    assert latest.signer_name == body["signer_name"] and latest.responded_at is not None
    assert latest.signature.signature_request_id == latest.id

    for action in ("requested", "signed"):
        assert await _audit_count(world.desk, f"signature.{action}", world.ticket.id) == 1
    events = (await world.desk.tickets.get_for_staff(world.ticket.id, world.manager)).events
    kinds = [e.event_type for e in events if e.event_type.value.startswith("SIGNATURE")]
    assert kinds == [EventType.SIGNATURE_REQUESTED, EventType.SIGNATURE_SIGNED]
    assert not any(e.is_public for e in events if e.event_type.value.startswith("SIGNATURE"))

    # The requester gets their own signature back; another requester does not
    file_url = body["signature_url"]
    assert (await api.get(file_url, headers=world.headers)).status_code == 200
    stranger = await world.desk.requester()
    assert (await api.get(file_url, headers=world.token_for(stranger.id, Role.FARMER))).status_code == 404

    # Signed once: no second request
    with pytest.raises(InvalidSignatureStateException):
        await world.signatures.request(world.ticket.id, world.worker_actor)


async def test_declining_cancelling_and_asking_again(world, api):
    await world.signatures.request(world.ticket.id, world.worker_actor)
    with pytest.raises(InvalidSignatureStateException):                    # one at a time
        await world.signatures.request(world.ticket.id, world.worker_actor)

    declined = await api.post(
        f"{BASE}/tickets/{world.ticket.id}/signature-request/decline", headers=world.headers, json={"reason": "Not fixed yet"},
    )
    assert declined.status_code == 200 and declined.json()["data"]["status"] == "DECLINED"
    assert declined.json()["data"]["declined_reason"] == "Not fixed yet"
    assert (await _sign(world, api)).status_code == 404                    # nothing is waiting any more

    await world.signatures.request(world.ticket.id, world.worker_actor)    # asked again
    cancelled = await world.signatures.cancel(world.ticket.id, world.worker_actor)
    assert cancelled.status is SS.CANCELLED
    with pytest.raises(SignatureRequestNotFoundException):
        await world.signatures.cancel(world.ticket.id, world.worker_actor)
    assert (await api.get(f"{BASE}/tickets/{world.ticket.id}/signature-request", headers=world.headers)).json()["data"]["can_sign"] is False


async def test_only_in_progress_or_resolved_tickets_and_only_with_the_permission(world):
    chat_agent, chat_actor = await _make_member(world.desk, world.manager, "Chat Agent")   # no signature permission
    await world.desk.tickets.assign(AssignTicketCommand(ticket_id=world.ticket.id, assignee_user_id=chat_agent.user_id), world.manager)
    with pytest.raises(SupportPermissionDeniedException):
        await world.signatures.request(world.ticket.id, chat_actor)

    _team, _manager, other, _req = await _team_ticket(world.desk)      # another ticket, still NEW
    with pytest.raises(TicketNotFoundException):
        await world.signatures.request(other.id, world.worker_actor)   # not theirs to see
    await world.desk.tickets.change_status(ChangeStatusCommand(ticket_id=world.ticket.id, status=T.RESOLVED), world.manager)
    assert (await world.signatures.request(world.ticket.id, world.manager)).status is SS.PENDING   # resolved is fine

    _other_team, other_manager = await _make_team(world.desk)
    with pytest.raises(TicketNotFoundException):
        await world.signatures.cancel(world.ticket.id, other_manager)


async def test_a_ticket_that_is_not_started_cannot_ask(desk):
    team, manager, ticket, _requester = await _team_ticket(desk)
    from app.main import app

    handler = app.state.application.container.resolve(SignatureHandler)
    with pytest.raises(InvalidSignatureStateException):
        await handler.request(ticket.id, manager)


# ---------------------------------------------------------- what the app may send

@pytest.mark.parametrize("name, content, mime", [
    pytest.param("sig.jpg", bytes.fromhex("ffd8ff") + bytes(64), "image/jpeg", id="jpeg"),
    pytest.param("sig.png", b"not really a png", "image/png", id="fake-png"),
    pytest.param("sig.png", b"", "image/png", id="empty"),
    pytest.param("sig.png", PNG + bytes(1024 * 1024 + 1), "image/png", id="over-1mb"),
])
async def test_only_a_real_small_png_is_accepted(world, api, name, content, mime):
    await world.signatures.request(world.ticket.id, world.worker_actor)
    response = await _sign(world, api, files={"file": (name, content, mime)})
    assert response.status_code == 422, response.text
    assert (await world.signatures.latest_for_ticket(world.ticket.id, world.manager)).status is SS.PENDING


async def test_signing_needs_a_waiting_request_on_my_own_ticket(world, api):
    assert (await _sign(world, api)).status_code == 404                           # nothing asked yet
    await world.signatures.request(world.ticket.id, world.worker_actor)
    stranger = await world.desk.requester()
    other = world.token_for(stranger.id, Role.FARMER)
    assert (await api.post(f"{BASE}/tickets/{world.ticket.id}/signature-request/sign", headers=other, files=_png())).status_code == 404
    assert (await api.get(f"{BASE}/tickets/{world.ticket.id}/signature-request", headers=other)).status_code == 404
    assert (await api.post(f"{BASE}/tickets/{world.ticket.id}/signature-request/sign", files=_png())).status_code == 401


async def test_a_ticket_nobody_asked_shows_no_signature(world, api):
    response = await api.get(f"{BASE}/tickets/{world.ticket.id}/signature-request", headers=world.headers)
    assert response.status_code == 200 and response.json()["data"] is None
    detail = (await api.get(f"{BASE}/tickets/{world.ticket.id}", headers=world.headers)).json()["data"]
    assert detail["signature_request"] is None


# ---------------------------------------------------------- the portal

async def test_the_signature_card_and_highlight_on_the_ticket_page(api, portal, token_for):  # noqa: F811
    path = f"/support/tickets/{portal.ticket.id}"
    await portal.desk.tickets.assign(
        AssignTicketCommand(ticket_id=portal.ticket.id, assignee_user_id=portal.tech_member.user_id), portal.manager_actor,
    )
    # Not started yet: no button
    assert f"{path}/signature/request" not in (await _get(api, path, portal.tech)).text
    await portal.desk.tickets.change_status(
        ChangeStatusCommand(ticket_id=portal.ticket.id, status=T.IN_PROGRESS), portal.manager_actor,
    )
    page = (await _get(api, path, portal.tech)).text
    assert f"{path}/signature/request" in page and "Request signature" in page

    asked = await _post(api, f"{path}/signature/request", portal.tech)
    assert _redirect(asked) == f"{path}?notice=signature_requested"
    page = (await _get(api, path, portal.tech)).text
    assert "Waiting for" in page and f"{path}/signature/cancel" in page and f"{path}/signature/request" not in page
    twice = await _post(api, f"{path}/signature/request", portal.tech)
    assert _redirect(twice) == f"{path}?notice=refused"

    # Viewer cannot ask
    assert _redirect(await _post(api, f"{path}/signature/request", portal.viewer)) == f"{path}?notice=denied"

    sign = await api.post(
        f"/api/v1/support/tickets/{portal.ticket.id}/signature-request/sign",
        headers=token_for(portal.requester.id, Role.FARMER), files=_png(),
    )
    assert sign.status_code == 200, sign.text
    page = (await _get(api, path, portal.manager)).text
    assert "Signed by" in page and "sp-signature-signed" in page and 'sp-timeline-item is-highlight' in page
    assert re.search(r'src="/support/attachments/[0-9a-f-]{36}"', page)
    assert f"{path}/signature/request" not in page and "Requester signed" in page


# ---------------------------------------------------------- migration backfill

async def test_the_migration_adds_the_permission_to_existing_technical_support_roles(desk):
    path = next(Path("app/core/database/migrations/versions").glob("*_0016_support_signature.py"))
    spec = importlib.util.spec_from_file_location("migration_0016", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    team, manager, _ticket, _requester = await _team_ticket(desk)
    async with desk.database.transaction() as session:
        # An old team's role: the system "Technical Support" template without the new permission
        role = (await session.execute(
            SupportRoleModel.__table__.select().where(
                SupportRoleModel.team_id == team.id, SupportRoleModel.name == "Technical Support",
            )
        )).first()
        await session.execute(
            SupportRoleModel.__table__.update().where(SupportRoleModel.id == role.id).values(
                permissions=[p for p in role.permissions if p != migration.PERMISSION],
            )
        )

        def run(sync_session):
            bind = sync_session.connection()
            for role_id, permissions in migration._technical_support_roles(bind):
                if migration.PERMISSION not in permissions:
                    migration._write_permissions(bind, role_id, sorted([*permissions, migration.PERMISSION]))
        await session.run_sync(run)

        updated = (await session.execute(
            SupportRoleModel.__table__.select().where(SupportRoleModel.id == role.id)
        )).first()
    assert migration.PERMISSION in updated.permissions
