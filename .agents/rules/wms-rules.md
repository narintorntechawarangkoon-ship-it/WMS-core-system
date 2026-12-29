# WMS Core System — Architecture & Domain Hard Rules

> **Scope:** Authoritative domain and engineering invariants for `WMS Core System` (`Python 3.12 + FastAPI + SQLModel + SQLite/PostgreSQL + Streamlit + pytest`). Linked from [AGENTS.md](../../AGENTS.md) and [coding-and-safety.md](./coding-and-safety.md).

## 1. Architectural Layer Isolation (`engine/` Purity)
- `engine/` holds pure domain models, database abstractions, and business logic only.
- Code inside `engine/` MUST NEVER import `fastapi`, `starlette`, `uvicorn`, or `streamlit`.
- `api/` (FastAPI) and `ui/` (Streamlit) are thin delivery layers that delegate all domain mutations and business rules to `engine/`.

## 2. Inventory Ledger Invariant
- Direct mutations (`INSERT`, `UPDATE`, `DELETE`) against the `inventory_balances` table from outside `engine/inventory_service.py` are strictly prohibited.
- Every stock quantity change (receiving, putaway, transfer, allocation, deallocation, picking, dispatch, or approved cycle-count adjustment) MUST append an immutable audit record to `stock_movements` and update `inventory_balances` inside the **same atomic database transaction**.
- If either the movement insert or balance update fails, the entire transaction MUST roll back cleanly.

## 3. Non-Negative Stock Rule
- Under no circumstances may `qty_on_hand`, `qty_allocated`, or `available_qty` (`qty_on_hand - qty_allocated`) drop below `0`.
- Enforce non-negative constraints both in domain validation inside `engine/inventory_service.py` and via database-level `CHECK` constraints (`qty_on_hand >= 0`, `qty_allocated >= 0`, `qty_allocated <= qty_on_hand`).
- Outbound allocation and picking MUST reject requests exceeding `available_qty` and follow FEFO (First-Expired-First-Out) ordering deterministically.

## 4. Order State Machine Integrity
- Outbound orders MUST transition strictly through valid states:
  `DRAFT -> OPEN -> ALLOCATED -> PICKED -> DISPATCHED`
- Skipping mandatory states or mutating stock without a matching valid transition is prohibited.

## 5. Strict Test Gate (`pytest -v`)
- Before completing any Phase or running `git commit` / `git push`, execute `pytest -v` and verify **100% pass (`0 failed, 0 errors`)**.
- Never commit, push, or bypass failing tests; fix the root cause in code and re-run the full suite until all tests pass.

## 6. Git Workflow Policy (Trunk-Based + Hook-Aligned)
- Work directly on `main` using clean, atomic, phase-scoped commits aligned with `AGENTS.md` §2 and `.agents/hooks.json` (which blocks unauthorized branch creation and destructive Git resets/cleans).
- Always run Pre-Action Backup (`workflow_ops.py backup`), verify `pytest -v` (100% pass) and `verify_workflow.py` (`0 errors`), then commit and push to `origin main`.
