from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st

from engine.barcode_service import (
    ParsedScanPayload,
    ScanPayloadType,
    decode_first_barcode,
    parse_scan_payload,
)
from engine.exceptions import WMSDomainError


def render_barcode_scanner(
    *,
    key_prefix: str,
    label: str = "Barcode / QR Scanner",
    placeholder: str = "Scan SKU, Barcode, Location (A-01-R01-L01-B01), or QR (SKU|LOT|EXP)",
) -> Optional[ParsedScanPayload]:
    state_key = f"{key_prefix}_last_scan"
    mode_key = f"{key_prefix}_scan_mode"

    mode = st.radio(
        f"{label} Mode",
        options=["Manual / Handheld Scanner", "Mobile Camera"],
        horizontal=True,
        key=mode_key,
    )

    raw_text: Optional[str] = None
    if mode == "Mobile Camera":
        photo = st.camera_input(f"Capture Barcode / QR ({label})", key=f"{key_prefix}_cam")
        if photo is not None:
            try:
                decoded = decode_first_barcode(photo.getvalue())
                if decoded is not None:
                    raw_text = decoded.text
                    st.success(f"Decoded ({decoded.format_name}): `{decoded.text}`")
                else:
                    st.warning("No barcode or QR code detected in captured photo. Please try again.")
            except WMSDomainError as exc:
                st.error(str(exc))
    else:
        entered = st.text_input(
            label,
            placeholder=placeholder,
            key=f"{key_prefix}_manual_input",
        )
        if entered.strip():
            raw_text = entered.strip()

    if raw_text:
        try:
            parsed = parse_scan_payload(raw_text)
            st.session_state[state_key] = parsed
            if parsed.payload_type == ScanPayloadType.LOT_QR:
                exp_label = parsed.expiry_date.isoformat() if parsed.expiry_date else "N/A"
                st.info(
                    f"Parsed Lot QR -> SKU: `{parsed.sku}` | Lot: `{parsed.lot_no}` | EXP: `{exp_label}`"
                )
            elif parsed.payload_type == ScanPayloadType.LOCATION:
                st.info(f"Parsed Location -> `{parsed.location_code}`")
            else:
                st.info(f"Parsed Item Code / Barcode -> `{parsed.item_code}`")
        except WMSDomainError as exc:
            st.error(str(exc))

    return st.session_state.get(state_key)
