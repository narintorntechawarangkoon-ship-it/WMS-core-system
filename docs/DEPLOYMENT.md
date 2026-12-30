# Cloud Deployment Guide — WMS Core System (`v1.1.0`)

คู่มือนี้สรุปขั้นตอนการนำ **WMS Core System** ขึ้น **Streamlit Community Cloud** โดยตรง (**ไม่ต้องเปิด Render แยก** เพราะ `ui/app.py` เรียกใช้ `engine/` และ `init_db()` โดยตรง):
1. **Database:** PostgreSQL บน **Supabase** หรือ **Neon** (`sslmode=require` + Row-Level Locking `FOR UPDATE`)
2. **All-in-One Web App (แนะนำ):** **Streamlit** บน **Streamlit Community Cloud** (`ui/app.py`) — เรียก `engine/` ตรง, สร้างตาราง `init_db()` อัตโนมัติ, มีปุ่ม **"สร้างข้อมูลจำลอง (Seed Demo Data)"** บน Sidebar, รองรับกล้องมือถือสแกน Barcode/QR และดาวน์โหลดฉลาก PDF ภาษาไทย
3. **Optional REST API:** หากต้องการเปิด FastAPI แยกให้ระบบภายนอกเรียกใช้ สามารถ Deploy `api/main.py` บน **Render** ผ่าน `Dockerfile` และ `render.yaml` เสริมได้

---

## ขั้นที่ 1: สร้างฐานข้อมูล PostgreSQL (Supabase หรือ Neon)

### ตัวเลือก A: Neon (แนะนำ — ตั้งค่าง่ายและรองรับ Serverless)
1. สมัครใช้งานที่ https://neon.tech และสร้างโปรเจกต์ใหม่ชื่อ `wms-core-system`
2. ไปที่หน้า **Connection Details** เลือก Connection String แบบ **Direct / Pooled** (รูปแบบ `postgresql://user:password@ep-xxx.neon.tech/neondb?sslmode=require`)
3. เก็บ Connection String นี้ไว้ใช้เป็นค่า `DATABASE_URL` *(ห้าม commit ลง Git เด็ดขาด)*

### ตัวเลือก B: Supabase
1. สมัครใช้งานที่ https://supabase.com และสร้างโปรเจกต์ใหม่
2. ไปที่ **Project Settings → Database → Connection string → URI**
3. คัดลอก URI (หากขึ้นต้นด้วย `postgres://` ระบบใน `engine/database.py` จะแปลงเป็น `postgresql+psycopg://` และเปิด `sslmode=require` ให้อัตโนมัติ)

### สร้างตารางและ Seed ข้อมูลเริ่มต้นขึ้น Cloud DB (รันครั้งเดียวหรือรันซ้ำได้อย่างปลอดภัย)
```bash
export DATABASE_URL="postgresql://USER:PASSWORD@HOST:5432/DB_NAME?sslmode=require"
python -m engine.init_cloud_db
```
ผลลัพธ์ที่ถูกต้อง:
```text
[Cloud DB Init OK] {'locations_created': 24, 'items_created': 10}
```
*(หากรันซ้ำอีกครั้งจะได้ `{'locations_created': 0, 'items_created': 0}` โดยไม่สร้างข้อมูลซ้ำ)*

---

## ขั้นที่ 2: Deploy FastAPI Backend บน Render

1. เชื่อมต่อ GitHub Repository `WMS-core-system` กับ https://render.com
2. เลือก **New + → Blueprint** (ใช้ไฟล์ `render.yaml` ในโปรเจกต์โดยอัตโนมัติ) หรือเลือก **Web Service** ที่ชี้ไปยัง `Dockerfile`
3. ตั้งค่า **Environment Variables** ใน Render Dashboard:
   - `DATABASE_URL`: ใส่ Connection String ของ Supabase / Neon จากขั้นที่ 1
   - `DB_SSLMODE`: `require`
4. กด **Deploy** แล้วตรวจสอบความพร้อมที่ `https://<your-render-service>.onrender.com/health` → ต้องได้ `{"status": "ok"}`
5. ตรวจสอบ OpenAPI Docs ได้ที่ `https://<your-render-service>.onrender.com/docs`

---

## ขั้นที่ 3: Deploy Streamlit UI บน Streamlit Community Cloud

1. เข้าสู่ https://share.streamlit.io และกด **New app**
2. เลือก Repository: `WMS-core-system`, Branch: `main`, Main file path: **`ui/app.py`**
   - Streamlit Cloud จะอ่านแพ็กเกจ Python จาก `requirements.txt` และแพ็กเกจฟอนต์ระบบจาก `packages.txt` อัตโนมัติ
   - กล้องมือถือ (`st.camera_input`) ต้องใช้งานผ่าน **HTTPS** ซึ่ง Streamlit Community Cloud เปิดให้โดยอัตโนมัติ
3. ไปที่ **App Settings → Secrets** แล้ววางค่าตามแม่แบบใน `.streamlit/secrets.toml.example`:
   ```toml
   DATABASE_URL = "postgresql://USER:PASSWORD@HOST:5432/DB_NAME?sslmode=require"
   API_BASE_URL = "https://<your-render-service>.onrender.com"
   ```
4. กด **Save & Reboot App**
5. ตรวจสอบสถานะใน Sidebar ด้านซ้ายว่าแสดง **`API Connected`** แล้วเริ่มใช้งานทั้ง 5 แท็บ (สแกนกล้องมือถือ + พิมพ์ฉลาก PDF ภาษาไทย) ได้ทันที

---

## ขั้นที่ 4: เช็กลิสต์ความปลอดภัยก่อน Production
- ตรวจสอบ `.gitignore` บล็อก `.env`, `.env.*` (ยกเว้น `.env.example`), `.streamlit/secrets.toml`, และ `*.db` ครบถ้วน
- ใช้ `pool_pre_ping=True` และ `pool_recycle=300` (ตั้งค่าไว้แล้วใน `engine/database.py`) เพื่อป้องกัน Idle Connection Drop บน Cloud PostgreSQL
- ยืนยันว่า `engine/allocation_service.py` ใช้ Row-Level Locking (`SELECT ... FOR UPDATE`) เมื่อเชื่อมต่อกับ PostgreSQL เพื่อป้องกัน Double Allocation
- รันชุดทดสอบ `pytest -v` ผ่าน 100% ทุกครั้งก่อนปล่อยเวอร์ชันใหม่
