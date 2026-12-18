"""Simulated Hot-lead consultation calendar, slot generation, booking, reschedule & cancel."""

import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Lead, Meeting, MeetingAvailability
from app.services.communication_service import resolve_channel_for_lead, send_simulated_message
from app.services.followup_service import cancel_pending_followups
from app.services.state_machine import LeadStatus
from app.services.status_service import change_lead_status, log_lead_activity


class BookingValidationError(ValueError):
    """Raised on invalid date, past slot, double-booking, or missing confirmation."""


def ensure_default_availability(db: Session) -> None:
    """Seed Mon-Sat working hours in Asia/Kolkata if MeetingAvailability is empty."""
    count = db.query(MeetingAvailability).count()
    if count > 0:
        return
    for dow in range(0, 6):  # Monday (0) through Saturday (5)
        db.add(
            MeetingAvailability(
                day_of_week=dow,
                start_hour=settings.calendar_work_start_hour,
                end_hour=settings.calendar_work_end_hour,
                slot_duration_minutes=settings.meeting_duration_minutes,
                timezone=settings.default_timezone,
                sales_rep=settings.default_sales_rep,
                is_active=True,
            )
        )
    db.commit()


def _local_now(tz_name: str) -> datetime:
    return datetime.now(ZoneInfo(tz_name))


def get_available_slots(
    db: Session,
    days_ahead: int = 5,
    max_slots: int = 12,
    tz_name: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Generate upcoming unbooked local calendar slots without inventing real external availability."""
    ensure_default_availability(db)
    tz = tz_name or settings.default_timezone
    now_local = _local_now(tz)

    rules = {
        r.day_of_week: r
        for r in db.query(MeetingAvailability).filter(MeetingAvailability.is_active.is_(True)).all()
    }
    booked_keys = {
        m.active_slot_key
        for m in db.query(Meeting).filter(Meeting.active_slot_key.is_not(None)).all()
    }

    slots: list[dict[str, Any]] = []
    for day_offset in range(0, days_ahead + 3):
        candidate_date = (now_local + timedelta(days=day_offset)).date()
        rule = rules.get(candidate_date.weekday())
        if rule is None:
            continue
        date_str = candidate_date.isoformat()
        step_minutes = max(15, rule.slot_duration_minutes)

        # Generate slots (default 10:00, 11:00, 14:00, 16:00 or every hour/half-hour in window)
        current_dt = datetime(
            candidate_date.year,
            candidate_date.month,
            candidate_date.day,
            rule.start_hour,
            0,
            tzinfo=ZoneInfo(tz),
        )
        end_dt = datetime(
            candidate_date.year,
            candidate_date.month,
            candidate_date.day,
            rule.end_hour,
            0,
            tzinfo=ZoneInfo(tz),
        )
        while current_dt < end_dt:
            # Skip past or imminent (<30 min) slots
            if current_dt > now_local + timedelta(minutes=30):
                time_str = current_dt.strftime("%H:%M")
                slot_key = f"{date_str}T{time_str}"
                if slot_key not in booked_keys:
                    slots.append(
                        {
                            "date": date_str,
                            "time": time_str,
                            "timezone": tz,
                            "duration_minutes": step_minutes,
                            "sales_rep": rule.sales_rep,
                            "slot_key": slot_key,
                            "label": f"{date_str} at {time_str} ({tz})",
                        }
                    )
                    if len(slots) >= max_slots:
                        return slots
            current_dt += timedelta(minutes=60 if step_minutes == 30 else step_minutes)
    return slots


def initiate_consultation_booking(
    db: Session,
    lead: Lead,
    trigger_key: str,
    simulate_failure: bool = False,
) -> dict[str, Any]:
    """Send personalized Hot-lead consultation invitation with real local calendar slots."""
    slots = get_available_slots(db, days_ahead=5, max_slots=3)
    customer_name = lead.full_name or "there"
    req_text = lead.latest_service_requirement or "project"
    channel = resolve_channel_for_lead(lead)

    slot_lines = "\n".join(
        f"  {idx}. {s['date']} at {s['time']} {s['timezone']} ({s['duration_minutes']} min)"
        for idx, s in enumerate(slots, start=1)
    )
    message = (
        f"Hello {customer_name}, thank you for sharing your {req_text} requirements. "
        f"Would you like to schedule a consultation with our team ({settings.default_sales_rep})?\n"
        f"Available simulated consultation slots:\n{slot_lines}\n"
        f"Please reply with your preferred slot number (or date & time) and platform (Google Meet or Microsoft Teams)."
    )

    msg = send_simulated_message(
        db=db,
        lead=lead,
        message_content=message,
        template_version="hot_booking_invite_v1",
        idempotency_key=f"{trigger_key}:booking_invite",
        message_type="booking_invitation",
        channel_override=channel,
        simulate_failure=simulate_failure,
    )

    if msg.delivery_status == "Delivered":
        if lead.status != LeadStatus.AWAITING_BOOKING.value:
            change_lead_status(
                db,
                lead,
                LeadStatus.AWAITING_BOOKING,
                "Initiated simulated Hot-lead consultation booking conversation.",
                actor="booking_agent",
                action_name="BOOKING_INVITATION_SENT",
            )
    elif msg.delivery_status == "Failed":
        change_lead_status(
            db,
            lead,
            LeadStatus.PROCESSING_ERROR,
            "Consultation invitation delivery failed; queued in failed_actions.",
            actor="booking_agent",
            action_name="BOOKING_INVITATION_FAILED",
        )

    return {
        "status": msg.delivery_status.lower(),
        "message_uid": msg.message_uid,
        "slots_offered": slots,
    }


def _validate_slot_request(
    db: Session,
    meeting_date: str,
    meeting_time: str,
    tz_name: str,
    exclude_meeting_id: Optional[int] = None,
) -> str:
    """Validate date/time format, ensure not in the past, and verify slot availability."""
    ensure_default_availability(db)
    try:
        dt_local = datetime.strptime(f"{meeting_date} {meeting_time}", "%Y-%m-%d %H:%M").replace(
            tzinfo=ZoneInfo(tz_name)
        )
    except ValueError as exc:
        raise BookingValidationError(f"Invalid meeting date/time '{meeting_date} {meeting_time}': {exc}") from exc

    if dt_local <= _local_now(tz_name):
        raise BookingValidationError("Cannot book a consultation slot in the past.")

    rule = (
        db.query(MeetingAvailability)
        .filter(
            MeetingAvailability.day_of_week == dt_local.weekday(),
            MeetingAvailability.is_active.is_(True),
        )
        .first()
    )
    if rule is None:
        raise BookingValidationError(f"No working hours configured on {dt_local.strftime('%A')}.")

    if dt_local.hour < rule.start_hour or dt_local.hour >= rule.end_hour:
        raise BookingValidationError(
            f"Requested time {meeting_time} is outside working hours ({rule.start_hour:02d}:00–{rule.end_hour:02d}:00 {tz_name})."
        )

    slot_key = f"{meeting_date}T{meeting_time}"
    conflict_q = db.query(Meeting).filter(Meeting.active_slot_key == slot_key)
    if exclude_meeting_id is not None:
        conflict_q = conflict_q.filter(Meeting.id != exclude_meeting_id)
    if conflict_q.first() is not None:
        raise BookingValidationError(f"Slot {meeting_date} {meeting_time} ({tz_name}) is already booked.")

    return slot_key


def book_meeting(
    db: Session,
    lead_id: int,
    meeting_date: str,
    meeting_time: str,
    platform: str = "Google Meet",
    timezone_name: Optional[str] = None,
    sales_rep: Optional[str] = None,
    notes: Optional[str] = None,
    customer_confirmed: bool = True,
    idempotency_key: Optional[str] = None,
) -> Meeting:
    """Confirm and reserve a simulated consultation slot atomically in SQLite."""
    if not customer_confirmed:
        raise BookingValidationError("Booking requires explicit customer confirmation before saving.")

    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"Lead #{lead_id} not found.")
    if lead.opted_out or lead.status == LeadStatus.OPTED_OUT.value:
        raise BookingValidationError("Cannot book a meeting for an opted-out lead.")
    if lead.prompt_injection_detected and not lead.human_review_resolved:
        raise BookingValidationError("Cannot auto-book meeting while prompt injection flag is unresolved.")

    if idempotency_key:
        existing = db.query(Meeting).filter(Meeting.idempotency_key == idempotency_key).first()
        if existing is not None:
            return existing

    tz = timezone_name or settings.default_timezone
    slot_key = _validate_slot_request(db, meeting_date, meeting_time, tz)

    ref = f"SIM-MEET-{uuid.uuid4().hex[:8].upper()}"
    meeting = Meeting(
        lead_id=lead.id,
        booking_reference=ref,
        meeting_date=meeting_date,
        meeting_time=meeting_time,
        timezone=tz,
        platform=platform,
        duration_minutes=settings.meeting_duration_minutes,
        sales_rep=sales_rep or settings.default_sales_rep,
        status="CONFIRMED",
        active_slot_key=slot_key,
        is_simulated=True,
        notes=notes or "Simulated consultation booking (no real external calendar invite sent).",
        idempotency_key=idempotency_key,
    )
    db.add(meeting)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise BookingValidationError(f"Double-booking prevented for slot {slot_key}.") from exc

    # Cancel any pending follow-ups once a meeting is booked
    cancel_pending_followups(db, lead.id, "Consultation meeting booked")

    change_lead_status(
        db,
        lead,
        LeadStatus.MEETING_BOOKED,
        f"Simulated consultation confirmed ({ref}) on {meeting_date} {meeting_time} {tz} via {platform}.",
        actor="booking_agent",
        action_name="MEETING_BOOKED",
    )

    customer_name = lead.full_name or "there"
    confirmation_text = (
        f"[SIMULATED BOOKING CONFIRMATION] Hello {customer_name}, your simulated consultation is confirmed!\n"
        f"- Booking Reference: {ref}\n"
        f"- Date & Time: {meeting_date} at {meeting_time} ({tz})\n"
        f"- Duration: {meeting.duration_minutes} minutes\n"
        f"- Platform: {platform} (simulated — no real invite/URL generated)\n"
        f"- Representative: {meeting.sales_rep}"
    )
    send_simulated_message(
        db=db,
        lead=lead,
        message_content=confirmation_text,
        template_version="booking_confirmed_v1",
        idempotency_key=f"meeting_confirm:{ref}",
        message_type="booking_confirmation",
        bypass_rate_limit=True,
    )
    db.commit()
    db.refresh(meeting)
    return meeting


def reschedule_meeting(
    db: Session,
    meeting_id: int,
    new_date: str,
    new_time: str,
    platform: Optional[str] = None,
    reason: str = "Customer requested reschedule",
) -> Meeting:
    """Reschedule an active simulated meeting while preventing past/double bookings."""
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise LookupError(f"Meeting #{meeting_id} not found.")
    if meeting.status == "CANCELLED":
        raise BookingValidationError("Cannot reschedule a cancelled meeting.")

    new_slot_key = _validate_slot_request(
        db, new_date, new_time, meeting.timezone, exclude_meeting_id=meeting.id
    )
    old_slot = f"{meeting.meeting_date} {meeting.meeting_time}"
    meeting.meeting_date = new_date
    meeting.meeting_time = new_time
    meeting.active_slot_key = new_slot_key
    if platform:
        meeting.platform = platform
    meeting.status = "RESCHEDULED"
    meeting.notes = f"{meeting.notes or ''} | Rescheduled from {old_slot}: {reason}".strip(" |")

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise BookingValidationError(f"Double-booking prevented for slot {new_slot_key}.") from exc

    log_lead_activity(
        db,
        meeting.lead_id,
        "booking_agent",
        "MEETING_RESCHEDULED",
        f"Rescheduled {meeting.booking_reference} from {old_slot} to {new_date} {new_time} ({meeting.platform}). Reason: {reason}",
    )
    db.commit()
    db.refresh(meeting)
    return meeting


def cancel_meeting(db: Session, meeting_id: int, reason: str = "Cancelled by request") -> Meeting:
    """Cancel a simulated meeting and release its calendar slot lock."""
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise LookupError(f"Meeting #{meeting_id} not found.")
    meeting.status = "CANCELLED"
    meeting.active_slot_key = None
    meeting.notes = f"{meeting.notes or ''} | Cancelled: {reason}".strip(" |")

    lead = db.get(Lead, meeting.lead_id)
    if lead and lead.status == LeadStatus.MEETING_BOOKED.value:
        change_lead_status(
            db,
            lead,
            LeadStatus.AWAITING_BOOKING,
            f"Meeting {meeting.booking_reference} cancelled ({reason}). Slot released.",
            actor="booking_agent",
            action_name="MEETING_CANCELLED",
        )
    else:
        log_lead_activity(
            db,
            meeting.lead_id,
            "booking_agent",
            "MEETING_CANCELLED",
            f"Cancelled meeting {meeting.booking_reference}: {reason}",
        )
    db.commit()
    db.refresh(meeting)
    return meeting


def try_handle_booking_reply(db: Session, lead: Lead, message: str) -> Optional[dict[str, Any]]:
    """Handle conversational booking confirmation when lead is in AWAITING_BOOKING."""
    if lead.status != LeadStatus.AWAITING_BOOKING.value:
        return None
    if lead.opted_out or lead.prompt_injection_detected:
        return None

    lower = message.lower().strip()
    available = get_available_slots(db, days_ahead=5, max_slots=5)
    if not available:
        return None

    platform = "Microsoft Teams" if "teams" in lower else "Google Meet"
    chosen_slot: Optional[dict[str, Any]] = None

    # Check explicit YYYY-MM-DD and HH:MM
    date_m = re.search(r"(\d{4}-\d{2}-\d{2})", message)
    time_m = re.search(r"\b(\d{2}:\d{2})\b", message)
    if date_m and time_m:
        chosen_slot = {
            "date": date_m.group(1),
            "time": time_m.group(1),
        }
    else:
        # Check slot selection number ("slot 1", "option 2", or standalone "1")
        idx_m = re.search(r"\b(?:slot|option|#)?\s*([1-5])\b", lower)
        if idx_m:
            idx = int(idx_m.group(1)) - 1
            if 0 <= idx < len(available):
                chosen_slot = available[idx]

    # Customer explicitly confirmed slot & wants to book
    if chosen_slot is not None:
        meeting = book_meeting(
            db=db,
            lead_id=lead.id,
            meeting_date=chosen_slot["date"],
            meeting_time=chosen_slot["time"],
            platform=platform,
            customer_confirmed=True,
            idempotency_key=f"reply_book:{lead.id}:{chosen_slot['date']}T{chosen_slot['time']}",
        )
        return {
            "booking_action": "confirmed",
            "meeting_id": meeting.id,
            "booking_reference": meeting.booking_reference,
            "meeting_date": meeting.meeting_date,
            "meeting_time": meeting.meeting_time,
            "timezone": meeting.timezone,
            "platform": meeting.platform,
        }

    # Customer said "Yes" / "Sure" without choosing a slot yet -> prompt with numbered slots
    if re.search(r"\b(yes|sure|ok|okay|book|schedule|interested|confirm)\b", lower):
        slot_lines = "\n".join(
            f"  {idx}. {s['date']} at {s['time']} {s['timezone']}"
            for idx, s in enumerate(available[:3], start=1)
        )
        prompt_msg = (
            f"Please select one of the available simulated consultation slots:\n{slot_lines}\n"
            "Reply with the slot number (e.g., 'Slot 1') and platform ('Google Meet' or 'Microsoft Teams')."
        )
        send_simulated_message(
            db=db,
            lead=lead,
            message_content=prompt_msg,
            template_version="booking_slot_prompt_v1",
            idempotency_key=f"slot_prompt:{lead.id}:{lead.automated_messages_sent + 1}",
            message_type="booking_slot_prompt",
        )
        db.commit()
        return {"booking_action": "slots_prompted", "slots_offered": available[:3]}

    return None
