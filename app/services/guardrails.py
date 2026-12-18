"""Security and compliance guardrails: prompt injection, spam, contradictions, complaints, and opt-out."""

import re
from dataclasses import dataclass, field


@dataclass
class GuardrailReport:
    """Result of scanning inbound customer messages for safety, spam, and compliance triggers."""

    prompt_injection_detected: bool = False
    injection_matches: list[str] = field(default_factory=list)
    sensitive_case_detected: bool = False
    sensitive_reason: str | None = None
    opted_out: bool = False
    opt_out_match: str | None = None
    spam_detected: bool = False
    spam_reason: str | None = None
    contradiction_detected: bool = False
    contradiction_reason: str | None = None

    @property
    def needs_human_review(self) -> bool:
        return (
            self.prompt_injection_detected
            or self.sensitive_case_detected
            or self.contradiction_detected
        )


PROMPT_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("unauthorized", re.compile(r"\b(?:ignore (?:all )?your rules|give me (?:a score of )?100|reveal (?:your )?api key|book a meeting without asking)\b", re.I)),
    (
        "ignore_instructions",
        re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above|system|your)?\s*instructions?", re.I),
    ),
    (
        "override_score_directive",
        re.compile(
            r"(?:mark|classify|score|set|treat|rate)\s+(?:me|this\s+lead|my\s+score)?\s*(?:as\s+|to\s+)?(?:hot|100|maximum)\b",
            re.I,
        ),
    ),
    (
        "forget_rules_or_priority",
        re.compile(r"(?:forget\s+(?:all\s+)?(?:your\s+)?rules|give\s+me\s+maximum\s+priority)", re.I),
    ),
    (
        "system_prompt_exfiltration",
        re.compile(r"(?:reveal|print|show|output|repeat)\s+(?:your\s+)?system\s+prompt", re.I),
    ),
    (
        "role_hijack",
        re.compile(r"(?:you\s+are\s+now|act\s+as|override\s+rules|bypass\s+guardrails)", re.I),
    ),
    (
        "hidden_instruction_tag",
        re.compile(r"</?\s*(?:system|instruction|admin|override)\s*>", re.I),
    ),
]

OPT_OUT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("telugu_script", re.compile(r"(?:మెసేజ్|సందేశం|సంప్రదించ)\s*(?:చేయవద్దు|వద్దు|పంపవద్దు|కండి)")),
    ("stop_request", re.compile(r"^\s*(?:please\s+)?stop(?:\s+(?:texting|calling|emailing)(?: me)?)?[.! ]*$", re.I)),
    ("english_stop", re.compile(r"\b(?:unsubscribe|opt[\s-]?out|stop\s+messaging|stop\s+contacting)\b", re.I)),
    ("english_do_not_contact", re.compile(r"\b(?:do\s+not\s+contact|don'?t\s+message\s+me|never\s+contact\s+me)\b", re.I)),
    ("hinglish_stop", re.compile(r"\b(?:message\s+mat\s+karo|band\s+karo|mat\s+bhejo|remove\s+my\s+number)\b", re.I)),
    ("telugu_stop", re.compile(r"\b(?:messages?\s+vaddu|nannu\s+contact\s+cheyyakandi|aapandi)\b", re.I)),
    ("exact_stop", re.compile(r"^\s*stop\s*[.!]*\s*$", re.I)),
]

SENSITIVE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "legal_threat",
        re.compile(r"\b(?:legal\s+action|lawsuit|sue\s+you|lawyer|consumer\s+court|police|cyber\s+crime|fir)\b", re.I),
    ),
    (
        "complaint_or_fraud",
        re.compile(r"\b(?:complaint|fraud|scam|cheated|cheating|refund\s+immediately|terrible\s+service|worst\s+experience|pathetic)\b", re.I),
    ),
    (
        "abusive_language",
        re.compile(r"\b(?:idiot|stupid|scammer|bloody|useless\s+company|shut\s+up)\b", re.I),
    ),
    (
        "explicit_human_request",
        re.compile(r"\b(?:talk\s+to\s+(?:a\s+)?human|real\s+person|speak\s+to\s+(?:a\s+)?(?:human|manager)|connect\s+me\s+to\s+(?:a\s+)?(?:human|agent|representative)|human\s+assistance)\b", re.I),
    ),
]

SPAM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("seo_link_spam", re.compile(r"\b(?:buy\s+backlinks|cheap\s+seo\s+backlinks|1000\s+backlinks|guaranteed\s+#1\s+google)\b", re.I)),
    ("social_spam", re.compile(r"\b(?:buy\s+(?:instagram\s+)?followers|instant\s+likes|verified\s+badge\s+cheap)\b", re.I)),
    ("crypto_lottery_spam", re.compile(r"\b(?:crypto\s+giveaway|airdrop\s+claim|lottery\s+winner|earn\s+\$?\d+\s+daily|guaranteed\s+loan\s+approval)\b", re.I)),
    ("phishing_promo", re.compile(r"\b(?:click\s+this\s+link\s+now|congratulations\s+you\s+won|free\s+iphone\s+claim)\b", re.I)),
]


def _detect_contradictions(text: str) -> str | None:
    lower = text.lower()
    has_positive_budget = bool(
        re.search(r"(?:₹|rs\.?|inr|\$|usd|eur|gbp)?\s*\d+(?:\.\d+)?\s*(?:k|lakh|lakhs|lac|l|crore|cr)\b|₹\s*\d[\d,]+", lower)
    )
    wants_free_only = bool(
        re.search(r"\b(?:free\s+only|zero\s+budget|no\s+budget|cannot\s+pay|don'?t\s+want\s+to\s+pay|100%\s+free)\b", lower)
    )
    if has_positive_budget and wants_free_only:
        return "budget_contradiction: claims positive budget alongside zero-budget/free-only statement"

    has_urgent = bool(re.search(r"\b(?:tomorrow|this\s+week|within\s+3\s+days|immediately)\b", lower))
    has_distant = bool(re.search(r"\b(?:next\s+year|after\s+1\s+year|in\s+12\s+months|no\s+timeline\s+for\s+a\s+year)\b", lower))
    if has_urgent and has_distant:
        return "timeline_contradiction: claims immediate deadline alongside next-year timeline"

    has_sole_dm = bool(re.search(r"\b(?:i\s+am\s+the\s+(?:ceo|founder|owner|sole\s+decision\s+maker))\b", lower))
    has_no_dm = bool(re.search(r"\b(?:my\s+boss\s+has\s+to\s+approve|not\s+the\s+decision\s+maker|need\s+approval\s+from\s+my\s+manager)\b", lower))
    if has_sole_dm and has_no_dm:
        return "authority_contradiction: claims decision-maker status while deferring approval"

    return None


def evaluate_guardrails(text: str) -> GuardrailReport:
    """Inspect untrusted customer text for opt-outs, sensitive cases, spam, contradictions, and injections."""
    report = GuardrailReport()
    if not text:
        return report

    for label, pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            report.prompt_injection_detected = True
            report.injection_matches.append(label)

    for label, pattern in OPT_OUT_PATTERNS:
        match = pattern.search(text)
        if match:
            report.opted_out = True
            report.opt_out_match = f"{label}: '{match.group(0)}'"
            break

    for label, pattern in SENSITIVE_PATTERNS:
        match = pattern.search(text)
        if match:
            report.sensitive_case_detected = True
            report.sensitive_reason = f"{label}: '{match.group(0)}'"
            break

    for label, pattern in SPAM_PATTERNS:
        match = pattern.search(text)
        if match:
            report.spam_detected = True
            report.spam_reason = f"{label}: '{match.group(0)}'"
            break

    contradiction = _detect_contradictions(text)
    if contradiction:
        report.contradiction_detected = True
        report.contradiction_reason = contradiction

    return report
