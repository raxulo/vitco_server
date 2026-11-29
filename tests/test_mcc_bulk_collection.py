"""
Mobile API `POST /api/v1/collections/bulk` for an MCC user, end to end.

Runs on SQLite by default; set TEST_DATABASE_URL to a PostgreSQL server URL to run it on
asyncpg (where the "failed at item 1: ...asyncpg.Error" report came from).

Python 3.13+
"""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.config.settings import settings
from app.modules.administration.domain.enums import Role
from app.modules.auth.infrastructure.jwt import JWTService
from app.modules.collections.mcc_collection.infrastructure.models import MccCollectionModel
from app.modules.mcc.domain.enums import MccType
from app.modules.mcc.infrastructure.models import MccModel
from tests.dataexchange.factories import create_user, create_vlcc


async def _mcc(database, admin: UUID) -> tuple[UUID, UUID]:
    user_id = await create_user(database, role=Role.MCC, created_by=admin, name="Bulk MCC")
    weight_user = await create_user(database, role=Role.MCC, created_by=admin, name="Weight MCC")
    mcc_id = uuid4()
    async with database.transaction() as session:
        session.add(MccModel(
            id=mcc_id, user_id=user_id, code=f"M{mcc_id.hex[:6]}", name="Bulk MCC",
            mcc_type=MccType.FAT_SNF, created_by=admin,
        ))
        # Samples are issued by a WEIGHT MCC of the same owner
        session.add(MccModel(
            id=uuid4(), user_id=weight_user, code=f"W{uuid4().hex[:6]}", name="Weight MCC",
            mcc_type=MccType.WEIGHT, created_by=admin, sample_start=1, sample_end=1000,
        ))
    return user_id, mcc_id


def _item(mcc_id: UUID, vlcc_id: UUID, sample: int, **extra) -> dict:
    return {
        "collection_by": str(mcc_id), "collection_to": str(vlcc_id),
        "collected_at": "2026-11-20T06:30:00", "shift": 0, "milk_type": 0,
        "quantity": "25.5", "fat_percent": "4.2", "snf_percent": "8.6", "clr_value": "28.1",
        "rate_per_unit": "40.00", "total_amount": "1020.00", "payment_mode": 1, "status": 0,
        "sample_number": sample, "can_count": 2, "mcc_type": int(MccType.FAT_SNF), **extra,
    }


@pytest.mark.parametrize("count", [1, 3])
async def test_mcc_bulk_collection_saves_every_item(api, database, count):
    admin = await create_user(database, role=Role.ADMIN)
    user_id, mcc_id = await _mcc(database, admin)
    vlcc = await create_vlcc(database, created_by=admin)
    token = JWTService(secret_key=settings.SECRET_KEY).create_access_token(
        str(user_id), {"role": str(int(Role.MCC)), "name": "MCC", "own_id": str(mcc_id)}
    )

    response = await api.post(
        "/api/v1/collections/bulk",
        json={"collection_by": str(mcc_id), "role": int(Role.MCC),
              "items": [_item(mcc_id, vlcc.id, sample=i + 1) for i in range(count)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["created_count"] == count
    async with database.transaction() as session:
        saved = await session.scalar(
            select(func.count()).select_from(MccCollectionModel).where(MccCollectionModel.mcc_id == mcc_id)
        )
    assert saved == count


@pytest.mark.parametrize(
    "extra",
    [
        {"collected_at": "2026-11-20T06:30:00+05:30"},
        {"collected_at": "2026-11-20T01:00:00Z"},
        {"collected_at": "2026-11-20T06:30:00.123456"},
        {"sample_number": None, "can_count": None},
        {"total_amount": "0", "rate_per_unit": "0"},
        {"fat_percent": None, "snf_percent": None, "clr_value": None},
        {"fat_percent": "4.256789", "snf_percent": "8.123456", "total_amount": "1020.456"},
        {"rank": 3, "detection_value": "1.5", "calibration_fat": "0.1", "calibration_snf": "0.2"},
        {"quantity_collection_mode": 1, "measurement_mode": 1},
        {"milk_type": 2, "status": 1, "payment_mode": 3},
    ],
    ids=lambda e: ",".join(e),
)
async def test_mcc_bulk_collection_variants(api, database, extra):
    admin = await create_user(database, role=Role.ADMIN)
    user_id, mcc_id = await _mcc(database, admin)
    vlcc = await create_vlcc(database, created_by=admin)
    token = JWTService(secret_key=settings.SECRET_KEY).create_access_token(
        str(user_id), {"role": str(int(Role.MCC)), "name": "MCC", "own_id": str(mcc_id)}
    )

    response = await api.post(
        "/api/v1/collections/bulk",
        json={"collection_by": str(mcc_id), "role": int(Role.MCC), "items": [_item(mcc_id, vlcc.id, sample=1, **extra)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text


async def _post(api, database, items_for):
    admin = await create_user(database, role=Role.ADMIN)
    user_id, mcc_id = await _mcc(database, admin)
    vlcc = await create_vlcc(database, created_by=admin)
    token = JWTService(secret_key=settings.SECRET_KEY).create_access_token(
        str(user_id), {"role": str(int(Role.MCC)), "name": "MCC", "own_id": str(mcc_id)}
    )
    response = await api.post(
        "/api/v1/collections/bulk",
        json={"collection_by": str(mcc_id), "role": int(Role.MCC), "items": items_for(mcc_id, vlcc.id)},
        headers={"Authorization": f"Bearer {token}"},
    )
    async with database.transaction() as session:
        saved = await session.scalar(
            select(func.count()).select_from(MccCollectionModel).where(MccCollectionModel.mcc_id == mcc_id)
        )
    return response, saved


@pytest.mark.parametrize(
    "bad",
    [
        {"fat_percent": "1000"}, {"clr_value": "100000"}, {"quantity": "10000000000"},
        {"total_amount": "100000000000000"}, {"detection_value": "10000000"},
        {"sample_number": 3000000000}, {"can_count": 3000000000},
        {"sample_number": 5000},  # outside the sample range
    ],
    ids=lambda e: ",".join(e),
)
async def test_a_failing_item_is_skipped_and_the_rest_are_saved(api, database, bad):
    response, saved = await _post(api, database, lambda m, v: [
        _item(m, v, sample=1), _item(m, v, sample=2, **bad), _item(m, v, sample=3),
    ])

    body = response.json()
    assert response.status_code == 200, response.text
    assert body["created_count"] == 2 and body["failed_count"] == 1
    assert [f["index"] for f in body["failed_items"]] == [2]
    assert "asyncpg" not in response.text and "SQL" not in response.text
    assert saved == 2


async def test_every_item_failing_is_a_400_and_saves_nothing(api, database):
    response, saved = await _post(api, database, lambda m, v: [
        _item(m, v, sample=1, fat_percent="1000"), _item(m, v, sample=2, fat_percent="1000"),
    ])

    assert response.status_code == 400, response.text
    assert response.json()["failed_count"] == 2
    assert saved == 0
