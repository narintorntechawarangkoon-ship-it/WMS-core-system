# Database Schema Specification — WMS Core System

> **Status:** Phase 1 Implemented (`engine/models.py`, `engine/database.py`, `engine/seed.py`)
> **Database Portability:** SQLite (`sqlite:///./wms.db` default + `PRAGMA foreign_keys=ON`) and PostgreSQL (via `DATABASE_URL` environment variable with `pool_pre_ping=True`).

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    ITEMS ||--o{ INVENTORY_BALANCES : "tracked in"
    LOCATIONS ||--o{ INVENTORY_BALANCES : "stores"
    ITEMS ||--o{ STOCK_MOVEMENTS : "moved as"
    LOCATIONS ||--o{ STOCK_MOVEMENTS : "from_location"
    LOCATIONS ||--o{ STOCK_MOVEMENTS : "to_location"
    INBOUND_ORDERS ||--o{ INBOUND_ORDER_LINES : "contains"
    ITEMS ||--o{ INBOUND_ORDER_LINES : "ordered"
    OUTBOUND_ORDERS ||--o{ OUTBOUND_ORDER_LINES : "contains"
    ITEMS ||--o{ OUTBOUND_ORDER_LINES : "requested"
    INBOUND_ORDERS ||--o{ WAREHOUSE_TASKS : "spawns"
    OUTBOUND_ORDERS ||--o{ WAREHOUSE_TASKS : "spawns"
    ITEMS ||--o{ WAREHOUSE_TASKS : "targets"
    LOCATIONS ||--o{ WAREHOUSE_TASKS : "from_location"
    LOCATIONS ||--o{ WAREHOUSE_TASKS : "to_location"

    ITEMS {
        int id PK
        string sku UK
        string name
        string barcode UK
        string uom
        float unit_weight_kg
        float unit_volume_m3
        int shelf_life_days "nullable"
        datetime created_at
    }

    LOCATIONS {
        int id PK
        string code UK
        string zone
        string aisle
        string rack
        string level
        string bin
        enum location_type
        float max_weight_kg
        float max_volume_m3
        bool is_active
    }

    INVENTORY_BALANCES {
        int id PK
        int location_id FK
        int item_id FK
        string lot_no
        date expiry_date "nullable"
        int qty_on_hand "CHECK >= 0"
        int qty_allocated "CHECK >= 0 AND <= qty_on_hand"
        datetime updated_at
    }

    STOCK_MOVEMENTS {
        int id PK
        enum movement_type
        int item_id FK
        string lot_no
        int from_location_id FK "nullable"
        int to_location_id FK "nullable"
        int qty "CHECK != 0"
        string reference_doc "nullable"
        string operator_id "nullable"
        string note "nullable"
        datetime created_at
    }

    INBOUND_ORDERS {
        int id PK
        string order_no UK
        string supplier_name
        enum status
        date expected_date "nullable"
        string note "nullable"
        datetime created_at
        datetime updated_at
    }

    INBOUND_ORDER_LINES {
        int id PK
        int inbound_order_id FK
        int item_id FK
        string lot_no "nullable"
        date expiry_date "nullable"
        int qty_expected "CHECK > 0"
        int qty_received "CHECK >= 0"
    }

    OUTBOUND_ORDERS {
        int id PK
        string order_no UK
        string customer_name
        enum status
        int priority
        string note "nullable"
        datetime created_at
        datetime updated_at
    }

    OUTBOUND_ORDER_LINES {
        int id PK
        int outbound_order_id FK
        int item_id FK
        int qty_ordered "CHECK > 0"
        int qty_allocated "CHECK >= 0 AND <= qty_ordered"
        int qty_picked "CHECK >= 0 AND <= qty_allocated"
    }

    WAREHOUSE_TASKS {
        int id PK
        string task_no UK
        enum task_type
        enum status
        int item_id FK
        string lot_no "nullable"
        int from_location_id FK "nullable"
        int to_location_id FK "nullable"
        int qty_expected "CHECK > 0"
        int qty_completed "CHECK >= 0 AND <= qty_expected"
        int inbound_order_id FK "nullable"
        int outbound_order_id FK "nullable"
        string operator_id "nullable"
        datetime created_at
        datetime updated_at
    }
```

---

## 2. Shared Enumerations (`engine/models.py`)

| Enum | Allowed Values | Used By |
|---|---|---|
| `LocationType` | `RECEIVING`, `STORAGE`, `STAGING`, `DISPATCH`, `DAMAGED` | `locations.location_type` |
| `MovementType` | `RECEIVE`, `PUTAWAY`, `TRANSFER`, `ALLOCATE`, `DEALLOCATE`, `PICK`, `DISPATCH`, `ADJUSTMENT` | `stock_movements.movement_type` |
| `OrderStatus` | `DRAFT`, `OPEN`, `ALLOCATED`, `PICKED`, `DISPATCHED`, `BACKORDER`, `CANCELLED` | `inbound_orders.status`, `outbound_orders.status` |
| `TaskType` | `RECEIVE`, `PUTAWAY`, `PICK`, `TRANSFER`, `CYCLE_COUNT` | `warehouse_tasks.task_type` |
| `TaskStatus` | `OPEN`, `IN_PROGRESS`, `COMPLETED`, `SHORT_PICKED`, `CANCELLED` | `warehouse_tasks.status` |
| `CycleCountStatus` | `OPEN`, `PENDING_APPROVAL`, `COMPLETED`, `CANCELLED` | `cycle_count_tasks.status` |
| `WcsMissionType` | `STORE`, `RETRIEVE` | `wcs_missions.mission_type` |
| `WcsMissionStatus` | `QUEUED`, `IN_TRANSIT`, `COMPLETED`, `FAULT`, `CANCELLED` | `wcs_missions.status` |

---

## 3. Table Specifications & Constraints

### 3.1 `items` (`Item`)
Master catalog of warehouse SKUs with physical dimensions and optional shelf-life metadata for FEFO expiry calculation.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY` | Auto-increment |
| `sku` | `VARCHAR(64)` | `UNIQUE`, `INDEX`, `NOT NULL` | Business SKU code (e.g., `SKU-MLK-001`) |
| `name` | `VARCHAR(255)` | `NOT NULL` | Human-readable item description |
| `barcode` | `VARCHAR(64)` | `UNIQUE`, `INDEX`, `NOT NULL` | Scannable barcode (EAN-13 / Code128) |
| `uom` | `VARCHAR(32)` | `NOT NULL`, default `'EA'` | Unit of measure (`BOTTLE`, `CASE`, `BAG`, etc.) |
| `unit_weight_kg` | `FLOAT` | `CHECK (unit_weight_kg >= 0)` | Weight per unit in kg |
| `unit_volume_m3` | `FLOAT` | `CHECK (unit_volume_m3 >= 0)` | Volume per unit in cubic meters |
| `shelf_life_days` | `INTEGER` | `NULLABLE`, `CHECK (shelf_life_days IS NULL OR shelf_life_days > 0)` | Default shelf life in days (`NULL` for non-perishable items) |
| `created_at` | `DATETIME` | `NOT NULL` | UTC timestamp |

### 3.2 `locations` (`Location`)
Physical warehouse coordinates and capacity limits.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY` | Auto-increment |
| `code` | `VARCHAR(64)` | `UNIQUE`, `INDEX`, `NOT NULL` | Hierarchical coordinate (e.g., `A-01-R01-L01-B01`) |
| `zone` | `VARCHAR(16)` | `INDEX`, `NOT NULL` | Warehouse zone (e.g., `A`) |
| `aisle` | `VARCHAR(16)` | `NOT NULL` | Aisle code (`00`, `01`, ...) |
| `rack` | `VARCHAR(16)` | `NOT NULL` | Rack or functional area (`R01`, `RCV`, `STG`, `DSP`, `DMG`) |
| `level` | `VARCHAR(16)` | `NOT NULL` | Shelf level (`L01`, `L02`, ...) |
| `bin` | `VARCHAR(16)` | `NOT NULL` | Bin position (`B01`–`B05`) |
| `location_type` | `LocationType` | `INDEX`, `NOT NULL` | Enum of functional zone type |
| `max_weight_kg` | `FLOAT` | `CHECK (max_weight_kg >= 0)` | Maximum load capacity in kg |
| `max_volume_m3` | `FLOAT` | `CHECK (max_volume_m3 >= 0)` | Maximum cubic volume in m³ |
| `is_active` | `BOOLEAN` | `INDEX`, default `TRUE` | Disables bin without deleting history |

### 3.3 `inventory_balances` (`InventoryBalance`)
Real-time stock balance per `(location_id, item_id, lot_no)`.

- **Hard Invariant:** Mutated **exclusively** via `engine/inventory_service.py` inside the same database transaction as an immutable `stock_movements` insert.
- **Unique Constraint:** `uq_inv_location_item_lot` on `(location_id, item_id, lot_no)`.
- **Database CHECK Constraints (Non-Negative Stock Rule):**
  - `ck_inv_qty_on_hand_non_negative`: `qty_on_hand >= 0`
  - `ck_inv_qty_allocated_non_negative`: `qty_allocated >= 0`
  - `ck_inv_allocated_lte_on_hand`: `qty_allocated <= qty_on_hand`
- **Computed Property:** `available_qty -> int` returns `qty_on_hand - qty_allocated` (guaranteed `>= 0`).

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY` | Auto-increment |
| `location_id` | `INTEGER` | `FK -> locations.id`, `INDEX`, `NOT NULL` | Storage or dock location |
| `item_id` | `INTEGER` | `FK -> items.id`, `INDEX`, `NOT NULL` | SKU reference |
| `lot_no` | `VARCHAR(64)` | `INDEX`, `NOT NULL`, default `'DEFAULT'` | Batch / Lot identifier |
| `expiry_date` | `DATE` | `INDEX`, `NULLABLE` | Expiration date used by FEFO sorting |
| `qty_on_hand` | `INTEGER` | `CHECK >= 0`, default `0` | Physical quantity in bin |
| `qty_allocated` | `INTEGER` | `CHECK >= 0 AND <= qty_on_hand`, default `0` | Quantity reserved for outbound orders |
| `updated_at` | `DATETIME` | `NOT NULL` | Last ledger update timestamp (UTC) |

### 3.4 `stock_movements` (`StockMovement` — Append-Only Ledger)
Immutable audit log of every stock mutation. Historical rows are never updated or deleted.

| Column | Type | Constraints | Notes |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY` | Auto-increment |
| `movement_type` | `MovementType` | `INDEX`, `NOT NULL` | `RECEIVE`, `PUTAWAY`, `TRANSFER`, `ALLOCATE`, `PICK`, `DISPATCH`, `ADJUSTMENT` |
| `item_id` | `INTEGER` | `FK -> items.id`, `INDEX`, `NOT NULL` | Moved SKU |
| `lot_no` | `VARCHAR(64)` | `INDEX`, `NOT NULL`, default `'DEFAULT'` | Lot number |
| `from_location_id` | `INTEGER` | `FK -> locations.id`, `INDEX`, `NULLABLE` | Source location (`NULL` on `RECEIVE`) |
| `to_location_id` | `INTEGER` | `FK -> locations.id`, `INDEX`, `NULLABLE` | Destination location (`NULL` on `DISPATCH`) |
| `qty` | `INTEGER` | `CHECK (qty != 0)`, `NOT NULL` | Movement quantity (non-zero) |
| `reference_doc` | `VARCHAR(128)` | `INDEX`, `NULLABLE` | PO, SO, Task, or Cycle Count document code |
| `operator_id` | `VARCHAR(64)` | `NULLABLE` | User/operator executing the movement |
| `note` | `VARCHAR(500)` | `NULLABLE` | Reason / audit context |
| `created_at` | `DATETIME` | `INDEX`, `NOT NULL` | Immutable UTC creation timestamp |

### 3.5 Order & Task Tables
- **`inbound_orders` (`InboundOrder`):** `order_no` (`UNIQUE`), `supplier_name`, `status` (`OrderStatus`), `expected_date`, `note`, `created_at`, `updated_at`.
- **`inbound_order_lines` (`InboundOrderLine`):** `inbound_order_id` (`FK`), `item_id` (`FK`), `lot_no`, `expiry_date`, `qty_expected` (`CHECK > 0`), `qty_received` (`CHECK >= 0`).
- **`outbound_orders` (`OutboundOrder`):** `order_no` (`UNIQUE`), `customer_name`, `status` (`OrderStatus`: `DRAFT -> OPEN -> ALLOCATED -> PICKED -> DISPATCHED` or `CANCELLED`), `priority`, `note`, `created_at`, `updated_at`.
- **`outbound_order_lines` (`OutboundOrderLine`):** `outbound_order_id` (`FK`), `item_id` (`FK`), `qty_ordered` (`CHECK > 0`), `qty_allocated` (`CHECK >= 0 AND <= qty_ordered`), `qty_picked` (`CHECK >= 0 AND <= qty_allocated`).
- **`warehouse_tasks` (`WarehouseTask`):** `task_no` (`UNIQUE`), `task_type` (`TaskType`), `status` (`TaskStatus`: `OPEN`, `IN_PROGRESS`, `COMPLETED`, `SHORT_PICKED`, `CANCELLED`), `item_id` (`FK`), `lot_no`, `from_location_id` (`FK`), `to_location_id` (`FK`), `qty_expected` (`CHECK > 0`), `qty_completed` (`CHECK >= 0 AND <= qty_expected`), `inbound_order_id` (`FK`), `outbound_order_id` (`FK`), `operator_id`, `created_at`, `updated_at`.
- **`cycle_count_tasks` (`CycleCountTask`):** `count_no` (`UNIQUE`), `location_id` (`FK`), `item_id` (`FK`), `lot_no`, `status` (`CycleCountStatus`: `OPEN`, `PENDING_APPROVAL`, `COMPLETED`, `CANCELLED`), `system_qty` (`CHECK >= 0`, hidden from blind API DTOs), `counted_qty` (`NULLABLE`, `CHECK >= 0`), `variance`, `operator_id`, `supervisor_id`, `note`, `approved_at`, `created_at`, `updated_at`.
- **`wcs_missions` (`WcsMission`):** `mission_no` (`UNIQUE`, e.g., `MSN-2026-0001`), `wms_task_id` (`FK -> warehouse_tasks.id`), `mission_type` (`WcsMissionType`: `STORE`, `RETRIEVE`), `crane_id`, `item_id` (`FK -> items.id`), `lot_no`, `qty` (`CHECK > 0`), `from_location_code`, `to_location_code`, 3D physical coordinates (`from_x`, `from_y`, `from_z`, `to_x`, `to_y`, `to_z`), `estimated_cycle_sec` (`CHECK >= 0`), `status` (`WcsMissionStatus`: `QUEUED`, `IN_TRANSIT`, `COMPLETED`, `FAULT`, `CANCELLED`), `error_code`, `error_message`, `created_at`, `started_at`, `completed_at`.

---

## 4. Seed Data Baseline (`engine/seed.py`)
`seed_data(session)` is fully **idempotent** and populates master data without writing directly to `inventory_balances`:
- **24 Locations in Zone `A`:**
  - `1` Receiving Dock (`A-00-RCV-L01-B01`)
  - `1` Staging Area (`A-00-STG-L01-B01`)
  - `1` Dispatch Dock (`A-00-DSP-L01-B01`)
  - `1` Damaged Hold (`A-00-DMG-L01-B01`)
  - `20` Storage Bins (`A-01-R01-L01-B01` through `A-01-R02-L02-B05`)
- **10 SKUs (`SKU-MLK-001` through `SKU-BOX-010`):** distinct weights (`0.32`–`6.40 kg`), volumes (`0.0007`–`0.0360 m³`), and shelf lives (`14`–`1095` days plus non-perishable `None`).
