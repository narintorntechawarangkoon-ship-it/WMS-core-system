# Product Requirements Document (PRD) — WMS Core System (MVP)

## 1. Executive Summary
**WMS Core System** คือระบบบริหารจัดการคลังสินค้า (Warehouse Management System) ที่ออกแบบด้วยสถาปัตยกรรมแยกชั้นชัดเจน (Clean Architecture) บน **Python (`FastAPI + SQLModel + SQLite/PostgreSQL Ready + Streamlit UI + pytest`)** โดยเน้นความถูกต้องของสต็อกระดับบัญชี (Ledger-grade Inventory Accuracy), การติดตามล็อตและวันหมดอายุแบบ **FEFO (First-Expired-First-Out)**, และความสามารถในการตรวจสอบย้อนหลังได้ 100%

---

## 2. System Architecture & Non-Negotiable Invariants

### 2.1 Layered Directory Architecture
| Layer | Folder | Responsibility | Hard Boundary |
|---|---|---|---|
| **Domain & Business Logic** | `engine/` | SQLModel models, DB session factory, Inventory Ledger Service, FEFO allocator, Order State Machine, Cycle Count logic | **Pure Python + SQLModel เท่านั้น** — ห้าม import `fastapi` หรือ `streamlit` เด็ดขาด |
| **API Layer** | `api/` | FastAPI REST endpoints, request/response schemas, HTTP error mapping | ห้ามแก้ตาราง `inventory_balances` เอง ต้องเรียกผ่าน `engine/` |
| **UI Layer** | `ui/` | Streamlit Web Dashboard & Barcode Scanner interface | สื่อสารผ่าน `api/` หรือ read-only query ผ่าน service ที่กำหนด |
| **Automated Tests** | `tests/` | Unit tests (`engine/`) และ Integration tests (`api/` via `httpx`) ด้วย `pytest` | ต้องผ่าน 100% (`pytest -v`) ก่อน commit/push ทุก Phase |
| **Documentation** | `docs/` | `PRD.md`, `DATABASE_SCHEMA.md` | อัปเดตให้ตรงกับ schema และ state machine จริงเสมอ |

### 2.2 Core Engineering Invariants
1. **Inventory Ledger Invariant:** ห้ามแก้ไขตาราง `inventory_balances` โดยตรงจากภายนอก `engine/inventory_service.py` ทุกการเปลี่ยนแปลงยอดสต็อกต้องบันทึกแถวใหม่ใน `stock_movements` (Immutable Audit Ledger) ภายใน **Database Transaction เดียวกัน** เสมอ
2. **Non-Negative Stock Rule:** ค่า `qty_on_hand`, `qty_allocated`, และ `available_qty` (`qty_on_hand - qty_allocated`) ต้องมีค่า `>= 0` ตลอดเวลา ทั้งในระดับ Domain Validation และระดับ Database `CHECK` constraint
3. **Database Portability:** พัฒนาและทดสอบได้ทันทีด้วย SQLite และสลับไปใช้ PostgreSQL บน Production ได้ทันทีผ่านตัวแปร `DATABASE_URL` โดยไม่แก้ Business Logic
4. **Strict Test Gate:** ทุก Phase ต้องผ่าน `pytest -v` 100% (`0 failed, 0 errors`) ก่อนปิดงานและส่งขึ้น `origin/main`

---

## 3. MVP Scope — 4 Core Modules

### Module 1: Inbound & Putaway (รับสินค้าเข้าคลังและจัดเก็บเข้าช่อง)
- **Receiving (รับสินค้าเข้า):**
  - สร้างและบันทึกการรับสินค้าเข้าพื้นที่พักสินค้า (`RECEIVING` / Staging Location)
  - ระบุรหัสสินค้า (`SKU`), จำนวนรับเข้า (`qty > 0`), หมายเลขล็อต (`lot_number`), และวันหมดอายุ (`expiry_date`)
  - รองรับการสแกนบาร์โค้ด SKU และ Location ผ่านหน้า UI
  - บันทึก Movement ประเภท `RECEIVE` และเพิ่ม `qty_on_hand` ใน `inventory_balances` ภายใน Transaction เดียวกัน
- **Putaway (จัดเก็บเข้า Storage Bin):**
  - ย้ายสินค้าจากโซน `RECEIVING` ไปยังช่องเก็บจริง (`STORAGE` Bin)
  - ตรวจสอบสต็อกพร้อมใช้ (`available_qty`) ที่ต้นทางก่อนย้าย ป้องกันยอดติดลบ
  - บันทึก Movement ประเภท `PUTAWAY` (หรือคู่ `TRANSFER_OUT` / `TRANSFER_IN`) แบบ Atomic

### Module 2: Inventory & FEFO (บริหารยอดคงคลังและเรียงลำดับหมดอายุก่อนจ่ายก่อน)
- **Single Source of Inventory Truth:**
  - ติดตามยอดคงคลังแยกตามมิติ `(sku_id, location_id, lot_id)`
  - คำนวณ `available_qty = qty_on_hand - qty_allocated` แบบเรียลไทม์
- **FEFO Ordering (First-Expired-First-Out):**
  - คัดเลือกสต็อกพร้อมจ่ายโดยเรียงจาก `expiry_date ASC` (ล็อตที่ไม่มีวันหมดอายุอยู่ท้ายสุด) และเรียงรองตาม `received_at ASC` / `id ASC` เพื่อให้ผลลัพธ์คงที่ (Deterministic)
  - ป้องกันการจ่ายสินค้าที่หมดอายุแล้ว (Expired Lot Guard) หรือสินค้าในโซนกักกัน (`QUARANTINE`)
- **Internal Transfer & Audit Trail:**
  - รองรับการโอนย้ายสต็อกระหว่าง Bin (`TRANSFER`) และการดูประวัติ `stock_movements` ย้อนหลังตาม SKU, Lot, Location, หรือ Reference Document

### Module 3: Outbound & Picking (คำสั่งจ่าย การจองสต็อก และการหยิบสินค้า)
- **Order Creation & Confirmation:**
  - สร้างใบเบิก/คำสั่งจ่าย (`OutboundOrder`) พร้อมรายการสินค้า (`OutboundOrderLine`) ในสถานะ `DRAFT` และเปิดใช้งานเป็น `OPEN`
- **FEFO Allocation (จองสต็อกอัตโนมัติ):**
  - ระบบจองสต็อกตามลำดับ FEFO โดยเพิ่ม `qty_allocated` ใน `inventory_balances` และบันทึก `ALLOCATE` ใน `stock_movements`
  - หากสต็อกรวมพร้อมใช้ (`available_qty`) ไม่เพียงพอตามจำนวนสั่ง ระบบต้องปฏิเสธและ Rollback ทั้ง Transaction (ห้ามจองเกินจนติดลบ)
- **Picking & Barcode Verification:**
  - สร้าง Pick Tasks ระบุ `Location`, `SKU`, `Lot`, `Expiry`, และจำนวนที่ต้องหยิบ
  - พนักงานสแกนยืนยัน Location และ SKU เพื่อยืนยันการหยิบ (`PICK`)
- **Dispatch (ปล่อยสินค้าออกจากคลัง):**
  - ยืนยันการส่งมอบ (`DISPATCH`) ตัดลดทั้ง `qty_on_hand` และ `qty_allocated` พร้อมบันทึก Movement ประเภท `DISPATCH` แบบ Atomic

### Module 4: Blind Cycle Count (ตรวจนับสต็อกแบบปิดยอด)
- **Blind Count Task Generation:**
  - สร้างรอบตรวจนับตาม Location หรือ SKU โดย **ซ่อนค่า `expected_qty` (`qty_on_hand`)** ไม่ให้แสดงบนหน้าจอผู้ตรวจนับ เพื่อป้องกันอคติในการนับ
- **Physical Count Entry:**
  - ผู้ตรวจนับสแกน Location และ SKU แล้วกรอกจำนวนที่นับได้จริง (`counted_qty >= 0`)
- **Variance Review & Approval Adjustment:**
  - ระบบคำนวณส่วนต่าง (`variance = counted_qty - expected_qty`) ให้หัวหน้าคลังตรวจสอบ
  - เมื่อกดอนุมัติ ระบบปรับยอดผ่าน `engine/inventory_service.py` ด้วย Movement ประเภท `ADJUST_IN` หรือ `ADJUST_OUT` ภายใน Transaction เดียวกัน
  - **Safety Guard:** ห้ามปรับลดยอดจน `qty_on_hand < qty_allocated` (ป้องกัน `available_qty` ติดลบ)

---

## 4. Outbound Order State Machine

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> OPEN : confirm_order()
    OPEN --> ALLOCATED : allocate_fefo()
    ALLOCATED --> PICKED : confirm_picking()
    PICKED --> DISPATCHED : dispatch_order()
    DISPATCHED --> [*]
```

### State Transition Matrix & Stock Effects
| Current State | Next State | Trigger Action | Validation & Guardrails | Inventory / Ledger Effect |
|---|---|---|---|---|
| *(new)* | `DRAFT` | Create Order | มีอย่างน้อย 1 Order Line, `qty_ordered > 0` | ยังไม่มีผลต่อสต็อก |
| `DRAFT` | `OPEN` | Confirm Order | ตรวจสอบ SKU และจำนวนสั่งถูกต้องทั้งหมด | ยังไม่มีผลต่อสต็อก |
| `OPEN` | `ALLOCATED` | Allocate (FEFO) | สต็อกพร้อมใช้ (`available_qty`) เพียงพอทุก Line และยังไม่หมดอายุ | เพิ่ม `qty_allocated` ตามล็อต FEFO + บันทึก `stock_movements (ALLOCATE)` |
| `ALLOCATED` | `PICKED` | Confirm Picking | ยืนยันการหยิบครบทุก Pick Task ตรง SKU/Lot/Bin | ย้าย/ยืนยันสถานะหยิบ (บันทึก `stock_movements (PICK)` หากย้ายเข้า Staging) |
| `PICKED` | `DISPATCHED` | Dispatch Order | ทุกรายการผ่านการหยิบครบถ้วน | ลด `qty_on_hand` และลด `qty_allocated` เท่ากัน + บันทึก `stock_movements (DISPATCH)` |

> **Strict Transition Rule:** ห้ามข้ามสถานะ (เช่น `DRAFT -> ALLOCATED` หรือ `OPEN -> DISPATCHED`) และหากยกเลิกออเดอร์ในสถานะ `ALLOCATED` ในเฟสถัดไป จะต้องคืนยอด `qty_allocated` (`DEALLOCATE`) ผ่าน `engine/inventory_service.py` แบบ Atomic เสมอ

---

## 5. Implementation Roadmap (Phased Delivery)
- **Phase 0 (Current):** โครงสร้างโปรเจกต์, กฎเหล็กสถาปัตยกรรม, `requirements.txt`, `.gitignore`, `docs/PRD.md`, `docs/DATABASE_SCHEMA.md`, Virtual Environment และ GitHub Integration
- **Phase 1:** ออกแบบและสร้าง SQLModel Database Schema (`engine/models.py`, `engine/db.py`) + อัปเดต `docs/DATABASE_SCHEMA.md` + Unit Tests ยืนยัน `CHECK` constraints
- **Phase 2:** พัฒนา `engine/inventory_service.py` (Ledger Invariant, Non-Negative Guard, Inbound/Putaway, Transfer, FEFO Query) + Unit Tests ครบทุก Edge Case
- **Phase 3:** พัฒนา Outbound Order State Machine (`DRAFT -> OPEN -> ALLOCATED -> PICKED -> DISPATCHED`) และ Blind Cycle Count ใน `engine/` + Unit Tests
- **Phase 4:** พัฒนา FastAPI REST Endpoints ใน `api/` + Integration Tests (`httpx` + `pytest`)
- **Phase 5:** พัฒนา Streamlit Web & Barcode Scanner UI ใน `ui/` + End-to-End Verification
