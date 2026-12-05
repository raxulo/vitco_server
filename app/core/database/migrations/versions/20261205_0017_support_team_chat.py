"""support team chat

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-05 18:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Technical Support: the members of a team chat with each other, in one group room per team and in rooms of
two. Adds `support_chat_rooms`, `support_chat_reads`, `support_chat_messages` and `support_chat_attachments`.
The team rooms are created the first time a member opens the chat, so no rows are written here. Existing
system roles (all but "Viewer") get `support.teamchat.use`, as the templates of new teams do.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the tables.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0017'
down_revision: str | Sequence[str] | None = '0016'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SEQ = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
PERMISSION = 'support.teamchat.use'
ROLES = ('Technical Support', 'Ticket Assigner', 'Chat Agent', 'Caller')


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def _system_roles(bind) -> list[tuple[object, list[str]]]:
    roles = sa.table(
        'support_roles', sa.column('id', sa.UUID()), sa.column('name', sa.String()),
        sa.column('is_system', sa.Boolean()), sa.column('permissions', sa.JSON()),
    )
    rows = bind.execute(
        sa.select(roles.c.id, roles.c.permissions).where(roles.c.name.in_(ROLES), roles.c.is_system.is_(True))
    ).all()
    return [(row[0], list(json.loads(row[1]) if isinstance(row[1], str) else (row[1] or []))) for row in rows]


def _write_permissions(bind, role_id, permissions: list[str]) -> None:
    roles = sa.table('support_roles', sa.column('id', sa.UUID()), sa.column('permissions', sa.JSON()))
    bind.execute(sa.update(roles).where(roles.c.id == role_id).values(permissions=permissions))


def upgrade() -> None:
    if not _has_table('support_chat_rooms'):
        op.create_table('support_chat_rooms',
        sa.Column('kind', sa.String(length=8), nullable=False),
        sa.Column('team_id', sa.UUID(), nullable=False),
        sa.Column('room_key', sa.String(length=80), nullable=False),
        sa.Column('user_a', sa.UUID(), nullable=True),
        sa.Column('user_b', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['team_id'], ['support_teams.id'], name=op.f('fk_support_chat_rooms_team_id_support_teams'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_a'], ['users.id'], name=op.f('fk_support_chat_rooms_user_a_users')),
        sa.ForeignKeyConstraint(['user_b'], ['users.id'], name=op.f('fk_support_chat_rooms_user_b_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_chat_rooms')),
        sa.UniqueConstraint('room_key', name=op.f('uq_support_chat_rooms_room_key')),
        )
        with op.batch_alter_table('support_chat_rooms', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_support_chat_rooms_team_id'), ['team_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_support_chat_rooms_user_a'), ['user_a'], unique=False)
            batch_op.create_index(batch_op.f('ix_support_chat_rooms_user_b'), ['user_b'], unique=False)

    if not _has_table('support_chat_reads'):
        op.create_table('support_chat_reads',
        sa.Column('room_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('last_read_id', _SEQ, nullable=False),
        sa.ForeignKeyConstraint(['room_id'], ['support_chat_rooms.id'], name=op.f('fk_support_chat_reads_room_id_support_chat_rooms'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_support_chat_reads_user_id_users')),
        sa.PrimaryKeyConstraint('room_id', 'user_id', name=op.f('pk_support_chat_reads')),
        )

    if not _has_table('support_chat_messages'):
        op.create_table('support_chat_messages',
        sa.Column('id', _SEQ, autoincrement=True, nullable=False),
        sa.Column('room_id', sa.UUID(), nullable=False),
        sa.Column('sender_user_id', sa.UUID(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('client_request_id', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('deleted_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['room_id'], ['support_chat_rooms.id'], name=op.f('fk_support_chat_messages_room_id_support_chat_rooms'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sender_user_id'], ['users.id'], name=op.f('fk_support_chat_messages_sender_user_id_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_chat_messages')),
        sa.UniqueConstraint('room_id', 'sender_user_id', 'client_request_id', name='uq_support_chat_messages_client_request'),
        )
        with op.batch_alter_table('support_chat_messages', schema=None) as batch_op:
            batch_op.create_index('ix_support_chat_messages_room_id_id', ['room_id', 'id'], unique=False)

    if not _has_table('support_chat_attachments'):
        op.create_table('support_chat_attachments',
        sa.Column('message_id', _SEQ, nullable=False),
        sa.Column('uploaded_by', sa.UUID(), nullable=True),
        sa.Column('file_name', sa.String(length=255), nullable=False),
        sa.Column('mime_type', sa.String(length=100), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('storage_key', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['message_id'], ['support_chat_messages.id'], name=op.f('fk_support_chat_attachments_message_id_support_chat_messages'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], name=op.f('fk_support_chat_attachments_uploaded_by_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_chat_attachments')),
        )
        with op.batch_alter_table('support_chat_attachments', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_support_chat_attachments_message_id'), ['message_id'], unique=False)

    bind = op.get_bind()
    for role_id, permissions in _system_roles(bind):
        if PERMISSION not in permissions:
            _write_permissions(bind, role_id, sorted([*permissions, PERMISSION]))


def downgrade() -> None:
    bind = op.get_bind()
    for role_id, permissions in _system_roles(bind):
        if PERMISSION in permissions:
            _write_permissions(bind, role_id, [value for value in permissions if value != PERMISSION])
    for table in ('support_chat_attachments', 'support_chat_messages', 'support_chat_reads', 'support_chat_rooms'):
        if _has_table(table):
            op.drop_table(table)
