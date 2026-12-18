"""SQLAlchemy ORM models for LeadPilot AI (Phase 1 + Phase 2 CRM & Audit tables)."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class SystemMetadata(Base):
    """Stores runtime metadata and schema/bootstrap markers in SQLite."""

    __tablename__ = "system_metadata"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class Lead(Base):
    """Core deduplicated CRM lead entity."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    primary_source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    preferred_contact_method: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    language: Mapped[str] = mapped_column(String(50), default="English", nullable=False)

    status: Mapped[str] = mapped_column(String(32), default="NEW", nullable=False, index=True)
    owner: Mapped[str] = mapped_column(String(100), default="ai-qualifier", nullable=False)

    is_incomplete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    needs_human_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    human_review_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    human_review_resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    opted_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    prompt_injection_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sensitive_case_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    automated_messages_sent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    latest_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    latest_service_requirement: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    # Phase 3 Lead Scoring & Classification fields
    current_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    classification: Mapped[Optional[str]] = mapped_column(String(16), nullable=True, index=True)
    previous_classification: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    score_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    confidence_category: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    score_breakdown_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scoring_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recommended_action: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    scoring_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    hot_recall_priority: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    scored_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    identities: Mapped[list["LeadIdentity"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    events: Mapped[list["IncomingEvent"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    conversations: Mapped[list["ConversationMessage"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="ConversationMessage.id"
    )
    qualifications: Mapped[list["QualificationResult"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="QualificationResult.id"
    )
    activities: Mapped[list["ActivityLog"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="ActivityLog.id"
    )
    audits: Mapped[list["AuditLog"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="AuditLog.id"
    )
    scores: Mapped[list["LeadScore"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="LeadScore.id"
    )
    meetings: Mapped[list["Meeting"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="Meeting.id"
    )
    followups: Mapped[list["FollowUp"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="FollowUp.id"
    )
    outbound_messages: Mapped[list["OutboundMessage"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="OutboundMessage.id"
    )
    review_tickets: Mapped[list["HumanReviewTicket"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="HumanReviewTicket.id"
    )
    status_history: Mapped[list["StatusHistory"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="StatusHistory.id"
    )
    action_history: Mapped[list["ActionExecutionHistory"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", order_by="ActionExecutionHistory.id"
    )


class LeadIdentity(Base):
    """Normalized identity keys used for safe cross-channel deduplication."""

    __tablename__ = "lead_identities"
    __table_args__ = (
        UniqueConstraint("identity_type", "identity_value", name="uq_identity_type_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    identity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    identity_value: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="identities")


class IncomingEvent(Base):
    """Raw normalized webhook events with idempotency constraints."""

    __tablename__ = "incoming_events"
    __table_args__ = (
        UniqueConstraint("source", "external_event_id", name="uq_source_external_event"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    channel_detail: Mapped[str] = mapped_column(String(50), nullable=False)
    raw_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    masked_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    event_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="events")


class ConversationMessage(Base):
    """Full inbound and outbound conversation thread per lead."""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # inbound | outbound
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    sender_role: Mapped[str] = mapped_column(String(32), nullable=False)  # customer | ai_agent | human
    message_type: Mapped[str] = mapped_column(String(32), nullable=False)  # enquiry | clarification_question | clarification_reply | notice
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="conversations")


class QualificationResult(Base):
    """Versioned structured extraction output produced by the AI qualification agent."""

    __tablename__ = "qualification_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    prompt_version: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(32), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)

    customer_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    service_requirement: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    budget_amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    budget_currency: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    timeline: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    decision_maker_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    purchase_intent: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    preferred_contact_method: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    language: Mapped[str] = mapped_column(String(50), default="English", nullable=False)

    missing_information_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    clarification_questions_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    extraction_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    supporting_evidence_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    raw_llm_output: Mapped[str] = mapped_column(Text, default="", nullable=False)
    repaired_from_malformed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="qualifications")


class ActivityLog(Base):
    """Business-level timeline of actions and status transitions per lead."""

    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    from_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    to_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    details_masked: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="activities")


class AuditLog(Base):
    """Compliance audit log storing PII-masked input, LLM output, decision, model, and prompt version."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[Optional[int]] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=True, index=True)
    event_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    input_masked: Mapped[str] = mapped_column(Text, nullable=False)
    model_output: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str] = mapped_column(String(120), nullable=False)
    action_taken: Mapped[str] = mapped_column(String(120), nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(32), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(16), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped[Optional["Lead"]] = relationship(back_populates="audits")


class ErrorQueue(Base):
    """Dead-letter / error queue for unresolved LLM timeouts, malformed JSON, or pipeline failures."""

    __tablename__ = "error_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_event_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    error_type: Mapped[str] = mapped_column(String(64), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    raw_payload_masked: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)


class LeadScore(Base):
    """Historical explainable scoring records preserved across qualification updates."""

    __tablename__ = "lead_scores"
    __table_args__ = (
        UniqueConstraint("lead_id", "trigger_key", name="uq_lead_score_trigger"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    trigger_key: Mapped[str] = mapped_column(String(128), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    classification: Mapped[str] = mapped_column(String(16), nullable=False)
    previous_classification: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_category: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence_methodology: Mapped[str] = mapped_column(String(32), default="heuristic", nullable=False)

    score_breakdown_json: Mapped[str] = mapped_column(Text, nullable=False)
    positive_signals_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    negative_signals_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    missing_information_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    supporting_evidence_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    reason: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_action: Mapped[str] = mapped_column(String(255), nullable=False)
    human_review_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    human_review_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    hot_recall_priority: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overrides_applied_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    scoring_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(16), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="scores")


class MeetingAvailability(Base):
    """Configurable local calendar working-hour rules and blocked windows."""

    __tablename__ = "meeting_availability"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)  # 0=Mon .. 6=Sun
    start_hour: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    end_hour: Mapped[int] = mapped_column(Integer, default=18, nullable=False)
    slot_duration_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    sales_rep: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Meeting(Base):
    """Simulated consultation meeting bookings with double-booking slot lock."""

    __tablename__ = "meetings"
    __table_args__ = (
        UniqueConstraint("active_slot_key", name="uq_meeting_active_slot"),
        UniqueConstraint("booking_reference", name="uq_meeting_reference"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    booking_reference: Mapped[str] = mapped_column(String(64), nullable=False)
    meeting_date: Mapped[str] = mapped_column(String(16), nullable=False)  # YYYY-MM-DD
    meeting_time: Mapped[str] = mapped_column(String(16), nullable=False)  # HH:MM
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata", nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)  # Google Meet | Microsoft Teams
    duration_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    sales_rep: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="CONFIRMED", nullable=False)  # CONFIRMED | RESCHEDULED | CANCELLED
    # Non-null only while booking is active (CONFIRMED/RESCHEDULED); set NULL on cancel to free slot
    active_slot_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    lead: Mapped["Lead"] = relationship(back_populates="meetings")


class FollowUp(Base):
    """Scheduled and sent personalized follow-ups for Warm leads."""

    __tablename__ = "followups"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_followup_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 2, 3
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    template_version: Mapped[str] = mapped_column(String(32), nullable=False)
    message_content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="SCHEDULED", nullable=False)  # SCHEDULED | SENT | CANCELLED | FAILED | BLOCKED
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="followups")


class OutboundMessage(Base):
    """Centralized simulated communication center messages across channels."""

    __tablename__ = "outbound_messages"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_outbound_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_uid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)  # Instagram DM | Email | Website Chat | WhatsApp
    direction: Mapped[str] = mapped_column(String(16), default="outbound", nullable=False)
    message_content: Mapped[str] = mapped_column(Text, nullable=False)
    template_version: Mapped[str] = mapped_column(String(32), default="custom", nullable=False)
    delivery_status: Mapped[str] = mapped_column(String(24), default="Draft", nullable=False)  # Draft | Scheduled | Sent | Delivered | Failed | Cancelled | Blocked
    scheduled_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="outbound_messages")


class HumanReviewTicket(Base):
    """Structured human handover tickets with priority, assignment, overrides, and resolution."""

    __tablename__ = "human_review_tickets"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_ticket_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticket_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False)  # Critical | High | Medium
    escalation_reason: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_summary: Mapped[str] = mapped_column(Text, nullable=False)
    extracted_info_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    lead_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    assigned_reviewer: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="Open", nullable=False)  # Open | Assigned | In Progress | Resolved | Closed
    suggested_next_action: Mapped[str] = mapped_column(String(255), nullable=False)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    override_classification: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    override_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    lead: Mapped["Lead"] = relationship(back_populates="review_tickets")
    notes: Mapped[list["InternalNote"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="InternalNote.id"
    )


class InternalNote(Base):
    """Internal reviewer notes attached to human review tickets and leads."""

    __tablename__ = "internal_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("human_review_tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    author: Mapped[str] = mapped_column(String(100), nullable=False)
    note_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    ticket: Mapped["HumanReviewTicket"] = relationship(back_populates="notes")


class StatusHistory(Base):
    """Audit trail of every code-validated lead status transition."""

    __tablename__ = "status_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    previous_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="status_history")


class ScheduledAction(Base):
    """Persistent scheduled jobs (e.g., 24h / 72h follow-ups) surviving restarts."""

    __tablename__ = "scheduled_actions"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_scheduled_action_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)  # PENDING | EXECUTED | CANCELLED | FAILED
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ActionExecutionHistory(Base):
    """Idempotent ledger of every routing decision and automated action executed."""

    __tablename__ = "action_execution_history"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_action_exec_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    priority_rank: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)  # EXECUTED | SKIPPED | FAILED | BLOCKED
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="action_history")


class CommunicationPreference(Base):
    """Per-lead consent, preferred channel, and opt-out tracking."""

    __tablename__ = "communication_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, unique=True)
    preferred_channel: Mapped[str] = mapped_column(String(32), default="Email", nullable=False)
    consent_granted: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    opt_out_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class FailedAction(Base):
    """Failed action queue supporting manual retry and recovery after failures."""

    __tablename__ = "failed_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    channel: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="FAILED", nullable=False)  # FAILED | RETRIED_SUCCESS | RESOLVED
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


