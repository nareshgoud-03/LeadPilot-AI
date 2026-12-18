"""Warm lead personalized follow-up scheduler, templates, cancellation, and time simulation."""

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import FollowUp, Lead, ScheduledAction, utc_now
from app.services.communication_service import resolve_channel_for_lead, send_simulated_message
from app.services.state_machine import LeadStatus
from app.services.status_service import change_lead_status, log_lead_activity


FOLLOWUP_TEMPLATES: dict[int, tuple[str, str]] = {
    1: (
        "followup_v1_initial",
        (
            "Hello {customer_name}, thank you for your interest in our {service_name} services. "
            "{missing_prompt}Our team would be glad to help you take the next step—reply anytime with details."
        ),
    ),
    2: (
        "followup_v1_24h",
        (
            "Hi {customer_name}, following up on your {service_name} enquiry. "
            "Whenever convenient, let us know {missing_short}so we can prepare tailored options for you."
        ),
    ),
    3: (
        "followup_v1_72h_final",
        (
            "Hello {customer_name}, this is our final check-in regarding your {service_name} enquiry. "
            "If your plans change or you would like to continue later, just reply here anytime."
        ),
    ),
}


def render_followup_message(lead: Lead, sequence_number: int) -> tuple[str, str]:
    """Render an approved template using validated CRM fields only (never fabricating claims)."""
    template_ver, template_str = FOLLOWUP_TEMPLATES.get(sequence_number, FOLLOWUP_TEMPLATES[3])
    customer_name = lead.full_name or "there"
    service_name = lead.latest_service_requirement or "technology services"

    missing_items: list[str] = []
    if lead.qualifications:
        latest_q = lead.qualifications[-1]
        missing_items = json.loads(latest_q.missing_information_json or "[]")

    readable_missing = [m.replace("_", " ") for m in missing_items if m != "contact_details"]
    if readable_missing:
        joined = " and ".join(readable_missing[:2])
        missing_prompt = f"Could you share your {joined} so our team can understand your requirements better? "
        missing_short = f"your {joined} "
    else:
        missing_prompt = "Could you share any additional requirements or preferred next steps? "
        missing_short = "your preferred next steps "

    message = template_str.format(
        customer_name=customer_name,
        service_name=service_name,
        missing_prompt=missing_prompt,
        missing_short=missing_short,
    )
    return template_ver, message


def cancel_pending_followups(db: Session, lead_id: int, reason: str) -> int:
    """Immediately cancel all pending FollowUp and ScheduledAction records for a lead."""
    cancelled_count = 0
    pending_followups = (
        db.query(FollowUp)
        .filter(FollowUp.lead_id == lead_id, FollowUp.status == "SCHEDULED")
        .all()
    )
    for fu in pending_followups:
        fu.status = "CANCELLED"
        fu.cancelled_reason = reason
        cancelled_count += 1

    pending_jobs = (
        db.query(ScheduledAction)
        .filter(
            ScheduledAction.lead_id == lead_id,
            ScheduledAction.action_type == "SEND_FOLLOWUP",
            ScheduledAction.status == "PENDING",
        )
        .all()
    )
    for job in pending_jobs:
        job.status = "CANCELLED"
        job.last_error = reason

    if cancelled_count > 0:
        log_lead_activity(
            db,
            lead_id,
            "followup_agent",
            "FOLLOWUPS_CANCELLED",
            f"Cancelled {cancelled_count} scheduled follow-up(s): {reason}",
        )
    return cancelled_count


def _can_send_proactive_followup(db: Session, lead: Lead) -> tuple[bool, Optional[str]]:
    """Verify stop conditions before executing a proactive follow-up."""
    if lead.opted_out or lead.status == LeadStatus.OPTED_OUT.value:
        return False, "Customer opted out"
    if lead.needs_human_review or lead.status == LeadStatus.HANDED_OVER.value:
        return False, "Lead is in human review"
    if lead.status in {LeadStatus.CLOSED.value, LeadStatus.MEETING_BOOKED.value, LeadStatus.CONVERTED.value}:
        return False, f"Lead status is {lead.status}"
    if lead.automated_messages_sent >= settings.max_automated_messages_per_lead:
        return False, f"Reached max automated message limit ({settings.max_automated_messages_per_lead})"
    sent_followups = (
        db.query(FollowUp)
        .filter(FollowUp.lead_id == lead.id, FollowUp.status == "SENT")
        .count()
    )
    if sent_followups >= settings.max_proactive_followups_per_lead:
        return False, f"Reached max proactive follow-ups ({settings.max_proactive_followups_per_lead})"
    return True, None


def schedule_and_execute_warm_followups(
    db: Session,
    lead: Lead,
    trigger_key: str,
    simulate_failure: bool = False,
) -> dict[str, Any]:
    """Send initial Warm follow-up immediately and schedule 24h & 72h follow-up jobs."""
    allowed, block_reason = _can_send_proactive_followup(db, lead)
    if not allowed:
        return {"status": "skipped", "reason": block_reason, "followup_id": None}

    channel = resolve_channel_for_lead(lead)
    now = utc_now()

    # 1. Immediate initial follow-up (sequence 1)
    scope = f"lead:{lead.id}" if trigger_key.startswith("route:event:") else trigger_key
    idem_1 = f"{scope}:followup:1"
    existing_1 = db.query(FollowUp).filter(FollowUp.idempotency_key == idem_1).first()
    if existing_1 is not None:
        return {
            "status": "idempotent_skip",
            "followup_id": existing_1.id,
            "message_uid": None,
        }

    tpl_ver_1, body_1 = render_followup_message(lead, 1)
    msg = send_simulated_message(
        db=db,
        lead=lead,
        message_content=body_1,
        template_version=tpl_ver_1,
        idempotency_key=f"{idem_1}:msg",
        message_type="warm_followup_1",
        channel_override=channel,
        simulate_failure=simulate_failure,
    )

    fu_1_status = "SENT" if msg.delivery_status == "Delivered" else ("BLOCKED" if msg.delivery_status == "Blocked" else "FAILED")
    fu_1 = FollowUp(
        lead_id=lead.id,
        sequence_number=1,
        channel=channel,
        template_version=tpl_ver_1,
        message_content=body_1,
        status=fu_1_status,
        scheduled_for=now,
        sent_at=now if fu_1_status == "SENT" else None,
        idempotency_key=idem_1,
    )
    db.add(fu_1)
    db.flush()

    # 2. Schedule follow-up 2 (+24h) and follow-up 3 (+72h) persistently
    schedule_offsets = [
        (2, timedelta(hours=settings.followup_second_delay_hours)),
        (3, timedelta(hours=settings.followup_final_delay_hours)),
    ]
    for seq, delta in schedule_offsets:
        if seq > settings.max_proactive_followups_per_lead:
            continue
        idem_seq = f"{trigger_key}:followup:{seq}"
        if db.query(FollowUp).filter(FollowUp.idempotency_key == idem_seq).first() is not None:
            continue
        tpl_ver, body = render_followup_message(lead, seq)
        due_at = now + delta
        fu = FollowUp(
            lead_id=lead.id,
            sequence_number=seq,
            channel=channel,
            template_version=tpl_ver,
            message_content=body,
            status="SCHEDULED",
            scheduled_for=due_at,
            idempotency_key=idem_seq,
        )
        db.add(fu)
        db.flush()
        db.add(
            ScheduledAction(
                lead_id=lead.id,
                action_type="SEND_FOLLOWUP",
                payload_json=json.dumps({"followup_id": fu.id, "sequence_number": seq}),
                scheduled_for=due_at,
                status="PENDING",
                idempotency_key=f"sched:{idem_seq}",
            )
        )

    if fu_1_status == "SENT" and lead.status != LeadStatus.FOLLOW_UP_SENT.value:
        change_lead_status(
            db,
            lead,
            LeadStatus.FOLLOW_UP_SENT,
            "Sent initial Warm personalized follow-up and scheduled 24h/72h reminders.",
            actor="followup_agent",
            action_name="WARM_FOLLOWUP_SENT",
        )
    elif fu_1_status == "FAILED":
        change_lead_status(
            db,
            lead,
            LeadStatus.PROCESSING_ERROR,
            "Initial Warm follow-up delivery failed after retries; queued in failed_actions.",
            actor="followup_agent",
            action_name="WARM_FOLLOWUP_FAILED",
        )

    return {
        "status": fu_1_status.lower(),
        "followup_id": fu_1.id,
        "message_uid": msg.message_uid,
        "delivery_status": msg.delivery_status,
    }


def _execute_scheduled_followup_job(db: Session, job: ScheduledAction) -> dict[str, Any]:
    """Execute one due ScheduledAction follow-up job safely and idempotently."""
    payload = json.loads(job.payload_json or "{}")
    fu = db.get(FollowUp, payload.get("followup_id"))
    lead = db.get(Lead, job.lead_id)

    if lead is None or fu is None:
        job.status = "CANCELLED"
        job.last_error = "Missing lead or follow-up record"
        return {"job_id": job.id, "outcome": "cancelled"}

    if fu.status != "SCHEDULED":
        job.status = "CANCELLED"
        job.last_error = f"FollowUp already {fu.status}"
        return {"job_id": job.id, "outcome": "already_processed"}

    allowed, block_reason = _can_send_proactive_followup(db, lead)
    if not allowed:
        fu.status = "CANCELLED"
        fu.cancelled_reason = block_reason
        job.status = "CANCELLED"
        job.last_error = block_reason
        return {"job_id": job.id, "lead_id": lead.id, "outcome": "cancelled", "reason": block_reason}

    msg = send_simulated_message(
        db=db,
        lead=lead,
        message_content=fu.message_content,
        template_version=fu.template_version,
        idempotency_key=f"{fu.idempotency_key}:msg",
        message_type=f"warm_followup_{fu.sequence_number}",
        channel_override=fu.channel,
    )
    now = utc_now()
    if msg.delivery_status == "Delivered":
        fu.status = "SENT"
        fu.sent_at = now
        job.status = "EXECUTED"
        job.executed_at = now
        if lead.status != LeadStatus.FOLLOW_UP_SENT.value:
            change_lead_status(
                db,
                lead,
                LeadStatus.FOLLOW_UP_SENT,
                f"Executed scheduled Warm follow-up #{fu.sequence_number}.",
                actor="followup_scheduler",
                action_name="SCHEDULED_FOLLOWUP_EXECUTED",
            )
        return {"job_id": job.id, "lead_id": lead.id, "followup_id": fu.id, "outcome": "sent"}

    if msg.delivery_status == "Blocked":
        fu.status = "BLOCKED"
        fu.cancelled_reason = msg.failure_reason
        job.status = "CANCELLED"
        job.last_error = msg.failure_reason
        return {"job_id": job.id, "lead_id": lead.id, "outcome": "blocked", "reason": msg.failure_reason}

    fu.status = "FAILED"
    job.status = "FAILED"
    job.attempts += 1
    job.last_error = msg.failure_reason
    return {"job_id": job.id, "lead_id": lead.id, "outcome": "failed", "reason": msg.failure_reason}


def advance_simulated_time(db: Session, hours: int) -> dict[str, Any]:
    """Simulate advancing time by `hours`, executing all follow-ups that become due."""
    simulated_now = utc_now() + timedelta(hours=hours)
    due_jobs = (
        db.query(ScheduledAction)
        .filter(
            ScheduledAction.action_type == "SEND_FOLLOWUP",
            ScheduledAction.status == "PENDING",
        )
        .order_by(ScheduledAction.scheduled_for.asc())
        .all()
    )

    executed: list[dict[str, Any]] = []
    for job in due_jobs:
        sched = job.scheduled_for
        if sched.tzinfo is None:
            sched = sched.replace(tzinfo=timezone.utc)
        if sched <= simulated_now:
            res = _execute_scheduled_followup_job(db, job)
            executed.append(res)

    db.commit()
    return {
        "simulated_hours_advanced": hours,
        "simulated_cutoff_utc": simulated_now.isoformat(),
        "jobs_processed": len(executed),
        "results": executed,
    }


def recover_pending_scheduled_actions(db: Session) -> dict[str, Any]:
    """Execute any overdue persistent ScheduledAction jobs (restart recovery)."""
    now = utc_now()
    pending = (
        db.query(ScheduledAction)
        .filter(
            ScheduledAction.action_type == "SEND_FOLLOWUP",
            ScheduledAction.status == "PENDING",
        )
        .order_by(ScheduledAction.scheduled_for.asc())
        .all()
    )
    recovered: list[dict[str, Any]] = []
    for job in pending:
        sched = job.scheduled_for
        if sched.tzinfo is None:
            sched = sched.replace(tzinfo=timezone.utc)
        if sched <= now:
            recovered.append(_execute_scheduled_followup_job(db, job))
    db.commit()
    return {"recovered_count": len(recovered), "results": recovered}


def cancel_followup_by_id(db: Session, followup_id: int, reason: str) -> dict[str, Any]:
    """Cancel a single scheduled follow-up by ID."""
    fu = db.get(FollowUp, followup_id)
    if fu is None:
        raise LookupError(f"FollowUp #{followup_id} not found.")
    if fu.status != "SCHEDULED":
        return {"status": "not_scheduled", "followup_id": fu.id, "current_status": fu.status}

    fu.status = "CANCELLED"
    fu.cancelled_reason = reason
    jobs = (
        db.query(ScheduledAction)
        .filter(
            ScheduledAction.lead_id == fu.lead_id,
            ScheduledAction.action_type == "SEND_FOLLOWUP",
            ScheduledAction.status == "PENDING",
        )
        .all()
    )
    for job in jobs:
        payload = json.loads(job.payload_json or "{}")
        if payload.get("followup_id") == fu.id:
            job.status = "CANCELLED"
            job.last_error = reason

    log_lead_activity(
        db,
        fu.lead_id,
        "operator",
        "FOLLOWUP_CANCELLED",
        f"Cancelled FollowUp #{fu.id}: {reason}",
    )
    db.commit()
    return {"status": "cancelled", "followup_id": fu.id, "lead_id": fu.lead_id}
