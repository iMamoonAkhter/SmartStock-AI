"""Strict store-only seven-day commands; no caller-selected files or stores."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated

from pydantic import Field, StrictBool, StrictInt, StrictStr, field_validator

from app.schemas.auth import StrictRequest

Key = Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")]
Fingerprint = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
PositiveID = Annotated[StrictInt, Field(gt=0)]
Horizon = Annotated[StrictInt, Field(ge=7, le=7)]


class AsOfRequest(StrictRequest):
    as_of: datetime
    fully_observed_through: date
    horizon: Horizon = 7

    @field_validator("as_of")
    @classmethod
    def offset_required(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("as_of must include an explicit UTC offset")
        return value


class ReleaseRequest(AsOfRequest):
    request_key: Key
    data_fingerprint: Fingerprint
    review_acknowledged: StrictBool


class ActivationRequest(StrictRequest):
    request_key: Key
    reason: Annotated[StrictStr, Field(min_length=8, max_length=500)]
    review_acknowledged: StrictBool = False

    @field_validator("reason")
    @classmethod
    def meaningful_reason(cls, value):
        normalized = value.strip()
        if len(normalized) < 8 or any(ord(character) < 32 for character in normalized):
            raise ValueError("Record at least eight printable characters explaining the reviewed action")
        return normalized


class ForecastRequest(AsOfRequest):
    request_key: Key
    release_id: PositiveID
    data_fingerprint: Fingerprint


class ReorderRequest(StrictRequest):
    request_key: Key
    forecast_id: PositiveID
    product_id: PositiveID
    lead_time_days: Annotated[StrictInt, Field(ge=0, le=7)] | None = None
    review_period_days: Annotated[StrictInt, Field(ge=1, le=7)] | None = None
    safety_stock: Decimal | None = None
    unit_step: Decimal | None = None
    full_day_planning_acknowledged: StrictBool = False

    @field_validator("safety_stock", "unit_step", mode="before")
    @classmethod
    def exact_decimal(cls, value):
        if value is None:
            return None
        if not isinstance(value, str) or len(value) > 20:
            raise ValueError("Quantity assumptions must be decimal strings")
        try:
            parsed = Decimal(value)
        except InvalidOperation:
            raise ValueError("Quantity assumptions require valid decimal strings") from None
        if not parsed.is_finite() or parsed < 0 or parsed > Decimal("99999999999.999") or parsed.as_tuple().exponent < -3:
            raise ValueError("Quantity assumptions require nonnegative finite Decimal(14,3)")
        return parsed

    @field_validator("unit_step")
    @classmethod
    def positive_step(cls, value):
        if value is not None and value <= 0:
            raise ValueError("An explicit positive unit increment is required")
        return value
