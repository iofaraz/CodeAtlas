import pytest
from starlette.testclient import TestClient

from backend.app.main import app, configured_cors_origins


def test_default_frontend_origin_is_allowed_and_untrusted_origin_is_not():
    client = TestClient(app)
    allowed = client.get("/health", headers={"Origin": "http://localhost:3000"})
    denied = client.get("/health", headers={"Origin": "https://untrusted.example"})

    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-origin" not in denied.headers


def test_preflight_allows_search_and_document_submission_methods():
    response = TestClient(app).options(
        "/api/search",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "accept",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    submit_preflight = TestClient(app).options(
        "/api/documents",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert submit_preflight.status_code == 200
    assert submit_preflight.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "POST" in submit_preflight.headers["access-control-allow-methods"]


def test_cors_origins_are_configurable_without_a_wildcard(monkeypatch):
    monkeypatch.setenv("CODEATLAS_CORS_ORIGINS", "https://ui.example, https://admin.example/")

    assert configured_cors_origins() == ["https://ui.example", "https://admin.example"]
    monkeypatch.setenv("CODEATLAS_CORS_ORIGINS", "")
    assert configured_cors_origins() == []
    monkeypatch.setenv("CODEATLAS_CORS_ORIGINS", "*")
    with pytest.raises(ValueError, match="explicit origins"):
        configured_cors_origins()
