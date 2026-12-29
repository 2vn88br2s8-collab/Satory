from fastapi.testclient import TestClient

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
