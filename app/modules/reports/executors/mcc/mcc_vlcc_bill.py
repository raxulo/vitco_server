"""
MCC VLCC Bill, also the "Member Ledger" of a fixed-rate MCC.

One ledger per VLCC. For a fixed-rate MCC (type 3) each ledger's totals also carry
the VLCC's SOC Value and Net Payment (see `ReportExecutor.soc_and_net`).
"""

from collections import defaultdict
from datetime import datetime

from sqlalchemy import Float, cast, func, select

from app.modules.administration.domain.enums import Role
from app.modules.administration.infrastructure.models import UserModel
from app.modules.collections.mcc_collection.infrastructure.models import (
    MccCollectionModel,
)
from app.modules.mcc.domain.enums import MccType
from app.modules.reports.application.dto import (
    LedgerResult,
    ReportMetadata,
    ReportResult,
)
from app.modules.reports.application.queries import ReportQuery
from app.modules.reports.executors.base import ReportExecutor
from app.modules.reports.infrastructure.filters import AppliedOnFilters
from app.modules.vlcc.infrastructure.models import VlccModel


class MccVlccBillExecutor(ReportExecutor):
    __slots__ = ("_database",)

    def __init__(self, database) -> None:
        self._database = database

    async def execute(self, query: ReportQuery) -> ReportResult:
        session = self._database.session
        m, v = MccCollectionModel, VlccModel

        mcc = await self.get_mcc(session, query.mcc_id)
        has_soc = mcc is not None and mcc["mcc_type"] == MccType.FIXED_RATE
        filters = self.filters(m, query)

        vlcc_code_int = self.code_as_int(v.vlcc_code)

        # =========================================================
        # Rows
        # =========================================================
        rows_stmt = (
            select(
                vlcc_code_int.label("vlcc_code_int"),
                v.vlcc_code.label("vlcc_code"),
                v.name.label("vlcc_name"),
                UserModel.mobile.label("vlcc_mobile"),
                m.collected_at.label("date_time"),
                m.shift.label("shift"),
                m.milk_type.label("milk_type"),
                m.quantity.label("quantity"),
                m.fat_percent.label("fat"),
                m.snf_percent.label("snf"),
                m.rate_per_unit.label("rate"),
                m.total_amount.label("amount"),
                m.quantity_collection_mode,
                m.measurement_mode,
            )
            .select_from(m)
            .join(v, v.id == m.vlcc_id)
            .outerjoin(UserModel, UserModel.id == v.user_id)
            .where(
                *filters,
                *self.code_between(v.vlcc_code, query.code_from, query.code_to),
            )
            .order_by(
                vlcc_code_int,
                m.collected_at,
            )
        )

        # =========================================================
        # Totals
        # =========================================================
        totals_stmt = (
            select(
                vlcc_code_int.label("vlcc_code_int"),
                func.coalesce(func.sum(m.quantity), 0).label("quantity"),
                func.coalesce(func.sum(m.total_amount), 0).label("amount"),
                func.coalesce(func.sum(m.quantity * m.fat_percent), 0).label("fat"),
                func.coalesce(func.sum(m.quantity * m.snf_percent), 0).label("snf"),
                # As FLOAT: a NUMERIC(14, 2) result would come back rounded to 2 decimals, not truncated
                func.coalesce(func.sum(cast(m.total_amount, Float) * v.soc_percentage), 0).label("soc_hundredfold"),
            )
            .select_from(m)
            .join(v, v.id == m.vlcc_id)
            .where(
                *filters,
                *self.code_between(v.vlcc_code, query.code_from, query.code_to),
            )
            .group_by(vlcc_code_int)
        )

        rows_result = await session.execute(rows_stmt)
        totals_result = await session.execute(totals_stmt)

        # =========================================================
        # Group rows by VLCC code
        # =========================================================
        grouped: dict[int, list[dict]] = defaultdict(list)
        vlcc_names: dict[int, str] = {}
        vlcc_str_codes: dict[int, str] = {}
        vlcc_mobiles: dict[int, str | None] = {}

        milk_types_map = {0: "Cow", 1: "Buffalo", 2: "Mixed"}
        shift_map = {0: "M", 1: "E"}

        for row in rows_result.mappings():
            code_val = row["vlcc_code_int"]
            vlcc_names[code_val] = row["vlcc_name"]
            vlcc_str_codes[code_val] = row["vlcc_code"]
            vlcc_mobiles[code_val] = row["vlcc_mobile"]

            # Map milk type
            mt = row["milk_type"]
            if hasattr(mt, "value"):
                mt_str = milk_types_map.get(mt.value, mt.name)
            elif isinstance(mt, int):
                mt_str = milk_types_map.get(mt, str(mt))
            else:
                mt_str = str(mt) if mt is not None else "—"

            # Map shift
            sh = row["shift"]
            if hasattr(sh, "value"):
                sh_str = shift_map.get(sh.value, sh.name)
            elif isinstance(sh, int):
                sh_str = shift_map.get(sh, str(sh))
            else:
                sh_str = str(sh) if sh is not None else "—"

            qty = float(row["quantity"] or 0)
            fat = float(row["fat"] or 0)
            snf = float(row["snf"] or 0)

            grouped[code_val].append(
                {
                    "date": row["date_time"].strftime("%d/%m"),
                    "shift": sh_str,
                    "milk_type": mt_str,
                    "quantity": self.marked(qty, self.is_manual(row["quantity_collection_mode"])),
                    "fat": self.marked(fat, self.is_manual(row["measurement_mode"])),
                    "snf": snf,
                    "fat_kg": self.component_kg(row["quantity"], row["fat"]),
                    "snf_kg": self.component_kg(row["quantity"], row["snf"]),
                    "rate": row["rate"],
                    "amount": row["amount"],
                }
            )

        totals = {
            row["vlcc_code_int"]: row
            for row in totals_result.mappings()
        }

        # =========================================================
        # Build ledgers
        # =========================================================
        ledgers = [
            LedgerResult(
                head={
                    "Code": vlcc_str_codes[code_val],
                    "Name": vlcc_names[code_val],
                    "Mobile No": vlcc_mobiles[code_val] or "—",
                },
                rows=grouped[code_val],
                footer={
                    "average_fat": self.avg_fat(totals[code_val]["fat"], totals[code_val]["quantity"]),
                    "average_snf": self.avg_snf(totals[code_val]["snf"], totals[code_val]["quantity"]),
                    "average_rate": self.avg_rate(totals[code_val]["amount"], totals[code_val]["quantity"]),
                    "total_quantity": totals[code_val]["quantity"],
                    "total_amount": totals[code_val]["amount"],
                    **(self._soc_footer(totals[code_val]) if has_soc else {}),
                },
            )
            # One ledger per VLCC, ascending by numeric VLCC code
            for code_val in sorted(grouped)
        ]

        return ReportResult(
            metadata=self.build_metadata(query, mcc),
            report_type=query.report_type.value,
            header=self.headers,
            ledger=ledgers,
            web_only_columns={
                "fat_kg": "FatKg",
                "snf_kg": "SnfKg",
            },
            total=len(ledgers),
            footer={},
            page=query.page,
            size=query.size,
        )

    def _soc_footer(self, total) -> dict[str, float]:
        soc_value, net_payment = self.soc_and_net(total["amount"], total["soc_hundredfold"] / 100)
        return {"soc_value": soc_value, "net_payment": net_payment}

    @property
    def headers(self) -> list[str]:
        return [
            "Date",
            "Shift",
            "M.Type",
            "Qty",
            "Fat",
            "Snf",
            "FatKg",
            "SnfKg",
            "Rate",
            "Amt.",
        ]

    def apply_filters(self) -> AppliedOnFilters:
        return AppliedOnFilters(
            actor_type=Role.MCC,
            date_range=True,
            shift_range=True,
            mcc_id=True,
            is_deleted=True,
        )

    @staticmethod
    def build_metadata(
        query: ReportQuery,
        mcc: dict | None,
    ) -> ReportMetadata:
        address = (mcc.get("city") if mcc else None) or None

        return ReportMetadata(
            time=query.formatted_time,
            start_date=query.formatted_start_date,
            end_date=query.formatted_end_date,
            start_shift=query.formatted_start_shift,
            end_shift=query.formatted_end_shift,
            start_code=query.code_from,
            end_code=query.code_to,
            owner_name=mcc.get("owner_name", None) if mcc else None,
            role="mcc",
            report_name="Member Ledger",
            name=mcc.get("name", "—") if mcc else "—",
            code=mcc.get("code", "—") if mcc else "—",
            address=address,
        )
