"""support team of an admin

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-26 21:30:00

Must run on PostgreSQL and SQLite (DECISION-025).

A Super Admin can give an Admin a support team; tickets raised by anyone under that Admin start in
that team. Admins without a row keep the category's default team, so nothing changes for them.

Skipped when the table exists already: a database adopted from `create_all` (SchemaMigrator) can have it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0020'
down_revision: str | Sequence[str] | None = '0019'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('support_admin_teams'):
        return
    op.create_table(
        'support_admin_teams',
        sa.Column('admin_user_id', sa.UUID(), nullable=False),
        sa.Column('team_id', sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(['admin_user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['team_id'], ['support_teams.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('admin_user_id'),
    )
    op.create_index('ix_support_admin_teams_team_id', 'support_admin_teams', ['team_id'])


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('support_admin_teams'):
        op.drop_table('support_admin_teams')
