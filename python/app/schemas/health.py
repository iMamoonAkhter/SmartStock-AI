from typing import Literal

from pydantic import BaseModel


class ServiceHealth(BaseModel):
    service: str
    status: Literal["ok", "unavailable"]
    message: str | None = None
