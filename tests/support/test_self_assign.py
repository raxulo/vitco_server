"""
Self-assign (support upgrade, step 1): a member holding `support.ticket.self_assign` takes an
unassigned ticket of their own team and nobody else's.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from app.modules.administration.domain.enums import Role
from app.modules.support.application.audience import Subscriber, can_receive
from app.modules.support.application.command import CreateMemberCommand, CreateRoleCommand
from app.modules.support.application.events import SupportEvent
from app.modules.support.application.ticket_command import (
    AssignTicketCommand,
    ChangeStatusCommand,
    ListStaffTicketsQuery,
    SelfAssignTicketCommand,
)
from app.modules.support.domain.enums import EventType, Scope
from app.modules.support.domain.exceptions import (
    SupportPermissionDeniedException,
    TicketAlreadyAssignedException,
    TicketClosedException,
    TicketNotFoundException,
)
from app.modules.support.domain.permissions import (
    ALL_PERMISSIONS,
    ASSIGNABLE_PERMISSIONS,
    PERMISSION_GROUPS,
    ROLE_TEMPLATES,
    SupportPermission as P,
)
from tests.support.test_foundation import _actor, _digits, _make_member, _make_team
from tests.support.test_tickets import S, _audit_count, _team_ticket, desk  # noqa: F401  (desk is a fixture)


async def _taker(desk, manager, *permissions: P):
    """A member whose role holds exactly `permissions`."""
    role = await desk.roles.create_role(
        CreateRoleCommand(name=f"Taker {uuid4().hex[:6]}", permissions=[p.value for p in permissions]), manager,
    )
    token = uuid4().hex[:8]
    member = await desk.members.create_member(
        CreateMemberCommand(
            role_id=role.id, name=f"Taker {token}", email=f"t{token}@quickyee-tests.com",
            mobile=_digits(), password="Passw0rd!x",
        ),
        manager,
    )
    return member, _actor(member.user_id, Role.SUPPORT)


# ---------------------------------------------------------- rules (no database)

def test_the_permission_is_assignable_listed_and_in_no_template():
    assert P.TICKET_SELF_ASSIGN in ASSIGNABLE_PERMISSIONS and P.TICKET_SELF_ASSIGN in ALL_PERMISSIONS
    listed = {permission for _title, items in PERMISSION_GROUPS for permission, _help in items}
    assert P.TICKET_SELF_ASSIGN in listed
    assert all(P.TICKET_SELF_ASSIGN not in perms for perms in ROLE_TEMPLATES.values())


def test_a_member_who_may_take_tickets_hears_about_unassigned_ones_only():
    team_id = uuid4()
    team = str(team_id)
    subscriber = Subscriber(user_id=uuid4(), team_id=team_id, permissions=frozenset({P.TICKET_SELF_ASSIGN}))
    pool = SupportEvent(type="ticket.created", ticket_id=str(uuid4()), team_id=team, assigned_to=None, public=False)
    held = SupportEvent(type="ticket.updated", ticket_id=str(uuid4()), team_id=team, assigned_to=str(uuid4()), public=False)
    assert can_receive(subscriber, pool)
    assert not can_receive(subscriber, held)


# ---------------------------------------------------------- handler

async def test_member_takes_an_unassigned_ticket(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    member, actor = await _taker(desk, manager, P.TICKET_SELF_ASSIGN, P.TICKET_VIEW_ASSIGNED)

    # The unassigned queue is open to them, and so is the ticket
    pool, total = await desk.tickets.list_for_staff(ListStaffTicketsQuery(scope=Scope.UNASSIGNED), actor)
    assert total == 1 and pool[0].id == ticket.id

    taken = await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), actor)
    assert taken.assigned_to == member.user_id
    assert taken.status is S.ASSIGNED
    assert await _audit_count(desk, "ticket.self_assigned", ticket.id) == 1
    assert await _audit_count(desk, "ticket.assigned", ticket.id) == 0

    view = await desk.tickets.get_for_staff(ticket.id, actor)
    assigned = [e for e in view.events if e.event_type is EventType.ASSIGNED]
    assert len(assigned) == 1 and assigned[0].meta.get("self") is True and not assigned[0].is_public


async def test_a_ticket_somebody_holds_cannot_be_taken(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    holder, _holder_actor = await _make_member(desk, manager, "Technical Support")
    _taker_member, actor = await _taker(desk, manager, P.TICKET_SELF_ASSIGN)
    await desk.tickets.assign(AssignTicketCommand(ticket_id=ticket.id, assignee_user_id=holder.user_id), manager)

    # It is no longer in the unassigned pool, so it does not even show to them
    with pytest.raises(TicketNotFoundException):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), actor)


async def test_two_takers_cannot_both_win(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    first, first_actor = await _taker(desk, manager, P.TICKET_SELF_ASSIGN, P.TICKET_VIEW_ASSIGNED)
    _second, second_actor = await _taker(desk, manager, P.TICKET_SELF_ASSIGN, P.TICKET_VIEW_ASSIGNED)

    await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), first_actor)
    # The second member can no longer see it (not theirs, not in the pool)
    with pytest.raises(TicketNotFoundException):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), second_actor)
    # The one who holds it gets the plain "already assigned" answer
    with pytest.raises(TicketAlreadyAssignedException):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), first_actor)
    assert (await desk.tickets.get_for_staff(ticket.id, first_actor)).ticket.assigned_to == first.user_id


async def test_without_the_permission_a_member_cannot_take_it(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    _member, actor = await _make_member(desk, manager, "Ticket Assigner")   # may assign, not self-assign
    with pytest.raises(SupportPermissionDeniedException):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), actor)


async def test_another_teams_ticket_cannot_be_taken(desk):
    _team, _manager, ticket, _requester = await _team_ticket(desk)
    _other_team, other_manager = await _make_team(desk)
    _member, actor = await _taker(desk, other_manager, P.TICKET_SELF_ASSIGN)
    with pytest.raises(TicketNotFoundException):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), actor)


async def test_super_admin_has_no_team_to_take_a_ticket_for(desk):
    _team, _manager, ticket, _requester = await _team_ticket(desk)
    with pytest.raises(SupportPermissionDeniedException):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), desk.admin)


async def test_a_closed_unassigned_ticket_cannot_be_taken(desk):
    _team, manager, ticket, _requester = await _team_ticket(desk)
    _member, actor = await _taker(desk, manager, P.TICKET_SELF_ASSIGN)
    # Close it without an assignee: resolve needs a holder, so go through the manager
    holder, _ = await _make_member(desk, manager, "Technical Support")
    await desk.tickets.assign(AssignTicketCommand(ticket_id=ticket.id, assignee_user_id=holder.user_id), manager)
    for status in (S.IN_PROGRESS, S.RESOLVED, S.CLOSED):
        await desk.tickets.change_status(ChangeStatusCommand(ticket_id=ticket.id, status=status), manager)
    with pytest.raises((TicketNotFoundException, TicketClosedException, TicketAlreadyAssignedException)):
        await desk.tickets.self_assign(SelfAssignTicketCommand(ticket_id=ticket.id), actor)
