"""standard fat/snf on milk_quality_configs and standard_rate on collections

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-04 02:55:00

Must run on PostgreSQL and SQLite (DECISION-025).

`milk_quality_configs` gains `standard_fat` and `standard_snf`;
`mcc_collections` and `vlcc_collections` gain `standard_rate`.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0013'
down_revision: str | Sequence[str] | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _new_columns() -> dict[str, list[sa.Column]]:
    return {
        'milk_quality_configs': [
            sa.Column('standard_fat', sa.Float(), nullable=False, server_default='0'),
            sa.Column('standard_snf', sa.Float(), nullable=False, server_default='0'),
        ],
        'mcc_collections': [
            sa.Column('standard_rate', sa.Numeric(12, 2), nullable=False, server_default='0'),
        ],
        'vlcc_collections': [
            sa.Column('standard_rate', sa.Numeric(12, 2), nullable=False, server_default='0'),
        ],
    }


def upgrade() -> None:
    for table, columns in _new_columns().items():
        existing = _columns(table)
        missing = [column for column in columns if column.name not in existing]
        if not missing:
            continue
        with op.batch_alter_table(table, schema=None) as batch_op:
            for column in missing:
                batch_op.add_column(column)


def downgrade() -> None:
    for table, columns in _new_columns().items():
        existing = _columns(table)
        present = [column.name for column in columns if column.name in existing]
        if not present:
            continue
        with op.batch_alter_table(table, schema=None) as batch_op:
            for name in present:
                batch_op.drop_column(name)
