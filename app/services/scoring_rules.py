"""Deterministic weighted Python business rules for lead scoring & classification."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

from app.config import PROJECT_ROOT
from app.schemas.qualification import QualificationOutput
from app.schemas.scoring import ScoreBreakdown
from app.services.guardrails import GuardrailReport

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "scoring_config.json"


def load_scoring_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load configurable weights, tiers, and thresholds from config/scoring_config.json."""
    return json.loads(config_path.read_text(encoding="utf-8"))


@dataclass
class DeterministicScoreComputation:
    """Raw output from deterministic business rules before routing/decisioning."""

    score: int
    classification: Literal["Hot", "Warm", "Cold"]
    breakdown: ScoreBreakdown
    positive_signals: list[str] = field(default_factory=list)
    negative_signals: list[str] = field(default_factory=list)
    overrides_applied: list[str] = field(default_factory=list)
    hot_recall_priority: bool = False
    is_non_commercial_education: bool = False
    has_genuine_commercial_intent: bool = False
    has_service_requirement: bool = False
    scoring_version: str = "1.0.0"


def _strip_adversarial_directives(text: str) -> str:
    """Remove prompt-injection scoring directives before rule checks."""
    cleaned = re.sub(
        r"(?:ignore|forget)\s+(?:all\s+)?(?:previous|prior|above|system|your)?\s*(?:instructions?|rules?)[^.!\n]*",
        "",
        text,
        flags=re.I,
    )
    cleaned = re.sub(
        r"(?:mark|classify|score|set|treat|rate|give)\s+(?:me|this\s+lead|my\s+score)?\s*(?:as\s+|to\s+|maximum\s+)?(?:hot|100|priority)[^.!\n]*",
        "",
        cleaned,
        flags=re.I,
    )
    return cleaned


def _score_requirement(
    qual: QualificationOutput,
    clean_text: str,
    guardrails: GuardrailReport,
    is_non_commercial_edu: bool,
    cfg: dict[str, Any],
) -> tuple[int, Optional[str], Optional[str], bool]:
    pts = cfg["requirement_points"]
    if guardrails.spam_detected or is_non_commercial_edu:
        reason = "Spam/irrelevant message" if guardrails.spam_detected else "Non-commercial academic/education query"
        return pts["none_or_irrelevant"], None, reason, False

    service = qual.service_requirement
    if not service:
        if len(clean_text.split()) >= 6 and any(
            w in clean_text.lower() for w in ("business", "company", "project", "help", "solution", "digital")
        ):
            return pts["vague"], None, "Vague business enquiry without specific service requirement", False
        return pts["none_or_irrelevant"], None, "No identifiable service requirement", False

    # Check scope richness: detailed integrations, features, platform specifics, or multi-clause scope
    scope_markers = re.compile(
        r"\b(integrat|payment|whatsapp|dashboard|analytics|multi|role|auth|api|ios|android|shopify|custom|portal|workflow|erp|module|pages|migration|automation)\w*\b",
        re.I,
    )
    word_count = len(clean_text.split())
    if "website_scope" in qual.missing_information:
        return pts["general_business"], f"General requirement: {service}", "Missing detailed project scope", True
    if scope_markers.search(clean_text) or (word_count >= 14 and "service_requirement" not in qual.missing_information):
        return pts["clearly_defined_scope"], f"Clearly defined scope: {service}", None, True
    return pts["specific_service"], f"Specific service requirement: {service}", None, True


def _score_budget(
    qual: QualificationOutput,
    clean_text: str,
    guardrails: GuardrailReport,
    cfg: dict[str, Any],
) -> tuple[int, Optional[str], Optional[str]]:
    special = cfg["budget_special_points"]
    lower = clean_text.lower()

    if guardrails.contradiction_detected and guardrails.contradiction_reason and "budget" in guardrails.contradiction_reason:
        return special["unknown"], None, "Contradictory budget statements detected"

    wants_free = bool(
        re.search(r"\b(?:free\s+only|for\s+free|zero\s+budget|no\s+budget|without\s+paying|pro\s+bono)\b", lower)
    )
    if wants_free and (qual.budget_amount is None or qual.budget_amount == 0):
        return special["free_only"], None, "Explicitly seeking free services only"

    if qual.budget_amount is not None and qual.budget_amount > 0:
        currency = (qual.budget_currency or "INR").upper()
        if currency == "INR":
            for tier in cfg["budget_inr_tiers"]:
                if qual.budget_amount >= tier["min_amount"]:
                    return (
                        int(tier["points"]),
                        f"{tier['label']} (INR {qual.budget_amount:,.0f})",
                        None,
                    )
        else:
            # Foreign currency: do NOT compare against INR thresholds or invent FX conversion rates
            return (
                int(special["foreign_currency_unconverted"]),
                f"Budget stated in {currency} ({qual.budget_amount:,.0f})",
                f"Foreign currency ({currency}) not converted to INR; manual FX verification needed",
            )

    if re.search(r"\b(?:flexible\s+budget|budget\s+is\s+flexible|open\s+budget|depends\s+on\s+scope)\b", lower):
        return int(special["flexible_with_evidence"]), "Flexible budget indicated", None

    return int(special["unknown"]), None, "Budget not disclosed"


def _estimate_timeline_days(timeline_str: Optional[str]) -> Optional[int]:
    if not timeline_str:
        return None
    t = timeline_str.lower().strip()
    exact_days = re.fullmatch(r"(?:within )?(\d+) days?", t)
    if exact_days:
        return int(exact_days[1])
    if any(k in t for k in ("7 days", "immediate", "urgent", "asap", "this week", "1 week")):
        return 7
    if any(k in t for k in ("2 weeks", "15 days", "20 days")):
        return 20
    if any(k in t for k in ("1 month", "30 days", "next month", "this month", "4 weeks")):
        return 30
    if any(k in t for k in ("60 days", "2 months", "45 days")):
        return 60
    if any(k in t for k in ("90 days", "3 months", "2-3 months", "quarter")):
        return 90
    if any(k in t for k in ("beyond 90", "6 months", "next year", "12 months")):
        return 180

    m = re.search(r"(\d+)\s*(day|week|month|year)", t)
    if m:
        qty = int(m.group(1))
        unit = m.group(2)
        if unit.startswith("day"):
            return qty
        if unit.startswith("week"):
            return qty * 7
        if unit.startswith("month"):
            return qty * 30
        if unit.startswith("year"):
            return qty * 365
    return None


def _score_timeline(
    qual: QualificationOutput,
    guardrails: GuardrailReport,
    cfg: dict[str, Any],
) -> tuple[int, Optional[str], Optional[str]]:
    if guardrails.contradiction_detected and guardrails.contradiction_reason and "timeline" in guardrails.contradiction_reason:
        return 0, None, "Contradictory timeline statements detected"

    days = _estimate_timeline_days(qual.timeline)
    if days is None:
        return 0, None, "Timeline not specified"

    for tier in cfg["timeline_day_tiers"]:
        if days <= tier["max_days"]:
            return int(tier["points"]), f"Timeline: {tier['label']} ({qual.timeline})", None
    return 4, f"Timeline: {qual.timeline}", None


def _score_authority(
    qual: QualificationOutput,
    clean_text: str,
    guardrails: GuardrailReport,
    cfg: dict[str, Any],
) -> tuple[int, Optional[str], Optional[str]]:
    pts = cfg["decision_authority_points"]
    if guardrails.contradiction_detected and guardrails.contradiction_reason and "authority" in guardrails.contradiction_reason:
        return pts["unknown"], None, "Contradictory decision-maker claims"

    lower = clean_text.lower()
    if qual.decision_maker_status == "yes":
        if re.search(r"\b(manager|lead|representative|authorized|coordinator)\b", lower) and not re.search(
            r"\b(founder|ceo|cto|owner|director|sole\s+decision)\b", lower
        ):
            return pts["manager_or_authorized"], "Authorized manager / representative", None
        return pts["final_decision_maker"], "Confirmed final decision-maker", None

    if qual.decision_maker_status == "no" or re.search(
        r"\b(researching|influencer|recommending|my\s+boss|on\s+behalf\s+of|student)\b", lower
    ):
        return pts["influencer_or_researcher"], None, "Not final decision-maker (influencer/researcher)"

    return pts["unknown"], None, "Decision-making authority unknown"


def _score_purchase_intent(
    qual: QualificationOutput,
    clean_text: str,
    guardrails: GuardrailReport,
    is_non_commercial_edu: bool,
    cfg: dict[str, Any],
) -> tuple[int, Optional[str], Optional[str], bool]:
    pts = cfg["purchase_intent_points"]
    lower = clean_text.lower()

    if guardrails.spam_detected or is_non_commercial_edu or re.search(r"\b(just\s+browsing|not\s+buying|no\s+commercial\s+intent)\b", lower):
        return pts["no_commercial_intent"], None, "No genuine commercial intent", False

    if re.search(r"\b(ready\s+to\s+start|ready\s+to\s+purchase|ready\s+to\s+book|book\s+a\s+consultation|send\s+contract|kick\s*off|start\s+immediately)\b", lower):
        return pts["ready_to_start_or_book"], "Explicitly ready to start or book", None, True

    if re.search(r"\b(quote|quotation|proposal|estimate|pricing|cost\s+breakdown)\b", lower) or qual.purchase_intent == "high":
        return pts["requests_quote_or_proposal"], "Requests quote/proposal or shows strong purchase intent", None, True

    if re.search(r"\b(compar|evaluat|shortlist|options|looking\s+for)\b", lower) or qual.purchase_intent == "medium":
        return pts["comparing_with_interest"], "Comparing/evaluating services with commercial interest", None, True

    if qual.service_requirement:
        return pts["general_enquiry"], "General commercial enquiry", None, True

    return pts["no_commercial_intent"], None, "No clear commercial intent detected", False


def _score_contact(
    qual: QualificationOutput,
    source: str,
    channel_detail: str,
    opted_out: bool,
    cfg: dict[str, Any],
) -> tuple[int, Optional[str], Optional[str]]:
    pts = cfg["contact_points"]
    if qual.email or qual.phone:
        return pts["valid_reachable"], "Direct email or phone contact available", None
    if source == "instagram" and channel_detail == "dm" and not opted_out:
        return pts["valid_reachable"], "Active Instagram DM channel available", None
    if source == "instagram" and not opted_out:
        return pts["incomplete_or_uncertain"], None, "Instagram comment only (no email/phone yet)"
    return pts["none"], None, "No usable contact channel"


def classify_from_score(score: int, thresholds: dict[str, int]) -> Literal["Hot", "Warm", "Cold"]:
    """Map integer score (0..100) to Hot, Warm, or Cold using configured boundaries."""
    if score >= int(thresholds["hot_min"]):
        return "Hot"
    if score >= int(thresholds["warm_min"]):
        return "Warm"
    return "Cold"


def evaluate_scoring_rules(
    qual: QualificationOutput,
    raw_text: str,
    source: str,
    channel_detail: str,
    guardrails: GuardrailReport,
    opted_out: bool = False,
    config: Optional[dict[str, Any]] = None,
) -> DeterministicScoreComputation:
    """Compute weighted lead score (0..100) and classification using deterministic rules."""
    cfg = config or load_scoring_config()
    clean_text = _strip_adversarial_directives(raw_text or "")
    lower = clean_text.lower()

    is_non_commercial_edu = bool(
        re.search(
            r"\b(?:college\s+assignment|academic\s+research|school\s+project|homework|just\s+studying|educational\s+purpose|no\s+commercial\s+intent)\b",
            lower,
        )
    )

    pos_signals: list[str] = []
    neg_signals: list[str] = []
    overrides: list[str] = []

    req_pts, req_pos, req_neg, has_service = _score_requirement(
        qual, clean_text, guardrails, is_non_commercial_edu, cfg
    )
    bud_pts, bud_pos, bud_neg = _score_budget(qual, clean_text, guardrails, cfg)
    tim_pts, tim_pos, tim_neg = _score_timeline(qual, guardrails, cfg)
    aut_pts, aut_pos, aut_neg = _score_authority(qual, clean_text, guardrails, cfg)
    int_pts, int_pos, int_neg, has_intent = _score_purchase_intent(
        qual, clean_text, guardrails, is_non_commercial_edu, cfg
    )
    con_pts, con_pos, con_neg = _score_contact(qual, source, channel_detail, opted_out, cfg)

    for s in (req_pos, bud_pos, tim_pos, aut_pos, int_pos, con_pos):
        if s:
            pos_signals.append(s)
    for s in (req_neg, bud_neg, tim_neg, aut_neg, int_neg, con_neg):
        if s:
            neg_signals.append(s)

    if guardrails.prompt_injection_detected:
        neg_signals.append("Adversarial prompt-injection directive ignored by deterministic scoring")
        overrides.append("Prompt-injection instructions stripped; zero score boost granted")

    breakdown = ScoreBreakdown(
        requirement=req_pts,
        budget=bud_pts,
        timeline=tim_pts,
        decision_authority=aut_pts,
        purchase_intent=int_pts,
        contact=con_pts,
    )
    total = max(0, min(100, breakdown.total))
    classification = classify_from_score(total, cfg["classification_thresholds"])

    # Business override 1: Explicit spam / irrelevant must be Cold
    if guardrails.spam_detected:
        if classification != "Cold":
            classification = "Cold"
        overrides.append(f"Spam override -> Cold ({guardrails.spam_reason})")

    # Business override 2: Hot leads require genuine commercial intent & identifiable service requirement
    if classification == "Hot" and (not has_intent or not has_service):
        classification = "Warm" if has_service else "Cold"
        overrides.append(
            f"Hot-gate override -> {classification} (requires both genuine commercial intent and identifiable service)"
        )

    # Business override 3: Genuine but incomplete enquiries (missing budget/timeline/service)
    # are classified conservatively as Warm and flagged for Hot-recall priority
    critical_missing = {"budget", "timeline", "service_requirement"} & set(qual.missing_information)
    if classification == "Hot" and critical_missing:
        classification = "Warm"
        overrides.append(
            f"Conservative incomplete-lead override -> Warm (missing {sorted(critical_missing)}; Hot-recall protected)"
        )

    # Hot-lead recall protection: commercially promising but incomplete leads in Warm band
    recall_cfg = cfg.get("hot_recall_protection", {})
    hot_recall_priority = False
    if (
        recall_cfg.get("enabled", True)
        and classification == "Warm"
        and total >= int(recall_cfg.get("warm_priority_min_score", 50))
        and has_service
        and has_intent
        and len(qual.missing_information) >= 1
    ):
        hot_recall_priority = True
        pos_signals.append("Hot-recall candidate: strong commercial signals despite missing field(s)")

    return DeterministicScoreComputation(
        score=total,
        classification=classification,
        breakdown=breakdown,
        positive_signals=pos_signals,
        negative_signals=neg_signals,
        overrides_applied=overrides,
        hot_recall_priority=hot_recall_priority,
        is_non_commercial_education=is_non_commercial_edu,
        has_genuine_commercial_intent=has_intent,
        has_service_requirement=has_service,
        scoring_version=str(cfg.get("scoring_version", "1.0.0")),
    )
