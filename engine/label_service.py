from __future__ import annotations

import io
from datetime import date
from pathlib import Path
from typing import Optional, Sequence, Tuple, Union

import barcode
import qrcode
from barcode.writer import ImageWriter
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from engine.exceptions import WMSDomainError

FONTS_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
THAI_REGULAR_FONT = "SarabunRegular"
THAI_BOLD_FONT = "SarabunBold"

_RESOLVED_FONTS: Optional[Tuple[str, str]] = None


def _resolve_fonts() -> Tuple[str, str]:
    global _RESOLVED_FONTS
    if _RESOLVED_FONTS is not None:
        return _RESOLVED_FONTS

    regular_candidates = [
        FONTS_DIR / "Sarabun-Regular.ttf",
        Path("/usr/share/fonts/truetype/freefont/FreeSerif.ttf"),
    ]
    bold_candidates = [
        FONTS_DIR / "Sarabun-Bold.ttf",
        Path("/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf"),
    ]

    reg_path = next((p for p in regular_candidates if p.is_file()), None)
    bold_path = next((p for p in bold_candidates if p.is_file()), None)

    registered = set(pdfmetrics.getRegisteredFontNames())
    if reg_path is not None:
        if THAI_REGULAR_FONT not in registered:
            pdfmetrics.registerFont(TTFont(THAI_REGULAR_FONT, str(reg_path)))
        if bold_path is not None:
            if THAI_BOLD_FONT not in registered:
                pdfmetrics.registerFont(TTFont(THAI_BOLD_FONT, str(bold_path)))
            _RESOLVED_FONTS = (THAI_REGULAR_FONT, THAI_BOLD_FONT)
        else:
            _RESOLVED_FONTS = (THAI_REGULAR_FONT, THAI_REGULAR_FONT)
        return _RESOLVED_FONTS

    _RESOLVED_FONTS = ("Helvetica", "Helvetica-Bold")
    return _RESOLVED_FONTS


def _format_date(value: Optional[Union[date, str]]) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, date):
        return value.isoformat()
    cleaned = str(value).strip()
    return cleaned if cleaned else "N/A"


def _make_qr_image_reader(payload: str) -> ImageReader:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def _make_code128_image_reader(code_text: str) -> ImageReader:
    code_cls = barcode.get_barcode_class("code128")
    bc = code_cls(code_text, writer=ImageWriter())
    buf = io.BytesIO()
    bc.write(
        buf,
        options={
            "write_text": False,
            "module_width": 0.3,
            "module_height": 10.0,
            "quiet_zone": 6.5,
            "dpi": 300,
        },
    )
    buf.seek(0)
    return ImageReader(buf)


def _wrap_text(
    text: str,
    font_name: str,
    font_size: float,
    max_width: float,
    max_lines: int = 2,
) -> list[str]:
    cleaned = (text or "").strip()
    if not cleaned:
        return ["-"]
    if pdfmetrics.stringWidth(cleaned, font_name, font_size) <= max_width:
        return [cleaned]

    lines: list[str] = []
    current = ""
    for ch in cleaned:
        candidate = current + ch
        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current.strip())
            current = ch
            if len(lines) >= max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current.strip())
    return lines[:max_lines]


def generate_carton_label_pdf(
    *,
    item_name: str,
    sku: str,
    lot_no: str,
    location_code: str,
    qty_text: str,
    mfg_date: Optional[Union[date, str]] = None,
    exp_date: Optional[Union[date, str]] = None,
) -> bytes:
    clean_sku = (sku or "").strip()
    clean_lot = (lot_no or "DEFAULT").strip() or "DEFAULT"
    clean_loc = (location_code or "-").strip()
    if not clean_sku:
        raise WMSDomainError("sku is required to generate carton label PDF")

    reg_font, bold_font = _resolve_fonts()
    width = 100 * mm
    height = 75 * mm

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=(width, height))
    pdf.setTitle(f"Carton Label {clean_sku}-{clean_lot}")

    margin = 3 * mm
    pdf.setStrokeColor(colors.black)
    pdf.setLineWidth(1.0)
    pdf.rect(margin, margin, width - 2 * margin, height - 2 * margin)

    header_h = 8 * mm
    pdf.setFillColor(colors.black)
    pdf.rect(margin, height - margin - header_h, width - 2 * margin, header_h, fill=1, stroke=0)
    pdf.setFillColor(colors.white)
    pdf.setFont(bold_font, 9)
    pdf.drawString(margin + 2.5 * mm, height - margin - 5.6 * mm, "WMS CORE — CARTON LABEL")
    pdf.drawRightString(width - margin - 2.5 * mm, height - margin - 5.6 * mm, clean_loc)

    pdf.setFillColor(colors.black)
    title_top = height - margin - header_h - 5 * mm
    title_lines = _wrap_text(item_name or clean_sku, bold_font, 10.5, width - 35 * mm, max_lines=2)
    pdf.setFont(bold_font, 10.5)
    for idx, line in enumerate(title_lines):
        pdf.drawString(margin + 2.5 * mm, title_top - idx * 4.8 * mm, line)

    mfg_str = _format_date(mfg_date)
    exp_str = _format_date(exp_date)
    qr_exp = "" if exp_str == "N/A" else exp_str
    qr_payload = f"{clean_sku}|{clean_lot}|{qr_exp}"

    qr_size = 24 * mm
    qr_x = width - margin - qr_size - 2 * mm
    qr_y = height - margin - header_h - qr_size - 3 * mm
    pdf.drawImage(_make_qr_image_reader(qr_payload), qr_x, qr_y, width=qr_size, height=qr_size)

    meta_y = title_top - max(len(title_lines), 1) * 4.8 * mm - 2 * mm
    pdf.setFont(bold_font, 8.5)
    pdf.drawString(margin + 2.5 * mm, meta_y, f"SKU: {clean_sku}")
    pdf.drawString(margin + 2.5 * mm, meta_y - 4.8 * mm, f"LOT: {clean_lot}")
    pdf.setFont(reg_font, 8.5)
    pdf.drawString(margin + 2.5 * mm, meta_y - 9.6 * mm, f"QTY: {qty_text or '-'}")
    pdf.drawString(margin + 2.5 * mm, meta_y - 14.4 * mm, f"MFG: {mfg_str}   EXP: {exp_str}")

    divider_y = margin + 20.5 * mm
    pdf.setLineWidth(0.6)
    pdf.line(margin, divider_y, width - margin, divider_y)

    barcode_value = f"{clean_sku}-{clean_lot}"
    bc_width = width - 2 * margin - 8 * mm
    bc_height = 12 * mm
    pdf.drawImage(
        _make_code128_image_reader(barcode_value),
        margin + 4 * mm,
        margin + 6 * mm,
        width=bc_width,
        height=bc_height,
        preserveAspectRatio=False,
    )
    pdf.setFont(bold_font, 8)
    pdf.drawCentredString(width / 2.0, margin + 2.2 * mm, barcode_value)

    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def generate_location_label_pdf(location_codes: Sequence[str]) -> bytes:
    cleaned_codes = [str(code).strip().upper() for code in location_codes if str(code).strip()]
    if not cleaned_codes:
        raise WMSDomainError("At least one location_code is required to generate location labels")

    reg_font, bold_font = _resolve_fonts()
    width = 100 * mm
    height = 50 * mm

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=(width, height))
    pdf.setTitle("WMS Location Bin Labels")

    margin = 3 * mm
    for code in cleaned_codes:
        pdf.setStrokeColor(colors.black)
        pdf.setLineWidth(1.2)
        pdf.rect(margin, margin, width - 2 * margin, height - 2 * margin)

        header_h = 7 * mm
        pdf.setFillColor(colors.black)
        pdf.rect(margin, height - margin - header_h, width - 2 * margin, header_h, fill=1, stroke=0)
        pdf.setFillColor(colors.white)
        pdf.setFont(bold_font, 8.5)
        pdf.drawString(margin + 2.5 * mm, height - margin - 5 * mm, "WMS CORE — STORAGE LOCATION")

        qr_size = 31 * mm
        qr_x = width - margin - qr_size - 2.5 * mm
        qr_y = margin + 3 * mm
        pdf.drawImage(_make_qr_image_reader(code), qr_x, qr_y, width=qr_size, height=qr_size)

        parts = code.split("-")
        pdf.setFillColor(colors.black)
        if len(parts) >= 5:
            zone, aisle, rack, level, bin_code = parts[:5]
            pdf.setFont(bold_font, 18)
            pdf.drawString(margin + 3 * mm, height - margin - header_h - 11 * mm, f"Z:{zone}  A:{aisle}")
            pdf.setFont(bold_font, 15)
            pdf.drawString(margin + 3 * mm, height - margin - header_h - 21 * mm, f"{rack} - {level} - {bin_code}")
        else:
            pdf.setFont(bold_font, 15)
            pdf.drawString(margin + 3 * mm, height - margin - header_h - 16 * mm, code)

        pdf.setFont(reg_font, 9)
        pdf.drawString(margin + 3 * mm, margin + 4.5 * mm, code)
        pdf.showPage()

    pdf.save()
    return buf.getvalue()
