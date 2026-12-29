from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional

from sqlmodel import Session, select

from engine.inventory_service import compute_used_capacity_by_location, reconcile_ledger
from engine.models import (
    CycleCountStatus,
    CycleCountTask,
    InventoryBalance,
    Item,
    Location,
    LocationType,
    OrderStatus,
    OutboundOrder,
    OutboundOrderLine,
)


@dataclass(frozen=True)
class BinUtilizationItem:
    location_code: str
    used_weight_kg: float
    max_weight_kg: float
    weight_pct: float
    used_volume_m3: float
    max_volume_m3: float
    volume_pct: float
    total_qty: int


@dataclass(frozen=True)
class NearExpiryAlertItem:
    sku: str
    item_name: str
    location_code: str
    lot_no: str
    expiry_date: date
    days_remaining: int
    qty_on_hand: int
    is_expired: bool


@dataclass(frozen=True)
class KPISummary:
    inventory_accuracy_pct: float
    completed_cycle_counts: int
    pending_cycle_count_approvals: int
    space_utilization_pct: float
    weight_utilization_pct: float
    bin_occupancy_pct: float
    total_storage_bins: int
    occupied_storage_bins: int
    order_fill_rate_pct: float
    total_outbound_orders: int
    dispatched_orders: int
    backorder_orders: int
    ledger_balanced: bool
    near_expiry_alerts: List[NearExpiryAlertItem]
    bin_utilizations: List[BinUtilizationItem]


def calculate_kpi_summary(
    session: Session,
    *,
    as_of_date: Optional[date] = None,
    expiry_window_days: int = 30,
) -> KPISummary:
    today = as_of_date or date.today()
    cutoff_date = today + timedelta(days=expiry_window_days)

    ledger_report = reconcile_ledger(session)

    completed_counts = session.exec(
        select(CycleCountTask).where(CycleCountTask.status == CycleCountStatus.COMPLETED)
    ).all()
    pending_counts = session.exec(
        select(CycleCountTask).where(CycleCountTask.status == CycleCountStatus.PENDING_APPROVAL)
    ).all()

    if completed_counts:
        total_expected = sum(max(c.system_qty, c.counted_qty or 0) for c in completed_counts)
        total_abs_var = sum(abs(c.variance or 0) for c in completed_counts)
        if total_expected > 0:
            inventory_accuracy_pct = round(
                max(0.0, (1.0 - (total_abs_var / total_expected)) * 100.0),
                2,
            )
        else:
            matched = sum(1 for c in completed_counts if (c.variance or 0) == 0)
            inventory_accuracy_pct = round((matched / len(completed_counts)) * 100.0, 2)
    else:
        inventory_accuracy_pct = 100.0 if ledger_report.is_balanced else 0.0

    storage_bins = session.exec(
        select(Location)
        .where(
            Location.location_type == LocationType.STORAGE,
            Location.is_active == True,  # noqa: E712
        )
        .order_by(Location.code)
    ).all()
    bin_ids = [loc.id for loc in storage_bins if loc.id is not None]
    usage_map = compute_used_capacity_by_location(session, bin_ids)

    qty_by_bin: Dict[int, int] = defaultdict(int)
    if bin_ids:
        bal_rows = session.exec(
            select(InventoryBalance.location_id, InventoryBalance.qty_on_hand).where(
                InventoryBalance.location_id.in_(bin_ids),
                InventoryBalance.qty_on_hand > 0,
            )
        ).all()
        for loc_id, qty_on_hand in bal_rows:
            qty_by_bin[loc_id] += qty_on_hand

    total_max_vol = 0.0
    total_used_vol = 0.0
    total_max_wt = 0.0
    total_used_wt = 0.0
    occupied_bins = 0
    bin_utilizations: List[BinUtilizationItem] = []

    for loc in storage_bins:
        assert loc.id is not None
        used_w, used_v = usage_map.get(loc.id, (0.0, 0.0))
        bin_qty = qty_by_bin.get(loc.id, 0)
        if bin_qty > 0:
            occupied_bins += 1
        total_max_vol += loc.max_volume_m3
        total_used_vol += used_v
        total_max_wt += loc.max_weight_kg
        total_used_wt += used_w
        weight_pct = round((used_w / loc.max_weight_kg) * 100.0, 2) if loc.max_weight_kg > 0 else 0.0
        volume_pct = round((used_v / loc.max_volume_m3) * 100.0, 2) if loc.max_volume_m3 > 0 else 0.0
        bin_utilizations.append(
            BinUtilizationItem(
                location_code=loc.code,
                used_weight_kg=round(used_w, 3),
                max_weight_kg=loc.max_weight_kg,
                weight_pct=weight_pct,
                used_volume_m3=round(used_v, 4),
                max_volume_m3=loc.max_volume_m3,
                volume_pct=volume_pct,
                total_qty=bin_qty,
            )
        )

    total_storage_bins = len(storage_bins)
    bin_occupancy_pct = round((occupied_bins / total_storage_bins) * 100.0, 2) if total_storage_bins > 0 else 0.0
    space_utilization_pct = round((total_used_vol / total_max_vol) * 100.0, 2) if total_max_vol > 0 else 0.0
    weight_utilization_pct = round((total_used_wt / total_max_wt) * 100.0, 2) if total_max_wt > 0 else 0.0

    active_orders = session.exec(
        select(OutboundOrder).where(
            OutboundOrder.status.notin_([OrderStatus.DRAFT, OrderStatus.CANCELLED])
        )
    ).all()
    active_order_map = {o.id: o for o in active_orders if o.id is not None}
    total_ordered = 0
    total_fulfilled = 0
    if active_order_map:
        order_lines = session.exec(
            select(OutboundOrderLine).where(
                OutboundOrderLine.outbound_order_id.in_(list(active_order_map.keys()))
            )
        ).all()
        for line in order_lines:
            parent = active_order_map[line.outbound_order_id]
            total_ordered += line.qty_ordered
            if parent.status in (OrderStatus.PICKED, OrderStatus.DISPATCHED):
                total_fulfilled += line.qty_picked
            elif parent.status == OrderStatus.ALLOCATED:
                total_fulfilled += line.qty_allocated

    order_fill_rate_pct = round((total_fulfilled / total_ordered) * 100.0, 2) if total_ordered > 0 else 0.0
    dispatched_orders = sum(1 for o in active_orders if o.status == OrderStatus.DISPATCHED)
    backorder_orders = sum(1 for o in active_orders if o.status == OrderStatus.BACKORDER)

    expiry_rows = session.exec(
        select(InventoryBalance, Item, Location)
        .join(Item, InventoryBalance.item_id == Item.id)
        .join(Location, InventoryBalance.location_id == Location.id)
        .where(
            InventoryBalance.qty_on_hand > 0,
            InventoryBalance.expiry_date != None,  # noqa: E711
            InventoryBalance.expiry_date <= cutoff_date,
        )
        .order_by(InventoryBalance.expiry_date, Location.code, Item.sku)
    ).all()

    near_expiry_alerts: List[NearExpiryAlertItem] = []
    for bal, item, loc in expiry_rows:
        assert bal.expiry_date is not None
        days_rem = (bal.expiry_date - today).days
        near_expiry_alerts.append(
            NearExpiryAlertItem(
                sku=item.sku,
                item_name=item.name,
                location_code=loc.code,
                lot_no=bal.lot_no,
                expiry_date=bal.expiry_date,
                days_remaining=days_rem,
                qty_on_hand=bal.qty_on_hand,
                is_expired=days_rem < 0,
            )
        )

    return KPISummary(
        inventory_accuracy_pct=inventory_accuracy_pct,
        completed_cycle_counts=len(completed_counts),
        pending_cycle_count_approvals=len(pending_counts),
        space_utilization_pct=space_utilization_pct,
        weight_utilization_pct=weight_utilization_pct,
        bin_occupancy_pct=bin_occupancy_pct,
        total_storage_bins=total_storage_bins,
        occupied_storage_bins=occupied_bins,
        order_fill_rate_pct=order_fill_rate_pct,
        total_outbound_orders=len(active_orders),
        dispatched_orders=dispatched_orders,
        backorder_orders=backorder_orders,
        ledger_balanced=ledger_report.is_balanced,
        near_expiry_alerts=near_expiry_alerts,
        bin_utilizations=bin_utilizations,
    )
