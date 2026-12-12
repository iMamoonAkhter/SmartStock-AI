"""Authenticated category, product and supplier HTTP boundary."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response, status
from pydantic import BeforeValidator

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.catalog import (
    CategoryCreate,
    CategoryResponse,
    CategoryUpdate,
    DashboardSummary,
    PaginatedResponse,
    ProductCreate,
    ProductResponse,
    ProductUpdate,
    SupplierCreate,
    SupplierResponse,
    SupplierUpdate,
)
from app.services import catalog
from app.services.auth import AuthContext


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["Catalog"], dependencies=[Depends(private_response)])
AdminContext = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
CatalogReader = Annotated[AuthContext, Depends(require_role(Role.ADMIN, Role.CASHIER))]
RecordID = Annotated[int, Path(gt=0)]


def list_parameters(
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str, BeforeValidator(str.strip), Query(max_length=200)] = "",
    is_active: Annotated[bool | None, Query()] = None,
    sort_by: Annotated[str, Query(min_length=1, max_length=32)] = "name",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "asc",
) -> dict:
    return {
        "page": page, "page_size": page_size, "search": search,
        "is_active": is_active, "sort_by": sort_by, "sort_order": sort_order,
    }


ListParameters = Annotated[dict, Depends(list_parameters)]


@router.get("/categories", response_model=PaginatedResponse[CategoryResponse])
def categories(session: DatabaseSession, context: CatalogReader, parameters: ListParameters):
    return catalog.list_categories(session, context, **parameters)


@router.get("/categories/{category_id}", response_model=CategoryResponse)
def category(category_id: RecordID, session: DatabaseSession, context: CatalogReader):
    return catalog.get_category(session, context, category_id)


@router.post("/categories", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
def add_category(payload: CategoryCreate, session: DatabaseSession, context: AdminContext):
    return catalog.create_category(session, context, payload)


@router.patch("/categories/{category_id}", response_model=CategoryResponse)
def edit_category(
    category_id: RecordID, payload: CategoryUpdate, session: DatabaseSession, context: AdminContext,
):
    return catalog.update_category(session, context, category_id, payload)


@router.delete("/categories/{category_id}", response_model=CategoryResponse)
def remove_category(category_id: RecordID, session: DatabaseSession, context: AdminContext):
    return catalog.deactivate_category(session, context, category_id)


@router.get("/suppliers", response_model=PaginatedResponse[SupplierResponse])
def suppliers(session: DatabaseSession, context: AdminContext, parameters: ListParameters):
    return catalog.list_suppliers(session, context, **parameters)


@router.get("/suppliers/{supplier_id}", response_model=SupplierResponse)
def supplier(supplier_id: RecordID, session: DatabaseSession, context: AdminContext):
    return catalog.get_supplier(session, context, supplier_id)


@router.post("/suppliers", response_model=SupplierResponse, status_code=status.HTTP_201_CREATED)
def add_supplier(payload: SupplierCreate, session: DatabaseSession, context: AdminContext):
    return catalog.create_supplier(session, context, payload)


@router.patch("/suppliers/{supplier_id}", response_model=SupplierResponse)
def edit_supplier(
    supplier_id: RecordID, payload: SupplierUpdate, session: DatabaseSession, context: AdminContext,
):
    return catalog.update_supplier(session, context, supplier_id, payload)


@router.delete("/suppliers/{supplier_id}", response_model=SupplierResponse)
def remove_supplier(supplier_id: RecordID, session: DatabaseSession, context: AdminContext):
    return catalog.deactivate_supplier(session, context, supplier_id)


@router.get("/products", response_model=PaginatedResponse[ProductResponse])
def products(
    session: DatabaseSession, context: CatalogReader, parameters: ListParameters,
    category_id: Annotated[int | None, Query(gt=0)] = None,
):
    return catalog.list_products(session, context, category_id=category_id, **parameters)


@router.get("/products/{product_id}", response_model=ProductResponse)
def product(product_id: RecordID, session: DatabaseSession, context: CatalogReader):
    return catalog.get_product(session, context, product_id)


@router.post("/products", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
def add_product(payload: ProductCreate, session: DatabaseSession, context: AdminContext):
    return catalog.create_product(session, context, payload)


@router.patch("/products/{product_id}", response_model=ProductResponse)
def edit_product(
    product_id: RecordID, payload: ProductUpdate, session: DatabaseSession, context: AdminContext,
):
    return catalog.update_product(session, context, product_id, payload)


@router.delete("/products/{product_id}", response_model=ProductResponse)
def remove_product(product_id: RecordID, session: DatabaseSession, context: AdminContext):
    return catalog.deactivate_product(session, context, product_id)


@router.get("/dashboard/summary", response_model=DashboardSummary, tags=["Dashboard"])
def summary(session: DatabaseSession, context: AdminContext):
    return catalog.dashboard_summary(session, context)
