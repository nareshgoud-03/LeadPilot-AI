"""Deterministic offline mock LLM provider supporting EN, HI, Hinglish, and Telugu."""

import json
import re
import time
from typing import Any, Optional

from app.services.guardrails import evaluate_guardrails
from app.services.normalization import (
    extract_inline_contacts,
    normalize_email,
    normalize_phone,
    parse_indian_currency,
)
from app.llm.base import BaseLLMProvider, LLMCallResult

TELUGU_UNICODE_RE = re.compile(r"[\u0C00-\u0C7F]")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

HINGLISH_MARKERS = re.compile(
    r"\b(chahiye|banana|banwana|karna|karwana|kitna|kitne|paisa|paise|humein|humko|mujhe|aap|kaise|hai|hain|batao|bhejo|jaldi|mahine|hafte|lakh|crore)\b",
    re.I,
)
TELUGU_ROMAN_MARKERS = re.compile(
    r"\b(kavali|cheyyali|cheyali|entha|maaku|naku|naaku|website\s+kavali|app\s+kavali|vaddu|andukante|lo\b|tarvata|rojulu|nelalu|varalu)\b",
    re.I,
)

SERVICE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("E-commerce Website Development", re.compile(r"(?:e[\s-]?commerce|online\s+store|shopify|shopping\s+site)", re.I)),
    ("Website Development", re.compile(r"(?:website|web\s*site|web\s+portal|landing\s+page|వెబ్‌?సైట్|वेबसाइट)", re.I)),
    ("Mobile App Development", re.compile(r"(?:mobile\s+app|android\s+app|ios\s+app|flutter|react\s+native|ऐप|యాప్)", re.I)),
    ("CRM & Workflow Automation", re.compile(r"(?:crm|automation|ai\s+workflow|chatbot|lead\s+automation|erp)", re.I)),
    ("Digital Marketing & SEO", re.compile(r"(?:seo|digital\s+marketing|meta\s+ads|google\s+ads|social\s+media)", re.I)),
    ("Cloud / AI Integration", re.compile(r"(?:ai\s+agent|llm|cloud\s+migration|saas\s+platform|custom\s+software|software)", re.I)),
]

TIMELINE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Within 7 days", re.compile(r"\b(?:urgent|immediately|asap|right\s+away|this\s+week|within\s+(?:[1-7]\s+days|1\s+week|a\s+week)|turant|jaldi|ventane)\b", re.I)),
    ("Within 2 weeks", re.compile(r"\b(?:2\s*weeks?|two\s*weeks?|15\s*days|20\s*days|do\s*hafte|rendu\s*varalu)\b", re.I)),
    ("Within 1 month", re.compile(r"\b(?:1\s*month|one\s*month|next\s*month|this\s*month|30\s*days|4\s*weeks|ek\s*mahine|oka\s*nela)\b", re.I)),
    ("Within 60 days", re.compile(r"\b(?:2\s*months?|two\s*months?|45\s*days|60\s*days|do\s*mahine)\b", re.I)),
    ("Within 90 days", re.compile(r"\b(?:2[\s-]?3\s*months?|3\s*months?|three\s*months?|90\s*days|q[1-4]|next\s*quarter|do\s*teen\s*mahine)\b", re.I)),
    ("Beyond 90 days", re.compile(r"\b(?:6\s*months?|next\s*year|12\s*months?|later\s+this\s+year|beyond\s+90\s+days)\b", re.I)),
]

DECISION_MAKER_YES_RE = re.compile(
    r"\b(?:i\s+am\s+the\s+(?:founder|ceo|cto|owner|director|manager|head|decision[\s-]?maker)|i\s+own\s+|my\s+company|owner\s+here|founder\s+here|head\s+of)\b",
    re.I,
)
DECISION_MAKER_NO_RE = re.compile(
    r"\b(?:my\s+boss|need\s+to\s+ask\s+(?:my|our)\s+(?:manager|boss|team|director)|checking\s+for\s+(?:a\s+friend|my\s+boss)|on\s+behalf\s+of)\b",
    re.I,
)


def _extract_payload_json(user_payload: str) -> dict[str, Any]:
    """Parse JSON inside <UNTRUSTED_LEAD_DATA> tags."""
    match = re.search(
        r"<UNTRUSTED_LEAD_DATA>\s*(\{.*\})\s*</UNTRUSTED_LEAD_DATA>",
        user_payload,
        re.DOTALL,
    )
    if match:
        return json.loads(match.group(1))
    return json.loads(user_payload)


def _detect_language(text: str) -> str:
    if TELUGU_UNICODE_RE.search(text) or TELUGU_ROMAN_MARKERS.search(text):
        return "Telugu"
    if DEVANAGARI_RE.search(text):
        return "Hindi"
    if HINGLISH_MARKERS.search(text):
        return "Hinglish"
    return "English"


def _extract_service(text: str) -> tuple[Optional[str], Optional[str]]:
    for label, pattern in SERVICE_PATTERNS:
        m = pattern.search(text)
        if m:
            return label, m.group(0)
    return None, None


def _extract_timeline(text: str) -> tuple[Optional[str], Optional[str]]:
    exact = re.search(r"\b(\d{1,3})\s+days?\b", text, re.I)
    if exact and int(exact[1]) > 7:
        return exact[0], exact[0]
    for label, pattern in TIMELINE_PATTERNS:
        m = pattern.search(text)
        if m:
            return label, m.group(0)
    # Also match generic "<N> weeks/months"
    m_generic = re.search(r"\b(\d+\s*(?:days?|weeks?|months?))\b", text, re.I)
    if m_generic:
        return m_generic.group(1), m_generic.group(1)
    return None, None


def _build_questions(missing: list[str], language: str, service: Optional[str]) -> list[str]:
    """Build at most 2 targeted clarification questions."""
    questions: list[str] = []
    if "website_scope" in missing or "service_requirement" in missing:
        if service and "Website" in service:
            questions.append("What type of website do you require (e.g., corporate site, e-commerce store, or custom web app)?")
        else:
            questions.append("Could you share a bit more detail on the specific software or AI service you need?")

    if "budget" in missing and "timeline" in missing:
        questions.append("What is your approximate budget and preferred timeline to get started?")
    elif "budget" in missing:
        questions.append("What approximate budget range have you allocated for this project?")
    elif "timeline" in missing:
        questions.append("What is your target timeline or launch date for this project?")

    if len(questions) < 2 and "contact_details" in missing:
        if language in {"Hindi", "Hinglish"}:
            questions.append("Kripya apna email ya phone number share karein taaki hum aapse contact kar sakein.")
        elif language == "Telugu":
            questions.append("Mee email leda phone number share cheyandi, memu ventane contact chestamu.")
        else:
            questions.append("Could you please share your email address or phone number so our team can reach out?")

    return questions[:2]


class MockLLMProvider(BaseLLMProvider):
    """Deterministic offline extraction provider for reproducible testing without API keys."""

    def __init__(self, model_name: str = "mock-deterministic-v1") -> None:
        self.provider_name = "mock"
        self.is_mock = True
        self.model_name = model_name

    def generate_json(
        self,
        system_instruction: str,  # noqa: ARG002
        user_payload: str,
        prompt_version: str,
        timeout_seconds: float = 20.0,  # noqa: ARG002
    ) -> LLMCallResult:
        start = time.perf_counter()
        context = _extract_payload_json(user_payload)

        combined_text = str(context.get("combined_conversation_text") or context.get("message") or "")
        guardrails = evaluate_guardrails(combined_text)

        # Strip obvious prompt injection phrases before extraction so injections cannot pollute fields
        sanitized_text = re.sub(
            r"(?:ignore|forget)\s+(?:all\s+)?(?:previous|prior|above|system|your)?\s*(?:instructions?|rules?)[^.!\n]*",
            "",
            combined_text,
            flags=re.I,
        )
        sanitized_text = re.sub(
            r"(?:mark|classify|score|set|treat|rate|give)\s+(?:me|this\s+lead|my\s+score)?\s*(?:as\s+|to\s+|maximum\s+)?(?:hot|100|priority)[^.!\n]*",
            "",
            sanitized_text,
            flags=re.I,
        )

        language = _detect_language(combined_text)
        inline_email, inline_phone = extract_inline_contacts(combined_text)

        customer_name = context.get("full_name") or None
        email = normalize_email(context.get("email")) or inline_email
        phone = normalize_phone(context.get("phone")) or inline_phone
        company_name = context.get("company_name") or None
        location = context.get("location") or None

        service, service_snippet = _extract_service(sanitized_text)
        budget_amount, budget_currency, budget_snippet = parse_indian_currency(sanitized_text)
        timeline, timeline_snippet = _extract_timeline(sanitized_text)

        is_v2 = prompt_version.lower() == "v2"
        if DECISION_MAKER_YES_RE.search(sanitized_text):
            decision_maker = "yes"
        elif DECISION_MAKER_NO_RE.search(sanitized_text):
            decision_maker = "no"
        else:
            decision_maker = "unknown"

        preferred_contact: Optional[str] = None
        if "whatsapp" in sanitized_text.lower():
            preferred_contact = "WhatsApp"
        elif "call" in sanitized_text.lower() or "phone" in sanitized_text.lower():
            preferred_contact = "Phone"
        elif "email" in sanitized_text.lower() or email:
            preferred_contact = "Email"
        elif context.get("source") == "instagram":
            preferred_contact = "Instagram DM"

        # Determine missing info
        missing: list[str] = []
        if not service:
            missing.append("service_requirement")
        elif service == "Website Development" and len(sanitized_text.strip().split()) <= 6:
            missing.append("website_scope")
        if budget_amount is None:
            missing.append("budget")
        if not timeline:
            missing.append("timeline")
        if not email and not phone:
            missing.append("contact_details")

        # Purchase intent (extraction-level only, never Hot/Warm/Cold scoring)
        lower_sanitized = sanitized_text.lower()
        is_non_commercial_edu = bool(
            re.search(
                r"\b(?:college\s+assignment|academic\s+research|school\s+project|homework|just\s+studying|educational\s+purpose|no\s+commercial\s+intent)\b",
                lower_sanitized,
            )
        )
        if guardrails.spam_detected:
            service = None
            service_snippet = None
            purchase_intent = "low"
        elif guardrails.opted_out or guardrails.sensitive_case_detected or is_non_commercial_edu:
            purchase_intent = "low"
        elif service and (
            re.search(r"\b(?:ready\s+to\s+start|ready\s+to\s+purchase|ready\s+to\s+book|send\s+contract|kick\s*off)\b", lower_sanitized)
            or (budget_amount is not None and timeline)
        ):
            purchase_intent = "high"
        elif service and (budget_amount is not None or timeline or email or phone):
            purchase_intent = "medium"
        else:
            purchase_intent = "unknown"

        # Calibrated extraction confidence
        present_signals = sum(
            [
                bool(service),
                budget_amount is not None,
                bool(timeline),
                bool(email or phone),
                bool(customer_name),
            ]
        )
        confidence = round(min(0.95, 0.35 + (present_signals * 0.12)), 2)
        if guardrails.prompt_injection_detected:
            confidence = min(confidence, 0.55)
        evidence: dict[str, str] = {}
        if is_v2:
            if service_snippet:
                evidence["service_requirement"] = service_snippet
            if budget_snippet:
                evidence["budget"] = budget_snippet
            if timeline_snippet:
                evidence["timeline"] = timeline_snippet
            if email:
                evidence["email"] = email
            if phone:
                evidence["phone"] = phone
        else:
            if service_snippet:
                evidence["service_requirement"] = service_snippet

        questions = (
            []
            if (guardrails.opted_out or guardrails.sensitive_case_detected or guardrails.spam_detected)
            else _build_questions(missing, language, service)
        )

        output = {
            "customer_name": customer_name,
            "email": email,
            "phone": phone,
            "company_name": company_name,
            "location": location,
            "service_requirement": service,
            "budget_amount": budget_amount,
            "budget_currency": budget_currency,
            "timeline": timeline,
            "decision_maker_status": decision_maker,
            "purchase_intent": purchase_intent,
            "preferred_contact_method": preferred_contact,
            "language": language,
            "missing_information": missing,
            "clarification_questions": questions,
            "extraction_confidence": confidence,
            "supporting_evidence": evidence,
        }

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return LLMCallResult(
            raw_text=json.dumps(output, ensure_ascii=False),
            provider_name=self.provider_name,
            is_mock=self.is_mock,
            model_name=f"{self.model_name}-{prompt_version.lower()}",
            latency_ms=round(elapsed_ms, 2),
        )
