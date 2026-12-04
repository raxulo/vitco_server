"""
End-to-end verification for MilkQualityConfig (standard_fat, standard_snf)
and collection standard_rate across MCC/VLCC config, sync API, ratechart
calculation, web collection create/edit, and mobile collection APIs.

Python 3.13+
"""

from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import select

from app.config.settings import settings
from app.modules.administration.domain.enums import Role
from app.modules.auth.infrastructure.jwt import JWTService
from app.modules.collections.mcc_collection.infrastructure.models import MccCollectionModel
from app.modules.collections.vlcc_collection.infrastructure.models import VlccCollectionModel
from app.modules.common.milk_quality.infrastructure.models import MilkQualityConfigModel
from app.modules.mcc.domain.enums import MccType
from app.modules.mcc.infrastructure.models import MccModel
from app.modules.ratechart.domain.enums import MilkType, RateChartStatus, RateChartType
from app.modules.ratechart.infrastructure.models import (
    ProdataRateRowModel,
    RateChartModel,
    RateFormulaConfigModel,
    RateGridModel,
)
from app.modules.vlcc.infrastructure.models import VlccModel
from tests.dataexchange.factories import create_farmers, create_user, unique_mobile
from tests.dataexchange.test_vlcc_import import _run as run_vlcc_import


def _token(user_id: UUID, role: Role, own_id: UUID | None = None) -> str:
    claims = {"role": str(int(role)), "name": "Std Rate Test"}
    if own_id is not None:
        claims["own_id"] = str(own_id)
    return JWTService(secret_key=settings.SECRET_KEY).create_access_token(str(user_id), claims)


async def _create_grid_chart(database, owner_user_id: UUID) -> UUID:
    chart_id = uuid4()
    async with database.transaction() as session:
        session.add(
            RateChartModel(
                id=chart_id,
                chart_name="Std Grid Chart",
                chart_type=RateChartType.CSV,
                milk_type=MilkType.MIXED,
                effective_from=date(2026, 1, 1),
                status=RateChartStatus.ACTIVE,
                created_by=owner_user_id,
            )
        )
        session.add_all(
            [
                RateGridModel(id=uuid4(), rate_chart_id=chart_id, row_number=1, fat=4.0, snf=8.5, rate=38.50),
                RateGridModel(id=uuid4(), rate_chart_id=chart_id, row_number=2, fat=6.0, snf=9.0, rate=52.25),
            ]
        )
    return chart_id


async def test_mcc_and_vlcc_milk_quality_standard_fields_and_sync_apis(api, database):
    admin = await create_user(database, role=Role.ADMIN)
    cookies = {"access_token": _token(admin, Role.ADMIN)}

    mcc_code = f"5{uuid4().int % 100000:05d}"
    create_mcc = await api.post(
        "/mcc/create",
        data={
            "code": mcc_code,
            "name": "Std Test MCC",
            "email": f"mcc_{mcc_code}@example.com",
            "mobile": unique_mobile(),
            "password": "Password123!",
            "mcc_type": "0",
            "cow_min_fat": "2.5",
            "cow_max_fat": "5.5",
            "cow_min_snf": "6.0",
            "cow_max_snf": "10.0",
            "buffalo_min_fat": "5.6",
            "buffalo_max_fat": "12.0",
            "buffalo_min_snf": "7.0",
            "buffalo_max_snf": "14.0",
            "standard_fat": "6.0",
            "standard_snf": "9.0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert create_mcc.status_code == 200, create_mcc.text

    async with database.transaction() as session:
        mcc = await session.scalar(select(MccModel).where(MccModel.code == mcc_code))
        assert mcc is not None and mcc.milk_quality_config_id is not None
        mcc_mq = await session.scalar(
            select(MilkQualityConfigModel).where(MilkQualityConfigModel.id == mcc.milk_quality_config_id)
        )
        assert mcc_mq.standard_fat == 6.0
        assert mcc_mq.standard_snf == 9.0

    # MCC Sync & Detail APIs carry standard_fat & standard_snf
    mcc_headers = {"Authorization": f"Bearer {_token(mcc.user_id, Role.MCC, mcc.id)}"}
    mcc_sync = await api.get("/api/v1/sync", headers=mcc_headers)
    assert mcc_sync.status_code == 200, mcc_sync.text
    sync_mq = mcc_sync.json()["settings"]["milk_quality_config"]
    assert sync_mq["standard_fat"] == 6.0
    assert sync_mq["standard_snf"] == 9.0

    mcc_detail = await api.get(f"/api/v1/mccs/{mcc.id}", headers=mcc_headers)
    assert mcc_detail.status_code == 200, mcc_detail.text
    assert mcc_detail.json()["milk_quality_config"]["standard_fat"] == 6.0
    assert mcc_detail.json()["milk_quality_config"]["standard_snf"] == 9.0

    # Partial update via /api/v1/sync/settings preserves existing fields and updates standard_fat
    patch_res = await api.put(
        "/api/v1/sync/settings",
        json={"milk_quality_config": {"id": str(mcc_mq.id), "standard_fat": 6.5}},
        headers=mcc_headers,
    )
    assert patch_res.status_code == 200, patch_res.text
    async with database.transaction() as session:
        refreshed_mq = await session.scalar(
            select(MilkQualityConfigModel).where(MilkQualityConfigModel.id == mcc.milk_quality_config_id)
        )
        assert refreshed_mq.standard_fat == 6.5
        assert refreshed_mq.standard_snf == 9.0
        assert refreshed_mq.cow_min_fat == 2.5

    # VLCC create via web form + sync/detail APIs
    vlcc_code = f"6{uuid4().int % 100000:05d}"
    create_vlcc_res = await api.post(
        "/vlcc/create",
        data={
            "uic_code": f"U{vlcc_code}",
            "vlcc_code": vlcc_code,
            "name": "Std Test VLCC",
            "email": f"vlcc_{vlcc_code}@example.com",
            "mobile": unique_mobile(),
            "password": "Password123!",
            "cow_min_fat": "2.0",
            "cow_max_fat": "5.0",
            "cow_min_snf": "5.5",
            "cow_max_snf": "10.0",
            "buffalo_min_fat": "5.1",
            "buffalo_max_fat": "11.0",
            "buffalo_min_snf": "7.0",
            "buffalo_max_snf": "15.0",
            "standard_fat": "4.0",
            "standard_snf": "8.5",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert create_vlcc_res.status_code == 200, create_vlcc_res.text

    async with database.transaction() as session:
        vlcc = await session.scalar(select(VlccModel).where(VlccModel.vlcc_code == vlcc_code))
        assert vlcc is not None and vlcc.milk_quality_config_id is not None
        vlcc_mq = await session.scalar(
            select(MilkQualityConfigModel).where(MilkQualityConfigModel.id == vlcc.milk_quality_config_id)
        )
        assert vlcc_mq.standard_fat == 4.0
        assert vlcc_mq.standard_snf == 8.5

    vlcc_headers = {"Authorization": f"Bearer {_token(vlcc.user_id, Role.VLCC, vlcc.id)}"}
    vlcc_sync = await api.get("/api/v1/sync", headers=vlcc_headers)
    assert vlcc_sync.status_code == 200, vlcc_sync.text
    assert vlcc_sync.json()["settings"]["milk_quality_config"]["standard_fat"] == 4.0
    assert vlcc_sync.json()["settings"]["milk_quality_config"]["standard_snf"] == 8.5

    vlcc_detail = await api.get(f"/api/v1/vlcc/{vlcc.id}", headers=vlcc_headers)
    assert vlcc_detail.status_code == 200, vlcc_detail.text
    assert vlcc_detail.json()["milk_quality_config"]["standard_fat"] == 4.0
    assert vlcc_detail.json()["milk_quality_config"]["standard_snf"] == 8.5

    # Web edit/view pages render standard_fat & standard_snf
    mcc_edit_page = await api.get(f"/mcc/edit/{mcc.id}", cookies=cookies)
    assert mcc_edit_page.status_code == 200
    assert 'name="standard_fat"' in mcc_edit_page.text and 'value="6.5"' in mcc_edit_page.text
    assert 'name="standard_snf"' in mcc_edit_page.text and 'value="9.0"' in mcc_edit_page.text

    vlcc_edit_page = await api.get(f"/vlcc/edit/{vlcc.id}", cookies=cookies)
    assert vlcc_edit_page.status_code == 200
    assert 'name="standard_fat"' in vlcc_edit_page.text and 'value="4.0"' in vlcc_edit_page.text
    assert 'name="standard_snf"' in vlcc_edit_page.text and 'value="8.5"' in vlcc_edit_page.text

    mcc_view_page = await api.get(f"/mcc/view/{mcc.id}", cookies=cookies)
    assert mcc_view_page.status_code == 200
    assert "Standard quality" in mcc_view_page.text
    assert "6.5%" in mcc_view_page.text and "9.0%" in mcc_view_page.text

    vlcc_view_page = await api.get(f"/vlcc/view/{vlcc.id}", cookies=cookies)
    assert vlcc_view_page.status_code == 200
    assert "Standard quality" in vlcc_view_page.text
    assert "4.0%" in vlcc_view_page.text and "8.5%" in vlcc_view_page.text


async def test_web_collection_loads_standard_quality_calculates_and_saves_standard_rate(api, database):
    admin = await create_user(database, role=Role.ADMIN)
    cookies = {"access_token": _token(admin, Role.ADMIN)}
    chart_id = await _create_grid_chart(database, admin)

    # Create MCC & VLCC with MilkQualityConfig
    mcc_user = await create_user(database, role=Role.MCC, created_by=admin)
    vlcc_user = await create_user(database, role=Role.VLCC, created_by=admin)
    mcc_id, mcc_mq_id = uuid4(), uuid4()
    vlcc_id, vlcc_mq_id = uuid4(), uuid4()

    async with database.transaction() as session:
        session.add(
            MilkQualityConfigModel(
                id=mcc_mq_id, user_id=mcc_user, cow_min_fat=2.5, cow_max_fat=5.5,
                cow_min_snf=6.0, cow_max_snf=10.0, buffalo_min_fat=5.6, buffalo_max_fat=12.0,
                buffalo_min_snf=7.0, buffalo_max_snf=14.0, standard_fat=6.0, standard_snf=9.0,
            )
        )
        session.add(
            MccModel(
                id=mcc_id, user_id=mcc_user, code=f"M{mcc_id.hex[:5]}", name="MCC Std",
                mcc_type=MccType.NORMAL, milk_quality_config_id=mcc_mq_id, created_by=admin,
            )
        )
        session.add(
            MilkQualityConfigModel(
                id=vlcc_mq_id, user_id=vlcc_user, cow_min_fat=2.5, cow_max_fat=5.5,
                cow_min_snf=6.0, cow_max_snf=10.0, buffalo_min_fat=5.6, buffalo_max_fat=12.0,
                buffalo_min_snf=7.0, buffalo_max_snf=14.0, standard_fat=4.0, standard_snf=8.5,
            )
        )
        session.add(
            VlccModel(
                id=vlcc_id, user_id=vlcc_user, uic_code=f"U{vlcc_id.hex[:5]}", vlcc_code=f"V{vlcc_id.hex[:5]}",
                name="VLCC Std", milk_quality_config_id=vlcc_mq_id, created_by=admin, assigned_chart_rank=1,
            )
        )

    class _VlccRef:
        id = vlcc_id
        user_id = vlcc_user

    await create_farmers(database, _VlccRef(), 1)
    from app.modules.farmer.infrastructure.models import FarmerModel
    async with database.transaction() as session:
        farmer_id = await session.scalar(select(FarmerModel.id).where(FarmerModel.vlcc_id == vlcc_id))

    # 1. Selecting MCC / VLCC loads standard_fat & standard_snf onto the form
    mcc_form = await api.get(f"/mcc-collections/load-form?mcc_id={mcc_id}", cookies=cookies)
    assert mcc_form.status_code == 200
    assert 'data-standard-fat="6.0"' in mcc_form.text
    assert 'data-standard-snf="9.0"' in mcc_form.text

    vlcc_form = await api.get(f"/vlcc-collections/load-form?vlcc_id={vlcc_id}", cookies=cookies)
    assert vlcc_form.status_code == 200
    assert 'data-standard-fat="4.0"' in vlcc_form.text
    assert 'data-standard-snf="8.5"' in vlcc_form.text

    # 2. /ratecharts/get-rate returns both rate_per_unit and standard_rate
    rate_html = await api.get(
        f"/ratecharts/get-rate?chart_id={chart_id}&fat_percent=4.0&snf_percent=8.5&milk_type=0&standard_fat=6.0&standard_snf=9.0",
        cookies=cookies,
    )
    assert rate_html.status_code == 200
    assert 'value="38.50"' in rate_html.text
    assert 'id="cf-standard-rate" value="52.25"' in rate_html.text

    # 3. Web create MCC & VLCC collection computes & saves standard_rate server-side from chart_id
    mcc_create = await api.post(
        "/mcc-collections/create",
        data={
            "mcc_id": str(mcc_id), "vlcc_id": str(vlcc_id), "chart_id": str(chart_id),
            "milk_type": "0", "fat_percent": "4.0", "snf_percent": "8.5",
            "quantity": "10.00", "rate_per_unit": "38.50", "total_amount": "385.00",
            "payment_mode": "1", "status": "0", "mcc_type": "0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert mcc_create.status_code == 200, mcc_create.text
    async with database.transaction() as session:
        saved_mcc = await session.scalar(select(MccCollectionModel).where(MccCollectionModel.mcc_id == mcc_id))
        assert float(saved_mcc.standard_rate) == 52.25

    vlcc_create = await api.post(
        "/vlcc-collections/create",
        data={
            "vlcc_id": str(vlcc_id), "farmer_id": str(farmer_id), "chart_id": str(chart_id),
            "milk_type": "0", "fat_percent": "6.0", "snf_percent": "9.0",
            "quantity": "10.00", "rate_per_unit": "52.25", "total_amount": "522.50",
            "payment_mode": "1", "status": "0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert vlcc_create.status_code == 200, vlcc_create.text
    async with database.transaction() as session:
        saved_vlcc = await session.scalar(select(VlccCollectionModel).where(VlccCollectionModel.vlcc_id == vlcc_id))
        assert float(saved_vlcc.standard_rate) == 38.50


async def test_mobile_collection_api_saves_and_returns_standard_rate(api, database):
    admin = await create_user(database, role=Role.ADMIN)
    mcc_user = await create_user(database, role=Role.MCC, created_by=admin)
    vlcc_user = await create_user(database, role=Role.VLCC, created_by=admin)
    mcc_id, vlcc_id = uuid4(), uuid4()

    async with database.transaction() as session:
        session.add(
            MccModel(
                id=mcc_id, user_id=mcc_user, code=f"A{mcc_id.hex[:5]}", name="API MCC",
                mcc_type=MccType.FAT_SNF, created_by=admin,
            )
        )
        session.add(
            VlccModel(
                id=vlcc_id, user_id=vlcc_user, uic_code=f"UA{vlcc_id.hex[:5]}", vlcc_code=f"VA{vlcc_id.hex[:5]}",
                name="API VLCC", created_by=admin, assigned_chart_rank=1,
            )
        )

    class _VlccRef:
        id = vlcc_id
        user_id = vlcc_user

    await create_farmers(database, _VlccRef(), 1)
    from app.modules.farmer.infrastructure.models import FarmerModel
    async with database.transaction() as session:
        farmer_id = await session.scalar(select(FarmerModel.id).where(FarmerModel.vlcc_id == vlcc_id))

    # MCC single + list
    mcc_headers = {"Authorization": f"Bearer {_token(mcc_user, Role.MCC, mcc_id)}"}
    mcc_post = await api.post(
        "/api/v1/collections",
        json={
            "collection_by": str(mcc_id), "collection_to": str(vlcc_id), "role": int(Role.MCC),
            "collected_at": "2026-12-04T06:30:00", "shift": 0, "milk_type": 0, "quantity": "20.0",
            "fat_percent": "4.2", "snf_percent": "8.6", "rate_per_unit": "40.00",
            "standard_rate": "44.50", "total_amount": "800.00", "payment_mode": 1, "status": 0,
        },
        headers=mcc_headers,
    )
    assert mcc_post.status_code == 200, mcc_post.text
    assert float(mcc_post.json()["collection"]["standard_rate"]) == 44.50

    mcc_list = await api.post("/api/v1/collections/list", json={}, headers=mcc_headers)
    assert mcc_list.status_code == 200, mcc_list.text
    assert float(mcc_list.json()["items"][0]["standard_rate"]) == 44.50

    # VLCC bulk + list
    vlcc_headers = {"Authorization": f"Bearer {_token(vlcc_user, Role.VLCC, vlcc_id)}"}
    vlcc_bulk = await api.post(
        "/api/v1/collections/bulk",
        json={
            "collection_by": str(vlcc_id), "role": int(Role.VLCC),
            "items": [{
                "collection_by": str(vlcc_id), "collection_to": str(farmer_id), "role": int(Role.VLCC),
                "collected_at": "2026-12-04T06:40:00", "shift": 0, "milk_type": 0, "quantity": "15.0",
                "fat_percent": "4.5", "snf_percent": "8.7", "rate_per_unit": "42.00",
                "standard_rate": "39.75", "total_amount": "630.00", "payment_mode": 1, "status": 0,
            }],
        },
        headers=vlcc_headers,
    )
    assert vlcc_bulk.status_code == 200, vlcc_bulk.text
    assert float(vlcc_bulk.json()["collections"][0]["standard_rate"]) == 39.75

    vlcc_list = await api.post("/api/v1/collections/list", json={}, headers=vlcc_headers)
    assert vlcc_list.status_code == 200, vlcc_list.text
    assert float(vlcc_list.json()["items"][0]["standard_rate"]) == 39.75


async def test_prodata_formula_web_edit_limit_and_excel_import_edge_cases(api, database, tmp_path):
    admin = await create_user(database, role=Role.ADMIN)
    cookies = {"access_token": _token(admin, Role.ADMIN)}

    # 1. Prodata & Formula rate charts for /ratecharts/get-rate + standard_fat=0 fallback
    prodata_id, formula_id = uuid4(), uuid4()
    async with database.transaction() as session:
        session.add_all([
            RateChartModel(
                id=prodata_id, chart_name="Prodata Std", chart_type=RateChartType.PRODATA,
                milk_type=MilkType.MIXED, effective_from=date(2026, 1, 1), status=RateChartStatus.ACTIVE, created_by=admin,
            ),
            RateChartModel(
                id=formula_id, chart_name="Formula Std", chart_type=RateChartType.FORMULA,
                milk_type=MilkType.MIXED, effective_from=date(2026, 1, 1), status=RateChartStatus.ACTIVE, created_by=admin,
            ),
        ])
        await session.flush()
        session.add(ProdataRateRowModel(
            id=uuid4(), rate_chart_id=prodata_id, row_number=1, fat_min=3.0, fat_max=9.0,
            fat_rate_per_kg=500.0, snf_rate_per_kg=200.0, snf_cutoff=None, snf_deduction=0.0,
        ))
        session.add(RateFormulaConfigModel(
            id=uuid4(), rate_chart_id=formula_id, milk_type=MilkType.MIXED,
            cow_standard_fat=4.0, cow_standard_snf=8.5, cow_standard_rate=40.0,
            cow_fat_percentage=60.0, cow_snf_percentage=40.0,
            buffalo_standard_fat=6.0, buffalo_standard_snf=9.0, buffalo_standard_rate=60.0,
            buffalo_fat_percentage=60.0, buffalo_snf_percentage=40.0,
        ))

    # Prodata: 4.0*500/100 + 8.5*200/100 = 20 + 17 = 37.00; standard (6.0, 9.0): 30 + 18 = 48.00
    prodata_html = await api.get(
        f"/ratecharts/get-rate?chart_id={prodata_id}&fat_percent=4.0&snf_percent=8.5&milk_type=0&standard_fat=6.0&standard_snf=9.0",
        cookies=cookies,
    )
    assert prodata_html.status_code == 200
    assert 'value="37.00"' in prodata_html.text
    assert 'id="cf-standard-rate" value="48.00"' in prodata_html.text

    # Formula (Cow): at standard_fat=4.0, standard_snf=8.5 -> cow_standard_rate = 40.00
    formula_html = await api.get(
        f"/ratecharts/get-rate?chart_id={formula_id}&fat_percent=4.0&snf_percent=8.5&milk_type=0&standard_fat=4.0&standard_snf=8.5",
        cookies=cookies,
    )
    assert formula_html.status_code == 200
    assert 'value="40.00"' in formula_html.text
    assert 'id="cf-standard-rate" value="40.00"' in formula_html.text

    # Standard fat=0 -> standard_rate falls back cleanly to 0.00
    zero_std_html = await api.get(
        f"/ratecharts/get-rate?chart_id={prodata_id}&fat_percent=4.0&snf_percent=8.5&milk_type=0&standard_fat=0&standard_snf=8.5",
        cookies=cookies,
    )
    assert zero_std_html.status_code == 200
    assert 'id="cf-standard-rate" value="0.00"' in zero_std_html.text

    # 2. Excel VLCC Import saves standard_fat & standard_snf + validation limit check on VLCC edit
    code = f"7{uuid4().int % 100000:05d}"
    ctx, _ = await run_vlcc_import(
        database, admin, tmp_path,
        [{
            "vlcc_code": code, "uic_code": f"U{code}", "vlcc_name": "Excel Std VLCC",
            "user_name": "Excel Op", "mobile": unique_mobile(),
            "standard_fat": 5.2, "standard_snf": 8.8,
        }],
    )
    assert ctx.inserted == 1 and ctx.discarded == 0
    async with database.transaction() as session:
        v_imp = await session.scalar(select(VlccModel).where(VlccModel.vlcc_code == code))
        mq_imp = await session.scalar(select(MilkQualityConfigModel).where(MilkQualityConfigModel.id == v_imp.milk_quality_config_id))
        assert mq_imp.standard_fat == 5.2 and mq_imp.standard_snf == 8.8

    # 3. Web VLCC edit updates standard_fat & standard_snf, and >99.99 is rejected with 422
    bad_vlcc = await api.post(
        f"/vlcc/edit/{v_imp.id}",
        data={
            "uic_code": f"U{code}", "vlcc_code": code, "name": "Excel Std VLCC",
            "email": f"v_{code}@example.com", "mobile": unique_mobile(),
            "standard_fat": "120.0", "standard_snf": "8.8",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert bad_vlcc.status_code == 422

    good_vlcc = await api.post(
        f"/vlcc/edit/{v_imp.id}",
        data={
            "uic_code": f"U{code}", "vlcc_code": code, "name": "Excel Std VLCC",
            "email": f"v_{code}@example.com", "mobile": unique_mobile(),
            "cow_min_fat": "2.5", "cow_max_fat": "5.5", "cow_min_snf": "6.0", "cow_max_snf": "10.0",
            "buffalo_min_fat": "5.6", "buffalo_max_fat": "12.0", "buffalo_min_snf": "7.0", "buffalo_max_snf": "14.0",
            "standard_fat": "6.0", "standard_snf": "9.0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert good_vlcc.status_code == 200, good_vlcc.text
    async with database.transaction() as session:
        mq_updated = await session.scalar(select(MilkQualityConfigModel).where(MilkQualityConfigModel.id == v_imp.milk_quality_config_id))
        assert mq_updated.standard_fat == 6.0 and mq_updated.standard_snf == 9.0

    # 4. Web collection edit with chart_id recalculates standard_rate; without chart_id preserves stored value
    await create_farmers(database, type("_Ref", (), {"id": v_imp.id, "user_id": v_imp.user_id})(), 1)
    from app.modules.farmer.infrastructure.models import FarmerModel
    async with database.transaction() as session:
        farmer_id = await session.scalar(select(FarmerModel.id).where(FarmerModel.vlcc_id == v_imp.id))

    created = await api.post(
        "/vlcc-collections/create",
        data={
            "vlcc_id": str(v_imp.id), "farmer_id": str(farmer_id), "chart_id": str(prodata_id),
            "milk_type": "0", "fat_percent": "4.0", "snf_percent": "8.5",
            "quantity": "10.00", "rate_per_unit": "37.00", "total_amount": "370.00",
            "payment_mode": "1", "status": "0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert created.status_code == 200, created.text
    async with database.transaction() as session:
        col = await session.scalar(select(VlccCollectionModel).where(VlccCollectionModel.vlcc_id == v_imp.id))
        assert float(col.standard_rate) == 48.00

    # Edit without chart_id keeps 48.00
    edit_keep = await api.post(
        f"/vlcc-collections/edit/{col.id}",
        data={
            "vlcc_id": str(v_imp.id), "farmer_id": str(farmer_id),
            "milk_type": "0", "fat_percent": "4.0", "snf_percent": "8.5",
            "quantity": "12.00", "quantity_collection_mode": "0", "measurement_mode": "0",
            "rate_per_unit": "37.00", "total_amount": "444.00",
            "payment_mode": "1", "status": "0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert edit_keep.status_code == 200, edit_keep.text
    async with database.transaction() as session:
        col_kept = await session.scalar(select(VlccCollectionModel).where(VlccCollectionModel.id == col.id))
        assert float(col_kept.standard_rate) == 48.00

    # Edit with formula_id (Cow 6.0 / 9.0): 40*0.6*6/4 + 40*0.4*9/8.5 = 36 + 16.94117... = 52.94
    edit_recalc = await api.post(
        f"/vlcc-collections/edit/{col.id}",
        data={
            "vlcc_id": str(v_imp.id), "farmer_id": str(farmer_id), "chart_id": str(formula_id),
            "milk_type": "0", "fat_percent": "4.0", "snf_percent": "8.5",
            "quantity": "12.00", "quantity_collection_mode": "0", "measurement_mode": "0",
            "rate_per_unit": "40.00", "total_amount": "480.00",
            "payment_mode": "1", "status": "0",
        },
        cookies=cookies,
        headers={"HX-Request": "true"},
    )
    assert edit_recalc.status_code == 200, edit_recalc.text
    async with database.transaction() as session:
        col_recalc = await session.scalar(select(VlccCollectionModel).where(VlccCollectionModel.id == col.id))
        assert float(col_recalc.standard_rate) == 52.94


async def test_member_ledger_reports_show_fat_kg_snf_kg_on_web_only(api, database):
    from datetime import datetime
    from app.modules.collections.mcc_collection.domain.enums import (
        CollectionShift,
        MilkType as MccMilkType,
    )
    from app.modules.farmer.infrastructure.models import FarmerModel

    admin = await create_user(database, role=Role.ADMIN)
    mcc_user = await create_user(database, role=Role.MCC, created_by=admin)
    vlcc_user = await create_user(database, role=Role.VLCC, created_by=admin)
    mcc_id, vlcc_id = uuid4(), uuid4()

    async with database.transaction() as session:
        session.add(
            MccModel(
                id=mcc_id, user_id=mcc_user, code=f"R{mcc_id.hex[:5]}", name="Report MCC",
                mcc_type=MccType.FAT_SNF, created_by=admin,
            )
        )
        session.add(
            VlccModel(
                id=vlcc_id, user_id=vlcc_user, uic_code=f"UR{vlcc_id.hex[:5]}", vlcc_code="101",
                name="Report VLCC", created_by=admin, assigned_chart_rank=1,
            )
        )

    class _VlccRef:
        id = vlcc_id
        user_id = vlcc_user

    await create_farmers(database, _VlccRef(), 1)
    async with database.transaction() as session:
        farmer_id = await session.scalar(select(FarmerModel.id).where(FarmerModel.vlcc_id == vlcc_id))
        farmer = await session.get(FarmerModel, farmer_id)
        farmer.farmer_code = "1"
        farmer_code = "1"
        session.add(
            MccCollectionModel(
                id=uuid4(), mcc_id=mcc_id, vlcc_id=vlcc_id,
                collected_at=datetime(2026, 12, 4, 7, 0), shift=CollectionShift.MORNING,
                milk_type=MccMilkType.COW, quantity=10.0, fat_percent=4.0, snf_percent=8.5,
                rate_per_unit=38.0, standard_rate=50.0, total_amount=380.0,
            )
        )
        session.add(
            VlccCollectionModel(
                id=uuid4(), vlcc_id=vlcc_id, farmer_id=farmer_id,
                collected_at=datetime(2026, 12, 4, 7, 15), shift=CollectionShift.MORNING,
                milk_type=MccMilkType.COW, quantity=12.0, fat_percent=4.1, snf_percent=8.4,
                rate_per_unit=39.0, standard_rate=41.0, total_amount=468.0,
            )
        )

    admin_cookies = {"access_token": _token(admin, Role.ADMIN)}
    mcc_headers = {"Authorization": f"Bearer {_token(mcc_user, Role.MCC, mcc_id)}"}
    vlcc_headers = {"Authorization": f"Bearer {_token(vlcc_user, Role.VLCC, vlcc_id)}"}

    # 1. Web MCC Member Ledger (mcc_vlcc_bill & mcc_ledger): FatKg=(10*4.0)/100=0.400, SnfKg=(10*8.5)/100=0.850
    for rt in ("mcc_vlcc_bill", "mcc_ledger"):
        form = {
            "mcc_id": str(mcc_id), "report_type": rt,
            "start_date": "2026-12-04", "end_date": "2026-12-04",
            "code_from": "101", "code_to": "101",
        }
        web_gen = await api.post("/mcc-reports/generate", data=form, cookies=admin_cookies)
        assert web_gen.status_code == 200, web_gen.text
        assert "FatKg" in web_gen.text and "SnfKg" in web_gen.text
        assert "0.400" in web_gen.text and "0.850" in web_gen.text

        web_prev = await api.post("/mcc-reports/preview", data=form, cookies=admin_cookies)
        assert web_prev.status_code == 200, web_prev.text
        assert "FatKg" in web_prev.text and "SnfKg" in web_prev.text
        assert "0.400" in web_prev.text and "0.850" in web_prev.text

        api_resp = await api.post(
            "/api/v1/reports/generate",
            json={
                "report_type": rt, "mcc_id": str(mcc_id),
                "start_date": "2026-12-04", "end_date": "2026-12-04",
                "code_from": "101", "code_to": "101",
            },
            headers=mcc_headers,
        )
        assert api_resp.status_code == 200, api_resp.text
        payload = api_resp.json()
        assert "FatKg" not in payload["header"] and "SnfKg" not in payload["header"]
        row = payload["ledger"][0]["rows"][0]
        assert "fat_kg" not in row and "snf_kg" not in row

    # 2. Web VLCC Member Ledger: FatKg=(12*4.1)/100=0.492, SnfKg=(12*8.4)/100=1.008; API omits them
    vlcc_form = {
        "vlcc_id": str(vlcc_id), "report_type": "vlcc_member_ledger",
        "start_date": "2026-12-04", "end_date": "2026-12-04",
        "code_from": farmer_code, "code_to": farmer_code,
    }
    vlcc_web = await api.post("/reports/generate", data=vlcc_form, cookies=admin_cookies)
    assert vlcc_web.status_code == 200, vlcc_web.text
    assert "FatKg" in vlcc_web.text and "SnfKg" in vlcc_web.text
    assert "0.492" in vlcc_web.text and "1.008" in vlcc_web.text

    vlcc_prev = await api.post("/reports/preview", data=vlcc_form, cookies=admin_cookies)
    assert vlcc_prev.status_code == 200, vlcc_prev.text
    assert "FatKg" in vlcc_prev.text and "SnfKg" in vlcc_prev.text
    assert "0.492" in vlcc_prev.text and "1.008" in vlcc_prev.text

    vlcc_api = await api.post(
        "/api/v1/reports/generate",
        json={
            "report_type": "vlcc_member_ledger",
            "vlcc_id": str(vlcc_id),
            "start_date": "2026-12-04", "end_date": "2026-12-04",
            "code_from": farmer_code, "code_to": farmer_code,
        },
        headers=vlcc_headers,
    )
    assert vlcc_api.status_code == 200, vlcc_api.text
    vlcc_payload = vlcc_api.json()
    assert "FatKg" not in vlcc_payload["header"] and "SnfKg" not in vlcc_payload["header"]
    vrow = vlcc_payload["ledger"][0]["rows"][0]
    assert "fat_kg" not in vrow and "snf_kg" not in vrow


async def test_std_rate_ledger_reports_for_mcc_and_vlcc(api, database):
    from datetime import datetime
    from app.modules.collections.mcc_collection.domain.enums import (
        CollectionShift,
        MilkType as MccMilkType,
    )
    from app.modules.farmer.infrastructure.models import FarmerModel

    admin = await create_user(database, role=Role.ADMIN)
    mcc_user = await create_user(database, role=Role.MCC, created_by=admin)
    vlcc_user = await create_user(database, role=Role.VLCC, created_by=admin)
    mcc_id, vlcc_id = uuid4(), uuid4()

    async with database.transaction() as session:
        session.add(
            MccModel(
                id=mcc_id, user_id=mcc_user, code=f"S{mcc_id.hex[:5]}", name="Std Rate MCC",
                mcc_type=MccType.FAT_SNF, created_by=admin,
            )
        )
        session.add(
            VlccModel(
                id=vlcc_id, user_id=vlcc_user, uic_code=f"US{vlcc_id.hex[:5]}", vlcc_code="202",
                name="Std Rate VLCC", created_by=admin, assigned_chart_rank=1,
            )
        )

    class _VlccRef:
        id = vlcc_id
        user_id = vlcc_user

    await create_farmers(database, _VlccRef(), 1)
    async with database.transaction() as session:
        farmer_id = await session.scalar(select(FarmerModel.id).where(FarmerModel.vlcc_id == vlcc_id))
        farmer = await session.get(FarmerModel, farmer_id)
        farmer.farmer_code = "5"
        session.add(
            MccCollectionModel(
                id=uuid4(), mcc_id=mcc_id, vlcc_id=vlcc_id,
                collected_at=datetime(2026, 12, 4, 7, 0), shift=CollectionShift.MORNING,
                milk_type=MccMilkType.COW, quantity=10.0, fat_percent=4.0, snf_percent=8.5,
                rate_per_unit=38.00, standard_rate=50.25, total_amount=380.00,
            )
        )
        session.add(
            VlccCollectionModel(
                id=uuid4(), vlcc_id=vlcc_id, farmer_id=farmer_id,
                collected_at=datetime(2026, 12, 4, 7, 15), shift=CollectionShift.MORNING,
                milk_type=MccMilkType.COW, quantity=12.0, fat_percent=4.1, snf_percent=8.4,
                rate_per_unit=39.00, standard_rate=41.75, total_amount=468.00,
            )
        )

    admin_cookies = {"access_token": _token(admin, Role.ADMIN)}
    mcc_headers = {"Authorization": f"Bearer {_token(mcc_user, Role.MCC, mcc_id)}"}
    vlcc_headers = {"Authorization": f"Bearer {_token(vlcc_user, Role.VLCC, vlcc_id)}"}

    # 1. Dropdown options expose both new standard-rate report types (web + API)
    mcc_opts = await api.get(f"/mcc-reports/mcc-type-reports?mcc_id={mcc_id}", cookies=admin_cookies)
    assert mcc_opts.status_code == 200
    assert 'value="mcc_vlcc_bill_std_rate"' in mcc_opts.text

    vlcc_page = await api.get("/reports", cookies=admin_cookies)
    assert vlcc_page.status_code == 200
    assert 'value="vlcc_member_ledger_std_rate"' in vlcc_page.text

    api_opts = await api.get("/api/v1/reports/options", headers=mcc_headers)
    assert api_opts.status_code == 200
    opts_json = api_opts.json()
    assert any(r["value"] == "mcc_vlcc_bill_std_rate" for r in opts_json["mcc_reports"])
    assert any(r["value"] == "vlcc_member_ledger_std_rate" for r in opts_json["vlcc_reports"])

    # 2. MCC VLCC Bill (Std Rate): Web shows Std. Rate (50.25) + FatKg/SnfKg; API strips FatKg/SnfKg & keeps standard_rate
    mcc_form = {
        "mcc_id": str(mcc_id), "report_type": "mcc_vlcc_bill_std_rate",
        "start_date": "2026-12-04", "end_date": "2026-12-04",
        "code_from": "202", "code_to": "202",
    }
    mcc_web = await api.post("/mcc-reports/generate", data=mcc_form, cookies=admin_cookies)
    assert mcc_web.status_code == 200, mcc_web.text
    assert "Std. Rate" in mcc_web.text and "50.25" in mcc_web.text
    assert "FatKg" in mcc_web.text and "SnfKg" in mcc_web.text and "0.400" in mcc_web.text

    mcc_prev = await api.post("/mcc-reports/preview", data=mcc_form, cookies=admin_cookies)
    assert mcc_prev.status_code == 200, mcc_prev.text
    assert "Std. Rate" in mcc_prev.text and "50.25" in mcc_prev.text
    assert "380.00" in mcc_prev.text

    mcc_api = await api.post(
        "/api/v1/reports/generate",
        json={
            "report_type": "mcc_vlcc_bill_std_rate", "mcc_id": str(mcc_id),
            "start_date": "2026-12-04", "end_date": "2026-12-04",
            "code_from": "202", "code_to": "202",
        },
        headers=mcc_headers,
    )
    assert mcc_api.status_code == 200, mcc_api.text
    mpayload = mcc_api.json()
    assert "Std. Rate" in mpayload["header"] and "Rate" not in mpayload["header"]
    assert "FatKg" not in mpayload["header"] and "SnfKg" not in mpayload["header"]
    mrow = mpayload["ledger"][0]["rows"][0]
    assert mrow["standard_rate"] == "50.25"
    assert mrow["amount"] == "380.00"
    assert "rate" not in mrow and "fat_kg" not in mrow and "snf_kg" not in mrow
    assert mpayload["ledger"][0]["footer"]["average_rate"] == "38.00"
    assert mpayload["ledger"][0]["footer"]["total_amount"] == "380.00"

    # 3. VLCC Member Ledger (Std Rate): Web shows Std. Rate (41.75) + FatKg/SnfKg; API keeps standard_rate & stored amount
    vlcc_form = {
        "vlcc_id": str(vlcc_id), "report_type": "vlcc_member_ledger_std_rate",
        "start_date": "2026-12-04", "end_date": "2026-12-04",
        "code_from": "5", "code_to": "5",
    }
    vlcc_web = await api.post("/reports/generate", data=vlcc_form, cookies=admin_cookies)
    assert vlcc_web.status_code == 200, vlcc_web.text
    assert "Std. Rate" in vlcc_web.text and "41.75" in vlcc_web.text
    assert "FatKg" in vlcc_web.text and "SnfKg" in vlcc_web.text and "0.492" in vlcc_web.text

    vlcc_prev = await api.post("/reports/preview", data=vlcc_form, cookies=admin_cookies)
    assert vlcc_prev.status_code == 200, vlcc_prev.text
    assert "Std. Rate" in vlcc_prev.text and "41.75" in vlcc_prev.text
    assert "468.00" in vlcc_prev.text

    vlcc_api = await api.post(
        "/api/v1/reports/generate",
        json={
            "report_type": "vlcc_member_ledger_std_rate", "vlcc_id": str(vlcc_id),
            "start_date": "2026-12-04", "end_date": "2026-12-04",
            "code_from": "5", "code_to": "5",
        },
        headers=vlcc_headers,
    )
    assert vlcc_api.status_code == 200, vlcc_api.text
    vpayload = vlcc_api.json()
    assert "Std. Rate" in vpayload["header"] and "Rate" not in vpayload["header"]
    assert "FatKg" not in vpayload["header"] and "SnfKg" not in vpayload["header"]
    vrow = vpayload["ledger"][0]["rows"][0]
    assert vrow["standard_rate"] == "41.75"
    assert vrow["amount"] == "468.00"
    assert "rate" not in vrow and "fat_kg" not in vrow and "snf_kg" not in vrow
    assert vpayload["ledger"][0]["footer"]["average_rate"] == "39.00"
    assert vpayload["ledger"][0]["footer"]["total_amount"] == "468.00"

    # 4. Existing normal reports still show normal rate
    orig_api = await api.post(
        "/api/v1/reports/generate",
        json={
            "report_type": "mcc_vlcc_bill", "mcc_id": str(mcc_id),
            "start_date": "2026-12-04", "end_date": "2026-12-04",
            "code_from": "202", "code_to": "202",
        },
        headers=mcc_headers,
    )
    assert orig_api.status_code == 200
    assert orig_api.json()["ledger"][0]["rows"][0]["rate"] == "38.00"
