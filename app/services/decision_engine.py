"""Routing and human-review decision engine kept separate from commercial classification."""

from dataclasses import dataclass
from typing import Literal, Optional

from app.services.confidence_engine import ConfidenceEvaluation
from app.services.guardrails import GuardrailReport
from app.services.scoring_rules import DeterministicScoreComputation


@dataclass
class RoutingDecision:
    """Operational next action and human-review routing decision."""

    recommended_action: str
    human_review_required: bool
    human_review_reason: Optional[str]


def decide_routing_action(
    score_comp: DeterministicScoreComputation,
    confidence_eval: ConfidenceEvaluation,
    guardrails: GuardrailReport,
    opted_out: bool = False,
) -> RoutingDecision:
    """Determine recommended next action & human-review flags independently of Hot/Warm/Cold label."""
    review_reasons: list[str] = []

    if guardrails.sensitive_case_detected and guardrails.sensitive_reason:
        review_reasons.append(f"Sensitive case ({guardrails.sensitive_reason})")
    if guardrails.prompt_injection_detected:
        review_reasons.append(
            f"Adversarial prompt injection ({', '.join(guardrails.injection_matches)})"
        )
    if guardrails.contradiction_detected and guardrails.contradiction_reason:
        review_reasons.append(f"Contradictory qualification data ({guardrails.contradiction_reason})")
    if confidence_eval.category == "Low":
        review_reasons.append(
            f"Low scoring confidence ({confidence_eval.confidence:.2f} < 0.65)"
        )

    human_review_required = len(review_reasons) > 0
    human_review_reason = "; ".join(review_reasons) if review_reasons else None

    if opted_out or guardrails.opted_out:
        return RoutingDecision(
            recommended_action="Suppress all automated outreach (customer opted out)",
            human_review_required=human_review_required,
            human_review_reason=human_review_reason,
        )

    if guardrails.sensitive_case_detected:
        return RoutingDecision(
            recommended_action="Immediate handover to human specialist",
            human_review_required=True,
            human_review_reason=human_review_reason,
        )

    if guardrails.prompt_injection_detected or guardrails.contradiction_detected:
        return RoutingDecision(
            recommended_action="Route to human review before any outbound action",
            human_review_required=True,
            human_review_reason=human_review_reason,
        )

    if human_review_required:
        if score_comp.hot_recall_priority:
            return RoutingDecision(
                recommended_action="Priority human review & targeted clarification (Hot-recall protection)",
                human_review_required=True,
                human_review_reason=human_review_reason,
            )
        return RoutingDecision(
            recommended_action="Route to human review due to low confidence",
            human_review_required=True,
            human_review_reason=human_review_reason,
        )

    classification: Literal["Hot", "Warm", "Cold"] = score_comp.classification
    if classification == "Hot":
        action = "Initiate consultation booking (ready for Phase 4 scheduling)"
    elif classification == "Warm":
        if score_comp.hot_recall_priority:
            action = "Priority personalized follow-up & clarification (Hot-recall candidate)"
        else:
            action = "Send personalized follow-up and capture missing details"
    else:
        if guardrails.spam_detected:
            action = "Park lead (spam / irrelevant enquiry)"
        else:
            action = "Low-touch nurture or park"

    return RoutingDecision(
        recommended_action=action,
        human_review_required=False,
        human_review_reason=None,
    )
