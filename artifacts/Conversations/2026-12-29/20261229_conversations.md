# Conversation Log (2026-12-29)

## Topic: Phase 0 WMS Core System Initialization
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
ตั้งต้นโปรเจกต์ WMS Core System (Python FastAPI + SQLModel + Streamlit + pytest), บันทึกกฎเหล็กใน AGENTS.md และ .agents/rules/wms-rules.md, เขียน docs/PRD.md และ docs/DATABASE_SCHEMA.md, ติดตั้ง .venv (pytest 9.2.0), และ push ขึ้น origin/main

---

## Topic: Phase 1 Foundation, Database Schema & Seed Data
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
พัฒนา engine/database.py (SQLite+PostgreSQL), engine/models.py (9 ตาราง + Unique/CHECK constraints + available_qty), engine/seed.py (idempotent 24 locations + 10 SKUs), อัปเดต docs/DATABASE_SCHEMA.md, ทดสอบ pytest -v ผ่าน 10/10 (100%) และ push ขึ้น origin/main

---

## Topic: Phase 2 Inbound Receiving & Directed Putaway Engine
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
พัฒนา engine/exceptions.py, engine/inventory_service.py (atomic record_movement + reconcile_ledger), engine/inbound_service.py (create_inbound_order, receive_goods, suggest_putaway_bin, confirm_putaway), เพิ่ม TaskStatus.COMPLETED และ pytest.ini, ทดสอบ pytest -v ผ่าน 20/20 (100%) และ push ขึ้น origin/main

---

## Topic: Phase 3 Inventory Control, FEFO Allocation & Concurrency
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
อัปเกรด engine/inventory_service.py (transfer_stock, adjust_stock, ยุบรวม capacity helpers และ atomic conditional ALLOCATE), สร้าง engine/allocation_service.py (FEFO+FIFO multi-bin/multi-lot, concurrency lock, BACKORDER rollback, PICK tasks), เพิ่ม OrderStatus.BACKORDER, ทดสอบ pytest -v ผ่าน 25/25 (100%) และ push ขึ้น origin/main

---

## Topic: Phase 4 Outbound Picking, Short-Pick Handling & Dispatch
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
สร้าง engine/outbound_service.py (get_optimized_pick_list, confirm_pick พร้อม Short-Pick + DEALLOCATE + คิว Cycle Count, และ atomic dispatch_order พร้อม State Machine Guard), เพิ่ม TaskStatus.SHORT_PICKED และ MovementType.DEALLOCATE, ทดสอบ pytest -v ผ่าน 29/29 (100%) และ push ขึ้น origin/main

---

## Topic: Phase 5 Blind Cycle Count, REST API, UI, KPI Dashboard & v1.0.0 Release
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
สร้าง engine/cycle_count_service.py (Blind DTO ไม่เปิดเผยยอดระบบ + PENDING_APPROVAL + approve ผ่าน adjust_stock), engine/kpi_service.py (Accuracy/Space/Fill Rate/Near-Expiry 30d), api/main.py (FastAPI ครบวงจร + 400/404/409), ui/app.py (Streamlit 5 แท็บ), README.md, ทดสอบ pytest -v ผ่าน 32/32 (100%), ติด tag v1.0.0 และ push origin main --tags

---

## Topic: Phase 6 Mobile Barcode/QR Scanner, Thai PDF Labels & Cloud Deployment (v1.1.0)
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
สร้าง engine/barcode_service.py (zxing-cpp + Pillow), ui/components/scanner.py, engine/label_service.py (Sarabun Thai PDF 100x75mm & 100x50mm), เพิ่ม Label API Endpoints + UI Integration, อัปเกรด engine/database.py (PostgreSQL/Supabase/Neon + tomllib secrets), สร้าง engine/init_cloud_db.py, Dockerfile, render.yaml, packages.txt, .env.example, .streamlit/secrets.toml.example, docs/DEPLOYMENT.md, ทดสอบ pytest -v ผ่าน 36/36 (100%), ติด tag v1.1.0 และ push origin main --tags

---

## Topic: Fix Streamlit Cloud sys.path Import in ui/app.py
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
เพิ่ม ROOT_DIR เข้า sys.path ด้านบนสุดของ ui/app.py และ ui/components/scanner.py, ตรวจ __init__.py ครบ, ทดสอบ runpy จากโฟลเดอร์ ui/ และ pytest -v ผ่าน 36/36 (100%) และ push ขึ้น origin/main
