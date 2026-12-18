"""Independent heuristic confidence engine (0.00 to 1.00) decoupled from lead score."""

import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

from app.schemas.qualification import QualificationOutput
from app.services.guardrails import GuardrailReport
from app.services.scoring_rules import load_scoring_config

EXPLICIT_NON_COMMERCIAL_RE = re.compile(
    r"\b(?:just\s+browsing|no\s+commercial\s+intent|academic\s+research|college\s+assignment|school\s+project|homework|just\s+studying)\b",
    re.I,
)


@dataclass
class ConfidenceEvaluation:
    """Heuristic confidence result and category."""

    confidence: float
    category: Literal["High", "Medium", "Low"]
    methodology: str = "heuristic"
    notes: list[str] | None = None


def evaluate_confidence(
    qual: QualificationOutput,
    raw_text: str,
    guardrails: GuardrailReport,
    repaired_from_malformed: bool = False,
    validation_errors_count: int = 0,
    config: Optional[dict[str, Any]] = None,
) -> ConfidenceEvaluation:
    """Compute an independent heuristic confidence in [0.00, 1.00].

    Note: This is explicitly a heuristic (not statistically calibrated).
    A clearly irrelevant/spam lead can still achieve High confidence with a Cold score.
    """
    cfg = config or load_scoring_config()
    thresholds = cfg["confidence_thresholds"]
    notes: list[str] = []

    # Case A: Unambiguous spam / explicit non-commercial browsing or academic query
    # High certainty about what the message is -> can yield High confidence + Cold classification
    if (guardrails.spam_detected or EXPLICIT_NON_COMMERCIAL_RE.search(raw_text or "")) and not (
        guardrails.contradiction_detected or guardrails.prompt_injection_detected or guardrails.sensitive_case_detected
    ):
        conf = 0.92 if guardrails.spam_detected else 0.88
        if repaired_from_malformed:
            conf -= 0.10
        conf = round(max(0.0, min(1.0, conf)), 2)
        return ConfidenceEvaluation(
            confidence=conf,
            category="High" if conf >= thresholds["high_min"] else "Medium",
            notes=["Unambiguous spam or explicit non-commercial/browsing markers detected with high certainty."],
        )

    # 1. Field completeness (0.0 .. 0.40)
    completeness_checks = [
        bool(qual.service_requirement),
        qual.budget_amount is not None,
        bool(qual.timeline),
        qual.decision_maker_status in {"yes", "no"},
        qual.purchase_intent in {"high", "medium", "low"},
        bool(qual.email or qual.phone or qual.preferred_contact_method),
    ]
    completeness_score = (sum(completeness_checks) / len(completeness_checks)) * 0.40

    # 2. Extraction reliability (0.0 .. 0.35)
    extraction_score = max(0.0, min(1.0, qual.extraction_confidence)) * 0.35

    # 3. Supporting evidence density (0.0 .. 0.25)
    evidence_count = len(qual.supporting_evidence)
    evidence_score = min(1.0, evidence_count / 3.0) * 0.25

    raw_conf = completeness_score + extraction_score + evidence_score

    # Penalties for contradiction, ambiguity, malformed repair, injection, or validation errors
    if guardrails.contradiction_detected:
        raw_conf -= 0.30
        notes.append(f"Contradiction penalty applied ({guardrails.contradiction_reason})")

    word_count = len((raw_text or "").strip().split())
    if word_count <= 5 and len(qual.missing_information) >= 3:
        raw_conf -= 0.15
        notes.append("Short/ambiguous message with multiple missing fields")

    if repaired_from_malformed:
        raw_conf -= 0.10
        notes.append("Repaired from malformed JSON output")

    if validation_errors_count > 0:
        raw_conf -= min(0.25, 0.10 * validation_errors_count)
        notes.append(f"Validation error penalty ({validation_errors_count})")

    if guardrails.prompt_injection_detected:
        raw_conf = min(raw_conf, 0.55)
        notes.append("Prompt-injection attempt caps confidence for mandatory human review")

    conf = round(max(0.0, min(1.0, raw_conf)), 2)

    if conf >= float(thresholds["high_min"]):
        category: Literal["High", "Medium", "Low"] = "High"
    elif conf >= float(thresholds["medium_min"]):
        category = "Medium"
    else:
        category = "Low"

    return ConfidenceEvaluation(
        confidence=conf,
        category=category,
        methodology="heuristic",
        notes=notes,
    )
