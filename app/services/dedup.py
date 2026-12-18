"""Cross-channel deduplication and webhook idempotency helpers."""

from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models import IncomingEvent, Lead, LeadIdentity
from app.schemas.lead import NormalizedLeadEvent
from app.services.normalization import normalize_email, normalize_phone


def find_existing_incoming_event(
    db: Session,
    source: str,
    external_event_id: str,
) -> Optional[IncomingEvent]:
    """Return existing IncomingEvent if (source, external_event_id) was already ingested."""
    stmt = select(IncomingEvent).where(
        IncomingEvent.source == source,
        IncomingEvent.external_event_id == external_event_id,
    )
    return db.scalars(stmt).first()


def find_existing_lead_by_identities(
    db: Session,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    instagram_user_id: Optional[str] = None,
    instagram_username: Optional[str] = None,
) -> Optional[Lead]:
    """Find an existing Lead using normalized contact or Instagram identifiers.

    Never merges leads based solely on similar names.
    """
    conditions = []
    norm_email = normalize_email(email)
    norm_phone = normalize_phone(phone)

    if norm_email:
        conditions.append(
            (LeadIdentity.identity_type == "email") & (LeadIdentity.identity_value == norm_email)
        )
    if norm_phone:
        conditions.append(
            (LeadIdentity.identity_type == "phone") & (LeadIdentity.identity_value == norm_phone)
        )
    if instagram_user_id:
        conditions.append(
            (LeadIdentity.identity_type == "instagram_user_id")
            & (LeadIdentity.identity_value == instagram_user_id.strip())
        )
    if instagram_username:
        conditions.append(
            (LeadIdentity.identity_type == "instagram_username")
            & (LeadIdentity.identity_value == instagram_username.strip().lstrip("@").lower())
        )

    if not conditions:
        return None

    stmt = (
        select(Lead)
        .join(LeadIdentity, LeadIdentity.lead_id == Lead.id)
        .where(or_(*conditions))
        .distinct().limit(2)
    )
    matches = db.scalars(stmt).all()
    if len(matches) > 1:
        raise IdentityConflict("Conflicting contact identifiers require manual review")
    return matches[0] if matches else None


class IdentityConflict(ValueError):
    pass


def register_lead_identities(
    db: Session,
    lead_id: int,
    source: str,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    instagram_user_id: Optional[str] = None,
    instagram_username: Optional[str] = None,
) -> list[str]:
    """Persist new normalized identity keys for a lead without violating uniqueness."""
    candidates: list[tuple[str, str]] = []
    norm_email = normalize_email(email)
    norm_phone = normalize_phone(phone)

    if norm_email:
        candidates.append(("email", norm_email))
    if norm_phone:
        candidates.append(("phone", norm_phone))
    if instagram_user_id and instagram_user_id.strip():
        candidates.append(("instagram_user_id", instagram_user_id.strip()))
    if instagram_username and instagram_username.strip():
        candidates.append(("instagram_username", instagram_username.strip().lstrip("@").lower()))

    added: list[str] = []
    for id_type, id_val in candidates:
        existing = db.scalars(
            select(LeadIdentity).where(
                LeadIdentity.identity_type == id_type,
                LeadIdentity.identity_value == id_val,
            )
        ).first()
        if existing is None:
            db.add(
                LeadIdentity(
                    lead_id=lead_id,
                    identity_type=id_type,
                    identity_value=id_val,
                    source=source,
                )
            )
            added.append(f"{id_type}:{id_val}")
    return added


def resolve_lead_for_event(
    db: Session,
    event: NormalizedLeadEvent,
) -> tuple[Optional[Lead], bool]:
    """Lookup existing lead by safe non-name identifiers. Returns (lead, is_duplicate_merge)."""
    lead = find_existing_lead_by_identities(
        db=db,
        email=event.email,
        phone=event.phone,
        instagram_user_id=event.instagram_user_id,
        instagram_username=event.instagram_username,
    )
    return lead, lead is not None
