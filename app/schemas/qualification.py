"""Strict Pydantic schemas for AI qualification output."""

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class QualificationOutput(BaseModel):
    """Structured extraction output returned by the qualification agent."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    customer_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company_name: Optional[str] = None
    location: Optional[str] = None
    service_requirement: Optional[str] = None
    budget_amount: Optional[float] = Field(default=None, ge=0.0)
    budget_currency: Optional[str] = None
    timeline: Optional[str] = None
    decision_maker_status: Optional[Literal["yes", "no", "unknown"]] = "unknown"
    purchase_intent: Optional[Literal["high", "medium", "low", "unknown"]] = "unknown"
    preferred_contact_method: Optional[str] = None
    language: str = Field(default="English", min_length=1, max_length=50)
    missing_information: list[str] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    extraction_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    supporting_evidence: dict[str, str] = Field(default_factory=dict)

    @field_validator(
        "customer_name",
        "email",
        "phone",
        "company_name",
        "location",
        "service_requirement",
        "budget_currency",
        "timeline",
        "preferred_contact_method",
        mode="before",
    )
    @classmethod
    def _empty_string_to_none(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.lower() in {"", "null", "none", "n/a", "na", "unknown"}:
                return None
            return cleaned
        return str(value)

    @field_validator("decision_maker_status", mode="before")
    @classmethod
    def _normalize_decision_maker(cls, value: Any) -> str:
        if value is None:
            return "unknown"
        text = str(value).strip().lower()
        if text in {"yes", "true", "decision_maker", "owner", "founder", "cto", "ceo"}:
            return "yes"
        if text in {"no", "false", "not_decision_maker"}:
            return "no"
        return "unknown"

    @field_validator("purchase_intent", mode="before")
    @classmethod
    def _normalize_intent(cls, value: Any) -> str:
        if value is None:
            return "unknown"
        text = str(value).strip().lower()
        if text in {"high", "medium", "low", "unknown"}:
            return text
        return "unknown"

    @field_validator("clarification_questions")
    @classmethod
    def _limit_two_questions(cls, questions: list[str]) -> list[str]:
        cleaned = [q.strip() for q in questions if isinstance(q, str) and q.strip()]
        return cleaned[:2]

    @field_validator("missing_information", mode="before")
    @classmethod
    def _clean_missing_info(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    @field_validator("supporting_evidence", mode="before")
    @classmethod
    def _clean_evidence(cls, value: Any) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        return {
            str(k).strip(): str(v).strip()
            for k, v in value.items()
            if v is not None and str(v).strip()
        }
