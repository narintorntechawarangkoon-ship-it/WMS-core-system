from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from sqlmodel import Session, select

from engine.exceptions import (
    EntityNotFoundError,
    InvalidLocationTypeError,
    InvalidStateTransitionError,
    WMSDomainError,
)
from engine.inbound_service import confirm_putaway, suggest_putaway_bin
from engine.models import (
    InventoryBalance,
    Item,
    Location,
    LocationType,
    TaskStatus,
    TaskType,
    WarehouseTask,
    WcsMission,
    WcsMissionStatus,
    WcsMissionType,
    utc_now,
)
from engine.outbound_service import confirm_pick

DEFAULT_BAY_PITCH_M = 1.5
DEFAULT_LEVEL_HEIGHT_M = 1.8
DEFAULT_AISLE_SPACING_M = 4.5
DEFAULT_RACK_Z_OFFSET_M = 1.2
DEFAULT_CRANE_VX = 2.5
DEFAULT_CRANE_VY = 0.8
DEFAULT_FORK_CYCLE_SEC = 6.0
ACTIVE_MISSION_STATUSES = (WcsMissionStatus.QUEUED, WcsMissionStatus.IN_TRANSIT)


def parse_coordinate_index(raw_value: Optional[str], default: int = 1) -> int:
    text = str(raw_value or "").strip()
    match = re.search(r"\d+", text)
    if match is None:
        return default
    parsed = int(match.group(0))
    return parsed if parsed > 0 else default


def map_location_to_3d(
    location: Location,
    bay_pitch_m: float = DEFAULT_BAY_PITCH_M,
    level_height_m: float = DEFAULT_LEVEL_HEIGHT_M,
    aisle_spacing_m: float = DEFAULT_AISLE_SPACING_M,
) -> Tuple[float, float, float, str]:
    zone = (location.zone or "A").strip().upper() or "A"
    aisle = (location.aisle or "01").strip().upper() or "01"
    crane_id = f"CRANE-{zone}-{aisle}"

    if location.location_type in (LocationType.RECEIVING, LocationType.STAGING):
        return (0.0, 0.0, 0.0, crane_id)

    if location.location_type != LocationType.STORAGE:
        return (0.0, 0.0, 0.0, crane_id)

    bin_idx = parse_coordinate_index(location.bin, default=1)
    level_idx = parse_coordinate_index(location.level, default=1)
    rack_idx = parse_coordinate_index(location.rack, default=1)
    aisle_idx = parse_coordinate_index(location.aisle, default=1)

    x = round(bin_idx * bay_pitch_m, 4)
    y = round((level_idx - 1) * level_height_m, 4)
    aisle_offset = (aisle_idx - 1) * aisle_spacing_m
    rack_side = -DEFAULT_RACK_Z_OFFSET_M if rack_idx % 2 == 1 else DEFAULT_RACK_Z_OFFSET_M
    z = round(aisle_offset + rack_side, 4)
    return (x, y, z, crane_id)


def calculate_chebyshev_cycle_time(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    vx: float = DEFAULT_CRANE_VX,
    vy: float = DEFAULT_CRANE_VY,
    fork_cycle_sec: float = DEFAULT_FORK_CYCLE_SEC,
) -> float:
    if vx <= 0 or vy <= 0:
        raise WMSDomainError("Crane speeds vx and vy must be positive")
    if fork_cycle_sec < 0:
        raise WMSDomainError("fork_cycle_sec must be non-negative")
    tx = abs(x2 - x1) / vx
    ty = abs(y2 - y1) / vy
    return round(max(tx, ty) + fork_cycle_sec, 4)


def _generate_mission_no(session: Session) -> str:
    year = utc_now().year
    prefix = f"MSN-{year}-"
    existing_nos = session.exec(
        select(WcsMission.mission_no).where(WcsMission.mission_no.like(f"{prefix}%"))
    ).all()
    max_seq = 0
    for code in existing_nos:
        suffix = str(code).removeprefix(prefix)
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    seq = max_seq + 1
    candidate = f"{prefix}{seq:04d}"
    while session.exec(select(WcsMission).where(WcsMission.mission_no == candidate)).first() is not None:
        seq += 1
        candidate = f"{prefix}{seq:04d}"
    return candidate


def _resolve_staging_for_wcs(
    session: Session,
    *,
    task: WarehouseTask,
    target_location_code: Optional[str],
) -> Location:
    loc: Optional[Location]
    if target_location_code is not None and target_location_code.strip():
        code = target_location_code.strip()
        loc = session.exec(select(Location).where(Location.code == code)).first()
        if loc is None:
            raise EntityNotFoundError(f"Staging location code='{code}' not found")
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


def enqueue_mission_from_task(
    session: Session,
    wms_task_id: int,
    target_location_code: Optional[str] = None,
    vx: float = DEFAULT_CRANE_VX,
    vy: float = DEFAULT_CRANE_VY,
    fork_cycle_sec: float = DEFAULT_FORK_CYCLE_SEC,
) -> WcsMission:
    try:
        with session.begin_nested():
            task = session.get(WarehouseTask, wms_task_id)
            if task is None or task.id is None:
                raise EntityNotFoundError(f"WarehouseTask id={wms_task_id} not found")
            if task.status != TaskStatus.OPEN:
                raise InvalidStateTransitionError(
                    f"WarehouseTask '{task.task_no}' is in status {task.status.value}; expected OPEN"
                )
            if task.task_type not in (TaskType.PUTAWAY, TaskType.PICK):
                raise InvalidStateTransitionError(
                    f"WarehouseTask '{task.task_no}' type {task.task_type.value} is not supported by WCS"
                )

            existing_active = session.exec(
                select(WcsMission).where(
                    WcsMission.wms_task_id == task.id,
                    WcsMission.status.in_(ACTIVE_MISSION_STATUSES),  # type: ignore[attr-defined]
                )
            ).first()
            if existing_active is not None:
                raise InvalidStateTransitionError(
                    f"WarehouseTask '{task.task_no}' already has active WCS mission '{existing_active.mission_no}'"
                )

            if task.from_location_id is None:
                raise WMSDomainError(f"WarehouseTask '{task.task_no}' has no source location")
            from_loc = session.get(Location, task.from_location_id)
            if from_loc is None:
                raise EntityNotFoundError(f"Source location id={task.from_location_id} not found")

            qty = task.qty_expected - task.qty_completed
            if qty <= 0:
                raise WMSDomainError(f"WarehouseTask '{task.task_no}' has no remaining quantity")

            if task.task_type == TaskType.PUTAWAY:
                mission_type = WcsMissionType.STORE
                if target_location_code is not None and target_location_code.strip():
                    code = target_location_code.strip()
                    to_loc = session.exec(select(Location).where(Location.code == code)).first()
                    if to_loc is None:
                        raise EntityNotFoundError(f"Target location code='{code}' not found")
                    if not to_loc.is_active:
                        raise InvalidLocationTypeError(f"Target location '{code}' is inactive")
                    if to_loc.location_type != LocationType.STORAGE:
                        raise InvalidLocationTypeError(
                            f"Target location '{code}' has type {to_loc.location_type.value}; expected STORAGE"
                        )
                else:
                    to_loc = suggest_putaway_bin(session, task.item_id, qty)

                from_x, from_y, from_z, _ = map_location_to_3d(from_loc)
                to_x, to_y, to_z, crane_id = map_location_to_3d(to_loc)
            else:
                mission_type = WcsMissionType.RETRIEVE
                to_loc = _resolve_staging_for_wcs(
                    session,
                    task=task,
                    target_location_code=target_location_code,
                )
                from_x, from_y, from_z, crane_id = map_location_to_3d(from_loc)
                to_x, to_y, to_z, _ = map_location_to_3d(to_loc)

            cycle_sec = calculate_chebyshev_cycle_time(
                from_x,
                from_y,
                to_x,
                to_y,
                vx=vx,
                vy=vy,
                fork_cycle_sec=fork_cycle_sec,
            )

            mission = WcsMission(
                mission_no=_generate_mission_no(session),
                wms_task_id=task.id,
                mission_type=mission_type,
                crane_id=crane_id,
                item_id=task.item_id,
                lot_no=task.lot_no or "DEFAULT",
                qty=qty,
                from_location_code=from_loc.code,
                to_location_code=to_loc.code,
                from_x=from_x,
                from_y=from_y,
                from_z=from_z,
                to_x=to_x,
                to_y=to_y,
                to_z=to_z,
                estimated_cycle_sec=cycle_sec,
                status=WcsMissionStatus.QUEUED,
                created_at=utc_now(),
            )
            session.add(mission)
            session.flush()

        session.commit()
        session.refresh(mission)
        return mission
    except Exception:
        session.rollback()
        raise


def list_missions(
    session: Session,
    *,
    status_filter: Optional[WcsMissionStatus] = None,
    crane_id: Optional[str] = None,
) -> List[WcsMission]:
    stmt = select(WcsMission).order_by(WcsMission.id.desc())
    if status_filter is not None:
        stmt = stmt.where(WcsMission.status == status_filter)
    if crane_id is not None and crane_id.strip():
        stmt = stmt.where(WcsMission.crane_id == crane_id.strip())
    return list(session.exec(stmt).all())


def get_next_mission(
    session: Session,
    crane_id: Optional[str] = None,
) -> Optional[WcsMission]:
    stmt = (
        select(WcsMission)
        .where(WcsMission.status == WcsMissionStatus.QUEUED)
        .order_by(WcsMission.created_at.asc(), WcsMission.id.asc())  # type: ignore[union-attr]
    )
    if crane_id is not None and crane_id.strip():
        stmt = stmt.where(WcsMission.crane_id == crane_id.strip())
    return session.exec(stmt).first()


def start_mission(
    session: Session,
    mission_id: int,
) -> WcsMission:
    try:
        with session.begin_nested():
            mission = session.get(WcsMission, mission_id)
            if mission is None:
                raise EntityNotFoundError(f"WcsMission id={mission_id} not found")
            if mission.status != WcsMissionStatus.QUEUED:
                raise InvalidStateTransitionError(
                    f"WcsMission '{mission.mission_no}' cannot start from status "
                    f"{mission.status.value}; expected QUEUED"
                )
            mission.status = WcsMissionStatus.IN_TRANSIT
            mission.started_at = utc_now()
            mission.error_code = None
            mission.error_message = None
            session.add(mission)
            session.flush()

        session.commit()
        session.refresh(mission)
        return mission
    except Exception:
        session.rollback()
        raise


def complete_mission(
    session: Session,
    mission_id: int,
    operator_id: str = "WCS-AUTO",
) -> WcsMission:
    try:
        with session.begin_nested():
            mission = session.get(WcsMission, mission_id)
            if mission is None:
                raise EntityNotFoundError(f"WcsMission id={mission_id} not found")
            if mission.status != WcsMissionStatus.IN_TRANSIT:
                raise InvalidStateTransitionError(
                    f"WcsMission '{mission.mission_no}' cannot complete from status "
                    f"{mission.status.value}; expected IN_TRANSIT"
                )

            if mission.mission_type == WcsMissionType.STORE:
                confirm_putaway(
                    session,
                    task_id=mission.wms_task_id,
                    target_location_code=mission.to_location_code,
                    operator_id=operator_id,
                    qty=mission.qty,
                    commit=False,
                )
            elif mission.mission_type == WcsMissionType.RETRIEVE:
                confirm_pick(
                    session,
                    task_id=mission.wms_task_id,
                    picked_qty=mission.qty,
                    operator_id=operator_id,
                    staging_location_code=mission.to_location_code,
                    note=f"WCS {mission.mission_no} retrieve to {mission.to_location_code}",
                    commit=False,
                )
            else:
                raise InvalidStateTransitionError(
                    f"Unsupported WCS mission type: {mission.mission_type.value}"
                )

            mission.status = WcsMissionStatus.COMPLETED
            mission.completed_at = utc_now()
            mission.error_code = None
            mission.error_message = None
            session.add(mission)
            session.flush()

        session.commit()
        session.refresh(mission)
        return mission
    except Exception:
        session.rollback()
        raise


def report_mission_fault(
    session: Session,
    mission_id: int,
    error_code: str,
    error_message: str = "",
) -> WcsMission:
    cleaned_code = (error_code or "").strip()
    if not cleaned_code:
        raise WMSDomainError("error_code is required when reporting a WCS mission fault")

    try:
        with session.begin_nested():
            mission = session.get(WcsMission, mission_id)
            if mission is None:
                raise EntityNotFoundError(f"WcsMission id={mission_id} not found")
            if mission.status not in ACTIVE_MISSION_STATUSES:
                raise InvalidStateTransitionError(
                    f"WcsMission '{mission.mission_no}' cannot enter FAULT from status {mission.status.value}"
                )

            mission.status = WcsMissionStatus.FAULT
            mission.error_code = cleaned_code
            mission.error_message = error_message.strip() or None
            session.add(mission)
            session.flush()

        session.commit()
        session.refresh(mission)
        return mission
    except Exception:
        session.rollback()
        raise


def retry_faulted_mission(
    session: Session,
    mission_id: int,
) -> WcsMission:
    try:
        with session.begin_nested():
            mission = session.get(WcsMission, mission_id)
            if mission is None:
                raise EntityNotFoundError(f"WcsMission id={mission_id} not found")
            if mission.status != WcsMissionStatus.FAULT:
                raise InvalidStateTransitionError(
                    f"WcsMission '{mission.mission_no}' cannot retry from status "
                    f"{mission.status.value}; expected FAULT"
                )

            mission.status = WcsMissionStatus.QUEUED
            mission.started_at = None
            mission.error_code = None
            mission.error_message = None
            session.add(mission)
            session.flush()

        session.commit()
        session.refresh(mission)
        return mission
    except Exception:
        session.rollback()
        raise


def get_3d_warehouse_snapshot(
    session: Session,
    as_of_date: Optional[date] = None,
) -> Dict[str, Any]:
    ref_date = as_of_date or date.today()

    storage_locations = session.exec(
        select(Location)
        .where(Location.location_type == LocationType.STORAGE)
        .order_by(
            Location.zone,
            Location.aisle,
            Location.rack,
            Location.level,
            Location.bin,
            Location.code,
        )
    ).all()

    racks: List[Dict[str, Any]] = []
    for loc in storage_locations:
        x, y, z, crane_id = map_location_to_3d(loc)
        racks.append(
            {
                "id": loc.id,
                "code": loc.code,
                "zone": loc.zone,
                "aisle": loc.aisle,
                "rack": loc.rack,
                "level": loc.level,
                "bin": loc.bin,
                "x": x,
                "y": y,
                "z": z,
                "crane_id": crane_id,
                "is_active": loc.is_active,
                "max_weight_kg": loc.max_weight_kg,
                "max_volume_m3": loc.max_volume_m3,
            }
        )

    io_locations = session.exec(
        select(Location)
        .where(
            Location.location_type.in_([LocationType.RECEIVING, LocationType.STAGING])  # type: ignore[attr-defined]
        )
        .order_by(Location.code)
    ).all()

    io_stations: List[Dict[str, Any]] = []
    for loc in io_locations:
        x, y, z, crane_id = map_location_to_3d(loc)
        io_stations.append(
            {
                "id": loc.id,
                "code": loc.code,
                "location_type": loc.location_type.value,
                "zone": loc.zone,
                "aisle": loc.aisle,
                "x": x,
                "y": y,
                "z": z,
                "crane_id": crane_id,
                "is_active": loc.is_active,
            }
        )

    balance_rows = session.exec(
        select(InventoryBalance, Item, Location)
        .join(Item, InventoryBalance.item_id == Item.id)
        .join(Location, InventoryBalance.location_id == Location.id)
        .where(InventoryBalance.qty_on_hand > 0)
        .order_by(Location.code, Item.sku, InventoryBalance.lot_no)
    ).all()

    inventory: List[Dict[str, Any]] = []
    for bal, item, loc in balance_rows:
        x, y, z, crane_id = map_location_to_3d(loc)
        is_near_expiry = (
            bal.expiry_date is not None and (bal.expiry_date - ref_date).days <= 30
        )
        if is_near_expiry:
            status_color = "NEAR_EXPIRY"
        elif bal.qty_allocated > 0:
            status_color = "ALLOCATED"
        else:
            status_color = "NORMAL"

        inventory.append(
            {
                "balance_id": bal.id,
                "location_id": bal.location_id,
                "location_code": loc.code,
                "location_type": loc.location_type.value,
                "x": x,
                "y": y,
                "z": z,
                "crane_id": crane_id,
                "item_id": bal.item_id,
                "sku": item.sku,
                "item_name": item.name,
                "lot_no": bal.lot_no,
                "qty_on_hand": bal.qty_on_hand,
                "qty_allocated": bal.qty_allocated,
                "available_qty": bal.available_qty,
                "expiry_date": bal.expiry_date.isoformat() if bal.expiry_date else None,
                "status_color": status_color,
            }
        )

    missions = session.exec(
        select(WcsMission)
        .where(WcsMission.status.in_(ACTIVE_MISSION_STATUSES))  # type: ignore[attr-defined]
        .order_by(WcsMission.created_at.asc(), WcsMission.id.asc())  # type: ignore[union-attr]
    ).all()
    missions.sort(key=lambda m: (0 if m.status == WcsMissionStatus.IN_TRANSIT else 1, m.id or 0))

    item_map = {item.id: item for item in session.exec(select(Item)).all()}
    active_missions: List[Dict[str, Any]] = []
    for msn in missions:
        item = item_map.get(msn.item_id)
        active_missions.append(
            {
                "id": msn.id,
                "mission_no": msn.mission_no,
                "wms_task_id": msn.wms_task_id,
                "mission_type": msn.mission_type.value,
                "crane_id": msn.crane_id,
                "item_id": msn.item_id,
                "sku": item.sku if item else "",
                "item_name": item.name if item else "",
                "lot_no": msn.lot_no,
                "qty": msn.qty,
                "from_location_code": msn.from_location_code,
                "to_location_code": msn.to_location_code,
                "from_x": msn.from_x,
                "from_y": msn.from_y,
                "from_z": msn.from_z,
                "to_x": msn.to_x,
                "to_y": msn.to_y,
                "to_z": msn.to_z,
                "estimated_cycle_sec": msn.estimated_cycle_sec,
                "status": msn.status.value,
                "created_at": msn.created_at.isoformat() if msn.created_at else None,
                "started_at": msn.started_at.isoformat() if msn.started_at else None,
            }
        )

    return {
        "racks": racks,
        "io_stations": io_stations,
        "inventory": inventory,
        "active_missions": active_missions,
    }
