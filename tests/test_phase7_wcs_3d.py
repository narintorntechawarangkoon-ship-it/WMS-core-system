from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from api.main import app, get_db_session
from engine.allocation_service import allocate_order, create_outbound_order
from engine.database import create_db_engine, get_session, init_db
from engine.exceptions import InvalidStateTransitionError
from engine.inbound_service import create_inbound_order, receive_goods
from engine.inventory_service import reconcile_ledger
from engine.models import (
    InventoryBalance,
    Item,
    Location,
    LocationType,
    OrderStatus,
    OutboundOrder,
    StockMovement,
    TaskStatus,
    WarehouseTask,
    WcsMissionStatus,
    WcsMissionType,
)
from engine.seed import seed_data
from engine.wcs_service import (
    calculate_chebyshev_cycle_time,
    complete_mission,
    enqueue_mission_from_task,
    get_3d_warehouse_snapshot,
    get_next_mission,
    map_location_to_3d,
    report_mission_fault,
    retry_faulted_mission,
    start_mission,
)
from ui.components.asrs_3d import build_asrs_3d_html


@pytest.fixture()
def db_engine():
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def session(db_engine) -> Generator[Session, None, None]:
    yield from get_session(db_engine)


@pytest.fixture()
def seeded_session(session: Session) -> Session:
    seed_data(session)
    return session


@pytest.fixture()
def api_client(db_engine) -> Generator[TestClient, None, None]:
    def _override_session() -> Generator[Session, None, None]:
        yield from get_session(db_engine)

    app.dependency_overrides[get_db_session] = _override_session
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_coordinate_mapper_left_right_racks_and_io_stations() -> None:
    rack_left = Location(
        code="A-01-R01-L03-B05",
        zone="A",
        aisle="01",
        rack="R01",
        level="L03",
        bin="B05",
        location_type=LocationType.STORAGE,
    )
    rack_right = Location(
        code="A-01-R02-L01-B02",
        zone="A",
        aisle="01",
        rack="R02",
        level="L01",
        bin="B02",
        location_type=LocationType.STORAGE,
    )
    rcv = Location(
        code="A-00-RCV-L01-B01",
        zone="A",
        aisle="00",
        rack="RCV",
        level="L01",
        bin="B01",
        location_type=LocationType.RECEIVING,
    )
    stg = Location(
        code="A-00-STG-L01-B01",
        zone="A",
        aisle="00",
        rack="STG",
        level="L01",
        bin="B01",
        location_type=LocationType.STAGING,
    )
    custom_non_numeric = Location(
        code="Z-CUSTOM-ALPHA-TOP-END",
        zone="Z",
        aisle="MAIN",
        rack="LEFT",
        level="TOP",
        bin="END",
        location_type=LocationType.STORAGE,
    )

    x1, y1, z1, crane1 = map_location_to_3d(rack_left)
    assert (x1, y1, z1, crane1) == (7.5, 3.6, -1.2, "CRANE-A-01")

    x2, y2, z2, crane2 = map_location_to_3d(rack_right)
    assert (x2, y2, z2, crane2) == (3.0, 0.0, 1.2, "CRANE-A-01")

    rx, ry, rz, _ = map_location_to_3d(rcv)
    assert (rx, ry, rz) == (0.0, 0.0, 0.0)

    sx, sy, sz, _ = map_location_to_3d(stg)
    assert (sx, sy, sz) == (0.0, 0.0, 0.0)

    cx, cy, cz, custom_crane = map_location_to_3d(custom_non_numeric)
    assert (cx, cy, cz) == (1.5, 0.0, -1.2)
    assert custom_crane == "CRANE-Z-MAIN"


def test_chebyshev_cycle_time_x_dominant_and_y_dominant() -> None:
    x_dom = calculate_chebyshev_cycle_time(
        0.0,
        0.0,
        10.0,
        0.8,
        vx=2.5,
        vy=0.8,
        fork_cycle_sec=6.0,
    )
    assert x_dom == pytest.approx(10.0)

    y_dom = calculate_chebyshev_cycle_time(
        0.0,
        0.0,
        2.5,
        3.6,
        vx=2.5,
        vy=0.8,
        fork_cycle_sec=6.0,
    )
    assert y_dom == pytest.approx(10.5)


def test_wcs_store_flow_end_to_end_and_ledger_reconciliation(seeded_session: Session) -> None:
    item = seeded_session.exec(select(Item).where(Item.sku == "SKU-MLK-001")).one()
    rcv = seeded_session.exec(
        select(Location).where(Location.location_type == LocationType.RECEIVING)
    ).one()

    po = create_inbound_order(
        seeded_session,
        order_no="PO-WCS-001",
        supplier_name="ASRS Supplier",
        lines=[{"sku": item.sku, "qty_expected": 12}],
    )
    assert po.id is not None

    rcv_res = receive_goods(
        seeded_session,
        order_id=po.id,
        sku=item.sku,
        qty=12,
        lot_no="LOT-WCS-S1",
        expiry_date=date.today() + timedelta(days=90),
        receiving_location_code=rcv.code,
        operator_id="op-in",
    )
    assert rcv_res.putaway_task.id is not None

    mission = enqueue_mission_from_task(seeded_session, rcv_res.putaway_task.id)
    assert mission.id is not None
    assert mission.mission_type == WcsMissionType.STORE
    assert mission.status == WcsMissionStatus.QUEUED
    assert mission.mission_no.startswith("MSN-")
    assert mission.from_location_code == rcv.code

    with pytest.raises(InvalidStateTransitionError):
        enqueue_mission_from_task(seeded_session, rcv_res.putaway_task.id)

    rcv_bal_before = seeded_session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == rcv.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-WCS-S1",
        )
    ).one()
    assert rcv_bal_before.qty_on_hand == 12

    target_loc = seeded_session.exec(
        select(Location).where(Location.code == mission.to_location_code)
    ).one()
    target_bal_before = seeded_session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == target_loc.id,
            InventoryBalance.item_id == item.id,
        )
    ).first()
    assert target_bal_before is None

    next_msn = get_next_mission(seeded_session, crane_id=mission.crane_id)
    assert next_msn is not None and next_msn.id == mission.id

    with pytest.raises(InvalidStateTransitionError):
        complete_mission(seeded_session, mission.id)

    started = start_mission(seeded_session, mission.id)
    assert started.status == WcsMissionStatus.IN_TRANSIT
    assert started.started_at is not None

    completed = complete_mission(seeded_session, mission.id, operator_id="WCS-CRANE-01")
    assert completed.status == WcsMissionStatus.COMPLETED
    assert completed.completed_at is not None

    seeded_session.refresh(rcv_bal_before)
    assert rcv_bal_before.qty_on_hand == 0

    target_bal_after = seeded_session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == target_loc.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-WCS-S1",
        )
    ).one()
    assert target_bal_after.qty_on_hand == 12

    task_after = seeded_session.get(WarehouseTask, rcv_res.putaway_task.id)
    assert task_after is not None and task_after.status == TaskStatus.COMPLETED

    rec = reconcile_ledger(seeded_session)
    assert rec.is_balanced is True
    assert rec.discrepancies == []


def test_wcs_retrieve_fefo_flow_end_to_end(seeded_session: Session) -> None:
    item = seeded_session.exec(select(Item).where(Item.sku == "SKU-YOG-002")).one()
    rcv = seeded_session.exec(
        select(Location).where(Location.location_type == LocationType.RECEIVING)
    ).one()
    stg = seeded_session.exec(
        select(Location).where(Location.location_type == LocationType.STAGING)
    ).one()
    storage_bins = seeded_session.exec(
        select(Location)
        .where(Location.location_type == LocationType.STORAGE)
        .order_by(Location.code)
    ).all()

    po = create_inbound_order(
        seeded_session,
        order_no="PO-WCS-FEFO",
        supplier_name="Dairy Hub",
        lines=[{"sku": item.sku, "qty_expected": 20}],
    )
    assert po.id is not None

    early_rcv = receive_goods(
        seeded_session,
        order_id=po.id,
        sku=item.sku,
        qty=10,
        lot_no="LOT-EARLY",
        expiry_date=date.today() + timedelta(days=15),
        receiving_location_code=rcv.code,
        operator_id="op-1",
    )
    late_rcv = receive_goods(
        seeded_session,
        order_id=po.id,
        sku=item.sku,
        qty=10,
        lot_no="LOT-LATE",
        expiry_date=date.today() + timedelta(days=180),
        receiving_location_code=rcv.code,
        operator_id="op-1",
    )
    assert early_rcv.putaway_task.id is not None
    assert late_rcv.putaway_task.id is not None

    m1 = enqueue_mission_from_task(seeded_session, early_rcv.putaway_task.id, target_location_code=storage_bins[0].code)
    assert m1.id is not None
    start_mission(seeded_session, m1.id)
    complete_mission(seeded_session, m1.id)

    m2 = enqueue_mission_from_task(seeded_session, late_rcv.putaway_task.id, target_location_code=storage_bins[1].code)
    assert m2.id is not None
    start_mission(seeded_session, m2.id)
    complete_mission(seeded_session, m2.id)

    so = create_outbound_order(
        seeded_session,
        order_no="SO-WCS-FEFO",
        customer_name="Cold Chain Client",
        lines=[{"sku": item.sku, "qty_ordered": 8}],
    )
    assert so.id is not None

    alloc = allocate_order(seeded_session, so.id, operator_id="op-alloc")
    assert alloc.status == OrderStatus.ALLOCATED
    assert len(alloc.pick_tasks) == 1
    pick_task = alloc.pick_tasks[0]
    assert pick_task.id is not None
    assert pick_task.lot_no == "LOT-EARLY"

    ret_msn = enqueue_mission_from_task(seeded_session, pick_task.id)
    assert ret_msn.id is not None
    assert ret_msn.mission_type == WcsMissionType.RETRIEVE
    assert ret_msn.from_location_code == storage_bins[0].code
    assert ret_msn.to_location_code == stg.code

    start_mission(seeded_session, ret_msn.id)
    done_ret = complete_mission(seeded_session, ret_msn.id, operator_id="WCS-CRANE-01")
    assert done_ret.status == WcsMissionStatus.COMPLETED

    stg_bal = seeded_session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == stg.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-EARLY",
        )
    ).one()
    assert stg_bal.qty_on_hand == 8

    so_after = seeded_session.get(OutboundOrder, so.id)
    assert so_after is not None and so_after.status == OrderStatus.PICKED

    rec = reconcile_ledger(seeded_session)
    assert rec.is_balanced is True


def test_wcs_fault_does_not_mutate_stock_and_retry_recovers(seeded_session: Session) -> None:
    item = seeded_session.exec(select(Item).where(Item.sku == "SKU-JUC-003")).one()
    rcv = seeded_session.exec(
        select(Location).where(Location.location_type == LocationType.RECEIVING)
    ).one()

    po = create_inbound_order(
        seeded_session,
        order_no="PO-WCS-FLT",
        supplier_name="Rice Mill",
        lines=[{"sku": item.sku, "qty_expected": 5}],
    )
    assert po.id is not None

    rcv_res = receive_goods(
        seeded_session,
        order_id=po.id,
        sku=item.sku,
        qty=5,
        lot_no="LOT-FLT-01",
        expiry_date=date.today() + timedelta(days=120),
        receiving_location_code=rcv.code,
        operator_id="op-in",
    )
    assert rcv_res.putaway_task.id is not None

    mission = enqueue_mission_from_task(seeded_session, rcv_res.putaway_task.id)
    assert mission.id is not None
    start_mission(seeded_session, mission.id)

    mv_count_before = len(seeded_session.exec(select(StockMovement)).all())
    rcv_bal = seeded_session.exec(
        select(InventoryBalance).where(
            InventoryBalance.location_id == rcv.id,
            InventoryBalance.item_id == item.id,
            InventoryBalance.lot_no == "LOT-FLT-01",
        )
    ).one()
    assert rcv_bal.qty_on_hand == 5

    faulted = report_mission_fault(
        seeded_session,
        mission.id,
        error_code="ERR_SENSOR_BLOCKED",
        error_message="Fork photoeye obstructed",
    )
    assert faulted.status == WcsMissionStatus.FAULT
    assert faulted.error_code == "ERR_SENSOR_BLOCKED"

    mv_count_after_fault = len(seeded_session.exec(select(StockMovement)).all())
    assert mv_count_after_fault == mv_count_before
    seeded_session.refresh(rcv_bal)
    assert rcv_bal.qty_on_hand == 5

    retried = retry_faulted_mission(seeded_session, mission.id)
    assert retried.status == WcsMissionStatus.QUEUED
    assert retried.error_code is None

    start_mission(seeded_session, mission.id)
    completed = complete_mission(seeded_session, mission.id)
    assert completed.status == WcsMissionStatus.COMPLETED

    seeded_session.refresh(rcv_bal)
    assert rcv_bal.qty_on_hand == 0
    assert reconcile_ledger(seeded_session).is_balanced is True


def test_snapshot_and_3d_html_on_empty_and_populated_warehouse(session: Session) -> None:
    empty_snap = get_3d_warehouse_snapshot(session)
    assert empty_snap == {
        "racks": [],
        "io_stations": [],
        "inventory": [],
        "active_missions": [],
    }
    empty_html = build_asrs_3d_html(empty_snap)
    assert "three.min.js" in empty_html
    assert "OrbitControls.js" in empty_html
    assert '<script id="asrs-config" type="application/json">' in empty_html

    seed_data(session)
    item = session.exec(select(Item).where(Item.sku == "SKU-MLK-001")).one()
    item.name = "นมสดพาสเจอร์ไรส์ 1 ลิตร"
    session.add(item)
    session.commit()

    rcv = session.exec(select(Location).where(Location.location_type == LocationType.RECEIVING)).one()
    po = create_inbound_order(
        session,
        order_no="PO-SNAP-01",
        supplier_name="Thai Dairy",
        lines=[{"sku": item.sku, "qty_expected": 6}],
    )
    assert po.id is not None
    rcv_res = receive_goods(
        session,
        order_id=po.id,
        sku=item.sku,
        qty=6,
        lot_no="LOT-SNAP-01",
        expiry_date=date.today() + timedelta(days=10),
        receiving_location_code=rcv.code,
        operator_id="op-snap",
    )
    assert rcv_res.putaway_task.id is not None
    msn = enqueue_mission_from_task(session, rcv_res.putaway_task.id)
    assert msn.id is not None
    start_mission(session, msn.id)

    pop_snap = get_3d_warehouse_snapshot(session)
    assert len(pop_snap["racks"]) == 20
    assert len(pop_snap["io_stations"]) == 2
    assert len(pop_snap["inventory"]) == 1
    assert pop_snap["inventory"][0]["status_color"] == "NEAR_EXPIRY"
    assert len(pop_snap["active_missions"]) == 1
    assert pop_snap["active_missions"][0]["status"] == "IN_TRANSIT"

    html = build_asrs_3d_html(pop_snap, vx=3.0, vy=1.0, fork_sec=5.0, playback_speed=5.0)
    assert "three.min.js" in html
    assert msn.mission_no in html
    assert "นมสดพาสเจอร์ไรส์ 1 ลิตร" in html

    match = re.search(
        r'<script id="asrs-config" type="application/json">(.*?)</script>',
        html,
        flags=re.DOTALL,
    )
    assert match is not None
    parsed = json.loads(match.group(1))
    assert parsed["physics"]["vx"] == 3.0
    assert parsed["physics"]["playbackSpeed"] == 5.0
    assert len(parsed["snapshot"]["active_missions"]) == 1


def test_fastapi_wcs_endpoints_integration(api_client: TestClient) -> None:
    assert api_client.post("/seed").status_code == 200

    snap_resp = api_client.get("/api/wcs/snapshot")
    assert snap_resp.status_code == 200
    snap_body = snap_resp.json()
    assert len(snap_body["racks"]) == 20
    assert snap_body["active_missions"] == []

    po_resp = api_client.post(
        "/inbound/orders",
        json={
            "order_no": "PO-API-WCS-01",
            "supplier_name": "API WCS Supplier",
            "lines": [{"sku": "SKU-SNK-004", "qty_expected": 10}],
        },
    )
    assert po_resp.status_code == 201
    po_id = po_resp.json()["id"]

    rcv_resp = api_client.post(
        "/inbound/receive",
        json={
            "order_id": po_id,
            "sku": "SKU-SNK-004",
            "qty": 10,
            "lot_no": "LOT-API-WCS",
            "expiry_date": (date.today() + timedelta(days=120)).isoformat(),
            "receiving_location_code": "A-00-RCV-L01-B01",
            "operator_id": "op-api",
        },
    )
    assert rcv_resp.status_code == 201
    putaway_task_id = rcv_resp.json()["putaway_task"]["id"]

    enq_resp = api_client.post(f"/api/wcs/missions/from-task/{putaway_task_id}")
    assert enq_resp.status_code == 201
    mission = enq_resp.json()
    mission_id = mission["id"]
    assert mission["status"] == "QUEUED"
    assert mission["mission_type"] == "STORE"

    next_resp = api_client.get("/api/wcs/missions/next")
    assert next_resp.status_code == 200
    assert next_resp.json()["id"] == mission_id

    ack_resp = api_client.post(f"/api/wcs/missions/{mission_id}/ack")
    assert ack_resp.status_code == 200
    assert ack_resp.json()["status"] == "IN_TRANSIT"

    fault_resp = api_client.post(
        f"/api/wcs/missions/{mission_id}/fault",
        json={"error_code": "ERR_FORK_JAM", "error_message": "Simulated jam"},
    )
    assert fault_resp.status_code == 200
    assert fault_resp.json()["status"] == "FAULT"

    bad_complete = api_client.post(f"/api/wcs/missions/{mission_id}/complete")
    assert bad_complete.status_code == 409

    retry_resp = api_client.post(f"/api/wcs/missions/{mission_id}/retry")
    assert retry_resp.status_code == 200
    assert retry_resp.json()["status"] == "QUEUED"

    assert api_client.post(f"/api/wcs/missions/{mission_id}/ack").status_code == 200

    complete_resp = api_client.post(
        f"/api/wcs/missions/{mission_id}/complete",
        json={"operator_id": "WCS-API-BOT"},
    )
    assert complete_resp.status_code == 200
    assert complete_resp.json()["status"] == "COMPLETED"

    list_resp = api_client.get("/api/wcs/missions", params={"status": "COMPLETED"})
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    rec_resp = api_client.get("/inventory/reconcile")
    assert rec_resp.status_code == 200
    assert rec_resp.json()["is_balanced"] is True
