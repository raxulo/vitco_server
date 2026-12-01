"""
Collection `weight_unit` (LITER / KILOGRAM): mobile API stores and returns it, defaulting to LITER.

Python 3.13+
"""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.config.settings import settings
from app.modules.administration.domain.enums import Role
from app.modules.auth.infrastructure.jwt import JWTService
from app.modules.collections.mcc_collection.infrastructure.models import MccCollectionModel
from app.modules.common.settings.domain.enums import WeightUnit
from tests.dataexchange.factories import create_user, create_vlcc
from tests.test_mcc_bulk_collection import _item, _mcc


@pytest.mark.parametrize(
    ("sent", "expected"),
    [({}, WeightUnit.LITER), ({"weight_unit": int(WeightUnit.KILOGRAM)}, WeightUnit.KILOGRAM)],
)
async def test_mobile_collection_saves_and_returns_weight_unit(api, database, sent, expected):
    admin = await create_user(database, role=Role.ADMIN)
    user_id, mcc_id = await _mcc(database, admin)
    vlcc = await create_vlcc(database, created_by=admin)
    token = JWTService(secret_key=settings.SECRET_KEY).create_access_token(
        str(user_id), {"role": str(int(Role.MCC)), "name": "MCC", "own_id": str(mcc_id)}
    )
    headers = {"Authorization": f"Bearer {token}"}

    response = await api.post(
        "/api/v1/collections/bulk",
        json={"collection_by": str(mcc_id), "role": int(Role.MCC), "items": [_item(mcc_id, vlcc.id, 1, **sent)]},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    async with database.transaction() as session:
        saved = await session.scalar(select(MccCollectionModel.weight_unit).where(MccCollectionModel.mcc_id == mcc_id))
    assert saved == expected

    listing = await api.post("/api/v1/collections/list", json={"role": int(Role.MCC)}, headers=headers)
    assert listing.status_code == 200, listing.text
    assert [item["weight_unit"] for item in listing.json()["items"]] == [int(expected)]


async def test_mobile_collection_saves_and_returns_quality_fields(api, database):
    admin = await create_user(database, role=Role.ADMIN)
    user_id, mcc_id = await _mcc(database, admin)
    vlcc = await create_vlcc(database, created_by=admin)
    token = JWTService(secret_key=settings.SECRET_KEY).create_access_token(
        str(user_id), {"role": str(int(Role.MCC)), "name": "MCC", "own_id": str(mcc_id)}
    )
    headers = {"Authorization": f"Bearer {token}"}
    sent = {"is_datetime_edited": True, "added_water_percent": "2.5", "protein_percent": "3.4", "clr_value": "29.5"}

    response = await api.post(
        "/api/v1/collections/bulk",
        json={"collection_by": str(mcc_id), "role": int(Role.MCC), "items": [_item(mcc_id, vlcc.id, 1, **sent)]},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    listing = await api.post("/api/v1/collections/list", json={"role": int(Role.MCC)}, headers=headers)
    item = listing.json()["items"][0]
    assert item["is_datetime_edited"] is True
    assert float(item["added_water_percent"]) == 2.5
    assert float(item["protein_percent"]) == 3.4
    assert float(item["clr_value"]) == 29.5

    async with database.transaction() as session:
        row = (
            await session.execute(select(MccCollectionModel).where(MccCollectionModel.mcc_id == mcc_id))
        ).scalars().one()
    assert row.is_datetime_edited is True
