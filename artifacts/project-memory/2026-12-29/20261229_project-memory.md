# Architecture Decision Records (2026-12-29)

## ADR-001: WMS Core Architecture: Single-Writer Atomic Inventory Ledger and TaskStatus
- **Status:** Accepted
- **Context:** Phase 1-2 implement pure-Python WMS foundation (SQLModel + SQLite/PostgreSQL) requiring strict Inventory Ledger Invariant, Non-Negative Stock constraints, capacity-aware Directed Putaway, and COMPLETED state for WarehouseTask.
- **Decision:** Isolate all InventoryBalance mutations inside engine/inventory_service.py using SAVEPOINT-wrapped atomic transactions paired with append-only StockMovement rows; add dedicated TaskStatus enum (OPEN, IN_PROGRESS, COMPLETED, CANCELLED) for WarehouseTask; scope pytest discovery to tests/ via pytest.ini to avoid collecting backup/ snapshots.

## ADR-002: FEFO/FIFO Allocation, Consolidated Bin Capacity, and Concurrency Guards
- **Status:** Accepted
- **Context:** Phase 3 introduces bin-to-bin transfer, stock adjustment, and concurrent FEFO/FIFO outbound allocation with all-or-nothing BACKORDER rollback on SQLite and PostgreSQL.
- **Decision:** Add OrderStatus.BACKORDER; consolidate bin capacity helpers into engine/inventory_service.py for shared reuse by inbound_service and transfer_stock; enforce 3-layer anti-double-allocation protection (PostgreSQL FOR UPDATE, SQLite WAL + busy_timeout + per-DB lock, and atomic conditional SQL UPDATE inside inventory_service.record_movement).

## ADR-003: Outbound Picking, Short-Pick DEALLOCATE Ledger, and Cycle Count Queue Reuse
- **Status:** Accepted
- **Context:** Phase 4 implements pick-path ordering, short-pick exception handling, and atomic order dispatch while preserving Inventory Ledger Invariant and Outbound Order State Machine integrity.
- **Decision:** Add TaskStatus.SHORT_PICKED and MovementType.DEALLOCATE (handled atomically in inventory_service.record_movement and neutral to physical qty_on_hand in reconcile_ledger); reuse WarehouseTask(TaskType.CYCLE_COUNT) to queue discrepancy audits automatically on short-pick.

## ADR-004: Blind Cycle Count Security DTO, Real-Time KPI Engine, FastAPI REST & Streamlit UI (v1.0.0)
- **Status:** Accepted
- **Context:** Phase 5 completes the WMS MVP with Blind Cycle Count, live warehouse KPIs, REST endpoints, and a 5-tab Streamlit UI while preserving strict layer isolation and Inventory Ledger Invariant.
- **Decision:** Add dedicated CycleCountTask table and CycleCountStatus enum (OPEN, PENDING_APPROVAL, COMPLETED, CANCELLED); enforce zero system_qty/qty_on_hand exposure via BlindCountTaskView/BlindCountTaskResponse; route all variance adjustments through inventory_service.adjust_stock(); decouple ui/app.py from engine/ via FastAPI REST endpoints with structured 400/404/409 error handlers.
