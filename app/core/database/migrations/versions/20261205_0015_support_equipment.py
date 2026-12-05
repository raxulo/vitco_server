"""support ticket equipment

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-05 12:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Technical Support: a Manager lists the equipment a member must take for a ticket; the member marks it
received (with a note and optional photo) and the Manager approves or rejects it. Adds the table
`support_ticket_equipment` and `support_attachments.equipment_id` for the proof files.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the table and the column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0015'
down_revision: str | Sequence[str] | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def _columns(table: str) -> set[str]:
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_table('support_ticket_equipment'):
        op.create_table('support_ticket_equipment',
        sa.Column('ticket_id', sa.UUID(), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('requested_by', sa.UUID(), nullable=True),
        sa.Column('received_by', sa.UUID(), nullable=True),
        sa.Column('received_at', sa.DateTime(), nullable=True),
        sa.Column('receive_note', sa.Text(), nullable=True),
        sa.Column('approved_by', sa.UUID(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('reject_reason', sa.Text(), nullable=True),
        sa.Column('returned_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['approved_by'], ['users.id'], name=op.f('fk_support_ticket_equipment_approved_by_users')),
        sa.ForeignKeyConstraint(['received_by'], ['users.id'], name=op.f('fk_support_ticket_equipment_received_by_users')),
        sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_support_ticket_equipment_requested_by_users')),
        sa.ForeignKeyConstraint(['ticket_id'], ['support_tickets.id'], name=op.f('fk_support_ticket_equipment_ticket_id_support_tickets'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_ticket_equipment')),
        )
        with op.batch_alter_table('support_ticket_equipment', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_support_ticket_equipment_ticket_id'), ['ticket_id'], unique=False)

    if 'equipment_id' not in _columns('support_attachments'):
        with op.batch_alter_table('support_attachments', schema=None) as batch_op:
            batch_op.add_column(sa.Column('equipment_id', sa.UUID(), nullable=True))
            batch_op.create_index(batch_op.f('ix_support_attachments_equipment_id'), ['equipment_id'], unique=False)
            batch_op.create_foreign_key(
                batch_op.f('fk_support_attachments_equipment_id_support_ticket_equipment'),
                'support_ticket_equipment', ['equipment_id'], ['id'], ondelete='CASCADE',
            )


def downgrade() -> None:
    if 'equipment_id' in _columns('support_attachments'):
        with op.batch_alter_table('support_attachments', schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f('fk_support_attachments_equipment_id_support_ticket_equipment'), type_='foreignkey')
            batch_op.drop_index(batch_op.f('ix_support_attachments_equipment_id'))
            batch_op.drop_column('equipment_id')
    if _has_table('support_ticket_equipment'):
        op.drop_table('support_ticket_equipment')
