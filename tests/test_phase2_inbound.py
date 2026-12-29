from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from typing import Generator

import pytest
from sqlmodel import Session, select

from engine.database import create_db_engine, get_session, init_db
from engine.exceptions import (
    CapacityExceededError,
    InsufficientStockError,
    InvalidLocationTypeError,
    InvalidStateTransitionError,
    WMSDomainError,
)
from engine.inbound_service import (
    confirm_putaway,
    create_inbound_order,
    receive_goods,
    suggest_putaway_bin,
)
from engine.inventory_service import reconcile_ledger, record_movement
from engine.models import (
    InventoryBalance,
    Item,
    Location,
    LocationType,
    MovementType,
    StockMovement,
    TaskStatus,
    TaskType,
    WarehouseTask,
)
from engine.seed import seed_data


@pytest.fixture()
def session() -> Generator[Session, None, None]:
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    with Session(engine) as db_session:
        seed_data(db_session)
        yield db_session
    engine.dispose()


def _get_item(session: Session, sku: str) -> Item:
    item = session.exec(select(Item).where(Item.sku == sku)).first()
    assert item is not None
    return item


def _get_location(session: Session, code: str) -> Location:
    loc = session.exec(select(Location).where(Location.code == code)).first()
    assert loc is not None
    return loc


def test_receive_goods_updates_receiving_balance_ledger_and_creates_putaway_task(
    session: Session,
) -> None:
    order = create_inbound_order(
        session,
        order_no="PO-2026-1001",
        supplier_name="Fresh Dairy Supplier",
        lines=[{"sku": "SKU-MLK-001", "qty_expected": 40}],
    )
    assert order.id is not None

    expiry = date(2027, 1, 15)
    result = receive_goods(
        session,
        order_id=order.id,
        sku="SKU-MLK-001",
        qty=40,
        lot_no="LOT-MLK-A",
        expiry_date=expiry,
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-rcv-01",
    )

    item = _get_item(session, "SKU-MLK-001")
    rcv_loc = _get_location(session, "A-00-RCV-L01-B01")

    balance = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == rcv_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-MLK-A",
        )
    ).first()
    assert balance is not None
    assert balance.qty_on_hand == 40
    assert balance.qty_allocated == 0
    assert balance.available_qty == 40
    assert balance.expiry_date == expiry

    assert result.movement.movement_type == MovementType.RECEIVE
    assert result.movement.from_location_id is None
    assert result.movement.to_location_id == rcv_loc.id
    assert result.movement.qty == 40
    assert result.movement.reference_doc == "PO-2026-1001"

    assert result.putaway_task.task_type == TaskType.PUTAWAY
    assert result.putaway_task.status == TaskStatus.OPEN
    assert result.putaway_task.from_location_id == rcv_loc.id
    assert result.putaway_task.qty_expected == 40
    assert result.putaway_task.qty_completed == 0
    assert result.order_line.qty_received == 40


@pytest.mark.parametrize(
    "bad_location_code",
    [
        "A-01-R01-L01-B01",
        "A-00-STG-L01-B01",
        "A-00-DSP-L01-B01",
        "A-00-DMG-L01-B01",
    ],
)
def test_receive_goods_rejects_non_receiving_location_atomically(
    session: Session,
    bad_location_code: str,
) -> None:
    order = create_inbound_order(
        session,
        order_no=f"PO-BAD-{bad_location_code}",
        supplier_name="Supplier X",
        lines=[{"sku": "SKU-YOG-002", "qty_expected": 20}],
    )
    assert order.id is not None

    with pytest.raises(InvalidLocationTypeError):
        receive_goods(
            session,
            order_id=order.id,
            sku="SKU-YOG-002",
            qty=20,
            lot_no="LOT-YOG-1",
            expiry_date=date(2027, 2, 1),
            receiving_location_code=bad_location_code,
            operator_id="op-rcv-02",
        )

    assert session.exec(select(InventoryBalance)).all() == []
    assert session.exec(select(StockMovement)).all() == []
    assert session.exec(select(WarehouseTask)).all() == []


def test_suggest_putaway_bin_respects_remaining_capacity_active_flag_and_raises_when_exceeded(
    session: Session,
) -> None:
    rice = _get_item(session, "SKU-RIC-006")
    carton = _get_item(session, "SKU-BOX-010")
    assert rice.id is not None and carton.id is not None

    first_bin = suggest_putaway_bin(session, rice.id, 100)
    assert first_bin.code == "A-01-R01-L01-B01"
    assert first_bin.location_type == LocationType.STORAGE

    order = create_inbound_order(
        session,
        order_no="PO-CAP-001",
        supplier_name="Rice Mill Co",
        lines=[{"sku": "SKU-RIC-006", "qty_expected": 190}],
    )
    assert order.id is not None

    recv = receive_goods(
        session,
        order_id=order.id,
        sku="SKU-RIC-006",
        qty=190,
        lot_no="LOT-RIC-HEAVY",
        expiry_date=date(2027, 12, 31),
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-01",
    )
    assert recv.putaway_task.id is not None
    confirm_putaway(
        session,
        task_id=recv.putaway_task.id,
        target_location_code="A-01-R01-L01-B01",
        operator_id="op-02",
    )

    second_bin = _get_location(session, "A-01-R01-L01-B02")
    second_bin.is_active = False
    session.add(second_bin)
    session.commit()

    next_bin = suggest_putaway_bin(session, rice.id, 20)
    assert next_bin.code == "A-01-R01-L01-B03"

    with pytest.raises(CapacityExceededError):
        suggest_putaway_bin(session, rice.id, 500)

    with pytest.raises(CapacityExceededError):
        suggest_putaway_bin(session, carton.id, 100)


def test_confirm_putaway_moves_stock_closes_task_and_prevents_over_move(
    session: Session,
) -> None:
    order = create_inbound_order(
        session,
        order_no="PO-PUT-001",
        supplier_name="Coffee Roasters",
        lines=[{"sku": "SKU-COF-005", "qty_expected": 50}],
    )
    assert order.id is not None

    expiry = date(2027, 9, 1)
    recv = receive_goods(
        session,
        order_id=order.id,
        sku="SKU-COF-005",
        qty=50,
        lot_no="LOT-COF-01",
        expiry_date=expiry,
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-rcv",
    )
    assert recv.putaway_task.id is not None

    with pytest.raises(InvalidLocationTypeError):
        confirm_putaway(
            session,
            task_id=recv.putaway_task.id,
            target_location_code="A-00-STG-L01-B01",
            operator_id="op-put",
        )

    put_res = confirm_putaway(
        session,
        task_id=recv.putaway_task.id,
        target_location_code="A-01-R01-L01-B01",
        operator_id="op-put",
    )

    assert put_res.task.status == TaskStatus.COMPLETED
    assert put_res.task.qty_completed == 50
    assert put_res.movement.movement_type == MovementType.PUTAWAY
    assert put_res.movement.qty == 50

    coffee = _get_item(session, "SKU-COF-005")
    rcv_loc = _get_location(session, "A-00-RCV-L01-B01")
    bin_loc = _get_location(session, "A-01-R01-L01-B01")
    assert coffee.id is not None and rcv_loc.id is not None and bin_loc.id is not None

    rcv_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == rcv_loc.id,
            InventoryBalance.item_id == coffee.id,
            InventoryBalance.lot_no == "LOT-COF-01",
        )
    ).first()
    bin_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == bin_loc.id,
            InventoryBalance.item_id == coffee.id,
            InventoryBalance.lot_no == "LOT-COF-01",
        )
    ).first()
    assert rcv_bal is not None and rcv_bal.qty_on_hand == 0
    assert bin_bal is not None and bin_bal.qty_on_hand == 50
    assert bin_bal.expiry_date == expiry

    with pytest.raises(InvalidStateTransitionError):
        confirm_putaway(
            session,
            task_id=recv.putaway_task.id,
            target_location_code="A-01-R01-L01-B02",
            operator_id="op-put",
        )

    other_bin = _get_location(session, "A-01-R01-L01-B02")
    assert other_bin.id is not None
    with pytest.raises(InsufficientStockError):
        record_movement(
            session,
            movement_type=MovementType.PUTAWAY,
            item_id=coffee.id,
            qty=51,
            lot_no="LOT-COF-01",
            from_location_id=bin_loc.id,
            to_location_id=other_bin.id,
            operator_id="op-put",
        )

    session.refresh(bin_bal)
    assert bin_bal.qty_on_hand == 50


def test_confirm_putaway_rolls_back_when_receiving_stock_insufficient(
    session: Session,
) -> None:
    order = create_inbound_order(
        session,
        order_no="PO-OVER-001",
        supplier_name="Juice Co",
        lines=[{"sku": "SKU-JUC-003", "qty_expected": 30}],
    )
    assert order.id is not None

    recv = receive_goods(
        session,
        order_id=order.id,
        sku="SKU-JUC-003",
        qty=30,
        lot_no="LOT-JUC-01",
        expiry_date=date(2027, 4, 1),
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-rcv",
    )
    assert recv.putaway_task.id is not None

    juice = _get_item(session, "SKU-JUC-003")
    rcv_loc = _get_location(session, "A-00-RCV-L01-B01")
    dmg_loc = _get_location(session, "A-00-DMG-L01-B01")
    assert juice.id is not None and rcv_loc.id is not None and dmg_loc.id is not None

    record_movement(
        session,
        movement_type=MovementType.TRANSFER,
        item_id=juice.id,
        qty=10,
        lot_no="LOT-JUC-01",
        from_location_id=rcv_loc.id,
        to_location_id=dmg_loc.id,
        operator_id="op-qa",
        note="Damaged during unloading",
    )

    with pytest.raises(InsufficientStockError):
        confirm_putaway(
            session,
            task_id=recv.putaway_task.id,
            target_location_code="A-01-R01-L01-B01",
            operator_id="op-put",
        )

    task_after = session.get(WarehouseTask, recv.putaway_task.id)
    assert task_after is not None
    assert task_after.status == TaskStatus.OPEN
    assert task_after.qty_completed == 0


def test_reconcile_ledger_matches_100_percent_and_detects_drift(
    session: Session,
) -> None:
    order = create_inbound_order(
        session,
        order_no="PO-REC-001",
        supplier_name="Multi SKU Supplier",
        lines=[
            {"sku": "SKU-OIL-007", "qty_expected": 60},
            {"sku": "SKU-CAN-008", "qty_expected": 25},
        ],
    )
    assert order.id is not None

    r1 = receive_goods(
        session,
        order_id=order.id,
        sku="SKU-OIL-007",
        qty=60,
        lot_no="LOT-OIL-01",
        expiry_date=date(2028, 1, 1),
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-1",
    )
    r2 = receive_goods(
        session,
        order_id=order.id,
        sku="SKU-CAN-008",
        qty=25,
        lot_no="LOT-CAN-01",
        expiry_date=date(2028, 6, 1),
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-1",
    )
    assert r1.putaway_task.id is not None and r2.putaway_task.id is not None

    confirm_putaway(
        session,
        task_id=r1.putaway_task.id,
        target_location_code="A-01-R01-L01-B01",
        operator_id="op-2",
    )
    confirm_putaway(
        session,
        task_id=r2.putaway_task.id,
        target_location_code="A-01-R01-L01-B02",
        operator_id="op-2",
    )

    oil = _get_item(session, "SKU-OIL-007")
    bin1 = _get_location(session, "A-01-R01-L01-B01")
    bin3 = _get_location(session, "A-01-R01-L01-B03")
    assert oil.id is not None and bin1.id is not None and bin3.id is not None

    record_movement(
        session,
        movement_type=MovementType.TRANSFER,
        item_id=oil.id,
        qty=15,
        lot_no="LOT-OIL-01",
        from_location_id=bin1.id,
        to_location_id=bin3.id,
        operator_id="op-3",
    )

    full_report = reconcile_ledger(session)
    assert full_report.is_balanced is True
    assert full_report.discrepancies == []
    assert full_report.checked_keys >= 5

    oil_report = reconcile_ledger(session, item_id=oil.id)
    assert oil_report.is_balanced is True
    assert oil_report.discrepancies == []

    bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == bin3.id,
            InventoryBalance.item_id == oil.id,
        )
    ).first()
    assert bal is not None
    bal.qty_on_hand = 99
    session.add(bal)
    session.commit()

    drift_report = reconcile_ledger(session, item_id=oil.id)
    assert drift_report.is_balanced is False
    assert len(drift_report.discrepancies) == 1
    assert drift_report.discrepancies[0].ledger_qty == 15
    assert drift_report.discrepancies[0].balance_qty == 99
    assert drift_report.discrepancies[0].diff == 84


def test_only_inventory_service_mutates_inventory_balance_in_engine() -> None:
    engine_dir = Path(__file__).resolve().parents[1] / "engine"
    allowed_files = {"inventory_service.py", "models.py"}

    for py_file in sorted(engine_dir.rglob("*.py")):
        if py_file.name in allowed_files:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "InventoryBalance":
                    raise AssertionError(
                        f"Inventory Ledger Invariant violated: {py_file.name} instantiates InventoryBalance"
                    )
                if isinstance(func, ast.Name) and func.id in ("update", "delete", "insert"):
                    for arg in node.args:
                        if isinstance(arg, ast.Name) and arg.id == "InventoryBalance":
                            raise AssertionError(
                                f"Inventory Ledger Invariant violated: {py_file.name} runs {func.id}(InventoryBalance)"
                            )
            if isinstance(node, (ast.Assign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if not isinstance(target, ast.Attribute):
                        continue
                    if target.attr == "qty_on_hand":
                        raise AssertionError(
                            f"Inventory Ledger Invariant violated: {py_file.name} mutates qty_on_hand"
                        )
                    if target.attr == "qty_allocated":
                        owner_name = target.value.id if isinstance(target.value, ast.Name) else ""
                        if owner_name not in ("line", "order_line", "outbound_line"):
                            raise AssertionError(
                                f"Inventory Ledger Invariant violated: {py_file.name} mutates {owner_name}.qty_allocated"
                            )
