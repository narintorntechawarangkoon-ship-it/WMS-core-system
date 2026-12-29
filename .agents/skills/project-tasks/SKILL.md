---
name: project-tasks
description: "Project-specific objectives, active task backlog, acceptance criteria, and domain constraints for WMS Core System. Activate before planning, implementing, or verifying project tasks."
---

# Skill: project-tasks (`WMS Core System`)

> **Setup Note:** Replace every `{{PLACEHOLDER}}` below with your project's real goals, tasks, and acceptance criteria. Run `python .agents/scripts/workflow_ops.py check-placeholders` to verify nothing was missed.

## 1. Project Mission & Objectives
- **Project Name:** `WMS Core System`
- **Primary Objective:** `Warehouse Management System covering accurate inbound receiving, storage/bin putaway, outbound picking/dispatch, and inventory stocktaking.`
- **Technology Stack:** `Python 3.12, FastAPI, SQLModel, SQLite/PostgreSQL, Streamlit, pytest`
- **Primary Directories:** Source `engine/, api/, ui/` | Tests `tests/`

## 2. Active Project Task Catalog
Add, reorder, or remove tasks as your roadmap evolves:

### Task 1 — `Implement WMS Core Module`
- **Objective:** `Build inbound, putaway, picking, or stocktake features with atomic stock ledger updates, API validation, and tests.`
- **Target Scope:** `engine/, api/, ui/` / `tests/`
- **Acceptance Criteria:** `Unit/integration tests pass (pytest -v 100%), compile check succeeds, engine/ stays pure Python, and stock ledger invariants hold with zero negative-stock leaks.`

### Task 2 — `Fix Inventory or Workflow Bug Safely`
- **Objective:** `Reproduce defect with a failing test, fix root cause without weakening stock/auth guards, and verify callers.`
- **Target Scope:** `engine/, api/, ui/` / `tests/`
- **Acceptance Criteria:** `Regression test fails before fix and passes after; pytest -v passes 100% with zero unintended diff or stock discrepancy.`

### Task 3 — `Verify & Publish WMS Analytics Report`
- **Objective:** `Generate inventory reconciliation, stock-aging, or operational KPI reports verified 100% by script.`
- **Target Scope:** `engine/, ui/` / `tests/`
- **Acceptance Criteria:** `100% numeric parity against ledger data, zero PII exposure, and clean export format.`

## 3. Domain Constraints & Never Cut List
- **Domain Constraints (Hard Don'ts):** `Inventory Ledger Invariant (mutate inventory_balances only via engine/inventory_service.py with atomic stock_movements), Non-Negative Stock Rule (qty_on_hand/qty_allocated/available_qty >= 0), engine/ pure-Python isolation (no FastAPI/Streamlit imports), Strict Test Gate (pytest -v 100% pass)`
- **High-Blast-Radius Modules:** `engine/inventory_service.py, engine/models.py, engine/database.py, api/main.py`
- **Never Cut List:** `Transactional inventory locks, immutable stock_movements ledger, Non-Negative Stock guards, engine/ isolation, pytest -v gate`

## 4. Authoritative Verification Commands
- **Install / Setup:** `pip install -r requirements.txt`
- **Run / Dev:** `uvicorn api.main:app --reload`
- **Build:** `N/A`
- **Test:** `pytest -v`
- **Lint / Typecheck:** `python3 -m compileall -q engine api ui`

## 5. Task Readiness Checklist
Before requesting `/approve` on any task above:
1. Map the task to concrete files, callers, and data/config contracts (`Static-confirmed`).
2. Confirm zero Conflict/Redundancy with existing modules or rules.
3. Define measurable acceptance criteria and rollback steps (`U1, U2...`).
