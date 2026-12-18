"""FastAPI application entrypoint for LeadPilot AI."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, status
from fastapi.responses import JSONResponse

from app.api.routes import router as api_router
from app.config import settings
from app.db.database import SessionLocal, check_db_connection, init_db
from app.db.models import SystemMetadata
from app.services.booking_service import ensure_default_availability
from app.services.followup_service import recover_pending_scheduled_actions


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize SQLite schema, calendar defaults, and recover overdue jobs on startup."""
    init_db()
    with SessionLocal() as db:
        marker = db.get(SystemMetadata, "phase")
        if marker is None:
            db.add(SystemMetadata(key="phase", value="phase4_action_automation"))
        else:
            marker.value = "phase4_action_automation"
        db.commit()
        ensure_default_availability(db)
        recover_pending_scheduled_actions(db)
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Agentic AI Lead Automation System (Capture -> Qualify -> Store -> Score -> Route -> Act).",
    lifespan=lifespan,
)
app.include_router(api_router)


@app.get("/", tags=["System"])
def root() -> dict[str, str]:
    """Return basic service info and links to health and API docs."""
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "health_endpoint": "/health",
        "docs_endpoint": "/docs",
    }


@app.get("/health", tags=["System"])
def health_check() -> JSONResponse:
    """Check API readiness and live SQLite database connectivity."""
    db_status = check_db_connection()
    is_healthy = bool(db_status.get("connected"))
    payload = {
        "status": "healthy" if is_healthy else "degraded",
        "app_name": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
        "database": {
            "status": "connected" if is_healthy else "disconnected",
            "dialect": db_status.get("dialect"),
        },
        "llm": {
            "provider": settings.llm_provider,
            "is_mock": settings.llm_provider.lower() == "mock",
            "model": settings.gemini_model,
            "prompt_version": settings.prompt_version,
            "api_key_configured": bool(settings.gemini_api_key),
        },
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    code = status.HTTP_200_OK if is_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=payload)

from sqlalchemy.exc import OperationalError
from app.services.dedup import IdentityConflict


@app.exception_handler(IdentityConflict)
async def identity_conflict(request, exc):
    return JSONResponse({"detail": "Identity conflict. Review the source before retrying."}, status_code=409)


@app.exception_handler(OperationalError)
async def unavailable(request, exc):
    return JSONResponse({"detail": "Storage unavailable. Retry with the same event ID."}, status_code=503)

from fastapi.responses import FileResponse
from app.config import PROJECT_ROOT


@app.get("/walkthrough", include_in_schema=False)
def walkthrough():
    return FileResponse(PROJECT_ROOT / "dashboard" / "walkthrough.html")
