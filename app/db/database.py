"""SQLAlchemy database engine, session management, and health utilities."""

from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import PROJECT_ROOT, settings


class Base(DeclarativeBase):
    """Base declarative class for all ORM models."""


def _ensure_sqlite_directory(database_url: str) -> str:
    """Resolve relative SQLite paths under PROJECT_ROOT and ensure parent dir exists."""
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database)
        if not db_path.is_absolute():
            db_path = (PROJECT_ROOT / db_path).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_path.as_posix()}"
    return database_url


RESOLVED_DATABASE_URL = _ensure_sqlite_directory(settings.database_url)

connect_args = {"check_same_thread": False} if RESOLVED_DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    RESOLVED_DATABASE_URL,
    connect_args=connect_args,
    future=True,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
)


def _migrate_sqlite_columns(target_engine) -> None:
    """Safely add Phase 3 columns to existing SQLite tables without deleting records."""
    if target_engine.dialect.name != "sqlite":
        return

    phase3_lead_columns = {
        "is_demo": "BOOLEAN NOT NULL DEFAULT 0",
        "current_score": "INTEGER",
        "classification": "VARCHAR(16)",
        "previous_classification": "VARCHAR(16)",
        "score_confidence": "FLOAT",
        "confidence_category": "VARCHAR(16)",
        "score_breakdown_json": "TEXT",
        "scoring_reason": "TEXT",
        "recommended_action": "VARCHAR(255)",
        "scoring_version": "VARCHAR(32)",
        "hot_recall_priority": "BOOLEAN NOT NULL DEFAULT 0",
        "scored_at": "DATETIME",
    }

    with target_engine.begin() as conn:
        existing_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(leads)")).fetchall()
        }
        if not existing_cols:
            return
        for col_name, col_type in phase3_lead_columns.items():
            if col_name not in existing_cols:
                conn.execute(text(f"ALTER TABLE leads ADD COLUMN {col_name} {col_type}"))


def init_db() -> None:
    """Create database tables if they do not already exist and run safe column migrations."""
    from app.db import models  # noqa: F401 - ensures models are registered on Base.metadata

    Base.metadata.create_all(bind=engine)
    _migrate_sqlite_columns(engine)


def get_db() -> Generator[Session, None, None]:
    """Provide a transactional SQLAlchemy session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connection() -> dict[str, str | bool]:
    """Verify live database connectivity using a lightweight SELECT 1 query."""
    try:
        with engine.connect() as conn:
            result = conn.execute(text("SELECT 1")).scalar_one()
        return {
            "connected": result == 1,
            "dialect": engine.dialect.name,
            "database_url": RESOLVED_DATABASE_URL,
        }
    except Exception as exc:  # pragma: no cover - defensive runtime check
        return {
            "connected": False,
            "dialect": engine.dialect.name,
            "error": str(exc),
        }
