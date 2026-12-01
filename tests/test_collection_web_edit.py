"""
Editing a collection from the web (`POST /mcc-collections/edit/{id}`, `/vlcc-collections/edit/{id}`).

Regression: the edit flow still read and wrote the removed `collection_number`, so every edit
failed with a 500.

Python 3.13+
"""

from sqlalchemy import select

from app.config.settings import settings
from app.modules.administration.domain.enums import Role
from app.modules.auth.infrastructure.jwt import JWTService
from app.modules.collections.mcc_collection.infrastructure.models import MccCollectionModel
from app.modules.collections.vlcc_collection.infrastructure.models import VlccCollectionModel
from app.modules.common.settings.domain.enums import WeightUnit
from app.modules.farmer.infrastructure.models import FarmerModel
from tests.dataexchange.factories import create_farmers, create_user, create_vlcc
from tests.test_mcc_bulk_collection import _item, _mcc

_HTMX = {"HX-Request": "true"}
# Sent by the mobile app only: the web form has no inputs for them
_EXTRA = {"weight_unit": 1, "is_datetime_edited": True, "added_water_percent": "2.5", "protein_percent": "3.4"}


def _token(user_id, role: Role, own_id=None) -> str:
    claims = {"role": str(int(role)), "name": "Edit Test"}
    if own_id is not None:
        claims["own_id"] = str(own_id)
    return JWTService(secret_key=settings.SECRET_KEY).create_access_token(str(user_id), claims)


def _form(**extra) -> dict:
    return {
        "milk_type": "0", "fat_percent": "4.0", "snf_percent": "8.5", "quantity": "31",
        "quantity_collection_mode": "0", "measurement_mode": "0", "rate_per_unit": "40",
        "total_amount": "1240", "payment_mode": "1", "status": "0", **extra,
    }


def _assert_app_fields_kept(saved) -> None:
    """A web edit must not reset what only the app sets."""
    assert saved.weight_unit == WeightUnit.KILOGRAM
    assert saved.is_datetime_edited is True
    assert float(saved.added_water_percent) == 2.5
    assert float(saved.protein_percent) == 3.4


async def test_web_edit_mcc_collection(api, database):
    admin = await create_user(database, role=Role.ADMIN)
    user_id, mcc_id = await _mcc(database, admin)
    vlcc = await create_vlcc(database, created_by=admin)
    created = await api.post(
        "/api/v1/collections/bulk",
        json={"collection_by": str(mcc_id), "role": int(Role.MCC), "items": [_item(mcc_id, vlcc.id, 1, **_EXTRA)]},
        headers={"Authorization": f"Bearer {_token(user_id, Role.MCC, mcc_id)}"},
    )
    assert created.status_code == 200, created.text
    async with database.transaction() as session:
        collection_id = await session.scalar(select(MccCollectionModel.id).where(MccCollectionModel.mcc_id == mcc_id))

    response = await api.post(
        f"/mcc-collections/edit/{collection_id}",
        data=_form(mcc_id=str(mcc_id), vlcc_id=str(vlcc.id), sample_number="1", can_count="2"),
        cookies={"access_token": _token(admin, Role.ADMIN)},
        headers=_HTMX,
    )

    assert response.status_code == 200, response.text
    async with database.transaction() as session:
        saved = (
            await session.execute(select(MccCollectionModel).where(MccCollectionModel.id == collection_id))
        ).scalar_one()
    assert float(saved.quantity) == 31.0
    _assert_app_fields_kept(saved)


async def test_web_edit_vlcc_collection(api, database):
    admin = await create_user(database, role=Role.ADMIN)
    vlcc = await create_vlcc(database, created_by=admin)
    await create_farmers(database, vlcc, 1)
    async with database.transaction() as session:
        farmer_id = await session.scalar(select(FarmerModel.id).where(FarmerModel.vlcc_id == vlcc.id))
    created = await api.post(
        "/api/v1/collections",
        json={
            "collection_by": str(vlcc.id), "collection_to": str(farmer_id), "role": int(Role.VLCC),
            "collected_at": "2026-11-20T06:30:00", "shift": 0, "milk_type": 0, "quantity": "25.5",
            "fat_percent": "4.2", "snf_percent": "8.6", "rate_per_unit": "40.00", "total_amount": "1020.00",
            "payment_mode": 1, "status": 0, "clr_value": "28.1", **_EXTRA,
        },
        headers={"Authorization": f"Bearer {_token(vlcc.user_id, Role.VLCC, vlcc.id)}"},
    )
    assert created.status_code == 200, created.text
    async with database.transaction() as session:
        collection_id = await session.scalar(select(VlccCollectionModel.id).where(VlccCollectionModel.vlcc_id == vlcc.id))

    cookies = {"access_token": _token(admin, Role.ADMIN)}
    page = await api.get(f"/vlcc-collections/edit/{collection_id}", cookies=cookies)
    assert page.status_code == 200, page.text[:300]

    response = await api.post(
        f"/vlcc-collections/edit/{collection_id}",
        data=_form(vlcc_id=str(vlcc.id), farmer_id=str(farmer_id)),
        cookies=cookies,
        headers=_HTMX,
    )

    assert response.status_code == 200, response.text
    async with database.transaction() as session:
        saved = (
            await session.execute(select(VlccCollectionModel).where(VlccCollectionModel.id == collection_id))
        ).scalar_one()
    assert float(saved.quantity) == 31.0
    _assert_app_fields_kept(saved)
    assert float(saved.clr_value) == 28.1
