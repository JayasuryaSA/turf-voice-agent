"""Admin auth tests. No database needed (login/me don't touch DB)."""

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD

client = TestClient(app)


def test_login_returns_jwt_for_correct_credentials() -> None:
    response = client.post(
        "/admin/login",
        json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert isinstance(body["access_token"], str)
    assert body["access_token"]


def test_login_rejects_wrong_password() -> None:
    response = client.post(
        "/admin/login",
        json={"email": TEST_ADMIN_EMAIL, "password": "wrong"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_credentials"


def test_login_rejects_wrong_email() -> None:
    response = client.post(
        "/admin/login",
        json={"email": "nope@example.com", "password": TEST_ADMIN_PASSWORD},
    )
    assert response.status_code == 401


def test_protected_route_rejects_missing_token() -> None:
    response = client.get("/admin/me")
    assert response.status_code == 401
    assert response.json()["code"] == "missing_credentials"


def test_protected_route_rejects_invalid_token() -> None:
    response = client.get("/admin/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_token"


def test_protected_route_accepts_valid_token() -> None:
    login = client.post(
        "/admin/login",
        json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
    )
    token = login.json()["access_token"]

    response = client.get("/admin/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json() == {"email": TEST_ADMIN_EMAIL}
