"""Liveness is independent of infrastructure; dependency probes perform real I/O."""

import logging

from fastapi import APIRouter, Response, status
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import DatabaseConfigurationError, get_database_engine
from app.core.redis_client import get_redis_client
from app.schemas.health import ServiceHealth

router = APIRouter(prefix="/health", tags=["Health"])
logger = logging.getLogger("smartstock")


@router.get("", response_model=ServiceHealth, response_model_exclude_none=True)
def health() -> ServiceHealth:
    return ServiceHealth(service="smartstock-fastapi", status="ok")


@router.get(
    "/database",
    response_model=ServiceHealth,
    response_model_exclude_none=True,
    responses={503: {"model": ServiceHealth}},
)
def database_health(response: Response) -> ServiceHealth:
    try:
        with get_database_engine().connect() as connection:
            result = connection.execute(text("SELECT 1")).scalar_one()
        if result != 1:
            raise SQLAlchemyError("Database probe returned an unexpected result")
    except (DatabaseConfigurationError, SQLAlchemyError, OSError) as error:
        logger.warning("database_probe_unavailable", extra={"error_type": type(error).__name__})
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ServiceHealth(
            service="smartstock-mysql",
            status="unavailable",
            message="MySQL is unavailable. Check the database service and backend configuration.",
        )
    return ServiceHealth(service="smartstock-mysql", status="ok")


@router.get(
    "/redis",
    response_model=ServiceHealth,
    response_model_exclude_none=True,
    responses={503: {"model": ServiceHealth}},
)
def redis_health(response: Response) -> ServiceHealth:
    try:
        if get_redis_client().ping() is not True:
            raise RedisError("Redis probe returned an unexpected result")
    except (RedisError, ValueError, OSError) as error:
        logger.warning("redis_probe_unavailable", extra={"error_type": type(error).__name__})
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ServiceHealth(
            service="smartstock-redis",
            status="unavailable",
            message="Redis is unavailable. Check the Redis service and backend configuration.",
        )
    return ServiceHealth(service="smartstock-redis", status="ok")
