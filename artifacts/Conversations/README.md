# Conversations Vault

- 2026-12-29 — [👑 @lead]: [Phase 2 Inbound Receiving & Directed Putaway Engine](./2026-12-29/20261229_conversations.md) — พัฒนา engine/exceptions.py, engine/inventory_service.py (atomic record_movement + reconcile_ledger), engine/inbound_service.py (create_inbound_order, receive_goods, suggest_putaway_bin, confirm_putaway), เพิ่ม TaskStatus.COMPLETED และ pytest.ini, ทดสอบ pytest -v ผ่าน 20/20 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 1 Foundation, Database Schema & Seed Data](./2026-12-29/20261229_conversations.md) — พัฒนา engine/database.py (SQLite+PostgreSQL), engine/models.py (9 ตาราง + Unique/CHECK constraints + available_qty), engine/seed.py (idempotent 24 locations + 10 SKUs), อัปเดต docs/DATABASE_SCHEMA.md, ทดสอบ pytest -v ผ่าน 10/10 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 0 WMS Core System Initialization](./2026-12-29/20261229_conversations.md) — ตั้งต้นโปรเจกต์ WMS Core System (Python FastAPI + SQLModel + Streamlit + pytest), บันทึกกฎเหล็กใน AGENTS.md และ .agents/rules/wms-rules.md, เขียน docs/PRD.md และ docs/DATABASE_SCHEMA.md, ติดตั้ง .venv (pytest 9.2.0), และ push ขึ้น origin/main

*(Entries are prepended automatically by `python .agents/scripts/workflow_ops.py log-turn`.)*
