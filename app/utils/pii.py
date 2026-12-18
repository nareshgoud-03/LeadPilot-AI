"""PII masking utilities so sensitive personal data and keys never appear raw in logs."""

import json
import re
from typing import Any

EMAIL_RE = re.compile(r"([a-zA-Z0-9_.+-])[a-zA-Z0-9_.+-]*@([a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)")
PHONE_RE = re.compile(r"(?<!\d)(\+?\d[\d\s\-()]{7,16}\d)(?!\d)")
API_KEY_RE = re.compile(r"(AIza[0-9A-Za-z\-_]{10,}|sk-[0-9A-Za-z]{10,})")


def mask_email(email: str) -> str:
    """Mask an email address while preserving domain readability."""
    return EMAIL_RE.sub(r"\1***@\2", email)


def mask_phone(phone: str) -> str:
    """Mask phone digits while keeping the last 4 digits for traceability."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 6:
        return phone
    return f"***{digits[-4:]}"


def mask_pii_text(text: str) -> str:
    """Mask emails, phone numbers, and potential API keys in arbitrary text."""
    if not text:
        return text
    masked = API_KEY_RE.sub("[REDACTED_KEY]", text)
    masked = EMAIL_RE.sub(r"\1***@\2", masked)
    masked = PHONE_RE.sub(lambda m: mask_phone(m.group(0)), masked)
    return masked


def mask_payload_dict(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of a dictionary with PII fields and embedded text masked."""
    sensitive_keys = {"email", "phone", "phone_number", "api_key", "gemini_api_key"}
    out: dict[str, Any] = {}
    for key, value in payload.items():
        lower_key = key.lower()
        if isinstance(value, dict):
            out[key] = mask_payload_dict(value)
        elif isinstance(value, list):
            out[key] = [
                mask_payload_dict(v)
                if isinstance(v, dict)
                else (mask_pii_text(v) if isinstance(v, str) else v)
                for v in value
            ]
        elif isinstance(value, str):
            if "api_key" in lower_key:
                out[key] = "[REDACTED_KEY]"
            elif lower_key == "email":
                out[key] = mask_email(value)
            elif "phone" in lower_key:
                out[key] = mask_phone(value)
            else:
                out[key] = mask_pii_text(value)
        else:
            out[key] = value
    return out


def mask_payload_json(payload: dict[str, Any]) -> str:
    """Serialize a dictionary as PII-masked JSON."""
    return json.dumps(mask_payload_dict(payload), ensure_ascii=False)
