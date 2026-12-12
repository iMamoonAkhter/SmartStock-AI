"""Store-owned catalog operations. These never alter inventory quantities."""

from collections.abc import Callable, Sequence
from typing import TypeVar

from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.models import Category, Product, Role, Store, Supplier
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
from app.services.auth import AuthContext, assert_role


class CatalogNotFound(ValueError):
    """Missing and foreign-store records intentionally share one response."""


class CatalogConflict(ValueError):
    """A store-level catalog uniqueness rule prevented the write."""


class CatalogInvalid(ValueError):
    """A valid request conflicts with the selected category's current state."""


Record = TypeVar("Record", Category, Product, Supplier)
Result = TypeVar("Result")


def _record(
    session: Session, model: type[Record], store_id: int, record_id: int,
    *, active_only: bool = False, lock: bool = False,
) -> Record:
    statement = select(model).where(model.store_id == store_id, model.id == record_id)
    if active_only:
        statement = statement.where(model.is_active.is_(True))
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    item = session.scalar(statement)
    if item is None:
        raise CatalogNotFound(f"{model.__name__} not found.")
    return item


def _finish(session: Session, item: Record, serialize: Callable[[Record], Result], *, commit: bool = True) -> Result:
    try:
        session.flush()
        # Existing MySQL DATETIME columns store seconds. Return the persisted
        # values rather than the Python-side microsecond defaults/onupdate.
        session.refresh(item)
        result = serialize(item)
        if commit:
            session.commit()
        return result
    except IntegrityError:
        session.rollback()
        raise CatalogConflict("A record with these unique details already exists in this store.") from None
    except SQLAlchemyError:
        session.rollback()
        raise


def _page(
    session: Session, statement: Select, model: type[Record], conditions: Sequence,
    *, page: int, page_size: int, order, serialize: Callable[[Record], Result],
) -> PaginatedResponse[Result]:
    total = int(session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0)
    items = session.scalars(
        statement.where(*conditions).order_by(order, model.id.asc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    return PaginatedResponse(
        items=[serialize(item) for item in items], page=page, page_size=page_size,
        total=total, total_pages=(total + page_size - 1) // page_size,
    )


def _ordering(fields: dict, sort_by: str, sort_order: str):
    if sort_by not in fields or sort_order not in {"asc", "desc"}:
        raise CatalogInvalid("Unsupported sort field or direction.")
    return fields[sort_by].desc() if sort_order == "desc" else fields[sort_by].asc()


def _read_scope(session: Session, context: AuthContext) -> AuthContext:
    return assert_role(session, context, Role.ADMIN, Role.CASHIER)


def _conditions(model, context: AuthContext, is_active: bool | None, *, cashier_read=False) -> list:
    conditions = [model.store_id == context.store.id]
    if cashier_read and context.role == Role.CASHIER:
        # A caller-provided false filter must never reveal disabled catalog data.
        conditions.append(model.is_active.is_(True))
    elif is_active is not None:
        conditions.append(model.is_active.is_(is_active))
    return conditions


CATEGORY_SORTS = {
    "name": Category.name, "created_at": Category.created_at,
    "updated_at": Category.updated_at, "is_active": Category.is_active,
}
SUPPLIER_SORTS = {
    "name": Supplier.name, "email": Supplier.email, "created_at": Supplier.created_at,
    "updated_at": Supplier.updated_at, "is_active": Supplier.is_active,
}
PRODUCT_SORTS = {
    "name": Product.name, "sku": Product.sku, "barcode": Product.barcode,
    "purchase_price": Product.purchase_price, "selling_price": Product.selling_price,
    "minimum_stock": Product.minimum_stock, "unit": Product.unit,
    "created_at": Product.created_at, "updated_at": Product.updated_at,
    "is_active": Product.is_active, "category_name": Category.name,
}


def list_categories(
    session: Session, context: AuthContext, *, page=1, page_size=20,
    search="", is_active=None, sort_by="name", sort_order="asc",
) -> PaginatedResponse[CategoryResponse]:
    reader = _read_scope(session, context)
    conditions = _conditions(Category, reader, is_active, cashier_read=True)
    if search:
        conditions.append(Category.name.contains(search, autoescape=True))
    return _page(
        session, select(Category), Category, conditions, page=page, page_size=page_size,
        order=_ordering(CATEGORY_SORTS, sort_by, sort_order),
        serialize=CategoryResponse.model_validate,
    )


def get_category(session: Session, context: AuthContext, category_id: int) -> CategoryResponse:
    reader = _read_scope(session, context)
    return CategoryResponse.model_validate(_record(
        session, Category, reader.store.id, category_id, active_only=reader.role == Role.CASHIER,
    ))


def _check_category_name(session: Session, store_id: int, name: str, exclude_id=None):
    query = select(Category.id).where(Category.store_id == store_id, Category.name == name)
    if exclude_id is not None:
        query = query.where(Category.id != exclude_id)
    if session.scalar(query) is not None:
        raise CatalogConflict("Category name already exists in this store.")


def create_category(session: Session, context: AuthContext, payload: CategoryCreate, *, commit: bool = True) -> CategoryResponse:
    admin = assert_role(session, context, Role.ADMIN)
    _check_category_name(session, admin.store.id, payload.name)
    category = Category(store_id=admin.store.id, **payload.model_dump())
    session.add(category)
    return _finish(session, category, CategoryResponse.model_validate, commit=commit)


def update_category(
    session: Session, context: AuthContext, category_id: int, payload: CategoryUpdate, *, commit: bool = True,
) -> CategoryResponse:
    admin = assert_role(session, context, Role.ADMIN)
    category = _record(session, Category, admin.store.id, category_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes:
        _check_category_name(session, admin.store.id, changes["name"], category.id)
    for field, value in changes.items():
        setattr(category, field, value)
    return _finish(session, category, CategoryResponse.model_validate, commit=commit)


def deactivate_category(session: Session, context: AuthContext, category_id: int) -> CategoryResponse:
    return update_category(session, context, category_id, CategoryUpdate(is_active=False))


def list_suppliers(
    session: Session, context: AuthContext, *, page=1, page_size=20,
    search="", is_active=None, sort_by="name", sort_order="asc",
) -> PaginatedResponse[SupplierResponse]:
    admin = assert_role(session, context, Role.ADMIN)
    conditions = _conditions(Supplier, admin, is_active)
    if search:
        conditions.append(or_(*[
            column.contains(search, autoescape=True)
            for column in (Supplier.name, Supplier.email, Supplier.phone)
        ]))
    return _page(
        session, select(Supplier), Supplier, conditions, page=page, page_size=page_size,
        order=_ordering(SUPPLIER_SORTS, sort_by, sort_order),
        serialize=SupplierResponse.model_validate,
    )


def get_supplier(session: Session, context: AuthContext, supplier_id: int) -> SupplierResponse:
    admin = assert_role(session, context, Role.ADMIN)
    return SupplierResponse.model_validate(_record(session, Supplier, admin.store.id, supplier_id))


def _lock_supplier_writes(session: Session, store_id: int):
    # The existing schema intentionally permits suppliers with the same name.
    # A store lock serializes tuple checks without adding a destructive unique
    # constraint to existing data. Supplier lookups below are locking reads as
    # well, so MySQL REPEATABLE READ does not reuse an earlier stale snapshot.
    session.scalar(select(Store.id).where(Store.id == store_id).with_for_update())


def _check_supplier_duplicate(
    session: Session, store_id: int, *, name: str, email: str | None,
    phone: str | None, exclude_id=None,
):
    statement = select(Supplier.id).where(
        Supplier.store_id == store_id, Supplier.name == name,
        Supplier.email == email, Supplier.phone == phone,
    )
    if exclude_id is not None:
        statement = statement.where(Supplier.id != exclude_id)
    if session.scalar(statement.with_for_update()) is not None:
        raise CatalogConflict("A supplier with this name, email and phone already exists in this store.")


def create_supplier(session: Session, context: AuthContext, payload: SupplierCreate, *, commit: bool = True) -> SupplierResponse:
    admin = assert_role(session, context, Role.ADMIN)
    _lock_supplier_writes(session, admin.store.id)
    _check_supplier_duplicate(
        session, admin.store.id, name=payload.name, email=payload.email, phone=payload.phone,
    )
    supplier = Supplier(store_id=admin.store.id, **payload.model_dump())
    session.add(supplier)
    return _finish(session, supplier, SupplierResponse.model_validate, commit=commit)


def update_supplier(
    session: Session, context: AuthContext, supplier_id: int, payload: SupplierUpdate, *, commit: bool = True,
) -> SupplierResponse:
    admin = assert_role(session, context, Role.ADMIN)
    _lock_supplier_writes(session, admin.store.id)
    supplier = _record(session, Supplier, admin.store.id, supplier_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    _check_supplier_duplicate(
        session, admin.store.id, name=changes.get("name", supplier.name),
        email=changes.get("email", supplier.email), phone=changes.get("phone", supplier.phone),
        exclude_id=supplier.id,
    )
    for field, value in changes.items():
        setattr(supplier, field, value)
    return _finish(session, supplier, SupplierResponse.model_validate, commit=commit)


def deactivate_supplier(session: Session, context: AuthContext, supplier_id: int) -> SupplierResponse:
    return update_supplier(session, context, supplier_id, SupplierUpdate(is_active=False))


def product_response(product: Product) -> ProductResponse:
    return ProductResponse(
        id=product.id, store_id=product.store_id, name=product.name, sku=product.sku,
        barcode=product.barcode, category_id=product.category_id,
        category_name=product.category.name, description=product.description,
        purchase_price=product.purchase_price, selling_price=product.selling_price,
        minimum_stock=product.minimum_stock, unit=product.unit,
        is_active=product.is_active, created_at=product.created_at, updated_at=product.updated_at,
    )


def list_products(
    session: Session, context: AuthContext, *, page=1, page_size=20,
    search="", category_id=None, is_active=None, sort_by="name", sort_order="asc",
) -> PaginatedResponse[ProductResponse]:
    reader = _read_scope(session, context)
    conditions = _conditions(Product, reader, is_active, cashier_read=True)
    if category_id is not None:
        conditions.append(Product.category_id == category_id)
    if search:
        conditions.append(or_(*[
            column.contains(search, autoescape=True)
            for column in (Product.name, Product.sku, Product.barcode)
        ]))
    # Both join predicates are explicit even though the composite FK also
    # enforces category ownership. Counts use the same Product store conditions.
    statement = select(Product).join(
        Category, (Category.id == Product.category_id) & (Category.store_id == Product.store_id),
    ).options(joinedload(Product.category))
    return _page(
        session, statement, Product, conditions, page=page, page_size=page_size,
        order=_ordering(PRODUCT_SORTS, sort_by, sort_order), serialize=product_response,
    )


def get_product(session: Session, context: AuthContext, product_id: int) -> ProductResponse:
    reader = _read_scope(session, context)
    return product_response(_record(
        session, Product, reader.store.id, product_id, active_only=reader.role == Role.CASHIER,
    ))


def _check_product_unique(
    session: Session, store_id: int, *, sku: str, barcode: str | None, exclude_id=None,
):
    for column, value, label in ((Product.sku, sku, "SKU"), (Product.barcode, barcode, "Barcode")):
        if value is None:
            continue
        statement = select(Product.id).where(Product.store_id == store_id, column == value)
        if exclude_id is not None:
            statement = statement.where(Product.id != exclude_id)
        if session.scalar(statement) is not None:
            raise CatalogConflict(f"{label} already exists in this store.")


def _product_category(session: Session, store_id: int, category_id: int, *, require_active: bool):
    category = _record(session, Category, store_id, category_id, lock=True)
    if require_active and not category.is_active:
        raise CatalogInvalid("Choose an active category for an active product.")
    return category


def create_product(session: Session, context: AuthContext, payload: ProductCreate, *, commit: bool = True) -> ProductResponse:
    admin = assert_role(session, context, Role.ADMIN)
    _product_category(session, admin.store.id, payload.category_id, require_active=payload.is_active)
    _check_product_unique(session, admin.store.id, sku=payload.sku, barcode=payload.barcode)
    product = Product(store_id=admin.store.id, **payload.model_dump())
    session.add(product)
    return _finish(session, product, product_response, commit=commit)


def update_product(
    session: Session, context: AuthContext, product_id: int, payload: ProductUpdate, *, commit: bool = True,
) -> ProductResponse:
    admin = assert_role(session, context, Role.ADMIN)
    product = _record(session, Product, admin.store.id, product_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    category_changed = "category_id" in changes and changes["category_id"] != product.category_id
    activating = changes.get("is_active") is True and not product.is_active
    # Category deactivation preserves existing products. Permit unrelated edits
    # while requiring an active category for an active product's new association.
    if category_changed or activating:
        _product_category(
            session, admin.store.id, changes.get("category_id", product.category_id),
            require_active=changes.get("is_active", product.is_active),
        )
    _check_product_unique(
        session, admin.store.id, sku=changes.get("sku", product.sku),
        barcode=changes.get("barcode", product.barcode), exclude_id=product.id,
    )
    for field, value in changes.items():
        setattr(product, field, value)
    # A previously loaded relationship may still point at the old category.
    session.expire(product, ["category"])
    return _finish(session, product, product_response, commit=commit)


def deactivate_product(session: Session, context: AuthContext, product_id: int) -> ProductResponse:
    return update_product(session, context, product_id, ProductUpdate(is_active=False))


def dashboard_summary(session: Session, context: AuthContext) -> DashboardSummary:
    admin = assert_role(session, context, Role.ADMIN)
    counts = {}
    for key, model in (
        ("active_products", Product), ("active_categories", Category), ("active_suppliers", Supplier),
    ):
        counts[key] = int(session.scalar(select(func.count()).select_from(model).where(
            model.store_id == admin.store.id, model.is_active.is_(True),
        )) or 0)
    return DashboardSummary(**counts)
