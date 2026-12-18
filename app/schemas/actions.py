"""Pydantic request and response schemas for Phase 4 automated actions, meetings, follow-ups, and handover."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class MeetingBookIn(BaseModel):
    """Request payload to book a simulated consultation meeting."""

    lead_id: int
    meeting_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    meeting_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    platform: Literal["Google Meet", "Microsoft Teams"] = "Google Meet"
    timezone: Optional[str] = None
    sales_rep: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=500)
    customer_confirmed: bool = True
    idempotency_key: Optional[str] = None


class MeetingRescheduleIn(BaseModel):
    """Request payload to reschedule an existing simulated meeting."""

    new_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    new_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    platform: Optional[Literal["Google Meet", "Microsoft Teams"]] = None
    reason: str = Field(default="Customer requested reschedule", min_length=1, max_length=300)


class MeetingCancelIn(BaseModel):
    """Request payload to cancel an existing simulated meeting."""

    reason: str = Field(default="Cancelled by request", min_length=1, max_length=300)


class FollowUpCancelIn(BaseModel):
    """Request payload to cancel a scheduled follow-up."""

    reason: str = Field(default="Cancelled manually by operator", min_length=1, max_length=300)


class TimeAdvanceIn(BaseModel):
    """Simulate advancing wall-clock time to trigger due scheduled follow-ups."""

    hours: int = Field(..., ge=1, le=720)


class TicketAssignIn(BaseModel):
    """Assign a human review ticket to a reviewer."""

    reviewer_name: str = Field(..., min_length=1, max_length=100)
    accept_handover: bool = True
    internal_note: Optional[str] = Field(default=None, max_length=1000)


class TicketResolveIn(BaseModel):
    """Resolve, close, override classification, or resume automation on a review ticket."""

    reviewer_name: str = Field(default="human-reviewer", min_length=1, max_length=100)
    resolution_notes: str = Field(..., min_length=1, max_length=1000)
    internal_note: Optional[str] = Field(default=None, max_length=1000)
    new_status: Literal["In Progress", "Resolved", "Closed"] = "Resolved"
    override_classification: Optional[Literal["Hot", "Warm", "Cold"]] = None
    override_reason: Optional[str] = Field(default=None, max_length=500)
    corrected_budget_amount: Optional[float] = Field(default=None, ge=0.0)
    corrected_timeline: Optional[str] = Field(default=None, max_length=120)
    corrected_service_requirement: Optional[str] = Field(default=None, max_length=300)
    resume_automation: bool = False

    @field_validator("override_reason", mode="before")
    @classmethod
    def _clean_reason(cls, val: Optional[str]) -> Optional[str]:
        if isinstance(val, str):
            stripped = val.strip()
            return stripped if stripped else None
        return val


class CommunicationReplyIn(BaseModel):
    """Simulated customer reply submitted through Communication Center."""

    lead_id: int
    message: str = Field(..., min_length=1, max_length=5000)
    channel: Literal["Instagram DM", "Email", "Website Chat", "WhatsApp"] = "Website Chat"


class OptOutRequestIn(BaseModel):
    """Explicit opt-out request for a lead."""

    reason: str = Field(default="Customer requested opt-out", min_length=1, max_length=300)


class DemoRunIn(BaseModel):
    """Run one of the 4 official end-to-end demonstration scenarios."""

    scenario: Literal["hot", "warm", "cold", "adversarial", "all"] = "all"
    provider: Optional[Literal["mock", "gemini"]] = None
    prompt_version: Optional[Literal["v1", "v2"]] = None


class RouteLeadIn(BaseModel):
    """Optional parameters when manually invoking routing on a lead."""

    trigger_key: Optional[str] = None
    simulate_delivery_failure: bool = False


class RoutingDecisionOut(BaseModel):
    """Structured outcome returned by the Phase 4 centralized routing engine."""

    lead_id: int
    action_type: str
    priority_rank: int
    lead_status: str
    explanation: str
    outcome: str
    is_simulated: bool = True
    ticket_code: Optional[str] = None
    followup_id: Optional[int] = None
    message_uid: Optional[str] = None
    booking_slots_offered: list[dict] = Field(default_factory=list)
    routed_at: datetime
