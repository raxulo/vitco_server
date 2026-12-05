"""
Equipment for a ticket (support upgrade, step 3): the Manager lists items, the assigned member marks
them received with proof, the Manager approves or rejects, the member returns them.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.modules.administration.domain.enums import Role
from app.modules.support.application.equipment_command import (
    AddEquipmentCommand,
    ReceiveEquipmentCommand,
    RejectEquipmentCommand,
    UpdateEquipmentCommand,
)
from app.modules.support.application.ticket_command import AssignTicketCommand, ChangeStatusCommand
from app.modules.support.application.equipment_handler import EquipmentHandler
from app.modules.support.domain import equipment_rules
from app.modules.support.domain.enums import EquipmentStatus as E, EventType, TicketStatus
from app.modules.support.domain.exceptions import (
    EquipmentNotFoundException,
    InvalidEquipmentTransitionException,
    SupportPermissionDeniedException,
    SupportValidationException,
    TicketClosedException,
    TicketNotFoundException,
)
from app.modules.support.domain.permissions import (
    ASSIGNABLE_PERMISSIONS,
    PERMISSION_GROUPS,
    ROLE_TEMPLATES,
    SupportPermission as P,
)
from tests.support.test_foundation import _make_member, _make_team
from tests.support.test_self_assign import _taker
from tests.support.test_ticket_screens import PNG, _get, _post, _redirect, portal  # noqa: F401
from tests.support.test_tickets import _audit_count, _team_ticket, desk  # noqa: F401  (desk is a fixture)


@pytest.fixture
async def world(desk):
    """A team ticket assigned to a Technical Support member; `equipment` is the handler under test."""
    from app.main import app

    team, manager, ticket, requester = await _team_ticket(desk)
    worker, worker_actor = await _make_member(desk, manager, "Technical Support")
    await desk.tickets.assign(AssignTicketCommand(ticket_id=ticket.id, assignee_user_id=worker.user_id), manager)
    return type("World", (), {
        "desk": desk, "team": team, "manager": manager, "ticket": ticket, "requester": requester,
        "worker": worker, "worker_actor": worker_actor,
        "equipment": app.state.application.container.resolve(EquipmentHandler),
    })


async def _add(world, name="Fat analyser", quantity=1, note=None):
    return await world.equipment.add(
        AddEquipmentCommand(ticket_id=world.ticket.id, name=name, quantity=quantity, note=note), world.manager,
    )


def _receive(world, item, **extra):
    return ReceiveEquipmentCommand(ticket_id=world.ticket.id, equipment_id=item.id, **extra)


# ---------------------------------------------------------- rules (no database)

def test_the_legal_moves_of_an_item():
    equipment_rules.ensure_move(E.REQUESTED, E.RECEIVED)
    equipment_rules.ensure_move(E.RECEIVED, E.APPROVED)
    equipment_rules.ensure_move(E.RECEIVED, E.REJECTED)
    equipment_rules.ensure_move(E.REJECTED, E.RECEIVED)
    equipment_rules.ensure_move(E.APPROVED, E.RETURNED)
    for current, target in ((E.REQUESTED, E.APPROVED), (E.REQUESTED, E.RETURNED), (E.APPROVED, E.REJECTED),
                            (E.RETURNED, E.RECEIVED), (E.RECEIVED, E.RETURNED)):
        with pytest.raises(InvalidEquipmentTransitionException):
            equipment_rules.ensure_move(current, target)


def test_only_an_untouched_item_is_editable():
    equipment_rules.ensure_editable(E.REQUESTED)
    for status in (E.RECEIVED, E.APPROVED, E.REJECTED, E.RETURNED):
        with pytest.raises(InvalidEquipmentTransitionException):
            equipment_rules.ensure_editable(status)


def test_the_permission_is_assignable_listed_and_in_no_template():
    assert P.EQUIPMENT_MANAGE in ASSIGNABLE_PERMISSIONS
    assert P.EQUIPMENT_MANAGE in {p for _title, items in PERMISSION_GROUPS for p, _help in items}
    assert all(P.EQUIPMENT_MANAGE not in perms for perms in ROLE_TEMPLATES.values())


# ---------------------------------------------------------- the whole flow

async def test_list_receive_with_proof_approve_and_return(world):
    item = await _add(world, "Fat analyser", 2, "Calibrated one")
    assert item.status is E.REQUESTED and item.quantity == 2 and item.requested_by_name

    received = await world.equipment.mark_received(
        _receive(world, item, note="Collected from store", file_name="proof.png", content_type="image/png", data=PNG),
        world.worker_actor,
    )
    assert received.status is E.RECEIVED and received.received_by == world.worker.user_id
    assert received.receive_note == "Collected from store" and received.received_by_name == world.worker.name
    assert len(received.proofs) == 1 and received.proofs[0].equipment_id == item.id

    approved = await world.equipment.approve(world.ticket.id, item.id, world.manager)
    assert approved.status is E.APPROVED and approved.approved_by == world.manager.id and approved.approved_at

    returned = await world.equipment.mark_returned(world.ticket.id, item.id, world.worker_actor)
    assert returned.status is E.RETURNED and returned.returned_at

    for action in ("added", "received", "approved", "returned"):
        assert await _audit_count(world.desk, f"equipment.{action}", world.ticket.id) == 1

    # Every step is on the staff timeline and none of it is public
    events = (await world.desk.tickets.get_for_staff(world.ticket.id, world.manager)).events
    kinds = [e.event_type for e in events if e.event_type.value.startswith("EQUIPMENT")]
    assert kinds == [EventType.EQUIPMENT_ADDED, EventType.EQUIPMENT_RECEIVED, EventType.EQUIPMENT_APPROVED, EventType.EQUIPMENT_RETURNED]
    assert not any(e.is_public for e in events if e.event_type.value.startswith("EQUIPMENT"))


async def test_a_rejected_item_can_be_received_again_and_then_approved(world):
    item = await _add(world)
    await world.equipment.mark_received(_receive(world, item, note="Got it"), world.worker_actor)
    rejected = await world.equipment.reject(
        RejectEquipmentCommand(ticket_id=world.ticket.id, equipment_id=item.id, reason="Wrong model"), world.manager,
    )
    assert rejected.status is E.REJECTED and rejected.reject_reason == "Wrong model"

    again = await world.equipment.mark_received(_receive(world, item, note="Right one now"), world.worker_actor)
    assert again.status is E.RECEIVED and again.reject_reason is None and again.receive_note == "Right one now"
    assert (await world.equipment.approve(world.ticket.id, item.id, world.manager)).status is E.APPROVED


# ---------------------------------------------------------- who may do what

async def test_listing_and_deciding_need_the_permission(world):
    item = await _add(world)
    with pytest.raises(SupportPermissionDeniedException):
        await world.equipment.add(AddEquipmentCommand(ticket_id=world.ticket.id, name="Toolkit"), world.worker_actor)
    await world.equipment.mark_received(_receive(world, item), world.worker_actor)
    with pytest.raises(SupportPermissionDeniedException):
        await world.equipment.approve(world.ticket.id, item.id, world.worker_actor)
    with pytest.raises(SupportPermissionDeniedException):
        await world.equipment.reject(
            RejectEquipmentCommand(ticket_id=world.ticket.id, equipment_id=item.id, reason="Not right"), world.worker_actor,
        )


async def test_only_the_assigned_member_can_receive(world):
    item = await _add(world)
    # The Manager holds every permission but did not take the item
    with pytest.raises(SupportPermissionDeniedException):
        await world.equipment.mark_received(_receive(world, item), world.manager)
    # Another member who may see the ticket is not the one it is assigned to
    _viewer, viewer_actor = await _make_member(world.desk, world.manager, "Viewer")
    with pytest.raises(SupportPermissionDeniedException):
        await world.equipment.mark_received(_receive(world, item), viewer_actor)
    assert (await world.equipment.list_for_ticket(world.ticket.id, world.manager))[0].status is E.REQUESTED


async def test_who_received_cannot_approve_their_own_receipt(world):
    # A lead who may manage equipment and is also the assignee
    lead, lead_actor = await _taker(world.desk, world.manager, P.EQUIPMENT_MANAGE, P.TICKET_VIEW_ASSIGNED)
    await world.desk.tickets.assign(AssignTicketCommand(ticket_id=world.ticket.id, assignee_user_id=lead.user_id), world.manager)
    item = await world.equipment.add(AddEquipmentCommand(ticket_id=world.ticket.id, name="Ladder"), lead_actor)
    await world.equipment.mark_received(_receive(world, item), lead_actor)
    with pytest.raises(SupportPermissionDeniedException):
        await world.equipment.approve(world.ticket.id, item.id, lead_actor)
    assert (await world.equipment.approve(world.ticket.id, item.id, world.manager)).status is E.APPROVED


async def test_another_team_and_another_ticket_see_nothing(world):
    item = await _add(world)
    _other_team, other_manager = await _make_team(world.desk)
    with pytest.raises(TicketNotFoundException):
        await world.equipment.list_for_ticket(world.ticket.id, other_manager)
    with pytest.raises(TicketNotFoundException):
        await world.equipment.approve(world.ticket.id, item.id, other_manager)
    # The item id of this ticket, asked through a ticket the Manager can see
    _team, _manager, other_ticket, _req = await _team_ticket(world.desk)
    with pytest.raises((TicketNotFoundException, EquipmentNotFoundException)):
        await world.equipment.approve(other_ticket.id, item.id, world.manager)
    with pytest.raises(EquipmentNotFoundException):
        await world.equipment.approve(world.ticket.id, uuid4(), world.manager)


# ---------------------------------------------------------- editing, validation, closed tickets

async def test_edit_and_remove_only_before_anybody_took_it(world):
    item = await _add(world, "Toolkit", 1)
    edited = await world.equipment.update(
        UpdateEquipmentCommand(ticket_id=world.ticket.id, equipment_id=item.id, name="Big toolkit", quantity=3, note="Red box"),
        world.manager,
    )
    assert (edited.name, edited.quantity, edited.note) == ("Big toolkit", 3, "Red box")

    removable = await _add(world, "Spare cable")
    await world.equipment.remove(world.ticket.id, removable.id, world.manager)
    assert [i.name for i in await world.equipment.list_for_ticket(world.ticket.id, world.manager)] == ["Big toolkit"]

    await world.equipment.mark_received(_receive(world, item), world.worker_actor)
    with pytest.raises(InvalidEquipmentTransitionException):
        await world.equipment.update(
            UpdateEquipmentCommand(ticket_id=world.ticket.id, equipment_id=item.id, name="Other", quantity=1), world.manager,
        )
    with pytest.raises(InvalidEquipmentTransitionException):
        await world.equipment.remove(world.ticket.id, item.id, world.manager)


@pytest.mark.parametrize("name, quantity", [("x", 1), ("Toolkit", 0), ("Toolkit", 1000)])
async def test_bad_input_is_refused(world, name, quantity):
    with pytest.raises(SupportValidationException):
        await _add(world, name, quantity)


async def test_proof_must_be_a_real_photo_or_pdf(world):
    item = await _add(world)
    with pytest.raises(SupportValidationException):
        await world.equipment.mark_received(
            _receive(world, item, file_name="x.png", content_type="image/png", data=b"not an image"), world.worker_actor,
        )
    with pytest.raises(SupportValidationException):
        await world.equipment.mark_received(
            _receive(world, item, file_name="v.m4a", content_type="audio/mp4", data=b"\x00\x00\x00\x18ftypM4A "), world.worker_actor,
        )
    assert (await world.equipment.list_for_ticket(world.ticket.id, world.manager))[0].status is E.REQUESTED


async def test_a_closed_ticket_takes_no_more_changes(world):
    item = await _add(world)
    for status in (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED, TicketStatus.CLOSED):
        await world.desk.tickets.change_status(ChangeStatusCommand(ticket_id=world.ticket.id, status=status), world.manager)
    with pytest.raises(TicketClosedException):
        await _add(world, "Late item")
    with pytest.raises(TicketClosedException):
        await world.equipment.mark_received(_receive(world, item), world.worker_actor)


# ---------------------------------------------------------- the requester never sees any of it

async def test_the_requester_cannot_download_proof_or_see_equipment(world, api, token_for):
    item = await _add(world, "Secret toolbox")
    received = await world.equipment.mark_received(
        _receive(world, item, file_name="proof.png", content_type="image/png", data=PNG), world.worker_actor,
    )
    headers = token_for(world.requester.id, Role.FARMER)

    assert (await api.get(f"/api/v1/support/attachments/{received.proofs[0].id}", headers=headers)).status_code == 404
    detail = (await api.get(f"/api/v1/support/tickets/{world.ticket.id}", headers=headers)).text
    for secret in ("Secret toolbox", "EQUIPMENT", "equipment"):
        assert secret not in detail, secret


# ---------------------------------------------------------- the portal

async def test_the_equipment_card_and_forms_on_the_ticket_page(api, portal):  # noqa: F811
    path = f"/support/tickets/{portal.ticket.id}"
    await portal.desk.tickets.assign(
        AssignTicketCommand(ticket_id=portal.ticket.id, assignee_user_id=portal.tech_member.user_id), portal.manager_actor,
    )
    page = (await _get(api, path, portal.manager)).text
    assert f"{path}/equipment" in page and "Add equipment to take" in page

    added = await _post(api, f"{path}/equipment", portal.manager, data={"name": "Fat analyser", "quantity": "2", "note": "Bring both"})
    assert _redirect(added) == f"{path}?notice=equipment_added"
    page = (await _get(api, path, portal.manager)).text
    assert "Fat analyser" in page and "Requested" in page and "Edit or remove" in page and "Mark received" not in page

    # The assigned member sees the receive form, not the Manager's forms
    tech_page = (await _get(api, path, portal.tech)).text
    assert "Fat analyser" in tech_page and "Mark received" in tech_page and "Add equipment to take" not in tech_page
    item = (await portal.desk.tickets.get_for_staff(portal.ticket.id, portal.manager_actor))  # the page worked; find the id on it
    import re
    item_id = re.search(r"/equipment/([0-9a-f-]{36})/receive", tech_page).group(1)

    denied = await _post(api, f"{path}/equipment", portal.tech, data={"name": "Hacked"})
    assert _redirect(denied) == f"{path}?notice=denied"

    received = await _post(
        api, f"{path}/equipment/{item_id}/receive", portal.tech,
        data={"note": "Collected"}, files={"file": ("proof.png", PNG, "image/png")},
    )
    assert _redirect(received) == f"{path}?notice=equipment_received"
    page = (await _get(api, path, portal.manager)).text
    assert "Received" in page and "Collected" in page and "/support/attachments/" in page and "Approve" in page

    assert _redirect(await _post(api, f"{path}/equipment/{item_id}/approve", portal.manager)) == f"{path}?notice=equipment_approved"
    assert "Mark returned" in (await _get(api, path, portal.tech)).text
    assert _redirect(await _post(api, f"{path}/equipment/{item_id}/return", portal.tech)) == f"{path}?notice=equipment_returned"
    assert "Equipment returned" in (await _get(api, path, portal.manager)).text   # on the timeline
