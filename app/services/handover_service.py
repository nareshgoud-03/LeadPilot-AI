"""Human Handover & Review Ticket management service."""

import json
import uuid
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.db.models import (
    AuditLog,
    ConversationMessage,
    HumanReviewTicket,
    InternalNote,
    Lead,
)
from app.services.followup_service import cancel_pending_followups
from app.services.guardrails import GuardrailReport, evaluate_guardrails
from app.services.state_machine import LeadStatus
from app.services.status_service import change_lead_status, log_lead_activity
from app.utils.pii import mask_pii_text


class TicketValidationError(ValueError):
    """Raised when a human review action violates validation or safety rules."""


def determine_ticket_priority(
    guardrails: GuardrailReport,
    error_queued: bool = False,
) -> str:
    """Assign ticket priority: Critical (legal/urgent), High (complaint/security/human), Medium (low-conf)."""
    if guardrails.sensitive_case_detected and guardrails.sensitive_reason:
        if "legal_threat" in guardrails.sensitive_reason or "abusive_language" in guardrails.sensitive_reason:
            return "Critical"
        return "High"
    if guardrails.prompt_injection_detected or error_queued:
        return "High"
    return "Medium"


def _build_conversation_summary(db: Session, lead: Lead) -> str:
    msgs = (
        db.query(ConversationMessage)
        .filter(ConversationMessage.lead_id == lead.id)
        .order_by(ConversationMessage.id.asc())
        .all()
    )
    if not msgs:
        return "No messages recorded."
    lines = [f"[{m.sender_role}] {mask_pii_text(m.message_text[:200])}" for m in msgs[-5:]]
    return " | ".join(lines)


def create_human_review_ticket(
    db: Session,
    lead: Lead,
    escalation_reason: str,
    suggested_next_action: str,
    idempotency_key: str,
    priority: Optional[str] = None,
    guardrails: Optional[GuardrailReport] = None,
    error_queued: bool = False,
    keep_qualifying: bool = False,
) -> HumanReviewTicket:
    """Create an idempotent HumanReviewTicket and cancel any scheduled follow-ups."""
    existing = (
        db.query(HumanReviewTicket)
        .filter(HumanReviewTicket.idempotency_key == idempotency_key)
        .first()
    )
    if existing is not None:
        return existing

    # Check if there is already an active (non-closed/resolved) ticket for this lead
    open_ticket = (
        db.query(HumanReviewTicket)
        .filter(
            HumanReviewTicket.lead_id == lead.id,
            HumanReviewTicket.status.in_(["Open", "Assigned", "In Progress"]),
        )
        .first()
    )
    if open_ticket is not None:
        return open_ticket

    active_guardrails = guardrails or evaluate_guardrails(_build_conversation_summary(db, lead))
    resolved_priority = priority or determine_ticket_priority(active_guardrails, error_queued=error_queued)

    extracted: dict[str, Any] = {}
    if lead.qualifications:
        q = lead.qualifications[-1]
        extracted = {
            "customer_name": q.customer_name,
            "service_requirement": q.service_requirement,
            "budget_amount": q.budget_amount,
            "budget_currency": q.budget_currency,
            "timeline": q.timeline,
            "decision_maker_status": q.decision_maker_status,
            "purchase_intent": q.purchase_intent,
            "language": q.language,
            "missing_information": json.loads(q.missing_information_json or "[]"),
        }

    ticket = HumanReviewTicket(
        ticket_code=f"TKT-{uuid.uuid4().hex[:8].upper()}",
        lead_id=lead.id,
        customer_name=lead.full_name or "Unknown Lead",
        priority=resolved_priority,
        escalation_reason=mask_pii_text(escalation_reason),
        conversation_summary=_build_conversation_summary(db, lead),
        extracted_info_json=json.dumps(extracted, ensure_ascii=False),
        lead_score=lead.current_score,
        confidence=lead.score_confidence if lead.score_confidence is not None else lead.latest_confidence,
        assigned_reviewer=None,
        status="Open",
        suggested_next_action=suggested_next_action,
        idempotency_key=idempotency_key,
    )
    db.add(ticket)
    db.flush()

    cancel_pending_followups(db, lead.id, f"Escalated to human review ({ticket.ticket_code})")

    lead.needs_human_review = True
    lead.human_review_resolved = False
    lead.human_review_reason = mask_pii_text(escalation_reason)
    lead.owner = "human-review"

    if not keep_qualifying and lead.status not in {LeadStatus.OPTED_OUT.value, LeadStatus.HANDED_OVER.value, LeadStatus.ERROR.value, LeadStatus.PROCESSING_ERROR.value}:
        change_lead_status(
            db,
            lead,
            LeadStatus.HANDED_OVER,
            f"Created {resolved_priority} priority ticket {ticket.ticket_code}: {escalation_reason}",
            actor="handover_service",
            action_name="HUMAN_TICKET_CREATED",
        )
    else:
        log_lead_activity(
            db,
            lead.id,
            "handover_service",
            "HUMAN_TICKET_CREATED",
            f"Created {resolved_priority} priority ticket {ticket.ticket_code}: {escalation_reason}",
        )
    return ticket


def assign_review_ticket(
    db: Session,
    ticket_id: int,
    reviewer_name: str,
    accept_handover: bool = True,
    internal_note: Optional[str] = None,
) -> HumanReviewTicket:
    """Assign a reviewer to a ticket and optionally accept handover into In Progress."""
    ticket = db.get(HumanReviewTicket, ticket_id)
    if ticket is None:
        raise LookupError(f"Review ticket #{ticket_id} not found.")
    if ticket.status in {"Resolved", "Closed"}:
        raise TicketValidationError(f"Cannot assign ticket #{ticket_id} because it is {ticket.status}.")

    ticket.assigned_reviewer = reviewer_name
    ticket.status = "In Progress" if accept_handover else "Assigned"

    lead = db.get(Lead, ticket.lead_id)
    if lead is not None:
        lead.owner = reviewer_name
        log_lead_activity(
            db,
            lead.id,
            reviewer_name,
            "TICKET_ASSIGNED",
            f"Ticket {ticket.ticket_code} assigned to {reviewer_name} (status={ticket.status}).",
        )

    if internal_note:
        db.add(
            InternalNote(
                ticket_id=ticket.id,
                lead_id=ticket.lead_id,
                author=reviewer_name,
                note_text=mask_pii_text(internal_note),
            )
        )
    db.commit()
    db.refresh(ticket)
    return ticket


def resolve_review_ticket(
    db: Session,
    ticket_id: int,
    reviewer_name: str,
    resolution_notes: str,
    new_status: str = "Resolved",
    internal_note: Optional[str] = None,
    override_classification: Optional[str] = None,
    override_reason: Optional[str] = None,
    corrected_budget_amount: Optional[float] = None,
    corrected_timeline: Optional[str] = None,
    corrected_service_requirement: Optional[str] = None,
    resume_automation: bool = False,
) -> dict[str, Any]:
    """Resolve/close a review ticket, record overrides in audit history, and safely resume if allowed."""
    ticket = db.get(HumanReviewTicket, ticket_id)
    if ticket is None:
        raise LookupError(f"Review ticket #{ticket_id} not found.")

    lead = db.get(Lead, ticket.lead_id)
    if lead is None:
        raise LookupError(f"Lead #{ticket.lead_id} not found.")

    if override_classification and not override_reason:
        raise TicketValidationError("override_reason is mandatory when overriding lead classification.")

    if resume_automation and (lead.opted_out or lead.status == LeadStatus.OPTED_OUT.value):
        raise TicketValidationError("Cannot automatically resume communication for an opted-out customer.")

    if internal_note:
        db.add(
            InternalNote(
                ticket_id=ticket.id,
                lead_id=lead.id,
                author=reviewer_name,
                note_text=mask_pii_text(internal_note),
            )
        )

    # Apply manual corrections to extracted info
    if corrected_service_requirement:
        lead.latest_service_requirement = corrected_service_requirement
    if lead.qualifications:
        latest_q = lead.qualifications[-1]
        if corrected_budget_amount is not None:
            latest_q.budget_amount = corrected_budget_amount
            latest_q.budget_currency = latest_q.budget_currency or "INR"
        if corrected_timeline:
            latest_q.timeline = corrected_timeline
        if corrected_service_requirement:
            latest_q.service_requirement = corrected_service_requirement

    # Apply manual classification override with mandatory AuditLog
    if override_classification:
        prev_cls = lead.classification
        lead.previous_classification = prev_cls
        lead.classification = override_classification
        ticket.override_classification = override_classification
        ticket.override_reason = override_reason
        db.add(
            AuditLog(
                lead_id=lead.id,
                event_id=None,
                input_masked=f"Ticket {ticket.ticket_code} manual override by {reviewer_name}",
                model_output=json.dumps(
                    {
                        "previous_classification": prev_cls,
                        "new_classification": override_classification,
                        "reason": override_reason,
                    }
                ),
                decision=f"MANUAL_OVERRIDE_{override_classification.upper()}",
                action_taken="HUMAN_CLASSIFICATION_OVERRIDE",
                model_name="human-reviewer",
                provider_name="human",
                is_mock=False,
                prompt_version="manual",
            )
        )

    ticket.assigned_reviewer = ticket.assigned_reviewer or reviewer_name
    ticket.resolution_notes = mask_pii_text(resolution_notes)
    ticket.status = new_status
    lead.owner = reviewer_name

    if new_status in {"Resolved", "Closed"}:
        lead.needs_human_review = False
        lead.human_review_resolved = True

    if resume_automation and not lead.opted_out:
        if lead.status in {LeadStatus.HANDED_OVER.value, LeadStatus.ERROR.value, LeadStatus.PROCESSING_ERROR.value}:
            change_lead_status(
                db,
                lead,
                LeadStatus.SCORED,
                f"Automation resumed after ticket {ticket.ticket_code} resolved by {reviewer_name}.",
                actor=reviewer_name,
                action_name="AUTOMATION_RESUMED",
            )
    elif new_status == "Closed" and lead.status == LeadStatus.HANDED_OVER.value:
        change_lead_status(
            db,
            lead,
            LeadStatus.CLOSED,
            f"Ticket {ticket.ticket_code} closed by {reviewer_name}: {resolution_notes}",
            actor=reviewer_name,
            action_name="TICKET_CLOSED",
        )
    else:
        log_lead_activity(
            db,
            lead.id,
            reviewer_name,
            "TICKET_UPDATED",
            f"Ticket {ticket.ticket_code} -> {new_status}. Notes: {resolution_notes}",
        )

    db.commit()
    db.refresh(ticket)
    return {
        "ticket_id": ticket.id,
        "ticket_code": ticket.ticket_code,
        "ticket_status": ticket.status,
        "lead_id": lead.id,
        "lead_status": lead.status,
        "classification": lead.classification,
        "override_classification": ticket.override_classification,
        "needs_human_review": lead.needs_human_review,
    }
