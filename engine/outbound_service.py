from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional
from uuid import uuid4

from sqlmodel import Session, select

from engine.exceptions import (
    EntityNotFoundError,
    InvalidLocationTypeError,
    InvalidStateTransitionError,
    WMSDomainError,
)
from engine.inventory_service import record_movement
from engine.models import (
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

CLOSED_PICK_STATUSES = (TaskStatus.COMPLETED, TaskStatus.SHORT_PICKED)


@dataclass(frozen=True)
class PickResult:
    task: WarehouseTask
    order: OutboundOrder
    pick_movement: Optional[StockMovement]
    deallocate_movement: Optional[StockMovement]
    discrepancy_task: Optional[WarehouseTask]


@dataclass(frozen=True)
class DispatchResult:
    order: OutboundOrder
    movements: List[StockMovement]
    total_dispatched_qty: int


def get_optimized_pick_list(
    session: Session,
    outbound_order_id: int,
) -> List[WarehouseTask]:
    order = session.get(OutboundOrder, outbound_order_id)
    if order is None:
        raise EntityNotFoundError(f"OutboundOrder id={outbound_order_id} not found")

    stmt = (
        select(WarehouseTask)
        .join(Location, WarehouseTask.from_location_id == Location.id)
        .where(
            WarehouseTask.outbound_order_id == outbound_order_id,
            WarehouseTask.task_type == TaskType.PICK,
        )
        .order_by(
            Location.zone,
            Location.aisle,
            Location.rack,
            Location.level,
            Location.bin,
            Location.code,
            WarehouseTask.id,
        )
    )
    return list(session.exec(stmt).all())


def _resolve_staging_location(
    session: Session,
    *,
    task: WarehouseTask,
    staging_location_code: Optional[str],
) -> Location:
    loc: Optional[Location]
    if staging_location_code is not None:
        loc = session.exec(
            select(Location).where(Location.code == staging_location_code)
        ).first()
        if loc is None:
            raise EntityNotFoundError(f"Staging location code='{staging_location_code}' not found")
    elif task.to_location_id is not None:
        loc = session.get(Location, task.to_location_id)
        if loc is None:
            raise EntityNotFoundError(f"Staging location id={task.to_location_id} not found")
    else:
        loc = session.exec(
            select(Location)
            .where(
                Location.location_type == LocationType.STAGING,
                Location.is_active == True,  # noqa: E712
            )
            .order_by(Location.code)
        ).first()
        if loc is None:
            raise EntityNotFoundError("No active STAGING location available")

    if not loc.is_active:
        raise InvalidLocationTypeError(f"Staging location '{loc.code}' is inactive")
    if loc.location_type != LocationType.STAGING:
        raise InvalidLocationTypeError(
            f"Location '{loc.code}' has type {loc.location_type.value}; expected STAGING"
        )
    return loc


def confirm_pick(
    session: Session,
    *,
    task_id: int,
    picked_qty: int,
    operator_id: str,
    staging_location_code: Optional[str] = None,
    note: Optional[str] = None,
    commit: bool = True,
) -> PickResult:
    try:
        with session.begin_nested():
            task = session.get(WarehouseTask, task_id)
            if task is None:
                raise EntityNotFoundError(f"WarehouseTask id={task_id} not found")
            if task.task_type != TaskType.PICK:
                raise InvalidStateTransitionError(
                    f"Task '{task.task_no}' has type {task.task_type.value}; expected PICK"
                )
            if task.status != TaskStatus.OPEN:
                raise InvalidStateTransitionError(
                    f"Task '{task.task_no}' is in status {task.status.value}; expected OPEN"
                )
            if task.outbound_order_id is None:
                raise WMSDomainError(f"Pick task '{task.task_no}' is not linked to an outbound order")
            if task.from_location_id is None:
                raise WMSDomainError(f"Pick task '{task.task_no}' has no source location")

            order = session.get(OutboundOrder, task.outbound_order_id)
            if order is None:
                raise EntityNotFoundError(f"OutboundOrder id={task.outbound_order_id} not found")
            if order.status != OrderStatus.ALLOCATED:
                raise InvalidStateTransitionError(
                    f"OutboundOrder '{order.order_no}' is in status {order.status.value}; expected ALLOCATED"
                )

            if picked_qty < 0 or picked_qty > task.qty_expected:
                raise WMSDomainError(
                    f"picked_qty={picked_qty} must be between 0 and target_qty={task.qty_expected}"
                )

            staging_loc = _resolve_staging_location(
                session,
                task=task,
                staging_location_code=staging_location_code,
            )
            assert staging_loc.id is not None

            short_qty = task.qty_expected - picked_qty
            lot_no = task.lot_no or "DEFAULT"
            pick_movement: Optional[StockMovement] = None
            deallocate_movement: Optional[StockMovement] = None
            discrepancy_task: Optional[WarehouseTask] = None

            if picked_qty > 0:
                pick_movement = record_movement(
                    session,
                    movement_type=MovementType.PICK,
                    item_id=task.item_id,
                    qty=picked_qty,
                    lot_no=lot_no,
                    from_location_id=task.from_location_id,
                    to_location_id=staging_loc.id,
                    reference_doc=order.order_no,
                    operator_id=operator_id,
                    note=note or f"Pick {task.task_no} to {staging_loc.code}",
                    commit=False,
                )

            if short_qty > 0:
                deallocate_movement = record_movement(
                    session,
                    movement_type=MovementType.DEALLOCATE,
                    item_id=task.item_id,
                    qty=short_qty,
                    lot_no=lot_no,
                    from_location_id=task.from_location_id,
                    to_location_id=None,
                    reference_doc=order.order_no,
                    operator_id=operator_id,
                    note=f"Short-pick release ({picked_qty}/{task.qty_expected}) on {task.task_no}",
                    commit=False,
                )
                discrepancy_task = WarehouseTask(
                    task_no=f"CC-SP-{task.id}-{uuid4().hex[:8].upper()}",
                    task_type=TaskType.CYCLE_COUNT,
                    status=TaskStatus.OPEN,
                    item_id=task.item_id,
                    lot_no=lot_no,
                    from_location_id=task.from_location_id,
                    to_location_id=None,
                    qty_expected=short_qty,
                    qty_completed=0,
                    outbound_order_id=order.id,
                    operator_id=operator_id,
                    created_at=utc_now(),
                    updated_at=utc_now(),
                )
                session.add(discrepancy_task)
                task.status = TaskStatus.SHORT_PICKED
            else:
                task.status = TaskStatus.COMPLETED

            task.to_location_id = staging_loc.id
            task.qty_completed = picked_qty
            task.operator_id = operator_id
            task.updated_at = utc_now()
            session.add(task)

            order_line = session.exec(
                select(OutboundOrderLine).where(
                    OutboundOrderLine.outbound_order_id == order.id,
                    OutboundOrderLine.item_id == task.item_id,
                )
            ).first()
            if order_line is not None:
                if short_qty > 0:
                    order_line.qty_allocated -= short_qty
                order_line.qty_picked += picked_qty
                session.add(order_line)

            session.flush()

            all_pick_tasks = session.exec(
                select(WarehouseTask).where(
                    WarehouseTask.outbound_order_id == order.id,
                    WarehouseTask.task_type == TaskType.PICK,
                )
            ).all()
            if all_pick_tasks and all(t.status in CLOSED_PICK_STATUSES for t in all_pick_tasks):
                order.status = OrderStatus.PICKED
                order.updated_at = utc_now()
                session.add(order)

            session.flush()

        if commit:
            session.commit()
            session.refresh(task)
            session.refresh(order)
            if pick_movement is not None:
                session.refresh(pick_movement)
            if deallocate_movement is not None:
                session.refresh(deallocate_movement)
            if discrepancy_task is not None:
                session.refresh(discrepancy_task)

        return PickResult(
            task=task,
            order=order,
            pick_movement=pick_movement,
            deallocate_movement=deallocate_movement,
            discrepancy_task=discrepancy_task,
        )
    except Exception:
        if commit:
            session.rollback()
        raise



def dispatch_order(
    session: Session,
    *,
    outbound_order_id: int,
    operator_id: str,
    note: Optional[str] = None,
) -> DispatchResult:
    try:
        with session.begin_nested():
            order = session.get(OutboundOrder, outbound_order_id)
            if order is None:
                raise EntityNotFoundError(f"OutboundOrder id={outbound_order_id} not found")
            if order.status != OrderStatus.PICKED:
                raise InvalidStateTransitionError(
                    f"OutboundOrder '{order.order_no}' cannot be dispatched from status "
                    f"{order.status.value}; expected PICKED"
                )

            pick_tasks = session.exec(
                select(WarehouseTask)
                .where(
                    WarehouseTask.outbound_order_id == order.id,
                    WarehouseTask.task_type == TaskType.PICK,
                )
                .order_by(WarehouseTask.id)
            ).all()
            if not pick_tasks or any(t.status not in CLOSED_PICK_STATUSES for t in pick_tasks):
                raise InvalidStateTransitionError(
                    f"OutboundOrder '{order.order_no}' still has uncompleted pick tasks"
                )

            movements: List[StockMovement] = []
            total_dispatched = 0
            for task in pick_tasks:
                if task.qty_completed <= 0:
                    continue
                if task.to_location_id is None:
                    raise WMSDomainError(f"Completed pick task '{task.task_no}' has no staging location")
                staging_loc = session.get(Location, task.to_location_id)
                if staging_loc is None or staging_loc.location_type != LocationType.STAGING:
                    raise InvalidLocationTypeError(
                        f"Dispatch source for task '{task.task_no}' must be a STAGING location"
                    )

                mv = record_movement(
                    session,
                    movement_type=MovementType.DISPATCH,
                    item_id=task.item_id,
                    qty=task.qty_completed,
                    lot_no=task.lot_no or "DEFAULT",
                    from_location_id=staging_loc.id,
                    to_location_id=None,
                    reference_doc=order.order_no,
                    operator_id=operator_id,
                    note=note or f"Dispatch {order.order_no} ({task.task_no})",
                    commit=False,
                )
                movements.append(mv)
                total_dispatched += task.qty_completed

            order.status = OrderStatus.DISPATCHED
            order.updated_at = utc_now()
            session.add(order)
            session.flush()

        session.commit()
        session.refresh(order)
        for mv in movements:
            session.refresh(mv)

        return DispatchResult(
            order=order,
            movements=movements,
            total_dispatched_qty=total_dispatched,
        )
    except Exception:
        session.rollback()
        raise
