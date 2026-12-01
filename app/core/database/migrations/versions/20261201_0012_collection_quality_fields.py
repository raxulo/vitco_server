"""collection quality fields and datetime edit permission

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-01 14:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Collections (MCC and VLCC) gain `is_datetime_edited`, `added_water_percent` and `protein_percent`;
VLCC collections also gain `clr_value` (MCC collections already have it). Settings gain
`datetime_edit_enabled`, the permission that lets the mobile app user change a collection's date
and time.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0012'
down_revision: str | Sequence[str] | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _new_columns() -> dict[str, list[sa.Column]]:
    quality = [
        sa.Column('is_datetime_edited', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('added_water_percent', sa.Numeric(6, 3), nullable=False, server_default='0'),
        sa.Column('protein_percent', sa.Numeric(6, 3), nullable=False, server_default='0'),
    ]
    return {
        'mcc_collections': quality,
        'vlcc_collections': [sa.Column('clr_value', sa.Numeric(8, 3), nullable=True), *[c.copy() for c in quality]],
        'settings': [sa.Column('datetime_edit_enabled', sa.Boolean(), nullable=False, server_default=sa.false())],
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
