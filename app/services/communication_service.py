"""Centralized simulated Communication Center with consent checks, retries, and failure queue."""

import json
import time
import uuid
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    CommunicationPreference,
    ErrorQueue,
    FailedAction,
    Lead,
    OutboundMessage,
    ConversationMessage,
    utc_now,
)
from app.services.status_service import log_lead_activity
from app.utils.pii import mask_pii_text


class SimulatedDeliveryError(RuntimeError):
    """Raised when a simulated channel transport experiences a delivery error."""


def resolve_channel_for_lead(lead: Lead) -> str:
    """Choose an appropriate simulated communication channel from lead preferences/profile."""
    pref = lead.preferred_contact_method or ""
    lower = pref.lower()
    if "whatsapp" in lower:
        return "WhatsApp"
    if "instagram" in lower or lead.primary_source == "instagram":
        if lead.email and "email" in lower:
            return "Email"
        return "Instagram DM"
    if lead.email:
        return "Email"
    return "Website Chat"


def get_or_create_preference(db: Session, lead: Lead) -> CommunicationPreference:
    """Ensure a CommunicationPreference row exists for the given lead."""
    pref = (
        db.query(CommunicationPreference)
        .filter(CommunicationPreference.lead_id == lead.id)
        .first()
    )
    if pref is None:
        pref = CommunicationPreference(
            lead_id=lead.id,
            preferred_channel=resolve_channel_for_lead(lead),
            consent_granted=not lead.opted_out,
            opted_out=lead.opted_out,
        )
        db.add(pref)
        db.flush()
    return pref


def send_simulated_message(
    db: Session,
    lead: Lead,
    message_content: str,
    template_version: str,
    idempotency_key: str,
    message_type: str = "automated_outreach",
    channel_override: Optional[str] = None,
    transport_fn: Optional[Callable[[str, str], None]] = None,
    simulate_failure: bool = False,
    bypass_rate_limit: bool = False,
) -> OutboundMessage:
    """Send a simulated outbound message with idempotency, consent/limit rechecks, and 3x backoff retries."""
    existing = (
        db.query(OutboundMessage)
        .filter(OutboundMessage.idempotency_key == idempotency_key)
        .first()
    )
    if existing is not None:
        return existing

    channel = channel_override or resolve_channel_for_lead(lead)
    pref = get_or_create_preference(db, lead)
    uid = f"MSG-{uuid.uuid4().hex[:10].upper()}"

    # 1. Recheck opt-out & consent immediately before delivery
    if lead.opted_out or pref.opted_out or not pref.consent_granted or lead.status == "OPTED_OUT":
        msg = OutboundMessage(
            message_uid=uid,
            lead_id=lead.id,
            channel=channel,
            direction="outbound",
            message_content=message_content,
            template_version=template_version,
            delivery_status="Blocked",
            failure_reason="Blocked: customer opted out or consent withdrawn.",
            is_simulated=True,
            idempotency_key=idempotency_key,
        )
        db.add(msg)
        db.flush()
        log_lead_activity(
            db,
            lead.id,
            "communication_center",
            "MESSAGE_BLOCKED_OPT_OUT",
            f"Outbound message {uid} blocked due to opt-out/consent.",
        )
        return msg

    # 2. Recheck closed status
    if lead.status == "CLOSED":
        msg = OutboundMessage(
            message_uid=uid,
            lead_id=lead.id,
            channel=channel,
            direction="outbound",
            message_content=message_content,
            template_version=template_version,
            delivery_status="Cancelled",
            failure_reason="Cancelled: lead is closed.",
            is_simulated=True,
            idempotency_key=idempotency_key,
        )
        db.add(msg)
        db.flush()
        return msg

    # 3. Recheck total automated message limit
    if not bypass_rate_limit and lead.automated_messages_sent >= settings.max_automated_messages_per_lead:
        msg = OutboundMessage(
            message_uid=uid,
            lead_id=lead.id,
            channel=channel,
            direction="outbound",
            message_content=message_content,
            template_version=template_version,
            delivery_status="Blocked",
            failure_reason=(
                f"Blocked: reached max automated message limit ({settings.max_automated_messages_per_lead})."
            ),
            is_simulated=True,
            idempotency_key=idempotency_key,
        )
        db.add(msg)
        db.flush()
        log_lead_activity(
            db,
            lead.id,
            "communication_center",
            "MESSAGE_BLOCKED_RATE_LIMIT",
            f"Outbound message {uid} blocked at limit {settings.max_automated_messages_per_lead}.",
        )
        return msg

    # 4. Attempt simulated delivery with up to 3 attempts & exponential backoff
    max_attempts = max(1, settings.delivery_max_retries)
    backoff = settings.delivery_retry_backoff_seconds
    last_error: Optional[str] = None
    attempts_used = 0

    for attempt in range(1, max_attempts + 1):
        attempts_used = attempt
        try:
            if simulate_failure:
                raise SimulatedDeliveryError(f"Simulated transport outage on {channel} (attempt {attempt}).")
            if transport_fn is not None:
                transport_fn(channel, message_content)
            last_error = None
            break
        except Exception as exc:
            last_error = str(exc)
            if attempt < max_attempts and backoff > 0:
                time.sleep(backoff * (2 ** (attempt - 1)))

    if last_error is None:
        now = utc_now()
        msg = OutboundMessage(
            message_uid=uid,
            lead_id=lead.id,
            channel=channel,
            direction="outbound",
            message_content=message_content,
            template_version=template_version,
            delivery_status="Delivered",
            scheduled_timestamp=now,
            sent_timestamp=now,
            retry_count=attempts_used - 1,
            is_simulated=True,
            idempotency_key=idempotency_key,
        )
        db.add(msg)
        db.add(
            ConversationMessage(
                lead_id=lead.id,
                direction="outbound",
                channel=channel,
                sender_role="ai_agent",
                message_type=message_type,
                message_text=f"[SIMULATED {channel}] {message_content}",
            )
        )
        lead.automated_messages_sent += 1
        db.flush()
        log_lead_activity(
            db,
            lead.id,
            "communication_center",
            "SIMULATED_MESSAGE_DELIVERED",
            f"Delivered simulated {channel} message {uid} (template={template_version}, attempts={attempts_used}).",
        )
        return msg

    # 5. Unresolved failure -> mark Failed + enqueue in FailedAction & ErrorQueue
    msg = OutboundMessage(
        message_uid=uid,
        lead_id=lead.id,
        channel=channel,
        direction="outbound",
        message_content=message_content,
        template_version=template_version,
        delivery_status="Failed",
        retry_count=attempts_used,
        failure_reason=last_error,
        is_simulated=True,
        idempotency_key=idempotency_key,
    )
    db.add(msg)
    db.flush()

    failed = FailedAction(
        lead_id=lead.id,
        action_type="SEND_SIMULATED_MESSAGE",
        channel=channel,
        payload_json=json.dumps(
            {
                "outbound_message_id": msg.id,
                "message_uid": uid,
                "message_content": mask_pii_text(message_content),
                "template_version": template_version,
                "message_type": message_type,
            },
            ensure_ascii=False,
        ),
        error_message=last_error,
        retry_count=attempts_used,
        status="FAILED",
        idempotency_key=idempotency_key,
    )
    db.add(failed)
    db.add(
        ErrorQueue(
            lead_id=lead.id,
            source=lead.primary_source,
            external_event_id=uid,
            stage="outbound_delivery",
            error_type="DeliveryFailureError",
            error_message=last_error,
            raw_payload_masked=mask_pii_text(message_content),
            attempts=attempts_used,
        )
    )
    db.flush()
    log_lead_activity(
        db,
        lead.id,
        "communication_center",
        "MESSAGE_DELIVERY_FAILED",
        f"Failed to deliver {uid} on {channel} after {attempts_used} attempts: {last_error}",
    )
    return msg


def retry_failed_action(db: Session, action_id: int) -> dict[str, Any]:
    """Manually retry a FailedAction item and mark it resolved on success."""
    failed = db.get(FailedAction, action_id)
    if failed is None:
        raise LookupError(f"FailedAction #{action_id} not found.")
    if failed.status != "FAILED":
        return {"status": "already_resolved", "action_id": failed.id}

    lead = db.get(Lead, failed.lead_id)
    if lead is None:
        raise LookupError(f"Lead #{failed.lead_id} not found.")

    payload = json.loads(failed.payload_json or "{}")
    msg_id = payload.get("outbound_message_id")
    msg = db.get(OutboundMessage, msg_id) if msg_id else None

    pref = get_or_create_preference(db, lead)
    if lead.opted_out or pref.opted_out or not pref.consent_granted:
        failed.status = "RESOLVED"
        failed.resolved_at = utc_now()
        if msg:
            msg.delivery_status = "Blocked"
        db.commit()
        return {"status": "blocked_opt_out", "action_id": failed.id, "lead_id": lead.id}

    if (msg is None or msg.delivery_status != "Failed"
            or lead.status in {"CLOSED", "HANDED_OVER", "OPTED_OUT", "MEETING_BOOKED", "PARKED"}
            or lead.automated_messages_sent >= settings.max_automated_messages_per_lead):
        return {"status": "blocked_by_policy", "action_id": failed.id}
    now = utc_now()
    if msg is not None:
        msg.delivery_status = "Delivered"
        msg.sent_timestamp = now
        msg.failure_reason = None
        db.add(
            ConversationMessage(
                lead_id=lead.id,
                direction="outbound",
                channel=msg.channel,
                sender_role="ai_agent",
                message_type=payload.get("message_type", "automated_retry"),
                message_text=f"[SIMULATED {msg.channel} - RETRIED] {msg.message_content}",
            )
        )
        lead.automated_messages_sent += 1

    failed.status = "RETRIED_SUCCESS"
    failed.resolved_at = now

    # Mark matching ErrorQueue entry resolved if present
    if msg is not None:
        err_rows = (
            db.query(ErrorQueue)
            .filter(ErrorQueue.external_event_id == msg.message_uid, ErrorQueue.resolved.is_(False))
            .all()
        )
        for er in err_rows:
            er.resolved = True

    log_lead_activity(
        db,
        lead.id,
        "operator",
        "FAILED_ACTION_RETRIED_SUCCESS",
        f"Manually retried FailedAction #{failed.id} successfully.",
    )
    db.commit()
    return {
        "status": "retried_success",
        "action_id": failed.id,
        "lead_id": lead.id,
        "message_uid": msg.message_uid if msg else None,
    }
