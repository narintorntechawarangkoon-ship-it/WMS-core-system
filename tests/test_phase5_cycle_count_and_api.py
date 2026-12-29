from __future__ import annotations

from datetime import date, timedelta
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from api.main import app, get_db_session
from engine.database import create_db_engine, init_db
from engine.seed import seed_data


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    with Session(engine) as seed_session:
        seed_data(seed_session)

    def _override_session() -> Generator[Session, None, None]:
        with Session(engine) as test_session:
            yield test_session

    app.dependency_overrides[get_db_session] = _override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def _receive_and_putaway(
    client: TestClient,
    *,
    order_no: str,
    sku: str,
    qty: int,
    lot_no: str,
    expiry_date: date | None,
    target_bin: str,
) -> None:
    po_res = client.post(
        "/inbound/orders",
        json={
            "order_no": order_no,
            "supplier_name": "API Test Supplier",
            "lines": [{"sku": sku, "qty_expected": qty}],
        },
    )
    assert po_res.status_code == 201
    order_id = po_res.json()["id"]

    rcv_res = client.post(
        "/inbound/receive",
        json={
            "order_id": order_id,
            "sku": sku,
            "qty": qty,
            "lot_no": lot_no,
            "expiry_date": expiry_date.isoformat() if expiry_date else None,
            "receiving_location_code": "A-00-RCV-L01-B01",
            "operator_id": "op-api-in",
        },
    )
    assert rcv_res.status_code == 201
    task_id = rcv_res.json()["putaway_task"]["id"]

    put_res = client.post(
        "/inbound/putaway/confirm",
        json={
            "task_id": task_id,
            "target_location_code": target_bin,
            "operator_id": "op-api-put",
        },
    )
    assert put_res.status_code == 200


def test_blind_cycle_count_api_never_exposes_system_qty_or_qty_on_hand(
    client: TestClient,
) -> None:
    _receive_and_putaway(
        client,
        order_no="PO-BLIND-001",
        sku="SKU-MLK-001",
        qty=30,
        lot_no="LOT-BLIND-01",
        expiry_date=date.today() + timedelta(days=20),
        target_bin="A-01-R01-L01-B01",
    )

    create_res = client.post(
        "/cycle-counts/tasks",
        json={"location_code": "A-01-R01-L01-B01"},
    )
    assert create_res.status_code == 201
    tasks = create_res.json()
    assert len(tasks) == 1

    forbidden_keys = {"system_qty", "qty_on_hand", "qty_allocated", "available_qty"}
    for task_payload in tasks:
        assert forbidden_keys.isdisjoint(set(task_payload.keys()))
        assert task_payload["location_code"] == "A-01-R01-L01-B01"
        assert task_payload["sku"] == "SKU-MLK-001"
        assert task_payload["status"] == "OPEN"

    assert "system_qty" not in create_res.text
    assert "qty_on_hand" not in create_res.text

    open_res = client.get("/cycle-counts/tasks/open")
    assert open_res.status_code == 200
    assert len(open_res.json()) == 1
    assert forbidden_keys.isdisjoint(set(open_res.json()[0].keys()))
    assert "system_qty" not in open_res.text
    assert "qty_on_hand" not in open_res.text


def test_blind_cycle_count_variance_approval_updates_ledger_and_reconciles_100_percent(
    client: TestClient,
) -> None:
    _receive_and_putaway(
        client,
        order_no="PO-CC-VAR-001",
        sku="SKU-COF-005",
        qty=30,
        lot_no="LOT-CC-01",
        expiry_date=date.today() + timedelta(days=180),
        target_bin="A-01-R01-L01-B01",
    )

    create_res = client.post(
        "/cycle-counts/tasks",
        json={"location_code": "A-01-R01-L01-B01"},
    )
    assert create_res.status_code == 201
    task_id = create_res.json()[0]["task_id"]

    sub_res = client.post(
        f"/cycle-counts/tasks/{task_id}/submit",
        json={"counted_qty": 27, "operator_id": "op-counter-01"},
    )
    assert sub_res.status_code == 200
    sub_body = sub_res.json()
    assert sub_body["status"] == "PENDING_APPROVAL"
    assert sub_body["counted_qty"] == 27
    assert sub_body["variance"] == -3
    assert sub_body["requires_approval"] is True

    bal_before = client.get(
        "/inventory/balances",
        params={"sku": "SKU-COF-005", "location_code": "A-01-R01-L01-B01"},
    )
    assert bal_before.status_code == 200
    assert bal_before.json()[0]["qty_on_hand"] == 30

    pending_res = client.get("/cycle-counts/tasks/pending-approval")
    assert pending_res.status_code == 200
    assert len(pending_res.json()) == 1
    assert pending_res.json()[0]["variance"] == -3

    app_res = client.post(
        f"/cycle-counts/tasks/{task_id}/approve",
        json={"supervisor_id": "sup-01"},
    )
    assert app_res.status_code == 200
    app_body = app_res.json()
    assert app_body["task"]["status"] == "COMPLETED"
    assert app_body["adjustment_movement"]["movement_type"] == "ADJUSTMENT"
    assert app_body["adjustment_movement"]["qty"] == 3

    bal_after = client.get(
        "/inventory/balances",
        params={"sku": "SKU-COF-005", "location_code": "A-01-R01-L01-B01"},
    )
    assert bal_after.status_code == 200
    assert bal_after.json()[0]["qty_on_hand"] == 27

    dup_approve = client.post(
        f"/cycle-counts/tasks/{task_id}/approve",
        json={"supervisor_id": "sup-01"},
    )
    assert dup_approve.status_code == 409

    zero_var_create = client.post(
        "/cycle-counts/tasks",
        json={"location_code": "A-01-R01-L01-B01"},
    )
    assert zero_var_create.status_code == 201
    zero_task_id = zero_var_create.json()[0]["task_id"]
    zero_sub = client.post(
        f"/cycle-counts/tasks/{zero_task_id}/submit",
        json={"counted_qty": 27, "operator_id": "op-counter-02"},
    )
    assert zero_sub.status_code == 200
    assert zero_sub.json()["status"] == "COMPLETED"
    assert zero_sub.json()["variance"] == 0

    rec_res = client.get("/inventory/reconcile")
    assert rec_res.status_code == 200
    assert rec_res.json()["is_balanced"] is True
    assert rec_res.json()["discrepancies"] == []


def test_full_api_integration_flow_kpi_and_error_status_codes(
    client: TestClient,
) -> None:
    assert client.get("/health").status_code == 200

    bc_ok = client.get("/items/by-barcode/8850001000011")
    assert bc_ok.status_code == 200
    milk = bc_ok.json()
    assert milk["sku"] == "SKU-MLK-001"

    assert client.get("/items/by-barcode/0000000000000").status_code == 404

    po_res = client.post(
        "/inbound/orders",
        json={
            "order_no": "PO-API-E2E-001",
            "supplier_name": "Dairy Partner",
            "lines": [{"sku": "SKU-MLK-001", "qty_expected": 40}],
        },
    )
    assert po_res.status_code == 201
    po_id = po_res.json()["id"]

    bad_rcv = client.post(
        "/inbound/receive",
        json={
            "order_id": po_id,
            "sku": "SKU-MLK-001",
            "qty": 40,
            "lot_no": "LOT-API-1",
            "expiry_date": (date.today() + timedelta(days=15)).isoformat(),
            "receiving_location_code": "A-01-R01-L01-B01",
            "operator_id": "op-1",
        },
    )
    assert bad_rcv.status_code == 400

    good_rcv = client.post(
        "/inbound/receive",
        json={
            "order_id": po_id,
            "sku": "SKU-MLK-001",
            "qty": 40,
            "lot_no": "LOT-API-1",
            "expiry_date": (date.today() + timedelta(days=15)).isoformat(),
            "receiving_location_code": "A-00-RCV-L01-B01",
            "operator_id": "op-1",
        },
    )
    assert good_rcv.status_code == 201
    putaway_task_id = good_rcv.json()["putaway_task"]["id"]

    sug_ok = client.get("/inbound/putaway/suggest", params={"item_id": milk["id"], "qty": 40})
    assert sug_ok.status_code == 200
    suggested_code = sug_ok.json()["code"]

    sug_over = client.get("/inbound/putaway/suggest", params={"item_id": milk["id"], "qty": 100000})
    assert sug_over.status_code == 409

    put_ok = client.post(
        "/inbound/putaway/confirm",
        json={
            "task_id": putaway_task_id,
            "target_location_code": suggested_code,
            "operator_id": "op-2",
        },
    )
    assert put_ok.status_code == 200

    so_res = client.post(
        "/outbound/orders",
        json={
            "order_no": "SO-API-E2E-001",
            "customer_name": "City Supermarket",
            "lines": [{"sku": "SKU-MLK-001", "qty_ordered": 25}],
        },
    )
    assert so_res.status_code == 201
    so_id = so_res.json()["id"]

    premature_dispatch = client.post(
        f"/outbound/orders/{so_id}/dispatch",
        json={"operator_id": "op-disp"},
    )
    assert premature_dispatch.status_code == 409

    alloc_res = client.post(
        f"/outbound/orders/{so_id}/allocate",
        json={"operator_id": "op-alloc"},
    )
    assert alloc_res.status_code == 200
    assert alloc_res.json()["status"] == "ALLOCATED"

    pick_list_res = client.get(f"/outbound/orders/{so_id}/pick-list")
    assert pick_list_res.status_code == 200
    pick_tasks = pick_list_res.json()
    assert len(pick_tasks) == 1
    assert pick_tasks[0]["from_location_code"] == suggested_code

    pick_res = client.post(
        "/outbound/pick/confirm",
        json={
            "task_id": pick_tasks[0]["id"],
            "picked_qty": 25,
            "operator_id": "op-pick",
        },
    )
    assert pick_res.status_code == 200
    assert pick_res.json()["order"]["status"] == "PICKED"

    disp_res = client.post(
        f"/outbound/orders/{so_id}/dispatch",
        json={"operator_id": "op-disp"},
    )
    assert disp_res.status_code == 200
    assert disp_res.json()["order"]["status"] == "DISPATCHED"
    assert disp_res.json()["total_dispatched_qty"] == 25

    kpi_res = client.get("/kpi/summary", params={"expiry_window_days": 30})
    assert kpi_res.status_code == 200
    kpi = kpi_res.json()
    assert kpi["ledger_balanced"] is True
    assert kpi["inventory_accuracy_pct"] == 100.0
    assert kpi["order_fill_rate_pct"] == 100.0
    assert kpi["total_storage_bins"] == 20
    assert kpi["occupied_storage_bins"] == 1
    assert kpi["space_utilization_pct"] > 0
    assert len(kpi["near_expiry_alerts"]) == 1
    assert kpi["near_expiry_alerts"][0]["sku"] == "SKU-MLK-001"
    assert kpi["near_expiry_alerts"][0]["qty_on_hand"] == 15

    rec_res = client.get("/inventory/reconcile")
    assert rec_res.status_code == 200
    assert rec_res.json()["is_balanced"] is True
