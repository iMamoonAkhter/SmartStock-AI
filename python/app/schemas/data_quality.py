"""Strict, current-store-only source review contracts. No operational writes."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StrictBool, model_validator

from app.schemas.auth import StrictRequest
from app.schemas.catalog import _text
from app.schemas.inventory import IdempotencyKey, RecordID, _expiry

Text = Annotated[str, BeforeValidator(_text)]
Reason = Annotated[Text, Field(min_length=3, max_length=1000)]
Reference = Annotated[Text, Field(min_length=3, max_length=500)]
Fingerprint = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
LocalDate = Annotated[date, BeforeValidator(_expiry)]


def _reference_text(value):
    if not isinstance(value, str):
        raise ValueError("Enter a printable evidence reference.")  # noqa: TRY004 - Pydantic requires ValueError
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Evidence references cannot contain control characters.")
    return value.strip()


OptionalReference = Annotated[str, BeforeValidator(_reference_text), Field(max_length=500)]


class Intent(StrictRequest):
    idempotency_key: IdempotencyKey
    reason: Reason


class SourceFields(StrictRequest):
    label: Annotated[Text, Field(min_length=1, max_length=150)]
    classification: Literal["TEST", "UNVERIFIED", "VERIFIED_REAL"]
    enabled: StrictBool = True
    required_daily: StrictBool = True
    scope: Annotated[Text, Field(min_length=3, max_length=200)]
    invoice_namespace: Literal["UNMAPPED", "SMARTSTOCK_RECEIPT"] = "UNMAPPED"
    verification_reference: OptionalReference = ""

    @model_validator(mode="after")
    def verified_reference(self):
        self.verification_reference = self.verification_reference.strip()
        if (self.classification == "VERIFIED_REAL" or self.invoice_namespace != "UNMAPPED") and len(self.verification_reference) < 3:
            raise ValueError("Verified source identity and invoice mappings require an evidence reference.")
        return self


class SourceCreate(SourceFields, Intent):
    source_system: Annotated[Text, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
    source_kind: Literal["POS_LIVE", "IMPORTED_HISTORY"]


class SourceUpdate(SourceFields, Intent):
    expected_version: Annotated[int, Field(ge=1, strict=True)]


class DateRange(StrictRequest):
    date_from: LocalDate
    date_to: LocalDate

    @model_validator(mode="after")
    def bounded_dates(self):
        if self.date_from is None or self.date_to is None or not 0 <= (self.date_to - self.date_from).days <= 30:
            raise ValueError("Choose an ordered local date range of at most 31 days.")
        return self


class ScanCreate(DateRange, Intent):
    source_fingerprint: Fingerprint


class SourceEvidence(StrictRequest):
    source_id: RecordID
    scope: Annotated[Text, Field(min_length=3, max_length=200)]
    covered_from: LocalDate
    covered_to: LocalDate
    verified: StrictBool
    missing: StrictBool
    close_reference: OptionalReference = ""


class DayReview(Intent):
    expected_version: Annotated[int, Field(ge=0, strict=True)]
    source_fingerprint: Fingerprint
    status: Literal["UNKNOWN", "INCOMPLETE", "VERIFIED_COMPLETE"]
    store_open: StrictBool
    all_required_sources_accounted: StrictBool
    scope_attestation: Reason
    closure_reference: OptionalReference = ""
    known_interruptions: StrictBool
    expected_sources: list[SourceEvidence] = Field(max_length=100)
    applicable_product_ids: list[RecordID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def distinct_sources(self):
        if len({item.source_id for item in self.expected_sources}) != len(self.expected_sources):
            raise ValueError("Each expected source must be reviewed once.")
        if len(set(self.applicable_product_ids)) != len(self.applicable_product_ids):
            raise ValueError("Attest each applicable historical product once.")
        self.applicable_product_ids.sort()
        return self


class DayReopen(Intent):
    expected_version: Annotated[int, Field(ge=1, strict=True)]
    source_fingerprint: Fingerprint


class OverlapResolve(Intent):
    expected_version: Annotated[int, Field(ge=1, strict=True)]
    source_fingerprint: Fingerprint
    decision: Literal["DISTINCT", "DUPLICATE_EXCLUDE_IMPORTED", "DUPLICATE_EXCLUDE_POS", "EXCLUDE_BOTH"]
    evidence_reference: Reference


class PreviewCreate(DateRange, Intent):
    source_fingerprint: Fingerprint
    source_ids: list[RecordID] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def unique_sources(self):
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("Choose each source once.")
        self.source_ids.sort()
        return self
