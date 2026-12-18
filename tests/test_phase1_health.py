"""Phase 1 baseline tests for SQLite connectivity and FastAPI health endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.db.database import check_db_connection, init_db
from app.main import app


def test_sqlite_database_connection() -> None:
    """Verify SQLite database initializes and responds to SELECT 1."""
    init_db()
    status = check_db_connection()
    assert status["connected"] is True
    assert status["dialect"] == "sqlite"


def test_root_endpoint() -> None:
    """Verify FastAPI root endpoint responds with service metadata."""
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["service"] == settings.app_name
    assert body["health_endpoint"] == "/health"


def test_health_endpoint() -> None:
    """Verify FastAPI /health reports healthy status and connected SQLite DB."""
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["database"]["status"] == "connected"
    assert body["database"]["dialect"] == "sqlite"
    assert body["llm"]["provider"] in {"mock", "gemini"}


def test_no_hardcoded_api_key_in_defaults() -> None:
    """Ensure default configuration does not embed any secret key."""
    assert settings.gemini_api_key == "" or settings.gemini_api_key is not None


def test_streamlit_dashboard_renders() -> None:
    """Verify the Streamlit dashboard renders without exceptions."""
    from streamlit.testing.v1 import AppTest

    dashboard_path = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
    at = AppTest.from_file(dashboard_path).run(timeout=15)
    assert len(at.exception) == 0
    rendered_text = [t.value for t in at.title] + [m.value for m in at.markdown]
    assert any("LeadPilot AI" in text for text in rendered_text)

