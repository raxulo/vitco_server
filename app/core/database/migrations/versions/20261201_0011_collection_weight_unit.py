"""collection weight unit

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-01 10:00:00

Must run on PostgreSQL and SQLite (DECISION-025).

Every collection records the unit its quantity was measured in (`weight_unit`: LITER or
KILOGRAM). Mobile sends it; web takes the collector's saved Weight Unit setting. Existing rows
are LITER, which is what the column defaulted to before the unit was recorded.

Every step is skipped when already done: a database adopted from `create_all`
(SchemaMigrator) can already have the columns.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0011'
down_revision: str | Sequence[str] | None = '0010'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ('mcc_collections', 'vlcc_collections')


def _columns(table: str) -> set[str]:
    return {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    for table in _TABLES:
        if 'weight_unit' in _columns(table):
            continue
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(
                sa.Column(
                    'weight_unit',
                    sa.String(length=16),
                    nullable=False,
                    server_default='LITER',
                )
            )


def downgrade() -> None:
    for table in _TABLES:
        if 'weight_unit' not in _columns(table):
            continue
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_column('weight_unit')
