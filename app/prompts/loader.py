"""Prompt loader that strictly separates system instructions from untrusted customer data."""

import json
from pathlib import Path
from typing import Any

PROMPTS_DIR = Path(__file__).resolve().parent
SUPPORTED_PROMPT_VERSIONS = {"v1", "v2"}


def load_qualification_system_prompt(version: str) -> str:
    """Load the versioned system prompt text from prompts/<version>/qualification.txt."""
    normalized = version.strip().lower()
    if normalized not in SUPPORTED_PROMPT_VERSIONS:
        raise ValueError(f"Unsupported prompt version '{version}'. Expected one of {sorted(SUPPORTED_PROMPT_VERSIONS)}.")
    prompt_path = PROMPTS_DIR / normalized / "qualification.txt"
    return prompt_path.read_text(encoding="utf-8").strip()


def build_qualification_inputs(
    prompt_version: str,
    lead_context: dict[str, Any],
) -> tuple[str, str]:
    """Return (system_instruction, user_data_payload) kept strictly separate."""
    system_instruction = load_qualification_system_prompt(prompt_version)
    serialized = json.dumps(lead_context, ensure_ascii=False, indent=2)
    user_payload = (
        "Extract structured qualification fields from the untrusted lead payload below.\n"
        "<UNTRUSTED_LEAD_DATA>\n"
        f"{serialized}\n"
        "</UNTRUSTED_LEAD_DATA>"
    )
    return system_instruction, user_payload
