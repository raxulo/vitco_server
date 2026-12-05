"""support ticket manager note

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-05 10:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Technical Support: a Manager can pin written instructions on a ticket (staff only, never shown to the
requester). `support_tickets` gains `manager_note`, `manager_note_by` and `manager_note_at`.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0014'
down_revision: str | Sequence[str] | None = '0013'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    existing = _columns('support_tickets')
    with op.batch_alter_table('support_tickets', schema=None) as batch_op:
        if 'manager_note' not in existing:
            batch_op.add_column(sa.Column('manager_note', sa.Text(), nullable=True))
        if 'manager_note_by' not in existing:
            batch_op.add_column(sa.Column('manager_note_by', sa.UUID(), nullable=True))
        if 'manager_note_at' not in existing:
            batch_op.add_column(sa.Column('manager_note_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    existing = _columns('support_tickets')
    with op.batch_alter_table('support_tickets', schema=None) as batch_op:
        for column in ('manager_note_at', 'manager_note_by', 'manager_note'):
            if column in existing:
                batch_op.drop_column(column)
