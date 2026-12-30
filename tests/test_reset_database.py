from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from sqlmodel import Session, select

from engine.allocation_service import allocate_order, create_outbound_order
from engine.cycle_count_service import create_count_task
from engine.database import create_db_engine, init_db, reset_database
from engine.inbound_service import confirm_putaway, create_inbound_order, receive_goods
from engine.inventory_service import reconcile_ledger
from engine.models import (
    CycleCountTask,
    InboundOrder,
    InventoryBalance,
    Item,
    Location,
    OutboundOrder,
    StockMovement,
    WarehouseTask,
)
from engine.seed import seed_data


def _populate_transactions(db_engine) -> None:
    with Session(db_engine) as session:
        seed_data(session)
        po = create_inbound_order(
            session,
            order_no="PO-RST-001",
            supplier_name="Reset Test Supplier",
            lines=[{"sku": "SKU-MLK-001", "qty_expected": 20}],
        )
        assert po.id is not None
        recv = receive_goods(
            session,
            order_id=po.id,
            sku="SKU-MLK-001",
            qty=20,
            lot_no="LOT-RST-01",
            expiry_date=date.today() + timedelta(days=30),
            receiving_location_code="A-00-RCV-L01-B01",
            operator_id="op-01",
        )
        assert recv.putaway_task.id is not None
        confirm_putaway(
            session,
            task_id=recv.putaway_task.id,
            target_location_code="A-01-R01-L01-B01",
            operator_id="op-01",
        )
        so = create_outbound_order(
            session,
            order_no="SO-RST-001",
            customer_name="Reset Test Customer",
            lines=[{"sku": "SKU-MLK-001", "qty_ordered": 5}],
        )
        assert so.id is not None
        allocate_order(session, so.id, "op-01")
        create_count_task(session, "A-01-R01-L01-B01")


def test_reset_database_reseed_true_wipes_balances_ledger_and_restores_master_data(
    tmp_path: Path,
) -> None:
    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'reset_reseed.db'}")
    try:
        init_db(db_engine)
        _populate_transactions(db_engine)

        with Session(db_engine) as before_session:
            assert len(before_session.exec(select(InventoryBalance)).all()) > 0
            assert len(before_session.exec(select(StockMovement)).all()) > 0

        result = reset_database(reseed=True, db_engine=db_engine)
        assert result == {"locations_created": 24, "items_created": 10}

        with Session(db_engine) as after_session:
            assert len(after_session.exec(select(InventoryBalance)).all()) == 0
            assert len(after_session.exec(select(StockMovement)).all()) == 0
            assert len(after_session.exec(select(InboundOrder)).all()) == 0
            assert len(after_session.exec(select(OutboundOrder)).all()) == 0
            assert len(after_session.exec(select(WarehouseTask)).all()) == 0
            assert len(after_session.exec(select(CycleCountTask)).all()) == 0
            assert len(after_session.exec(select(Location)).all()) == 24
            assert len(after_session.exec(select(Item)).all()) == 10
            report = reconcile_ledger(after_session)
            assert report.is_balanced is True
            assert report.discrepancies == []
    finally:
        db_engine.dispose()


def test_reset_database_reseed_false_leaves_all_tables_empty(tmp_path: Path) -> None:
    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'reset_empty.db'}")
    try:
        init_db(db_engine)
        _populate_transactions(db_engine)

        result = reset_database(reseed=False, db_engine=db_engine)
        assert result == {"locations_created": 0, "items_created": 0}

        with Session(db_engine) as after_session:
            assert len(after_session.exec(select(Location)).all()) == 0
            assert len(after_session.exec(select(Item)).all()) == 0
            assert len(after_session.exec(select(InventoryBalance)).all()) == 0
            assert len(after_session.exec(select(StockMovement)).all()) == 0
            assert len(after_session.exec(select(InboundOrder)).all()) == 0
            assert len(after_session.exec(select(OutboundOrder)).all()) == 0
            assert len(after_session.exec(select(WarehouseTask)).all()) == 0
            assert len(after_session.exec(select(CycleCountTask)).all()) == 0
    finally:
        db_engine.dispose()
