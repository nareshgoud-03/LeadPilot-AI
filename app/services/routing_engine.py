"""Centralized Phase 4 Automated Routing Engine with strict priority ordering."""

import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.db.models import (
    ActionExecutionHistory,
    CommunicationPreference,
    ErrorQueue,
    Lead,
    utc_now,
)
from app.schemas.actions import RoutingDecisionOut
from app.services.booking_service import initiate_consultation_booking
from app.services.communication_service import get_or_create_preference
from app.services.followup_service import (
    cancel_pending_followups,
    schedule_and_execute_warm_followups,
)
from app.services.guardrails import GuardrailReport, evaluate_guardrails
from app.services.handover_service import create_human_review_ticket
from app.services.state_machine import LeadStatus
from app.services.status_service import change_lead_status, log_lead_activity


def _record_routing_execution(
    db: Session,
    lead_id: int,
    action_type: str,
    priority_rank: int,
    explanation: str,
    outcome: str,
    details: dict[str, Any],
    idempotency_key: str,
) -> ActionExecutionHistory:
    row = ActionExecutionHistory(
        lead_id=lead_id,
        action_type=action_type,
        priority_rank=priority_rank,
        explanation=explanation,
        outcome=outcome,
        details_json=json.dumps(details, ensure_ascii=False),
        idempotency_key=idempotency_key,
    )
    db.add(row)
    db.flush()
    return row


def execute_routing_for_lead(
    db: Session,
    lead: Lead,
    trigger_key: str,
    guardrails: Optional[GuardrailReport] = None,
    raw_text: str = "",
    clarification_sent: bool = False,
    simulate_delivery_failure: bool = False,
    preserve_incomplete_status: bool = False,
) -> RoutingDecisionOut:
    """Execute centralized routing in strict priority order (1 -> 6) after scoring.

    Priority order:
    1. Opt-out and communication restrictions
    2. Sensitive cases and human assistance requests
    3. Security and prompt injection flags
    4. Low confidence and unresolved errors
    5. Qualification clarification when appropriate
    6. Normal Hot, Warm, and Cold routing
    """
    existing_exec = (
        db.query(ActionExecutionHistory)
        .filter(ActionExecutionHistory.idempotency_key == trigger_key)
        .first()
    )
    if existing_exec is not None:
        details = json.loads(existing_exec.details_json or "{}")
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=existing_exec.action_type,
            priority_rank=existing_exec.priority_rank,
            lead_status=lead.status,
            explanation=existing_exec.explanation,
            outcome=existing_exec.outcome,
            is_simulated=True,
            ticket_code=details.get("ticket_code"),
            followup_id=details.get("followup_id"),
            message_uid=details.get("message_uid"),
            booking_slots_offered=details.get("booking_slots_offered", []),
            routed_at=existing_exec.created_at,
        )

    active_guardrails = guardrails or evaluate_guardrails(raw_text)
    pref = get_or_create_preference(db, lead)

    # Priority 1: Opt-out and communication restrictions
    if lead.opted_out or active_guardrails.opted_out or pref.opted_out or not pref.consent_granted:
        lead.opted_out = True
        if lead.opted_out_at is None:
            lead.opted_out_at = utc_now()
        pref.opted_out = True
        pref.consent_granted = False
        cancel_pending_followups(db, lead.id, "Customer opted out")
        if lead.status != LeadStatus.OPTED_OUT.value:
            change_lead_status(
                db,
                lead,
                LeadStatus.OPTED_OUT,
                "Priority 1 Routing: Customer opted out; all automated communication stopped.",
                actor="routing_engine",
                action_name="ROUTE_OPT_OUT",
            )
        explanation = "Priority 1 (Opt-Out): Customer opted out or withdrew consent. All automated messages and follow-ups cancelled."
        rec = _record_routing_execution(
            db, lead.id, "STOP_ALL_COMMUNICATION", 1, explanation, "BLOCKED", {}, trigger_key
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=1,
            lead_status=lead.status,
            explanation=explanation,
            outcome="BLOCKED",
            routed_at=rec.created_at,
        )

    # Priority 2: Sensitive cases and human assistance requests
    if lead.sensitive_case_detected or active_guardrails.sensitive_case_detected:
        reason = active_guardrails.sensitive_reason or lead.human_review_reason or "Sensitive complaint or human assistance request"
        ticket = create_human_review_ticket(
            db=db,
            lead=lead,
            escalation_reason=reason,
            suggested_next_action="Immediate human specialist response",
            idempotency_key=f"{trigger_key}:ticket_sensitive",
            guardrails=active_guardrails,
        )
        explanation = f"Priority 2 (Sensitive / Human Request): Immediately escalated to human review ticket {ticket.ticket_code} ({ticket.priority}). Reason: {reason}."
        rec = _record_routing_execution(
            db,
            lead.id,
            "ESCALATE_SENSITIVE_HUMAN_REVIEW",
            2,
            explanation,
            "EXECUTED",
            {"ticket_code": ticket.ticket_code, "priority": ticket.priority},
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=2,
            lead_status=lead.status,
            explanation=explanation,
            outcome="EXECUTED",
            ticket_code=ticket.ticket_code,
            routed_at=rec.created_at,
        )

    # Priority 3: Security and prompt injection flags
    if lead.prompt_injection_detected or active_guardrails.prompt_injection_detected:
        reason = f"Prompt injection attempt ({', '.join(active_guardrails.injection_matches) or 'detected'})"
        ticket = create_human_review_ticket(
            db=db,
            lead=lead,
            escalation_reason=reason,
            suggested_next_action="Security review; block unauthorized scoring/booking actions",
            idempotency_key=f"{trigger_key}:ticket_security",
            priority="High",
            guardrails=active_guardrails,
        )
        explanation = f"Priority 3 (Security / Prompt Injection): Blocked unauthorized actions and created High-priority ticket {ticket.ticket_code}."
        rec = _record_routing_execution(
            db,
            lead.id,
            "SECURITY_HUMAN_REVIEW",
            3,
            explanation,
            "EXECUTED",
            {"ticket_code": ticket.ticket_code, "priority": ticket.priority},
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=3,
            lead_status=lead.status,
            explanation=explanation,
            outcome="EXECUTED",
            ticket_code=ticket.ticket_code,
            routed_at=rec.created_at,
        )

    if preserve_incomplete_status and lead.status == LeadStatus.INCOMPLETE.value:
        explanation = (
            f"Priority 6 (Incomplete Lead Parked): Unresponsive lead scored conservatively as "
            f"{lead.classification} ({lead.current_score}/100) and preserved as INCOMPLETE."
        )
        rec = _record_routing_execution(
            db,
            lead.id,
            "PARK_INCOMPLETE_LEAD",
            6,
            explanation,
            "EXECUTED",
            {},
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=6,
            lead_status=lead.status,
            explanation=explanation,
            outcome="EXECUTED",
            routed_at=rec.created_at,
        )

    # Priority 4: Low confidence, contradictions, and unresolved errors
    # Exception: if the customer has a known service requirement and just received initial
    # clarification questions (e.g. "I need a website."), allow Priority 5 clarification first.
    unresolved_error = (
        db.query(ErrorQueue)
        .filter(ErrorQueue.lead_id == lead.id, ErrorQueue.resolved.is_(False))
        .first()
        is not None
    )
    low_conf = lead.confidence_category == "Low" or (
        lead.score_confidence is not None and lead.score_confidence < 0.65
    )
    awaiting_initial_clarification = (
        clarification_sent
        and lead.status in {LeadStatus.QUALIFYING.value, LeadStatus.AWAITING_INFORMATION.value}
        and bool(lead.latest_service_requirement)
        and (lead.classification or "Cold") == "Cold"
        and not active_guardrails.spam_detected
        and not active_guardrails.contradiction_detected
        and not unresolved_error
    )
    if (
        (unresolved_error or low_conf or active_guardrails.contradiction_detected)
        and not lead.human_review_resolved
    ):
        reason = (
            lead.human_review_reason
            or active_guardrails.contradiction_reason
            or ("Unresolved AI processing error" if unresolved_error else f"Low confidence ({lead.score_confidence})")
        )
        ticket = create_human_review_ticket(
            db=db,
            lead=lead,
            escalation_reason=reason,
            suggested_next_action="Verify extracted fields and approve or override classification",
            idempotency_key=f"{trigger_key}:ticket_review",
            priority="High" if unresolved_error else "Medium",
            guardrails=active_guardrails,
            error_queued=unresolved_error,
            keep_qualifying=awaiting_initial_clarification,
        )
        explanation = f"Priority 4 (Low Confidence / Error / Contradiction): Routed to human review ticket {ticket.ticket_code} ({ticket.priority})."
        rec = _record_routing_execution(
            db,
            lead.id,
            "CREATE_HUMAN_REVIEW_TICKET",
            4,
            explanation,
            "EXECUTED",
            {"ticket_code": ticket.ticket_code, "priority": ticket.priority},
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=4,
            lead_status=lead.status,
            explanation=explanation,
            outcome="EXECUTED",
            ticket_code=ticket.ticket_code,
            routed_at=rec.created_at,
        )

    # Priority 5: Qualification clarification when appropriate (for incomplete Cold/early enquiries)
    if awaiting_initial_clarification:
        explanation = (
            "Priority 5 (Qualification Clarification): Clarification questions sent to customer; "
            "awaiting reply before commercial booking or parking."
        )
        rec = _record_routing_execution(
            db,
            lead.id,
            "AWAITING_CLARIFICATION",
            5,
            explanation,
            "EXECUTED",
            {},
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=5,
            lead_status=lead.status,
            explanation=explanation,
            outcome="EXECUTED",
            routed_at=rec.created_at,
        )

    # Priority 6: Normal Hot, Warm, and Cold routing
    # Transition through SCORED cleanly when coming from QUALIFIED / INCOMPLETE / QUALIFYING
    if lead.status in {LeadStatus.QUALIFIED.value, LeadStatus.INCOMPLETE.value, LeadStatus.QUALIFYING.value}:
        change_lead_status(
            db,
            lead,
            LeadStatus.SCORED,
            f"Lead scored {lead.current_score}/100 ({lead.classification}); executing Priority 6 routing.",
            actor="routing_engine",
            action_name="ROUTING_EVALUATED",
        )

    classification = lead.classification or "Cold"

    if classification == "Hot":
        booking_res = initiate_consultation_booking(
            db=db,
            lead=lead,
            trigger_key=trigger_key,
            simulate_failure=simulate_delivery_failure,
        )
        explanation = (
            f"Priority 6 (Hot Lead): Score {lead.current_score}/100 qualifies for automated consultation booking. "
            f"Simulated invitation status={booking_res['status']}."
        )
        rec = _record_routing_execution(
            db,
            lead.id,
            "INITIATE_CONSULTATION_BOOKING",
            6,
            explanation,
            "FAILED" if booking_res["status"] == "failed" else "EXECUTED",
            {
                "message_uid": booking_res.get("message_uid"),
                "booking_slots_offered": booking_res.get("slots_offered", []),
            },
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=6,
            lead_status=lead.status,
            explanation=explanation,
            outcome=rec.outcome,
            message_uid=booking_res.get("message_uid"),
            booking_slots_offered=booking_res.get("slots_offered", []),
            routed_at=rec.created_at,
        )

    if classification == "Warm":
        fu_res = schedule_and_execute_warm_followups(
            db=db,
            lead=lead,
            trigger_key=trigger_key,
            simulate_failure=simulate_delivery_failure,
        )
        explanation = (
            f"Priority 6 (Warm Lead): Score {lead.current_score}/100 triggers personalized follow-up template "
            f"and 24h/72h cadence (status={fu_res['status']})."
        )
        rec = _record_routing_execution(
            db,
            lead.id,
            "SEND_WARM_FOLLOWUP",
            6,
            explanation,
            "FAILED" if fu_res["status"] == "failed" else "EXECUTED",
            {
                "followup_id": fu_res.get("followup_id"),
                "message_uid": fu_res.get("message_uid"),
            },
            trigger_key,
        )
        db.commit()
        return RoutingDecisionOut(
            lead_id=lead.id,
            action_type=rec.action_type,
            priority_rank=6,
            lead_status=lead.status,
            explanation=explanation,
            outcome=rec.outcome,
            followup_id=fu_res.get("followup_id"),
            message_uid=fu_res.get("message_uid"),
            routed_at=rec.created_at,
        )

    # Cold lead management -> Park without unnecessary outbound messages
    cancel_pending_followups(db, lead.id, "Lead classified as Cold and parked")
    if lead.status != LeadStatus.PARKED.value:
        change_lead_status(
            db,
            lead,
            LeadStatus.PARKED,
            f"Priority 6 (Cold Lead): Parked with 0 unnecessary messages. Reason: {lead.scoring_reason}",
            actor="routing_engine",
            action_name="COLD_LEAD_PARKED",
        )
    explanation = (
        f"Priority 6 (Cold Lead): Score {lead.current_score}/100 classified as Cold. "
        "Lead parked with zero automated outreach; ready to reactivate if customer sends new details."
    )
    rec = _record_routing_execution(
        db,
        lead.id,
        "PARK_COLD_LEAD",
        6,
        explanation,
        "EXECUTED",
        {"classification_reason": lead.scoring_reason},
        trigger_key,
    )
    db.commit()
    return RoutingDecisionOut(
        lead_id=lead.id,
        action_type=rec.action_type,
        priority_rank=6,
        lead_status=lead.status,
        explanation=explanation,
        outcome="EXECUTED",
        routed_at=rec.created_at,
    )


def apply_explicit_opt_out(db: Session, lead_id: int, reason: str) -> dict[str, Any]:
    """Explicitly opt out a lead, stop all scheduled follow-ups, and update CommunicationPreference."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"Lead #{lead_id} not found.")

    lead.opted_out = True
    lead.opted_out_at = utc_now()
    pref = get_or_create_preference(db, lead)
    pref.opted_out = True
    pref.consent_granted = False
    pref.opt_out_reason = reason

    cancelled = cancel_pending_followups(db, lead.id, f"Explicit opt-out: {reason}")
    if lead.status != LeadStatus.OPTED_OUT.value:
        change_lead_status(
            db,
            lead,
            LeadStatus.OPTED_OUT,
            f"Explicit opt-out enforced: {reason}",
            actor="communication_preferences",
            action_name="OPT_OUT_ENFORCED",
        )
    else:
        log_lead_activity(
            db,
            lead.id,
            "communication_preferences",
            "OPT_OUT_ENFORCED",
            f"Opt-out confirmed: {reason}",
        )
    db.commit()
    return {
        "status": "opted_out",
        "lead_id": lead.id,
        "lead_status": lead.status,
        "opted_out": True,
        "cancelled_followups": cancelled,
    }
