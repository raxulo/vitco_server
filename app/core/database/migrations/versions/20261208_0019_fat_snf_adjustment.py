"""fat snf adjustment on milk_quality_configs

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-08 12:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Skipped when the column exists already: a database adopted from `create_all`
(SchemaMigrator) can have it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0019'
down_revision: str | Sequence[str] | None = '0018'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_column() -> bool:
    columns = sa.inspect(op.get_bind()).get_columns('milk_quality_configs')
    return any(column['name'] == 'fat_snf_adjustment' for column in columns)


def upgrade() -> None:
    if _has_column():
        return
    with op.batch_alter_table('milk_quality_configs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('fat_snf_adjustment', sa.Float(), nullable=False, server_default='0'))


def downgrade() -> None:
    if not _has_column():
        return
    with op.batch_alter_table('milk_quality_configs', schema=None) as batch_op:
        batch_op.drop_column('fat_snf_adjustment')
