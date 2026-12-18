# LeadPilot AI — Simulated Consultation Meeting Booking System

## Design Principles
- **Clearly Simulated**: All bookings generate `SIM-MEET-...` references and `is_simulated = true`. No real Google Meet/Teams URLs or external calendar invites are created.
- **Timezone & Local Calendar**: Defaults to `Asia/Kolkata` with configurable working hours (`10:00–18:00`, Monday–Saturday, 30-minute slots) stored in `meeting_availability`.
- **Double-Booking & Past-Date Prevention**: `meetings.active_slot_key` (`YYYY-MM-DDTHH:MM`) carries a SQLite `UNIQUE` constraint while active (`CONFIRMED`/`RESCHEDULED`), preventing concurrent/double bookings. Cancellation sets `active_slot_key = NULL` to release the slot.

## Multi-Turn Booking Flow

```mermaid
sequenceDiagram
    participant C as Customer
    participant B as Booking Agent
    participant DB as SQLite Calendar
    B->>DB: Query unbooked slots (Asia/Kolkata)
    B-->>C: Greet by name + ask confirmation + offer top 3 slots (Meet/Teams)
    C->>B: "Yes, Slot 1 on Google Meet"
    B->>DB: Atomic slot check + INSERT Meeting (SIM-MEET-...)
    B->>DB: Cancel pending FollowUps + Status -> MEETING_BOOKED
    B-->>C: Simulated Booking Confirmation (Ref, Date, Time, Platform, Rep)
```

## Rescheduling & Cancellation
- `POST /api/meetings/{meeting_id}/reschedule` validates the new slot against past dates, working hours, and conflicts before updating `active_slot_key`.
- `POST /api/meetings/{meeting_id}/cancel` releases `active_slot_key` and transitions `MEETING_BOOKED -> AWAITING_BOOKING`.
