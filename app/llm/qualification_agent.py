"""Qualification agent with retries, exponential backoff, and malformed JSON repair."""

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Optional

from pydantic import ValidationError

from app.config import settings
from app.llm.base import BaseLLMProvider, LLMProviderError, LLMTimeoutError
from app.llm.gemini_provider import GeminiProvider
from app.llm.mock_provider import MockLLMProvider
from app.prompts.loader import build_qualification_inputs
from app.schemas.qualification import QualificationOutput


class QualificationExhaustedError(RuntimeError):
    """Raised when qualification fails after all retry attempts."""

    def __init__(
        self,
        message: str,
        error_type: str,
        attempts: int,
        last_raw_output: str = "",
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.attempts = attempts
        self.last_raw_output = last_raw_output


@dataclass
class QualificationExecutionResult:
    """Validated qualification result plus execution metadata for audit logging."""

    output: QualificationOutput
    raw_output: str
    provider_name: str
    is_mock: bool
    model_name: str
    prompt_version: str
    latency_ms: float
    attempts: int
    repaired_from_malformed: bool


def get_llm_provider(provider_name: Optional[str] = None) -> BaseLLMProvider:
    """Instantiate configured LLM provider (`mock` or `gemini`)."""
    selected = (provider_name or settings.llm_provider).strip().lower()
    if selected == "gemini":
        return GeminiProvider()
    if selected == "mock":
        return MockLLMProvider()
    raise LLMProviderError(f"Unsupported LLM_PROVIDER '{selected}'. Use 'mock' or 'gemini'.")


def repair_malformed_json_text(raw_text: str) -> str:
    """Deterministically repair common malformed LLM JSON issues before Pydantic revalidation."""
    cleaned = raw_text.strip()

    # Strip markdown code fences (```json ... ```)
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    # Extract outermost JSON object if surrounded by conversational prose
    start_idx = cleaned.find("{")
    end_idx = cleaned.rfind("}")
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        cleaned = cleaned[start_idx : end_idx + 1]

    # Remove trailing commas before closing braces or brackets
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)

    # Replace Python literals outside quotes if accidentally emitted
    cleaned = re.sub(r"\bNone\b", "null", cleaned)
    cleaned = re.sub(r"\bTrue\b", "true", cleaned)
    cleaned = re.sub(r"\bFalse\b", "false", cleaned)
    return cleaned


def parse_and_validate_qualification(raw_text: str) -> tuple[QualificationOutput, bool]:
    """Validate raw LLM output into QualificationOutput, attempting repair if malformed."""
    try:
        parsed = QualificationOutput.model_validate_json(raw_text)
        return parsed, False
    except (ValidationError, ValueError):
        repaired_text = repair_malformed_json_text(raw_text)
        data = json.loads(repaired_text)
        if not isinstance(data, dict):
            raise ValueError("Repaired LLM output is not a JSON object.")
        # Coerce confidence if given as percentage string e.g. "85%"
        if isinstance(data.get("extraction_confidence"), str):
            val_str = data["extraction_confidence"].replace("%", "").strip()
            num = float(val_str)
            data["extraction_confidence"] = num / 100.0 if num > 1.0 else num
        parsed = QualificationOutput.model_validate(data)
        return parsed, True


class QualificationAgent:
    """Runs structured lead extraction with retries, exponential backoff, and JSON repair."""

    def __init__(
        self,
        provider: Optional[BaseLLMProvider] = None,
        prompt_version: Optional[str] = None,
        max_retries: Optional[int] = None,
        backoff_seconds: Optional[float] = None,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        self.provider = provider or get_llm_provider()
        self.prompt_version = (prompt_version or settings.prompt_version).strip().lower()
        self.max_retries = max_retries if max_retries is not None else settings.llm_max_retries
        self.backoff_seconds = (
            backoff_seconds if backoff_seconds is not None else settings.llm_retry_backoff_seconds
        )
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.llm_timeout_seconds
        )

    def qualify(self, lead_context: dict[str, Any]) -> QualificationExecutionResult:
        """Execute extraction with up to max_retries attempts and exponential backoff."""
        system_instruction, user_payload = build_qualification_inputs(
            prompt_version=self.prompt_version,
            lead_context=lead_context,
        )

        last_error: Exception | None = None
        last_error_type = "UnknownError"
        last_raw_output = ""
        total_latency_ms = 0.0

        for attempt in range(1, self.max_retries + 1):
            try:
                call_payload = user_payload
                if attempt > 1 and last_error is not None:
                    call_payload = (
                        f"{user_payload}\n\n"
                        f"PREVIOUS_OUTPUT_ERROR: {type(last_error).__name__}: {last_error}. "
                        "Return ONLY valid JSON strictly matching the schema."
                    )

                llm_res = self.provider.generate_json(
                    system_instruction=system_instruction,
                    user_payload=call_payload,
                    prompt_version=self.prompt_version,
                    timeout_seconds=self.timeout_seconds,
                )
                total_latency_ms += llm_res.latency_ms
                last_raw_output = llm_res.raw_text

                validated, was_repaired = parse_and_validate_qualification(llm_res.raw_text)
                if not validated.model_fields_set:
                    raise ValueError("Empty qualification object")
                return QualificationExecutionResult(
                    output=validated,
                    raw_output=llm_res.raw_text,
                    provider_name=llm_res.provider_name,
                    is_mock=llm_res.is_mock,
                    model_name=llm_res.model_name,
                    prompt_version=self.prompt_version,
                    latency_ms=round(total_latency_ms, 2),
                    attempts=attempt,
                    repaired_from_malformed=was_repaired,
                )
            except LLMTimeoutError as exc:
                last_error = exc
                last_error_type = "LLMTimeoutError"
            except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                last_error_type = "MalformedLLMOutputError"
            except LLMProviderError as exc:
                last_error = exc
                last_error_type = "LLMProviderError"
                if any(f"HTTP {code}" in str(exc) for code in (400,401,403,404)):
                    break

            if attempt < self.max_retries and self.backoff_seconds > 0:
                time.sleep(self.backoff_seconds * (2 ** (attempt - 1)))

        raise QualificationExhaustedError(
            message=f"Qualification failed after {attempt} attempts ({last_error_type})",
            error_type=last_error_type,
            attempts=attempt,
            last_raw_output=last_raw_output,
        )
