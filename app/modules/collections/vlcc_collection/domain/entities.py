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
from app.modules.masters.advanced.domain.enums import PaymentMode


@dataclass(slots=True)
class VlccCollection:

    id: UUID
    vlcc_id: UUID
    farmer_id: UUID
    collected_at: datetime
    shift: CollectionShift
    milk_type: MilkType
    fat_percent: Decimal | None
    snf_percent: Decimal | None
    clr_value: Decimal | None
    quantity: Decimal
    quantity_collection_mode: QuantityCollectionMode
    weight_unit: WeightUnit
    is_datetime_edited: bool
    added_water_percent: Decimal
    protein_percent: Decimal
    measurement_mode: MeasurementMode
    rate_per_unit: Decimal
    total_amount: Decimal
    payment_mode: PaymentMode
    status: CollectionStatus
    rank: int | None
    calibration_fat: Decimal | None
    calibration_snf: Decimal | None
    is_deleted: bool
    created_at: datetime
    updated_at: datetime | None
    standard_rate: Decimal = Decimal("0.00")
