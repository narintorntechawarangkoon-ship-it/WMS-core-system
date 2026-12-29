from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Tuple

from sqlmodel import Session, select

from engine.exceptions import (
    EntityNotFoundError,
    InsufficientStockError,
    WMSDomainError,
)
from engine.models import (
    InventoryBalance,
    Item,
    Location,
    MovementType,
    StockMovement,
    utc_now,
)

LedgerKey = Tuple[int, int, str]


@dataclass(frozen=True)
class LedgerDiscrepancy:
    location_id: int
    item_id: int
    lot_no: str
    ledger_qty: int
    balance_qty: int

    @property
    def diff(self) -> int:
        return self.balance_qty - self.ledger_qty


@dataclass(frozen=True)
class LedgerReconciliationReport:
    is_balanced: bool
    checked_keys: int
    discrepancies: List[LedgerDiscrepancy]


def _normalize_lot_no(lot_no: Optional[str]) -> str:
    cleaned = (lot_no or "DEFAULT").strip()
    return cleaned if cleaned else "DEFAULT"


def _get_balance(
    session: Session,
    *,
    location_id: int,
    item_id: int,
    lot_no: str,
) -> Optional[InventoryBalance]:
    stmt = select(InventoryBalance).where(
        InventoryBalance.location_id == location_id,
        InventoryBalance.item_id == item_id,
        InventoryBalance.lot_no == lot_no,
    )
    return session.exec(stmt).first()


def _get_or_create_balance(
    session: Session,
    *,
    location_id: int,
    item_id: int,
    lot_no: str,
    expiry_date: Optional[date] = None,
) -> InventoryBalance:
    balance = _get_balance(
        session,
        location_id=location_id,
        item_id=item_id,
        lot_no=lot_no,
    )
    if balance is not None:
        if expiry_date is not None:
            if balance.expiry_date is None:
                balance.expiry_date = expiry_date
            elif balance.expiry_date != expiry_date and balance.qty_on_hand > 0:
                raise WMSDomainError(
                    f"Conflicting expiry_date for lot '{lot_no}' at location_id={location_id}: "
                    f"existing={balance.expiry_date}, incoming={expiry_date}"
                )
        return balance

    balance = InventoryBalance(
        location_id=location_id,
        item_id=item_id,
        lot_no=lot_no,
        expiry_date=expiry_date,
        qty_on_hand=0,
        qty_allocated=0,
        updated_at=utc_now(),
    )
    session.add(balance)
    session.flush()
    return balance


def _require_entity(session: Session, model_cls, entity_id: int, label: str):
    entity = session.get(model_cls, entity_id)
    if entity is None:
        raise EntityNotFoundError(f"{label} id={entity_id} not found")
    return entity


def record_movement(
    session: Session,
    *,
    movement_type: MovementType,
    item_id: int,
    qty: int,
    lot_no: str = "DEFAULT",
    from_location_id: Optional[int] = None,
    to_location_id: Optional[int] = None,
    expiry_date: Optional[date] = None,
    reference_doc: Optional[str] = None,
    operator_id: Optional[str] = None,
    note: Optional[str] = None,
    commit: bool = True,
) -> StockMovement:
    norm_lot = _normalize_lot_no(lot_no)

    try:
        with session.begin_nested():
            _require_entity(session, Item, item_id, "Item")
            if from_location_id is not None:
                _require_entity(session, Location, from_location_id, "Source Location")
            if to_location_id is not None:
                _require_entity(session, Location, to_location_id, "Destination Location")

            recorded_qty = qty
            recorded_from_id = from_location_id
            recorded_to_id = to_location_id

            if movement_type == MovementType.RECEIVE:
                if qty <= 0:
                    raise WMSDomainError("RECEIVE qty must be positive")
                if to_location_id is None or from_location_id is not None:
                    raise WMSDomainError("RECEIVE requires to_location_id and no from_location_id")
                dest = _get_or_create_balance(
                    session,
                    location_id=to_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                    expiry_date=expiry_date,
                )
                dest.qty_on_hand += qty
                dest.updated_at = utc_now()
                session.add(dest)

            elif movement_type in (MovementType.PUTAWAY, MovementType.TRANSFER):
                if qty <= 0:
                    raise WMSDomainError(f"{movement_type.value} qty must be positive")
                if from_location_id is None or to_location_id is None:
                    raise WMSDomainError(
                        f"{movement_type.value} requires both from_location_id and to_location_id"
                    )
                if from_location_id == to_location_id:
                    raise WMSDomainError("Source and destination locations must differ")

                source = _get_balance(
                    session,
                    location_id=from_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                )
                if source is None or source.available_qty < qty:
                    available = 0 if source is None else source.available_qty
                    raise InsufficientStockError(
                        f"Insufficient available stock at location_id={from_location_id} "
                        f"for item_id={item_id} lot='{norm_lot}': available={available}, requested={qty}"
                    )

                effective_expiry = expiry_date if expiry_date is not None else source.expiry_date
                source.qty_on_hand -= qty
                source.updated_at = utc_now()
                session.add(source)

                dest = _get_or_create_balance(
                    session,
                    location_id=to_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                    expiry_date=effective_expiry,
                )
                dest.qty_on_hand += qty
                dest.updated_at = utc_now()
                session.add(dest)

            elif movement_type == MovementType.ALLOCATE:
                if qty <= 0:
                    raise WMSDomainError("ALLOCATE qty must be positive")
                if from_location_id is None or to_location_id is not None:
                    raise WMSDomainError("ALLOCATE requires from_location_id and no to_location_id")

                source = _get_balance(
                    session,
                    location_id=from_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                )
                if source is None or source.available_qty < qty:
                    available = 0 if source is None else source.available_qty
                    raise InsufficientStockError(
                        f"Insufficient available stock to allocate: available={available}, requested={qty}"
                    )
                source.qty_allocated += qty
                source.updated_at = utc_now()
                session.add(source)

            elif movement_type == MovementType.PICK:
                if qty <= 0:
                    raise WMSDomainError("PICK qty must be positive")
                if from_location_id is None or to_location_id is None:
                    raise WMSDomainError("PICK requires both from_location_id and to_location_id")
                if from_location_id == to_location_id:
                    raise WMSDomainError("Source and destination locations must differ")

                source = _get_balance(
                    session,
                    location_id=from_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                )
                if source is None or source.qty_allocated < qty or source.qty_on_hand < qty:
                    allocated = 0 if source is None else source.qty_allocated
                    raise InsufficientStockError(
                        f"Insufficient allocated stock to pick: allocated={allocated}, requested={qty}"
                    )

                effective_expiry = expiry_date if expiry_date is not None else source.expiry_date
                source.qty_on_hand -= qty
                source.qty_allocated -= qty
                source.updated_at = utc_now()
                session.add(source)

                dest = _get_or_create_balance(
                    session,
                    location_id=to_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                    expiry_date=effective_expiry,
                )
                dest.qty_on_hand += qty
                dest.qty_allocated += qty
                dest.updated_at = utc_now()
                session.add(dest)

            elif movement_type == MovementType.DISPATCH:
                if qty <= 0:
                    raise WMSDomainError("DISPATCH qty must be positive")
                if from_location_id is None or to_location_id is not None:
                    raise WMSDomainError("DISPATCH requires from_location_id and no to_location_id")

                source = _get_balance(
                    session,
                    location_id=from_location_id,
                    item_id=item_id,
                    lot_no=norm_lot,
                )
                if source is None or source.qty_on_hand < qty:
                    on_hand = 0 if source is None else source.qty_on_hand
                    raise InsufficientStockError(
                        f"Insufficient stock on hand to dispatch: on_hand={on_hand}, requested={qty}"
                    )
                if source.qty_allocated >= qty:
                    source.qty_allocated -= qty
                elif source.available_qty < qty:
                    raise InsufficientStockError(
                        f"Cannot dispatch unallocated stock exceeding available_qty: "
                        f"available={source.available_qty}, requested={qty}"
                    )
                source.qty_on_hand -= qty
                source.updated_at = utc_now()
                session.add(source)

            elif movement_type == MovementType.ADJUSTMENT:
                if qty == 0:
                    raise WMSDomainError("ADJUSTMENT qty cannot be zero")
                if from_location_id is not None and to_location_id is not None:
                    raise WMSDomainError(
                        "ADJUSTMENT must specify either to_location_id (increase) or from_location_id (decrease)"
                    )
                if to_location_id is not None:
                    if qty > 0:
                        dest = _get_or_create_balance(
                            session,
                            location_id=to_location_id,
                            item_id=item_id,
                            lot_no=norm_lot,
                            expiry_date=expiry_date,
                        )
                        dest.qty_on_hand += qty
                        dest.updated_at = utc_now()
                        session.add(dest)
                    else:
                        delta = abs(qty)
                        source = _get_balance(
                            session,
                            location_id=to_location_id,
                            item_id=item_id,
                            lot_no=norm_lot,
                        )
                        if source is None or source.available_qty < delta:
                            available = 0 if source is None else source.available_qty
                            raise InsufficientStockError(
                                f"Adjustment would violate non-negative stock: available={available}, decrease={delta}"
                            )
                        source.qty_on_hand -= delta
                        source.updated_at = utc_now()
                        session.add(source)
                        recorded_from_id = to_location_id
                        recorded_to_id = None
                        recorded_qty = delta
                elif from_location_id is not None:
                    delta = abs(qty)
                    source = _get_balance(
                        session,
                        location_id=from_location_id,
                        item_id=item_id,
                        lot_no=norm_lot,
                    )
                    if source is None or source.available_qty < delta:
                        available = 0 if source is None else source.available_qty
                        raise InsufficientStockError(
                            f"Adjustment would violate non-negative stock: available={available}, decrease={delta}"
                        )
                    source.qty_on_hand -= delta
                    source.updated_at = utc_now()
                    session.add(source)
                    recorded_qty = delta
                else:
                    raise WMSDomainError("ADJUSTMENT requires from_location_id or to_location_id")
            else:
                raise WMSDomainError(f"Unsupported movement_type: {movement_type}")

            movement = StockMovement(
                movement_type=movement_type,
                item_id=item_id,
                lot_no=norm_lot,
                from_location_id=recorded_from_id,
                to_location_id=recorded_to_id,
                qty=recorded_qty,
                reference_doc=reference_doc,
                operator_id=operator_id,
                note=note,
                created_at=utc_now(),
            )
            session.add(movement)
            session.flush()

        if commit:
            session.commit()
            session.refresh(movement)
        return movement
    except Exception:
        if commit:
            session.rollback()
        raise


def reconcile_ledger(
    session: Session,
    item_id: Optional[int] = None,
) -> LedgerReconciliationReport:
    movement_stmt = select(StockMovement)
    balance_stmt = select(InventoryBalance)
    if item_id is not None:
        movement_stmt = movement_stmt.where(StockMovement.item_id == item_id)
        balance_stmt = balance_stmt.where(InventoryBalance.item_id == item_id)

    ledger_totals: Dict[LedgerKey, int] = defaultdict(int)
    for mv in session.exec(movement_stmt).all():
        if mv.movement_type == MovementType.ALLOCATE:
            continue
        if mv.to_location_id is not None:
            ledger_totals[(mv.to_location_id, mv.item_id, mv.lot_no)] += mv.qty
        if mv.from_location_id is not None:
            ledger_totals[(mv.from_location_id, mv.item_id, mv.lot_no)] -= abs(mv.qty)

    balance_totals: Dict[LedgerKey, int] = {}
    for bal in session.exec(balance_stmt).all():
        balance_totals[(bal.location_id, bal.item_id, bal.lot_no)] = bal.qty_on_hand

    all_keys = sorted(set(ledger_totals.keys()) | set(balance_totals.keys()))
    discrepancies: List[LedgerDiscrepancy] = []
    for key in all_keys:
        expected = ledger_totals.get(key, 0)
        actual = balance_totals.get(key, 0)
        if expected != actual:
            discrepancies.append(
                LedgerDiscrepancy(
                    location_id=key[0],
                    item_id=key[1],
                    lot_no=key[2],
                    ledger_qty=expected,
                    balance_qty=actual,
                )
            )

    return LedgerReconciliationReport(
        is_balanced=len(discrepancies) == 0,
        checked_keys=len(all_keys),
        discrepancies=discrepancies,
    )
