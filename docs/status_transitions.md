# LeadPilot AI — Code-Enforced Lead Status Transitions

All status transitions are strictly validated in Python (`app/services/state_machine.py`) via `transition_lead_status()` and persisted via `change_lead_status()` into `status_history` (`previous_status`, `new_status`, `reason`, `actor`, `created_at`). LLMs cannot mutate statuses directly.

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> QUALIFYING
    QUALIFYING --> AWAITING_INFORMATION
    QUALIFYING --> QUALIFIED
    QUALIFYING --> INCOMPLETE
    QUALIFYING --> HANDED_OVER
    QUALIFYING --> OPTED_OUT
    QUALIFYING --> ERROR
    QUALIFIED --> SCORED
    INCOMPLETE --> SCORED
    SCORED --> AWAITING_BOOKING: Hot
    SCORED --> FOLLOW_UP_SENT: Warm
    SCORED --> FOLLOW_UP_SCHEDULED: Warm
    SCORED --> PARKED: Cold
    SCORED --> HANDED_OVER: Review Required
    AWAITING_BOOKING --> MEETING_BOOKED: Customer Confirms Slot
    MEETING_BOOKED --> AWAITING_BOOKING: Cancelled
    MEETING_BOOKED --> CONVERTED
    PARKED --> QUALIFYING: Customer Reactivates
    FOLLOW_UP_SENT --> QUALIFYING: Customer Replies
    HANDED_OVER --> SCORED: Resume Automation
    HANDED_OVER --> CLOSED
    OPTED_OUT --> CLOSED
```
