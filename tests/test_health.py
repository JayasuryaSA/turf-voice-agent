"""Needs the Docker database: `docker compose up -d`."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.db import get_session
from app.core.errors import AppError
from app.main import app, handle_app_error


def test_health_ok() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}
    assert response.headers["x-request-id"]


def test_health_reports_database_down() -> None:
    class BrokenSession:
        async def execute(self, *_: object) -> None:
            raise OSError("connection refused")

    app.dependency_overrides[get_session] = BrokenSession
    try:
        with TestClient(app) as client:
            response = client.get("/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "db": "error"}


def test_request_id_is_reused_only_when_safe() -> None:
    with TestClient(app) as client:
        kept = client.get("/health", headers={"x-request-id": "abc-123"})
        replaced = client.get("/health", headers={"x-request-id": "not a safe id"})

    assert kept.headers["x-request-id"] == "abc-123"
    assert replaced.headers["x-request-id"] != "not a safe id"


def test_app_error_becomes_json() -> None:
    demo = FastAPI()
    demo.exception_handler(AppError)(handle_app_error)

    @demo.get("/boom")
    def boom() -> None:
        raise AppError(409, "Slot is full", "slot_full")

    response = TestClient(demo).get("/boom")

    assert response.status_code == 409
    assert response.json() == {"code": "slot_full", "message": "Slot is full"}
