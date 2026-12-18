"""Normalization helpers for contacts, source payloads, and Indian currency strings."""

import re
from typing import Optional

from app.schemas.lead import InstagramLeadIn, NormalizedLeadEvent, WebsiteLeadIn

EMAIL_INLINE_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
PHONE_INLINE_RE = re.compile(r"(?:\+?91[\s\-]?)?(?:0)?([6-9]\d{9})\b|\+?\d[\d\s\-()]{8,15}\d")


def normalize_email(email: Optional[str]) -> Optional[str]:
    """Normalize email to lowercase stripped form."""
    if not email:
        return None
    cleaned = email.strip().lower()
    return cleaned if "@" in cleaned else None


def normalize_phone(phone: Optional[str]) -> Optional[str]:
    """Normalize phone numbers; Indian 10-digit mobile numbers normalize to +91XXXXXXXXXX."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return None
    if len(digits) == 10 and digits[0] in {"6", "7", "8", "9"}:
        return f"+91{digits}"
    if len(digits) == 11 and digits.startswith("0") and digits[1] in {"6", "7", "8", "9"}:
        return f"+91{digits[1:]}"
    if len(digits) == 12 and digits.startswith("91") and digits[2] in {"6", "7", "8", "9"}:
        return f"+{digits}"
    if len(digits) >= 8:
        return f"+{digits}" if phone.strip().startswith("+") else digits
    return None


def extract_inline_contacts(text: str) -> tuple[Optional[str], Optional[str]]:
    """Extract first normalized email and phone number embedded inside free-form message text."""
    email_match = EMAIL_INLINE_RE.search(text)
    email = normalize_email(email_match.group(0)) if email_match else None

    phone_match = PHONE_INLINE_RE.search(text)
    phone = normalize_phone(phone_match.group(0)) if phone_match else None
    return email, phone


def parse_indian_currency(text: str) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Parse Indian and standard currency expressions into (amount, currency, raw_evidence).

    Handles formats such as:
    - 50k -> 50000 INR
    - 2 lakh / 5 lakhs / 1.5L / 1.5 lac -> 200000 / 500000 / 150000 INR
    - 1 crore / 1.2 cr -> 10000000 / 12000000 INR
    - ₹2,00,000 / Rs 2,50,000 / INR 75000 -> numeric INR
    - $5,000 / USD 3000 -> numeric USD
    """
    if not text:
        return None, None, None

    # 1. Crore patterns: "1 crore", "1.5 cr", "₹1.2 crore", Hindi "1 करोड़", Telugu "1 కోటి"
    crore_match = re.search(
        r"(?:₹|rs\.?|inr\s*)?(\d+(?:\.\d+)?)\s*(?:crore|crores|cr|करोड़|కోటి|కోట్లు)(?=\s|$|[.,!?])",
        text,
        re.IGNORECASE,
    )
    if crore_match:
        val = float(crore_match.group(1)) * 10_000_000
        return val, "INR", crore_match.group(0).strip()

    # 2. Lakh / Lac / L patterns: "2 lakh", "5 lakhs", "1.5L", Hindi "2 लाख", Telugu "2 లక్షలు"
    lakh_match = re.search(
        r"(?:₹|rs\.?|inr\s*)?(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?|l|लाख|लाखों|లక్ష|లక్షలు)(?=\s|$|[.,!?])",
        text,
        re.IGNORECASE,
    )
    if lakh_match:
        val = float(lakh_match.group(1)) * 100_000
        return val, "INR", lakh_match.group(0).strip()

    # 3. Thousand 'k' patterns: "50k", "₹75k", Hindi "50 हज़ार", Telugu "50 వేలు"
    k_match = re.search(
        r"(?:₹|rs\.?|inr\s*|budget\s*(?:is|around|approx|of)?\s*)?(\d+(?:\.\d+)?)\s*(?:k|हज़ार|हजार|వేలు)(?=\s|$|[.,!?])",
        text,
        re.IGNORECASE,
    )
    if k_match:
        raw = k_match.group(0).strip()
        num = float(k_match.group(1))
        if "$" in raw or "usd" in text.lower():
            return num * 1_000, "USD", raw
        return num * 1_000, "INR", raw

    # 4. Explicit foreign currency amounts: "$5,000", "USD 5000", "EUR 3000", "€2500", "GBP 2000", "£2000"
    usd_match = re.search(
        r"(?:\$\s*(\d[\d,]*(?:\.\d+)?)|usd\s*(\d[\d,]*(?:\.\d+)?))",
        text,
        re.IGNORECASE,
    )
    if usd_match:
        raw_num = usd_match.group(1) or usd_match.group(2)
        val = float(raw_num.replace(",", ""))
        return val, "USD", usd_match.group(0).strip()

    eur_match = re.search(
        r"(?:€\s*(\d[\d,]*(?:\.\d+)?)|eur\s*(\d[\d,]*(?:\.\d+)?))",
        text,
        re.IGNORECASE,
    )
    if eur_match:
        raw_num = eur_match.group(1) or eur_match.group(2)
        val = float(raw_num.replace(",", ""))
        return val, "EUR", eur_match.group(0).strip()

    gbp_match = re.search(
        r"(?:£\s*(\d[\d,]*(?:\.\d+)?)|gbp\s*(\d[\d,]*(?:\.\d+)?))",
        text,
        re.IGNORECASE,
    )
    if gbp_match:
        raw_num = gbp_match.group(1) or gbp_match.group(2)
        val = float(raw_num.replace(",", ""))
        return val, "GBP", gbp_match.group(0).strip()

    # 5. Explicit INR amounts with commas or symbols: "₹2,00,000", "Rs. 1,50,000", "INR 80000"
    inr_match = re.search(
        r"(?:₹|rs\.?|inr)\s*(\d[\d,]*(?:\.\d+)?)",
        text,
        re.IGNORECASE,
    )
    if inr_match:
        val = float(inr_match.group(1).replace(",", ""))
        return val, "INR", inr_match.group(0).strip()

    return None, None, None


def normalize_instagram_payload(payload: InstagramLeadIn) -> NormalizedLeadEvent:
    """Convert an Instagram payload into the common NormalizedLeadEvent schema."""
    inline_email, inline_phone = extract_inline_contacts(payload.message)
    return NormalizedLeadEvent(
        source="instagram",
        channel_detail=payload.message_type,
        external_event_id=payload.message_id,
        event_timestamp=payload.timestamp,
        full_name=None,
        email=inline_email,
        phone=inline_phone,
        company_name=None,
        location=None,
        instagram_user_id=payload.instagram_user_id,
        instagram_username=payload.username.lstrip("@").lower(),
        message=payload.message,
        raw_payload=payload.model_dump(mode="json"),
    )


def normalize_website_payload(payload: WebsiteLeadIn) -> NormalizedLeadEvent:
    """Convert a Website form payload into the common NormalizedLeadEvent schema."""
    inline_email, inline_phone = extract_inline_contacts(payload.enquiry_message)
    return NormalizedLeadEvent(
        source="website",
        channel_detail="web_form",
        external_event_id=payload.submission_id,
        event_timestamp=payload.timestamp,
        full_name=payload.full_name,
        email=normalize_email(payload.email) or inline_email,
        phone=normalize_phone(payload.phone) or inline_phone,
        company_name=payload.company_name,
        location=payload.location,
        instagram_user_id=None,
        instagram_username=None,
        message=payload.enquiry_message,
        raw_payload=payload.model_dump(mode="json"),
    )
