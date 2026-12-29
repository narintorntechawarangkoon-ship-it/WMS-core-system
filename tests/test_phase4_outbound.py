from __future__ import annotations

from datetime import date, timedelta
from typing import Generator

import pytest
from sqlmodel import Session, select

from engine.allocation_service import allocate_order, create_outbound_order
from engine.database import create_db_engine, init_db
from engine.exceptions import InvalidStateTransitionError, WMSDomainError
from engine.inbound_service import confirm_putaway, create_inbound_order, receive_goods
from engine.inventory_service import reconcile_ledger
from engine.models import (
    InventoryBalance,
    Item,
    Location,
    MovementType,
    OrderStatus,
    OutboundOrderLine,
    StockMovement,
    TaskStatus,
    TaskType,
    WarehouseTask,
)
from engine.outbound_service import confirm_pick, dispatch_order, get_optimized_pick_list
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
    assert item is not None and item.id is not None
    return item


def _get_location(session: Session, code: str) -> Location:
    loc = session.exec(select(Location).where(Location.code == code)).first()
    assert loc is not None and loc.id is not None
    return loc


def _stock_bin(
    session: Session,
    *,
    order_no: str,
    sku: str,
    qty: int,
    lot_no: str,
    expiry_date: date | None,
    target_bin_code: str,
) -> None:
    inbound = create_inbound_order(
        session,
        order_no=order_no,
        supplier_name="Phase 4 Supplier",
        lines=[{"sku": sku, "qty_expected": qty}],
    )
    assert inbound.id is not None
    recv = receive_goods(
        session,
        order_id=inbound.id,
        sku=sku,
        qty=qty,
        lot_no=lot_no,
        expiry_date=expiry_date,
        receiving_location_code="A-00-RCV-L01-B01",
        operator_id="op-in",
    )
    assert recv.putaway_task.id is not None
    confirm_putaway(
        session,
        task_id=recv.putaway_task.id,
        target_location_code=target_bin_code,
        operator_id="op-put",
    )


def test_optimized_pick_list_orders_by_zone_aisle_rack_level_bin(session: Session) -> None:
    today = date(2027, 1, 1)
    scrambled_bins = [
        ("A-01-R02-L02-B05", "LOT-P1", 10),
        ("A-01-R01-L02-B01", "LOT-P2", 20),
        ("A-01-R02-L01-B02", "LOT-P3", 30),
        ("A-01-R01-L01-B01", "LOT-P4", 40),
    ]
    for idx, (bin_code, lot_no, exp_days) in enumerate(scrambled_bins, start=1):
        _stock_bin(
            session,
            order_no=f"PO-PATH-{idx}",
            sku="SKU-JUC-003",
            qty=5,
            lot_no=lot_no,
            expiry_date=today + timedelta(days=exp_days),
            target_bin_code=bin_code,
        )

    order = create_outbound_order(
        session,
        order_no="SO-PATH-001",
        customer_name="Path Test Customer",
        lines=[{"sku": "SKU-JUC-003", "qty_ordered": 20}],
    )
    assert order.id is not None

    alloc = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert alloc.status == OrderStatus.ALLOCATED
    assert len(alloc.pick_tasks) == 4

    optimized = get_optimized_pick_list(session, order.id)
    ordered_codes = []
    for task in optimized:
        assert task.from_location_id is not None
        loc = session.get(Location, task.from_location_id)
        assert loc is not None
        ordered_codes.append(loc.code)

    assert ordered_codes == [
        "A-01-R01-L01-B01",
        "A-01-R01-L02-B01",
        "A-01-R02-L01-B02",
        "A-01-R02-L02-B05",
    ]


def test_end_to_end_outbound_flow_storage_zero_staging_zero_and_ledger_reconciled(
    session: Session,
) -> None:
    today = date(2027, 1, 1)
    _stock_bin(
        session,
        order_no="PO-E2E-001",
        sku="SKU-COF-005",
        qty=25,
        lot_no="LOT-COF-E2E",
        expiry_date=today + timedelta(days=120),
        target_bin_code="A-01-R01-L01-B01",
    )

    order = create_outbound_order(
        session,
        order_no="SO-E2E-001",
        customer_name="Cafe Chain",
        lines=[{"sku": "SKU-COF-005", "qty_ordered": 25}],
    )
    assert order.id is not None

    alloc = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert alloc.status == OrderStatus.ALLOCATED
    assert len(alloc.pick_tasks) == 1

    pick_task = get_optimized_pick_list(session, order.id)[0]
    assert pick_task.id is not None

    pick_res = confirm_pick(
        session,
        task_id=pick_task.id,
        picked_qty=25,
        operator_id="op-picker",
    )
    assert pick_res.task.status == TaskStatus.COMPLETED
    assert pick_res.task.qty_completed == 25
    assert pick_res.order.status == OrderStatus.PICKED
    assert pick_res.pick_movement is not None
    assert pick_res.pick_movement.movement_type == MovementType.PICK
    assert pick_res.deallocate_movement is None
    assert pick_res.discrepancy_task is None

    item = _get_item(session, "SKU-COF-005")
    storage_loc = _get_location(session, "A-01-R01-L01-B01")
    staging_loc = _get_location(session, "A-00-STG-L01-B01")

    storage_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == storage_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-COF-E2E",
        )
    ).first()
    staging_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == staging_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-COF-E2E",
        )
    ).first()
    assert storage_bal is not None and storage_bal.qty_on_hand == 0 and storage_bal.qty_allocated == 0
    assert staging_bal is not None and staging_bal.qty_on_hand == 25 and staging_bal.qty_allocated == 25

    disp_res = dispatch_order(
        session,
        outbound_order_id=order.id,
        operator_id="op-dispatch",
    )
    assert disp_res.order.status == OrderStatus.DISPATCHED
    assert disp_res.total_dispatched_qty == 25
    assert len(disp_res.movements) == 1
    assert disp_res.movements[0].movement_type == MovementType.DISPATCH

    session.refresh(storage_bal)
    session.refresh(staging_bal)
    assert storage_bal.qty_on_hand == 0 and storage_bal.qty_allocated == 0
    assert staging_bal.qty_on_hand == 0 and staging_bal.qty_allocated == 0

    report = reconcile_ledger(session)
    assert report.is_balanced is True
    assert report.discrepancies == []


def test_short_pick_moves_actual_qty_releases_remaining_allocation_and_queues_cycle_count(
    session: Session,
) -> None:
    today = date(2027, 1, 1)
    _stock_bin(
        session,
        order_no="PO-SP-001",
        sku="SKU-MLK-001",
        qty=10,
        lot_no="LOT-SP-01",
        expiry_date=today + timedelta(days=14),
        target_bin_code="A-01-R01-L01-B01",
    )

    order = create_outbound_order(
        session,
        order_no="SO-SP-001",
        customer_name="Mini Mart",
        lines=[{"sku": "SKU-MLK-001", "qty_ordered": 10}],
    )
    assert order.id is not None

    alloc = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert alloc.status == OrderStatus.ALLOCATED
    pick_task = alloc.pick_tasks[0]
    assert pick_task.id is not None

    pick_res = confirm_pick(
        session,
        task_id=pick_task.id,
        picked_qty=8,
        operator_id="op-picker",
    )
    assert pick_res.task.status == TaskStatus.SHORT_PICKED
    assert pick_res.task.qty_completed == 8
    assert pick_res.order.status == OrderStatus.PICKED
    assert pick_res.pick_movement is not None and pick_res.pick_movement.qty == 8
    assert pick_res.deallocate_movement is not None
    assert pick_res.deallocate_movement.movement_type == MovementType.DEALLOCATE
    assert pick_res.deallocate_movement.qty == 2

    item = _get_item(session, "SKU-MLK-001")
    storage_loc = _get_location(session, "A-01-R01-L01-B01")
    staging_loc = _get_location(session, "A-00-STG-L01-B01")

    assert pick_res.discrepancy_task is not None
    assert pick_res.discrepancy_task.task_type == TaskType.CYCLE_COUNT
    assert pick_res.discrepancy_task.status == TaskStatus.OPEN
    assert pick_res.discrepancy_task.from_location_id == storage_loc.id
    assert pick_res.discrepancy_task.item_id == item.id
    assert pick_res.discrepancy_task.qty_expected == 2

    storage_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == storage_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-SP-01",
        )
    ).first()
    staging_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == staging_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-SP-01",
        )
    ).first()
    assert storage_bal is not None
    assert storage_bal.qty_on_hand == 2
    assert storage_bal.qty_allocated == 0
    assert storage_bal.available_qty == 2
    assert staging_bal is not None
    assert staging_bal.qty_on_hand == 8
    assert staging_bal.qty_allocated == 8

    line = session.exec(
        select(OutboundOrderLine).where(OutboundOrderLine.outbound_order_id == order.id)
    ).first()
    assert line is not None and line.qty_allocated == 8 and line.qty_picked == 8

    disp_res = dispatch_order(
        session,
        outbound_order_id=order.id,
        operator_id="op-dispatch",
    )
    assert disp_res.order.status == OrderStatus.DISPATCHED
    assert disp_res.total_dispatched_qty == 8

    session.refresh(staging_bal)
    assert staging_bal.qty_on_hand == 0 and staging_bal.qty_allocated == 0

    report = reconcile_ledger(session)
    assert report.is_balanced is True
    assert report.discrepancies == []


def test_state_machine_guards_block_premature_dispatch_and_duplicate_pick(
    session: Session,
) -> None:
    today = date(2027, 1, 1)
    _stock_bin(
        session,
        order_no="PO-SM-001",
        sku="SKU-OIL-007",
        qty=12,
        lot_no="LOT-OIL-SM",
        expiry_date=today + timedelta(days=300),
        target_bin_code="A-01-R01-L01-B01",
    )

    draft_order = create_outbound_order(
        session,
        order_no="SO-SM-DRAFT",
        customer_name="Guard Test",
        lines=[{"sku": "SKU-OIL-007", "qty_ordered": 5}],
        status=OrderStatus.DRAFT,
    )
    assert draft_order.id is not None
    with pytest.raises(InvalidStateTransitionError):
        dispatch_order(session, outbound_order_id=draft_order.id, operator_id="op-disp")

    open_order = create_outbound_order(
        session,
        order_no="SO-SM-OPEN",
        customer_name="Guard Test",
        lines=[{"sku": "SKU-OIL-007", "qty_ordered": 5}],
        status=OrderStatus.OPEN,
    )
    assert open_order.id is not None
    with pytest.raises(InvalidStateTransitionError):
        dispatch_order(session, outbound_order_id=open_order.id, operator_id="op-disp")

    alloc = allocate_order(session, open_order.id, "op-alloc", as_of_date=today)
    assert alloc.status == OrderStatus.ALLOCATED
    pick_task = alloc.pick_tasks[0]
    assert pick_task.id is not None

    with pytest.raises(InvalidStateTransitionError):
        dispatch_order(session, outbound_order_id=open_order.id, operator_id="op-disp")

    with pytest.raises(WMSDomainError):
        confirm_pick(session, task_id=pick_task.id, picked_qty=-1, operator_id="op-pick")

    with pytest.raises(WMSDomainError):
        confirm_pick(session, task_id=pick_task.id, picked_qty=6, operator_id="op-pick")

    confirm_pick(session, task_id=pick_task.id, picked_qty=5, operator_id="op-pick")

    with pytest.raises(InvalidStateTransitionError):
        confirm_pick(session, task_id=pick_task.id, picked_qty=5, operator_id="op-pick")

    dispatch_order(session, outbound_order_id=open_order.id, operator_id="op-disp")

    with pytest.raises(InvalidStateTransitionError):
        dispatch_order(session, outbound_order_id=open_order.id, operator_id="op-disp")

    item = _get_item(session, "SKU-OIL-007")
    storage_loc = _get_location(session, "A-01-R01-L01-B01")
    storage_bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == storage_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-OIL-SM",
        )
    ).first()
    assert storage_bal is not None
    assert storage_bal.qty_on_hand == 7
    assert storage_bal.qty_allocated == 0

    dispatch_movements = session.exec(
        select(StockMovement).where(StockMovement.movement_type == MovementType.DISPATCH)
    ).all()
    assert len(dispatch_movements) == 1

    report = reconcile_ledger(session)
    assert report.is_balanced is True
    assert report.discrepancies == []
