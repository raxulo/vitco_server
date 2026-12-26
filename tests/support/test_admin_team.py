"""
Support team of an Admin.

A Super Admin gives an Admin a support team on the Admin form; new tickets from everyone under that
Admin start in it. Without a team (or with a disabled one) the ticket's category decides, as before.
"""

from __future__ import annotations

import re
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.middleware.authentication import CurrentUser
from app.modules.administration.domain.enums import Role
from app.modules.administration.infrastructure.models import UserModel
from app.modules.mcc.infrastructure.models import MccModel
from app.modules.support.application.command import SetAdminTeamCommand, SetTeamActiveCommand
from app.modules.support.domain.exceptions import (
    SupportAccessDeniedException,
    SupportPermissionDeniedException,
    SupportValidationException,
    TeamNotFoundException,
)
from app.modules.support.infrastructure.models import SupportAdminTeamModel
from tests.dataexchange.factories import create_farmers, create_user, create_vlcc
from tests.support.test_foundation import _actor, _make_team
from tests.support.test_tickets import _audit_count, _category, _raise, desk  # noqa: F401

HTML = {"accept": "text/html"}


async def _mcc_user(database, created_by: UUID) -> UUID:
    user_id = await create_user(database, role=Role.MCC, created_by=created_by)
    async with database.transaction() as session:
        session.add(MccModel(id=uuid4(), user_id=user_id, code=f"M{uuid4().hex[:6]}", name="MCC", created_by=created_by))
    return user_id


async def _assign(desk, admin_id: UUID, team_id: UUID | None, actor: CurrentUser | None = None) -> None:
    await desk.teams.set_admin_team(SetAdminTeamCommand(admin_id=admin_id, team_id=team_id), actor or desk.admin)


async def _team_id_of(database, admin_id: UUID) -> UUID | None:
    async with database.transaction() as session:
        return await session.scalar(
            select(SupportAdminTeamModel.team_id).where(SupportAdminTeamModel.admin_user_id == admin_id)
        )


# =========================================================
# ROUTING
# =========================================================

async def test_tickets_of_everyone_under_the_admin_go_to_its_team(desk, database):
    admin_team, _ = await _make_team(desk)
    category_team, _ = await _make_team(desk)
    category = await _category(desk, team_id=category_team.id)
    admin_id = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    await _assign(desk, admin_id, admin_team.id)

    sub_admin = await create_user(database, role=Role.SUB_ADMIN, created_by=admin_id)
    mcc = await _mcc_user(database, admin_id)
    sub_admin_mcc = await _mcc_user(database, sub_admin)
    vlcc = await create_vlcc(database, created_by=admin_id)
    mcc_vlcc = await create_vlcc(database, created_by=sub_admin_mcc)
    farmer = (await create_farmers(database, mcc_vlcc, 1, prefix=f"T{uuid4().hex[:5]}"))[0]

    for user_id, role in (
        (mcc, Role.MCC), (sub_admin_mcc, Role.MCC), (vlcc.user_id, Role.VLCC),
        (mcc_vlcc.user_id, Role.VLCC), (farmer["user_id"], Role.FARMER),
    ):
        ticket = await _raise(desk, _actor(user_id, role), category)
        assert ticket.team_id == admin_team.id, (role, user_id)
        assert ticket.assigned_to is None


async def test_another_admins_people_still_follow_the_category(desk, database):
    admin_team, _ = await _make_team(desk)
    category_team, _ = await _make_team(desk)
    category = await _category(desk, team_id=category_team.id)
    with_team = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    without = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    await _assign(desk, with_team, admin_team.id)

    ticket = await _raise(desk, _actor(await _mcc_user(database, without), Role.MCC), category)
    assert ticket.team_id == category_team.id


async def test_a_disabled_team_falls_back_to_the_category_and_a_change_applies_to_new_tickets(desk, database):
    first, _ = await _make_team(desk)
    second, _ = await _make_team(desk)
    category_team, _ = await _make_team(desk)
    category = await _category(desk, team_id=category_team.id)
    admin_id = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    mcc = _actor(await _mcc_user(database, admin_id), Role.MCC)

    await _assign(desk, admin_id, first.id)
    old = await _raise(desk, mcc, category)
    await desk.teams.set_active(SetTeamActiveCommand(team_id=first.id, is_active=False), desk.admin)
    assert (await _raise(desk, mcc, category)).team_id == category_team.id

    await _assign(desk, admin_id, second.id)
    assert (await _raise(desk, mcc, category)).team_id == second.id
    assert old.team_id == first.id

    await _assign(desk, admin_id, None)
    assert (await _raise(desk, mcc, category)).team_id == category_team.id


# =========================================================
# SETTING THE TEAM
# =========================================================

async def test_only_a_super_admin_sets_the_team_and_every_change_is_audited(desk, database):
    team, manager = await _make_team(desk)
    admin_id = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    with pytest.raises(SupportPermissionDeniedException):
        await _assign(desk, admin_id, team.id, manager)
    with pytest.raises(SupportAccessDeniedException):
        await _assign(desk, admin_id, team.id, _actor(admin_id, Role.ADMIN))
    with pytest.raises(TeamNotFoundException):
        await _assign(desk, admin_id, uuid4())
    assert await _team_id_of(database, admin_id) is None

    await _assign(desk, admin_id, team.id)
    await _assign(desk, admin_id, team.id)  # unchanged: nothing written
    assert await _audit_count(desk, "team.admin_changed", admin_id) == 1


async def test_a_disabled_team_cannot_be_chosen_but_the_current_one_may_stay(desk, database):
    team, _ = await _make_team(desk)
    kept, other = [await create_user(database, role=Role.ADMIN, created_by=desk.admin.id) for _ in range(2)]
    await _assign(desk, kept, team.id)
    await desk.teams.set_active(SetTeamActiveCommand(team_id=team.id, is_active=False), desk.admin)

    await _assign(desk, kept, team.id)
    with pytest.raises(SupportValidationException):
        await _assign(desk, other, team.id)
    options, current = await desk.teams.admin_team_options(kept, desk.admin)
    assert current.id == team.id and team.id not in {option.id for option in options}


# =========================================================
# ADMIN FORM
# =========================================================

def _form(role: Role, **extra) -> dict[str, str]:
    token = uuid4()
    return {
        "name": "Form Admin", "email": f"form-{token.hex[:10]}@quickyee-tests.com", "password": "Passw0rd!x",
        "mobile": f"9{str(token.int)[-9:]}", "role": str(int(role)), **extra,
    }


async def test_the_admin_form_saves_changes_and_clears_the_team(api, desk, database, token_for):
    team, _ = await _make_team(desk)
    other, _ = await _make_team(desk)
    headers = token_for(desk.admin.id, Role.SUPER_ADMIN) | HTML

    page = await api.get("/sub-admins/create", headers=headers)
    assert page.status_code == 200
    assert 'name="support_team_id"' in page.text and f'value="{team.id}"' in page.text

    form = _form(Role.ADMIN, support_team_id=str(team.id))
    response = await api.post("/sub-admins/create", data=form, headers=headers)
    assert response.status_code in (200, 303), response.text[:300]
    async with database.transaction() as session:
        admin_id = await session.scalar(select(UserModel.id).where(UserModel.email == form["email"]))
    assert await _team_id_of(database, admin_id) == team.id

    edit = f"/sub-admins/edit/{admin_id}"
    assert re.search(rf'value="{team.id}" selected', (await api.get(edit, headers=headers)).text)

    form["password"] = ""
    await api.post(edit, data=form | {"support_team_id": str(other.id)}, headers=headers)
    assert await _team_id_of(database, admin_id) == other.id
    await api.post(edit, data=form | {"support_team_id": ""}, headers=headers)
    assert await _team_id_of(database, admin_id) is None

    # No longer an Admin: the team goes, whatever the hidden field sent
    await api.post(edit, data=form, headers=headers)
    assert await _team_id_of(database, admin_id) == team.id
    await api.post(edit, data=form | {"role": str(int(Role.SUB_ADMIN))}, headers=headers)
    assert await _team_id_of(database, admin_id) is None


async def test_a_wrong_team_creates_no_admin(api, desk, database, token_for):
    headers = token_for(desk.admin.id, Role.SUPER_ADMIN) | HTML
    for bad in (str(uuid4()), "not-a-team"):
        form = _form(Role.ADMIN, support_team_id=bad)
        await api.post("/sub-admins/create", data=form, headers=headers)
        async with database.transaction() as session:
            assert await session.scalar(select(func.count(UserModel.id)).where(UserModel.email == form["email"])) == 0


async def test_an_admin_neither_sees_nor_sets_the_team(api, desk, database, token_for):
    team, _ = await _make_team(desk)
    admin_id = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    headers = token_for(admin_id, Role.ADMIN) | HTML
    page = await api.get("/sub-admins/create", headers=headers)
    assert page.status_code == 200 and "support_team_id" not in page.text

    form = _form(Role.SUB_ADMIN, support_team_id=str(team.id))
    response = await api.post("/sub-admins/create", data=form, headers=headers)
    assert response.status_code in (200, 303)
    async with database.transaction() as session:
        user_id = await session.scalar(select(UserModel.id).where(UserModel.email == form["email"]))
    assert user_id is not None and await _team_id_of(database, user_id) is None


async def test_purging_an_admin_removes_its_team_row(desk, database):
    from app.modules.recyclebin.domain.dto import PurgeScope
    from app.modules.recyclebin.infrastructure.repository import RecycleBinRepository

    team, _ = await _make_team(desk)
    admin_id = await create_user(database, role=Role.ADMIN, created_by=desk.admin.id)
    await _assign(desk, admin_id, team.id)
    async with database.transaction():
        await RecycleBinRepository(database).purge(PurgeScope(root_user_id=admin_id, user_ids={admin_id}))
    assert await _team_id_of(database, admin_id) is None
