from datetime import date, datetime, timezone
from enum import Enum
from typing import List, Optional

from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LocationType(str, Enum):
    RECEIVING = "RECEIVING"
    STORAGE = "STORAGE"
    STAGING = "STAGING"
    DISPATCH = "DISPATCH"
    DAMAGED = "DAMAGED"


class MovementType(str, Enum):
    RECEIVE = "RECEIVE"
    PUTAWAY = "PUTAWAY"
    TRANSFER = "TRANSFER"
    ALLOCATE = "ALLOCATE"
    DEALLOCATE = "DEALLOCATE"
    PICK = "PICK"
    DISPATCH = "DISPATCH"
    ADJUSTMENT = "ADJUSTMENT"


class OrderStatus(str, Enum):
    DRAFT = "DRAFT"
    OPEN = "OPEN"
    ALLOCATED = "ALLOCATED"
    PICKED = "PICKED"
    DISPATCHED = "DISPATCHED"
    BACKORDER = "BACKORDER"
    CANCELLED = "CANCELLED"


class TaskType(str, Enum):
    RECEIVE = "RECEIVE"
    PUTAWAY = "PUTAWAY"
    PICK = "PICK"
    TRANSFER = "TRANSFER"
    CYCLE_COUNT = "CYCLE_COUNT"


class TaskStatus(str, Enum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    SHORT_PICKED = "SHORT_PICKED"
    CANCELLED = "CANCELLED"


class CycleCountStatus(str, Enum):
    OPEN = "OPEN"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class WcsMissionType(str, Enum):
    STORE = "STORE"
    RETRIEVE = "RETRIEVE"


class WcsMissionStatus(str, Enum):
    QUEUED = "QUEUED"
    IN_TRANSIT = "IN_TRANSIT"
    COMPLETED = "COMPLETED"
    FAULT = "FAULT"
    CANCELLED = "CANCELLED"



class Item(SQLModel, table=True):
    __tablename__ = "items"
    __table_args__ = (
        CheckConstraint("unit_weight_kg >= 0", name="ck_item_weight_non_negative"),
        CheckConstraint("unit_volume_m3 >= 0", name="ck_item_volume_non_negative"),
        CheckConstraint("shelf_life_days IS NULL OR shelf_life_days > 0", name="ck_item_shelf_life_positive"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    sku: str = Field(index=True, unique=True, max_length=64)
    name: str = Field(max_length=255)
    barcode: str = Field(index=True, unique=True, max_length=64)
    uom: str = Field(default="EA", max_length=32)
    unit_weight_kg: float = Field(default=0.0, ge=0.0)
    unit_volume_m3: float = Field(default=0.0, ge=0.0)
    shelf_life_days: Optional[int] = Field(default=None, ge=1)
    created_at: datetime = Field(default_factory=utc_now)

    inventory_balances: List["InventoryBalance"] = Relationship(back_populates="item")
    stock_movements: List["StockMovement"] = Relationship(back_populates="item")


class Location(SQLModel, table=True):
    __tablename__ = "locations"
    __table_args__ = (
        CheckConstraint("max_weight_kg >= 0", name="ck_location_max_weight_non_negative"),
        CheckConstraint("max_volume_m3 >= 0", name="ck_location_max_volume_non_negative"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True, max_length=64)
    zone: str = Field(index=True, max_length=16)
    aisle: str = Field(max_length=16)
    rack: str = Field(max_length=16)
    level: str = Field(max_length=16)
    bin: str = Field(max_length=16)
    location_type: LocationType = Field(index=True)
    max_weight_kg: float = Field(default=1000.0, ge=0.0)
    max_volume_m3: float = Field(default=2.0, ge=0.0)
    is_active: bool = Field(default=True, index=True)

    inventory_balances: List["InventoryBalance"] = Relationship(back_populates="location")


class InventoryBalance(SQLModel, table=True):
    __tablename__ = "inventory_balances"
    __table_args__ = (
        UniqueConstraint("location_id", "item_id", "lot_no", name="uq_inv_location_item_lot"),
        CheckConstraint("qty_on_hand >= 0", name="ck_inv_qty_on_hand_non_negative"),
        CheckConstraint("qty_allocated >= 0", name="ck_inv_qty_allocated_non_negative"),
        CheckConstraint("qty_allocated <= qty_on_hand", name="ck_inv_allocated_lte_on_hand"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    location_id: int = Field(foreign_key="locations.id", index=True)
    item_id: int = Field(foreign_key="items.id", index=True)
    lot_no: str = Field(default="DEFAULT", index=True, max_length=64)
    expiry_date: Optional[date] = Field(default=None, index=True)
    qty_on_hand: int = Field(default=0, ge=0)
    qty_allocated: int = Field(default=0, ge=0)
    updated_at: datetime = Field(default_factory=utc_now)

    location: Optional[Location] = Relationship(back_populates="inventory_balances")
    item: Optional[Item] = Relationship(back_populates="inventory_balances")

    @property
    def available_qty(self) -> int:
        return self.qty_on_hand - self.qty_allocated


class StockMovement(SQLModel, table=True):
    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("qty != 0", name="ck_movement_qty_nonzero"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    movement_type: MovementType = Field(index=True)
    item_id: int = Field(foreign_key="items.id", index=True)
    lot_no: str = Field(default="DEFAULT", index=True, max_length=64)
    from_location_id: Optional[int] = Field(default=None, foreign_key="locations.id", index=True)
    to_location_id: Optional[int] = Field(default=None, foreign_key="locations.id", index=True)
    qty: int = Field()
    reference_doc: Optional[str] = Field(default=None, index=True, max_length=128)
    operator_id: Optional[str] = Field(default=None, max_length=64)
    note: Optional[str] = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=utc_now, index=True)

    item: Optional[Item] = Relationship(back_populates="stock_movements")
    from_location: Optional[Location] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[StockMovement.from_location_id]"}
    )
    to_location: Optional[Location] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[StockMovement.to_location_id]"}
    )


class InboundOrder(SQLModel, table=True):
    __tablename__ = "inbound_orders"

    id: Optional[int] = Field(default=None, primary_key=True)
    order_no: str = Field(index=True, unique=True, max_length=64)
    supplier_name: str = Field(max_length=255)
    status: OrderStatus = Field(default=OrderStatus.DRAFT, index=True)
    expected_date: Optional[date] = Field(default=None)
    note: Optional[str] = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    lines: List["InboundOrderLine"] = Relationship(back_populates="inbound_order")
    tasks: List["WarehouseTask"] = Relationship(back_populates="inbound_order")


class InboundOrderLine(SQLModel, table=True):
    __tablename__ = "inbound_order_lines"
    __table_args__ = (
        CheckConstraint("qty_expected > 0", name="ck_inbound_line_qty_expected_positive"),
        CheckConstraint("qty_received >= 0", name="ck_inbound_line_qty_received_non_negative"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    inbound_order_id: int = Field(foreign_key="inbound_orders.id", index=True)
    item_id: int = Field(foreign_key="items.id", index=True)
    lot_no: Optional[str] = Field(default=None, max_length=64)
    expiry_date: Optional[date] = Field(default=None)
    qty_expected: int = Field(gt=0)
    qty_received: int = Field(default=0, ge=0)

    inbound_order: Optional[InboundOrder] = Relationship(back_populates="lines")
    item: Optional[Item] = Relationship()


class OutboundOrder(SQLModel, table=True):
    __tablename__ = "outbound_orders"

    id: Optional[int] = Field(default=None, primary_key=True)
    order_no: str = Field(index=True, unique=True, max_length=64)
    customer_name: str = Field(max_length=255)
    status: OrderStatus = Field(default=OrderStatus.DRAFT, index=True)
    priority: int = Field(default=0)
    note: Optional[str] = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    lines: List["OutboundOrderLine"] = Relationship(back_populates="outbound_order")
    tasks: List["WarehouseTask"] = Relationship(back_populates="outbound_order")


class OutboundOrderLine(SQLModel, table=True):
    __tablename__ = "outbound_order_lines"
    __table_args__ = (
        CheckConstraint("qty_ordered > 0", name="ck_outbound_line_qty_ordered_positive"),
        CheckConstraint("qty_allocated >= 0", name="ck_outbound_line_qty_allocated_non_negative"),
        CheckConstraint("qty_picked >= 0", name="ck_outbound_line_qty_picked_non_negative"),
        CheckConstraint("qty_allocated <= qty_ordered", name="ck_outbound_line_allocated_lte_ordered"),
        CheckConstraint("qty_picked <= qty_allocated", name="ck_outbound_line_picked_lte_allocated"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    outbound_order_id: int = Field(foreign_key="outbound_orders.id", index=True)
    item_id: int = Field(foreign_key="items.id", index=True)
    qty_ordered: int = Field(gt=0)
    qty_allocated: int = Field(default=0, ge=0)
    qty_picked: int = Field(default=0, ge=0)

    outbound_order: Optional[OutboundOrder] = Relationship(back_populates="lines")
    item: Optional[Item] = Relationship()


class WarehouseTask(SQLModel, table=True):
    __tablename__ = "warehouse_tasks"
    __table_args__ = (
        CheckConstraint("qty_expected > 0", name="ck_task_qty_expected_positive"),
        CheckConstraint("qty_completed >= 0", name="ck_task_qty_completed_non_negative"),
        CheckConstraint("qty_completed <= qty_expected", name="ck_task_completed_lte_expected"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    task_no: str = Field(index=True, unique=True, max_length=64)
    task_type: TaskType = Field(index=True)
    status: TaskStatus = Field(default=TaskStatus.OPEN, index=True)
    item_id: int = Field(foreign_key="items.id", index=True)
    lot_no: Optional[str] = Field(default=None, max_length=64)
    from_location_id: Optional[int] = Field(default=None, foreign_key="locations.id", index=True)
    to_location_id: Optional[int] = Field(default=None, foreign_key="locations.id", index=True)
    qty_expected: int = Field(gt=0)
    qty_completed: int = Field(default=0, ge=0)
    inbound_order_id: Optional[int] = Field(default=None, foreign_key="inbound_orders.id", index=True)
    outbound_order_id: Optional[int] = Field(default=None, foreign_key="outbound_orders.id", index=True)
    operator_id: Optional[str] = Field(default=None, max_length=64)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    item: Optional[Item] = Relationship()
    from_location: Optional[Location] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[WarehouseTask.from_location_id]"}
    )
    to_location: Optional[Location] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[WarehouseTask.to_location_id]"}
    )
    inbound_order: Optional[InboundOrder] = Relationship(back_populates="tasks")
    outbound_order: Optional[OutboundOrder] = Relationship(back_populates="tasks")


class CycleCountTask(SQLModel, table=True):
    __tablename__ = "cycle_count_tasks"
    __table_args__ = (
        CheckConstraint("system_qty >= 0", name="ck_cc_system_qty_non_negative"),
        CheckConstraint("counted_qty IS NULL OR counted_qty >= 0", name="ck_cc_counted_qty_non_negative"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    count_no: str = Field(index=True, unique=True, max_length=64)
    location_id: int = Field(foreign_key="locations.id", index=True)
    item_id: int = Field(foreign_key="items.id", index=True)
    lot_no: str = Field(default="DEFAULT", index=True, max_length=64)
    status: CycleCountStatus = Field(default=CycleCountStatus.OPEN, index=True)
    system_qty: int = Field(default=0, ge=0)
    counted_qty: Optional[int] = Field(default=None, ge=0)
    variance: Optional[int] = Field(default=None)
    operator_id: Optional[str] = Field(default=None, max_length=64)
    supervisor_id: Optional[str] = Field(default=None, max_length=64)
    note: Optional[str] = Field(default=None, max_length=500)
    approved_at: Optional[datetime] = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    location: Optional[Location] = Relationship()
    item: Optional[Item] = Relationship()


class WcsMission(SQLModel, table=True):
    __tablename__ = "wcs_missions"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_wcs_mission_qty_positive"),
        CheckConstraint("estimated_cycle_sec >= 0", name="ck_wcs_mission_cycle_non_negative"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    mission_no: str = Field(index=True, unique=True, max_length=64)
    wms_task_id: int = Field(foreign_key="warehouse_tasks.id", index=True)
    mission_type: WcsMissionType = Field(index=True)
    crane_id: str = Field(index=True, max_length=64)
    item_id: int = Field(foreign_key="items.id", index=True)
    lot_no: str = Field(default="DEFAULT", max_length=64)
    qty: int = Field(gt=0)
    from_location_code: str = Field(max_length=64)
    to_location_code: str = Field(max_length=64)
    from_x: float = Field(default=0.0)
    from_y: float = Field(default=0.0)
    from_z: float = Field(default=0.0)
    to_x: float = Field(default=0.0)
    to_y: float = Field(default=0.0)
    to_z: float = Field(default=0.0)
    estimated_cycle_sec: float = Field(default=0.0, ge=0.0)
    status: WcsMissionStatus = Field(default=WcsMissionStatus.QUEUED, index=True)
    error_code: Optional[str] = Field(default=None, max_length=64)
    error_message: Optional[str] = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=utc_now, index=True)
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)

    wms_task: Optional[WarehouseTask] = Relationship()
    item: Optional[Item] = Relationship()


