from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

import satory.main as main


def test_liveness_endpoint() -> None:
    client = TestClient(main.app)
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(main, "check_database", lambda: None)
    client = TestClient(main.app)
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}


def test_readiness_returns_503_when_database_is_unavailable(monkeypatch) -> None:
    def fail_database_check() -> None:
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(main, "check_database", fail_database_check)
    client = TestClient(main.app)
    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}



def test_authenticated_me_endpoint_rejects_missing_token() -> None:
    client = TestClient(main.app)
    response = client.get("/api/v1/me")

    assert response.status_code == 401


def test_authenticated_me_endpoint_fails_closed_without_oidc(monkeypatch) -> None:
    import satory.auth as auth

    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: SimpleNamespace(
            oidc_issuer=None,
            oidc_audience=None,
            oidc_jwks_url=None,
        ),
    )
    client = TestClient(main.app)
    response = client.get(
        "/api/v1/me",
        headers={"Authorization": "Bearer unverified-token"},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "OIDC authentication is not configured"}
