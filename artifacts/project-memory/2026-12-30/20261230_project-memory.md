# Architecture Decision Records (2026-12-30)

## ADR-006: Standalone Streamlit Community Cloud Mode (Direct engine/ Calls Without Render)
- **Status:** Accepted
- **Context:** Deploying WMS directly on Streamlit Community Cloud without hosting a separate FastAPI Render server requires ui/app.py to call engine/ directly, sync st.secrets DATABASE_URL cleanly, and run init_db() + idempotent seed_data() from the UI.
- **Decision:** Refactor ui/app.py to call engine/*_service.py directly via cached SQLModel engine initialized with init_db(); sync st.secrets DATABASE_URL into os.environ before engine creation to preserve engine/ pure-Python isolation (zero streamlit import); retain api/main.py for optional external REST integrations.
