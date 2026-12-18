# Verification and recovery

The Linux workspace used Python 3.12.16. All 78 supplied tests passed before edits. The extended suite passed 122 tests, including 44 additional checks. Run `python -m pytest -q` for the current result. The two dependency warnings concern pytest and the FastAPI test client. Windows commands are provided for convenience. The Windows shell was not available in the verification environment.

| Requirement | Implementation | Evidence |
|---|---|---|
| Startup and persistence | app/main.py and app/db | tests/test_phase1_health.py |
| Ingestion, qualification, JSON repair and retries | app/services/pipeline.py and app/llm | tests/test_phase2_pipeline.py |
| Explainable score and thresholds | app/agents and config/scoring_config.json | tests/test_scoring.py |
| Simulated meetings, follow-up and escalation | app/services/routing_engine.py and related services | tests/test_phase4_automation.py |
| Concurrent replay, conflict isolation, consent, review, transient locks | app/services/dedup.py, pipeline.py and recovery.py | tests/test_reliability.py |
| Offline comparison | evaluation/run.py | evaluation/reports/mock.md and mock.json |
| Live model performance | app/llm/gemini_provider.py | Windows console results in evaluation/reports/Live_Comparison.md |
| Browser walkthrough | dashboard/walkthrough.html | Four cases exercised against local FastAPI |

## Recovery procedure

- On a transient SQLite lock, intake retries up to three times using the same event key. Concurrent writes are serialized for this small demo. A long model request may hold a write lock. Larger deployments need a job worker and shorter transactions.
- After an intake database failure or ambiguous identity match, check the local sibling file ending in .recovery.sqlite. The incidents table carries event references and reasons. It contains no full payload. Verify the source and resend the original synthetic event with its original ID. The journal cannot survive a full filesystem outage. Conflicting identities return HTTP 409 and are never merged automatically.
- On a qualification error, inspect the error queue and review ticket. Correct provider configuration, then use the original lead's reply flow to provide corrected information. Replaying a completed webhook will not rerun qualification.
- For a failed delivery, inspect Automation Overview and retry only if consent and lead state permit it. Restart recovery checks overdue reminders. The simulator advances time explicitly. No continuously running delivery worker is included.
- Open Reliability in the dashboard to check backend and database status, view saved reports and run five isolated fault or safety checks. Inspect the activity log and score history by lead ID. Use only invented names and contact details. Email, phone and common key patterns are masked in diagnostics, but arbitrary text can still contain names or sensitive facts.

## Limits of the evidence

Tests cover selected examples and common failure paths. Pattern matching cannot detect all attacks or languages. A positive replay test proves the tested simulated action was not duplicated. External delivery guarantees require additional provider acknowledgements. No real Instagram, Teams or email account is connected.
