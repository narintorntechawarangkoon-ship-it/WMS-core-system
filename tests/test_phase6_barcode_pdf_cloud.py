from __future__ import annotations

import io
from datetime import date
from pathlib import Path
from typing import Generator

import barcode
import pytest
import qrcode
from barcode.writer import ImageWriter
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlmodel import Session, select

from api.main import app, get_db_session
from engine.barcode_service import (
    ScanPayloadType,
    decode_barcode_from_bytes,
    parse_scan_payload,
)
from engine.database import (
    create_db_engine,
    get_database_url,
    init_db,
    normalize_database_url,
)
from engine.init_cloud_db import initialize_cloud_database
from engine.label_service import (
    generate_carton_label_pdf,
    generate_location_label_pdf,
)
from engine.models import InventoryBalance
from engine.seed import seed_data


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    engine = create_db_engine("sqlite:///:memory:")
    init_db(engine)
    with Session(engine) as seed_session:
        seed_data(seed_session)

    def _override_session() -> Generator[Session, None, None]:
        with Session(engine) as test_session:
            yield test_session

    app.dependency_overrides[get_db_session] = _override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def _render_code128_png(value: str) -> bytes:
    code_cls = barcode.get_barcode_class("code128")
    bc = code_cls(value, writer=ImageWriter())
    buf = io.BytesIO()
    bc.write(buf, options={"write_text": False, "module_width": 0.3, "dpi": 300, "quiet_zone": 6.5})
    return buf.getvalue()


def _render_qr_png(value: str) -> bytes:
    qr = qrcode.QRCode(version=None, box_size=8, border=4)
    qr.add_data(value)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_barcode_and_qr_roundtrip_decode_and_payload_parsing() -> None:
    code128_bytes = _render_code128_png("SKU-MLK-001-LOT2612")
    decoded_1d = decode_barcode_from_bytes(code128_bytes)
    assert len(decoded_1d) >= 1
    assert decoded_1d[0].text == "SKU-MLK-001-LOT2612"

    qr_bytes = _render_qr_png("SKU-001|LOT2612|2027-12-31")
    decoded_qr = decode_barcode_from_bytes(qr_bytes)
    assert len(decoded_qr) >= 1
    assert decoded_qr[0].text == "SKU-001|LOT2612|2027-12-31"

    parsed_qr = parse_scan_payload(decoded_qr[0].text)
    assert parsed_qr.payload_type == ScanPayloadType.LOT_QR
    assert parsed_qr.sku == "SKU-001"
    assert parsed_qr.lot_no == "LOT2612"
    assert parsed_qr.expiry_date == date(2027, 12, 31)

    parsed_loc = parse_scan_payload("a-01-r01-l01-b01")
    assert parsed_loc.payload_type == ScanPayloadType.LOCATION
    assert parsed_loc.location_code == "A-01-R01-L01-B01"

    parsed_item = parse_scan_payload("8850001000011")
    assert parsed_item.payload_type == ScanPayloadType.ITEM_CODE
    assert parsed_item.item_code == "8850001000011"


def test_thai_carton_and_multipage_location_pdf_generation() -> None:
    carton_pdf = generate_carton_label_pdf(
        item_name="สบู่สมุนไพรใบเตยหอม 100 ก.",
        sku="SKU-SOAP-001",
        lot_no="LOT2612",
        location_code="A-01-R01-L01-B01",
        qty_text="24 ชิ้น",
        mfg_date="2026-12-01",
        exp_date="2027-12-31",
    )
    assert isinstance(carton_pdf, bytes)
    assert carton_pdf.startswith(b"%PDF-")
    assert len(carton_pdf) > 1000

    location_codes = [
        "A-01-R01-L01-B01",
        "A-01-R01-L01-B02",
        "A-01-R01-L01-B03",
    ]
    loc_pdf = generate_location_label_pdf(location_codes)
    assert isinstance(loc_pdf, bytes)
    assert loc_pdf.startswith(b"%PDF-")
    assert len(loc_pdf) > 1000
    assert loc_pdf.count(b"/Type /Page\n") >= 3 or loc_pdf.count(b"/Type /Page") >= 3


def test_postgresql_url_normalization_pool_config_secrets_and_for_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_pg = "postgres://wms_user:wms_pass@ep-cool-host.neon.tech:5432/wms_prod"
    normalized = normalize_database_url(raw_pg)
    assert normalized == "postgresql+psycopg://wms_user:wms_pass@ep-cool-host.neon.tech:5432/wms_prod"

    pg_engine = create_db_engine(raw_pg)
    try:
        assert pg_engine.dialect.name == "postgresql"
        assert pg_engine.pool._pre_ping is True
        assert pg_engine.pool._recycle == 300
    finally:
        pg_engine.dispose()

    monkeypatch.delenv("DATABASE_URL", raising=False)
    secrets_file = tmp_path / "secrets.toml"
    secrets_file.write_text(
        'DATABASE_URL = "postgres://supa:pass@db.supabase.co:5432/postgres"\n',
        encoding="utf-8",
    )
    resolved_from_secrets = get_database_url(secrets_path=secrets_file)
    assert resolved_from_secrets == "postgresql+psycopg://supa:pass@db.supabase.co:5432/postgres"

    compiled_sql = str(
        select(InventoryBalance)
        .with_for_update()
        .compile(dialect=postgresql.dialect())
    )
    assert "FOR UPDATE" in compiled_sql.upper()

    cloud_sqlite_url = f"sqlite:///{tmp_path / 'cloud_init_test.db'}"
    first_init = initialize_cloud_database(cloud_sqlite_url)
    second_init = initialize_cloud_database(cloud_sqlite_url)
    assert first_init == {"locations_created": 24, "items_created": 10}
    assert second_init == {"locations_created": 0, "items_created": 0}


def test_label_api_endpoints_return_pdf_response(client: TestClient) -> None:
    carton_res = client.get(
        "/api/labels/carton",
        params={
            "sku": "SKU-MLK-001",
            "lot_no": "LOT2612",
            "location_code": "A-01-R01-L01-B01",
            "qty_text": "12 ขวด",
            "mfg_date": "2026-12-01",
            "exp_date": "2027-12-31",
            "item_name": "สบู่สมุนไพรใบเตยหอม 100 ก.",
        },
    )
    assert carton_res.status_code == 200
    assert carton_res.headers["content-type"] == "application/pdf"
    assert carton_res.content.startswith(b"%PDF-")
    assert len(carton_res.content) > 1000

    loc_res = client.get(
        "/api/labels/locations",
        params={"location_codes": "A-01-R01-L01-B01,A-01-R01-L01-B02"},
    )
    assert loc_res.status_code == 200
    assert loc_res.headers["content-type"] == "application/pdf"
    assert loc_res.content.startswith(b"%PDF-")
    assert len(loc_res.content) > 1000

    all_loc_res = client.get("/api/labels/locations")
    assert all_loc_res.status_code == 200
    assert all_loc_res.headers["content-type"] == "application/pdf"
    assert all_loc_res.content.startswith(b"%PDF-")
    assert len(all_loc_res.content) > 1000


def test_ui_app_standalone_direct_engine_mode_and_syspath_init_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import runpy
    import sys

    from sqlalchemy import inspect as sa_inspect

    repo_root = Path(__file__).resolve().parents[1]
    app_path = repo_root / "ui" / "app.py"
    source = app_path.read_text(encoding="utf-8")

    assert "localhost:8000" not in source
    assert "127.0.0.1:8000" not in source
    assert "import httpx" not in source
    assert "ROOT_DIR = Path(__file__).resolve().parent.parent" in source
    assert "init_db(" in source
    assert "seed_data(" in source

    ui_db_file = tmp_path / "ui_standalone.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{ui_db_file}")

    original_sys_path = list(sys.path)
    try:
        sys.path[:] = [p for p in sys.path if Path(p).resolve() != repo_root.resolve()]
        runpy.run_path(str(app_path))
        assert str(repo_root) in sys.path
    finally:
        sys.path[:] = original_sys_path

    check_engine = create_db_engine(f"sqlite:///{ui_db_file}")
    try:
        tables = set(sa_inspect(check_engine).get_table_names())
        assert {"items", "locations", "inventory_balances", "stock_movements", "cycle_count_tasks"}.issubset(tables)
    finally:
        check_engine.dispose()

