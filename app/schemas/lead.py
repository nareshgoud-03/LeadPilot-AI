"""Pydantic schemas for lead ingestion, normalization, replies, and API responses."""

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import AliasChoices, BaseModel, Field, field_validator


class InstagramLeadIn(BaseModel):
    """Simulated Instagram DM, comment, or lead-form payload."""

    username: str = Field(..., min_length=1, max_length=100)
    instagram_user_id: str = Field(..., min_length=1, max_length=100)
    message_id: str = Field(..., min_length=1, max_length=128)
    message_type: Literal["dm", "comment"] = Field(
        default="dm",
        validation_alias=AliasChoices("message_type", "channel_type", "interaction_type"),
    )
    message: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        validation_alias=AliasChoices("message", "text", "dm_text"),
    )
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("message_type", mode="before")
    @classmethod
    def _normalize_message_type(cls, value: Any) -> str:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned in {"direct_message", "direct message", "dm"}:
                return "dm"
            if cleaned in {"comment", "post_comment"}:
                return "comment"
        return str(value)

    @field_validator("username", "instagram_user_id", "message_id", "message")
    @classmethod
    def _strip_required_strings(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank or whitespace only.")
        return cleaned


class WebsiteLeadIn(BaseModel):
    """Simulated website enquiry form payload."""

    full_name: str = Field(..., min_length=1, max_length=200)
    email: Optional[str] = Field(default=None, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=50)
    company_name: Optional[str] = Field(default=None, max_length=200)
    location: Optional[str] = Field(default=None, max_length=200)
    enquiry_message: str = Field(
        ...,
        min_length=1,
        max_length=5000,
        validation_alias=AliasChoices("enquiry_message", "message"),
    )
    submission_id: str = Field(..., min_length=1, max_length=128)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("full_name", "enquiry_message", "submission_id")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank or whitespace only.")
        return cleaned

    @field_validator("email", "phone", "company_name", "location", mode="before")
    @classmethod
    def _blank_to_none(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return str(value)


class NormalizedLeadEvent(BaseModel):
    """Common normalized representation of an incoming lead event across channels."""

    source: Literal["instagram", "website"]
    channel_detail: str
    external_event_id: str
    event_timestamp: datetime
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company_name: Optional[str] = None
    location: Optional[str] = None
    instagram_user_id: Optional[str] = None
    instagram_username: Optional[str] = None
    message: str
    raw_payload: dict[str, Any]


class LeadReplyIn(BaseModel):
    """Customer clarification reply or no-response marker."""

    message: Optional[str] = Field(default=None, max_length=5000)
    mark_no_response: bool = False
    channel: Optional[str] = None

    @field_validator("message", mode="before")
    @classmethod
    def _clean_message(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return str(value)


class HumanReviewActionIn(BaseModel):
    """Payload to resolve or annotate a human-review lead."""

    reviewer_name: str = Field(default="human-reviewer", min_length=1, max_length=100)
    resolution_note: str = Field(..., min_length=1, max_length=1000)
    mark_resolved: bool = True
