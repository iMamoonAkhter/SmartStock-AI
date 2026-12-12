"""Strict catalog contracts. Decimal amounts remain strings over JSON."""

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, ClassVar, Generic, TypeVar

from pydantic import (
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    field_serializer,
    model_validator,
)

from app.schemas.auth import SafeModel, StrictRequest, normalize_email


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter text.")  # noqa: TRY004 - Pydantic requires ValueError
    cleaned = value.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise ValueError("Enter printable text.")
    return cleaned


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return _text(value) or None


def _description(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Enter text.")  # noqa: TRY004 - Pydantic requires ValueError
    cleaned = value.strip()
    if any((ord(char) < 32 and char not in "\n\r\t") or ord(char) == 127 for char in cleaned):
        raise ValueError("Enter printable text.")
    return cleaned or None


def _email(value: object) -> str | None:
    cleaned = _optional_text(value)
    return normalize_email(cleaned) if cleaned is not None else None


def _phone(value: object) -> str | None:
    cleaned = _optional_text(value)
    if cleaned is None:
        return None
    if len(cleaned) > 32 or not re.fullmatch(r"\+?[0-9 ()-]+", cleaned):
        raise ValueError("Enter a phone number using digits and an optional leading +.")
    normalized = re.sub(r"[ ()-]", "", cleaned)
    if not 7 <= len(normalized.lstrip("+")) <= 20:
        raise ValueError("Phone numbers must contain 7 to 20 digits.")
    return normalized


def _sku(value: object) -> str:
    return _text(value).upper()


def _decimal(value: object, *, scale: int, maximum: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Use a decimal string or integer, not a floating-point number.")  # noqa: TRY004 - Pydantic requires ValueError
    text = str(value).strip()
    if len(text) > 64 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError("Enter a non-negative decimal value without exponent notation.")
    try:
        number = Decimal(text)
        if not number.is_finite() or number > Decimal(maximum):
            raise ValueError("Value exceeds the supported range.")
        if number.as_tuple().exponent < -scale:
            raise ValueError(f"Use at most {scale} decimal places.")
        return number.quantize(Decimal(1).scaleb(-scale))
    except InvalidOperation:
        raise ValueError("Enter a valid decimal value.") from None


def _money(value: object) -> Decimal:
    return _decimal(value, scale=2, maximum="9999999999.99")


def _quantity(value: object) -> Decimal:
    return _decimal(value, scale=3, maximum="99999999999.999")


Name = Annotated[str, BeforeValidator(_text), Field(min_length=1, max_length=150)]
ProductName = Annotated[str, BeforeValidator(_text), Field(min_length=1, max_length=200)]
Description = Annotated[
    Annotated[str, Field(max_length=2000)] | None, BeforeValidator(_description),
]
SKU = Annotated[str, BeforeValidator(_sku), Field(min_length=1, max_length=100)]
Barcode = Annotated[
    Annotated[str, Field(max_length=100)] | None, BeforeValidator(_optional_text),
]
Unit = Annotated[str, BeforeValidator(_text), Field(min_length=1, max_length=32)]
Phone = Annotated[str | None, BeforeValidator(_phone)]
Email = Annotated[str | None, BeforeValidator(_email)]
Money = Annotated[Decimal, BeforeValidator(_money, json_schema_input_type=str | int)]
Quantity = Annotated[Decimal, BeforeValidator(_quantity, json_schema_input_type=str | int)]
CategoryID = Annotated[StrictInt, Field(gt=0)]


class UpdateRequest(StrictRequest):
    nonnullable_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def require_changes(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        for name in self.model_fields_set & self.nonnullable_fields:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null.")
        return self


class CategoryCreate(StrictRequest):
    name: Name
    description: Description = None
    is_active: StrictBool = True


class CategoryUpdate(UpdateRequest):
    nonnullable_fields = frozenset({"name", "is_active"})
    name: Name | None = None
    description: Description = None
    is_active: StrictBool | None = None


class SupplierCreate(StrictRequest):
    name: Name
    phone: Phone = None
    email: Email = None
    address: Description = None
    is_active: StrictBool = True


class SupplierUpdate(UpdateRequest):
    nonnullable_fields = frozenset({"name", "is_active"})
    name: Name | None = None
    phone: Phone = None
    email: Email = None
    address: Description = None
    is_active: StrictBool | None = None


class ProductCreate(StrictRequest):
    name: ProductName
    sku: SKU
    barcode: Barcode = None
    category_id: CategoryID
    description: Description = None
    purchase_price: Money
    selling_price: Money
    minimum_stock: Quantity = Decimal("0.000")
    unit: Unit = "unit"
    is_active: StrictBool = True


class ProductUpdate(UpdateRequest):
    nonnullable_fields = frozenset({
        "name", "sku", "category_id", "purchase_price", "selling_price",
        "minimum_stock", "unit", "is_active",
    })
    name: ProductName | None = None
    sku: SKU | None = None
    barcode: Barcode = None
    category_id: CategoryID | None = None
    description: Description = None
    purchase_price: Money | None = None
    selling_price: Money | None = None
    minimum_stock: Quantity | None = None
    unit: Unit | None = None
    is_active: StrictBool | None = None


class CatalogResponse(SafeModel):
    id: int
    store_id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def utc_timestamp(self, value: datetime) -> str:
        return value.replace(tzinfo=UTC).isoformat()


class CategoryResponse(CatalogResponse):
    name: str
    description: str | None


class SupplierResponse(CatalogResponse):
    name: str
    phone: str | None
    email: str | None
    address: str | None


class ProductResponse(CatalogResponse):
    name: str
    sku: str
    barcode: str | None
    category_id: int
    category_name: str
    description: str | None
    purchase_price: Decimal
    selling_price: Decimal
    minimum_stock: Decimal
    unit: str

    @field_serializer("purchase_price", "selling_price")
    def money_string(self, value: Decimal) -> str:
        return format(value, ".2f")

    @field_serializer("minimum_stock")
    def quantity_string(self, value: Decimal) -> str:
        return format(value, ".3f")


Item = TypeVar("Item")


class PaginatedResponse(SafeModel, Generic[Item]):
    items: list[Item]
    page: int
    page_size: int
    total: int
    total_pages: int


class DashboardSummary(SafeModel):
    active_products: int
    active_categories: int
    active_suppliers: int
