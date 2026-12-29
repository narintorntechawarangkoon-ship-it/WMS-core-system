from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Dict, List, Mapping, Optional, Sequence
from uuid import uuid4

from sqlalchemy import func
from sqlmodel import Session, select

from engine.exceptions import (
    EntityNotFoundError,
    InsufficientStockError,
    InvalidStateTransitionError,
    WMSDomainError,
)
from engine.inventory_service import record_movement
from engine.models import (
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
    utc_now,
)

_SQLITE_LOCKS_GUARD = threading.Lock()
_SQLITE_DB_LOCKS: Dict[str, threading.RLock] = {}


def _get_sqlite_lock(db_key: str) -> threading.RLock:
    with _SQLITE_LOCKS_GUARD:
        lock = _SQLITE_DB_LOCKS.get(db_key)
        if lock is None:
            lock = threading.RLock()
            _SQLITE_DB_LOCKS[db_key] = lock
        return lock


@dataclass(frozen=True)
class AllocationResult:
    order: OutboundOrder
    status: OrderStatus
    pick_tasks: List[WarehouseTask]
    movements: List[StockMovement]
    shortfall_skus: List[str]


def create_outbound_order(
    session: Session,
    *,
    order_no: str,
    customer_name: str,
    lines: Sequence[Mapping[str, object]],
    priority: int = 0,
    note: Optional[str] = None,
    status: OrderStatus = OrderStatus.OPEN,
) -> OutboundOrder:
    if not lines:
        raise WMSDomainError("Outbound order must contain at least one line")

    try:
        with session.begin_nested():
            order = OutboundOrder(
                order_no=order_no,
                customer_name=customer_name,
                status=status,
                priority=priority,
                note=note,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            session.add(order)
            session.flush()
            assert order.id is not None

            for raw_line in lines:
                qty_ordered = int(raw_line["qty_ordered"])
                if qty_ordered <= 0:
                    raise WMSDomainError("Outbound line qty_ordered must be positive")

                if "item_id" in raw_line and raw_line["item_id"] is not None:
                    item = session.get(Item, int(raw_line["item_id"]))
                else:
                    sku = str(raw_line["sku"])
                    item = session.exec(select(Item).where(Item.sku == sku)).first()
                if item is None or item.id is None:
                    raise EntityNotFoundError(f"Item not found for line: {raw_line}")

                line = OutboundOrderLine(
                    outbound_order_id=order.id,
                    item_id=item.id,
                    qty_ordered=qty_ordered,
                    qty_allocated=0,
                    qty_picked=0,
                )
                session.add(line)

            session.flush()
        session.commit()
        session.refresh(order)
        return order
    except Exception:
        session.rollback()
        raise


def _first_received_times(session: Session, item_id: int) -> Dict[str, datetime]:
    stmt = (
        select(StockMovement.lot_no, func.min(StockMovement.created_at))
        .where(
            StockMovement.item_id == item_id,
            StockMovement.movement_type == MovementType.RECEIVE,
        )
        .group_by(StockMovement.lot_no)
    )
    return {
        lot_no: ts
        for lot_no, ts in session.exec(stmt).all()
        if ts is not None
    }


def _normalize_dt(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.max.replace(tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _fetch_fefo_candidates(
    session: Session,
    item_id: int,
    *,
    as_of_date: date,
    use_for_update: bool,
) -> List[InventoryBalance]:
    stmt = (
        select(InventoryBalance)
        .join(Location, InventoryBalance.location_id == Location.id)
        .where(
            InventoryBalance.item_id == item_id,
            (InventoryBalance.qty_on_hand - InventoryBalance.qty_allocated) > 0,
            Location.location_type == LocationType.STORAGE,
            Location.is_active == True,  # noqa: E712
        )
    )
    if use_for_update:
        stmt = stmt.with_for_update()

    rows = [
        bal
        for bal in session.exec(stmt).all()
        if bal.expiry_date is None or bal.expiry_date >= as_of_date
    ]
    received_map = _first_received_times(session, item_id)

    rows.sort(
        key=lambda bal: (
            bal.expiry_date is None,
            bal.expiry_date or date.max,
            _normalize_dt(received_map.get(bal.lot_no, bal.updated_at)),
            bal.id or 0,
        )
    )
    return rows


def _allocate_order_core(
    session: Session,
    *,
    outbound_order_id: int,
    operator_id: str,
    as_of_date: date,
    use_for_update: bool,
) -> AllocationResult:
    order = session.get(OutboundOrder, outbound_order_id)
    if order is None:
        raise EntityNotFoundError(f"OutboundOrder id={outbound_order_id} not found")
    if order.status not in (OrderStatus.OPEN, OrderStatus.BACKORDER):
        raise InvalidStateTransitionError(
            f"OutboundOrder '{order.order_no}' cannot be allocated from status {order.status.value}"
        )

    lines = session.exec(
        select(OutboundOrderLine)
        .where(OutboundOrderLine.outbound_order_id == outbound_order_id)
        .order_by(OutboundOrderLine.id)
    ).all()
    if not lines:
        raise WMSDomainError(f"OutboundOrder '{order.order_no}' has no lines to allocate")

    staging_loc = session.exec(
        select(Location)
        .where(
            Location.location_type == LocationType.STAGING,
            Location.is_active == True,  # noqa: E712
        )
        .order_by(Location.code)
    ).first()
    staging_loc_id = staging_loc.id if staging_loc is not None else None

    shortfall_skus: List[str] = []
    created_tasks: List[WarehouseTask] = []
    created_movements: List[StockMovement] = []

    nested = session.begin_nested()
    try:
        for line in lines:
            remaining = line.qty_ordered - line.qty_allocated
            if remaining <= 0:
                continue

            candidates = _fetch_fefo_candidates(
                session,
                line.item_id,
                as_of_date=as_of_date,
                use_for_update=use_for_update,
            )

            for bal in candidates:
                if remaining <= 0:
                    break
                avail = bal.available_qty
                if avail <= 0:
                    continue

                take = min(remaining, avail)
                movement = record_movement(
                    session,
                    movement_type=MovementType.ALLOCATE,
                    item_id=line.item_id,
                    qty=take,
                    lot_no=bal.lot_no,
                    from_location_id=bal.location_id,
                    to_location_id=None,
                    reference_doc=order.order_no,
                    operator_id=operator_id,
                    note=f"FEFO allocation for {order.order_no}",
                    commit=False,
                )
                created_movements.append(movement)

                task = WarehouseTask(
                    task_no=f"PCK-{order.id}-{uuid4().hex[:8].upper()}",
                    task_type=TaskType.PICK,
                    status=TaskStatus.OPEN,
                    item_id=line.item_id,
                    lot_no=bal.lot_no,
                    from_location_id=bal.location_id,
                    to_location_id=staging_loc_id,
                    qty_expected=take,
                    qty_completed=0,
                    outbound_order_id=order.id,
                    operator_id=operator_id,
                    created_at=utc_now(),
                    updated_at=utc_now(),
                )
                session.add(task)
                created_tasks.append(task)

                line.qty_allocated += take
                session.add(line)
                remaining -= take

            if remaining > 0:
                item = session.get(Item, line.item_id)
                shortfall_skus.append(item.sku if item is not None else str(line.item_id))

        if shortfall_skus:
            nested.rollback()
            order = session.get(OutboundOrder, outbound_order_id)
            assert order is not None
            order.status = OrderStatus.BACKORDER
            order.updated_at = utc_now()
            session.add(order)
            session.commit()
            session.refresh(order)
            return AllocationResult(
                order=order,
                status=OrderStatus.BACKORDER,
                pick_tasks=[],
                movements=[],
                shortfall_skus=shortfall_skus,
            )

        order.status = OrderStatus.ALLOCATED
        order.updated_at = utc_now()
        session.add(order)
        session.flush()
        nested.commit()
        session.commit()

        session.refresh(order)
        for task in created_tasks:
            session.refresh(task)
        for mv in created_movements:
            session.refresh(mv)

        return AllocationResult(
            order=order,
            status=OrderStatus.ALLOCATED,
            pick_tasks=created_tasks,
            movements=created_movements,
            shortfall_skus=[],
        )
    except InsufficientStockError:
        if nested.is_active:
            nested.rollback()
        order = session.get(OutboundOrder, outbound_order_id)
        if order is not None:
            order.status = OrderStatus.BACKORDER
            order.updated_at = utc_now()
            session.add(order)
            session.commit()
            session.refresh(order)
            return AllocationResult(
                order=order,
                status=OrderStatus.BACKORDER,
                pick_tasks=[],
                movements=[],
                shortfall_skus=["CONCURRENT_STOCK_SHORTFALL"],
            )
        session.rollback()
        raise
    except Exception:
        if nested.is_active:
            nested.rollback()
        session.rollback()
        raise


def allocate_order(
    session: Session,
    outbound_order_id: int,
    operator_id: str,
    *,
    as_of_date: Optional[date] = None,
) -> AllocationResult:
    effective_date = as_of_date or date.today()
    bind = session.get_bind()
    is_sqlite = bind is not None and bind.dialect.name == "sqlite"

    if is_sqlite:
        db_key = str(bind.url)
        lock = _get_sqlite_lock(db_key)
        with lock:
            session.expire_all()
            return _allocate_order_core(
                session,
                outbound_order_id=outbound_order_id,
                operator_id=operator_id,
                as_of_date=effective_date,
                use_for_update=False,
            )

    return _allocate_order_core(
        session,
        outbound_order_id=outbound_order_id,
        operator_id=operator_id,
        as_of_date=effective_date,
        use_for_update=True,
    )
