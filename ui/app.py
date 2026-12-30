from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pandas as pd
import streamlit as st
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from engine.allocation_service import allocate_order, create_outbound_order
from engine.barcode_service import ScanPayloadType
from engine.cycle_count_service import (
    approve_count_variance,
    create_count_task,
    list_blind_open_tasks,
    list_pending_approval_tasks,
    submit_count,
)
from engine.database import create_db_engine, get_database_url, init_db, reset_database
from engine.exceptions import WMSDomainError
from engine.inbound_service import (
    confirm_putaway,
    create_inbound_order,
    receive_goods,
    suggest_putaway_bin,
)
from engine.inventory_service import reconcile_ledger, transfer_stock
from engine.kpi_service import calculate_kpi_summary
from engine.label_service import generate_carton_label_pdf, generate_location_label_pdf
from engine.master_data_service import (
    create_item,
    create_location,
    generate_storage_bins,
)
from engine.models import (
    InboundOrder,
    InboundOrderLine,
    InventoryBalance,
    Item,
    Location,
    LocationType,
    OutboundOrder,
    OutboundOrderLine,
    StockMovement,
    TaskStatus,
    TaskType,
    WarehouseTask,
)
from engine.outbound_service import confirm_pick, dispatch_order, get_optimized_pick_list
from engine.seed import seed_data
from ui.components.scanner import render_barcode_scanner


def _bootstrap_database_env_from_streamlit_secrets() -> None:
    try:
        secret_db = st.secrets.get("DATABASE_URL")
        if isinstance(secret_db, str) and secret_db.strip():
            os.environ["DATABASE_URL"] = secret_db.strip()
        else:
            db_section = st.secrets.get("database")
            if isinstance(db_section, Mapping):
                nested = db_section.get("url") or db_section.get("DATABASE_URL")
                if isinstance(nested, str) and nested.strip():
                    os.environ["DATABASE_URL"] = nested.strip()
        secret_ssl = st.secrets.get("DB_SSLMODE")
        if isinstance(secret_ssl, str) and secret_ssl.strip():
            os.environ["DB_SSLMODE"] = secret_ssl.strip()
    except Exception:
        pass


@st.cache_resource
def _get_initialized_engine(database_url: str):
    db_engine = create_db_engine(database_url)
    init_db(db_engine)
    return db_engine


st.set_page_config(
    page_title="WMS Core System",
    layout="wide",
)

_bootstrap_database_env_from_streamlit_secrets()
resolved_db_url = get_database_url()
db_engine = _get_initialized_engine(resolved_db_url)
db_dialect = db_engine.dialect.name.upper()

st.title("WMS Core System — Warehouse Operations & KPI Console")

with st.sidebar:
    st.header("Database & Operator")
    if db_dialect == "POSTGRESQL":
        st.success("Database: PostgreSQL (Cloud Ready)")
    else:
        st.info(f"Database: {db_dialect} (Local)")

    operator_id = st.text_input("Operator ID", value="op-01")
    supervisor_id = st.text_input("Supervisor ID", value="sup-01")

    if st.button("สร้างข้อมูลจำลอง (Seed Demo Data)", use_container_width=True, type="primary"):
        try:
            with Session(db_engine) as session:
                seed_res = seed_data(session)
            st.success(
                f"Seed สำเร็จ: Locations +{seed_res['locations_created']}, "
                f"SKUs +{seed_res['items_created']}"
            )
            st.rerun()
        except (WMSDomainError, IntegrityError, Exception) as exc:
            st.error(f"Seed failed: {exc}")

    st.divider()
    st.subheader("Danger Zone: Reset System")
    confirm_reset = st.checkbox(
        "ยืนยันต้องการล้างข้อมูลทั้งหมดเริ่มใหม่จาก 0",
        value=False,
        key="confirm_reset_db",
    )
    reseed_after_reset = st.checkbox(
        "สร้างรายการสินค้า (SKU) และพิกัดคลัง (Location) ตั้งต้นให้ทันที",
        value=True,
        key="reseed_after_reset_db",
    )
    if st.button(
        "Reset Database Now",
        disabled=not confirm_reset,
        use_container_width=True,
    ):
        try:
            reset_database(reseed=reseed_after_reset, db_engine=db_engine)
            for stale_key in (
                "last_received_label",
                "inbound_last_scan",
                "outbound_pick_last_scan",
                "cycle_count_last_scan",
                "confirm_reset_db",
            ):
                st.session_state.pop(stale_key, None)
            st.success("รีเซ็ตฐานข้อมูลเรียบร้อยแล้ว")
            st.rerun()
        except Exception as exc:
            st.error(f"Reset failed: {exc}")

with Session(db_engine) as master_session:
    items_list = list(master_session.exec(select(Item).order_by(Item.sku)).all())
    locs_list = list(
        master_session.exec(
            select(Location)
            .where(Location.is_active == True)  # noqa: E712
            .order_by(Location.code)
        ).all()
    )

sku_options = [item.sku for item in items_list]
sku_to_item = {item.sku: item for item in items_list}
item_id_to_item = {item.id: item for item in items_list if item.id is not None}
barcode_to_sku = {item.barcode: item.sku for item in items_list}
loc_id_to_code = {loc.id: loc.code for loc in locs_list if loc.id is not None}
receiving_locs = [loc.code for loc in locs_list if loc.location_type == LocationType.RECEIVING]
storage_locs = [loc.code for loc in locs_list if loc.location_type == LocationType.STORAGE]

tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    [
        "KPI Dashboard & Alerts",
        "Inbound & Putaway",
        "Inventory & Ledger Explorer",
        "Outbound Picking & Dispatch",
        "Blind Cycle Count",
        "Master Data",
    ]
)

with tab1:
    st.subheader("Warehouse KPI Summary & Near-Expiry Alerts (30 Days)")
    expiry_days = st.slider("Near-Expiry Alert Window (days)", min_value=7, max_value=90, value=30)
    with Session(db_engine) as session:
        kpi = calculate_kpi_summary(session, expiry_window_days=expiry_days)

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Inventory Accuracy", f"{kpi.inventory_accuracy_pct:.2f}%")
    c2.metric("Space Utilization (Vol)", f"{kpi.space_utilization_pct:.2f}%")
    c3.metric(
        "Bin Occupancy",
        f"{kpi.bin_occupancy_pct:.2f}%",
        f"{kpi.occupied_storage_bins}/{kpi.total_storage_bins} bins",
    )
    c4.metric(
        "Order Fill Rate",
        f"{kpi.order_fill_rate_pct:.2f}%",
        f"{kpi.dispatched_orders}/{kpi.total_outbound_orders} dispatched",
    )
    c5.metric("Ledger Status", "BALANCED" if kpi.ledger_balanced else "DRIFT")

    st.markdown("### Storage Bin Utilization")
    if kpi.bin_utilizations:
        bin_df = pd.DataFrame([asdict(b) for b in kpi.bin_utilizations])
        chart_df = bin_df.set_index("location_code")[["weight_pct", "volume_pct"]]
        st.bar_chart(chart_df)
        st.dataframe(bin_df, use_container_width=True, hide_index=True)
    else:
        st.info("ยังไม่มีข้อมูล Storage Bin กรุณากดปุ่ม 'สร้างข้อมูลจำลอง (Seed Demo Data)' ที่แถบ Sidebar ด้านซ้าย")

    st.markdown(f"### Near-Expiry Alerts (<= {expiry_days} days)")
    if kpi.near_expiry_alerts:
        alert_df = pd.DataFrame([asdict(a) for a in kpi.near_expiry_alerts])
        st.dataframe(alert_df, use_container_width=True, hide_index=True)
    else:
        st.success("No items expiring within the selected window.")

with tab2:
    st.subheader("Inbound Receiving, Directed Putaway & Label Printing")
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
                try:
                    with Session(db_engine) as session:
                        po_obj = create_inbound_order(
                            session,
                            order_no=po_no,
                            supplier_name=supplier_name,
                            lines=[{"sku": in_sku, "qty_expected": int(in_qty)}],
                        )
                    st.success(f"Created Inbound Order ID={po_obj.id} ({po_obj.order_no})")
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))

    with col_in2:
        st.markdown("#### 2. Receive Goods at Receiving Dock")
        with Session(db_engine) as session:
            in_orders = list(session.exec(select(InboundOrder).order_by(InboundOrder.id.desc())).all())
        in_order_options = {
            f"#{o.id} - {o.order_no} ({o.status.value})": o
            for o in in_orders
            if o.id is not None
        }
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
                assert po_obj.id is not None
                try:
                    with Session(db_engine) as session:
                        rcv_res = receive_goods(
                            session,
                            order_id=po_obj.id,
                            sku=rcv_sku,
                            qty=int(rcv_qty),
                            lot_no=rcv_lot,
                            expiry_date=rcv_expiry if has_expiry else None,
                            receiving_location_code=rcv_loc,
                            operator_id=operator_id,
                        )
                        suggested_code = (
                            loc_id_to_code.get(rcv_res.putaway_task.to_location_id)
                            if rcv_res.putaway_task.to_location_id is not None
                            else None
                        )
                    matched_item = sku_to_item.get(rcv_sku)
                    st.session_state["last_received_label"] = {
                        "item_name": matched_item.name if matched_item else rcv_sku,
                        "sku": rcv_sku,
                        "lot_no": rcv_lot,
                        "location_code": suggested_code or rcv_loc,
                        "qty_text": f"{int(rcv_qty)} {matched_item.uom if matched_item else 'EA'}",
                        "mfg_date": date.today().isoformat(),
                        "exp_date": rcv_expiry.isoformat() if has_expiry else "",
                    }
                    st.success(
                        f"Received! Putaway Task #{rcv_res.putaway_task.id} created. "
                        f"Suggested Bin: {suggested_code or 'Manual selection'}"
                    )
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))

    if "last_received_label" in st.session_state:
        lbl = st.session_state["last_received_label"]
        pdf_bytes = generate_carton_label_pdf(
            item_name=lbl["item_name"],
            sku=lbl["sku"],
            lot_no=lbl["lot_no"],
            location_code=lbl["location_code"],
            qty_text=lbl["qty_text"],
            mfg_date=lbl["mfg_date"],
            exp_date=lbl["exp_date"] or None,
        )
        st.download_button(
            label=f"ดาวน์โหลดฉลาก PDF ({lbl['sku']} / {lbl['lot_no']})",
            data=pdf_bytes,
            file_name=f"carton_{lbl['sku']}_{lbl['lot_no']}.pdf",
            mime="application/pdf",
        )

    st.markdown("#### 3. Directed Putaway Tasks")
    with Session(db_engine) as session:
        open_put_tasks = list(
            session.exec(
                select(WarehouseTask)
                .where(
                    WarehouseTask.task_type == TaskType.PUTAWAY,
                    WarehouseTask.status == TaskStatus.OPEN,
                )
                .order_by(WarehouseTask.id.desc())
            ).all()
        )
    if open_put_tasks:
        put_rows = [
            {
                "id": t.id,
                "task_no": t.task_no,
                "sku": item_id_to_item[t.item_id].sku if t.item_id in item_id_to_item else "",
                "lot_no": t.lot_no,
                "qty_expected": t.qty_expected,
                "from_location_code": loc_id_to_code.get(t.from_location_id) if t.from_location_id else None,
                "to_location_code": loc_id_to_code.get(t.to_location_id) if t.to_location_id else None,
                "status": t.status.value,
            }
            for t in open_put_tasks
        ]
        st.dataframe(pd.DataFrame(put_rows), use_container_width=True, hide_index=True)
        task_map = {
            f"#{r['id']} {r['task_no']} | {r['sku']} x{r['qty_expected']} (Lot {r['lot_no']})": t
            for r, t in zip(put_rows, open_put_tasks)
        }
        selected_put_label = st.selectbox("Select Putaway Task", options=list(task_map.keys()))
        sel_task = task_map[selected_put_label]
        sel_item = item_id_to_item.get(sel_task.item_id)

        col_s1, col_s2, col_s3 = st.columns(3)
        with col_s1:
            if st.button("Suggest Optimal Bin"):
                try:
                    with Session(db_engine) as session:
                        sug = suggest_putaway_bin(session, sel_task.item_id, sel_task.qty_expected)
                    st.success(f"Suggested Bin: {sug.code} (Max {sug.max_weight_kg}kg / {sug.max_volume_m3}m3)")
                except WMSDomainError as exc:
                    st.error(str(exc))
        with col_s2:
            default_to_code = loc_id_to_code.get(sel_task.to_location_id) if sel_task.to_location_id else None
            preferred_bin = scanned_location if scanned_location in storage_locs else default_to_code
            bin_idx = storage_locs.index(preferred_bin) if preferred_bin in storage_locs else 0
            target_bin = st.selectbox("Target Storage Bin", options=storage_locs or [""], index=bin_idx)
            if st.button("Confirm Putaway", type="primary") and sel_task.id is not None:
                try:
                    with Session(db_engine) as session:
                        confirm_putaway(
                            session,
                            task_id=sel_task.id,
                            target_location_code=target_bin,
                            operator_id=operator_id,
                        )
                    st.success(f"Putaway completed to {target_bin}!")
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))
        with col_s3:
            if sel_item is not None:
                task_pdf = generate_carton_label_pdf(
                    item_name=sel_item.name,
                    sku=sel_item.sku,
                    lot_no=sel_task.lot_no or "DEFAULT",
                    location_code=target_bin or (default_to_code or "-"),
                    qty_text=f"{sel_task.qty_expected} {sel_item.uom}",
                )
                st.download_button(
                    label="ดาวน์โหลดฉลาก PDF ของงานนี้",
                    data=task_pdf,
                    file_name=f"carton_{sel_item.sku}_{sel_task.lot_no or 'DEFAULT'}.pdf",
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

    with Session(db_engine) as session:
        bal_stmt = (
            select(InventoryBalance, Item, Location)
            .join(Item, InventoryBalance.item_id == Item.id)
            .join(Location, InventoryBalance.location_id == Location.id)
            .where(InventoryBalance.qty_on_hand > 0)
            .order_by(Location.code, Item.sku, InventoryBalance.lot_no)
        )
        if filter_sku.strip():
            bal_stmt = bal_stmt.where(Item.sku == filter_sku.strip())
        if filter_loc.strip():
            bal_stmt = bal_stmt.where(Location.code == filter_loc.strip())
        if filter_lot.strip():
            bal_stmt = bal_stmt.where(InventoryBalance.lot_no == filter_lot.strip())

        balances = [
            {
                "sku": item.sku,
                "item_name": item.name,
                "uom": item.uom,
                "location_code": loc.code,
                "location_type": loc.location_type.value,
                "lot_no": bal.lot_no,
                "expiry_date": bal.expiry_date.isoformat() if bal.expiry_date else None,
                "qty_on_hand": bal.qty_on_hand,
                "qty_allocated": bal.qty_allocated,
                "available_qty": bal.available_qty,
            }
            for bal, item, loc in session.exec(bal_stmt).all()
        ]

    if balances:
        st.dataframe(pd.DataFrame(balances), use_container_width=True, hide_index=True)

        lbl_col1, lbl_col2 = st.columns(2)
        with lbl_col1:
            bal_map = {
                f"{b['sku']} | Lot {b['lot_no']} | {b['location_code']} (OnHand={b['qty_on_hand']})": b
                for b in balances
            }
            sel_bal_label = st.selectbox("เลือกสต็อกเพื่อพิมพ์ฉลากสินค้า (Carton PDF)", options=list(bal_map.keys()))
            sel_bal = bal_map[sel_bal_label]
            c_pdf = generate_carton_label_pdf(
                item_name=sel_bal["item_name"],
                sku=sel_bal["sku"],
                lot_no=sel_bal["lot_no"],
                location_code=sel_bal["location_code"],
                qty_text=f"{sel_bal['qty_on_hand']} {sel_bal['uom']}",
                exp_date=sel_bal.get("expiry_date"),
            )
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
                l_pdf = generate_location_label_pdf(selected_loc_labels)
                st.download_button(
                    label=f"ดาวน์โหลดฉลาก PDF ({len(selected_loc_labels)} พิกัด)",
                    data=l_pdf,
                    file_name="warehouse_location_labels.pdf",
                    mime="application/pdf",
                )
    else:
        st.info("No matching stock balances found.")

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
                    target_item = sku_to_item[t_sku]
                    assert target_item.id is not None
                    try:
                        with Session(db_engine) as session:
                            transfer_stock(
                                session,
                                item_id=target_item.id,
                                lot_no=t_lot,
                                from_loc=t_from,
                                to_loc=t_to,
                                qty=int(t_qty),
                                operator_id=operator_id,
                            )
                        st.success(f"Transferred {t_qty} of {t_sku} from {t_from} -> {t_to}")
                        st.rerun()
                    except (WMSDomainError, IntegrityError) as exc:
                        st.error(str(exc))

    with col_rec:
        if st.button("Run Ledger Reconciliation", use_container_width=True):
            with Session(db_engine) as session:
                rec_res = reconcile_ledger(session)
            if rec_res.is_balanced:
                st.success(f"100% Balanced ({rec_res.checked_keys} ledger keys verified)")
            else:
                st.error(f"Discrepancies found: {[asdict(d) for d in rec_res.discrepancies]}")

    st.markdown("### Append-Only StockMovement Ledger")
    with Session(db_engine) as session:
        mv_stmt = (
            select(StockMovement, Item)
            .join(Item, StockMovement.item_id == Item.id)
            .order_by(StockMovement.id.desc())
            .limit(200)
        )
        if filter_sku.strip():
            mv_stmt = mv_stmt.where(Item.sku == filter_sku.strip())
        movements = [
            {
                "id": mv.id,
                "movement_type": mv.movement_type.value,
                "sku": item.sku,
                "lot_no": mv.lot_no,
                "from_location": loc_id_to_code.get(mv.from_location_id) if mv.from_location_id else None,
                "to_location": loc_id_to_code.get(mv.to_location_id) if mv.to_location_id else None,
                "qty": mv.qty,
                "reference_doc": mv.reference_doc,
                "operator_id": mv.operator_id,
                "note": mv.note,
                "created_at": mv.created_at.isoformat(),
            }
            for mv, item in session.exec(mv_stmt).all()
        ]
    if movements:
        st.dataframe(pd.DataFrame(movements), use_container_width=True, hide_index=True)
    else:
        st.info("No stock movements recorded yet.")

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
                try:
                    with Session(db_engine) as session:
                        so_obj = create_outbound_order(
                            session,
                            order_no=so_no,
                            customer_name=customer_name,
                            lines=[{"sku": out_sku, "qty_ordered": int(out_qty)}],
                        )
                    st.success(f"Created Outbound Order #{so_obj.id} ({so_obj.order_no})")
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))

    with col_o2:
        st.markdown("#### 2. Allocate (FEFO) & Dispatch")
        with Session(db_engine) as session:
            out_list = list(session.exec(select(OutboundOrder).order_by(OutboundOrder.id.desc())).all())
        if out_list:
            order_map = {
                f"#{o.id} - {o.order_no} ({o.status.value})": o
                for o in out_list
                if o.id is not None
            }
            selected_so_label = st.selectbox("Select Outbound Order", options=list(order_map.keys()))
            sel_so = order_map[selected_so_label]
            assert sel_so.id is not None

            b1, b2 = st.columns(2)
            with b1:
                if st.button("Allocate Stock (FEFO)", use_container_width=True):
                    try:
                        with Session(db_engine) as session:
                            al_res = allocate_order(session, sel_so.id, operator_id)
                        st.success(f"Order status: {al_res.status.value} ({len(al_res.pick_tasks)} pick tasks)")
                        st.rerun()
                    except (WMSDomainError, IntegrityError) as exc:
                        st.error(str(exc))
            with b2:
                if st.button("Dispatch Order", type="primary", use_container_width=True):
                    try:
                        with Session(db_engine) as session:
                            dp_res = dispatch_order(
                                session,
                                outbound_order_id=sel_so.id,
                                operator_id=operator_id,
                            )
                        st.success(f"Dispatched {dp_res.total_dispatched_qty} units!")
                        st.rerun()
                    except (WMSDomainError, IntegrityError) as exc:
                        st.error(str(exc))

            st.markdown("#### 3. Optimized Pick Path (Zone -> Aisle -> Rack -> Level -> Bin)")
            with Session(db_engine) as session:
                pick_tasks = get_optimized_pick_list(session, sel_so.id)
            if pick_tasks:
                pick_rows = [
                    {
                        "id": t.id,
                        "task_no": t.task_no,
                        "from_location_code": loc_id_to_code.get(t.from_location_id) if t.from_location_id else None,
                        "sku": item_id_to_item[t.item_id].sku if t.item_id in item_id_to_item else "",
                        "barcode": item_id_to_item[t.item_id].barcode if t.item_id in item_id_to_item else "",
                        "lot_no": t.lot_no,
                        "qty_expected": t.qty_expected,
                        "qty_completed": t.qty_completed,
                        "status": t.status.value,
                    }
                    for t in pick_tasks
                ]
                st.dataframe(pd.DataFrame(pick_rows), use_container_width=True, hide_index=True)
                open_picks = [r for r in pick_rows if r["status"] == TaskStatus.OPEN.value]
                if open_picks:
                    pick_labels = [
                        f"#{r['id']} | {r['from_location_code']} | {r['sku']} (Lot {r['lot_no']}) target={r['qty_expected']}"
                        for r in open_picks
                    ]
                    pick_map = dict(zip(pick_labels, open_picks))
                    default_pick_idx = 0
                    if pick_scan is not None:
                        for idx, r in enumerate(open_picks):
                            if (
                                (pick_scan.location_code and r["from_location_code"] == pick_scan.location_code)
                                or (pick_scan.sku and r["sku"] == pick_scan.sku)
                                or (pick_scan.item_code and r["barcode"] == pick_scan.item_code)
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
                        try:
                            with Session(db_engine) as session:
                                pk_res = confirm_pick(
                                    session,
                                    task_id=int(sel_pick["id"]),
                                    picked_qty=int(picked_qty),
                                    operator_id=operator_id,
                                )
                            st.success(
                                f"Pick recorded: Task={pk_res.task.status.value}, "
                                f"Order={pk_res.order.status.value}"
                            )
                            st.rerun()
                        except (WMSDomainError, IntegrityError) as exc:
                            st.error(str(exc))
            else:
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
            if st.form_submit_button("Generate Blind Count Task") and cc_loc:
                try:
                    with Session(db_engine) as session:
                        created_views = create_count_task(session, cc_loc)
                    st.success(f"Created {len(created_views)} blind count task(s) for {cc_loc}")
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))

        with Session(db_engine) as session:
            open_cc_views = list_blind_open_tasks(session)
        if open_cc_views:
            open_cc_rows = [
                {
                    "task_id": v.task_id,
                    "count_no": v.count_no,
                    "location_code": v.location_code,
                    "sku": v.sku,
                    "item_name": v.item_name,
                    "barcode": v.barcode,
                    "lot_no": v.lot_no,
                    "status": v.status.value,
                }
                for v in open_cc_views
            ]
            st.dataframe(pd.DataFrame(open_cc_rows), use_container_width=True, hide_index=True)
            cc_labels = [
                f"#{r['task_id']} {r['count_no']} | {r['location_code']} | {r['sku']} (Lot {r['lot_no']})"
                for r in open_cc_rows
            ]
            cc_map = dict(zip(cc_labels, open_cc_rows))
            default_cc_idx = 0
            if cc_scan is not None:
                for idx, r in enumerate(open_cc_rows):
                    if (
                        (cc_scan.location_code and r["location_code"] == cc_scan.location_code)
                        or (cc_scan.sku and r["sku"] == cc_scan.sku)
                        or (cc_scan.item_code and r["barcode"] == cc_scan.item_code)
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
                try:
                    with Session(db_engine) as session:
                        sub_res = submit_count(
                            session,
                            task_id=int(sel_cc["task_id"]),
                            counted_qty=int(counted_qty),
                            operator_id=operator_id,
                        )
                    st.success(f"Submitted! Status={sub_res.status.value}, Variance={sub_res.variance}")
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))
        else:
            st.info("No open blind count tasks.")

    with cc_col2:
        st.markdown("#### Supervisor View — Pending Variance Approvals")
        with Session(db_engine) as session:
            pend_tasks = list_pending_approval_tasks(session)
        if pend_tasks:
            pend_rows = [
                {
                    "task_id": t.id,
                    "count_no": t.count_no,
                    "location_code": loc_id_to_code.get(t.location_id, str(t.location_id)),
                    "sku": item_id_to_item[t.item_id].sku if t.item_id in item_id_to_item else str(t.item_id),
                    "lot_no": t.lot_no,
                    "system_qty": t.system_qty,
                    "counted_qty": t.counted_qty,
                    "variance": t.variance,
                    "operator_id": t.operator_id,
                }
                for t in pend_tasks
                if t.id is not None
            ]
            st.dataframe(pd.DataFrame(pend_rows), use_container_width=True, hide_index=True)
            pend_map = {
                f"#{r['task_id']} {r['count_no']} | {r['location_code']} | {r['sku']} | Var={r['variance']:+d}": r
                for r in pend_rows
            }
            sel_pend_label = st.selectbox("Select Variance to Approve", options=list(pend_map.keys()))
            sel_pend = pend_map[sel_pend_label]
            if st.button("Approve Variance & Adjust Ledger", type="primary"):
                try:
                    with Session(db_engine) as session:
                        app_res = approve_count_variance(
                            session,
                            task_id=int(sel_pend["task_id"]),
                            supervisor_id=supervisor_id,
                        )
                    st.success(f"Approved! Task {app_res.task.count_no} adjusted and completed.")
                    st.rerun()
                except (WMSDomainError, IntegrityError) as exc:
                    st.error(str(exc))
        else:
            st.info("No pending variance approvals.")

with tab6:
    st.subheader("Master Data Management — Custom SKU & Warehouse Locations")
    st.markdown("### 1. Item Master (จัดการ SKU สินค้า)")
    md_item_col1, md_item_col2 = st.columns([1, 2])

    with md_item_col1:
        with st.form("create_custom_item_form"):
            new_sku = st.text_input("รหัส SKU (กำหนดเอง)", placeholder="เช่น DRK-TEA-500ML")
            new_name = st.text_input("ชื่อสินค้า (ไทย/อังกฤษ)", placeholder="เช่น ชาเขียวมะลิ 500 มล.")
            new_barcode = st.text_input("Barcode", placeholder="เช่น 8859990001112")
            new_uom = st.selectbox("หน่วยนับ (UOM)", options=["EA", "BOTTLE", "BOX", "PACK", "CASE", "BAG", "CUP", "JUG", "BUNDLE"])
            new_weight = st.number_input("น้ำหนักต่อหน่วย (kg)", min_value=0.001, value=0.5, step=0.05, format="%.3f")
            new_volume = st.number_input("ปริมาตรต่อหน่วย (m³)", min_value=0.0001, value=0.0010, step=0.0005, format="%.4f")
            new_shelf_life = st.number_input("อายุสินค้าเริ่มต้น (วัน, 0 = ไม่หมดอายุ)", min_value=0, value=0, step=1)
            submit_new_item = st.form_submit_button("เพิ่มสินค้าใหม่ (Create SKU)", type="primary", use_container_width=True)
            if submit_new_item:
                try:
                    with Session(db_engine) as session:
                        created_item = create_item(
                            session,
                            sku=new_sku,
                            name=new_name,
                            barcode=new_barcode,
                            uom=new_uom,
                            unit_weight_kg=float(new_weight),
                            unit_volume_m3=float(new_volume),
                            shelf_life_days=int(new_shelf_life) if int(new_shelf_life) > 0 else None,
                        )
                    st.success(f"สร้าง SKU สำเร็จ: {created_item.sku} ({created_item.name})")
                    st.rerun()
                except (WMSDomainError, ValueError, IntegrityError) as exc:
                    st.error(str(exc))

    with md_item_col2:
        if items_list:
            item_rows = [
                {
                    "sku": i.sku,
                    "name": i.name,
                    "barcode": i.barcode,
                    "uom": i.uom,
                    "unit_weight_kg": i.unit_weight_kg,
                    "unit_volume_m3": i.unit_volume_m3,
                    "shelf_life_days": i.shelf_life_days,
                }
                for i in items_list
            ]
            st.dataframe(pd.DataFrame(item_rows), use_container_width=True, hide_index=True)
        else:
            st.info("ยังไม่มีรายการสินค้าในระบบ สามารถเพิ่ม SKU เองจากฟอร์มด้านซ้ายได้เลย")

    st.divider()
    st.markdown("### 2. Location Master (จัดการพิกัดคลังสินค้า)")
    md_loc_col1, md_loc_col2 = st.columns(2)

    with md_loc_col1:
        st.markdown("#### สร้างพิกัดทีละจุด (Single Location)")
        with st.form("create_single_location_form"):
            l_type = st.selectbox(
                "ประเภทพิกัด (Location Type)",
                options=[t.value for t in LocationType],
                index=0,
            )
            lc1, lc2, lc3 = st.columns(3)
            l_zone = lc1.text_input("Zone", value="A", key="md_l_zone")
            l_aisle = lc2.text_input("Aisle", value="00", key="md_l_aisle")
            l_rack = lc3.text_input("Rack / Area", value="RCV", key="md_l_rack")
            lc4, lc5 = st.columns(2)
            l_level = lc4.text_input("Level", value="L01", key="md_l_level")
            l_bin = lc5.text_input("Bin", value="B01", key="md_l_bin")
            default_loc_code = f"{l_zone.strip().upper()}-{l_aisle.strip().upper()}-{l_rack.strip().upper()}-{l_level.strip().upper()}-{l_bin.strip().upper()}"
            l_code = st.text_input("Location Code (เว้นว่างเพื่อสร้างอัตโนมัติ)", value="", placeholder=default_loc_code)
            lw1, lw2 = st.columns(2)
            l_max_w = lw1.number_input("Max Weight (kg)", min_value=1.0, value=1000.0, step=50.0, key="md_l_mw")
            l_max_v = lw2.number_input("Max Volume (m³)", min_value=0.1, value=2.0, step=0.5, key="md_l_mv")
            if st.form_submit_button("สร้างพิกัดใหม่ (Create Location)", use_container_width=True):
                final_code = l_code.strip() or default_loc_code
                try:
                    with Session(db_engine) as session:
                        created_loc = create_location(
                            session,
                            code=final_code,
                            zone=l_zone,
                            aisle=l_aisle,
                            rack=l_rack,
                            level=l_level,
                            bin=l_bin,
                            location_type=l_type,
                            max_weight_kg=float(l_max_w),
                            max_volume_m3=float(l_max_v),
                        )
                    st.success(f"สร้างพิกัดสำเร็จ: {created_loc.code} ({created_loc.location_type.value})")
                    st.rerun()
                except (WMSDomainError, ValueError, IntegrityError) as exc:
                    st.error(str(exc))

    with md_loc_col2:
        st.markdown("#### สร้าง Storage Bin อัตโนมัติเป็นชุด (Batch Generator)")
        with st.form("generate_storage_bins_form"):
            gb1, gb2 = st.columns(2)
            g_zone = gb1.text_input("Zone", value="B", key="md_g_zone")
            g_aisle = gb2.text_input("Aisle", value="01", key="md_g_aisle")
            gb3, gb4, gb5 = st.columns(3)
            g_racks = gb3.number_input("จำนวน Rack", min_value=1, max_value=20, value=2, step=1)
            g_levels = gb4.number_input("จำนวน Level", min_value=1, max_value=10, value=2, step=1)
            g_bins = gb5.number_input("Bin ต่อ Level", min_value=1, max_value=20, value=5, step=1)
            gw1, gw2 = st.columns(2)
            g_max_w = gw1.number_input("Max Weight / Bin (kg)", min_value=1.0, value=800.0, step=50.0, key="md_g_mw")
            g_max_v = gw2.number_input("Max Volume / Bin (m³)", min_value=0.1, value=1.8, step=0.2, key="md_g_mv")
            if st.form_submit_button("สร้าง Storage Bins เป็นชุด", type="primary", use_container_width=True):
                try:
                    with Session(db_engine) as session:
                        gen_res = generate_storage_bins(
                            session,
                            zone=g_zone,
                            aisle=g_aisle,
                            rack_count=int(g_racks),
                            level_count=int(g_levels),
                            bin_per_level=int(g_bins),
                            max_weight_kg=float(g_max_w),
                            max_volume_m3=float(g_max_v),
                        )
                    st.success(
                        f"สร้าง Storage Bins สำเร็จ +{gen_res.created_count} ช่อง "
                        f"(ข้ามที่มีอยู่แล้ว {gen_res.skipped_count} ช่อง)"
                    )
                    st.rerun()
                except (WMSDomainError, ValueError, IntegrityError) as exc:
                    st.error(str(exc))

    st.markdown("#### ตารางพิกัดคลังสินค้าทั้งหมด")
    with Session(db_engine) as session:
        all_locations = list(session.exec(select(Location).order_by(Location.code)).all())
    if all_locations:
        loc_rows = [
            {
                "code": loc.code,
                "location_type": loc.location_type.value,
                "zone": loc.zone,
                "aisle": loc.aisle,
                "rack": loc.rack,
                "level": loc.level,
                "bin": loc.bin,
                "max_weight_kg": loc.max_weight_kg,
                "max_volume_m3": loc.max_volume_m3,
                "is_active": loc.is_active,
            }
            for loc in all_locations
        ]
        st.dataframe(pd.DataFrame(loc_rows), use_container_width=True, hide_index=True)
    else:
        st.info("ยังไม่มีพิกัดคลังสินค้า สามารถสร้างทีละจุดหรือสร้างเป็นชุดได้จากฟอร์มด้านบน")

