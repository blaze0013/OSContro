import json
import asyncio
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.errors import APIError
from app.main import app
from app.services.gemma import GemmaService


class FakeProviderError(Exception):
    """Simulates a google-genai or groq SDK error carrying an HTTP status code."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def _sample_context():
    return {
        "repository": {
            "owner": "pallets",
            "name": "flask",
            "url": "https://github.com/pallets/flask",
            "description": "Python micro web framework",
            "primary_language": "Python",
        },
        "tree": ["README.md", "src/flask/app.py"],
        "readme": "# Flask",
        "contributing": "",
        "manifests": {},
        "files": {"src/flask/app.py": "class Flask: pass"},
        "issues": [],
        "truncated": False,
    }


def _valid_payload_json():
    return json.dumps({
        "architecture": {
            "summary": "Flask web framework",
            "technologies": ["Python"],
            "structure": [{"path": "src/flask/app.py", "purpose": "Core app"}],
            "key_components": [{"name": "Flask", "path": "src/flask/app.py", "role": "WSGI app"}],
            "data_flow": "Request -> Flask -> Response",
        },
        "contributions": [
            {
                "title": "Document Flask init",
                "difficulty": "Beginner",
                "description": "Add docstring to Flask class",
                "file_paths": ["src/flask/app.py"],
                "paths_verified": True,
                "why_useful": "Helps onboarding",
                "why_beginner_friendly": "Docstring change",
                "evidence": [{"source": "src/flask/app.py", "detail": "class Flask lacks docstring"}],
            },
            {
                "title": "Add quickstart to README",
                "difficulty": "Beginner",
                "description": "Improve README examples",
                "file_paths": ["README.md"],
                "paths_verified": True,
                "why_useful": "Clearer setup",
                "why_beginner_friendly": "Markdown edit",
                "evidence": [{"source": "README.md", "detail": "Minimal README content"}],
            },
            {
                "title": "Add Flask unit test",
                "difficulty": "Easy",
                "description": "Test Flask instantiation",
                "file_paths": ["src/flask/app.py"],
                "paths_verified": True,
                "why_useful": "Prevents regressions",
                "why_beginner_friendly": "Isolated test",
                "evidence": [{"source": "src/flask/app.py", "detail": "Flask class defined here"}],
            },
        ],
        "screenshot_diagnosis": {"available": False},
        "pr_checklist": ["Fork repo", "Run pytest", "Open PR"],
        "warnings": [],
    })


@pytest.fixture(autouse=True)
def _clean_model_env(monkeypatch):
    monkeypatch.setenv("GENAI_AUTH", "api_key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "test-gemini-model")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("GROQ_MODEL", "test-groq-model")
    monkeypatch.setenv("FIXTURE_MODE", "false")


def test_missing_gemini_model_fails(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with pytest.raises(APIError) as exc_info:
        GemmaService()
    assert exc_info.value.status_code == 500
    assert "GEMINI_MODEL" in exc_info.value.message


@pytest.mark.asyncio
async def test_primary_success_does_not_call_groq():
    svc = GemmaService()
    with patch.object(svc, "_call_model", return_value=_valid_payload_json()) as mock_primary, \
         patch.object(svc, "_call_groq") as mock_groq:
        result = await svc.generate_analysis(_sample_context())

    assert result.meta.model == "test-gemini-model"
    assert len(result.contributions) == 3
    mock_primary.assert_called_once()
    mock_groq.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [
    FakeProviderError("Rate limit exceeded", 429),
    FakeProviderError("Internal server error", 503),
    asyncio.TimeoutError("Request timed out"),
])
async def test_fallback_to_groq_on_429_5xx_timeout(exc):
    svc = GemmaService()
    with patch.object(svc, "_call_model", side_effect=exc), \
         patch.object(svc, "_call_groq", return_value=_valid_payload_json()) as mock_groq:
        result = await svc.generate_analysis(_sample_context())

    assert result.meta.model == "test-groq-model"
    assert len(result.contributions) == 3
    mock_groq.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("exc,expected_status", [
    (FakeProviderError("Bad request argument", 400), 400),
    (FakeProviderError("API key not valid", 401), 401),
    (FakeProviderError("Permission denied", 403), 401),
    (FakeProviderError("Model not found", 404), 404),
])
async def test_no_fallback_on_400_auth_or_404(exc, expected_status):
    svc = GemmaService()
    with patch.object(svc, "_call_model", side_effect=exc), \
         patch.object(svc, "_call_groq") as mock_groq:
        with pytest.raises(APIError) as exc_info:
            await svc.generate_analysis(_sample_context())

    assert exc_info.value.status_code == expected_status
    mock_groq.assert_not_called()


@pytest.mark.asyncio
async def test_no_fallback_when_groq_api_key_unset(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    svc = GemmaService()
    with patch.object(svc, "_call_model", side_effect=FakeProviderError("Quota exceeded", 429)), \
         patch.object(svc, "_call_groq") as mock_groq:
        with pytest.raises(APIError) as exc_info:
            await svc.generate_analysis(_sample_context())

    assert exc_info.value.status_code == 429
    mock_groq.assert_not_called()


@pytest.mark.asyncio
async def test_bad_json_retry_on_primary():
    svc = GemmaService()
    with patch.object(svc, "_call_model", side_effect=["not valid json", _valid_payload_json()]) as mock_primary, \
         patch.object(svc, "_call_groq") as mock_groq:
        result = await svc.generate_analysis(_sample_context())

    assert result.meta.model == "test-gemini-model"
    assert mock_primary.call_count == 2
    mock_groq.assert_not_called()


@pytest.mark.asyncio
async def test_empty_primary_falls_back_to_groq_with_retry():
    svc = GemmaService()
    with patch.object(svc, "_call_model", side_effect=["", "still not json"]) as mock_primary, \
         patch.object(svc, "_call_groq", side_effect=["bad json", _valid_payload_json()]) as mock_groq:
        result = await svc.generate_analysis(_sample_context())

    assert result.meta.model == "test-groq-model"
    assert mock_primary.call_count == 2
    assert mock_groq.call_count == 2


@pytest.mark.asyncio
async def test_groq_fallback_drops_screenshot_when_image_unsupported():
    svc = GemmaService()
    with patch.object(svc, "_call_model", side_effect=FakeProviderError("Quota exceeded", 429)), \
         patch.object(
             svc,
             "_call_groq",
             side_effect=[
                 FakeProviderError("Model does not support image_url content", 400),
                 _valid_payload_json(),
             ],
         ) as mock_groq:
        result = await svc.generate_analysis(_sample_context(), image_bytes=b"pngbytes", mime_type="image/png")

    assert result.meta.model == "test-groq-model"
    assert result.screenshot_diagnosis.available is False
    assert any("screenshot" in w.lower() for w in result.warnings)
    assert mock_groq.call_count == 2


def test_health_model_does_not_call_live_model():
    client = TestClient(app)
    with patch("app.services.gemma.GemmaService") as mock_svc:
        resp = client.get("/api/health/model")

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["model"] == "test-gemini-model"
    mock_svc.assert_not_called()
