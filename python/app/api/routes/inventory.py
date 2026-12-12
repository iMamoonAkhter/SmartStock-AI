"""Authenticated inventory operations; all document/ledger writes are Admin only."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response, status
from pydantic import BeforeValidator

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.catalog import PaginatedResponse
from app.schemas.inventory import (
    AdjustmentCreate,
    AdjustmentResponse,
    BatchResponse,
    ExpiryStatus,
    InventorySummary,
    MovementResponse,
    ReceiptCreate,
    ReceiptResponse,
    ReconciliationResponse,
    StockResponse,
    StockStatus,
)
from app.services import inventory
from app.services.auth import AuthContext


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/inventory", tags=["Inventory"], dependencies=[Depends(private_response)])
AdminContext = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
InventoryReader = Annotated[AuthContext, Depends(require_role(Role.ADMIN, Role.CASHIER))]
RecordID = Annotated[int, Path(gt=0)]
OptionalID = Annotated[int | None, Query(gt=0)]


def pagination(
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str, BeforeValidator(str.strip), Query(max_length=200)] = "",
) -> dict:
    return {"page": page, "page_size": page_size, "search": search}


Pagination = Annotated[dict, Depends(pagination)]


@router.post("/receipts", response_model=ReceiptResponse, status_code=status.HTTP_201_CREATED)
def receive_stock(payload: ReceiptCreate, session: DatabaseSession, context: AdminContext):
    return inventory.create_receipt(session, context, payload)


@router.get("/receipts", response_model=PaginatedResponse[ReceiptResponse])
def receipts(
    session: DatabaseSession, context: AdminContext, parameters: Pagination,
    supplier_id: OptionalID = None, date_from: date | None = None, date_to: date | None = None,
    sort_by: Annotated[str, Query(max_length=32)] = "received_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return inventory.list_receipts(session, context, **parameters, supplier_id=supplier_id,
                                   date_from=date_from, date_to=date_to, sort_by=sort_by, sort_order=sort_order)


@router.get("/receipts/{receipt_id}", response_model=ReceiptResponse)
def receipt(receipt_id: RecordID, session: DatabaseSession, context: AdminContext):
    return inventory.get_receipt(session, context, receipt_id)


@router.get("/stock", response_model=PaginatedResponse[StockResponse])
def stock(
    session: DatabaseSession, context: InventoryReader, parameters: Pagination,
    product_id: OptionalID = None, category_id: OptionalID = None,
    product_ids: Annotated[str | None, Query(max_length=1200)] = None,
    is_active: bool | None = None, status: StockStatus | None = None,
    sort_by: Annotated[str, Query(max_length=32)] = "product_name",
    sort_order: Literal["asc", "desc"] = "asc",
):
    parsed_ids = None
    if product_ids is not None:
        parts = product_ids.split(",")
        if not 1 <= len(parts) <= 100 or any(not part.isascii() or not part.isdigit() or int(part) <= 0 or int(part) > 2_147_483_647 for part in parts):
            raise inventory.InventoryInvalid("product_ids must contain 1 to 100 comma-separated positive integer IDs.")
        parsed_ids = sorted({int(part) for part in parts})
    return inventory.list_stock(session, context, **parameters, product_id=product_id,
                                product_ids=parsed_ids, category_id=category_id, is_active=is_active,
                                status=status, sort_by=sort_by, sort_order=sort_order)


@router.get("/products/{product_id}/stock", response_model=StockResponse)
def product_stock(product_id: RecordID, session: DatabaseSession, context: InventoryReader):
    return inventory.get_product_stock(session, context, product_id)


@router.get("/products/{product_id}/batches", response_model=PaginatedResponse[BatchResponse])
def product_batches(
    product_id: RecordID, session: DatabaseSession, context: InventoryReader, parameters: Pagination,
    expiry_status: ExpiryStatus | None = None, has_remaining: bool = False,
    sort_by: Annotated[str, Query(max_length=32)] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return inventory.list_batches(session, context, **parameters, product_id=product_id,
                                  product_scoped=True, expiry_status=expiry_status,
                                  has_remaining=has_remaining, sort_by=sort_by, sort_order=sort_order)


@router.get("/batches", response_model=PaginatedResponse[BatchResponse])
def batches(
    session: DatabaseSession, context: AdminContext, parameters: Pagination,
    product_id: OptionalID = None, supplier_id: OptionalID = None,
    expiry_status: ExpiryStatus | None = None, has_remaining: bool = False,
    sort_by: Annotated[str, Query(max_length=32)] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return inventory.list_batches(session, context, **parameters, product_id=product_id,
                                  supplier_id=supplier_id, expiry_status=expiry_status,
                                  has_remaining=has_remaining, sort_by=sort_by, sort_order=sort_order)


@router.get("/movements", response_model=PaginatedResponse[MovementResponse])
def movements(
    session: DatabaseSession, context: AdminContext, parameters: Pagination,
    product_id: OptionalID = None, batch_id: OptionalID = None, created_by_user_id: OptionalID = None,
    movement_type: Literal["RECEIPT", "ADJUSTMENT_IN", "ADJUSTMENT_OUT", "DAMAGE", "EXPIRY_DISPOSAL", "SALE", "RETURN"] | None = None,
    date_from: date | None = None, date_to: date | None = None,
    sort_by: Annotated[str, Query(max_length=32)] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return inventory.list_movements(session, context, **parameters, product_id=product_id,
                                    batch_id=batch_id, created_by_user_id=created_by_user_id,
                                    movement_type=movement_type, date_from=date_from, date_to=date_to,
                                    sort_by=sort_by, sort_order=sort_order)


@router.post("/adjustments", response_model=AdjustmentResponse, status_code=status.HTTP_201_CREATED)
def adjust_stock(payload: AdjustmentCreate, session: DatabaseSession, context: AdminContext):
    return inventory.create_adjustment(session, context, payload)


@router.get("/adjustments/{adjustment_id}", response_model=AdjustmentResponse)
def adjustment(adjustment_id: RecordID, session: DatabaseSession, context: AdminContext):
    return inventory.get_adjustment(session, context, adjustment_id)


@router.get("/alerts", response_model=PaginatedResponse[StockResponse | BatchResponse])
def alerts(
    session: DatabaseSession, context: AdminContext, parameters: Pagination,
    kind: Literal["low_stock", "out_of_stock", "expired", "expiring_3", "expiring_7", "expiring_30", "no_expiry"] = "low_stock",
):
    return inventory.list_alerts(session, context, **parameters, kind=kind)


@router.get("/summary", response_model=InventorySummary)
def summary(session: DatabaseSession, context: AdminContext):
    return inventory.inventory_summary(session, context)


@router.get("/reconciliation", response_model=ReconciliationResponse)
def reconciliation(
    session: DatabaseSession, context: AdminContext,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    discrepancies_only: bool = True,
):
    return inventory.reconcile_inventory(session, context, page=page, page_size=page_size,
                                         discrepancies_only=discrepancies_only)
