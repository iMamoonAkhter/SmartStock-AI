"""Explicit reviewed-sales dataset scope and separate approval commands."""

from typing import Annotated

from pydantic import BeforeValidator, Field, StrictBool, model_validator

from app.schemas.auth import StrictRequest
from app.schemas.catalog import _text
from app.schemas.data_quality import Fingerprint, Intent, LocalDate, _reference_text
from app.schemas.inventory import RecordID

Evidence = Annotated[str, BeforeValidator(_reference_text), Field(min_length=3, max_length=500)]


class ReviewedProduct(StrictRequest):
    product_id: RecordID
    sku: Annotated[str, BeforeValidator(_text), Field(min_length=1, max_length=100)]
    unit: Annotated[str, BeforeValidator(_text), Field(min_length=1, max_length=32)]
    identity_evidence_reference: Evidence


class DatasetAssessment(Intent):
    date_from: LocalDate
    date_to: LocalDate
    source_ids: list[RecordID] = Field(min_length=1, max_length=20)
    products: list[ReviewedProduct] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def bounded_scope(self):
        if self.date_from is None or self.date_to is None or not 0 <= (self.date_to - self.date_from).days <= 365:
            raise ValueError("Choose an ordered finite local date range of at most 366 days.")
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("Select each source once.")
        if len({item.product_id for item in self.products}) != len(self.products):
            raise ValueError("Select each product once.")
        self.source_ids.sort()
        self.products.sort(key=lambda item: item.product_id)
        return self


class DatasetApproval(Intent):
    expected_version: Annotated[int, Field(ge=1, strict=True)]
    manifest_hash: Fingerprint
    review_acknowledged: StrictBool
    unit_identity_acknowledged: StrictBool
    evidence_reference: Evidence
