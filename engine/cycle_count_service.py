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
from engine.inventory_service import adjust_stock
from engine.models import (
    CycleCountStatus,
    CycleCountTask,
    InventoryBalance,
    Item,
    Location,
    StockMovement,
    TaskStatus,
    TaskType,
    WarehouseTask,
    utc_now,
)


@dataclass(frozen=True)
class BlindCountTaskView:
    task_id: int
    count_no: str
    location_code: str
    item_id: int
    sku: str
    item_name: str
    barcode: str
    lot_no: str
    status: CycleCountStatus


@dataclass(frozen=True)
class CountSubmissionResult:
    task_id: int
    count_no: str
    location_code: str
    item_id: int
    sku: str
    lot_no: str
    status: CycleCountStatus
    counted_qty: int
    variance: int
    requires_approval: bool


@dataclass(frozen=True)
class CountApprovalResult:
    task: CycleCountTask
    adjustment_movement: Optional[StockMovement]


def _normalize_lot_no(lot_no: Optional[str]) -> str:
    cleaned = (lot_no or "DEFAULT").strip()
    return cleaned if cleaned else "DEFAULT"


def _to_blind_view(
    task: CycleCountTask,
    location: Location,
    item: Item,
) -> BlindCountTaskView:
    assert task.id is not None and item.id is not None
    return BlindCountTaskView(
        task_id=task.id,
        count_no=task.count_no,
        location_code=location.code,
        item_id=item.id,
        sku=item.sku,
        item_name=item.name,
        barcode=item.barcode,
        lot_no=task.lot_no,
        status=task.status,
    )


def _close_open_discrepancy_queue_tasks(
    session: Session,
    *,
    location_id: int,
    item_id: int,
    lot_no: str,
    operator_id: str,
) -> None:
    queued = session.exec(
        select(WarehouseTask).where(
            WarehouseTask.task_type == TaskType.CYCLE_COUNT,
            WarehouseTask.status == TaskStatus.OPEN,
            WarehouseTask.from_location_id == location_id,
            WarehouseTask.item_id == item_id,
            WarehouseTask.lot_no == lot_no,
        )
    ).all()
    for wt in queued:
        wt.status = TaskStatus.COMPLETED
        wt.qty_completed = wt.qty_expected
        wt.operator_id = operator_id
        wt.updated_at = utc_now()
        session.add(wt)


def create_count_task(
    session: Session,
    location_code: str,
    *,
    sku: Optional[str] = None,
    lot_no: Optional[str] = None,
) -> List[BlindCountTaskView]:
    location = session.exec(
        select(Location).where(Location.code == location_code)
    ).first()
    if location is None or location.id is None:
        raise EntityNotFoundError(f"Location code='{location_code}' not found")
    if not location.is_active:
        raise InvalidLocationTypeError(f"Location '{location_code}' is inactive")

    targets: List[tuple[Item, str, int]] = []
    if sku is not None:
        item = session.exec(select(Item).where(Item.sku == sku)).first()
        if item is None or item.id is None:
            raise EntityNotFoundError(f"Item sku='{sku}' not found")
        norm_lot = _normalize_lot_no(lot_no)
        bal = session.exec(
            select(InventoryBalance).where(
                InventoryBalance.location_id == location.id,
                InventoryBalance.item_id == item.id,
                InventoryBalance.lot_no == norm_lot,
            )
        ).first()
        sys_qty = bal.qty_on_hand if bal is not None else 0
        targets.append((item, norm_lot, sys_qty))
    else:
        balances = session.exec(
            select(InventoryBalance)
            .where(
                InventoryBalance.location_id == location.id,
                InventoryBalance.qty_on_hand > 0,
            )
            .order_by(InventoryBalance.item_id, InventoryBalance.lot_no)
        ).all()
        if not balances:
            raise EntityNotFoundError(
                f"No stocked inventory found at location '{location_code}' to count"
            )
        for bal in balances:
            item = session.get(Item, bal.item_id)
            if item is not None and item.id is not None:
                targets.append((item, bal.lot_no, bal.qty_on_hand))

    created: List[tuple[CycleCountTask, Item]] = []
    try:
        with session.begin_nested():
            for item, target_lot, sys_qty in targets:
                assert item.id is not None
                task = CycleCountTask(
                    count_no=f"CC-{location.code}-{uuid4().hex[:6].upper()}",
                    location_id=location.id,
                    item_id=item.id,
                    lot_no=target_lot,
                    status=CycleCountStatus.OPEN,
                    system_qty=sys_qty,
                    counted_qty=None,
                    variance=None,
                    created_at=utc_now(),
                    updated_at=utc_now(),
                )
                session.add(task)
                created.append((task, item))
            session.flush()
        session.commit()
        views: List[BlindCountTaskView] = []
        for task, item in created:
            session.refresh(task)
            views.append(_to_blind_view(task, location, item))
        return views
    except Exception:
        session.rollback()
        raise


def list_blind_open_tasks(session: Session) -> List[BlindCountTaskView]:
    tasks = session.exec(
        select(CycleCountTask)
        .where(CycleCountTask.status == CycleCountStatus.OPEN)
        .order_by(CycleCountTask.id)
    ).all()
    views: List[BlindCountTaskView] = []
    for task in tasks:
        loc = session.get(Location, task.location_id)
        item = session.get(Item, task.item_id)
        if loc is not None and item is not None:
            views.append(_to_blind_view(task, loc, item))
    return views


def list_pending_approval_tasks(session: Session) -> List[CycleCountTask]:
    return list(
        session.exec(
            select(CycleCountTask)
            .where(CycleCountTask.status == CycleCountStatus.PENDING_APPROVAL)
            .order_by(CycleCountTask.id)
        ).all()
    )


def submit_count(
    session: Session,
    *,
    task_id: int,
    counted_qty: int,
    operator_id: str,
    note: Optional[str] = None,
) -> CountSubmissionResult:
    if counted_qty < 0:
        raise WMSDomainError("counted_qty cannot be negative")
    cleaned_op = (operator_id or "").strip()
    if not cleaned_op:
        raise WMSDomainError("operator_id is required")

    try:
        with session.begin_nested():
            task = session.get(CycleCountTask, task_id)
            if task is None:
                raise EntityNotFoundError(f"CycleCountTask id={task_id} not found")
            if task.status != CycleCountStatus.OPEN:
                raise InvalidStateTransitionError(
                    f"CycleCountTask '{task.count_no}' is in status {task.status.value}; expected OPEN"
                )

            bal = session.exec(
                select(InventoryBalance).where(
                    InventoryBalance.location_id == task.location_id,
                    InventoryBalance.item_id == task.item_id,
                    InventoryBalance.lot_no == task.lot_no,
                )
            ).first()
            live_system_qty = bal.qty_on_hand if bal is not None else 0
            variance = counted_qty - live_system_qty

            task.system_qty = live_system_qty
            task.counted_qty = counted_qty
            task.variance = variance
            task.operator_id = cleaned_op
            if note is not None:
                task.note = note
            task.updated_at = utc_now()

            if variance == 0:
                task.status = CycleCountStatus.COMPLETED
                task.approved_at = utc_now()
                _close_open_discrepancy_queue_tasks(
                    session,
                    location_id=task.location_id,
                    item_id=task.item_id,
                    lot_no=task.lot_no,
                    operator_id=cleaned_op,
                )
            else:
                task.status = CycleCountStatus.PENDING_APPROVAL

            session.add(task)
            session.flush()

        session.commit()
        session.refresh(task)
        location = session.get(Location, task.location_id)
        item = session.get(Item, task.item_id)
        assert task.id is not None and location is not None and item is not None

        return CountSubmissionResult(
            task_id=task.id,
            count_no=task.count_no,
            location_code=location.code,
            item_id=task.item_id,
            sku=item.sku,
            lot_no=task.lot_no,
            status=task.status,
            counted_qty=counted_qty,
            variance=variance,
            requires_approval=task.status == CycleCountStatus.PENDING_APPROVAL,
        )
    except Exception:
        session.rollback()
        raise


def approve_count_variance(
    session: Session,
    *,
    task_id: int,
    supervisor_id: str,
    note: Optional[str] = None,
) -> CountApprovalResult:
    cleaned_sup = (supervisor_id or "").strip()
    if not cleaned_sup:
        raise WMSDomainError("supervisor_id is required")

    task = session.get(CycleCountTask, task_id)
    if task is None:
        raise EntityNotFoundError(f"CycleCountTask id={task_id} not found")
    if task.status != CycleCountStatus.PENDING_APPROVAL:
        raise InvalidStateTransitionError(
            f"CycleCountTask '{task.count_no}' is in status {task.status.value}; expected PENDING_APPROVAL"
        )
    if task.counted_qty is None:
        raise WMSDomainError(f"CycleCountTask '{task.count_no}' has no submitted counted_qty")

    location = session.get(Location, task.location_id)
    if location is None:
        raise EntityNotFoundError(f"Location id={task.location_id} not found")

    bal = session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == task.location_id,
            InventoryBalance.item_id == task.item_id,
            InventoryBalance.lot_no == task.lot_no,
        )
    ).first()
    live_system_qty = bal.qty_on_hand if bal is not None else 0
    delta_qty = task.counted_qty - live_system_qty

    adjustment_mv: Optional[StockMovement] = None
    if delta_qty != 0:
        adjustment_mv = adjust_stock(
            session,
            item_id=task.item_id,
            lot_no=task.lot_no,
            location_code=location.code,
            delta_qty=delta_qty,
            reason_code=f"CYCLE_COUNT:{task.count_no}",
            operator_id=cleaned_sup,
            note=note or f"Approved cycle count variance ({delta_qty:+d}) for {task.count_no}",
        )

    task = session.get(CycleCountTask, task_id)
    assert task is not None
    task.system_qty = live_system_qty
    task.variance = delta_qty
    task.status = CycleCountStatus.COMPLETED
    task.supervisor_id = cleaned_sup
    task.approved_at = utc_now()
    task.updated_at = utc_now()
    if note is not None:
        task.note = note
    session.add(task)

    _close_open_discrepancy_queue_tasks(
        session,
        location_id=task.location_id,
        item_id=task.item_id,
        lot_no=task.lot_no,
        operator_id=cleaned_sup,
    )
    session.commit()
    session.refresh(task)
    if adjustment_mv is not None:
        session.refresh(adjustment_mv)

    return CountApprovalResult(task=task, adjustment_movement=adjustment_mv)
