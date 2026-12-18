"""End-to-end Phase 2 pipeline: Capture -> Deduplicate -> Guardrails -> Qualify -> Store."""

import json
import uuid
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents.scoring_agent import ScoringAgent
from app.config import settings
from app.db.models import (
    ActivityLog,
    AuditLog,
    ConversationMessage,
    ErrorQueue,
    IncomingEvent,
    Lead,
    LeadScore,
    OutboundMessage,
    QualificationResult,
    utc_now,
)
from app.llm.qualification_agent import (
    QualificationAgent,
    QualificationExecutionResult,
    QualificationExhaustedError,
)
from app.schemas.lead import HumanReviewActionIn, LeadReplyIn, NormalizedLeadEvent
from app.schemas.qualification import QualificationOutput
from app.schemas.scoring import ScoringResultOut
from app.services.booking_service import try_handle_booking_reply
from app.services.dedup import (
    find_existing_incoming_event,
    find_existing_lead_by_identities,
    register_lead_identities,
    resolve_lead_for_event,
)
from app.services.followup_service import cancel_pending_followups
from app.services.guardrails import GuardrailReport, evaluate_guardrails
from app.services.handover_service import create_human_review_ticket
from app.services.normalization import normalize_email, normalize_phone
from app.services.routing_engine import execute_routing_for_lead
from app.services.state_machine import LeadStatus, transition_lead_status
from app.services.status_service import change_lead_status
from app.utils.pii import mask_payload_json, mask_pii_text


class LeadNotFoundError(LookupError):
    """Raised when a requested lead ID does not exist."""


def _record_activity(
    db: Session,
    lead_id: int,
    actor: str,
    action: str,
    from_status: Optional[str],
    to_status: Optional[str],
    details: str,
) -> None:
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


def _record_audit(
    db: Session,
    lead_id: Optional[int],
    event_id: Optional[int],
    raw_input_text: str,
    model_output: str,
    decision: str,
    action_taken: str,
    model_name: str,
    provider_name: str,
    is_mock: bool,
    prompt_version: str,
    latency_ms: float = 0.0,
    attempts: int = 1,
) -> None:
    db.add(
        AuditLog(
            lead_id=lead_id,
            event_id=event_id,
            input_masked=mask_pii_text(raw_input_text),
            model_output=mask_pii_text(model_output),
            decision=decision,
            action_taken=action_taken,
            model_name=model_name,
            provider_name=provider_name,
            is_mock=is_mock,
            prompt_version=prompt_version,
            latency_ms=latency_ms,
            attempts=attempts,
        )
    )


def _qualification_output_from_row(qual_row: QualificationResult) -> QualificationOutput:
    """Reconstruct QualificationOutput Pydantic model from a stored QualificationResult row."""
    return QualificationOutput(
        customer_name=qual_row.customer_name,
        email=qual_row.email,
        phone=qual_row.phone,
        company_name=qual_row.company_name,
        location=qual_row.location,
        service_requirement=qual_row.service_requirement,
        budget_amount=qual_row.budget_amount,
        budget_currency=qual_row.budget_currency,
        timeline=qual_row.timeline,
        decision_maker_status=qual_row.decision_maker_status or "unknown",
        purchase_intent=qual_row.purchase_intent or "unknown",
        preferred_contact_method=qual_row.preferred_contact_method,
        language=qual_row.language or "English",
        missing_information=json.loads(qual_row.missing_information_json or "[]"),
        clarification_questions=json.loads(qual_row.clarification_questions_json or "[]"),
        extraction_confidence=qual_row.extraction_confidence,
        supporting_evidence=json.loads(qual_row.supporting_evidence_json or "{}"),
    )


def score_row_to_schema(row: LeadScore) -> ScoringResultOut:
    """Convert a persisted LeadScore ORM row into ScoringResultOut."""
    from app.schemas.scoring import ScoreBreakdown

    return ScoringResultOut(
        lead_id=row.lead_id,
        score=row.score,
        classification=row.classification,  # type: ignore[arg-type]
        previous_classification=row.previous_classification,  # type: ignore[arg-type]
        confidence=row.confidence,
        confidence_category=row.confidence_category,  # type: ignore[arg-type]
        confidence_methodology=row.confidence_methodology,
        score_breakdown=ScoreBreakdown.model_validate_json(row.score_breakdown_json),
        positive_signals=json.loads(row.positive_signals_json or "[]"),
        negative_signals=json.loads(row.negative_signals_json or "[]"),
        missing_information=json.loads(row.missing_information_json or "[]"),
        supporting_evidence=json.loads(row.supporting_evidence_json or "{}"),
        reason=row.reason,
        recommended_action=row.recommended_action,
        human_review_required=row.human_review_required,
        human_review_reason=row.human_review_reason,
        hot_recall_priority=row.hot_recall_priority,
        overrides_applied=json.loads(row.overrides_applied_json or "[]"),
        scoring_version=row.scoring_version,
        model_name=row.model_name,
        prompt_version=row.prompt_version,
        is_mock=row.is_mock,
        scored_at=row.scored_at,
    )


def score_and_persist_lead(
    db: Session,
    lead: Lead,
    qual_output: QualificationOutput,
    raw_text: str,
    channel_detail: str,
    trigger_key: str,
    guardrails: Optional[GuardrailReport] = None,
    repaired_from_malformed: bool = False,
    model_name: str = "mock-deterministic-v1",
    prompt_version: str = "v2",
    is_mock: bool = True,
) -> ScoringResultOut:
    """Compute Phase 3 score and persist historical LeadScore safely (idempotent on trigger_key)."""
    db.flush()
    existing_score = (
        db.query(LeadScore)
        .filter(LeadScore.lead_id == lead.id, LeadScore.trigger_key == trigger_key)
        .first()
    )
    if existing_score is not None:
        return score_row_to_schema(existing_score)

    prev_class = lead.classification
    scoring_agent = ScoringAgent()
    result = scoring_agent.score_lead(
        lead_id=lead.id,
        qualification=qual_output,
        raw_text=raw_text,
        source=lead.primary_source,
        channel_detail=channel_detail,
        opted_out=lead.opted_out,
        previous_classification=prev_class,  # type: ignore[arg-type]
        repaired_from_malformed=repaired_from_malformed,
        model_name=model_name,
        prompt_version=prompt_version,
        is_mock=is_mock,
        guardrails=guardrails,
    )

    lead.previous_classification = prev_class
    lead.classification = result.classification
    lead.current_score = result.score
    lead.score_confidence = result.confidence
    lead.confidence_category = result.confidence_category
    lead.score_breakdown_json = result.score_breakdown.model_dump_json()
    lead.scoring_reason = result.reason
    lead.recommended_action = result.recommended_action
    lead.scoring_version = result.scoring_version
    lead.hot_recall_priority = result.hot_recall_priority
    lead.scored_at = result.scored_at

    if result.human_review_required:
        # Preserve needs_human_review on lead for audit/reporting; routing_engine checks
        # whether actionable clarification (Priority 5) or immediate ticket handover applies.
        lead.needs_human_review = True
        if not lead.human_review_reason and result.human_review_reason:
            lead.human_review_reason = result.human_review_reason

    db.add(
        LeadScore(
            lead_id=lead.id,
            trigger_key=trigger_key,
            score=result.score,
            classification=result.classification,
            previous_classification=result.previous_classification,
            confidence=result.confidence,
            confidence_category=result.confidence_category,
            confidence_methodology=result.confidence_methodology,
            score_breakdown_json=result.score_breakdown.model_dump_json(),
            positive_signals_json=json.dumps(result.positive_signals, ensure_ascii=False),
            negative_signals_json=json.dumps(result.negative_signals, ensure_ascii=False),
            missing_information_json=json.dumps(result.missing_information, ensure_ascii=False),
            supporting_evidence_json=json.dumps(result.supporting_evidence, ensure_ascii=False),
            reason=result.reason,
            recommended_action=result.recommended_action,
            human_review_required=result.human_review_required,
            human_review_reason=result.human_review_reason,
            hot_recall_priority=result.hot_recall_priority,
            overrides_applied_json=json.dumps(result.overrides_applied, ensure_ascii=False),
            scoring_version=result.scoring_version,
            model_name=result.model_name,
            prompt_version=result.prompt_version,
            is_mock=result.is_mock,
            scored_at=result.scored_at,
        )
    )
    _record_activity(
        db=db,
        lead_id=lead.id,
        actor="scoring_agent",
        action="LEAD_SCORED",
        from_status=prev_class,
        to_status=result.classification,
        details=(
            f"Score={result.score}/100 ({result.classification}), "
            f"Confidence={result.confidence:.2f} ({result.confidence_category}), "
            f"Action='{result.recommended_action}'"
        ),
    )
    return result


def score_lead_by_id(
    db: Session,
    lead_id: int,
    trigger_key: Optional[str] = None,
) -> ScoringResultOut:
    """Explicitly score or rescore an existing lead using its latest qualification & conversation."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead #{lead_id} not found.")

    latest_qual = lead.qualifications[-1] if lead.qualifications else None
    if latest_qual is not None:
        qual_output = _qualification_output_from_row(latest_qual)
        repaired = latest_qual.repaired_from_malformed
        model_name = latest_qual.model_name
        prompt_ver = latest_qual.prompt_version
        is_mock = latest_qual.is_mock
    else:
        qual_output = QualificationOutput(
            customer_name=lead.full_name,
            email=lead.email,
            phone=lead.phone,
            company_name=lead.company_name,
            location=lead.location,
            service_requirement=lead.latest_service_requirement,
            preferred_contact_method=lead.preferred_contact_method,
            language=lead.language,
            missing_information=["service_requirement", "budget", "timeline"]
            if not lead.latest_service_requirement
            else ["budget", "timeline"],
            extraction_confidence=lead.latest_confidence or 0.4,
        )
        repaired = False
        model_name = "guardrails-fallback"
        prompt_ver = "n/a"
        is_mock = True

    ctx = _build_conversation_context(db, lead)
    raw_text = ctx["combined_conversation_text"]
    channel_detail = lead.events[-1].channel_detail if lead.events else "web_form"
    guardrails = evaluate_guardrails(raw_text)
    resolved_trigger = trigger_key or f"manual:{lead.id}:{len(lead.scores) + 1}"

    result = score_and_persist_lead(
        db=db,
        lead=lead,
        qual_output=qual_output,
        raw_text=raw_text,
        channel_detail=channel_detail,
        trigger_key=resolved_trigger,
        guardrails=guardrails,
        repaired_from_malformed=repaired,
        model_name=model_name,
        prompt_version=prompt_ver,
        is_mock=is_mock,
    )
    db.commit()
    return result


def _build_conversation_context(db: Session, lead: Lead) -> dict[str, Any]:
    """Assemble full conversation history and known profile fields for qualification."""
    db.flush()
    messages = (
        db.query(ConversationMessage)
        .filter(ConversationMessage.lead_id == lead.id)
        .order_by(ConversationMessage.id.asc())
        .all()
    )
    inbound_lines = [
        m.message_text for m in messages if m.direction == "inbound"
    ]
    transcript = [
        f"[{m.sender_role} / {m.channel}] {m.message_text}" for m in messages
    ]
    return {
        "lead_id": lead.id,
        "source": lead.primary_source,
        "full_name": lead.full_name,
        "email": lead.email,
        "phone": lead.phone,
        "company_name": lead.company_name,
        "location": lead.location,
        "message": inbound_lines[-1] if inbound_lines else "",
        "combined_conversation_text": "\n".join(inbound_lines),
        "conversation_transcript": transcript,
    }


def _apply_qualification_to_lead(
    db: Session,
    lead: Lead,
    exec_res: QualificationExecutionResult,
    guardrails: GuardrailReport,
    channel_for_reply: str,
) -> tuple[QualificationResult, Optional[str]]:
    """Save QualificationResult, update Lead fields, and optionally send <=2 clarification Qs."""
    out = exec_res.output
    if not exec_res.is_mock:
        from app.llm.mock_provider import _build_questions
        out.clarification_questions = _build_questions(out.missing_information, out.language, out.service_requirement)
    from app.services.confidence_engine import EXPLICIT_NON_COMMERCIAL_RE
    latest = db.query(ConversationMessage).filter_by(lead_id=lead.id, direction="inbound").order_by(ConversationMessage.id.desc()).first()
    if latest and EXPLICIT_NON_COMMERCIAL_RE.search(latest.message_text):
        out.clarification_questions = []

    # Save versioned qualification snapshot
    qual_row = QualificationResult(
        lead_id=lead.id,
        prompt_version=exec_res.prompt_version,
        provider_name=exec_res.provider_name,
        is_mock=exec_res.is_mock,
        model_name=exec_res.model_name,
        customer_name=out.customer_name,
        email=normalize_email(out.email),
        phone=normalize_phone(out.phone),
        company_name=out.company_name,
        location=out.location,
        service_requirement=out.service_requirement,
        budget_amount=out.budget_amount,
        budget_currency=out.budget_currency,
        timeline=out.timeline,
        decision_maker_status=out.decision_maker_status,
        purchase_intent=out.purchase_intent,
        preferred_contact_method=out.preferred_contact_method,
        language=out.language,
        missing_information_json=json.dumps(out.missing_information, ensure_ascii=False),
        clarification_questions_json=json.dumps(out.clarification_questions, ensure_ascii=False),
        extraction_confidence=out.extraction_confidence,
        supporting_evidence_json=json.dumps(out.supporting_evidence, ensure_ascii=False),
        raw_llm_output=exec_res.raw_output,
        repaired_from_malformed=exec_res.repaired_from_malformed,
    )
    db.add(qual_row)

    # Enrich lead profile without overwriting existing non-null values with null
    if not lead.full_name and out.customer_name:
        lead.full_name = out.customer_name
    if not lead.email and out.email:
        lead.email = normalize_email(out.email)
    if not lead.phone and out.phone:
        lead.phone = normalize_phone(out.phone)
    if not lead.company_name and out.company_name:
        lead.company_name = out.company_name
    if not lead.location and out.location:
        lead.location = out.location
    if not lead.preferred_contact_method and out.preferred_contact_method:
        lead.preferred_contact_method = out.preferred_contact_method
    if out.language:
        lead.language = out.language
    if out.service_requirement:
        lead.latest_service_requirement = out.service_requirement
    lead.latest_confidence = out.extraction_confidence

    register_lead_identities(
        db=db,
        lead_id=lead.id,
        source=lead.primary_source,
        email=lead.email,
        phone=lead.phone,
    )

    old_status = lead.status
    clarification_sent_text: Optional[str] = None

    if guardrails.sensitive_case_detected or guardrails.prompt_injection_detected:
        lead.needs_human_review = True
        reasons = []
        if guardrails.sensitive_case_detected and guardrails.sensitive_reason:
            reasons.append(f"Sensitive case ({guardrails.sensitive_reason})")
        if guardrails.prompt_injection_detected:
            reasons.append(f"Prompt injection attempt ({', '.join(guardrails.injection_matches)})")
        lead.human_review_reason = "; ".join(reasons)
        lead.human_review_resolved = False
        lead.owner = "human-review"
        lead.is_incomplete = bool(out.missing_information)
        change_lead_status(
            db,
            lead,
            LeadStatus.HANDED_OVER,
            f"Escalated during qualification: {lead.human_review_reason}",
            actor="qualification_agent",
            action_name="HANDED_OVER_BY_GUARDRAILS",
        )
    elif out.missing_information:
        lead.is_incomplete = True
        # Note: Phase 3's independent confidence_engine + Phase 4 routing decide human review
        # after scoring, so clear spam or actionable clarifications are not prematurely flagged.
        # Send up to 2 clarification questions if not opted out, not spam, and within rate limit.
        # Note: if a Warm follow-up or Hot booking will run via auto_route, avoid creating a
        # duplicate OutboundMessage when the lead already has a service + budget/timeline signal.
        should_send_standalone_clarification = (
            not lead.opted_out
            and bool(out.service_requirement)
            and not lead.sensitive_case_detected
            and not lead.prompt_injection_detected
            and not guardrails.contradiction_detected
            and not guardrails.spam_detected
            and bool(out.clarification_questions)
            and lead.automated_messages_sent < settings.max_automated_messages_per_lead
            and (
                (out.budget_amount is None and not out.timeline)
                or (not out.email and not out.phone and "instagram" not in channel_for_reply.lower())
            )
        )
        if should_send_standalone_clarification:
            clarification_sent_text = "\n".join(
                f"{idx}. {q}" for idx, q in enumerate(out.clarification_questions[:2], start=1)
            )
            db.add(
                ConversationMessage(
                    lead_id=lead.id,
                    direction="outbound",
                    channel=channel_for_reply,
                    sender_role="ai_agent",
                    message_type="clarification_question",
                    message_text=clarification_sent_text,
                )
            )
            now_ts = utc_now()
            db.add(
                OutboundMessage(
                    message_uid=f"MSG-{uuid.uuid4().hex[:10].upper()}",
                    lead_id=lead.id,
                    channel="Instagram DM" if "instagram" in channel_for_reply.lower() else "Website Chat",
                    direction="outbound",
                    message_content=clarification_sent_text,
                    template_version="clarification_v1",
                    delivery_status="Delivered",
                    scheduled_timestamp=now_ts,
                    sent_timestamp=now_ts,
                    is_simulated=True,
                    idempotency_key=f"clarify:{lead.id}:{qual_row.id if qual_row.id else uuid.uuid4().hex[:8]}",
                )
            )
            lead.automated_messages_sent += 1
            change_lead_status(
                db,
                lead,
                LeadStatus.QUALIFYING,
                "Sent clarification questions for missing qualification details.",
                actor="qualification_agent",
                action_name="CLARIFICATION_SENT",
            )
        elif not guardrails.spam_detected and out.clarification_questions:
            # Clarification questions will be delivered by Warm Follow-up #1 or Routing
            clarification_sent_text = "\n".join(
                f"{idx}. {q}" for idx, q in enumerate(out.clarification_questions[:2], start=1)
            )
            change_lead_status(
                db,
                lead,
                LeadStatus.QUALIFYING,
                "Identified missing fields for follow-up/routing clarification.",
                actor="qualification_agent",
                action_name="CLARIFICATION_PREPARED",
            )
        else:
            change_lead_status(
                db,
                lead,
                LeadStatus.INCOMPLETE,
                "Qualification incomplete without additional clarification message.",
                actor="qualification_agent",
                action_name="MARKED_INCOMPLETE",
            )
    else:
        lead.is_incomplete = False
        change_lead_status(
            db,
            lead,
            LeadStatus.QUALIFIED,
            "All critical qualification fields extracted and validated.",
            actor="qualification_agent",
            action_name="QUALIFICATION_COMPLETED",
        )

    return qual_row, clarification_sent_text


def ingest_normalized_event(db: Session, event: NormalizedLeadEvent, agent=None,
                            is_demo=False, auto_route=True):
    """Serialize SQLite intake. Retry a transient lock with the same event key."""
    import time
    from sqlalchemy.exc import OperationalError
    from app.services.dedup import IdentityConflict
    from app.services.recovery import quarantine
    for attempt in range(3):
        try:
            if db.get_bind().dialect.name == "sqlite":
                connection = db.connection()
                if not connection.connection.driver_connection.in_transaction:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
            return _ingest(db, event, agent, is_demo, auto_route)
        except (IdentityConflict, OperationalError) as exc:
            db.rollback()
            if attempt < 2 and isinstance(exc, OperationalError) and "locked" in str(exc).lower():
                time.sleep(0.1 * 2**attempt)
                continue
            quarantine(db, event, type(exc).__name__)
            raise


def _ingest(
    db: Session,
    event: NormalizedLeadEvent,
    agent: Optional[QualificationAgent] = None,
    is_demo: bool = False,
    auto_route: bool = True,
) -> dict[str, Any]:
    """Process an incoming Instagram or Website event end-to-end through Phase 4."""
    # 1. Webhook idempotency check
    existing_event = find_existing_incoming_event(db, event.source, event.external_event_id)
    if existing_event is not None:
        lead = db.get(Lead, existing_event.lead_id)
        if lead is not None:
            _record_activity(
                db=db,
                lead_id=lead.id,
                actor="system",
                action="IDEMPOTENT_WEBHOOK_SKIPPED",
                from_status=lead.status,
                to_status=lead.status,
                details=f"Duplicate webhook ({event.source}:{event.external_event_id}) ignored.",
            )
            db.commit()
        return {
            "status": "duplicate_webhook_ignored",
            "idempotent_replay": True,
            "duplicate_lead_merged": False,
            "lead_id": existing_event.lead_id,
            "lead_status": lead.status if lead else "UNKNOWN",
            "clarification_questions": [],
            "error_queued": False,
        }

    # 2. Safe cross-channel deduplication (never on name alone)
    lead, is_duplicate_merge = resolve_lead_for_event(db, event)
    if lead is None:
        lead = Lead(
            primary_source=event.source,
            full_name=event.full_name,
            email=event.email,
            phone=event.phone,
            company_name=event.company_name,
            location=event.location,
            status=LeadStatus.NEW.value,
            owner="ai-qualifier",
            is_demo=is_demo,
        )
        db.add(lead)
        db.flush()
        register_lead_identities(
            db=db,
            lead_id=lead.id,
            source=event.source,
            email=event.email,
            phone=event.phone,
            instagram_user_id=event.instagram_user_id,
            instagram_username=event.instagram_username,
        )
        _record_activity(
            db=db,
            lead_id=lead.id,
            actor="system",
            action="LEAD_CREATED",
            from_status=None,
            to_status=lead.status,
            details=f"Created lead from {event.source} ({event.channel_detail}).",
        )
    else:
        # Enrich existing lead profile safely
        if not lead.full_name and event.full_name:
            lead.full_name = event.full_name
        if not lead.email and event.email:
            lead.email = event.email
        if not lead.phone and event.phone:
            lead.phone = event.phone
        if not lead.company_name and event.company_name:
            lead.company_name = event.company_name
        if not lead.location and event.location:
            lead.location = event.location
        added_ids = register_lead_identities(
            db=db,
            lead_id=lead.id,
            source=event.source,
            email=event.email,
            phone=event.phone,
            instagram_user_id=event.instagram_user_id,
            instagram_username=event.instagram_username,
        )
        _record_activity(
            db=db,
            lead_id=lead.id,
            actor="system",
            action="DEDUPLICATED_MERGE",
            from_status=lead.status,
            to_status=lead.status,
            details=f"Merged {event.source} event into existing lead #{lead.id}. New identities: {added_ids}",
        )

    # 3. Record incoming event and inbound message
    masked_json = mask_payload_json(event.raw_payload)
    event_row = IncomingEvent(
        lead_id=lead.id,
        source=event.source,
        external_event_id=event.external_event_id,
        channel_detail=event.channel_detail,
        raw_payload_json=json.dumps(event.raw_payload, ensure_ascii=False),
        masked_payload_json=masked_json,
        event_timestamp=event.event_timestamp,
    )
    db.add(event_row)
    db.flush()

    db.add(
        ConversationMessage(
            lead_id=lead.id,
            direction="inbound",
            channel=f"{event.source}:{event.channel_detail}",
            sender_role="customer",
            message_type="enquiry",
            message_text=event.message,
        )
    )

    # 4. Guardrails check
    guardrails = evaluate_guardrails(event.message)
    if guardrails.prompt_injection_detected:
        lead.prompt_injection_detected = True
    if guardrails.sensitive_case_detected:
        lead.sensitive_case_detected = True

    if lead.opted_out or guardrails.opted_out:
        old_status = lead.status
        lead.opted_out = True
        if lead.opted_out_at is None:
            lead.opted_out_at = utc_now()
        lead.status = transition_lead_status(old_status, LeadStatus.OPTED_OUT)
        _record_activity(
            db=db,
            lead_id=lead.id,
            actor="guardrails",
            action="OPT_OUT_ENFORCED",
            from_status=old_status,
            to_status=lead.status,
            details=f"Customer opted out ({guardrails.opt_out_match or 'prior opt-out'}). Automated messages blocked.",
        )
        _record_audit(
            db=db,
            lead_id=lead.id,
            event_id=event_row.id,
            raw_input_text=event.message,
            model_output="{}",
            decision="OPTED_OUT",
            action_taken="SUPPRESS_ALL_OUTBOUND",
            model_name="guardrails-rule-engine",
            provider_name="system",
            is_mock=True,
            prompt_version="n/a",
        )
        opt_qual = QualificationOutput(
            customer_name=lead.full_name,
            email=lead.email,
            phone=lead.phone,
            purchase_intent="low",
            missing_information=["budget", "timeline"],
            extraction_confidence=0.85,
        )
        opt_score = score_and_persist_lead(
            db=db,
            lead=lead,
            qual_output=opt_qual,
            raw_text=event.message,
            channel_detail=event.channel_detail,
            trigger_key=f"event:{event_row.id}",
            guardrails=guardrails,
            model_name="guardrails-rule-engine",
            prompt_version="n/a",
            is_mock=True,
        )
        routing_res = execute_routing_for_lead(
            db=db,
            lead=lead,
            trigger_key=f"route:event:{event_row.id}",
            guardrails=guardrails,
            raw_text=event.message,
        )
        return {
            "status": "opted_out",
            "idempotent_replay": False,
            "duplicate_lead_merged": is_duplicate_merge,
            "lead_id": lead.id,
            "lead_status": lead.status,
            "clarification_questions": [],
            "needs_human_review": lead.needs_human_review,
            "opted_out": True,
            "error_queued": False,
            "scoring": opt_score.model_dump(mode="json"),
            "routing": routing_res.model_dump(mode="json"),
        }

    # Transition to QUALIFYING before LLM call
    change_lead_status(
        db,
        lead,
        LeadStatus.QUALIFYING,
        "Starting AI qualification extraction.",
        actor="pipeline",
        action_name="QUALIFICATION_STARTED",
    )

    # 5. Run AI Qualification Agent
    active_agent = agent or QualificationAgent()
    lead_context = _build_conversation_context(db, lead)

    try:
        exec_res = active_agent.qualify(lead_context)
    except QualificationExhaustedError as exc:
        change_lead_status(
            db,
            lead,
            LeadStatus.ERROR,
            f"Qualification failed ({exc.error_type}) after {exc.attempts} attempts.",
            actor="qualification_agent",
            action_name="QUALIFICATION_FAILED",
        )
        lead.needs_human_review = True
        lead.human_review_reason = f"Qualification error ({exc.error_type}) after {exc.attempts} attempts"
        lead.human_review_resolved = False
        lead.owner = "human-review"

        db.add(
            ErrorQueue(
                lead_id=lead.id,
                source=event.source,
                external_event_id=event.external_event_id,
                stage="qualification",
                error_type=exc.error_type,
                error_message=str(exc),
                raw_payload_masked=masked_json,
                attempts=exc.attempts,
            )
        )
        create_human_review_ticket(
            db=db,
            lead=lead,
            escalation_reason=lead.human_review_reason,
            suggested_next_action="Manual qualification review after AI failure",
            idempotency_key=f"err_ticket:event:{event_row.id}",
            priority="High",
            error_queued=True,
        )
        _record_activity(
            db=db,
            lead_id=lead.id,
            actor="qualification_agent",
            action="QUALIFICATION_FAILED_QUEUED",
            from_status=LeadStatus.QUALIFYING.value,
            to_status=lead.status,
            details=f"{exc.error_type} after {exc.attempts} attempts; moved to error_queue & human review.",
        )
        _record_audit(
            db=db,
            lead_id=lead.id,
            event_id=event_row.id,
            raw_input_text=event.message,
            model_output=exc.last_raw_output or "",
            decision=exc.error_type,
            action_taken="ENQUEUED_TO_ERROR_QUEUE",
            model_name=active_agent.provider.model_name,
            provider_name=active_agent.provider.provider_name,
            is_mock=active_agent.provider.is_mock,
            prompt_version=active_agent.prompt_version,
            attempts=exc.attempts,
        )
        db.commit()
        return {
            "status": "error_queued",
            "idempotent_replay": False,
            "duplicate_lead_merged": is_duplicate_merge,
            "lead_id": lead.id,
            "lead_status": lead.status,
            "clarification_questions": [],
            "needs_human_review": True,
            "error_queued": True,
            "error_type": exc.error_type,
        }

    # Check if customer email/phone extracted from message matches ANOTHER existing lead
    if exec_res.output.email or exec_res.output.phone:
        secondary_match = find_existing_lead_by_identities(
            db=db,
            email=exec_res.output.email,
            phone=exec_res.output.phone,
        )
        if secondary_match is not None and secondary_match.id != lead.id:
            _record_activity(
                db=db,
                lead_id=lead.id,
                actor="dedup",
                action="CROSS_LEAD_CONTACT_DETECTED",
                from_status=lead.status,
                to_status=lead.status,
                details=f"Extracted contact also appears on lead #{secondary_match.id}; flagged for review.",
            )

    qual_row, clarification_text = _apply_qualification_to_lead(
        db=db,
        lead=lead,
        exec_res=exec_res,
        guardrails=guardrails,
        channel_for_reply=f"{event.source}:{event.channel_detail}",
    )

    action_taken = (
        "HANDED_OVER_HUMAN_REVIEW"
        if lead.status == LeadStatus.HANDED_OVER.value
        else ("SENT_CLARIFICATION_QUESTIONS" if clarification_text else "QUALIFICATION_COMPLETED")
    )
    _record_activity(
        db=db,
        lead_id=lead.id,
        actor="qualification_agent",
        action=action_taken,
        from_status=LeadStatus.QUALIFYING.value,
        to_status=lead.status,
        details=(
            f"Provider={exec_res.provider_name} (mock={exec_res.is_mock}), "
            f"prompt={exec_res.prompt_version}, confidence={exec_res.output.extraction_confidence:.2f}, "
            f"missing={exec_res.output.missing_information}"
        ),
    )
    _record_audit(
        db=db,
        lead_id=lead.id,
        event_id=event_row.id,
        raw_input_text=lead_context["combined_conversation_text"],
        model_output=exec_res.raw_output,
        decision=lead.status,
        action_taken=action_taken,
        model_name=exec_res.model_name,
        provider_name=exec_res.provider_name,
        is_mock=exec_res.is_mock,
        prompt_version=exec_res.prompt_version,
        latency_ms=exec_res.latency_ms,
        attempts=exec_res.attempts,
    )
    score_res = score_and_persist_lead(
        db=db,
        lead=lead,
        qual_output=exec_res.output,
        raw_text=lead_context["combined_conversation_text"],
        channel_detail=event.channel_detail,
        trigger_key=f"event:{event_row.id}",
        guardrails=evaluate_guardrails(lead_context["combined_conversation_text"]),
        repaired_from_malformed=exec_res.repaired_from_malformed,
        model_name=exec_res.model_name,
        prompt_version=exec_res.prompt_version,
        is_mock=exec_res.is_mock,
    )
    routing_payload: Optional[dict[str, Any]] = None
    if auto_route:
        routing_res = execute_routing_for_lead(
            db=db,
            lead=lead,
            trigger_key=f"route:event:{event_row.id}",
            guardrails=evaluate_guardrails(lead_context["combined_conversation_text"]),
            raw_text=lead_context["combined_conversation_text"],
            clarification_sent=bool(clarification_text),
        )
        routing_payload = routing_res.model_dump(mode="json")
    else:
        db.commit()
    db.refresh(lead)
    db.refresh(qual_row)

    return {
        "status": "processed",
        "idempotent_replay": False,
        "duplicate_lead_merged": is_duplicate_merge,
        "lead_id": lead.id,
        "lead_status": lead.status,
        "provider_name": exec_res.provider_name,
        "is_mock": exec_res.is_mock,
        "prompt_version": exec_res.prompt_version,
        "repaired_from_malformed": exec_res.repaired_from_malformed,
        "needs_human_review": lead.needs_human_review,
        "prompt_injection_detected": lead.prompt_injection_detected,
        "sensitive_case_detected": lead.sensitive_case_detected,
        "clarification_questions": exec_res.output.clarification_questions if clarification_text else [],
        "qualification": exec_res.output.model_dump(),
        "scoring": score_res.model_dump(mode="json"),
        "routing": routing_payload,
        "error_queued": False,
    }


def handle_lead_reply(
    db: Session,
    lead_id: int,
    reply: LeadReplyIn,
    agent: Optional[QualificationAgent] = None,
) -> dict[str, Any]:
    """Handle a customer's clarification reply or mark lead incomplete when unresponsive."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead #{lead_id} not found.")

    if reply.mark_no_response:
        lead.is_incomplete = True
        change_lead_status(
            db,
            lead,
            LeadStatus.INCOMPLETE,
            "Customer did not respond to clarification questions; marked incomplete for conservative scoring.",
            actor="system",
            action_name="NO_RESPONSE_MARKED_INCOMPLETE",
        )
        score_res = score_lead_by_id(
            db,
            lead.id,
            trigger_key=f"no_response:{lead.id}:{len(lead.scores) + 1}",
        )
        routing_res = execute_routing_for_lead(
            db=db,
            lead=lead,
            trigger_key=f"route:no_response:{lead.id}:{len(lead.scores)}",
            preserve_incomplete_status=True,
        )
        return {
            "status": "marked_incomplete",
            "lead_id": lead.id,
            "lead_status": lead.status,
            "is_incomplete": True,
            "scoring": score_res.model_dump(mode="json"),
            "routing": routing_res.model_dump(mode="json"),
        }

    if not reply.message:
        raise ValueError("Reply message is required unless mark_no_response=true.")

    channel = reply.channel or f"{lead.primary_source}:reply"
    db.add(
        ConversationMessage(
            lead_id=lead.id,
            direction="inbound",
            channel=channel,
            sender_role="customer",
            message_type="clarification_reply",
            message_text=reply.message,
        )
    )
    # Any customer reply immediately stops scheduled proactive follow-ups
    cancel_pending_followups(db, lead.id, "Customer replied")

    guardrails = evaluate_guardrails(reply.message)
    if guardrails.prompt_injection_detected:
        lead.prompt_injection_detected = True
    if guardrails.sensitive_case_detected:
        lead.sensitive_case_detected = True

    if lead.opted_out or guardrails.opted_out:
        lead.opted_out = True
        if lead.opted_out_at is None:
            lead.opted_out_at = utc_now()
        change_lead_status(
            db,
            lead,
            LeadStatus.OPTED_OUT,
            "Customer opted out during reply.",
            actor="guardrails",
            action_name="OPT_OUT_ON_REPLY",
        )
        routing_res = execute_routing_for_lead(
            db=db,
            lead=lead,
            trigger_key=f"route:optout_reply:{lead.id}:{len(lead.conversations)}",
            guardrails=guardrails,
            raw_text=reply.message,
        )
        return {
            "status": "opted_out",
            "lead_id": lead.id,
            "lead_status": lead.status,
            "opted_out": True,
            "routing": routing_res.model_dump(mode="json"),
        }

    # Handle conversational meeting booking confirmation if lead is awaiting booking
    if (
        lead.status == LeadStatus.AWAITING_BOOKING.value
        and not guardrails.sensitive_case_detected
        and not guardrails.prompt_injection_detected
    ):
        booking_reply = try_handle_booking_reply(db, lead, reply.message)
        if booking_reply is not None:
            return {
                "status": "booking_updated",
                "lead_id": lead.id,
                "lead_status": lead.status,
                "booking": booking_reply,
            }

    # Cold lead reactivation or Warm/Incomplete reply -> transition to QUALIFYING
    old_status = lead.status
    if old_status == LeadStatus.PARKED.value:
        _record_activity(
            db=db,
            lead_id=lead.id,
            actor="pipeline",
            action="COLD_LEAD_REACTIVATED",
            from_status=old_status,
            to_status=LeadStatus.QUALIFYING.value,
            details="Parked Cold lead submitted new information; reactivating for requalification.",
        )
    change_lead_status(
        db,
        lead,
        LeadStatus.QUALIFYING,
        "Customer replied; re-running qualification and scoring.",
        actor="pipeline",
        action_name="REPLY_REQUALIFYING",
    )
    active_agent = agent or QualificationAgent()
    lead_context = _build_conversation_context(db, lead)

    try:
        exec_res = active_agent.qualify(lead_context)
    except QualificationExhaustedError as exc:
        lead.status = transition_lead_status(lead.status, LeadStatus.ERROR)
        lead.needs_human_review = True
        lead.human_review_reason = f"Reply qualification error ({exc.error_type})"
        db.add(
            ErrorQueue(
                lead_id=lead.id,
                source=lead.primary_source,
                external_event_id=f"reply-{lead.id}-{int(utc_now().timestamp())}",
                stage="clarification_reply_qualification",
                error_type=exc.error_type,
                error_message=str(exc),
                raw_payload_masked=mask_pii_text(reply.message),
                attempts=exc.attempts,
            )
        )
        create_human_review_ticket(db=db, lead=lead, escalation_reason=lead.human_review_reason,
            suggested_next_action="Review reply manually", priority="High", error_queued=True,
            idempotency_key=f"err_reply:{lead.id}:{len(lead.conversations)}")
        db.commit()
        return {
            "status": "error_queued",
            "lead_id": lead.id,
            "lead_status": lead.status,
            "error_queued": True,
            "error_type": exc.error_type,
        }

    qual_row, clarification_text = _apply_qualification_to_lead(
        db=db,
        lead=lead,
        exec_res=exec_res,
        guardrails=guardrails,
        channel_for_reply=channel,
    )

    _record_activity(
        db=db,
        lead_id=lead.id,
        actor="qualification_agent",
        action="REPLY_REQUALIFIED",
        from_status=old_status,
        to_status=lead.status,
        details=f"Re-qualified after customer reply. Missing={exec_res.output.missing_information}",
    )
    _record_audit(
        db=db,
        lead_id=lead.id,
        event_id=None,
        raw_input_text=lead_context["combined_conversation_text"],
        model_output=exec_res.raw_output,
        decision=lead.status,
        action_taken="REPLY_REQUALIFIED",
        model_name=exec_res.model_name,
        provider_name=exec_res.provider_name,
        is_mock=exec_res.is_mock,
        prompt_version=exec_res.prompt_version,
        latency_ms=exec_res.latency_ms,
        attempts=exec_res.attempts,
    )
    db.flush()
    channel_detail = lead.events[-1].channel_detail if lead.events else "reply"
    score_res = score_and_persist_lead(
        db=db,
        lead=lead,
        qual_output=exec_res.output,
        raw_text=lead_context["combined_conversation_text"],
        channel_detail=channel_detail,
        trigger_key=f"qual:{qual_row.id}",
        guardrails=evaluate_guardrails(lead_context["combined_conversation_text"]),
        repaired_from_malformed=exec_res.repaired_from_malformed,
        model_name=exec_res.model_name,
        prompt_version=exec_res.prompt_version,
        is_mock=exec_res.is_mock,
    )
    routing_res = execute_routing_for_lead(
        db=db,
        lead=lead,
        trigger_key=f"route:qual:{qual_row.id}",
        guardrails=evaluate_guardrails(lead_context["combined_conversation_text"]),
        raw_text=lead_context["combined_conversation_text"],
        clarification_sent=bool(clarification_text),
    )

    return {
        "status": "requalified",
        "lead_id": lead.id,
        "lead_status": lead.status,
        "provider_name": exec_res.provider_name,
        "is_mock": exec_res.is_mock,
        "prompt_version": exec_res.prompt_version,
        "clarification_questions": exec_res.output.clarification_questions if clarification_text else [],
        "qualification": exec_res.output.model_dump(),
        "scoring": score_res.model_dump(mode="json"),
        "routing": routing_res.model_dump(mode="json"),
    }


def apply_human_review_action(
    db: Session,
    lead_id: int,
    action: HumanReviewActionIn,
) -> dict[str, Any]:
    """Allow a human reviewer to annotate and optionally resolve a flagged lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LeadNotFoundError(f"Lead #{lead_id} not found.")

    old_status = lead.status
    lead.owner = action.reviewer_name
    lead.human_review_resolved = action.mark_resolved
    if action.mark_resolved:
        lead.needs_human_review = False
        if lead.status == LeadStatus.HANDED_OVER.value:
            lead.status = transition_lead_status(old_status, LeadStatus.QUALIFYING)

    _record_activity(
        db=db,
        lead_id=lead.id,
        actor=action.reviewer_name,
        action="HUMAN_REVIEW_NOTE",
        from_status=old_status,
        to_status=lead.status,
        details=f"Resolved={action.mark_resolved}. Note: {action.resolution_note}",
    )
    db.commit()
    return {
        "status": "updated",
        "lead_id": lead.id,
        "lead_status": lead.status,
        "needs_human_review": lead.needs_human_review,
        "human_review_resolved": lead.human_review_resolved,
    }
