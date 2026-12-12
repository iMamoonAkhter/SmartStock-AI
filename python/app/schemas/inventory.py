"""Inventory documents use exact decimal strings and strict store-free inputs."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BeforeValidator,
    Field,
    StrictInt,
    field_serializer,
    model_validator,
)

from app.schemas.auth import SafeModel, StrictRequest
from app.schemas.catalog import (
    Money,
    Quantity,
    _description,
    _optional_text,
    _quantity,
    _text,
)


def _signed_quantity(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Use a signed decimal string or integer.")  # noqa: TRY004 - Pydantic validators require ValueError
    text = str(value).strip()
    negative = text.startswith("-")
    magnitude = _quantity(text[1:] if negative else text)
    if magnitude == 0:
        raise ValueError("Quantity change must not be zero.")
    return -magnitude if negative else magnitude


def _expiry(value: object) -> date | None:
    if value is None:
        return None
    if type(value) is date:
        return value
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Use an expiry date in YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Enter a valid calendar date.") from None


RecordID = Annotated[StrictInt, Field(gt=0)]
IdempotencyKey = Annotated[str, Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
BatchNumber = Annotated[Annotated[str, Field(max_length=100)] | None, BeforeValidator(_optional_text)]
ExpiryDate = Annotated[date | None, BeforeValidator(_expiry)]
SignedQuantity = Annotated[Decimal, BeforeValidator(_signed_quantity, json_schema_input_type=str | int)]
AdjustmentType = Literal["ADJUSTMENT_IN", "ADJUSTMENT_OUT", "DAMAGE", "EXPIRY_DISPOSAL"]
StockStatus = Literal["NOT_INITIALIZED", "OUT_OF_STOCK", "LOW_STOCK", "IN_STOCK"]
ExpiryStatus = Literal["EXPIRED", "EXPIRING_3_DAYS", "EXPIRING_7_DAYS", "EXPIRING_30_DAYS", "FRESH", "NO_EXPIRY"]


class ReceiptItemCreate(StrictRequest):
    product_id: RecordID
    quantity_received: Annotated[Quantity, Field(gt=0)]
    purchase_cost: Money
    batch_number: BatchNumber = None
    expiry_date: ExpiryDate = None


class ReceiptCreate(StrictRequest):
    supplier_id: RecordID
    supplier_invoice_number: Annotated[Annotated[str, Field(max_length=128)] | None, BeforeValidator(_optional_text)] = None
    idempotency_key: IdempotencyKey
    items: list[ReceiptItemCreate] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def distinct_lines(self):
        identities = [(item.product_id, item.batch_number, item.expiry_date) for item in self.items]
        if len(set(identities)) != len(identities):
            raise ValueError("Repeated products require distinct batch numbers or expiry dates.")
        return self


class AdjustmentCreate(StrictRequest):
    idempotency_key: IdempotencyKey
    product_id: RecordID
    movement_type: AdjustmentType
    quantity_change: SignedQuantity
    reason: Annotated[str, BeforeValidator(_text), Field(min_length=3, max_length=1000)]
    batch_id: RecordID | None = None
    batch_number: BatchNumber = None
    expiry_date: ExpiryDate = None
    reference_note: Annotated[Annotated[str, Field(max_length=500)] | None, BeforeValidator(_description)] = None
    correction_of_movement_id: RecordID | None = None

    @model_validator(mode="after")
    def check_direction(self):
        positive = self.quantity_change > 0
        if positive != (self.movement_type == "ADJUSTMENT_IN"):
            raise ValueError("ADJUSTMENT_IN requires a positive quantity; all deduction types require a negative quantity.")
        if positive and self.batch_id is not None:
            raise ValueError("Positive adjustments create a new adjustment batch; do not select an existing batch.")
        if not positive and (self.batch_number is not None or self.expiry_date is not None):
            raise ValueError("Deduction batch details come from the selected physical batch.")
        return self


class TimestampResponse(SafeModel):
    created_at: datetime

    @field_serializer("created_at")
    def utc_timestamp(self, value: datetime) -> str:
        return value.replace(tzinfo=UTC).isoformat()


class ReceiptItemResponse(SafeModel):
    id: int
    product_id: int
    product_name: str
    sku: str
    batch_id: int
    batch_number: str
    expiry_date: date | None
    quantity_received: str
    purchase_cost: str
    line_total: str
    movement_id: int


class ReceiptResponse(TimestampResponse):
    id: int
    store_id: int
    supplier_id: int
    supplier_name: str
    supplier_invoice_number: str | None
    idempotency_key: str
    received_at: datetime
    created_by_user_id: int
    created_by_name: str
    total_cost: str
    items: list[ReceiptItemResponse]

    @field_serializer("received_at")
    def received_timestamp(self, value: datetime) -> str:
        return value.replace(tzinfo=UTC).isoformat()


class StockResponse(SafeModel):
    product_id: int
    product_name: str
    sku: str
    category_id: int
    category_name: str
    unit: str
    is_active: bool
    minimum_stock: str
    on_hand_stock: str
    expired_stock: str
    sellable_stock: str
    batch_count: int
    inventory_initialized: bool
    status: StockStatus
    is_low_stock: bool
    is_out_of_stock: bool


class BatchResponse(TimestampResponse):
    id: int
    store_id: int
    product_id: int
    product_name: str
    sku: str
    supplier_id: int | None
    supplier_name: str | None
    batch_number: str | None
    received_quantity: str
    remaining_quantity: str
    expiry_date: date | None
    days_remaining: int | None
    expiry_status: ExpiryStatus


class MovementResponse(TimestampResponse):
    id: int
    store_id: int
    product_id: int
    product_name: str
    sku: str
    batch_id: int | None
    batch_number: str | None
    movement_type: str
    quantity_change: str
    reference_type: str | None
    reference_id: str | None
    created_by_user_id: int | None
    created_by_name: str | None
    reason: str | None
    reference_note: str | None
    pos_sale_allocation_id: int | None = None
    pos_return_allocation_id: int | None = None


class AdjustmentResponse(TimestampResponse):
    id: int
    store_id: int
    product_id: int
    product_name: str
    sku: str
    idempotency_key: str
    movement_type: str
    quantity_change: str
    reason: str
    batch_id: int | None
    batch_number: str | None
    expiry_date: date | None
    reference_note: str | None
    correction_of_movement_id: int | None
    created_by_user_id: int
    created_by_name: str
    movements: list[MovementResponse]


class InventorySummary(SafeModel):
    on_hand_units: str
    sellable_units: str
    expired_units: str
    low_stock_products: int
    out_of_stock_products: int
    expiring_batches: int
    expired_batches: int
    recently_received_units: str
    store_date: date
    timezone: str


class ReconciliationItem(SafeModel):
    batch_id: int
    product_id: int
    product_name: str
    remaining_quantity: str
    movement_balance: str
    difference: str
    consistent: bool


class ReconciliationResponse(SafeModel):
    consistent: bool
    checked_batches: int
    discrepancy_count: int
    unbatched_movement_count: int
    items: list[ReconciliationItem]
    page: int
    page_size: int
    total: int
    total_pages: int
