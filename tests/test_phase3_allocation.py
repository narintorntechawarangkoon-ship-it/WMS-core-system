from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Generator

import pytest
from sqlmodel import Session, select

from engine.allocation_service import allocate_order, create_outbound_order
from engine.database import create_db_engine, init_db
from engine.exceptions import (
    CapacityExceededError,
    InsufficientStockError,
    InvalidLocationTypeError,
    WMSDomainError,
)
from engine.inbound_service import confirm_putaway, create_inbound_order, receive_goods
from engine.inventory_service import adjust_stock, reconcile_ledger, transfer_stock
from engine.models import (
    InventoryBalance,
    Item,
    Location,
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
        supplier_name="Test Supplier",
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


def test_fefo_priority_and_fifo_fallback_and_expired_exclusion(session: Session) -> None:
    today = date(2027, 1, 1)
    next_month = today + timedelta(days=30)
    next_year = today + timedelta(days=365)
    expired = today - timedelta(days=1)

    _stock_bin(
        session,
        order_no="PO-FEFO-LATE",
        sku="SKU-MLK-001",
        qty=10,
        lot_no="LOT-NEXT-YEAR",
        expiry_date=next_year,
        target_bin_code="A-01-R01-L01-B01",
    )
    _stock_bin(
        session,
        order_no="PO-FEFO-EXP",
        sku="SKU-MLK-001",
        qty=10,
        lot_no="LOT-EXPIRED",
        expiry_date=expired,
        target_bin_code="A-01-R01-L01-B03",
    )
    _stock_bin(
        session,
        order_no="PO-FEFO-SOON",
        sku="SKU-MLK-001",
        qty=10,
        lot_no="LOT-NEXT-MONTH",
        expiry_date=next_month,
        target_bin_code="A-01-R01-L01-B02",
    )

    order = create_outbound_order(
        session,
        order_no="SO-FEFO-001",
        customer_name="Fresh Mart",
        lines=[{"sku": "SKU-MLK-001", "qty_ordered": 6}],
    )
    assert order.id is not None

    res = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert res.status == OrderStatus.ALLOCATED
    assert len(res.pick_tasks) == 1
    assert res.pick_tasks[0].lot_no == "LOT-NEXT-MONTH"
    assert res.pick_tasks[0].qty_expected == 6

    _stock_bin(
        session,
        order_no="PO-FIFO-1",
        sku="SKU-BOX-010",
        qty=5,
        lot_no="LOT-FIFO-OLD",
        expiry_date=None,
        target_bin_code="A-01-R02-L01-B01",
    )
    time.sleep(0.01)
    _stock_bin(
        session,
        order_no="PO-FIFO-2",
        sku="SKU-BOX-010",
        qty=5,
        lot_no="LOT-FIFO-NEW",
        expiry_date=None,
        target_bin_code="A-01-R02-L01-B02",
    )

    fifo_order = create_outbound_order(
        session,
        order_no="SO-FIFO-001",
        customer_name="Pack House",
        lines=[{"sku": "SKU-BOX-010", "qty_ordered": 4}],
    )
    assert fifo_order.id is not None

    fifo_res = allocate_order(session, fifo_order.id, "op-alloc", as_of_date=today)
    assert fifo_res.status == OrderStatus.ALLOCATED
    assert len(fifo_res.pick_tasks) == 1
    assert fifo_res.pick_tasks[0].lot_no == "LOT-FIFO-OLD"


def test_multi_bin_allocation_splits_across_bins_and_creates_two_pick_tasks(
    session: Session,
) -> None:
    today = date(2027, 1, 1)
    _stock_bin(
        session,
        order_no="PO-MB-1",
        sku="SKU-JUC-003",
        qty=10,
        lot_no="LOT-BIN-A",
        expiry_date=today + timedelta(days=20),
        target_bin_code="A-01-R01-L01-B01",
    )
    _stock_bin(
        session,
        order_no="PO-MB-2",
        sku="SKU-JUC-003",
        qty=10,
        lot_no="LOT-BIN-B",
        expiry_date=today + timedelta(days=40),
        target_bin_code="A-01-R01-L01-B02",
    )

    order = create_outbound_order(
        session,
        order_no="SO-MB-001",
        customer_name="Bulk Buyer",
        lines=[{"sku": "SKU-JUC-003", "qty_ordered": 15}],
    )
    assert order.id is not None

    res = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert res.status == OrderStatus.ALLOCATED
    assert res.order.status == OrderStatus.ALLOCATED
    assert len(res.pick_tasks) == 2

    bin_a = _get_location(session, "A-01-R01-L01-B01")
    bin_b = _get_location(session, "A-01-R01-L01-B02")
    item = _get_item(session, "SKU-JUC-003")

    task_map = {t.from_location_id: t for t in res.pick_tasks}
    assert task_map[bin_a.id].qty_expected == 10
    assert task_map[bin_a.id].lot_no == "LOT-BIN-A"
    assert task_map[bin_a.id].task_type == TaskType.PICK
    assert task_map[bin_a.id].status == TaskStatus.OPEN

    assert task_map[bin_b.id].qty_expected == 5
    assert task_map[bin_b.id].lot_no == "LOT-BIN-B"
    assert task_map[bin_b.id].task_type == TaskType.PICK
    assert task_map[bin_b.id].status == TaskStatus.OPEN

    bal_a = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == bin_a.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-BIN-A",
        )
    ).first()
    bal_b = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == bin_b.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-BIN-B",
        )
    ).first()
    assert bal_a is not None and bal_a.qty_allocated == 10 and bal_a.available_qty == 0
    assert bal_b is not None and bal_b.qty_allocated == 5 and bal_b.available_qty == 5


def test_insufficient_stock_rolls_back_all_lines_and_marks_backorder(
    session: Session,
) -> None:
    today = date(2027, 1, 1)
    _stock_bin(
        session,
        order_no="PO-BO-1",
        sku="SKU-SNK-004",
        qty=20,
        lot_no="LOT-SNK-1",
        expiry_date=today + timedelta(days=90),
        target_bin_code="A-01-R01-L01-B01",
    )
    _stock_bin(
        session,
        order_no="PO-BO-2",
        sku="SKU-COF-005",
        qty=5,
        lot_no="LOT-COF-1",
        expiry_date=today + timedelta(days=90),
        target_bin_code="A-01-R01-L01-B02",
    )

    order = create_outbound_order(
        session,
        order_no="SO-BO-001",
        customer_name="Shortage Client",
        lines=[
            {"sku": "SKU-SNK-004", "qty_ordered": 10},
            {"sku": "SKU-COF-005", "qty_ordered": 12},
        ],
    )
    assert order.id is not None

    res = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert res.status == OrderStatus.BACKORDER
    assert res.order.status == OrderStatus.BACKORDER
    assert res.pick_tasks == []
    assert res.movements == []
    assert res.shortfall_skus == ["SKU-COF-005"]

    balances = session.exec(select(InventoryBalance)).all()
    assert all(bal.qty_allocated == 0 for bal in balances)

    alloc_movements = session.exec(
        select(StockMovement).where(StockMovement.movement_type == MovementType.ALLOCATE)
    ).all()
    assert alloc_movements == []

    pick_tasks = session.exec(
        select(WarehouseTask).where(WarehouseTask.task_type == TaskType.PICK)
    ).all()
    assert pick_tasks == []

    lines = session.exec(
        select(OutboundOrderLine).where(OutboundOrderLine.outbound_order_id == order.id)
    ).all()
    assert all(line.qty_allocated == 0 for line in lines)


def test_concurrent_double_allocation_approves_only_one_order(tmp_path: Path) -> None:
    db_file = tmp_path / "wms_concurrency.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_db_engine(db_url)
    init_db(engine)

    today = date(2027, 1, 1)
    with Session(engine) as setup_session:
        seed_data(setup_session)
        _stock_bin(
            setup_session,
            order_no="PO-LAST-1",
            sku="SKU-MLK-001",
            qty=1,
            lot_no="LOT-LAST-UNIT",
            expiry_date=today + timedelta(days=10),
            target_bin_code="A-01-R01-L01-B01",
        )
        o1 = create_outbound_order(
            setup_session,
            order_no="SO-RACE-001",
            customer_name="Customer A",
            lines=[{"sku": "SKU-MLK-001", "qty_ordered": 1}],
        )
        o2 = create_outbound_order(
            setup_session,
            order_no="SO-RACE-002",
            customer_name="Customer B",
            lines=[{"sku": "SKU-MLK-001", "qty_ordered": 1}],
        )
        assert o1.id is not None and o2.id is not None
        order_ids = [o1.id, o2.id]

    barrier = threading.Barrier(2)

    def _worker(oid: int) -> OrderStatus:
        with Session(engine) as thread_session:
            barrier.wait(timeout=5)
            result = allocate_order(
                thread_session,
                oid,
                f"op-thread-{oid}",
                as_of_date=today,
            )
            return result.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_worker, oid) for oid in order_ids]
        statuses = sorted(f.result().value for f in futures)

    assert statuses == [OrderStatus.ALLOCATED.value, OrderStatus.BACKORDER.value]

    with Session(engine) as verify_session:
        item = _get_item(verify_session, "SKU-MLK-001")
        bin_a = _get_location(verify_session, "A-01-R01-L01-B01")
        bal = verify_session.exec(
            select(InventoryBalance).where(
                InventoryBalance.location_id == bin_a.id,
                InventoryBalance.item_id == item.id,
                InventoryBalance.lot_no == "LOT-LAST-UNIT",
            )
        ).first()
        assert bal is not None
        assert bal.qty_on_hand == 1
        assert bal.qty_allocated == 1
        assert bal.available_qty == 0

        pick_tasks = verify_session.exec(
            select(WarehouseTask).where(WarehouseTask.task_type == TaskType.PICK)
        ).all()
        assert len(pick_tasks) == 1

        report = reconcile_ledger(verify_session)
        assert report.is_balanced is True
        assert report.discrepancies == []

    engine.dispose()


def test_transfer_and_adjustment_guards_and_ledger_reconciliation(
    session: Session,
) -> None:
    today = date(2027, 1, 1)
    _stock_bin(
        session,
        order_no="PO-TRG-1",
        sku="SKU-RIC-006",
        qty=20,
        lot_no="LOT-RIC-01",
        expiry_date=today + timedelta(days=180),
        target_bin_code="A-01-R01-L01-B01",
    )

    rice = _get_item(session, "SKU-RIC-006")
    bin1 = _get_location(session, "A-01-R01-L01-B01")
    bin2 = _get_location(session, "A-01-R01-L01-B02")

    order = create_outbound_order(
        session,
        order_no="SO-TRG-1",
        customer_name="Rice Buyer",
        lines=[{"sku": "SKU-RIC-006", "qty_ordered": 12}],
    )
    assert order.id is not None
    alloc_res = allocate_order(session, order.id, "op-alloc", as_of_date=today)
    assert alloc_res.status == OrderStatus.ALLOCATED

    with pytest.raises(InsufficientStockError):
        transfer_stock(
            session,
            item_id=rice.id,
            lot_no="LOT-RIC-01",
            from_loc="A-01-R01-L01-B01",
            to_loc="A-01-R01-L01-B02",
            qty=9,
            operator_id="op-trf",
        )

    with pytest.raises(InvalidLocationTypeError):
        transfer_stock(
            session,
            item_id=rice.id,
            lot_no="LOT-RIC-01",
            from_loc="A-01-R01-L01-B01",
            to_loc="A-00-STG-L01-B01",
            qty=5,
            operator_id="op-trf",
        )

    bin2.max_weight_kg = 10.0
    session.add(bin2)
    session.commit()

    with pytest.raises(CapacityExceededError):
        transfer_stock(
            session,
            item_id=rice.id,
            lot_no="LOT-RIC-01",
            from_loc="A-01-R01-L01-B01",
            to_loc="A-01-R01-L01-B02",
            qty=5,
            operator_id="op-trf",
        )

    bin2.max_weight_kg = 1000.0
    session.add(bin2)
    session.commit()

    trf_mv = transfer_stock(
        session,
        item_id=rice.id,
        lot_no="LOT-RIC-01",
        from_loc="A-01-R01-L01-B01",
        to_loc="A-01-R01-L01-B02",
        qty=5,
        operator_id="op-trf",
    )
    assert trf_mv.movement_type == MovementType.TRANSFER
    assert trf_mv.qty == 5

    with pytest.raises(WMSDomainError):
        adjust_stock(
            session,
            item_id=rice.id,
            lot_no="LOT-RIC-01",
            location_code="A-01-R01-L01-B01",
            delta_qty=-1,
            reason_code="   ",
            operator_id="op-adj",
        )

    with pytest.raises(InsufficientStockError):
        adjust_stock(
            session,
            item_id=rice.id,
            lot_no="LOT-RIC-01",
            location_code="A-01-R01-L01-B01",
            delta_qty=-4,
            reason_code="CYCLE_COUNT_LOSS",
            operator_id="op-adj",
        )

    adj_minus = adjust_stock(
        session,
        item_id=rice.id,
        lot_no="LOT-RIC-01",
        location_code="A-01-R01-L01-B01",
        delta_qty=-3,
        reason_code="DAMAGED_BAG",
        operator_id="op-adj",
    )
    assert adj_minus.movement_type == MovementType.ADJUSTMENT
    assert adj_minus.reference_doc == "DAMAGED_BAG"

    adj_plus = adjust_stock(
        session,
        item_id=rice.id,
        lot_no="LOT-RIC-01",
        location_code="A-01-R01-L01-B02",
        delta_qty=4,
        reason_code="CYCLE_COUNT_GAIN",
        operator_id="op-adj",
    )
    assert adj_plus.movement_type == MovementType.ADJUSTMENT
    assert adj_plus.reference_doc == "CYCLE_COUNT_GAIN"

    bal1 = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == bin1.id,
            InventoryBalance.item_id == rice.id,
            InventoryBalance.lot_no == "LOT-RIC-01",
        )
    ).first()
    bal2 = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == bin2.id,
            InventoryBalance.item_id == rice.id,
            InventoryBalance.lot_no == "LOT-RIC-01",
        )
    ).first()
    assert bal1 is not None and bal1.qty_on_hand == 12 and bal1.qty_allocated == 12 and bal1.available_qty == 0
    assert bal2 is not None and bal2.qty_on_hand == 9 and bal2.qty_allocated == 0 and bal2.available_qty == 9

    report = reconcile_ledger(session)
    assert report.is_balanced is True
    assert report.discrepancies == []
