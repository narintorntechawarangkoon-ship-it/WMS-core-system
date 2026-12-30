from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from typing import Generator

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from engine.database import create_db_engine, get_database_url, get_session, init_db
from engine.models import (
    InboundOrder,
    InboundOrderLine,
    InventoryBalance,
    Item,
    Location,
    LocationType,
    MovementType,
    OrderStatus,
    OutboundOrder,
    OutboundOrderLine,
    StockMovement,
    TaskStatus,
    TaskType,
    WarehouseTask,
)
from engine.seed import seed_data


@pytest.fixture()
def db_engine():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def session(db_engine) -> Generator[Session, None, None]:
    yield from get_session(db_engine)


def test_tables_created_and_seed_is_idempotent(db_engine, session: Session) -> None:
    inspector = inspect(db_engine)
    expected_tables = {
        "items",
        "locations",
        "inventory_balances",
        "stock_movements",
        "inbound_orders",
        "inbound_order_lines",
        "outbound_orders",
        "outbound_order_lines",
        "warehouse_tasks",
        "cycle_count_tasks",
        "wcs_missions",
    }
    assert expected_tables.issubset(set(inspector.get_table_names()))

    first = seed_data(session)
    assert first["locations_created"] == 24
    assert first["items_created"] == 10

    second = seed_data(session)
    assert second["locations_created"] == 0
    assert second["items_created"] == 0

    locations = session.exec(select(Location)).all()
    items = session.exec(select(Item)).all()
    assert len(locations) == 24
    assert len(items) == 10
    assert all(loc.zone == "A" for loc in locations)

    counts_by_type = {lt: sum(1 for loc in locations if loc.location_type == lt) for lt in LocationType}
    assert counts_by_type[LocationType.STORAGE] == 20
    assert counts_by_type[LocationType.RECEIVING] == 1
    assert counts_by_type[LocationType.STAGING] == 1
    assert counts_by_type[LocationType.DISPATCH] == 1
    assert counts_by_type[LocationType.DAMAGED] == 1

    assert len({item.unit_weight_kg for item in items}) == 10
    assert len({item.unit_volume_m3 for item in items}) == 10
    assert len({item.shelf_life_days for item in items}) == 10


def test_database_url_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    pg_url = "postgresql+psycopg://wms:secret@localhost:5432/wms_prod"
    monkeypatch.setenv("DATABASE_URL", pg_url)
    assert get_database_url() == pg_url
    assert get_database_url("sqlite:///:memory:") == "sqlite:///:memory:"


def test_unique_constraints_sku_barcode_location_and_inventory_key(session: Session) -> None:
    seed_data(session)
    existing_item = session.exec(select(Item)).first()
    existing_location = session.exec(
        select(Location).where(Location.location_type == LocationType.STORAGE)
    ).first()
    assert existing_item is not None
    assert existing_location is not None

    session.add(
        Item(
            sku=existing_item.sku,
            name="Duplicate SKU",
            barcode="9990001112221",
            uom="EA",
            unit_weight_kg=1.0,
            unit_volume_m3=0.01,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(
        Item(
            sku="SKU-UNIQUE-999",
            name="Duplicate Barcode",
            barcode=existing_item.barcode,
            uom="EA",
            unit_weight_kg=1.0,
            unit_volume_m3=0.01,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(
        Location(
            code=existing_location.code,
            zone="A",
            aisle="01",
            rack="R01",
            level="L01",
            bin="B01",
            location_type=LocationType.STORAGE,
            max_weight_kg=500.0,
            max_volume_m3=1.0,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    session.add(
        InventoryBalance(
            location_id=existing_location.id,
            item_id=existing_item.id,
            lot_no="LOT-2026-01",
            expiry_date=date(2027, 1, 15),
            qty_on_hand=50,
            qty_allocated=10,
        )
    )
    session.commit()

    session.add(
        InventoryBalance(
            location_id=existing_location.id,
            item_id=existing_item.id,
            lot_no="LOT-2026-01",
            expiry_date=date(2027, 2, 15),
            qty_on_hand=20,
            qty_allocated=0,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()

    different_lot = InventoryBalance(
        location_id=existing_location.id,
        item_id=existing_item.id,
        lot_no="LOT-2026-02",
        expiry_date=date(2027, 2, 15),
        qty_on_hand=20,
        qty_allocated=0,
    )
    session.add(different_lot)
    session.commit()
    assert different_lot.id is not None


@pytest.mark.parametrize(
    "qty_on_hand,qty_allocated",
    [
        (-1, 0),
        (10, -1),
        (5, 6),
        (-5, -2),
    ],
)
def test_non_negative_stock_constraints_enforced(
    session: Session, qty_on_hand: int, qty_allocated: int
) -> None:
    seed_data(session)
    item = session.exec(select(Item)).first()
    location = session.exec(
        select(Location).where(Location.location_type == LocationType.STORAGE)
    ).first()
    assert item is not None
    assert location is not None

    session.add(
        InventoryBalance(
            location_id=location.id,
            item_id=item.id,
            lot_no=f"LOT-NEG-{qty_on_hand}-{qty_allocated}",
            qty_on_hand=qty_on_hand,
            qty_allocated=qty_allocated,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_available_qty_property_and_foreign_keys(session: Session) -> None:
    seed_data(session)
    item = session.exec(select(Item)).first()
    location = session.exec(
        select(Location).where(Location.location_type == LocationType.STORAGE)
    ).first()
    assert item is not None
    assert location is not None

    balance = InventoryBalance(
        location_id=location.id,
        item_id=item.id,
        lot_no="LOT-CALC-01",
        expiry_date=date(2027, 6, 30),
        qty_on_hand=100,
        qty_allocated=35,
    )
    session.add(balance)
    session.commit()
    session.refresh(balance)
    assert balance.available_qty == 65

    balance.qty_allocated = 100
    session.add(balance)
    session.commit()
    session.refresh(balance)
    assert balance.available_qty == 0

    session.add(
        InventoryBalance(
            location_id=999999,
            item_id=item.id,
            lot_no="LOT-BAD-FK",
            qty_on_hand=10,
            qty_allocated=0,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_orders_tasks_movements_and_status_enum(session: Session) -> None:
    seed_data(session)
    item = session.exec(select(Item)).first()
    rcv_loc = session.exec(
        select(Location).where(Location.location_type == LocationType.RECEIVING)
    ).first()
    stg_loc = session.exec(
        select(Location).where(Location.location_type == LocationType.STORAGE)
    ).first()
    assert item is not None and rcv_loc is not None and stg_loc is not None

    expected_statuses = {"DRAFT", "OPEN", "ALLOCATED", "PICKED", "DISPATCHED", "BACKORDER", "CANCELLED"}
    assert {s.value for s in OrderStatus} == expected_statuses

    inbound = InboundOrder(order_no="PO-2026-0001", supplier_name="Fresh Dairy Co", status=OrderStatus.OPEN)
    session.add(inbound)
    session.commit()
    session.refresh(inbound)

    in_line = InboundOrderLine(
        inbound_order_id=inbound.id,
        item_id=item.id,
        lot_no="LOT-IN-01",
        expiry_date=date(2027, 1, 10),
        qty_expected=50,
        qty_received=0,
    )
    session.add(in_line)

    outbound = OutboundOrder(order_no="SO-2026-0001", customer_name="Retail Mart", status=OrderStatus.DRAFT)
    session.add(outbound)
    session.commit()
    session.refresh(outbound)

    out_line = OutboundOrderLine(
        outbound_order_id=outbound.id,
        item_id=item.id,
        qty_ordered=10,
        qty_allocated=0,
        qty_picked=0,
    )
    session.add(out_line)

    task = WarehouseTask(
        task_no="TSK-2026-0001",
        task_type=TaskType.PUTAWAY,
        status=TaskStatus.OPEN,
        item_id=item.id,
        lot_no="LOT-IN-01",
        from_location_id=rcv_loc.id,
        to_location_id=stg_loc.id,
        qty_expected=50,
        qty_completed=0,
        inbound_order_id=inbound.id,
        operator_id="op-01",
    )
    session.add(task)

    movement = StockMovement(
        movement_type=MovementType.RECEIVE,
        item_id=item.id,
        lot_no="LOT-IN-01",
        from_location_id=None,
        to_location_id=rcv_loc.id,
        qty=50,
        reference_doc=inbound.order_no,
        operator_id="op-01",
        note="Initial receipt",
    )
    session.add(movement)
    session.commit()

    assert in_line.id is not None
    assert out_line.id is not None
    assert task.id is not None
    assert movement.id is not None


def test_engine_layer_has_no_web_or_ui_imports() -> None:
    forbidden = {"fastapi", "starlette", "uvicorn", "streamlit"}
    engine_dir = Path(__file__).resolve().parents[1] / "engine"
    py_files = sorted(engine_dir.rglob("*.py"))
    assert len(py_files) >= 3

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_pkg = alias.name.split(".")[0]
                    assert top_pkg not in forbidden, f"{py_file} imports forbidden package {top_pkg}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_pkg = node.module.split(".")[0]
                assert top_pkg not in forbidden, f"{py_file} imports forbidden package {top_pkg}"
