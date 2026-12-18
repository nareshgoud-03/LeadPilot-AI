"""Hybrid Scoring Agent combining LLM-extracted signals with deterministic Python scoring."""

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from app.schemas.qualification import QualificationOutput
from app.schemas.scoring import ScoringResultOut
from app.services.confidence_engine import evaluate_confidence
from app.services.decision_engine import decide_routing_action
from app.services.guardrails import GuardrailReport, evaluate_guardrails
from app.services.scoring_rules import evaluate_scoring_rules, load_scoring_config


class ScoringAgent:
    """Orchestrates deterministic scoring, independent confidence, and routing decisions."""

    def __init__(self, config: Optional[dict[str, Any]] = None) -> None:
        self.config = config or load_scoring_config()

    def score_lead(
        self,
        lead_id: int,
        qualification: QualificationOutput,
        raw_text: str,
        source: str,
        channel_detail: str = "web_form",
        opted_out: bool = False,
        previous_classification: Optional[Literal["Hot", "Warm", "Cold"]] = None,
        repaired_from_malformed: bool = False,
        validation_errors_count: int = 0,
        model_name: str = "mock-deterministic-v1",
        prompt_version: str = "v2",
        is_mock: bool = True,
        guardrails: Optional[GuardrailReport] = None,
    ) -> ScoringResultOut:
        """Calculate complete explainable scoring output for a qualified lead."""
        active_guardrails = guardrails or evaluate_guardrails(raw_text)

        score_comp = evaluate_scoring_rules(
            qual=qualification,
            raw_text=raw_text,
            source=source,
            channel_detail=channel_detail,
            guardrails=active_guardrails,
            opted_out=opted_out,
            config=self.config,
        )

        conf_eval = evaluate_confidence(
            qual=qualification,
            raw_text=raw_text,
            guardrails=active_guardrails,
            repaired_from_malformed=repaired_from_malformed,
            validation_errors_count=validation_errors_count,
            config=self.config,
        )

        routing = decide_routing_action(
            score_comp=score_comp,
            confidence_eval=conf_eval,
            guardrails=active_guardrails,
            opted_out=opted_out,
        )

        reason = self._build_explanation(score_comp, conf_eval, routing)

        return ScoringResultOut(
            lead_id=lead_id,
            score=score_comp.score,
            classification=score_comp.classification,
            previous_classification=previous_classification,
            confidence=conf_eval.confidence,
            confidence_category=conf_eval.category,
            confidence_methodology=conf_eval.methodology,
            score_breakdown=score_comp.breakdown,
            positive_signals=score_comp.positive_signals,
            negative_signals=score_comp.negative_signals,
            missing_information=qualification.missing_information,
            supporting_evidence=qualification.supporting_evidence,
            reason=reason,
            recommended_action=routing.recommended_action,
            human_review_required=routing.human_review_required,
            human_review_reason=routing.human_review_reason,
            hot_recall_priority=score_comp.hot_recall_priority,
            overrides_applied=score_comp.overrides_applied,
            scoring_version=score_comp.scoring_version,
            model_name=model_name,
            prompt_version=prompt_version,
            is_mock=is_mock,
            scored_at=datetime.now(timezone.utc),
        )

    @staticmethod
    def _build_explanation(score_comp: Any, conf_eval: Any, routing: Any) -> str:
        pos_part = "; ".join(score_comp.positive_signals[:3]) if score_comp.positive_signals else "minimal positive commercial signals"
        neg_part = "; ".join(score_comp.negative_signals[:2]) if score_comp.negative_signals else "no major gaps"
        override_note = f" Overrides: {'; '.join(score_comp.overrides_applied)}." if score_comp.overrides_applied else ""
        return (
            f"Scored {score_comp.score}/100 ({score_comp.classification}) with {conf_eval.category} "
            f"heuristic confidence ({conf_eval.confidence:.2f}). Key positives: {pos_part}. "
            f"Gaps/risks: {neg_part}.{override_note} Next: {routing.recommended_action}."
        )
