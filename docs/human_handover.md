# LeadPilot AI — Human Handover & Escalation Policy

## Automatic Ticket Creation Triggers
`app/services/handover_service.py` creates idempotent `HumanReviewTicket` records (`TKT-...`) for:
1. Legal threats, abusive messages, and urgent complaints (**Critical**)
2. Customer complaints, prompt-injection attempts, explicit human requests, and unresolved AI errors (**High**)
3. Low-confidence (`< 0.65`), contradictory, or incomplete leads requiring human verification (**Medium**)

## Handover Lifecycle & Mermaid Flow

```mermaid
stateDiagram-v2
    [*] --> Open: Escalation Triggered
    Open --> Assigned: Assign Reviewer
    Open --> In_Progress: Assign + Accept Handover
    Assigned --> In_Progress: Accept Handover
    In_Progress --> Resolved: Resolution Notes (+ Optional Override)
    Resolved --> Closed: Close Ticket
```

## Reviewer Controls & Safety Rules
- **Assign / Accept Handover**: `POST /api/reviews/{ticket_id}/assign` sets `assigned_reviewer` and moves ticket to `Assigned` or `In Progress`.
- **Internal Notes**: Persisted in `internal_notes` with PII masking.
- **Manual Field Correction & Classification Override**: `POST /api/reviews/{ticket_id}/resolve` supports correcting budget/timeline/service and overriding `Hot`/`Warm`/`Cold` **only with a mandatory `override_reason`**, which is permanently recorded in `audit_logs`.
- **Safe Resume**: Resuming automation after resolution is blocked at code level if `opted_out == True`.
