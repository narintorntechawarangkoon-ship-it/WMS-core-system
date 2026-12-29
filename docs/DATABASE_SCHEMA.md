# Database Schema Specification — WMS Core System

> **Status:** Phase 0 Baseline Outline (detailed SQLModel definitions, indexes, and DDL constraints will be finalized and verified in **Phase 1**).
> **Database Support:** SQLite (local dev & fast pytest) / PostgreSQL (production via `DATABASE_URL`).

## 1. Planned Core Tables

| Table | Purpose | Key Constraints / Notes |
|---|---|---|
| `skus` | Master catalog of warehouse items | Unique `sku_code`, `barcode`, unit of measure, active flag |
| `locations` | Warehouse zones and storage bins (`RECEIVING`, `STORAGE`, `STAGING`, `QUARANTINE`) | Unique `location_code`, zone type, active flag |
| `lots` | Batch / lot tracking with expiration date | Unique `(sku_id, lot_number)`, nullable `expiry_date` for non-perishable items |
| `inventory_balances` | Current stock position per `(sku_id, location_id, lot_id)` | **Mutated ONLY by `engine/inventory_service.py`**; `CHECK (qty_on_hand >= 0)`, `CHECK (qty_allocated >= 0)`, `CHECK (qty_allocated <= qty_on_hand)` |
| `stock_movements` | Immutable append-only audit ledger of every inventory change | Movement types: `RECEIVE`, `PUTAWAY`, `TRANSFER`, `ALLOCATE`, `DEALLOCATE`, `PICK`, `DISPATCH`, `ADJUST_IN`, `ADJUST_OUT`; written atomically with `inventory_balances` |
| `outbound_orders` | Outbound / picking order headers | State machine enum: `DRAFT`, `OPEN`, `ALLOCATED`, `PICKED`, `DISPATCHED` |
| `outbound_order_lines` | SKU quantities requested and allocated per outbound order | `CHECK (qty_ordered > 0)`, `CHECK (qty_allocated >= 0)`, `CHECK (qty_picked >= 0)` |
| `pick_tasks` | Concrete FEFO pick assignments linking order lines to `(location_id, lot_id)` | Tracks scan confirmation per pick line |
| `cycle_count_tasks` | Blind cycle count sessions and per-location/SKU count entries | Hides `expected_qty` during counting; stores `counted_qty`, `variance`, and approval audit fields |

## 2. Non-Negotiable Database Invariants
1. **Atomic Ledger Coupling:** Every write to `inventory_balances` MUST occur inside the same SQL transaction as its corresponding `stock_movements` insert.
2. **Non-Negative Stock Enforcement:** Both application code (`engine/inventory_service.py`) and database `CHECK` constraints enforce:
   - `qty_on_hand >= 0`
   - `qty_allocated >= 0`
   - `available_qty = qty_on_hand - qty_allocated >= 0`
3. **Immutability of `stock_movements`:** Ledger records are append-only; corrections are posted as new compensating adjustment movements, never by editing or deleting historical rows.
