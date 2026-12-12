"""Current-store scope is derived from verified membership, never query IDs."""

from fastapi import APIRouter, Response

from app.api.dependencies import CurrentContext
from app.schemas.auth import StoreResponse

router = APIRouter(prefix="/stores", tags=["Stores"])


@router.get("/current", response_model=StoreResponse)
def current_store(context: CurrentContext, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return context.store
