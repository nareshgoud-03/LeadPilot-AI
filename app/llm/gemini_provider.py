"""Google Gemini API provider implemented with the official google-genai SDK."""

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError

from google import genai
from google.genai import types

from app.config import settings
from app.llm.base import BaseLLMProvider, LLMCallResult, LLMProviderError, LLMTimeoutError


class GeminiProvider(BaseLLMProvider):
    """Live Google Gemini provider using google-genai with strict instruction/data separation."""

    def __init__(
        self,
        api_key: str | None = None,
        model_name: str | None = None,
    ) -> None:
        self.usage = []
        self.provider_name = "gemini"
        self.is_mock = False
        self._api_key = (api_key if api_key is not None else settings.gemini_api_key).strip()
        self.model_name = (model_name or settings.gemini_model).strip()
        if not self._api_key:
            raise LLMProviderError(
                "GEMINI_API_KEY is not configured. Set GEMINI_API_KEY in .env or switch LLM_PROVIDER=mock."
            )
        self._client = genai.Client(api_key=self._api_key)

    def _call_sdk(self, system_instruction: str, user_payload: str) -> str:
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.1,
            response_mime_type="application/json",
        )
        response = self._client.models.generate_content(
            model=self.model_name,
            contents=user_payload,
            config=config,
        )
        usage = getattr(response, "usage_metadata", None)
        self.usage.append((getattr(usage, "prompt_token_count", None),
                           getattr(usage, "total_token_count", None)))
        text = getattr(response, "text", None)
        if not text:
            raise LLMProviderError("Gemini API returned an empty response body.")
        return text

    def generate_json(
        self,
        system_instruction: str,
        user_payload: str,
        prompt_version: str,  # noqa: ARG002 - encoded in system_instruction
        timeout_seconds: float = 20.0,
    ) -> LLMCallResult:
        start = time.perf_counter()
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(self._call_sdk, system_instruction, user_payload)
        try:
            raw_text = future.result(timeout=timeout_seconds)
        except FuturesTimeoutError as exc:
            future.cancel()
            raise LLMTimeoutError(
                f"Gemini request timed out after {timeout_seconds:.1f}s."
            ) from exc
        except Exception as exc:
            # Never propagate or log any credential string
            raise LLMProviderError(f"Gemini API error: {type(exc).__name__} HTTP {getattr(exc, 'code', 'unknown')}") from exc
        finally:
            executor.shutdown(wait=False)

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return LLMCallResult(
            raw_text=raw_text,
            provider_name=self.provider_name,
            is_mock=self.is_mock,
            model_name=self.model_name,
            latency_ms=round(elapsed_ms, 2),
        )
