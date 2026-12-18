# LeadPilot AI — Intelligent Lead Automation System

End-to-end agentic lead automation workflow (**Capture → Qualify → Store → Score → Route → Act**) built for the Prewise Digital AI Engineer (AI Workflows) practical assessment.

## Live evaluation

[Gemini V1 and V2 results](evaluation/reports/Live_Comparison.md) cover 53 distinct synthetic prospects. V2 matched 194 of 204 fields. [Original per-event JSON](evaluation/reports/gemini.json) · [Original generated report](evaluation/reports/gemini.md) · [Extraction error analysis](evaluation/reports/Live_Comparison.md#failure-analysis)

Run `python evaluation/verify_saved.py` from the repository root to check the supplied results offline. Use a separate working copy for a new live run because it writes to the same filenames.

## Architecture Overview (Phases 1–4)
- **Phase 1 (Foundation)**: Isolated `.venv`, SQLAlchemy + SQLite (`data/leadpilot.db`), FastAPI `/health`, Streamlit UI.
- **Phase 2 (Capture & AI Qualification)**:
  - Simulated Instagram & Website ingestion normalized to a common schema with cross-channel deduplication and webhook idempotency.
  - Configurable LLM layer (`LLM_PROVIDER=mock` offline deterministic provider or `LLM_PROVIDER=gemini` using `google-genai`), versioned prompts `V1`/`V2`, strict Pydantic validation, 3x exponential-backoff retries, JSON repair, and `error_queue`.
  - Multilingual support (English, Hindi, Hinglish, Telugu) & Indian currency normalization (`50k`, `2 lakh`, `1.5L`, `₹2,00,000`, `5 lakhs`, `1 crore`).
- **Phase 3 (Hybrid Scoring & Confidence Engine)**:
  - Deterministic weighted rules (`config/scoring_config.json`, `app/services/scoring_rules.py`) out of 100 (`Hot >= 75`, `Warm 40–74`, `Cold <= 39`) with Hot-recall protection and independent heuristic confidence (`0.00–1.00`).
  - See [docs/scoring_rubric.md](docs/scoring_rubric.md).
- **Phase 4 (Automated Actions, Booking, Follow-ups, Handover & Demo Mode)**:
  - **Centralized Priority Routing Engine** (`app/services/routing_engine.py`) executing strictly in Priority 1–6 order. See [docs/action_workflow.md](docs/action_workflow.md).
  - **Simulated Consultation Booking** (`app/services/booking_service.py`) with `Asia/Kolkata` local calendar, Google Meet / Microsoft Teams selection, double-booking & past-date protection, rescheduling, and cancellation. See [docs/meeting_booking.md](docs/meeting_booking.md).
  - **Warm Follow-up Agent & Cold Parking** (`app/services/followup_service.py`) with approved templates, immediate + 24h + 72h cadence, automatic cancellation on reply/opt-out/booking, and `+24h`/`+72h` time simulation. See [docs/followup_policy.md](docs/followup_policy.md).
  - **Human Handover Tickets** (`app/services/handover_service.py`) with Critical/High/Medium priority, assignment, internal notes, mandatory-reason classification overrides, and safe automation resume. See [docs/human_handover.md](docs/human_handover.md).
  - **Communication Center & Reliability** (`app/services/communication_service.py`) with 3x retry + `failed_actions` manual recovery, persistent `scheduled_actions` restart recovery, and code-enforced `status_history` ([docs/status_transitions.md](docs/status_transitions.md)).
  - **End-to-End Demo Mode** ([docs/demo_guide.md](docs/demo_guide.md)).

## Run from a clean folder

Use Python 3.12 for the tested setup. On Windows, extract the ZIP into a fresh directory. Double-click **Start_Windows.cmd** to install dependencies into a local virtual environment and launch the offline demo. Initial setup needs internet for packages. Leave both server windows open. Press Ctrl+C in each to stop. If the launcher fails, use the commands below in Command Prompt.

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal at the same project root run `.venv\Scripts\python.exe -m streamlit run dashboard/app.py`. On macOS or Linux, use `python3 -m venv .venv` and replace the Windows interpreter path with `.venv/bin/python`.

- [Guided cases](http://127.0.0.1:8000/walkthrough) run the offline V2 API with simulated messages and bookings. Each case creates a new demo record.
- [Dashboard](http://127.0.0.1:8501) supports custom synthetic enquiries, a local calendar, review tickets, message history and a Reliability page.
- [API docs](http://127.0.0.1:8000/docs) list the endpoints. [Health](http://127.0.0.1:8000/health) checks SQLite.

Use only synthetic data. Both servers are designed for localhost. There is no authentication layer. Keep credentials, logs and databases outside version control. Use a clean directory for testing since some API tests initialize the configured database.

## Reproduce the evaluation

With the virtual environment active, run these commands from the repository root. On Windows CMD use `.venv\Scripts\activate.bat` first.

```sh
python -m pytest -q
python -m evaluation.run --provider mock
```

The [dataset](evaluation/cases.json) and [runner](evaluation/run.py) use a separate temporary SQLite store for each prompt. Read the [results](evaluation/reports/mock.md), [per-case JSON](evaluation/reports/mock.json) and [failure analysis](docs/failure_analysis.md). The mock provider exercises code paths with deterministic rules and different evidence formats. It cannot measure generative model quality.

### Reproduce the live comparison

Copy .env.example to .env locally. Set GEMINI_API_KEY and GEMINI_MODEL to a model available to the account. Choose LLM_PROVIDER=gemini for manual API runs. The Windows launcher intentionally selects mock. Use the terminal for live tests. Check quota and billing before initiating calls. With one attempt per eligible event, the paired run can make 108 model requests, plus retries. It sends synthetic lead context to Gemini. No customer messages are sent.

```sh
python LeadPilot_Live.py
```

This creates separate gemini.md and gemini.json reports. No automatic mock substitution occurs. Costs are estimates when both per-million USD rates are configured and token usage is returned. Output uses total minus prompt tokens. Discounting and failed API attempts can affect billing. Missing data stays unknown. Review errors and the confusion matrix before selecting a prompt. The live comparison uses the original Windows report files.

## Assessment materials

- [Mini PRD](docs/mini_prd.md) and [workflow diagram](docs/workflow.md)
- [Prompt versions and schemas](app/prompts/README.md) and [scoring rubric](docs/scoring_rubric.md)
- [Reliability and test evidence](docs/verification.md) and [reflection](docs/reflection.md)
- [Demo instructions](docs/demo_guide.md) and [walkthrough discussion](docs/interview.md)

Python keeps extraction, routing and tests in a single language. FastAPI provides typed ingestion and Streamlit provides the operator view. SQLite keeps setup reproducible for a single reviewer. The calendar and delivery simulation avoid third-party permissions.

## AI assistance disclosure

Antigravity assisted with the initial implementation and tests. ChatGPT/Codex assisted with design prompts, code review, reliability fixes, synthetic cases, evaluation scripts, documentation, and the captioned browser recording. The recording runs the offline mock through local API endpoints. The test suite and offline comparison were executed in a Linux workspace. The candidate ran the live Gemini comparison on Windows. No public deployment or external message delivery is claimed.
