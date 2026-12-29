from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Dict, Mapping, Optional, Sequence, Tuple
from uuid import uuid4

from sqlmodel import Session, select

from engine.exceptions import (
    CapacityExceededError,
    EntityNotFoundError,
    InvalidLocationTypeError,
    InvalidStateTransitionError,
    WMSDomainError,
)
from engine.inventory_service import record_movement
from engine.models import (
    InboundOrder,
    InboundOrderLine,
    InventoryBalance,
    Item,
    Location,
    LocationType,
    MovementType,
    OrderStatus,
    StockMovement,
    TaskStatus,
    TaskType,
    WarehouseTask,
    utc_now,
)

CAPACITY_EPSILON = 1e-9


@dataclass(frozen=True)
class ReceiveResult:
    movement: StockMovement
    putaway_task: WarehouseTask
    order_line: InboundOrderLine


@dataclass(frozen=True)
class PutawayResult:
    movement: StockMovement
    task: WarehouseTask


def _normalize_lot_no(lot_no: Optional[str]) -> str:
    cleaned = (lot_no or "DEFAULT").strip()
    return cleaned if cleaned else "DEFAULT"


def _compute_used_capacity_by_location(
    session: Session,
    location_ids: Optional[Sequence[int]] = None,
) -> Dict[int, Tuple[float, float]]:
    stmt = (
        select(
            InventoryBalance.location_id,
            InventoryBalance.qty_on_hand,
            Item.unit_weight_kg,
            Item.unit_volume_m3,
        )
        .join(Item, InventoryBalance.item_id == Item.id)
        .where(InventoryBalance.qty_on_hand > 0)
    )
    if location_ids is not None:
        if not location_ids:
            return {}
        stmt = stmt.where(InventoryBalance.location_id.in_(location_ids))

    usage: Dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for loc_id, qty_on_hand, unit_w, unit_v in session.exec(stmt).all():
        usage[loc_id][0] += qty_on_hand * unit_w
        usage[loc_id][1] += qty_on_hand * unit_v
    return {loc_id: (vals[0], vals[1]) for loc_id, vals in usage.items()}


def _check_bin_capacity(
    session: Session,
    location: Location,
    item: Item,
    qty: int,
    usage_map: Optional[Dict[int, Tuple[float, float]]] = None,
) -> bool:
    assert location.id is not None
    if usage_map is None:
        usage_map = _compute_used_capacity_by_location(session, [location.id])
    used_weight, used_volume = usage_map.get(location.id, (0.0, 0.0))
    remaining_weight = location.max_weight_kg - used_weight
    remaining_volume = location.max_volume_m3 - used_volume
    needed_weight = qty * item.unit_weight_kg
    needed_volume = qty * item.unit_volume_m3
    return (
        remaining_weight + CAPACITY_EPSILON >= needed_weight
        and remaining_volume + CAPACITY_EPSILON >= needed_volume
    )


def create_inbound_order(
    session: Session,
    *,
    order_no: str,
    supplier_name: str,
    lines: Sequence[Mapping[str, object]],
    expected_date: Optional[date] = None,
    note: Optional[str] = None,
    status: OrderStatus = OrderStatus.OPEN,
) -> InboundOrder:
    if not lines:
        raise WMSDomainError("Inbound order must contain at least one line")

    try:
        with session.begin_nested():
            order = InboundOrder(
                order_no=order_no,
                supplier_name=supplier_name,
                status=status,
                expected_date=expected_date,
                note=note,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            session.add(order)
            session.flush()
            assert order.id is not None

            for raw_line in lines:
                qty_expected = int(raw_line["qty_expected"])
                if qty_expected <= 0:
                    raise WMSDomainError("Inbound line qty_expected must be positive")

                if "item_id" in raw_line and raw_line["item_id"] is not None:
                    item = session.get(Item, int(raw_line["item_id"]))
                else:
                    sku = str(raw_line["sku"])
                    item = session.exec(select(Item).where(Item.sku == sku)).first()
                if item is None or item.id is None:
                    raise EntityNotFoundError(f"Item not found for line: {raw_line}")

                line = InboundOrderLine(
                    inbound_order_id=order.id,
                    item_id=item.id,
                    lot_no=str(raw_line["lot_no"]) if raw_line.get("lot_no") is not None else None,
                    expiry_date=raw_line.get("expiry_date"),
                    qty_expected=qty_expected,
                    qty_received=0,
                )
                session.add(line)

            session.flush()
        session.commit()
        session.refresh(order)
        return order
    except Exception:
        session.rollback()
        raise


def suggest_putaway_bin(
    session: Session,
    item_id: int,
    qty: int,
) -> Location:
    if qty <= 0:
        raise WMSDomainError("Putaway qty must be positive")

    item = session.get(Item, item_id)
    if item is None:
        raise EntityNotFoundError(f"Item id={item_id} not found")

    candidates = session.exec(
        select(Location)
        .where(
            Location.location_type == LocationType.STORAGE,
            Location.is_active == True,  # noqa: E712
        )
        .order_by(
            Location.zone,
            Location.aisle,
            Location.rack,
            Location.level,
            Location.bin,
            Location.code,
        )
    ).all()

    if not candidates:
        raise CapacityExceededError("No active STORAGE locations available for putaway")

    loc_ids = [loc.id for loc in candidates if loc.id is not None]
    usage_map = _compute_used_capacity_by_location(session, loc_ids)

    for loc in candidates:
        if _check_bin_capacity(session, loc, item, qty, usage_map=usage_map):
            return loc

    needed_weight = qty * item.unit_weight_kg
    needed_volume = qty * item.unit_volume_m3
    raise CapacityExceededError(
        f"No active STORAGE bin can accommodate item '{item.sku}' qty={qty} "
        f"(weight={needed_weight:.3f}kg, volume={needed_volume:.4f}m3)"
    )


def receive_goods(
    session: Session,
    *,
    order_id: int,
    sku: str,
    qty: int,
    lot_no: str,
    expiry_date: Optional[date],
    receiving_location_code: str,
    operator_id: str,
    note: Optional[str] = None,
) -> ReceiveResult:
    if qty <= 0:
        raise WMSDomainError("Received qty must be positive")

    norm_lot = _normalize_lot_no(lot_no)

    try:
        with session.begin_nested():
            order = session.get(InboundOrder, order_id)
            if order is None:
                raise EntityNotFoundError(f"InboundOrder id={order_id} not found")
            if order.status in (OrderStatus.CANCELLED, OrderStatus.DISPATCHED):
                raise InvalidStateTransitionError(
                    f"Cannot receive goods for InboundOrder '{order.order_no}' in status {order.status.value}"
                )

            item = session.exec(select(Item).where(Item.sku == sku)).first()
            if item is None or item.id is None:
                raise EntityNotFoundError(f"Item sku='{sku}' not found")

            order_line = session.exec(
                select(InboundOrderLine).where(
                    InboundOrderLine.inbound_order_id == order_id,
                    InboundOrderLine.item_id == item.id,
                )
            ).first()
            if order_line is None:
                raise EntityNotFoundError(
                    f"SKU '{sku}' is not listed on InboundOrder id={order_id}"
                )

            receiving_loc = session.exec(
                select(Location).where(Location.code == receiving_location_code)
            ).first()
            if receiving_loc is None or receiving_loc.id is None:
                raise EntityNotFoundError(
                    f"Location code='{receiving_location_code}' not found"
                )
            if not receiving_loc.is_active:
                raise InvalidLocationTypeError(
                    f"Receiving location '{receiving_location_code}' is inactive"
                )
            if receiving_loc.location_type != LocationType.RECEIVING:
                raise InvalidLocationTypeError(
                    f"Location '{receiving_location_code}' has type "
                    f"{receiving_loc.location_type.value}; expected RECEIVING"
                )

            movement = record_movement(
                session,
                movement_type=MovementType.RECEIVE,
                item_id=item.id,
                qty=qty,
                lot_no=norm_lot,
                from_location_id=None,
                to_location_id=receiving_loc.id,
                expiry_date=expiry_date,
                reference_doc=order.order_no,
                operator_id=operator_id,
                note=note,
                commit=False,
            )

            order_line.qty_received += qty
            order_line.lot_no = norm_lot
            if expiry_date is not None:
                order_line.expiry_date = expiry_date
            session.add(order_line)

            if order.status == OrderStatus.DRAFT:
                order.status = OrderStatus.OPEN
            order.updated_at = utc_now()
            session.add(order)

            suggested_bin_id: Optional[int] = None
            try:
                suggested_bin = suggest_putaway_bin(session, item.id, qty)
                suggested_bin_id = suggested_bin.id
            except CapacityExceededError:
                suggested_bin_id = None

            task = WarehouseTask(
                task_no=f"PUT-{order.id}-{uuid4().hex[:8].upper()}",
                task_type=TaskType.PUTAWAY,
                status=TaskStatus.OPEN,
                item_id=item.id,
                lot_no=norm_lot,
                from_location_id=receiving_loc.id,
                to_location_id=suggested_bin_id,
                qty_expected=qty,
                qty_completed=0,
                inbound_order_id=order.id,
                operator_id=operator_id,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            session.add(task)
            session.flush()

        session.commit()
        session.refresh(movement)
        session.refresh(task)
        session.refresh(order_line)
        return ReceiveResult(
            movement=movement,
            putaway_task=task,
            order_line=order_line,
        )
    except Exception:
        session.rollback()
        raise


def confirm_putaway(
    session: Session,
    *,
    task_id: int,
    target_location_code: str,
    operator_id: str,
    qty: Optional[int] = None,
) -> PutawayResult:
    try:
        with session.begin_nested():
            task = session.get(WarehouseTask, task_id)
            if task is None:
                raise EntityNotFoundError(f"WarehouseTask id={task_id} not found")
            if task.task_type != TaskType.PUTAWAY:
                raise InvalidStateTransitionError(
                    f"Task '{task.task_no}' has type {task.task_type.value}; expected PUTAWAY"
                )
            if task.status != TaskStatus.OPEN:
                raise InvalidStateTransitionError(
                    f"Task '{task.task_no}' is in status {task.status.value}; expected OPEN"
                )
            if task.from_location_id is None:
                raise WMSDomainError(f"Task '{task.task_no}' has no source location")

            remaining_task_qty = task.qty_expected - task.qty_completed
            move_qty = remaining_task_qty if qty is None else qty
            if move_qty <= 0 or move_qty > remaining_task_qty:
                raise WMSDomainError(
                    f"Invalid putaway qty={move_qty}; remaining task qty={remaining_task_qty}"
                )

            target_loc = session.exec(
                select(Location).where(Location.code == target_location_code)
            ).first()
            if target_loc is None or target_loc.id is None:
                raise EntityNotFoundError(
                    f"Target location code='{target_location_code}' not found"
                )
            if not target_loc.is_active:
                raise InvalidLocationTypeError(
                    f"Target location '{target_location_code}' is inactive"
                )
            if target_loc.location_type != LocationType.STORAGE:
                raise InvalidLocationTypeError(
                    f"Target location '{target_location_code}' has type "
                    f"{target_loc.location_type.value}; expected STORAGE"
                )

            item = session.get(Item, task.item_id)
            if item is None:
                raise EntityNotFoundError(f"Item id={task.item_id} not found")

            if not _check_bin_capacity(session, target_loc, item, move_qty):
                raise CapacityExceededError(
                    f"Target bin '{target_location_code}' lacks capacity for "
                    f"item '{item.sku}' qty={move_qty}"
                )

            movement = record_movement(
                session,
                movement_type=MovementType.PUTAWAY,
                item_id=task.item_id,
                qty=move_qty,
                lot_no=task.lot_no or "DEFAULT",
                from_location_id=task.from_location_id,
                to_location_id=target_loc.id,
                reference_doc=task.task_no,
                operator_id=operator_id,
                note=f"Putaway to {target_location_code}",
                commit=False,
            )

            task.to_location_id = target_loc.id
            task.qty_completed += move_qty
            task.operator_id = operator_id
            if task.qty_completed >= task.qty_expected:
                task.status = TaskStatus.COMPLETED
            task.updated_at = utc_now()
            session.add(task)
            session.flush()

        session.commit()
        session.refresh(movement)
        session.refresh(task)
        return PutawayResult(movement=movement, task=task)
    except Exception:
        session.rollback()
        raise
