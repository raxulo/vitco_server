"""
One-time move of the old app's SQLite data (dairy3.db) into this Postgres database.

    python scripts/migrate_from_sqlite.py --dry-run     do everything, print the report, roll back
    python scripts/migrate_from_sqlite.py               do it for real
    python scripts/migrate_from_sqlite.py --sqlite path/to/other.db --password 12341234

What it moves: admins and sub admins, MCCs, VLCCs (dairy_shops), farmers, units, routes,
items, rate charts (formula / grid / prodata rows and their assignments), VLCC and MCC
collections, dispatches, advances with their partial payments.
Not moved: OTPs, images, products (the marketplace is a different module).

Rules it follows:
- Everything runs in ONE transaction: on any error nothing is saved.
- The Super Admin is NOT migrated: whatever the old Super Admin owned or created is tied to
  the Super Admin already in Postgres (it must exist, or the script stops).
- Every migrated user gets the same default password (--password, default 12341234).
- Ownership is rebuilt the way the app builds it (`created_by`), so each admin sees its
  own MCCs, VLCCs, farmers, collections and payments.
- Old dues count as settled: every collection is posted to the payment ledger with its own
  date, followed at the same moment by its own cash payment, so it is paid one by one.
  Advances and their partial payments are posted with their dates too, and one ADJUSTMENT
  transfer per pair still owed, dated just after the last old entry, clears what is left.
  Every balance ends at 0 and collections are stored as PAID.
- Emails and mobiles are unique here but not in the old data: the first owner keeps it
  (admins, then MCCs, then VLCCs, then farmers); later ones get a generated email / no
  mobile, and the report lists them.
- Route and item codes are unique here but were per admin there: a clashing code gets the
  next free number and the VLCCs / MCCs on that route follow it.
- It refuses to run twice (transfers it creates carry a "legacy:" idempotency key).

Python 3.13+
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import batched
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, insert, select, update  # noqa: E402

from app.core.clock import now_naive_ist  # noqa: E402
from app.modules.administration.domain.enums import Role  # noqa: E402
from app.modules.administration.infrastructure.models import UserModel  # noqa: E402
from app.modules.administration.infrastructure.password import PasswordService  # noqa: E402
from app.modules.advanceditem.infrastructure.models import AdvanceItemModel, AdvanceRecordModel  # noqa: E402
from app.modules.collections.mcc_collection.domain.enums import (  # noqa: E402
    CollectionShift,
    CollectionStatus,
    MeasurementMode,
    QuantityCollectionMode,
)
from app.modules.collections.mcc_collection.infrastructure.models import MccCollectionModel  # noqa: E402
from app.modules.collections.vlcc_collection.infrastructure.models import (  # noqa: E402
    DispatchModel,
    VlccCollectionModel,
)
from app.modules.common.address.infrastructure.models import AddressModel  # noqa: E402
from app.modules.common.bank.infrastructure.models import BankAccountModel  # noqa: E402
from app.modules.common.fixedrate_config.infrastructure.models import FixedRateConfigModel  # noqa: E402
from app.modules.common.milk_quality.infrastructure.models import MilkQualityConfigModel  # noqa: E402
from app.modules.common.settings.domain.enums import (  # noqa: E402
    AnalyzerType,
    CattleType,
    CollectionMode,
    PrinterType,
    ReceiptSize,
    WeightUnit,
)
from app.modules.common.settings.infrastructure.models import SettingsModel  # noqa: E402
from app.modules.farmer.domain.enums import MilkType as FarmerMilkType  # noqa: E402
from app.modules.farmer.infrastructure.models import FarmerModel  # noqa: E402
from app.modules.masters.advanced.domain.enums import PaymentMode  # noqa: E402
from app.modules.masters.items.infrastructure.models import ItemMasterModel  # noqa: E402
from app.modules.masters.route.infrastructure.models import RouteMasterModel  # noqa: E402
from app.modules.masters.units.infrastructure.models import UnitMasterModel  # noqa: E402
from app.modules.mcc.domain.enums import MccType  # noqa: E402
from app.modules.mcc.infrastructure.models import MccModel  # noqa: E402
from app.modules.payments.domain.enums import (  # noqa: E402
    LedgerEntryType,
    PaymentMethod,
    PaymentSourceType,
    PaymentTransferStatus,
)
from app.modules.payments.infrastructure.models import (  # noqa: E402
    AccountBalanceModel,
    PaymentLedgerEntryModel,
    PaymentPairBalanceModel,
    PaymentTransferModel,
)
from app.modules.ratechart.domain.enums import (  # noqa: E402
    MilkType,
    RateCalculationType,
    RateChartStatus,
    RateChartType,
)
from app.modules.ratechart.infrastructure.models import (  # noqa: E402
    ProdataRateRowModel,
    RateChartAssignmentModel,
    RateChartModel,
    RateFormulaConfigModel,
    RateGridModel,
)
from app.modules.vlcc.domain.enums import CollectionMode as VlccEntryMode  # noqa: E402
from app.modules.vlcc.domain.enums import MAX_CHART_RANK, VlccType  # noqa: E402
from app.modules.vlcc.infrastructure.models import VlccModel  # noqa: E402

LEGACY = "legacy:"
DEFAULT_SQLITE = ROOT / "dairy3.db"
CENT = Decimal("0.01")
BATCH = 1000


class DryRunRollback(Exception):
    """Raised at the end of a dry run so the transaction rolls back."""


# =========================================================
# SMALL HELPERS
# =========================================================


def text(value: Any) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def flag(value: Any) -> bool:
    return bool(int(value)) if value not in (None, "") else False


def num(value: Any, default: float = 0.0) -> float:
    return float(value) if value not in (None, "") else default


def dec(value: Any, places: Decimal = CENT) -> Decimal:
    return Decimal(str(value if value not in (None, "") else 0)).quantize(places, rounding=ROUND_HALF_UP)


def dec_or_none(value: Any) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value))


def when(value: Any) -> datetime | None:
    """Old timestamps are naive IST text: '2026-07-09 14:47:03.570000' or '2026-07-27'."""
    value = text(value)
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("T", " ").replace("Z", ""))


def as_enum(enum: type, value: Any, default: Any) -> Any:
    try:
        return enum(int(value))
    except (TypeError, ValueError):
        return default


@dataclass(slots=True)
class Report:
    counts: dict[str, int] = field(default_factory=dict)
    warnings: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    def add(self, name: str, count: int) -> None:
        self.counts[name] = self.counts.get(name, 0) + count

    def warn(self, category: str, message: str) -> None:
        self.warnings[category].append(message)

    def print(self, shown_per_category: int = 15) -> None:
        print("\n=== Rows written ===")
        width = max(map(len, self.counts), default=10)
        for name, count in self.counts.items():
            print(f"  {name.ljust(width)}  {count:>8}")
        if not self.warnings:
            print("\nNo warnings.")
            return
        print("\n=== Warnings ===")
        for category, messages in self.warnings.items():
            print(f"\n[{category}] {len(messages)}")
            for message in messages[:shown_per_category]:
                print(f"  - {message}")
            if len(messages) > shown_per_category:
                print(f"  ... and {len(messages) - shown_per_category} more")


# =========================================================
# PAYMENT LEDGER (same arithmetic as PaymentPostingService.post)
# =========================================================


class Ledger:
    """Posts transfers in memory with their own dates; written in bulk afterwards."""

    __slots__ = ("balance", "version", "last_entry", "pair", "pair_version", "pair_last", "transfers", "entries")

    def __init__(self) -> None:
        self.balance: dict[UUID, Decimal] = defaultdict(Decimal)
        self.version: Counter[UUID] = Counter()
        self.last_entry: dict[UUID, UUID] = {}
        self.pair: dict[tuple[UUID, UUID], Decimal] = defaultdict(Decimal)
        self.pair_version: Counter[tuple[UUID, UUID]] = Counter()
        self.pair_last: dict[tuple[UUID, UUID], UUID] = {}
        self.transfers: list[dict] = []
        self.entries: list[dict] = []

    def post(
        self,
        *,
        sender: UUID,
        receiver: UUID,
        amount: Decimal,
        source_type: PaymentSourceType,
        method: PaymentMethod,
        key: str,
        at: datetime,
        source_id: UUID | None = None,
        description: str | None = None,
    ) -> None:
        transfer_id = uuid4()
        self.transfers.append({
            "id": transfer_id, "sender_id": sender, "receiver_id": receiver, "amount": amount,
            "source_type": source_type, "payment_method": method, "source_id": source_id,
            "idempotency_key": key, "reference": None, "description": description,
            "status": PaymentTransferStatus.POSTED, "created_at": at, "updated_at": at,
        })
        sender_before, receiver_before = self.balance[sender], self.balance[receiver]
        sender_after, receiver_after = sender_before - amount, receiver_before + amount
        sender_entry, receiver_entry = uuid4(), uuid4()
        self.entries.append({
            "id": sender_entry, "transfer_id": transfer_id, "user_id": sender, "counterparty_id": receiver,
            "entry_type": LedgerEntryType.DEBIT, "amount": amount,
            "balance_before": sender_before, "balance_after": sender_after, "created_at": at, "updated_at": at,
        })
        self.entries.append({
            "id": receiver_entry, "transfer_id": transfer_id, "user_id": receiver, "counterparty_id": sender,
            "entry_type": LedgerEntryType.CREDIT, "amount": amount,
            "balance_before": receiver_before, "balance_after": receiver_after, "created_at": at, "updated_at": at,
        })
        self.balance[sender], self.balance[receiver] = sender_after, receiver_after
        self.version[sender] += 1
        self.version[receiver] += 1
        self.last_entry[sender], self.last_entry[receiver] = sender_entry, receiver_entry
        for pair, delta in (((sender, receiver), -amount), ((receiver, sender), amount)):
            self.pair[pair] += delta
            self.pair_version[pair] += 1
            self.pair_last[pair] = transfer_id

    def settle_all(self, at: datetime, note: str) -> int:
        """One ADJUSTMENT per pair that is owed money: the owed side pays it off to 0."""
        count = 0
        for (owed, owing), balance in sorted(self.pair.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))):
            if balance > 0:
                self.post(
                    sender=owed, receiver=owing, amount=balance, source_type=PaymentSourceType.ADJUSTMENT,
                    method=PaymentMethod.SYSTEM, key=f"{LEGACY}settle:{owed}:{owing}", at=at, description=note,
                )
                count += 1
        return count


# =========================================================
# MIGRATION
# =========================================================


class Migration:
    __slots__ = (
        "db", "session", "report", "now", "password_hash", "ledger", "events",
        "taken_emails", "taken_mobiles", "admin_user", "mcc_user", "shop_user", "farmer_user",
        "mcc_id", "vlcc_id", "farmer_id", "shop_weight_unit", "route_code", "unit_id", "item_id",
        "chart_id", "farmer_rank", "shop_admin", "farmer_shop", "existing_accounts", "super_admin",
    )

    def __init__(self, db: sqlite3.Connection, session, report: Report, password_hash: str) -> None:
        self.db = db
        self.session = session
        self.report = report
        self.now = now_naive_ist()
        self.password_hash = password_hash
        self.ledger = Ledger()
        self.events: list[tuple[datetime, int, dict]] = []
        self.taken_emails: set[str] = set()
        self.taken_mobiles: set[str] = set()
        # old id -> new users.id
        self.admin_user: dict[str, UUID] = {}
        self.mcc_user: dict[str, UUID] = {}
        self.shop_user: dict[str, UUID] = {}
        self.farmer_user: dict[int, UUID] = {}
        # old id -> new master row id
        self.mcc_id: dict[str, UUID] = {}
        self.vlcc_id: dict[str, UUID] = {}
        self.farmer_id: dict[int, UUID] = {}
        self.shop_weight_unit: dict[str, WeightUnit] = {}
        self.shop_admin: dict[str, str] = {}
        self.farmer_shop: dict[int, str] = {}
        # (old admin id, old route code) -> new route code
        self.route_code: dict[tuple[str, int], int] = {}
        self.unit_id: dict[str, UUID] = {}
        self.item_id: dict[str, UUID] = {}
        self.chart_id: dict[int, UUID] = {}
        self.farmer_rank: dict[int, int] = {}
        self.existing_accounts: set[UUID] = set()
        self.super_admin: UUID | None = None

    # ---------------------------------------------------------
    # plumbing
    # ---------------------------------------------------------

    def rows(self, sql: str) -> list[sqlite3.Row]:
        return self.db.execute(sql).fetchall()

    async def write(self, model, rows: list[dict], label: str | None = None) -> None:
        for chunk in batched(rows, BATCH):
            await self.session.execute(insert(model), list(chunk))
        self.report.add(label or model.__tablename__, len(rows))

    def any_user(self, legacy_id: Any) -> UUID | None:
        """Owner ids in the old data point at an admin, an MCC or a shop."""
        key = text(legacy_id)
        if key is None:
            return None
        return self.admin_user.get(key) or self.mcc_user.get(key) or self.shop_user.get(key)

    def email(self, raw: Any, fallback: str, who: str) -> str:
        value = (text(raw) or "").lower()
        if value and value not in self.taken_emails:
            self.taken_emails.add(value)
            return value
        self.taken_emails.add(fallback)
        reason = "missing" if not value else f"'{value}' already used"
        self.report.warn("email replaced", f"{who}: {reason} -> {fallback}")
        return fallback

    def mobile(self, raw: Any, who: str) -> str | None:
        value = text(raw)
        if value is None:
            return None
        if value in self.taken_mobiles:
            self.report.warn("mobile dropped (already used)", f"{who}: {value}")
            return None
        self.taken_mobiles.add(value)
        return value

    def user(self, *, name: Any, email: str, mobile: str | None, role: Role, created_by: UUID | None,
             active: bool = True, created_at: datetime | None = None) -> dict:
        at = created_at or self.now
        return {
            "id": uuid4(), "name": (text(name) or "Unnamed")[:150], "email": email, "mobile": mobile,
            "password_hash": self.password_hash, "role": role, "profile_url": None, "created_by": created_by,
            "is_active": active, "is_locked": False, "self_brand": False, "brand_logo_url": None,
            "last_login": None, "is_deleted": False, "deleted_at": None, "deleted_by": None,
            "created_at": at, "updated_at": at,
        }

    def address(self, user_id: UUID, row: sqlite3.Row, *, line: str = "address") -> dict | None:
        keys = row.keys()
        values = {
            "line": text(row[line]) if line in keys else None,
            "city": text(row["city"]) if "city" in keys else None,
            "state": text(row["state"]) if "state" in keys else None,
            "pincode": text(row["pincode"]) if "pincode" in keys else None,
        }
        if not any(values.values()):
            return None
        if values["pincode"] and len(values["pincode"]) > 10:
            values["pincode"] = values["pincode"][:10]
        if values["line"]:
            values["line"] = values["line"][:255]
        return {"id": uuid4(), "user_id": user_id, **values, "created_at": self.now, "updated_at": self.now}

    def bank(self, user_id: UUID, row: sqlite3.Row, owner_name: Any) -> dict | None:
        bank_name, holder = text(row["bank_name"]), text(row["account_holder_name"])
        number, ifsc = text(row["account_number"]), text(row["ifsc_code"])
        if not any((bank_name, holder, number, ifsc)):
            return None
        return {
            "id": uuid4(), "user_id": user_id, "account_holder": (holder or text(owner_name) or "-")[:150],
            "bank_name": bank_name, "account_number": number, "ifsc_code": ifsc, "upi_id": None,
            "created_at": self.now, "updated_at": self.now,
        }

    def settings(self, row: sqlite3.Row) -> dict:
        return {
            "id": uuid4(),
            "analyzer_type": as_enum(AnalyzerType, row["analyzer_type"], AnalyzerType.TYPE_A),
            "analyzer_collection_mode": as_enum(CollectionMode, row["analyzer_collection_type"], CollectionMode.MANUAL),
            "weight_unit": WeightUnit.KILOGRAM if flag(row["is_kg"]) else WeightUnit.LITER,
            "weight_collection_mode": as_enum(CollectionMode, row["weight_collection_type"], CollectionMode.MANUAL),
            "auto_tare_enabled": flag(row["auto_tare"]),
            "morning_collection_start": text(row["morning_start"]) or "06:00",
            "morning_collection_end": text(row["morning_end"]) or "10:00",
            "evening_collection_start": text(row["evening_start"]) or "12:00",
            "evening_collection_end": text(row["evening_end"]) or "22:00",
            "receipt_size": as_enum(ReceiptSize, row["slip_size"], ReceiptSize.SMALL),
            "printer_type": as_enum(PrinterType, row["printer_type"], PrinterType.NONE),
            "printer_enabled": flag(row["printer_enabled"]),
            "cattle_type": as_enum(CattleType, row["cattle_type"], CattleType.COW_AND_BUFFALO),
            "max_rate_chart_count": int(row["max_rate_charts"] or 5),
            "settings_edit_enabled": flag(row["setting_permission"]),
            "rate_chart_edit_enabled": flag(row["rate_chart_permission"]),
            "master_enabled": False,
            "datetime_edit_enabled": False,
            "created_at": self.now, "updated_at": self.now,
        }

    @staticmethod
    def milk_quality(user_id: UUID, row: sqlite3.Row) -> dict:
        fields = ("cow_min_fat", "cow_max_fat", "cow_min_snf", "cow_max_snf",
                  "buffalo_min_fat", "buffalo_max_fat", "buffalo_min_snf", "buffalo_max_snf")
        return {"id": uuid4(), "user_id": user_id, **{name: num(row[name]) for name in fields},
                "standard_fat": 0.0, "standard_snf": 0.0, "fat_snf_adjustment": 0.0}

    def event(self, at: datetime, **transfer: Any) -> None:
        self.events.append((at, len(self.events), transfer))

    def collection_with_payment(self, at: datetime, *, payer: UUID, payee: UUID, amount: Decimal,
                                collection_id: UUID, description: str) -> None:
        """
        The collection (payer owes payee, as the app posts it) and, right after it at the same
        time, its cash payment (the app's manual payment: the paid side is the sender), so every
        old collection shows as paid one by one.
        """
        self.event(at, sender=payer, receiver=payee, amount=amount, source_type=PaymentSourceType.MILK_COLLECTION,
                   method=PaymentMethod.SYSTEM, key=f"{LEGACY}{collection_id}", source_id=collection_id,
                   description=description)
        self.event(at, sender=payee, receiver=payer, amount=amount, source_type=PaymentSourceType.MANUAL,
                   method=PaymentMethod.CASH, key=f"{LEGACY}paid:{collection_id}",
                   description=f"Payment for milk collection of {at:%d-%m-%Y %H:%M}")

    def route_for(self, admin: str, code: Any, who: str) -> int | None:
        if code in (None, ""):
            return None
        code = int(code)
        mapped = self.route_code.get((admin, code))
        if mapped is None:
            self.report.warn("route code not in its admin's routes (kept as is)", f"{who}: route {code}")
            return code
        return mapped

    # ---------------------------------------------------------
    # guards and what already exists in Postgres
    # ---------------------------------------------------------

    async def load_existing(self) -> UUID | None:
        already = await self.session.scalar(
            select(func.count()).select_from(PaymentTransferModel)
            .where(PaymentTransferModel.idempotency_key.like(f"{LEGACY}%"))
        )
        if already:
            raise SystemExit("Refusing to run: this database already holds migrated data (legacy transfers found).")
        for email, mobile in (await self.session.execute(select(UserModel.email, UserModel.mobile))).all():
            if email:
                self.taken_emails.add(email.strip().lower())
            if mobile:
                self.taken_mobiles.add(mobile.strip())
        return await self.session.scalar(
            select(UserModel.id).where(UserModel.role == Role.SUPER_ADMIN, UserModel.is_deleted.is_(False))
            .order_by(UserModel.created_at).limit(1)
        )

    # ---------------------------------------------------------
    # 1. admins / sub admins
    # ---------------------------------------------------------

    async def admins(self) -> None:
        # The Super Admin is never migrated: old Super Admin rows point at the one already here.
        super_id = await self.load_existing()
        if super_id is None:
            raise SystemExit("Refusing to run: no Super Admin in Postgres. Create it first; it is not migrated.")
        users, addresses = [], []
        rows = self.rows("SELECT * FROM admins ORDER BY role, created_at, id")

        def build(row: sqlite3.Row, role: Role, created_by: UUID | None) -> None:
            data = self.user(
                name=row["name"], email=self.email(row["email"], f"admin_{row['id'].lower()}@dairy.local", row["id"]),
                mobile=self.mobile(row["mobile_number"], row["id"]), role=role, created_by=created_by,
                active=flag(row["status"]), created_at=when(row["created_at"]),
            )
            users.append(data)
            self.admin_user[row["id"]] = data["id"]
            if (address := self.address(data["id"], row)) is not None:
                addresses.append(address)

        for row in (r for r in rows if r["role"] == 0):
            self.admin_user[row["id"]] = super_id
            self.report.warn("old Super Admin not migrated (mapped to the existing one)", f"{row['id']} '{text(row['name'])}'")
        self.super_admin = super_id
        for row in (r for r in rows if r["role"] == 1):
            build(row, Role.ADMIN, super_id)
        for row in (r for r in rows if r["role"] == 2):
            parent = self.admin_user.get(text(row["parent_id"]) or "")
            if parent is None:
                self.report.warn("sub admin without parent (placed under Super Admin)", row["id"])
            build(row, Role.SUB_ADMIN, parent or super_id)
        await self.write(UserModel, users, "users (admins)")
        await self.write(AddressModel, addresses, "addresses (admins)")

    # ---------------------------------------------------------
    # 2. units, routes, items
    # ---------------------------------------------------------

    async def masters(self) -> None:
        existing_units = dict((await self.session.execute(select(UnitMasterModel.name, UnitMasterModel.id))).all())
        units = []
        by_admin_name: dict[tuple[str, str], UUID] = {}
        for row in self.rows("SELECT * FROM units ORDER BY created_at, id"):
            name = text(row["name"]) or "-"
            unit_id = existing_units.get(name)
            if unit_id is None:
                unit_id = uuid4()
                at = when(row["created_at"]) or self.now
                units.append({"id": unit_id, "name": name[:50], "is_active": True,
                              "created_by": self.any_user(row["admin_id"]), "created_at": at, "updated_at": at})
                existing_units[name] = unit_id
            self.unit_id[row["id"]] = unit_id
            by_admin_name[(row["admin_id"], name)] = unit_id

        taken_routes = set(await self.session.scalars(select(RouteMasterModel.route_code)))
        routes = []
        for row in self.rows("SELECT * FROM routes ORDER BY created_at, id"):
            code = int(row["code"])
            new_code = code
            if new_code in taken_routes:
                new_code = max(taken_routes) + 1
                self.report.warn("route code renumbered", f"{row['id']} '{text(row['name'])}' ({row['admin_id']}): {code} -> {new_code}")
            taken_routes.add(new_code)
            self.route_code[(row["admin_id"], code)] = new_code
            at = when(row["created_at"]) or self.now
            routes.append({"id": uuid4(), "route_code": new_code, "route_name": (text(row["name"]) or "-")[:150],
                           "is_active": True, "created_by": self.any_user(row["admin_id"]), "created_at": at, "updated_at": at})

        taken_items = set(await self.session.scalars(select(ItemMasterModel.item_code)))
        items = []
        for row in self.rows("SELECT * FROM items ORDER BY created_at, id"):
            unit_name = text(row["unit"]) or "-"
            unit_id = by_admin_name.get((row["admin_id"], unit_name)) or existing_units.get(unit_name) or next(
                (uid for name, uid in existing_units.items() if name.lower() == unit_name.lower()), None)
            if unit_id is None:
                unit_id = uuid4()
                units.append({"id": unit_id, "name": unit_name[:50], "is_active": True,
                              "created_by": self.any_user(row["admin_id"]), "created_at": self.now, "updated_at": self.now})
                existing_units[unit_name] = unit_id
                self.report.warn("unit created for an item", f"{row['id']}: '{unit_name}'")
            code = int(row["code"])
            if code in taken_items:
                new_code = max(taken_items) + 1
                self.report.warn("item code renumbered", f"{row['id']}: {code} -> {new_code}")
                code = new_code
            taken_items.add(code)
            item_id = uuid4()
            self.item_id[row["id"]] = item_id
            at = when(row["created_at"]) or self.now
            items.append({"id": item_id, "item_code": code, "item_name": (text(row["name"]) or "-")[:150],
                          "unit_id": unit_id, "rate": dec(row["rate"], Decimal("0.0001")), "is_active": True,
                          "created_by": self.any_user(row["admin_id"]), "created_at": at, "updated_at": at})
        await self.write(UnitMasterModel, units)
        await self.write(RouteMasterModel, routes)
        await self.write(ItemMasterModel, items)

    # ---------------------------------------------------------
    # 3. MCCs
    # ---------------------------------------------------------

    async def mccs(self) -> None:
        users, addresses, banks, settings, qualities, fixed, mccs = [], [], [], [], [], [], []
        for row in self.rows("SELECT * FROM mccs ORDER BY created_at, id"):
            admin = self.admin_user.get(row["admin_id"])
            if admin is None:
                self.report.warn("skipped: owner missing", f"MCC {row['id']} (admin {row['admin_id']})")
                continue
            user = self.user(
                name=row["name"], email=self.email(row["email"], f"mcc_{row['id'].lower()}@dairy.local", row["id"]),
                mobile=self.mobile(row["phone_number"], row["id"]), role=Role.MCC, created_by=admin,
                created_at=when(row["created_at"]),
            )
            users.append(user)
            self.mcc_user[row["id"]] = user["id"]
            address, bank = self.address(user["id"], row), self.bank(user["id"], row, row["name"])
            setting, quality = self.settings(row), self.milk_quality(user["id"], row)
            rate = {"id": uuid4(), "user_id": user["id"], "fixed_rate": num(row["fixed_rate"]),
                    "less_detection": num(row["less_detection"]), "high_detection": num(row["high_detection"]),
                    "min_fat": num(row["min_fat"]), "max_fat": num(row["max_fat"]),
                    "min_snf": num(row["min_snf"]), "max_snf": num(row["max_snf"])}
            addresses += [address] if address else []
            banks += [bank] if bank else []
            settings.append(setting)
            qualities.append(quality)
            fixed.append(rate)
            mcc_id = uuid4()
            self.mcc_id[row["id"]] = mcc_id
            mccs.append({
                "id": mcc_id, "user_id": user["id"], "code": (text(row["code"]) or row["id"])[:30],
                "name": (text(row["name"]) or row["id"])[:150],
                "mcc_type": as_enum(MccType, row["mcc_type"], MccType.NORMAL),
                "route_code": self.route_for(row["admin_id"], row["route_code"], f"MCC {row['id']}"),
                "sample_start": int(row["sample_start"] or 0), "sample_end": int(row["sample_end"] or 0),
                "visible_member": True, "shift_delay": "00:00",
                "address_id": address["id"] if address else None, "bank_account_id": bank["id"] if bank else None,
                "fixed_rate_config_id": rate["id"], "milk_quality_config_id": quality["id"], "settings_id": setting["id"],
                "is_active": True, "created_by": admin, "updated_by": None,
                "is_deleted": False, "deleted_at": None, "deleted_by": None,
                "created_at": user["created_at"], "updated_at": user["created_at"],
            })
        await self.write(UserModel, users, "users (mcc)")
        await self.write(AddressModel, addresses, "addresses (mcc)")
        await self.write(BankAccountModel, banks, "bank_accounts (mcc)")
        await self.write(SettingsModel, settings, "settings (mcc)")
        await self.write(MilkQualityConfigModel, qualities, "milk_quality_configs (mcc)")
        await self.write(FixedRateConfigModel, fixed)
        await self.write(MccModel, mccs)

    # ---------------------------------------------------------
    # 4. VLCCs (dairy_shops)
    # ---------------------------------------------------------

    async def vlccs(self) -> None:
        users, addresses, banks, settings, qualities, vlccs = [], [], [], [], [], []
        for row in self.rows("SELECT * FROM dairy_shops ORDER BY id"):
            admin = self.admin_user.get(row["admin_id"])
            if admin is None:
                self.report.warn("skipped: owner missing", f"VLCC {row['id']} (admin {row['admin_id']})")
                continue
            active = flag(row["status"])
            user = self.user(
                name=row["name"], email=self.email(row["email"], f"vlcc_{row['id'].lower()}@dairy.local", row["id"]),
                mobile=self.mobile(row["mobile"], row["id"]), role=Role.VLCC, created_by=admin, active=active,
            )
            users.append(user)
            self.shop_user[row["id"]] = user["id"]
            self.shop_admin[row["id"]] = row["admin_id"]
            address, bank = self.address(user["id"], row), self.bank(user["id"], row, row["name"])
            setting, quality = self.settings(row), self.milk_quality(user["id"], row)
            self.shop_weight_unit[row["id"]] = setting["weight_unit"]
            addresses += [address] if address else []
            banks += [bank] if bank else []
            settings.append(setting)
            qualities.append(quality)
            vlcc_id = uuid4()
            self.vlcc_id[row["id"]] = vlcc_id
            vlccs.append({
                "id": vlcc_id, "user_id": user["id"], "uic_code": (text(row["uic"]) or row["id"])[:50],
                "vlcc_code": (text(row["vlcc_code"]) or row["id"])[:30], "name": (text(row["name"]) or row["id"])[:150],
                "contact_person": (text(row["contact_person"]) or "")[:150] or None,
                "address_id": address["id"] if address else None, "bank_account_id": bank["id"] if bank else None,
                "milk_quality_config_id": quality["id"], "settings_id": setting["id"],
                "entry_mode": as_enum(VlccEntryMode, row["entry_type"], VlccEntryMode.MANUAL),
                "route_code": self.route_for(row["admin_id"], row["route_code"], f"VLCC {row['id']}"),
                "soc_percentage": num(row["soc_percentage"]), "farmer_enabled": flag(row["farmer_permission"]),
                "is_active": active, "assigned_chart_rank": 1, "created_by": admin, "vlcc_type": VlccType.NORMAL,
                "is_deleted": False, "deleted_at": None, "deleted_by": None,
                "created_at": self.now, "updated_at": self.now,
            })
        await self.write(UserModel, users, "users (vlcc)")
        await self.write(AddressModel, addresses, "addresses (vlcc)")
        await self.write(BankAccountModel, banks, "bank_accounts (vlcc)")
        await self.write(SettingsModel, settings, "settings (vlcc)")
        await self.write(MilkQualityConfigModel, qualities, "milk_quality_configs (vlcc)")
        await self.write(VlccModel, vlccs)

    # ---------------------------------------------------------
    # 5. rate charts + assignments (also decides farmer ranks)
    # ---------------------------------------------------------

    async def rate_charts(self) -> None:
        charts, formulas = [], []
        for row in self.rows("SELECT * FROM rate_charts ORDER BY id"):
            creator = self.any_user(row["creator_id"])
            if creator is None:
                self.report.warn("rate chart creator missing (no owner set)", f"chart {row['id']} '{text(row['chart_name'])}' by {row['creator_id']}")
            chart_id = uuid4()
            self.chart_id[int(row["id"])] = chart_id
            milk = as_enum(MilkType, row["milk_type"], MilkType.MIXED)
            chart_type = as_enum(RateChartType, row["chart_type"], RateChartType.FORMULA)
            effective = when(row["effective_date"])
            charts.append({
                "id": chart_id, "chart_name": (text(row["chart_name"]) or f"Chart {row['id']}")[:150],
                "chart_type": chart_type, "milk_type": milk,
                "calculation_type": as_enum(RateCalculationType, row["rate_type"], RateCalculationType.FAT_AND_SNF),
                "effective_from": effective.date() if effective else self.now.date(), "effective_to": None,
                "status": as_enum(RateChartStatus, row["status"], RateChartStatus.ACTIVE),
                "created_by": creator, "description": None, "created_at": self.now, "updated_at": self.now,
            })
            if chart_type is RateChartType.FORMULA:
                formulas.append({
                    "id": uuid4(), "rate_chart_id": chart_id, "milk_type": milk,
                    "cow_standard_fat": row["cow_std_fat"], "cow_standard_snf": row["cow_std_snf"],
                    "cow_standard_rate": row["cow_std_rate"], "buffalo_standard_fat": row["buf_std_fat"],
                    "buffalo_standard_snf": row["buf_std_snf"], "buffalo_standard_rate": row["buf_std_rate"],
                    "cow_fat_percentage": row["cow_fat_pct"], "cow_snf_percentage": row["cow_snf_pct"],
                    "buffalo_fat_percentage": row["buf_fat_pct"], "buffalo_snf_percentage": row["buf_snf_pct"],
                    "created_at": self.now, "updated_at": self.now,
                })
        await self.write(RateChartModel, charts)
        await self.write(RateFormulaConfigModel, formulas)

        grid, numbers = [], Counter()
        for row in self.db.execute("SELECT chart_id, fat, snf, rate FROM rate_grids ORDER BY chart_id, id"):
            chart = self.chart_id.get(int(row["chart_id"]))
            if chart is None:
                continue
            numbers[chart] += 1
            grid.append({"id": uuid4(), "rate_chart_id": chart, "row_number": numbers[chart],
                         "fat": num(row["fat"]), "snf": num(row["snf"]), "rate": num(row["rate"])})
        await self.write(RateGridModel, grid)

        prodata, numbers = [], Counter()
        for row in self.rows("SELECT * FROM prodata_rows ORDER BY chart_id, id"):
            chart = self.chart_id.get(int(row["chart_id"]))
            if chart is None:
                continue
            numbers[chart] += 1
            prodata.append({
                "id": uuid4(), "rate_chart_id": chart, "row_number": numbers[chart],
                "fat_min": num(row["fat_min"]), "fat_max": num(row["fat_max"]),
                "snf_min": row["snf_min"], "snf_max": row["snf_max"],
                "fat_rate_per_kg": row["kg_fat_rate"], "snf_rate_per_kg": row["kg_snf_rate"],
                "snf_cutoff": row["snf_cut_off"], "snf_deduction": row["snf_deduction"],
            })
        await self.write(ProdataRateRowModel, prodata)

        # Chart lists in rank order. A farmer's chart is a rank (R1, R2, ...) in its VLCC's list,
        # so a farmer chart missing from that list is appended to it.
        shop_lists: dict[str, list[int]] = defaultdict(list)
        for row in self.rows("SELECT shop_id, chart_id FROM shop_rate_charts ORDER BY shop_id, priority, id"):
            if int(row["chart_id"]) in self.chart_id and int(row["chart_id"]) not in shop_lists[row["shop_id"]]:
                shop_lists[row["shop_id"]].append(int(row["chart_id"]))
        for row in self.rows("SELECT id, shop_id, assigned_rate_chart_id FROM farmers ORDER BY id"):
            chart, shop, farmer = row["assigned_rate_chart_id"], row["shop_id"], int(row["id"])
            if chart in (None, 0, "0"):
                self.farmer_rank[farmer] = 1
                continue
            chart = int(chart)
            if chart not in self.chart_id:
                self.farmer_rank[farmer] = 1
                self.report.warn("farmer chart missing (rank 1 used)", f"farmer {farmer}: chart {chart}")
                continue
            listed = shop_lists[shop]
            if chart not in listed:
                if len(listed) >= MAX_CHART_RANK:
                    self.farmer_rank[farmer] = 1
                    self.report.warn("farmer chart not added: VLCC list full (rank 1 used)", f"farmer {farmer}: chart {chart}")
                    continue
                listed.append(chart)
                self.report.warn("chart added to VLCC list for its farmers", f"{shop}: chart {chart}")
            self.farmer_rank[farmer] = listed.index(chart) + 1

        mcc_lists: dict[str, list[int]] = defaultdict(list)
        for row in self.rows("SELECT mcc_id, chart_id FROM mcc_rate_charts ORDER BY mcc_id, priority, id"):
            if int(row["chart_id"]) in self.chart_id and int(row["chart_id"]) not in mcc_lists[row["mcc_id"]]:
                mcc_lists[row["mcc_id"]].append(int(row["chart_id"]))

        assignments = []
        for lists, users, role in ((shop_lists, self.shop_user, Role.VLCC), (mcc_lists, self.mcc_user, Role.MCC)):
            for legacy, chart_ids in lists.items():
                owner = users.get(legacy)
                if owner is None:
                    continue
                for priority, chart in enumerate(chart_ids):
                    at = self.now + timedelta(microseconds=priority)  # keeps rank order on equal priority too
                    assignments.append({
                        "id": uuid4(), "owner_type": role, "owner_id": owner, "rate_chart_id": self.chart_id[chart],
                        "priority": priority, "is_default": priority == 0, "is_active": True,
                        "created_by": owner, "created_at": at, "updated_at": at,
                    })
        await self.write(RateChartAssignmentModel, assignments)

    # ---------------------------------------------------------
    # 6. farmers
    # ---------------------------------------------------------

    async def farmers(self) -> None:
        users, addresses, banks, farmers = [], [], [], []
        codes = {row["id"]: text(row["vlcc_code"]) for row in self.rows("SELECT id, vlcc_code FROM dairy_shops")}
        for row in self.rows("SELECT * FROM farmers ORDER BY id"):
            legacy, shop = int(row["id"]), row["shop_id"]
            vlcc_user = self.shop_user.get(shop)
            if vlcc_user is None:
                self.report.warn("skipped: VLCC missing", f"farmer {legacy} '{text(row['name'])}' (shop {shop})")
                continue
            code = text(row["code"]) or str(legacy)
            fallback = f"farmer_{codes.get(shop) or shop}_{code}_{uuid4().hex[:6]}@dairy.local".lower().replace(" ", "")
            active = flag(row["status"])
            user = self.user(
                name=row["name"], email=self.email(row["email"], fallback, f"farmer {legacy}"),
                mobile=self.mobile(row["mobile"], f"farmer {legacy}"), role=Role.FARMER, created_by=vlcc_user,
                active=active, created_at=when(row["created_at"]),
            )
            users.append(user)
            self.farmer_user[legacy] = user["id"]
            self.farmer_shop[legacy] = shop
            address, bank = self.address(user["id"], row), self.bank(user["id"], row, row["name"])
            addresses += [address] if address else []
            banks += [bank] if bank else []
            farmer_id = uuid4()
            self.farmer_id[legacy] = farmer_id
            farmers.append({
                "id": farmer_id, "user_id": user["id"], "farmer_code": code[:50], "vlcc_id": self.vlcc_id[shop],
                "address_id": address["id"] if address else None, "bank_account_id": bank["id"] if bank else None,
                "milk_type": as_enum(FarmerMilkType, row["milk_type"], FarmerMilkType.MIXED),
                "assigned_chart_rank": self.farmer_rank.get(legacy, 1), "sms_enabled": flag(row["sms_enabled"]),
                "is_active": active, "created_by": vlcc_user, "updated_by": None,
                "is_deleted": False, "deleted_at": None, "deleted_by": None,
                "created_at": user["created_at"], "updated_at": user["created_at"],
            })
        await self.write(UserModel, users, "users (farmers)")
        await self.write(AddressModel, addresses, "addresses (farmers)")
        await self.write(BankAccountModel, banks, "bank_accounts (farmers)")
        await self.write(FarmerModel, farmers)

    # ---------------------------------------------------------
    # 7. collections and dispatches
    # ---------------------------------------------------------

    async def collections(self) -> None:
        rows_out = []
        for row in self.db.execute("SELECT * FROM milk_collections ORDER BY date, id"):
            farmer, shop = self.farmer_id.get(int(row["farmer_id"])), row["shop_id"]
            vlcc = self.vlcc_id.get(shop)
            if farmer is None or vlcc is None:
                self.report.warn("skipped: VLCC collection without farmer/VLCC", f"milk_collections {row['id']}")
                continue
            collection_id = uuid4()
            collected_at = when(row["date"]) or when(row["created_at"]) or self.now
            created_at = when(row["created_at"]) or collected_at
            amount = dec(row["total_amount"])
            deleted = flag(row["is_deleted"])
            rows_out.append({
                "id": collection_id, "vlcc_id": vlcc, "farmer_id": farmer, "collected_at": collected_at,
                "shift": as_enum(CollectionShift, row["shift"], CollectionShift.MORNING),
                "milk_type": as_enum(MilkType, row["milk_type"], MilkType.MIXED),
                "fat_percent": dec_or_none(row["fat_percentage"]), "snf_percent": dec_or_none(row["snf_percentage"]),
                "clr_value": None, "quantity": dec(row["quantity_ltr"]),
                "quantity_collection_mode": as_enum(QuantityCollectionMode, row["quantity_mode"], QuantityCollectionMode.MANUAL),
                "weight_unit": self.shop_weight_unit.get(shop, WeightUnit.LITER), "is_datetime_edited": False,
                "added_water_percent": Decimal("0"), "protein_percent": Decimal("0"),
                "measurement_mode": as_enum(MeasurementMode, row["measurement_mode"], MeasurementMode.MANUAL),
                "rate_per_unit": dec(row["rate_per_ltr"]), "standard_rate": Decimal("0"), "total_amount": amount,
                "payment_mode": PaymentMode.CASH, "status": CollectionStatus.PAID, "rank": row["rank"],
                "calibration_fat": dec_or_none(row["callibration_fat"]), "calibration_snf": dec_or_none(row["callibration_snf"]),
                "is_deleted": deleted, "created_at": created_at, "updated_at": created_at,
            })
            if not deleted and amount > 0:
                self.collection_with_payment(
                    collected_at, payer=self.shop_user[shop], payee=self.farmer_user[int(row["farmer_id"])],
                    amount=amount, collection_id=collection_id, description=f"Milk collection from {farmer} to {vlcc}",
                )
        await self.write(VlccCollectionModel, rows_out)

        rows_out = []
        for row in self.db.execute("SELECT * FROM mcc_collections ORDER BY date, id"):
            mcc, shop = self.mcc_id.get(row["mcc_id"]), row["shop_id"]
            vlcc = self.vlcc_id.get(shop)
            if mcc is None or vlcc is None:
                self.report.warn("skipped: MCC collection without MCC/VLCC", f"mcc_collections {row['id']}")
                continue
            collection_id = uuid4()
            collected_at = when(row["date"]) or when(row["created_at"]) or self.now
            created_at = when(row["created_at"]) or collected_at
            amount = dec(row["total_amount"])
            deleted = flag(row["is_deleted"])
            rows_out.append({
                "id": collection_id, "mcc_id": mcc, "vlcc_id": vlcc, "collected_at": collected_at,
                "shift": as_enum(CollectionShift, row["shift"], CollectionShift.MORNING),
                "milk_type": as_enum(MilkType, row["milk_type"], MilkType.MIXED),
                "fat_percent": dec_or_none(row["fat_percentage"]), "snf_percent": dec_or_none(row["snf_percentage"]),
                "clr_value": dec_or_none(row["clr_volume"]), "quantity": dec(row["quantity_ltr"]),
                "quantity_collection_mode": as_enum(QuantityCollectionMode, row["quantity_mode"], QuantityCollectionMode.MANUAL),
                "weight_unit": WeightUnit.LITER, "is_datetime_edited": False,
                "added_water_percent": Decimal("0"), "protein_percent": Decimal("0"),
                "measurement_mode": as_enum(MeasurementMode, row["measurement_mode"], MeasurementMode.MANUAL),
                "rate_per_unit": dec(row["rate_per_ltr"]), "standard_rate": Decimal("0"), "total_amount": amount,
                "payment_mode": PaymentMode.CASH, "status": CollectionStatus.PAID, "rank": row["rank"],
                "sample_number": int(row["samples"] or 0), "can_count": int(row["cans"] or 0),
                "detection_value": dec_or_none(row["detection"]),
                "calibration_fat": dec_or_none(row["callibration_fat"]), "calibration_snf": dec_or_none(row["callibration_snf"]),
                "is_deleted": deleted, "created_at": created_at, "updated_at": created_at,
            })
            if not deleted and amount > 0:
                self.collection_with_payment(
                    collected_at, payer=self.mcc_user[row["mcc_id"]], payee=self.shop_user[shop],
                    amount=amount, collection_id=collection_id, description=f"Milk collection from {vlcc} to {mcc}",
                )
        await self.write(MccCollectionModel, rows_out)

        rows_out = []
        for row in self.rows("SELECT * FROM dispatches WHERE COALESCE(is_deleted, 0) = 0 ORDER BY date, id"):
            vlcc = self.vlcc_id.get(row["shop_id"])
            if vlcc is None:
                self.report.warn("skipped: dispatch without VLCC", f"dispatches {row['id']}")
                continue
            collected_at = when(row["date"]) or when(row["created_at"]) or self.now
            created_at = when(row["created_at"]) or collected_at
            rows_out.append({
                "id": uuid4(), "vlcc_id": vlcc, "collected_at": collected_at,
                "shift": as_enum(CollectionShift, row["shift"], CollectionShift.MORNING),
                "fat_percent": dec(row["fat"], Decimal("0.1")), "snf_percent": dec(row["snf"], Decimal("0.1")),
                "quantity": dec(row["qty"]), "can_count": int(row["can"] or 0),
                "quantity_collection_mode": as_enum(QuantityCollectionMode, row["weight_collection_type"], QuantityCollectionMode.MANUAL),
                "measurement_mode": as_enum(MeasurementMode, row["analyzer_collection_type"], MeasurementMode.MANUAL),
                "created_at": created_at, "updated_at": created_at,
            })
        await self.write(DispatchModel, rows_out)

    # ---------------------------------------------------------
    # 8. advances and their partial payments
    # ---------------------------------------------------------

    def advance_receiver(self, row: sqlite3.Row) -> UUID | None:
        if row["farmer_id"] not in (None, ""):
            return self.farmer_user.get(int(row["farmer_id"]))
        for column in ("dairy_id", "mcc_id", "recipient_admin_id"):
            if text(row[column]):
                return self.any_user(row[column])
        return None

    async def cash_item(self) -> UUID:
        """The item that stands for an old cash advance (reused if it already exists)."""
        name, unit_name = "Cash Advance", "Rs"
        unit_id = await self.session.scalar(select(UnitMasterModel.id).where(UnitMasterModel.name == unit_name))
        if unit_id is None:
            unit_id = uuid4()
            await self.write(UnitMasterModel, [{"id": unit_id, "name": unit_name, "is_active": True,
                                                "created_by": self.super_admin, "created_at": self.now, "updated_at": self.now}],
                             "unit_master (cash advance)")
        item_id = await self.session.scalar(
            select(ItemMasterModel.id).where(ItemMasterModel.item_name == name, ItemMasterModel.unit_id == unit_id))
        if item_id is None:
            item_id = uuid4()
            code = (await self.session.scalar(select(func.coalesce(func.max(ItemMasterModel.item_code), 0)))) + 1
            await self.write(ItemMasterModel, [{"id": item_id, "item_code": code, "item_name": name, "unit_id": unit_id,
                                                "rate": Decimal("0"), "is_active": True, "created_by": self.super_admin,
                                                "created_at": self.now, "updated_at": self.now}],
                             "item_master (cash advance)")
            self.report.warn("item created for cash advances", f"'{name}' (code {code}, unit {unit_name})")
        return item_id

    async def advances(self) -> None:
        groups: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for row in self.rows("SELECT * FROM advanced ORDER BY group_id, id"):
            groups[row["group_id"] or row["id"]].append(row)
        cash_item = await self.cash_item() if any(r["item_id"] is None for g in groups.values() for r in g) else None

        records, items, record_of_row = [], [], {}
        parties: dict[str, tuple[UUID, UUID]] = {}
        for group, rows in groups.items():
            first = rows[0]
            receiver, giver = self.advance_receiver(first), self.any_user(first["admin_id"])
            missing_item = [r["item_id"] for r in rows if r["item_id"] is not None and r["item_id"] not in self.item_id]
            if receiver is None or giver is None or receiver == giver or missing_item:
                self.report.warn("skipped advance", f"{group}: receiver={receiver is not None} giver={giver is not None} missing items={missing_item}")
                continue
            record_id = uuid4()
            created_at = when(first["created_at"]) or self.now
            advance_date = when(first["date"]) or created_at
            total = sum((dec(r["amount"]) for r in rows), Decimal("0"))
            notes = next((text(r["note"]) for r in rows if text(r["note"])), None)
            records.append({"id": record_id, "user_id": receiver, "advance_date": advance_date, "total_amount": total,
                            "notes": notes, "created_at": created_at, "created_by": giver})
            for r in rows:
                record_of_row[r["id"]] = group
                if r["item_id"] is None:
                    # Cash advance: no item in the old app, here it is "Cash Advance" 1 x amount
                    item, quantity, rate = cash_item, Decimal("1.000"), dec(r["amount"])
                else:
                    item, quantity, rate = self.item_id[r["item_id"]], dec(r["quantity"], Decimal("0.001")), dec(r["rate"])
                items.append({"id": uuid4(), "advance_record_id": record_id, "item_master_id": item,
                              "quantity": quantity, "unit_rate": rate,
                              "amount": dec(r["amount"]), "created_at": created_at, "updated_at": created_at})
            parties[group] = (receiver, giver)
            if total > 0:
                self.event(created_at, sender=receiver, receiver=giver, amount=total,
                           source_type=PaymentSourceType.ADVANCE, method=PaymentMethod.SYSTEM,
                           key=f"{LEGACY}{record_id}", source_id=record_id, description=notes)
        await self.write(AdvanceRecordModel, records)
        await self.write(AdvanceItemModel, items)

        installments = 0
        for row in self.rows("SELECT * FROM partial_payments ORDER BY created_at, id"):
            group = record_of_row.get(row["advance_id"])
            amount = dec(row["amount"])
            if group is None or amount <= 0:
                self.report.warn("skipped partial payment", f"{row['id']} (advance {row['advance_id']})")
                continue
            receiver, giver = parties[group]
            # The person who took the advance pays it back: the giver "receives" (app's manual payment rule)
            self.event(when(row["created_at"]) or when(row["date"]) or self.now, sender=giver, receiver=receiver,
                       amount=amount, source_type=PaymentSourceType.MANUAL, method=PaymentMethod.CASH,
                       key=f"{LEGACY}pp:{row['id']}", description=f"Advance {group} installment")
            installments += 1
        self.report.add("advance installments (as payments)", installments)

    # ---------------------------------------------------------
    # 9. payments: history with its own dates, then settle to 0
    # ---------------------------------------------------------

    async def payments(self, cutoff: datetime | None) -> datetime:
        self.events.sort(key=lambda item: (item[0], item[1]))
        # Users that were already in Postgres (a reused Super Admin) keep their balance row:
        # the ledger starts from it, and settlement brings it back to the same value.
        parties = list({t[key] for _, _, t in self.events for key in ("sender", "receiver")})
        existing: dict[UUID, tuple[UUID, Decimal, int]] = {}
        for chunk in batched(parties, BATCH):
            for row in (await self.session.execute(
                select(AccountBalanceModel.user_id, AccountBalanceModel.id, AccountBalanceModel.balance,
                       AccountBalanceModel.version).where(AccountBalanceModel.user_id.in_(chunk))
            )).all():
                existing[row.user_id] = (row.id, row.balance, row.version)
        self.existing_accounts = set(existing)
        start = {user: balance for user, (_, balance, _) in existing.items()}
        self.ledger.balance.update(start)
        for at, _, transfer in self.events:
            self.ledger.post(at=at, **transfer)
        last = self.events[-1][0] if self.events else self.now
        settle_at = cutoff or (last + timedelta(seconds=1))
        if settle_at <= last:
            raise SystemExit(f"--cutoff {settle_at} must be after the last old entry ({last}).")
        settled = self.ledger.settle_all(settle_at, f"Old system dues settled till {settle_at:%d-%m-%Y}")
        self.report.add("settlement transfers", settled)

        unsettled = [user for user, bal in self.ledger.balance.items() if bal != start.get(user, Decimal("0"))]
        if unsettled:
            raise RuntimeError(f"{len(unsettled)} balances are not settled after the closing adjustments")

        await self.write(PaymentTransferModel, self.ledger.transfers)
        await self.write(PaymentLedgerEntryModel, self.ledger.entries)
        await self.write(AccountBalanceModel, [
            {"id": uuid4(), "user_id": user, "balance": Decimal("0.00"), "version": self.ledger.version[user],
             "last_ledger_id": self.ledger.last_entry[user], "created_at": settle_at, "updated_at": settle_at}
            for user in self.ledger.balance if user not in existing
        ])
        for user, (row_id, _, version) in existing.items():
            await self.session.execute(
                update(AccountBalanceModel).where(AccountBalanceModel.id == row_id)
                .values(version=version + self.ledger.version[user], last_ledger_id=self.ledger.last_entry[user],
                        updated_at=settle_at)
            )
        self.report.add("account_balances (existing, updated)", len(existing))
        await self.write(PaymentPairBalanceModel, [
            {"id": uuid4(), "user_id": pair[0], "counterparty_id": pair[1], "balance": Decimal("0.00"),
             "version": self.ledger.pair_version[pair], "last_transfer_id": self.ledger.pair_last[pair],
             "created_at": settle_at, "updated_at": settle_at}
            for pair in self.ledger.pair
        ])
        return settle_at

    # ---------------------------------------------------------
    # 10. checks against the old data, read back from Postgres
    # ---------------------------------------------------------

    async def verify(self) -> list[str]:
        problems: list[str] = []

        def old(sql: str) -> Decimal:
            return dec(self.db.execute(sql).fetchone()[0])

        vlccs, mccs = list(self.vlcc_id.values()), list(self.mcc_id.values())
        checks = (
            ("VLCC collection total", old("SELECT SUM(total_amount) FROM milk_collections"),
             select(func.sum(VlccCollectionModel.total_amount)).where(VlccCollectionModel.vlcc_id.in_(vlccs))),
            ("MCC collection total", old("SELECT SUM(total_amount) FROM mcc_collections"),
             select(func.sum(MccCollectionModel.total_amount)).where(MccCollectionModel.mcc_id.in_(mccs))),
            ("VLCC collection count", old("SELECT COUNT(*) FROM milk_collections"),
             select(func.count()).select_from(VlccCollectionModel).where(VlccCollectionModel.vlcc_id.in_(vlccs))),
            ("MCC collection count", old("SELECT COUNT(*) FROM mcc_collections"),
             select(func.count()).select_from(MccCollectionModel).where(MccCollectionModel.mcc_id.in_(mccs))),
        )
        print("\n=== Checks (old SQLite vs new Postgres) ===")
        for name, expected, statement in checks:
            got = dec(await self.session.scalar(statement))
            ok = abs(got - expected) <= Decimal("1.00")  # per-row rounding to 2 places
            print(f"  {'OK ' if ok else 'BAD'} {name}: old {expected}  new {got}")
            if not ok:
                problems.append(name)

        users = [user for user in self.ledger.balance if user not in self.existing_accounts]
        for chunk in batched(users, BATCH):
            nonzero = await self.session.scalar(
                select(func.count()).select_from(AccountBalanceModel)
                .where(AccountBalanceModel.user_id.in_(chunk), AccountBalanceModel.balance != 0))
            credit = await self.session.scalar(
                select(func.coalesce(func.sum(PaymentLedgerEntryModel.amount), 0))
                .where(PaymentLedgerEntryModel.user_id.in_(chunk), PaymentLedgerEntryModel.entry_type == LedgerEntryType.CREDIT))
            debit = await self.session.scalar(
                select(func.coalesce(func.sum(PaymentLedgerEntryModel.amount), 0))
                .where(PaymentLedgerEntryModel.user_id.in_(chunk), PaymentLedgerEntryModel.entry_type == LedgerEntryType.DEBIT))
            if nonzero or credit != debit:
                problems.append("balances not settled")
        print(f"  {'OK ' if 'balances not settled' not in problems else 'BAD'} every migrated balance is 0 and ledger credits = debits")
        return problems


# =========================================================
# COMMAND
# =========================================================


async def _run(sqlite_path: Path, password: str, dry_run: bool, cutoff: datetime | None) -> None:
    from app.main import app

    db = sqlite3.connect(f"file:{sqlite_path.as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    report = Report()
    password_hash = PasswordService().hash(password)

    # Only the database, not the app's full startup (that also recovers Excel jobs).
    container = app.state.application.container
    await container.database.startup()
    try:
        async with container.database.transaction() as session:
            migration = Migration(db, session, report, password_hash)
            steps = (
                ("admins", migration.admins), ("masters", migration.masters), ("mccs", migration.mccs),
                ("vlccs", migration.vlccs), ("rate charts", migration.rate_charts), ("farmers", migration.farmers),
                ("collections", migration.collections), ("advances", migration.advances),
            )
            for name, step in steps:
                print(f"... {name}")
                await step()
                await session.flush()
            print("... payments")
            settled_at = await migration.payments(cutoff)
            await session.flush()
            report.print()
            problems = await migration.verify()
            print(f"\nSettlement dated {settled_at:%d-%m-%Y %H:%M:%S}. Default password for every migrated user: {password}")
            if problems:
                raise RuntimeError(f"Checks failed: {', '.join(problems)}. Nothing was saved.")
            if dry_run:
                raise DryRunRollback
    except DryRunRollback:
        print("\nDRY RUN: everything above was rolled back, nothing was saved.")
        return
    finally:
        await container.database.shutdown()
        db.close()
    print("\nDONE: migration committed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Move the old SQLite app data into this Postgres database.")
    parser.add_argument("--sqlite", type=Path, default=DEFAULT_SQLITE, help=f"old database file (default {DEFAULT_SQLITE.name})")
    parser.add_argument("--password", default="12341234", help="password given to every migrated user")
    parser.add_argument("--dry-run", action="store_true", help="do everything, print the report, then roll back")
    parser.add_argument("--cutoff", type=datetime.fromisoformat, default=None,
                        help="settlement date-time, e.g. '2026-12-20 23:59:59' (default: 1s after the last old entry)")
    arguments = parser.parse_args()
    if not arguments.sqlite.is_file():
        raise SystemExit(f"Not found: {arguments.sqlite}")
    asyncio.run(_run(arguments.sqlite, arguments.password, arguments.dry_run, arguments.cutoff))


if __name__ == "__main__":
    main()
