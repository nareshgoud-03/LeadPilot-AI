"""FastAPI API endpoints for Phase 2 lead capture, qualification, CRM, and audit views."""

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.db.models import (
    ActionExecutionHistory,
    ActivityLog,
    AuditLog,
    ErrorQueue,
    FailedAction,
    FollowUp,
    HumanReviewTicket,
    Lead,
    LeadScore,
    Meeting,
    OutboundMessage,
    QualificationResult,
)
from app.llm.qualification_agent import QualificationAgent, get_llm_provider
from app.schemas.actions import (
    CommunicationReplyIn,
    DemoRunIn,
    FollowUpCancelIn,
    MeetingBookIn,
    MeetingCancelIn,
    MeetingRescheduleIn,
    OptOutRequestIn,
    RouteLeadIn,
    RoutingDecisionOut,
    TicketAssignIn,
    TicketResolveIn,
    TimeAdvanceIn,
)
from app.schemas.lead import (
    HumanReviewActionIn,
    InstagramLeadIn,
    LeadReplyIn,
    WebsiteLeadIn,
)
from app.schemas.scoring import ScoringAnalyticsOut, ScoringResultOut
from app.services.booking_service import (
    BookingValidationError,
    book_meeting,
    cancel_meeting,
    get_available_slots,
    reschedule_meeting,
)
from app.services.communication_service import retry_failed_action
from app.services.demo_service import reset_demo_records, run_demo_scenario
from app.services.followup_service import (
    advance_simulated_time,
    cancel_followup_by_id,
    recover_pending_scheduled_actions,
)
from app.services.handover_service import (
    TicketValidationError,
    assign_review_ticket,
    resolve_review_ticket,
)
from app.services.normalization import normalize_instagram_payload, normalize_website_payload
from app.services.pipeline import (
    LeadNotFoundError,
    apply_human_review_action,
    handle_lead_reply,
    ingest_normalized_event,
    score_lead_by_id,
    score_row_to_schema,
)
from app.services.routing_engine import apply_explicit_opt_out, execute_routing_for_lead
from app.services.state_machine import InvalidStatusTransitionError

router = APIRouter(prefix="/api", tags=["Leads & Qualification"])


def _serialize_qualification(q: QualificationResult) -> dict[str, Any]:
    return {
        "id": q.id,
        "prompt_version": q.prompt_version,
        "provider_name": q.provider_name,
        "is_mock": q.is_mock,
        "model_name": q.model_name,
        "customer_name": q.customer_name,
        "email": q.email,
        "phone": q.phone,
        "company_name": q.company_name,
        "location": q.location,
        "service_requirement": q.service_requirement,
        "budget_amount": q.budget_amount,
        "budget_currency": q.budget_currency,
        "timeline": q.timeline,
        "decision_maker_status": q.decision_maker_status,
        "purchase_intent": q.purchase_intent,
        "preferred_contact_method": q.preferred_contact_method,
        "language": q.language,
        "missing_information": json.loads(q.missing_information_json or "[]"),
        "clarification_questions": json.loads(q.clarification_questions_json or "[]"),
        "extraction_confidence": q.extraction_confidence,
        "supporting_evidence": json.loads(q.supporting_evidence_json or "{}"),
        "repaired_from_malformed": q.repaired_from_malformed,
        "created_at": q.created_at.isoformat(),
    }


def _serialize_lead_summary(lead: Lead) -> dict[str, Any]:
    latest_qual = lead.qualifications[-1] if lead.qualifications else None
    return {
        "id": lead.id,
        "primary_source": lead.primary_source,
        "full_name": lead.full_name,
        "email": lead.email,
        "phone": lead.phone,
        "company_name": lead.company_name,
        "location": lead.location,
        "preferred_contact_method": lead.preferred_contact_method,
        "language": lead.language,
        "status": lead.status,
        "owner": lead.owner,
        "is_incomplete": lead.is_incomplete,
        "needs_human_review": lead.needs_human_review,
        "human_review_reason": lead.human_review_reason,
        "human_review_resolved": lead.human_review_resolved,
        "opted_out": lead.opted_out,
        "prompt_injection_detected": lead.prompt_injection_detected,
        "sensitive_case_detected": lead.sensitive_case_detected,
        "automated_messages_sent": lead.automated_messages_sent,
        "latest_confidence": lead.latest_confidence,
        "latest_service_requirement": lead.latest_service_requirement,
        "current_score": lead.current_score,
        "classification": lead.classification,
        "previous_classification": lead.previous_classification,
        "score_confidence": lead.score_confidence,
        "confidence_category": lead.confidence_category,
        "score_breakdown": json.loads(lead.score_breakdown_json) if lead.score_breakdown_json else None,
        "scoring_reason": lead.scoring_reason,
        "recommended_action": lead.recommended_action,
        "scoring_version": lead.scoring_version,
        "hot_recall_priority": lead.hot_recall_priority,
        "scored_at": lead.scored_at.isoformat() if lead.scored_at else None,
        "latest_qualification": _serialize_qualification(latest_qual) if latest_qual else None,
        "created_at": lead.created_at.isoformat(),
        "updated_at": lead.updated_at.isoformat(),
    }


def _build_agent(
    provider_override: Optional[str] = None,
    prompt_override: Optional[str] = None,
) -> QualificationAgent:
    provider = get_llm_provider(provider_override) if provider_override else get_llm_provider()
    return QualificationAgent(
        provider=provider,
        prompt_version=prompt_override or settings.prompt_version,
    )


@router.post("/leads/instagram", status_code=status.HTTP_200_OK)
def ingest_instagram_lead(
    payload: InstagramLeadIn,
    provider: Optional[str] = Query(default=None, description="Optional override: mock or gemini"),
    prompt_version: Optional[str] = Query(default=None, description="Optional override: v1 or v2"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Ingest a simulated Instagram DM or comment lead and run qualification."""
    normalized = normalize_instagram_payload(payload)
    try:
        agent = _build_agent(provider, prompt_version)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ingest_normalized_event(db, normalized, agent=agent)


@router.post("/leads/website", status_code=status.HTTP_200_OK)
def ingest_website_lead(
    payload: WebsiteLeadIn,
    provider: Optional[str] = Query(default=None, description="Optional override: mock or gemini"),
    prompt_version: Optional[str] = Query(default=None, description="Optional override: v1 or v2"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Ingest a simulated website enquiry form lead and run qualification."""
    normalized = normalize_website_payload(payload)
    try:
        agent = _build_agent(provider, prompt_version)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ingest_normalized_event(db, normalized, agent=agent)


@router.get("/leads")
def list_leads(
    source: Optional[str] = Query(default=None),
    lead_status: Optional[str] = Query(default=None, alias="status"),
    needs_human_review: Optional[bool] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List leads from SQLite with optional filtering by source, status, review flag, and search."""
    stmt = select(Lead).order_by(Lead.id.desc())
    if source:
        stmt = stmt.where(Lead.primary_source == source.strip().lower())
    if lead_status:
        stmt = stmt.where(Lead.status == lead_status.strip().upper())
    if needs_human_review is not None:
        stmt = stmt.where(Lead.needs_human_review == needs_human_review)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Lead.full_name.ilike(pattern),
                Lead.email.ilike(pattern),
                Lead.phone.ilike(pattern),
                Lead.company_name.ilike(pattern),
                Lead.latest_service_requirement.ilike(pattern),
            )
        )
    leads = db.scalars(stmt).all()
    return [_serialize_lead_summary(lead) for lead in leads]


@router.get("/leads/hot")
def list_hot_leads(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return all leads classified as Hot."""
    leads = db.scalars(select(Lead).where(Lead.classification == "Hot").order_by(Lead.current_score.desc())).all()
    return [_serialize_lead_summary(lead) for lead in leads]


@router.get("/leads/warm")
def list_warm_leads(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return all leads classified as Warm."""
    leads = db.scalars(select(Lead).where(Lead.classification == "Warm").order_by(Lead.current_score.desc())).all()
    return [_serialize_lead_summary(lead) for lead in leads]


@router.get("/leads/cold")
def list_cold_leads(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return all leads classified as Cold."""
    leads = db.scalars(select(Lead).where(Lead.classification == "Cold").order_by(Lead.current_score.desc())).all()
    return [_serialize_lead_summary(lead) for lead in leads]


@router.get("/leads/human-review")
def list_human_review_leads(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return all leads flagged for human review."""
    leads = db.scalars(
        select(Lead).where(Lead.needs_human_review.is_(True)).order_by(Lead.id.desc())
    ).all()
    return [_serialize_lead_summary(lead) for lead in leads]


@router.get("/analytics/scoring", response_model=ScoringAnalyticsOut)
def get_scoring_analytics(db: Session = Depends(get_db)) -> ScoringAnalyticsOut:
    """Return aggregated real-time scoring analytics from SQLite."""
    leads = db.scalars(select(Lead)).all()
    total_leads = len(leads)
    scored = [l for l in leads if l.current_score is not None and l.classification is not None]
    hot_leads = sum(1 for l in scored if l.classification == "Hot")
    warm_leads = sum(1 for l in scored if l.classification == "Warm")
    cold_leads = sum(1 for l in scored if l.classification == "Cold")
    human_review_pending = sum(1 for l in leads if l.needs_human_review and not l.human_review_resolved)

    score_values = [int(l.current_score) for l in scored if l.current_score is not None]
    conf_values = [float(l.score_confidence) for l in scored if l.score_confidence is not None]
    avg_score = round(sum(score_values) / len(score_values), 2) if score_values else 0.0
    avg_conf = round(sum(conf_values) / len(conf_values), 3) if conf_values else 0.0

    src_cls_map: dict[tuple[str, str], int] = {}
    for l in scored:
        key = (l.primary_source, str(l.classification))
        src_cls_map[key] = src_cls_map.get(key, 0) + 1
    src_cls_list = [
        {"source": k[0], "classification": k[1], "count": v}
        for k, v in sorted(src_cls_map.items())
    ]

    return ScoringAnalyticsOut(
        total_leads=total_leads,
        scored_leads=len(scored),
        hot_leads=hot_leads,
        warm_leads=warm_leads,
        cold_leads=cold_leads,
        human_review_pending=human_review_pending,
        average_score=avg_score,
        average_confidence=avg_conf,
        source_classification_counts=src_cls_list,
        score_values=score_values,
        confidence_values=conf_values,
    )


@router.get("/leads/{lead_id:int}")
def get_lead_detail(lead_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Retrieve complete lead CRM record, conversation history, qualifications, and logs."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Lead #{lead_id} not found.")

    summary = _serialize_lead_summary(lead)
    summary["identities"] = [
        {
            "id": ident.id,
            "identity_type": ident.identity_type,
            "identity_value": ident.identity_value,
            "source": ident.source,
            "created_at": ident.created_at.isoformat(),
        }
        for ident in lead.identities
    ]
    summary["events"] = [
        {
            "id": ev.id,
            "source": ev.source,
            "external_event_id": ev.external_event_id,
            "channel_detail": ev.channel_detail,
            "masked_payload": json.loads(ev.masked_payload_json),
            "received_at": ev.received_at.isoformat(),
        }
        for ev in lead.events
    ]
    summary["conversations"] = [
        {
            "id": msg.id,
            "direction": msg.direction,
            "channel": msg.channel,
            "sender_role": msg.sender_role,
            "message_type": msg.message_type,
            "message_text": msg.message_text,
            "created_at": msg.created_at.isoformat(),
        }
        for msg in lead.conversations
    ]
    summary["qualifications"] = [_serialize_qualification(q) for q in lead.qualifications]
    summary["activities"] = [
        {
            "id": act.id,
            "actor": act.actor,
            "action": act.action,
            "from_status": act.from_status,
            "to_status": act.to_status,
            "details_masked": act.details_masked,
            "created_at": act.created_at.isoformat(),
        }
        for act in lead.activities
    ]
    summary["audits"] = [
        {
            "id": aud.id,
            "decision": aud.decision,
            "action_taken": aud.action_taken,
            "model_name": aud.model_name,
            "provider_name": aud.provider_name,
            "is_mock": aud.is_mock,
            "prompt_version": aud.prompt_version,
            "latency_ms": aud.latency_ms,
            "attempts": aud.attempts,
            "input_masked": aud.input_masked,
            "created_at": aud.created_at.isoformat(),
        }
        for aud in lead.audits
    ]
    summary["score_history"] = [score_row_to_schema(s).model_dump(mode="json") for s in lead.scores]
    summary["status_history"] = [
        {
            "id": sh.id,
            "previous_status": sh.previous_status,
            "new_status": sh.new_status,
            "reason": sh.reason,
            "actor": sh.actor,
            "created_at": sh.created_at.isoformat(),
        }
        for sh in lead.status_history
    ]
    summary["meetings"] = [
        {
            "id": m.id,
            "booking_reference": m.booking_reference,
            "meeting_date": m.meeting_date,
            "meeting_time": m.meeting_time,
            "timezone": m.timezone,
            "platform": m.platform,
            "duration_minutes": m.duration_minutes,
            "sales_rep": m.sales_rep,
            "status": m.status,
            "is_simulated": m.is_simulated,
            "created_at": m.created_at.isoformat(),
        }
        for m in lead.meetings
    ]
    return summary


@router.post("/leads/{lead_id:int}/score", response_model=ScoringResultOut)
def score_lead_endpoint(lead_id: int, db: Session = Depends(get_db)) -> ScoringResultOut:
    """Trigger deterministic scoring on an existing lead and record scoring history."""
    try:
        return score_lead_by_id(db, lead_id)
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/leads/{lead_id:int}/score", response_model=ScoringResultOut)
def get_latest_lead_score(lead_id: int, db: Session = Depends(get_db)) -> ScoringResultOut:
    """Get the latest explainable scoring result for a lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Lead #{lead_id} not found.")
    if not lead.scores:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Lead #{lead_id} has not been scored yet.")
    return score_row_to_schema(lead.scores[-1])


@router.get("/leads/{lead_id:int}/score-history", response_model=list[ScoringResultOut])
def get_lead_score_history(lead_id: int, db: Session = Depends(get_db)) -> list[ScoringResultOut]:
    """Get full chronological scoring history for a lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Lead #{lead_id} not found.")
    rows = db.scalars(select(LeadScore).where(LeadScore.lead_id == lead_id).order_by(LeadScore.id.asc())).all()
    return [score_row_to_schema(r) for r in rows]


@router.post("/leads/{lead_id:int}/reply")
def reply_to_lead(
    lead_id: int,
    payload: LeadReplyIn,
    provider: Optional[str] = Query(default=None),
    prompt_version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Submit a customer's clarification reply or mark lead unresponsive/incomplete."""
    try:
        agent = _build_agent(provider, prompt_version)
        return handle_lead_reply(db, lead_id, payload, agent=agent)
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ValueError, InvalidStatusTransitionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/leads/{lead_id:int}/review")
def review_lead(
    lead_id: int,
    payload: HumanReviewActionIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Record a human reviewer's resolution note for a flagged lead."""
    try:
        return apply_human_review_action(db, lead_id, payload)
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/dashboard/metrics")
def dashboard_metrics(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return real-time SQLite counts for the CRM overview dashboard."""
    total_leads = db.scalar(select(func.count(Lead.id))) or 0
    instagram_leads = db.scalar(select(func.count(Lead.id)).where(Lead.primary_source == "instagram")) or 0
    website_leads = db.scalar(select(func.count(Lead.id)).where(Lead.primary_source == "website")) or 0
    qualified_leads = db.scalar(select(func.count(Lead.id)).where(Lead.status == "QUALIFIED")) or 0
    incomplete_leads = db.scalar(select(func.count(Lead.id)).where(Lead.is_incomplete.is_(True))) or 0
    human_review_count = (
        db.scalar(select(func.count(Lead.id)).where(Lead.needs_human_review.is_(True))) or 0
    )
    opted_out_count = db.scalar(select(func.count(Lead.id)).where(Lead.opted_out.is_(True))) or 0
    open_errors = db.scalar(select(func.count(ErrorQueue.id)).where(ErrorQueue.resolved.is_(False))) or 0

    return {
        "total_leads": total_leads,
        "instagram_leads": instagram_leads,
        "website_leads": website_leads,
        "qualified_leads": qualified_leads,
        "incomplete_leads": incomplete_leads,
        "human_review_count": human_review_count,
        "opted_out_count": opted_out_count,
        "open_error_queue": open_errors,
    }


@router.get("/activity-logs")
def get_activity_logs(limit: int = Query(default=100, le=500), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return recent PII-masked activity logs."""
    rows = db.scalars(select(ActivityLog).order_by(ActivityLog.id.desc()).limit(limit)).all()
    return [
        {
            "id": r.id,
            "lead_id": r.lead_id,
            "actor": r.actor,
            "action": r.action,
            "from_status": r.from_status,
            "to_status": r.to_status,
            "details_masked": r.details_masked,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/audit-logs")
def get_audit_logs(limit: int = Query(default=100, le=500), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return recent PII-masked compliance audit logs."""
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
    return [
        {
            "id": r.id,
            "lead_id": r.lead_id,
            "decision": r.decision,
            "action_taken": r.action_taken,
            "provider_name": r.provider_name,
            "is_mock": r.is_mock,
            "model_name": r.model_name,
            "prompt_version": r.prompt_version,
            "latency_ms": r.latency_ms,
            "attempts": r.attempts,
            "input_masked": r.input_masked,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/error-queue")
def get_error_queue(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Return unresolved and historical error queue items."""
    rows = db.scalars(select(ErrorQueue).order_by(ErrorQueue.id.desc())).all()
    return [
        {
            "id": r.id,
            "lead_id": r.lead_id,
            "source": r.source,
            "external_event_id": r.external_event_id,
            "stage": r.stage,
            "error_type": r.error_type,
            "error_message": r.error_message,
            "raw_payload_masked": r.raw_payload_masked,
            "attempts": r.attempts,
            "resolved": r.resolved,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Phase 4: Routing, Meetings, Follow-ups, Handover, Comms, Failed Actions, Demo
# ---------------------------------------------------------------------------


def _serialize_meeting(m: Meeting) -> dict[str, Any]:
    lead = m.lead
    return {
        "id": m.id,
        "lead_id": m.lead_id,
        "customer_name": lead.full_name if lead else None,
        "company_name": lead.company_name if lead else None,
        "booking_reference": m.booking_reference,
        "meeting_date": m.meeting_date,
        "meeting_time": m.meeting_time,
        "timezone": m.timezone,
        "platform": m.platform,
        "duration_minutes": m.duration_minutes,
        "sales_rep": m.sales_rep,
        "status": m.status,
        "is_simulated": m.is_simulated,
        "notes": m.notes,
        "created_at": m.created_at.isoformat(),
        "updated_at": m.updated_at.isoformat(),
    }


def _serialize_followup(fu: FollowUp) -> dict[str, Any]:
    lead = fu.lead
    return {
        "id": fu.id,
        "lead_id": fu.lead_id,
        "customer_name": lead.full_name if lead else None,
        "sequence_number": fu.sequence_number,
        "channel": fu.channel,
        "template_version": fu.template_version,
        "message_content": fu.message_content,
        "status": fu.status,
        "scheduled_for": fu.scheduled_for.isoformat(),
        "sent_at": fu.sent_at.isoformat() if fu.sent_at else None,
        "cancelled_reason": fu.cancelled_reason,
        "created_at": fu.created_at.isoformat(),
    }


def _serialize_ticket(t: HumanReviewTicket) -> dict[str, Any]:
    return {
        "id": t.id,
        "ticket_code": t.ticket_code,
        "lead_id": t.lead_id,
        "customer_name": t.customer_name,
        "priority": t.priority,
        "escalation_reason": t.escalation_reason,
        "conversation_summary": t.conversation_summary,
        "extracted_info": json.loads(t.extracted_info_json or "{}"),
        "lead_score": t.lead_score,
        "confidence": t.confidence,
        "assigned_reviewer": t.assigned_reviewer,
        "status": t.status,
        "suggested_next_action": t.suggested_next_action,
        "resolution_notes": t.resolution_notes,
        "override_classification": t.override_classification,
        "override_reason": t.override_reason,
        "internal_notes": [
            {
                "id": n.id,
                "author": n.author,
                "note_text": n.note_text,
                "created_at": n.created_at.isoformat(),
            }
            for n in t.notes
        ],
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


@router.get("/automation/overview", tags=["Phase 4 Automation"])
def get_automation_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return real-time SQLite KPIs for Phase 4 automation operations."""
    total_actions = db.scalar(select(func.count(ActionExecutionHistory.id))) or 0
    meetings_booked = (
        db.scalar(
            select(func.count(Meeting.id)).where(Meeting.status.in_(["CONFIRMED", "RESCHEDULED"]))
        )
        or 0
    )
    followups_sent = db.scalar(select(func.count(FollowUp.id)).where(FollowUp.status == "SENT")) or 0
    pending_followups = (
        db.scalar(select(func.count(FollowUp.id)).where(FollowUp.status == "SCHEDULED")) or 0
    )
    human_reviews_pending = (
        db.scalar(
            select(func.count(HumanReviewTicket.id)).where(
                HumanReviewTicket.status.in_(["Open", "Assigned", "In Progress"])
            )
        )
        or 0
    )
    parked_leads = db.scalar(select(func.count(Lead.id)).where(Lead.status == "PARKED")) or 0
    opted_out_leads = db.scalar(select(func.count(Lead.id)).where(Lead.opted_out.is_(True))) or 0
    failed_actions = (
        db.scalar(select(func.count(FailedAction.id)).where(FailedAction.status == "FAILED")) or 0
    )
    return {
        "total_automated_actions": total_actions,
        "meetings_booked": meetings_booked,
        "followups_sent": followups_sent,
        "pending_followups": pending_followups,
        "human_reviews_pending": human_reviews_pending,
        "parked_leads": parked_leads,
        "opted_out_leads": opted_out_leads,
        "failed_actions": failed_actions,
    }


@router.post("/leads/{lead_id:int}/route", response_model=RoutingDecisionOut, tags=["Phase 4 Automation"])
def route_lead_endpoint(
    lead_id: int,
    payload: Optional[RouteLeadIn] = None,
    db: Session = Depends(get_db),
) -> RoutingDecisionOut:
    """Execute the centralized Phase 4 routing engine on an existing lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Lead #{lead_id} not found.")
    req = payload or RouteLeadIn()
    if lead.current_score is None:
        score_lead_by_id(db, lead_id)
        db.refresh(lead)

    trigger_key = req.trigger_key or f"manual_route:{lead.id}:{len(lead.action_history) + 1}"
    raw_text = "\n".join(m.message_text for m in lead.conversations if m.direction == "inbound")
    return execute_routing_for_lead(
        db=db,
        lead=lead,
        trigger_key=trigger_key,
        raw_text=raw_text,
        simulate_delivery_failure=req.simulate_delivery_failure,
    )


@router.get("/leads/{lead_id:int}/actions", tags=["Phase 4 Automation"])
def get_lead_actions(lead_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return routing executions, follow-ups, meetings, tickets, and status history for a lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Lead #{lead_id} not found.")
    return {
        "lead_id": lead.id,
        "lead_status": lead.status,
        "actions": [
            {
                "id": a.id,
                "action_type": a.action_type,
                "priority_rank": a.priority_rank,
                "explanation": a.explanation,
                "outcome": a.outcome,
                "details": json.loads(a.details_json or "{}"),
                "created_at": a.created_at.isoformat(),
            }
            for a in lead.action_history
        ],
        "meetings": [_serialize_meeting(m) for m in lead.meetings],
        "followups": [_serialize_followup(f) for f in lead.followups],
        "tickets": [_serialize_ticket(t) for t in lead.review_tickets],
        "status_history": [
            {
                "id": sh.id,
                "previous_status": sh.previous_status,
                "new_status": sh.new_status,
                "reason": sh.reason,
                "actor": sh.actor,
                "created_at": sh.created_at.isoformat(),
            }
            for sh in lead.status_history
        ],
    }


@router.get("/meetings", tags=["Phase 4 Meetings"])
def list_meetings(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List all simulated consultation meetings."""
    rows = db.scalars(select(Meeting).order_by(Meeting.id.desc())).all()
    return [_serialize_meeting(m) for m in rows]


@router.get("/meetings/availability", tags=["Phase 4 Meetings"])
def list_available_meeting_slots(
    days_ahead: int = Query(default=5, ge=1, le=30),
    max_slots: int = Query(default=12, ge=1, le=50),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return unbooked simulated consultation slots from the local calendar."""
    return get_available_slots(db, days_ahead=days_ahead, max_slots=max_slots)


@router.post("/meetings/book", tags=["Phase 4 Meetings"])
def book_meeting_endpoint(payload: MeetingBookIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Reserve a simulated consultation slot after customer confirmation."""
    try:
        meeting = book_meeting(
            db=db,
            lead_id=payload.lead_id,
            meeting_date=payload.meeting_date,
            meeting_time=payload.meeting_time,
            platform=payload.platform,
            timezone_name=payload.timezone,
            sales_rep=payload.sales_rep,
            notes=payload.notes,
            customer_confirmed=payload.customer_confirmed,
            idempotency_key=payload.idempotency_key,
        )
        return _serialize_meeting(meeting)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/meetings/{meeting_id:int}/reschedule", tags=["Phase 4 Meetings"])
def reschedule_meeting_endpoint(
    meeting_id: int,
    payload: MeetingRescheduleIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Reschedule an existing simulated meeting."""
    try:
        meeting = reschedule_meeting(
            db=db,
            meeting_id=meeting_id,
            new_date=payload.new_date,
            new_time=payload.new_time,
            platform=payload.platform,
            reason=payload.reason,
        )
        return _serialize_meeting(meeting)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/meetings/{meeting_id:int}/cancel", tags=["Phase 4 Meetings"])
def cancel_meeting_endpoint(
    meeting_id: int,
    payload: Optional[MeetingCancelIn] = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cancel an existing simulated meeting and free the slot."""
    try:
        req = payload or MeetingCancelIn()
        meeting = cancel_meeting(db, meeting_id=meeting_id, reason=req.reason)
        return _serialize_meeting(meeting)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/followups", tags=["Phase 4 Follow-ups"])
def list_followups(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List scheduled, sent, cancelled, and blocked follow-ups."""
    rows = db.scalars(select(FollowUp).order_by(FollowUp.id.desc())).all()
    return [_serialize_followup(f) for f in rows]


@router.post("/followups/{followup_id:int}/cancel", tags=["Phase 4 Follow-ups"])
def cancel_followup_endpoint(
    followup_id: int,
    payload: Optional[FollowUpCancelIn] = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cancel a scheduled follow-up."""
    try:
        req = payload or FollowUpCancelIn()
        return cancel_followup_by_id(db, followup_id, reason=req.reason)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/followups/advance-time", tags=["Phase 4 Follow-ups"])
def advance_followup_time_endpoint(
    payload: TimeAdvanceIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Advance simulated clock by N hours to test 24h and 72h follow-up execution."""
    return advance_simulated_time(db, hours=payload.hours)


@router.post("/followups/recover", tags=["Phase 4 Follow-ups"])
def recover_followups_endpoint(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Manually trigger restart recovery for overdue scheduled jobs."""
    return recover_pending_scheduled_actions(db)


@router.get("/reviews", tags=["Phase 4 Human Handover"])
def list_review_tickets(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List human review tickets ordered by priority & newest first."""
    rows = db.scalars(select(HumanReviewTicket).order_by(HumanReviewTicket.id.desc())).all()
    priority_order = {"Critical": 0, "High": 1, "Medium": 2}
    rows_sorted = sorted(rows, key=lambda t: (priority_order.get(t.priority, 3), -t.id))
    return [_serialize_ticket(t) for t in rows_sorted]


@router.post("/reviews/{ticket_id:int}/assign", tags=["Phase 4 Human Handover"])
def assign_ticket_endpoint(
    ticket_id: int,
    payload: TicketAssignIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Assign a reviewer to a human review ticket."""
    try:
        ticket = assign_review_ticket(
            db=db,
            ticket_id=ticket_id,
            reviewer_name=payload.reviewer_name,
            accept_handover=payload.accept_handover,
            internal_note=payload.internal_note,
        )
        return _serialize_ticket(ticket)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TicketValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/reviews/{ticket_id:int}/resolve", tags=["Phase 4 Human Handover"])
def resolve_ticket_endpoint(
    ticket_id: int,
    payload: TicketResolveIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Resolve/close a review ticket with optional manual override and safe resume."""
    try:
        res = resolve_review_ticket(
            db=db,
            ticket_id=ticket_id,
            reviewer_name=payload.reviewer_name,
            resolution_notes=payload.resolution_notes,
            new_status=payload.new_status,
            internal_note=payload.internal_note,
            override_classification=payload.override_classification,
            override_reason=payload.override_reason,
            corrected_budget_amount=payload.corrected_budget_amount,
            corrected_timeline=payload.corrected_timeline,
            corrected_service_requirement=payload.corrected_service_requirement,
            resume_automation=payload.resume_automation,
        )
        if payload.resume_automation and res["lead_status"] == "SCORED":
            lead = db.get(Lead, res["lead_id"])
            if lead is not None:
                routing = execute_routing_for_lead(
                    db=db,
                    lead=lead,
                    trigger_key=f"resume:ticket:{ticket_id}:{len(lead.action_history) + 1}",
                )
                res["resumed_routing"] = routing.model_dump(mode="json")
                res["lead_status"] = lead.status
        return res
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TicketValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/messages", tags=["Phase 4 Communication Center"])
def list_messages(lead_id: Optional[int] = Query(default=None), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List simulated outbound messages from the Communication Center."""
    stmt = select(OutboundMessage).order_by(OutboundMessage.id.desc())
    if lead_id is not None:
        stmt = stmt.where(OutboundMessage.lead_id == lead_id)
    rows = db.scalars(stmt).all()
    return [
        {
            "id": m.id,
            "message_uid": m.message_uid,
            "lead_id": m.lead_id,
            "channel": m.channel,
            "direction": m.direction,
            "message_content": m.message_content,
            "template_version": m.template_version,
            "delivery_status": m.delivery_status,
            "scheduled_timestamp": m.scheduled_timestamp.isoformat() if m.scheduled_timestamp else None,
            "sent_timestamp": m.sent_timestamp.isoformat() if m.sent_timestamp else None,
            "retry_count": m.retry_count,
            "failure_reason": m.failure_reason,
            "is_simulated": m.is_simulated,
            "created_at": m.created_at.isoformat(),
        }
        for m in rows
    ]


@router.post("/messages/reply", tags=["Phase 4 Communication Center"])
def communication_reply_endpoint(
    payload: CommunicationReplyIn,
    provider: Optional[str] = Query(default=None),
    prompt_version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Submit a simulated customer reply from Communication Center and rerun pipeline."""
    try:
        agent = _build_agent(provider, prompt_version)
        return handle_lead_reply(
            db=db,
            lead_id=payload.lead_id,
            reply=LeadReplyIn(message=payload.message, channel=payload.channel),
            agent=agent,
        )
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ValueError, InvalidStatusTransitionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/leads/{lead_id:int}/opt-out", tags=["Phase 4 Communication Center"])
def opt_out_lead_endpoint(
    lead_id: int,
    payload: Optional[OptOutRequestIn] = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Explicitly opt out a lead and immediately stop all scheduled automated outreach."""
    try:
        req = payload or OptOutRequestIn()
        return apply_explicit_opt_out(db, lead_id, reason=req.reason)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/actions/failed", tags=["Phase 4 Reliability"])
def list_failed_actions(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List failed outbound actions queued for manual retry."""
    rows = db.scalars(select(FailedAction).order_by(FailedAction.id.desc())).all()
    return [
        {
            "id": r.id,
            "lead_id": r.lead_id,
            "action_type": r.action_type,
            "channel": r.channel,
            "payload": json.loads(r.payload_json or "{}"),
            "error_message": r.error_message,
            "retry_count": r.retry_count,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        }
        for r in rows
    ]


@router.post("/actions/{action_id:int}/retry", tags=["Phase 4 Reliability"])
def retry_failed_action_endpoint(action_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Manually retry a failed outbound action and mark it resolved."""
    try:
        return retry_failed_action(db, action_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/demo/run", tags=["Phase 4 Demo Mode"])
def run_demo_endpoint(payload: Optional[DemoRunIn] = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Execute one or all 4 real end-to-end demonstration scenarios."""
    req = payload or DemoRunIn()
    return run_demo_scenario(
        db=db,
        scenario=req.scenario,
        provider=req.provider,
        prompt_version=req.prompt_version,
    )


@router.post("/demo/reset", tags=["Phase 4 Demo Mode"])
def reset_demo_endpoint(db: Session = Depends(get_db)) -> dict[str, int]:
    """Clear only dedicated demo records (`is_demo=True`), preserving all other data."""
    return reset_demo_records(db)

