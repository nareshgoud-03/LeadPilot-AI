# LeadPilot AI — Warm Lead Follow-up & Cold Lead Policy

## Warm Lead Cadence & Guardrails
- **Templates Only**: `app/services/followup_service.py` populates approved templates using validated CRM fields (`full_name`, `service_requirement`, `missing_information`). Never fabricates prices, discounts, deadlines, or guarantees.
- **Schedule**:
  1. **Follow-up #1**: Immediate after Warm qualification/routing.
  2. **Follow-up #2**: Scheduled `+24 hours` (`ScheduledAction` persisted in SQLite).
  3. **Follow-up #3**: Scheduled `+72 hours` (final check-in).
- **Limits**: Max `3` proactive follow-ups per lead and separate configurable `max_automated_messages_per_lead` (`5`).
- **Immediate Cancellation Triggers**: Customer opts out, customer replies, customer requests human help, meeting is booked, lead enters human review, lead becomes `CLOSED`, or message limit is reached.
- **Time Simulation & Restart Recovery**: `POST /api/followups/advance-time` simulates `+24h`/`+72h` execution; `recover_pending_scheduled_actions()` runs on app startup.

## Cold Lead Management
- Cold leads are parked (`PARKED`) with `0` unnecessary outbound messages and preserved classification reasoning.
- If a parked Cold lead submits new information (`POST /api/leads/{lead_id}/reply` or cross-channel event), it reactivates (`PARKED -> QUALIFYING`), requalifies, rescores, and re-routes.

```mermaid
flowchart LR
    W["Warm Lead Scored"] --> F1["Send Follow-up #1 + Schedule #2 (24h) & #3 (72h)"]
    F1 --> E{"Reply / Opt-out / Booking / Handover?"}
    E -- Yes --> C["Cancel Pending Jobs Immediately"]
    E -- No (24h) --> F2["Send Follow-up #2"]
    F2 --> E2{"Reply / Stop?"}
    E2 -- No (72h) --> F3["Send Final Follow-up #3"]
    E2 -- Yes --> C
```
