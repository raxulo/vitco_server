"""
VLCC `route_code` is an integer end to end.

Regression: PostgreSQL (asyncpg) rejected a VLCC create/update with "'101' (str object cannot be
interpreted as an integer)". SQLite converts the string by itself, so only the Python type can be
checked here.

Python 3.13+
"""

from uuid import uuid4

from app.api.v1.schemas.vlcc import UpdateVlccRequest
from app.modules.vlcc.application.command import CreateVlccCommand
from app.modules.vlcc.application.handler import VlccHandler


def test_created_vlcc_keeps_route_code_an_int():
    handler = VlccHandler.__new__(VlccHandler)
    command = CreateVlccCommand(uic_code="U1", vlcc_code="V1", name="Center", route_code=101)

    vlcc = handler._build_vlcc(command, user_id=uuid4())

    assert vlcc.route_code == 101
    assert type(vlcc.route_code) is int


def test_created_vlcc_without_route_has_none():
    handler = VlccHandler.__new__(VlccHandler)
    command = CreateVlccCommand(uic_code="U1", vlcc_code="V1", name="Center", route_code=None)

    assert handler._build_vlcc(command, user_id=uuid4()).route_code is None


def test_mobile_update_parses_route_code_to_int():
    assert type(UpdateVlccRequest(route_code="101").route_code) is int
    assert UpdateVlccRequest(route_code=None).route_code is None
