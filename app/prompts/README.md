# Versioned Prompt Pack & JSON Schema Design Notes (Phase 2)

## Version History

| Version | File | Focus | Key Differences |
| :--- | :--- | :--- | :--- |
| **V1** | `app/prompts/v1/qualification.txt` | Baseline structured extraction | Concise extraction prompt with JSON schema, basic Indian currency hints, and up to 2 clarification questions. |
| **V2** | `app/prompts/v2/qualification.txt` | Hardened & multilingual extraction | Explicit `<UNTRUSTED_LEAD_DATA>` prompt-injection boundary, few-shot Hinglish/Hindi/Telugu examples, full Indian currency normalization (`50k`, `1.5L`, `₹2,00,000`, `1 crore`), verbatim `supporting_evidence` map, and strict `null` / conservative confidence guidance. |

## Separation of System Instructions and Customer Data

In `app/prompts/loader.py`, `build_qualification_inputs()` returns `(system_instruction, user_payload)` separately:
- **Gemini Provider**: Passes `system_instruction` via `types.GenerateContentConfig(system_instruction=...)` and customer text inside `contents` wrapped in `<UNTRUSTED_LEAD_DATA>...</UNTRUSTED_LEAD_DATA>`.
- **Validation**: Every LLM response is validated against `app.schemas.qualification.QualificationOutput` using Pydantic v2 (`model_validate_json` / `model_validate`), with automatic JSON repair and up to 3 retry attempts with exponential backoff.

Both version directories include schema.json exported from QualificationOutput. The offline provider is a rule-based test double. It varies the available evidence keys by version. It cannot evaluate the wording of a prompt. The live provider returns JSON and Pydantic validates the response. Only locally generated clarification templates are used for customer questions.
