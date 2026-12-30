# Conversations Vault

- 2026-12-30 — [👑 @lead]: [Phase 7: WCS Mission Engine & Three.js 3D AS/RS Digital Twin](./2026-12-30/20261230_conversations.md) — เพิ่มตาราง WcsMission และ engine/wcs_service.py (3D Coordinate Mapper, Chebyshev Kinematics, STORE/RETRIEVE Lifecycle, Fault/Retry, 3D Snapshot), เปิด 8 REST API ใต้ /api/wcs/*, สร้าง Three.js 3D AS/RS Digital Twin (ui/components/asrs_3d.py) พร้อมแท็บควบคุม WCS และปุ่มทางลัดใน ui/app.py, ทดสอบ pytest -v ผ่าน 50/50 (100%) และออก release v1.2.0

- 2026-12-30 — [👑 @lead]: [Master Data Management (Custom SKU & Location UI)](./2026-12-30/20261230_conversations.md) — สร้าง engine/master_data_service.py (create_item, create_location, idempotent generate_storage_bins), เพิ่ม GET/POST /api/items และ /api/locations ใน api/main.py, เพิ่มแท็บ Master Data ใน ui/app.py พร้อมอัปเดต dropdown อัตโนมัติ, ทดสอบ pytest -v ผ่าน 43/43 (100%) และ push ขึ้น origin/main

- 2026-12-30 — [👑 @lead]: [Add Safe Reset Database Button in Sidebar](./2026-12-30/20261230_conversations.md) — เพิ่ม reset_database(reseed=True) ใน engine/database.py (re-export ใน engine/seed.py), เพิ่มส่วน Danger Zone: Reset System ใน Sidebar ของ ui/app.py พร้อม checkbox ยืนยัน + reseed + ล้าง session state, เพิ่ม tests/test_reset_database.py, ทดสอบ pytest -v ผ่าน 39/39 (100%) และ push ขึ้น origin/main

- 2026-12-30 — [👑 @lead]: [Streamlit Community Cloud Standalone Direct-Engine Refactor](./2026-12-30/20261230_conversations.md) — ปรับ ui/app.py ให้เรียก engine/ โดยตรงครบ 5 แท็บ (ไม่ยิง localhost:8000), คง ROOT_DIR ใน sys.path, ซิงก์ st.secrets DATABASE_URL, เรียก init_db() ตอนเปิดแอป + ปุ่มสร้างข้อมูลจำลอง (Seed Demo Data) บน Sidebar, ตรวจ requirements.txt/packages.txt, ทดสอบ pytest -v ผ่าน 37/37 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Fix Streamlit Cloud sys.path Import in ui/app.py](./2026-12-29/20261229_conversations.md) — เพิ่ม ROOT_DIR เข้า sys.path ด้านบนสุดของ ui/app.py และ ui/components/scanner.py, ตรวจ __init__.py ครบ, ทดสอบ runpy จากโฟลเดอร์ ui/ และ pytest -v ผ่าน 36/36 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 6 Mobile Barcode/QR Scanner, Thai PDF Labels & Cloud Deployment (v1.1.0)](./2026-12-29/20261229_conversations.md) — สร้าง engine/barcode_service.py (zxing-cpp + Pillow), ui/components/scanner.py, engine/label_service.py (Sarabun Thai PDF 100x75mm & 100x50mm), เพิ่ม Label API Endpoints + UI Integration, อัปเกรด engine/database.py (PostgreSQL/Supabase/Neon + tomllib secrets), สร้าง engine/init_cloud_db.py, Dockerfile, render.yaml, packages.txt, .env.example, .streamlit/secrets.toml.example, docs/DEPLOYMENT.md, ทดสอบ pytest -v ผ่าน 36/36 (100%), ติด tag v1.1.0 และ push origin main --tags

- 2026-12-29 — [👑 @lead]: [Phase 5 Blind Cycle Count, REST API, UI, KPI Dashboard & v1.0.0 Release](./2026-12-29/20261229_conversations.md) — สร้าง engine/cycle_count_service.py (Blind DTO ไม่เปิดเผยยอดระบบ + PENDING_APPROVAL + approve ผ่าน adjust_stock), engine/kpi_service.py (Accuracy/Space/Fill Rate/Near-Expiry 30d), api/main.py (FastAPI ครบวงจร + 400/404/409), ui/app.py (Streamlit 5 แท็บ), README.md, ทดสอบ pytest -v ผ่าน 32/32 (100%), ติด tag v1.0.0 และ push origin main --tags

- 2026-12-29 — [👑 @lead]: [Phase 4 Outbound Picking, Short-Pick Handling & Dispatch](./2026-12-29/20261229_conversations.md) — สร้าง engine/outbound_service.py (get_optimized_pick_list, confirm_pick พร้อม Short-Pick + DEALLOCATE + คิว Cycle Count, และ atomic dispatch_order พร้อม State Machine Guard), เพิ่ม TaskStatus.SHORT_PICKED และ MovementType.DEALLOCATE, ทดสอบ pytest -v ผ่าน 29/29 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 3 Inventory Control, FEFO Allocation & Concurrency](./2026-12-29/20261229_conversations.md) — อัปเกรด engine/inventory_service.py (transfer_stock, adjust_stock, ยุบรวม capacity helpers และ atomic conditional ALLOCATE), สร้าง engine/allocation_service.py (FEFO+FIFO multi-bin/multi-lot, concurrency lock, BACKORDER rollback, PICK tasks), เพิ่ม OrderStatus.BACKORDER, ทดสอบ pytest -v ผ่าน 25/25 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 2 Inbound Receiving & Directed Putaway Engine](./2026-12-29/20261229_conversations.md) — พัฒนา engine/exceptions.py, engine/inventory_service.py (atomic record_movement + reconcile_ledger), engine/inbound_service.py (create_inbound_order, receive_goods, suggest_putaway_bin, confirm_putaway), เพิ่ม TaskStatus.COMPLETED และ pytest.ini, ทดสอบ pytest -v ผ่าน 20/20 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 1 Foundation, Database Schema & Seed Data](./2026-12-29/20261229_conversations.md) — พัฒนา engine/database.py (SQLite+PostgreSQL), engine/models.py (9 ตาราง + Unique/CHECK constraints + available_qty), engine/seed.py (idempotent 24 locations + 10 SKUs), อัปเดต docs/DATABASE_SCHEMA.md, ทดสอบ pytest -v ผ่าน 10/10 (100%) และ push ขึ้น origin/main

- 2026-12-29 — [👑 @lead]: [Phase 0 WMS Core System Initialization](./2026-12-29/20261229_conversations.md) — ตั้งต้นโปรเจกต์ WMS Core System (Python FastAPI + SQLModel + Streamlit + pytest), บันทึกกฎเหล็กใน AGENTS.md และ .agents/rules/wms-rules.md, เขียน docs/PRD.md และ docs/DATABASE_SCHEMA.md, ติดตั้ง .venv (pytest 9.2.0), และ push ขึ้น origin/main

*(Entries are prepended automatically by `python .agents/scripts/workflow_ops.py log-turn`.)*
