"""Health contracts, real probe execution, and safe failure responses."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from app.api.routes import health as health_routes
from app.main import create_app


@pytest.fixture
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def test_liveness_does_not_access_infrastructure(client, monkeypatch):
    def forbidden_connection():
        pytest.fail("Liveness must not connect to MySQL or Redis")

    monkeypatch.setattr(health_routes, "get_database_engine", forbidden_connection)
    monkeypatch.setattr(health_routes, "get_redis_client", forbidden_connection)
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"service": "smartstock-fastapi", "status": "ok"}
    assert response.headers["X-Request-ID"]


def test_database_probe_executes_select_one(client, monkeypatch):
    engine = MagicMock()
    connection = engine.connect.return_value.__enter__.return_value
    connection.execute.return_value.scalar_one.return_value = 1
    monkeypatch.setattr(health_routes, "get_database_engine", lambda: engine)

    response = client.get("/api/health/database")
    assert response.status_code == 200
    assert response.json() == {"service": "smartstock-mysql", "status": "ok"}
    assert str(connection.execute.call_args.args[0]) == "SELECT 1"


def test_database_failure_is_safe_service_unavailable(client, monkeypatch):
    engine = MagicMock()
    engine.connect.side_effect = OperationalError(
        "SELECT 1", {}, Exception("password=do-not-expose-this-secret")
    )
    monkeypatch.setattr(health_routes, "get_database_engine", lambda: engine)

    response = client.get("/api/health/database")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert "do-not-expose-this-secret" not in response.text
    assert "Traceback" not in response.text


def test_redis_probe_executes_ping(client, monkeypatch):
    redis_client = MagicMock()
    redis_client.ping.return_value = True
    monkeypatch.setattr(health_routes, "get_redis_client", lambda: redis_client)

    response = client.get("/api/health/redis")
    assert response.status_code == 200
    assert response.json() == {"service": "smartstock-redis", "status": "ok"}
    redis_client.ping.assert_called_once_with()


def test_redis_failure_is_safe_service_unavailable(client, monkeypatch):
    redis_client = MagicMock()
    redis_client.ping.side_effect = RedisConnectionError("redis://secret-password@host")
    monkeypatch.setattr(health_routes, "get_redis_client", lambda: redis_client)

    response = client.get("/api/health/redis")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert "secret-password" not in response.text


def test_unexpected_error_is_safe_and_retains_cors(client, monkeypatch):
    def unexpected_failure():
        raise RuntimeError("mysql+pymysql://user:sensitive-password@host/db")

    monkeypatch.setattr(health_routes, "get_database_engine", unexpected_failure)
    response = client.get(
        "/api/health/database", headers={"Origin": "http://localhost:5173"}
    )
    assert response.status_code == 500
    assert response.json()["detail"] == "An unexpected server error occurred."
    assert "sensitive-password" not in response.text
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


def test_swagger_documentation_is_available(client):
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    assert "/api/health" in schema["paths"]
    assert "/api/health/database" in schema["paths"]
    assert "/api/health/redis" in schema["paths"]


def test_cors_accepts_configured_local_frontend(client):
    response = client.options(
        "/api/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"


def test_cors_rejects_unconfigured_origin(client):
    response = client.options(
        "/api/health",
        headers={"Origin": "https://untrusted.example", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 400
    assert "Access-Control-Allow-Origin" not in response.headers
