"""Abstract base classes and shared exceptions for LLM providers."""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class LLMTimeoutError(TimeoutError):
    """Raised when an LLM call exceeds the configured timeout."""


class LLMProviderError(RuntimeError):
    """Raised when an LLM provider encounters an API or configuration failure."""


@dataclass
class LLMCallResult:
    """Raw text output and provider metadata from a single LLM invocation."""

    raw_text: str
    provider_name: str
    is_mock: bool
    model_name: str
    latency_ms: float


class BaseLLMProvider(ABC):
    """Interface implemented by both Google Gemini and deterministic offline mock providers."""

    provider_name: str
    is_mock: bool
    model_name: str

    @abstractmethod
    def generate_json(
        self,
        system_instruction: str,
        user_payload: str,
        prompt_version: str,
        timeout_seconds: float = 20.0,
    ) -> LLMCallResult:
        """Return raw JSON string response for the given system instruction and payload."""
