# Conversation Log (2026-12-30)

## Topic: Streamlit Community Cloud Standalone Direct-Engine Refactor
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
ปรับ ui/app.py ให้เรียก engine/ โดยตรงครบ 5 แท็บ (ไม่ยิง localhost:8000), คง ROOT_DIR ใน sys.path, ซิงก์ st.secrets DATABASE_URL, เรียก init_db() ตอนเปิดแอป + ปุ่มสร้างข้อมูลจำลอง (Seed Demo Data) บน Sidebar, ตรวจ requirements.txt/packages.txt, ทดสอบ pytest -v ผ่าน 37/37 (100%) และ push ขึ้น origin/main

---

## Topic: Add Safe Reset Database Button in Sidebar
- **Primary Intake:** `[👑 @lead]`
- **Test Status:** No tests executed in this turn

### Summary
เพิ่ม reset_database(reseed=True) ใน engine/database.py (re-export ใน engine/seed.py), เพิ่มส่วน Danger Zone: Reset System ใน Sidebar ของ ui/app.py พร้อม checkbox ยืนยัน + reseed + ล้าง session state, เพิ่ม tests/test_reset_database.py, ทดสอบ pytest -v ผ่าน 39/39 (100%) และ push ขึ้น origin/main
