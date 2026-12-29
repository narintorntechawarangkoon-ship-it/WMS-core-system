from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import httpx
import pandas as pd
import streamlit as st

from engine.barcode_service import ScanPayloadType
from ui.components.scanner import render_barcode_scanner


def _resolve_default_api_url() -> str:
    try:
        secret_url = st.secrets.get("API_BASE_URL") or st.secrets.get("WMS_API_URL")
        if isinstance(secret_url, str) and secret_url.strip():
            return secret_url.strip()
    except Exception:
        pass
    return os.getenv("API_BASE_URL") or os.getenv("WMS_API_URL") or "http://127.0.0.1:8000"


st.set_page_config(
    page_title="WMS Core System",
    layout="wide",
)


def _api_request(
    method: str,
    base_url: str,
    path: str,
    *,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
) -> tuple[bool, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.request(method, url, params=params, json=json_body)
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except Exception:
                detail = response.text
            return False, f"HTTP {response.status_code}: {detail}"
        return True, response.json()
    except httpx.HTTPError as exc:
        return False, f"Connection error: {exc}"


def _api_fetch_pdf(
    base_url: str,
    path: str,
    *,
    params: Optional[dict[str, Any]] = None,
) -> tuple[bool, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    try:
        with httpx.Client(timeout=20.0) as client:
            response = client.get(url, params=params)
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except Exception:
                detail = response.text
            return False, f"HTTP {response.status_code}: {detail}"
        return True, response.content
    except httpx.HTTPError as exc:
        return False, f"Connection error: {exc}"


st.title("WMS Core System — Warehouse Operations & KPI Console")

with st.sidebar:
    st.header("Connection & Operator")
    api_url = st.text_input("FastAPI Base URL", value=_resolve_default_api_url())
    operator_id = st.text_input("Operator ID", value="op-01")
    supervisor_id = st.text_input("Supervisor ID", value="sup-01")

    ok_health, health_data = _api_request("GET", api_url, "/health")
    if ok_health:
        st.success("API Connected")
    else:
        st.error(f"API Offline ({health_data})")

    if st.button("Initialize / Seed Demo Data", use_container_width=True):
        ok_seed, seed_res = _api_request("POST", api_url, "/seed")
        if ok_seed:
            st.success(f"Seeded: {seed_res}")
            st.rerun()
        else:
            st.error(str(seed_res))

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    [
        "KPI Dashboard & Alerts",
        "Inbound & Putaway",
        "Inventory & Ledger Explorer",
        "Outbound Picking & Dispatch",
        "Blind Cycle Count",
    ]
)

with tab1:
    st.subheader("Warehouse KPI Summary & Near-Expiry Alerts (30 Days)")
    expiry_days = st.slider("Near-Expiry Alert Window (days)", min_value=7, max_value=90, value=30)
    ok_kpi, kpi = _api_request("GET", api_url, "/kpi/summary", params={"expiry_window_days": expiry_days})

    if not ok_kpi:
        st.warning(str(kpi))
    else:
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Inventory Accuracy", f"{kpi['inventory_accuracy_pct']:.2f}%")
        c2.metric("Space Utilization (Vol)", f"{kpi['space_utilization_pct']:.2f}%")
        c3.metric("Bin Occupancy", f"{kpi['bin_occupancy_pct']:.2f}%", f"{kpi['occupied_storage_bins']}/{kpi['total_storage_bins']} bins")
        c4.metric("Order Fill Rate", f"{kpi['order_fill_rate_pct']:.2f}%", f"{kpi['dispatched_orders']}/{kpi['total_outbound_orders']} dispatched")
        c5.metric("Ledger Status", "BALANCED" if kpi["ledger_balanced"] else "DRIFT")

        st.markdown("### Storage Bin Utilization")
        bin_rows = kpi.get("bin_utilizations", [])
        if bin_rows:
            bin_df = pd.DataFrame(bin_rows)
            chart_df = bin_df.set_index("location_code")[["weight_pct", "volume_pct"]]
            st.bar_chart(chart_df)
            st.dataframe(bin_df, use_container_width=True, hide_index=True)
        else:
            st.info("No active storage bins found. Click 'Initialize / Seed Demo Data' in the sidebar.")

        st.markdown(f"### Near-Expiry Alerts (<= {expiry_days} days)")
        alerts = kpi.get("near_expiry_alerts", [])
        if alerts:
            st.dataframe(pd.DataFrame(alerts), use_container_width=True, hide_index=True)
        else:
            st.success("No items expiring within the selected window.")

with tab2:
    st.subheader("Inbound Receiving, Directed Putaway & Label Printing")
    ok_items, items_data = _api_request("GET", api_url, "/items")
    ok_locs, locs_data = _api_request("GET", api_url, "/locations")
    items_list = items_data if ok_items else []
    locs_list = locs_data if ok_locs else []
    sku_options = [item["sku"] for item in items_list]
    sku_to_item = {item["sku"]: item for item in items_list}
    barcode_to_sku = {item["barcode"]: item["sku"] for item in items_list}
    receiving_locs = [loc["code"] for loc in locs_list if loc["location_type"] == "RECEIVING"]
    storage_locs = [loc["code"] for loc in locs_list if loc["location_type"] == "STORAGE"]

    inbound_scan = render_barcode_scanner(
        key_prefix="inbound",
        label="Inbound Barcode / QR Scanner",
    )
    scanned_sku: Optional[str] = None
    scanned_lot: Optional[str] = None
    scanned_expiry: Optional[date] = None
    scanned_location: Optional[str] = None

    if inbound_scan is not None:
        if inbound_scan.payload_type == ScanPayloadType.LOT_QR:
            scanned_sku = inbound_scan.sku
            scanned_lot = inbound_scan.lot_no
            scanned_expiry = inbound_scan.expiry_date
        elif inbound_scan.payload_type == ScanPayloadType.LOCATION:
            scanned_location = inbound_scan.location_code
        else:
            code = inbound_scan.item_code or ""
            scanned_sku = barcode_to_sku.get(code, code if code in sku_to_item else None)

    col_in1, col_in2 = st.columns(2)
    with col_in1:
        st.markdown("#### 1. Create Inbound Order (ASN/PO)")
        with st.form("create_inbound_form"):
            po_no = st.text_input("Order No", value="PO-2026-0001")
            supplier_name = st.text_input("Supplier Name", value="Default Supplier")
            default_idx = sku_options.index(scanned_sku) if scanned_sku in sku_options else 0
            in_sku = st.selectbox("SKU", options=sku_options or [""], index=default_idx)
            in_qty = st.number_input("Expected Qty", min_value=1, value=20, step=1)
            submit_po = st.form_submit_button("Create Inbound Order")
            if submit_po and in_sku:
                ok_po, po_res = _api_request(
                    "POST",
                    api_url,
                    "/inbound/orders",
                    json_body={
                        "order_no": po_no,
                        "supplier_name": supplier_name,
                        "lines": [{"sku": in_sku, "qty_expected": int(in_qty)}],
                    },
                )
                if ok_po:
                    st.success(f"Created Inbound Order ID={po_res['id']} ({po_res['order_no']})")
                else:
                    st.error(str(po_res))

    with col_in2:
        st.markdown("#### 2. Receive Goods at Receiving Dock")
        ok_in_orders, in_orders = _api_request("GET", api_url, "/inbound/orders")
        in_order_options = {f"#{o['id']} - {o['order_no']} ({o['status']})": o for o in (in_orders if ok_in_orders else [])}
        with st.form("receive_goods_form"):
            selected_po_label = st.selectbox("Inbound Order", options=list(in_order_options.keys()) or [""])
            rcv_sku_idx = sku_options.index(scanned_sku) if scanned_sku in sku_options else 0
            rcv_sku = st.selectbox("SKU to Receive", options=sku_options or [""], index=rcv_sku_idx)
            rcv_qty = st.number_input("Receive Qty", min_value=1, value=20, step=1)
            rcv_lot = st.text_input("Lot No", value=scanned_lot or "LOT-2026-01")
            has_expiry = st.checkbox("Has Expiry Date", value=True)
            rcv_expiry = st.date_input("Expiry Date", value=scanned_expiry or (date.today() + timedelta(days=25)))
            rcv_loc = st.selectbox("Receiving Dock", options=receiving_locs or ["A-00-RCV-L01-B01"])
            submit_rcv = st.form_submit_button("Confirm Receipt")
            if submit_rcv and selected_po_label in in_order_options:
                po_obj = in_order_options[selected_po_label]
                ok_rcv, rcv_res = _api_request(
                    "POST",
                    api_url,
                    "/inbound/receive",
                    json_body={
                        "order_id": po_obj["id"],
                        "sku": rcv_sku,
                        "qty": int(rcv_qty),
                        "lot_no": rcv_lot,
                        "expiry_date": rcv_expiry.isoformat() if has_expiry else None,
                        "receiving_location_code": rcv_loc,
                        "operator_id": operator_id,
                    },
                )
                if ok_rcv:
                    task_info = rcv_res["putaway_task"]
                    st.session_state["last_received_label"] = {
                        "sku": rcv_sku,
                        "lot_no": rcv_lot,
                        "location_code": task_info.get("suggested_location_code") or rcv_loc,
                        "qty_text": f"{int(rcv_qty)} {sku_to_item.get(rcv_sku, {}).get('uom', 'EA')}",
                        "mfg_date": date.today().isoformat(),
                        "exp_date": rcv_expiry.isoformat() if has_expiry else "",
                    }
                    st.success(
                        f"Received! Putaway Task #{task_info['id']} created. "
                        f"Suggested Bin: {task_info.get('suggested_location_code') or 'Manual selection'}"
                    )
                else:
                    st.error(str(rcv_res))

    if "last_received_label" in st.session_state:
        lbl = st.session_state["last_received_label"]
        ok_pdf, pdf_bytes = _api_fetch_pdf(api_url, "/api/labels/carton", params=lbl)
        if ok_pdf:
            st.download_button(
                label=f"ดาวน์โหลดฉลาก PDF ({lbl['sku']} / {lbl['lot_no']})",
                data=pdf_bytes,
                file_name=f"carton_{lbl['sku']}_{lbl['lot_no']}.pdf",
                mime="application/pdf",
            )

    st.markdown("#### 3. Directed Putaway Tasks")
    ok_put_tasks, put_tasks = _api_request("GET", api_url, "/inbound/putaway/tasks", params={"status_filter": "OPEN"})
    open_put_tasks = put_tasks if ok_put_tasks else []
    if open_put_tasks:
        st.dataframe(pd.DataFrame(open_put_tasks), use_container_width=True, hide_index=True)
        task_map = {f"#{t['id']} {t['task_no']} | {t['sku']} x{t['qty_expected']} (Lot {t['lot_no']})": t for t in open_put_tasks}
        selected_put_label = st.selectbox("Select Putaway Task", options=list(task_map.keys()))
        sel_task = task_map[selected_put_label]

        col_s1, col_s2, col_s3 = st.columns(3)
        with col_s1:
            if st.button("Suggest Optimal Bin"):
                ok_sug, sug = _api_request(
                    "GET",
                    api_url,
                    "/inbound/putaway/suggest",
                    params={"item_id": sel_task["item_id"], "qty": sel_task["qty_expected"]},
                )
                if ok_sug:
                    st.success(f"Suggested Bin: {sug['code']} (Max {sug['max_weight_kg']}kg / {sug['max_volume_m3']}m3)")
                else:
                    st.error(str(sug))
        with col_s2:
            preferred_bin = scanned_location if scanned_location in storage_locs else sel_task.get("to_location_code")
            bin_idx = storage_locs.index(preferred_bin) if preferred_bin in storage_locs else 0
            target_bin = st.selectbox("Target Storage Bin", options=storage_locs or [""], index=bin_idx)
            if st.button("Confirm Putaway", type="primary"):
                ok_cp, cp_res = _api_request(
                    "POST",
                    api_url,
                    "/inbound/putaway/confirm",
                    json_body={
                        "task_id": sel_task["id"],
                        "target_location_code": target_bin,
                        "operator_id": operator_id,
                    },
                )
                if ok_cp:
                    st.success(f"Putaway completed to {target_bin}!")
                    st.rerun()
                else:
                    st.error(str(cp_res))
        with col_s3:
            ok_tp, task_pdf = _api_fetch_pdf(
                api_url,
                "/api/labels/carton",
                params={
                    "sku": sel_task["sku"],
                    "lot_no": sel_task.get("lot_no") or "DEFAULT",
                    "location_code": target_bin or (sel_task.get("to_location_code") or "-"),
                    "qty_text": f"{sel_task['qty_expected']} EA",
                },
            )
            if ok_tp:
                st.download_button(
                    label="ดาวน์โหลดฉลาก PDF ของงานนี้",
                    data=task_pdf,
                    file_name=f"carton_{sel_task['sku']}_{sel_task.get('lot_no') or 'DEFAULT'}.pdf",
                    mime="application/pdf",
                )
    else:
        st.info("No open putaway tasks.")

with tab3:
    st.subheader("Inventory Balances, Ledger Explorer & Label Printing")
    f1, f2, f3 = st.columns(3)
    filter_sku = f1.text_input("Filter SKU", value="")
    filter_loc = f2.text_input("Filter Location Code", value="")
    filter_lot = f3.text_input("Filter Lot No", value="")

    bal_params: dict[str, Any] = {}
    if filter_sku.strip():
        bal_params["sku"] = filter_sku.strip()
    if filter_loc.strip():
        bal_params["location_code"] = filter_loc.strip()
    if filter_lot.strip():
        bal_params["lot_no"] = filter_lot.strip()

    ok_bal, balances = _api_request("GET", api_url, "/inventory/balances", params=bal_params)
    if ok_bal and balances:
        st.dataframe(pd.DataFrame(balances), use_container_width=True, hide_index=True)

        lbl_col1, lbl_col2 = st.columns(2)
        with lbl_col1:
            bal_map = {
                f"{b['sku']} | Lot {b['lot_no']} | {b['location_code']} (OnHand={b['qty_on_hand']})": b
                for b in balances
            }
            sel_bal_label = st.selectbox("เลือกสต็อกเพื่อพิมพ์ฉลากสินค้า (Carton PDF)", options=list(bal_map.keys()))
            sel_bal = bal_map[sel_bal_label]
            ok_c_pdf, c_pdf = _api_fetch_pdf(
                api_url,
                "/api/labels/carton",
                params={
                    "sku": sel_bal["sku"],
                    "lot_no": sel_bal["lot_no"],
                    "location_code": sel_bal["location_code"],
                    "qty_text": f"{sel_bal['qty_on_hand']} EA",
                    "exp_date": sel_bal.get("expiry_date") or "",
                },
            )
            if ok_c_pdf:
                st.download_button(
                    label="ดาวน์โหลดฉลาก PDF (Carton Label)",
                    data=c_pdf,
                    file_name=f"carton_{sel_bal['sku']}_{sel_bal['lot_no']}.pdf",
                    mime="application/pdf",
                )
        with lbl_col2:
            selected_loc_labels = st.multiselect(
                "เลือกพิกัดชั้นวางเพื่อพิมพ์ฉลาก PDF (Location Labels)",
                options=storage_locs,
                default=storage_locs[:5] if storage_locs else [],
            )
            if selected_loc_labels:
                ok_l_pdf, l_pdf = _api_fetch_pdf(
                    api_url,
                    "/api/labels/locations",
                    params={"location_codes": ",".join(selected_loc_labels)},
                )
                if ok_l_pdf:
                    st.download_button(
                        label=f"ดาวน์โหลดฉลาก PDF ({len(selected_loc_labels)} พิกัด)",
                        data=l_pdf,
                        file_name="warehouse_location_labels.pdf",
                        mime="application/pdf",
                    )
    elif ok_bal:
        st.info("No matching stock balances found.")
    else:
        st.error(str(balances))

    col_trf, col_rec = st.columns([2, 1])
    with col_trf:
        with st.expander("Bin-to-Bin Storage Transfer"):
            with st.form("transfer_form"):
                t_sku = st.selectbox("SKU", options=sku_options or [""], key="trf_sku")
                t_lot = st.text_input("Lot No", value="LOT-2026-01", key="trf_lot")
                t_from = st.selectbox("From Storage Bin", options=storage_locs or [""], key="trf_from")
                t_to = st.selectbox("To Storage Bin", options=storage_locs or [""], key="trf_to")
                t_qty = st.number_input("Transfer Qty", min_value=1, value=1, step=1, key="trf_qty")
                if st.form_submit_button("Execute Transfer") and t_sku in sku_to_item:
                    ok_trf, trf_res = _api_request(
                        "POST",
                        api_url,
                        "/inventory/transfer",
                        json_body={
                            "item_id": sku_to_item[t_sku]["id"],
                            "lot_no": t_lot,
                            "from_loc": t_from,
                            "to_loc": t_to,
                            "qty": int(t_qty),
                            "operator_id": operator_id,
                        },
                    )
                    if ok_trf:
                        st.success(f"Transferred {t_qty} of {t_sku} from {t_from} -> {t_to}")
                        st.rerun()
                    else:
                        st.error(str(trf_res))

    with col_rec:
        if st.button("Run Ledger Reconciliation", use_container_width=True):
            ok_rec, rec_res = _api_request("GET", api_url, "/inventory/reconcile")
            if ok_rec and rec_res["is_balanced"]:
                st.success(f"100% Balanced ({rec_res['checked_keys']} ledger keys verified)")
            elif ok_rec:
                st.error(f"Discrepancies found: {rec_res['discrepancies']}")
            else:
                st.error(str(rec_res))

    st.markdown("### Append-Only StockMovement Ledger")
    mv_params: dict[str, Any] = {"limit": 200}
    if filter_sku.strip():
        mv_params["sku"] = filter_sku.strip()
    ok_mv, movements = _api_request("GET", api_url, "/inventory/movements", params=mv_params)
    if ok_mv and movements:
        st.dataframe(pd.DataFrame(movements), use_container_width=True, hide_index=True)
    elif ok_mv:
        st.info("No stock movements recorded yet.")
    else:
        st.error(str(movements))

with tab4:
    st.subheader("Outbound FEFO Allocation, Pick Path & Dispatch")
    pick_scan = render_barcode_scanner(
        key_prefix="outbound_pick",
        label="Picking Verification Scanner (Scan Bin / SKU / Lot QR)",
    )

    col_o1, col_o2 = st.columns(2)
    with col_o1:
        st.markdown("#### 1. Create Outbound Order")
        with st.form("create_outbound_form"):
            so_no = st.text_input("Sales Order No", value="SO-2026-0001")
            customer_name = st.text_input("Customer Name", value="Retail Partner")
            out_sku = st.selectbox("SKU", options=sku_options or [""], key="out_sku")
            out_qty = st.number_input("Order Qty", min_value=1, value=10, step=1)
            if st.form_submit_button("Create Outbound Order") and out_sku:
                ok_so, so_res = _api_request(
                    "POST",
                    api_url,
                    "/outbound/orders",
                    json_body={
                        "order_no": so_no,
                        "customer_name": customer_name,
                        "lines": [{"sku": out_sku, "qty_ordered": int(out_qty)}],
                    },
                )
                if ok_so:
                    st.success(f"Created Outbound Order #{so_res['id']} ({so_res['order_no']})")
                    st.rerun()
                else:
                    st.error(str(so_res))

    with col_o2:
        st.markdown("#### 2. Allocate (FEFO) & Dispatch")
        ok_out_orders, out_orders = _api_request("GET", api_url, "/outbound/orders")
        out_list = out_orders if ok_out_orders else []
        if out_list:
            order_map = {f"#{o['id']} - {o['order_no']} ({o['status']})": o for o in out_list}
            selected_so_label = st.selectbox("Select Outbound Order", options=list(order_map.keys()))
            sel_so = order_map[selected_so_label]

            b1, b2 = st.columns(2)
            with b1:
                if st.button("Allocate Stock (FEFO)", use_container_width=True):
                    ok_al, al_res = _api_request(
                        "POST",
                        api_url,
                        f"/outbound/orders/{sel_so['id']}/allocate",
                        json_body={"operator_id": operator_id},
                    )
                    if ok_al:
                        st.success(f"Order status: {al_res['status']} ({len(al_res['pick_tasks'])} pick tasks)")
                        st.rerun()
                    else:
                        st.error(str(al_res))
            with b2:
                if st.button("Dispatch Order", type="primary", use_container_width=True):
                    ok_dp, dp_res = _api_request(
                        "POST",
                        api_url,
                        f"/outbound/orders/{sel_so['id']}/dispatch",
                        json_body={"operator_id": operator_id},
                    )
                    if ok_dp:
                        st.success(f"Dispatched {dp_res['total_dispatched_qty']} units!")
                        st.rerun()
                    else:
                        st.error(str(dp_res))

            st.markdown("#### 3. Optimized Pick Path (Zone -> Aisle -> Rack -> Level -> Bin)")
            ok_pl, pick_list = _api_request("GET", api_url, f"/outbound/orders/{sel_so['id']}/pick-list")
            if ok_pl and pick_list:
                st.dataframe(pd.DataFrame(pick_list), use_container_width=True, hide_index=True)
                open_picks = [t for t in pick_list if t["status"] == "OPEN"]
                if open_picks:
                    pick_labels = [
                        f"#{t['id']} | {t['from_location_code']} | {t['sku']} (Lot {t['lot_no']}) target={t['qty_expected']}"
                        for t in open_picks
                    ]
                    pick_map = dict(zip(pick_labels, open_picks))
                    default_pick_idx = 0
                    if pick_scan is not None:
                        for idx, t in enumerate(open_picks):
                            if (
                                (pick_scan.location_code and t["from_location_code"] == pick_scan.location_code)
                                or (pick_scan.sku and t["sku"] == pick_scan.sku)
                                or (pick_scan.item_code and t["barcode"] == pick_scan.item_code)
                            ):
                                default_pick_idx = idx
                                break

                    sel_pick_label = st.selectbox(
                        "Pick Task to Confirm",
                        options=pick_labels,
                        index=default_pick_idx,
                    )
                    sel_pick = pick_map[sel_pick_label]
                    picked_qty = st.number_input(
                        "Actual Picked Qty (lower triggers Short-Pick)",
                        min_value=0,
                        max_value=int(sel_pick["qty_expected"]),
                        value=int(sel_pick["qty_expected"]),
                        step=1,
                    )
                    if st.button("Confirm Pick"):
                        ok_pk, pk_res = _api_request(
                            "POST",
                            api_url,
                            "/outbound/pick/confirm",
                            json_body={
                                "task_id": sel_pick["id"],
                                "picked_qty": int(picked_qty),
                                "operator_id": operator_id,
                            },
                        )
                        if ok_pk:
                            st.success(
                                f"Pick recorded: Task={pk_res['task']['status']}, Order={pk_res['order']['status']}"
                            )
                            st.rerun()
                        else:
                            st.error(str(pk_res))
            elif ok_pl:
                st.info("No pick tasks yet. Click 'Allocate Stock (FEFO)' first.")
        else:
            st.info("No outbound orders created yet.")

with tab5:
    st.subheader("Blind Cycle Count & Supervisor Variance Approval")
    cc_scan = render_barcode_scanner(
        key_prefix="cycle_count",
        label="Cycle Count Location / Item Scanner",
    )
    cc_col1, cc_col2 = st.columns(2)

    with cc_col1:
        st.markdown("#### Operator View — Blind Count (System Qty Hidden)")
        cc_default_loc_idx = 0
        if cc_scan is not None and cc_scan.location_code in storage_locs:
            cc_default_loc_idx = storage_locs.index(cc_scan.location_code)

        with st.form("create_cc_form"):
            cc_loc = st.selectbox(
                "Location to Count",
                options=storage_locs or [""],
                index=cc_default_loc_idx,
                key="cc_loc",
            )
            if st.form_submit_button("Generate Blind Count Task"):
                ok_cc, cc_res = _api_request(
                    "POST",
                    api_url,
                    "/cycle-counts/tasks",
                    json_body={"location_code": cc_loc},
                )
                if ok_cc:
                    st.success(f"Created {len(cc_res)} blind count task(s) for {cc_loc}")
                    st.rerun()
                else:
                    st.error(str(cc_res))

        ok_open_cc, open_cc_tasks = _api_request("GET", api_url, "/cycle-counts/tasks/open")
        open_cc_list = open_cc_tasks if ok_open_cc else []
        if open_cc_list:
            st.dataframe(pd.DataFrame(open_cc_list), use_container_width=True, hide_index=True)
            cc_labels = [
                f"#{t['task_id']} {t['count_no']} | {t['location_code']} | {t['sku']} (Lot {t['lot_no']})"
                for t in open_cc_list
            ]
            cc_map = dict(zip(cc_labels, open_cc_list))
            default_cc_idx = 0
            if cc_scan is not None:
                for idx, t in enumerate(open_cc_list):
                    if (
                        (cc_scan.location_code and t["location_code"] == cc_scan.location_code)
                        or (cc_scan.sku and t["sku"] == cc_scan.sku)
                        or (cc_scan.item_code and t["barcode"] == cc_scan.item_code)
                    ):
                        default_cc_idx = idx
                        break

            sel_cc_label = st.selectbox(
                "Select Open Blind Task",
                options=cc_labels,
                index=default_cc_idx,
            )
            sel_cc = cc_map[sel_cc_label]
            counted_qty = st.number_input("Physical Counted Qty", min_value=0, value=0, step=1)
            if st.button("Submit Physical Count"):
                ok_sub, sub_res = _api_request(
                    "POST",
                    api_url,
                    f"/cycle-counts/tasks/{sel_cc['task_id']}/submit",
                    json_body={"counted_qty": int(counted_qty), "operator_id": operator_id},
                )
                if ok_sub:
                    st.success(
                        f"Submitted! Status={sub_res['status']}, Variance={sub_res['variance']}"
                    )
                    st.rerun()
                else:
                    st.error(str(sub_res))
        else:
            st.info("No open blind count tasks.")

    with cc_col2:
        st.markdown("#### Supervisor View — Pending Variance Approvals")
        ok_pend, pending_list = _api_request("GET", api_url, "/cycle-counts/tasks/pending-approval")
        pend_tasks = pending_list if ok_pend else []
        if pend_tasks:
            st.dataframe(pd.DataFrame(pend_tasks), use_container_width=True, hide_index=True)
            pend_map = {
                f"#{t['task_id']} {t['count_no']} | {t['location_code']} | {t['sku']} | Var={t['variance']:+d}": t
                for t in pend_tasks
            }
            sel_pend_label = st.selectbox("Select Variance to Approve", options=list(pend_map.keys()))
            sel_pend = pend_map[sel_pend_label]
            if st.button("Approve Variance & Adjust Ledger", type="primary"):
                ok_app, app_res = _api_request(
                    "POST",
                    api_url,
                    f"/cycle-counts/tasks/{sel_pend['task_id']}/approve",
                    json_body={"supervisor_id": supervisor_id},
                )
                if ok_app:
                    st.success(f"Approved! Task {app_res['task']['count_no']} adjusted and completed.")
                    st.rerun()
                else:
                    st.error(str(app_res))
        else:
            st.info("No pending variance approvals.")
