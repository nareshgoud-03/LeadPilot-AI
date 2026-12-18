# LeadPilot AI — End-to-End Action Workflow & Routing Architecture

## Overview
After a lead is captured, qualified, stored, and scored (`0-100`), the centralized **Automated Routing Engine** (`app/services/routing_engine.py`) evaluates rules in strict **Priority 1 → 6** order and executes idempotent, auditable actions.

## Mermaid Workflow Diagram

```mermaid
flowchart TD
    A["Inbound Lead (Instagram / Website)"] --> B["Normalize & Deduplicate (Email/Phone/IG ID)"]
    B --> C["Guardrails Scan (Opt-out, Sensitive, Injection, Spam)"]
    C --> D["AI Qualification Agent (Pydantic + 3x Retry + JSON Repair)"]
    D --> E["Deterministic Scoring Engine (0-100) + Heuristic Confidence"]
    E --> F{"Priority 1: Opted Out?"}
    F -- Yes --> G["STOP ALL COMMUNICATIONS -> Status: OPTED_OUT"]
    F -- No --> H{"Priority 2: Sensitive / Human Request?"}
    H -- Yes --> I["Critical/High Ticket -> Status: HANDED_OVER"]
    H -- No --> J{"Priority 3: Prompt Injection?"}
    J -- Yes --> K["Block Actions + High Security Ticket -> HANDED_OVER"]
    J -- No --> L{"Priority 4: Low Conf / Error / Contradiction?"}
    L -- Yes --> M["Medium/High Ticket -> HANDED_OVER"]
    L -- No --> N{"Priority 5: Clarification Pending?"}
    N -- Yes --> O["Keep QUALIFYING (Max 2 Questions)"]
    N -- No --> P{"Priority 6: Classification?"}
    P -- Hot --> Q["Simulated Booking Invite -> AWAITING_BOOKING"]
    P -- Warm --> R["Template Follow-up #1 + 24h/72h Jobs -> FOLLOW_UP_SENT"]
    P -- Cold --> S["Park Lead (0 Outreach) -> PARKED"]
    Q --> T{"Delivery Failure?"}
    R --> T
    T -- Yes (after 3x backoff) --> U["FailedAction + ErrorQueue -> PROCESSING_ERROR (Manual Retry)"]
    T -- No --> V["Delivered & Recorded in OutboundMessage + ActivityLog"]
```

## Idempotency & Failure Recovery
- Every routing execution records a unique `idempotency_key` in `action_execution_history`.
- Outbound deliveries use `OutboundMessage.idempotency_key`, retry up to 3 times with exponential backoff, recheck consent/status/limits immediately before every attempt, and route unresolved failures to `failed_actions` + `error_queue` for manual retry (`POST /api/actions/{action_id}/retry`).
