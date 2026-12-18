"""Independent local incident journal. Replay from the synthetic source using its event ID."""
import hashlib
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from app.utils.pii import mask_pii_text


def quarantine(db, event, reason):
    database = db.get_bind().url.database
    if not database or database == ":memory:":
        return
    key = hashlib.sha256(f"{event.source}:{event.external_event_id}".encode()).hexdigest()
    path = Path(database).with_suffix(".recovery.sqlite")
    with sqlite3.connect(path) as journal:
        journal.execute("""CREATE TABLE IF NOT EXISTS incidents (
            fingerprint TEXT PRIMARY KEY, source TEXT, event_id TEXT,
            reason TEXT, recorded_at TEXT, state TEXT DEFAULT 'review')""")
        journal.execute("INSERT OR IGNORE INTO incidents VALUES (?,?,?,?,?, 'review')",
                        (key, event.source, mask_pii_text(event.external_event_id),
                         reason, datetime.now(timezone.utc).isoformat()))
