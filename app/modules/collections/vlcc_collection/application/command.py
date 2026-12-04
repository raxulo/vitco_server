from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.modules.common.settings.domain.enums import WeightUnit
from app.modules.collections.mcc_collection.domain.enums import (
    CollectionShift,
    MilkType,
    QuantityCollectionMode,
    MeasurementMode,
    CollectionStatus,
)
from app.modules.collections.mcc_collection.domain.listing import VlccCollectionFilters
from app.modules.masters.advanced.domain.enums import PaymentMode


@dataclass(slots=True)
class CreateVlccCollectionCommand:

    vlcc_id: UUID
    farmer_id: UUID
    collected_at: datetime   
    shift: CollectionShift
    milk_type: MilkType
    fat_percent: Decimal | None
    snf_percent: Decimal | None
    quantity: Decimal
    quantity_collection_mode: QuantityCollectionMode = QuantityCollectionMode.MANUAL
    weight_unit: WeightUnit = WeightUnit.LITER
    clr_value: Decimal = Decimal("0.00")
    is_datetime_edited: bool = False
    added_water_percent: Decimal = Decimal("0.00")
    protein_percent: Decimal = Decimal("0.00")
    measurement_mode: MeasurementMode = MeasurementMode.MANUAL
    rate_per_unit: Decimal = Decimal("0.00")
    standard_rate: Decimal = Decimal("0.00")
    total_amount: Decimal = Decimal("0.00")
    payment_mode: PaymentMode = PaymentMode.CASH
    status: CollectionStatus = CollectionStatus.UNPAID
    rank: int | None = None
    calibration_fat: Decimal | None = None
    calibration_snf: Decimal | None = None


@dataclass(slots=True)
class UpdateVlccCollectionCommand:

    id: UUID
    vlcc_id: UUID
    farmer_id: UUID
    collected_at: datetime
    shift: CollectionShift
    milk_type: MilkType
    fat_percent: Decimal | None
    snf_percent: Decimal | None
    quantity: Decimal
    quantity_collection_mode: QuantityCollectionMode
    weight_unit: WeightUnit
    measurement_mode: MeasurementMode
    rate_per_unit: Decimal
    total_amount: Decimal
    payment_mode: PaymentMode
    status: CollectionStatus
    # Not sent by the web edit form: None keeps the stored value
    rank: int | None = None
    calibration_fat: Decimal | None = None
    calibration_snf: Decimal | None = None
    clr_value: Decimal | None = None
    is_datetime_edited: bool | None = None
    added_water_percent: Decimal | None = None
    protein_percent: Decimal | None = None
    standard_rate: Decimal | None = None


@dataclass(slots=True)
class DeleteVlccCollectionCommand:

    id: UUID


@dataclass(slots=True)
class BulkDeleteVlccCollectionCommand:

    ids: list[UUID]



@dataclass(slots=True)
class GetVlccCollectionQuery:

    id: UUID


@dataclass(slots=True)
class ListVlccCollectionsQuery:

    page: int = 1
    size: int = 20
    # VLCC name, farmer name or farmer code
    keyword: str | None = None
    # collected_at range: from inclusive, to exclusive
    date_from: datetime | None = None
    date_to: datetime | None = None
    filters: VlccCollectionFilters | None = None

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size
