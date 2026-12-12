"""Bounded experiment commands; callers never choose a store or file path."""

from typing import Annotated, Literal

from pydantic import Field, StrictInt, StrictStr, model_validator

from app.schemas.auth import StrictRequest

DatasetType = Literal["favorita", "store_history"]
TrainingDatasetType = Literal["favorita", "store_history", "reviewed_sales"]


class TrainingRequest(StrictRequest):
    dataset_type: TrainingDatasetType
    horizon: Annotated[StrictInt, Field(ge=7, le=7)] = 7
    preset: Literal["development"] = "development"
    request_key: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")]
    data_fingerprint: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
    reviewed_dataset_id: Annotated[StrictInt, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def explicit_reviewed_origin(self):
        if (self.dataset_type == "reviewed_sales") != (self.reviewed_dataset_id is not None):
            raise ValueError("Only reviewed_sales requires an explicit reviewed_dataset_id; legacy origins cannot accept one.")
        return self
