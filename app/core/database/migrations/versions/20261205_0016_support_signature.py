"""support signature requests

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-05 15:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Technical Support: staff ask the requester to sign once the problem is solved; the requester draws a
signature in the app. Adds the table `support_signature_requests` and
`support_attachments.signature_request_id` for the signature image. Existing "Technical Support" template
roles also get `support.ticket.request_signature`, as new teams do.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the table and the column.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0016'
down_revision: str | Sequence[str] | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSION = 'support.ticket.request_signature'


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def _columns(table: str) -> set[str]:
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _technical_support_roles(bind) -> list[tuple[object, list[str]]]:
    roles = sa.table(
        'support_roles', sa.column('id', sa.UUID()), sa.column('name', sa.String()),
        sa.column('is_system', sa.Boolean()), sa.column('permissions', sa.JSON()),
    )
    rows = bind.execute(sa.select(roles.c.id, roles.c.permissions).where(roles.c.name == 'Technical Support', roles.c.is_system.is_(True))).all()
    return [(row[0], list(json.loads(row[1]) if isinstance(row[1], str) else (row[1] or []))) for row in rows]


def _write_permissions(bind, role_id, permissions: list[str]) -> None:
    roles = sa.table('support_roles', sa.column('id', sa.UUID()), sa.column('permissions', sa.JSON()))
    bind.execute(sa.update(roles).where(roles.c.id == role_id).values(permissions=permissions))


def upgrade() -> None:
    if not _has_table('support_signature_requests'):
        op.create_table('support_signature_requests',
        sa.Column('ticket_id', sa.UUID(), nullable=False),
        sa.Column('requested_by', sa.UUID(), nullable=True),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('requested_at', sa.DateTime(), nullable=False),
        sa.Column('responded_at', sa.DateTime(), nullable=True),
        sa.Column('signer_name', sa.String(length=120), nullable=True),
        sa.Column('declined_reason', sa.Text(), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_support_signature_requests_requested_by_users')),
        sa.ForeignKeyConstraint(['ticket_id'], ['support_tickets.id'], name=op.f('fk_support_signature_requests_ticket_id_support_tickets'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_signature_requests')),
        )
        with op.batch_alter_table('support_signature_requests', schema=None) as batch_op:
            batch_op.create_index('ix_support_signature_requests_ticket_requested', ['ticket_id', 'requested_at'], unique=False)

    if 'signature_request_id' not in _columns('support_attachments'):
        with op.batch_alter_table('support_attachments', schema=None) as batch_op:
            batch_op.add_column(sa.Column('signature_request_id', sa.UUID(), nullable=True))
            batch_op.create_index(batch_op.f('ix_support_attachments_signature_request_id'), ['signature_request_id'], unique=False)
            batch_op.create_foreign_key(
                batch_op.f('fk_support_attachments_signature_request_id_support_signature_requests'),
                'support_signature_requests', ['signature_request_id'], ['id'], ondelete='CASCADE',
            )

    bind = op.get_bind()
    for role_id, permissions in _technical_support_roles(bind):
        if PERMISSION not in permissions:
            _write_permissions(bind, role_id, sorted([*permissions, PERMISSION]))


def downgrade() -> None:
    bind = op.get_bind()
    for role_id, permissions in _technical_support_roles(bind):
        if PERMISSION in permissions:
            _write_permissions(bind, role_id, [value for value in permissions if value != PERMISSION])
    if 'signature_request_id' in _columns('support_attachments'):
        with op.batch_alter_table('support_attachments', schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f('fk_support_attachments_signature_request_id_support_signature_requests'), type_='foreignkey')
            batch_op.drop_index(batch_op.f('ix_support_attachments_signature_request_id'))
            batch_op.drop_column('signature_request_id')
    if _has_table('support_signature_requests'):
        op.drop_table('support_signature_requests')
