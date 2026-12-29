# Architecture Decision Records (2026-12-29)

## ADR-001: WMS Core Architecture: Single-Writer Atomic Inventory Ledger and TaskStatus
- **Status:** Accepted
- **Context:** Phase 1-2 implement pure-Python WMS foundation (SQLModel + SQLite/PostgreSQL) requiring strict Inventory Ledger Invariant, Non-Negative Stock constraints, capacity-aware Directed Putaway, and COMPLETED state for WarehouseTask.
- **Decision:** Isolate all InventoryBalance mutations inside engine/inventory_service.py using SAVEPOINT-wrapped atomic transactions paired with append-only StockMovement rows; add dedicated TaskStatus enum (OPEN, IN_PROGRESS, COMPLETED, CANCELLED) for WarehouseTask; scope pytest discovery to tests/ via pytest.ini to avoid collecting backup/ snapshots.

## ADR-002: FEFO/FIFO Allocation, Consolidated Bin Capacity, and Concurrency Guards
- **Status:** Accepted
- **Context:** Phase 3 introduces bin-to-bin transfer, stock adjustment, and concurrent FEFO/FIFO outbound allocation with all-or-nothing BACKORDER rollback on SQLite and PostgreSQL.
- **Decision:** Add OrderStatus.BACKORDER; consolidate bin capacity helpers into engine/inventory_service.py for shared reuse by inbound_service and transfer_stock; enforce 3-layer anti-double-allocation protection (PostgreSQL FOR UPDATE, SQLite WAL + busy_timeout + per-DB lock, and atomic conditional SQL UPDATE inside inventory_service.record_movement).
