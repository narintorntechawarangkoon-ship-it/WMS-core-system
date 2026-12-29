# WMS Core System (`v1.0.0`)

A production-oriented **Warehouse Management System (WMS)** built with **Python 3.12, FastAPI, SQLModel (SQLite / PostgreSQL Ready), Streamlit, and pytest**, engineered around ledger-grade inventory integrity, FEFO/FIFO outbound allocation, and blind cycle counting.

---

## 1. System Architecture

```text
WMS-core-system/
├── engine/                     # Pure-Python domain & persistence layer (NO FastAPI/Streamlit imports)
│   ├── database.py             # SQLite (WAL + FK + busy_timeout) & PostgreSQL via DATABASE_URL
│   ├── models.py               # SQLModel tables, enums, Unique & Non-Negative CHECK constraints
│   ├── exceptions.py           # Domain exception hierarchy (mapped to HTTP 400/404/409 in api/)
│   ├── seed.py                 # Idempotent demo warehouse (Zone A: 24 locations, 10 SKUs)
│   ├── inventory_service.py    # SINGLE writer to InventoryBalance + atomic StockMovement ledger
│   ├── inbound_service.py      # ASN/PO receiving, capacity-aware Directed Putaway
│   ├── allocation_service.py   # FEFO/FIFO multi-bin allocation, concurrency locks & BACKORDER rollback
│   ├── outbound_service.py     # Pick-path optimization, full/short-pick handling & atomic dispatch
│   ├── cycle_count_service.py  # Blind Cycle Count (hides system_qty) & supervisor variance approval
│   └── kpi_service.py          # Real-time Inventory Accuracy, Space Utilization, Fill Rate, Near-Expiry
├── api/
│   └── main.py                 # FastAPI REST endpoints with structured HTTP 400/404/409 handlers
├── ui/
│   └── app.py                  # 5-Tab Streamlit Operations, Barcode Scanner & KPI Dashboard UI
├── tests/                      # Comprehensive Phase 1–5 unit, concurrency & API integration tests
└── docs/
    ├── PRD.md                  # MVP 4-Module Product Requirements & Order State Machine
    └── DATABASE_SCHEMA.md      # Full ER Diagram, table specs & constraints
```

### Core Engineering Invariants
1. **Inventory Ledger Invariant:** `inventory_balances` is mutated **exclusively** inside `engine/inventory_service.py`, paired with an append-only `stock_movements` record in the same atomic database transaction. `reconcile_ledger()` verifies 100% accounting parity.
2. **Non-Negative Stock Rule:** `qty_on_hand >= 0`, `qty_allocated >= 0`, and `available_qty = qty_on_hand - qty_allocated >= 0` enforced at both domain and database `CHECK` constraint levels.
3. **Pure-Python Domain Isolation:** `engine/` contains zero imports from `fastapi` or `streamlit` (verified automatically by AST test).
4. **Outbound Order State Machine:** `DRAFT -> OPEN -> ALLOCATED -> PICKED -> DISPATCHED` (with `BACKORDER` rollback on shortfall and `CANCELLED`).

---

## 2. Quick Start

### 2.1 Setup Virtual Environment & Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2.2 Database Configuration (SQLite Default / PostgreSQL Ready)
- **Local Dev (default):** Uses `sqlite:///./wms.db` automatically.
- **PostgreSQL:** Set `DATABASE_URL` before starting the API or seed script:
  ```bash
  export DATABASE_URL="postgresql+psycopg://user:password@localhost:5432/wms"
  ```

### 2.3 Seed Demo Warehouse Data (Idempotent)
Creates Zone `A` (`20` Storage Bins + `1` Receiving Dock + `1` Staging + `1` Dispatch + `1` Damaged) and `10` SKUs with varied weight, volume, and shelf life:
```bash
python -m engine.seed
```

### 2.4 Run FastAPI REST Server
```bash
uvicorn api.main:app --reload
```
Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs`.

### 2.5 Run Streamlit Operations & KPI Dashboard UI
In a second terminal (with the same virtual environment activated):
```bash
streamlit run ui/app.py
```
*(Optional: set `WMS_API_URL=http://127.0.0.1:8000` if hosting FastAPI on a different host/port.)*

### 2.6 Run Automated Test Suite (`pytest`)
```bash
pytest -v
```
All tests across Phases 1–5 (schema constraints, idempotent seed, ledger invariant, directed putaway, FEFO/FIFO & multi-threaded concurrency, pick-path & short-pick, blind cycle count security, KPI metrics, and end-to-end FastAPI integration) must pass 100%.
