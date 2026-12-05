"""support presence (last seen)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-05 21:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Team chat shows who is online and when a teammate was last seen. "Online" comes from the open sockets;
`support_user_presence` keeps the time the last socket of a member closed.

Skipped when the table exists already: a database adopted from `create_all` (SchemaMigrator) can have it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0018'
down_revision: str | Sequence[str] | None = '0017'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('support_user_presence'):
        return
    op.create_table(
        'support_user_presence',
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('user_id'),
    )


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('support_user_presence'):
        op.drop_table('support_user_presence')
