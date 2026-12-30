# Architecture Decision Records (2026-12-30)

## ADR-006: Standalone Streamlit Community Cloud Mode (Direct engine/ Calls Without Render)
- **Status:** Accepted
- **Context:** Deploying WMS directly on Streamlit Community Cloud without hosting a separate FastAPI Render server requires ui/app.py to call engine/ directly, sync st.secrets DATABASE_URL cleanly, and run init_db() + idempotent seed_data() from the UI.
- **Decision:** Refactor ui/app.py to call engine/*_service.py directly via cached SQLModel engine initialized with init_db(); sync st.secrets DATABASE_URL into os.environ before engine creation to preserve engine/ pure-Python isolation (zero streamlit import); retain api/main.py for optional external REST integrations.

## ADR-007: Phase 7 WCS Mission Engine and Three.js 3D AS/RS Digital Twin
- **Status:** Accepted
- **Context:** Integrate an automated WCS mission queue, Chebyshev kinematics calculator, REST endpoints, and Three.js 3D AS/RS viewport while preserving pure-Python engine isolation and single-writer InventoryBalance invariants.
- **Decision:** Added WcsMission SQLModel table, pure-Python engine/wcs_service.py with atomic confirm_putaway/confirm_pick commit=False callbacks, 8 /api/wcs/* endpoints, standalone ui/components/asrs_3d.py Three.js visualizer, and AS/RS 3D tab + shortcuts in ui/app.py.
