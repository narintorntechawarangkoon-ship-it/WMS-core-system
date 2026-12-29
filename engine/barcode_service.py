from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import List, Optional

import zxingcpp
from PIL import Image, ImageOps, UnidentifiedImageError

from engine.exceptions import WMSDomainError

LOCATION_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]*-\d{2}-[A-Z0-9]+-L\d{2}-B\d{2}$")


class ScanPayloadType(str, Enum):
    LOCATION = "LOCATION"
    LOT_QR = "LOT_QR"
    ITEM_CODE = "ITEM_CODE"


@dataclass(frozen=True)
class DecodedBarcode:
    text: str
    format_name: str


@dataclass(frozen=True)
class ParsedScanPayload:
    payload_type: ScanPayloadType
    raw_text: str
    location_code: Optional[str] = None
    sku: Optional[str] = None
    lot_no: Optional[str] = None
    expiry_date: Optional[date] = None
    item_code: Optional[str] = None


def decode_barcode_from_bytes(image_bytes: bytes) -> List[DecodedBarcode]:
    if not image_bytes:
        raise WMSDomainError("Empty image payload provided for barcode decoding")

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb_img = img.convert("RGB")
            results = zxingcpp.read_barcodes(rgb_img)
            if not results:
                enhanced = ImageOps.expand(ImageOps.autocontrast(rgb_img.convert("L")), border=32, fill=255)
                results = zxingcpp.read_barcodes(enhanced)
    except UnidentifiedImageError as exc:
        raise WMSDomainError("Invalid image format for barcode decoding") from exc
    except Exception as exc:
        raise WMSDomainError(f"Failed to decode barcode image: {exc}") from exc

    decoded: List[DecodedBarcode] = []
    for res in results:
        if getattr(res, "valid", True) and res.text:
            decoded.append(
                DecodedBarcode(
                    text=res.text.strip(),
                    format_name=str(res.format),
                )
            )
    return decoded


def decode_first_barcode(image_bytes: bytes) -> Optional[DecodedBarcode]:
    decoded = decode_barcode_from_bytes(image_bytes)
    return decoded[0] if decoded else None


def parse_scan_payload(raw_text: str) -> ParsedScanPayload:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise WMSDomainError("Scan payload cannot be empty")

    if "|" in cleaned:
        parts = [part.strip() for part in cleaned.split("|")]
        if len(parts) == 3 and parts[0] and parts[1]:
            sku_val, lot_val, exp_raw = parts
            expiry_val: Optional[date] = None
            if exp_raw and exp_raw.upper() not in ("NONE", "NULL", "N/A", "-"):
                try:
                    expiry_val = date.fromisoformat(exp_raw)
                except ValueError as exc:
                    raise WMSDomainError(
                        f"Invalid expiry date '{exp_raw}' in QR payload; expected YYYY-MM-DD"
                    ) from exc
            return ParsedScanPayload(
                payload_type=ScanPayloadType.LOT_QR,
                raw_text=cleaned,
                sku=sku_val,
                lot_no=lot_val,
                expiry_date=expiry_val,
                item_code=sku_val,
            )

    upper_val = cleaned.upper()
    if LOCATION_CODE_RE.match(upper_val):
        return ParsedScanPayload(
            payload_type=ScanPayloadType.LOCATION,
            raw_text=cleaned,
            location_code=upper_val,
        )

    return ParsedScanPayload(
        payload_type=ScanPayloadType.ITEM_CODE,
        raw_text=cleaned,
        sku=cleaned,
        item_code=cleaned,
    )
