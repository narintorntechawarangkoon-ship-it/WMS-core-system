from __future__ import annotations

from typing import Dict, List

from sqlmodel import Session, select

from engine.database import get_engine, init_db, reset_database
from engine.models import Item, Location, LocationType


def build_default_locations() -> List[Location]:
    locations: List[Location] = [
        Location(
            code="A-00-RCV-L01-B01",
            zone="A",
            aisle="00",
            rack="RCV",
            level="L01",
            bin="B01",
            location_type=LocationType.RECEIVING,
            max_weight_kg=5000.0,
            max_volume_m3=20.0,
            is_active=True,
        ),
        Location(
            code="A-00-STG-L01-B01",
            zone="A",
            aisle="00",
            rack="STG",
            level="L01",
            bin="B01",
            location_type=LocationType.STAGING,
            max_weight_kg=3000.0,
            max_volume_m3=12.0,
            is_active=True,
        ),
        Location(
            code="A-00-DSP-L01-B01",
            zone="A",
            aisle="00",
            rack="DSP",
            level="L01",
            bin="B01",
            location_type=LocationType.DISPATCH,
            max_weight_kg=5000.0,
            max_volume_m3=20.0,
            is_active=True,
        ),
        Location(
            code="A-00-DMG-L01-B01",
            zone="A",
            aisle="00",
            rack="DMG",
            level="L01",
            bin="B01",
            location_type=LocationType.DAMAGED,
            max_weight_kg=1000.0,
            max_volume_m3=4.0,
            is_active=True,
        ),
    ]

    for rack_num in (1, 2):
        rack_code = f"R{rack_num:02d}"
        for level_num in (1, 2):
            level_code = f"L{level_num:02d}"
            max_weight = 1000.0 if level_num == 1 else 600.0
            max_volume = 2.0 if level_num == 1 else 1.5
            for bin_num in range(1, 6):
                bin_code = f"B{bin_num:02d}"
                locations.append(
                    Location(
                        code=f"A-01-{rack_code}-{level_code}-{bin_code}",
                        zone="A",
                        aisle="01",
                        rack=rack_code,
                        level=level_code,
                        bin=bin_code,
                        location_type=LocationType.STORAGE,
                        max_weight_kg=max_weight,
                        max_volume_m3=max_volume,
                        is_active=True,
                    )
                )

    return locations


def build_default_items() -> List[Item]:
    return [
        Item(
            sku="SKU-MLK-001",
            name="Fresh Pasteurized Milk 1L",
            barcode="8850001000011",
            uom="BOTTLE",
            unit_weight_kg=1.05,
            unit_volume_m3=0.0012,
            shelf_life_days=14,
        ),
        Item(
            sku="SKU-YOG-002",
            name="Plain Greek Yogurt 500g",
            barcode="8850001000028",
            uom="CUP",
            unit_weight_kg=0.55,
            unit_volume_m3=0.0007,
            shelf_life_days=30,
        ),
        Item(
            sku="SKU-JUC-003",
            name="Cold-Pressed Orange Juice 1L",
            barcode="8850001000035",
            uom="BOTTLE",
            unit_weight_kg=1.10,
            unit_volume_m3=0.0013,
            shelf_life_days=45,
        ),
        Item(
            sku="SKU-SNK-004",
            name="Roasted Seaweed Pack 12x",
            barcode="8850001000042",
            uom="PACK",
            unit_weight_kg=0.32,
            unit_volume_m3=0.0045,
            shelf_life_days=180,
        ),
        Item(
            sku="SKU-COF-005",
            name="Arabica Roasted Coffee Beans 1kg",
            barcode="8850001000059",
            uom="BAG",
            unit_weight_kg=1.02,
            unit_volume_m3=0.0030,
            shelf_life_days=270,
        ),
        Item(
            sku="SKU-RIC-006",
            name="Jasmine Rice Premium 5kg",
            barcode="8850001000066",
            uom="BAG",
            unit_weight_kg=5.05,
            unit_volume_m3=0.0075,
            shelf_life_days=365,
        ),
        Item(
            sku="SKU-OIL-007",
            name="Rice Bran Cooking Oil 2L",
            barcode="8850001000073",
            uom="BOTTLE",
            unit_weight_kg=1.92,
            unit_volume_m3=0.0024,
            shelf_life_days=540,
        ),
        Item(
            sku="SKU-CAN-008",
            name="Canned Tuna in Spring Water 24x",
            barcode="8850001000080",
            uom="CASE",
            unit_weight_kg=4.80,
            unit_volume_m3=0.0110,
            shelf_life_days=730,
        ),
        Item(
            sku="SKU-DET-009",
            name="Liquid Laundry Detergent 3L",
            barcode="8850001000097",
            uom="JUG",
            unit_weight_kg=3.25,
            unit_volume_m3=0.0042,
            shelf_life_days=1095,
        ),
        Item(
            sku="SKU-BOX-010",
            name="Corrugated Shipping Carton 40x30x30cm",
            barcode="8850001000103",
            uom="BUNDLE",
            unit_weight_kg=6.40,
            unit_volume_m3=0.0360,
            shelf_life_days=None,
        ),
    ]


def seed_data(session: Session) -> Dict[str, int]:
    existing_loc_codes = set(session.exec(select(Location.code)).all())
    locations_created = 0
    for loc in build_default_locations():
        if loc.code not in existing_loc_codes:
            session.add(loc)
            existing_loc_codes.add(loc.code)
            locations_created += 1

    existing_skus = set(session.exec(select(Item.sku)).all())
    items_created = 0
    for item in build_default_items():
        if item.sku not in existing_skus:
            session.add(item)
            existing_skus.add(item.sku)
            items_created += 1

    session.commit()
    return {
        "locations_created": locations_created,
        "items_created": items_created,
    }


def main() -> None:
    db_engine = init_db(get_engine())
    with Session(db_engine) as session:
        result = seed_data(session)
    print(f"[Seed OK] {result}")


if __name__ == "__main__":
    main()
