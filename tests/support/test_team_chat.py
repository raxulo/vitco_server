"""
Team chat (support upgrade, step 5): the team's group room and one room per pair of teammates, live,
with files, separate from the ticket conversation.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.modules.administration.domain.enums import Role
from app.modules.support.application.audience import Subscriber, can_receive
from app.modules.support.application.chat_command import SendChatMessageCommand
from app.modules.support.application.event_bus import EventBus
from app.modules.support.application.events import SupportEvent
from app.modules.support.application.team_chat_handler import TeamChatHandler, direct_key, team_key
from app.modules.support.domain.enums import ChatRoomKind
from app.modules.support.domain.exceptions import (
    ChatRoomNotFoundException,
    InvalidChatPartnerException,
    MessageNotFoundException,
    SupportAccessDeniedException,
    SupportPermissionDeniedException,
    SupportValidationException,
)
from app.modules.support.domain.permissions import ASSIGNABLE_PERMISSIONS, PERMISSION_GROUPS, ROLE_TEMPLATES, SupportPermission as P
from app.modules.support.infrastructure.models import SupportAuditLogModel, SupportRoleModel
from sqlalchemy import func, select
from tests.support.test_foundation import _make_member, _make_team
from tests.support.test_ticket_screens import PNG
from tests.support.test_tickets import desk  # noqa: F401  (a fixture)


@pytest.fixture
async def world(desk, token_for):
    """A team of a Manager, two Technical Support members and a Viewer (who may not chat), and another team."""
    from app.main import app

    container = app.state.application.container
    team, manager = await _make_team(desk)
    ann, ann_actor = await _make_member(desk, manager, "Technical Support")
    raj, raj_actor = await _make_member(desk, manager, "Technical Support")
    viewer, viewer_actor = await _make_member(desk, manager, "Viewer")
    other_team, other_manager = await _make_team(desk)
    outsider, outsider_actor = await _make_member(desk, other_manager, "Technical Support")
    return type("World", (), {
        "desk": desk, "team": team, "manager": manager, "ann": ann, "ann_actor": ann_actor, "raj": raj,
        "raj_actor": raj_actor, "viewer": viewer, "viewer_actor": viewer_actor, "other_team": other_team,
        "other_manager": other_manager, "outsider": outsider, "outsider_actor": outsider_actor,
        "chat": container.resolve(TeamChatHandler), "bus": container.resolve(EventBus),
        "session": staticmethod(lambda actor: token_for(actor.id, Role.SUPPORT)),
        "database": desk.database,
    })


async def _team_room(world, actor):
    return (await world.chat.overview(actor)).team.room


def _text(room, body, **extra):
    return SendChatMessageCommand(room_id=room.id, body=body, **extra)


# ---------------------------------------------------------- rules (no database)

def test_the_permission_is_assignable_listed_and_in_every_template_but_viewer():
    assert P.TEAMCHAT_USE in ASSIGNABLE_PERMISSIONS
    assert P.TEAMCHAT_USE in {p for _title, items in PERMISSION_GROUPS for p, _help in items}
    assert [name for name, perms in ROLE_TEMPLATES.items() if P.TEAMCHAT_USE not in perms] == ["Viewer"]


def test_room_keys_are_the_same_for_both_ends_of_a_pair():
    first, second, team = uuid4(), uuid4(), uuid4()
    assert direct_key(first, second) == direct_key(second, first)
    assert direct_key(first, second) != direct_key(first, uuid4())
    assert team_key(team) == f"team:{team}"
    assert len(direct_key(first, second)) <= 80


def test_a_chat_event_goes_only_to_the_people_named():
    me, other, team = uuid4(), uuid4(), uuid4()
    event = SupportEvent(type="chat.message", ticket_id="", team_id=str(team), public=False, audience=[str(me)])
    everything = frozenset(P)
    assert can_receive(Subscriber(user_id=me, team_id=team, permissions=frozenset()), event)
    # Not another member of the team, not even one who may see every ticket, not Super Admin, not a requester
    assert not can_receive(Subscriber(user_id=other, team_id=team, permissions=everything), event)
    assert not can_receive(Subscriber(user_id=other, is_super_admin=True), event)
    assert not can_receive(Subscriber.requester(me), event)


# ---------------------------------------------------------- rooms and who is in them

async def test_the_team_room_appears_the_first_time_and_lists_only_teammates_who_may_chat(world):
    overview = await world.chat.overview(world.ann_actor)
    assert overview.team.room.kind is ChatRoomKind.TEAM and overview.team.room.team_id == world.team.id
    assert overview.team.title == world.team.name
    names = {contact.name for contact in overview.contacts}
    # The Manager and the other Technical Support member; not herself, the Viewer or another team
    assert names == {world.raj.name, "Team Manager"}
    assert world.ann.name not in names and world.viewer.name not in names and world.outsider.name not in names
    assert overview.team.unread == 0

    again = await world.chat.overview(world.raj_actor)
    assert again.team.room.id == overview.team.room.id                           # one room per team
    async with world.database.transaction() as session:
        created = await session.scalar(select(func.count(SupportAuditLogModel.id)).where(
            SupportAuditLogModel.action == "chat.room_created", SupportAuditLogModel.entity_id == str(overview.team.room.id)))
    assert created == 1


async def test_only_members_with_the_permission_and_a_team_can_use_chat(world):
    with pytest.raises(SupportPermissionDeniedException):
        await world.chat.overview(world.viewer_actor)                           # the Viewer template has no chat
    with pytest.raises(SupportPermissionDeniedException):
        await world.chat.overview(world.desk.admin)                             # Super Admin has no team
    with pytest.raises(SupportAccessDeniedException):
        await world.chat.overview(None)


async def test_another_teams_room_looks_like_it_does_not_exist(world):
    room = await _team_room(world, world.ann_actor)
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.open_room(room.id, world.outsider_actor)
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.send(_text(room, "hello"), world.outsider_actor)
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.open_room(uuid4(), world.ann_actor)


async def test_a_direct_room_is_one_room_for_the_pair_and_nobody_else_can_read_it(world):
    room = await world.chat.open_direct(world.raj.user_id, world.ann_actor)
    same = await world.chat.open_direct(world.ann.user_id, world.raj_actor)
    assert room.id == same.id and room.kind is ChatRoomKind.DIRECT
    assert {room.user_a, room.user_b} == {world.ann.user_id, world.raj.user_id}

    await world.chat.send(_text(room, "just us"), world.ann_actor)
    manager_view = (await world.chat.overview(world.manager)).contacts
    assert all(contact.room_id != room.id for contact in manager_view)         # not even the Manager sees it
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.open_room(room.id, world.manager)
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.list_messages(room.id, None, world.manager)


async def test_you_can_open_a_room_only_with_an_active_teammate_who_may_chat(world):
    for user_id in (world.ann.user_id, world.viewer.user_id, world.outsider.user_id, uuid4()):
        with pytest.raises(InvalidChatPartnerException):
            await world.chat.open_direct(user_id, world.ann_actor)


# ---------------------------------------------------------- messages, unread, files

async def test_messages_unread_counts_and_marking_read(world):
    room = await _team_room(world, world.ann_actor)
    sent = await world.chat.send(_text(room, "  Anyone free for a call?  "), world.ann_actor)
    assert sent.id and sent.body == "Anyone free for a call?" and sent.sender_name == world.ann.name

    raj = await world.chat.overview(world.raj_actor)
    assert raj.team.unread == 1
    ann = await world.chat.overview(world.ann_actor)
    assert ann.team.unread == 0                                                  # your own message is read
    ctx = await world.desk.tickets.context(world.raj_actor)
    assert await world.chat.unread_total(ctx) == 1

    page = await world.chat.open_room(room.id, world.raj_actor)
    assert [m.body for m in page.messages] == ["Anyone free for a call?"] and page.last_message_id == sent.id
    await world.chat.mark_read(room.id, world.raj_actor)
    assert (await world.chat.overview(world.raj_actor)).team.unread == 0
    assert await world.chat.unread_total(ctx) == 0

    later = await world.chat.send(_text(room, "Yes, me"), world.raj_actor)
    assert [m.id for m in await world.chat.list_messages(room.id, sent.id, world.ann_actor)] == [later.id]
    assert (await world.chat.overview(world.ann_actor)).team.unread == 1


async def test_a_repeated_send_is_one_message_and_bad_text_is_refused(world):
    room = await _team_room(world, world.ann_actor)
    first = await world.chat.send(_text(room, "Once", client_request_id="req-1"), world.ann_actor)
    again = await world.chat.send(_text(room, "Once", client_request_id="req-1"), world.ann_actor)
    assert first.id == again.id
    assert len(await world.chat.list_messages(room.id, None, world.ann_actor)) == 1

    with pytest.raises(SupportValidationException):
        await world.chat.send(_text(room, "   "), world.ann_actor)
    with pytest.raises(SupportValidationException):
        await world.chat.send(_text(room, "x" * 4001), world.ann_actor)
    with pytest.raises(SupportValidationException):
        await world.chat.send(_text(room, "hi", client_request_id="r" * 65), world.ann_actor)


async def test_a_file_is_sent_read_by_the_room_and_checked(world):
    room = await world.chat.open_direct(world.raj.user_id, world.ann_actor)
    sent = await world.chat.send(
        _text(room, "", file_name="photo.png", content_type="image/png", data=PNG), world.ann_actor,
    )
    assert sent.body == "" and len(sent.attachments) == 1 and sent.attachments[0].mime_type == "image/png"
    file = sent.attachments[0]

    stored, path = await world.chat.open_attachment(file.id, world.raj_actor)
    assert stored.id == file.id and path.is_file()
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.open_attachment(file.id, world.manager)                 # not in the room
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.open_attachment(uuid4(), world.raj_actor)

    with pytest.raises(SupportValidationException):
        await world.chat.send(_text(room, "", file_name="x.png", content_type="image/png", data=b"not an image"), world.ann_actor)
    with pytest.raises(SupportValidationException):
        await world.chat.send(_text(room, "", file_name="x.exe", content_type="application/x-msdownload", data=b"MZ"), world.ann_actor)


async def test_only_the_sender_deletes_and_the_file_goes_with_it(world):
    room = await _team_room(world, world.ann_actor)
    sent = await world.chat.send(
        _text(room, "Oops", file_name="photo.png", content_type="image/png", data=PNG), world.ann_actor,
    )
    path = (await world.chat.open_attachment(sent.attachments[0].id, world.ann_actor))[1]

    with pytest.raises(SupportPermissionDeniedException):
        await world.chat.delete_message(room.id, sent.id, world.raj_actor)
    with pytest.raises(MessageNotFoundException):
        await world.chat.delete_message(room.id, 999999, world.ann_actor)

    deleted = await world.chat.delete_message(room.id, sent.id, world.ann_actor)
    assert deleted.is_deleted and deleted.body == "" and deleted.attachments == []
    again = await world.chat.delete_message(room.id, sent.id, world.ann_actor)    # a repeat answers the same way
    assert again.is_deleted
    assert not path.exists()
    with pytest.raises(ChatRoomNotFoundException):
        await world.chat.open_attachment(sent.attachments[0].id, world.ann_actor)
    # The row stays so the conversation keeps its shape, and a deleted message is never unread
    assert [m.is_deleted for m in await world.chat.list_messages(room.id, None, world.raj_actor)] == [True]
    assert (await world.chat.overview(world.raj_actor)).team.unread == 0


# ---------------------------------------------------------- live events

def _collect(world, room_id):
    seen: list[SupportEvent] = []
    world.bus.subscribe(lambda event: seen.append(event) if event.data.get("room_id") == str(room_id) else None)
    return seen


async def test_events_name_exactly_the_people_in_the_room(world):
    team_room = await _team_room(world, world.ann_actor)
    direct = await world.chat.open_direct(world.raj.user_id, world.ann_actor)
    team_events, direct_events = _collect(world, team_room.id), _collect(world, direct.id)

    await world.chat.send(_text(team_room, "to all"), world.ann_actor)
    await world.chat.send(_text(direct, "to Raj"), world.ann_actor)
    await asyncio.sleep(0.2)

    (team_event,), (direct_event,) = team_events, direct_events
    assert team_event.type == "chat.message" and team_event.ticket_id == "" and team_event.public is False
    assert set(team_event.audience) == {str(world.ann.user_id), str(world.raj.user_id), str(world.manager.id)}
    assert str(world.viewer.user_id) not in team_event.audience and str(world.outsider.user_id) not in team_event.audience
    assert set(direct_event.audience) == {str(world.ann.user_id), str(world.raj.user_id)}
    assert team_event.data["sender_id"] == str(world.ann.user_id) and "to all" not in json.dumps(team_event.data)

    # A read mark is told only to the reader's own pages
    await world.chat.mark_read(team_room.id, world.raj_actor)
    await asyncio.sleep(0.2)
    assert team_events[-1].type == "chat.read" and team_events[-1].audience == [str(world.raj.user_id)]


async def test_typing_is_told_to_the_others_in_the_room_only(world):
    direct = await world.chat.open_direct(world.raj.user_id, world.ann_actor)
    assert await world.chat.typing_audience(world.ann_actor, direct.id) == [str(world.raj.user_id)]
    assert await world.chat.typing_audience(world.manager, direct.id) is None
    assert await world.chat.typing_audience(world.viewer_actor, direct.id) is None
    assert await world.chat.typing_audience(world.ann_actor, uuid4()) is None
    team_room = await _team_room(world, world.ann_actor)
    assert str(world.ann.user_id) not in await world.chat.typing_audience(world.ann_actor, team_room.id)


# ---------------------------------------------------------- online and last seen

def test_the_status_line_says_online_last_seen_or_offline():
    from datetime import datetime

    from app.modules.support.application.team_chat_handler import status_label

    now = datetime(2026, 12, 5, 18, 30)
    assert status_label(True, None, now) == "Online"
    assert status_label(False, None, now) == "Offline"
    assert status_label(False, datetime(2026, 12, 5, 9, 5), now) == "Last seen today at 9:05 AM"
    assert status_label(False, datetime(2026, 12, 4, 23, 59), now) == "Last seen yesterday at 11:59 PM"
    assert status_label(False, datetime(2026, 11, 20, 14, 0), now) == "Last seen 20 Nov at 2:00 PM"


async def test_a_page_change_is_not_told_as_going_offline_but_a_real_leave_is(monkeypatch):
    from app.modules.support.application import hub as hub_module
    from app.modules.support.application.hub import Connection, SocketHub

    monkeypatch.setattr(hub_module, "PRESENCE_GRACE_S", 0.05)
    hub, user, told = SocketHub(max_connections=10), uuid4(), []
    first = Connection(subscriber=Subscriber(user_id=user), kind="staff")

    async def announce():
        told.append("offline")

    assert hub.arrive(user) is True                       # really came
    hub.add(first)
    hub.remove(first)
    hub.leave(user, announce)
    assert hub.is_present(user) and not hub.is_online(user)   # still counted during the grace period
    assert hub.arrive(user) is False                      # back at once (a page change): nobody was told
    second = Connection(subscriber=Subscriber(user_id=user), kind="staff")
    hub.add(second)
    await asyncio.sleep(0.15)
    assert told == [] and hub.is_online(user)

    hub.remove(second)
    hub.leave(user, announce)
    await asyncio.sleep(0.15)
    assert told == ["offline"] and not hub.is_present(user)


async def test_teammates_see_who_is_online_and_when_the_others_were_last_seen(world):
    from app.main import app
    from app.modules.support.application.hub import Connection, SocketHub

    hub = app.state.application.container.resolve(SocketHub)
    link = Connection(subscriber=Subscriber(user_id=world.raj.user_id, team_id=world.team.id), kind="staff")
    hub.add(link)
    try:
        contacts = {c.user_id: c for c in (await world.chat.overview(world.ann_actor)).contacts}
        assert contacts[world.raj.user_id].online and contacts[world.raj.user_id].status_label == "Online"
        assert not contacts[world.manager.id].online and contacts[world.manager.id].status_label == "Offline"
    finally:
        hub.remove(link)

    seen: list[SupportEvent] = []
    world.bus.subscribe(lambda event: seen.append(event) if event.type == "presence" else None)
    await world.chat.announce_presence(world.raj_actor, False)
    await asyncio.sleep(0.2)
    (event,) = seen
    assert event.ephemeral and event.public is False and event.data["online"] is False
    assert event.data["user_id"] == str(world.raj.user_id) and event.data["label"].startswith("Last seen today at ")
    # Told to the teammates who may chat, not to the person, a Viewer or another team
    assert set(event.audience) == {str(world.ann.user_id), str(world.manager.id)}

    contacts = {c.user_id: c for c in (await world.chat.overview(world.ann_actor)).contacts}
    assert contacts[world.raj.user_id].status_label.startswith("Last seen today at ")
    direct = await world.chat.open_direct(world.raj.user_id, world.ann_actor)
    view = (await world.chat.open_room(direct.id, world.ann_actor)).view
    assert view.other_user_id == world.raj.user_id and view.status_label.startswith("Last seen today at ")

    # Super Admin and a Viewer are in no chat: nothing is told, nothing fails
    await world.chat.announce_presence(world.desk.admin, True)
    await world.chat.announce_presence(world.viewer_actor, True)
    await asyncio.sleep(0.1)
    assert len(seen) == 1


# ---------------------------------------------------------- the portal

async def test_the_chat_screens(api, world):
    ann, raj, viewer = (world.session(world.ann_actor), world.session(world.raj_actor), world.session(world.viewer_actor))

    # Sidebar entry only for those who may chat; Super Admin is not in it
    assert "Team chat" in (await api.get("/support", headers=ann)).text
    assert "Team chat" not in (await api.get("/support", headers=viewer)).text

    home = await api.get("/support/chat", headers=ann, follow_redirects=False)
    room_url = home.headers["location"]
    assert home.status_code in (302, 303, 307) and room_url.startswith("/support/chat/rooms/")
    room_id = room_url.rsplit("/", 1)[1]

    page = (await api.get(room_url, headers=ann)).text
    assert world.raj.name in page and "No messages yet" in page and f'data-room-id="{room_id}"' in page
    assert world.viewer.name not in page

    # Send through fetch (JSON) and read it as the teammate
    sent = await api.post(
        f"{room_url}/messages", headers={**ann, "X-SP-Fetch": "1"},
        data={"body": "Server room is cold today", "client_request_id": "abc123"},
    )
    assert sent.status_code == 200 and sent.json() == {"ok": True, "error": None}
    seen = (await api.get(room_url, headers={**raj, "X-SP-Live": "1"})).text
    assert "Server room is cold today" in seen and "sp-chat-sender" in seen
    badge = (await api.get("/support/_live/counts", headers=raj)).json()["counts"]["chat"]
    assert badge == 1                                                           # a live refresh does not mark it read
    await api.get(room_url, headers=raj)                                        # opening the room does
    assert (await api.get("/support/_live/counts", headers=raj)).json()["counts"]["chat"] == 0

    bad = await api.post(f"{room_url}/messages", headers={**ann, "X-SP-Fetch": "1"}, data={"body": "  "})
    assert bad.json()["ok"] is False and "Write a message" in bad.json()["error"]

    # Delete: only the sender, and the page shows the placeholder
    message_id = int(seen.split('data-message-id="')[1].split('"')[0])
    assert (await api.post(f"{room_url}/messages/{message_id}/delete", headers={**raj, "X-SP-Fetch": "1"})).json()["ok"] is False
    assert (await api.post(f"{room_url}/messages/{message_id}/delete", headers={**ann, "X-SP-Fetch": "1"})).json()["ok"] is True
    assert "This message was deleted" in (await api.get(room_url, headers={**ann, "X-SP-Live": "1"})).text

    # Opening a room with a teammate, and the people who may not
    direct = await api.get(f"/support/chat/with/{world.raj.user_id}", headers=ann, follow_redirects=False)
    assert direct.headers["location"].startswith("/support/chat/rooms/")
    refused = await api.get(f"/support/chat/with/{world.viewer.user_id}", headers=ann, follow_redirects=False)
    assert refused.headers["location"] == "/support/chat?notice=partner"
    assert (await api.get("/support/chat", headers=viewer, follow_redirects=False)).headers["location"] == "/support"
    assert (await api.get(room_url, headers=world.session(world.outsider_actor), follow_redirects=False)).headers["location"] == "/support/chat"


async def test_chat_files_download_only_for_the_room(api, world):
    ann, raj, outsider = (world.session(world.ann_actor), world.session(world.raj_actor), world.session(world.outsider_actor))
    room = await world.chat.open_direct(world.raj.user_id, world.ann_actor)
    sent = await world.chat.send(_text(room, "", file_name="p.png", content_type="image/png", data=PNG), world.ann_actor)
    url = f"/support/chat/attachments/{sent.attachments[0].id}"
    assert (await api.get(url, headers=raj)).status_code == 200
    assert (await api.get(url, headers=world.session(world.manager))).status_code == 404
    assert (await api.get(url, headers=outsider)).status_code == 404
    assert (await api.get(url, follow_redirects=False)).status_code in (302, 303, 307)


# ---------------------------------------------------------- migration backfill

async def test_the_migration_adds_the_permission_to_existing_system_roles_but_not_viewer(world):
    path = next(Path("app/core/database/migrations/versions").glob("*_0017_support_team_chat.py"))
    spec = importlib.util.spec_from_file_location("migration_0017", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    async with world.database.transaction() as session:
        table = SupportRoleModel.__table__
        rows = (await session.execute(table.select().where(table.c.team_id == world.team.id))).all()
        for row in rows:
            await session.execute(table.update().where(table.c.id == row.id).values(
                permissions=[p for p in row.permissions if p != migration.PERMISSION]))

        def run(sync_session):
            bind = sync_session.connection()
            for role_id, permissions in migration._system_roles(bind):
                if migration.PERMISSION not in permissions:
                    migration._write_permissions(bind, role_id, sorted([*permissions, migration.PERMISSION]))
        await session.run_sync(run)
        after = {row.name: row.permissions for row in (await session.execute(table.select().where(table.c.team_id == world.team.id))).all()}
    assert all(migration.PERMISSION in after[name] for name in ("Technical Support", "Ticket Assigner", "Chat Agent", "Caller"))
    assert migration.PERMISSION not in after["Viewer"]
