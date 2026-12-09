import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.fixture
def mock_verify_firebase_token():
    with patch("google.oauth2.id_token.verify_firebase_token") as mock_verify:
        yield mock_verify


def test_health_auth_required_field(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["auth_required"] is True


def test_auth_required_missing_token():
    resp = client.post("/api/analyze", data={"repository_url": "https://github.com/a/b"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_auth_required_malformed_header():
    resp = client.post(
        "/api/analyze",
        data={"repository_url": "https://github.com/a/b"},
        headers={"Authorization": "Token 123"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_auth_required_missing_firebase_project_id(monkeypatch):
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    resp = client.post(
        "/api/analyze",
        data={"repository_url": "https://github.com/a/b"},
        headers={"Authorization": "Bearer sometoken"},
    )
    assert resp.status_code == 500
    assert resp.json()["error"]["code"] == "INTERNAL"


def test_auth_required_invalid_token(monkeypatch, mock_verify_firebase_token):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "test-project")
    mock_verify_firebase_token.side_effect = Exception("Invalid token")
    resp = client.post(
        "/api/analyze",
        data={"repository_url": "https://github.com/a/b"},
        headers={"Authorization": "Bearer badtoken"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_auth_required_valid_token(monkeypatch, mock_verify_firebase_token):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "test-project")
    monkeypatch.setenv("FIXTURE_MODE", "true")
    mock_verify_firebase_token.return_value = {
        "user_id": "test_uid",
        "name": "Test User",
        "email": "test@example.com",
        "picture": "http://example.com/pic.jpg",
        "firebase": {"sign_in_provider": "google.com"},
    }

    resp = client.post(
        "/api/analyze",
        data={"repository_url": "https://github.com/a/b"},
        headers={"Authorization": "Bearer validtoken"},
    )
    assert resp.status_code == 200
    mock_verify_firebase_token.assert_called_once()


def test_auth_still_required_when_env_false(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    monkeypatch.setenv("FIXTURE_MODE", "true")
    resp = client.post("/api/analyze", data={"repository_url": "https://github.com/a/b"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_me_endpoint_unauthenticated():
    resp = client.get("/api/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_me_endpoint_authenticated(monkeypatch, mock_verify_firebase_token):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "test-project")
    mock_verify_firebase_token.return_value = {
        "user_id": "test_uid",
        "name": "Test User",
        "email": "test@example.com",
        "picture": "http://example.com/pic.jpg",
        "firebase": {"sign_in_provider": "google.com"},
    }
    resp = client.get("/api/me", headers={"Authorization": "Bearer validtoken"})
    assert resp.status_code == 200
    assert resp.json()["uid"] == "test_uid"
    assert resp.json()["provider"] == "google.com"
