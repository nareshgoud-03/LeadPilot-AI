"""Centralized code-enforced status transition service with StatusHistory & ActivityLog."""

from typing import Optional

from sqlalchemy.orm import Session

from app.db.models import ActivityLog, Lead, StatusHistory
from app.services.state_machine import LeadStatus, transition_lead_status
from app.utils.pii import mask_pii_text


def change_lead_status(
    db: Session,
    lead: Lead,
    next_status: LeadStatus,
    reason: str,
    actor: str = "system",
    action_name: str = "STATUS_TRANSITION",
) -> str:
    """Validate status transition in code, update lead, and record StatusHistory + ActivityLog."""
    previous = lead.status
    target = transition_lead_status(previous, next_status)
    lead.status = target

    db.add(
        StatusHistory(
            lead_id=lead.id,
            previous_status=previous,
            new_status=target,
            reason=mask_pii_text(reason),
            actor=actor,
        )
    )
    db.add(
        ActivityLog(
            lead_id=lead.id,
            actor=actor,
            action=action_name,
            from_status=previous,
            to_status=target,
            details_masked=mask_pii_text(reason),
        )
    )
    return target


def log_lead_activity(
    db: Session,
    lead_id: int,
    actor: str,
    action: str,
    details: str,
    from_status: Optional[str] = None,
    to_status: Optional[str] = None,
) -> None:
    """Record a masked operational activity log entry."""
    db.add(
        ActivityLog(
            lead_id=lead_id,
            actor=actor,
            action=action,
            from_status=from_status,
            to_status=to_status,
            details_masked=mask_pii_text(details),
        )
    )
