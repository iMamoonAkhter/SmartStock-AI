"""Server-priced cash checkout and explicitly reviewed physical returns."""

from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StrictBool, model_validator

from app.schemas.auth import StrictRequest
from app.schemas.catalog import Money, Quantity, _text
from app.schemas.inventory import IdempotencyKey, RecordID


class QuoteItem(StrictRequest):
    product_id: RecordID
    quantity: Annotated[Quantity, Field(gt=0)]


class SaleQuoteRequest(StrictRequest):
    items: list[QuoteItem] = Field(min_length=1, max_length=100)


class SaleItemCreate(QuoteItem):
    reviewed_unit_price: Money


class SaleCreate(StrictRequest):
    idempotency_key: IdempotencyKey
    items: list[SaleItemCreate] = Field(min_length=1, max_length=100)
    reviewed_total: Money
    cash_tendered: Money


class ReturnItemCreate(StrictRequest):
    sale_item_id: RecordID
    quantity: Annotated[Quantity, Field(gt=0)]
    restock: StrictBool
    condition: Literal["SELLABLE", "DAMAGED", "EXPIRED", "OTHER"]

    @model_validator(mode="after")
    def physical_condition(self):
        if self.restock and self.condition != "SELLABLE":
            raise ValueError("Only an explicitly SELLABLE return can be restocked.")
        return self


class ReturnCreate(StrictRequest):
    idempotency_key: IdempotencyKey
    reason: Annotated[str, BeforeValidator(_text), Field(min_length=3, max_length=1000)]
    items: list[ReturnItemCreate] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def distinct_original_lines(self):
        if len({line.sale_item_id for line in self.items}) != len(self.items):
            raise ValueError("Choose each original sale item once per return.")
        return self
