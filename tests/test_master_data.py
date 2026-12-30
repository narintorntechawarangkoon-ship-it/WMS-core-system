from __future__ import annotations

from datetime import date, timedelta
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from api.main import app, get_db_session
from engine.barcode_service import ScanPayloadType, parse_scan_payload
from engine.database import create_db_engine, init_db
from engine.inbound_service import confirm_putaway, create_inbound_order, receive_goods
from engine.inventory_service import reconcile_ledger
from engine.master_data_service import (
    create_item,
    create_location,
    generate_storage_bins,
)
from engine.models import InventoryBalance, Location, LocationType


@pytest.fixture()
def session() -> Generator[Session, None, None]:
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    with Session(engine) as db_session:
        yield db_session
    engine.dispose()


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)

    def _override_session() -> Generator[Session, None, None]:
        with Session(engine) as test_session:
            yield test_session

    app.dependency_overrides[get_db_session] = _override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_create_custom_sku_and_receive_inbound_immediately(session: Session) -> None:
    item = create_item(
        session,
        sku="  drk-tea-500ml  ",
        name="ชาเขียวมะลิ 500 มล.",
        barcode="8859990001112",
        uom="bottle",
        unit_weight_kg=0.55,
        unit_volume_m3=0.0006,
        shelf_life_days=180,
    )
    assert item.id is not None
    assert item.sku == "DRK-TEA-500ML"
    assert item.uom == "BOTTLE"

    dock = create_location(
        session,
        code="B-00-RCV-L01-B01",
        zone="B",
        aisle="00",
        rack="RCV",
        level="L01",
        bin="B01",
        location_type=LocationType.RECEIVING,
        max_weight_kg=3000.0,
        max_volume_m3=15.0,
    )
    bins = generate_storage_bins(
        session,
        zone="B",
        aisle="01",
        rack_count=1,
        level_count=1,
        bin_per_level=2,
        max_weight_kg=800.0,
        max_volume_m3=1.8,
    )
    assert dock.id is not None
    assert bins.created_count == 2

    po = create_inbound_order(
        session,
        order_no="PO-CUSTOM-001",
        supplier_name="Custom Tea Co",
        lines=[{"sku": "DRK-TEA-500ML", "qty_expected": 24}],
    )
    assert po.id is not None

    recv = receive_goods(
        session,
        order_id=po.id,
        sku="DRK-TEA-500ML",
        qty=24,
        lot_no="LOT-TEA-01",
        expiry_date=date.today() + timedelta(days=90),
        receiving_location_code="B-00-RCV-L01-B01",
        operator_id="op-custom",
    )
    assert recv.putaway_task.id is not None
    confirm_putaway(
        session,
        task_id=recv.putaway_task.id,
        target_location_code="B-01-R01-L01-B01",
        operator_id="op-custom",
    )

    bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-TEA-01",
            InventoryBalance.qty_on_hand > 0,
        )
    ).first()
    assert bal is not None
    assert bal.qty_on_hand == 24
    assert reconcile_ledger(session).is_balanced is True


def test_create_item_rejects_duplicate_invalid_metrics_and_pipe_character(
    session: Session,
) -> None:
    create_item(
        session,
        sku="DRK-TEA-500ML",
        name="Jasmine Tea 500ml",
        barcode="8851112223334",
        uom="BOTTLE",
        unit_weight_kg=0.55,
        unit_volume_m3=0.0006,
    )

    with pytest.raises(ValueError, match="already exists"):
        create_item(
            session,
            sku="drk-tea-500ml",
            name="Duplicate SKU",
            barcode="8851112229999",
            uom="BOTTLE",
            unit_weight_kg=0.55,
            unit_volume_m3=0.0006,
        )

    with pytest.raises(ValueError, match="Barcode"):
        create_item(
            session,
            sku="DRK-TEA-999ML",
            name="Duplicate Barcode",
            barcode="8851112223334",
            uom="BOTTLE",
            unit_weight_kg=0.55,
            unit_volume_m3=0.0006,
        )

    with pytest.raises(ValueError, match="unit_weight_kg"):
        create_item(
            session,
            sku="BAD-WEIGHT-01",
            name="Zero Weight",
            barcode="8850000000001",
            uom="EA",
            unit_weight_kg=0.0,
            unit_volume_m3=0.001,
        )

    with pytest.raises(ValueError, match="unit_volume_m3"):
        create_item(
            session,
            sku="BAD-VOL-01",
            name="Negative Volume",
            barcode="8850000000002",
            uom="EA",
            unit_weight_kg=1.0,
            unit_volume_m3=-0.01,
        )

    with pytest.raises(ValueError, match=r"\|"):
        create_item(
            session,
            sku="BAD|SKU-01",
            name="Pipe In SKU",
            barcode="8850000000003",
            uom="EA",
            unit_weight_kg=1.0,
            unit_volume_m3=0.01,
        )


def test_generate_storage_bins_creates_exact_count_and_is_idempotent(
    session: Session,
) -> None:
    first = generate_storage_bins(
        session,
        zone="b",
        aisle="1",
        rack_count=2,
        level_count=2,
        bin_per_level=3,
        max_weight_kg=500.0,
        max_volume_m3=1.2,
    )
    assert first.created_count == 12
    assert first.skipped_count == 0
    assert first.created_locations[0].code == "B-01-R01-L01-B01"
    assert first.created_locations[-1].code == "B-01-R02-L02-B03"
    assert parse_scan_payload(first.created_locations[0].code).payload_type == ScanPayloadType.LOCATION

    second = generate_storage_bins(
        session,
        zone="B",
        aisle="01",
        rack_count=2,
        level_count=2,
        bin_per_level=3,
        max_weight_kg=500.0,
        max_volume_m3=1.2,
    )
    assert second.created_count == 0
    assert second.skipped_count == 12

    all_locs = session.exec(select(Location)).all()
    assert len(all_locs) == 12

    with pytest.raises(ValueError, match="already exists"):
        create_location(
            session,
            code="B-01-R01-L01-B01",
            zone="B",
            aisle="01",
            rack="R01",
            level="L01",
            bin="B01",
            location_type=LocationType.STORAGE,
            max_weight_kg=500.0,
            max_volume_m3=1.2,
        )

    with pytest.raises(ValueError, match="max_weight_kg"):
        create_location(
            session,
            code="B-01-R09-L01-B01",
            zone="B",
            aisle="01",
            rack="R09",
            level="L01",
            bin="B01",
            location_type=LocationType.STORAGE,
            max_weight_kg=0.0,
            max_volume_m3=1.2,
        )


def test_master_data_api_endpoints_get_and_post_items_and_locations(
    client: TestClient,
) -> None:
    create_item_res = client.post(
        "/api/items",
        json={
            "sku": "drk-tea-500ml",
            "name": "ชาเขียวมะลิ 500 มล.",
            "barcode": "8859990001112",
            "uom": "BOTTLE",
            "unit_weight_kg": 0.55,
            "unit_volume_m3": 0.0006,
        },
    )
    assert create_item_res.status_code == 201
    assert create_item_res.json()["sku"] == "DRK-TEA-500ML"

    bad_item_res = client.post(
        "/api/items",
        json={
            "sku": "BAD|SKU",
            "name": "Invalid Pipe SKU",
            "barcode": "8859990009999",
            "uom": "EA",
            "unit_weight_kg": 0.5,
            "unit_volume_m3": 0.001,
        },
    )
    assert bad_item_res.status_code == 400

    list_items_res = client.get("/api/items")
    assert list_items_res.status_code == 200
    assert [i["sku"] for i in list_items_res.json()] == ["DRK-TEA-500ML"]

    create_loc_res = client.post(
        "/api/locations",
        json={
            "code": "C-00-RCV-L01-B01",
            "zone": "C",
            "aisle": "00",
            "rack": "RCV",
            "level": "L01",
            "bin": "B01",
            "location_type": "RECEIVING",
            "max_weight_kg": 4000.0,
            "max_volume_m3": 16.0,
        },
    )
    assert create_loc_res.status_code == 201
    assert create_loc_res.json()["code"] == "C-00-RCV-L01-B01"

    gen_res = client.post(
        "/api/locations/generate-bins",
        json={
            "zone": "C",
            "aisle": "01",
            "rack_count": 2,
            "level_count": 1,
            "bin_per_level": 2,
            "max_weight_kg": 600.0,
            "max_volume_m3": 1.5,
        },
    )
    assert gen_res.status_code == 201
    assert gen_res.json()["created_count"] == 4

    list_locs_res = client.get("/api/locations")
    assert list_locs_res.status_code == 200
    assert len(list_locs_res.json()) == 5
