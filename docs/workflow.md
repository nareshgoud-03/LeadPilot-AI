# From enquiry to outcome

```mermaid
flowchart TD
    A[Instagram DM or comment] --> C[Normalize and validate]
    B[Website form] --> C
    C --> D{Event and identity check}
    D -->|Replay| E[Return saved lead ID]
    D -->|Conflict or exhausted DB retries| F[Local incident journal]
    F --> G[Operator checks source before replay]
    D -->|New event| H[SQLite lead and message history]
    H --> I{Contact permitted?}
    I -->|No| J[Stop outreach and cancel reminders]
    I -->|Yes| K[Qualification with V1 or V2]
    K --> L{Schema valid?}
    L -->|Repair and retry within limit| K
    L -->|Exhausted| M[Error queue]
    M --> N[Human review]
    L -->|Yes| O[Store fields and compute score]
    O --> P{Safety and confidence}
    P -->|Sensitive or uncertain| N
    P -->|Eligible| Q{Commercial class}
    Q -->|Hot| R[Offer calendar slots]
    R --> S[Confirm selection and reserve]
    Q -->|Warm| T[Personalized follow-up]
    Q -->|Cold| U[Park or clarify]
    T -->|Customer replies| K
    R -->|Delivery failure| V[Retry then failed actions]
    T -->|Delivery failure| V
    V --> N
```

A qualifying record can have a review ticket while waiting for an answer. A brief clarification may precede confidence scoring. A ticket takes priority over further automated sales actions. The local calendar uses India time. Every message and meeting is simulated.
