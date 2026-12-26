"""
SOC in the MCC payment reports.

    SOC Value   = Total Amount x (SOC % / 100)
    Net Payment = Total Amount + SOC Value     (both truncated to 2 decimals)

MCC Payment Summary: every MCC. Member Ledger / VLCC Bill: fixed-rate MCC (type 3) only.
Milk Bill Comparison: on the received total only, never in the difference.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.modules.administration.domain.enums import Role
from app.modules.collections.mcc_collection.domain.enums import CollectionShift, MilkType
from app.modules.collections.mcc_collection.infrastructure.models import MccCollectionModel
from app.modules.mcc.domain.enums import MccType
from app.modules.mcc.infrastructure.models import MccModel
from app.modules.vlcc.infrastructure.models import VlccModel
from tests.dataexchange.factories import create_user

# Reports that sort by numeric code use split_part, which SQLite does not have
postgres_only = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").strip(), reason="needs PostgreSQL (set TEST_DATABASE_URL)",
)
DAY = "2026-12-04"


async def _world(database, mcc_type: MccType) -> SimpleNamespace:
    """
    VLCC 1: 4%, 6000 + 4000 = 10000.00 -> SOC 400.00, net 10400.00
    VLCC 2: 1.5%, 333.30 -> 4.9995, cut to 4.99, net 338.29
    VLCC 3: no SOC, 500.00 -> 0.00, net 500.00
    """
    admin = await create_user(database, role=Role.ADMIN)
    mcc_user = await create_user(database, role=Role.MCC, created_by=admin)
    mcc_id, vlccs = uuid4(), {}
    async with database.transaction() as session:
        session.add(MccModel(id=mcc_id, user_id=mcc_user, code=f"S{mcc_id.hex[:5]}", name="SOC MCC",
                             mcc_type=mcc_type, created_by=admin))
    for code, soc, amounts in (("1", 4.0, (6000, 4000)), ("2", 1.5, (333.30,)), ("3", 0.0, (500,))):
        user_id, vlcc_id = await create_user(database, role=Role.VLCC, created_by=admin), uuid4()
        vlccs[code] = vlcc_id
        async with database.transaction() as session:
            session.add(VlccModel(id=vlcc_id, user_id=user_id, uic_code=f"U{vlcc_id.hex[:6]}", vlcc_code=code,
                                  name=f"SOC VLCC {code}", created_by=admin, assigned_chart_rank=1, soc_percentage=soc))
            await session.flush()
            for hour, amount in enumerate(amounts, start=6):
                session.add(MccCollectionModel(
                    id=uuid4(), mcc_id=mcc_id, vlcc_id=vlcc_id, collected_at=datetime(2026, 12, 4, hour),
                    shift=CollectionShift.MORNING, milk_type=MilkType.COW, quantity=10, fat_percent=4, snf_percent=8.5,
                    rate_per_unit=amount / 10, total_amount=amount,
                ))
    return SimpleNamespace(admin=admin, mcc_user=mcc_user, mcc_id=mcc_id, vlccs=vlccs)


async def _api(api, token_for, world, report_type: str, **extra) -> dict:
    response = await api.post(
        "/api/v1/reports/generate",
        json={"report_type": report_type, "mcc_id": str(world.mcc_id), "start_date": DAY, "end_date": DAY, **extra},
        headers=token_for(world.mcc_user, Role.MCC),
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _web(api, token_for, world, report_type: str, page: str, vlcc_id: UUID | None = None) -> str:
    form = {"mcc_id": str(world.mcc_id), "report_type": report_type, "start_date": DAY, "end_date": DAY}
    if vlcc_id:
        form["vlcc_id"] = str(vlcc_id)
    response = await api.post(f"/mcc-reports/{page}", data=form, headers=token_for(world.admin, Role.ADMIN))
    assert response.status_code == 200, response.text
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", response.text))


@postgres_only
@pytest.mark.parametrize("report_type", ["mcc_ledger", "mcc_vlcc_bill"])
async def test_the_ledger_of_a_fixed_rate_mcc_ends_with_soc_and_net_payment(api, database, token_for, report_type):
    world = await _world(database, MccType.FIXED_RATE)
    payload = await _api(api, token_for, world, report_type)
    footers = {block["head"]["Code"]: block["footer"] for block in payload["ledger"]}
    assert {code: (f["total_amount"], f["soc_value"], f["net_payment"]) for code, f in footers.items()} == {
        "1": ("10000.00", "400.00", "10400.00"),
        "2": ("333.30", "4.99", "338.29"),
        "3": ("500.00", "0.00", "500.00"),
    }
    for page in ("generate", "preview"):
        text = await _web(api, token_for, world, report_type, page)
        assert re.search(r"SOC Value ?: 400\.00", text) and re.search(r"Net Payment ?: 10400\.00", text)


@postgres_only
@pytest.mark.parametrize("mcc_type", [MccType.NORMAL, MccType.FAT_SNF])
async def test_the_ledger_of_other_mccs_has_no_soc(api, database, token_for, mcc_type):
    world = await _world(database, mcc_type)
    for block in (await _api(api, token_for, world, "mcc_vlcc_bill"))["ledger"]:
        assert not {"soc_value", "net_payment"} & set(block["footer"])
    assert "SOC" not in (await _web(api, token_for, world, "mcc_vlcc_bill", "generate")).replace("SOC VLCC", "").replace("SOC MCC", "")


@postgres_only
async def test_the_payment_summary_adds_each_vlccs_own_soc(api, database, token_for):
    world = await _world(database, MccType.NORMAL)
    payload = await _api(api, token_for, world, "mcc_payment_summary")
    assert [(r["amount"], r["soc_value"], r["net_amount"]) for r in payload["rows"]] == [
        ("10000.00", "400.00", "10400.00"), ("333.30", "4.99", "338.29"), ("500.00", "0.00", "500.00"),
    ]
    assert payload["footer"]["total_soc_value"] == "404.99"
    assert payload["footer"]["total_net_amount"] == "11238.29"


async def test_the_comparison_adds_soc_to_the_received_total_only(api, database, token_for):
    world = await _world(database, MccType.NORMAL)
    payload = await _api(api, token_for, world, "mcc_bill_comparison", vlcc_id=str(world.vlccs["1"]))
    footer = payload["ledger"][0]["footer"]
    assert (footer["received"]["amount"], footer["received"]["soc_value"], footer["received"]["net_payment"]) == (
        10000.0, 400.0, 10400.0,
    )
    assert "soc_value" not in footer["dispatched"] and "net_payment" not in footer["dispatched"]
    assert footer["difference"]["amount"] == 10000.0  # nothing dispatched; SOC stays out of it
    assert "soc_value" not in payload["ledger"][0]["rows"][0]["received"]

    screen = await _web(api, token_for, world, "mcc_bill_comparison", "generate", world.vlccs["1"])
    assert "SOC Value 400.00" in screen and "Net Payment 10400.00" in screen
    printed = await _web(api, token_for, world, "mcc_bill_comparison", "preview", world.vlccs["1"])
    assert "SOC Value : — 400.00 —" in printed and "Net Payment : — 10400.00 —" in printed


async def test_the_comparison_cuts_soc_and_never_rounds_it(api, database, token_for):
    world = await _world(database, MccType.NORMAL)
    received = (await _api(api, token_for, world, "mcc_bill_comparison", vlcc_id=str(world.vlccs["2"])))["ledger"][0]["footer"]["received"]
    assert (received["soc_value"], received["net_payment"]) == (4.99, 338.29)
