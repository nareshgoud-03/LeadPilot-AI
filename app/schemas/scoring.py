"""Pydantic schemas for explainable Phase 3 lead scoring, confidence, and routing."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class ScoreBreakdown(BaseModel):
    """Per-dimension numerical score breakdown summing to total score (0..100)."""

    requirement: int = Field(..., ge=0, le=20)
    budget: int = Field(..., ge=0, le=25)
    timeline: int = Field(..., ge=0, le=20)
    decision_authority: int = Field(..., ge=0, le=15)
    purchase_intent: int = Field(..., ge=0, le=15)
    contact: int = Field(..., ge=0, le=5)

    @property
    def total(self) -> int:
        return (
            self.requirement
            + self.budget
            + self.timeline
            + self.decision_authority
            + self.purchase_intent
            + self.contact
        )


class ScoringResultOut(BaseModel):
    """Explainable AI scoring and routing output for a qualified lead."""

    lead_id: int
    score: int = Field(..., ge=0, le=100)
    classification: Literal["Hot", "Warm", "Cold"]
    previous_classification: Optional[Literal["Hot", "Warm", "Cold"]] = None
    confidence: float = Field(..., ge=0.0, le=1.0)
    confidence_category: Literal["High", "Medium", "Low"]
    confidence_methodology: str = "heuristic"
    score_breakdown: ScoreBreakdown
    positive_signals: list[str] = Field(default_factory=list)
    negative_signals: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    supporting_evidence: dict[str, str] = Field(default_factory=dict)
    reason: str
    recommended_action: str
    human_review_required: bool
    human_review_reason: Optional[str] = None
    hot_recall_priority: bool = False
    overrides_applied: list[str] = Field(default_factory=list)
    scoring_version: str
    model_name: str
    prompt_version: str
    is_mock: bool
    scored_at: datetime

    @model_validator(mode="after")
    def _validate_breakdown_sum(self) -> "ScoringResultOut":
        if self.score_breakdown.total != self.score:
            raise ValueError(
                f"Score ({self.score}) does not match breakdown sum ({self.score_breakdown.total})."
            )
        return self


class ScoringAnalyticsOut(BaseModel):
    """Aggregated scoring metrics across all scored leads in SQLite."""

    total_leads: int
    scored_leads: int
    hot_leads: int
    warm_leads: int
    cold_leads: int
    human_review_pending: int
    average_score: float
    average_confidence: float
    source_classification_counts: list[dict]
    score_values: list[int]
    confidence_values: list[float]
