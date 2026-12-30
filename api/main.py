from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime
from typing import Generator, List, Optional

from fastapi import Depends, FastAPI, Query, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from engine.allocation_service import allocate_order, create_outbound_order
from engine.cycle_count_service import (
    approve_count_variance,
    create_count_task,
    list_blind_open_tasks,
    list_pending_approval_tasks,
    submit_count,
)
from engine.database import get_engine, get_session, init_db
from engine.exceptions import (
    CapacityExceededError,
    EntityNotFoundError,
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
from engine.inventory_service import adjust_stock, reconcile_ledger, transfer_stock
from engine.kpi_service import calculate_kpi_summary
from engine.label_service import generate_carton_label_pdf, generate_location_label_pdf
from engine.master_data_service import (
    create_item,
    create_location,
    generate_storage_bins,
)
from engine.models import (
    CycleCountStatus,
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
    WcsMission,
    WcsMissionStatus,
    WcsMissionType,
)
from engine.outbound_service import confirm_pick, dispatch_order, get_optimized_pick_list
from engine.seed import seed_data
from engine.wcs_service import (
    DEFAULT_CRANE_VX,
    DEFAULT_CRANE_VY,
    DEFAULT_FORK_CYCLE_SEC,
    complete_mission,
    enqueue_mission_from_task,
    get_3d_warehouse_snapshot,
    get_next_mission,
    list_missions,
    report_mission_fault,
    retry_faulted_mission,
    start_mission,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(get_engine())
    yield


app = FastAPI(
    title="WMS Core System API",
    version="1.2.0",
    lifespan=lifespan,
)


def get_db_session() -> Generator[Session, None, None]:
    yield from get_session()


@app.exception_handler(EntityNotFoundError)
async def _handle_not_found(_request, exc: EntityNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})


@app.exception_handler(InvalidLocationTypeError)
async def _handle_invalid_location(_request, exc: InvalidLocationTypeError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})


@app.exception_handler(InsufficientStockError)
async def _handle_insufficient_stock(_request, exc: InsufficientStockError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})


@app.exception_handler(CapacityExceededError)
async def _handle_capacity_exceeded(_request, exc: CapacityExceededError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})


@app.exception_handler(InvalidStateTransitionError)
async def _handle_invalid_state(_request, exc: InvalidStateTransitionError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc)})


@app.exception_handler(WMSDomainError)
async def _handle_domain_error(_request, exc: WMSDomainError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})


@app.exception_handler(IntegrityError)
async def _handle_integrity_error(_request, exc: IntegrityError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content={"detail": str(exc.orig)})


class InboundLineRequest(BaseModel):
    sku: str
    qty_expected: int = Field(gt=0)
    lot_no: Optional[str] = None
    expiry_date: Optional[date] = None


class CreateInboundOrderRequest(BaseModel):
    order_no: str
    supplier_name: str
    lines: List[InboundLineRequest]
    expected_date: Optional[date] = None
    note: Optional[str] = None
    status: OrderStatus = OrderStatus.OPEN


class ReceiveGoodsRequest(BaseModel):
    order_id: int
    sku: str
    qty: int = Field(gt=0)
    lot_no: str = "DEFAULT"
    expiry_date: Optional[date] = None
    receiving_location_code: str
    operator_id: str
    note: Optional[str] = None


class ConfirmPutawayRequest(BaseModel):
    task_id: int
    target_location_code: str
    operator_id: str
    qty: Optional[int] = None


class TransferStockRequest(BaseModel):
    item_id: int
    lot_no: str = "DEFAULT"
    from_loc: str
    to_loc: str
    qty: int = Field(gt=0)
    operator_id: str
    note: Optional[str] = None


class AdjustStockRequest(BaseModel):
    item_id: int
    lot_no: str = "DEFAULT"
    location_code: str
    delta_qty: int
    reason_code: str
    operator_id: str
    expiry_date: Optional[date] = None
    note: Optional[str] = None


class OutboundLineRequest(BaseModel):
    sku: str
    qty_ordered: int = Field(gt=0)


class CreateOutboundOrderRequest(BaseModel):
    order_no: str
    customer_name: str
    lines: List[OutboundLineRequest]
    priority: int = 0
    note: Optional[str] = None
    status: OrderStatus = OrderStatus.OPEN


class AllocateOrderRequest(BaseModel):
    operator_id: str
    as_of_date: Optional[date] = None


class ConfirmPickRequest(BaseModel):
    task_id: int
    picked_qty: int = Field(ge=0)
    operator_id: str
    staging_location_code: Optional[str] = None
    note: Optional[str] = None


class DispatchOrderRequest(BaseModel):
    operator_id: str
    note: Optional[str] = None


class CreateCycleCountRequest(BaseModel):
    location_code: str
    sku: Optional[str] = None
    lot_no: Optional[str] = None


class BlindCountTaskResponse(BaseModel):
    task_id: int
    count_no: str
    location_code: str
    item_id: int
    sku: str
    item_name: str
    barcode: str
    lot_no: str
    status: CycleCountStatus


class SubmitCountRequest(BaseModel):
    counted_qty: int = Field(ge=0)
    operator_id: str
    note: Optional[str] = None


class ApproveCountRequest(BaseModel):
    supervisor_id: str
    note: Optional[str] = None


class PendingApprovalResponse(BaseModel):
    task_id: int
    count_no: str
    location_code: str
    item_id: int
    sku: str
    lot_no: str
    status: CycleCountStatus
    system_qty: int
    counted_qty: Optional[int]
    variance: Optional[int]
    operator_id: Optional[str]
    created_at: datetime


class CreateItemRequest(BaseModel):
    sku: str
    name: str
    barcode: str
    uom: str = "EA"
    unit_weight_kg: float
    unit_volume_m3: float
    shelf_life_days: Optional[int] = None


class CreateLocationRequest(BaseModel):
    code: str
    zone: str
    aisle: str
    rack: str
    level: str
    bin: str
    location_type: LocationType
    max_weight_kg: float
    max_volume_m3: float
    is_active: bool = True


class GenerateBinsRequest(BaseModel):
    zone: str
    aisle: str
    rack_count: int = Field(gt=0)
    level_count: int = Field(gt=0)
    bin_per_level: int = Field(gt=0)
    max_weight_kg: float
    max_volume_m3: float


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/seed", status_code=status.HTTP_200_OK)
def run_seed(session: Session = Depends(get_db_session)) -> dict:
    return seed_data(session)


@app.get("/items")
@app.get("/api/items")
def list_items(session: Session = Depends(get_db_session)) -> List[dict]:
    items = session.exec(select(Item).order_by(Item.sku)).all()
    return [item.model_dump() for item in items]


@app.post("/api/items", status_code=status.HTTP_201_CREATED)
def api_create_item(
    payload: CreateItemRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    item = create_item(
        session,
        sku=payload.sku,
        name=payload.name,
        barcode=payload.barcode,
        uom=payload.uom,
        unit_weight_kg=payload.unit_weight_kg,
        unit_volume_m3=payload.unit_volume_m3,
        shelf_life_days=payload.shelf_life_days,
    )
    return item.model_dump()


@app.get("/items/by-barcode/{barcode}")
def get_item_by_barcode(barcode: str, session: Session = Depends(get_db_session)) -> dict:
    item = session.exec(select(Item).where(Item.barcode == barcode)).first()
    if item is None:
        raise EntityNotFoundError(f"Item barcode='{barcode}' not found")
    return item.model_dump()


@app.get("/locations")
@app.get("/api/locations")
def list_locations(
    location_type: Optional[LocationType] = None,
    active_only: bool = True,
    session: Session = Depends(get_db_session),
) -> List[dict]:
    stmt = select(Location).order_by(Location.code)
    if location_type is not None:
        stmt = stmt.where(Location.location_type == location_type)
    if active_only:
        stmt = stmt.where(Location.is_active == True)  # noqa: E712
    return [loc.model_dump() for loc in session.exec(stmt).all()]


@app.post("/api/locations", status_code=status.HTTP_201_CREATED)
def api_create_location(
    payload: CreateLocationRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    loc = create_location(
        session,
        code=payload.code,
        zone=payload.zone,
        aisle=payload.aisle,
        rack=payload.rack,
        level=payload.level,
        bin=payload.bin,
        location_type=payload.location_type,
        max_weight_kg=payload.max_weight_kg,
        max_volume_m3=payload.max_volume_m3,
        is_active=payload.is_active,
    )
    return loc.model_dump()


@app.post("/api/locations/generate-bins", status_code=status.HTTP_201_CREATED)
def api_generate_storage_bins(
    payload: GenerateBinsRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = generate_storage_bins(
        session,
        zone=payload.zone,
        aisle=payload.aisle,
        rack_count=payload.rack_count,
        level_count=payload.level_count,
        bin_per_level=payload.bin_per_level,
        max_weight_kg=payload.max_weight_kg,
        max_volume_m3=payload.max_volume_m3,
    )
    return {
        "created_count": res.created_count,
        "skipped_count": res.skipped_count,
        "created_locations": [loc.model_dump() for loc in res.created_locations],
        "skipped_codes": res.skipped_codes,
    }


@app.post("/inbound/orders", status_code=status.HTTP_201_CREATED)
def api_create_inbound_order(
    payload: CreateInboundOrderRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    order = create_inbound_order(
        session,
        order_no=payload.order_no,
        supplier_name=payload.supplier_name,
        lines=[line.model_dump() for line in payload.lines],
        expected_date=payload.expected_date,
        note=payload.note,
        status=payload.status,
    )
    lines = session.exec(
        select(InboundOrderLine).where(InboundOrderLine.inbound_order_id == order.id)
    ).all()
    return {
        **order.model_dump(),
        "lines": [line.model_dump() for line in lines],
    }


@app.get("/inbound/orders")
def api_list_inbound_orders(session: Session = Depends(get_db_session)) -> List[dict]:
    orders = session.exec(select(InboundOrder).order_by(InboundOrder.id.desc())).all()
    item_map = {item.id: item for item in session.exec(select(Item)).all()}
    result = []
    for order in orders:
        lines = session.exec(
            select(InboundOrderLine).where(InboundOrderLine.inbound_order_id == order.id)
        ).all()
        result.append(
            {
                **order.model_dump(),
                "lines": [
                    {
                        **line.model_dump(),
                        "sku": item_map[line.item_id].sku if line.item_id in item_map else "",
                    }
                    for line in lines
                ],
            }
        )
    return result


@app.post("/inbound/receive", status_code=status.HTTP_201_CREATED)
def api_receive_goods(
    payload: ReceiveGoodsRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = receive_goods(
        session,
        order_id=payload.order_id,
        sku=payload.sku,
        qty=payload.qty,
        lot_no=payload.lot_no,
        expiry_date=payload.expiry_date,
        receiving_location_code=payload.receiving_location_code,
        operator_id=payload.operator_id,
        note=payload.note,
    )
    suggested_code: Optional[str] = None
    if res.putaway_task.to_location_id is not None:
        loc = session.get(Location, res.putaway_task.to_location_id)
        if loc is not None:
            suggested_code = loc.code
    return {
        "movement": res.movement.model_dump(),
        "putaway_task": {
            **res.putaway_task.model_dump(),
            "suggested_location_code": suggested_code,
        },
        "order_line": res.order_line.model_dump(),
    }


@app.get("/inbound/putaway/suggest")
def api_suggest_putaway_bin(
    item_id: int = Query(..., gt=0),
    qty: int = Query(..., gt=0),
    session: Session = Depends(get_db_session),
) -> dict:
    bin_loc = suggest_putaway_bin(session, item_id, qty)
    return bin_loc.model_dump()


@app.get("/inbound/putaway/tasks")
def api_list_putaway_tasks(
    status_filter: Optional[TaskStatus] = None,
    session: Session = Depends(get_db_session),
) -> List[dict]:
    stmt = (
        select(WarehouseTask)
        .where(WarehouseTask.task_type == TaskType.PUTAWAY)
        .order_by(WarehouseTask.id.desc())
    )
    if status_filter is not None:
        stmt = stmt.where(WarehouseTask.status == status_filter)
    tasks = session.exec(stmt).all()
    item_map = {item.id: item for item in session.exec(select(Item)).all()}
    loc_map = {loc.id: loc for loc in session.exec(select(Location)).all()}
    return [
        {
            **task.model_dump(),
            "sku": item_map[task.item_id].sku if task.item_id in item_map else "",
            "from_location_code": loc_map[task.from_location_id].code
            if task.from_location_id in loc_map
            else None,
            "to_location_code": loc_map[task.to_location_id].code
            if task.to_location_id in loc_map
            else None,
        }
        for task in tasks
    ]


@app.post("/inbound/putaway/confirm", status_code=status.HTTP_200_OK)
def api_confirm_putaway(
    payload: ConfirmPutawayRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = confirm_putaway(
        session,
        task_id=payload.task_id,
        target_location_code=payload.target_location_code,
        operator_id=payload.operator_id,
        qty=payload.qty,
    )
    return {
        "movement": res.movement.model_dump(),
        "task": res.task.model_dump(),
    }


@app.get("/inventory/balances")
def api_list_balances(
    sku: Optional[str] = None,
    location_code: Optional[str] = None,
    lot_no: Optional[str] = None,
    include_zero: bool = False,
    session: Session = Depends(get_db_session),
) -> List[dict]:
    stmt = (
        select(InventoryBalance, Item, Location)
        .join(Item, InventoryBalance.item_id == Item.id)
        .join(Location, InventoryBalance.location_id == Location.id)
        .order_by(Location.code, Item.sku, InventoryBalance.lot_no)
    )
    if not include_zero:
        stmt = stmt.where(InventoryBalance.qty_on_hand > 0)
    if sku:
        stmt = stmt.where(Item.sku == sku)
    if location_code:
        stmt = stmt.where(Location.code == location_code)
    if lot_no:
        stmt = stmt.where(InventoryBalance.lot_no == lot_no)

    return [
        {
            "id": bal.id,
            "item_id": bal.item_id,
            "sku": item.sku,
            "item_name": item.name,
            "barcode": item.barcode,
            "location_id": bal.location_id,
            "location_code": loc.code,
            "location_type": loc.location_type.value,
            "lot_no": bal.lot_no,
            "expiry_date": bal.expiry_date.isoformat() if bal.expiry_date else None,
            "qty_on_hand": bal.qty_on_hand,
            "qty_allocated": bal.qty_allocated,
            "available_qty": bal.available_qty,
            "updated_at": bal.updated_at.isoformat(),
        }
        for bal, item, loc in session.exec(stmt).all()
    ]


@app.get("/inventory/movements")
def api_list_movements(
    sku: Optional[str] = None,
    movement_type: Optional[MovementType] = None,
    limit: int = Query(default=200, ge=1, le=1000),
    session: Session = Depends(get_db_session),
) -> List[dict]:
    stmt = (
        select(StockMovement, Item)
        .join(Item, StockMovement.item_id == Item.id)
        .order_by(StockMovement.id.desc())
        .limit(limit)
    )
    if sku:
        stmt = stmt.where(Item.sku == sku)
    if movement_type is not None:
        stmt = stmt.where(StockMovement.movement_type == movement_type)

    loc_map = {loc.id: loc.code for loc in session.exec(select(Location)).all()}
    return [
        {
            "id": mv.id,
            "movement_type": mv.movement_type.value,
            "item_id": mv.item_id,
            "sku": item.sku,
            "lot_no": mv.lot_no,
            "from_location_code": loc_map.get(mv.from_location_id)
            if mv.from_location_id is not None
            else None,
            "to_location_code": loc_map.get(mv.to_location_id)
            if mv.to_location_id is not None
            else None,
            "qty": mv.qty,
            "reference_doc": mv.reference_doc,
            "operator_id": mv.operator_id,
            "note": mv.note,
            "created_at": mv.created_at.isoformat(),
        }
        for mv, item in session.exec(stmt).all()
    ]


@app.post("/inventory/transfer", status_code=status.HTTP_201_CREATED)
def api_transfer_stock(
    payload: TransferStockRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    mv = transfer_stock(
        session,
        item_id=payload.item_id,
        lot_no=payload.lot_no,
        from_loc=payload.from_loc,
        to_loc=payload.to_loc,
        qty=payload.qty,
        operator_id=payload.operator_id,
        note=payload.note,
    )
    return mv.model_dump()


@app.post("/inventory/adjust", status_code=status.HTTP_201_CREATED)
def api_adjust_stock(
    payload: AdjustStockRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    mv = adjust_stock(
        session,
        item_id=payload.item_id,
        lot_no=payload.lot_no,
        location_code=payload.location_code,
        delta_qty=payload.delta_qty,
        reason_code=payload.reason_code,
        operator_id=payload.operator_id,
        expiry_date=payload.expiry_date,
        note=payload.note,
    )
    return mv.model_dump()


@app.get("/inventory/reconcile")
def api_reconcile_ledger(
    item_id: Optional[int] = None,
    session: Session = Depends(get_db_session),
) -> dict:
    report = reconcile_ledger(session, item_id=item_id)
    return {
        "is_balanced": report.is_balanced,
        "checked_keys": report.checked_keys,
        "discrepancies": [
            {
                **asdict(d),
                "diff": d.diff,
            }
            for d in report.discrepancies
        ],
    }


@app.post("/outbound/orders", status_code=status.HTTP_201_CREATED)
def api_create_outbound_order(
    payload: CreateOutboundOrderRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    order = create_outbound_order(
        session,
        order_no=payload.order_no,
        customer_name=payload.customer_name,
        lines=[line.model_dump() for line in payload.lines],
        priority=payload.priority,
        note=payload.note,
        status=payload.status,
    )
    lines = session.exec(
        select(OutboundOrderLine).where(OutboundOrderLine.outbound_order_id == order.id)
    ).all()
    return {
        **order.model_dump(),
        "lines": [line.model_dump() for line in lines],
    }


@app.get("/outbound/orders")
def api_list_outbound_orders(session: Session = Depends(get_db_session)) -> List[dict]:
    orders = session.exec(select(OutboundOrder).order_by(OutboundOrder.id.desc())).all()
    item_map = {item.id: item for item in session.exec(select(Item)).all()}
    result = []
    for order in orders:
        lines = session.exec(
            select(OutboundOrderLine).where(OutboundOrderLine.outbound_order_id == order.id)
        ).all()
        result.append(
            {
                **order.model_dump(),
                "lines": [
                    {
                        **line.model_dump(),
                        "sku": item_map[line.item_id].sku if line.item_id in item_map else "",
                    }
                    for line in lines
                ],
            }
        )
    return result


@app.post("/outbound/orders/{order_id}/allocate", status_code=status.HTTP_200_OK)
def api_allocate_order(
    order_id: int,
    payload: AllocateOrderRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = allocate_order(
        session,
        order_id,
        payload.operator_id,
        as_of_date=payload.as_of_date,
    )
    return {
        "order": res.order.model_dump(),
        "status": res.status.value,
        "pick_tasks": [t.model_dump() for t in res.pick_tasks],
        "movements": [m.model_dump() for m in res.movements],
        "shortfall_skus": res.shortfall_skus,
    }


@app.get("/outbound/orders/{order_id}/pick-list")
def api_get_pick_list(
    order_id: int,
    session: Session = Depends(get_db_session),
) -> List[dict]:
    tasks = get_optimized_pick_list(session, order_id)
    item_map = {item.id: item for item in session.exec(select(Item)).all()}
    loc_map = {loc.id: loc for loc in session.exec(select(Location)).all()}
    return [
        {
            **t.model_dump(),
            "sku": item_map[t.item_id].sku if t.item_id in item_map else "",
            "item_name": item_map[t.item_id].name if t.item_id in item_map else "",
            "barcode": item_map[t.item_id].barcode if t.item_id in item_map else "",
            "from_location_code": loc_map[t.from_location_id].code
            if t.from_location_id in loc_map
            else None,
            "to_location_code": loc_map[t.to_location_id].code
            if t.to_location_id in loc_map
            else None,
        }
        for t in tasks
    ]


@app.post("/outbound/pick/confirm", status_code=status.HTTP_200_OK)
def api_confirm_pick(
    payload: ConfirmPickRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = confirm_pick(
        session,
        task_id=payload.task_id,
        picked_qty=payload.picked_qty,
        operator_id=payload.operator_id,
        staging_location_code=payload.staging_location_code,
        note=payload.note,
    )
    return {
        "task": res.task.model_dump(),
        "order": res.order.model_dump(),
        "pick_movement": res.pick_movement.model_dump() if res.pick_movement else None,
        "deallocate_movement": res.deallocate_movement.model_dump()
        if res.deallocate_movement
        else None,
        "discrepancy_task": res.discrepancy_task.model_dump() if res.discrepancy_task else None,
    }


@app.post("/outbound/orders/{order_id}/dispatch", status_code=status.HTTP_200_OK)
def api_dispatch_order(
    order_id: int,
    payload: DispatchOrderRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = dispatch_order(
        session,
        outbound_order_id=order_id,
        operator_id=payload.operator_id,
        note=payload.note,
    )
    return {
        "order": res.order.model_dump(),
        "total_dispatched_qty": res.total_dispatched_qty,
        "movements": [m.model_dump() for m in res.movements],
    }


@app.post(
    "/cycle-counts/tasks",
    response_model=List[BlindCountTaskResponse],
    status_code=status.HTTP_201_CREATED,
)
def api_create_cycle_count_task(
    payload: CreateCycleCountRequest,
    session: Session = Depends(get_db_session),
) -> List[BlindCountTaskResponse]:
    views = create_count_task(
        session,
        payload.location_code,
        sku=payload.sku,
        lot_no=payload.lot_no,
    )
    return [BlindCountTaskResponse(**asdict(v)) for v in views]


@app.get("/cycle-counts/tasks/open", response_model=List[BlindCountTaskResponse])
def api_list_open_blind_count_tasks(
    session: Session = Depends(get_db_session),
) -> List[BlindCountTaskResponse]:
    views = list_blind_open_tasks(session)
    return [BlindCountTaskResponse(**asdict(v)) for v in views]


@app.get("/cycle-counts/tasks/pending-approval", response_model=List[PendingApprovalResponse])
def api_list_pending_approvals(
    session: Session = Depends(get_db_session),
) -> List[PendingApprovalResponse]:
    tasks = list_pending_approval_tasks(session)
    item_map = {item.id: item for item in session.exec(select(Item)).all()}
    loc_map = {loc.id: loc for loc in session.exec(select(Location)).all()}
    return [
        PendingApprovalResponse(
            task_id=t.id,
            count_no=t.count_no,
            location_code=loc_map[t.location_id].code if t.location_id in loc_map else "",
            item_id=t.item_id,
            sku=item_map[t.item_id].sku if t.item_id in item_map else "",
            lot_no=t.lot_no,
            status=t.status,
            system_qty=t.system_qty,
            counted_qty=t.counted_qty,
            variance=t.variance,
            operator_id=t.operator_id,
            created_at=t.created_at,
        )
        for t in tasks
        if t.id is not None
    ]


@app.post("/cycle-counts/tasks/{task_id}/submit", status_code=status.HTTP_200_OK)
def api_submit_cycle_count(
    task_id: int,
    payload: SubmitCountRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = submit_count(
        session,
        task_id=task_id,
        counted_qty=payload.counted_qty,
        operator_id=payload.operator_id,
        note=payload.note,
    )
    return asdict(res)


@app.post("/cycle-counts/tasks/{task_id}/approve", status_code=status.HTTP_200_OK)
def api_approve_cycle_count(
    task_id: int,
    payload: ApproveCountRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    res = approve_count_variance(
        session,
        task_id=task_id,
        supervisor_id=payload.supervisor_id,
        note=payload.note,
    )
    return {
        "task": res.task.model_dump(),
        "adjustment_movement": res.adjustment_movement.model_dump()
        if res.adjustment_movement
        else None,
    }


@app.get("/kpi/summary")
def api_kpi_summary(
    expiry_window_days: int = Query(default=30, ge=1, le=365),
    as_of_date: Optional[date] = None,
    session: Session = Depends(get_db_session),
) -> dict:
    summary = calculate_kpi_summary(
        session,
        as_of_date=as_of_date,
        expiry_window_days=expiry_window_days,
    )
    return asdict(summary)


@app.get("/api/labels/carton")
def api_carton_label_pdf(
    sku: str = Query(..., min_length=1),
    lot_no: str = Query(default="DEFAULT"),
    location_code: str = Query(default="-"),
    qty_text: str = Query(default="1 EA"),
    mfg_date: Optional[str] = Query(default=None),
    exp_date: Optional[str] = Query(default=None),
    item_name: Optional[str] = Query(default=None),
    session: Session = Depends(get_db_session),
) -> Response:
    resolved_name = (item_name or "").strip()
    if not resolved_name:
        item = session.exec(select(Item).where(Item.sku == sku)).first()
        resolved_name = item.name if item is not None else sku

    pdf_bytes = generate_carton_label_pdf(
        item_name=resolved_name,
        sku=sku,
        lot_no=lot_no,
        location_code=location_code,
        qty_text=qty_text,
        mfg_date=mfg_date,
        exp_date=exp_date,
    )
    safe_name = f"carton_{sku}_{lot_no}.pdf".replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@app.get("/api/labels/locations")
def api_location_labels_pdf(
    location_codes: Optional[List[str]] = Query(default=None),
    session: Session = Depends(get_db_session),
) -> Response:
    parsed_codes: List[str] = []
    if location_codes:
        for entry in location_codes:
            for token in entry.split(","):
                cleaned = token.strip()
                if cleaned:
                    parsed_codes.append(cleaned)
    else:
        storage_locs = session.exec(
            select(Location)
            .where(
                Location.location_type == LocationType.STORAGE,
                Location.is_active == True,  # noqa: E712
            )
            .order_by(Location.code)
        ).all()
        parsed_codes = [loc.code for loc in storage_locs]

    pdf_bytes = generate_location_label_pdf(parsed_codes)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="location_labels.pdf"'},
    )


class EnqueueWcsMissionRequest(BaseModel):
    target_location_code: Optional[str] = None
    vx: float = Field(default=DEFAULT_CRANE_VX, gt=0)
    vy: float = Field(default=DEFAULT_CRANE_VY, gt=0)
    fork_cycle_sec: float = Field(default=DEFAULT_FORK_CYCLE_SEC, ge=0)


class CompleteWcsMissionRequest(BaseModel):
    operator_id: str = "WCS-AUTO"


class FaultWcsMissionRequest(BaseModel):
    error_code: str = Field(min_length=1)
    error_message: str = ""


def _serialize_wcs_mission(session: Session, mission: WcsMission) -> dict:
    item = session.get(Item, mission.item_id)
    return {
        "id": mission.id,
        "mission_no": mission.mission_no,
        "wms_task_id": mission.wms_task_id,
        "mission_type": mission.mission_type.value,
        "crane_id": mission.crane_id,
        "item_id": mission.item_id,
        "sku": item.sku if item is not None else "",
        "item_name": item.name if item is not None else "",
        "lot_no": mission.lot_no,
        "qty": mission.qty,
        "from_location_code": mission.from_location_code,
        "to_location_code": mission.to_location_code,
        "from_x": mission.from_x,
        "from_y": mission.from_y,
        "from_z": mission.from_z,
        "to_x": mission.to_x,
        "to_y": mission.to_y,
        "to_z": mission.to_z,
        "estimated_cycle_sec": mission.estimated_cycle_sec,
        "status": mission.status.value,
        "error_code": mission.error_code,
        "error_message": mission.error_message,
        "created_at": mission.created_at.isoformat() if mission.created_at else None,
        "started_at": mission.started_at.isoformat() if mission.started_at else None,
        "completed_at": mission.completed_at.isoformat() if mission.completed_at else None,
    }


@app.get("/api/wcs/snapshot")
def api_wcs_snapshot(
    as_of_date: Optional[date] = None,
    session: Session = Depends(get_db_session),
) -> dict:
    return get_3d_warehouse_snapshot(session, as_of_date=as_of_date)


@app.get("/api/wcs/missions")
def api_list_wcs_missions(
    status_filter: Optional[WcsMissionStatus] = Query(default=None, alias="status"),
    crane_id: Optional[str] = None,
    session: Session = Depends(get_db_session),
) -> List[dict]:
    missions = list_missions(
        session,
        status_filter=status_filter,
        crane_id=crane_id,
    )
    return [_serialize_wcs_mission(session, m) for m in missions]


@app.get("/api/wcs/missions/next")
def api_next_wcs_mission(
    crane_id: Optional[str] = None,
    session: Session = Depends(get_db_session),
) -> Optional[dict]:
    mission = get_next_mission(session, crane_id=crane_id)
    if mission is None:
        return None
    return _serialize_wcs_mission(session, mission)


@app.post("/api/wcs/missions/from-task/{task_id}", status_code=status.HTTP_201_CREATED)
def api_enqueue_wcs_mission(
    task_id: int,
    payload: Optional[EnqueueWcsMissionRequest] = None,
    session: Session = Depends(get_db_session),
) -> dict:
    req = payload or EnqueueWcsMissionRequest()
    mission = enqueue_mission_from_task(
        session,
        wms_task_id=task_id,
        target_location_code=req.target_location_code,
        vx=req.vx,
        vy=req.vy,
        fork_cycle_sec=req.fork_cycle_sec,
    )
    return _serialize_wcs_mission(session, mission)


@app.post("/api/wcs/missions/{mission_id}/ack", status_code=status.HTTP_200_OK)
def api_ack_wcs_mission(
    mission_id: int,
    session: Session = Depends(get_db_session),
) -> dict:
    mission = start_mission(session, mission_id)
    return _serialize_wcs_mission(session, mission)


@app.post("/api/wcs/missions/{mission_id}/complete", status_code=status.HTTP_200_OK)
def api_complete_wcs_mission(
    mission_id: int,
    payload: Optional[CompleteWcsMissionRequest] = None,
    session: Session = Depends(get_db_session),
) -> dict:
    req = payload or CompleteWcsMissionRequest()
    mission = complete_mission(session, mission_id, operator_id=req.operator_id)
    return _serialize_wcs_mission(session, mission)


@app.post("/api/wcs/missions/{mission_id}/fault", status_code=status.HTTP_200_OK)
def api_fault_wcs_mission(
    mission_id: int,
    payload: FaultWcsMissionRequest,
    session: Session = Depends(get_db_session),
) -> dict:
    mission = report_mission_fault(
        session,
        mission_id,
        error_code=payload.error_code,
        error_message=payload.error_message,
    )
    return _serialize_wcs_mission(session, mission)


@app.post("/api/wcs/missions/{mission_id}/retry", status_code=status.HTTP_200_OK)
def api_retry_wcs_mission(
    mission_id: int,
    session: Session = Depends(get_db_session),
) -> dict:
    mission = retry_faulted_mission(session, mission_id)
    return _serialize_wcs_mission(session, mission)


