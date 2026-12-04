from app.modules.common.settings.domain.enums import WeightUnit
from app.modules.mcc.domain.enums import MccType
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel, Field
from app.modules.collections.mcc_collection.domain.enums import (
    CollectionShift,
    MilkType,
    QuantityCollectionMode,
    MeasurementMode,
    CollectionStatus,
)
from app.modules.masters.advanced.domain.enums import PaymentMode


class CreateMccCollectionRequest(BaseModel):

    mcc_id: UUID
    vlcc_id: UUID
    collection_date: datetime
    shift: CollectionShift
    milk_type: MilkType = MilkType.COW
    fat_percent: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("99.99"))
    snf_percent: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("99.99"))
    clr_value: Decimal | None = None
    quantity: Decimal = Field(..., gt=Decimal("0.00"), lt=Decimal("1000000"))
    quantity_collection_mode: QuantityCollectionMode = Field(default=QuantityCollectionMode.MANUAL)
    weight_unit: WeightUnit = Field(default=WeightUnit.LITER)
    measurement_mode: MeasurementMode = Field(default=MeasurementMode.MANUAL)
    rate_per_unit: Decimal = Field(default=Decimal("0.00"))
    standard_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    total_amount: Decimal = Field(default=Decimal("0.00"))
    payment_mode: PaymentMode = Field(default=PaymentMode.CASH)
    status: CollectionStatus = Field(default=CollectionStatus.UNPAID)
    sample_number: int = 0
    can_count: int = 0
    mcc_type: MccType = Field(default=MccType.NORMAL)


class UpdateMccCollectionRequest(BaseModel):

    mcc_id: UUID
    vlcc_id: UUID
    collection_date: datetime
    shift: CollectionShift
    milk_type: MilkType
    fat_percent: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("99.99"))
    snf_percent: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("99.99"))
    clr_value: Decimal | None = None
    quantity: Decimal = Field(..., gt=Decimal("0.000"), lt=Decimal("1000000"))
    quantity_collection_mode: QuantityCollectionMode
    weight_unit: WeightUnit
    measurement_mode: MeasurementMode
    rate_per_unit: Decimal
    standard_rate: Decimal | None = Field(default=None, ge=Decimal("0"))
    total_amount: Decimal
    payment_mode: PaymentMode
    status: CollectionStatus
    sample_number: int
    can_count: int
    mcc_type: MccType = Field(default=MccType.NORMAL)
