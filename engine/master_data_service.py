from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Union

from sqlmodel import Session, select

from engine.exceptions import WMSDomainError
from engine.models import Item, Location, LocationType, utc_now


@dataclass(frozen=True)
class GenerateBinsResult:
    created_locations: List[Location]
    skipped_codes: List[str]

    @property
    def created_count(self) -> int:
        return len(self.created_locations)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped_codes)


def create_item(
    session: Session,
    sku: str,
    name: str,
    barcode: str,
    uom: str,
    unit_weight_kg: float,
    unit_volume_m3: float,
    shelf_life_days: Optional[int] = None,
) -> Item:
    clean_sku = (sku or "").strip().upper()
    clean_name = (name or "").strip()
    clean_barcode = (barcode or "").strip()
    clean_uom = (uom or "").strip().upper()

    if not clean_sku:
        raise WMSDomainError("SKU cannot be empty")
    if "|" in clean_sku:
        raise WMSDomainError("SKU must not contain '|' character (reserved for QR payload separator)")
    if not clean_name:
        raise WMSDomainError("Item name cannot be empty")
    if not clean_barcode:
        raise WMSDomainError("Barcode cannot be empty")
    if "|" in clean_barcode:
        raise WMSDomainError("Barcode must not contain '|' character")
    if not clean_uom:
        raise WMSDomainError("UOM cannot be empty")
    if unit_weight_kg <= 0:
        raise WMSDomainError("unit_weight_kg must be greater than 0")
    if unit_volume_m3 <= 0:
        raise WMSDomainError("unit_volume_m3 must be greater than 0")
    if shelf_life_days is not None and shelf_life_days <= 0:
        raise WMSDomainError("shelf_life_days must be greater than 0 when provided")

    existing_sku = session.exec(select(Item).where(Item.sku == clean_sku)).first()
    if existing_sku is not None:
        raise WMSDomainError(f"SKU '{clean_sku}' already exists")

    existing_barcode = session.exec(select(Item).where(Item.barcode == clean_barcode)).first()
    if existing_barcode is not None:
        raise WMSDomainError(f"Barcode '{clean_barcode}' already exists")

    try:
        item = Item(
            sku=clean_sku,
            name=clean_name,
            barcode=clean_barcode,
            uom=clean_uom,
            unit_weight_kg=float(unit_weight_kg),
            unit_volume_m3=float(unit_volume_m3),
            shelf_life_days=shelf_life_days,
            created_at=utc_now(),
        )
        session.add(item)
        session.commit()
        session.refresh(item)
        return item
    except Exception:
        session.rollback()
        raise


def create_location(
    session: Session,
    code: str,
    zone: str,
    aisle: str,
    rack: str,
    level: str,
    bin: str,
    location_type: Union[LocationType, str],
    max_weight_kg: float,
    max_volume_m3: float,
    is_active: bool = True,
) -> Location:
    clean_code = (code or "").strip().upper()
    clean_zone = (zone or "").strip().upper()
    clean_aisle = (aisle or "").strip().upper()
    clean_rack = (rack or "").strip().upper()
    clean_level = (level or "").strip().upper()
    clean_bin = (bin or "").strip().upper()

    if not clean_code:
        raise WMSDomainError("Location code cannot be empty")
    if "|" in clean_code:
        raise WMSDomainError("Location code must not contain '|' character")
    if not all((clean_zone, clean_aisle, clean_rack, clean_level, clean_bin)):
        raise WMSDomainError("zone, aisle, rack, level, and bin are all required")
    if max_weight_kg <= 0:
        raise WMSDomainError("max_weight_kg must be greater than 0")
    if max_volume_m3 <= 0:
        raise WMSDomainError("max_volume_m3 must be greater than 0")

    if isinstance(location_type, LocationType):
        resolved_type = location_type
    else:
        try:
            resolved_type = LocationType(str(location_type).strip().upper())
        except ValueError as exc:
            valid = ", ".join(t.value for t in LocationType)
            raise WMSDomainError(f"Invalid location_type '{location_type}'; expected one of: {valid}") from exc

    existing = session.exec(select(Location).where(Location.code == clean_code)).first()
    if existing is not None:
        raise WMSDomainError(f"Location code '{clean_code}' already exists")

    try:
        location = Location(
            code=clean_code,
            zone=clean_zone,
            aisle=clean_aisle,
            rack=clean_rack,
            level=clean_level,
            bin=clean_bin,
            location_type=resolved_type,
            max_weight_kg=float(max_weight_kg),
            max_volume_m3=float(max_volume_m3),
            is_active=is_active,
        )
        session.add(location)
        session.commit()
        session.refresh(location)
        return location
    except Exception:
        session.rollback()
        raise


def generate_storage_bins(
    session: Session,
    zone: str,
    aisle: str,
    rack_count: int,
    level_count: int,
    bin_per_level: int,
    max_weight_kg: float,
    max_volume_m3: float,
) -> GenerateBinsResult:
    clean_zone = (zone or "").strip().upper()
    raw_aisle = (aisle or "").strip().upper()

    if not clean_zone:
        raise WMSDomainError("zone cannot be empty")
    if not raw_aisle:
        raise WMSDomainError("aisle cannot be empty")
    if rack_count <= 0 or level_count <= 0 or bin_per_level <= 0:
        raise WMSDomainError("rack_count, level_count, and bin_per_level must be positive integers")
    if max_weight_kg <= 0:
        raise WMSDomainError("max_weight_kg must be greater than 0")
    if max_volume_m3 <= 0:
        raise WMSDomainError("max_volume_m3 must be greater than 0")

    clean_aisle = f"{int(raw_aisle):02d}" if raw_aisle.isdigit() else raw_aisle
    existing_codes = set(session.exec(select(Location.code)).all())

    created: List[Location] = []
    skipped: List[str] = []

    try:
        for r in range(1, rack_count + 1):
            rack_code = f"R{r:02d}"
            for l in range(1, level_count + 1):
                level_code = f"L{l:02d}"
                for b in range(1, bin_per_level + 1):
                    bin_code = f"B{b:02d}"
                    loc_code = f"{clean_zone}-{clean_aisle}-{rack_code}-{level_code}-{bin_code}"
                    if loc_code in existing_codes:
                        skipped.append(loc_code)
                        continue
                    loc = Location(
                        code=loc_code,
                        zone=clean_zone,
                        aisle=clean_aisle,
                        rack=rack_code,
                        level=level_code,
                        bin=bin_code,
                        location_type=LocationType.STORAGE,
                        max_weight_kg=float(max_weight_kg),
                        max_volume_m3=float(max_volume_m3),
                        is_active=True,
                    )
                    session.add(loc)
                    existing_codes.add(loc_code)
                    created.append(loc)

        session.commit()
        for loc in created:
            session.refresh(loc)
        return GenerateBinsResult(created_locations=created, skipped_codes=skipped)
    except Exception:
        session.rollback()
        raise
