"""Run with python -m app, or python -m uvicorn app.main:app from python/."""

from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes.admin import router as admin_router
from app.api.routes.auth import router as auth_router
from app.api.routes.catalog import router as catalog_router
from app.api.routes.data_quality import router as data_quality_router
from app.api.routes.health import router as health_router
from app.api.routes.imports import router as imports_router
from app.api.routes.inventory import router as inventory_router
from app.api.routes.ml import router as ml_router
from app.api.routes.pos import router as pos_router
from app.api.routes.reviewed_datasets import router as reviewed_datasets_router
from app.api.routes.serving import router as serving_router
from app.api.routes.stores import router as stores_router
from app.core.config import get_settings
from app.core.database import DatabaseConfigurationError, close_database
from app.core.import_body_limit import ImportBodyLimitMiddleware
from app.core.logging import configure_logging
from app.core.redis_client import close_redis
from app.core.security import AuthenticationConfigurationError
from app.ml.reviewed_data import ReviewedDatasetError
from app.services.auth import AccountConflict, InvalidCredentials, PermissionDenied
from app.services.catalog import CatalogConflict, CatalogInvalid, CatalogNotFound
from app.services.data_quality import DataQualityError
from app.services.import_files import ImportInvalid
from app.services.imports import ImportConflict, ImportNotFound, ImportUnavailable
from app.services.inventory import (
    InventoryConflict,
    InventoryInvalid,
    InventoryNotFound,
)
from app.services.ml import MLConflict, MLInvalid, MLNotFound, MLUnavailable
from app.services.pos import PosError


def create_app() -> FastAPI:
    settings = get_settings()
    logger = configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        logger.info("application_started")
        try:
            yield
        finally:
            close_database()
            close_redis()
            logger.info("application_stopped")

    application = FastAPI(
        title=settings.app_name,
        description="Grocery Inventory & AI Demand Forecasting Platform. Store-aware catalog and auditable batch inventory.",
        version="0.10.0",
        lifespan=lifespan,
        debug=False,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    @application.middleware("http")
    async def log_request(request: Request, call_next):
        request.state.request_id = uuid4().hex
        started = perf_counter()
        try:
            response = await call_next(request)
        except Exception as error:  # noqa: BLE001 - sanitize the outer HTTP boundary
            # Handle inside the request pipeline so Uvicorn does not print a
            # second traceback containing a dependency's sensitive error text.
            response = await handle_unexpected_error(request, error)
        response.headers["X-Request-ID"] = request.state.request_id
        if (request.url.path == "/api/data-quality" or request.url.path.startswith("/api/data-quality/")
                or request.url.path == "/api/ml" or request.url.path.startswith("/api/ml/")):
            response.headers["Cache-Control"] = "no-store"
        logger.info(
            "http_request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": round((perf_counter() - started) * 1000, 2),
                "request_id": request.state.request_id,
            },
        )
        return response

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, error: Exception):
        request_id = getattr(request.state, "request_id", uuid4().hex)
        logger.error(
            "unexpected_error",
            extra={"error_type": type(error).__name__, "request_id": request_id},
        )
        return JSONResponse(
            status_code=500,
            content={
                "detail": "An unexpected server error occurred.",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, error: RequestValidationError):
        # Pydantic includes raw inputs and contexts by default; request bodies
        # may contain passwords or attacker-controlled data. Publish only labels.
        errors = [
            {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
            for item in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    @application.exception_handler(ReviewedDatasetError)
    @application.exception_handler(DataQualityError)
    @application.exception_handler(PosError)
    async def handle_pos_error(request: Request, error: PosError):
        return JSONResponse(status_code=error.status_code,
                            content={"detail": str(error), "code": error.code},
                            headers={"Cache-Control": "no-store"})

    @application.exception_handler(InvalidCredentials)
    async def handle_invalid_credentials(request: Request, error: InvalidCredentials):
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid authentication credentials."},
            headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
        )

    @application.exception_handler(PermissionDenied)
    async def handle_permission_denied(request: Request, error: PermissionDenied):
        return JSONResponse(
            status_code=403,
            content={"detail": "You do not have permission to perform this action."},
        )

    @application.exception_handler(AccountConflict)
    async def handle_account_conflict(request: Request, error: AccountConflict):
        return JSONResponse(
            status_code=409,
            content={"detail": "An account could not be created with these details."},
        )

    @application.exception_handler(CatalogNotFound)
    @application.exception_handler(InventoryNotFound)
    @application.exception_handler(ImportNotFound)
    @application.exception_handler(MLNotFound)
    async def handle_catalog_not_found(request: Request, error: CatalogNotFound):
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @application.exception_handler(CatalogConflict)
    @application.exception_handler(InventoryConflict)
    @application.exception_handler(ImportConflict)
    @application.exception_handler(MLConflict)
    async def handle_catalog_conflict(request: Request, error: CatalogConflict):
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @application.exception_handler(CatalogInvalid)
    @application.exception_handler(InventoryInvalid)
    @application.exception_handler(ImportInvalid)
    @application.exception_handler(MLInvalid)
    async def handle_catalog_invalid(request: Request, error: CatalogInvalid):
        return JSONResponse(status_code=422, content={"detail": str(error)})

    async def handle_service_unavailable(request: Request, error: Exception):
        request_id = getattr(request.state, "request_id", uuid4().hex)
        logger.error(
            "service_unavailable",
            extra={"error_type": type(error).__name__, "request_id": request_id},
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": "The service is temporarily unavailable.",
                "request_id": request_id,
            },
            headers={"Retry-After": "5", "Cache-Control": "no-store"},
        )

    for exception_type in (
        SQLAlchemyError,
        DatabaseConfigurationError,
        AuthenticationConfigurationError,
        ImportUnavailable,
        MLUnavailable,
    ):
        application.add_exception_handler(exception_type, handle_service_unavailable)

    application.include_router(health_router, prefix="/api")
    application.include_router(auth_router, prefix="/api")
    application.include_router(stores_router, prefix="/api")
    application.include_router(admin_router, prefix="/api")
    application.include_router(catalog_router, prefix="/api")
    application.include_router(inventory_router, prefix="/api")
    application.include_router(data_quality_router, prefix="/api")
    application.include_router(pos_router, prefix="/api")
    application.include_router(imports_router, prefix="/api")
    # The literal /ml/models/active route must precede Phase 6's dynamic ID.
    application.include_router(serving_router, prefix="/api")
    application.include_router(ml_router, prefix="/api")
    application.include_router(reviewed_datasets_router, prefix="/api")
    application.add_middleware(ImportBodyLimitMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.frontend_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Accept", "Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    return application


app = create_app()
