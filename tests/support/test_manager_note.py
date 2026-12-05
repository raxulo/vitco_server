"""
Manager's instructions on a ticket (support upgrade, step 2): pinned text for the staff, edited with
its history kept, and never shown to the requester.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.modules.support.application.ticket_command import AssignTicketCommand, SetManagerNoteCommand
from app.modules.support.domain.enums import EventType
from app.modules.support.domain.exceptions import (
    SupportPermissionDeniedException,
    SupportValidationException,
    TicketNotFoundException,
)
from app.modules.support.domain.permissions import (
    ASSIGNABLE_PERMISSIONS,
    PERMISSION_GROUPS,
    ROLE_TEMPLATES,
    SupportPermission as P,
)
from app.modules.support.infrastructure.models import SupportTicketEventModel
from tests.support.test_foundation import _make_member, _make_team
from tests.support.test_self_assign import _taker
from tests.support.test_tickets import _audit_count, _team_ticket, desk  # noqa: F401  (desk is a fixture)


def test_the_permission_is_assignable_listed_and_in_no_template():
    assert P.TICKET_MANAGER_NOTE in ASSIGNABLE_PERMISSIONS
    assert P.TICKET_MANAGER_NOTE in {p for _title, items in PERMISSION_GROUPS for p, _help in items}
    assert all(P.TICKET_MANAGER_NOTE not in perms for perms in ROLE_TEMPLATES.values())


async def test_manager_pins_edits_and_clears_the_note(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)

    saved = await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="  Bring the sensor kit  "), manager)
    assert saved.manager_note == "Bring the sensor kit"
    assert saved.manager_note_by == manager.id and saved.manager_note_at is not None

    edited = await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="Bring the sensor kit and a ladder"), manager)
    assert edited.manager_note == "Bring the sensor kit and a ladder"

    # Saving the same text again writes nothing new
    await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="Bring the sensor kit and a ladder"), manager)
    assert await _audit_count(desk, "ticket.manager_note_set", ticket.id) == 2

    cleared = await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="   "), manager)
    assert cleared.manager_note is None and cleared.manager_note_by is None and cleared.manager_note_at is None
    assert await _audit_count(desk, "ticket.manager_note_set", ticket.id) == 3

    async with desk.database.transaction() as session:
        events = (await session.execute(
            select(SupportTicketEventModel)
            .where(SupportTicketEventModel.ticket_id == ticket.id, SupportTicketEventModel.event_type == EventType.MANAGER_NOTE)
            .order_by(SupportTicketEventModel.id)
        )).scalars().all()
    assert [e.meta.get("text") for e in events] == ["Bring the sensor kit", "Bring the sensor kit and a ladder", None]
    # The old text is kept, and none of it is public
    assert events[1].meta["previous"] == "Bring the sensor kit"
    assert events[2].meta["cleared"] is True
    assert not any(e.is_public for e in events)


async def test_a_member_without_the_permission_cannot_write_it(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    worker, worker_actor = await _make_member(desk, manager, "Technical Support")
    await desk.tickets.assign(AssignTicketCommand(ticket_id=ticket.id, assignee_user_id=worker.user_id), manager)
    with pytest.raises(SupportPermissionDeniedException):
        await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="Mine now"), worker_actor)


async def test_a_role_can_be_given_the_permission_and_the_assigned_member_reads_the_note(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    _lead, lead_actor = await _taker(desk, manager, P.TICKET_MANAGER_NOTE, P.TICKET_VIEW_ALL)
    worker, worker_actor = await _make_member(desk, manager, "Technical Support")
    await desk.tickets.assign(AssignTicketCommand(ticket_id=ticket.id, assignee_user_id=worker.user_id), manager)

    await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="Carry a spare modem"), lead_actor)
    seen = (await desk.tickets.get_for_staff(ticket.id, worker_actor)).ticket
    assert seen.manager_note == "Carry a spare modem"


async def test_another_teams_manager_and_too_long_text_are_refused(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    _other_team, other_manager = await _make_team(desk)
    with pytest.raises(TicketNotFoundException):
        await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="Hello"), other_manager)
    with pytest.raises(SupportValidationException):
        await desk.tickets.set_manager_note(SetManagerNoteCommand(ticket_id=ticket.id, text="x" * 2001), manager)


# ---------------------------------------------------------- the portal screens (also covers the step 1 button)

from tests.support.test_ticket_screens import _get, _post, _redirect, portal  # noqa: E402, F401


async def test_manager_note_form_and_the_card_on_the_ticket_page(api, portal):
    path = f"/support/tickets/{portal.ticket.id}"
    await portal.desk.tickets.assign(
        AssignTicketCommand(ticket_id=portal.ticket.id, assignee_user_id=portal.tech_member.user_id), portal.manager_actor,
    )
    page = (await _get(api, path, portal.manager)).text
    assert f"{path}/manager-note" in page and "Add instructions" in page

    response = await _post(api, f"{path}/manager-note", portal.manager, data={"manager_note": "Bring a spare router"})
    assert _redirect(response) == f"{path}?notice=manager_note"
    page = (await _get(api, path, portal.manager)).text
    assert "Bring a spare router" in page and "Edit instructions" in page

    # The assigned member reads it but has no form to change it
    tech_page = (await _get(api, path, portal.tech)).text
    assert "Bring a spare router" in tech_page and f"{path}/manager-note" not in tech_page
    denied = await _post(api, f"{path}/manager-note", portal.tech, data={"manager_note": "Hacked"})
    assert _redirect(denied) == f"{path}?notice=denied"

    cleared = await _post(api, f"{path}/manager-note", portal.manager, data={"manager_note": ""})
    assert _redirect(cleared) == f"{path}?notice=manager_note_cleared"
    assert "Bring a spare router" not in (await _get(api, path, portal.manager)).text


async def test_assign_to_me_button_shows_only_for_a_member_who_may_take_the_ticket(api, portal):
    path = f"/support/tickets/{portal.ticket.id}"
    # The Manager holds every permission, so it may take a ticket too; the template roles may not
    assert f"{path}/self-assign" in (await _get(api, path, portal.manager)).text
    assert f"{path}/self-assign" not in (await _get(api, path, portal.assigner)).text

    _member, actor = await _taker(portal.desk, portal.manager_actor, P.TICKET_SELF_ASSIGN, P.TICKET_VIEW_ASSIGNED)
    token = portal.session(actor)
    assert f"{path}/self-assign" in (await _get(api, path, token)).text

    assert _redirect(await _post(api, f"{path}/self-assign", token)) == f"{path}?notice=taken"
    page = (await _get(api, path, token)).text
    assert f"{path}/self-assign" not in page and "Took the ticket" in page
