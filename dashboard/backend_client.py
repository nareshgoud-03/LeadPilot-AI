"""Dashboard client bridging FastAPI REST endpoints with seamless direct-SQLite fallback."""

from typing import Any, Optional

import requests

_HTTP_SESSION = requests.Session()
_HTTP_SESSION.trust_env = False

from app.api.routes import (
    advance_followup_time_endpoint as api_advance_followup_time,
    assign_ticket_endpoint as api_assign_ticket,
    book_meeting_endpoint as api_book_meeting,
    cancel_followup_endpoint as api_cancel_followup,
    cancel_meeting_endpoint as api_cancel_meeting,
    communication_reply_endpoint as api_communication_reply,
    dashboard_metrics as api_dashboard_metrics,
    get_activity_logs as api_get_activity_logs,
    get_audit_logs as api_get_audit_logs,
    get_automation_overview as api_get_automation_overview,
    get_error_queue as api_get_error_queue,
    get_lead_actions as api_get_lead_actions,
    get_lead_detail as api_get_lead_detail,
    get_lead_score_history as api_get_lead_score_history,
    get_scoring_analytics as api_get_scoring_analytics,
    list_available_meeting_slots as api_list_available_slots,
    list_failed_actions as api_list_failed_actions,
    list_followups as api_list_followups,
    list_leads as api_list_leads,
    list_meetings as api_list_meetings,
    list_messages as api_list_messages,
    list_review_tickets as api_list_review_tickets,
    opt_out_lead_endpoint as api_opt_out_lead,
    reschedule_meeting_endpoint as api_reschedule_meeting,
    reset_demo_endpoint as api_reset_demo,
    resolve_ticket_endpoint as api_resolve_ticket,
    retry_failed_action_endpoint as api_retry_failed_action,
    run_demo_endpoint as api_run_demo,
)
from app.config import settings
from app.db.database import SessionLocal, check_db_connection, init_db
from app.llm.qualification_agent import QualificationAgent, get_llm_provider
from app.schemas.actions import (
    CommunicationReplyIn,
    DemoRunIn,
    FollowUpCancelIn,
    MeetingBookIn,
    MeetingCancelIn,
    MeetingRescheduleIn,
    OptOutRequestIn,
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
from app.services.normalization import normalize_instagram_payload, normalize_website_payload
from app.services.pipeline import (
    apply_human_review_action,
    handle_lead_reply,
    ingest_normalized_event,
    score_lead_by_id,
)


def check_backend_health() -> tuple[bool, dict[str, Any]]:
    """Check whether the FastAPI server is reachable at settings.api_base_url."""
    try:
        resp = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/health", timeout=1.5)
        if resp.status_code == 200:
            return True, resp.json()
        return False, {"status_code": resp.status_code}
    except Exception as exc:
        return False, {"error": str(exc)}


def get_db_health() -> dict[str, Any]:
    """Check live SQLite database connection."""
    init_db()
    return check_db_connection()


def fetch_metrics() -> dict[str, Any]:
    """Fetch CRM dashboard KPIs from FastAPI or SQLite directly."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/dashboard/metrics", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_dashboard_metrics(db=db)


def fetch_leads(
    source: Optional[str] = None,
    status_filter: Optional[str] = None,
    needs_human_review: Optional[bool] = None,
    search: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Fetch leads from FastAPI or SQLite directly."""
    params: dict[str, Any] = {}
    if source and source != "All":
        params["source"] = source.lower()
    if status_filter and status_filter != "All":
        params["status"] = status_filter.upper()
    if needs_human_review is not None:
        params["needs_human_review"] = needs_human_review
    if search:
        params["search"] = search

    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/leads", params=params, timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass

    with SessionLocal() as db:
        return api_list_leads(
            source=params.get("source"),
            lead_status=params.get("status"),
            needs_human_review=params.get("needs_human_review"),
            search=params.get("search"),
            db=db,
        )


def fetch_lead_detail(lead_id: int) -> Optional[dict[str, Any]]:
    """Fetch full lead record including conversations, qualifications, and logs."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        try:
            return api_get_lead_detail(lead_id=lead_id, db=db)
        except Exception:
            return None


def submit_instagram_lead(
    payload: dict[str, Any],
    provider: str,
    prompt_version: str,
) -> dict[str, Any]:
    """Ingest a simulated Instagram lead via FastAPI or direct service."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/leads/instagram",
                json=payload,
                params={"provider": provider, "prompt_version": prompt_version},
                timeout=25.0,
            )
            return r.json() if r.status_code < 500 else {"error": r.text}
        except Exception:
            pass

    model = InstagramLeadIn.model_validate(payload)
    normalized = normalize_instagram_payload(model)
    agent = QualificationAgent(provider=get_llm_provider(provider), prompt_version=prompt_version)
    with SessionLocal() as db:
        return ingest_normalized_event(db, normalized, agent=agent)


def submit_website_lead(
    payload: dict[str, Any],
    provider: str,
    prompt_version: str,
) -> dict[str, Any]:
    """Ingest a simulated Website lead via FastAPI or direct service."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/leads/website",
                json=payload,
                params={"provider": provider, "prompt_version": prompt_version},
                timeout=25.0,
            )
            return r.json() if r.status_code < 500 else {"error": r.text}
        except Exception:
            pass

    model = WebsiteLeadIn.model_validate(payload)
    normalized = normalize_website_payload(model)
    agent = QualificationAgent(provider=get_llm_provider(provider), prompt_version=prompt_version)
    with SessionLocal() as db:
        return ingest_normalized_event(db, normalized, agent=agent)


def submit_lead_reply(
    lead_id: int,
    message: Optional[str],
    mark_no_response: bool,
    provider: str,
    prompt_version: str,
) -> dict[str, Any]:
    """Send customer clarification reply or mark unresponsive via FastAPI or direct service."""
    body = {"message": message, "mark_no_response": mark_no_response}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}/reply",
                json=body,
                params={"provider": provider, "prompt_version": prompt_version},
                timeout=25.0,
            )
            return r.json() if r.status_code < 500 else {"error": r.text}
        except Exception:
            pass

    reply_model = LeadReplyIn.model_validate(body)
    agent = QualificationAgent(provider=get_llm_provider(provider), prompt_version=prompt_version)
    with SessionLocal() as db:
        return handle_lead_reply(db, lead_id, reply_model, agent=agent)


def submit_human_review(
    lead_id: int,
    reviewer_name: str,
    resolution_note: str,
    mark_resolved: bool,
) -> dict[str, Any]:
    """Save human review resolution via FastAPI or direct service."""
    body = {
        "reviewer_name": reviewer_name,
        "resolution_note": resolution_note,
        "mark_resolved": mark_resolved,
    }
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}/review",
                json=body,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass

    with SessionLocal() as db:
        return apply_human_review_action(db, lead_id, HumanReviewActionIn.model_validate(body))


def fetch_activity_logs(limit: int = 100) -> list[dict[str, Any]]:
    """Fetch activity logs from FastAPI or SQLite."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/activity-logs", params={"limit": limit}, timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_get_activity_logs(limit=limit, db=db)


def fetch_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    """Fetch PII-masked audit logs from FastAPI or SQLite."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/audit-logs", params={"limit": limit}, timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_get_audit_logs(limit=limit, db=db)


def fetch_error_queue() -> list[dict[str, Any]]:
    """Fetch error queue records from FastAPI or SQLite."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/error-queue", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_get_error_queue(db=db)


def fetch_scoring_analytics() -> dict[str, Any]:
    """Fetch aggregated scoring analytics from FastAPI or SQLite."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/analytics/scoring", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_get_scoring_analytics(db=db).model_dump(mode="json")


def trigger_lead_score(lead_id: int) -> dict[str, Any]:
    """Run or rerun deterministic scoring for a lead."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}/score", timeout=5.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return score_lead_by_id(db, lead_id).model_dump(mode="json")


def fetch_score_history(lead_id: int) -> list[dict[str, Any]]:
    """Fetch chronological scoring history for a lead."""
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}/score-history", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return [item.model_dump(mode="json") for item in api_get_lead_score_history(lead_id=lead_id, db=db)]


# ---------------------------------------------------------------------------
# Phase 4 Dashboard Client Helpers
# ---------------------------------------------------------------------------


def fetch_automation_overview() -> dict[str, Any]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/automation/overview", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_get_automation_overview(db=db)


def fetch_lead_actions(lead_id: int) -> Optional[dict[str, Any]]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}/actions", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        try:
            return api_get_lead_actions(lead_id=lead_id, db=db)
        except Exception:
            return None


def fetch_meetings() -> list[dict[str, Any]]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/meetings", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_list_meetings(db=db)


def fetch_available_slots(days_ahead: int = 5) -> list[dict[str, Any]]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(
                f"{settings.api_base_url.rstrip('/')}/api/meetings/availability",
                params={"days_ahead": days_ahead},
                timeout=3.0,
            )
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_list_available_slots(days_ahead=days_ahead, max_slots=12, db=db)


def book_meeting_action(payload: dict[str, Any]) -> dict[str, Any]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(f"{settings.api_base_url.rstrip('/')}/api/meetings/book", json=payload, timeout=5.0)
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        try:
            return api_book_meeting(MeetingBookIn.model_validate(payload), db=db)
        except Exception as exc:
            return {"detail": str(exc)}


def reschedule_meeting_action(meeting_id: int, new_date: str, new_time: str, platform: str, reason: str) -> dict[str, Any]:
    body = {"new_date": new_date, "new_time": new_time, "platform": platform, "reason": reason}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/meetings/{meeting_id}/reschedule",
                json=body,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        try:
            return api_reschedule_meeting(meeting_id, MeetingRescheduleIn.model_validate(body), db=db)
        except Exception as exc:
            return {"detail": str(exc)}


def cancel_meeting_action(meeting_id: int, reason: str = "Cancelled from dashboard") -> dict[str, Any]:
    body = {"reason": reason}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/meetings/{meeting_id}/cancel",
                json=body,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_cancel_meeting(meeting_id, MeetingCancelIn.model_validate(body), db=db)


def fetch_followups() -> list[dict[str, Any]]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/followups", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_list_followups(db=db)


def cancel_followup_action(followup_id: int, reason: str = "Cancelled via Follow-up Center") -> dict[str, Any]:
    body = {"reason": reason}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/followups/{followup_id}/cancel",
                json=body,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_cancel_followup(followup_id, FollowUpCancelIn.model_validate(body), db=db)


def advance_followup_time_action(hours: int) -> dict[str, Any]:
    body = {"hours": hours}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/followups/advance-time",
                json=body,
                timeout=10.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_advance_followup_time(TimeAdvanceIn.model_validate(body), db=db)


def fetch_review_tickets() -> list[dict[str, Any]]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/reviews", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_list_review_tickets(db=db)


def assign_ticket_action(ticket_id: int, reviewer_name: str, accept_handover: bool, internal_note: str | None) -> dict[str, Any]:
    body = {"reviewer_name": reviewer_name, "accept_handover": accept_handover, "internal_note": internal_note}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/reviews/{ticket_id}/assign",
                json=body,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        try:
            return api_assign_ticket(ticket_id, TicketAssignIn.model_validate(body), db=db)
        except Exception as exc:
            return {"detail": str(exc)}


def resolve_ticket_action(ticket_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/reviews/{ticket_id}/resolve",
                json=payload,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        try:
            return api_resolve_ticket(ticket_id, TicketResolveIn.model_validate(payload), db=db)
        except Exception as exc:
            return {"detail": str(exc)}


def fetch_messages(lead_id: Optional[int] = None) -> list[dict[str, Any]]:
    params = {"lead_id": lead_id} if lead_id is not None else {}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/messages", params=params, timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_list_messages(lead_id=lead_id, db=db)


def send_comm_reply_action(lead_id: int, message: str, channel: str, provider: str, prompt_version: str) -> dict[str, Any]:
    body = {"lead_id": lead_id, "message": message, "channel": channel}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/messages/reply",
                json=body,
                params={"provider": provider, "prompt_version": prompt_version},
                timeout=20.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_communication_reply(
            CommunicationReplyIn.model_validate(body),
            provider=provider,
            prompt_version=prompt_version,
            db=db,
        )


def opt_out_lead_action(lead_id: int, reason: str) -> dict[str, Any]:
    body = {"reason": reason}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/leads/{lead_id}/opt-out",
                json=body,
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_opt_out_lead(lead_id, OptOutRequestIn.model_validate(body), db=db)


def fetch_failed_actions() -> list[dict[str, Any]]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.get(f"{settings.api_base_url.rstrip('/')}/api/actions/failed", timeout=3.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_list_failed_actions(db=db)


def retry_failed_action_call(action_id: int) -> dict[str, Any]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(
                f"{settings.api_base_url.rstrip('/')}/api/actions/{action_id}/retry",
                timeout=5.0,
            )
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_retry_failed_action(action_id, db=db)


def run_demo_mode_action(scenario: str, provider: str, prompt_version: str) -> dict[str, Any]:
    body = {"scenario": scenario, "provider": provider, "prompt_version": prompt_version}
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(f"{settings.api_base_url.rstrip('/')}/api/demo/run", json=body, timeout=30.0)
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_run_demo(DemoRunIn.model_validate(body), db=db)


def reset_demo_mode_action() -> dict[str, Any]:
    ok, _ = check_backend_health()
    if ok:
        try:
            r = _HTTP_SESSION.post(f"{settings.api_base_url.rstrip('/')}/api/demo/reset", timeout=5.0)
            return r.json()
        except Exception:
            pass
    with SessionLocal() as db:
        return api_reset_demo(db=db)

