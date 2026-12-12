"""Strict administrator import commands; no caller-controlled store ownership."""

from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator

from app.schemas.auth import StrictRequest

ImportType = Literal["products", "suppliers", "sales"]
ExistingPolicy = Literal["skip", "update", "reject"]
DateFormat = Literal["ISO", "DMY"]

FIELDS = {
    "products": {
        "required": ["sku", "name", "category", "selling_price"],
        "optional": ["barcode", "purchase_price", "minimum_stock", "unit", "supplier", "description"],
    },
    "suppliers": {"required": ["name"], "optional": ["phone", "email", "address"]},
    "sales": {
        "required": ["date", "invoice_number", "line_number", "quantity", "unit_price"],
        "optional": ["sku", "barcode", "discount", "on_promotion"],
    },
}


class MappingRequest(StrictRequest):
    columns: dict[StrictStr, StrictStr]
    existing_policy: ExistingPolicy = "skip"
    allow_partial: StrictBool = False
    approved_categories: list[Annotated[StrictStr, Field(min_length=1, max_length=150)]] = Field(default_factory=list, max_length=1000)
    product_mappings: dict[StrictStr, Annotated[StrictInt, Field(gt=0)]] = Field(default_factory=dict)
    rejected_rows: list[Annotated[StrictInt, Field(ge=2)]] = Field(default_factory=list, max_length=10000)
    date_format: DateFormat = "ISO"
    template_name: Annotated[StrictStr, Field(min_length=1, max_length=100)] | None = None

    @field_validator("columns", "product_mappings")
    @classmethod
    def bounded_mapping(cls, value):
        if len(value) > 10000:
            raise ValueError("Too many mapping entries.")
        return value

    @field_validator("template_name")
    @classmethod
    def safe_template_name(cls, value):
        if value is not None:
            value = value.strip()
            if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError("Enter a printable template name.")
        return value


class ConfirmRequest(StrictRequest):
    revision: Annotated[StrictInt, Field(ge=1)]
